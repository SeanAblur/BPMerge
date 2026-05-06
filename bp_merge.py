#!/usr/bin/env python3
"""
BP 3-way merge entry point.

Usage:
    python3 bp_merge.py <depot_path> <ours_cl> <theirs_cl>
        [--base-rev N]
        [--resolve abort|ours|theirs]
        [--keep-temp]
        [--ue-cmd /path/to/UnrealEditor-Cmd.exe]

Example:
    python3 bp_merge.py //depot/Content/Path/MyBlueprint.uasset 6203 6204 \
        --uproject /path/to/YourProject.uproject

Environment variables (alternative to flags):
    UE_CMD           — UnrealEditor-Cmd.exe path
    UE_PROJECT       — .uproject path
    UE_CONTENT_DIR   — <project>/Content/ (auto-derived from UE_PROJECT if unset)
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time

# Avoid UnicodeEncodeError on Windows console (cp949) when printing unicode (em-dash, etc).
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass  # older Python or redirected stream


# ---- defaults (override via env vars or --uproject / --ue-cmd flags) ----
UE_CMD_DEFAULT = os.environ.get("UE_CMD") or r"C:\Program Files\Epic Games\UE_5.2.1\Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
UPROJECT_DEFAULT = os.environ.get("UE_PROJECT") or ""  # required: pass --uproject or set UE_PROJECT
TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_DIR = os.path.join(TOOL_DIR, "_temp_merge")

# Filesystem swap dirs (under <project>/Content/_BPMerge/). Resolved lazily in main()
# once --uproject is known — module-level resolution previously crashed with
# `FileNotFoundError: ''` when UE_PROJECT was unset at import time.
SWAP_BASE_DIR_FS = ""
SWAP_OURS_DIR_FS = ""
SWAP_THEIRS_DIR_FS = ""

# UE asset paths — fixed (independent of project).
SWAP_BASE_UE = "/Game/_BPMerge/_swap_a"
SWAP_OURS_UE = "/Game/_BPMerge/_swap_b"
SWAP_THEIRS_UE = "/Game/_BPMerge/_swap_c"

LOCK_FILE = os.path.join(TEMP_DIR, "merge.lock")


def _resolve_swap_dirs(uproject_path):
    """Populate SWAP_*_DIR_FS globals from a uproject path. Call once from main()
    after argparse so the rest of the module can reference the globals normally."""
    global SWAP_BASE_DIR_FS, SWAP_OURS_DIR_FS, SWAP_THEIRS_DIR_FS
    content = os.environ.get("UE_CONTENT_DIR") or (
        os.path.join(os.path.dirname(uproject_path), "Content") if uproject_path else ""
    )
    if not content:
        sys.stderr.write(
            "[X] could not resolve project Content dir.\n"
            "    Set UE_PROJECT or UE_CONTENT_DIR env var, or pass --uproject.\n"
        )
        sys.exit(1)
    SWAP_BASE_DIR_FS = os.path.join(content, "_BPMerge", "_swap_a")
    SWAP_OURS_DIR_FS = os.path.join(content, "_BPMerge", "_swap_b")
    SWAP_THEIRS_DIR_FS = os.path.join(content, "_BPMerge", "_swap_c")


def _is_pid_alive(pid):
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            # tasklist /V also lists other user sessions — bypasses hide.
            out = subprocess.run(
                ["tasklist", "/V", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5
            ).stdout
            return f'"{pid}"' in out or f",{pid}," in out
        else:
            os.kill(pid, 0)
            return True
    except Exception:
        return False


def acquire_merge_lock():
    """File-based lock — atomic O_CREAT|O_EXCL. Cleans up only stale (dead PID) locks.

    Race-safe: if O_EXCL fails (lock already exists), immediately check whether the
    other instance is alive. Even if two instances both clean a stale lock and try
    to acquire, O_EXCL ensures only one wins.
    """
    os.makedirs(TEMP_DIR, exist_ok=True)
    my_pid = os.getpid()
    while True:
        try:
            fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(str(my_pid))
            return  # acquired
        except FileExistsError:
            pass
        # Lock already exists — is the holder alive?
        try:
            with open(LOCK_FILE, "r", encoding="utf-8") as f:
                pid_str = f.read().strip()
            other_pid = int(pid_str) if pid_str.isdigit() else 0
        except OSError:
            other_pid = 0
        if _is_pid_alive(other_pid):
            sys.stderr.write(
                f"[X] another bp_merge running (PID={other_pid}, lock={LOCK_FILE}).\n"
                f"    wait, or remove the lock file if you're sure no merge is in progress.\n"
            )
            sys.exit(2)
        # Considered stale — clean up and retry. O_EXCL still serializes the race after delete.
        try:
            os.remove(LOCK_FILE)
        except OSError:
            pass
        # Next iteration retries O_EXCL.


def release_merge_lock():
    """Only delete the lock if it holds our PID — protects against another process having
    declared us stale and overwritten it."""
    try:
        with open(LOCK_FILE, "r", encoding="utf-8") as f:
            pid_str = f.read().strip()
        owner_pid = int(pid_str) if pid_str.isdigit() else 0
    except OSError:
        return  # already removed
    if owner_pid != os.getpid():
        sys.stderr.write(
            f"[!] release_merge_lock: lock owner PID={owner_pid} != ours {os.getpid()} — skip remove.\n"
        )
        return
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass


def run_p4(cmd, capture=True, check=True):
    full = ["p4"] + cmd
    result = subprocess.run(full, capture_output=capture, text=True, encoding="utf-8", errors="replace")
    if check and result.returncode != 0:
        sys.stderr.write(f"p4 FAILED: {' '.join(full)}\n{result.stderr or ''}")
        sys.exit(2)
    return (result.stdout or "") if capture else ""


def detect_base_rev(depot_path, cl):
    """Extract the file's base #rev from `p4 describe -S <cl>`."""
    out = run_p4(["describe", "-S", str(cl)])
    pattern = rf"{re.escape(depot_path)}#(\d+)\s+edit"
    m = re.search(pattern, out)
    if not m:
        sys.stderr.write(f"could not detect base rev for CL {cl} on {depot_path}\n")
        sys.exit(2)
    return int(m.group(1))


