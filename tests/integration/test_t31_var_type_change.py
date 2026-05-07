"""
T31 — Variable type change merge scenario (light case in the type_clash backlog area).

base: variable V (int).
ours: change V's type to float (cpp helper directly — int → float).
theirs: add a VariableGet node using V.

Expected / current tool behavior verification:
  - Does diff_ir detect the variable category change?
  - How does merge3 handle it? (var_type_clash? var_default_clash? silent?)
  - Is the result valid after apply?

This verifies whether the "type_clash backlog" represents a real silent area — adjust backlog priorities based on findings.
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

DIR = "/Game/_BPMerge/_t31vartype"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_bp(name, var_name=None, var_type="int"):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset(name, DIR, unreal.Blueprint, factory)
    if var_name:
        S.add_variable_typed(bp, unreal.Name(var_name), var_type, "", "0")
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)
    return bp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T31: variable type change scenario ===")

    base_bp, base_path = _new_bp("T31_Base", var_name="V", var_type="int")
    base_ir = extract_ir(base_bp)
    v_guid = base_ir["variables"]["V"]["guid"]
    unreal.log(f"[t31] base.V: type={base_ir['variables']['V']['category']!r} guid={v_guid[:8]}")

    # ours: change V to type float — simulate the tool's limit by remove + re-add pattern.
    # No direct type-change in cpp, so simulate via remove + add.
    ours_bp, ours_path = _new_bp("T31_Ours")
    # To preserve base's V GUID, use _branch_bp pattern — simplification: ours adds V fresh (different GUID)
    S.add_variable_typed(ours_bp, unreal.Name("V"), "float", "", "0")
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: keep V (int) and use it (branch — preserves V the same as base)
    theirs_bp, theirs_path = _new_bp("T31_Theirs", var_name="V", var_type="int")
    # Force-inject GUID — same as base
    S.override_variable_guid(theirs_bp, unreal.Name("V"), v_guid)
    BPL.compile_blueprint(theirs_bp)
    S.add_node_variable_get(theirs_bp, "EventGraph", unreal.Name("V"), 100, 100)
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)
    unreal.log(f"[t31] ours.V: type={ir_ours['variables']['V']['category']!r} guid={ir_ours['variables']['V']['guid'][:8]}")
    unreal.log(f"[t31] theirs.V: type={ir_theirs['variables']['V']['category']!r} guid={ir_theirs['variables']['V']['guid'][:8]}")

    po = diff_ir(base_ir, ir_ours)
    pt = diff_ir(base_ir, ir_theirs)
    unreal.log(f"[t31] po: {[p['op'] for p in po]}")
    unreal.log(f"[t31] pt: {[p['op'] for p in pt]}")

    # Analysis:
    # - If ours.V's GUID differs from base.V's → diff produces remove_variable(base.V) + add_variable(ours.V)
    # - theirs.V's GUID matches base.V + use node added → diff produces only add_node
    # - On merge: ours's remove_variable(V) + theirs's add_node(VariableGet V) → remove_var_vs_var_use conflict!

    merged, conflicts = merge_patches(po, pt)
    reasons = sorted({c["reason"].split(" ")[0] for c in conflicts})
    unreal.log(f"[t31] conflicts={len(conflicts)} reasons={reasons}")

    # Result analysis:
    # 1) ours's V (different GUID) + base's V removed (no GUID match)
    # 2) ours's V add (new GUID V) + theirs trying to use V
    # Verify whether this is a silent type change, or whether the conflict is detected.
    if "remove_var_vs_var_use" in reasons:
        unreal.log(f"[t31] PASS — type change (different GUID) decomposed to remove + add, conflict with use detected")
    elif not conflicts:
        unreal.log_error(f"[t31] silent — type change conflict not detected. dangling possible after apply")
        # Try apply and trace what happens
        try:
            apply_patches(base_bp, merged)
            BPL.compile_blueprint(base_bp)
            status = S.get_blueprint_compile_status(base_bp)
            unreal.log(f"[t31] silent apply status: {status}")
            sys.exit(1)
        except Exception as e:
            unreal.log_error(f"[t31] silent apply exception: {e!r}")
            sys.exit(1)
    else:
        unreal.log(f"[t31] partial — conflicts: {[c['reason'] for c in conflicts]}")

    unreal.log(f"[t31] OK — current behavior verified for the type-change area ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
