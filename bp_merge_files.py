#!/usr/bin/env python3
"""
VCS-agnostic 3-way merge entry point for UE 5.2.1 Blueprints.

Takes three .uasset files (base / ours / theirs) and merges them via the in-editor
Python commandlet. No VCS knowledge — the caller extracts the files however they want
(p4 print, git show, hg cat, manual copy, ...).

Usage:
    python3 bp_merge_files.py --base base.uasset --ours ours.uasset --theirs theirs.uasset \
        --uproject /path/to/Your.uproject

By default the merged result overwrites --base. Pass --out to write elsewhere.

Environment variables (alternative to flags):
    UE_CMD           — UnrealEditor-Cmd.exe path
    UE_PROJECT       — .uproject path
    UE_CONTENT_DIR   — <project>/Content/ (auto-derived from UE_PROJECT if unset)

Exit codes:
  0 = success — merged file written
  1 = generic failure (commandlet failed, missing files, etc.)
  2 = conflicts — merge aborted, see _temp_merge/conflicts.md and conflicts.json
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

# Avoid UnicodeEncodeError on Windows console (cp949) when printing unicode (em-dash, etc).
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


# ---- defaults (override via env vars or CLI flags) ----
UE_CMD_DEFAULT = os.environ.get("UE_CMD") or r"C:\Program Files\Epic Games\UE_5.2.1\Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
UPROJECT_DEFAULT = os.environ.get("UE_PROJECT") or ""
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_DIR = os.path.join(TOOL_DIR, "_temp_merge")

# UE-side asset paths used by the commandlet. The filesystem-side swap dirs are
# derived from --uproject at runtime (not module-level) so that --uproject works.
SWAP_BASE_UE = "/Game/_BPMerge/_swap_a"
SWAP_OURS_UE = "/Game/_BPMerge/_swap_b"
SWAP_THEIRS_UE = "/Game/_BPMerge/_swap_c"


def safe_copy(src, dst):
    """Overwrite dst even if it is read-only or locked — guarantees dst is writable."""
    if os.path.exists(dst):
        try:
            os.chmod(dst, 0o666)
        except OSError:
            pass
        try:
            os.remove(dst)
        except OSError:
            pass
    shutil.copy(src, dst)
    try:
        os.chmod(dst, 0o666)
    except OSError:
        pass


def _resolve_content_dir(uproject_path):
    """Determine <project>/Content/ from UE_CONTENT_DIR env var or by deriving from --uproject."""
    explicit = os.environ.get("UE_CONTENT_DIR")
    if explicit:
        return explicit
    return os.path.join(os.path.dirname(uproject_path), "Content")


def _swap_dirs(content_dir):
    return (
        os.path.join(content_dir, "_BPMerge", "_swap_a"),
        os.path.join(content_dir, "_BPMerge", "_swap_b"),
        os.path.join(content_dir, "_BPMerge", "_swap_c"),
    )


def _cleanup_swap(swap_a, swap_b, swap_c):
    for d in (swap_a, swap_b, swap_c):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            path = os.path.join(d, f)
            try:
                os.chmod(path, 0o666)
            except OSError:
                pass
            try:
                os.remove(path)
            except OSError:
                pass


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--base", required=True, help="base .uasset file (common ancestor)")
    ap.add_argument("--ours", required=True, help="ours .uasset file")
    ap.add_argument("--theirs", required=True, help="theirs .uasset file")
    ap.add_argument("--out", default=None,
                    help="output .uasset path (default: overwrite --base)")
    ap.add_argument("--uproject", default=UPROJECT_DEFAULT,
                    help=".uproject path (or set UE_PROJECT env var)")
    ap.add_argument("--ue-cmd", default=UE_CMD_DEFAULT,
                    help="UnrealEditor-Cmd.exe path (or set UE_CMD env var)")
    ap.add_argument("--resolve", choices=["abort", "ours", "theirs"], default="abort",
                    help="conflict policy (default: abort)")
    ap.add_argument("--dry-run", action="store_true",
                    help="merge simulation only — no output file written")
    ap.add_argument("--strict-roundtrip", action="store_true",
                    help="hard-fail on V3 round-trip mismatch")
    ap.add_argument("--no-auto-arrange", action="store_true",
                    help="skip post-merge node overlap shifting")
    ap.add_argument("--keep-temp", action="store_true",
                    help="preserve _temp_merge / swap dir contents after merge")
    args = ap.parse_args()

    # Validate inputs.
    for label, path in [("base", args.base), ("ours", args.ours), ("theirs", args.theirs)]:
        if not os.path.exists(path):
            sys.stderr.write(f"[X] {label} file not found: {path}\n")
            sys.exit(1)
        if not path.endswith(".uasset"):
            sys.stderr.write(f"[!] warning: {label} does not end with .uasset: {path}\n")

    if not args.uproject:
        sys.stderr.write("[X] --uproject required (or set UE_PROJECT env var)\n")
        sys.exit(1)
    if not os.path.exists(args.uproject):
        sys.stderr.write(f"[X] uproject not found: {args.uproject}\n")
        sys.exit(1)
    if not os.path.exists(args.ue_cmd):
        sys.stderr.write(f"[X] UnrealEditor-Cmd not found: {args.ue_cmd}\n")
        sys.exit(1)

    content_dir = _resolve_content_dir(args.uproject)
    if not os.path.isdir(content_dir):
        sys.stderr.write(
            f"[X] Content directory not found: {content_dir}\n"
            f"    Set UE_CONTENT_DIR or check that --uproject points to a valid project.\n"
        )
        sys.exit(1)

    swap_a, swap_b, swap_c = _swap_dirs(content_dir)

    # All 3 files must share the same basename so the commandlet can resolve identical
    # UE asset paths (only the parent _swap_a/_swap_b/_swap_c dir differs). If they
    # differ, we rename to base's basename inside the swap dirs.
    base_name = os.path.basename(args.base)
    ours_name = os.path.basename(args.ours)
    theirs_name = os.path.basename(args.theirs)
    if not (base_name == ours_name == theirs_name):
        sys.stderr.write(
            f"[!] file basenames differ — base={base_name} ours={ours_name} theirs={theirs_name}\n"
            f"    All three will be copied into swap dirs as '{base_name}' (the asset name UE sees).\n"
        )
    asset_filename = base_name
    asset_name = (asset_filename[:-len(".uasset")]
                  if asset_filename.endswith(".uasset") else asset_filename)

    # Set up temp + swap dirs, clear leftovers.
    os.makedirs(TEMP_DIR, exist_ok=True)
    for d in (swap_a, swap_b, swap_c):
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            path = os.path.join(d, f)
            try:
                os.chmod(path, 0o666)
            except OSError:
                pass
            try:
                os.remove(path)
            except OSError as e:
                sys.stderr.write(f"warning: cannot clear {path}: {e}\n")

    # Copy inputs into the swap dirs under the unified filename.
    safe_copy(args.base, os.path.join(swap_a, asset_filename))
    safe_copy(args.ours, os.path.join(swap_b, asset_filename))
    safe_copy(args.theirs, os.path.join(swap_c, asset_filename))

    print(f"[bp_merge_files] base   <- {args.base}")
    print(f"[bp_merge_files] ours   <- {args.ours}")
    print(f"[bp_merge_files] theirs <- {args.theirs}")
    print(f"[bp_merge_files] swap dirs under {os.path.join(content_dir, '_BPMerge')}")

    # Run the in-editor merge commandlet.
    env = os.environ.copy()
    env["MSYS_NO_PATHCONV"] = "1"
    env["BASE_PATH"] = f"{SWAP_BASE_UE}/{asset_name}"
    env["OURS_PATH"] = f"{SWAP_OURS_UE}/{asset_name}"
    env["THEIRS_PATH"] = f"{SWAP_THEIRS_UE}/{asset_name}"
    env["RESOLVE_POLICY"] = args.resolve
    env["OUT_REPORT_DIR"] = TEMP_DIR
    if args.dry_run:
        env["DRY_RUN"] = "1"
    if args.no_auto_arrange:
        env["NO_AUTO_ARRANGE"] = "1"
    if args.strict_roundtrip:
        env["V3_STRICT"] = "1"

    cmd = [
        args.ue_cmd, args.uproject,
        "-ExecutePythonScript=" + os.path.join(TOOL_DIR, "merge_in_editor.py"),
        "-nopause", "-nosplash", "-unattended",
        "-stdout", "-FullStdOutLogOutput",
    ]
    log_path = os.path.join(TEMP_DIR, "bp_merge.log")
    # Markers the commandlet writes on failure (UE -unattended swallows sys.exit codes).
    failure_marker = os.path.join(TEMP_DIR, "merge_failed.marker")
    conflict_marker = os.path.join(TEMP_DIR, "merge_conflicts.marker")
    for m in (failure_marker, conflict_marker):
        if os.path.exists(m):
            os.remove(m)
    print(f"[bp_merge_files] running UE pipeline...")
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        ret = subprocess.run(cmd, env=env, stdout=logf, stderr=subprocess.STDOUT).returncode
    print(f"[bp_merge_files] pipeline exit={ret} ({time.time() - t0:.1f}s)")
    # Marker check: commandlet outcome takes precedence when UE masks the exit code.
    if ret == 0 and os.path.exists(conflict_marker):
        with open(conflict_marker, "r", encoding="utf-8") as mf:
            sys.stderr.write(f"[X] commandlet reported CONFLICTS (exit code masked by -unattended): "
                             f"{mf.read().strip()}\n")
        ret = 2
    elif ret == 0 and os.path.exists(failure_marker):
        with open(failure_marker, "r", encoding="utf-8") as mf:
            sys.stderr.write(f"[X] commandlet reported failure (exit code masked by -unattended): "
                             f"{mf.read().strip()}\n")
        ret = 1

    # Pretty-print merge/verify lines from the log.
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[merge]" in line or "[verify]" in line:
                    msg = line.split("LogPython: ", 1)[-1].rstrip()
                    print(f"      {msg}")

    if ret == 2:
        report_md = os.path.join(TEMP_DIR, "conflicts.md")
        print(f"[X] CONFLICTS — merge aborted.")
        if os.path.exists(report_md):
            print(f"      report: {report_md}")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        sys.exit(2)

    if ret != 0:
        sys.stderr.write(f"[X] merge failed — see log: {log_path}\n")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        sys.exit(ret if ret > 0 else 1)

    # ret == 0 below — but double-check no marker slipped through.
    if os.path.exists(conflict_marker):
        sys.stderr.write(f"[X] CONFLICTS (post-check) — see {os.path.join(TEMP_DIR, 'conflicts.md')}\n")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        sys.exit(2)
    if os.path.exists(failure_marker):
        sys.stderr.write(f"[X] merge failed (post-check) — see log: {log_path}\n")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        sys.exit(1)

    if args.dry_run:
        diff_html = os.path.join(TEMP_DIR, "diff.html")
        print(f"\n[dry-run] merge would succeed — no file written.")
        if os.path.exists(diff_html):
            print(f"          diff:        {diff_html}")
        print(f"          merged.json: {os.path.join(TEMP_DIR, 'merged.json')}")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        return

    # Copy merged result to --out (or overwrite --base by default).
    merged_result = os.path.join(swap_a, asset_filename)
    if not os.path.exists(merged_result):
        sys.stderr.write(f"[X] merged result missing: {merged_result}\n")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        sys.exit(1)

    out_path = args.out or args.base
    try:
        safe_copy(merged_result, out_path)
        print(f"[bp_merge_files] wrote merged result -> {out_path}")
    except OSError as e:
        sys.stderr.write(f"[X] failed to write {out_path}: {e!r}\n")
        if not args.keep_temp:
            _cleanup_swap(swap_a, swap_b, swap_c)
        sys.exit(1)

    if not args.keep_temp:
        _cleanup_swap(swap_a, swap_b, swap_c)
    print("[done]")


if __name__ == "__main__":
    main()
