"""
3-way merge of patch sequences.

  patches_o = diff_ir(base, ours)
  patches_t = diff_ir(base, theirs)

merge_patches(patches_o, patches_t) -> (merged, conflicts)
- merged: patch sequence that auto-merges cleanly (in apply-ready order)
- conflicts: list of conflicting patch pairs with reasons

v1 conflict rules:
  C1 (default_clash): same (id, pin) with different set_default values on each side
  C2 (pos_clash): same id with different set_pos on each side
  C3 (remove_vs_modify): one side remove_node, the other set_pos/set_default on that node
  C4 (remove_vs_link): one side remove_node, the other connect/disconnect involving that node
  C5 (add_id_collision): both sides add_node with the same id (likely different nodes)

Auto-merge cases:
  - same (from, to) connect on both sides: dedup (apply once)
  - same (from, to) disconnect on both sides: dedup
  - any op changed by only one side: included as-is
  - same (id, pin, value) set_default on both sides: dedup (same change)
  - same (id, pos) set_pos on both sides: dedup
  - same id remove on both sides: dedup
"""


def _key_for(p):
    """Identity key for a patch — the unit of conflict detection. Includes graph + variables (v3)."""
    op = p["op"]
    g = p.get("graph", "")
    if op == "add_node":
        return ("add_node", g, p["id"])
    if op == "remove_node":
        return ("remove_node", g, p["id"])
    if op == "set_pos":
        return ("set_pos", g, p["id"])
    if op in ("set_default", "set_default_object", "set_default_text"):
        # Keep variants distinct — a pin can have DefaultValue + DefaultTextValue + DefaultObject
        # set independently (different cpp fields). Treating them as the same key would
        # spuriously fire `default_clash` when ours sets one variant and theirs sets another.
        return (op, g, p["id"], p["pin"])
    if op == "connect":
        # Include from_idx — distinguishes multi-link fan-out on the same from-pin.
        return ("connect", g, tuple(p["from"]), p.get("from_idx", 0), tuple(p["to"]))
    if op == "disconnect":
        return ("disconnect", g, tuple(p["from"]), p.get("from_idx", 0), tuple(p["to"]))
    # Graph add/remove.
    if op == "add_graph":
        return ("add_graph", p["graph"])
    if op == "remove_graph":
        return ("remove_graph", p["graph"])
    # Variable ops — graph-agnostic.
    if op == "add_variable":
        return ("add_variable", p["name"])
    if op == "remove_variable":
        return ("remove_variable", p["name"])
    if op == "set_variable_default":
        return ("set_variable_default", p["name"])
    if op == "rename_variable":
        # Keyed on old name — same variable (GUID) renamed by both sides shares the key.
        return ("rename_variable", p["old"])
    # Widgets.
    if op == "add_widget":
        return ("add_widget", p["name"])
    if op == "remove_widget":
        return ("remove_widget", p["name"])
    if op == "set_widget_property":
        return ("set_widget_property", p["widget"], p["property"])
    if op == "set_widget_slot_property":
        return ("set_widget_slot_property", p["widget"], p["property"])
    # P2-A class settings.
    if op == "set_parent_class":
        return ("set_parent_class",)  # singleton — at most one per side
    if op == "add_interface":
        return ("add_interface", p["interface"])
    if op == "remove_interface":
        return ("remove_interface", p["interface"])
    if op == "set_node_meta":
        return ("set_node_meta", g, p["id"])
    if op == "set_pin_meta":
        return ("set_pin_meta", g, p["id"], p["pin"])
    # Forgetting to add a new op here → silent merge bug. Fail loudly.
    raise KeyError(f"merge3._key_for: unknown patch op {op!r}")


