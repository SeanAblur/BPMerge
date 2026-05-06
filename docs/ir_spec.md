# BP Graph IR — v5

> Serializes a Blueprint asset into deterministic JSON. The unit of diff / merge / apply.
> v5 = multi-graph + variables + widgets + GUID-based rename detection + class settings (parent class + interfaces).

## Scope

Supported:
- All graph kinds: function / ubergraph / delegate signature / macro
- Node classes (25): `K2Node_CallFunction` / `IfThenElse` / `CustomEvent` / `Event` /
  `VariableGet` / `VariableSet` / `DynamicCast` / `GetSubsystem` /
  `MacroInstance` / `Self` / `MakeStruct` / `BreakStruct` /
  `CallDelegate` / `AddDelegate` / `RemoveDelegate` / `AssignDelegate` / `ClearDelegate` /
  `ComponentBoundEvent` / `SwitchEnum` / `SwitchString` / `SwitchInteger` / `Knot` /
  `GetArrayItem` / `PromotableOperator` / `FormatText`
- Variables: add / remove / set_default / **rename (VarGuid-based)** / **rebind to inherited** (P2-A)
- UMG widgets: add / remove / property / slot property
- Class settings (P2-A): parent class change, implemented interface add/remove
- Pins: default value (string/text/object), connections (including determinism for multi-link fan-out)

Not supported (backlog):
- Prototype merge of user widget BP instances
- Pin changes inside a delegate signature graph
- Visual meta such as a node's advanced view / collapsed pins
- Synthetic tests for macro graphs (IR extraction works)

## Top-level structure

```
{
  "version": 5,
  "class_settings": {                              // P2-A
    "parent_class": "/Script/UMG.UserWidget",      // engine class or "/Game/.../X.X_C" BP-generated class
    "interfaces":   ["/Game/.../I.I_C", ...]
  },
  "graphs": { <graph_name>: <Graph>, ... },
  "variables": { <var_name>: <Variable>, ... },
  "widgets": { <widget_name>: <Widget>, ... }   // WidgetBlueprint only
}
```

A v4 IR loaded from disk is auto-upgraded to v5 by inserting an empty
`class_settings` block; see `lib.extract_ir.upgrade_ir_v4_to_v5`.

`<graph_name>` is the UE graph display name (e.g., "EventGraph", "PrintHello").

## Graph

```
{
  "kind": "function" | "ubergraph" | "delegate" | "macro",
  "nodes": { <node_id>: <Node>, ... },
  "links": [ <Link>, ... ]
}
```

`node_id` is unique within the same graph. `node_id` may collide across different graphs (they are isolated).

## Node

```
{
  "class": "K2Node_<Class>",
  "pos": [x, y],            // Visual only. Logic-irrelevant.
  "guid": "ABCD..."         // NodeGuid (32 hex). Used for identity tracking such as variable rename.
  "meta": { ... },           // class-specific. See table below.
  "pins": { <pin_name>: <Pin>, ... }
}
```

### Meta by class

| class | meta keys |
|---|---|
| `K2Node_CallFunction` | `function`: format like "/Script/Engine.KismetSystemLibrary.PrintString" |
| `K2Node_IfThenElse` | (none) |
| `K2Node_CustomEvent` | `event_name`: FName |
| `K2Node_Event` | `event_func`: FName, `parent_class`: path |
| `K2Node_VariableGet` / `Set` | `variable`: FName, `op`: "get" \| "set" |
| `K2Node_DynamicCast` | `target_class`: path |
| `K2Node_GetSubsystem` | `subsystem_class`: path |
| `K2Node_MacroInstance` | `macro_path`: `<bp_path>:<macro_name>` (cross-BP) or `:<macro_name>` (self) |
| `K2Node_Self` | (none) |
| `K2Node_MakeStruct` / `BreakStruct` | `struct_path`: path (e.g. "/Script/CoreUObject.Vector") |
| `K2Node_CallDelegate` / `AddDelegate` / `RemoveDelegate` / `AssignDelegate` / `ClearDelegate` | `delegate_name`: FName |
| `K2Node_ComponentBoundEvent` | `component_name`: FName, `delegate_name`: FName |
| `K2Node_SwitchEnum` | `enum_path`: path (e.g. "/Script/Engine.ETouchType") |
| `K2Node_SwitchString` / `SwitchInteger` | (none) |
| `K2Node_Knot` | (none) — wire reroute. Pin names are `InputPin` (sink) and `OutputPin` (source) |

## Pin

```
{
  "dir": 0 | 1,                     // 0 = input (sink), 1 = output (source).
                                    //   Mirrors UE's EEdGraphPinDirection enum.
  "default": "<string>",            // Default serialized as string. Empty string means unset.
  "default_text": "<string>",       // FText pins only (optional; omitted if empty)
  "default_object": "/Game/..."     // Object reference pins only (optional; omitted if null)
}
```

## Link

```
{
  "from": [<node_id>, <pin_name>],
  "from_idx": <int>,                // Link index within the same from-pin.
                                    // Guarantees determinism of multi-link fan-out.
  "to": [<node_id>, <pin_name>]
}
```

`from_idx` is critical: a UE output pin can connect to multiple inputs. Links from the same from-pin have an execution order. Ignoring this index causes silent dedup of multi-links leaving the same from-pin during merge, breaking execution order.

## Variable

