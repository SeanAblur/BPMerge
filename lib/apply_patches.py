"""
Apply a patch op sequence to a BP (v2, multi-graph).

Each patch carries a `graph` field — the target graph name, passed to the cpp
primitive's GraphName argument.
"""
import unreal


S = unreal.BPGraphSurgery


class UnsupportedOp(RuntimeError):
    pass


def apply_patches(blueprint, patches):
    """Apply v2 patches. Returns id_map (IR node_id → actual graph name).
    Multi-graph: id_map keys are (graph, id) tuples.

    Idempotent: add_node / add_variable / add_graph / add_widget that already exist
    in base are skipped. Applying the same patch list twice produces an unchanged
    IR (V7 guarantee).

    Optimization: when 2+ add_variable ops are present, switch to deferred mode
    for batched processing.
    """
    # Pre-snapshot of the IR for idempotent skip.
    from .extract_ir import extract_ir
    pre_ir = extract_ir(blueprint)
    existing_nodes = set()
    for g, gd in pre_ir.get("graphs", {}).items():
        for nid in gd.get("nodes", {}):
            existing_nodes.add((g, nid))
    existing_vars = set(pre_ir.get("variables", {}).keys())
    existing_graphs = set(pre_ir.get("graphs", {}).keys())
    existing_widgets = set(pre_ir.get("widgets", {}).keys())

    add_var_count = sum(1 for p in patches
                        if p["op"] == "add_variable" and p["name"] not in existing_vars)
    use_deferred = add_var_count >= 2

    # P2-A: detect class-shape changes that require an end-of-sequence compile.
    # SetBlueprintParentClass intentionally skips the immediate compile to avoid
    # collapsing VariableGet/Set nodes mid-sequence; we recover compilation here.
    has_class_shape_change = any(
        p.get("op") in ("set_parent_class", "set_node_meta",
                        "add_interface", "remove_interface")
        for p in patches
    )

    id_map = {}
    deferred_added = 0  # number of add_variable ops actually deferred (skips excluded)
    for i, p in enumerate(patches):
        if "op" not in p:
            unreal.log_error(f"apply_patches op#{i} missing 'op' key: {p}")
            continue
        op = p["op"]
        # Idempotent skip — add ops already applied. existing_* is updated during the
        # loop so duplicate adds within the same patch list are also caught.
        if op == "add_node":
            key = (p.get("graph", ""), p.get("id", ""))
            if key in existing_nodes:
                continue
            existing_nodes.add(key)
        elif op == "add_variable":
            if p.get("name", "") in existing_vars:
                continue
            existing_vars.add(p["name"])
            deferred_added += 1 if use_deferred else 0
        elif op == "add_graph":
            if p.get("graph", "") in existing_graphs:
                continue
            existing_graphs.add(p["graph"])
        elif op == "add_widget":
            if p.get("name", "") in existing_widgets:
                continue
            existing_widgets.add(p["name"])
        try:
            _apply_one(blueprint, p, id_map, use_deferred=use_deferred)
        except UnsupportedOp as e:
            # Soft-skip: known unsupported op (e.g. K2Node class missing from the dispatch
            # table or missing meta). Warn and continue so the rest of the merge applies —
            # the result will be missing whatever this op would have changed.
            unreal.log_warning(f"[apply] skip op#{i} {p.get('op')} ({p.get('class', '?')}): {e}")
        except Exception as e:
            unreal.log_error(f"apply_patches op#{i} ({p.get('op')}) failed: {e!r} patch={p}")
            raise

    if use_deferred and deferred_added > 0:
        # Compile + CDO sync only when deferred adds actually happened (avoid spurious compile).
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
        S.sync_variable_defaults_to_cdo(blueprint)
    elif has_class_shape_change:
        # set_parent_class / set_node_meta sequence completed — finalize the BP
        # state in one compile so structural validations run against the
        # consistent end state, not intermediate ones.
        unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)

    return id_map


def _resolve(id_map, graph, ir_id):
    return id_map.get((graph, ir_id), ir_id)


