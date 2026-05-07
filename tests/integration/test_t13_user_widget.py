"""
T13 - User-defined Widget BP instance merge.

Scenario:
  1. T13_ChildWidget (UserWidget BP) - root: Button + Text. Reusable widget.
  2. T13_Main (UserWidget BP) base - root: VerticalBox.
  3. ours: add T13_ChildWidget instance inside T13_Main's RootVB.
  4. theirs: no change.
  5. After merge, T13_Main's RootVB has the ChildWidget instance as a child.

Key checks:
  A. cpp AddWidget recognizes the generated class path (`/Game/.../T13_ChildWidget.T13_ChildWidget_C`)
  B. IR widget extract can represent a user widget instance
  C. apply_patches applies cleanly
  D. compile UpToDate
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

DIR = "/Game/_BPMerge/_t13user"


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


def _build_child_widget():
    """T13_ChildWidget - root=VerticalBox + Button child."""
    wbp, path = _new_wbp("T13_ChildWidget")
    if not wbp:
        unreal.log_error("[t13] FAIL - child wbp create")
        sys.exit(1)
    root = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("ChildRoot"))
    WTL.set_widget_tree_root(wbp, root)
    S.add_widget(wbp, unreal.Name("ChildBtn"), "/Script/UMG.Button", unreal.Name("ChildRoot"))
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def _build_main_wbp(name):
    """T13_Main - root=VerticalBox only."""
    wbp, path = _new_wbp(name)
    if not wbp:
        unreal.log_error(f"[t13] FAIL - {name} create")
        sys.exit(1)
    root = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("MainRoot"))
    WTL.set_widget_tree_root(wbp, root)
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T13: user widget BP instance ===")

    child_wbp, child_path = _build_child_widget()
    child_class_path = f"{child_path}.T13_ChildWidget_C"
    unreal.log(f"[t13] child class path: {child_class_path}")

    base_wbp, base_path = _build_main_wbp("T13_Base")
    ours_wbp, ours_path = _build_main_wbp("T13_Ours")
    theirs_wbp, theirs_path = _build_main_wbp("T13_Theirs")

    # ours: add ChildWidget instance inside MainRoot
    ok = S.add_widget(
        ours_wbp,
        unreal.Name("MyChild"),
        child_class_path,
        unreal.Name("MainRoot"),
    )
    if not ok:
        unreal.log_error(f"[t13] FAIL - A. add_widget(generated class) returned false")
        sys.exit(1)
    unreal.log(f"[t13] A. add_widget user instance OK")
    BPL.compile_blueprint(ours_wbp)
    EAL.save_asset(ours_path)

    # IR check
    ir_ours = extract_ir(ours_wbp)
    widgets = ir_ours.get("widgets", {})
    unreal.log(f"[t13] ours widgets: {sorted(widgets.keys())}")
    if "MyChild" not in widgets:
        unreal.log_error(f"[t13] FAIL - B. MyChild missing from IR")
        sys.exit(1)
    cls = widgets["MyChild"].get("class", "")
    parent = widgets["MyChild"].get("parent", "")
    unreal.log(f"[t13] B. IR.MyChild class={cls!r} parent={parent!r}")
    # IR class representation for user widgets - check it matches expectations (built-in is short name, user is path or _C suffix)
    if "T13_ChildWidget" not in cls:
        unreal.log_error(f"[t13] FAIL - IR class missing reference: {cls!r}")
        sys.exit(1)
    if parent != "MainRoot":
        unreal.log_error(f"[t13] FAIL - IR parent {parent!r}, expected 'MainRoot'")
        sys.exit(1)

    # Merge: ours po + theirs (no change) pt -> auto merge
    ir_base = extract_ir(base_wbp)
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, extract_ir(theirs_wbp))
    unreal.log(f"[t13] po: {[p['op'] for p in po]}")
    unreal.log(f"[t13] pt: {[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t13] FAIL - unexpected conflicts: {conflicts}")
        sys.exit(1)

    # apply attempt - the add_widget branch in apply_patches.py must also handle generated classes.
    # Currently apply assumes built-in via cls_path = f"/Script/UMG.{cls_name}". User widgets may fail.
    try:
        apply_patches(base_wbp, merged)
    except Exception as e:
        unreal.log_error(f"[t13] FAIL - C. apply raised: {e!r}")
        unreal.log_error(f"  -> current apply_patches may not support user widget instances")
        sys.exit(1)
    BPL.compile_blueprint(base_wbp)
    EAL.save_asset(base_path)

    status = S.get_blueprint_compile_status(base_wbp)
    unreal.log(f"[t13] D. compile status: {status}")
    if status == "Error":
        unreal.log_error(f"[t13] FAIL - compile error")
        sys.exit(1)

    # Final check
    result = extract_ir(base_wbp)
    if "MyChild" not in result.get("widgets", {}):
        unreal.log_error(f"[t13] FAIL - MyChild missing in result")
        sys.exit(1)

    unreal.log(f"[t13] PASS - user widget instance merged ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