```
{
  "category": "bool" | "int" | "float" | "string" | "name" | "text" | "object" | "class" | "struct" | ...,
  "subobject": "/Script/Engine.Actor",   // Path to the referenced UClass or UScriptStruct for object/class/struct. Empty string otherwise.
  "default": "<string>",
  "guid": "ABCD..."                       // VarGuid — UE's FBPVariableDescription.VarGuid.
                                          // Key to rename tracking: GUID is preserved across renames.
}
```

## Widget

```
{
  "class": "<full path>",                              // /Script/UMG.<class> for built-ins,
                                                       //   /Game/.../W_X.W_X_C for user widgets
  "parent": "<parent widget name>",                    // Empty string = root
  "is_root": true | false,                             // True iff this is the WidgetTree root.
  "props": { <property>: <value>, ... },               // Widget's own properties (string-stringified
                                                       //   via FProperty::ExportTextItem_Direct).
  "slot_props": { <slot_property>: <value>, ... }      // Slot properties on the panel parent.
}
```

Why slot properties are separated: UE's PanelSlot is an object distinct from the widget itself; moving the same widget to a different parent creates a new PanelSlot. Therefore widget properties and slot properties have different lifecycles.

## Patch ops

The op sequence returned by `diff_ir(before, after)`. Every op has `op` and (mostly) a `graph` field.

| op | meaning | key fields |
|---|---|---|
| `add_node` | Add a node | graph, id, class, pos, meta |
| `remove_node` | Remove a node | graph, id |
| `set_pos` | Change node position | graph, id, pos |
| `set_default` | Change pin string default | graph, id, pin, value |
| `set_default_text` | Change FText pin default | graph, id, pin, text |
| `set_default_object` | Change Object reference pin | graph, id, pin, object_path |
| `connect` | Connect pins | graph, from, from_idx, to |
| `disconnect` | Disconnect pins | graph, from, from_idx, to |
| `add_graph` | Add a graph | graph, kind |
| `remove_graph` | Remove a graph | graph |
| `add_variable` | Add a variable | name, category, subobject, default |
| `remove_variable` | Remove a variable | name |
| `set_variable_default` | Change a variable's default | name, default |
| `rename_variable` | **GUID-based rename — only the name changes** | old, new |
| `add_widget` | Add a widget | name, class, parent |
| `remove_widget` | Remove a widget | name |
| `set_widget_property` | Change a widget property | widget, property, value |
| `set_widget_slot_property` | Change a slot property | widget, property, value |

## Apply order (rank)

Before applying, `merge_patches` sorts patch sequences by op kind:

```
0  rename_variable       (so subsequent ops use the new name)
0  add_variable
1  add_graph
2  add_widget
3  add_node
4  set_pos
5  set_default*
6  set_variable_default
7  set_widget_property / set_widget_slot_property
8  connect
9  disconnect
10 remove_node
11 remove_widget
12 remove_graph
13 remove_variable
```

Within the same rank, ordering is determined by the string form of `_key_for(p)` to guarantee determinism.

## Conflict reasons

The `reason` field on the conflict dict returned by `merge_patches`:

| reason | trigger condition |
|---|---|
| `add_id_collision` | Both sides add_node with same id but different class/meta |
| `pos_clash` | Both sides set_pos for same (graph, id) but different pos |
| `default_clash` | Both sides set_default* for same (graph, id, pin) but different value |
| `graph_kind_clash` | Both sides add the same graph but with different kind |
| `var_type_clash` | Both sides add the same variable but with different type |
| `var_rename_clash` | Both sides rename the same GUID but with different new names |
| `var_default_clash` | Both sides set_default for the same variable but with different value |
| `widget_class_clash` | Both sides add the same widget but with different class |
| `widget_prop_clash` | Both sides set the same widget property but with different value |
| `remove_vs_modify (X removed, Y modified)` | One side remove_node + the other set_pos/set_default* (same node) |
| `remove_vs_link (X removed endpoint)` | One side remove_node + the other connect/disconnect (endpoint of removed node) |
| `remove_var_vs_var_use (X removed var, Y uses)` | One side remove_variable + the other add_node K2Node_VariableGet/Set or set_variable_default referencing the removed name |

## GUID-based rename detection (v4 core)

```
algorithm rename_detect(base_vars, after_vars):
    base_by_guid  = { v.guid: v.name for v in base_vars }
    after_by_guid = { v.guid: v.name for v in after_vars }

    for guid in (base_by_guid ∩ after_by_guid):
        if base_by_guid[guid] != after_by_guid[guid]:
            emit rename_variable(old=base_name, new=after_name)
        // GUID on both sides + same name → no change
        // GUID only in base → remove_variable
        // GUID only in after → add_variable
```

**Test caveat:** UE5.2's `EditorAssetLibrary.duplicate_asset` regenerates VarGuid in PostDuplicate. So in synthetic tests, duplicating base to make ours/theirs does not preserve GUIDs. Use the cpp helper `OverrideVariableGuid(BP, name, hex)` to force-inject. The real P4 workflow preserves them naturally because `p4 print -o` is a binary copy.

## Round-trip equivalence (V3)

`diff_ir(base, result) == applied_patches` (set comparison, mask `_<digit>` suffix → `_N`).

After apply, new NodeGuids in the IR are excluded from comparison (randomly generated).

## Change history

- v1: One ubergraph. 7 node kinds, pin defaults + connections.
- v2: multi-graph (`graph` field).
- v3: + variables.
- v4: + widgets, + GUIDs (NodeGuid + VarGuid), + rename_variable, + from_idx (multi-link).
