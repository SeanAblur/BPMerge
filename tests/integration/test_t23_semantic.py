"""
T23 - Semantic conflict rule checks (rename auto-rewrite + remove_var_vs_var_use).

A: rename auto-rewrite - is set_variable_default also rewritten? (T4 only covered add_node)
B: remove_var_vs_var_use conflict - what happens when ours renames and theirs removes the same variable?
   (rename auto-rewrite happens first so set_variable_default is updated to the new name, then remove_var)
C: Both sides rename to different new names at the same time - existing var_rename_clash (covered by T2) - regression check
D: remove_var_vs_var_use - theirs removes A + ours add_node VariableGet(A) -> conflict
E: rename + use of NEW name - ours renames A->B, theirs adds VariableGet(B). The new name does not exist
   in base, so no add_variable happens. Verifies that theirs's use survives.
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

DIR = "/Game/_BPMerge/_t23sem"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name, with_var=None):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    if with_var:
        S.add_variable_typed(bp, unreal.Name(with_var), "int", "", "0")
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def _branch_bp(name, var_a_guid):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    S.add_variable_typed(bp, unreal.Name("A"), "int", "", "0")
    BPL.compile_blueprint(bp)
    S.override_variable_guid(bp, unreal.Name("A"), var_a_guid)
    BPL.compile_blueprint(bp)
    return bp, path


def case_A_rewrite_set_default():
    """rename A->ANew + theirs set_variable_default(A, "99") -> the set's name is auto-updated to ANew."""
    unreal.log("=== T23-A: rename rewrites set_variable_default ===")
    base_bp, base_path = _new_bp("T23A_Base", with_var="A")
    a_guid = extract_ir(base_bp)["variables"]["A"]["guid"]
    ours_bp, _ = _branch_bp("T23A_Ours", a_guid)
    theirs_bp, _ = _branch_bp("T23A_Theirs", a_guid)

    S.rename_variable(ours_bp, unreal.Name("A"), unreal.Name("ANew"))
    BPL.compile_blueprint(ours_bp)
    S.set_variable_default(theirs_bp, unreal.Name("A"), "99")
    BPL.compile_blueprint(theirs_bp)

    ir_b = extract_ir(base_bp)
    po = diff_ir(ir_b, extract_ir(ours_bp))
    pt = diff_ir(ir_b, extract_ir(theirs_bp))
    unreal.log(f"[t23A] po: {[p['op'] for p in po]}")
    unreal.log(f"[t23A] pt before merge: {pt}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t23A] merged ops: {[(p.get('op'), p.get('name', p.get('new', ''))) for p in merged]}")
    unreal.log(f"[t23A] conflicts: {[c['reason'] for c in conflicts]}")
    if conflicts:
        unreal.log_error(f"[t23A] FAIL - should be auto-resolved")
        return False

    # Check that the set_variable_default patch was rewritten to name=ANew
    svd = next((p for p in merged if p["op"] == "set_variable_default"), None)
    if svd is None:
        unreal.log_error(f"[t23A] FAIL - set_variable_default missing in merged")
        return False
    if svd.get("name") != "ANew":
        unreal.log_error(f"[t23A] FAIL - set_variable_default.name = {svd.get('name')!r}, expected 'ANew'")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "ANew" not in result["variables"]:
        unreal.log_error(f"[t23A] FAIL - ANew missing post-merge")
        return False
    default_val = result["variables"]["ANew"].get("default", "")
    unreal.log(f"[t23A] ANew.default = {default_val!r}")
    if "99" not in default_val:
        unreal.log_error(f"[t23A] FAIL - set_variable_default 99 not applied to ANew")
        return False
    unreal.log(f"[t23A] PASS - set_variable_default rewritten + applied")
    return True


