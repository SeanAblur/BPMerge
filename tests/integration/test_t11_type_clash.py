"""
T11 — Type clash scenarios.

A: variable type differs (var_type_clash)
  base empty BP. ours: add V (int). theirs: add V (float). → conflict.

B: node replacement (different class)
  base: K2Node_CallFunction (PrintString) at id=K2Node_CallFunction_0.
  ours: keep the same id node + change default.
  theirs: remove the same id node and add a new K2Node_IfThenElse at the same position.
  → ours: set_default. theirs: remove_node + add_node (gets a different id).
  → On merge, ours.set_default and theirs.remove_node form a remove_vs_modify conflict.

C: same variable, different type (both sides add with different types)
  base: empty. Both ours/theirs add an 'X' variable but ours=int, theirs=float.
  → var_type_clash conflict.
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


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t11type"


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


def case_A():
    """Both sides add a variable with the same name but different types — var_type_clash."""
    unreal.log("=== T11 case A: var_type_clash ===")
    base_bp, _ = _new_bp("T11A_Base")
    ours_bp, _ = _new_bp("T11A_Ours")
    theirs_bp, _ = _new_bp("T11A_Theirs")

    S.add_variable_typed(ours_bp, unreal.Name("V"), "int", "", "0")
    BPL.compile_blueprint(ours_bp)
    S.add_variable_typed(theirs_bp, unreal.Name("V"), "float", "", "0.0")
    BPL.compile_blueprint(theirs_bp)

    po = diff_ir(extract_ir(base_bp), extract_ir(ours_bp))
    pt = diff_ir(extract_ir(base_bp), extract_ir(theirs_bp))
    _, conflicts = merge_patches(po, pt)
    reasons = [c["reason"] for c in conflicts]
    unreal.log(f"[t11A] conflicts: {reasons}")
    if "var_type_clash" not in reasons:
        unreal.log_error(f"[t11A] FAIL — var_type_clash not detected, got {reasons}")
        return False
    unreal.log(f"[t11A] PASS — var_type_clash detected")
    return True


def case_B():
    """Node replacement — ours does set_default while theirs does remove_node + add_node of a different class."""
    unreal.log("=== T11 case B: node replacement ===")
    base_bp, base_path = _new_bp("T11B_Base")
    base_pn = S.add_node_call_function(
        base_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 0, 0
    )
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    # ours: set a default on the base node — to do that, the same node as base must exist.
    # base_pn is a deterministic name like K2Node_CallFunction_0, so a fresh BP gets the same id.
    ours_bp, ours_path = _new_bp("T11B_Ours")
    ours_pn = S.add_node_call_function(
        ours_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 0, 0
    )
    S.set_pin_default(ours_bp, "EventGraph", ours_pn, unreal.Name("InString"), "modified")
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: remove the base node + add Branch at the same position
    theirs_bp, theirs_path = _new_bp("T11B_Theirs")
    theirs_pn = S.add_node_call_function(
        theirs_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 0, 0
    )
    S.remove_node(theirs_bp, "EventGraph", theirs_pn)
    S.add_node_branch(theirs_bp, "EventGraph", 0, 0)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    po = diff_ir(extract_ir(base_bp), extract_ir(ours_bp))
    pt = diff_ir(extract_ir(base_bp), extract_ir(theirs_bp))
    unreal.log(f"[t11B] po: {[p['op'] for p in po]}")
    unreal.log(f"[t11B] pt: {[p['op'] for p in pt]}")

    _, conflicts = merge_patches(po, pt)
    reasons = sorted({c["reason"].split(" ")[0] for c in conflicts})
    unreal.log(f"[t11B] conflicts: {reasons}")
    if "remove_vs_modify" not in reasons:
        unreal.log_error(f"[t11B] FAIL — remove_vs_modify not detected, got {reasons}")
        return False
    unreal.log(f"[t11B] PASS — node replacement detected as remove_vs_modify conflict")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_A()
    rB = case_B()
    total = rA and rB
    unreal.log(f"=== T11 {'PASS' if total else 'FAIL'} (A={rA} B={rB}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
