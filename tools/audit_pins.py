"""Dump PinAudit for a single BP — diagnostic for IR coverage gaps. env: BP_PATH, OUT_TXT."""
import os, sys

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
    lines = list(unreal.BPGraphSurgery.dump_pin_audit(bp))
    with open(out_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    unreal.log(f"[audit] {len(lines)} lines -> {out_txt}")


main()
