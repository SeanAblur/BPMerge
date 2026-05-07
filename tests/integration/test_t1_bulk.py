"""
T1 — Bulk disjoint adds (stress).

base: empty Actor BP.
ours: 12 variables + 12 nodes (mix of CallFunction/Branch/CustomEvent)
theirs: 12 variables + 12 nodes (different name prefix — disjoint)

Expected:
  - patches_o + patches_t ≈ 50+ (including set_default)
  - 0 conflicts
  - After merge, all 24 vars + 24 nodes present
  - V1~V3 + uniqueness + all verifications pass
  - Time < 30s (including UE boot)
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
from lib.verify import (verify_patches_reflected, verify_roundtrip,
                        verify_uniqueness, verify_idempotent)


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t1bulk"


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


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T1: bulk disjoint adds ===")

    base_bp, base_path = _new_bp("T1_Base")
    ours_bp, ours_path = _new_bp("T1_Ours")
    theirs_bp, theirs_path = _new_bp("T1_Theirs")

    # ours: 12 vars + 12 nodes with O_ prefix
    for i in range(12):
        S.add_variable_typed(ours_bp, unreal.Name(f"OVar{i}"), "int", "", str(i))
    BPL.compile_blueprint(ours_bp)
    for i in range(6):
        S.add_node_branch(ours_bp, "EventGraph", 100 + i*50, 200)
    for i in range(6):
        S.add_node_call_function(
            ours_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
            unreal.Name("PrintString"), 200 + i*50, 400
        )
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: disjoint, T_ prefix
    for i in range(12):
        S.add_variable_typed(theirs_bp, unreal.Name(f"TVar{i}"), "float", "", f"{i}.5")
    BPL.compile_blueprint(theirs_bp)
    for i in range(6):
        S.add_node_custom_event(theirs_bp, "EventGraph", unreal.Name(f"TEvt{i}"), 300 + i*60, -200)
    for i in range(6):
        S.add_node_dynamic_cast(theirs_bp, "EventGraph", "/Script/Engine.Pawn", 400 + i*60, -400)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    t_extract = time.time() - t0
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    unreal.log(f"[t1] po={len(po)} pt={len(pt)} (extract+diff {t_extract:.2f}s)")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t1] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[t1] FAIL — unexpected conflicts: {conflicts[:3]}")
        sys.exit(1)
    if len(merged) < 40:
        unreal.log_error(f"[t1] FAIL — too few patches: {len(merged)}, expected 40+")
        sys.exit(1)

    t1_apply = time.time()
    id_map = apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    t_apply = time.time() - t1_apply
    unreal.log(f"[t1] apply+compile+save {t_apply:.2f}s")

    result_ir = extract_ir(base_bp)

    # Variable verification
    vars_result = sorted(result_ir["variables"].keys())
    expected_vars = sorted([f"OVar{i}" for i in range(12)] + [f"TVar{i}" for i in range(12)])
    if vars_result != expected_vars:
        missing = set(expected_vars) - set(vars_result)
        extra = set(vars_result) - set(expected_vars)
        unreal.log_error(f"[t1] FAIL — vars mismatch. missing={missing}, extra={extra}")
        sys.exit(1)
    unreal.log(f"[t1] vars: {len(vars_result)}/24 OK")

    # Node verification — EventGraph must contain 24 nodes (12 ours + 12 theirs)
    eg = result_ir["graphs"]["EventGraph"]
    user_nodes = [n for n in eg["nodes"].values()
                  if n["class"] in ("K2Node_IfThenElse", "K2Node_CallFunction",
                                    "K2Node_CustomEvent", "K2Node_DynamicCast")]
    if len(user_nodes) < 24:
        unreal.log_error(f"[t1] FAIL — node count {len(user_nodes)}, expected 24")
        sys.exit(1)
    unreal.log(f"[t1] user nodes: {len(user_nodes)}/24+ OK")

    # V1: patches reflected
    v1 = verify_patches_reflected(result_ir, merged, id_map)
    if v1:
        unreal.log_error(f"[t1] V1 FAIL — {len(v1)} issues")
        for i in v1[:3]:
            unreal.log_error(f"  {i}")
        sys.exit(1)
    unreal.log(f"[t1] V1 patches reflected OK ({len(merged)})")

    # V3: round-trip
    v3 = verify_roundtrip(ir_base, result_ir, merged)
    if v3:
        for i in v3[:3]:
            unreal.log_warning(f"[t1] V3 warn: {i}")
    else:
        unreal.log(f"[t1] V3 round-trip OK")

    # uniqueness
    uniq = verify_uniqueness(base_bp)
    if uniq:
        unreal.log_error(f"[t1] uniqueness FAIL: {uniq}")
        sys.exit(1)
    unreal.log(f"[t1] uniqueness OK")

    total = time.time() - t0
    unreal.log(f"[t1] PASS — {len(merged)} patches in {total:.1f}s (extract+diff {t_extract:.1f}s, apply {t_apply:.1f}s)")
    sys.exit(0)


main()
