# Changelog

## Unreleased

**(b) Self-path normalization — staging-path independence (mass-scan validated 484 WidgetBlueprints):**
- 5 random WidgetBlueprints + LY_RenderModal in self-merge (base = ours = theirs binary identical) initially produced 22 patches + 22 conflicts on the larger 600KB samples — IR was non-deterministic across staging directories.
- Root cause: 4 IR fields embed the BP's own staging path:
  - `K2Node_CallFunction.meta.function` — BP-internal calls owner = BP's `SKEL_*_C` class.
  - `K2Node_DynamicCast.meta.target_class` — when casting to the BP's own type.
  - pin `default_object` — when default points at BP's GeneratedClass / CDO.
  - variable `subobject` — when the variable's `PinSubCategoryObject` is BP's GeneratedClass / CDO.
- Fix: cpp `GetNodeMetaPairs` + `DumpAllAsJson` (variables + pins) emit `"Self"` instead of the staging path when the referenced object is the BP itself. Mirror sentinel resolution on the apply side: `AddNodeCallFunction` / `AddNodeDynamicCast` / `SetCallFunctionReference` / `SetPinDefaultObject` / `AddNodeFromFunctionByClass` / `ResolvePinType` accept `"Self"` and dereference to `Blueprint->GeneratedClass`.
- Validation: 484 WidgetBlueprints in user environment — IR scan for staging-path leakage drops from 2 hits → **0 hits**. Self-merge of 5 sample BPs (incl. 600KB ones) → 0 patches, 0 conflicts.

**(c) K2Node long-tail expansion: SetFieldsInStruct + Select (32 → 34 classes):**
- New cpp UFUNCTIONs `AddNodeSetFieldsInStruct` (struct_path meta, ReconstructNode for default field pins), `AddNodeSelect`.
- META_SCHEMAS + dispatch + GetNodeMetaPairs entries.
- Test fixture moved Select from LONGTAIL → SUPPORTED.

**P2-Z — same-id different-function rewrite + verify hardening:**
- New cpp UFUNCTION `SetCallFunctionReference` — rewrites a `K2Node_CallFunction` (or subclass) to point at a different `UFunction`. Performs a *full* pin reset (BreakAllPinLinks → Pins.Empty → AllocateDefaultPins → ReconstructNode) so the new function's signature replaces the old without orphaned pins (which would otherwise survive `ReconstructNode`'s name-merge logic and break compile).
- `set_node_meta` op now covers `K2Node_CallFunction` and its subclasses (CallArrayFunction, CallMaterialParameterCollectionFunction, CommutativeAssociativeBinaryOperator, CallParentFunction, Message). diff_ir generates the patch when meta.function changes between same-id nodes.
- `SetPinDefaultObject` cpp helper: empty path now means *clear*, previously a no-op.
- `verify_patches_reflected` connect matcher: accept a same-(from, to) plain match when from_idx differs (covers ReconstructNode shifting fan-out indices).

**P2-D — K2Node coverage expansion (32 classes):**
- New cpp UFUNCTIONs: `AddNodeFromFunctionByClass` (generic CallFunction-variant adder), `AddNodeExecutionSequence`, `AddNodeMakeArray`.
- Dispatch table extended with: `K2Node_CallArrayFunction`, `K2Node_CallMaterialParameterCollectionFunction`, `K2Node_CommutativeAssociativeBinaryOperator`, `K2Node_CallParentFunction`, `K2Node_Message`, `K2Node_ExecutionSequence`, `K2Node_MakeArray`.
- Frequency baseline (461 BPs scanned in a production project): top remaining unsupported classes are `K2Node_SetFieldsInStruct`, `K2Node_GetJsonField` / `SetJsonField`, `K2Node_AssignmentStatement`, `K2Node_Select`, `K2Node_EnumLiteral` / `EnumEquality`, `K2Node_CreateDelegate`, `K2Node_VariableSetRef`, `K2Node_TemporaryVariable`, `K2Node_EnhancedInputAction` (all soft-skip + warn).

**P2-C — GUID-based node identity fallback:**
- diff_ir pre-pass: when base and after share a `NodeGuid` under different node ids, the after id is rewritten to match base before computing changes. Logically-equivalent BPs (e.g. originals vs `EditorAssetLibrary.duplicate_asset` copies) round-trip with zero patches.

**P2-B — schema bump features:**
- **P2-B.1 META_SCHEMAS validator** — new module `lib/meta_schemas.py`. Per-K2Node-class required-key + value-shape rules. apply_patches calls `validate_meta()` before each `add_node` / `set_node_meta` dispatch, raising `UnsupportedOp` (caught by the soft-skip path) on schema violations. Catches typos like `meta={"variabel": "X"}` cleanly instead of relying on cpp-side silent failures.
- **P2-B.2 pin metadata depth** — IR pins carry `advanced` / `hidden` / `orphaned` / `friendly_name` (emitted only when non-default). New op `set_pin_meta` (with `pin_meta_clash` conflict). New cpp UFUNCTION `SetPinMeta` (sentinel-arg API: -1 = leave-alone, 0/1 = explicit set; FriendlyName="" = no-op).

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
