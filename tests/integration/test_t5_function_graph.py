"""
T5 — Both sides add separate function graphs + nodes inside.

base: empty BP.
ours: add function graph "Foo" + PrintString node inside.
theirs: add function graph "Bar" + Branch node inside.

Expected:
  - po = [add_graph(Foo), add_node(in Foo)]
  - pt = [add_graph(Bar), add_node(in Bar)]
  - merged 4 ops, 0 conflicts
  - After merge, both Foo and Bar are in graphs, with their nodes preserved
  - apply rank: add_graph first, add_node next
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

DIR = "/Game/_BPMerge/_t5fn"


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
    unreal.log("=== T5: function graph merge ===")

    base_bp, base_path = _new_bp("T5_Base")
    ours_bp, ours_path = _new_bp("T5_Ours")
    theirs_bp, theirs_path = _new_bp("T5_Theirs")

    # ours: Foo function graph + PrintString
    S.add_function_graph(ours_bp, unreal.Name("Foo"))
    BPL.compile_blueprint(ours_bp)
    S.add_node_call_function(
        ours_bp, "Foo", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 100, 100
    )
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: Bar function graph + Branch
    S.add_function_graph(theirs_bp, unreal.Name("Bar"))
    BPL.compile_blueprint(theirs_bp)
    S.add_node_branch(theirs_bp, "Bar", 200, 200)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t5] po: {[(p['op'], p.get('graph') or p.get('id', '')) for p in po]}")
    unreal.log(f"[t5] pt: {[(p['op'], p.get('graph') or p.get('id', '')) for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t5] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[t5] FAIL — conflicts: {conflicts}")
        sys.exit(1)

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    graph_names = sorted(result["graphs"].keys())
    unreal.log(f"[t5] result graphs: {graph_names}")
    if "Foo" not in graph_names or "Bar" not in graph_names:
        unreal.log_error(f"[t5] FAIL — Foo/Bar missing in graphs: {graph_names}")
        sys.exit(1)

    foo_nodes = result["graphs"]["Foo"]["nodes"]
    bar_nodes = result["graphs"]["Bar"]["nodes"]
    has_print = any(n["class"] == "K2Node_CallFunction" for n in foo_nodes.values())
    has_branch = any(n["class"] == "K2Node_IfThenElse" for n in bar_nodes.values())
    unreal.log(f"[t5] Foo PrintString={has_print} Bar Branch={has_branch}")
    if not (has_print and has_branch):
        unreal.log_error(f"[t5] FAIL — nodes missing")
        sys.exit(1)

    status = S.get_blueprint_compile_status(base_bp)
    if status == "Error":
        unreal.log_error(f"[t5] FAIL — compile error")
        sys.exit(1)
    unreal.log(f"[t5] PASS — Foo+Bar graphs + nodes (status={status}, {time.time()-t0:.1f}s)")
    sys.exit(0)


main()
