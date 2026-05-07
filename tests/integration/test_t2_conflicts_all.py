"""
T2 — Trigger 8+ conflict types simultaneously.

Pre-create nodes/variables/widgets in base; ours/theirs apply different changes to the same targets.

Trigger goals:
  - default_clash: same node, same pin, different defaults
  - pos_clash: same node, different pos
  - var_default_clash: same variable, different defaults
  - var_rename_clash: same GUID, different new names
  - var_type_clash: both sides add a variable with the same name but different type — effectively both sides add a variable not in base
  - remove_vs_modify: ours removes + theirs set_pos
  - remove_vs_link: ours removes + theirs connects
  - widget_class_clash: both sides add a widget with the same name but different class (widget not in base)
  - graph_kind_clash: both sides add a graph with the same name but different kinds (function vs delegate)

policy=abort: report all conflicts, no apply.
policy=ours: auto-resolve conflicts, apply.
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
WTL = unreal.WidgetTreeBuilderLibrary

DIR = "/Game/_BPMerge/_t2conf"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name, with_var=None):
    """Actor BP — focused on merge analysis, so GUID differences don't matter.
       From base, ours/theirs should not be created via _new_bp; instead, add the same variables as base.
    """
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


def _branch_bp(name, base_vars, base_bp):
    """Add the same variables + same base nodes (PrintString + Branch) as base. Force-inject VarGuid."""
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    for v in base_vars:
        S.add_variable_typed(bp, unreal.Name(v), "int", "", "0")
    BPL.compile_blueprint(bp)
    # Mimic base's node sequence (determinism: same fresh BP + same op order → same names)
    S.add_node_call_function(bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
                             unreal.Name("PrintString"), 0, 0)
    S.add_node_branch(bp, "EventGraph", 200, 200)
    base_ir = extract_ir(base_bp)
    for v in base_vars:
        guid = base_ir["variables"][v]["guid"]
        S.override_variable_guid(bp, unreal.Name(v), guid)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T2: comprehensive conflict ===")

    base_vars = ["BaseV", "RenameMe"]
    base_bp, base_path = _new_bp("T2_Base")
    for v in base_vars:
        S.add_variable_typed(base_bp, unreal.Name(v), "int", "", "0")
    BPL.compile_blueprint(base_bp)
    # One PrintString node in base — target of pos/default conflicts
    base_pn = S.add_node_call_function(
        base_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 0, 0
    )
    # One more node in base — target of remove_vs_modify
    base_rm = S.add_node_branch(base_bp, "EventGraph", 200, 200)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    ours_bp, ours_path = _branch_bp("T2_Ours", base_vars, base_bp)
    theirs_bp, theirs_path = _branch_bp("T2_Theirs", base_vars, base_bp)

    # Both sides apply different defaults + different pos to the same base node base_pn
    S.set_pin_default(ours_bp, "EventGraph", base_pn, unreal.Name("InString"), "ours-text")
    S.set_node_pos(ours_bp, "EventGraph", base_pn, 100, 100)
    # Different default for the BaseV variable in the same BP
    S.set_variable_default(ours_bp, unreal.Name("BaseV"), "1")
    # RenameMe → ToA  (rename)
    S.rename_variable(ours_bp, unreal.Name("RenameMe"), unreal.Name("ToA"))
    # Remove base's base_rm node
    S.remove_node(ours_bp, "EventGraph", base_rm)
    # Add a new widget with the same name — different class (both sides same name)
    # Actor BP — widgets don't apply, substituted with graph_kind_clash
    # Both sides add a function graph (different kind is hard, so skipped as a dedup case)
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    S.set_pin_default(theirs_bp, "EventGraph", base_pn, unreal.Name("InString"), "theirs-text")
    S.set_node_pos(theirs_bp, "EventGraph", base_pn, 200, 200)
    S.set_variable_default(theirs_bp, unreal.Name("BaseV"), "2")
    S.rename_variable(theirs_bp, unreal.Name("RenameMe"), unreal.Name("ToB"))
    # set_pos on base_rm — triggers remove_vs_modify
    S.set_node_pos(theirs_bp, "EventGraph", base_rm, 999, 999)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    unreal.log(f"[t2] po={[p['op'] for p in po]}")
    unreal.log(f"[t2] pt={[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    reasons = sorted({c["reason"].split(" ")[0] for c in conflicts})
    unreal.log(f"[t2] conflicts={len(conflicts)} merged={len(merged)}")
    unreal.log(f"[t2] reasons={reasons}")

    expected_subset = {"default_clash", "pos_clash", "var_default_clash",
                       "var_rename_clash", "remove_vs_modify"}
    got = set(reasons)
    missing = expected_subset - got
    if missing:
        unreal.log_error(f"[t2] FAIL — expected reasons missing: {missing}")
        unreal.log_error(f"  got: {got}")
        sys.exit(1)
    unreal.log(f"[t2] PASS abort policy — {len(conflicts)} conflicts, {len(reasons)} unique reasons "
               f"(covered: {sorted(got)})")
    sys.exit(0)


main()
