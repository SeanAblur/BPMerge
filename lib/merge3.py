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


# Common-key conflict dispatch — `op` → conflict reason when `_patch_value`s differ.
# Ops not in this dict (connect / disconnect / remove_* / add_interface / remove_interface)
# dedup whenever keys match: same key on both sides = same intent, just include once.
_COMMON_KEY_CLASH_REASON = {
    "add_node":                  "add_id_collision",
    "set_pos":                   "pos_clash",
    "set_default":               "default_clash",
    "set_default_object":        "default_clash",
    "set_default_text":          "default_clash",
    "add_graph":                 "graph_kind_clash",
    "add_variable":              "var_type_clash",
    "rename_variable":           "var_rename_clash",
    "set_variable_default":      "var_default_clash",
    "add_widget":                "widget_class_clash",
    "set_widget_property":       "widget_prop_clash",
    "set_widget_slot_property":  "widget_prop_clash",
    "set_parent_class":          "parent_class_clash",
    "set_node_meta":             "node_meta_clash",
    "set_pin_meta":              "pin_meta_clash",
}

# Cross-pass: ops that touch a target node — flagged when the other side removes it.
_REMOVE_VS_MODIFY_OPS = frozenset({
    "set_pos", "set_default", "set_default_object", "set_default_text",
    "set_node_meta", "set_pin_meta",
})
_REMOVE_VS_LINK_OPS = frozenset({"connect", "disconnect"})


def _apply_cross_rename_rewrite(patches_o, patches_t):
    """Rewrite each side's variable references using the OTHER side's renames.
    git's rename-detection equivalent: if ours renames A→B, theirs's `Get(A)` is
    silently rebound to `Get(B)` before conflict scanning.
    """
    rename_map_o = {p["old"]: p["new"] for p in patches_o if p.get("op") == "rename_variable"}
    rename_map_t = {p["old"]: p["new"] for p in patches_t if p.get("op") == "rename_variable"}
    return (
        _apply_rename_rewrite(patches_o, rename_map_t),
        _apply_rename_rewrite(patches_t, rename_map_o),
    )


def _collect_semantic_conflicts(patches_o, patches_t):
    """remove_variable vs var-use detection (no auto-fix).
    Returns (conflicts, keys_o, keys_t) — keys_X are patch keys to exclude from `merged`.
    """
    removed_vars_o = {p["name"] for p in patches_o if p.get("op") == "remove_variable"}
    removed_vars_t = {p["name"] for p in patches_t if p.get("op") == "remove_variable"}

    sem_t = _detect_remove_var_vs_use(patches_t, removed_vars_o, "ours", "theirs")
    sem_o = _detect_remove_var_vs_use(patches_o, removed_vars_t, "theirs", "ours")

    keys_t = {_key_for(c["theirs"]) for c in sem_t
              if isinstance(c.get("theirs"), dict) and "op" in c["theirs"]}
    keys_o = {_key_for(c["ours"]) for c in sem_o
              if isinstance(c.get("ours"), dict) and "op" in c["ours"]}
    return sem_t + sem_o, keys_o, keys_t


def _index_by_key(patches):
    """Group patches by `_key_for` → list, preserving input order within each bucket."""
    by_key = {}
    for p in patches:
        by_key.setdefault(_key_for(p), []).append(p)
    return by_key


def _resolve_common_keys(by_key_o, by_key_t):
    """Reconcile keys present on both sides: dedup when equivalent, conflict when not.

    Uses `_COMMON_KEY_CLASH_REASON` so adding a new clash-capable op is a one-line
    table entry — no new if/elif branch.
    """
    merged = []
    conflicts = []
    for k in set(by_key_o) & set(by_key_t):
        po = by_key_o[k][0]
        pt = by_key_t[k][0]
        reason = _COMMON_KEY_CLASH_REASON.get(po["op"])
        if reason is None:
            # Dedup-only ops (connect/disconnect/remove_*/add_interface/remove_interface):
            # same key on both sides means same intent — include once.
            merged.append(po)
            continue
        if _patch_value(po) == _patch_value(pt):
            merged.append(po)
        else:
            conflicts.append({"reason": reason, "key": k, "ours": po, "theirs": pt})
    return merged, conflicts


