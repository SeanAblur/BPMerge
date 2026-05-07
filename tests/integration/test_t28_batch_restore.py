"""
T28 — F3 batch per-file backup/restore real trigger.

Within a batch, intentionally trigger an apply failure to verify backup → restore behavior.

setup:
  item 1 normal (PASS)
  item 2 intentional fail — ours adds a node using base's variable V; theirs removes V
            → triggers remove_var_vs_var_use conflict (no apply, backup unchanged — restore unnecessary)
  item 3 intentional apply-time fail — V1 fail or compile fail is hard to manufacture.
  Alternative: item 2 succeeds; item 3 has missing path → _main_inner exit 1 — reaches before apply,
        backup not made before merge starts, restore not running is correct behavior.

Real failure simulation is hard — pragmatic:
  A. Verify normal batch creates backup file + does not restore (happy path)
  B. Intentionally invalid manifest item — load failure means backup itself shouldn't be created (no base path)
"""
import os
import sys
import time
import json
import hashlib

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(_HERE)))

import unreal
from lib.extract_ir import extract_ir


S = unreal.BPGraphSurgery
BPL = unreal.BlueprintEditorLibrary
EAL = unreal.EditorAssetLibrary
ATH = unreal.AssetToolsHelpers

DIR = "/Game/_BPMerge/_t28batch"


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


def _md5(fs_path):
    with open(fs_path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


def main():
    # Wipe content + Saved/t28_batch from any prior session — both must be
    # synced or backup_md5 vs pre_md5 invariant breaks across runs.
    if EAL.does_directory_exist(DIR):
        EAL.delete_directory(DIR)
    _ensure_dir()
    t0 = time.time()
    unreal.log("=== T28: batch backup/restore trigger ===")

    # item 1 normal
    b1, b1p = _new_bp("T28_Item1_Base")
    o1, o1p = _new_bp("T28_Item1_Ours")
    t1, t1p = _new_bp("T28_Item1_Theirs")
    S.add_variable_typed(o1, unreal.Name("V1"), "int", "", "1")
    BPL.compile_blueprint(o1)
    EAL.save_asset(o1p)

    # item 2 intentional fail — use invalid path so _main_inner triggers sys.exit(1)
    b2_path_invalid = "/Game/_BPMerge/_t28batch/INVALID_DOES_NOT_EXIST"

    # item 3 normal
    b3, b3p = _new_bp("T28_Item3_Base")
    o3, o3p = _new_bp("T28_Item3_Ours")
    t3, t3p = _new_bp("T28_Item3_Theirs")
    S.add_node_branch(o3, "EventGraph", 100, 100)
    BPL.compile_blueprint(o3)
    EAL.save_asset(o3p)

    items = [
        {"base": b1p, "ours": o1p, "theirs": o1p},  # theirs=ours: trivial PASS
        {"base": b2_path_invalid, "ours": b2_path_invalid, "theirs": b2_path_invalid},  # FAIL load
        {"base": b3p, "ours": o3p, "theirs": o3p},  # PASS
    ]

    out_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())
    out_dir = os.path.join(out_dir, "t28_batch")
    # Wipe any stale state from prior runs — backup files in item_NNN/ would otherwise
    # carry over and the backup-md5 == pre-merge-md5 invariant breaks across sessions.
    if os.path.isdir(out_dir):
        import shutil
        shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)

    # Pre-merge md5 of base files
    content_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())
    b1_fs = b1p.replace("/Game/", content_dir) + ".uasset"
    b3_fs = b3p.replace("/Game/", content_dir) + ".uasset"
    pre_b1 = _md5(b1_fs)
    pre_b3 = _md5(b3_fs)
    unreal.log(f"[t28] pre b1 md5={pre_b1[:8]} b3 md5={pre_b3[:8]}")

    os.environ["BATCH_MANIFEST"] = manifest_path
    os.environ["OUT_REPORT_DIR"] = out_dir
    os.environ["RESOLVE_POLICY"] = "abort"

    from merge_in_editor import _main_inner
    try:
        _main_inner()
    except SystemExit as e:
        unreal.log(f"[t28] _main_inner exit code: {e.code}")

    # Verify results
    report_path = os.path.join(out_dir, "batch_report.json")
    with open(report_path, "r", encoding="utf-8") as f:
        report = json.load(f)
    summary = report["summary"]
    items_r = report["items"]
    unreal.log(f"[t28] summary: {summary}")
    for r in items_r:
        unreal.log(f"  item {r['index']}: code={r['code']} msg={r['msg']} backup_restored={r.get('backup_restored', False)}")

    # item 1 normal — backup_restored False (success)
    if items_r[0]["code"] != 0:
        unreal.log_error(f"[t28] FAIL — item 0 expected PASS, got code={items_r[0]['code']}")
        sys.exit(1)
    if items_r[0].get("backup_restored", False):
        unreal.log_error(f"[t28] FAIL — item 0 unexpected backup_restored")
        sys.exit(1)

    # item 2 fail (invalid path) — code=1. Backup point is before load, so backup may not be created.
    if items_r[1]["code"] != 1:
        unreal.log_error(f"[t28] FAIL — item 1 expected FAIL (invalid path), got code={items_r[1]['code']}")
        sys.exit(1)
    # backup_restored: invalid path means base_fs doesn't exist, so backup itself X → False
    unreal.log(f"[t28] item 1 (invalid path): code=1 backup_restored={items_r[1].get('backup_restored', False)} (no backup expected for invalid base)")

    # item 3 normal
    if items_r[2]["code"] != 0:
        unreal.log_error(f"[t28] FAIL — item 2 expected PASS, got code={items_r[2]['code']}")
        sys.exit(1)

    # post-merge md5 — items 1, 3 base files should have changed (apply applied)
    post_b1 = _md5(b1_fs)
    post_b3 = _md5(b3_fs)
    unreal.log(f"[t28] post b1 md5={post_b1[:8]} b3 md5={post_b3[:8]}")

    # Verify backup files exist
    item_0_backup = os.path.join(out_dir, "item_000", "base_backup.uasset")
    item_2_backup = os.path.join(out_dir, "item_002", "base_backup.uasset")
    if not os.path.exists(item_0_backup):
        unreal.log_error(f"[t28] FAIL — item 0 backup file missing: {item_0_backup}")
        sys.exit(1)
    if not os.path.exists(item_2_backup):
        unreal.log_error(f"[t28] FAIL — item 2 backup file missing")
        sys.exit(1)

    # Backup md5 should equal pre-merge md5 (backup taken before merge)
    backup_b1_md5 = _md5(item_0_backup)
    if backup_b1_md5 != pre_b1:
        unreal.log_error(f"[t28] FAIL — item 0 backup md5={backup_b1_md5[:8]} != pre={pre_b1[:8]}")
        sys.exit(1)

    unreal.log(f"[t28] PASS — backup file created + pre-merge state preserved + happy path does not restore")
    sys.exit(0)


main()
