"""
T12 - Heavy stress: 250 nodes + 100 disjoint variables.

base: empty Actor BP.
ours: 50 vars + 100 nodes (Branch 50 + CallFunction 50)
theirs: 50 vars + 150 nodes (CustomEvent 50 + DynamicCast 50 + GetSubsystem 50)

Expected:
  - patches_o 100+, patches_t 150+
  - merged 250+ ops (more if set_default is included)
  - extract+diff < 10s, apply < 5s
  - V1 patches reflected OK
  - V3 round-trip OK
  - compile UpToDate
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
from lib.verify import verify_patches_reflected, verify_roundtrip, verify_uniqueness


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t12heavy"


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
    t_total = time.time()
    unreal.log("=== T12: heavy stress ===")

    base_bp, base_path = _new_bp("T12_Base")
    ours_bp, ours_path = _new_bp("T12_Ours")
    theirs_bp, theirs_path = _new_bp("T12_Theirs")

    t0 = time.time()
    # ours: 50 vars + 50 Branch + 50 CallFunction
    for i in range(50):
        S.add_variable_typed(ours_bp, unreal.Name(f"OV{i}"), "int", "", str(i))
    BPL.compile_blueprint(ours_bp)
    for i in range(50):
        S.add_node_branch(ours_bp, "EventGraph", i*40, 100)
    for i in range(50):
        S.add_node_call_function(
            ours_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
            unreal.Name("PrintString"), i*40, 300
        )
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)
    t_setup_o = time.time() - t0
    unreal.log(f"[t12] ours setup: {t_setup_o:.1f}s")

    t0 = time.time()
    for i in range(50):
        S.add_variable_typed(theirs_bp, unreal.Name(f"TV{i}"), "float", "", f"{i}.5")
    BPL.compile_blueprint(theirs_bp)
    for i in range(75):
        S.add_node_custom_event(theirs_bp, "EventGraph", unreal.Name(f"TE{i}"), i*40, -100)
    for i in range(75):
        S.add_node_dynamic_cast(theirs_bp, "EventGraph", "/Script/Engine.Pawn", i*40, -300)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)
    t_setup_t = time.time() - t0
    unreal.log(f"[t12] theirs setup: {t_setup_t:.1f}s")

    t0 = time.time()
    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    t_extract = time.time() - t0
    unreal.log(f"[t12] extract 3 IRs: {t_extract:.2f}s")

    t0 = time.time()
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    t_merge = time.time() - t0
    unreal.log(f"[t12] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)} ({t_merge:.2f}s)")
    if conflicts:
        unreal.log_error(f"[t12] FAIL - conflicts: {conflicts[:3]}")
        sys.exit(1)
    if len(merged) < 200:
        unreal.log_error(f"[t12] FAIL - too few patches: {len(merged)}, expected 200+")
        sys.exit(1)

    t0 = time.time()
    id_map = apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    t_apply = time.time() - t0
    unreal.log(f"[t12] apply+compile+save: {t_apply:.2f}s")

    t0 = time.time()
    result_ir = extract_ir(base_bp)
    t_post_extract = time.time() - t0
    unreal.log(f"[t12] post-merge extract: {t_post_extract:.2f}s")

    # V1
    t0 = time.time()
    v1 = verify_patches_reflected(result_ir, merged, id_map)
    t_v1 = time.time() - t0
    if v1:
        unreal.log_error(f"[t12] V1 FAIL - {len(v1)} issues")
        for i in v1[:3]:
            unreal.log_error(f"  {i}")
        sys.exit(1)
    unreal.log(f"[t12] V1 OK ({t_v1:.2f}s)")

    # V3
    t0 = time.time()
    v3 = verify_roundtrip(ir_base, result_ir, merged)
    t_v3 = time.time() - t0
    unreal.log(f"[t12] V3 {len(v3)} warns ({t_v3:.2f}s)")

    # uniqueness
    uniq = verify_uniqueness(base_bp)
    if uniq:
        unreal.log_error(f"[t12] uniqueness FAIL: {uniq}")
        sys.exit(1)

    status = S.get_blueprint_compile_status(base_bp)
    unreal.log(f"[t12] compile status: {status}")
    if status == "Error":
        unreal.log_error(f"[t12] FAIL - compile Error")
        sys.exit(1)

    # Node count
    eg = result_ir["graphs"]["EventGraph"]
    user_nodes = [n for n in eg["nodes"].values()
                  if n["class"] in ("K2Node_IfThenElse", "K2Node_CallFunction",
                                    "K2Node_CustomEvent", "K2Node_DynamicCast")]
    var_count = len(result_ir["variables"])
    unreal.log(f"[t12] result: {len(user_nodes)} user nodes + {var_count} vars")
    if var_count < 100:
        unreal.log_error(f"[t12] FAIL - vars {var_count}, expected 100")
        sys.exit(1)
    if len(user_nodes) < 250:
        unreal.log_error(f"[t12] FAIL - user nodes {len(user_nodes)}, expected 250")
        sys.exit(1)
    # 100 ours (50 branch + 50 callFunc) + 150 theirs (75 customEvt + 75 cast) = 250 user nodes

    total = time.time() - t_total
    unreal.log(f"[t12] PASS - {len(merged)} patches, total {total:.1f}s "
               f"(extract {t_extract:.1f}s, merge {t_merge:.2f}s, apply {t_apply:.1f}s, V1 {t_v1:.1f}s)")
    sys.exit(0)


main()
