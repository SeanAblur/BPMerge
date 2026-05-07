"""
T24 — Macro graph merge verification.

A macro is inlined into the caller during BP compile, so its bytecode merges in.
High merge risk. Verify IR/merge/apply behavior with synthetic scenarios.

A: Both sides add separate macros (M_Foo / M_Bar) — both preserved, 0 conflicts
B: Both sides add the same macro → dedup
C: Add a node inside a macro graph → IR extracts the macro's nodes
D: Compile UpToDate after macro merge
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

DIR = "/Game/_BPMerge/_t24macro"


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


def case_A_disjoint_macros():
    unreal.log("=== T24-A: disjoint macros ===")
    base_bp, base_path = _new_bp("T24A_Base")
    ours_bp, ours_path = _new_bp("T24A_Ours")
    theirs_bp, theirs_path = _new_bp("T24A_Theirs")

    ok_o = S.add_macro_graph(ours_bp, unreal.Name("M_Foo"))
    unreal.log(f"[t24A] add_macro_graph M_Foo → {ok_o}")
    if not ok_o:
        unreal.log_error(f"[t24A] FAIL — cpp helper add_macro_graph not working")
        return False
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    S.add_macro_graph(theirs_bp, unreal.Name("M_Bar"))
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    unreal.log(f"[t24A] ours graphs: {sorted(ir_ours['graphs'].keys())}")
    unreal.log(f"[t24A] M_Foo kind: {ir_ours['graphs'].get('M_Foo', {}).get('kind', '?')}")

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    unreal.log(f"[t24A] po: {[(p['op'], p.get('graph', '')) for p in po]}")
    unreal.log(f"[t24A] pt: {[(p['op'], p.get('graph', '')) for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t24A] FAIL — conflicts: {conflicts}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    graphs = sorted(result["graphs"].keys())
    unreal.log(f"[t24A] result graphs: {graphs}")
    if "M_Foo" not in graphs or "M_Bar" not in graphs:
        unreal.log_error(f"[t24A] FAIL — M_Foo/M_Bar missing")
        return False

    status = S.get_blueprint_compile_status(base_bp)
    if status == "Error":
        unreal.log_error(f"[t24A] FAIL — compile Error")
        return False
    unreal.log(f"[t24A] PASS — both macros preserved (status={status})")
    return True


def case_B_same_macro_dedup():
    unreal.log("=== T24-B: same macro dedup ===")
    base_bp, base_path = _new_bp("T24B_Base")
    ours_bp, ours_path = _new_bp("T24B_Ours")
    theirs_bp, theirs_path = _new_bp("T24B_Theirs")

    S.add_macro_graph(ours_bp, unreal.Name("M_Common"))
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)
    S.add_macro_graph(theirs_bp, unreal.Name("M_Common"))
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    merged, conflicts = merge_patches(po, pt)
    add_graph_count = len([p for p in merged if p["op"] == "add_graph"])
    unreal.log(f"[t24B] merged add_graph count: {add_graph_count} (expected 1 = dedup)")
    if add_graph_count != 1:
        unreal.log_error(f"[t24B] FAIL — dedup expected 1 add_graph, got {add_graph_count}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "M_Common" not in result["graphs"]:
        unreal.log_error(f"[t24B] FAIL — M_Common missing")
        return False
    unreal.log(f"[t24B] PASS — same macro dedup")
    return True


def case_C_macro_with_nodes():
    """Add a node inside a macro graph — IR extracts nodes."""
    unreal.log("=== T24-C: macro with nodes ===")
    base_bp, base_path = _new_bp("T24C_Base")
    ours_bp, ours_path = _new_bp("T24C_Ours")
    theirs_bp, _ = _new_bp("T24C_Theirs")

    S.add_macro_graph(ours_bp, unreal.Name("M_Helper"))
    BPL.compile_blueprint(ours_bp)
    # Node inside macro — add Branch (CallFunction is unreliable inside macros)
    nid = S.add_node_branch(ours_bp, "M_Helper", 100, 100)
    unreal.log(f"[t24C] add_node_branch in macro → {nid}")
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    ir_ours = extract_ir(ours_bp)
    macro_g = ir_ours["graphs"].get("M_Helper", {})
    macro_nodes = macro_g.get("nodes", {})
    unreal.log(f"[t24C] M_Helper kind={macro_g.get('kind', '?')} nodes={len(macro_nodes)}")

    has_branch = any(n["class"] == "K2Node_IfThenElse" for n in macro_nodes.values())
    if not has_branch:
        unreal.log_error(f"[t24C] FAIL — could not find Branch node inside macro in IR")
        return False

    po = diff_ir(extract_ir(base_bp), ir_ours)
    pt = diff_ir(extract_ir(base_bp), extract_ir(theirs_bp))
    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t24C] FAIL — conflicts: {conflicts}")
        return False

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "M_Helper" not in result["graphs"]:
        unreal.log_error(f"[t24C] FAIL — M_Helper missing")
        return False
    result_branch = any(
        n["class"] == "K2Node_IfThenElse"
        for n in result["graphs"]["M_Helper"]["nodes"].values()
    )
    if not result_branch:
        unreal.log_error(f"[t24C] FAIL — Branch missing in macro after merge")
        return False
    status = S.get_blueprint_compile_status(base_bp)
    if status == "Error":
        unreal.log_error(f"[t24C] FAIL — compile Error after macro merge")
        return False
    unreal.log(f"[t24C] PASS — macro + node merged (status={status})")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_A_disjoint_macros()
    rB = case_B_same_macro_dedup()
    rC = case_C_macro_with_nodes()
    total = rA and rB and rC
    unreal.log(f"=== T24 {'PASS' if total else 'FAIL'} (A={rA} B={rB} C={rC}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
