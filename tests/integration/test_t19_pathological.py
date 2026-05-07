"""
T19 — Pathological default values.

One step deeper than T8's stress:
  - 1KB+ plain string (large)
  - nested struct-like text 5 levels deep
  - base64-like (long alphanumeric + +/=)
  - emoji + RTL + surrogate-like (multibyte unicode)
  - all escape characters at once (\\ \" \n + quotes + arrows)
  - SQL injection lookalike (input intentionally trying to break things on both sides)

Verifies cpp `DumpEscape` + JSON IR round-trip stability for unusual default strings.
(Originally guarded the regex-based line dump parser; the JSON migration kept the test
because cpp must still escape correctly inside JSON-encoded string values.)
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

DIR = "/Game/_BPMerge/_t19path"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


PATHO = [
    ("large_1kb", "x" * 1024),
    ("nested_struct", "(a=(b=(c=(d=(e=(f=1, g=2), h=3), i=4), j=5), k=6), l=7)"),
    ("base64_like", "SGVsbG8gV29ybGQ=" * 30),
    ("emoji_rtl", "🎮 BP merge اختبار العربية 한글 emoji" + "🚀" * 10),
    ("all_escapes", 'mix \\ and " and \\n then -> arrow "more" \\\\'),
    ("sql_inject", "'; DROP TABLE patches; -- and \"; rm -rf /\"; '"),
    ("very_deep_brackets", "[" * 50 + "deep" + "]" * 50),
    ("nul_chars_safe", "tab\there and \\r and \\n combo"),  # tab + literal escapes
    ("longstring_with_arrows", "step1 -> step2 -> step3 -> " * 20),
]


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T19: pathological defaults ===")

    path = f"{DIR}/T19_BP"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.BlueprintFactory()
    factory.set_editor_property("parent_class", unreal.Actor)
    bp = ATH.get_asset_tools().create_asset("T19_BP", DIR, unreal.Blueprint, factory)

    expected = {}
    for name, val in PATHO:
        nid = S.add_node_call_function(
            bp, "EventGraph", "/Script/Engine.KismetSystemLibrary",
            unreal.Name("PrintString"), 0, 0
        )
        ok = S.set_pin_default(bp, "EventGraph", nid, unreal.Name("InString"), val)
        unreal.log(f"[t19] {name}: set_pin_default -> {ok} ({len(val)} chars)")
        expected[nid] = (name, val)
    BPL.compile_blueprint(bp)
    EAL.save_asset(path)

    ir = extract_ir(bp)
    nodes = ir["graphs"]["EventGraph"]["nodes"]

    fail = 0
    for nid, (name, val) in expected.items():
        node = nodes.get(nid)
        if not node:
            unreal.log_error(f"[t19] {name}: node {nid} missing - regex broken")
            fail += 1
            continue
        in_pin = node.get("pins", {}).get("InString")
        if not in_pin:
            unreal.log_error(f"[t19] {name}: InString pin missing")
            fail += 1
            continue
        actual = in_pin.get("default", "")
        if actual != val:
            unreal.log_error(f"[t19] {name}: default mismatch")
            unreal.log_error(f"  exp len={len(val)} starts={val[:40]!r}")
            unreal.log_error(f"  got len={len(actual)} starts={actual[:40]!r}")
            fail += 1
        else:
            unreal.log(f"[t19]   {name}: round-trip OK ({len(val)} chars)")

    if fail:
        unreal.log_error(f"[t19] FAIL - {fail}/{len(expected)} mismatch")
        sys.exit(1)
    unreal.log(f"[t19] PASS - {len(expected)} pathological cases all preserved ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
