"""
T17 - Diamond merge.

Branching from base:
  - ours: add function graph "Helper" + PrintString inside it.
  - theirs: same - add function graph "Helper" + PrintString inside it.

Both sides express the same intent with the same result. The merge must dedup so it happens only once - no conflict.

Key: even when both sides make the same change, dedup must be deterministic. add_id_collision must not occur (same class+meta+pos).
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

DIR = "/Game/_BPMerge/_t17diamond"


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


def _add_helper(bp, path):
    """Both sides identically add a helper function graph + PrintString."""
    S.add_function_graph(bp, unreal.Name("Helper"))
    BPL.compile_blueprint(bp)
    S.add_node_call_function(
        bp, "Helper", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 100, 100
    )
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T17: diamond merge (same helper on both sides) ===")

    base_bp, base_path = _new_bp("T17_Base")
    ours_bp, ours_path = _new_bp("T17_Ours")
    theirs_bp, theirs_path = _new_bp("T17_Theirs")

    _add_helper(ours_bp, ours_path)
    _add_helper(theirs_bp, theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t17] po={len(po)} pt={len(pt)} (same intent on both sides)")
    unreal.log(f"[t17] po ops: {[p['op'] for p in po]}")

    # po and pt have the same op sequence - dedup at merge time
    if len(po) != len(pt):
        unreal.log_error(f"[t17] FAIL - po({len(po)}) != pt({len(pt)}), broke 'same change on both sides' assumption")
        sys.exit(1)

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t17] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[t17] FAIL - same change should not conflict: {conflicts}")
        sys.exit(1)
    if len(merged) != len(po):
        unreal.log_error(f"[t17] FAIL - dedup expected {len(po)}, got {len(merged)}")
        sys.exit(1)

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "Helper" not in result["graphs"]:
        unreal.log_error(f"[t17] FAIL - Helper graph missing")
        sys.exit(1)
    helper_nodes = result["graphs"]["Helper"]["nodes"]
    cf_count = sum(1 for n in helper_nodes.values() if n["class"] == "K2Node_CallFunction")
    unreal.log(f"[t17] Helper has {cf_count} CallFunction nodes (expected 1 - dedup)")
    if cf_count != 1:
        unreal.log_error(f"[t17] FAIL - expected exactly 1 PrintString, got {cf_count}")
        sys.exit(1)

    unreal.log(f"[t17] PASS - diamond merge dedup correctly ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
