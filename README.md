# bp-merge

**v0.1.0** — Deterministic 3-way merge for Unreal Engine 5.2.1 Blueprints.

Performs semantic merges of `.uasset` Blueprint files by extracting an intermediate representation (IR) of graphs, variables, and widgets, computing patch sequences, and applying them via in-editor Python — all without LLMs.

## Contents

- [Quick start](#quick-start) — 5min sanity / 30min cpp build / 1hr first merge
- [What it does](#what-it-does) / [Requirements](#requirements)
- [C++ module setup](#c-module-setup-one-time) (one-time, ~30 min)
- [Install](#install) / [Usage](#usage) (3 entry points)
- [Output](#output) / [Failure handling](#failure-handling) / [Troubleshooting](#troubleshooting)
- [Architecture](#architecture) — layered map + "where do I add a new ___?" table
- [IR Spec](#ir-spec) → [`docs/ir_spec.md`](docs/ir_spec.md)
- [Testing](#testing) — 103 unit cases + integration scenarios
- [Limitations](#limitations) / [Extension guide](#extension-guide--adding-a-k2node-class) → [`docs/extending.md`](docs/extending.md)
- [Roadmap & AI integration](#roadmap--ai-integration) — where AI fits (conflict resolution, not auto-merge)
- [Development notes](#development-notes) — historical fixes that shaped this release
- [Status](#status) / [Contributing](#contributing) → [`CONTRIBUTING.md`](CONTRIBUTING.md)

## Quick start

Three checkpoints from "is this thing real" to "I just merged a BP":

### 5-minute sanity check (no UE, no cpp build)

```bash
git clone https://github.com/SeanAblur/bp-merge.git && cd bp-merge
python -m unittest discover -s tests/unit
```

Expected: `Ran 103 tests in 0.0Xs   OK`. This exercises the pure-Python merge logic — diff, conflict rules, rename rewrite, multi-link, HTML diff, K2Node dispatch soft-skip, JSON IR canonicalization, and merge3 fix sentinels. If this fails, your Python install is the problem; the rest of the package won't help yet.

### ~30 minutes — first cpp build

1. Read [Requirements](#requirements) — Windows + UE 5.2.1 + VS 2022 / Rider.
2. Walk through [C++ module setup](#c-module-setup-one-time) — copy `cpp/`, edit `.uproject` and `Target.cs`, run `Build.bat`. The Target.cs edit is the most common skip — don't skip it.
3. Run the one-line verify at the end of the setup section. If `unreal.BPGraphSurgery` prints, you're done.

### ~1 hour — first real merge

1. Pick your entry from the [Usage](#usage) table — `bp_merge_files.py` if you don't want VCS plumbing in your way.
2. Run with `--dry-run` first. Look at `_temp_merge/diff.html` in a browser.
3. If the auto-merge looks right, drop `--dry-run` and re-run. Result lands in your workspace (or `--out PATH` for a sandbox copy).

If something breaks, jump to [Troubleshooting](#troubleshooting).

## License & usage

**MIT licensed — use it however you want.** Commercial use, modification, redistribution, sublicensing, private forks, and proprietary derivatives are all permitted without restriction. No attribution required beyond keeping the LICENSE notice in source distributions. See [LICENSE](LICENSE).

## What it does

- **3-way merge** of UE 5.2.1 Blueprints via in-editor Python commandlet
- **Deterministic** — no AI, only structural diffing of an explicit IR
- **Multi-graph aware** — function / ubergraph / delegate signature / macro graphs
- **Variables & widgets** — UMG widget tree + slot properties + variable defaults
- **GUID-based rename detection** — variable renames preserved across both branches
- **Multi-link fan-out preserved** — `from_idx` keeps execution order on shared output pins
- **12 conflict rules** — `default_clash`, `pos_clash`, `var_rename_clash`, `remove_vs_modify`, etc.
- **Auto-arrange** — shifts overlapping new nodes (visual only, logic preserved)
- **HTML diff viewer** — single-page summary of patches, conflicts, variables, graphs
- **Perforce integration** (optional) — `--p4-lock` for distributed mutex during merge
- **Batch mode** — single commandlet boot for many BPs (~200× faster than per-BP)

## Requirements

- **Unreal Engine 5.2.1** — verified target. 5.2.x patch versions likely work but are not separately tested. UE 5.3+ has API differences (the BP / Python binding surface is version-sensitive); other versions need re-validation and likely small cpp adjustments.
- **Windows host** — verified. The `cpp/` module's build command is `Build.bat` (Windows). Linux/Mac UE setups will need to swap in their toolchain's equivalent (`mono UnrealBuildTool.exe …`) — not tested.
- **Visual Studio 2022** with the C++ workload (or **JetBrains Rider** with UE plugin) — required to compile the `cpp/` module. This is the standard UE 5.2 cpp prerequisite, not specific to this package.
- **Python 3.9+** on the host (the merge entry scripts run outside UE, then call `UnrealEditor-Cmd.exe`).
- The **`UBPGraphSurgery`** UFUNCTION class — provided in `cpp/` as a complete reference implementation. Drop it into your project as a module (see "C++ module setup" below) and build once.
- (optional) Perforce CLI `p4` — only needed if you use the P4 entry. The `bp_merge_files.py` and `bp_merge_git.py` entries work without P4.

## C++ module setup (one-time)

The Python layer drives a C++ UFUNCTION class (`UBPGraphSurgery`) for everything that requires UE editor APIs — graph dump, node insertion, pin connection, variable editing, widget tree manipulation. The complete cpp source lives in `cpp/`.

> ⚠️ **Three edits required** — copying the source is not enough. Without `(2)` *and* `(3)` the editor won't load the module and you'll get `AttributeError: module 'unreal' has no attribute 'BPGraphSurgery'` at merge time. Do all four steps before building.

**1. Copy `cpp/` into your project's `Source/BPMergeTool/`:**

```bash
mkdir -p <YourProject>/Source/BPMergeTool
cp -r cpp/Public          <YourProject>/Source/BPMergeTool/
cp -r cpp/Private         <YourProject>/Source/BPMergeTool/
cp    cpp/BPMergeTool.Build.cs  <YourProject>/Source/BPMergeTool/
```

**2. Add the module to `<YourProject>.uproject`** — in the `Modules` array, after your existing entries (don't forget the comma on the previous closing brace):

```json
"Modules": [
    ...existing entries...,
    {
        "Name": "BPMergeTool",
        "Type": "Editor",
        "LoadingPhase": "Default"
    }
]
```

**3. Add the module to your editor target** — open `<YourProject>/Source/<YourProject>Editor.Target.cs` and append `"BPMergeTool"` to the `ExtraModuleNames` array:

```cs
ExtraModuleNames.AddRange( new string[] { ...existing modules..., "BPMergeTool" } );
```

If you skip this step the build succeeds but the dll is never loaded.

**4. Build the editor target** (close UE Editor first):

```bash
"C:/Program Files/Epic Games/UE_5.2/Engine/Build/BatchFiles/Build.bat" \
    <YourProject>Editor Win64 Development \
    -Project=<absolute path to YourProject.uproject> -WaitMutex
```

First build of the new module: ~3–5 min. Incremental rebuilds: ~10–30 sec.

**5. Verify** — start a one-line commandlet that just prints the class:

```bash
"<UE>/Engine/Binaries/Win64/UnrealEditor-Cmd.exe" \
    <YourProject>.uproject \
    -ExecutePythonScript="import unreal; print(unreal.BPGraphSurgery)" \
    -nopause -nosplash -unattended -stdout
```

Expected output contains a line like `<class 'BPGraphSurgery'>`. If you see `AttributeError: module 'unreal' has no attribute 'BPGraphSurgery'`, you missed step 2 or 3 — re-check both files and rebuild.

The module is editor-only (no runtime impact) and additive — your existing modules are unaffected. The cpp side has been tested against UE 5.2.1; other versions may need API adaptations.

> **Note on portability:** `cpp/` is a reference implementation extracted from a production UE 5.2.1 setup. UFUNCTION signatures match exactly what `lib/apply_patches.py` and `lib/extract_ir.py` call — you should not need to modify any cpp method to use the OSS Python pipeline as-is.

## Install

```bash
git clone https://github.com/SeanAblur/bp-merge.git
cd bp-merge
pip install -e .
```

## Usage

**Three entry points are all first-class — none is more "primary" than the others.** Don't worry that the README has a lot of Perforce examples; that's just where this code originated. If you're on git, `bp_merge_git.py` is the one to read. If you don't even use a VCS for `.uasset` files, `bp_merge_files.py` is the simplest — it just takes three paths.

| Entry | When to use | Backend |
|---|---|---|
| `bp_merge_files.py` | **VCS-agnostic** — you already have base/ours/theirs as files | `merge_in_editor.py` |
| `bp_merge_git.py` | git workflow (also works as a `merge.driver`) | `git show` → `bp_merge_files.py` |
| `bp_merge.py` | Perforce workflow with depot paths + CLs | `p4 print` + p4 plumbing |

### Environment variables (recommended — set once, all entries pick them up)

```bash
# bash / WSL
export UE_CMD="C:/Program Files/Epic Games/UE_5.2/Engine/Binaries/Win64/UnrealEditor-Cmd.exe"
export UE_PROJECT="/path/to/YourProject.uproject"
# UE_CONTENT_DIR is auto-derived from UE_PROJECT; override if your Content/ lives elsewhere.
```

```powershell
# Windows PowerShell
$env:UE_CMD = "C:\Program Files\Epic Games\UE_5.2\Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
$env:UE_PROJECT = "C:\Path\To\YourProject.uproject"
```

```cmd
:: Windows cmd.exe
set UE_CMD=C:\Program Files\Epic Games\UE_5.2\Engine\Binaries\Win64\UnrealEditor-Cmd.exe
set UE_PROJECT=C:\Path\To\YourProject.uproject
```

> **Why env vars are recommended over `--uproject`/`--ue-cmd` flags**: `bp_merge.py` resolves the swap-dir paths at module load time (before argparse runs). Passing `--uproject` works for `bp_merge_files.py` and `bp_merge_git.py` (which derive paths in `main()`), but for `bp_merge.py` you must set `UE_PROJECT` env var or the swap dirs come out empty and merge fails with `FileNotFoundError: ''`.

### Multi-line commands by shell

| Shell | Line continuation |
|---|---|
| bash / sh / WSL | `\` (backslash, end of line) |
| PowerShell | `` ` `` (backtick, end of line) |
| Windows cmd.exe | `^` (caret, end of line) |

Mixing them up causes silent argument truncation — when in doubt, put the entire command on one line.

### Files entry (VCS-agnostic)

```bash
python3 bp_merge_files.py \
    --base base.uasset --ours ours.uasset --theirs theirs.uasset \
    --uproject /path/to/Your.uproject
# (overwrites --base by default; use --out PATH to write elsewhere)
```

Use this when you've already extracted three `.uasset` files by any means — manual copy, hg cat, svn cat, a CI archive, anything. Zero VCS knowledge inside the tool.

### Git entry

```bash
python3 bp_merge_git.py Content/UI/MyBP.uasset main feature-A feature-B
# extracts the file at each ref, runs the merge, writes result back to working tree
```

**Bonus: register as a custom merge driver** so `git merge` invokes it automatically on `.uasset` conflicts:

```ini
# .gitattributes (in repo root)
*.uasset merge=bpmerge

# .git/config
[merge "bpmerge"]
    name = UE Blueprint 3-way merge
    driver = python /abs/path/to/bp_merge_git.py %P %O %A %B --driver-mode --out %A
```

### Perforce entry

```bash
python3 bp_merge.py //depot/Content/Path/MyBlueprint.uasset 6203 6204 \
    --uproject /path/to/YourProject.uproject
```

Args: `<depot_path> <ours_cl> <theirs_cl>`. Base revision auto-detected via `p4 describe -S`. Adds the workspace plumbing (p4 edit / p4 lock / audit CL / dirty checks / shelve management) on top of the core merge.

### Batch mode (P4 entry)

```bash
python3 bp_merge.py --batch manifest.json
```

`manifest.json` is a list of `{base, ours, theirs, [policy]}` items, all merged in one editor boot (~200× faster than per-BP).

### Common flags (all entries)

| flag | meaning |
|---|---|
| `--dry-run` | merge simulation only — prints summary + HTML diff, no file written |
| `--resolve {abort,ours,theirs}` | conflict policy (default: abort) |
| `--strict-roundtrip` | hard-fail on V3 round-trip mismatch (default: warning) |
| `--no-auto-arrange` | skip overlap shifting after merge |
| `--keep-temp` | preserve `_temp_merge/` and swap dirs after run |

### P4-specific flags

| flag | meaning |
|---|---|
| `--p4-lock` | server-side mutex via `p4 lock` for distributed safety |
| `--audit-cl` | move merged result to a new named CL with audit description |

## Output

`<repo>/_temp_merge/`:
- `merged.json` — final patch sequence applied
- `ir_base.json`, `ir_ours.json`, `ir_theirs.json`, `ir_result.json` — IR snapshots
- `conflicts.md` / `conflicts.json` — present when `--resolve=abort` and conflicts exist
- `diff.html` — single-page viewer (open in browser)
- `bp_merge.log` — UE editor log
- `merge_failed.marker` / `merge_conflicts.marker` — present only on failure (used to recover the real exit code that UE `-unattended` masks)
- `merge.lock` — PID-based lock taken for the duration of one merge

**Cleanup behavior:** `_temp_merge/` is preserved across runs by default so you can review the most recent diff. Pass `--keep-temp` to also preserve the swap directories under `<project>/Content/_BPMerge/` (otherwise those are wiped at the end of a successful merge). Manual cleanup is safe at any time when no merge is running — `merge.lock` will be re-acquired on next invocation.

**Concurrency:** the lock is at `_temp_merge/merge.lock` and stores the running merge's PID. A second concurrent invocation aborts with a clear message rather than racing. Stale locks (dead PID) are auto-recovered.

## Failure handling

How failures are surfaced and recovered, by stage:

| Stage | Failure mode | What happens |
|---|---|---|
| `p4 print` / `git show` | rev not found, network | Entry script aborts before any UE work; workspace untouched |
| Workspace clean check | dirty `.uasset` (digest mismatch) | Aborts before backup/edit. Run `p4 sync -f` or commit pending changes |
| Asset registry rescan | swap dir cold-start invisible to UE | `merge_in_editor.py` calls `scan_paths_synchronous(force_rescan=True)` automatically |
| `load_asset` | missing/corrupt swap copy | Writes `merge_failed.marker`; entry script maps `ret=1`; backup restored if `--dry-run` was off |
| `diff_ir` / `merge_patches` | logic exceptions | Exception caught at top level; failure marker; backup restored |
| Conflicts (with `--resolve=abort`) | any of 12 rules trip | Writes `merge_conflicts.marker` + `conflicts.md` + `conflicts.json` + `diff.html`. Entry maps `ret=2`. Workspace restored from backup |
| `apply_patches` | unsupported K2Node | Skip+warn (Development note #5) — merge continues, that node is missing in the result |
| `apply_patches` | other exception | Failure marker + backup restore |
| `verify_patches_reflected` (V1+V4) | result IR doesn't match applied patches | Failure marker; entry maps `ret=1`; backup restored |
| `verify_roundtrip` (V3) | `diff(base, result) != applied` | Default fail-open (warning); `--strict-roundtrip` makes it hard-fail |
| `compile_blueprint` | BP status = Error | Failure marker; backup restored |
| `verify_uniqueness` / `verify_reload` | duplicate names / reload exception | Failure marker; backup restored |
| Workspace copy | UE GUI holds the asset open (`PermissionError`) | Exit code 3; merge succeeded but result is in `_swap_a/`. Close the asset in UE and re-run with `--finalize` |

The two markers (`merge_failed.marker`, `merge_conflicts.marker`) exist because UE `-unattended` mode swallows non-zero exit codes from embedded Python. The host scripts re-derive the real outcome by checking marker presence.

**Marker file format**: each is a single line of plain text in `_temp_merge/` describing the stage that failed (e.g. `merge_failed.marker` body `verify_v1v4_failed: 3 issues`, `verify_v6_reload_failed: 1 issues`, `apply_failed: ...`, `load_failed: ours = ...`). The host script logs the body and maps to `ret=1` (failed) or `ret=2` (conflicts). Markers are written atomically and replaced on each merge invocation.

## Troubleshooting

| Symptom | Most likely cause | Fix |
|---|---|---|
| `python -m unittest discover -s tests/unit` fails on import | Python < 3.9 or wrong working directory | Use Python 3.9+; run from repo root |
| `Build.bat` says "another instance is running" or .lib/.dll lock | UE Editor or Live Coding still attached | Close the editor (and any LiveCoding tray) and retry |
| `Build.bat` succeeds but `unreal.BPGraphSurgery` is `AttributeError` | `Target.cs` `ExtraModuleNames` missing `"BPMergeTool"` | Add it, rebuild |
| `bp_merge.py` fails with `FileNotFoundError: ''` | `UE_PROJECT` env var not set; only `--uproject` flag passed | Set `UE_PROJECT` env var (the swap dir paths are resolved at module load time, before argparse) |
| Merge says "load failed" for `_BPMerge/_swap_*` | Asset registry didn't see the new files (rare) | Re-run once — `scan_paths_synchronous` should pick them up. If repeats, check that swap dir actually got the binary (`ls Content/_BPMerge/_swap_a/`) |
| Pipeline `exit=0` but stderr has `[X] commandlet reported failure: ...` | UE `-unattended` masked the real exit code; markers caught it | Read the marker reason — it identifies which stage failed |
| Merge succeeds but result `.uasset` won't open in editor (corrupted) | Disk write was aborted mid-save | Restore from `_temp_merge/workspace_backup.uasset` (P4 entry creates one before edit) and rerun |
| `verify_v1v4_failed: N issues` on a real merge | The BP uses K2Node classes outside the supported set | Expected — see Limitations. The result binary is still loadable; consider whether your project needs that class supported (Extension guide) |
| `UE Editor crash: Assertion failed: IsValid()` during commandlet shutdown | Plugin teardown order, often `DatasmithRuntime` | Almost always non-fatal — the merge already completed. Re-run if you didn't get the result |
| Multi-line command (`^` / `` ` `` / `\`) splits into separate commands | Wrong line continuation for your shell | See the Multi-line table under Usage; safest is one line |

## Architecture

The package is layered. Read top-down to understand the data flow; read bottom-up to find
where to add a feature.

```
ENTRY layer ── user-facing CLI scripts. Pick one based on your VCS.
  bp_merge_files.py      VCS-agnostic — takes 3 .uasset paths, no VCS knowledge
  bp_merge_git.py        git wrapper  — `git show` extraction, delegates to bp_merge_files
  bp_merge.py            Perforce     — p4 plumbing + workspace backup + lock + batch
                                 │
                                 ▼  (env vars: BASE_PATH / OURS_PATH / THEIRS_PATH / OUT_REPORT_DIR)
                                 │
ORCHESTRATOR layer ── runs as UE commandlet, drives the in-editor pipeline.
  merge_in_editor.py     extract × 3 → diff × 2 → merge3 → apply → auto_arrange → verify × 6
                                 │
                                 ▼
LIBRARY layer ── pure Python (`import unreal` only at call-site for editor-touching ones).
  lib/extract_ir.py      UE BP → IR v4 dict     (one cpp call, json.loads)
  lib/diff_ir.py         IR pair → patch ops    (pure)
  lib/merge3.py          patches × 2 → (merged, conflicts)  (pure, 12 conflict rules)
  lib/apply_patches.py   patches → UE BP        (`_K2NODE_DISPATCH` table)
  lib/auto_arrange.py    overlap shift for new nodes
  lib/verify.py          V1+V2+V3+V4+V6 post-apply verification (V7 primitive available)
  lib/html_diff.py       single-page HTML diff viewer (pure)
                                 │
                                 ▼  (cpp UFUNCTIONs called via `unreal.BPGraphSurgery.*`)
                                 │
NATIVE layer ── UE 5.2 C++ module. Drop into <YourProject>/Source/.
  cpp/Public/BPGraphSurgery.h           UCLASS — primitives + IR dumps (used by lib/)
  cpp/Public/BPGraphSurgeryHelpers.h    UCLASS — Inject*/Replace* macros (NOT used by merge)
  cpp/Private/*.cpp                     implementations
  cpp/BPMergeTool.Build.cs              UE module setup
```

```
SUPPORT  ── not in the runtime path.
  tools/                 Diagnostic helpers (extract / apply / inspect / dump)
  tests/unit/            Mock-unreal unit suite — runs without UE (`python -m unittest discover -s tests/unit`)
  tests/integration/     UE-commandlet scenarios — require UE 5.2 + UBPGraphSurgery (BP synthesized in-editor, no shipped fixtures)
  examples/              Batch manifest example
  docs/ir_spec.md        IR v5 schema — patch ops, conflict reasons, apply ordering
  docs/extending.md      Step-by-step recipes for common contributor tasks
  .github/workflows/     CI (unit suite on Python 3.9–3.12)
```

**Where do I add a new ___?**

| Adding... | Touch (in order) | Recipe |
|---|---|---|
| K2Node class | `cpp/.h` UFUNCTION → `cpp/.cpp` impl + `GetNodeMetaPairs` branch → `lib/apply_patches.py` `_K2NODE_DISPATCH` row → `tests/unit/test_longtail_k2node_skip.py` move to SUPPORTED | [docs/extending.md §A](docs/extending.md#a-add-a-new-k2node-class) |
| Conflict rule | `lib/merge3.py` (loop branch) → `tests/unit/test_merge3.py` | [docs/extending.md §B](docs/extending.md#b-add-a-new-conflict-rule) |
| Patch op | `diff_ir.py` → `merge3.py` (`_key_for`/`_APPLY_ORDER`) → `apply_patches.py` → `verify.py` → cpp helper if needed | [docs/extending.md §C](docs/extending.md#c-add-a-new-patch-op) |
| Entry point (new VCS) | new `bp_merge_<vcs>.py` at root delegating to `bp_merge_files.py` | [docs/extending.md §D](docs/extending.md#d-add-a-new-entry-point-eg-mercurial-workflow) |
| Verify gate | `lib/verify.py` function → `merge_in_editor.py` invoke via `_verify_fail_hard` / `_verify_warn_open` | [docs/extending.md §E](docs/extending.md#e-add-a-new-verify-gate-v8) |
| IR schema field | cpp `DumpAllAsJson` → `extract_ir.py` canonicalize → patch op flow | [docs/extending.md §F](docs/extending.md#f-modify-the-ir-schema-eg-add-a-new-field-to-nodes) |

## IR Spec

See [`docs/ir_spec.md`](docs/ir_spec.md) for the v5 IR — graph structures, patch op types, conflict reasons, GUID-based rename detection, and round-trip semantics.

## Testing

### Unit tests (no UE required)

The pure-Python core (`lib/diff_ir.py`, `lib/merge3.py`, `lib/html_diff.py`) ships with a unit test suite exercising diff/merge/conflict logic against synthetic IR dicts — no Unreal Editor, no `UBPGraphSurgery`, no Perforce.

```bash
python -m unittest discover -s tests/unit -v
```

**Coverage: 103 cases**

| File | Cases | What's verified |
|---|---|---|
| `test_diff_ir.py` | 19 | empty diff, add/remove node, set_pos, pin defaults (string/text/object), connect/disconnect, multi-link `from_idx`, dead-endpoint disconnect suppression, variable add/remove/rename via GUID, widget add + property + slot property, function-graph auto Entry/Result suppression, remove_graph |
| `test_merge3.py` | 18 | dedup of identical changes, disjoint merges, **all 12 conflict rules** (`add_id_collision`, `pos_clash`, `default_clash`, `graph_kind_clash`, `var_type_clash`, `var_rename_clash`, `var_default_clash`, `widget_class_clash`, `widget_prop_clash`, `remove_vs_modify`, `remove_vs_link`, `remove_var_vs_var_use`), rename auto-rewrite of variable refs (cross-side), apply-order monotonicity |
| `test_meta_schemas.py` | 15 | per-K2Node required-key + value-shape validation; raises `UnsupportedOp` on schema violations (missing key, wrong type, empty value, unknown class) |
| `test_p2a_class_settings.py` | 11 | parent class change emits `set_parent_class`; interface add/remove; variable rebind cascade; apply order: `set_parent_class` → `set_node_meta` → `remove_variable`; disconnect → set_node_meta → connect ordering |
| `test_p2b_pin_meta.py` | 7 | `advanced` / `hidden` / `orphaned` / `friendly_name` pin metadata; `set_pin_meta` op; `pin_meta_clash` conflict; no-change produces no patch |
| `test_p2c_guid_match.py` | 6 | GUID-based node identity fallback; same-GUID different-id rewrite; links rewritten alongside nodes; collision with existing id skipped |
| `test_p2z_residual.py` | 3 | same-id `K2Node_CallFunction` function-ref rewrite via `set_node_meta`; connect matcher accepts plain (from, to) match when `from_idx` shifts; clearing `default_object` emits an empty-path patch |
| `test_html_diff.py` | 4 | empty render, patches table, conflict block, variables panel |
| `test_extract_ir.py` | 6 | JSON IR deserialization, link-list canonical sort, empty/zero-guid drop, missing-section defaults, `ir_to_json` round-trip |
| `test_longtail_k2node_skip.py` | 3 | every supported K2Node class dispatches without `UnsupportedOp` (regression sentinel); long-tail unsupported classes (`PromotableOperator`, `MakeArray`, `CreateWidget`, `Timeline`, etc.) hit the soft-skip path and continue without crashing the merge |
| `test_merge3_fixes.py` | 6 | `set_default*` variant key collision (regression sentinel); `sort_patches` apply-order preservation across `resolve_with_policy` splice; `merge_patches` still returns sorted output after the sort refactor |
| `test_p4lock_args.py` | 5 | `--p4-lock` / `--strict-roundtrip` argparse flag parsing (no real P4 invoked); merge lock helper atomicity (O_CREAT\|O_EXCL acquire, owner-PID-validated release) |

### Integration tests (UE 5.2.1 + `UBPGraphSurgery` required)

Run via `UnrealEditor-Cmd.exe <YourProject>.uproject -ExecutePythonScript=tests/<file>.py -nopause -nosplash -unattended`.

**Live-merge verification scenarios:**

| Test | Scenario | Result |
|---|---|---|
| `test_t1_bulk.py` | empty BP + 12 vars + 12 nodes (ours) merged with 12 vars + 12 nodes (theirs, disjoint) | 96 patches, 0 conflicts, V1/V3/uniqueness PASS |
| `test_primitives.py` | one node of 21 of the 22 supported K2Node classes (incl. `K2Node_AssignDelegate`) round-tripped through extract → diff → apply. `K2Node_Knot` has unit-level dispatch coverage in `tests/unit/test_longtail_k2node_skip.py`. | 41 patches, V1+uniqueness PASS |
| `test_e1_3way.py` | 5 real-BP 3-way scenarios | **5/5 PASS** — see breakdown below |

**`test_e1_3way.py` (5/5 PASS):**
- `S1 disjoint` — base/ours/theirs each independently constructed; ours adds 3 K2Node, theirs adds 3 different K2Node → 14 patches, 0 conflicts
- `S2 pos_clash + default_clash` — same node moved + pin default changed differently on each side → 2 conflicts detected, conflicted patches dropped from `merged` (the `(7)` cleanup)
- `S3 remove_vs_modify` — ours removes a node, theirs moves the same node → conflict detected, theirs's `set_pos` not in `merged`
- `S4 rename auto-rewrite` — ours renames variable `A→B`, theirs adds `K2Node_VariableGet(A)` → 0 conflict, theirs's patch has `meta.variable=B`
- `S5 multilink` — same source `then` pin connected to two different sinks across ours/theirs → both connect patches preserved as distinct entries

**Real-world test (production WidgetBlueprint):**

| Test | Asset | Result |
|---|---|---|
| 3-rev merge of a production UMG WidgetBlueprint | 1316-node WidgetBlueprint, 3 different submitted revisions | extract+diff+merge: ✅ (151+243 patches → 248 auto-merged + 27 conflicts, all conflict reasons accurate); apply+save: ✅; result binary UE-loadable: ✅; verify reflected: ⚠️ partial (~46 issues from K2Node classes outside the 22-supported set — see Limitations) |

## Limitations

**Engine / platform:**
- **UE 5.2.1 verified target** — other 5.2.x patch versions (5.2.0, 5.2.2) likely work but not separately tested. UE 5.3+ has API differences and needs cpp adjustments.
- **Windows host verified only** — Linux/Mac UE setups need Build.bat replaced with `mono UnrealBuildTool.exe …`. The Python pipeline itself is OS-agnostic but the cpp build wrapper is not. PRs welcome.
- **`UBPGraphSurgery` cpp module required** — see Requirements + C++ module setup. Not optional.

**Coverage:**
- **Supported K2Node set: 34 classes.** Tier 0/A: `CallFunction`, `IfThenElse`, `CustomEvent`, `Event`, `VariableGet`, `VariableSet`, `DynamicCast`, `GetSubsystem`, `MacroInstance`, `Self`, `MakeStruct`, `BreakStruct`, `CallDelegate`, `AddDelegate`, `RemoveDelegate`, `AssignDelegate`, `ClearDelegate`, `ComponentBoundEvent`, `SwitchEnum`, `SwitchString`, `SwitchInteger`, `Knot`. Long-tail (P1/P2-A): `GetArrayItem`, `PromotableOperator` (math `+ - × ÷`), `FormatText`. CallFunction subclasses (P2-D): `CallArrayFunction`, `CallMaterialParameterCollectionFunction`, `CommutativeAssociativeBinaryOperator`, `CallParentFunction`, `Message`. Other (P2-D + (c)): `ExecutionSequence`, `MakeArray`, `SetFieldsInStruct`, `Select`. **Unsupported (skip+warn on apply)**: `GetJsonField` / `SetJsonField`, `CreateWidget`, `MakeMap`, `MakeSet`, `AssignmentStatement`, `Timeline`, `SpawnActorFromClass`, `EnumLiteral` / `EnumEquality`, `CreateDelegate`, `EnhancedInputAction`, `TemporaryVariable`, `VariableSetRef`, and other K2Node subclasses. Adding support means: cpp `AddNode<X>` UFUNCTION + a branch in `GetNodeMetaPairs` + a row in Python `_K2NODE_DISPATCH` (see [docs/extending.md §A](docs/extending.md#a-add-a-new-k2node-class)).
- **Self-path normalization.** When the IR contains references to the BP itself (`K2Node_CallFunction.function` for BP-internal calls, `K2Node_DynamicCast.target_class`, pin `default_object`, variable `subobject`), the cpp dump emits `"Self"` rather than the BP's full path. Without this, two binary-identical copies of the same BP staged under different paths produce different IRs and the merger sees fictitious patches. Validated by mass-scanning 484 WidgetBlueprints — zero staging-path leakage in IR.
- **Meta validation (P2-B.1).** `lib/meta_schemas.py` enforces required-key + value-shape rules per K2Node class. Wrong-key / wrong-type meta is rejected at the apply layer with an actionable message instead of producing a degenerate cpp node.
- **Pin metadata depth (P2-B.2).** Pins carry `advanced` / `hidden` / `orphaned` / `friendly_name` in IR v5; merged via `set_pin_meta` ops with `pin_meta_clash` conflict.
- **GUID-based node identity fallback (P2-C).** When base and after share a `NodeGuid` under different ids (typical of `EditorAssetLibrary.duplicate_asset` rewrites), the diff layer rewrites the after id to match base before computing changes. Logically-equivalent BPs round-trip with zero patches.
- **Class settings (P2-A) — supported.** Parent class change (`set_parent_class`), implemented interface add/remove (`add_interface` / `remove_interface`), and same-named local-to-inherited variable promotion (`set_node_meta` for `K2Node_VariableGet/Set`). The IR carries a top-level `class_settings` block with `parent_class` and `interfaces`. When a local variable is removed and the parent class declares a `UPROPERTY` of the same name, `RemoveVariableGeneric` auto-rebinds all `VariableGet/Set` nodes to that inherited variable so they survive the cleanup that UE would otherwise perform. Validated on a 1316-node production WidgetBlueprint reparented from `UserWidget` → cpp base class with 46 promoted variables: **49 verify issues → 2** after P2-A + P2-Z. The 2 residual issues are the same-id-different-function limitation (next bullet).
- **Known limitation: same-id node with different bound UFunction.** When base and after both contain a node under the same id but bound to different UFunctions, the merge does NOT auto-rewrite the function reference on the existing node — UE's `SetFromFunction` + `ReconstructNode` does not reliably preserve compile state when the new function has an incompatible signature. Workaround: bring the change in as `add_node` (new id) + `remove_node` on the source side rather than rewriting in place.
- ~~`K2Node_AssignDelegate` known issue~~ — resolved in v0.1.0. The auto-spawn sub-event used to collide on `CustomFunctionName` during apply (leaving a blank id_map entry); `AddNodeCustomEvent` is now idempotent on that collision and returns the existing node's name. `test_primitives.py` covers 21 of the 22 supported classes round-trip; `K2Node_Knot` has unit-level dispatch coverage in `tests/unit/test_longtail_k2node_skip.py`.
- **No support yet for**: user widget BP instance prototype merging, delegate signature graph pin changes, advanced view / collapsed pin visual meta, full macro graph synthesis tests (IR extraction works).

**Behavior:**
- **Round-trip V3 is fail-open by default** — UE normalize / reorder can produce false-positive mismatches; use `--strict-roundtrip` to harden once your project is clean.

## Extension guide — adding a K2Node class

The supported K2Node set is intentionally bounded (34 classes, see Limitations). UE has dozens of K2Node subclasses and projects vary in which ones they need. Rather than chasing the long tail, this package documents the pattern so users add the classes they need.

To add a new K2Node class — say `K2Node_FooBar`:

**1. cpp `BPGraphSurgery.h`** — declare the AddNode UFUNCTION:

```cpp
UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
static FString AddNodeFooBar(UBlueprint* Blueprint, FString GraphName,
                             FString FooBarParam, int32 PosX, int32 PosY);
```

**2. cpp `BPGraphSurgery.cpp`** — implement (use the existing AddNode* functions as templates; common skeleton: `GetGraphByName` → `NewObject<UK2Node_FooBar>(Graph)` → set node-specific properties → `FinalizeNodePlacement` → `MarkBlueprintAsStructurallyModified`):

```cpp
FString UBPGraphSurgery::AddNodeFooBar(UBlueprint* Blueprint, FString GraphName,
                                       FString FooBarParam, int32 PosX, int32 PosY)
{
    UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
    if (!Graph) return FString();
    UK2Node_FooBar* Node = NewObject<UK2Node_FooBar>(Graph);
    Node->SetSomething(FooBarParam);  // class-specific
    FinalizeNodePlacement(Node, PosX, PosY, Graph);
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
    return Node->GetName();
}
```

**3. cpp `GetNodeMetaPairs`** — add a meta extractor so the IR can reconstruct it. The single source of truth lives in the anonymous-namespace helper `GetNodeMetaPairs(UEdGraphNode*, UBlueprint*, TArray<TPair<FString, FString>>&)` in `cpp/Private/BPGraphSurgery.cpp`. Both dump consumers (`DumpAllAsJson` for the canonical JSON IR, `DumpAllGraphsRich` for the human-readable line dump) iterate the same pairs, so adding a class here covers every dump path. Add a branch to the cast cascade:

```cpp
else if (UK2Node_FooBar* FB = Cast<UK2Node_FooBar>(N))
{
    Out.Emplace(TEXT("foobar_param"), FB->GetSomething());
}
```

This becomes the `meta.foobar_param` field on every `K2Node_FooBar` node in the IR. Pick a snake_case key name and stick to it.

> Order matters — keys are emitted in cascade order in line dumps. For multi-key meta, push them in the order you want them to appear (`Out.Emplace("k1", v1); Out.Emplace("k2", v2);`).
> If a class has no meta (like `K2Node_Self`), don't add a branch — the cascade falls through and `Out` stays empty.

> The cpp file is split into two UCLASSes: `UBPGraphSurgery` (in `BPGraphSurgery.h`) holds the merge-pipeline primitives and dumps; `UBPGraphSurgeryHelpers` (in `BPGraphSurgeryHelpers.h`) holds Inject*/Replace*/widget-tree macro helpers that are NOT used by the merge pipeline. Add new K2Node primitives to `UBPGraphSurgery`.

**4. Python `lib/apply_patches.py`** — add a row to the `_K2NODE_DISPATCH` table:

```python
_K2NODE_DISPATCH = {
    # ...
    "K2Node_FooBar": ("add_node_foo_bar", _str_from("foobar_param")),
}
```

The helper closures (`_str_from`, `_name_from`, `_no_meta`, or write your own) tell the dispatcher how to pull args from the patch's `meta` dict.

**5. Rebuild + verify** — drop a `K2Node_FooBar` round-trip case into a script following the `tests/test_primitives.py` pattern, run via `UnrealEditor-Cmd.exe ... -ExecutePythonScript=...`, and check that `verify_patches_reflected` returns 0 issues for the new class.

**Heuristics for picking the meta keys:**
- Single string parameter (path, name) → one key
- Two strings (e.g. component + delegate name) → two keys on the same line
- No parameters needed (e.g. `K2Node_Self`, `K2Node_SwitchString`) → no `meta` line at all; the dispatch case just calls cpp with `(bp, graph, x, y)`
- Auto-spawned sub-nodes (e.g. `K2Node_AssignDelegate` spawns a sub-`K2Node_CustomEvent`) — `AddNodeCustomEvent` is idempotent on `CustomFunctionName` collision (returns the existing node's name instead of erroring), which lets the merge pipeline replay both the parent's add_node and the explicit add_node for the auto-spawn sub-event without name conflicts

If your project needs a class that's commonly useful (e.g. `K2Node_PromotableOperator`, `K2Node_GetArrayItem`, `K2Node_CreateWidget`, `K2Node_MakeMap`, `K2Node_MakeArray`, `K2Node_FormatText`), a PR adding it is welcome.

## Roadmap & AI integration

The tool's design assumes a clean **boundary between deterministic merge and intent-based decisions**:

```
┌─ Tool handles (deterministic, ~80–90%) ─────────┐
│ • IR extract / diff / auto-merge                │
│ • 12 conflict-rule detection                    │
│ • Apply, verify, binary write                   │
└─────────────────┬───────────────────────────────┘
                  │  conflict surfaces ▶
                  ▼
┌─ Human / AI judgment (~10–20%) ─────────────────┐
│ • "ours removed vs theirs modified — whose      │
│   intent wins?"                                 │
│ • "var rename A→B vs A→C — which name fits?"    │
│ • "different defaults — which is the business   │
│   intent?"                                      │
└─────────────────────────────────────────────────┘
```

The tool surfaces conflicts in three formats so any frontend (human, CLI agent, GUI, AI) can resolve them:

| File | Audience | Use |
|---|---|---|
| `_temp_merge/conflicts.json` | machine / LLM | structured per-conflict input — `reason`, `ours` patch, `theirs` patch |
| `_temp_merge/conflicts.md` | human | markdown for PR comments / chat |
| `_temp_merge/diff.html` | human | visual review |
| `_temp_merge/ir_*.json` | machine / LLM | full IR snapshots for broader context |

### Conflict-resolution evolution path

| Stage | Form | Status |
|---|---|---|
| **(current)** | `--resolve abort/ours/theirs` — pick one side for the entire merge | shipped |
| **(1) Per-conflict resolution file** | `--resolve-file conflicts.json` — caller annotates each entry with `"resolution": "ours" \| "theirs" \| "custom"` then re-runs | small CLI flag addition; jq/sed/an LLM can fill the file |
| **(2) Interactive CLI** | one-conflict-at-a-time prompts | medium — separate process from the UE commandlet |
| **(3) Web / GUI review** | patches table with per-row checkboxes, then "apply selected" | larger frontend project |
| **(4) AI-driven resolution** | LLM consumes `conflicts.json` + IR context, emits resolution patches | medium — agent wrapper around stage (1) |
| **(5) Auto-merge patches also reviewable** | even non-conflict patches can be opted out before apply (filter the merged list) | small core change, useful with stage (3) or (4) |

The current architecture already enables (4) without any tool changes — `tools/apply_one.py` accepts a hand-edited patches JSON, so an external agent (e.g. Claude Code) can read `merged.json` + `conflicts.json`, mutate them, and re-apply via the same path. Stage (1) is the smallest win that unblocks per-conflict semi-automated workflows.

### Where AI fits

- **Deterministic auto-merge** is *not* the AI's job — that's mechanical, the tool does it correctly without LLMs (no false confidence, full audit trail in `merged.json`).
- **Conflict resolution** is the AI's natural fit — judging intent, weighing per-side semantics, naming things. The tool delivers the conflicts in LLM-ready JSON; a thin agent wrapper feeds it into a model and writes the resolution back.
- **Auto-merge review** (stage 5) is also a fit — a model can spot "this patch looks like it was machine-merged but probably shouldn't apply" cases that pure rules miss.

This is intentional separation: the merge pipeline is the deterministic kernel, the agent layer is the intent oracle. Don't let either creep into the other's territory — that's where silent bugs and unaudited AI decisions both live.

## Development notes

This package was extracted from a production UE 5.2.1 setup and brought to working OSS form **iteratively**, by running the merge pipeline against synthetic and real BPs and fixing whatever broke. Each issue listed below was found and addressed during this loop:

| # | Symptom in the wild | Fix |
|---|---|---|
| 1 | `EditorAssetLibrary.load_asset` returned `None` for files copied into a fresh swap directory | `merge_in_editor.py` now calls `AssetRegistryHelpers.scan_paths_synchronous(swap_dirs, force_rescan=True)` before load |
| 2 | UE `-unattended` masked the embedded Python's `sys.exit(non-zero)` — host script saw `ret=0` and treated failures as success | Commandlet writes `merge_failed.marker` / `merge_conflicts.marker` on hard failure; host scripts (`bp_merge.py` / `bp_merge_files.py`) re-map `ret` from those markers |
| 3 | After conflict detection, the *other* side's patch (e.g. theirs's `set_pos` for a node ours removed) stayed in `merged` and broke `verify_patches_reflected` | `merge3.py` now tracks `conflicted_keys_o` / `conflicted_keys_t` during conflict detection and filters `merged` at the end |
| 4 | `lib/apply_patches.py` only dispatched 8 K2Node classes — extracting + applying a real BP with macros, structs, delegates, switches, etc. raised `UnsupportedOp` and aborted apply | Expanded `_add_node_dispatch` to 20 classes; cpp `DumpAllGraphsRich` extended with `meta` lines for the new classes (`macro_path`, `struct_path`, `delegate_name`, `enum_path`, etc.) |
| 5 | `apply_patches` raising `UnsupportedOp` for an unknown K2Node class broke whole-merge progress even when the rest of the patches were applicable | Wrapped each op in `try/except UnsupportedOp` — log warning + continue, so unknown classes degrade gracefully (the result misses those nodes, but everything else applies) |
| 6 | `verify_patches_reflected` failures reached `sys.exit(1)` but UE's `-unattended` swallowed it (same as item 2) for verify exit points | Marker writes added at all 6 verify exit points (V1+V4, V3 strict, V2 compile, uniqueness, V6 reload, save_failed) |
| 7 | `EditorAssetLibrary.duplicate_asset` then mutating the duplicated BP did not persist — `set_node_pos`/`set_pin_default`/`connect_pins` calls appeared to succeed but extract_ir read pre-mutation IR | Tests now build base / ours / theirs from scratch using identical `_seed_*` helpers (same cpp call sequence in a fresh BP yields identical node ids) instead of duplicating |
| 8 | `bp_merge.py` failed with `FileNotFoundError: ''` when only `--uproject` was passed (no `UE_PROJECT` env var) | Module-level swap-dir paths can't see argparse results. `bp_merge.py` requires `UE_PROJECT` env var; `bp_merge_files.py` / `bp_merge_git.py` resolve at runtime and accept `--uproject` either way. README now recommends env vars across the board. |
| 9 | After copying `cpp/` into `Source/BPMergeTool/` and editing only `.uproject`, the dll built but never loaded → `AttributeError: 'BPGraphSurgery'` at merge time | The editor target (`<YourProject>Editor.Target.cs`) also needs `"BPMergeTool"` in `ExtraModuleNames`. README setup is now a four-step checklist to make this hard to miss. |

If you hit a behavior that doesn't fit the spec in `docs/ir_spec.md`, treat it as another iteration target — the cpp + Python surface is small enough that adding a missing K2Node case or fixing a dump quirk follows the same pattern as the items above.

## Status

**v0.1.0 — initial OSS release.** See [CHANGELOG.md](CHANGELOG.md).

Battle-tested on production WidgetBlueprints across the synthetic suites (`test_t1_bulk.py`, `test_primitives.py`, `test_e1_3way.py` — covering 12 conflict rules, multi-link fan-out, GUID-rename, and 3-way disjoint/conflict scenarios) plus a real 3-revision merge of a 1316-node production WidgetBlueprint (3 submitted revisions). The merge primitives, conflict rules, and verification gates are stable for the supported K2Node set. The C++ `UBPGraphSurgery` surface is the integration boundary; extending it for additional K2Node classes follows the pattern documented in [Development notes](#development-notes).

## Contributing

PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). The most-wanted contributions are: additional K2Node class support (see Extension guide), UE 5.3+ adaptations, and Linux/Mac build wrapping.

## License

MIT — see [LICENSE](LICENSE). Use freely for any purpose, commercial or otherwise.
