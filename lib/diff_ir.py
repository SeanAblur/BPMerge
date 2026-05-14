"""IR v5 diff — per-graph patch op sequence."""


def _node_guid_rewrite(base_g, after_g):
    """P2-C: when base and after share a NodeGuid under different ids, rewrite
    after's id to match base's. The duplicate_asset / re-paste workflow keeps
    NodeGuid stable but regenerates the auto-incremented suffix in node names,
    which would otherwise show up in diff as remove_node + add_node.

    Returns a new after_g dict with nodes (and links inside this graph) re-keyed.
    Does not mutate the original argument.
    """
    base_by_guid = {}
    for nid, n in base_g.get("nodes", {}).items():
        g = n.get("guid")
        if g:
            base_by_guid[g] = nid

    rename = {}  # after_id -> base_id when guids match and ids differ
    for nid, n in after_g.get("nodes", {}).items():
        g = n.get("guid")
        if not g:
            continue
        target = base_by_guid.get(g)
        if target and target != nid and target not in after_g.get("nodes", {}):
            rename[nid] = target

    if not rename:
        return after_g

    new_nodes = {}
    for nid, n in after_g.get("nodes", {}).items():
        new_nodes[rename.get(nid, nid)] = n
    new_links = []
    for L in after_g.get("links", []):
        f0 = rename.get(L["from"][0], L["from"][0])
        t0 = rename.get(L["to"][0],   L["to"][0])
        nl = dict(L)
        nl["from"] = [f0, L["from"][1]]
        nl["to"]   = [t0, L["to"][1]]
        new_links.append(nl)
    out = dict(after_g)
    out["nodes"] = new_nodes
    out["links"] = new_links
    return out


# Node meta keys whose change is expressible as a `set_node_meta` patch.
# The cpp side currently only supports rebind for K2Node_VariableGet/Set
# (SetVariableNodeReference). Other classes' meta drift is left as silent
# (the apply layer raises UnsupportedOp to be soft-skipped, which is fine —
# we'd rather miss a non-critical meta update than corrupt the BP).
_REBINDABLE_META_KEYS_BY_CLASS = {
    # NOTE: variable_class intentionally NOT a rebindable key — diffing it triggers
    # set_node_meta on every BP-internal VariableGet/Set in real BPs (which have
    # the field newly populated post-IR-v5), and that flood hits the apply layer's
    # ReconstructNode path on nodes that were perfectly valid, leaving them in
    # broken state. variable_class is consumed only by add_node dispatch.
    "K2Node_VariableGet": ("variable",),
    "K2Node_VariableSet": ("variable",),
    # P2-Z: same-ID CallFunction nodes whose underlying UFunction was reassigned.
    # The cpp `SetCallFunctionReference` does a full pin reset (BreakAllPinLinks
    # + Pins.Empty + AllocateDefaultPins) so the new signature replaces the old
    # without orphaning legacy pins.
    "K2Node_CallFunction":                            ("function",),
    "K2Node_CallArrayFunction":                       ("function",),
    "K2Node_CallMaterialParameterCollectionFunction": ("function",),
    "K2Node_CommutativeAssociativeBinaryOperator":    ("function",),
    "K2Node_CallParentFunction":                      ("function",),
    "K2Node_Message":                                 ("function",),
}


def _diff_class_settings(base_cs, after_cs):
    """class_settings → set_parent_class / add_interface / remove_interface ops.

    Empty parent_class on either side is treated as 'no change' rather than a
    forced reset (some legacy IR JSON drops the field).
    """
    patches = []
    bp_parent = (base_cs or {}).get("parent_class", "")
    ap_parent = (after_cs or {}).get("parent_class", "")
    if bp_parent and ap_parent and bp_parent != ap_parent:
        patches.append({"op": "set_parent_class", "parent_class": ap_parent})
    elif not bp_parent and ap_parent:
        # base has no parent_class (legacy v4 read) — emit only if after is set.
        patches.append({"op": "set_parent_class", "parent_class": ap_parent})

    base_ifaces = set((base_cs or {}).get("interfaces", []))
    after_ifaces = set((after_cs or {}).get("interfaces", []))
    for added in sorted(after_ifaces - base_ifaces):
        patches.append({"op": "add_interface", "interface": added})
    for removed in sorted(base_ifaces - after_ifaces):
        patches.append({"op": "remove_interface", "interface": removed})

    return patches