def _patch_value(p):
    """Value tuple to compare two patches under the same key for semantic equivalence."""
    op = p["op"]
    if op == "set_pos":
        return tuple(p["pos"])
    if op == "set_default":
        return ("v", str(p["value"]))
    if op == "set_default_object":
        return ("o", p["object_path"])
    if op == "set_default_text":
        return ("t", p["text"])
    if op == "add_node":
        import json
        return ("a", p["class"], json.dumps(p.get("meta", {}), sort_keys=True), tuple(p["pos"]))
    if op == "add_graph":
        return ("ag", p.get("kind", "function"))
    if op == "add_variable":
        return ("av", p["category"], p.get("subobject", ""), p.get("default", ""))
    if op == "rename_variable":
        return ("rv", p["new"])
    if op == "set_variable_default":
        return ("svd", p["default"])
    if op == "add_widget":
        return ("aw", p["class"], p.get("parent", ""))
    if op in ("set_widget_property", "set_widget_slot_property"):
        return ("swp", str(p["value"]))
    # P2-A class settings.
    if op == "set_parent_class":
        return ("spc", p["parent_class"])
    if op in ("add_interface", "remove_interface"):
        # interface key already in identity tuple; equivalence is trivially true.
        return ("if",)
    if op == "set_node_meta":
        import json
        return ("snm", p.get("class", ""), json.dumps(p.get("meta", {}), sort_keys=True))
    if op == "set_pin_meta":
        import json
        return ("spm", json.dumps(p.get("fields", {}), sort_keys=True))
    return ()


def _apply_rename_rewrite(patches, rename_map):
    """Rewrite the other side's rename into our patches' variable references — returns a new list (no in-place mutation).

    Targets:
      - add_node K2Node_VariableGet/Set/SetRef → meta.variable
      - set_variable_default → name
      - remove_variable → name
    """
    if not rename_map:
        return patches
    out = []
    for p in patches:
        op = p.get("op")
        if op == "add_node" and p.get("class", "").startswith("K2Node_Variable"):
            old = p.get("meta", {}).get("variable", "")
            if old in rename_map:
                new_p = dict(p)
                new_p["meta"] = dict(p.get("meta", {}))
                new_p["meta"]["variable"] = rename_map[old]
                out.append(new_p)
                continue
        elif op in ("set_variable_default", "remove_variable"):
            old = p.get("name", "")
            if old in rename_map:
                new_p = dict(p)
                new_p["name"] = rename_map[old]
                out.append(new_p)
                continue
        out.append(p)
    return out


def _detect_remove_var_vs_use(patches_a, removed_vars_b, removed_side, used_side):
    """Detect when patches_a's add_node(VariableGet/Set) or set_variable_default conflicts
    with the other side's remove_variable (removed_vars_b) — not auto-fixable.
    """
    out = []
    for p in patches_a:
        op = p.get("op")
        var = ""
        if op == "add_node" and p.get("class", "").startswith("K2Node_Variable"):
            var = p.get("meta", {}).get("variable", "")
        elif op == "set_variable_default":
            var = p.get("name", "")
        if var and var in removed_vars_b:
            entry = {
                "reason": f"remove_var_vs_var_use ({removed_side} removed var, {used_side} uses)",
                used_side: p,
                removed_side: {"op": "remove_variable", "name": var},
            }
            out.append(entry)
    return out