def _apply_one(bp, p, id_map, use_deferred=False):
    op = p["op"]
    graph = p.get("graph", "")

    if op == "add_node":
        actual = _add_node_dispatch(bp, graph, p["class"], p.get("meta", {}), p["pos"])
        id_map[(graph, p["id"])] = actual
        return

    if op == "set_pos":
        S.set_node_pos(bp, graph, _resolve(id_map, graph, p["id"]),
                       int(p["pos"][0]), int(p["pos"][1]))
        return

    if op == "set_default":
        S.set_pin_default(bp, graph, _resolve(id_map, graph, p["id"]),
                          unreal.Name(p["pin"]), str(p["value"]))
        return

    if op == "set_default_object":
        S.set_pin_default_object(bp, graph, _resolve(id_map, graph, p["id"]),
                                 unreal.Name(p["pin"]), str(p["object_path"]))
        return

    if op == "set_default_text":
        S.set_pin_default_text(bp, graph, _resolve(id_map, graph, p["id"]),
                               unreal.Name(p["pin"]), str(p["text"]))
        return

    if op == "connect":
        S.connect_pins(
            bp, graph,
            _resolve(id_map, graph, p["from"][0]), unreal.Name(p["from"][1]),
            _resolve(id_map, graph, p["to"][0]), unreal.Name(p["to"][1]),
        )
        return

    if op == "disconnect":
        S.disconnect_pins(
            bp, graph,
            _resolve(id_map, graph, p["from"][0]), unreal.Name(p["from"][1]),
            _resolve(id_map, graph, p["to"][0]), unreal.Name(p["to"][1]),
        )
        return

    if op == "remove_node":
        actual = _resolve(id_map, graph, p["id"])
        S.remove_node(bp, graph, actual)
        if (graph, p["id"]) in id_map:
            del id_map[(graph, p["id"])]
        return

    # ---- P2-A: class settings + node meta rebind ----
    if op == "set_parent_class":
        if not S.set_blueprint_parent_class(bp, str(p["parent_class"])):
            raise UnsupportedOp(f"set_parent_class failed for {p['parent_class']!r}")
        return

    if op == "add_interface":
        if not S.add_blueprint_interface(bp, str(p["interface"])):
            raise UnsupportedOp(f"add_interface failed for {p['interface']!r}")
        return

    if op == "remove_interface":
        if not S.remove_blueprint_interface(bp, str(p["interface"])):
            raise UnsupportedOp(f"remove_interface failed for {p['interface']!r}")
        return

    if op == "set_node_meta":
        # Currently only variable rebind (K2Node_VariableGet/Set) is supported.
        cls = p.get("class", "")
        meta = p.get("meta", {}) or {}
        actual = _resolve(id_map, graph, p["id"])
        if cls in ("K2Node_VariableGet", "K2Node_VariableSet") and "variable" in meta:
            if not S.set_variable_node_reference(bp, graph, actual, unreal.Name(meta["variable"])):
                raise UnsupportedOp(
                    f"set_variable_node_reference returned false for "
                    f"{cls} {actual} → {meta['variable']!r}"
                )
            return
        raise UnsupportedOp(f"set_node_meta unsupported for class {cls!r} (meta={meta})")

    # Graph add/remove (function + delegate + macro).
    if op == "add_graph":
        kind = p.get("kind", "function")
        if kind == "function":
            S.add_function_graph(bp, unreal.Name(p["graph"]))
            return
        if kind == "delegate":
            S.add_event_dispatcher(bp, unreal.Name(p["graph"]))
            return
        if kind == "macro":
            S.add_macro_graph(bp, unreal.Name(p["graph"]))
            return
        raise UnsupportedOp(f"add_graph kind '{kind}' not supported (function/delegate/macro only)")

    if op == "remove_graph":
        # The patch may not carry kind info — try each helper in turn.
        graph_name = unreal.Name(p["graph"])
        if S.remove_function_graph(bp, graph_name):
            return
        if S.remove_macro_graph(bp, graph_name):
            return
        S.remove_event_dispatcher(bp, graph_name)
        return

    # Variables (v3).
    if op == "add_variable":
        helper = S.add_variable_typed_deferred if use_deferred else S.add_variable_typed
        helper(
            bp, unreal.Name(p["name"]),
            str(p["category"]),
            str(p.get("subobject", "")),
            str(p.get("default", "")),
        )
        return

    if op == "remove_variable":
        S.remove_variable_generic(bp, unreal.Name(p["name"]))
        return

    if op == "set_variable_default":
        S.set_variable_default(bp, unreal.Name(p["name"]), str(p["default"]))
        return

    if op == "rename_variable":
        S.rename_variable(bp, unreal.Name(p["old"]), unreal.Name(p["new"]))
        return

    # Widgets (v4) — when class is a full path (`/Script/UMG.Button` or `/Game/.../W_X.W_X_C`)
    # use it as-is; for short-name (legacy IR) compatibility, assume built-in UMG.
    if op == "add_widget":
        cls = p.get("class", "")
        if not cls:
            unreal.log_error(f"add_widget: empty class for widget {p.get('name', '?')!r} — skipping")
            return
        cls_path = cls if cls.startswith("/") else f"/Script/UMG.{cls}"
        S.add_widget(bp, unreal.Name(p["name"]), cls_path, unreal.Name(p.get("parent", "")))
        return

    if op == "remove_widget":
        S.remove_widget(bp, unreal.Name(p["name"]))
        return

    if op == "set_widget_property":
        S.set_widget_property(bp, unreal.Name(p["widget"]),
                              unreal.Name(p["property"]), str(p["value"]))
        return

    if op == "set_widget_slot_property":
        S.set_widget_slot_property(bp, unreal.Name(p["widget"]),
                                   unreal.Name(p["property"]), str(p["value"]))
        return

    raise UnsupportedOp(f"unsupported op: {op}")