def _initial_pin_default_patches(graph_name, node_id, pin_name, pin):
    """For a NEWLY-added node, emit set_default* patches for any non-empty default.
    Default-empty fields are skipped (the apply layer's AllocateDefaultPins handles them).
    """
    patches = []
    if pin.get("default", ""):
        patches.append({"op": "set_default", "graph": graph_name,
                        "id": node_id, "pin": pin_name, "value": pin["default"]})
    if pin.get("default_text", ""):
        patches.append({"op": "set_default_text", "graph": graph_name,
                        "id": node_id, "pin": pin_name, "text": pin["default_text"]})
    if pin.get("default_object", ""):
        patches.append({"op": "set_default_object", "graph": graph_name,
                        "id": node_id, "pin": pin_name, "object_path": pin["default_object"]})
    return patches


def _changed_pin_default_patches(graph_name, node_id, pin_name, base_pin, after_pin):
    """For a node present on both sides, emit set_default* patches only for pin
    default fields that actually changed. Empty-to-empty comparisons are no-ops.
    """
    patches = []
    if base_pin.get("default", "") != after_pin.get("default", ""):
        patches.append({"op": "set_default", "graph": graph_name,
                        "id": node_id, "pin": pin_name, "value": after_pin.get("default", "")})
    if base_pin.get("default_text", "") != after_pin.get("default_text", ""):
        patches.append({"op": "set_default_text", "graph": graph_name,
                        "id": node_id, "pin": pin_name, "text": after_pin.get("default_text", "")})
    if base_pin.get("default_object", "") != after_pin.get("default_object", ""):
        patches.append({"op": "set_default_object", "graph": graph_name,
                        "id": node_id, "pin": pin_name,
                        "object_path": after_pin.get("default_object", "")})
    return patches


def _pin_meta_patch(graph_name, node_id, pin_name, base_pin, after_pin):
    """P2-B.2: emit a single consolidated set_pin_meta patch per pin when any
    visual attribute (advanced/hidden/orphaned/friendly_name) changed. Returns
    None when nothing changed — caller appends only on truthy.

    Defaults (False / "") are reflected as explicit fields so the apply layer
    can clear them, not just set them.
    """
    changed = {}
    for key in ("advanced", "hidden", "orphaned"):
        if bool(base_pin.get(key, False)) != bool(after_pin.get(key, False)):
            changed[key] = bool(after_pin.get(key, False))
    if base_pin.get("friendly_name", "") != after_pin.get("friendly_name", ""):
        changed["friendly_name"] = after_pin.get("friendly_name", "")
    if not changed:
        return None
    return {"op": "set_pin_meta", "graph": graph_name,
            "id": node_id, "pin": pin_name, "fields": changed}


def _node_meta_rebind_patch(graph_name, node_id, cls, base_meta, after_meta):
    """Emit set_node_meta only for the keys the apply layer can act on
    (_REBINDABLE_META_KEYS_BY_CLASS). Other meta drift is silently ignored —
    we'd rather miss a non-critical update than corrupt the BP.

    Returns None when no rebindable key changed.
    """
    rebindable = _REBINDABLE_META_KEYS_BY_CLASS.get(cls, ())
    if not rebindable:
        return None
    changed = {k: after_meta[k] for k in rebindable
               if k in after_meta and base_meta.get(k) != after_meta[k]}
    if not changed:
        return None
    return {"op": "set_node_meta", "graph": graph_name,
            "id": node_id, "class": cls, "meta": changed}


def _diff_added_nodes(graph_name, after_nodes, added_ids):
    """For each newly-added node id, emit add_node + non-empty pin defaults."""
    add_patches = []
    default_patches = []
    for node_id in sorted(added_ids):
        node = after_nodes[node_id]
        add_patches.append({
            "op": "add_node", "graph": graph_name,
            "id": node_id, "class": node["class"],
            "pos": list(node["pos"]), "meta": dict(node["meta"]),
        })
        for pin_name, pin in sorted(node["pins"].items()):
            default_patches.extend(
                _initial_pin_default_patches(graph_name, node_id, pin_name, pin)
            )
    return add_patches, default_patches


