#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "BPGraphSurgery.generated.h"

class UWidgetBlueprint;
class UWidget;
class UPanelWidget;

/**
 * `UBPGraphSurgery` — primitive graph operations + IR dumps used by the merge pipeline.
 *
 * This UCLASS exposes:
 *   - `AddNode<X>` primitives for the 22 supported K2Node classes
 *   - Pin / link / position primitives (`ConnectPins`, `SetPinDefault`, `SetNodePos`, ...)
 *   - Variable / graph / widget primitives (`AddVariableTyped`, `AddFunctionGraph`, `AddWidget`, ...)
 *   - IR dumps consumed by `lib/`: `DumpAllAsJson` (canonical JSON IR) +
 *     `DumpAllGraphsRich` / `DumpBlueprintVariables` / `DumpWidgetProperties` (line dumps,
 *     used by `verify_uniqueness` for duplicate detection that JSON dict silently dedupes).
 *   - Inspection dumps: `DumpWidgetHierarchy`, `DumpUbergraph[Generic]`, `DumpPinAudit`.
 *
 * The companion UCLASS `UBPGraphSurgeryHelpers` (`BPGraphSurgeryHelpers.h`) holds higher-level
 * `Inject*`/`Replace*`/widget-tree macro helpers that are NOT used by the merge pipeline. Add new
 * K2Node primitives, dump variants, and pin/link ops here; add macro orchestrations there.
 *
 * Verified targets: WidgetBlueprint, Actor Blueprint. Other UBlueprint types (GameInstance, etc.)
 * are theoretically supported but unverified.
 *
 * === Design background ===
 * UE5.2 Python API does not expose concrete subclasses such as `K2Node_CallFunction` or
 * `K2Node_ComponentBoundEvent`, so graph node manipulation cannot be done from Python alone. These
 * C++ UFUNCTION wrappers bridge the engine-native API to Python.
 *
 * === Important warnings ===
 * - **UAssetGUI CLI (tojson/fromjson) is forbidden for writing WidgetBlueprints**. Verified on
 *   2026-04-24: even an unedited roundtrip loses serialization offsets, causing UE to crash on load
 *   with `Assertion failed: InPos <= Size`. Use it only for reading (`tojson`). This library uses
 *   the engine-native path and is safe.
 * - **Running a commandlet is OK even while the UE GUI is open** (separate process, no
 *   single-instance lock). However, if the target BP is open in the GUI, .uasset save/cp will hit a
 *   file lock — closing just that BP releases it. DLL locks are an issue **only at build time**:
 *   when linking BPMergeTool.dll, the UE GUI and LiveCoding must be shut down.
 *
 * === Python usage constraints (with workarounds) ===
 * - Concrete UClasses such as `unreal.KismetSystemLibrary` are not exposed to Python →
 *   use `unreal.load_class(None, "/Script/Engine.KismetSystemLibrary")` or this header's
 *   `ReplaceCallFunctionByPath` overload that takes a ClassPath string.
 * - `wbp.get_editor_property("widget_tree")` / `("ubergraph_pages")` fails → go through `Dump*` helpers.
 * - The object returned from `unreal.EditorAssetLibrary.duplicate_asset` is a stub → reload via
 *   `save_asset → load_asset` to obtain a proper object.
 * - `unreal.Blueprint.status` is not exposed → treat `compile_blueprint` raising no exception as pass.
 *
 * === Node pos calculation rules (avoid overlap — follow when adding new UFUNCTIONs) ===
 * Do not hardcode NodePosX/Y. Use coordinates relative to an anchor:
 * - Next node in an exec chain: `anchor.X + 400, anchor.Y`
 * - Branch True: `branch.X + 400, branch.Y - 140`
 * - Branch False: `branch.X + 400, branch.Y + 180`
 * - If an event node already exists, respect its pos. Only when newly created, use `(-400, 0)`.
 * - Nodes orphaned by disconnecting an existing link: `Y += 600` to separate into the orphan zone.
 * - Node width is ~300~350px → keep horizontal spacing of **at least 400**.
 *
 * === Workflow protocol (mandatory) ===
 * 1. Check current state with `DumpWidgetHierarchy` / `DumpAllGraphsRich` — do not assume the root from the name alone
 * 2. Build a plan and get user approval
 * 3. Apply the change (`Inject*` / `Replace*`)
 * 4. Re-run dump — verify the intended position/connections
 * 5. `compile_blueprint` + `save_asset`
 * 6. (When applicable) runtime verification — fastest path is `p4 edit` the original → modify → check in app → `p4 revert`
 *
 * === Real-world pattern examples (Python commandlet) ===
 * @code
 * # 1. Button OnClicked → log
 * wbp = unreal.EditorAssetLibrary.load_asset("/Game/Path/MyWidget")
 * unreal.BlueprintEditorLibrary.compile_blueprint(wbp)  # required to refresh GeneratedClass
 * unreal.BPGraphSurgery.inject_on_clicked_print_handler(wbp, "SaveButton", "saved!")
 * unreal.BlueprintEditorLibrary.compile_blueprint(wbp)
 * unreal.EditorAssetLibrary.save_asset(wbp.get_path_name())
 *
 * # 2. Function call migration (PrintString → PrintText). Same-name pins auto-migrate;
 * #    pins with differing types (InString/InText) auto-skip.
 * unreal.BPGraphSurgery.replace_call_function_by_path(
 *     wbp,
 *     "/Script/Engine.KismetSystemLibrary", "PrintString",
 *     "/Script/Engine.KismetSystemLibrary", "PrintText",
 *     {}  # When name mapping is needed: {"InString": "InText"}, use NAME_None to skip
 * )
 *
 * # 3. Inject a Branch after OnClicked
 * unreal.BPGraphSurgery.inject_branch_after_on_clicked(
 *     wbp, "SubmitButton", "valid", "invalid", True  # Condition default
 * )
 *
 * # 4. Inject BeginPlay on an Actor BP (generic UBlueprint)
 * bp = unreal.EditorAssetLibrary.load_asset("/Game/.../BP_MyActor")
 * unreal.BPGraphSurgery.inject_begin_play_print_to_blueprint(bp, "alive")
 * @endcode
 *
 * === Execution environment ===
 * - Python commandlet: `UnrealEditor-Cmd.exe Your.uproject -run=pythonscript -script=<path>
 *   -stdout -FullStdOutLogOutput -unattended -nosplash`
 * - Incremental build after C++ changes: `Build.bat YourEditor Win64 Development -Project=Your.uproject -WaitMutex`
 *   (shut down the UE editor + LiveCoding before building)
 *
 * === Verified cases (2026-04-24) ===
 * - A: PrintString → PrintText replacement, exec connection + common defaults migrated ✅
 * - B: OnClicked → Branch → True/False PrintString (5 nodes, 4 exec links) ✅
 * - C: Actor BP BeginPlay → PrintString, Actor parent verified ✅
 * - D: 62 BP folder compile sweep, ~12 seconds ✅
 */
