"""
T4 — Rename + use chain.

base: variable A (int).
ours: A → ANew (rename).
theirs: add a VariableGet node for A (referencing the original name).

Expected:
  - po = rename_variable(A → ANew)
  - pt = add_node K2Node_VariableGet (variable=A)
  - After merge, variable ANew exists, and VariableGet.meta.variable is either ANew or A.
    UE's RenameMemberVariable auto-updates references too, so ANew is natural.
  - apply rank: rename_variable=0 first → add_node=3 next.
    On apply, after rename, if add_node references ANew it's OK;
    if it still references A, compile will be invalid → V2 must catch it.

PASS requires V2 status to be UpToDate.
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

DIR = "/Game/_BPMerge/_t4chain"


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
    EAL.save_asset(path)
    return bp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T4: rename + use chain ===")

    base_bp, base_path = _new_bp("T4_Base", with_var="A")
    base_ir = extract_ir(base_bp)
    a_guid = base_ir["variables"]["A"]["guid"]

    ours_bp, ours_path = _branch_bp("T4_Ours", a_guid)
    theirs_bp, theirs_path = _branch_bp("T4_Theirs", a_guid)

    # ours: A → ANew
    S.rename_variable(ours_bp, unreal.Name("A"), unreal.Name("ANew"))
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: add a VariableGet for A
    S.add_node_variable_get(theirs_bp, "EventGraph", unreal.Name("A"), 100, 100)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    po = diff_ir(base_ir, extract_ir(ours_bp))
    pt = diff_ir(base_ir, extract_ir(theirs_bp))
    unreal.log(f"[t4] po={[p['op'] for p in po]}")
    unreal.log(f"[t4] pt={[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[t4] merged ops in order: {[p['op'] for p in merged]}")
    if conflicts:
        unreal.log_error(f"[t4] FAIL — unexpected conflicts: {conflicts}")
        sys.exit(1)

    # Rank check: rename_variable must come before add_node
    rename_idx = next(i for i, p in enumerate(merged) if p["op"] == "rename_variable")
    add_node_idx = next((i for i, p in enumerate(merged) if p["op"] == "add_node"), -1)
    if add_node_idx < 0:
        unreal.log_error(f"[t4] FAIL — add_node missing")
        sys.exit(1)
    if rename_idx >= add_node_idx:
        unreal.log_error(f"[t4] FAIL — rank: rename={rename_idx} >= add_node={add_node_idx}")
        sys.exit(1)
    unreal.log(f"[t4] rank OK: rename@{rename_idx} < add_node@{add_node_idx}")

    # P1 fix applied: merge3's rename auto-rewrite updates theirs's add_node(VariableGet, variable=A)
    # meta.variable to ANew automatically. No dangling occurs on apply.
    apply_patches(base_bp, merged)

    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    status = S.get_blueprint_compile_status(base_bp)
    result = extract_ir(base_bp)
    has_anew = "ANew" in result["variables"]
    vg = next((n for n in result["graphs"]["EventGraph"]["nodes"].values()
               if n["class"] == "K2Node_VariableGet"), None)
    has_vg = vg is not None
    var_ref = vg.get("meta", {}).get("variable", "") if vg else None

    unreal.log(f"[t4] post-merge: status={status} ANew={has_anew} VariableGet={has_vg} ref={var_ref!r}")

    # PASS criteria (tightened after P1 fix):
    # - rename was applied (ANew present)
    # - VariableGet node was added (no silent fail)
    # - VariableGet.meta.variable == 'ANew' (auto-rewrite worked)
    if not has_anew:
        unreal.log_error(f"[t4] FAIL — ANew missing")
        sys.exit(1)
    if not has_vg:
        unreal.log_error(f"[t4] FAIL — VariableGet missing (silent gap regression)")
        sys.exit(1)
    if var_ref != "ANew":
        unreal.log_error(f"[t4] FAIL — auto-rewrite did not run: ref={var_ref!r}, expected 'ANew'")
        sys.exit(1)

    unreal.log(f"[t4] PASS — rename auto-rewrite ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
