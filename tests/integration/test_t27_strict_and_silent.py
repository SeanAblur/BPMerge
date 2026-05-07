"""
T27 — V3 strict mode triggers a hard fail on round-trip mismatch.

Note: previously also covered "regex silent ignore" for the line-based dump parsers
(`_parse_graphs` / `_parse_variables` / `_parse_widgets`). After the v0.1.0 JSON IR
migration those parsers no longer exist — `extract_ir` deserializes directly from
`DumpAllAsJson`, so silent-ignore semantics don't apply. Case B is removed.
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.verify import verify_roundtrip


def case_A_v3_mismatch_detected():
    """Manufacture a fake mismatch to check that verify_roundtrip returns issues."""
    unreal.log("=== T27-A: V3 mismatch detection ===")
    fake_patches = [{
        "op": "add_node", "graph": "EventGraph", "id": "K2Node_Fake_0",
        "class": "K2Node_FakeClass", "pos": [0, 0], "meta": {},
    }]
    ir_base = {"version": 4, "graphs": {"EventGraph": {"kind": "ubergraph", "nodes": {}, "links": []}},
               "variables": {}, "widgets": {}}
    ir_result = ir_base  # Fake op not applied to result — diff is an empty list
    issues = verify_roundtrip(ir_base, ir_result, fake_patches)
    unreal.log(f"[t27A] verify_roundtrip issues: {len(issues)}")
    for s in issues[:3]:
        unreal.log(f"  {s}")
    if not issues:
        unreal.log_error(f"[t27A] FAIL — mismatch but issues empty")
        return False
    if not any("only in applied" in s for s in issues):
        unreal.log_error(f"[t27A] FAIL — 'only in applied' message missing")
        return False
    unreal.log(f"[t27A] PASS — V3 mismatch detected accurately (multiplicity preserved)")
    return True


def main():
    t0 = time.time()
    rA = case_A_v3_mismatch_detected()
    unreal.log(f"=== T27 {'PASS' if rA else 'FAIL'} (A={rA}, {time.time()-t0:.1f}s) ===")
    sys.exit(0 if rA else 1)


main()
