#!/usr/bin/env python3
"""
Git 3-way merge wrapper for UE 5.2.1 Blueprints.

Extracts three revisions of a .uasset from git history and merges them via
bp_merge_files.py. The output is written back into the working tree by default.

Usage:
    python3 bp_merge_git.py <file_path> <base_ref> <ours_ref> <theirs_ref> \
        [--uproject /path/to/Your.uproject]

Example:
    python3 bp_merge_git.py Content/UI/MyBP.uasset main feature-A feature-B

If --out is omitted, the result is written to <file_path> in the working tree.

Custom merge driver setup (optional — git auto-invokes for .uasset conflicts):

    1) .gitattributes (in repo root):
        *.uasset merge=bpmerge

    2) .git/config (or `git config merge.bpmerge.driver "..."`):
        [merge "bpmerge"]
            name = UE Blueprint 3-way merge
            driver = python /abs/path/to/bp_merge_git.py %P %O %A %B --driver-mode --out %A

    With this set up, `git merge` calls bp_merge_git.py for any .uasset conflict.

Exit codes:
  0 = success
  1 = generic failure (git/extraction/files error)
  2 = merge conflicts (caller decides what to do)
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


def git_show_to_file(ref, repo_path, out_path):
    """Run `git show <ref>:<repo_path>` and write the bytes to out_path. Returns True on success."""
    try:
        result = subprocess.run(
            ["git", "show", f"{ref}:{repo_path}"],
            capture_output=True,
        )
    except FileNotFoundError:
        sys.stderr.write("[X] `git` not found in PATH\n")
        return False
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        sys.stderr.write(f"[X] git show {ref}:{repo_path} failed: {err}\n")
        return False
    with open(out_path, "wb") as f:
        f.write(result.stdout)
    return True


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("file_path", help="path to .uasset within the git repo (or local path in --driver-mode)")
    ap.add_argument("base_ref", help="base revision (common ancestor) — typically 'main' or merge-base SHA")
    ap.add_argument("ours_ref", help="our branch ref (or local file in --driver-mode)")
    ap.add_argument("theirs_ref", help="their branch ref (or local file in --driver-mode)")
    ap.add_argument("--out", default=None,
                    help="output path (default: overwrite file_path)")
    ap.add_argument("--uproject", default=os.environ.get("UE_PROJECT", ""))
    ap.add_argument("--ue-cmd", default=os.environ.get("UE_CMD", ""))
    ap.add_argument("--resolve", choices=["abort", "ours", "theirs"], default="abort")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--strict-roundtrip", action="store_true")
    ap.add_argument("--no-auto-arrange", action="store_true")
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--driver-mode", action="store_true",
                    help="git custom-driver mode: positional args are file paths instead of refs. "
                         "Used when wired up as a [merge \"bpmerge\"] driver — see the docstring.")
    args = ap.parse_args()

    asset_filename = os.path.basename(args.file_path)
    if not asset_filename.endswith(".uasset"):
        sys.stderr.write(f"[!] warning: {asset_filename} does not end with .uasset\n")

    tmp_dir = tempfile.mkdtemp(prefix="bp_merge_git_")
    try:
        if args.driver_mode:
            # In git's custom merge driver protocol, %O = base file, %A = ours file, %B = theirs file.
            # These come in as the 2nd/3rd/4th positional args here.
            base_file = args.base_ref
            ours_file = args.ours_ref
            theirs_file = args.theirs_ref
            for label, p in [("base", base_file), ("ours", ours_file), ("theirs", theirs_file)]:
                if not os.path.exists(p):
                    sys.stderr.write(f"[X] driver-mode: {label} file missing: {p}\n")
                    sys.exit(1)
        else:
            # Extract each rev to temp via git show.
            base_file = os.path.join(tmp_dir, f"base_{asset_filename}")
            ours_file = os.path.join(tmp_dir, f"ours_{asset_filename}")
            theirs_file = os.path.join(tmp_dir, f"theirs_{asset_filename}")
            print(f"[bp_merge_git] extracting from git: "
                  f"base={args.base_ref} ours={args.ours_ref} theirs={args.theirs_ref}")
            for ref, dst in [
                (args.base_ref, base_file),
                (args.ours_ref, ours_file),
                (args.theirs_ref, theirs_file),
            ]:
                if not git_show_to_file(ref, args.file_path, dst):
                    sys.exit(1)

        # Delegate to bp_merge_files.py for the actual merge.
        tool_dir = os.path.dirname(os.path.abspath(__file__))
        out_path = args.out or args.file_path

        cmd = [
            sys.executable,
            os.path.join(tool_dir, "bp_merge_files.py"),
            "--base", base_file,
            "--ours", ours_file,
            "--theirs", theirs_file,
            "--out", out_path,
            "--resolve", args.resolve,
        ]
        if args.uproject:
            cmd.extend(["--uproject", args.uproject])
        if args.ue_cmd:
            cmd.extend(["--ue-cmd", args.ue_cmd])
        if args.dry_run:
            cmd.append("--dry-run")
        if args.strict_roundtrip:
            cmd.append("--strict-roundtrip")
        if args.no_auto_arrange:
            cmd.append("--no-auto-arrange")
        if args.keep_temp:
            cmd.append("--keep-temp")

        ret = subprocess.run(cmd).returncode
        sys.exit(ret)

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
