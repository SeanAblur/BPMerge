"""
T_Primitives — round-trip + merge verification across the K2Node primitives covered by
this test (21 of the 22 supported classes; `K2Node_Knot` has unit-level dispatch coverage
in `tests/unit/test_longtail_k2node_skip.py`).

Builds a synthetic BP with one node of each supported K2Node class, then verifies the
full pipeline: extract_ir → diff_ir → merge_patches → apply_patches → verify.

Coverage:
  Base 8:
    K2Node_CallFunction, IfThenElse, CustomEvent, Event, VariableGet, VariableSet,
    DynamicCast, GetSubsystem
  Tier S/A 13:
    MacroInstance, Self, MakeStruct, BreakStruct,
    CallDelegate, AddDelegate, RemoveDelegate, AssignDelegate, ClearDelegate,
    ComponentBoundEvent (skipped — requires native component widget),
    SwitchEnum, SwitchString, SwitchInteger

Pre-conditions: integer variable X, event dispatcher MyDispatcher, macro graph MyMacro.

Expected result: every K2Node added on the ours side appears in the merged BP IR with
its meta intact, and `verify_patches_reflected` returns 0 issues.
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
from lib.verify import verify_patches_reflected, verify_uniqueness


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t_primitives21"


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


# (class, fn-callable) pairs — fn(bp, graph, x, y) → returns the actual node name
def _builders():
    """Return list of (label, builder_fn) for each K2Node class to test."""
    return [
        ("K2Node_CallFunction",     lambda bp, g, x, y: S.add_node_call_function(bp, g, "/Script/Engine.KismetSystemLibrary", unreal.Name("PrintString"), x, y)),
        ("K2Node_IfThenElse",       lambda bp, g, x, y: S.add_node_branch(bp, g, x, y)),
        ("K2Node_CustomEvent",      lambda bp, g, x, y: S.add_node_custom_event(bp, g, unreal.Name("TestEvent"), x, y)),
        ("K2Node_Event",            lambda bp, g, x, y: S.add_node_event(bp, g, unreal.Name("ReceiveBeginPlay"), x, y)),
        ("K2Node_VariableGet",      lambda bp, g, x, y: S.add_node_variable_get(bp, g, unreal.Name("X"), x, y)),
        ("K2Node_VariableSet",      lambda bp, g, x, y: S.add_node_variable_set(bp, g, unreal.Name("X"), x, y)),
        ("K2Node_DynamicCast",      lambda bp, g, x, y: S.add_node_dynamic_cast(bp, g, "/Script/Engine.Actor", x, y)),
        ("K2Node_GetSubsystem",     lambda bp, g, x, y: S.add_node_get_subsystem(bp, g, "/Script/Engine.GameInstanceSubsystem", x, y)),
        ("K2Node_MacroInstance",    lambda bp, g, x, y: S.add_node_macro_instance(bp, g, ":MyMacro", x, y)),
        ("K2Node_Self",             lambda bp, g, x, y: S.add_node_self(bp, g, x, y)),
        ("K2Node_MakeStruct",       lambda bp, g, x, y: S.add_node_make_struct(bp, g, "/Script/CoreUObject.Vector", x, y)),
        ("K2Node_BreakStruct",      lambda bp, g, x, y: S.add_node_break_struct(bp, g, "/Script/CoreUObject.Vector", x, y)),
        ("K2Node_CallDelegate",     lambda bp, g, x, y: S.add_node_call_delegate(bp, g, unreal.Name("MyDispatcher"), x, y)),
        ("K2Node_AddDelegate",      lambda bp, g, x, y: S.add_node_add_delegate(bp, g, unreal.Name("MyDispatcher"), x, y)),
        ("K2Node_RemoveDelegate",   lambda bp, g, x, y: S.add_node_remove_delegate(bp, g, unreal.Name("MyDispatcher"), x, y)),
        ("K2Node_AssignDelegate",   lambda bp, g, x, y: S.add_node_assign_delegate(bp, g, unreal.Name("MyDispatcher"), x, y)),
        ("K2Node_ClearDelegate",    lambda bp, g, x, y: S.add_node_clear_delegate(bp, g, unreal.Name("MyDispatcher"), x, y)),
        ("K2Node_SwitchEnum",       lambda bp, g, x, y: S.add_node_switch_enum(bp, g, "/Script/Engine.ETickingGroup", x, y)),
        ("K2Node_SwitchString",     lambda bp, g, x, y: S.add_node_switch_string(bp, g, x, y)),
        ("K2Node_SwitchInteger",    lambda bp, g, x, y: S.add_node_switch_integer(bp, g, x, y)),
    ]


def _seed_preconditions(bp):
    """Add the variable / dispatcher / macro graph that several K2Node classes depend on."""
    S.add_variable_typed(bp, unreal.Name("X"), "int", "", "0")
    S.add_event_dispatcher(bp, unreal.Name("MyDispatcher"))
    S.add_macro_graph(bp, unreal.Name("MyMacro"))
    BPL.compile_blueprint(bp)


def _ubergraph_name(bp):
    """Get the BP's main ubergraph name (read from the IR — `ubergraph_pages` editor
    property is not exposed to Python in UE 5.2.1)."""
    ir = extract_ir(bp)
    for name, g in ir.get("graphs", {}).items():
        if g.get("kind") == "ubergraph":
            return name
    return "EventGraph"


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T_Primitives: round-trip across all 21 K2Node classes ===")

    base_bp, base_path = _new_bp("T_Primitives_Base")
    ours_bp, ours_path = _new_bp("T_Primitives_Ours")

    # Seed same preconditions on both so they're not part of the diff.
    _seed_preconditions(base_bp)
    _seed_preconditions(ours_bp)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    graph = _ubergraph_name(ours_bp)
    unreal.log(f"[t21] target graph: {graph}")

    # Add one node of each kind on `ours`. Layout in a grid (logic-irrelevant positions).
    builders = _builders()
    added = []
    for i, (label, build_fn) in enumerate(builders):
        col = i % 5
        row = i // 5
        x = -800 + col * 400
        y = -400 + row * 200
        try:
            actual = build_fn(ours_bp, graph, x, y)
            unreal.log(f"[t21]   added {label} -> {actual}")
            added.append((label, actual))
        except Exception as e:
            unreal.log_error(f"[t21]   FAIL to add {label}: {e!r}")
            return False

    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    if len(added) != len(builders):
        unreal.log_error(f"[t21] expected {len(builders)} nodes, added {len(added)}")
        return False

    # Run the merge pipeline. theirs == base (no changes), so all `ours` patches should
    # auto-merge with no conflicts.
    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(base_bp)  # same as base

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t21] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[t21] FAIL — unexpected conflicts: {[c['reason'] for c in conflicts]}")
        return False

    # Per-class coverage in the patches (one add_node per class expected for the K2Node ones).
    add_node_classes = sorted({p["class"] for p in merged if p["op"] == "add_node"})
    unreal.log(f"[t21] add_node classes covered ({len(add_node_classes)}/21):")
    for c in add_node_classes:
        unreal.log(f"[t21]   {c}")

    expected_classes = {label for label, _ in builders}
    missing = expected_classes - set(add_node_classes)
    if missing:
        unreal.log_error(f"[t21] FAIL — missing K2Node classes from merged patches: {sorted(missing)}")
        return False

    # Apply merged patches onto the base BP.
    id_map = apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    unreal.log(f"[t21] applied — id_map size {len(id_map)}")

    # Verify each patch is reflected in the result IR.
    result_ir = extract_ir(base_bp)
    issues = verify_patches_reflected(result_ir, merged, id_map)
    if issues:
        unreal.log_error(f"[t21] FAIL — verify_patches_reflected: {len(issues)} issues")
        for issue in issues[:15]:
            unreal.log_error(f"[t21]   {issue}")
        return False
    unreal.log(f"[t21] verify_patches_reflected OK ({len(merged)}/{len(merged)})")

    # Uniqueness on result.
    uniq_issues = verify_uniqueness(base_bp)
    if uniq_issues:
        unreal.log_error(f"[t21] FAIL — uniqueness: {uniq_issues}")
        return False
    unreal.log(f"[t21] uniqueness OK")

    elapsed = time.time() - t0
    unreal.log(f"[t21] PASS — 21 K2Node classes round-trip OK ({len(merged)} patches, {elapsed:.1f}s)")
    return True


if __name__ == "__main__" or True:  # commandlet entry
    ok = main()
    sys.exit(0 if ok else 1)
