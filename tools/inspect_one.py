"""
Dump non-graph BP information (widget tree, variables, functions, CDO, etc.) as JSON.
Diagnostic for locating changes the merge IR doesn't fully capture (UMG slot props,
inherited variable defaults, etc.).

Environment variables:
  BP_PATH, OUT_JSON
"""
import os
import sys
import json

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import unreal


def main():
    bp_path = os.environ.get("BP_PATH")
    out_json = os.environ.get("OUT_JSON")
    if not bp_path or not out_json:
        unreal.log_error(f"[inspect_one] missing env")
        return

    bp = unreal.EditorAssetLibrary.load_asset(bp_path)
    if not bp:
        unreal.log_error(f"[inspect_one] load failed {bp_path}")
        return

    result = {"path": bp_path, "type": type(bp).__name__}

    # Widget tree (WidgetBlueprint only).
    if isinstance(bp, unreal.WidgetBlueprint):
        try:
            lines = list(unreal.BPGraphSurgery.dump_widget_hierarchy(bp))
            result["widget_tree"] = lines
        except Exception as e:
            result["widget_tree_error"] = str(e)
        # Widget properties (only those differing from CDO).
        try:
            wp = list(unreal.BPGraphSurgery.dump_widget_properties(bp))
            result["widget_properties"] = wp
        except Exception as e:
            result["widget_properties_error"] = str(e)

    # parent / generated class
    try:
        result["parent_class"] = bp.parent_class.get_path_name() if bp.parent_class else None
    except Exception as e:
        result["parent_class_error"] = str(e)
    try:
        result["generated_class"] = bp.generated_class.get_path_name() if bp.generated_class else None
    except Exception as e:
        result["generated_class_error"] = str(e)

    # Variables (NewVariables) — try Python exposure.
    try:
        nv = bp.get_editor_property("new_variables")
        result["new_variables_type"] = str(type(nv))
        # FBPVariableDescription struct array — direct element access may not be possible.
        try:
            result["new_variables_count"] = len(nv)
        except Exception:
            result["new_variables_count"] = "len() failed"
    except Exception as e:
        result["new_variables_error"] = str(e)

    # function_graphs / ubergraph_pages counts.
    try:
        fg = bp.get_editor_property("function_graphs")
        result["function_graphs_count"] = len(fg)
        result["function_graphs_names"] = [g.get_name() for g in fg]
    except Exception as e:
        result["function_graphs_error"] = str(e)
    try:
        ug = bp.get_editor_property("ubergraph_pages")
        result["ubergraph_pages_count"] = len(ug)
    except Exception as e:
        result["ubergraph_pages_error"] = str(e)

    # CDO inspect — every editable property of generated_class.get_default_object().
    try:
        cdo = unreal.get_default_object(bp.generated_class)
        # Property name list (per-type value dumping varies — names only for now).
        prop_names = []
        # Iterating every UClass property is not exposed to Python. Try known candidates instead.
        # Here we just confirm CDO exists + check its type.
        result["cdo_class"] = cdo.get_class().get_path_name() if cdo else None
    except Exception as e:
        result["cdo_error"] = str(e)

    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    unreal.log(f"[inspect_one] OK - {bp_path}")
    if "widget_tree" in result:
        unreal.log(f"  widget_tree lines={len(result['widget_tree'])}")
    if "function_graphs_count" in result:
        unreal.log(f"  function_graphs={result['function_graphs_count']}")
    if "new_variables_count" in result:
        unreal.log(f"  new_variables={result['new_variables_count']}")


main()
