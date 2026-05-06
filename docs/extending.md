# Extending bp-merge

Concrete checklists for the most common contributor tasks. Each scenario lists every
file you need to touch, in the order to touch them, with code skeletons and the test
sentinel that catches regressions.

**Verification at minimum**: the unit suite (`python -m unittest discover -s tests/unit`) must pass.
**Recommended for K2Node / IR / verify changes**: also run the relevant integration test under
`tests/` against a UE project (`tests/test_primitives.py` covers K2Node round-trip;
`tests/test_e1_3way.py` covers conflict scenarios; `tests/test_t1_bulk.py` covers bulk diff).

---

## A. Add a new K2Node class

**Touchpoints (4 files):**

1. `cpp/Public/BPGraphSurgery.h` — declare the UFUNCTION primitive
2. `cpp/Private/BPGraphSurgery.cpp` — implement + add meta extractor branch in `GetNodeMetaPairs`
3. `lib/apply_patches.py` — add a row to `_K2NODE_DISPATCH`
4. `tests/unit/test_longtail_k2node_skip.py` — move the class from `LONGTAIL_CLASSES` to `SUPPORTED_CLASSES`

**Skeleton:**

```cpp
// cpp/Public/BPGraphSurgery.h — among the AddNode* primitives
UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
static FString AddNodeFooBar(UBlueprint* Blueprint, FString GraphName,
                             FString FooBarParam, int32 PosX, int32 PosY);
```

```cpp
// cpp/Private/BPGraphSurgery.cpp — implementation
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

// cpp/Private/BPGraphSurgery.cpp — inside GetNodeMetaPairs (the cast cascade)
else if (UK2Node_FooBar* FB = Cast<UK2Node_FooBar>(N))
{
    Out.Emplace(TEXT("foobar_param"), FB->GetSomething());
}
```

```python
# lib/apply_patches.py
_K2NODE_DISPATCH = {
    # ...
    "K2Node_FooBar": ("add_node_foo_bar", _str_from("foobar_param")),
}
```

```python
# tests/unit/test_longtail_k2node_skip.py
SUPPORTED_CLASSES = [
    # ...
    ("K2Node_FooBar", {"foobar_param": "/Script/Engine.SomeClass"}),
]
# (and remove the same entry from LONGTAIL_CLASSES if it was there)
```

**What's enforced:**
- `_K2NODE_DISPATCH` lookup raises `UnsupportedOp` if a class is missing → `apply_patches` catches and soft-skips, but the regression test fails loudly.
- `tests/unit/test_longtail_k2node_skip.py:test_supported_classes_dispatch_without_unsupported` fails if the dispatch doesn't accept your placeholder meta.

