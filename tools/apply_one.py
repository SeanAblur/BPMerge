"""Apply a patches JSON file to a BP (compile + save). env: BP_PATH, PATCHES_JSON."""
import os
import sys
import json

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)  # repo root (parent of tools/) — needed for `from lib.X import`
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import unreal
from lib.apply_patches import apply_patches


def main():
    bp_path = os.environ.get("BP_PATH")
    patches_json = os.environ.get("PATCHES_JSON")
    if not bp_path or not patches_json:
        unreal.log_error(f"missing env: BP_PATH={bp_path!r} PATCHES_JSON={patches_json!r}")
        return

    bp = unreal.EditorAssetLibrary.load_asset(bp_path)
    if not bp:
        unreal.log_error(f"load failed {bp_path}")
        return

    with open(patches_json, encoding="utf-8") as f:
        patches = json.load(f)

    unreal.log(f"[apply_one] applying {len(patches)} patches to {bp_path}")
    id_map = apply_patches(bp, patches)
    unreal.log(f"[apply_one] id_map size={len(id_map)}")

    unreal.BlueprintEditorLibrary.compile_blueprint(bp)
    unreal.EditorAssetLibrary.save_asset(bp_path)
    unreal.log(f"[apply_one] saved {bp_path}")


main()
