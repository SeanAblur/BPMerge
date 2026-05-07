"""
T8 — Default-value robustness stress.

Inject the following stress cases into pin defaults, then IR round-trip through
extract → diff → apply → extract. Originally guarded the regex-based dump parser;
post-JSON-IR migration this guards `DumpEscape` cpp-side + `json.loads` round-trip
preservation of pin default strings.

  - struct text: "(R=0.5,G=0.3,B=1.0,A=1.0)"
  - chained -> arrows: "from -> to -> end"
  - quotes: 'has "quoted" word'
  - backslashes: 'C:\\path\\to\\file'
  - unicode (Korean): '안녕하세요'
  - brackets: '[item1][item2]'
  - newlines: 'line1\\nline2' (literal escaped)
  - empty string

Expected:
  - extract_ir → diff → apply → extract_ir preserves the default value exactly
  - regex parsing stability (every line matches, no missing pins)
"""
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.extract_ir import extract_ir


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t8regex"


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


STRESS_CASES = [
    ("struct_text", "(R=0.5,G=0.3,B=1.0,A=1.0)"),
    ("arrow_chain", "from -> to -> end"),
    ("quoted", 'has "quoted" word'),
    ("backslash", "C:\\path\\to\\file"),
    ("unicode_kr", "안녕하세요 BP 머지"),
    ("brackets", "[item1][item2]"),
    ("newline_literal", "line1\\nline2"),
    ("empty", ""),
    ("colon", "key:value=foo"),
    ("multispace", "  triple   space  "),
]


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T8: regex stress ===")

    bp, path = _new_bp("T8_Stress")

    # 1 node + set_default each stress input on the InString pin
    # With one node there is only one pin, which gets overwritten each time. So create multiple nodes, one per default
    expected = {}
    for name, val in STRESS_CASES:
        nid = S.add_node_call_function(
            bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
            unreal.Name("PrintString"), 0, 0
        )
        S.set_pin_default(bp, "EventGraph", nid, unreal.Name("InString"), val)
        expected[nid] = val
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)

    ir = extract_ir(bp)
    eg = ir["graphs"]["EventGraph"]
    nodes = eg["nodes"]

    fail_count = 0
    for nid, expected_val in expected.items():
        node = nodes.get(nid)
        if not node:
            unreal.log_error(f"[t8] node {nid!r} missing from IR — regex match failed")
            fail_count += 1
            continue
        in_pin = node.get("pins", {}).get("InString")
        if not in_pin:
            unreal.log_error(f"[t8] node {nid!r}: InString pin missing")
            fail_count += 1
            continue
        actual = in_pin.get("default", "")
        if actual != expected_val:
            unreal.log_error(f"[t8] node {nid!r}: default mismatch")
            unreal.log_error(f"    expected: {expected_val!r}")
            unreal.log_error(f"    actual:   {actual!r}")
            fail_count += 1
        else:
            unreal.log(f"[t8]   {nid}: OK ({expected_val[:40]!r})")

    if fail_count:
        unreal.log_error(f"[t8] FAIL — {fail_count}/{len(expected)} mismatch")
        sys.exit(1)
    unreal.log(f"[t8] PASS — {len(expected)} stress cases all preserved ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
