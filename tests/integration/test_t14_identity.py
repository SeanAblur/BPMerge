"""
T14 - Identity merge. Verifies the merge identity element (no-op).

A: base==ours, only theirs changes -> merged result is semantically equivalent to theirs.
B: base==theirs, only ours changes -> merged result is semantically equivalent to ours.
C: base==ours==theirs (no change at all) -> patches=[], merged=[], conflicts=[].

These are the identity element of the merge algebra - trivial but easy to break in regressions, so we check.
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

DIR = "/Game/_BPMerge/_t14id"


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


def _add_node(bp):
    """Apply one consistent change."""
    S.add_variable_typed(bp, unreal.Name("X"), "int", "", "42")
    BPL.compile_blueprint(bp)
    S.add_node_call_function(
        bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 0, 0
    )
    BPL.compile_blueprint(bp)


def case_A_base_eq_ours():
    """base==ours, only theirs changes -> merged == theirs ops."""
    unreal.log("=== T14-A: base == ours ===")
    base_bp, base_path = _new_bp("T14A_Base")
    ours_bp, _ = _new_bp("T14A_Ours")    # no change
    theirs_bp, _ = _new_bp("T14A_Theirs")
    _add_node(theirs_bp)
    EAL.save_asset(_path_of(theirs_bp))

    ir_b = extract_ir(base_bp)
    po = diff_ir(ir_b, extract_ir(ours_bp))
    pt = diff_ir(ir_b, extract_ir(theirs_bp))
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t14A] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if po:
        unreal.log_error(f"[t14A] FAIL - base==ours expected po=[], got {len(po)}")
        return False
    if conflicts:
        unreal.log_error(f"[t14A] FAIL - unexpected conflicts: {conflicts}")
        return False
    if len(merged) != len(pt):
        unreal.log_error(f"[t14A] FAIL - merged({len(merged)}) != pt({len(pt)})")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    result = extract_ir(base_bp)
    if "X" not in result["variables"]:
        unreal.log_error(f"[t14A] FAIL - theirs change not applied")
        return False
    unreal.log(f"[t14A] PASS - merged result == theirs change")
    return True


def case_B_base_eq_theirs():
    """base==theirs, only ours changes -> merged == ours ops."""
    unreal.log("=== T14-B: base == theirs ===")
    base_bp, base_path = _new_bp("T14B_Base")
    ours_bp, _ = _new_bp("T14B_Ours")
    _add_node(ours_bp)
    EAL.save_asset(_path_of(ours_bp))
    theirs_bp, _ = _new_bp("T14B_Theirs")  # no change

    ir_b = extract_ir(base_bp)
    po = diff_ir(ir_b, extract_ir(ours_bp))
    pt = diff_ir(ir_b, extract_ir(theirs_bp))
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t14B] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if pt:
        unreal.log_error(f"[t14B] FAIL - base==theirs expected pt=[], got {len(pt)}")
        return False
    if conflicts:
        return False
    if len(merged) != len(po):
        unreal.log_error(f"[t14B] FAIL - merged({len(merged)}) != po({len(po)})")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    result = extract_ir(base_bp)
    if "X" not in result["variables"]:
        return False
    unreal.log(f"[t14B] PASS - merged result == ours change")
    return True


def case_C_all_equal():
    """base==ours==theirs -> all empty patches."""
    unreal.log("=== T14-C: all equal (no-op) ===")
    base_bp, _ = _new_bp("T14C_Base")
    ours_bp, _ = _new_bp("T14C_Ours")
    theirs_bp, _ = _new_bp("T14C_Theirs")

    ir_b = extract_ir(base_bp)
    po = diff_ir(ir_b, extract_ir(ours_bp))
    pt = diff_ir(ir_b, extract_ir(theirs_bp))
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t14C] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if po or pt or merged or conflicts:
        unreal.log_error(f"[t14C] FAIL - expected all empty, got po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")
        return False
    unreal.log(f"[t14C] PASS - true no-op")
    return True


def _path_of(bp):
    return bp.get_path_name().split(".")[0]


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_A_base_eq_ours()
    rB = case_B_base_eq_theirs()
    rC = case_C_all_equal()
    total = rA and rB and rC
    unreal.log(f"=== T14 {'PASS' if total else 'FAIL'} (A={rA} B={rB} C={rC}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