def case_D_remove_vs_use():
    """ours removes A + theirs add_node VariableGet(A) -> conflict must be detected."""
    unreal.log("=== T23-D: remove_var_vs_var_use conflict ===")
    base_bp, _ = _new_bp("T23D_Base", with_var="A")
    a_guid = extract_ir(base_bp)["variables"]["A"]["guid"]
    ours_bp, _ = _branch_bp("T23D_Ours", a_guid)
    theirs_bp, _ = _branch_bp("T23D_Theirs", a_guid)

    S.remove_variable_generic(ours_bp, unreal.Name("A"))
    BPL.compile_blueprint(ours_bp)
    S.add_node_variable_get(theirs_bp, "EventGraph", unreal.Name("A"), 100, 100)
    BPL.compile_blueprint(theirs_bp)

    ir_b = extract_ir(base_bp)
    po = diff_ir(ir_b, extract_ir(ours_bp))
    pt = diff_ir(ir_b, extract_ir(theirs_bp))
    unreal.log(f"[t23D] po: {[p['op'] for p in po]}")
    unreal.log(f"[t23D] pt: {[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    reasons = [c["reason"] for c in conflicts]
    unreal.log(f"[t23D] conflicts: {reasons}")
    if not any("remove_var_vs_var_use" in r for r in reasons):
        unreal.log_error(f"[t23D] FAIL - expected remove_var_vs_var_use, got {reasons}")
        return False
    unreal.log(f"[t23D] PASS - silent dangling reference is blocked")
    return True


def case_E_use_new_name():
    """ours renames A->B + theirs add_node VariableGet(B) (already using the new name).
    Assume theirs is unaware of base's A and thinks a variable B exists, so it does add_node (B does not actually exist in base).
    This is an unusual scenario - check silent skip behavior."""
    unreal.log("=== T23-E: theirs uses NEW name directly ===")
    base_bp, _ = _new_bp("T23E_Base", with_var="A")
    a_guid = extract_ir(base_bp)["variables"]["A"]["guid"]
    ours_bp, _ = _branch_bp("T23E_Ours", a_guid)
    theirs_bp, _ = _branch_bp("T23E_Theirs", a_guid)

    S.rename_variable(ours_bp, unreal.Name("A"), unreal.Name("B"))
    BPL.compile_blueprint(ours_bp)
    # theirs: add a new variable B (not in base) + use it
    S.add_variable_typed(theirs_bp, unreal.Name("B"), "int", "", "0")
    BPL.compile_blueprint(theirs_bp)
    S.add_node_variable_get(theirs_bp, "EventGraph", unreal.Name("B"), 100, 100)
    BPL.compile_blueprint(theirs_bp)

    ir_b = extract_ir(base_bp)
    po = diff_ir(ir_b, extract_ir(ours_bp))
    pt = diff_ir(ir_b, extract_ir(theirs_bp))
    unreal.log(f"[t23E] po: {[p['op'] for p in po]}")
    unreal.log(f"[t23E] pt: {[p.get('op') + (':' + p.get('name', '')) if p.get('op') == 'add_variable' else p.get('op') for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t23E] conflicts: {[c['reason'] for c in conflicts]}")

    # Outcome on both sides - ours renames A->B, theirs adds B -> this is not var_type_clash, it's an add_variable dedup case on both sides.
    # ours's rename turns A into B (same NewVariables entry, name only changes). theirs creates a new B (different GUID).
    # In diff: ours po = rename_variable(A->B), theirs pt = add_variable(B) + add_node(B).
    # At merge time both 'B' are added: ours via rename, theirs via add - no conflict definition exists.
    # apply runs rename first -> A becomes B -> theirs add_variable(B) is idempotent skip (B already exists).
    # -> theirs's add_node(VariableGet B) survives.
    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)

    result = extract_ir(base_bp)
    if "B" not in result["variables"]:
        unreal.log_error(f"[t23E] FAIL - B missing")
        return False
    has_vg = any(n["class"] == "K2Node_VariableGet" for n in result["graphs"]["EventGraph"]["nodes"].values())
    if not has_vg:
        unreal.log_error(f"[t23E] FAIL - VariableGet missing")
        return False
    unreal.log(f"[t23E] PASS - rename + new-name use handled naturally (idempotent skip)")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_A_rewrite_set_default()
    rD = case_D_remove_vs_use()
    rE = case_E_use_new_name()
    total = rA and rD and rE
    unreal.log(f"=== T23 {'PASS' if total else 'FAIL'} (A={rA} D={rD} E={rE}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
