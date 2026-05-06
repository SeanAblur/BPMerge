"""
Single-commandlet pipeline: load base/ours/theirs assets in one editor boot →
extract IR → diff/merge → apply.

Environment variables:
  BASE_PATH        — UE asset path (e.g. /Game/_BPMerge/_swap_a/X)
  OURS_PATH        — same
  THEIRS_PATH      — same
  RESOLVE_POLICY   — "abort" (default) | "ours" | "theirs"
  OUT_REPORT_DIR   — directory for conflicts.md / merged.json

Exit codes:
  0 = success (apply + save done; result is stored back into the BASE_PATH asset)
  1 = generic error
  2 = conflicts — apply skipped, conflicts.md written
"""
import os
import sys
import time
import json

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import unreal
from lib.extract_ir import extract_ir, ir_to_json
from lib.diff_ir import diff_ir, patches_to_json
from lib.merge3 import merge_patches
from lib.apply_patches import apply_patches
from lib.verify import (verify_uniqueness, verify_dependencies, verify_patches_reflected,
                        verify_roundtrip, verify_reload)
from lib.html_diff import render_diff
from lib.auto_arrange import arrange_overlaps


def _write_failure_marker(out_dir, reason):
    """Write merge_failed.marker so the host script can detect failure even when UE
    -unattended swallows the embedded Python's non-zero exit code."""
    try:
        with open(os.path.join(out_dir, "merge_failed.marker"), "w", encoding="utf-8") as mf:
            mf.write(f"{reason}\n")
    except OSError:
        pass


def _verify_fail_hard(out_dir, gate_name, marker_tag, issues, head=10):
    """Common output path for hard-fail verify gates: log first N issues + write marker + sys.exit(1)."""
    unreal.log_error(f"[verify] {gate_name} FAILED ({len(issues)} issues):")
    for issue in issues[:head]:
        unreal.log_error(f"[verify]   {issue}")
    if len(issues) > head:
        unreal.log_error(f"[verify]   ... +{len(issues) - head} more")
    _write_failure_marker(out_dir, f"verify_{marker_tag}_failed: {len(issues)} issues")
    sys.exit(1)


def _verify_warn_open(gate_name, issues, head=None):
    """Common output path for fail-open verify gates: log issues as warnings, no exit."""
    n = len(issues) if head is None else min(head, len(issues))
    for issue in issues[:n]:
        unreal.log_warning(f"[verify] {gate_name}: {issue}")


