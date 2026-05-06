# Contributing to bp-merge

Thanks for considering a PR. The package's healthy boundary is small: the merge kernel (cpp + Python) does deterministic work; everything else (extra K2Node coverage, host integration, AI assistance) lives outside or on top.

> **First time extending? Read [`docs/extending.md`](docs/extending.md).** It has step-by-step recipes for the 6 most common contributor tasks (new K2Node class / conflict rule / patch op / entry point / verify gate / IR schema field) — touchpoint lists, code skeletons, and the test sentinels that catch regressions.

## Before opening a PR

1. **Run the unit suite** — `python -m unittest discover -s tests/unit`. All 61 cases must pass. If your change is to `lib/diff_ir.py`, `lib/merge3.py`, `lib/extract_ir.py`, or `lib/html_diff.py`, add a unit test that fails before your change and passes after.
2. **For cpp changes**, build at least once against UE 5.2.1. Note the build command + UE version in the PR description.
3. **For new K2Node classes**, follow [docs/extending.md §A](docs/extending.md#a-add-a-new-k2node-class) and include a round-trip case in `tests/test_primitives.py`. If the new node auto-spawns sub-nodes (like `K2Node_AssignDelegate`), the corresponding `AddNode*` cpp helper must handle `CustomFunctionName` / identity collisions idempotently (mirror the `AddNodeCustomEvent` pattern — return the existing node's name instead of erroring).
4. **For VCS workflow changes**, consider whether `bp_merge_files.py` (VCS-agnostic core) should also benefit. Most things should land there first, then the P4 and git wrappers thread through. See [docs/extending.md §D](docs/extending.md#d-add-a-new-entry-point-eg-mercurial-workflow).

## Most-wanted contributions

In rough priority order:

1. **Additional K2Node class support** — `K2Node_PromotableOperator`, `K2Node_GetArrayItem`, `K2Node_CreateWidget`, `K2Node_MakeMap`, `K2Node_MakeArray`, `K2Node_FormatText`, `K2Node_Timeline`, `K2Node_SpawnActorFromClass`, etc. Each follows the same 5-step pattern in the Extension guide.
2. **More auto-spawn-aware K2Node helpers** — the `AddNodeCustomEvent` idempotent-collision pattern handles `K2Node_AssignDelegate`'s sub-event correctly. Other K2Nodes that auto-spawn (`K2Node_Timeline`, `K2Node_Composite`, etc.) likely need a similar pattern when added.
3. **UE 5.3+ adaptations** — verify which cpp/Python calls drift, document the deltas, and gate behind version detection where reasonable.
4. **Linux/Mac build wrapping** — replace `Build.bat` with the platform's `mono UnrealBuildTool.exe …` invocation; ideally a single `tools/build.sh` that detects the host. The Python pipeline itself is OS-agnostic.
5. **`--resolve-file conflicts.json`** — per-conflict resolution from a JSON file (see Roadmap stage 1). This is a small CLI flag plus a parse loop in `merge_in_editor.py`.
6. **Integration test fixtures** — synthetic Blueprint pairs that can be loaded into a UE project to round-trip through extract → diff → merge → apply → verify. Currently the integration tests assume a project; small reusable fixture BPs would let contributors validate without building a project from scratch.

## What's out of scope

- **AI-driven conflict resolution inside the package itself.** That's a separate agent layer that consumes `conflicts.json`. The merge kernel stays deterministic — see Roadmap.
- **Replacing the IR with something else.** The IR contract is documented in `docs/ir_spec.md` and threaded through every layer. Changes there need to thread through cpp dump, Python diff/apply/verify, and unit tests.
- **Bypassing verify gates.** If a verify rule produces false positives in your project, the right fix is either tightening the rule (PR welcome) or *omitting* `--strict-roundtrip` (V3 then runs in fail-open warning mode). Don't disable the gates in your fork without flagging the assumption.

## Code style

- **Python**: PEP-8-ish, 4-space indent, no LLMs in the merge logic. Comments only when they explain *why* (constraints, prior incidents, non-obvious invariants), not *what*.
- **C++**: matches UE's conventions (`UCLASS()`, `UFUNCTION()`, `FString`, etc.). Match the surrounding file's style.
- **Tests**: follow the patterns in `tests/test_t1_bulk.py` (synthetic) or `tests/test_e1_3way.py` (3-way scenarios). Add a docstring at the top explaining what the case verifies + expected outcome.

## Reporting bugs

Open an issue with:
1. UE version (5.2.1, 5.3, etc.).
2. Host OS + shell.
3. Entry script used (`bp_merge.py` / `bp_merge_files.py` / `bp_merge_git.py`) + flags.
4. The contents of `_temp_merge/merge_failed.marker` if present (it points at the failing stage).
5. Last 30 lines of `_temp_merge/bp_merge.log`.

## License

By contributing you agree your contributions are released under the same MIT license as the rest of the repo. See [LICENSE](LICENSE).
