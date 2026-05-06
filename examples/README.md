# Examples

Reference material for batch-mode merging.

## Batch manifest contract

`bp_merge.py --batch <manifest>` reads a JSON array of items. Each item has:

| Field | Type | Required | Notes |
|---|---|---|---|
| `base` | UE asset path (no `.uasset`) | yes | The merge ancestor — typically the file already in your workspace before changes. |
| `ours` | UE asset path | yes | Your side of the merge. |
| `theirs` | UE asset path | yes | The other side. |
| `policy` | `"abort" \| "ours" \| "theirs"` | no | Per-item override of `--resolve` (default `abort`). |

**Important — `bp_merge.py --batch` does NOT extract the file contents itself.** It expects
the caller (your shell script, CI driver, etc.) to have already staged each item's three
versions into the manifest's `base/ours/theirs` paths. Typical staging strategies:

- **P4**: `p4 print -o /Game/_BPMerge/_swap_b/MyBP.uasset @=<CL>` for ours/theirs, base from
  the workspace #have revision.
- **git**: `git show <ref>:Content/.../MyBP.uasset > /Game/_BPMerge/_swap_b/MyBP.uasset`.
- **Manual**: copy three versions of the asset into separate `_swap_*` dirs by hand.

The single-file entries (`bp_merge_files.py`, `bp_merge_git.py`) handle staging for you.
Use `--batch` only when you need to amortize one UE boot over many merges and you have
your own staging logic.

## Example manifest

See [`manifest.json`](manifest.json) — two items with placeholder paths. **Edit the paths
to point at your project's real assets before running.**

Run:

```bash
python3 bp_merge.py --batch examples/manifest.json --uproject /path/to/Your.uproject
```

## Synthetic fixtures

Synthetic BP fixtures used by the integration test suite live in your project's
`Content/_BPMerge/` directory at runtime. The tests in `tests/` create / mutate /
verify these via the in-editor Python commandlet — they're not shipped as files in
this repo because `.uasset` is binary and not diff-friendly.
