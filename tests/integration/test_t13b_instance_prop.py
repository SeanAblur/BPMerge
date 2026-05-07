"""
T13b - Property override on a user widget instance.

Scenario:
  - T13b_Child (UserWidget BP): simple root.
  - T13b_Main base: adds T13b_Child instance "MyChild", no property changes.
  - ours: override MyChild.ToolTipText to "ours-tip".
  - theirs: override MyChild.RenderOpacity to "0.5".
  - After merge both overrides are kept, conflicts=0.

Checks:
  A. set_widget_property also works on a user widget instance
  B. IR extracts only instance overrides (values equal to default produce no noise)
  C. Auto merge - different properties, so no conflict
  D. After apply, both overrides are preserved in the result IR
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.extract_ir import extract_ir
from lib.diff_ir import diff_ir
from lib.merge3 import merge_patches
from lib.apply_patches import apply_patches


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers
WTL = unreal.WidgetTreeBuilderLibrary

DIR = "/Game/_BPMerge/_t13b"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_wbp(name):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.WidgetBlueprintFactory()
    try:
        factory.set_editor_property("parent_class", unreal.UserWidget)
    except Exception:
        pass
    wbp = ATH.get_asset_tools().create_asset(name, DIR, unreal.WidgetBlueprint, factory)
    return wbp, path


def _build_child():
    wbp, path = _new_wbp("T13b_Child")
    root = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("CRoot"))
    WTL.set_widget_tree_root(wbp, root)
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def _build_main(name, child_class_path):
    wbp, path = _new_wbp(name)
    root = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("MRoot"))
    WTL.set_widget_tree_root(wbp, root)
    S.add_widget(wbp, unreal.Name("MyChild"), child_class_path, unreal.Name("MRoot"))
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T13b: instance property override ===")

    child_wbp, child_path = _build_child()
    child_class = f"{child_path}.T13b_Child_C"

    base_wbp, base_path = _build_main("T13b_Base", child_class)
    ours_wbp, ours_path = _build_main("T13b_Ours", child_class)
    theirs_wbp, theirs_path = _build_main("T13b_Theirs", child_class)

    # ours: MyChild.ToolTipText override
    ok = S.set_widget_property(ours_wbp, unreal.Name("MyChild"),
                               unreal.Name("ToolTipText"),
                               'NSLOCTEXT("", "", "ours-tip")')
    unreal.log(f"[t13b] A. set_widget_property ToolTipText -> {ok}")
    BPL.compile_blueprint(ours_wbp)
    EAL.save_asset(ours_path)

    # theirs: MyChild.RenderOpacity override
    ok = S.set_widget_property(theirs_wbp, unreal.Name("MyChild"),
                               unreal.Name("RenderOpacity"), "0.5")
    unreal.log(f"[t13b] A. set_widget_property RenderOpacity -> {ok}")
    BPL.compile_blueprint(theirs_wbp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_wbp)
    ir_ours = extract_ir(ours_wbp)
    ir_theirs = extract_ir(theirs_wbp)

    # B. base.MyChild props should be empty (matches default)
    base_props = ir_base["widgets"].get("MyChild", {}).get("props", {})
    unreal.log(f"[t13b] B. base.MyChild.props = {base_props}")
    if base_props:
        unreal.log_error(f"[t13b] FAIL - base shouldn't have override props but has {base_props}")
        sys.exit(1)

    # B. ours/theirs MyChild props contain only the override
    ours_props = ir_ours["widgets"]["MyChild"].get("props", {})
    theirs_props = ir_theirs["widgets"]["MyChild"].get("props", {})
    unreal.log(f"[t13b] B. ours.MyChild.props = {ours_props}")
    unreal.log(f"[t13b] B. theirs.MyChild.props = {theirs_props}")
    if "ToolTipText" not in ours_props:
        unreal.log_error(f"[t13b] FAIL - ToolTipText override missing in ours")
        sys.exit(1)
    if "RenderOpacity" not in theirs_props:
        unreal.log_error(f"[t13b] FAIL - RenderOpacity override missing in theirs")
        sys.exit(1)

    # C. Merge - different properties, should not conflict
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    unreal.log(f"[t13b] po: {[(p['op'], p.get('property', '')) for p in po]}")
    unreal.log(f"[t13b] pt: {[(p['op'], p.get('property', '')) for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t13b] FAIL - unexpected conflicts: {conflicts}")
        sys.exit(1)
    unreal.log(f"[t13b] C. merged={len(merged)} conflicts=0")

    apply_patches(base_wbp, merged)
    BPL.compile_blueprint(base_wbp)
    EAL.save_asset(base_path)

    # D. Both overrides preserved in result IR
    result = extract_ir(base_wbp)
    res_props = result["widgets"]["MyChild"].get("props", {})
    unreal.log(f"[t13b] D. result.MyChild.props = {res_props}")
    if "ToolTipText" not in res_props or "RenderOpacity" not in res_props:
        unreal.log_error(f"[t13b] FAIL - overrides not both preserved: {res_props}")
        sys.exit(1)

    unreal.log(f"[t13b] PASS - instance overrides merged from both sides ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