def _diff_common_nodes(graph_name, base_nodes, after_nodes, common_ids):
    """For nodes present on both sides, emit set_pos / set_node_meta / pin default*
    / set_pin_meta only for the things that changed. Class is treated as immutable:
    a class change isn't expressible as a patch op, so meta diff is skipped when
    base.class != after.class (the node still gets through unchanged by intent).
    """
    pos_patches = []
    default_patches = []
    meta_patches = []
    pin_meta_patches = []
    for node_id in sorted(common_ids):
        base_node = base_nodes[node_id]
        after_node = after_nodes[node_id]

        if list(base_node["pos"]) != list(after_node["pos"]):
            pos_patches.append({"op": "set_pos", "graph": graph_name,
                                "id": node_id, "pos": list(after_node["pos"])})

        if base_node.get("class") == after_node.get("class"):
            meta_patch = _node_meta_rebind_patch(
                graph_name, node_id, after_node["class"],
                base_node.get("meta", {}) or {},
                after_node.get("meta", {}) or {},
            )
            if meta_patch is not None:
                meta_patches.append(meta_patch)

        for pin_name, after_pin in sorted(after_node["pins"].items()):
            base_pin = base_node["pins"].get(pin_name)
            if not base_pin:
                continue
            default_patches.extend(
                _changed_pin_default_patches(
                    graph_name, node_id, pin_name, base_pin, after_pin,
                )
            )
            pm = _pin_meta_patch(graph_name, node_id, pin_name, base_pin, after_pin)
            if pm is not None:
                pin_meta_patches.append(pm)

    return pos_patches, default_patches, meta_patches, pin_meta_patches


def _link_key(link):
    # Include from_idx — multi-link fan-out with different order is a distinct key
    # so connect/disconnect doesn't lose execution-order semantics.
    return (tuple(link["from"]), link.get("from_idx", 0), tuple(link["to"]))


def _diff_links(graph_name, base_g, after_g, removed_node_ids):
    """Symmetric-difference the link sets; suppress disconnect when either endpoint
    is already going away as a remove_node (the link disappears for free)."""
    base_links = {_link_key(L) for L in base_g.get("links", [])}
    after_links = {_link_key(L) for L in after_g.get("links", [])}

    connect_patches = [
        {"op": "connect", "graph": graph_name,
         "from": list(f), "from_idx": idx, "to": list(t)}
        for (f, idx, t) in sorted(after_links - base_links)
    ]
    disconnect_patches = []
    for (f, idx, t) in sorted(base_links - after_links):
        if f[0] in removed_node_ids or t[0] in removed_node_ids:
            continue
        disconnect_patches.append({
            "op": "disconnect", "graph": graph_name,
            "from": list(f), "from_idx": idx, "to": list(t),
        })
    return connect_patches, disconnect_patches


def _diff_one_graph(graph_name, base_g, after_g):
    # P2-C: rewrite after's node ids to match base when NodeGuid matches.
    after_g = _node_guid_rewrite(base_g, after_g)
    base_nodes = base_g.get("nodes", {})
    after_nodes = after_g.get("nodes", {})

    base_ids = set(base_nodes)
    after_ids = set(after_nodes)
    added = after_ids - base_ids
    removed = base_ids - after_ids
    common = base_ids & after_ids

    add_patches, added_default_patches = _diff_added_nodes(
        graph_name, after_nodes, added,
    )
    pos_patches, changed_default_patches, meta_patches, pin_meta_patches = (
        _diff_common_nodes(graph_name, base_nodes, after_nodes, common)
    )
    connect_patches, disconnect_patches = _diff_links(
        graph_name, base_g, after_g, removed,
    )
    remove_patches = [
        {"op": "remove_node", "graph": graph_name, "id": nid}
        for nid in sorted(removed)
    ]

    return (
        add_patches
        + pos_patches
        + added_default_patches + changed_default_patches
        + pin_meta_patches
        + meta_patches
        + connect_patches + disconnect_patches + remove_patches
    )


def _diff_variables(base_vars, after_vars):
    """Variables-area diff → patch list (add_variable / remove_variable / set_variable_default / rename_variable).

    Rename detection: same VarGuid with a different name = rename. Deterministic, no AI.
    """
    # GUID-based rename matching — when the same guid in base appears under a different name in after.
    base_by_guid = {v["guid"]: name for name, v in base_vars.items() if "guid" in v}
    after_by_guid = {v["guid"]: name for name, v in after_vars.items() if "guid" in v}
    rename_map = {}  # base_name → after_name (rename)
    for guid, base_name in base_by_guid.items():
        after_name = after_by_guid.get(guid)
        if after_name and after_name != base_name:
            rename_map[base_name] = after_name

    base_keys = set(base_vars.keys())
    after_keys = set(after_vars.keys())
    # Exclude rename targets (base old name) from removed; exclude after new names from added.
    rename_old = set(rename_map.keys())
    rename_new = set(rename_map.values())
    added = (after_keys - base_keys) - rename_new
    removed = (base_keys - after_keys) - rename_old
    common = base_keys & after_keys

    adds = []
    removes = []
    sets = []

    for name in sorted(added):
        v = after_vars[name]
        adds.append({
            "op": "add_variable",
            "name": name,
            "category": v["category"],
            "subobject": v["subobject"],
            "default": v["default"],
        })

    for name in sorted(common):
        bv, av = base_vars[name], after_vars[name]
        # IR v3 has no patch op for type changes (rare). Warn when category/subobject differ.
        if bv["category"] != av["category"] or bv["subobject"] != av["subobject"]:
            # Express type change as remove + add (when the user explicitly opts in).
            removes.append({"op": "remove_variable", "name": name})
            adds.append({
                "op": "add_variable", "name": name,
                "category": av["category"], "subobject": av["subobject"], "default": av["default"],
            })
            continue
        if bv["default"] != av["default"]:
            sets.append({
                "op": "set_variable_default",
                "name": name,
                "default": av["default"],
            })

    for name in sorted(removed):
        removes.append({"op": "remove_variable", "name": name})

    # Rename op — base + same GUID under a different name.
    renames = []
    for old_name, new_name in sorted(rename_map.items()):
        renames.append({"op": "rename_variable", "old": old_name, "new": new_name})
        # If the default also changed during the rename, emit set_variable_default.
        bv = base_vars[old_name]
        av = after_vars[new_name]
        if bv.get("default", "") != av.get("default", ""):
            sets.append({
                "op": "set_variable_default",
                "name": new_name,
                "default": av.get("default", ""),
            })

    return adds + renames, sets, removes


