"""
Per-K2Node-class meta key schemas (P2-B.1).

apply_patches calls `validate_meta(class_name, meta)` before dispatching an
add_node / set_node_meta op. If the meta is missing a required key or carries
the wrong shape, the caller raises `UnsupportedOp` with an actionable message
instead of letting the cpp helper fail silently / produce a degenerate node.

Each schema entry:
    "K2Node_<X>": {
        "required":  [<key>, ...],   # all must be present and non-empty
        "optional":  [<key>, ...],   # may be present
        "string":    [<key>, ...],   # values must be `str` if present
        "name_like": [<key>, ...],   # values must be FName-compatible string (no spaces in some cases — left to caller)
    }

Unknown keys are tolerated — diff_ir might emit fields a future cpp version
understands. The validator's job is to catch wrong-keys / missing-required.

Classes outside this dict are NOT validated. That keeps the apply layer
backward-compatible while we incrementally tighten coverage.
"""

# Common shapes — referenced from the per-class schemas to avoid duplication.
_VARIABLE_NODE = {
    "required": ["variable"],
    "optional": ["op", "variable_class"],   # op = "get" / "set"; variable_class = "Self" or class path
    "name_like": ["variable"],
    "string":    ["variable_class"],
}


META_SCHEMAS = {
    # Tier 0 — base nodes
    "K2Node_CallFunction": {
        "required": ["function"],
        "string":   ["function"],
    },
    "K2Node_IfThenElse":  {"required": []},
    "K2Node_CustomEvent": {"required": ["event_name"], "name_like": ["event_name"]},
    "K2Node_Event": {
        "required":  ["event_func"],
        "name_like": ["event_func"],
        "optional":  ["parent_class"],
        "string":    ["parent_class"],
    },
    "K2Node_VariableGet": _VARIABLE_NODE,
    "K2Node_VariableSet": _VARIABLE_NODE,
    "K2Node_DynamicCast":  {"required": ["target_class"],    "string": ["target_class"]},
    "K2Node_GetSubsystem": {"required": ["subsystem_class"], "string": ["subsystem_class"]},

    # Tier S/A
    "K2Node_MacroInstance": {"required": ["macro_path"], "string": ["macro_path"]},
    "K2Node_Self":          {"required": []},
    "K2Node_MakeStruct":    {"required": ["struct_path"], "string": ["struct_path"]},
    "K2Node_BreakStruct":   {"required": ["struct_path"], "string": ["struct_path"]},

    "K2Node_CallDelegate":   {"required": ["delegate_name"], "name_like": ["delegate_name"]},
    "K2Node_AddDelegate":    {"required": ["delegate_name"], "name_like": ["delegate_name"]},
    "K2Node_RemoveDelegate": {"required": ["delegate_name"], "name_like": ["delegate_name"]},
    "K2Node_AssignDelegate": {"required": ["delegate_name"], "name_like": ["delegate_name"]},
    "K2Node_ClearDelegate":  {"required": ["delegate_name"], "name_like": ["delegate_name"]},
    "K2Node_ComponentBoundEvent": {
        "required":  ["component_name", "delegate_name"],
        "name_like": ["component_name", "delegate_name"],
    },

    "K2Node_SwitchEnum":    {"required": ["enum_path"], "string": ["enum_path"]},
    "K2Node_SwitchString":  {"required": []},
    "K2Node_SwitchInteger": {"required": []},
    "K2Node_Knot":          {"required": []},

    # Long-tail (P1/P2-A additions)
    "K2Node_GetArrayItem":         {"required": []},
    "K2Node_PromotableOperator":   {"required": ["operator"], "name_like": ["operator"]},
    "K2Node_FormatText":           {"required": ["format"],   "string":    ["format"]},

    # P2-D — CallFunction variants. Share `function` meta with K2Node_CallFunction.
    "K2Node_CallArrayFunction":                       {"required": ["function"], "string": ["function"]},
    "K2Node_CallMaterialParameterCollectionFunction": {"required": ["function"], "string": ["function"]},
    "K2Node_CommutativeAssociativeBinaryOperator":    {"required": ["function"], "string": ["function"]},
    "K2Node_CallParentFunction":                      {"required": ["function"], "string": ["function"]},
    "K2Node_Message":                                 {"required": ["function"], "string": ["function"]},

    # P2-D — non-CallFunction common nodes.
    "K2Node_ExecutionSequence": {"required": []},
    "K2Node_MakeArray":         {"required": []},

    # (c) extension — additional long-tail.
    "K2Node_SetFieldsInStruct": {"required": ["struct_path"], "string": ["struct_path"]},
    "K2Node_Select":            {"required": []},
    "K2Node_CreateWidget":      {"required": ["widget_class"], "string": ["widget_class"]},
}


class MetaValidationError(ValueError):
    """Raised when a patch's meta dict fails validation. The apply layer
    catches this and re-raises as `UnsupportedOp` so it slots into the
    existing soft-skip path."""


def validate_meta(class_name, meta):
    """Validate `meta` against META_SCHEMAS[class_name].

    Raises MetaValidationError on first violation (fail-fast — one violation
    per call is enough information to act on). Returns None on success.

    Classes not in META_SCHEMAS are skipped (treated as untyped / no constraint).
    Empty / None meta is allowed iff the schema declares no required keys.
    """
    schema = META_SCHEMAS.get(class_name)
    if schema is None:
        return  # untracked class — skip silently
    meta = meta or {}
    required = schema.get("required", [])
    string_keys = set(schema.get("string", []))
    name_keys   = set(schema.get("name_like", []))

    for key in required:
        if key not in meta:
            raise MetaValidationError(
                f"{class_name}: required meta key {key!r} is missing (got keys: {sorted(meta)})"
            )
        v = meta[key]
        # Required keys reject empty string / None.
        if v in ("", None):
            raise MetaValidationError(
                f"{class_name}: required meta key {key!r} is empty (got {v!r})"
            )

    # Type discipline — applies to required + optional keys when present.
    for key in string_keys | name_keys:
        if key in meta and meta[key] is not None and not isinstance(meta[key], str):
            raise MetaValidationError(
                f"{class_name}: meta[{key!r}] must be a string, got {type(meta[key]).__name__}"
            )
