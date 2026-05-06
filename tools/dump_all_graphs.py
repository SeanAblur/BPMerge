"""Save the DumpAllGraphsRich output as text. env: BP_PATH, OUT_TXT."""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import unreal


def main():
    bp_path = os.environ.get("BP_PATH")
    out_txt = os.environ.get("OUT_TXT")
    bp = unreal.EditorAssetLibrary.load_asset(bp_path)
    if not bp:
        unreal.log_error(f"load failed {bp_path}")
        return
    lines = list(unreal.BPGraphSurgery.dump_all_graphs_rich(bp))
    with open(out_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    unreal.log(f"[dump_all_graphs] wrote {len(lines)} lines to {out_txt}")
    # Count graph headers.
    headers = [L for L in lines if L.startswith("== graph[")]
    unreal.log(f"  graphs: {len(headers)}")
    for h in headers:
        unreal.log(f"  {h}")


main()