def _write_conflicts_report(conflicts, out_dir, po, pt):
    """Human-readable markdown + machine-readable JSON."""
    lines = ["# Merge Conflicts\n"]
    lines.append(f"- ours patches: {len(po)}, theirs patches: {len(pt)}, conflicts: {len(conflicts)}\n")
    for i, c in enumerate(conflicts, 1):
        lines.append(f"## {i}. {c['reason']}")
        if "key" in c:
            lines.append(f"- **key**: `{c['key']}`")
        lines.append(f"- **ours**: `{json.dumps(c.get('ours'), ensure_ascii=False)}`")
        lines.append(f"- **theirs**: `{json.dumps(c.get('theirs'), ensure_ascii=False)}`\n")
    lines.append("---\n## Resolution options\n")
    lines.append("- `--resolve=ours`: take ours for all conflicts")
    lines.append("- `--resolve=theirs`: take theirs for all conflicts")
    lines.append("- (or edit `conflicts.json` and pass `--resolve-file`)\n")
    with open(os.path.join(out_dir, "conflicts.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(os.path.join(out_dir, "conflicts.json"), "w", encoding="utf-8") as f:
        json.dump(conflicts, f, indent=2, sort_keys=True, ensure_ascii=False)


def _resolve_with_policy(merged, conflicts, policy):
    """Auto-resolve conflicts according to policy → final patches.
    Returns (final_patches, remaining_conflicts).
    On `abort`, returns (None, conflicts).
    """
    if not conflicts:
        return merged, []
    if policy == "abort":
        return None, conflicts
    extra = []
    for c in conflicts:
        side = "ours" if policy == "ours" else "theirs"
        side_patch = c.get(side)
        if isinstance(side_patch, dict) and "op" in side_patch:
            extra.append(side_patch)
        else:
            unreal.log_warning(f"[merge] cannot auto-resolve conflict (no patch in {side}): {c}")
    # Re-sort: extras must interleave with merged in apply order, not append at the end.
    # An extra `set_pos` must come after its `add_node`; an extra `connect` after both endpoints.
    from lib.merge3 import sort_patches
    return sort_patches(merged + extra), []


def _run_batch(manifest_path, out_dir):
    """Batch mode — process each item in the manifest as a single-file merge.

    For each item, override the BASE_PATH/OURS_PATH/THEIRS_PATH/RESOLVE_POLICY/OUT_REPORT_DIR
    env vars and re-run the single-file body (try/except SystemExit), accumulating exit codes.

    Limitation (Phase A): no per-file backup/rollback. If apply fails partway, that file
    is left in a partial state. The caller (bp_merge.py) must protect via external backup.
    Phase B will add in-process backup.
    """
    with open(manifest_path, "r", encoding="utf-8") as f:
        items = json.load(f)
    if not isinstance(items, list):
        unreal.log_error(f"[batch] manifest must be JSON list, got {type(items).__name__}")
        sys.exit(1)

    all_or_nothing = os.environ.get("BATCH_ALL_OR_NOTHING") == "1"
    base_policy = os.environ.get("RESOLVE_POLICY", "abort")
    base_dry_run = os.environ.get("DRY_RUN") == "1"

    results = []
    n_pass = 0
    n_fail = 0
    n_conflict = 0
    t_batch = time.time()

    import shutil
    content_dir = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())

    def _ue_path_to_fs(p):
        return p.replace("/Game/", content_dir) + ".uasset"

    for i, item in enumerate(items):
        unreal.log(f"[batch] === item {i+1}/{len(items)}: {item.get('base', '?')} ===")
        os.environ["BASE_PATH"] = item["base"]
        os.environ["OURS_PATH"] = item["ours"]
        os.environ["THEIRS_PATH"] = item["theirs"]
        os.environ["RESOLVE_POLICY"] = item.get("policy", base_policy)
        item_out = os.path.join(out_dir, f"item_{i:03d}")
        os.makedirs(item_out, exist_ok=True)
        os.environ["OUT_REPORT_DIR"] = item_out
        if base_dry_run:
            os.environ["DRY_RUN"] = "1"
        os.environ.pop("BATCH_MANIFEST", None)

        # F3: per-file backup — copy the base .uasset binary to a temporary path.
        base_fs = _ue_path_to_fs(item["base"])
        backup_fs = os.path.join(item_out, "base_backup.uasset")
        backup_ok = False
        if not base_dry_run and os.path.exists(base_fs):
            try:
                shutil.copyfile(base_fs, backup_fs)
                backup_ok = True
            except OSError as e:
                unreal.log_warning(f"[batch] item {i+1}: backup failed ({e!r}), proceeding without rollback")

        item_t = time.time()
        try:
            _main_inner()
            code = 0
            msg = "PASS"
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            msg = {0: "PASS", 2: "CONFLICT"}.get(code, "FAIL")
        except Exception as e:
            code = 1
            msg = f"EXCEPTION: {e!r}"

        os.environ["BATCH_MANIFEST"] = manifest_path

        # F3: on FAIL only (CONFLICT skipped apply, no backup needed) — restore the binary.
        backup_restored = False
        if backup_ok and code == 1 and not base_dry_run:
            try:
                shutil.copyfile(backup_fs, base_fs)
                # Refresh AssetRegistry — re-call load_asset.
                ar = unreal.AssetRegistryHelpers.get_asset_registry()
                ar.scan_files_synchronous([base_fs])
                bp = unreal.EditorAssetLibrary.load_asset(item["base"])
                if bp:
                    backup_restored = True
                    unreal.log(f"[batch] item {i+1}: binary restored from backup")
                else:
                    unreal.log_warning(f"[batch] item {i+1}: binary restored but reload failed — manual recovery required")
            except OSError as e:
                unreal.log_error(f"[batch] item {i+1}: restore failed ({e!r}) — base may be in partial state")

        elapsed = time.time() - item_t
        results.append({
            "index": i,
            "item": item,
            "code": code,
            "msg": msg,
            "elapsed_s": round(elapsed, 2),
            "out_dir": item_out,
            "backup_restored": backup_restored,
        })
        if code == 0:
            n_pass += 1
        elif code == 2:
            n_conflict += 1
        else:
            n_fail += 1
        unreal.log(f"[batch] item {i+1}: {msg} ({elapsed:.1f}s)")

        if all_or_nothing and code != 0:
            unreal.log_error(f"[batch] all-or-nothing: aborting after item {i+1}")
            break

    # Write the result manifest.
    report_path = os.path.join(out_dir, "batch_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump({
            "items": results,
            "summary": {
                "total": len(items),
                "processed": len(results),
                "pass": n_pass,
                "fail": n_fail,
                "conflict": n_conflict,
                "elapsed_s": round(time.time() - t_batch, 2),
            },
        }, f, indent=2, ensure_ascii=False)

    unreal.log(f"[batch] DONE — pass={n_pass} fail={n_fail} conflict={n_conflict} "
               f"({time.time() - t_batch:.1f}s) — report: {report_path}")
    sys.exit(0 if (n_fail == 0 and n_conflict == 0) else 1)