def _check_remove_vs_op(p, removed_other, removed_side, op_side):
    """One-side check: is `p` modifying / linking a node the other side removed?

    Returns a conflict dict (or None). `removed_side`/`op_side` label which is "ours"
    vs "theirs" so the caller's dict gets the right keys for downstream HTML diff.
    """
    op = p["op"]
    g = p.get("graph", "")
    if op in _REMOVE_VS_MODIFY_OPS and (g, p["id"]) in removed_other:
        return {
            "reason": f"remove_vs_modify ({removed_side} removed, {op_side} modified)",
            op_side: p,
            removed_side: {"op": "remove_node", "graph": g, "id": p["id"]},
        }
    if op in _REMOVE_VS_LINK_OPS:
        from_hit = (g, p["from"][0]) in removed_other
        to_hit = (g, p["to"][0]) in removed_other
        if from_hit or to_hit:
            victim = p["from"][0] if from_hit else p["to"][0]
            return {
                "reason": f"remove_vs_link ({removed_side} removed endpoint)",
                op_side: p,
                removed_side: {"op": "remove_node", "graph": g, "id": victim},
            }
    return None


def _detect_remove_vs_cross(patches_o, patches_t):
    """Find remove_vs_modify / remove_vs_link conflicts across both sides.

    Returns (conflicts, keys_o, keys_t). keys_X are the side-specific patch keys
    that must be dropped from `merged` so apply doesn't reference removed nodes.
    """
    removed_o = {(p.get("graph", ""), p["id"]) for p in patches_o if p["op"] == "remove_node"}
    removed_t = {(p.get("graph", ""), p["id"]) for p in patches_t if p["op"] == "remove_node"}

    conflicts = []
    keys_o = set()
    keys_t = set()

    for p in patches_t:
        c = _check_remove_vs_op(p, removed_o, "ours", "theirs")
        if c:
            conflicts.append(c)
            keys_t.add(_key_for(p))

    for p in patches_o:
        c = _check_remove_vs_op(p, removed_t, "theirs", "ours")
        if c:
            conflicts.append(c)
            keys_o.add(_key_for(p))

    return conflicts, keys_o, keys_t


def merge_patches(patches_o, patches_t):
    """3-way merge result: (merged_patches, conflicts).

    Each conflict: {"reason": "...", "ours": <patch>, "theirs": <patch>}

    Pipeline:
      1. Cross-rename rewrite — git-style rename detection on variable refs.
      2. Semantic conflicts — remove_variable vs var-use (no auto-fix).
      3. Common-key reconcile — dedup or conflict per `_COMMON_KEY_CLASH_REASON`.
      4. Include one-sided patches (the other key set didn't touch them).
      5. Cross-pass remove_vs_modify / remove_vs_link.
      6. Drop conflicted patch keys from `merged` so apply doesn't reference
         nodes the other side removed.
    """
    patches_o, patches_t = _apply_cross_rename_rewrite(patches_o, patches_t)

    sem_conflicts, sem_keys_o, sem_keys_t = _collect_semantic_conflicts(patches_o, patches_t)

    by_key_o = _index_by_key(patches_o)
    by_key_t = _index_by_key(patches_t)
    common_keys = set(by_key_o) & set(by_key_t)

    merged, key_conflicts = _resolve_common_keys(by_key_o, by_key_t)

    # Include one-sided patches as-is — these are non-overlapping changes.
    for k, plist in by_key_o.items():
        if k not in common_keys:
            merged.extend(plist)
    for k, plist in by_key_t.items():
        if k not in common_keys:
            merged.extend(plist)

    cross_conflicts, cross_keys_o, cross_keys_t = _detect_remove_vs_cross(patches_o, patches_t)

    # Conflicted patches must NOT remain in `merged` — apply would otherwise reference
    # nodes the other side removed (verify failure on set_pos against a gone node, etc.).
    # Step 4 collapses po/pt into one entry so we can't tell sides apart anymore; drop
    # by key regardless of source.
    all_conflicted = sem_keys_o | sem_keys_t | cross_keys_o | cross_keys_t
    if all_conflicted:
        merged = [p for p in merged if _key_for(p) not in all_conflicted]

    return sort_patches(merged), sem_conflicts + key_conflicts + cross_conflicts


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