**Common gotchas:**
- Forgot the `#include "K2Node_FooBar.h"` at the top of `BPGraphSurgery.cpp` → compile error, easy to fix.
- Helper closure (`_str_from`, `_name_from`, `_no_meta`) chosen wrong → arity mismatch when calling the cpp helper. If your helper takes `(struct_path: FString, FName name)`, write a custom args_fn returning `(meta.get("struct_path", ""), unreal.Name(meta.get("name", "")))`.
- For nodes that auto-spawn sub-nodes (like `K2Node_AssignDelegate`'s sub-CustomEvent): the `AddNodeCustomEvent` idempotent-collision pattern handles it. If your node spawns a different sub-node class, copy that pattern into the corresponding `AddNodeX` cpp.

---

## B. Add a new conflict rule

**Touchpoints (2 files):**

1. `lib/merge3.py` — add a branch in the `for k in common_keys` loop OR a new cross-side detection block
2. `tests/unit/test_merge3.py` — add a test case verifying the rule fires on a synthetic patch pair

**Skeleton (same-key clash, e.g. both sides set the same widget property):**

```python
# lib/merge3.py — inside `for k in common_keys:` loop
if op == "your_new_op":
    if _patch_value(po) == _patch_value(pt):
        merged.append(po)  # dedup
    else:
        conflicts.append({"reason": "your_clash_name", "key": k, "ours": po, "theirs": pt})
    continue
```

**Skeleton (cross-side semantic conflict, e.g. one side removes X, other uses X):**

```python
# lib/merge3.py — in the cross-side detection section, after C3/C4
for p in patches_t:
    if p["op"] == "your_op_that_uses_X" and (p.get("graph"), p["X_ref"]) in removed_o:
        conflicts.append({
            "reason": "remove_X_vs_use",
            "ours": {"op": "remove_X", ...},
            "theirs": p,
        })
        conflicted_keys_t.add(_key_for(p))  # IMPORTANT: prevents the patch from applying
```

**Critical contract:** if your new rule fires a conflict on a patch that was in `merged` (e.g. theirs's `set_pos` conflicts with ours's `remove_node`), you MUST add its `_key_for` to `conflicted_keys_o` or `conflicted_keys_t`. Otherwise the cleanup pass at the end of `merge_patches` won't drop it from `merged`, and apply will reference a node the other side already removed.

**Test sentinel:**
```python
# tests/unit/test_merge3.py — copy the pattern from test_pos_clash etc.
def test_your_clash(self):
    po = [_set_default("EventGraph", "N1", "p", "ours_value")]
    pt = [_set_default("EventGraph", "N1", "p", "theirs_value")]
    merged, conflicts = merge_patches(po, pt)
    self.assertEqual(len(conflicts), 1)
    self.assertTrue(conflicts[0]["reason"].startswith("your_clash_name"))
```

Update `docs/ir_spec.md` "Conflict reasons" table too.

---

## C. Add a new patch op

**Touchpoints (5 files + docs):**

1. `lib/diff_ir.py` — emit the op when scanning for added/changed state
2. `lib/merge3.py` — `_key_for` (always), `_patch_value` (if the op can clash), `_APPLY_ORDER` (always)
3. `lib/apply_patches.py` — `_apply_one` branch
4. `lib/verify.py` — `verify_patches_reflected` branch + `_canonicalize_patch` if the patch has node ids that need masking
5. `cpp/Public/BPGraphSurgery.h` + `.cpp` — primitive UFUNCTION (only if the op needs an engine-API call)
6. `docs/ir_spec.md` — Patch ops table + Apply order rank table

**Critical contract:**
- `_key_for` raises `KeyError` for unknown ops — this is your safety net. If you forget to add the op there, every test crashes loudly. **Don't catch this error.**
- `_APPLY_ORDER` falls through to rank 99 for unknown ops — silent failure mode. Always add your op to the order dict, even if rank doesn't matter.

**Skeleton:**

```python
# lib/diff_ir.py
patches.append({"op": "set_pin_visibility", "graph": graph_name,
                "id": nid, "pin": pname, "visible": False})

# lib/merge3.py: _key_for
if op == "set_pin_visibility":
    return ("set_pin_visibility", g, p["id"], p["pin"])
# _patch_value (only if the value can clash)
if op == "set_pin_visibility":
    return ("v", bool(p["visible"]))
# _APPLY_ORDER
"set_pin_visibility": 5,  # near other set_* ops

# lib/apply_patches.py: _apply_one
if op == "set_pin_visibility":
    S.set_pin_visibility(bp, graph, _resolve(id_map, graph, p["id"]),
                         unreal.Name(p["pin"]), bool(p["visible"]))
    return

# lib/verify.py: verify_patches_reflected
if p["op"] == "set_pin_visibility":
    pin = result_ir["graphs"].get(p["graph"], {}).get("nodes", {}).get(
        _resolve(p["graph"], p["id"]), {}).get("pins", {}).get(p["pin"])
    if pin and pin.get("visible") != p["visible"]:
        issues.append(f"#{i} set_pin_visibility: ...")
```

---

## D. Add a new entry point (e.g. mercurial workflow)

**Touchpoints (1 file):**

1. New `bp_merge_hg.py` (or whatever name) at repo root

The contract: extract three `.uasset` files (base/ours/theirs) somewhere on disk, then
delegate to the VCS-agnostic core. Look at `bp_merge_git.py` — it does `git show <ref>:<path>`
to extract three temp files, then runs the same merge_in_editor pipeline.

The cleanest pattern is to **shell out to `bp_merge_files.py`** with the three extracted
paths. That way, all the swap-dir / commandlet-launch / marker-file plumbing stays in one
place.

```python
# bp_merge_hg.py — sketch
import subprocess, sys, tempfile, os

def hg_show(rev, path, out_path):
    subprocess.run(["hg", "cat", "-r", rev, path], stdout=open(out_path, "wb"), check=True)

def main():
    # ... argparse: file_path, base_rev, ours_rev, theirs_rev, --uproject, --out ...
    tmp = tempfile.mkdtemp(prefix="bp_merge_hg_")
    try:
        base_path = os.path.join(tmp, "base.uasset")
        ours_path = os.path.join(tmp, "ours.uasset")
        theirs_path = os.path.join(tmp, "theirs.uasset")
        hg_show(args.base_rev, args.file_path, base_path)
        hg_show(args.ours_rev, args.file_path, ours_path)
        hg_show(args.theirs_rev, args.file_path, theirs_path)

        result = subprocess.run([sys.executable, "bp_merge_files.py",
                                 "--base", base_path, "--ours", ours_path, "--theirs", theirs_path,
                                 "--uproject", args.uproject, "--out", args.out or args.file_path])
        sys.exit(result.returncode)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
```

Add a `[project.scripts]` entry to `pyproject.toml` so users get a `bp-merge-hg` command.

---

## E. Add a new verify gate (V8)

**Touchpoints (2 files):**

1. `lib/verify.py` — gate function
2. `merge_in_editor.py` — invoke after the existing gates

**Skeleton:**

```python
# lib/verify.py
def verify_v8_my_check(blueprint):
    """V8: <one-line description of what this checks and why>.

    Returns: list of issues (empty list = OK).
    """
    issues = []
    # ... your check ...
    return issues
```

```python
# merge_in_editor.py — after V6 reload, before result IR write
v8_issues = verify_v8_my_check(base_bp)
if v8_issues:
    _verify_fail_hard(out_dir, "V8 my_check", "v8_my_check", v8_issues)
unreal.log("[verify] V8 my_check OK")
```

For fail-open warning gates instead of hard-fail, use `_verify_warn_open(name, issues)`.

If your gate has a strict-mode env var like V3 (default warn, opt-in hard-fail), copy V3's
inline pattern at `merge_in_editor.py:391-401` rather than forcing it through the helpers.

Update README:255 "Failure handling" table + CHANGELOG.

---

## F. Modify the IR schema (e.g. add a new field to nodes)

**Touchpoints (5+ files + tests + docs):**

1. `cpp/Private/BPGraphSurgery.cpp` `DumpAllAsJson` — emit the new field
2. `lib/extract_ir.py` — canonicalize (e.g. drop empty values, type-coerce)
3. `lib/diff_ir.py` — detect changes in the new field, emit the right patch op
4. `lib/merge3.py`, `lib/apply_patches.py`, `lib/verify.py` — handle the new patch op (see scenario C)
5. `docs/ir_spec.md` — update the schema description
6. Bump the IR `version` integer in cpp + extract_ir defaults + ir_spec.md (if backwards-incompat)

**Backwards-compat strategy** (if not bumping major):
- New fields should be optional in the schema
- `extract_ir.py` should `setdefault` missing keys
- Existing tests should still pass with the new field absent

---

## Where do I add file-local cpp helpers?

If a helper is used only by primitives (`AddNode*`, `Connect`, `SetPin*`, etc.), put it in
the anonymous namespace at the top of `BPGraphSurgery.cpp` (alongside `DumpEscape`,
`GetGraphByName`, `FinalizeNodePlacement`).

If a helper is used only by the macro `Inject*`/`Replace*` set, put it in the anonymous
namespace at the top of `BPGraphSurgeryHelpers.cpp` (alongside `CreateOnClickedBoundEvent`,
`PlaceCallFunction`).

If a helper would be needed by both, prefer duplicating it in both files over creating
a shared internal header — the helpers are small (~30 lines each) and the two cpp files
are intentionally independent.

---

## What's the stable public API?

**Stable (called from `lib/`, contract-bound):**
- `UBPGraphSurgery::DumpAllAsJson` — canonical IR producer
- `UBPGraphSurgery::AddNode*` (22 K2Node primitives) + `ConnectPins`/`DisconnectPins`/`SetPin*`/`RemoveNode`/`SetNodePos`
- `UBPGraphSurgery::AddVariableTyped*`/`RemoveVariableGeneric`/`SetVariableDefault`/`RenameVariable`
- `UBPGraphSurgery::AddFunctionGraph`/`RemoveFunctionGraph`/`AddMacroGraph`/`RemoveMacroGraph`/`AddEventDispatcher`/`RemoveEventDispatcher`
- `UBPGraphSurgery::AddWidget`/`RemoveWidget`/`SetWidgetProperty`/`SetWidgetSlotProperty`
- `UBPGraphSurgery::DumpAllGraphsRich`/`DumpBlueprintVariables`/`DumpWidgetProperties` — load-bearing for `verify_uniqueness` (line dumps preserve duplicates the JSON dict drops)

**Diagnostic (called from `tools/inspect_one.py`, not the merge pipeline):**
- `UBPGraphSurgery::DumpWidgetHierarchy` / `DumpPinAudit`

**Macros (separate UCLASS, not used by merge):**
- `UBPGraphSurgeryHelpers::*` — Inject*/Replace*/widget-tree manipulation. For one-off graph synthesis or migration.

If you remove or rename anything in the Stable group, expect the merge pipeline (and external
consumers) to break. Diagnostic and Macro groups have looser contracts.
