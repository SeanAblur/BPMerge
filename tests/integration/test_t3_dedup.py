"""
T3 — Same-change dedup.

Both sides make the same change simultaneously — applied only once after merge.

  Both ours/theirs:
    - add the same variable X (same type)
    - add the same node K2Node_CallFunction (same class/meta)
    - same rename Y → Z

Expected:
  - patches_o == patches_t (same structure)
  - merged op count == patches_o (deduped, not doubled when combined)
  - 0 conflicts
  - After apply: 1 X, 1 node, 1 Z (Y gone)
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

DIR = "/Game/_BPMerge/_t3dedup"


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


def _branch_bp(name, vars_list, base_bp):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    for v in vars_list:
        S.add_variable_typed(bp, unreal.Name(v), "int", "", "0")
    BPL.compile_blueprint(bp)
    base_ir = extract_ir(base_bp)
    for v in vars_list:
        guid = base_ir["variables"][v]["guid"]
        S.override_variable_guid(bp, unreal.Name(v), guid)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def _apply_same_changes(bp):
    """Identical change on both sides — add new var X, add new node, rename Y → Z."""
    S.add_variable_typed(bp, unreal.Name("X"), "float", "", "3.14")
    BPL.compile_blueprint(bp)
    S.add_node_call_function(
        bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 100, 100
    )
    S.rename_variable(bp, unreal.Name("Y"), unreal.Name("Z"))
    BPL.compile_blueprint(bp)


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T3: same-change dedup ===")

    base_bp, base_path = _new_bp("T3_Base")
    S.add_variable_typed(base_bp, unreal.Name("Y"), "int", "", "0")
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    ours_bp, ours_path = _branch_bp("T3_Ours", ["Y"], base_bp)
    theirs_bp, theirs_path = _branch_bp("T3_Theirs", ["Y"], base_bp)

    _apply_same_changes(ours_bp)
    EAL.save_asset(ours_path)
    _apply_same_changes(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t3] po={[p['op'] for p in po]}")
    unreal.log(f"[t3] pt={[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t3] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[t3] FAIL — unexpected conflicts: {conflicts}")
        sys.exit(1)
    # dedup verification: po + pt are the same op sequence on both sides → merge length should equal po length
    if len(merged) != len(po):
        unreal.log_error(f"[t3] FAIL — dedup expected {len(po)} merged ops, got {len(merged)}")
        sys.exit(1)

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "X" not in result["variables"]:
        unreal.log_error(f"[t3] FAIL — X missing")
        sys.exit(1)
    if "Y" in result["variables"]:
        unreal.log_error(f"[t3] FAIL — Y still present after rename")
        sys.exit(1)
    if "Z" not in result["variables"]:
        unreal.log_error(f"[t3] FAIL — Z missing (rename target)")
        sys.exit(1)

    # CallFunction node count (expected: 1)
    cf_nodes = [n for n in result["graphs"]["EventGraph"]["nodes"].values()
                if n["class"] == "K2Node_CallFunction"]
    if len(cf_nodes) != 1:
        unreal.log_error(f"[t3] FAIL — expected 1 CallFunction, got {len(cf_nodes)}")
        sys.exit(1)

    unreal.log(f"[t3] PASS — dedup {len(po)} ops, vars=X+Z, 1 CallFunction ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
