# Changelog

## Unreleased

**P2-A — class settings + variable rebind cascade:**
- IR bumped to **v5**. New top-level `class_settings` block: `{parent_class, interfaces[]}`. Auto-upgrade for v4 inputs via `lib.extract_ir.upgrade_ir_v4_to_v5`.
- New patch ops: `set_parent_class`, `add_interface`, `remove_interface`, `set_node_meta` (currently variable rebind for `K2Node_VariableGet/Set`).
- New conflict rules: `parent_class_clash`, `node_meta_clash` (14 total).
- New cpp UFUNCTIONs: `DumpClassSettings`, `SetBlueprintParentClass`, `AddBlueprintInterface`, `RemoveBlueprintInterface`, `SetVariableNodeReference`.
- `RemoveVariableGeneric` now auto-rebinds `VariableGet/Set` nodes to a same-named inherited `UPROPERTY` (if any) before removing the local variable, preserving the nodes through cleanup that UE would otherwise perform.
- Apply order extended: `add_variable → set_parent_class → add_interface → remove_interface → add_graph → add_widget → add_node → set_pos → set_default* → set_variable_default → widget_set → disconnect → set_node_meta → connect → remove_node → ... → remove_variable`.
- Extends K2Node coverage to **25 classes** (`GetArrayItem`, `PromotableOperator`, `FormatText` added).
- Real-world impact: 1316-node production WidgetBlueprint reparented from `/Script/UMG.UserWidget` to a cpp base class with 46 promoted variables — verify issues drop from **49 → 5** (remaining 5 are unrelated `set_default_object` self-pin and multi-link `from_idx` swap, tracked separately as P2-Z).

## v0.1.0 — 2026-05-06 (initial OSS release)

First public release, extracted and sanitized from a production UE 5.2.1 setup.

**Merge kernel:**
- Deterministic IR-based 3-way merge of `.uasset` Blueprints (no LLMs in the merge path).
- IR v4 — multi-graph (function / ubergraph / delegate / macro), variables (with VarGuid), widgets (UMG with slot properties).
- 12 conflict rules: `add_id_collision`, `pos_clash`, `default_clash`, `graph_kind_clash`, `var_type_clash`, `var_rename_clash`, `var_default_clash`, `widget_class_clash`, `widget_prop_clash`, `remove_vs_modify`, `remove_vs_link`, `remove_var_vs_var_use`.
- GUID-based variable rename detection with cross-side patch rewriting.
- Multi-link `from_idx` preservation (execution order across multiple to-pins from the same from-pin).
- Conflict-cleanup pass — patches that became conflicts are dropped from `merged` so apply can't reference them.
- Auto-arrange — overlap shifting for newly added nodes.
- HTML diff viewer — single-page summary of patches, conflicts, variables, graphs.

**IR pipeline:**
- cpp `DumpAllAsJson` UFUNCTION emits the entire IR v4 (graphs + variables + widgets) as a single JSON document; Python `lib/extract_ir.py` deserializes via `json.loads` — no regex parsing.
- Adding a new K2Node meta is a single `MetaObj->SetStringField(...)` call cpp-side plus one row in the `_K2NODE_DISPATCH` dict Python-side.
- Line-based dumps (`DumpAllGraphsRich` etc.) remain in cpp for human/debugging consumption.

**Apply dispatch:**
- Table-driven `_K2NODE_DISPATCH` in `lib/apply_patches.py`. 22 supported K2Node classes covered as a single dict; helper closures (`_str_from`, `_name_from`, `_no_meta`, `_meta_call_function`, `_meta_component_bound_event`) handle the common meta shapes.

**Verify suite (auto-run after every merge):**
- V1: every applied patch is reflected in the result IR (1:1 match).
- V2: result BP compiles without errors.
- V3: round-trip equivalence — `diff(base, result) == applied_patches` (fail-open by default; `--strict-roundtrip` makes it hard-fail).
- V4: pin / link consistency.
- V6: reload sanity — saved `.uasset` is readable.
- Plus uniqueness (graph / node / variable names — hard-fail) and external-asset dependency check (fail-open warning).
- V7 (`verify_idempotent`) is exposed as a primitive in `lib/verify.py` for callers that want to validate idempotency manually; not wired into the auto-pipeline (re-applying mutates BP state which complicates failure handling). `apply_patches` itself is idempotent by construction (explicit pre-snapshot skip on `add_*`).

