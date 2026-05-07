"""
T20 - Mixed graph types in one merge.

base: empty BP.
ours: adds nodes in EventGraph + Foo function + Bar delegate (event dispatcher).
theirs: adds different nodes in EventGraph + Baz function + Qux delegate.

-> Both sides change ubergraph + function + delegate at the same time. The merge must apply
   every kind of graph correctly according to apply rank (add_graph=1, add_node=3).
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

DIR = "/Game/_BPMerge/_t20mixed"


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


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T20: mixed graph types ===")

    base_bp, base_path = _new_bp("T20_Base")
    ours_bp, ours_path = _new_bp("T20_Ours")
    theirs_bp, theirs_path = _new_bp("T20_Theirs")

    # ours: EventGraph node + Foo function + Bar delegate
    S.add_node_branch(ours_bp, "EventGraph", 100, 100)
    S.add_function_graph(ours_bp, unreal.Name("Foo"))
    BPL.compile_blueprint(ours_bp)
    S.add_node_call_function(
        ours_bp, "Foo", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 100, 100
    )
    S.add_event_dispatcher(ours_bp, unreal.Name("BarEvt"))
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: different EventGraph node + Baz function + Qux delegate
    S.add_node_call_function(
        theirs_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 200, 200
    )
    S.add_function_graph(theirs_bp, unreal.Name("Baz"))
    BPL.compile_blueprint(theirs_bp)
    S.add_node_branch(theirs_bp, "Baz", 100, 100)
    S.add_event_dispatcher(theirs_bp, unreal.Name("QuxEvt"))
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t20] po ops: {sorted(set(p['op'] for p in po))}")
    unreal.log(f"[t20] pt ops: {sorted(set(p['op'] for p in pt))}")

    # Both sides mix add_graph (function + delegate) and add_node
    op_count_o = {}
    for p in po:
        op_count_o[p["op"]] = op_count_o.get(p["op"], 0) + 1
    unreal.log(f"[t20] po op counts: {op_count_o}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t20] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[t20] FAIL - unexpected conflicts: {conflicts[:3]}")
        sys.exit(1)

    # Check apply order - add_graph (rank 1) must come before add_node (rank 3)
    op_order = [p["op"] for p in merged]
    last_add_graph = max((i for i, op in enumerate(op_order) if op == "add_graph"), default=-1)
    first_add_node = min((i for i, op in enumerate(op_order) if op == "add_node"), default=len(op_order))
    if last_add_graph >= first_add_node:
        unreal.log_error(f"[t20] FAIL - apply order broken: last add_graph@{last_add_graph} >= first add_node@{first_add_node}")
        sys.exit(1)
    unreal.log(f"[t20] apply rank OK: every add_graph < first add_node")

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    graphs = sorted(result["graphs"].keys())
    unreal.log(f"[t20] result graphs: {graphs}")

    # Foo, Baz, BarEvt, QuxEvt must all be present
    for required in ("Foo", "Baz", "BarEvt", "QuxEvt"):
        if required not in graphs:
            unreal.log_error(f"[t20] FAIL - graph {required!r} missing")
            sys.exit(1)

    # EventGraph must contain nodes from both sides (Branch + CallFunction)
    eg = result["graphs"]["EventGraph"]
    eg_classes = sorted({n["class"] for n in eg["nodes"].values()})
    unreal.log(f"[t20] EventGraph classes: {eg_classes}")
    if "K2Node_IfThenElse" not in eg_classes or "K2Node_CallFunction" not in eg_classes:
        unreal.log_error(f"[t20] FAIL - EventGraph missing nodes from one side")
        sys.exit(1)

    # Foo / Baz must contain their nodes too
    foo_nodes = result["graphs"]["Foo"]["nodes"]
    baz_nodes = result["graphs"]["Baz"]["nodes"]
    if not any(n["class"] == "K2Node_CallFunction" for n in foo_nodes.values()):
        unreal.log_error(f"[t20] FAIL - PrintString missing inside Foo")
        sys.exit(1)
    if not any(n["class"] == "K2Node_IfThenElse" for n in baz_nodes.values()):
        unreal.log_error(f"[t20] FAIL - Branch missing inside Baz")
        sys.exit(1)

    status = S.get_blueprint_compile_status(base_bp)
    unreal.log(f"[t20] compile: {status}")
    if status == "Error":
        sys.exit(1)
    unreal.log(f"[t20] PASS - 4 graphs (Foo/Baz/BarEvt/QuxEvt) + EventGraph nodes both ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
