"""
DRY_RUN mode verification — DRY_RUN env branch in merge_in_editor.py.

Reuses Phase 2.5e's C1 (disjoint rename) assets:
  - BASE_PATH=/Game/_BPMerge/_phase25e/C1_Base
  - OURS_PATH=...C1_Ours, THEIRS_PATH=...C1_Theirs

Since base may already be merged, set up fresh under _drytest/ and then invoke DRY_RUN.
After DRY_RUN, compare extract_ir before/after to verify base was not modified.
"""
import os
import sys
import time
import json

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

DIR = "/Game/_BPMerge/_drytest"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name, base_vars):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    for v in base_vars:
        S.add_variable_typed(bp, unreal.Name(v[0]), v[1], "", v[2])
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def _branch_bp(name, base_vars, base_bp):
    bp, path = _new_bp(name, base_vars)
    base_ir = extract_ir(base_bp)
    for v in base_vars:
        guid = base_ir["variables"][v[0]]["guid"]
        S.override_variable_guid(bp, unreal.Name(v[0]), guid)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def main():
    _ensure_dir()
    base_vars = [("Speed", "float", "1.0"), ("Counter", "int", "0")]
    base_bp, base_path = _new_bp("D_Base", base_vars)
    ours_bp, ours_path = _branch_bp("D_Ours", base_vars, base_bp)
    theirs_bp, theirs_path = _branch_bp("D_Theirs", base_vars, base_bp)

    S.rename_variable(ours_bp, unreal.Name("Speed"), unreal.Name("Velocity"))
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)
    S.rename_variable(theirs_bp, unreal.Name("Counter"), unreal.Name("Count"))
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    # Capture base IR before DRY_RUN
    ir_before = extract_ir(base_bp)
    base_vars_before = sorted(ir_before["variables"].keys())
    unreal.log(f"[dry] base BEFORE vars={base_vars_before}")

    # Within the same commandlet, call merge_in_editor's _main_inner directly (DRY_RUN=1)
    os.environ["BASE_PATH"] = base_path
    os.environ["OURS_PATH"] = ours_path
    os.environ["THEIRS_PATH"] = theirs_path
    os.environ["RESOLVE_POLICY"] = "abort"
    os.environ["OUT_REPORT_DIR"] = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())
    os.environ["DRY_RUN"] = "1"

    # _main_inner calls sys.exit, so wrap with try/except SystemExit
    from merge_in_editor import _main_inner
    try:
        _main_inner()
    except SystemExit as e:
        if e.code != 0:
            unreal.log_error(f"[dry] FAIL — _main_inner exited {e.code}")
            sys.exit(1)

    # Compare base IR after DRY_RUN — must be unchanged
    base_bp_after = EAL.load_asset(base_path)
    ir_after = extract_ir(base_bp_after)
    base_vars_after = sorted(ir_after["variables"].keys())
    unreal.log(f"[dry] base AFTER  vars={base_vars_after}")

    if base_vars_before != base_vars_after:
        unreal.log_error(f"[dry] FAIL — base changed: {base_vars_before} -> {base_vars_after}")
        sys.exit(1)

    delta = diff_ir(ir_before, ir_after)
    if delta:
        unreal.log_error(f"[dry] FAIL — base IR delta non-empty: {len(delta)} ops")
        for p in delta[:5]:
            unreal.log_error(f"[dry]   {p}")
        sys.exit(1)

    # Check that merged.json was written
    merged_json = os.path.join(os.environ["OUT_REPORT_DIR"], "merged.json")
    if not os.path.exists(merged_json):
        unreal.log_error(f"[dry] FAIL — merged.json missing at {merged_json}")
        sys.exit(1)
    with open(merged_json, "r", encoding="utf-8") as f:
        merged = json.load(f)
    rename_ops = [p for p in merged if p["op"] == "rename_variable"]
    if len(rename_ops) != 2:
        unreal.log_error(f"[dry] FAIL — expected 2 rename ops in merged.json, got {len(rename_ops)}")
        sys.exit(1)

    unreal.log(f"[dry] PASS — base unchanged + merged.json has {len(rename_ops)} renames")
    sys.exit(0)


main()
