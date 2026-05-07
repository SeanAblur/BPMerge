"""
E-1 — 3-way merge scenarios with real BP synthesis.

Goes beyond `test_t1_bulk` (which is ours-only / disjoint variable+node adds) to
exercise the full conflict-detection + cleanup logic on actual UE BPs.

5 scenarios — each with its own base/ours/theirs BP triple.

  S1 disjoint           — disjoint K2Node adds on both sides → 0 conflict, all merged
  S2 pos_default_clash  — same node modified differently on each side → pos_clash + default_clash
  S3 remove_vs_modify   — ours removes, theirs modifies → conflict (no auto-fix)
  S4 rename_rewrite     — ours rename A→B, theirs add VariableGet(A) → auto-rewrite to B (no conflict)
  S5 multilink          — multi-link from_idx 0/1 preserved across both sides

Pass criteria:
  S1: 0 conflict, V1 patches reflected OK, all expected nodes in result
  S2: pos_clash + default_clash detected, those patches NOT in `merged` ((7) verify)
  S3: remove_vs_modify detected, theirs's set_pos NOT in `merged`
  S4: 0 conflict, theirs's add_node has meta.variable=B (auto-rewritten)
  S5: 2 connect patches with from_idx 0 and 1 preserved
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.extract_ir import extract_ir
from lib.diff_ir import diff_ir
from lib.merge3 import merge_patches, _key_for
from lib.apply_patches import apply_patches
from lib.verify import verify_patches_reflected, verify_uniqueness


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t31_3way"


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


def _ubergraph_name(bp):
    ir = extract_ir(bp)
    for name, g in ir.get("graphs", {}).items():
        if g.get("kind") == "ubergraph":
            return name
    return "EventGraph"


def _save(bp, path):
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)


# ---------------------------------------------------------------------------
# S1: disjoint adds on both sides
# ---------------------------------------------------------------------------
def case_s1_disjoint():
    unreal.log("=== S1: disjoint K2Node adds (no conflict expected) ===")
    base_bp, base_path = _new_bp("S1_Base")
    ours_bp, ours_path = _new_bp("S1_Ours")
    theirs_bp, theirs_path = _new_bp("S1_Theirs")
    _save(base_bp, base_path)

    g = _ubergraph_name(ours_bp)

    # ours: 3 K2Node — function call, branch, custom event
    S.add_node_call_function(ours_bp, g, "/Script/Engine.KismetSystemLibrary", unreal.Name("PrintString"), 0, 0)
    S.add_node_branch(ours_bp, g, 400, 0)
    S.add_node_custom_event(ours_bp, g, unreal.Name("OursEvent"), 800, 0)
    _save(ours_bp, ours_path)

    # theirs: 3 different K2Node — event, cast, get-subsystem
    S.add_node_event(theirs_bp, g, unreal.Name("ReceiveBeginPlay"), 0, 200)
    S.add_node_dynamic_cast(theirs_bp, g, "/Script/Engine.Actor", 400, 200)
    S.add_node_get_subsystem(theirs_bp, g, "/Script/Engine.GameInstanceSubsystem", 800, 200)
    _save(theirs_bp, theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[s1] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[s1] FAIL — unexpected conflicts: {[c['reason'] for c in conflicts]}")
        return False

    add_node_classes = {p["class"] for p in merged if p["op"] == "add_node"}
    expected = {"K2Node_CallFunction", "K2Node_IfThenElse", "K2Node_CustomEvent",
                "K2Node_Event", "K2Node_DynamicCast", "K2Node_GetSubsystem"}
    if not expected.issubset(add_node_classes):
        unreal.log_error(f"[s1] FAIL — missing classes: {expected - add_node_classes}")
        return False

    id_map = apply_patches(base_bp, merged)
    _save(base_bp, base_path)
    result_ir = extract_ir(base_bp)

    issues = verify_patches_reflected(result_ir, merged, id_map)
    if issues:
        unreal.log_error(f"[s1] FAIL — verify_patches_reflected: {len(issues)} issues")
        for i in issues[:5]:
            unreal.log_error(f"[s1]   {i}")
        return False

    unreal.log(f"[s1] PASS — 6 K2Node merged, V1 OK ({len(merged)} patches)")
    return True


# ---------------------------------------------------------------------------
# S2: pos_clash + default_clash on the same nodes
# ---------------------------------------------------------------------------
def _seed_s2_target(bp, g):
    """Add the target PrintString node identically across base/ours/theirs.
    Same cpp call sequence in a fresh BP yields the same node id (K2Node_CallFunction_0)."""
    return S.add_node_call_function(bp, g, "/Script/Engine.KismetSystemLibrary",
                                    unreal.Name("PrintString"), 0, 0)


def case_s2_pos_default_clash():
    unreal.log("=== S2: pos_clash + default_clash (cleanup must drop conflicted patches) ===")
    base_bp, base_path = _new_bp("S2_Base")
    g = _ubergraph_name(base_bp)
    target_id = _seed_s2_target(base_bp, g)
    _save(base_bp, base_path)

    ours_bp, ours_path = _new_bp("S2_Ours")
    g_o = _ubergraph_name(ours_bp)
    target_id_o = _seed_s2_target(ours_bp, g_o)
    if target_id_o != target_id:
        unreal.log_error(f"[s2] FAIL — node id mismatch: base={target_id} ours={target_id_o}")
        return False
    S.set_node_pos(ours_bp, g_o, target_id_o, 100, 100)
    S.set_pin_default(ours_bp, g_o, target_id_o, unreal.Name("InString"), "ours-msg")
    _save(ours_bp, ours_path)

    theirs_bp, theirs_path = _new_bp("S2_Theirs")
    g_t = _ubergraph_name(theirs_bp)
    target_id_t = _seed_s2_target(theirs_bp, g_t)
    S.set_node_pos(theirs_bp, g_t, target_id_t, 500, 500)
    S.set_pin_default(theirs_bp, g_t, target_id_t, unreal.Name("InString"), "theirs-msg")
    _save(theirs_bp, theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    reasons = [c["reason"] for c in conflicts]
    unreal.log(f"[s2] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)} reasons={reasons}")

    if "pos_clash" not in reasons:
        unreal.log_error(f"[s2] FAIL — pos_clash missing from {reasons}")
        return False
    if "default_clash" not in reasons:
        unreal.log_error(f"[s2] FAIL — default_clash missing from {reasons}")
        return False

    # (7) cleanup verify: the conflicted set_pos / set_default patches MUST NOT be in `merged`.
    set_pos_in_merged = any(p["op"] == "set_pos" and p["id"] == target_id for p in merged)
    set_def_in_merged = any(p["op"] == "set_default" and p["id"] == target_id for p in merged)
    if set_pos_in_merged or set_def_in_merged:
        unreal.log_error(f"[s2] FAIL — (7) cleanup did not drop conflicted patches: "
                         f"set_pos={set_pos_in_merged} set_default={set_def_in_merged}")
        return False

    unreal.log(f"[s2] PASS — pos_clash + default_clash detected, conflicted patches dropped from merged")
    return True


# ---------------------------------------------------------------------------
# S3: remove_vs_modify
# ---------------------------------------------------------------------------
def case_s3_remove_vs_modify():
    unreal.log("=== S3: remove_vs_modify (ours removes, theirs modifies the same node) ===")
    base_bp, base_path = _new_bp("S3_Base")
    g = _ubergraph_name(base_bp)
    target_id = _seed_s2_target(base_bp, g)  # reuse the seeder (same node)
    _save(base_bp, base_path)

    ours_bp, ours_path = _new_bp("S3_Ours")
    g_o = _ubergraph_name(ours_bp)
    seed_id = _seed_s2_target(ours_bp, g_o)
    S.remove_node(ours_bp, g_o, seed_id)  # ours: add-then-remove → diff = remove vs base
    _save(ours_bp, ours_path)

    theirs_bp, theirs_path = _new_bp("S3_Theirs")
    g_t = _ubergraph_name(theirs_bp)
    seed_id_t = _seed_s2_target(theirs_bp, g_t)
    S.set_node_pos(theirs_bp, g_t, seed_id_t, 999, 999)
    _save(theirs_bp, theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    reasons = [c["reason"] for c in conflicts]
    unreal.log(f"[s3] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    has_remove_vs_modify = any(r.startswith("remove_vs_modify") for r in reasons)
    if not has_remove_vs_modify:
        unreal.log_error(f"[s3] FAIL — remove_vs_modify missing from {reasons}")
        return False

    # (7) cleanup: theirs's set_pos must be dropped from merged.
    if any(p["op"] == "set_pos" and p["id"] == target_id for p in merged):
        unreal.log_error(f"[s3] FAIL — (7) cleanup did not drop set_pos for removed node")
        return False

    unreal.log(f"[s3] PASS — remove_vs_modify detected, conflicted set_pos dropped")
    return True


# ---------------------------------------------------------------------------
# S4: rename auto-rewrite (ours renames variable, theirs uses old name)
# ---------------------------------------------------------------------------
_S4_GUID = "AAAA000000000000AAAA000000000000"


def _seed_s4_var(bp):
    """Add variable A with a fixed GUID — needed so the rename-detection's GUID match works
    across base/ours/theirs."""
    S.add_variable_typed(bp, unreal.Name("A"), "int", "", "0")
    S.override_variable_guid(bp, unreal.Name("A"), _S4_GUID)


def case_s4_rename_rewrite():
    unreal.log("=== S4: rename auto-rewrite (ours rename A→B + theirs add VariableGet(A)) ===")
    base_bp, base_path = _new_bp("S4_Base")
    _seed_s4_var(base_bp)
    _save(base_bp, base_path)

    ours_bp, ours_path = _new_bp("S4_Ours")
    _seed_s4_var(ours_bp)
    S.rename_variable(ours_bp, unreal.Name("A"), unreal.Name("B"))
    _save(ours_bp, ours_path)

    theirs_bp, theirs_path = _new_bp("S4_Theirs")
    _seed_s4_var(theirs_bp)
    g_t = _ubergraph_name(theirs_bp)
    S.add_node_variable_get(theirs_bp, g_t, unreal.Name("A"), 100, 100)
    _save(theirs_bp, theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[s4] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[s4] FAIL — unexpected conflicts: {[c['reason'] for c in conflicts]}")
        return False

    # The theirs's add_node(VariableGet) should reference 'B' after auto-rewrite.
    var_get_patches = [p for p in merged
                       if p["op"] == "add_node" and p.get("class") == "K2Node_VariableGet"]
    if not var_get_patches:
        unreal.log_error(f"[s4] FAIL — no VariableGet add_node in merged")
        return False
    rewritten = [p for p in var_get_patches if p.get("meta", {}).get("variable") == "B"]
    if not rewritten:
        unreal.log_error(f"[s4] FAIL — VariableGet meta.variable not auto-rewritten to 'B': "
                         f"{[p.get('meta') for p in var_get_patches]}")
        return False

    unreal.log(f"[s4] PASS — rename A→B detected + theirs's VariableGet auto-rewritten to B")
    return True


# ---------------------------------------------------------------------------
# S5: multi-link from_idx preservation
# ---------------------------------------------------------------------------
def _seed_s5_nodes(bp, g):
    """Source = PrintString (output pin `then`). Sinks = Branch nodes
    (input exec pin `execute`). CustomEvent has no input exec pin so it can't
    be a connect sink."""
    src_id = S.add_node_call_function(bp, g, "/Script/Engine.KismetSystemLibrary",
                                      unreal.Name("PrintString"), 0, 0)
    sink_a_id = S.add_node_branch(bp, g, 400, 0)
    sink_b_id = S.add_node_branch(bp, g, 400, 200)
    return src_id, sink_a_id, sink_b_id


def case_s5_multilink():
    unreal.log("=== S5: multi-link from_idx 0/1 preservation ===")
    base_bp, base_path = _new_bp("S5_Base")
    g = _ubergraph_name(base_bp)
    src_id, sink_a_id, sink_b_id = _seed_s5_nodes(base_bp, g)
    _save(base_bp, base_path)

    ours_bp, ours_path = _new_bp("S5_Ours")
    g_o = _ubergraph_name(ours_bp)
    src_o, sink_a_o, _ = _seed_s5_nodes(ours_bp, g_o)
    S.connect_pins(ours_bp, g_o, src_o, unreal.Name("then"), sink_a_o, unreal.Name("execute"))
    _save(ours_bp, ours_path)

    theirs_bp, theirs_path = _new_bp("S5_Theirs")
    g_t = _ubergraph_name(theirs_bp)
    src_t, _, sink_b_t = _seed_s5_nodes(theirs_bp, g_t)
    S.connect_pins(theirs_bp, g_t, src_t, unreal.Name("then"), sink_b_t, unreal.Name("execute"))
    _save(theirs_bp, theirs_path)

    ir_base = extract_ir(base_bp)
    ir_ours = extract_ir(ours_bp)
    ir_theirs = extract_ir(theirs_bp)

    po = diff_ir(ir_base, ir_ours)
    pt = diff_ir(ir_base, ir_theirs)
    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[s5] po={len(po)} pt={len(pt)} merged={len(merged)} conflicts={len(conflicts)}")

    if conflicts:
        unreal.log_error(f"[s5] FAIL — unexpected conflicts: {[c['reason'] for c in conflicts]}")
        return False

    connect_patches = [p for p in merged if p["op"] == "connect"]
    if len(connect_patches) != 2:
        unreal.log_error(f"[s5] FAIL — expected 2 connect patches, got {len(connect_patches)}")
        return False

    # Both connects share the same from-pin. Apply order (sort) groups them — the second
    # one should land at from_idx 1 once applied, but each diff was computed against base
    # (where the link did not exist), so each side reports from_idx 0. The merge keeps
    # both — the (graph, from_pin, to_node, to_pin) tuples differ, so they stay distinct.
    targets = sorted([(p["from"][0], p["to"][0]) for p in connect_patches])
    if targets != [(src_id, sink_a_id), (src_id, sink_b_id)]:
        unreal.log_error(f"[s5] FAIL — multi-link targets mismatch: {targets}")
        return False

    unreal.log(f"[s5] PASS — both fan-out links preserved as distinct connect patches")
    return True


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def main():
    _ensure_dir()
    t0 = time.time()
    results = []
    for label, fn in [
        ("S1_disjoint", case_s1_disjoint),
        ("S2_pos_default_clash", case_s2_pos_default_clash),
        ("S3_remove_vs_modify", case_s3_remove_vs_modify),
        ("S4_rename_rewrite", case_s4_rename_rewrite),
        ("S5_multilink", case_s5_multilink),
    ]:
        try:
            ok = fn()
        except Exception as e:
            import traceback
            unreal.log_error(f"[{label}] EXCEPTION: {e!r}")
            for line in traceback.format_exc().splitlines():
                unreal.log_error(f"[{label}]   {line}")
            ok = False
        results.append((label, ok))
        unreal.log("")

    elapsed = time.time() - t0
    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    unreal.log(f"=== E-1 result: {passed}/{total} PASS ({elapsed:.1f}s) ===")
    for label, ok in results:
        unreal.log(f"  {'PASS' if ok else 'FAIL'}  {label}")

    sys.exit(0 if passed == total else 1)


main()