**Entry points:**
- `bp_merge.py` — Perforce workflow with depot path + two CLs (auto base detection via `p4 describe -S`).
- `bp_merge_files.py` — VCS-agnostic, takes three `.uasset` paths.
- `bp_merge_git.py` — git workflow (`git merge-base` extraction). Supports `--driver-mode` for use as a `merge.driver`.

**K2Node coverage:** 22 classes — `CallFunction`, `IfThenElse`, `CustomEvent`, `Event`, `VariableGet`, `VariableSet`, `DynamicCast`, `GetSubsystem`, `MacroInstance`, `Self`, `MakeStruct`, `BreakStruct`, `CallDelegate`, `AddDelegate`, `RemoveDelegate`, `AssignDelegate`, `ClearDelegate`, `ComponentBoundEvent`, `SwitchEnum`, `SwitchString`, `SwitchInteger`, `Knot`. All 22 round-trip cleanly; the previously-flaky `K2Node_AssignDelegate` was fixed by making `AddNodeCustomEvent` idempotent on `CustomFunctionName` collision (the AssignDelegate's auto-spawn sub-event would otherwise collide with the explicit add_node patch for the same sub-event during apply, leaving a blank id_map entry).

**Tests:**
- Unit suite: 61/61 PASS — `test_diff_ir.py` (19), `test_merge3.py` (18), `test_html_diff.py` (4), `test_extract_ir.py` (6: JSON deserialization + canonicalization), `test_longtail_k2node_skip.py` (3: dispatch regression sentinel + long-tail soft-skip), `test_merge3_fixes.py` (6: `set_default*` variant key + apply-order sort regression sentinels), `test_p4lock_args.py` (5: argparse + lock helper atomicity).
- Synthetic integration: `test_t1_bulk` (96 patches, V1/V3/uniqueness), `test_primitives` (21 of 22 K2Node round-trip — `Knot` covered at unit level instead), `test_e1_3way` (5/5 — disjoint, pos/default clash, remove vs modify, rename auto-rewrite, multi-link).
- Real-world: 3-revision merge of a 1316-node production WidgetBlueprint; auto-merge of two shelved CLs (47 patches, V1+V2+V3+V6 PASS, result binary UE-loadable).

**CI:**
- `.github/workflows/test.yml` runs the unit suite on Python 3.9 / 3.10 / 3.11 / 3.12 against every push and PR. Validates `pyproject.toml` and `examples/manifest.json` parse.

**Failure handling:**
- `merge_failed.marker` / `merge_conflicts.marker` files written by the commandlet on hard failure / conflicts. Host scripts re-derive the real exit code (works around UE `-unattended` swallowing `sys.exit(non-zero)`).
- AssetRegistry rescan of swap directories before `load_asset` (handles cold-start cases).
- `bp_merge.py` workspace backup + auto-rollback on apply failure.
- PID-based merge lock (`merge.lock`) prevents concurrent runs from racing.

**Known limitations:**
- UE 5.2.1 verified target; 5.3+ untested and likely needs cpp adjustments.
- Windows host verified only; Linux/Mac needs Build.bat replaced with `mono UnrealBuildTool.exe …`.
- 22 K2Node classes covered; long tail (`PromotableOperator`, `GetArrayItem`, `CreateWidget`, `MakeMap`, `MakeArray`, `FormatText`, `Timeline`, `SpawnActorFromClass`, etc.) skipped+warned during apply. Adding more follows the [Extension guide](README.md#extension-guide--adding-a-k2node-class).
- ~~`K2Node_AssignDelegate` cpp empty-name dump issue~~ — fixed in v0.1.0 (idempotent `AddNodeCustomEvent` on `CustomFunctionName` collision).

See [README.md](README.md#development-notes) for the trial-and-error log of fixes that shaped this release.
