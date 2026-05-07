"""
Apply a patch op sequence to a BP (v2, multi-graph).

Each patch carries a `graph` field — the target graph name, passed to the cpp
primitive's GraphName argument.
"""
import unreal

from .meta_schemas import validate_meta, MetaValidationError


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

    # Re-sort add_widget patches into parent→child order without disturbing other
    # ops. merge3.sort_patches groups by rank then tie-breaks on name (alphabetical),
    # which lands children before parents when the parent name sorts later. Walk
    # the parent chain among the new widgets and reinsert them topologically.
    add_widget_patches = [p for p in patches if p.get("op") == "add_widget"]
    if len(add_widget_patches) > 1:
        adds_by_name = {p["name"]: p for p in add_widget_patches}
        sorted_adds, _seen = [], set()
        def _visit(n):
            if n in _seen: return
            _seen.add(n)
            p = adds_by_name.get(n)
            if not p: return
            parent = p.get("parent", "")
            if parent in adds_by_name:
                _visit(parent)
            sorted_adds.append(p)
        for p in add_widget_patches:
            _visit(p["name"])
        # Replace original add_widget positions with the sorted sequence.
        sorted_iter = iter(sorted_adds)
        patches = [next(sorted_iter) if p.get("op") == "add_widget" else p for p in patches]

    # NOTE: a global add_node CustomEvent-first reorder breaks LY_RenderModal —
    # CustomEvent insertion mid-class-shape merge corrupts BPs that don't have
    # a Self.<event> dependency. Apply a tighter rule instead: only those
    # CustomEvents whose event_name matches a sibling CallFunction's
    # `Self.<event_name>` get hoisted, and only ahead of that specific caller.
    add_node_patches = [(i, p) for i, p in enumerate(patches) if p.get("op") == "add_node"]
    if add_node_patches:
        ce_by_name = {}    # event_name -> patch index in `patches`
        for i, p in add_node_patches:
            if p.get("class") == "K2Node_CustomEvent":
                en = p.get("meta", {}).get("event_name", "")
                if en:
                    ce_by_name[en] = i
        moves = []  # (from_index, to_index_in_patches): place CustomEvent right before its first Self.X caller.
        for i, p in add_node_patches:
            if p.get("class") != "K2Node_CallFunction": continue
            fn = str(p.get("meta", {}).get("function", ""))
            if not fn.startswith("Self."): continue
            ev = fn[len("Self."):]
            ce_idx = ce_by_name.get(ev)
            if ce_idx is not None and ce_idx > i:
                moves.append((ce_idx, i))
        if moves:
            patches = list(patches)
            # Process in descending source order so earlier moves don't shift indices.
            for src, dst in sorted(moves, key=lambda t: -t[0]):
                ce = patches.pop(src)
                # The CallFunction's index may have shifted up by one when src < its old idx;
                # but moves were collected from the unmodified list, so dst is also stale.
                # Simpler: re-find the CallFunction and insert before it.
                target_id = None
                for j, q in enumerate(patches):
                    if q.get("op") == "add_node" and q.get("class") == "K2Node_CallFunction" and \
                       q.get("meta", {}).get("function", "") == f"Self.{ce['meta']['event_name']}":
                        target_id = j; break
                if target_id is not None:
                    patches.insert(target_id, ce)
                else:
                    # Fall back: prepend to the patch list (shouldn't normally hit).
                    patches.insert(0, ce)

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
        cls = p["class"]
        meta = p.get("meta", {}) or {}
        try:
            validate_meta(cls, meta)
        except MetaValidationError as ve:
            raise UnsupportedOp(str(ve))
        actual = _add_node_dispatch(bp, graph, cls, meta, p["pos"])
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

    if op == "set_pin_meta":
        # P2-B.2: visual / pin attribute changes. -1 = leave-alone, 0 = false, 1 = true.
        fields = p.get("fields", {}) or {}
        adv  = 1 if fields.get("advanced") else (0 if "advanced" in fields else -1)
        hid  = 1 if fields.get("hidden")   else (0 if "hidden"   in fields else -1)
        orph = 1 if fields.get("orphaned") else (0 if "orphaned" in fields else -1)
        fname = str(fields.get("friendly_name", ""))
        actual = _resolve(id_map, graph, p["id"])
        if not S.set_pin_meta(bp, graph, actual, unreal.Name(p["pin"]), adv, hid, orph, fname):
            raise UnsupportedOp(
                f"set_pin_meta failed: {actual}.{p['pin']} fields={fields}"
            )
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
        # Validate first — catches typos like meta={"variabel": "X"} cleanly.
        try:
            # set_node_meta carries a partial meta dict (only the changed keys),
            # so use a relaxed validation that only enforces type, not "required".
            for k, v in meta.items():
                schema = __import__("lib.meta_schemas", fromlist=["META_SCHEMAS"]).META_SCHEMAS.get(cls)
                if schema is None:
                    break
                if k in (set(schema.get("string", [])) | set(schema.get("name_like", []))):
                    if v is not None and not isinstance(v, str):
                        raise MetaValidationError(
                            f"{cls}: set_node_meta[{k!r}] must be a string, got {type(v).__name__}"
                        )
        except MetaValidationError as ve:
            raise UnsupportedOp(str(ve))
        actual = _resolve(id_map, graph, p["id"])
        if cls in ("K2Node_VariableGet", "K2Node_VariableSet") and "variable" in meta:
            owner = str(meta.get("variable_class", "Self"))
            if not S.set_variable_node_reference_by_class(
                    bp, graph, actual, unreal.Name(meta["variable"]), owner):
                raise UnsupportedOp(
                    f"set_variable_node_reference_by_class returned false for "
                    f"{cls} {actual} → {meta['variable']!r} (owner={owner})"
                )
            return
        # P2-Z: K2Node_CallFunction (and subclasses) — function reference rewrite.
        callfn_classes = (
            "K2Node_CallFunction", "K2Node_CallArrayFunction",
            "K2Node_CallMaterialParameterCollectionFunction",
            "K2Node_CommutativeAssociativeBinaryOperator",
            "K2Node_CallParentFunction", "K2Node_Message",
        )
        if cls in callfn_classes and "function" in meta:
            full = str(meta["function"])
            idx = full.rfind(".")
            if idx < 0:
                raise UnsupportedOp(f"set_node_meta {cls}: meta.function malformed: {full}")
            class_path = full[:idx]
            func_name = unreal.Name(full[idx + 1:])
            if not S.set_call_function_reference(bp, graph, actual, class_path, func_name):
                raise UnsupportedOp(
                    f"set_call_function_reference returned false for {cls} {actual} → {full}"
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


def _meta_call_function_by_class(node_class):
    """Closure factory for CallFunction subclasses (P2-D).

    Produces an args tuple compatible with `add_node_from_function_by_class`:
    (k2node_class_path, function_class_path, function_name).
    """
    k2node_path = f"/Script/BlueprintGraph.{node_class}"
    def fn(meta):
        full = meta.get("function", "")
        idx = full.rfind(".")
        if idx < 0:
            raise UnsupportedOp(f"{node_class} meta.function malformed: {full}")
        return (k2node_path, full[:idx], unreal.Name(full[idx + 1:]))
    return fn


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
    "K2Node_VariableGet":          ("add_node_variable_get_by_class", lambda m: (unreal.Name(m.get("variable", "")), str(m.get("variable_class", "Self")))),
    "K2Node_VariableSet":          ("add_node_variable_set_by_class", lambda m: (unreal.Name(m.get("variable", "")), str(m.get("variable_class", "Self")))),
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

    # P2-D — CallFunction variants (share the generic adder).
    "K2Node_CallArrayFunction": (
        "add_node_from_function_by_class",
        _meta_call_function_by_class("K2Node_CallArrayFunction"),
    ),
    "K2Node_CallMaterialParameterCollectionFunction": (
        "add_node_from_function_by_class",
        _meta_call_function_by_class("K2Node_CallMaterialParameterCollectionFunction"),
    ),
    "K2Node_CommutativeAssociativeBinaryOperator": (
        "add_node_from_function_by_class",
        _meta_call_function_by_class("K2Node_CommutativeAssociativeBinaryOperator"),
    ),
    "K2Node_CallParentFunction": (
        "add_node_from_function_by_class",
        _meta_call_function_by_class("K2Node_CallParentFunction"),
    ),
    "K2Node_Message": (
        "add_node_from_function_by_class",
        _meta_call_function_by_class("K2Node_Message"),
    ),

    # P2-D — non-CallFunction common nodes.
    "K2Node_ExecutionSequence":    ("add_node_execution_sequence",    _no_meta),
    "K2Node_MakeArray":            ("add_node_make_array",            _no_meta),

    # (c) — additional long-tail (P2-D extension).
    "K2Node_SetFieldsInStruct":    ("add_node_set_fields_in_struct",  _str_from("struct_path")),
    "K2Node_Select":               ("add_node_select",                _no_meta),
    "K2Node_CreateWidget":         ("add_node_create_widget",         _str_from("widget_class")),
}


def _add_node_dispatch(bp, graph, cls, meta, pos):
    x, y = int(pos[0]), int(pos[1])
    entry = _K2NODE_DISPATCH.get(cls)
    if entry is None:
        raise UnsupportedOp(f"unsupported class: {cls} (meta={meta})")
    helper_attr, args_fn = entry
    helper = getattr(S, helper_attr)
    return helper(bp, graph, *args_fn(meta), x, y)
