"""IR v2 diff — per-graph patch op sequence."""


def _diff_one_graph(graph_name, base_g, after_g):
    base_nodes = base_g.get("nodes", {})
    after_nodes = after_g.get("nodes", {})

    base_ids = set(base_nodes)
    after_ids = set(after_nodes)
    added = after_ids - base_ids
    removed = base_ids - after_ids
    common = base_ids & after_ids

    add_patches = []
    pos_patches = []
    default_patches = []

    for nid in sorted(added):
        n = after_nodes[nid]
        add_patches.append({
            "op": "add_node", "graph": graph_name,
            "id": nid, "class": n["class"],
            "pos": list(n["pos"]), "meta": dict(n["meta"]),
        })
        for pname, p in sorted(n["pins"].items()):
            if p.get("default", ""):
                default_patches.append({
                    "op": "set_default", "graph": graph_name,
                    "id": nid, "pin": pname, "value": p["default"],
                })
            if p.get("default_text", ""):
                default_patches.append({
                    "op": "set_default_text", "graph": graph_name,
                    "id": nid, "pin": pname, "text": p["default_text"],
                })
            if p.get("default_object", ""):
                default_patches.append({
                    "op": "set_default_object", "graph": graph_name,
                    "id": nid, "pin": pname, "object_path": p["default_object"],
                })

    for nid in sorted(common):
        bn = base_nodes[nid]
        an = after_nodes[nid]
        if list(bn["pos"]) != list(an["pos"]):
            pos_patches.append({"op": "set_pos", "graph": graph_name, "id": nid, "pos": list(an["pos"])})
        for pname, ap in sorted(an["pins"].items()):
            bpin = bn["pins"].get(pname)
            if not bpin:
                continue
            if bpin.get("default", "") != ap.get("default", ""):
                default_patches.append({
                    "op": "set_default", "graph": graph_name,
                    "id": nid, "pin": pname, "value": ap.get("default", ""),
                })
            if bpin.get("default_text", "") != ap.get("default_text", ""):
                default_patches.append({
                    "op": "set_default_text", "graph": graph_name,
                    "id": nid, "pin": pname, "text": ap.get("default_text", ""),
                })
            if bpin.get("default_object", "") != ap.get("default_object", ""):
                default_patches.append({
                    "op": "set_default_object", "graph": graph_name,
                    "id": nid, "pin": pname, "object_path": ap.get("default_object", ""),
                })

    def link_key(L):
        # Include from_idx — links with different multi-link fan-out order are different keys (risk #4).
        return (tuple(L["from"]), L.get("from_idx", 0), tuple(L["to"]))

    base_links = {link_key(L) for L in base_g.get("links", [])}
    after_links = {link_key(L) for L in after_g.get("links", [])}
    new_links = after_links - base_links
    gone_links = base_links - after_links

    # Carry from_idx in the patch payload — preserves multi-link fan-out determinism.
    connect_patches = [
        {"op": "connect", "graph": graph_name, "from": list(f), "from_idx": idx, "to": list(t)}
        for (f, idx, t) in sorted(new_links)
    ]
    disconnect_patches = []
    for (f, idx, t) in sorted(gone_links):
        if f[0] in removed or t[0] in removed:
            continue
        disconnect_patches.append({
            "op": "disconnect", "graph": graph_name, "from": list(f), "from_idx": idx, "to": list(t),
        })

    remove_patches = [
        {"op": "remove_node", "graph": graph_name, "id": nid}
        for nid in sorted(removed)
    ]

    return (
        add_patches + pos_patches + default_patches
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


def _diff_widgets(base_widgets, after_widgets):
    """Widgets-area diff → add_widget / remove_widget / set_widget_property / set_widget_slot_property."""
    adds = []
    removes = []
    sets = []
    common = set(base_widgets) & set(after_widgets)
    only_after = set(after_widgets) - set(base_widgets)
    only_base = set(base_widgets) - set(after_widgets)

    for wname in sorted(only_after):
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
    """Compare two v3 IRs → patch list (graph add/remove + nodes/links + variables)."""
    base_graphs = base_ir.get("graphs", {})
    after_graphs = after_ir.get("graphs", {})

    add_graphs_patches = []
    remove_graphs_patches = []
    add_all, pos_all, default_all, conn_all, disc_all, rem_all = [], [], [], [], [], []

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

    var_adds, var_sets, var_removes = _diff_variables(
        base_ir.get("variables", {}), after_ir.get("variables", {})
    )
    widget_adds, widget_sets, widget_removes = _diff_widgets(
        base_ir.get("widgets", {}), after_ir.get("widgets", {})
    )

    # Apply order:
    # 1. add_variable
    # 2. add_graph (function/macro new graphs — Entry/Result auto-created)
    # 3. add_node (each graph's added nodes)
    # 4. set_pos / set_default
    # 5. set_variable_default
    # 6. connect / disconnect
    # 7. remove_node
    # 8. remove_graph (graph itself removed — last)
    # 9. remove_variable
    return (
        var_adds
        + add_graphs_patches
        + widget_adds       # widget add — before set_widget_property
        + add_all
        + pos_all
        + default_all
        + var_sets
        + widget_sets
        + conn_all
        + disc_all
        + rem_all
        + widget_removes    # widget remove — after set_widget_property
        + remove_graphs_patches
        + var_removes
    )


def patches_to_json(patches, *, indent=2):
    import json
    return json.dumps(patches, indent=indent, sort_keys=True, ensure_ascii=False)
