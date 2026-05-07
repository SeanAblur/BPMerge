"""
Phase 2a verification: variables IR merge.

Runs 3 synthetic scenarios within a single commandlet.

Case 1 (auto-merge): empty base BP. ours: +Flag(bool). theirs: +Counter(int). merge -> both.
Case 2 (var_type_clash): same name on both sides with different type -> conflict.
Case 3 (var_default_clash): same variable, default changed differently on each side -> conflict.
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

PHASE2_DIR = "/Game/_BPMerge/_phase2"


def _ensure_dir():
    if not EAL.does_directory_exist(PHASE2_DIR):
        EAL.make_directory(PHASE2_DIR)


def _new_bp(name):
    path = f"{PHASE2_DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, PHASE2_DIR, unreal.Blueprint, factory)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def case_disjoint():
    unreal.log("=== Case 1: disjoint variables (auto-merge) ===")
    base_bp, base_path = _new_bp("C1_Base")
    ours_bp, _ = _new_bp("C1_Ours")
    theirs_bp, _ = _new_bp("C1_Theirs")

    S.add_variable_typed(ours_bp, unreal.Name("FlagOurs"), "bool", "", "true")
    # debug: dump before/after compile
    pre = list(S.dump_blueprint_variables(ours_bp))
    unreal.log(f"[c1-debug] ours pre-compile dump: {pre}")
    BPL.compile_blueprint(ours_bp)
    post = list(S.dump_blueprint_variables(ours_bp))
    unreal.log(f"[c1-debug] ours post-compile dump: {post}")
    S.add_variable_typed(theirs_bp, unreal.Name("CounterTheirs"), "int", "", "42")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[c1] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[c1] FAIL — unexpected conflicts: {conflicts}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    keys = set(result["variables"].keys())
    expected = {"FlagOurs", "CounterTheirs"}
    if not expected.issubset(keys):
        unreal.log_error(f"[c1] FAIL — vars: {sorted(keys)}, expected ⊇ {sorted(expected)}")
        return False

    flag_default = result["variables"]["FlagOurs"]["default"]
    counter_default = result["variables"]["CounterTheirs"]["default"]
    # UE's ExportText emits bool as "True"/"False". Integers stay as "42".
    if flag_default.lower() != "true":
        unreal.log_error(f"[c1] FAIL — FlagOurs default={flag_default!r}, expected ~'true'")
        return False
    if counter_default != "42":
        unreal.log_error(f"[c1] FAIL — CounterTheirs default={counter_default!r}, expected '42'")
        return False

    unreal.log(f"[c1] PASS — both vars merged with correct defaults")
    return True


def case_var_type_clash():
    unreal.log("=== Case 2: var_type_clash ===")
    base_bp, _ = _new_bp("C2_Base")
    ours_bp, _ = _new_bp("C2_Ours")
    theirs_bp, _ = _new_bp("C2_Theirs")

    S.add_variable_typed(ours_bp, unreal.Name("X"), "bool", "", "")
    BPL.compile_blueprint(ours_bp)
    S.add_variable_typed(theirs_bp, unreal.Name("X"), "int", "", "")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    _, conflicts = merge_patches(po, pt)
    has = any(c["reason"] == "var_type_clash" for c in conflicts)
    unreal.log(f"[c2] conflicts={[c['reason'] for c in conflicts]} — {'PASS' if has else 'FAIL'}")
    return has


def case_var_default_clash():
    unreal.log("=== Case 3: var_default_clash ===")
    base_bp, _ = _new_bp("C3_Base")
    S.add_variable_typed(base_bp, unreal.Name("Speed"), "float", "", "1.0")
    BPL.compile_blueprint(base_bp)

    ours_bp, _ = _new_bp("C3_Ours")
    S.add_variable_typed(ours_bp, unreal.Name("Speed"), "float", "", "2.0")
    BPL.compile_blueprint(ours_bp)

    theirs_bp, _ = _new_bp("C3_Theirs")
    S.add_variable_typed(theirs_bp, unreal.Name("Speed"), "float", "", "3.0")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[c3] po-ops={[p['op'] for p in po]}  pt-ops={[p['op'] for p in pt]}")
    has = any(c["reason"] == "var_default_clash" for c in conflicts)
    unreal.log(f"[c3] conflicts={[c['reason'] for c in conflicts]} — {'PASS' if has else 'FAIL'}")
    return has


def main():
    _ensure_dir()
    t0 = time.time()
    r1 = case_disjoint()
    r2 = case_var_type_clash()
    r3 = case_var_default_clash()
    total = r1 and r2 and r3
    unreal.log(f"=== Phase 2a {'PASS' if total else 'FAIL'} (case1={r1} case2={r2} case3={r3}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
