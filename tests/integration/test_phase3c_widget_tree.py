"""
Phase 3c verification: widget add/remove merge.

Case 1 (auto-merge): empty base root. ours: +TB1 (TextBlock). theirs: +TB2 (TextBlock). -> both.
Case 2 (widget_class_clash): same name on both sides with different class -> conflict.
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

PHASE3C_DIR = "/Game/_BPMerge/_phase3c"


def _ensure_dir():
    if not EAL.does_directory_exist(PHASE3C_DIR):
        EAL.make_directory(PHASE3C_DIR)


def _new_wbp(name):
    """Simple widget BP — root=VerticalBox only. Child widgets are added per case."""
    path = f"{PHASE3C_DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.WidgetBlueprintFactory()
    try:
        factory.set_editor_property("parent_class", unreal.UserWidget)
    except Exception:
        pass
    wbp = ATH.get_asset_tools().create_asset(name, PHASE3C_DIR, unreal.WidgetBlueprint, factory)
    if not wbp:
        return None, path
    root_vb = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("RootVB"))
    WTL.set_widget_tree_root(wbp, root_vb)
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def case_disjoint_widget_adds():
    unreal.log("=== Case 1: disjoint widget adds ===")
    base_bp, base_path = _new_wbp("C1_Base")
    ours_bp, _ = _new_wbp("C1_Ours")
    theirs_bp, _ = _new_wbp("C1_Theirs")
    if not (base_bp and ours_bp and theirs_bp):
        return False

    # ours: +TB1 (TextBlock) under RootVB
    S.add_widget(ours_bp, unreal.Name("TB1"), "/Script/UMG.TextBlock", unreal.Name("RootVB"))
    BPL.compile_blueprint(ours_bp)
    # theirs: +TB2 (TextBlock) under RootVB
    S.add_widget(theirs_bp, unreal.Name("TB2"), "/Script/UMG.TextBlock", unreal.Name("RootVB"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    unreal.log(f"[c1] base widgets={sorted(ir_base.get('widgets', {}).keys())}")
    unreal.log(f"[c1] ours widgets={sorted(ir_ours.get('widgets', {}).keys())}")
    unreal.log(f"[c1] theirs widgets={sorted(ir_theirs.get('widgets', {}).keys())}")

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
    keys = set(result.get("widgets", {}).keys())
    expected = {"RootVB", "TB1", "TB2"}
    ok = expected.issubset(keys)
    unreal.log(f"[c1] result widgets={sorted(keys)} — {'PASS' if ok else 'FAIL'}")
    return ok


def case_widget_class_clash():
    unreal.log("=== Case 2: widget_class_clash ===")
    base_bp, _ = _new_wbp("C2_Base")
    ours_bp, _ = _new_wbp("C2_Ours")
    theirs_bp, _ = _new_wbp("C2_Theirs")
    if not (base_bp and ours_bp and theirs_bp):
        return False

    S.add_widget(ours_bp, unreal.Name("X"), "/Script/UMG.TextBlock", unreal.Name("RootVB"))
    BPL.compile_blueprint(ours_bp)
    S.add_widget(theirs_bp, unreal.Name("X"), "/Script/UMG.Button", unreal.Name("RootVB"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    _, conflicts = merge_patches(po, pt)
    has = any(c["reason"] == "widget_class_clash" for c in conflicts)
    unreal.log(f"[c2] conflicts={[c['reason'] for c in conflicts]} — {'PASS' if has else 'FAIL'}")
    return has


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_disjoint_widget_adds()
    r2 = case_widget_class_clash()
    total = r1 and r2
    unreal.log(f"=== Phase 3c {'PASS' if total else 'FAIL'} (case1={r1} case2={r2}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