# Default nodes auto-created by add_graph (function graph Entry/Result) — excluded from diff add_node.
_AUTO_NODES_PER_KIND = {
    "function": {"K2Node_FunctionEntry", "K2Node_FunctionResult"},
    "macro": {"K2Node_Tunnel"},  # unverified
    # Delegate signature graphs also auto-create entry/result.
    "delegate": {"K2Node_FunctionEntry", "K2Node_FunctionResult"},
}


def _topo_sort_widget_adds(only_after, after_widgets):
    """Order new-widget names so parents land before children.

    Lexicographic add order produces 'AdultVerifyCTA' before 'AssetScrollBox',
    which fails at apply time because AddWidget can't find a parent that
    hasn't been added yet. Walk the parent chain via DFS — any parent that's
    also being added gets visited first. Parents already in base (i.e. not
    in `only_after`) need no ordering.
    """
    visited = set()
    order = []

    def visit(name):
        if name in visited or name not in only_after:
            return
        visited.add(name)
        parent = after_widgets[name].get("parent", "")
        if parent and parent in only_after:
            visit(parent)
        order.append(name)

    for name in sorted(only_after):
        visit(name)
    return order


def _diff_widgets(base_widgets, after_widgets):
    """Widgets-area diff → add_widget / remove_widget / set_widget_property / set_widget_slot_property."""
    adds = []
    removes = []
    sets = []
    common = set(base_widgets) & set(after_widgets)
    only_after = set(after_widgets) - set(base_widgets)
    only_base = set(base_widgets) - set(after_widgets)

    add_order = _topo_sort_widget_adds(only_after, after_widgets)
    for wname in add_order:
        w = after_widgets[wname]
        adds.append({
            "op": "add_widget",
            "name": wname,
            "class": w["class"],
            "parent": w.get("parent", ""),
        })
        # Patches for the new widget's non-default properties.
        for pname, pval in sorted(w.get("props", {}).items()):
            sets.append({
                "op": "set_widget_property", "widget": wname,
                "property": pname, "value": pval,
            })
        for pname, pval in sorted(w.get("slot_props", {}).items()):
            sets.append({
                "op": "set_widget_slot_property", "widget": wname,
                "property": pname, "value": pval,
            })

    for wname in sorted(only_base):
        removes.append({"op": "remove_widget", "name": wname})

    for wname in sorted(common):
        bw = base_widgets[wname]
        aw = after_widgets[wname]
        # Widget instance properties.
        b_props = bw.get("props", {})
        a_props = aw.get("props", {})
        for pname in sorted(set(a_props) | set(b_props)):
            if a_props.get(pname) != b_props.get(pname):
                if pname in a_props:
                    sets.append({
                        "op": "set_widget_property",
                        "widget": wname,
                        "property": pname,
                        "value": a_props[pname],
                    })
                # Property removed (restored to default) — unsupported, ignore.
        # Slot properties.
        b_slot = bw.get("slot_props", {})
        a_slot = aw.get("slot_props", {})
        for pname in sorted(set(a_slot) | set(b_slot)):
            if a_slot.get(pname) != b_slot.get(pname):
                if pname in a_slot:
                    sets.append({
                        "op": "set_widget_slot_property",
                        "widget": wname,
                        "property": pname,
                        "value": a_slot[pname],
                    })
    return adds, sets, removes


