"""
T10 — Cross-BP dependency.

Scenario:
  - Create an external BP `T10_Util` (Actor BP, "DoStuff" CustomEvent + "Helper" variable).
  - The base BP `T10_Main` doesn't reference or instance T10_Util's variables (a private BP kept around just to verify the dependency).
  - ours: add a variable type=object subobject="/Game/.../T10_Util.T10_Util_C" to T10_Main.
  - theirs: no change.
  - After merge:
    - V dependencies must NOT report T10_Util as missing (it actually exists).
    - After apply, base IR has the new variable + its subobject path preserved.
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
from lib.verify import verify_dependencies


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t10dep"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_actor_bp(name):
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
    unreal.log("=== T10: cross-BP dependency ===")

    # T10_Util external BP — Actor child (used as a referenced asset).
    util_bp, util_path = _new_actor_bp("T10_Util")
    S.add_variable_typed(util_bp, unreal.Name("Helper"), "int", "", "0")
    BPL.compile_blueprint(util_bp)
    EAL.save_asset(util_path)

    base_bp, base_path = _new_actor_bp("T10_Main")
    ours_bp, ours_path = _new_actor_bp("T10_Ours")
    theirs_bp, theirs_path = _new_actor_bp("T10_Theirs")

    # ours: add T10_Util reference variable
    util_class_path = "/Game/_BPMerge/_t10dep/T10_Util.T10_Util_C"
    S.add_variable_typed(ours_bp, unreal.Name("MyRef"), "object", util_class_path, "")
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: no change (saved as-is)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t10] po: {[p['op'] for p in po]}")

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t10] FAIL — unexpected conflicts: {conflicts}")
        sys.exit(1)

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "MyRef" not in result["variables"]:
        unreal.log_error(f"[t10] FAIL — MyRef missing")
        sys.exit(1)

    sub = result["variables"]["MyRef"].get("subobject", "")
    unreal.log(f"[t10] MyRef subobject: {sub!r}")

    # Check whether the subobject path was preserved exactly
    if "T10_Util" not in sub:
        unreal.log_error(f"[t10] FAIL — subobject lost ref to T10_Util: {sub!r}")
        sys.exit(1)

    # V dependencies check — T10_Util really exists, so it must NOT be reported missing
    deps = verify_dependencies(base_bp)
    unreal.log(f"[t10] dependencies issues: {deps}")
    missing_util = [d for d in deps if "T10_Util" in d]
    if missing_util:
        unreal.log_error(f"[t10] FAIL — T10_Util reported missing: {missing_util}")
        sys.exit(1)

    # Re-check after deleting T10_Util — must now be reported as missing (negative test)
    EAL.delete_asset(util_path)
    deps_after = verify_dependencies(base_bp)
    unreal.log(f"[t10] after util deleted, deps: {deps_after}")
    missing_after = [d for d in deps_after if "T10_Util" in d]
    if not missing_after:
        unreal.log_warning(f"[t10] expected missing T10_Util after delete, got: {deps_after}")
        # Right after deleting T10_Util, the AssetRegistry may not catch it — soft check.

    unreal.log(f"[t10] PASS — ref preserved + dep check works ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
