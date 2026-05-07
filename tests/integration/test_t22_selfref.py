"""
T22 - Self-reference.

base: empty BP "T22_Self".
ours: T22_Self adds variable "Next" of its own type (linked list pattern).
        category=object, subobject=/Game/.../T22_Self.T22_Self_C
theirs: no change.

Expected:
  - After apply, the Next variable is added
  - subobject path points back to itself
  - compile UpToDate (the cyclic dependency itself is allowed by UE)
  - dependency check does not flag the self-ref as missing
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

DIR = "/Game/_BPMerge/_t22self"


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
    unreal.log("=== T22: self-reference ===")

    base_bp, base_path = _new_bp("T22_Self")
    ours_bp, ours_path = _new_bp("T22_Ours")
    theirs_bp, theirs_path = _new_bp("T22_Theirs")

    # ours: add a variable that references itself
    self_class_path = f"{base_path}.T22_Self_C"
    ok = S.add_variable_typed(ours_bp, unreal.Name("Next"), "object", self_class_path, "")
    unreal.log(f"[t22] add_variable_typed (self-ref) -> {ok}")
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t22] po: {[p['op'] for p in po]}")
    unreal.log(f"[t22] pt: {[p['op'] for p in pt]}")

    # Check the IR for ours's Next variable
    ours_ir = extract_ir(ours_bp)
    next_var = ours_ir["variables"].get("Next", {})
    unreal.log(f"[t22] ours.Next: category={next_var.get('category')!r} subobject={next_var.get('subobject')!r}")
    if "T22_Self" not in next_var.get("subobject", ""):
        unreal.log_error(f"[t22] FAIL - Next.subobject doesn't reference base: {next_var.get('subobject')!r}")
        sys.exit(1)

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t22] FAIL - conflicts: {conflicts}")
        sys.exit(1)

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    if "Next" not in result["variables"]:
        unreal.log_error(f"[t22] FAIL - Next missing after merge")
        sys.exit(1)
    sub = result["variables"]["Next"].get("subobject", "")
    unreal.log(f"[t22] result.Next.subobject = {sub!r}")
    if "T22_Self" not in sub:
        unreal.log_error(f"[t22] FAIL - self-ref subobject lost")
        sys.exit(1)

    # compile + dependency
    status = S.get_blueprint_compile_status(base_bp)
    unreal.log(f"[t22] compile status: {status}")
    if status == "Error":
        unreal.log_error(f"[t22] FAIL - compile Error on self-ref")
        sys.exit(1)

    deps = verify_dependencies(base_bp)
    self_missing = [d for d in deps if "T22_Self" in d]
    unreal.log(f"[t22] dependencies: {deps}")
    if self_missing:
        unreal.log_error(f"[t22] FAIL - self-ref incorrectly reported missing: {self_missing}")
        sys.exit(1)

    unreal.log(f"[t22] PASS - self-reference handled (status={status}, {time.time()-t0:.1f}s)")
    sys.exit(0)


main()
