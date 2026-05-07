"""
T13c - Nested user widgets + slot property.

Case A (nested):
  T13c_C1 (UserWidget BP): root + button.
  T13c_C2 (UserWidget BP): root + T13c_C1 instance.
  T13c_Main: T13c_C2 instance.
  -> main's IR widgets contains only main's widget tree (Main's root + C2 instance).
    The C1 inst inside C2 and the button inside C1 are not visible in main IR (encapsulated).
    This is correct - main's merge doesn't need to care about changes inside the user widget BPs.

Case B (slot property override):
  base: MyChild (T13c_C1 instance) inside T13c_Main, parent=MainRoot (VB).
        MainRoot is a VerticalBox, so MyChild's slot is a VerticalBoxSlot.
  ours: override MyChild.slot.HorizontalAlignment = HAlign_Right.
  theirs: override MyChild.slot.Padding only.
  -> After merge both slot overrides are preserved, conflicts=0.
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

DIR = "/Game/_BPMerge/_t13c"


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


def case_A_nested():
    """Nested: C2(root + C1 instance), Main(C2 instance). Main's IR is a black box."""
    unreal.log("=== T13c-A: nested user widgets ===")
    c1_wbp, c1_path = _new_wbp("T13c_C1")
    root1 = WTL.construct_widget_in_tree(c1_wbp, unreal.VerticalBox, unreal.Name("C1Root"))
    WTL.set_widget_tree_root(c1_wbp, root1)
    S.add_widget(c1_wbp, unreal.Name("C1Btn"), "/Script/UMG.Button", unreal.Name("C1Root"))
    BPL.compile_blueprint(c1_wbp)
    EAL.save_asset(c1_path)
    c1_class = f"{c1_path}.T13c_C1_C"

    c2_wbp, c2_path = _new_wbp("T13c_C2")
    root2 = WTL.construct_widget_in_tree(c2_wbp, unreal.VerticalBox, unreal.Name("C2Root"))
    WTL.set_widget_tree_root(c2_wbp, root2)
    S.add_widget(c2_wbp, unreal.Name("InnerC1"), c1_class, unreal.Name("C2Root"))
    BPL.compile_blueprint(c2_wbp)
    EAL.save_asset(c2_path)
    c2_class = f"{c2_path}.T13c_C2_C"

    main_wbp, main_path = _new_wbp("T13c_Main")
    rootM = WTL.construct_widget_in_tree(main_wbp, unreal.VerticalBox, unreal.Name("MRoot"))
    WTL.set_widget_tree_root(main_wbp, rootM)
    S.add_widget(main_wbp, unreal.Name("MyC2"), c2_class, unreal.Name("MRoot"))
    BPL.compile_blueprint(main_wbp)
    EAL.save_asset(main_path)

    ir = extract_ir(main_wbp)
    widgets = sorted(ir.get("widgets", {}).keys())
    unreal.log(f"[t13c-A] main widgets: {widgets}")
    expected = {"MRoot", "MyC2"}
    if set(widgets) != expected:
        unreal.log_error(f"[t13c-A] FAIL - widgets {widgets}, expected {expected}")
        unreal.log_error(f"  -> main IR must not extract the internals of nested user widgets")
        return False
    cls = ir["widgets"]["MyC2"]["class"]
    if "T13c_C2_C" not in cls:
        unreal.log_error(f"[t13c-A] FAIL - MyC2 class missing C2 ref: {cls}")
        return False
    unreal.log(f"[t13c-A] PASS - main IR is encapsulated (MyC2 is black box)")
    return True


def case_B_slot():
    """Slot property overrides, disjoint on each side."""
    unreal.log("=== T13c-B: slot property override ===")
    c_wbp, c_path = _new_wbp("T13cB_Child")
    root_c = WTL.construct_widget_in_tree(c_wbp, unreal.VerticalBox, unreal.Name("CR"))
    WTL.set_widget_tree_root(c_wbp, root_c)
    BPL.compile_blueprint(c_wbp)
    EAL.save_asset(c_path)
    c_class = f"{c_path}.T13cB_Child_C"

    def _build_main(name):
        w, p = _new_wbp(name)
        r = WTL.construct_widget_in_tree(w, unreal.VerticalBox, unreal.Name("MR"))
        WTL.set_widget_tree_root(w, r)
        S.add_widget(w, unreal.Name("MyChild"), c_class, unreal.Name("MR"))
        BPL.compile_blueprint(w)
        EAL.save_asset(p)
        return w, p

    base_wbp, base_path = _build_main("T13cB_Base")
    ours_wbp, ours_path = _build_main("T13cB_Ours")
    theirs_wbp, theirs_path = _build_main("T13cB_Theirs")

    # ours: change HorizontalAlignment
    ok = S.set_widget_slot_property(ours_wbp, unreal.Name("MyChild"),
                                     unreal.Name("HorizontalAlignment"), "HAlign_Right")
    unreal.log(f"[t13c-B] ours set_slot HAlign -> {ok}")
    BPL.compile_blueprint(ours_wbp)
    EAL.save_asset(ours_path)

    # theirs: change Padding
    ok = S.set_widget_slot_property(theirs_wbp, unreal.Name("MyChild"),
                                     unreal.Name("Padding"), "(Left=10,Top=20,Right=10,Bottom=20)")
    unreal.log(f"[t13c-B] theirs set_slot Padding -> {ok}")
    BPL.compile_blueprint(theirs_wbp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_wbp)
    ir_ours = extract_ir(ours_wbp)
    ir_theirs = extract_ir(theirs_wbp)
    unreal.log(f"[t13c-B] base.MyChild.slot_props = {ir_base['widgets']['MyChild'].get('slot_props', {})}")
    unreal.log(f"[t13c-B] ours.MyChild.slot_props = {ir_ours['widgets']['MyChild'].get('slot_props', {})}")
    unreal.log(f"[t13c-B] theirs.MyChild.slot_props = {ir_theirs['widgets']['MyChild'].get('slot_props', {})}")

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    unreal.log(f"[t13c-B] po: {[p['op'] for p in po]}")
    unreal.log(f"[t13c-B] pt: {[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t13c-B] FAIL - conflicts: {conflicts}")
        return False

    apply_patches(base_wbp, merged)
    BPL.compile_blueprint(base_wbp)
    EAL.save_asset(base_path)

    result = extract_ir(base_wbp)
    res_slot = result["widgets"]["MyChild"].get("slot_props", {})
    unreal.log(f"[t13c-B] result.MyChild.slot_props = {res_slot}")
    if "HorizontalAlignment" not in res_slot or "Padding" not in res_slot:
        unreal.log_error(f"[t13c-B] FAIL - slot overrides not both preserved")
        return False
    unreal.log(f"[t13c-B] PASS - both slot overrides merged")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_A_nested()
    rB = case_B_slot()
    total = rA and rB
    unreal.log(f"=== T13c {'PASS' if total else 'FAIL'} (A={rA} B={rB}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