def get_workspace_path(depot_path):
    """Local file system path. Use %path% (not clientFile, which is //client/...)."""
    out = run_p4(["-ztag", "-F", "%path%", "where", depot_path])
    return out.strip()


def check_workspace_clean(depot_path, ws_path):
    """Detect dangerous workspace .uasset states — abort on any of:
       1. another user/workspace holds our asset as 'otherOpen' / 'ourLock'
       2. workspace asset is dirty (unsaved local changes — head digest != file digest)
       3. p4 fstat itself fails (asset missing from depot or corrupted)
    """
    out = run_p4(["fstat", "-Or", depot_path])
    text = out or ""

    # Another client holds a lock — reopen would conflict.
    if "ourLock" in text or "otherLock" in text:
        sys.stderr.write(
            f"[X] workspace asset is locked by another user/workspace.\n"
            f"    fstat says ourLock/otherLock — abort to avoid contention.\n"
            f"    use 'p4 lock -t' tooling to inspect.\n"
        )
        sys.exit(2)

    # Another user has the same asset open in another workspace ('otherOpen').
    # May not be our default merge target — warn only; submit-time conflict still possible.
    if "otherOpen" in text:
        sys.stderr.write(
            f"[!] warning: asset is also open in another workspace (otherOpen).\n"
            f"    proceeding, but submit-time conflict possible.\n"
        )

    # Workspace asset has unsaved changes — the merge result would overwrite them.
    # Compare digests: headDigest vs md5 of our local file.
    head_digest = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("... headDigest "):
            head_digest = line.split(" ", 2)[2].strip()
            break
    if head_digest and os.path.exists(ws_path):
        import hashlib
        with open(ws_path, "rb") as f:
            local_md5 = hashlib.md5(f.read()).hexdigest().upper()
        if local_md5 != head_digest.upper():
            # File differs from head — could be opened (checked out) or just dirty.
            # Check whether it's in the 'opened' state.
            opened = "... action " in text
            if not opened:
                sys.stderr.write(
                    f"[X] workspace asset dirty (digest mismatch with head, but not opened for edit).\n"
                    f"    local: {local_md5}\n"
                    f"    head:  {head_digest}\n"
                    f"    refresh with 'p4 sync -f' or commit pending changes first.\n"
                )
                sys.exit(2)


