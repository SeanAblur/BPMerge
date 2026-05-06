// Copyright (c) 2026 xkdlaldfjtnl. MIT licensed.
//
// `UBPGraphSurgeryHelpers` — Inject*/Replace*/widget-tree macro helpers.
//
// These are NOT used by the merge pipeline (lib/, merge_in_editor.py). They are higher-level
// "macro" operations (e.g. Inject a CustomEvent + PrintString chain, Replace a function call,
// move a widget) intended for one-off graph synthesis or migration scripts. They live in a
// separate UCLASS so the merge tool's public surface (`UBPGraphSurgery` in BPGraphSurgery.h)
// stays focused on primitives + IR dumps.
//
// === Python usage constraints (with workarounds) ===
// - Concrete UClasses such as `unreal.KismetSystemLibrary` are not exposed to Python →
//   use `unreal.load_class(None, "/Script/Engine.KismetSystemLibrary")` or this header's
//   `ReplaceCallFunctionByPath` overload that takes a ClassPath string.
// - The object returned from `unreal.EditorAssetLibrary.duplicate_asset` is a stub → reload via
//   `save_asset → load_asset` to obtain a proper object.
//
// === Real-world pattern examples (Python commandlet) ===
// @code
// # 1. Button OnClicked → log
// wbp = unreal.EditorAssetLibrary.load_asset("/Game/Path/MyWidget")
// unreal.BlueprintEditorLibrary.compile_blueprint(wbp)
// unreal.BPGraphSurgeryHelpers.inject_on_clicked_print_handler(wbp, "SaveButton", "saved!")
//
// # 2. Function call migration (PrintString → PrintText). Same-name pins auto-migrate;
// #    pins with differing types (InString/InText) auto-skip.
// unreal.BPGraphSurgeryHelpers.replace_call_function_by_path(
//     wbp,
//     "/Script/Engine.KismetSystemLibrary", "PrintString",
//     "/Script/Engine.KismetSystemLibrary", "PrintText",
//     {}  # When name mapping is needed: {"InString": "InText"}, use NAME_None to skip
// )
//
// # 3. Inject a Branch after OnClicked
// unreal.BPGraphSurgeryHelpers.inject_branch_after_on_clicked(
//     wbp, "SubmitButton", "valid", "invalid", True  # Condition default
// )
// @endcode
//
// Inspection helpers used by these macros (`DumpWidgetHierarchy`, `DumpAllGraphsRich`)
// live on `UBPGraphSurgery` — `tools/inspect_one.py` and `tools/dump_all_graphs.py`
// consume them.

#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "BPGraphSurgeryHelpers.generated.h"

class UWidgetBlueprint;
class UWidget;
class UPanelWidget;
class UK2Node;
class UEdGraphNode;

UCLASS()
class UBPGraphSurgeryHelpers : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/**
	 * Inject a CustomEvent → PrintString node pair into the first Ubergraph.
	 * @param EventName  Name (FName) of the CustomEvent to create.
	 * @param Message    Default value for PrintString's InString.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool InjectCustomEventWithPrintString(UWidgetBlueprint* WidgetBlueprint, FString EventName, FString Message);

	/**
	 * Inject an event bound to the OnClicked delegate of a Button widget plus a PrintString call.
	 * Preconditions: Button exists in WidgetTree with `bIsVariable=true`, BP has been compiled at least once.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool InjectOnClickedPrintHandler(UWidgetBlueprint* WidgetBlueprint, FName ButtonName, FString Message);

	/**
	 * Move Widget to NewParent at the given Index. Index=-1 places it at the bottom.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool MoveWidgetToPanelAtIndex(UWidget* Widget, UPanelWidget* NewParent, int32 Index);

	/**
	 * Remove all existing children of a Button and replace them with a single TextBlock.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool SetButtonTextContent(UWidgetBlueprint* WidgetBlueprint, UWidget* Button, FString Text, int32 FontSize);

	/**
	 * Replace every K2Node_CallFunction in the Ubergraph that calls OldFuncOwner::OldFuncName with
	 * NewFuncOwner::NewFuncName.
	 *
	 * Pin migration rules:
	 * - **Exec pins and same-named pins**: auto-migrated (LinkedTo + DefaultValue)
	 * - **Pins mapped in ExplicitPinMap**: migrated to the specified NewPin
	 * - **ExplicitPinMap entries with NAME_None value**: skip migration for that pin
	 * - **Pins missing on the new node**: auto-skip
	 * - **Pins with differing types**: auto-skip. Set manually if needed.
	 * @return number of nodes replaced
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static int32 ReplaceCallFunction(UWidgetBlueprint* WidgetBlueprint,
		UClass* OldFuncOwner, FName OldFuncName,
		UClass* NewFuncOwner, FName NewFuncName,
		TMap<FName, FName> ExplicitPinMap);

	/**
	 * Python-friendly overload of `ReplaceCallFunction` taking ClassPath strings.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static int32 ReplaceCallFunctionByPath(UWidgetBlueprint* WidgetBlueprint,
		FString OldFuncOwnerPath, FName OldFuncName,
		FString NewFuncOwnerPath, FName NewFuncName,
		TMap<FName, FName> ExplicitPinMap);

	/**
	 * Insert a Branch (IfThenElse) node after the given K2Node's "then" exec pin.
	 * Auto-connects PrintString call nodes to the Branch's True/False outputs.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static UK2Node* InjectBranchAfterNode(UEdGraphNode* AnchorNode, FString TrueMsg, FString FalseMsg, bool DefaultCondition);

	/** Find the widget's ComponentBoundEvent (typically OnClicked) and inject a Branch after it. */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static UK2Node* InjectBranchAfterOnClicked(UWidgetBlueprint* WBP, FName WidgetName, FString TrueMsg, FString FalseMsg, bool DefaultCondition);

	/**
	 * For generic UBlueprint targets (Actor, GameInstance, etc.). Inject a PrintString node into BeginPlay.
	 * Creates the BeginPlay event node if it does not exist.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool InjectBeginPlayPrintToBlueprint(UBlueprint* Blueprint, FString Message);

	/**
	 * Inject a Button.OnClicked -> GetGameInstanceSubsystem<Class>() -> Function() chain.
	 * No-arg void functions only.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool InjectOnClickedCallSubsystemFunction(UWidgetBlueprint* WidgetBlueprint, FName ButtonName, FString SubsystemClassPath, FName FunctionName);

	/**
	 * Inject a Button.OnClicked -> self.Function() chain (no-arg void).
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool InjectOnClickedCallSelfFunction(UWidgetBlueprint* WidgetBlueprint, FName ButtonName, FName FunctionName);

	/**
	 * Add a TSubclassOf<HeldClass> member variable to a BP, with a default value.
	 * The default class's package gets registered in the BP uasset's import table so cook walker
	 * can perform dependency tracking.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool AddClassMemberVariable(UBlueprint* Blueprint, FName VariableName,
		FString HeldClassPath, FString DefaultClassPath);

	/**
	 * Remove a member variable from the BP's NewVariables.
	 * Caution: if any node references it, you'll get a compile error.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool RemoveMemberVariable(UBlueprint* Blueprint, FName VariableName);

	/**
	 * Override the default value of an inherited TSubclassOf<> property on the BP's GeneratedClass CDO.
	 */
	UFUNCTION(BlueprintCallable, Category = "BP Surgery|Helpers")
	static bool OverrideInheritedClassDefault(UBlueprint* Blueprint, FName PropertyName, FString ClassPath);
};