UCLASS()
class UBPGraphSurgery : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/**
	 * Recursively dump the WidgetBlueprint hierarchy starting at the root widget.
	 * Returns: one line per widget, "  [ClassName] WidgetName bIsVariable=...".
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery")
	static TArray<FString> DumpWidgetHierarchy(UWidgetBlueprint* WidgetBlueprint);

	// =========================================================================
	// Primitive helpers — graph manipulation at the IR (intermediate representation) level.
	// Unlike the macro-style helpers (Inject*/Replace*), this series mutates nodes/links/defaults
	// as deterministic single ops. Used in the apply phase of the JSON IR + merge tool.
	//
	// Identifiers: every primitive identifies a node by NodeName (UEdGraphNode::GetName(),
	// unique within the graph). The AddNode* series returns the name of the created node, to be
	// passed to subsequent ConnectPins / SetPinDefault / RemoveNode calls.
	//
	// All primitives:
	// - Operate only on the first ubergraph (UbergraphPages[0]) (no multi-graph support, kept simple).
	// - On success they MarkBlueprintAsStructurallyModified; compile/save are the caller's responsibility.
	// =========================================================================

	// GraphName for every primitive: empty string = first UbergraphPage (legacy compat). Otherwise = search by name across all graphs
	// (UbergraphPages + FunctionGraphs + MacroGraphs + DelegateSignatureGraphs).

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeCallFunction(UBlueprint* Blueprint, FString GraphName, FString ClassPath, FName FuncName, int32 PosX, int32 PosY);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeBranch(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeCustomEvent(UBlueprint* Blueprint, FString GraphName, FName EventName, int32 PosX, int32 PosY);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeEvent(UBlueprint* Blueprint, FString GraphName, FName EventFuncName, int32 PosX, int32 PosY);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeVariableGet(UBlueprint* Blueprint, FString GraphName, FName VarName, int32 PosX, int32 PosY);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeVariableSet(UBlueprint* Blueprint, FString GraphName, FName VarName, int32 PosX, int32 PosY);

	/** by-class variants — accept explicit owner class path ('Self' supported). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeVariableGetByClass(UBlueprint* Blueprint, FString GraphName, FName VarName,
	                                         FString OwnerClassPath, int32 PosX, int32 PosY);
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeVariableSetByClass(UBlueprint* Blueprint, FString GraphName, FName VarName,
	                                         FString OwnerClassPath, int32 PosX, int32 PosY);

	/** by-class variant of SetVariableNodeReference — accepts explicit owner. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetVariableNodeReferenceByClass(UBlueprint* Blueprint, FString GraphName, FString NodeName,
	                                            FName NewVarName, FString OwnerClassPath);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeDynamicCast(UBlueprint* Blueprint, FString GraphName, FString TargetClassPath, int32 PosX, int32 PosY);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeGetSubsystem(UBlueprint* Blueprint, FString GraphName, FString SubsystemClassPath, int32 PosX, int32 PosY);

	/**
	 * Add a macro call node (K2Node_MacroInstance).
	 * MacroPath formats:
	 *   "MyMacro"             — macro name within the same BP
	 *   "/Game/.../BP_X:Macro" — macro in another BP
	 * Returns an empty string if no matching macro graph is found.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeMacroInstance(UBlueprint* Blueprint, FString GraphName, FString MacroPath, int32 PosX, int32 PosY);

	/** Self reference node (K2Node_Self) — single self output pin. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeSelf(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/**
	 * Struct assembly node (K2Node_MakeStruct).
	 * StructPath: absolute path to the UScriptStruct (e.g. "/Script/CoreUObject.Vector").
	 * Input pins: one per struct member. Output pin: ReturnValue (struct).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeMakeStruct(UBlueprint* Blueprint, FString GraphName, FString StructPath, int32 PosX, int32 PosY);

	/**
	 * Struct decomposition node (K2Node_BreakStruct).
	 * Input pin: struct (StructPath). Output pins: one per member.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeBreakStruct(UBlueprint* Blueprint, FString GraphName, FString StructPath, int32 PosX, int32 PosY);

	// === Tier A delegate ops (children of UE's K2Node_BaseMCDelegate) ===
	// DelegateName: name of a multicast delegate property declared on the BP or a parent class.
	// (an EventDispatcher variable or a delegate property on a base class)
	// Operates only in the self context (additional work needed for an external owner).

	/** Multicast delegate broadcast (call). Call <Delegate>(Args...) */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeCallDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY);

	/** Bind <Delegate>(Event) — add a handler (AddDynamic pattern). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeAddDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY);

	/** Unbind <Delegate>(Event) — remove a handler (RemoveDynamic). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeRemoveDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY);

	/** Assign Single delegate — assignment for non-multicast single delegates. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeAssignDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY);

	/** Clear all bindings on multicast delegate. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeClearDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY);

	/**
	 * Add a binding entry node for a widget component's multicast delegate, e.g. UMG's OnClicked.
	 * ComponentName: a component property on the BP (e.g. a BindWidget Button variable on a WBP).
	 * DelegateName: a multicast delegate on that component's class (e.g. "OnClicked").
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeComponentBoundEvent(UBlueprint* Blueprint, FString GraphName, FName ComponentName, FName DelegateName, int32 PosX, int32 PosY);

	// === Tier A switch ops ===

	/**
	 * Enum-based switch node (K2Node_SwitchEnum). EnumPath: absolute UEnum path
	 * (e.g. "/Script/Engine.EBlendMode"). One exec output pin per enum value is auto-generated.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeSwitchEnum(UBlueprint* Blueprint, FString GraphName, FString EnumPath, int32 PosX, int32 PosY);

	/** String-based switch — pins are added separately by the user (PinNames). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeSwitchString(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/** Integer-based switch — N pins from Start by default. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeSwitchInteger(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/**
	 * Array indexing node (K2Node_GetArrayItem). No meta required.
	 * Three pins: Array (wildcard input), Dimension/index (int), Output (wildcard, narrows
	 * from the array's element type when the Array pin is connected).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeGetArrayItem(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/**
	 * Modern UE math/comparison operator (K2Node_PromotableOperator). Replaces the older
	 * `K2Node_CommutativeAssociativeBinaryOperator` for `+`, `-`, `*`, `/`, `==`, etc.
	 * Operand types are wildcards that promote based on what's connected.
	 *
	 * meta.operator: e.g. "Add", "Subtract", "Multiply", "Divide", "EqualEqual", "NotEqual",
	 * "Greater", "Less" (matches `OperationName` FName on the engine class).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodePromotableOperator(UBlueprint* Blueprint, FString GraphName, FName OperationName, int32 PosX, int32 PosY);

	/**
	 * Format text node (K2Node_FormatText). Parses the format string for `{name}` placeholders
	 * and auto-spawns one input pin per argument via `ReconstructNode()`.
	 *
	 * meta.format: the format string (e.g. "Hello {name}, you have {count} items").
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeFormatText(UBlueprint* Blueprint, FString GraphName, FString Format, int32 PosX, int32 PosY);

	/**
	 * Reroute pin (K2Node_Knot). No meta required.
	 * Two wildcard pins (input/output); both narrow to the linked pin's type when connected.
	 * Pure structural — has no behavior beyond passing through. Common in production BPs to reduce
	 * crossing wires.
	 *
	 * Pin names (verified UE 5.2): "InputPin" (dir=0, sink), "OutputPin" (dir=1, source).
	 * Use these exact names when calling ConnectPins / DisconnectPins.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeKnot(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	// (Note) AddNodeCreateWidget — the UMG K2Node_CreateWidget header lives in UMGEditor private,
	// so external modules cannot include it directly. A workaround is to use an ordinary K2Node_CallFunction
	// to invoke UWidgetBlueprintLibrary::Create or similar. Demoted to Tier B.

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool ConnectPins(UBlueprint* Blueprint, FString GraphName, FString FromNodeName, FName FromPinName, FString ToNodeName, FName ToPinName);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool DisconnectPins(UBlueprint* Blueprint, FString GraphName, FString FromNodeName, FName FromPinName, FString ToNodeName, FName ToPinName);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetPinDefault(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName, FString Value);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetPinDefaultObject(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName, FString ObjectPath);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetPinDefaultText(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName, FString TextValue);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveNode(UBlueprint* Blueprint, FString GraphName, FString NodeName);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetNodePos(UBlueprint* Blueprint, FString GraphName, FString NodeName, int32 PosX, int32 PosY);

	/**
	 * Reconstruct a node's pins per its schema. Raw `ConnectPins` (MakeLinkTo) bypasses the schema,
	 * so wildcard pins (e.g. K2Node_DynamicCast's Object input) don't get narrowed to the source pin's
	 * type. This helper invokes K2Node::ReconstructNode() to trigger schema-driven type narrowing /
	 * pin recomputation.
	 *
	 * When to use: after assembling the graph with AddNode + ConnectPins, call this on nodes with
	 * wildcard inputs (DynamicCast, Select, etc.). Before calling compile.
	 *
	 * The merge tool (apply_patches) doesn't need this since base BP nodes are already fully reconciled.
	 * Only meaningful for one-off graph synthesis (e.g. assembling a brand-new BP node-by-node).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool ReconstructNode(UBlueprint* Blueprint, FString GraphName, FString NodeName);

	/**
	 * Dump every graph on the BP at once (UbergraphPages + FunctionGraphs + MacroGraphs + DelegateSignatureGraphs).
	 * Used by `verify_uniqueness` (`lib/verify.py`) to detect duplicate node names that the JSON IR
	 * would silently coalesce — line dump preserves duplicates, dict keys do not.
	 *
	 * The graph header prefix includes the kind and graph name:
	 *   == graph[ubergraph]: EventGraph (n nodes) ==
	 *   == graph[function]: MyFunc (n nodes) ==
	 * Per-node lines:
	 *   [ClassName] node_id  pos=(x,y) guid=...
	 *     meta key="value" ...                  (only for K2Node classes with extracted meta)
	 *     pin[name] dir=N default="..." -> ...  (one per pin)
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static TArray<FString> DumpAllGraphsRich(UBlueprint* Blueprint);

	/**
	 * Single-call IR dump as a JSON string. Consolidates DumpAllGraphsRich +
	 * DumpBlueprintVariables + DumpWidgetProperties (when applicable) into one document
	 * matching the IR v4 schema:
	 *
	 *   {
	 *     "version": 4,
	 *     "graphs": { "<name>": { "kind": "...", "nodes": {...}, "links": [...] } },
	 *     "variables": { "<name>": { "category", "subobject", "default", "guid" } },
	 *     "widgets": { "<name>": { "class", "parent", "is_root", "props", "slot_props" } }
	 *   }
	 *
	 * Replaces the regex-parsed line-based pipeline. The line-based dumps are kept for
	 * human/debugging consumption; this is the canonical machine-readable IR source.
	 *
	 * Returns "{}" on null input.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString DumpAllAsJson(UBlueprint* Blueprint);

	/**
	 * Diagnostic: print every default form for every pin of every node in every graph.
	 * For identifying areas our IR isn't capturing. Linked pins are skipped (defaults are meaningless).
	 *
	 * Line format:
	 *   pin_audit graph=<G> node=<N> pin=<P> | dv="..." dt="..." dobj="..." adv="..."
	 *   (dv = DefaultValue, dt = DefaultTextValue, dobj = DefaultObject, adv = AutogeneratedDefaultValue)
	 * Lines are not emitted when all four fields are empty.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static TArray<FString> DumpPinAudit(UBlueprint* Blueprint);

	/**
	 * V2: BP compile status — Python doesn't expose unreal.Blueprint.status, so go through cpp.
	 * Returns: "UpToDate" / "UpToDateWithWarnings" / "Dirty" / "Error" / "Unknown" / "BeingCreated"
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString GetBlueprintCompileStatus(UBlueprint* Blueprint);

	/**
	 * Of the editable properties + slot properties on every widget instance in a UMG WidgetBlueprint,
	 * dump only those **whose values differ from the CDO**. Distinct from the widget tree structure
	 * (DumpWidgetHierarchy), this shows "which widget has which property set differently from its default".
	 *
	 * Line format:
	 *   == widget: <name> [<class>] ==
	 *     prop[<name>] = <value>
	 *     slot.<name> = <value>
	 *
	 * Determinism: widgets are sorted by name; properties are also sorted by name.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static TArray<FString> DumpWidgetProperties(UWidgetBlueprint* WidgetBlueprint);

	// Verification fixture helper: add a bool member variable. Separate because AddClassMemberVariable is TSubclassOf-only.
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddBoolMemberVariable(UBlueprint* Blueprint, FName VarName);

	/**
	 * Add a generic variable. Supported TypeCategory values: "bool" / "int" / "int64" / "float" / "double" /
	 *   "string" / "name" / "text" / "object" / "class" / "struct"
	 * SubObjectPath: for object/class/struct, path to the referenced UClass or UScriptStruct
	 *   (e.g. "/Script/Engine.Actor"). Otherwise an empty string.
	 * DefaultValue: an empty string skips setting a default (compile picks per-type zero/null).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddVariableTyped(UBlueprint* Blueprint, FName VarName, FString TypeCategory,
	                             FString SubObjectPath, FString DefaultValue);

	/** Batch variant of AddVariableTyped — defers compile + CDO sync.
	 *  Add multiple variables in succession, then apply all defaults via a single SyncVariableDefaultsToCDO call.
	 *  Saves the cost of N compiles when apply_patches adds N variables in one merge. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddVariableTypedDeferred(UBlueprint* Blueprint, FName VarName, FString TypeCategory,
	                                     FString SubObjectPath, FString DefaultValue);

	/** Call after a deferred batch add — syncs every NewVariables DefaultValue to the CDO.
	 *  The caller should call compile_blueprint first to refresh the GeneratedClass layout. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SyncVariableDefaultsToCDO(UBlueprint* Blueprint);

	/** Generic remove. Alias for RemoveMemberVariable — graph references can still cause compile errors. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveVariableGeneric(UBlueprint* Blueprint, FName VarName);

	/** Change an existing variable's default value (NewVariables[].DefaultValue). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetVariableDefault(UBlueprint* Blueprint, FName VarName, FString DefaultValue);

	/** Variable rename — the apply side of VarGuid-based deterministic rename detection (Phase 2.5). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RenameVariable(UBlueprint* Blueprint, FName OldName, FName NewName);

	/** Test-only — force-inject a VarGuid into NewVariables (simulates a mid-session branch). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool OverrideVariableGuid(UBlueprint* Blueprint, FName VarName, FString GuidHexString);

	/**
	 * Dump the BP's NewVariables. Lines:
	 *   == variables (N) ==
	 *     var[VarName] category=bool subobject= default=
	 *     var[Other] category=class subobject=/Script/Engine.Actor default=...
	 * Used to extract the variables section of IR v3.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static TArray<FString> DumpBlueprintVariables(UBlueprint* Blueprint);

	/**
	 * Add an empty BP function graph. Auto-creates K2Node_FunctionEntry/Result nodes.
	 * No-arg void functions only (input/output parameters are a future extension).
	 * Returns false if a function with the same name already exists.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddFunctionGraph(UBlueprint* Blueprint, FName FunctionName);

	/** Remove a BP function graph (delete from FunctionGraphs + invalidate the graph). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveFunctionGraph(UBlueprint* Blueprint, FName FunctionName);

	/** Add a macro graph. Macros inline-expand bytecode, so merging them is risky — for verification use. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddMacroGraph(UBlueprint* Blueprint, FName MacroName);

	/** Remove a macro graph. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveMacroGraph(UBlueprint* Blueprint, FName MacroName);

	/** Phase 2c: add an Event Dispatcher (multicast delegate). Mirrors UE's OnAddNewDelegate pattern. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddEventDispatcher(UBlueprint* Blueprint, FName Name);

	/** Phase 2c: remove an Event Dispatcher. Cleans up both the variable and the signature graph. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveEventDispatcher(UBlueprint* Blueprint, FName Name);

	/**
	 * Phase 3: set a widget instance property's value as a string-encoded value.
	 * Changes UMG widget properties (TextBlock.Text, Image.Brush, etc.) that differ from defaults.
	 * Internally uses FProperty::ImportText_Direct — must follow UE's export format.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetWidgetProperty(UWidgetBlueprint* WidgetBlueprint, FName WidgetName,
	                              FName PropertyName, FString Value);

	/**
	 * Phase 3: set a widget's Slot property (parent panel layout attributes: padding, size rule, etc.).
	 * Only works when the widget is a child of a panel. Properties vary by Slot kind (CanvasPanelSlot, VBoxSlot, etc.).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetWidgetSlotProperty(UWidgetBlueprint* WidgetBlueprint, FName WidgetName,
	                                  FName PropertyName, FString Value);

	/**
	 * Phase 3c: add a new widget to the widget tree.
	 * ClassPath: e.g. "/Script/UMG.TextBlock".
	 * ParentName: name of the parent panel widget. An empty FName sets it as the root.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddWidget(UWidgetBlueprint* WidgetBlueprint, FName WidgetName,
	                      FString ClassPath, FName ParentName);

	/**
	 * Phase 3c: remove a widget from the widget tree. Removes all of the widget's children too.
	 * Nodes referencing this widget in the graph (OnClicked bindings, etc.) are not cleaned up — caller's responsibility.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveWidget(UWidgetBlueprint* WidgetBlueprint, FName WidgetName);

	// =====================================================================
	// Class settings (P2-A): parent class + implemented interfaces.
	// IR v5 — class_settings top-level section.
	// =====================================================================

	/**
	 * Dump the BP's parent class + implemented interfaces as a single-line JSON
	 * snippet of the form:
	 *   {"parent_class":"/Script/UMG.UserWidget","interfaces":["/Script/...","..."]}
	 * extract_ir.py merges this under the IR root as `class_settings`.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString DumpClassSettings(UBlueprint* Blueprint);

	/**
	 * Reparent the BP to NewParentClassPath (engine-class or BP-generated-class path).
	 * Returns true on success. The BP is recompiled; existing VariableGet/Set nodes
	 * referencing local variables that move to inherited will keep their names but
	 * may need explicit SetVariableNodeReference if the inherited name differs
	 * (e.g. spaces stripped: "Aspect Ratio" → "AspectRatio").
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetBlueprintParentClass(UBlueprint* Blueprint, FString NewParentClassPath);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool AddBlueprintInterface(UBlueprint* Blueprint, FString InterfaceClassPath);

	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool RemoveBlueprintInterface(UBlueprint* Blueprint, FString InterfaceClassPath);

	/**
	 * Rewrite a K2Node_VariableGet/Set node's VariableReference to NewVarName.
	 * The reference resolves against the current BP class (self + inherited).
	 * Triggers ReconstructNode so the value pin renames itself accordingly.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetVariableNodeReference(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName NewVarName);

	/**
	 * P2-Z — rewrite a K2Node_CallFunction (or any subclass) to point at a
	 * different UFunction. Drives the set_node_meta op when meta.function changes
	 * on a same-ID node across base→theirs.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetCallFunctionReference(UBlueprint* Blueprint, FString GraphName, FString NodeName,
	                                     FString FunctionClassPath, FName FunctionName);

	/**
	 * P2-B.2 — pin metadata depth. Set advanced/hidden/orphaned flags or the
	 * friendly name on a specific pin. Each parameter except (Blueprint, GraphName,
	 * NodeName, PinName) is optional in semantics: pass the empty FString /
	 * default int -1 to mean "do not change". Returns false if the node or pin
	 * cannot be located.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static bool SetPinMeta(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName,
	                       int32 AdvancedFlag, int32 HiddenFlag, int32 OrphanedFlag, FString FriendlyName);

	/**
	 * P2-D — generic CallFunction-variant adder. K2NodeClassPath identifies the
	 * specific subclass (e.g. "/Script/BlueprintGraph.K2Node_CallArrayFunction");
	 * the function is bound the same way as AddNodeCallFunction.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeFromFunctionByClass(UBlueprint* Blueprint, FString GraphName,
	                                          FString K2NodeClassPath, FString FunctionClassPath,
	                                          FName FunctionName, int32 PosX, int32 PosY);

	/** P2-D — execution sequence node (multiple `then` outputs). No meta. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeExecutionSequence(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/** P2-D — make-array node. element_type meta = pin category (string). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeMakeArray(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/** (c) — SetFieldsInStruct. struct_path meta required. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeSetFieldsInStruct(UBlueprint* Blueprint, FString GraphName, FString StructPath, int32 PosX, int32 PosY);

	/** (c) — Select. Variant pin types added/removed dynamically; no required meta. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeSelect(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY);

	/** Spawn K2Node_CreateWidget via reflection (header is private to UMGEditor). */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Primitive")
	static FString AddNodeCreateWidget(UBlueprint* Blueprint, FString GraphName, FString WidgetClassPath, int32 PosX, int32 PosY);
};
