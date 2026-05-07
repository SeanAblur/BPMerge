"""
Phase 2.5e — GUID-based variable rename detection verification.

Case 1 (auto-merge): base = {Speed, Counter}. ours: Speed -> Velocity. theirs: Counter -> Count. -> both.
Case 2 (dedup): both sides rename the same variable to the same name. 1 op.
Case 3 (var_rename_clash): same variable renamed to different names -> conflict.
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

DIR = "/Game/_BPMerge/_phase25e"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name, base_vars=None):
    """Create a new Actor BP and add base_vars list[(name, type, default)]."""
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
    """Branch simulation — create a new BP with the same base_vars, then force-inject the base's VarGuid.

    Reasoning: mid-session, EAL.duplicate_asset regenerates VarGuid in PostDuplicate,
    and a filesystem binary copy isn't picked up by AssetRegistry mid-session.
    Workaround: cpp helper OverrideVariableGuid — test-only.
    """
    bp, path = _new_bp(name, base_vars)
    base_ir = extract_ir(base_bp)
    for v in base_vars:
        guid = base_ir["variables"][v[0]]["guid"]
        S.override_variable_guid(bp, unreal.Name(v[0]), guid)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def case_disjoint_rename():
    unreal.log("=== Case 1: disjoint rename ===")
    base_vars = [("Speed", "float", "1.0"), ("Counter", "int", "0")]
    base_bp, base_path = _new_bp("C1_Base", base_vars)
    ours_bp, _ = _branch_bp("C1_Ours", base_vars, base_bp)
    theirs_bp, _ = _branch_bp("C1_Theirs", base_vars, base_bp)

    S.rename_variable(ours_bp, unreal.Name("Speed"), unreal.Name("Velocity"))
    BPL.compile_blueprint(ours_bp)
    S.rename_variable(theirs_bp, unreal.Name("Counter"), unreal.Name("Count"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    # Check that GUID is present in IR
    base_speed = ir_base["variables"]["Speed"]
    ours_velocity = ir_ours["variables"].get("Velocity")
    if not (base_speed.get("guid") and ours_velocity and ours_velocity.get("guid") == base_speed["guid"]):
        unreal.log_error(f"[c1] FAIL — guid not preserved: base.Speed={base_speed.get('guid')!r} "
                         f"ours.Velocity={ours_velocity.get('guid') if ours_velocity else None!r}")
        return False

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    rename_o = [p for p in po if p["op"] == "rename_variable"]
    rename_t = [p for p in pt if p["op"] == "rename_variable"]
    unreal.log(f"[c1] po renames: {[(p['old'], p['new']) for p in rename_o]}")
    unreal.log(f"[c1] pt renames: {[(p['old'], p['new']) for p in rename_t]}")
    if not (rename_o and rename_o[0]["old"] == "Speed" and rename_o[0]["new"] == "Velocity"):
        unreal.log_error(f"[c1] FAIL — ours rename not detected")
        return False
    if not (rename_t and rename_t[0]["old"] == "Counter" and rename_t[0]["new"] == "Count"):
        unreal.log_error(f"[c1] FAIL — theirs rename not detected")
        return False

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[c1] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[c1] FAIL — unexpected conflicts: {conflicts}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    keys = set(result["variables"].keys())
    expected = {"Velocity", "Count"}
    if not expected.issubset(keys):
        unreal.log_error(f"[c1] FAIL — vars: {sorted(keys)}, expected ⊇ {sorted(expected)}")
        return False
    if "Speed" in keys or "Counter" in keys:
        unreal.log_error(f"[c1] FAIL — old names still present: {sorted(keys)}")
        return False
    unreal.log(f"[c1] PASS — {sorted(keys)}")
    return True


def case_dedup_rename():
    unreal.log("=== Case 2: same rename dedup ===")
    base_vars = [("Speed", "float", "1.0")]
    base_bp, base_path = _new_bp("C2_Base", base_vars)
    ours_bp, _ = _branch_bp("C2_Ours", base_vars, base_bp)
    theirs_bp, _ = _branch_bp("C2_Theirs", base_vars, base_bp)
    S.rename_variable(ours_bp, unreal.Name("Speed"), unreal.Name("Velocity"))
    BPL.compile_blueprint(ours_bp)
    S.rename_variable(theirs_bp, unreal.Name("Speed"), unreal.Name("Velocity"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    rename_count = len([p for p in merged if p["op"] == "rename_variable"])
    if rename_count != 1:
        unreal.log_error(f"[c2] FAIL — dedup expected 1 rename, got {rename_count}")
        return False
    if conflicts:
        unreal.log_error(f"[c2] FAIL — unexpected conflicts: {conflicts}")
        return False
    unreal.log(f"[c2] PASS — dedup")
    return True


def case_rename_clash():
    unreal.log("=== Case 3: var_rename_clash ===")
    base_vars = [("Speed", "float", "1.0")]
    base_bp, base_path = _new_bp("C3_Base", base_vars)
    ours_bp, _ = _branch_bp("C3_Ours", base_vars, base_bp)
    theirs_bp, _ = _branch_bp("C3_Theirs", base_vars, base_bp)
    S.rename_variable(ours_bp, unreal.Name("Speed"), unreal.Name("Velocity"))
    BPL.compile_blueprint(ours_bp)
    S.rename_variable(theirs_bp, unreal.Name("Speed"), unreal.Name("Vel"))
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    _, conflicts = merge_patches(po, pt)
    has = any(c["reason"] == "var_rename_clash" for c in conflicts)
    unreal.log(f"[c3] conflicts={[c['reason'] for c in conflicts]} — {'PASS' if has else 'FAIL'}")
    return has


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_disjoint_rename()
    r2 = case_dedup_rename()
    r3 = case_rename_clash()
    total = r1 and r2 and r3
    unreal.log(f"=== Phase 2.5e {'PASS' if total else 'FAIL'} (c1={r1} c2={r2} c3={r3}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