def merge_patches(patches_o, patches_t):
    """3-way merge result: (merged_patches, conflicts).

    Each conflict: {"reason": "...", "ours": <patch>, "theirs": <patch>}

    Semantic conflict handling (P1):
      - rename_var_vs_var_use: one side renames A→B + the other adds K2Node_VariableGet(A) →
        auto-fix (rewrite the other side's patch meta.variable to B). Same idea as git's rename detection.
      - remove_var_vs_var_use: one side removes A + the other uses A → conflict (no auto-fix).
    """
    # Semantic step 1: cross-side rename auto-rewrite.
    rename_map_o = {p["old"]: p["new"] for p in patches_o if p.get("op") == "rename_variable"}
    rename_map_t = {p["old"]: p["new"] for p in patches_t if p.get("op") == "rename_variable"}
    patches_o = _apply_rename_rewrite(patches_o, rename_map_t)  # theirs rename → ours use
    patches_t = _apply_rename_rewrite(patches_t, rename_map_o)  # ours rename → theirs use

    # Semantic step 2: remove_variable vs use (against post-rewrite patches).
    removed_vars_o = {p["name"] for p in patches_o if p.get("op") == "remove_variable"}
    removed_vars_t = {p["name"] for p in patches_t if p.get("op") == "remove_variable"}

    by_key_o = {}
    by_key_t = {}
    for p in patches_o:
        by_key_o.setdefault(_key_for(p), []).append(p)
    for p in patches_t:
        by_key_t.setdefault(_key_for(p), []).append(p)

    merged = []
    conflicts = []
    # Track patch keys that became conflicts — those patches must NOT end up in `merged`,
    # otherwise apply will reference nodes that the conflicting other-side op removed/changed,
    # producing verify failures (e.g. set_pos on a node that ours removed).
    conflicted_keys_o = set()
    conflicted_keys_t = set()

    # Add semantic conflicts (no auto-fix).
    sem_conflicts_t = _detect_remove_var_vs_use(patches_t, removed_vars_o, "ours", "theirs")
    sem_conflicts_o = _detect_remove_var_vs_use(patches_o, removed_vars_t, "theirs", "ours")
    for c in sem_conflicts_t:
        if isinstance(c.get("theirs"), dict) and "op" in c["theirs"]:
            conflicted_keys_t.add(_key_for(c["theirs"]))
    for c in sem_conflicts_o:
        if isinstance(c.get("ours"), dict) and "op" in c["ours"]:
            conflicted_keys_o.add(_key_for(c["ours"]))
    conflicts.extend(sem_conflicts_t)
    conflicts.extend(sem_conflicts_o)

    # 1. C1 / C2 / dedup: same key on both sides.
    common_keys = set(by_key_o.keys()) & set(by_key_t.keys())
    for k in common_keys:
        po = by_key_o[k][0]
        pt = by_key_t[k][0]
        op = po["op"]
        # add_node id collision.
        if op == "add_node":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)  # same node added — dedup
            else:
                conflicts.append({
                    "reason": "add_id_collision",
                    "key": k,
                    "ours": po, "theirs": pt,
                })
            continue
        if op == "set_pos":
            if tuple(po["pos"]) == tuple(pt["pos"]):
                merged.append(po)
            else:
                conflicts.append({"reason": "pos_clash", "key": k, "ours": po, "theirs": pt})
            continue
        if op in ("set_default", "set_default_object", "set_default_text"):
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "default_clash", "key": k, "ours": po, "theirs": pt})
            continue
        # graph: same-name graph added by both sides — conflict if kinds differ.
        if op == "add_graph":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "graph_kind_clash", "key": k, "ours": po, "theirs": pt})
            continue
        # variable: add_variable id collision (different types).
        if op == "add_variable":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "var_type_clash", "key": k, "ours": po, "theirs": pt})
            continue
        # variable rename — same old name on both sides but different new names → conflict.
        if op == "rename_variable":
            if po["new"] == pt["new"]:
                merged.append(po)
            else:
                conflicts.append({"reason": "var_rename_clash", "key": k, "ours": po, "theirs": pt})
            continue
        if op == "set_variable_default":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "var_default_clash", "key": k, "ours": po, "theirs": pt})
            continue
        if op == "add_widget":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "widget_class_clash", "key": k, "ours": po, "theirs": pt})
            continue
        if op in ("set_widget_property", "set_widget_slot_property"):
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "widget_prop_clash", "key": k, "ours": po, "theirs": pt})
            continue
        # P2-A class settings.
        if op == "set_parent_class":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "parent_class_clash", "key": k, "ours": po, "theirs": pt})
            continue
        if op == "set_node_meta":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "node_meta_clash", "key": k, "ours": po, "theirs": pt})
            continue
        if op == "set_pin_meta":
            if _patch_value(po) == _patch_value(pt):
                merged.append(po)
            else:
                conflicts.append({"reason": "pin_meta_clash", "key": k, "ours": po, "theirs": pt})
            continue
        # connect / disconnect / remove_node / remove_variable / add_interface / remove_interface
        # — same key = same meaning. Dedup.
        merged.append(po)

    # 2. ours-only / theirs-only — include as-is (conflict checks happen separately).
    for k, plist in by_key_o.items():
        if k not in common_keys:
            merged.extend(plist)
    for k, plist in by_key_t.items():
        if k not in common_keys:
            merged.extend(plist)

    # 3. C3, C4: remove_node vs modify/link conflicts on the same (graph, id).
    removed_o = {(p.get("graph", ""), p["id"]) for p in patches_o if p["op"] == "remove_node"}
    removed_t = {(p.get("graph", ""), p["id"]) for p in patches_t if p["op"] == "remove_node"}

    # remove_vs_modify / remove_vs_link — must match on graph too.
    # IMPORTANT: any theirs/ours patch that becomes a conflict here must be excluded
    # from `merged`, otherwise apply will reference a node the other side removed.
    for p in patches_t:
        g = p.get("graph", "")
        if p["op"] in ("set_pos", "set_default", "set_default_object", "set_default_text", "set_node_meta", "set_pin_meta") and (g, p["id"]) in removed_o:
            conflicts.append({
                "reason": "remove_vs_modify (ours removed, theirs modified)",
                "ours": {"op": "remove_node", "graph": g, "id": p["id"]},
                "theirs": p,
            })
            conflicted_keys_t.add(_key_for(p))
        if p["op"] in ("connect", "disconnect"):
            if (g, p["from"][0]) in removed_o or (g, p["to"][0]) in removed_o:
                victim = p["from"][0] if (g, p["from"][0]) in removed_o else p["to"][0]
                conflicts.append({
                    "reason": "remove_vs_link (ours removed endpoint)",
                    "ours": {"op": "remove_node", "graph": g, "id": victim},
                    "theirs": p,
                })
                conflicted_keys_t.add(_key_for(p))
    for p in patches_o:
        g = p.get("graph", "")
        if p["op"] in ("set_pos", "set_default", "set_default_object", "set_default_text", "set_node_meta", "set_pin_meta") and (g, p["id"]) in removed_t:
            conflicts.append({
                "reason": "remove_vs_modify (theirs removed, ours modified)",
                "ours": p,
                "theirs": {"op": "remove_node", "graph": g, "id": p["id"]},
            })
            conflicted_keys_o.add(_key_for(p))
        if p["op"] in ("connect", "disconnect"):
            if (g, p["from"][0]) in removed_t or (g, p["to"][0]) in removed_t:
                victim = p["from"][0] if (g, p["from"][0]) in removed_t else p["to"][0]
                conflicts.append({
                    "reason": "remove_vs_link (theirs removed endpoint)",
                    "ours": p,
                    "theirs": {"op": "remove_node", "graph": g, "id": victim},
                })
                conflicted_keys_o.add(_key_for(p))

    # Now drop conflicted patches from `merged`. We can't track which side a merged
    # patch came from after step 2 (po vs pt deduped), so any patch whose key matches
    # a conflict on either side is excluded.
    if conflicted_keys_o or conflicted_keys_t:
        all_conflicted = conflicted_keys_o | conflicted_keys_t
        merged = [p for p in merged if _key_for(p) not in all_conflicted]

    return sort_patches(merged), conflicts