def _main_inner():
    """Batch (BATCH_MANIFEST) or single-file merge.

    Batch mode: when env var BATCH_MANIFEST=<path> is set, load the JSON file and run the
    single-file merge for each item: {base, ours, theirs, [policy]}. Per-item results are
    accumulated in `<out_dir>/batch_report.json`. Continue-on-error by default — even if
    one item fails, the next is attempted. exit 0 if all PASS, exit 1 if any failed.
    """
    batch_manifest = os.environ.get("BATCH_MANIFEST")
    out_dir = os.environ.get("OUT_REPORT_DIR", _HERE)
    os.makedirs(out_dir, exist_ok=True)

    if batch_manifest:
        return _run_batch(batch_manifest, out_dir)

    base_path = os.environ.get("BASE_PATH")
    ours_path = os.environ.get("OURS_PATH")
    theirs_path = os.environ.get("THEIRS_PATH")
    policy = os.environ.get("RESOLVE_POLICY", "abort")
    dry_run = os.environ.get("DRY_RUN") == "1"

    if not all([base_path, ours_path, theirs_path]):
        unreal.log_error("[merge] missing env vars (BASE_PATH/OURS_PATH/THEIRS_PATH)")
        sys.exit(1)

    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()

    # Force AssetRegistry to scan the swap directories. Without this, .uasset files
    # newly copied into swap dirs since the editor booted are invisible to load_asset
    # (cold-start case: the directory was empty or didn't exist when UE indexed it).
    try:
        ar = unreal.AssetRegistryHelpers.get_asset_registry()
        swap_dirs = sorted({
            "/" + "/".join(p.lstrip("/").split("/")[:-1])
            for p in (base_path, ours_path, theirs_path)
        })
        ar.scan_paths_synchronous(swap_dirs, force_rescan=True)
    except Exception as e:
        unreal.log_warning(f"[merge] AssetRegistry rescan failed (non-fatal): {e!r}")

    irs = {}
    for label, path in [("base", base_path), ("ours", ours_path), ("theirs", theirs_path)]:
        bp = unreal.EditorAssetLibrary.load_asset(path)
        if not bp:
            unreal.log_error(f"[merge] load failed: {label} = {path}")
            # Write a marker file so the host script can detect failure even when UE's
            # -unattended mode swallows the non-zero exit code.
            try:
                with open(os.path.join(out_dir, "merge_failed.marker"), "w", encoding="utf-8") as mf:
                    mf.write(f"load_failed: {label} = {path}\n")
            except OSError:
                pass
            sys.exit(1)
        irs[label] = extract_ir(bp)
    t_extract = time.time() - t0
    unreal.log(f"[merge] extracted 3 IRs in {t_extract:.2f}s")

    po = diff_ir(irs["base"], irs["ours"])
    pt = diff_ir(irs["base"], irs["theirs"])
    merged, conflicts = merge_patches(po, pt)
    t_merge = time.time() - t0 - t_extract
    unreal.log(
        f"[merge] diff+merge in {t_merge:.2f}s — patches_o={len(po)} "
        f"patches_t={len(pt)} merged={len(merged)} conflicts={len(conflicts)}"
    )

    # Warn about IR-uncovered areas — ours/theirs IR differs from base but produced no
    # patches, suggesting a region the IR doesn't fully capture (e.g. a K2Node class outside
    # the supported set, or a UMG widget property the dump doesn't extract).
    if len(po) == 0 and irs["base"] != irs["ours"]:
        unreal.log_warning("[merge] WARNING: ours yielded 0 patches but IR != base. "
                           "Likely an unsupported area — see Limitations. "
                           "Merge will not include ours' changes.")
    if len(pt) == 0 and irs["base"] != irs["theirs"]:
        unreal.log_warning("[merge] WARNING: theirs yielded 0 patches but IR != base.")

    # Save merged.json + ir snapshots (verification artifacts).
    with open(os.path.join(out_dir, "merged.json"), "w", encoding="utf-8") as f:
        f.write(patches_to_json(merged))
    for label, ir in irs.items():
        with open(os.path.join(out_dir, f"ir_{label}.json"), "w", encoding="utf-8") as f:
            f.write(ir_to_json(ir))

    if conflicts and policy == "abort":
        _write_conflicts_report(conflicts, out_dir, po, pt)
        # Marker for the host script to detect — UE -unattended often masks sys.exit(2).
        try:
            with open(os.path.join(out_dir, "merge_conflicts.marker"), "w", encoding="utf-8") as mf:
                mf.write(f"conflicts: {len(conflicts)}\n")
        except OSError:
            pass
        unreal.log_error(f"[merge] {len(conflicts)} conflicts — aborted (policy=abort)")
        sys.exit(2)

    final_patches, remaining = _resolve_with_policy(merged, conflicts, policy)
    if final_patches is None:
        _write_conflicts_report(conflicts, out_dir, po, pt)
        try:
            with open(os.path.join(out_dir, "merge_conflicts.marker"), "w", encoding="utf-8") as mf:
                mf.write(f"conflicts: {len(conflicts)}\n")
        except OSError:
            pass
        unreal.log_error(f"[merge] {len(conflicts)} conflicts — aborted")
        sys.exit(2)

    # dry-run: skip apply / save / verify. Print summary + HTML diff.
    if dry_run:
        op_counts = {}
        for p in final_patches:
            op_counts[p["op"]] = op_counts.get(p["op"], 0) + 1
        unreal.log(f"[merge] DRY-RUN — would apply {len(final_patches)} patches:")
        for op, n in sorted(op_counts.items()):
            unreal.log(f"[merge]   {op}: {n}")
        if conflicts:
            unreal.log_warning(f"[merge] {len(conflicts)} conflicts auto-resolved by policy={policy}")
        try:
            html_path = render_diff(out_dir)
            unreal.log(f"[merge] DRY-RUN diff: {html_path}")
        except Exception as e:
            unreal.log_warning(f"[merge] HTML diff render failed: {e!r}")
        unreal.log(f"[merge] DRY-RUN done — total {time.time() - t0:.2f}s")
        sys.exit(0)

    # Apply on the base asset (the result is saved back into the BASE_PATH asset).
    base_bp = unreal.EditorAssetLibrary.load_asset(base_path)
    try:
        id_map = apply_patches(base_bp, final_patches)
    except Exception as e:
        unreal.log_error(f"[merge] apply failed: {e}")
        try:
            with open(os.path.join(out_dir, "merge_failed.marker"), "w", encoding="utf-8") as mf:
                mf.write(f"apply_failed: {e!r}\n")
        except OSError:
            pass
        sys.exit(1)

    # auto-arrange: resolve overlaps for nodes sharing (graph, x, y). Opt-out via NO_AUTO_ARRANGE=1.
    # Pass id_map → only newly added nodes get shifted; base positions are preserved.
    if os.environ.get("NO_AUTO_ARRANGE") != "1":
        try:
            shifts = arrange_overlaps(base_bp, id_map=id_map)
            if shifts:
                unreal.log(f"[merge] auto-arrange: shifted {len(shifts)} overlapping nodes")
        except Exception as e:
            unreal.log_warning(f"[merge] auto-arrange failed (non-fatal): {e!r}")

    unreal.BlueprintEditorLibrary.compile_blueprint(base_bp)
    saved = unreal.EditorAssetLibrary.save_asset(base_path)
    t_apply = time.time() - t0 - t_extract - t_merge
    unreal.log(f"[merge] apply+save (save_asset returned {saved}) in {t_apply:.2f}s")
    if not saved:
        unreal.log_error(f"[merge] save_asset FAILED for {base_path}")
        _write_failure_marker(out_dir, f"save_failed: {base_path}")
        sys.exit(1)

    # Verify steps (all deterministic — trustworthy without human review).
    result_ir = extract_ir(base_bp)

    # V1 + V4: every patch op must be reflected 1:1 in the result IR.
    patch_issues = verify_patches_reflected(result_ir, final_patches, id_map)
    if patch_issues:
        _verify_fail_hard(out_dir, "V1+V4 patches reflected", "v1v4", patch_issues)
    unreal.log(f"[verify] V1+V4 patches reflected OK ({len(final_patches)}/{len(final_patches)})")

    # V3: round-trip semantic equivalence — diff(base, result_ir) must match applied.
    # Default: fail-open (avoids false positives from UE normalize, etc.). With V3_STRICT=1, hard fail.
    rt_issues = verify_roundtrip(irs["base"], result_ir, final_patches)
    if rt_issues:
        if os.environ.get("V3_STRICT") == "1":
            _verify_fail_hard(out_dir, "V3 roundtrip (V3_STRICT=1)", "v3_strict", rt_issues, head=6)
        _verify_warn_open("V3 roundtrip", rt_issues, head=6)
        unreal.log_warning(f"[verify] V3 fail-open — pass V3_STRICT=1 to hard-fail")
    else:
        unreal.log("[verify] V3 roundtrip OK (applied == diff(base, result))")

    # V2: compile status hard check (returns a string, not an issue list — bespoke handling).
    compile_status = unreal.BPGraphSurgery.get_blueprint_compile_status(base_bp)
    if compile_status == "Error":
        unreal.log_error(f"[verify] V2 compile FAILED: BP status = Error")
        _write_failure_marker(out_dir, "verify_v2_compile_error")
        sys.exit(1)
    if compile_status == "UpToDateWithWarnings":
        unreal.log_warning(f"[verify] V2 compile: UpToDateWithWarnings (review warnings before submit)")
    elif compile_status == "UpToDate":
        unreal.log(f"[verify] V2 compile OK (UpToDate)")
    else:
        # Dirty / Unknown / BeingCreated — possible abnormal exit.
        unreal.log_warning(f"[verify] V2 compile: {compile_status} (unexpected — may indicate partial state)")

    # GUID/name uniqueness — hard-fail.
    uniq_issues = verify_uniqueness(base_bp)
    if uniq_issues:
        _verify_fail_hard(out_dir, "uniqueness", "uniqueness", uniq_issues)
    unreal.log("[verify] uniqueness OK (graphs/nodes/variables all unique)")

    # AssetRegistry dependency check — fail-open warning.
    dep_issues = verify_dependencies(base_bp)
    if dep_issues:
        _verify_warn_open("dependency", dep_issues)
    else:
        unreal.log("[verify] dependencies OK (all external refs exist)")

    # V6: reload sanity — verify the .uasset on disk is not a corrupted save.
    reload_issues = verify_reload(base_path)
    if reload_issues:
        _verify_fail_hard(out_dir, "V6 reload", "v6_reload", reload_issues)
    unreal.log("[verify] V6 reload OK (.uasset readable after save)")

    # Save result IR — html_diff adds a result column when present.
    try:
        with open(os.path.join(out_dir, "ir_result.json"), "w", encoding="utf-8") as f:
            f.write(ir_to_json(result_ir))
    except Exception as e:
        unreal.log_warning(f"[merge] ir_result.json save failed: {e!r}")

    try:
        html_path = render_diff(out_dir)
        unreal.log(f"[merge] diff: {html_path}")
    except Exception as e:
        unreal.log_warning(f"[merge] HTML diff render failed: {e!r}")

    unreal.log(f"[merge] DONE — total {time.time() - t0:.2f}s, {len(final_patches)} patches applied")
    sys.exit(0)


def main():
    try:
        _main_inner()
    except SystemExit:
        raise
    except Exception as e:
        import traceback
        unreal.log_error(f"[merge] EXCEPTION: {e!r}")
        for line in traceback.format_exc().splitlines():
            unreal.log_error(f"[merge]   {line}")
        sys.exit(1)


# Guard: prevent automatic execution when imported (e.g. by tests).
# UE -ExecutePythonScript invokes us with __name__ == "__main__".
if __name__ == "__main__":
    main()
