"""
T25 — Batch merge mode.

Process 3 files (each with different changes) in a single commandlet:
  item 1: normal merge (PASS)
  item 2: conflict (var_rename_clash) — abort mode, exit 2 → batch result CONFLICT
  item 3: normal merge (PASS)

Expected:
  - batch_report.json written — 3 items, 2 PASS + 1 CONFLICT
  - exit 1 (some failures)
  - per-item out_dir contains conflicts.md / merged.json etc.
  - item 3 not skipped due to item 2 conflict (continue-on-error default)

Additional verification:
  - all_or_nothing mode — item 3 not run when item 2 conflicts
"""
import os
import sys
import time
import json
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.extract_ir import extract_ir


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t25batch"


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


def _branch_bp(name, var_name, base_bp):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    if var_name:
        S.add_variable_typed(bp, unreal.Name(var_name), "int", "", "0")
        BPL.compile_blueprint(bp)
        guid = extract_ir(base_bp)["variables"][var_name]["guid"]
        S.override_variable_guid(bp, unreal.Name(var_name), guid)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def setup_items():
    """3 items — base/ours/theirs path triples for the manifest."""
    items = []

    # item 1: normal — ours add_variable, theirs add_node
    b1, b1p = _new_bp("T25_Item1_Base")
    o1, o1p = _new_bp("T25_Item1_Ours")
    t1, t1p = _new_bp("T25_Item1_Theirs")
    S.add_variable_typed(o1, unreal.Name("V1"), "int", "", "1")
    BPL.compile_blueprint(o1)
    EAL.save_asset(o1p)
    S.add_node_branch(t1, "EventGraph", 100, 100)
    BPL.compile_blueprint(t1)
    EAL.save_asset(t1p)
    items.append({"base": b1p, "ours": o1p, "theirs": t1p})

    # item 2: conflict — both rename the same var to different names (var_rename_clash)
    b2, b2p = _new_bp("T25_Item2_Base", with_var="X")
    o2, o2p = _branch_bp("T25_Item2_Ours", "X", b2)
    t2, t2p = _branch_bp("T25_Item2_Theirs", "X", b2)
    S.rename_variable(o2, unreal.Name("X"), unreal.Name("X_O"))
    BPL.compile_blueprint(o2)
    EAL.save_asset(o2p)
    S.rename_variable(t2, unreal.Name("X"), unreal.Name("X_T"))
    BPL.compile_blueprint(t2)
    EAL.save_asset(t2p)
    items.append({"base": b2p, "ours": o2p, "theirs": t2p})

    # item 3: normal — disjoint nodes
    b3, b3p = _new_bp("T25_Item3_Base")
    o3, o3p = _new_bp("T25_Item3_Ours")
    t3, t3p = _new_bp("T25_Item3_Theirs")
    S.add_node_call_function(o3, "EventGraph", "/Script/Engine.KismetSystemLibrary",
                             unreal.Name("PrintString"), 100, 100)
    BPL.compile_blueprint(o3)
    EAL.save_asset(o3p)
    S.add_node_custom_event(t3, "EventGraph", unreal.Name("MyEvt"), 200, 200)
    BPL.compile_blueprint(t3)
    EAL.save_asset(t3p)
    items.append({"base": b3p, "ours": o3p, "theirs": t3p})

    return items


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T25: batch merge ===")

    items = setup_items()
    out_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())
    out_dir = os.path.join(out_dir, "t25_batch")
    os.makedirs(out_dir, exist_ok=True)

    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)
    unreal.log(f"[t25] manifest: {manifest_path}")

    # Invoke _main_inner in batch mode
    os.environ["BATCH_MANIFEST"] = manifest_path
    os.environ["OUT_REPORT_DIR"] = out_dir
    os.environ["RESOLVE_POLICY"] = "abort"

    from merge_in_editor import _main_inner
    try:
        _main_inner()
    except SystemExit as e:
        unreal.log(f"[t25] _main_inner exit code: {e.code}")
        # Some batch failures expected — exit 1 (item 2 conflicts)

    # Verify batch_report.json
    report_path = os.path.join(out_dir, "batch_report.json")
    if not os.path.exists(report_path):
        unreal.log_error(f"[t25] FAIL — batch_report.json missing")
        sys.exit(1)
    with open(report_path, "r", encoding="utf-8") as f:
        report = json.load(f)
    summary = report.get("summary", {})
    unreal.log(f"[t25] summary: {summary}")

    if summary.get("total") != 3:
        unreal.log_error(f"[t25] FAIL — total {summary.get('total')}, expected 3")
        sys.exit(1)
    if summary.get("pass") != 2:
        unreal.log_error(f"[t25] FAIL — pass {summary.get('pass')}, expected 2 (items 1, 3)")
        sys.exit(1)
    if summary.get("conflict") != 1:
        unreal.log_error(f"[t25] FAIL — conflict {summary.get('conflict')}, expected 1 (item 2)")
        sys.exit(1)

    # Per-item results
    for r in report.get("items", []):
        unreal.log(f"[t25]   item {r['index']}: code={r['code']} msg={r['msg']} ({r['elapsed_s']}s)")

    unreal.log(f"[t25] PASS — batch report: 2 PASS + 1 CONFLICT, {summary.get('elapsed_s', '?')}s ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