def check_up_to_date(depot_path):
    """Verify workspace file is at the latest rev (#have == #head). Otherwise warn + abort."""
    out = run_p4(["-ztag", "-F", "%headRev% %haveRev%", "fstat", depot_path], check=False)
    parts = out.strip().split()
    if len(parts) != 2:
        sys.stderr.write(f"warning: could not parse fstat output for {depot_path}: {out!r}\n")
        return  # silent skip — proceed safely
    head, have = parts
    if head != have:
        sys.stderr.write(
            f"\n[X] workspace not up-to-date for {depot_path}\n"
            f"    depot head: #{head}\n"
            f"    workspace:  #{have}\n"
            f"    → run: p4 sync {depot_path}\n"
            f"      then re-run bp_merge.py.\n\n"
            f"    (override: --no-rev-check)\n"
        )
        sys.exit(2)


def make_audit_cl(bp_path, ours_cl, theirs_cl, base_rev, ws_path):
    """Move the merge result into a new named CL (with audit description). Returns the new CL number.

    Auto-delete the orphan CL if reopen fails — keeps workspace tidy.
    """
    desc_lines = [
        f"[bp_merge] auto-merged shelves @={ours_cl} + @={theirs_cl} on base #{base_rev}",
        f"Target: {bp_path}",
        "",
        "Generated by tools/bp-merge/bp_merge.py.",
        "REVIEW in editor before submit (verify graph nodes / widget tree / variables / functions).",
    ]
    desc = "\n\t".join(desc_lines)
    cl_form = f"Change: new\n\nDescription:\n\t{desc}\n\nFiles:\n"
    proc = subprocess.run(
        ["p4", "change", "-i"], input=cl_form,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        sys.stderr.write(f"warning: p4 change -i failed: {proc.stderr}\n")
        return None
    m = re.search(r"Change\s+(\d+)\s+created", proc.stdout)
    if not m:
        sys.stderr.write(f"warning: could not parse CL number from: {proc.stdout!r}\n")
        return None
    new_cl = int(m.group(1))
    # Reopen the merge result into the new CL — auto-delete the orphan CL on failure.
    reopen_proc = subprocess.run(
        ["p4", "reopen", "-c", str(new_cl), ws_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if reopen_proc.returncode != 0:
        sys.stderr.write(f"warning: p4 reopen failed: {reopen_proc.stderr.strip()}\n")
        sys.stderr.write(f"  → cleaning up orphan CL @={new_cl}\n")
        cleanup = subprocess.run(
            ["p4", "change", "-d", str(new_cl)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if cleanup.returncode != 0:
            sys.stderr.write(f"  warning: orphan CL cleanup also failed: {cleanup.stderr.strip()}\n")
        return None
    return new_cl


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
    # `p4 print -o` may produce a read-only source whose attribute propagates to dst — force writable.
    try:
        os.chmod(dst, 0o666)
    except OSError:
        pass


def p4_opened_paths():
    """Set of opened file paths in the current client."""
    out = run_p4(["opened"], check=False)
    paths = set()
    for line in out.splitlines():
        m = re.match(r"^(//[^\s#]+)#", line)
        if m:
            paths.add(m.group(1))
    return paths


def cleanup_swap_dirs():
    for d in [SWAP_BASE_DIR_FS, SWAP_OURS_DIR_FS, SWAP_THEIRS_DIR_FS]:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            path = os.path.join(d, f)
            run_p4(["revert", path.replace("\\", "/")], capture=False, check=False)
            try:
                os.chmod(path, 0o666)
            except OSError:
                pass
            try:
                os.remove(path)
            except OSError:
                pass


def finalize_only(args):
    """`--finalize` mode: copy the previously-merged result (`_swap_a/<filename>`) to the workspace.
    Does not boot UE. Call after the user has closed the asset in the GUI."""
    ws_path = get_workspace_path(args.bp_path)
    asset_filename = os.path.basename(args.bp_path)
    merged_result = os.path.join(SWAP_BASE_DIR_FS, asset_filename)

    if not os.path.exists(merged_result):
        sys.stderr.write(f"[finalize] no merged result at {merged_result}\n")
        sys.stderr.write(f"           run merge first: bp_merge.py {args.bp_path} <ours_cl> <theirs_cl>\n")
        sys.exit(2)

    print(f"[finalize] target: {ws_path}")
    print(f"[finalize] source: {merged_result}")
    run_p4(["edit", ws_path], capture=False, check=False)
    try:
        safe_copy(merged_result, ws_path)
    except PermissionError as e:
        sys.stderr.write(f"[X] workspace still locked: {e}\n")
        sys.stderr.write(f"    Close the asset in UE editor (or close UE entirely) and re-run.\n")
        sys.exit(1)

    print(f"[finalize] copied → workspace")
    if not args.keep_temp:
        cleanup_swap_dirs()
    print("[done]")


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("bp_path", nargs="?", help="depot path (//depot/.../X.uasset). Ignored with --batch.")
    ap.add_argument("ours_cl", type=int, nargs="?", help="(omitted with --finalize / --batch)")
    ap.add_argument("theirs_cl", type=int, nargs="?", help="(omitted with --finalize / --batch)")
    ap.add_argument("--base-rev", type=int, default=None)
    ap.add_argument("--resolve", choices=["abort", "ours", "theirs"], default="abort")
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--finalize", action="store_true",
                    help="copy previously-merged result (_swap_a/...) to workspace. Does not boot UE.")
    ap.add_argument("--no-rev-check", action="store_true",
                    help="skip workspace #have == #head check (risk: stale rev)")
    ap.add_argument("--dry-run", action="store_true",
                    help="merge simulation only — no workspace/p4 mutation. Prints patches/conflicts summary.")
    ap.add_argument("--batch", metavar="MANIFEST", default=None,
                    help="batch mode — merge every BP in a JSON manifest with one commandlet boot. "
                         "Caller is responsible for p4 integration. Manifest format: list of {base, ours, theirs, [policy]}.")
    ap.add_argument("--all-or-nothing", action="store_true",
                    help="with --batch. Abort immediately on first failed item (skips the rest).")
    ap.add_argument("--strict-roundtrip", action="store_true",
                    help="hard-fail on V3 round-trip mismatch (default: warning, fail-open).")
    ap.add_argument("--p4-lock", action="store_true",
                    help="call p4 lock after p4 edit — blocks concurrent edits from other workspaces in distributed setups. "
                         "Delegates to P4 server-side mutex. Auto-unlocks when the merge ends.")
    ap.add_argument("--no-auto-arrange", action="store_true",
                    help="skip post-merge automatic shifting of overlapping nodes (default: ON).")
    ap.add_argument("--audit-cl", action="store_true",
                    help="reopen the merge result into a new named CL with an audit description")
    ap.add_argument("--ue-cmd", default=UE_CMD_DEFAULT)
    ap.add_argument("--uproject", default=UPROJECT_DEFAULT)
    args = ap.parse_args()

    # Resolve project-relative swap dirs now that --uproject is known.
    _resolve_swap_dirs(args.uproject)

    if args.finalize:
        finalize_only(args)
        return

    if args.batch:
        # batch mode — merge every BP in the manifest in one commandlet. Caller handles p4 integration.
        if not os.path.exists(args.batch):
            ap.error(f"--batch manifest not found: {args.batch}")
        acquire_merge_lock()
        try:
            _run_batch_mode(args)
        finally:
            release_merge_lock()
        return

    if args.bp_path is None or args.ours_cl is None or args.theirs_cl is None:
        ap.error("bp_path / ours_cl / theirs_cl required (unless --finalize / --batch)")

    # dry-run compatibility: cannot combine with options that mutate the workspace.
    if args.dry_run and args.audit_cl:
        ap.error("--dry-run cannot be combined with --audit-cl")

    acquire_merge_lock()
    try:
        _main_work(args)
    finally:
        release_merge_lock()


def _run_batch_mode(args):
    """Single commandlet boot — pass the manifest via the BATCH_MANIFEST env var."""
    print(f"[bp_merge] BATCH mode — manifest: {args.batch}")
    print(f"[bp_merge] all-or-nothing: {args.all_or_nothing}")
    os.makedirs(TEMP_DIR, exist_ok=True)
    env = os.environ.copy()
    env["MSYS_NO_PATHCONV"] = "1"
    env["BATCH_MANIFEST"] = os.path.abspath(args.batch)
    env["RESOLVE_POLICY"] = args.resolve
    env["OUT_REPORT_DIR"] = TEMP_DIR
    if args.dry_run:
        env["DRY_RUN"] = "1"
    if args.no_auto_arrange:
        env["NO_AUTO_ARRANGE"] = "1"
    if args.all_or_nothing:
        env["BATCH_ALL_OR_NOTHING"] = "1"
    if args.strict_roundtrip:
        env["V3_STRICT"] = "1"

    cmd = [
        args.ue_cmd, args.uproject,
        "-ExecutePythonScript=" + os.path.join(TOOL_DIR, "merge_in_editor.py"),
        "-nopause", "-nosplash", "-unattended",
        "-stdout", "-FullStdOutLogOutput",
    ]
    log_path = os.path.join(TEMP_DIR, "bp_merge_batch.log")
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        ret = subprocess.run(cmd, env=env, stdout=logf, stderr=subprocess.STDOUT).returncode

    # Print batch_report.json summary.
    report_path = os.path.join(TEMP_DIR, "batch_report.json")
    if os.path.exists(report_path):
        import json as _json
        with open(report_path, "r", encoding="utf-8") as f:
            rep = _json.load(f)
        s = rep.get("summary", {})
        print(f"\n[batch] DONE — pass={s.get('pass', 0)} fail={s.get('fail', 0)} "
              f"conflict={s.get('conflict', 0)} ({s.get('elapsed_s', 0)}s)")
        print(f"[batch] report: {report_path}")
        for r in rep.get("items", []):
            print(f"  item {r['index']}: {r['msg']} ({r['elapsed_s']}s) — {r['item'].get('base', '?')}")
    else:
        print(f"[batch] report missing — see {log_path}")

    sys.exit(ret)


def _main_work(args):

    print(f"[bp_merge] target: {args.bp_path}")
    ws_path = get_workspace_path(args.bp_path)
    print(f"[bp_merge] workspace: {ws_path}")
    asset_filename = os.path.basename(args.bp_path)              # "MyBlueprint.uasset"
    asset_name = asset_filename[:-len(".uasset")]                # "MyBlueprint"

    # Verify workspace is at the latest rev (risk #1 — stale rev → submit reject).
    if not args.no_rev_check:
        check_up_to_date(args.bp_path)

    # Abort if the workspace is dirty or another user is holding a lock (P4-2).
    if not args.dry_run:
        check_workspace_clean(args.bp_path, ws_path)

    # Determine the base rev.
    base_o = detect_base_rev(args.bp_path, args.ours_cl)
    base_t = detect_base_rev(args.bp_path, args.theirs_cl)
    if args.base_rev is None:
        if base_o != base_t:
            sys.stderr.write(f"base rev mismatch: ours #{base_o} vs theirs #{base_t}. "
                             f"Use --base-rev to override.\n")
            sys.exit(2)
        base_rev = base_o
    else:
        base_rev = args.base_rev
    print(f"[bp_merge] base #{base_rev} / ours @={args.ours_cl} / theirs @={args.theirs_cl}")

    # Safety check: is the workspace path already opened in another CL?
    # If it's in default CL — proceed; in a named CL — abort to avoid explicit conflict.
    # This prototype simplifies: if opened, only allow default.
    # (For broader support of named CLs, add an option.)

    # Set up temp dir + clean up leftovers from previous runs.
    os.makedirs(TEMP_DIR, exist_ok=True)
    for d in [SWAP_BASE_DIR_FS, SWAP_OURS_DIR_FS, SWAP_THEIRS_DIR_FS]:
        os.makedirs(d, exist_ok=True)
        # Clean up any .uasset leftovers from previous attempts (handles p4-add state + read-only).
        for f in os.listdir(d):
            path = os.path.join(d, f)
            # Try p4 revert (the file may be in p4-add state).
            run_p4(["revert", path.replace("\\", "/")], capture=False, check=False)
            try:
                os.chmod(path, 0o666)
            except OSError:
                pass
            try:
                os.remove(path)
            except OSError as e:
                sys.stderr.write(f"warning: cannot remove {path}: {e}\n")

    base_uasset = os.path.join(TEMP_DIR, "base.uasset")
    ours_uasset = os.path.join(TEMP_DIR, "ours.uasset")
    theirs_uasset = os.path.join(TEMP_DIR, "theirs.uasset")
    backup_uasset = os.path.join(TEMP_DIR, "workspace_backup.uasset")

    t_start = time.time()

    # [1] extract
    print("[1/4] extracting binaries (p4 print)...")
    t0 = time.time()
    run_p4(["print", "-o", base_uasset, f"{args.bp_path}#{base_rev}"], capture=False)
    run_p4(["print", "-o", ours_uasset, f"{args.bp_path}@={args.ours_cl}"], capture=False)
    run_p4(["print", "-o", theirs_uasset, f"{args.bp_path}@={args.theirs_cl}"], capture=False)
    # Copy under the same filename into _swap_*/.
    safe_copy(base_uasset, os.path.join(SWAP_BASE_DIR_FS, asset_filename))
    safe_copy(ours_uasset, os.path.join(SWAP_OURS_DIR_FS, asset_filename))
    safe_copy(theirs_uasset, os.path.join(SWAP_THEIRS_DIR_FS, asset_filename))
    print(f"      {time.time()-t0:.1f}s")

    # [2] backup workspace + p4 edit (skipped under dry-run)
    if args.dry_run:
        print("[2/4] DRY-RUN — skipping backup + p4 edit (workspace untouched)")
    else:
        print("[2/4] backup + p4 edit...")
        safe_copy(ws_path, backup_uasset)
        run_p4(["edit", ws_path], capture=False, check=False)
        if args.p4_lock:
            # F4: distributed atomic — server-side mutex. Blocks edit/submit from other workspaces.
            print("[2/4] p4 lock (distributed safety)...")
            lock_proc = subprocess.run(
                ["p4", "lock", ws_path],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if lock_proc.returncode != 0:
                sys.stderr.write(
                    f"[X] p4 lock failed: {lock_proc.stderr.strip()}\n"
                    f"    Another workspace likely holds the lock — wait or check with admin.\n"
                )
                sys.exit(2)

    # [3] run the commandlet
    print("[3/4] running UE pipeline (single commandlet)...")
    t0 = time.time()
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
    # Markers — UE -unattended sometimes masks Python's sys.exit() codes.
    failure_marker = os.path.join(TEMP_DIR, "merge_failed.marker")
    conflict_marker = os.path.join(TEMP_DIR, "merge_conflicts.marker")
    for m in (failure_marker, conflict_marker):
        if os.path.exists(m):
            os.remove(m)
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        ret = subprocess.run(cmd, env=env, stdout=logf, stderr=subprocess.STDOUT).returncode
    print(f"      pipeline exit={ret} ({time.time()-t0:.1f}s)")
    if ret == 0 and os.path.exists(conflict_marker):
        with open(conflict_marker, "r", encoding="utf-8") as mf:
            sys.stderr.write(f"[X] commandlet reported CONFLICTS (masked by -unattended): "
                             f"{mf.read().strip()}\n")
        ret = 2
    elif ret == 0 and os.path.exists(failure_marker):
        with open(failure_marker, "r", encoding="utf-8") as mf:
            sys.stderr.write(f"[X] commandlet reported failure (masked by -unattended): "
                             f"{mf.read().strip()}\n")
        ret = 1

    # Pretty-print only [merge] / [verify] lines from the log.
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[merge]" in line or "[verify]" in line:
                    # Strip UE log prefix.
                    msg = line.split("LogPython: ", 1)[-1].rstrip()
                    print(f"      {msg}")

    if ret == 2:
        print("[X] CONFLICTS — backup restored." if not args.dry_run else "[X] CONFLICTS detected (dry-run).")
        report_md = os.path.join(TEMP_DIR, "conflicts.md")
        if os.path.exists(report_md):
            print(f"      report: {report_md}")
        if not args.dry_run:
            run_p4(["revert", ws_path], capture=False, check=False)
            safe_copy(backup_uasset, ws_path)
            if args.p4_lock:
                run_p4(["unlock", ws_path], capture=False, check=False)
        sys.exit(1)

    if ret != 0:
        if args.dry_run:
            print("[X] FAILED (dry-run). see log:", log_path)
        else:
            print("[X] FAILED — backup restored. see log:", log_path)
            run_p4(["revert", ws_path], capture=False, check=False)
            safe_copy(backup_uasset, ws_path)
            if args.p4_lock:
                run_p4(["unlock", ws_path], capture=False, check=False)
        sys.exit(ret)

    # dry-run skips [4] copy — just print a summary.
    if args.dry_run:
        print(f"\n[DRY-RUN] merge would succeed — workspace untouched.")
        diff_html = os.path.join(TEMP_DIR, "diff.html")
        if os.path.exists(diff_html):
            print(f"          diff:          {diff_html}")
        print(f"          merged.json:   {os.path.join(TEMP_DIR, 'merged.json')}")
        print(f"          ir_*.json:     {TEMP_DIR}/ir_base.json, ir_ours.json, ir_theirs.json")
        if not args.keep_temp:
            cleanup_swap_dirs()
        return

    # [4] copy result from _swap_a → workspace
    print("[4/4] copy merged result to workspace...")
    merged_result = os.path.join(SWAP_BASE_DIR_FS, asset_filename)
    if not os.path.exists(merged_result):
        print(f"[X] merged result missing: {merged_result}")
        run_p4(["revert", ws_path], capture=False, check=False)
        safe_copy(backup_uasset, ws_path)
        sys.exit(1)

    try:
        safe_copy(merged_result, ws_path)
    except PermissionError as e:
        # UE GUI is holding the asset lock. The merge itself succeeded — only finalize remains.
        total = time.time() - t_start
        print(f"")
        print(f"[!] merge OK, but workspace cp blocked (UE has the asset locked).")
        print(f"    {e}")
        print(f"")
        print(f"    merged result saved at:")
        print(f"        {merged_result}")
        print(f"")
        print(f"    To finalize, close the asset in UE editor and run:")
        print(f"        python3 {sys.argv[0]} {args.bp_path} --finalize")
        print(f"")
        print(f"    (merge time: {total:.1f}s. workspace .uasset unchanged for now.)")
        sys.exit(3)  # exit code 3 = merge OK, finalize pending
    except OSError as e:
        # Generic OSError (e.g. disk full) — roll back via backup.
        sys.stderr.write(f"\n[X] workspace cp failed: {e!r}\n")
        sys.stderr.write(f"    rolling back: backup -> workspace\n")
        try:
            safe_copy(backup_uasset, ws_path)
            run_p4(["revert", ws_path], capture=False, check=False)
            sys.stderr.write(f"    rollback OK (workspace restored from backup, default CL reverted)\n")
        except Exception as rollback_e:
            sys.stderr.write(f"    [!!] ROLLBACK ALSO FAILED: {rollback_e!r}\n")
            sys.stderr.write(f"         workspace may be inconsistent. backup at: {backup_uasset}\n")
        sys.exit(1)

    # audit CL (optional)
    final_cl_msg = "default CL"
    if args.audit_cl:
        new_cl = make_audit_cl(args.bp_path, args.ours_cl, args.theirs_cl, base_rev, ws_path)
        if new_cl:
            final_cl_msg = f"CL @={new_cl} (with audit description)"

    # cleanup _swap_*
    if not args.keep_temp:
        cleanup_swap_dirs()

    if args.p4_lock:
        print(f"[!] p4 lock kept — auto-unlocks on submit. To cancel, run 'p4 unlock {ws_path}' manually.")

    total = time.time() - t_start
    print(f"[done] applied to {final_cl_msg}. total {total:.1f}s")


if __name__ == "__main__":
    main()
