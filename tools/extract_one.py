"""
Extract one BP's IR and save it as JSON. Commandlet environment only.

Environment variables:
  BP_PATH   — UE asset path (e.g. /Game/Path/MyBlueprint)
  OUT_JSON  — output path (Windows path)
"""
import os
import sys
import json

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)  # repo root (parent of tools/) — needed for `from lib.X import`
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import unreal
from lib.extract_ir import extract_ir, ir_to_json


def main():
    bp_path = os.environ.get("BP_PATH")
    out_json = os.environ.get("OUT_JSON")
    if not bp_path or not out_json:
        unreal.log_error(f"[extract_one] missing env: BP_PATH={bp_path!r} OUT_JSON={out_json!r}")
        return

    bp = unreal.EditorAssetLibrary.load_asset(bp_path)
    if not bp:
        unreal.log_error(f"[extract_one] failed to load {bp_path}")
        return

    ir = extract_ir(bp)
    with open(out_json, "w", encoding="utf-8") as f:
        f.write(ir_to_json(ir))

    graphs = ir.get("graphs", {})
    node_total = sum(len(g.get("nodes", {})) for g in graphs.values())
    unreal.log(f"[extract_one] OK — wrote IR for {bp_path} to {out_json}")
    unreal.log(
        f"[extract_one] graphs={len(graphs)} nodes={node_total} "
        f"variables={len(ir.get('variables', {}))} widgets={len(ir.get('widgets', {}))}"
    )


main()
