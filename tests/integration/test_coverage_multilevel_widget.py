"""
Coverage gap — multi-level widget tree merge.

base: RootVB (root) > InnerVB (child) — 2 levels.
ours: add TB1 inside InnerVB (3rd level).
theirs: add TB2 inside RootVB (sibling of InnerVB, 2nd level).

Expected:
  - Both sides add to different parents → no conflict.
  - After merge: RootVB children = {InnerVB, TB2}, InnerVB children = {TB1}.
  - parent info preserved exactly.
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


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers
WTL = unreal.WidgetTreeBuilderLibrary

DIR = "/Game/_BPMerge/_covmlw"


def _ensure_dir():
    if not EAL.does_directory_exist(DIR):
        EAL.make_directory(DIR)


def _new_wbp(name):
    """Two-level tree: RootVB > InnerVB."""
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        EAL.delete_asset(path)
    factory = unreal.WidgetBlueprintFactory()
    try:
        factory.set_editor_property("parent_class", unreal.UserWidget)
    except Exception:
        pass
    wbp = ATH.get_asset_tools().create_asset(name, DIR, unreal.WidgetBlueprint, factory)
    if not wbp:
        return None, path
    root_vb = WTL.construct_widget_in_tree(wbp, unreal.VerticalBox, unreal.Name("RootVB"))
    WTL.set_widget_tree_root(wbp, root_vb)
    # Add InnerVB as a child of RootVB (using cpp add_widget primitive)
    S.add_widget(wbp, unreal.Name("InnerVB"), "/Script/UMG.VerticalBox", unreal.Name("RootVB"))
    BPL.compile_blueprint(wbp)
    EAL.save_asset(path)
    return wbp, path


def main():
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== Coverage: multi-level widget tree ===")

    base_bp, base_path = _new_wbp("MLW_Base")
    ours_bp, ours_path = _new_wbp("MLW_Ours")
    theirs_bp, theirs_path = _new_wbp("MLW_Theirs")
    if not all([base_bp, ours_bp, theirs_bp]):
        unreal.log_error("[mlw] FAIL — wbp creation")
        sys.exit(1)

    # ours: TB1 inside InnerVB
    S.add_widget(ours_bp, unreal.Name("TB1"), "/Script/UMG.TextBlock", unreal.Name("InnerVB"))
    BPL.compile_blueprint(ours_bp)
    EAL.save_asset(ours_path)

    # theirs: TB2 inside RootVB (next to InnerVB)
    S.add_widget(theirs_bp, unreal.Name("TB2"), "/Script/UMG.TextBlock", unreal.Name("RootVB"))
    BPL.compile_blueprint(theirs_bp)
    EAL.save_asset(theirs_path)

    ir_base = extract_ir(base_bp)
    po = diff_ir(ir_base, extract_ir(ours_bp))
    pt = diff_ir(ir_base, extract_ir(theirs_bp))
    unreal.log(f"[mlw] po={[(p['op'], p.get('name'), p.get('parent')) for p in po if 'widget' in p['op'] or p['op'] == 'add_widget']}")
    unreal.log(f"[mlw] pt={[(p['op'], p.get('name'), p.get('parent')) for p in pt if 'widget' in p['op'] or p['op'] == 'add_widget']}")

    merged, conflicts = merge_patches(po, pt)
    unreal.log(f"[mlw] merged={len(merged)} conflicts={len(conflicts)}")
    if conflicts:
        unreal.log_error(f"[mlw] FAIL — unexpected conflicts: {conflicts}")
        sys.exit(1)

    apply_patches(base_bp, merged)
    BPL.compile_blueprint(base_bp)
    EAL.save_asset(base_path)

    result = extract_ir(base_bp)
    widgets = result.get("widgets", {})
    unreal.log(f"[mlw] result widgets: {sorted(widgets.keys())}")

    # Verify: TB1's parent is InnerVB, TB2's parent is RootVB
    tb1 = widgets.get("TB1")
    tb2 = widgets.get("TB2")
    if not tb1:
        unreal.log_error(f"[mlw] FAIL — TB1 missing")
        sys.exit(1)
    if not tb2:
        unreal.log_error(f"[mlw] FAIL — TB2 missing")
        sys.exit(1)
    if tb1.get("parent") != "InnerVB":
        unreal.log_error(f"[mlw] FAIL — TB1.parent = {tb1.get('parent')!r}, expected 'InnerVB'")
        sys.exit(1)
    if tb2.get("parent") != "RootVB":
        unreal.log_error(f"[mlw] FAIL — TB2.parent = {tb2.get('parent')!r}, expected 'RootVB'")
        sys.exit(1)

    unreal.log(f"[mlw] PASS — TB1 under InnerVB, TB2 under RootVB ({time.time()-t0:.1f}s)")
    sys.exit(0)


main()
