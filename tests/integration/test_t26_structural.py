"""
T26 — Structural property checks (derived from external LLM critique + line review analysis).

A: IR determinism — extracting the same BP twice → same IR?
B: diff(A, A) == [] — trivial corollary of IR determinism
C: diff anti-symmetry — are diff(A→B) and diff(B→A) inverses?
D: merge commutativity (policy=abort) — do merge(po, pt) and merge(pt, po) yield identical conflicts/merged?
E: Sorting determinism for the same patches twice — are merge result op orders identical?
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

DIR = "/Game/_BPMerge/_t26struct"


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


def _make_complex(bp):
    """Complex BP mixing variables + nodes + connect."""
    S.add_variable_typed(bp, unreal.Name("V1"), "int", "", "1")
    S.add_variable_typed(bp, unreal.Name("V2"), "float", "", "2.5")
    BPL.compile_blueprint(bp)
    n1 = S.add_node_branch(bp, "EventGraph", 100, 100)
    n2 = S.add_node_call_function(
        bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
        unreal.Name("PrintString"), 200, 200
    )
    S.add_node_variable_get(bp, "EventGraph", unreal.Name("V1"), 300, 300)
    S.connect_pins(bp, "EventGraph", n1, unreal.Name("then"),
                   n2, unreal.Name("execute"))
    BPL.compile_blueprint(bp)


def case_A_extract_determinism():
    """Extract same BP twice → identical IR (deep equality)."""
    unreal.log("=== T26-A: IR extract determinism ===")
    bp, path = _new_bp("T26A_Single")
    _make_complex(bp)
    EAL.save_asset(path)

    ir1 = extract_ir(bp)
    ir2 = extract_ir(bp)

    j1 = json.dumps(ir1, sort_keys=True, ensure_ascii=False)
    j2 = json.dumps(ir2, sort_keys=True, ensure_ascii=False)
    if j1 != j2:
        # Report the difference
        unreal.log_error(f"[t26A] FAIL — IR not deterministic")
        # Locate it
        for k in ir1:
            if ir1[k] != ir2.get(k):
                unreal.log_error(f"  diff at top-level key: {k}")
        return False
    unreal.log(f"[t26A] PASS — IR deterministic (len={len(j1)} chars)")
    return True


def case_B_self_diff_empty():
    """diff(IR, IR) == []."""
    unreal.log("=== T26-B: diff(A, A) == [] ===")
    bp, _ = _new_bp("T26B_Self")
    _make_complex(bp)
    ir = extract_ir(bp)
    delta = diff_ir(ir, ir)
    if delta:
        unreal.log_error(f"[t26B] FAIL — diff(A,A) not empty: {len(delta)} ops")
        for p in delta[:3]:
            unreal.log_error(f"  {p}")
        return False
    unreal.log(f"[t26B] PASS — diff(A,A) == []")
    return True


def case_C_diff_antisymmetry():
    """Is the inverse of diff(A→B) semantically equal to diff(B→A)? — simple length check."""
    unreal.log("=== T26-C: diff anti-symmetry ===")
    bp_a, path_a = _new_bp("T26C_A")
    _make_complex(bp_a)
    EAL.save_asset(path_a)

    bp_b, path_b = _new_bp("T26C_B")
    # B = A + extra node
    _make_complex(bp_b)
    S.add_node_custom_event(bp_b, "EventGraph", unreal.Name("Extra"), 400, 400)
    BPL.compile_blueprint(bp_b)
    EAL.save_asset(path_b)

    ir_a = extract_ir(bp_a)
    ir_b = extract_ir(bp_b)

    forward = diff_ir(ir_a, ir_b)  # A → B: add_node Extra
    reverse = diff_ir(ir_b, ir_a)  # B → A: remove_node Extra

    f_ops = sorted(p["op"] for p in forward)
    r_ops = sorted(p["op"] for p in reverse)
    unreal.log(f"[t26C] forward ops: {f_ops}")
    unreal.log(f"[t26C] reverse ops: {r_ops}")

    # Sanity: if forward has add_*, reverse should have the same number of remove_* or set_default
    forward_adds = sum(1 for p in forward if p["op"] == "add_node")
    reverse_removes = sum(1 for p in reverse if p["op"] == "remove_node")
    if forward_adds != reverse_removes:
        unreal.log_error(f"[t26C] FAIL — forward add_node {forward_adds} != reverse remove_node {reverse_removes}")
        return False
    unreal.log(f"[t26C] PASS — anti-symmetry holds (add {forward_adds} ↔ remove {reverse_removes})")
    return True


def case_D_merge_commutativity():
    """Are conflicts/merged from merge(po, pt) and merge(pt, po) semantically equivalent?

    abort mode: conflict count must match. merged op kinds / counts must match.
    """
    unreal.log("=== T26-D: merge commutativity (policy=abort) ===")
    base_bp, _ = _new_bp("T26D_Base")
    ours_bp, _ = _new_bp("T26D_Ours")
    theirs_bp, _ = _new_bp("T26D_Theirs")

    # ours: add variable X
    S.add_variable_typed(ours_bp, unreal.Name("X"), "int", "", "0")
    BPL.compile_blueprint(ours_bp)
    # theirs: add variable Y
    S.add_variable_typed(theirs_bp, unreal.Name("Y"), "float", "", "0")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))

    # Forward: merge(po, pt)
    m_fwd, c_fwd = merge_patches(po, pt)
    # Reverse: merge(pt, po) — semantically swaps ours and theirs
    m_rev, c_rev = merge_patches(pt, po)

    if len(m_fwd) != len(m_rev):
        unreal.log_error(f"[t26D] FAIL — merged count differs: fwd={len(m_fwd)} rev={len(m_rev)}")
        return False
    if len(c_fwd) != len(c_rev):
        unreal.log_error(f"[t26D] FAIL — conflicts count differs: fwd={len(c_fwd)} rev={len(c_rev)}")
        return False

    # Compare op kinds as sets
    f_ops = sorted(p["op"] for p in m_fwd)
    r_ops = sorted(p["op"] for p in m_rev)
    if f_ops != r_ops:
        unreal.log_error(f"[t26D] FAIL — merged op set differs")
        unreal.log_error(f"  fwd: {f_ops}")
        unreal.log_error(f"  rev: {r_ops}")
        return False

    unreal.log(f"[t26D] PASS — commutative (merged={len(m_fwd)} conflicts={len(c_fwd)})")
    return True


def case_E_merge_sort_determinism():
    """Call merge_patches twice → same op order in result?"""
    unreal.log("=== T26-E: merge sort determinism ===")
    base_bp, _ = _new_bp("T26E_Base")
    ours_bp, _ = _new_bp("T26E_Ours")
    theirs_bp, _ = _new_bp("T26E_Theirs")

    # Mix various ops
    S.add_variable_typed(ours_bp, unreal.Name("V1"), "int", "", "1")
    BPL.compile_blueprint(ours_bp)
    S.add_node_branch(ours_bp, "EventGraph", 100, 100)
    BPL.compile_blueprint(ours_bp)
    S.add_function_graph(theirs_bp, unreal.Name("Foo"))
    BPL.compile_blueprint(theirs_bp)
    S.add_variable_typed(theirs_bp, unreal.Name("V2"), "float", "", "2")
    BPL.compile_blueprint(theirs_bp)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))

    m1, _ = merge_patches(po, pt)
    m2, _ = merge_patches(po, pt)

    seq1 = [p["op"] for p in m1]
    seq2 = [p["op"] for p in m2]
    if seq1 != seq2:
        unreal.log_error(f"[t26E] FAIL — merge sort determinism failed")
        unreal.log_error(f"  run1: {seq1}")
        unreal.log_error(f"  run2: {seq2}")
        return False
    unreal.log(f"[t26E] PASS — merge sort deterministic ({len(seq1)} ops)")
    return True


def main():
    _ensure_dir()
    t0 = time.time()
    rA = case_A_extract_determinism()
    rB = case_B_self_diff_empty()
    rC = case_C_diff_antisymmetry()
    rD = case_D_merge_commutativity()
    rE = case_E_merge_sort_determinism()
    total = rA and rB and rC and rD and rE
    unreal.log(f"=== T26 {'PASS' if total else 'FAIL'} (A={rA} B={rB} C={rC} D={rD} E={rE}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if total else 1)


main()
