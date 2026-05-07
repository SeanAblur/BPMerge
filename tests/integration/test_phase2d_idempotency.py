"""
Phase 2d V7 — idempotency.

Re-applying the same patches to a BP that already received the merged result must not change the resulting IR.

Method:
  1. Build a variable-disjoint-rename scenario from base + branched ours/theirs (same helper as Phase 2.5e).
  2. diff -> merge_patches -> apply_patches (1st).
  3. result_ir_1 = extract_ir.
  4. Re-apply the same patches (2nd) — collisional ops should be skipped or have identical effect.
  5. result_ir_2 = extract_ir.
  6. diff(result_ir_1, result_ir_2) must be empty.

Bonus: add_node case — add a variable to a simple BP, then add it again -> the second call must be a no-op or dedup (apply-side logic).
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
from lib.verify import verify_idempotent


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_phase2d"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name, base_vars=None):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    for v in (base_vars or []):
        S.add_variable_typed(bp, unreal.Name(v[0]), v[1], "", v[2])
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def _branch_bp(name, base_vars, base_bp):
    """Branch simulation — force-inject VarGuid."""
    bp, path = _new_bp(name, base_vars)
    base_ir = extract_ir(base_bp)
    for v in base_vars:
        guid = base_ir["variables"][v[0]]["guid"]
        S.override_variable_guid(bp, unreal.Name(v[0]), guid)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def case_rename_idempotent():
    """Apply mixed rename + add patches twice."""
    unreal.log("=== Case I1: rename idempotency ===")
    base_vars = [("Speed", "float", "1.0"), ("Counter", "int", "0")]
    base_bp, base_path = _new_bp("I1_Base", base_vars)
    ours_bp, _ = _branch_bp("I1_Ours", base_vars, base_bp)
    theirs_bp, _ = _branch_bp("I1_Theirs", base_vars, base_bp)

    S.rename_variable(ours_bp, unreal.Name("Speed"), unreal.Name("Velocity"))
    BPL.compile_blueprint(ours_bp)
    S.add_variable_typed(theirs_bp, unreal.Name("Health"), "float", "", "100.0")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[I1] FAIL — conflicts: {conflicts}")
        return False

    # 1st apply
    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    ir_1 = extract_ir(base_bp)
    unreal.log(f"[I1] after 1st apply: vars={sorted(ir_1['variables'].keys())}")

    # 2nd apply — same patches
    try:
        apply_patches(base_bp, merged)
    except Exception as e:
        unreal.log_error(f"[I1] FAIL — 2nd apply raised: {e!r}")
        return False
    BPL.compile_blueprint(base_bp)
    ir_2 = extract_ir(base_bp)

    issues = verify_idempotent(ir_1, ir_2)
    if issues:
        for x in issues:
            unreal.log_error(f"[I1] {x}")
        return False
    unreal.log(f"[I1] PASS — idempotent (vars={sorted(ir_2['variables'].keys())})")
    return True


def case_addvar_idempotent():
    """Idempotency with add_variable only."""
    unreal.log("=== Case I2: add_variable idempotency ===")
    base_bp, base_path = _new_bp("I2_Base", [])
    ours_bp, _ = _new_bp("I2_Ours", [])

    S.add_variable_typed(ours_bp, unreal.Name("X"), "int", "", "42")
    BPL.compile_blueprint(ours_bp)

    po = diff_ir(extract_ir(base_bp), extract_ir(ours_bp))
    apply_patches(base_bp, po)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    ir_1 = extract_ir(base_bp)

    # 2nd apply — applying add_variable twice should be skipped or updated by the cpp helper
    try:
        apply_patches(base_bp, po)
    except Exception as e:
        unreal.log_error(f"[I2] FAIL — 2nd apply raised: {e!r}")
        return False
    BPL.compile_blueprint(base_bp)
    ir_2 = extract_ir(base_bp)

    issues = verify_idempotent(ir_1, ir_2)
    if issues:
        for x in issues:
            unreal.log_error(f"[I2] {x}")
        return False
    unreal.log(f"[I2] PASS — idempotent")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_rename_idempotent()
    r2 = case_addvar_idempotent()
    total = r1 and r2
    unreal.log(f"=== Phase 2d V7 {'PASS' if total else 'FAIL'} (i1={r1} i2={r2}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