def diff_ir(base_ir, after_ir):
    """Compare two v5 IRs → patch list (class_settings + graphs + nodes/links + variables)."""
    base_graphs = base_ir.get("graphs", {})
    after_graphs = after_ir.get("graphs", {})

    class_patches = _diff_class_settings(
        base_ir.get("class_settings", {}), after_ir.get("class_settings", {})
    )

    add_graphs_patches = []
    remove_graphs_patches = []
    add_all, pos_all, default_all, conn_all, disc_all, rem_all = [], [], [], [], [], []
    meta_all = []

    for gname in sorted(set(base_graphs) | set(after_graphs)):
        in_base = gname in base_graphs
        in_after = gname in after_graphs

        if not in_base and in_after:
            ag = after_graphs[gname]
            kind = ag.get("kind", "function")
            add_graphs_patches.append({
                "op": "add_graph", "graph": gname, "kind": kind,
            })
            # Emit add_node for the graph's nodes too — except default Entry/Result.
            auto_nodes = _AUTO_NODES_PER_KIND.get(kind, set())
            empty_base = {"nodes": {}, "links": []}
            sub = _diff_one_graph(gname, empty_base, ag)
            for p in sub:
                op = p["op"]
                if op == "add_node" and p["class"] in auto_nodes:
                    continue  # auto-created by add_graph
                if op == "add_node": add_all.append(p)
                elif op == "set_pos": pos_all.append(p)
                elif op in ("set_default", "set_default_object", "set_default_text"):
                    default_all.append(p)
                elif op == "connect": conn_all.append(p)
                elif op == "set_node_meta": meta_all.append(p)
                elif op == "set_pin_meta": default_all.append(p)
            continue

        if in_base and not in_after:
            remove_graphs_patches.append({"op": "remove_graph", "graph": gname})
            # Removing the graph itself auto-cleans inner nodes/links — no remove_node patches.
            continue

        # Existing graph — node-level diff as usual.
        bg = base_graphs[gname]
        ag = after_graphs[gname]
        sub = _diff_one_graph(gname, bg, ag)
        for p in sub:
            op = p["op"]
            if op == "add_node": add_all.append(p)
            elif op == "set_pos": pos_all.append(p)
            elif op in ("set_default", "set_default_object", "set_default_text"):
                default_all.append(p)
            elif op == "connect": conn_all.append(p)
            elif op == "disconnect": disc_all.append(p)
            elif op == "remove_node": rem_all.append(p)
            elif op == "set_node_meta": meta_all.append(p)
            elif op == "set_pin_meta": default_all.append(p)  # apply with set_default* batch

    var_adds, var_sets, var_removes = _diff_variables(
        base_ir.get("variables", {}), after_ir.get("variables", {})
    )
    widget_adds, widget_sets, widget_removes = _diff_widgets(
        base_ir.get("widgets", {}), after_ir.get("widgets", {})
    )

    # Apply order (P2-A):
    # 1.  add_variable                — new variables in place before any reference rewrites
    # 2.  set_parent_class            — reparent FIRST so inherited variables become resolvable
    # 3.  add_interface / remove_interface
    # 4.  add_graph                   — function/macro new graphs (Entry/Result auto-created)
    # 5.  add_widget                  — widget tree before properties
    # 6.  add_node                    — new K2Nodes in existing or new graphs
    # 7.  set_pos / set_default*
    # 8.  set_variable_default / widget_set
    # 9.  disconnect                  — clear old connections (referencing old pin names)
    # 10. set_node_meta               — variable rebind / pin rename. ReconstructNode drops
    #                                   any links the apply layer didn't disconnect explicitly,
    #                                   so order: disconnect → set_node_meta → connect.
    # 11. connect                     — re-link using the new pin names
    # 12. remove_node
    # 13. widget_removes
    # 14. remove_graph
    # 15. remove_variable             — LAST. By now, variable nodes referencing the about-to-be-
    #                                   removed local var have already been rebound to the inherited
    #                                   variable, so removing the local var is harmless.
    return (
        var_adds
        + class_patches            # set_parent_class / interface ops
        + add_graphs_patches
        + widget_adds
        + add_all
        + pos_all
        + default_all
        + var_sets
        + widget_sets
        + disc_all                 # disconnect FIRST
        + meta_all                 # then rebind nodes
        + conn_all                 # then connect with new pin names
        + rem_all
        + widget_removes
        + remove_graphs_patches
        + var_removes
    )


def patches_to_json(patches, *, indent=2):
    import json
    return json.dumps(patches, indent=indent, sort_keys=True, ensure_ascii=False)
