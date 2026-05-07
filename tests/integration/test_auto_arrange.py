"""
Phase 3c — auto-arrange overlap resolution verification.

Case A: deliberately create 2 nodes at the same pos and call arrange_overlaps -> verify shifts occur.
Case B: all distinct pos -> 0 shifts.
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.extract_ir import extract_ir
from lib.auto_arrange import arrange_overlaps


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_arrtest"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def _ev_graph(bp):
    """Extract the first EventGraph (typically named 'EventGraph')."""
    ir = extract_ir(bp)
    for g in ir.get("graphs", {}):
        if "Event" in g or g.lower().startswith("event"):
            return g
    return list(ir.get("graphs", {}).keys())[0] if ir.get("graphs") else "EventGraph"


def case_overlap():
    unreal.log("=== Case A: overlap detected ===")
    bp, path = _new_bp("A_Overlap")
    g = _ev_graph(bp)

    # Add 3 nodes at the same position (100, 200) — branch nodes (K2Node_IfThenElse).
    n1 = S.add_node_branch(bp, g, 100, 200)
    n2 = S.add_node_branch(bp, g, 100, 200)
    n3 = S.add_node_branch(bp, g, 100, 200)
    BPL.compile_blueprint(bp)

    ir_before = extract_ir(bp)
    pos_before = [tuple(ir_before["graphs"][g]["nodes"][n].get("pos", (0, 0))) for n in [n1, n2, n3]]
    unreal.log(f"[A] before: {pos_before}")

    shifts = arrange_overlaps(bp)
    unreal.log(f"[A] shifts={len(shifts)}")
    BPL.compile_blueprint(bp)

    ir_after = extract_ir(bp)
    pos_after = [tuple(ir_after["graphs"][g]["nodes"][n].get("pos", (0, 0))) for n in [n1, n2, n3]]
    unreal.log(f"[A] after:  {pos_after}")

    if len(set(pos_after)) != 3:
        unreal.log_error(f"[A] FAIL — still overlap after arrange: {pos_after}")
        return False
    if len(shifts) < 2:
        unreal.log_error(f"[A] FAIL — expected ≥2 shifts, got {len(shifts)}")
        return False
    unreal.log(f"[A] PASS — {len(shifts)} shifts, all 3 nodes at distinct pos")
    return True


def case_no_overlap():
    unreal.log("=== Case B: no overlap ===")
    bp, path = _new_bp("B_NoOverlap")
    g = _ev_graph(bp)
    S.add_node_branch(bp, g, 100, 200)
    S.add_node_branch(bp, g, 500, 200)
    S.add_node_branch(bp, g, 900, 200)
    BPL.compile_blueprint(bp)

    shifts = arrange_overlaps(bp)
    if shifts:
        unreal.log_error(f"[B] FAIL — unexpected shifts: {shifts}")
        return False
    unreal.log(f"[B] PASS — no shifts as expected")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_overlap()
    rB = case_no_overlap()
    total = rA and rB
    unreal.log(f"=== Phase 3c {'PASS' if total else 'FAIL'} (A={rA} B={rB}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