# =====================================================================
# K2Node dispatch table.
#
# To add a new K2Node:
#   1. Add the cpp UFUNCTION (`AddNodeX` in BPGraphSurgery.h/.cpp).
#   2. Add an entry below: ("K2Node_X", helper_attr, args_fn).
#      - helper_attr: name of the BPGraphSurgery method (snake_case).
#      - args_fn: takes the patch's `meta` dict, returns a tuple of additional
#        positional args to pass between (bp, graph) and (x, y). Empty tuple if
#        the helper takes no meta.
#   3. (cpp side) If the node carries meta, add a branch to `GetNodeMetaPairs`
#      in `cpp/Private/BPGraphSurgery.cpp` — this is the single source of truth
#      shared by `DumpAllAsJson` (canonical IR) and `DumpAllGraphsRich` (line dump).
#
# That's it — no other code change needed.
# =====================================================================


def _meta_call_function(meta):
    full = meta.get("function", "")
    idx = full.rfind(".")
    if idx < 0:
        raise UnsupportedOp(f"K2Node_CallFunction meta.function malformed: {full}")
    return (full[:idx], unreal.Name(full[idx + 1:]))


def _meta_component_bound_event(meta):
    return (
        unreal.Name(meta.get("component_name", "")),
        unreal.Name(meta.get("delegate_name", "")),
    )


def _name_from(key):
    """Closure factory: returns args_fn that pulls meta[key] as an unreal.Name."""
    return lambda m: (unreal.Name(m.get(key, "")),)


def _str_from(key):
    """Closure factory: returns args_fn that pulls meta[key] as a plain string."""
    return lambda m: (m.get(key, ""),)


def _no_meta(_meta):
    return ()


_K2NODE_DISPATCH = {
    # Tier 0 — base nodes
    "K2Node_CallFunction":         ("add_node_call_function",         _meta_call_function),
    "K2Node_IfThenElse":           ("add_node_branch",                _no_meta),
    "K2Node_CustomEvent":          ("add_node_custom_event",          _name_from("event_name")),
    "K2Node_Event":                ("add_node_event",                 _name_from("event_func")),
    "K2Node_VariableGet":          ("add_node_variable_get",          _name_from("variable")),
    "K2Node_VariableSet":          ("add_node_variable_set",          _name_from("variable")),
    "K2Node_DynamicCast":          ("add_node_dynamic_cast",          _str_from("target_class")),
    "K2Node_GetSubsystem":         ("add_node_get_subsystem",         _str_from("subsystem_class")),

    # Tier S/A — extracted via expanded cpp meta cases
    "K2Node_MacroInstance":        ("add_node_macro_instance",        _str_from("macro_path")),
    "K2Node_Self":                 ("add_node_self",                  _no_meta),
    "K2Node_MakeStruct":           ("add_node_make_struct",           _str_from("struct_path")),
    "K2Node_BreakStruct":          ("add_node_break_struct",          _str_from("struct_path")),
    "K2Node_CallDelegate":         ("add_node_call_delegate",         _name_from("delegate_name")),
    "K2Node_AddDelegate":          ("add_node_add_delegate",          _name_from("delegate_name")),
    "K2Node_RemoveDelegate":       ("add_node_remove_delegate",       _name_from("delegate_name")),
    "K2Node_AssignDelegate":       ("add_node_assign_delegate",       _name_from("delegate_name")),
    "K2Node_ClearDelegate":        ("add_node_clear_delegate",        _name_from("delegate_name")),
    "K2Node_ComponentBoundEvent":  ("add_node_component_bound_event", _meta_component_bound_event),
    "K2Node_SwitchEnum":           ("add_node_switch_enum",           _str_from("enum_path")),
    "K2Node_SwitchString":         ("add_node_switch_string",         _no_meta),
    "K2Node_SwitchInteger":        ("add_node_switch_integer",        _no_meta),

    # Structural
    "K2Node_Knot":                 ("add_node_knot",                  _no_meta),

    # Long-tail (high-frequency in production BPs)
    "K2Node_GetArrayItem":         ("add_node_get_array_item",        _no_meta),
    "K2Node_PromotableOperator":   ("add_node_promotable_operator",   _name_from("operator")),
    "K2Node_FormatText":           ("add_node_format_text",           _str_from("format")),
}


def _add_node_dispatch(bp, graph, cls, meta, pos):
    x, y = int(pos[0]), int(pos[1])
    entry = _K2NODE_DISPATCH.get(cls)
    if entry is None:
        raise UnsupportedOp(f"unsupported class: {cls} (meta={meta})")
    helper_attr, args_fn = entry
    helper = getattr(S, helper_attr)
    return helper(bp, graph, *args_fn(meta), x, y)