# Apply-order ranks. Lower rank applies first. Patches at the same rank tie-break
# by `_key_for` to keep ordering deterministic.
#
# P2-A insertions:
#   - set_parent_class / interface ops run RIGHT AFTER add_variable so that
#     downstream ops resolve against the new class hierarchy.
#   - disconnect → set_node_meta → connect (variable rebind drops old links via
#     ReconstructNode; the new pin names only exist after rebind).
#   - remove_variable stays last so VariableGet/Set nodes keep a valid reference
#     until cpp's RemoveVariableGeneric auto-rebinds them to the inherited var.
_APPLY_ORDER = {
    "rename_variable": 0,  # rename first so later set_variable_default etc. uses the new name
    "add_variable": 0,
    "set_parent_class": 1,
    "add_interface": 2,
    "remove_interface": 2,
    "add_graph": 3,
    "add_widget": 4,
    "add_node": 5,
    "set_pos": 6,
    "set_default": 7,
    "set_default_object": 7,
    "set_default_text": 7,
    "set_pin_meta": 7,        # P2-B.2 — bundle with set_default*
    "set_variable_default": 8,
    "set_widget_property": 9,
    "set_widget_slot_property": 9,
    "disconnect": 10,         # before set_node_meta — clear old pin links
    "set_node_meta": 11,      # variable rebind / pin rename
    "connect": 12,            # after set_node_meta — links use new pin names
    "remove_node": 13,
    "remove_widget": 14,
    "remove_graph": 15,
    "remove_variable": 16,
}


def _sort_key(p):
    """Apply-order sort key. Tie-breaks by `_key_for` (string-cast for mixed-type tuples)."""
    k = _key_for(p)
    return (_APPLY_ORDER.get(p["op"], 99),) + tuple(
        f"{x:020d}" if isinstance(x, int) else str(x) for x in k
    )


def sort_patches(patches):
    """Return patches sorted in apply order. Pure function — does not mutate input.

    Used both by `merge_patches` and by callers that splice patches into the merged
    list after the fact (e.g. `resolve_with_policy`). Without this, conflict-derived
    patches could land out of order — a `set_pos` before its `add_node`, breaking apply.
    """
    return sorted(patches, key=_sort_key)
