"""
Phase 3a verification: widget property + slot property merge.

Case 1 (auto-merge): base widget BP with TextBlock + Border. ours: change TextBlock.Text. theirs: change Border (slot). -> both.
Case 2 (widget_prop_clash): both sides change the same widget+property to different values -> conflict.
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

PHASE3_DIR = "/Game/_BPMerge/_phase3"


def _ensure_dir():
    if not EAL.does_directory_exist(PHASE3_DIR):
        EAL.make_directory(PHASE3_DIR)


def _new_wbp(name):
    """Simple widget BP — root=VerticalBox, child=TextBlock 'TB1'."""
    path = f"{PHASE3_DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.WidgetBlueprintFactory()
    try:
        factory.set_editor_property("parent_class", unreal.UserWidget)
    except Exception:
        try:
            factory.set_editor_property("ParentClass", unreal.UserWidget)
        except Exception:
            pass
    wbp = ATH.get_asset_tools().create_asset(name, PHASE3_DIR, unreal.WidgetBlueprint, factory)
    if not wbp:
        unreal.log_error(f"Failed to create WBP: {path}")
        return None, path
    # root VerticalBox + TextBlock child
    root_vb = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("RootVB"))
    WTL.set_widget_tree_root(wbp, root_vb)
    tb = WTL.construct_widget_in_tree(wbp, unreal.TextBlock, unreal.Name("TB1"))
    WTL.set_widget_is_variable(tb, True)
    WTL.add_child_to_panel(root_vb, tb)
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def case_disjoint_widget_props():
    unreal.log("=== Case 1: disjoint widget props ===")
    base_bp, base_path = _new_wbp("C1_Base")
    ours_bp, _ = _new_wbp("C1_Ours")
    theirs_bp, _ = _new_wbp("C1_Theirs")
    if not (base_bp and ours_bp and theirs_bp):
        return False

    # ours: TB1.Text = "Hello Ours"
    S.set_widget_property(ours_bp, unreal.Name("TB1"), unreal.Name("Text"),
                          'NSLOCTEXT("[]", "", "Hello Ours")')
    BPL.compile_blueprint(ours_bp)
    # theirs: change TB1's slot.Padding (VerticalBoxSlot's Padding is FMargin)
    S.set_widget_slot_property(theirs_bp, unreal.Name("TB1"), unreal.Name("Padding"),
                               "(Left=10.000000,Top=5.000000,Right=10.000000,Bottom=5.000000)")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    unreal.log(f"[c1] base widgets={list(ir_base.get('widgets', {}).keys())}")
    unreal.log(f"[c1] ours TB1.props.Text? {'Text' in ir_ours.get('widgets', {}).get('TB1', {}).get('props', {})}")
    unreal.log(f"[c1] theirs TB1.slot.Padding? {'Padding' in ir_theirs.get('widgets', {}).get('TB1', {}).get('slot_props', {})}")

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[c1] po-ops={[p['op'] for p in po]}")
    unreal.log(f"[c1] pt-ops={[p['op'] for p in pt]}")
    unreal.log(f"[c1] merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[c1] FAIL — unexpected conflicts: {conflicts}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    result = extract_ir(base_bp)
    tb_props = result.get("widgets", {}).get("TB1", {}).get("props", {})
    tb_slot = result.get("widgets", {}).get("TB1", {}).get("slot_props", {})
    unreal.log(f"[c1] result TB1 props.Text={tb_props.get('Text')!r}")
    unreal.log(f"[c1] result TB1 slot.Padding={tb_slot.get('Padding')!r}")

    has_text = "Hello Ours" in tb_props.get("Text", "")
    has_padding = "Padding" in tb_slot
    ok = has_text and has_padding
    unreal.log(f"[c1] {'PASS' if ok else 'FAIL'} — text={has_text} padding={has_padding}")
    return ok


def case_widget_prop_clash():
    unreal.log("=== Case 2: widget_prop_clash ===")
    base_bp, _ = _new_wbp("C2_Base")
    ours_bp, _ = _new_wbp("C2_Ours")
    theirs_bp, _ = _new_wbp("C2_Theirs")
    if not (base_bp and ours_bp and theirs_bp):
        return False

    S.set_widget_property(ours_bp, unreal.Name("TB1"), unreal.Name("Text"),
                          'NSLOCTEXT("[]", "", "Ours version")')
    BPL.compile_blueprint(ours_bp)
    S.set_widget_property(theirs_bp, unreal.Name("TB1"), unreal.Name("Text"),
                          'NSLOCTEXT("[]", "", "Theirs version")')
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    _, conflicts = merge_patches(po, pt)
    has = any(c["reason"] == "widget_prop_clash" for c in conflicts)
    unreal.log(f"[c2] conflicts={[c['reason'] for c in conflicts]} — {'PASS' if has else 'FAIL'}")
    return has


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_disjoint_widget_props()
    r2 = case_widget_prop_clash()
    total = r1 and r2
    unreal.log(f"=== Phase 3a {'PASS' if total else 'FAIL'} (case1={r1} case2={r2}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
