"""
T9 — Whether auto-arrange preserves the position of base nodes.

base: place the PrintString node at (200, 300) (the user's intended position).
ours: add a new Branch at (200, 300) (accidentally same position).
theirs: empty change.

After merge:
  - base's PrintString must remain at (200, 300)
  - The newly added Branch should move somewhere like (200+SHIFT, 300)
  - i.e. distinguish between base nodes and new nodes

Currently auto_arrange only preserves the first of sorted(nids) — no guarantee that's the base.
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
from lib.auto_arrange import arrange_overlaps


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t9arr"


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
    unreal.log("=== T9: arrange base preservation ===")

    base_bp, base_path = _new_bp("T9_Base")
    # base PrintString node — intended position (200, 300)
    base_pn = S.add_node_call_function(
        base_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 200, 300
    )
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)
    unreal.log(f"[t9] base PrintString id={base_pn} pos=(200,300)")

    # ours: same setup as base + new Branch node at the same (200, 300) position
    ours_bp, ours_path = _new_bp("T9_Ours")
    S.add_node_call_function(
        ours_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 200, 300
    )
    new_branch = S.add_node_branch(ours_bp, "EventGraph", 200, 300)
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: identical to base (no change)
    theirs_bp, theirs_path = _new_bp("T9_Theirs")
    S.add_node_call_function(
        theirs_bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 200, 300
    )
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[t9] po: {[p['op'] for p in po]} pt: {[p['op'] for p in pt]}")

    merged, conflicts = merge_patches(po, pt)
    if conflicts:
        unreal.log_error(f"[t9] FAIL — conflicts: {conflicts}")
        sys.exit(1)

    id_map = apply_patches(base_bp, merged)
    # Right after apply (before arrange): check base PrintString position
    ir_pre_arrange = extract_ir(base_bp)
    pre_pos = ir_pre_arrange["graphs"]["EventGraph"]["nodes"][base_pn]["pos"]
    unreal.log(f"[t9] before arrange: base PrintString at {pre_pos}")

    # Apply auto_arrange
    shifts = arrange_overlaps(base_bp, id_map=id_map)
    unreal.log(f"[t9] shifts: {shifts}")
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    ir_post = extract_ir(base_bp)
    nodes = ir_post["graphs"]["EventGraph"]["nodes"]
    pn_pos = nodes[base_pn]["pos"]
    unreal.log(f"[t9] after arrange: base PrintString at {pn_pos}")

    # Verify: base PrintString's pos must be preserved at (200, 300)
    if pn_pos != [200, 300]:
        unreal.log_error(f"[t9] FAIL — base PrintString shifted to {pn_pos}, expected [200,300]")
        unreal.log_error(f"    This is the backlog item where auto_arrange can't tell base nodes from new ones.")
        sys.exit(1)

    # Additional check: Branch node should move to a different position (it's new, so shifted)
    branch_node = next(
        (nid for nid, n in nodes.items() if n["class"] == "K2Node_IfThenElse"), None
    )
    if branch_node:
        branch_pos = nodes[branch_node]["pos"]
        unreal.log(f"[t9] Branch at {branch_pos}")
        if branch_pos == [200, 300]:
            unreal.log_error(f"[t9] FAIL — Branch still overlaps base PrintString")
            sys.exit(1)

    unreal.log(f"[t9] case A PASS — base PrintString preserved + Branch shifted")

    # === Case B: reverse — base is IfThenElse (second after sort), new add is CallFunction ===
    # If sorted(nids)[0] is the new node (K2Node_CallFunction_0), the base IfThenElse gets shifted.
    base_bp2, base_path2 = _new_bp("T9B_Base")
    base_branch = S.add_node_branch(base_bp2, "EventGraph", 200, 300)
    BPL.compile_blueprint(base_bp2)
    EAL.save_asset(base_path2)

    ours_bp2, ours_path2 = _new_bp("T9B_Ours")
    S.add_node_branch(ours_bp2, "EventGraph", 200, 300)
    S.add_node_call_function(
        ours_bp2, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 200, 300
    )
    BPL.compile_blueprint(ours_bp2)
    EAL.save_asset(ours_path2)

    theirs_bp2, theirs_path2 = _new_bp("T9B_Theirs")
    S.add_node_branch(theirs_bp2, "EventGraph", 200, 300)
    BPL.compile_blueprint(theirs_bp2)
    EAL.save_asset(theirs_path2)

    ir_b2 = extract_ir(base_bp2)
    po2 = diff_ir(ir_b2, extract_ir(ours_bp2))
    pt2 = diff_ir(ir_b2, extract_ir(theirs_bp2))
    merged2, _ = merge_patches(po2, pt2)
    id_map2 = apply_patches(base_bp2, merged2)
    arrange_overlaps(base_bp2, id_map=id_map2)
    BPL.compile_blueprint(base_bp2)
    EAL.save_asset(base_path2)

    ir_post2 = extract_ir(base_bp2)
    nodes2 = ir_post2["graphs"]["EventGraph"]["nodes"]
    base_branch_pos = nodes2[base_branch]["pos"]
    cf_node = next((nid for nid, n in nodes2.items() if n["class"] == "K2Node_CallFunction"), None)
    cf_pos = nodes2[cf_node]["pos"] if cf_node else None
    unreal.log(f"[t9b] base Branch at {base_branch_pos} (expected [200,300])")
    unreal.log(f"[t9b] new CallFunction at {cf_pos}")

    if base_branch_pos != [200, 300]:
        unreal.log_error(f"[t9b] FAIL — base Branch shifted to {base_branch_pos}")
        unreal.log_error(f"  → exposes the backlog where auto_arrange can't distinguish base nodes from new ones")
        sys.exit(1)

    unreal.log(f"[t9] BOTH CASES PASS ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
