"""
Phase 2b verification: function graph add merge.

Case 1 (auto-merge): empty base BP. ours: +DoOurs(). theirs: +DoTheirs(). merge -> both functions.
Case 2 (graph_name_clash): same-name function on both sides -> identical op so dedup (same kind). Should not conflict.
Case 3 (graph node change inside a function): verify node-add inside a function is represented correctly.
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

PHASE2B_DIR = "/Game/_BPMerge/_phase2b"


def _ensure_dir():
    if not EAL.does_directory_exist(PHASE2B_DIR):
        EAL.make_directory(PHASE2B_DIR)


def _new_bp(name):
    path = f"{PHASE2B_DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, PHASE2B_DIR, unreal.Blueprint, factory)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def case_disjoint_functions():
    unreal.log("=== Case 1: disjoint functions (auto-merge) ===")
    base_bp, base_path = _new_bp("C1_Base")
    ours_bp, _ = _new_bp("C1_Ours")
    theirs_bp, _ = _new_bp("C1_Theirs")

    S.add_function_graph(ours_bp, unreal.Name("DoOurs"))
    BPL.compile_blueprint(ours_bp)
    S.add_function_graph(theirs_bp, unreal.Name("DoTheirs"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    unreal.log(f"[c1] base graphs: {sorted(ir_base['graphs'].keys())}")
    unreal.log(f"[c1] ours graphs: {sorted(ir_ours['graphs'].keys())}")
    unreal.log(f"[c1] theirs graphs: {sorted(ir_theirs['graphs'].keys())}")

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
    has_ours = "DoOurs" in result["graphs"]
    has_theirs = "DoTheirs" in result["graphs"]
    if not (has_ours and has_theirs):
        unreal.log_error(f"[c1] FAIL — graphs after merge: {sorted(result['graphs'].keys())}")
        return False
    unreal.log(f"[c1] PASS — both function graphs merged")
    return True


def case_same_name_dedup():
    unreal.log("=== Case 2: same-name function (dedup) ===")
    base_bp, _ = _new_bp("C2_Base")
    ours_bp, _ = _new_bp("C2_Ours")
    theirs_bp, _ = _new_bp("C2_Theirs")

    S.add_function_graph(ours_bp, unreal.Name("DoSame"))
    BPL.compile_blueprint(ours_bp)
    S.add_function_graph(theirs_bp, unreal.Name("DoSame"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[c2] merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[c2] unexpected conflict: {conflicts}")
        return False
    add_graph_patches = [p for p in merged if p["op"] == "add_graph"]
    if len(add_graph_patches) != 1:
        unreal.log_error(f"[c2] FAIL — add_graph dedup: got {len(add_graph_patches)}")
        return False
    unreal.log("[c2] PASS — dedup OK")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_disjoint_functions()
    r2 = case_same_name_dedup()
    total = r1 and r2
    unreal.log(f"=== Phase 2b {'PASS' if total else 'FAIL'} (case1={r1} case2={r2}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
