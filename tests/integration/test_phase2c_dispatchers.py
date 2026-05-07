"""
Phase 2c verification: Event Dispatcher (multicast delegate) merge.

Case 1 (auto-merge): empty base BP. ours: +OnSomethingOurs. theirs: +OnSomethingTheirs. -> both.
Case 2 (graph_kind_clash): one side function, other side dispatcher with the same name -> conflict.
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

PHASE2C_DIR = "/Game/_BPMerge/_phase2c"


def _ensure_dir():
    if not EAL.does_directory_exist(PHASE2C_DIR):
        EAL.make_directory(PHASE2C_DIR)


def _new_bp(name):
    path = f"{PHASE2C_DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, PHASE2C_DIR, unreal.Blueprint, factory)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def case_disjoint_dispatchers():
    unreal.log("=== Case 1: disjoint event dispatchers ===")
    base_bp, base_path = _new_bp("C1_Base")
    ours_bp, _ = _new_bp("C1_Ours")
    theirs_bp, _ = _new_bp("C1_Theirs")

    S.add_event_dispatcher(ours_bp, unreal.Name("OnOurs"))
    BPL.compile_blueprint(ours_bp)
    S.add_event_dispatcher(theirs_bp, unreal.Name("OnTheirs"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    unreal.log(f"[c1] base graphs={sorted(ir_base['graphs'].keys())}")
    unreal.log(f"[c1] ours graphs={sorted(ir_ours['graphs'].keys())}")
    unreal.log(f"[c1] theirs graphs={sorted(ir_theirs['graphs'].keys())}")
    # delegate kinds
    unreal.log(f"[c1] ours delegate? {[g for g, v in ir_ours['graphs'].items() if v.get('kind') == 'delegate']}")

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[c1] po-ops={[(p['op'], p.get('kind', '')) for p in po]}")
    unreal.log(f"[c1] pt-ops={[(p['op'], p.get('kind', '')) for p in pt]}")
    unreal.log(f"[c1] merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[c1] FAIL — unexpected conflicts: {conflicts}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    result = extract_ir(base_bp)
    has_ours = "OnOurs" in result["graphs"]
    has_theirs = "OnTheirs" in result["graphs"]
    delegate_kinds = [v.get("kind") for k, v in result["graphs"].items() if k in ("OnOurs", "OnTheirs")]
    ok = has_ours and has_theirs and all(k == "delegate" for k in delegate_kinds)
    unreal.log(f"[c1] result has OnOurs={has_ours} OnTheirs={has_theirs} kinds={delegate_kinds} — {'PASS' if ok else 'FAIL'}")
    return ok


def case_kind_clash():
    """Same name — ours is function, theirs is dispatcher -> graph_kind_clash."""
    unreal.log("=== Case 2: graph_kind_clash (function vs dispatcher) ===")
    base_bp, _ = _new_bp("C2_Base")
    ours_bp, _ = _new_bp("C2_Ours")
    theirs_bp, _ = _new_bp("C2_Theirs")

    S.add_function_graph(ours_bp, unreal.Name("DoIt"))
    BPL.compile_blueprint(ours_bp)
    S.add_event_dispatcher(theirs_bp, unreal.Name("DoIt"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    _, conflicts = merge_patches(po, pt)
    has = any(c["reason"] == "graph_kind_clash" for c in conflicts)
    unreal.log(f"[c2] conflicts={[c['reason'] for c in conflicts]} — {'PASS' if has else 'FAIL'}")
    return has


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_disjoint_dispatchers()
    r2 = case_kind_clash()
    total = r1 and r2
    unreal.log(f"=== Phase 2c {'PASS' if total else 'FAIL'} (case1={r1} case2={r2}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
