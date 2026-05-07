"""
Coverage gap — multi-link fan-out merge determinism.

Scenario:
  base: only node A (VariableGet(TestFlag)) exists.
  ours: add connect A.TestFlag → Branch1.Condition (first fan-out link).
  theirs: add connect A.TestFlag → Branch2.Condition (different to).

Expected:
  - The two connects are different ops on each side (different from_idx or different to) → both merged.
  - After merge, A.TestFlag is connected to both Branch1 and Branch2.
  - No conflicts.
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

DIR = "/Game/_BPMerge/_covtest"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _make_bp(name):
    """fresh Actor BP + TestFlag bool + VariableGet + two Branches (B1, B2). 4 nodes."""
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    S.add_bool_member_variable(bp, unreal.Name("TestFlag"))
    BPL.compile_blueprint(bp)
    S.add_node_variable_get(bp, "EventGraph", unreal.Name("TestFlag"), -400, 0)
    S.add_node_branch(bp, "EventGraph", 0, 0)
    S.add_node_branch(bp, "EventGraph", 0, 200)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== Coverage: multi-link fan-out ===")

    base_bp, base_path = _make_bp("CL_Base")
    ours_bp, ours_path = _make_bp("CL_Ours")
    theirs_bp, theirs_path = _make_bp("CL_Theirs")

    # ours: VariableGet → Branch1 (first fan-out)
    S.connect_pins(ours_bp, "EventGraph",
                   "K2Node_VariableGet_0", unreal.Name("TestFlag"),
                   "K2Node_IfThenElse_0", unreal.Name("Condition"))
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: VariableGet → Branch2 (different fan-out)
    S.connect_pins(theirs_bp, "EventGraph",
                   "K2Node_VariableGet_0", unreal.Name("TestFlag"),
                   "K2Node_IfThenElse_1", unreal.Name("Condition"))
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    unreal.log(f"[cov] po={[p['op'] for p in po]}")
    unreal.log(f"[cov] pt={[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[cov] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[cov] FAIL — unexpected conflicts: {conflicts}")
        sys.exit(1)

    # apply on base
    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    # Verify: VariableGet.TestFlag output is connected to both Branches' Condition
    result = extract_ir(base_bp)
    eg = result["graphs"]["EventGraph"]
    links = eg["links"]
    flag_to_branch = [
        L for L in links
        if L["from"][0].startswith("K2Node_VariableGet")
        and L["from"][1] == "TestFlag"
        and L["to"][0].startswith("K2Node_IfThenElse")
        and L["to"][1] == "Condition"
    ]
    unreal.log(f"[cov] flag→branch links: {len(flag_to_branch)}")
    if len(flag_to_branch) != 2:
        unreal.log_error(f"[cov] FAIL — expected 2 fan-out links, got {len(flag_to_branch)}: {flag_to_branch}")
        sys.exit(1)

    # Two Branches must be distinct target nodes
    to_nodes = sorted({L["to"][0] for L in flag_to_branch})
    if len(to_nodes) != 2:
        unreal.log_error(f"[cov] FAIL — fan-out same target: {to_nodes}")
        sys.exit(1)

    unreal.log(f"[cov] PASS — multi-link fan-out merged correctly ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
