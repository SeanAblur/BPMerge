#include "BPGraphSurgery.h"

// \-escape special chars that may appear inside the dump format's quoted strings.
// Used consistently across all dump functions. extract_ir.py unescapes via `\\.` or `[^"\\]`.
static FString DumpEscape(const FString& In)
{
	FString Out = In;
	Out.ReplaceInline(TEXT("\\"), TEXT("\\\\"));
	Out.ReplaceInline(TEXT("\""), TEXT("\\\""));
	Out.ReplaceInline(TEXT("\r"), TEXT(""));
	Out.ReplaceInline(TEXT("\n"), TEXT("\\n"));
	return Out;
}

#include "WidgetBlueprint.h"
#include "Kismet/KismetSystemLibrary.h"
#include "Kismet/GameplayStatics.h"
#include "Subsystems/SubsystemBlueprintLibrary.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_CallFunction.h"
#include "K2Node_ComponentBoundEvent.h"
#include "K2Node_GetSubsystem.h"
#include "K2Node_IfThenElse.h"
#include "K2Node_Event.h"
#include "K2Node_VariableGet.h"
#include "K2Node_VariableSet.h"
#include "K2Node_DynamicCast.h"
#include "K2Node_MacroInstance.h"
#include "K2Node_Self.h"
#include "K2Node_MakeStruct.h"
#include "K2Node_BreakStruct.h"
#include "K2Node_BaseMCDelegate.h"
#include "K2Node_CallDelegate.h"
#include "K2Node_AddDelegate.h"
#include "K2Node_RemoveDelegate.h"
#include "K2Node_AssignDelegate.h"
#include "K2Node_ClearDelegate.h"
#include "K2Node_ComponentBoundEvent.h"
#include "K2Node_SwitchEnum.h"
#include "K2Node_SwitchString.h"
#include "K2Node_SwitchInteger.h"
#include "K2Node_Knot.h"
#include "K2Node_GetArrayItem.h"
#include "K2Node_PromotableOperator.h"
#include "K2Node_FormatText.h"
#include "K2Node_ExecutionSequence.h"
#include "K2Node_MakeArray.h"
#include "K2Node_SetFieldsInStruct.h"
#include "K2Node_Select.h"
#include "K2Node_ConstructObjectFromClass.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "GameFramework/Actor.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "EdGraph/EdGraph.h"
#include "EdGraphSchema_K2.h"
#include "Components/Button.h"
#include "Components/PanelWidget.h"
#include "Components/TextBlock.h"
#include "Blueprint/WidgetTree.h"
#include "UObject/UnrealType.h"

static void DumpWidgetRecursive(UWidget* W, int32 Depth, TArray<FString>& Out)
{
	if (!W) return;
	FString Indent = FString::ChrN(Depth * 2, TEXT(' '));
	Out.Add(FString::Printf(TEXT("%s[%s] %s  bIsVariable=%s"),
		*Indent, *W->GetClass()->GetName(), *W->GetName(),
		W->bIsVariable ? TEXT("true") : TEXT("false")));
	if (UPanelWidget* Panel = Cast<UPanelWidget>(W))
	{
		for (int32 i = 0; i < Panel->GetChildrenCount(); ++i)
		{
			DumpWidgetRecursive(Panel->GetChildAt(i), Depth + 1, Out);
		}
	}
}

TArray<FString> UBPGraphSurgery::DumpWidgetHierarchy(UWidgetBlueprint* WidgetBlueprint)
{
	TArray<FString> Lines;
	if (!WidgetBlueprint || !WidgetBlueprint->WidgetTree)
	{
		Lines.Add(TEXT("[ERR] null WBP or WidgetTree"));
		return Lines;
	}
	UWidget* Root = WidgetBlueprint->WidgetTree->RootWidget;
	if (!Root)
	{
		Lines.Add(TEXT("[ERR] null root widget"));
		return Lines;
	}
	Lines.Add(FString::Printf(TEXT("[ROOT] %s (%s)"), *Root->GetName(), *Root->GetClass()->GetName()));
	DumpWidgetRecursive(Root, 0, Lines);
	return Lines;
}

// (CreateOnClickedBoundEvent + PlaceCallFunction file-local helpers moved to
//  BPGraphSurgeryHelpers.cpp — they're consumed only by Inject* helpers there.)

// =========================================================================
// Primitive helpers -- single-op graph manipulation.
// =========================================================================

namespace
{
	UEdGraph* GetFirstUbergraph(UBlueprint* BP)
	{
		if (!BP || BP->UbergraphPages.Num() == 0) return nullptr;
		return BP->UbergraphPages[0];
	}

	// Search by name across all graphs (Ubergraph + Function + Macro + DelegateSignature).
	// If GraphName is empty, returns the first UbergraphPage (back-compat).
	UEdGraph* GetGraphByName(UBlueprint* BP, const FString& GraphName)
	{
		if (!BP) return nullptr;
		if (GraphName.IsEmpty())
		{
			return GetFirstUbergraph(BP);
		}
		auto FindIn = [&GraphName](const TArray<UEdGraph*>& Graphs) -> UEdGraph*
		{
			for (UEdGraph* G : Graphs)
			{
				if (G && G->GetName() == GraphName) return G;
			}
			return nullptr;
		};
		if (UEdGraph* G = FindIn(BP->UbergraphPages)) return G;
		if (UEdGraph* G = FindIn(BP->FunctionGraphs)) return G;
		if (UEdGraph* G = FindIn(BP->MacroGraphs)) return G;
		if (UEdGraph* G = FindIn(BP->DelegateSignatureGraphs)) return G;
		return nullptr;
	}

	UEdGraphNode* FindNodeByName(UEdGraph* Graph, const FString& NodeName)
	{
		if (!Graph) return nullptr;
		for (UEdGraphNode* N : Graph->Nodes)
		{
			if (N && N->GetName() == NodeName) return N;
		}
		return nullptr;
	}

	void FinalizeNodePlacement(UEdGraphNode* Node, int32 PosX, int32 PosY, UEdGraph* Graph)
	{
		Graph->AddNode(Node, /*bFromUI*/ false, /*bSelectNewNode*/ false);
		Node->CreateNewGuid();
		Node->PostPlacedNewNode();
		Node->AllocateDefaultPins();
		Node->NodePosX = PosX;
		Node->NodePosY = PosY;
	}
}

FString UBPGraphSurgery::AddNodeCallFunction(UBlueprint* Blueprint, FString GraphName, FString ClassPath, FName FuncName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) { UE_LOG(LogTemp, Error, TEXT("AddNodeCallFunction: no ubergraph")); return FString(); }

	// "Self" sentinel resolves to the BP's own GeneratedClass — pairs with the
	// `Self.<func>` normalization applied in GetNodeMetaPairs.
	UClass* OwnerClass = (ClassPath == TEXT("Self"))
		? Blueprint->GeneratedClass
		: FindObject<UClass>(nullptr, *ClassPath);
	if (!OwnerClass && ClassPath != TEXT("Self")) OwnerClass = LoadObject<UClass>(nullptr, *ClassPath);
	if (!OwnerClass) { UE_LOG(LogTemp, Error, TEXT("AddNodeCallFunction: class not found %s"), *ClassPath); return FString(); }

	UFunction* Fn = OwnerClass->FindFunctionByName(FuncName);
	// Newly-added functions live on the SKEL class until the BP recompiles. Fall
	// back to the skeleton class when the GeneratedClass lookup misses — typical
	// during a merge sequence where add_graph + add_node are applied together.
	if (!Fn && ClassPath == TEXT("Self") && Blueprint->SkeletonGeneratedClass)
	{
		Fn = Blueprint->SkeletonGeneratedClass->FindFunctionByName(FuncName);
	}
	if (!Fn && ClassPath == TEXT("Self"))
	{
		// Late-bound function — a sibling add_node K2Node_CustomEvent for
		// `FuncName` might not have run yet, so the SKEL hasn't picked it up.
		// Force a refresh and retry once.
		FKismetEditorUtilities::GenerateBlueprintSkeleton(Blueprint, /*bForceRegeneration*/ true);
		if (Blueprint->SkeletonGeneratedClass) Fn = Blueprint->SkeletonGeneratedClass->FindFunctionByName(FuncName);
		if (!Fn && Blueprint->GeneratedClass)  Fn = Blueprint->GeneratedClass->FindFunctionByName(FuncName);
	}
	if (!Fn) { UE_LOG(LogTemp, Error, TEXT("AddNodeCallFunction: fn %s::%s not found"), *ClassPath, *FuncName.ToString()); return FString(); }

	UK2Node_CallFunction* Node = NewObject<UK2Node_CallFunction>(Graph);
	Node->SetFromFunction(Fn);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeBranch(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_IfThenElse* Node = NewObject<UK2Node_IfThenElse>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeCustomEvent(UBlueprint* Blueprint, FString GraphName, FName EventName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	// Idempotent on CustomFunctionName collision — return the existing node's name instead of erroring.
	// Necessary because K2Node_AssignDelegate's PostPlacedNewNode auto-spawns a sub-CustomEvent
	// with CustomFunctionName "<DelegateName>_Event"; when the merge pipeline replays both the
	// AssignDelegate add_node AND the explicit add_node for that auto-spawn customEvent, the
	// second call would otherwise fail and leave id_map[(graph, ir_id)] = "" — producing empty
	// owners in subsequent connect patches and tripping verify_patches_reflected.
	for (UEdGraphNode* N : Graph->Nodes)
	{
		if (UK2Node_CustomEvent* E = Cast<UK2Node_CustomEvent>(N))
		{
			if (E->CustomFunctionName == EventName)
			{
				UE_LOG(LogTemp, Verbose,
					TEXT("AddNodeCustomEvent: '%s' already exists, returning existing node"),
					*EventName.ToString());
				return E->GetName();
			}
		}
	}
	UK2Node_CustomEvent* Node = NewObject<UK2Node_CustomEvent>(Graph);
	Node->CustomFunctionName = EventName;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	// Try-2 in residual-issue isolation: SKEL refresh so subsequent
	// CallFunction(Self.<EventName>) lookups can find this event mid-merge.
	FKismetEditorUtilities::GenerateBlueprintSkeleton(Blueprint, /*bForceRegeneration*/ true);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeEvent(UBlueprint* Blueprint, FString GraphName, FName EventFuncName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UClass* ParentClass = Blueprint->GeneratedClass ? Blueprint->GeneratedClass->GetSuperClass() : Blueprint->ParentClass.Get();
	if (!ParentClass) ParentClass = AActor::StaticClass();

	UK2Node_Event* Node = NewObject<UK2Node_Event>(Graph);
	Node->EventReference.SetExternalMember(EventFuncName, ParentClass);
	Node->bOverrideFunction = true;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

namespace
{
	// Locate `VarName` on the BP itself (NewVariables) or anywhere up its ancestor
	// chain (parent class FProperty, including UMG component pointer properties).
	// Returns nullptr if not found anywhere.
	struct FResolvedVarSource
	{
		bool   bSelfLocal = false;
		UClass* InheritedOwner = nullptr;
	};
	FResolvedVarSource ResolveVarSource(UBlueprint* Blueprint, FName VarName)
	{
		FResolvedVarSource R;
		if (!Blueprint || VarName.IsNone()) return R;
		for (const FBPVariableDescription& V : Blueprint->NewVariables)
		{
			if (V.VarName == VarName) { R.bSelfLocal = true; return R; }
		}
		// UMG widget tree members are exposed as self properties on the BP's
		// GeneratedClass *after* compile. Inside a merge sequence the class hasn't
		// recompiled yet — search the WidgetTree directly so add_node patches
		// against an in-flight component still resolve.
		if (UWidgetBlueprint* WBP = Cast<UWidgetBlueprint>(Blueprint))
		{
			if (WBP->WidgetTree && WBP->WidgetTree->FindWidget(VarName))
			{
				R.bSelfLocal = true;
				return R;
			}
		}
		// Walk both the GeneratedClass *and* the SkeletonGeneratedClass chains.
		// During a merge sequence (multiple add_variable / add_graph patches in
		// flight), only the SKEL chain is refreshed — searching just GeneratedClass
		// misses freshly-added inherited / parent-class members.
		auto WalkChain = [&](UClass* Start) -> UClass* {
			while (Start)
			{
				if (FindFProperty<FProperty>(Start, VarName)) return Start;
				Start = Start->GetSuperClass();
			}
			return nullptr;
		};
		if (UClass* Owner = WalkChain(Blueprint->GeneratedClass)) { R.InheritedOwner = Owner; return R; }
		if (UClass* Owner = WalkChain(Blueprint->SkeletonGeneratedClass)) { R.InheritedOwner = Owner; return R; }
		if (UClass* Owner = WalkChain(Blueprint->ParentClass)) { R.InheritedOwner = Owner; return R; }
		return R;
	}
}

FString UBPGraphSurgery::AddNodeVariableGet(UBlueprint* Blueprint, FString GraphName, FName VarName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	const FResolvedVarSource Src = ResolveVarSource(Blueprint, VarName);
	if (!Src.bSelfLocal && !Src.InheritedOwner)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeVariableGet: var '%s' not found (self+inherited)"), *VarName.ToString());
		return FString();
	}

	UK2Node_VariableGet* Node = NewObject<UK2Node_VariableGet>(Graph);
	if (Src.bSelfLocal)
	{
		Node->VariableReference.SetSelfMember(VarName);
	}
	else
	{
		Node->VariableReference.SetExternalMember(VarName, Src.InheritedOwner);
	}
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeVariableSet(UBlueprint* Blueprint, FString GraphName, FName VarName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	const FResolvedVarSource Src = ResolveVarSource(Blueprint, VarName);
	if (!Src.bSelfLocal && !Src.InheritedOwner)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeVariableSet: var '%s' not found (self+inherited)"), *VarName.ToString());
		return FString();
	}

	UK2Node_VariableSet* Node = NewObject<UK2Node_VariableSet>(Graph);
	if (Src.bSelfLocal)
	{
		Node->VariableReference.SetSelfMember(VarName);
	}
	else
	{
		Node->VariableReference.SetExternalMember(VarName, Src.InheritedOwner);
	}
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

namespace
{
	UClass* ResolveOwnerClass2(UBlueprint* Blueprint, const FString& OwnerClassPath)
	{
		if (!Blueprint) return nullptr;
		if (OwnerClassPath.IsEmpty() || OwnerClassPath == TEXT("Self"))
		{
			return Blueprint->GeneratedClass ? Blueprint->GeneratedClass : Blueprint->ParentClass;
		}
		UClass* C = FindObject<UClass>(nullptr, *OwnerClassPath);
		if (!C) C = LoadObject<UClass>(nullptr, *OwnerClassPath);
		return C;
	}

	template <typename TVarNode>
	FString DoAddVarByClass(UBlueprint* BP, FString GraphName, FName VarName,
	                        FString OwnerClassPath, int32 PosX, int32 PosY, const TCHAR* Fn)
	{
		UEdGraph* Graph = GetGraphByName(BP, GraphName);
		if (!Graph) return FString();
		const bool bSelfReq = OwnerClassPath.IsEmpty() || OwnerClassPath == TEXT("Self");
		TVarNode* Node = NewObject<TVarNode>(Graph);
		if (bSelfReq)
		{
			const FResolvedVarSource Src = ResolveVarSource(BP, VarName);
			if (!Src.bSelfLocal && !Src.InheritedOwner)
			{
				UE_LOG(LogTemp, Error, TEXT("%s: var '%s' not found"), Fn, *VarName.ToString());
				return FString();
			}
			if (Src.bSelfLocal)            Node->VariableReference.SetSelfMember(VarName);
			else                           Node->VariableReference.SetExternalMember(VarName, Src.InheritedOwner);
		}
		else
		{
			UClass* Owner = ResolveOwnerClass2(BP, OwnerClassPath);
			if (!Owner) { UE_LOG(LogTemp, Error, TEXT("%s: owner '%s' not found"), Fn, *OwnerClassPath); return FString(); }
			Node->VariableReference.SetExternalMember(VarName, Owner);
		}
		FinalizeNodePlacement(Node, PosX, PosY, Graph);
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(BP);
		return Node->GetName();
	}
}

FString UBPGraphSurgery::AddNodeVariableGetByClass(UBlueprint* Blueprint, FString GraphName, FName VarName,
                                                  FString OwnerClassPath, int32 PosX, int32 PosY)
{
	return DoAddVarByClass<UK2Node_VariableGet>(Blueprint, GraphName, VarName, OwnerClassPath, PosX, PosY,
	                                            TEXT("AddNodeVariableGetByClass"));
}

FString UBPGraphSurgery::AddNodeVariableSetByClass(UBlueprint* Blueprint, FString GraphName, FName VarName,
                                                  FString OwnerClassPath, int32 PosX, int32 PosY)
{
	return DoAddVarByClass<UK2Node_VariableSet>(Blueprint, GraphName, VarName, OwnerClassPath, PosX, PosY,
	                                            TEXT("AddNodeVariableSetByClass"));
}

FString UBPGraphSurgery::AddNodeDynamicCast(UBlueprint* Blueprint, FString GraphName, FString TargetClassPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	// "Self" sentinel resolves to the BP's own GeneratedClass.
	UClass* Target = (TargetClassPath == TEXT("Self"))
		? Blueprint->GeneratedClass
		: FindObject<UClass>(nullptr, *TargetClassPath);
	if (!Target && TargetClassPath != TEXT("Self")) Target = LoadObject<UClass>(nullptr, *TargetClassPath);
	if (!Target)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeDynamicCast: target class not found %s"), *TargetClassPath);
		return FString();
	}

	UK2Node_DynamicCast* Node = NewObject<UK2Node_DynamicCast>(Graph);
	Node->TargetType = Target;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeMacroInstance(UBlueprint* Blueprint, FString GraphName, FString MacroPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	// MacroPath form: "<bp_path>:<macro_name>" -- for a macro within the same BP, ":<name>" is enough.
	// Or absolute path "/Game/.../BP_Other:MyMacro".
	FString OwningBpPath, MacroName;
	if (!MacroPath.Split(TEXT(":"), &OwningBpPath, &MacroName))
	{
		// No path separator -> assume macro name within the same BP
		MacroName = MacroPath;
		OwningBpPath = FString();
	}

	UBlueprint* OwningBP = Blueprint;
	if (!OwningBpPath.IsEmpty())
	{
		OwningBP = LoadObject<UBlueprint>(nullptr, *OwningBpPath);
		if (!OwningBP)
		{
			UE_LOG(LogTemp, Error, TEXT("AddNodeMacroInstance: owning BP not found %s"), *OwningBpPath);
			return FString();
		}
	}

	UEdGraph* MacroGraph = nullptr;
	for (UEdGraph* G : OwningBP->MacroGraphs)
	{
		if (G && G->GetFName() == FName(*MacroName))
		{
			MacroGraph = G;
			break;
		}
	}
	if (!MacroGraph)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeMacroInstance: macro '%s' not found in %s"),
			*MacroName, *OwningBP->GetPathName());
		return FString();
	}

	UK2Node_MacroInstance* Node = NewObject<UK2Node_MacroInstance>(Graph);
	Node->SetMacroGraph(MacroGraph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeSelf(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_Self* Node = NewObject<UK2Node_Self>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeMakeStruct(UBlueprint* Blueprint, FString GraphName, FString StructPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	UScriptStruct* Struct = FindObject<UScriptStruct>(nullptr, *StructPath);
	if (!Struct) Struct = LoadObject<UScriptStruct>(nullptr, *StructPath);
	if (!Struct)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeMakeStruct: struct not found %s"), *StructPath);
		return FString();
	}

	UK2Node_MakeStruct* Node = NewObject<UK2Node_MakeStruct>(Graph);
	Node->StructType = Struct;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeBreakStruct(UBlueprint* Blueprint, FString GraphName, FString StructPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	UScriptStruct* Struct = FindObject<UScriptStruct>(nullptr, *StructPath);
	if (!Struct) Struct = LoadObject<UScriptStruct>(nullptr, *StructPath);
	if (!Struct)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeBreakStruct: struct not found %s"), *StructPath);
		return FString();
	}

	UK2Node_BreakStruct* Node = NewObject<UK2Node_BreakStruct>(Graph);
	Node->StructType = Struct;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

namespace
{
	// Common delegate node setup -- find the mcdelegate property on owning class by VarName
	// and configure EventReference. Returns false on failure.
	template<typename TNode>
	TNode* SetupDelegateNode(UBlueprint* Blueprint, UEdGraph* Graph, FName DelegateName, int32 PosX, int32 PosY)
	{
		UClass* OwnerClass = Blueprint->GeneratedClass ? Blueprint->GeneratedClass.Get()
		                                              : Blueprint->ParentClass.Get();
		if (!OwnerClass)
		{
			UE_LOG(LogTemp, Error, TEXT("SetupDelegateNode: no owner class for %s"), *DelegateName.ToString());
			return nullptr;
		}
		FMulticastDelegateProperty* DelegateProp = FindFProperty<FMulticastDelegateProperty>(OwnerClass, DelegateName);
		UClass* DelegateOwner = OwnerClass;
		bool bSelfContext = true;
		if (!DelegateProp)
		{
			// Walk component / object properties on the BP — UMG widgets carry
			// multicast delegates (Button.OnHovered, etc.) on the component class
			// itself, not on the owning BP. The non-self-context variant of
			// SetFromProperty handles the indirection.
			for (TFieldIterator<FObjectProperty> PIter(OwnerClass, EFieldIteratorFlags::IncludeSuper); PIter; ++PIter)
			{
				FObjectProperty* OP = *PIter;
				if (!OP || !OP->PropertyClass) continue;
				if (FMulticastDelegateProperty* CompDel = FindFProperty<FMulticastDelegateProperty>(OP->PropertyClass, DelegateName))
				{
					DelegateProp = CompDel;
					DelegateOwner = OP->PropertyClass;
					bSelfContext = false;
					break;
				}
			}
		}
		if (!DelegateProp)
		{
			UE_LOG(LogTemp, Error, TEXT("SetupDelegateNode: delegate '%s' not found on %s (self+components)"),
				*DelegateName.ToString(), *OwnerClass->GetName());
			return nullptr;
		}
		TNode* Node = NewObject<TNode>(Graph);
		Node->SetFromProperty(DelegateProp, bSelfContext, DelegateOwner);
		Node->NodePosX = PosX;
		Node->NodePosY = PosY;
		Graph->AddNode(Node, /*bFromUI*/ false, /*bSelectNewNode*/ false);
		Node->CreateNewGuid();
		// Call AllocateDefaultPins **before** PostPlacedNewNode -- K2Node_AssignDelegate::PostPlacedNewNode
		// invokes GetDelegatePin(). If pins haven't been created, this null-derefs and crashes.
		Node->AllocateDefaultPins();
		Node->PostPlacedNewNode();
		return Node;
	}
}

FString UBPGraphSurgery::AddNodeCallDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_CallDelegate* Node = SetupDelegateNode<UK2Node_CallDelegate>(Blueprint, Graph, DelegateName, PosX, PosY);
	if (!Node) return FString();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeAddDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_AddDelegate* Node = SetupDelegateNode<UK2Node_AddDelegate>(Blueprint, Graph, DelegateName, PosX, PosY);
	if (!Node) return FString();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeRemoveDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_RemoveDelegate* Node = SetupDelegateNode<UK2Node_RemoveDelegate>(Blueprint, Graph, DelegateName, PosX, PosY);
	if (!Node) return FString();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeAssignDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_AssignDelegate* Node = SetupDelegateNode<UK2Node_AssignDelegate>(Blueprint, Graph, DelegateName, PosX, PosY);
	if (!Node) return FString();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeClearDelegate(UBlueprint* Blueprint, FString GraphName, FName DelegateName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_ClearDelegate* Node = SetupDelegateNode<UK2Node_ClearDelegate>(Blueprint, Graph, DelegateName, PosX, PosY);
	if (!Node) return FString();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeComponentBoundEvent(UBlueprint* Blueprint, FString GraphName, FName ComponentName, FName DelegateName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	UClass* OwnerClass = Blueprint->GeneratedClass ? Blueprint->GeneratedClass.Get() : Blueprint->ParentClass.Get();
	if (!OwnerClass)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeComponentBoundEvent: no owner class"));
		return FString();
	}

	// Component property -- UMG WidgetBlueprint BindWidget variable, or Component property on Actor BP
	FObjectProperty* CompProp = FindFProperty<FObjectProperty>(OwnerClass, ComponentName);
	if (!CompProp && Blueprint->SkeletonGeneratedClass)
	{
		CompProp = FindFProperty<FObjectProperty>(Blueprint->SkeletonGeneratedClass, ComponentName);
	}
	UClass* CompClass = nullptr;
	if (CompProp)
	{
		CompClass = CompProp->PropertyClass;
	}
	else if (UWidgetBlueprint* WBP = Cast<UWidgetBlueprint>(Blueprint))
	{
		// Pre-compile widget tree access — the component property hasn't been
		// re-exported to GeneratedClass yet but is reachable via WidgetTree.
		if (WBP->WidgetTree)
		{
			if (UWidget* W = WBP->WidgetTree->FindWidget(ComponentName))
			{
				CompClass = W->GetClass();
			}
		}
	}
	if (!CompClass)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeComponentBoundEvent: component '%s' not found (self+widgettree)"), *ComponentName.ToString());
		return FString();
	}
	FMulticastDelegateProperty* DelegateProp = FindFProperty<FMulticastDelegateProperty>(CompClass, DelegateName);
	if (!DelegateProp)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeComponentBoundEvent: delegate '%s' not found on %s"),
			*DelegateName.ToString(), *CompClass->GetName());
		return FString();
	}

	UK2Node_ComponentBoundEvent* Node = NewObject<UK2Node_ComponentBoundEvent>(Graph);
	if (CompProp)
	{
		Node->InitializeComponentBoundEventParams(CompProp, DelegateProp);
	}
	else
	{
		// WidgetTree-fallback path — set the property names directly so the
		// node identifies the bind target even before recompile exposes the
		// component as a class property.
		Node->ComponentPropertyName = ComponentName;
		Node->DelegatePropertyName  = DelegateName;
		Node->EventReference.SetFromField<UFunction>(DelegateProp->SignatureFunction, /*bIsConsideredSelfContext*/ false);
		Node->CustomFunctionName = FName(*FString::Printf(TEXT("BndEvt__%s_%s_K2Node_ComponentBoundEvent"),
			*ComponentName.ToString(), *DelegateName.ToString()));
	}
	Node->NodePosX = PosX;
	Node->NodePosY = PosY;
	Graph->AddNode(Node, false, false);
	Node->CreateNewGuid();
	Node->PostPlacedNewNode();
	Node->AllocateDefaultPins();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeSwitchEnum(UBlueprint* Blueprint, FString GraphName, FString EnumPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UEnum* Enum = FindObject<UEnum>(nullptr, *EnumPath);
	if (!Enum) Enum = LoadObject<UEnum>(nullptr, *EnumPath);
	if (!Enum)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeSwitchEnum: enum not found %s"), *EnumPath);
		return FString();
	}
	UK2Node_SwitchEnum* Node = NewObject<UK2Node_SwitchEnum>(Graph);
	// UCLASS(MinimalAPI) prevents external linking to SetEnum() -- assign the public Enum member directly
	// then trigger ReconstructNode to generate enum-based case pins.
	Node->Enum = Enum;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	Node->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeSwitchString(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_SwitchString* Node = NewObject<UK2Node_SwitchString>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeSwitchInteger(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_SwitchInteger* Node = NewObject<UK2Node_SwitchInteger>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeKnot(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_Knot* Node = NewObject<UK2Node_Knot>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeGetArrayItem(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_GetArrayItem* Node = NewObject<UK2Node_GetArrayItem>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodePromotableOperator(UBlueprint* Blueprint, FString GraphName, FName OperationName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_PromotableOperator* Node = NewObject<UK2Node_PromotableOperator>(Graph);
	// OperationName is a private FName member; set via reflection to seed the
	// node identity. We then lookup the underlying KismetMathLibrary UFunction
	// and run SetFromFunction so GetTargetFunction() returns it (without that,
	// IR re-extraction sees no function and reports operator=None on round-trip).
	if (FNameProperty* NameProp = FindFProperty<FNameProperty>(UK2Node_PromotableOperator::StaticClass(), TEXT("OperationName")))
	{
		NameProp->SetPropertyValue_InContainer(Node, OperationName);
	}
	if (UClass* MathLib = LoadObject<UClass>(nullptr, TEXT("/Script/Engine.KismetMathLibrary")))
	{
		if (UFunction* Fn = MathLib->FindFunctionByName(OperationName))
		{
			Node->SetFromFunction(Fn);
		}
	}
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	Node->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeFormatText(UBlueprint* Blueprint, FString GraphName, FString Format, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_FormatText* Node = NewObject<UK2Node_FormatText>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	// Set format string then ReconstructNode to spawn one input pin per `{arg}` placeholder.
	if (UEdGraphPin* FormatPin = Node->FindPin(TEXT("Format")))
	{
		FormatPin->DefaultValue = Format;
	}
	Node->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeGetSubsystem(UBlueprint* Blueprint, FString GraphName, FString SubsystemClassPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();

	UClass* SubsystemClass = FindObject<UClass>(nullptr, *SubsystemClassPath);
	if (!SubsystemClass) SubsystemClass = LoadObject<UClass>(nullptr, *SubsystemClassPath);
	if (!SubsystemClass)
	{
		UE_LOG(LogTemp, Error, TEXT("AddNodeGetSubsystem: subsystem class not found %s"), *SubsystemClassPath);
		return FString();
	}

	UK2Node_GetSubsystem* Node = NewObject<UK2Node_GetSubsystem>(Graph);
	Node->Initialize(SubsystemClass);
	Graph->AddNode(Node, /*bFromUI*/ false, /*bSelectNewNode*/ false);
	Node->CreateNewGuid();
	Node->PostPlacedNewNode();
	Node->AllocateDefaultPins();
	Node->NodePosX = PosX;
	Node->NodePosY = PosY;
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

namespace
{
	UEdGraphPin* FindOrSplitPin(UEdGraphNode* Node, FName PinName)
	{
		if (!Node) return nullptr;
		if (UEdGraphPin* Direct = Node->FindPin(PinName)) return Direct;
		FString PinStr = PinName.ToString();
		int32 UnderIdx = INDEX_NONE;
		if (PinStr.FindLastChar(TEXT('_'), UnderIdx) && UnderIdx > 0)
		{
			FString ParentName = PinStr.Left(UnderIdx);
			if (UEdGraphPin* Parent = Node->FindPin(*ParentName))
			{
				if (const UEdGraphSchema_K2* K2 = Cast<UEdGraphSchema_K2>(Node->GetSchema()))
				{
					K2->SplitPin(Parent);
					return Node->FindPin(PinName);
				}
			}
		}
		return nullptr;
	}
}

bool UBPGraphSurgery::ConnectPins(UBlueprint* Blueprint, FString GraphName, FString FromNodeName, FName FromPinName, FString ToNodeName, FName ToPinName)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* From = FindNodeByName(Graph, FromNodeName);
	UEdGraphNode* To = FindNodeByName(Graph, ToNodeName);
	if (!From || !To) { UE_LOG(LogTemp, Error, TEXT("ConnectPins: node lookup failed From=%s To=%s"), *FromNodeName, *ToNodeName); return false; }

	UEdGraphPin* FromPin = FindOrSplitPin(From, FromPinName);
	UEdGraphPin* ToPin   = FindOrSplitPin(To,   ToPinName);
	if (!FromPin || !ToPin)
	{
		UE_LOG(LogTemp, Error, TEXT("ConnectPins: pin lookup failed FromPin=%s ToPin=%s"),
			*FromPinName.ToString(), *ToPinName.ToString());
		return false;
	}
	FromPin->MakeLinkTo(ToPin);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::DisconnectPins(UBlueprint* Blueprint, FString GraphName, FString FromNodeName, FName FromPinName, FString ToNodeName, FName ToPinName)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* From = FindNodeByName(Graph, FromNodeName);
	UEdGraphNode* To = FindNodeByName(Graph, ToNodeName);
	if (!From || !To) return false;
	UEdGraphPin* FromPin = From->FindPin(FromPinName);
	UEdGraphPin* ToPin = To->FindPin(ToPinName);
	if (!FromPin || !ToPin) return false;
	FromPin->BreakLinkTo(ToPin);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SetPinDefault(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName, FString Value)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = FindNodeByName(Graph, NodeName);
	if (!Node) return false;
	UEdGraphPin* Pin = FindOrSplitPin(Node, PinName);
	if (!Pin) return false;
	Pin->DefaultValue = Value;
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SetPinDefaultObject(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName, FString ObjectPath)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = FindNodeByName(Graph, NodeName);
	if (!Node) return false;
	UEdGraphPin* Pin = FindOrSplitPin(Node, PinName);
	if (!Pin) return false;
	// P2-Z: empty path means "clear the default object", not "look up empty
	// path" (which would no-op and silently leave the previous default in place).
	if (ObjectPath.IsEmpty())
	{
		Pin->DefaultObject = nullptr;
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		return true;
	}
	// "Self" sentinel — pairs with the dump-time normalization for staging-path
	// independence. Resolves to the BP's own GeneratedClass.
	UObject* Obj = (ObjectPath == TEXT("Self"))
		? (UObject*)Blueprint->GeneratedClass
		: FindObject<UObject>(nullptr, *ObjectPath);
	if (!Obj && ObjectPath != TEXT("Self")) Obj = LoadObject<UObject>(nullptr, *ObjectPath);
	if (!Obj) { UE_LOG(LogTemp, Error, TEXT("SetPinDefaultObject: object not found %s"), *ObjectPath); return false; }
	Pin->DefaultObject = Obj;
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SetPinDefaultText(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName, FString TextValue)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = FindNodeByName(Graph, NodeName);
	if (!Node) return false;
	UEdGraphPin* Pin = FindOrSplitPin(Node, PinName);
	if (!Pin) return false;
	Pin->DefaultTextValue = FText::FromString(TextValue);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::RemoveNode(UBlueprint* Blueprint, FString GraphName, FString NodeName)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = FindNodeByName(Graph, NodeName);
	if (!Node) return false;
	Graph->RemoveNode(Node);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SetNodePos(UBlueprint* Blueprint, FString GraphName, FString NodeName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = FindNodeByName(Graph, NodeName);
	if (!Node) return false;
	Node->NodePosX = PosX;
	Node->NodePosY = PosY;
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::ReconstructNode(UBlueprint* Blueprint, FString GraphName, FString NodeName)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = FindNodeByName(Graph, NodeName);
	if (!Node) return false;
	Node->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::AddBoolMemberVariable(UBlueprint* Blueprint, FName VarName)
{
	if (!Blueprint || VarName.IsNone()) return false;
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == VarName) return false;
	}
	FEdGraphPinType PinType;
	PinType.PinCategory = UEdGraphSchema_K2::PC_Boolean;
	const bool bAdded = FBlueprintEditorUtils::AddMemberVariable(Blueprint, VarName, PinType);
	if (bAdded) FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return bAdded;
}

namespace
{
	// TypeCategory string -> FEdGraphPinType (UE5.2 PC_*).
	// Resolves SubObjectPath when required (object/class/struct). Returns false on failure (sub-out).
	// `OwningBP` is used to resolve the "Self" sentinel for staging-path-independent IR.
	bool ResolvePinType(const FString& TypeCategory, const FString& SubObjectPath, FEdGraphPinType& OutType,
	                    UBlueprint* OwningBP = nullptr)
	{
		const FString Lc = TypeCategory.ToLower();
		if (Lc == TEXT("bool"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Boolean;
		}
		else if (Lc == TEXT("int") || Lc == TEXT("int32"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Int;
		}
		else if (Lc == TEXT("int64"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Int64;
		}
		else if (Lc == TEXT("float") || Lc == TEXT("real"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Real;
			OutType.PinSubCategory = UEdGraphSchema_K2::PC_Float;
		}
		else if (Lc == TEXT("double"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Real;
			OutType.PinSubCategory = UEdGraphSchema_K2::PC_Double;
		}
		else if (Lc == TEXT("string") || Lc == TEXT("fstring"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_String;
		}
		else if (Lc == TEXT("name") || Lc == TEXT("fname"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Name;
		}
		else if (Lc == TEXT("text") || Lc == TEXT("ftext"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Text;
		}
		else if (Lc == TEXT("object"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Object;
			if (!SubObjectPath.IsEmpty())
			{
				UClass* C = (SubObjectPath == TEXT("Self") && OwningBP)
					? OwningBP->GeneratedClass
					: FindObject<UClass>(nullptr, *SubObjectPath);
				if (!C && SubObjectPath != TEXT("Self")) C = LoadObject<UClass>(nullptr, *SubObjectPath);
				if (!C) return false;
				OutType.PinSubCategoryObject = C;
			}
		}
		else if (Lc == TEXT("class"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Class;
			if (!SubObjectPath.IsEmpty())
			{
				UClass* C = (SubObjectPath == TEXT("Self") && OwningBP)
					? OwningBP->GeneratedClass
					: FindObject<UClass>(nullptr, *SubObjectPath);
				if (!C && SubObjectPath != TEXT("Self")) C = LoadObject<UClass>(nullptr, *SubObjectPath);
				if (!C) return false;
				OutType.PinSubCategoryObject = C;
			}
		}
		else if (Lc == TEXT("struct"))
		{
			OutType.PinCategory = UEdGraphSchema_K2::PC_Struct;
			if (!SubObjectPath.IsEmpty())
			{
				UScriptStruct* S = FindObject<UScriptStruct>(nullptr, *SubObjectPath);
				if (!S) S = LoadObject<UScriptStruct>(nullptr, *SubObjectPath);
				if (!S) return false;
				OutType.PinSubCategoryObject = S;
			}
		}
		else
		{
			return false;
		}
		return true;
	}

	// PinType -> category string (reverse lookup for Dump)
	FString PinTypeToCategoryString(const FEdGraphPinType& T)
	{
		const FName C = T.PinCategory;
		if (C == UEdGraphSchema_K2::PC_Boolean) return TEXT("bool");
		if (C == UEdGraphSchema_K2::PC_Int) return TEXT("int");
		if (C == UEdGraphSchema_K2::PC_Int64) return TEXT("int64");
		if (C == UEdGraphSchema_K2::PC_Real)
		{
			return T.PinSubCategory == UEdGraphSchema_K2::PC_Double ? TEXT("double") : TEXT("float");
		}
		if (C == UEdGraphSchema_K2::PC_String) return TEXT("string");
		if (C == UEdGraphSchema_K2::PC_Name) return TEXT("name");
		if (C == UEdGraphSchema_K2::PC_Text) return TEXT("text");
		if (C == UEdGraphSchema_K2::PC_Object) return TEXT("object");
		if (C == UEdGraphSchema_K2::PC_Class) return TEXT("class");
		if (C == UEdGraphSchema_K2::PC_Struct) return TEXT("struct");
		return C.ToString();
	}
}

namespace
{
	// Apply default value to CDO (string -> property). Call after compile.
	bool ApplyVarDefaultToCDO(UBlueprint* BP, FName VarName, const FString& DefaultValue)
	{
		if (!BP || !BP->GeneratedClass) return false;
		UObject* CDO = BP->GeneratedClass->GetDefaultObject();
		FProperty* Prop = BP->GeneratedClass->FindPropertyByName(VarName);
		if (!Prop || !CDO) return false;
		void* Ptr = Prop->ContainerPtrToValuePtr<void>(CDO);
		Prop->ImportText_Direct(*DefaultValue, Ptr, CDO, PPF_None);
		return true;
	}

	// Read default value from CDO (string-encoded). Use after compile.
	FString ReadVarDefaultFromCDO(UBlueprint* BP, FName VarName)
	{
		if (!BP || !BP->GeneratedClass) return FString();
		UObject* CDO = BP->GeneratedClass->GetDefaultObject();
		FProperty* Prop = BP->GeneratedClass->FindPropertyByName(VarName);
		if (!Prop || !CDO) return FString();
		const void* Ptr = Prop->ContainerPtrToValuePtr<void>(CDO);
		FString Out;
		Prop->ExportText_Direct(Out, Ptr, Ptr, CDO, PPF_None);
		return Out;
	}
}

bool UBPGraphSurgery::AddVariableTyped(UBlueprint* Blueprint, FName VarName,
	FString TypeCategory, FString SubObjectPath, FString DefaultValue)
{
	if (!Blueprint || VarName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("AddVariableTyped: invalid args"));
		return false;
	}
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == VarName)
		{
			UE_LOG(LogTemp, Error, TEXT("AddVariableTyped: '%s' already exists"), *VarName.ToString());
			return false;
		}
	}

	FEdGraphPinType PinType;
	if (!ResolvePinType(TypeCategory, SubObjectPath, PinType, Blueprint))
	{
		UE_LOG(LogTemp, Error, TEXT("AddVariableTyped: unsupported type '%s' (sub='%s')"),
			*TypeCategory, *SubObjectPath);
		return false;
	}

	const bool bAdded = FBlueprintEditorUtils::AddMemberVariable(Blueprint, VarName, PinType);
	if (!bAdded) return false;

	if (!DefaultValue.IsEmpty())
	{
		// Store string in NewVariables (gets moved to CDO at compile time)
		for (FBPVariableDescription& V : Blueprint->NewVariables)
		{
			if (V.VarName == VarName)
			{
				V.DefaultValue = DefaultValue;
				break;
			}
		}
		// Also set on CDO directly -- so it survives after compile
		FKismetEditorUtilities::CompileBlueprint(Blueprint);
		ApplyVarDefaultToCDO(Blueprint, VarName, DefaultValue);
	}

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::AddVariableTypedDeferred(UBlueprint* Blueprint, FName VarName,
	FString TypeCategory, FString SubObjectPath, FString DefaultValue)
{
	if (!Blueprint || VarName.IsNone()) return false;
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == VarName)
		{
			UE_LOG(LogTemp, Error, TEXT("AddVariableTypedDeferred: '%s' already exists"), *VarName.ToString());
			return false;
		}
	}
	FEdGraphPinType PinType;
	if (!ResolvePinType(TypeCategory, SubObjectPath, PinType, Blueprint))
	{
		UE_LOG(LogTemp, Error, TEXT("AddVariableTypedDeferred: unsupported type '%s'"), *TypeCategory);
		return false;
	}
	if (!FBlueprintEditorUtils::AddMemberVariable(Blueprint, VarName, PinType)) return false;
	if (!DefaultValue.IsEmpty())
	{
		for (FBPVariableDescription& V : Blueprint->NewVariables)
		{
			if (V.VarName == VarName) { V.DefaultValue = DefaultValue; break; }
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SyncVariableDefaultsToCDO(UBlueprint* Blueprint)
{
	if (!Blueprint) return false;
	// Caller contract: compile_blueprint must have been called first so GeneratedClass has the new layout.
	// If not compiled, ApplyVarDefaultToCDO silently returns false on missing property -- accumulate the report.
	bool bAllOk = true;
	int32 NumFailed = 0;
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.DefaultValue.IsEmpty()) continue;
		if (!ApplyVarDefaultToCDO(Blueprint, V.VarName, V.DefaultValue))
		{
			UE_LOG(LogTemp, Warning, TEXT("SyncVariableDefaultsToCDO: failed to apply default for var '%s' (compile may not have completed)"),
				*V.VarName.ToString());
			bAllOk = false;
			++NumFailed;
		}
	}
	if (NumFailed > 0)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	else if (Blueprint->NewVariables.Num() > 0)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bAllOk;
}

bool UBPGraphSurgery::RemoveVariableGeneric(UBlueprint* Blueprint, FName VarName)
{
	if (!Blueprint || VarName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("RemoveVariableGeneric: invalid args"));
		return false;
	}
	bool bFound = false;
	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		if (Var.VarName == VarName) { bFound = true; break; }
	}
	if (!bFound)
	{
		UE_LOG(LogTemp, Error, TEXT("RemoveVariableGeneric: variable '%s' not found on %s"),
			*VarName.ToString(), *Blueprint->GetName());
		return false;
	}

	// P2-A: before removing the local variable, rebind any VariableGet/Set node
	// pointing at the SAME-NAMED inherited variable on a parent class. UE's
	// RemoveMemberVariable does not preserve such nodes — they would otherwise
	// be cleaned up at the next compile, even when an inherited variable of the
	// same name exists upstream.
	UClass* InheritedOwner = nullptr;
	{
		UClass* Cls = Blueprint->ParentClass;
		while (Cls)
		{
			if (FindFProperty<FProperty>(Cls, VarName)) { InheritedOwner = Cls; break; }
			Cls = Cls->GetSuperClass();
		}
	}
	if (InheritedOwner)
	{
		TArray<UEdGraph*> AllGraphs;
		Blueprint->GetAllGraphs(AllGraphs);
		int32 Rebound = 0;
		for (UEdGraph* G : AllGraphs)
		{
			if (!G) continue;
			for (UEdGraphNode* N : G->Nodes)
			{
				if (UK2Node_VariableGet* VG = Cast<UK2Node_VariableGet>(N))
				{
					if (VG->VariableReference.GetMemberName() == VarName)
					{
						VG->VariableReference.SetExternalMember(VarName, InheritedOwner);
						++Rebound;
					}
				}
				else if (UK2Node_VariableSet* VS = Cast<UK2Node_VariableSet>(N))
				{
					if (VS->VariableReference.GetMemberName() == VarName)
					{
						VS->VariableReference.SetExternalMember(VarName, InheritedOwner);
						++Rebound;
					}
				}
			}
		}
		if (Rebound > 0)
		{
			UE_LOG(LogTemp, Log, TEXT("RemoveVariableGeneric: rebound %d nodes to inherited '%s' on %s"),
				Rebound, *VarName.ToString(), *InheritedOwner->GetPathName());
		}
	}

	FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, VarName);
	return true;
}

bool UBPGraphSurgery::RenameVariable(UBlueprint* Blueprint, FName OldName, FName NewName)
{
	if (!Blueprint || OldName.IsNone() || NewName.IsNone()) return false;
	if (OldName == NewName) return true;
	FBlueprintEditorUtils::RenameMemberVariable(Blueprint, OldName, NewName);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::OverrideVariableGuid(UBlueprint* Blueprint, FName VarName, FString GuidHexString)
{
	if (!Blueprint || VarName.IsNone()) return false;
	FGuid NewGuid;
	if (!FGuid::ParseExact(GuidHexString, EGuidFormats::Digits, NewGuid))
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideVariableGuid: invalid guid hex %s"), *GuidHexString);
		return false;
	}
	for (FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == VarName)
		{
			V.VarGuid = NewGuid;
			FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
			return true;
		}
	}
	UE_LOG(LogTemp, Error, TEXT("OverrideVariableGuid: var '%s' not found"), *VarName.ToString());
	return false;
}

bool UBPGraphSurgery::SetVariableDefault(UBlueprint* Blueprint, FName VarName, FString DefaultValue)
{
	if (!Blueprint || VarName.IsNone()) return false;
	bool bFound = false;
	for (FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == VarName)
		{
			V.DefaultValue = DefaultValue;
			bFound = true;
			break;
		}
	}
	if (!bFound)
	{
		UE_LOG(LogTemp, Error, TEXT("SetVariableDefault: var '%s' not found"), *VarName.ToString());
		return false;
	}
	// Apply to CDO directly -- so it survives after compile
	FKismetEditorUtilities::CompileBlueprint(Blueprint);
	ApplyVarDefaultToCDO(Blueprint, VarName, DefaultValue);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::AddFunctionGraph(UBlueprint* Blueprint, FName FunctionName)
{
	if (!Blueprint || FunctionName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("AddFunctionGraph: invalid args"));
		return false;
	}
	// Check for graph name collision
	for (UEdGraph* G : Blueprint->FunctionGraphs)
	{
		if (G && G->GetFName() == FunctionName)
		{
			UE_LOG(LogTemp, Error, TEXT("AddFunctionGraph: '%s' already exists"), *FunctionName.ToString());
			return false;
		}
	}

	UEdGraph* NewGraph = FBlueprintEditorUtils::CreateNewGraph(
		Blueprint, FunctionName, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
	if (!NewGraph) return false;

	FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, NewGraph, /*bIsUserCreated*/ true, /*SignatureFromClass*/ nullptr);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	// Mid-merge SKEL refresh: subsequent add_node patches that reference this
	// new function via Self.<func> need it visible on Blueprint->SkeletonGeneratedClass.
	// Without an explicit skeleton refresh AddFunctionGraph leaves it stale until
	// the end-of-sequence compile.
	FKismetEditorUtilities::GenerateBlueprintSkeleton(Blueprint, /*bForceRegeneration*/ true);
	return true;
}

bool UBPGraphSurgery::AddMacroGraph(UBlueprint* Blueprint, FName MacroName)
{
	if (!Blueprint || MacroName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("AddMacroGraph: invalid args"));
		return false;
	}
	for (UEdGraph* G : Blueprint->MacroGraphs)
	{
		if (G && G->GetFName() == MacroName)
		{
			UE_LOG(LogTemp, Error, TEXT("AddMacroGraph: '%s' already exists"), *MacroName.ToString());
			return false;
		}
	}
	UEdGraph* NewGraph = FBlueprintEditorUtils::CreateNewGraph(
		Blueprint, MacroName, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
	if (!NewGraph) return false;
	FBlueprintEditorUtils::AddMacroGraph(Blueprint, NewGraph, /*bIsUserCreated*/ true, /*SignatureFromClass*/ nullptr);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::RemoveMacroGraph(UBlueprint* Blueprint, FName MacroName)
{
	if (!Blueprint || MacroName.IsNone()) return false;
	for (int32 i = 0; i < Blueprint->MacroGraphs.Num(); ++i)
	{
		UEdGraph* G = Blueprint->MacroGraphs[i];
		if (G && G->GetFName() == MacroName)
		{
			FBlueprintEditorUtils::RemoveGraph(Blueprint, G);
			FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
			return true;
		}
	}
	UE_LOG(LogTemp, Error, TEXT("RemoveMacroGraph: '%s' not found"), *MacroName.ToString());
	return false;
}

namespace
{
	UWidget* FindWidgetByName(UWidgetBlueprint* WBP, FName WidgetName)
	{
		if (!WBP || !WBP->WidgetTree) return nullptr;
		TArray<UWidget*> All;
		WBP->WidgetTree->GetAllWidgets(All);
		for (UWidget* W : All)
		{
			if (W && W->GetFName() == WidgetName) return W;
		}
		return nullptr;
	}
}

bool UBPGraphSurgery::SetWidgetProperty(UWidgetBlueprint* WidgetBlueprint, FName WidgetName,
	FName PropertyName, FString Value)
{
	UWidget* W = FindWidgetByName(WidgetBlueprint, WidgetName);
	if (!W)
	{
		UE_LOG(LogTemp, Error, TEXT("SetWidgetProperty: widget '%s' not found"), *WidgetName.ToString());
		return false;
	}
	FProperty* Prop = W->GetClass()->FindPropertyByName(PropertyName);
	if (!Prop)
	{
		UE_LOG(LogTemp, Error, TEXT("SetWidgetProperty: property '%s' not on %s"),
			*PropertyName.ToString(), *W->GetClass()->GetName());
		return false;
	}
	void* Ptr = Prop->ContainerPtrToValuePtr<void>(W);
	Prop->ImportText_Direct(*Value, Ptr, W, PPF_None);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	return true;
}

bool UBPGraphSurgery::AddWidget(UWidgetBlueprint* WidgetBlueprint, FName WidgetName,
	FString ClassPath, FName ParentName)
{
	if (!WidgetBlueprint || !WidgetBlueprint->WidgetTree || WidgetName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("AddWidget: invalid args"));
		return false;
	}
	UClass* WClass = FindObject<UClass>(nullptr, *ClassPath);
	if (!WClass) WClass = LoadObject<UClass>(nullptr, *ClassPath);
	if (!WClass || !WClass->IsChildOf(UWidget::StaticClass()))
	{
		UE_LOG(LogTemp, Error, TEXT("AddWidget: class not found or not UWidget: %s"), *ClassPath);
		return false;
	}
	// Check for widget name collision
	if (FindWidgetByName(WidgetBlueprint, WidgetName))
	{
		UE_LOG(LogTemp, Error, TEXT("AddWidget: widget '%s' already exists"), *WidgetName.ToString());
		return false;
	}

	UWidget* NewW = WidgetBlueprint->WidgetTree->ConstructWidget<UWidget>(WClass, WidgetName);
	if (!NewW) return false;

	if (ParentName.IsNone())
	{
		// Root replacement: if old root exists, remove it explicitly (along with its subtree) to avoid leak.
		if (UWidget* OldRoot = WidgetBlueprint->WidgetTree->RootWidget)
		{
			UE_LOG(LogTemp, Warning, TEXT("AddWidget: replacing root %s with %s -- old subtree removed"),
				*OldRoot->GetName(), *WidgetName.ToString());
			WidgetBlueprint->WidgetTree->RemoveWidget(OldRoot);
		}
		WidgetBlueprint->WidgetTree->RootWidget = NewW;
	}
	else
	{
		UWidget* ParentW = FindWidgetByName(WidgetBlueprint, ParentName);
		UPanelWidget* Panel = Cast<UPanelWidget>(ParentW);
		if (!Panel)
		{
			UE_LOG(LogTemp, Error, TEXT("AddWidget: parent '%s' not a PanelWidget"), *ParentName.ToString());
			return false;
		}
		Panel->AddChild(NewW);
		// Reparent outer: if AddChild changed the outer, restore it to WidgetTree.
		if (NewW->GetOuter() != WidgetBlueprint->WidgetTree)
		{
			NewW->Rename(*WidgetName.ToString(), WidgetBlueprint->WidgetTree, REN_DontCreateRedirectors);
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	return true;
}

bool UBPGraphSurgery::RemoveWidget(UWidgetBlueprint* WidgetBlueprint, FName WidgetName)
{
	UWidget* W = FindWidgetByName(WidgetBlueprint, WidgetName);
	if (!W)
	{
		UE_LOG(LogTemp, Error, TEXT("RemoveWidget: '%s' not found"), *WidgetName.ToString());
		return false;
	}
	if (UPanelWidget* Parent = W->GetParent())
	{
		Parent->RemoveChild(W);
	}
	if (WidgetBlueprint->WidgetTree)
	{
		WidgetBlueprint->WidgetTree->RemoveWidget(W);
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	return true;
}

bool UBPGraphSurgery::SetWidgetSlotProperty(UWidgetBlueprint* WidgetBlueprint, FName WidgetName,
	FName PropertyName, FString Value)
{
	UWidget* W = FindWidgetByName(WidgetBlueprint, WidgetName);
	if (!W || !W->Slot)
	{
		UE_LOG(LogTemp, Error, TEXT("SetWidgetSlotProperty: widget '%s' has no slot"), *WidgetName.ToString());
		return false;
	}
	UPanelSlot* Slot = W->Slot;
	FProperty* Prop = Slot->GetClass()->FindPropertyByName(PropertyName);
	if (!Prop)
	{
		UE_LOG(LogTemp, Error, TEXT("SetWidgetSlotProperty: slot property '%s' not on %s"),
			*PropertyName.ToString(), *Slot->GetClass()->GetName());
		return false;
	}
	void* Ptr = Prop->ContainerPtrToValuePtr<void>(Slot);
	Prop->ImportText_Direct(*Value, Ptr, Slot, PPF_None);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	return true;
}

bool UBPGraphSurgery::AddEventDispatcher(UBlueprint* Blueprint, FName Name)
{
	if (!Blueprint || Name.IsNone()) return false;
	// Check for collision with variable/graph names
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == Name) return false;
	}
	for (UEdGraph* G : Blueprint->DelegateSignatureGraphs)
	{
		if (G && G->GetFName() == Name) return false;
	}

	const UEdGraphSchema_K2* K2Schema = GetDefault<UEdGraphSchema_K2>();

	FEdGraphPinType DelegateType;
	DelegateType.PinCategory = UEdGraphSchema_K2::PC_MCDelegate;
	if (!FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, DelegateType))
	{
		return false;
	}

	UEdGraph* NewGraph = FBlueprintEditorUtils::CreateNewGraph(
		Blueprint, Name, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
	if (!NewGraph)
	{
		FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, Name);
		return false;
	}

	NewGraph->bEditable = false;
	K2Schema->CreateDefaultNodesForGraph(*NewGraph);
	K2Schema->CreateFunctionGraphTerminators(*NewGraph, (UClass*)nullptr);
	K2Schema->AddExtraFunctionFlags(NewGraph, FUNC_BlueprintCallable | FUNC_BlueprintEvent | FUNC_Public);
	K2Schema->MarkFunctionEntryAsEditable(NewGraph, true);

	Blueprint->DelegateSignatureGraphs.Add(NewGraph);

	// Explicitly link the variable's signature to the graph (otherwise the signature edit doesn't persist).
	// (UE's OnAddNewDelegate assumes implicit linking, but missing links have been reported in edge cases)
	UClass* SelfClass = Blueprint->SkeletonGeneratedClass ? Blueprint->SkeletonGeneratedClass : Blueprint->GeneratedClass.Get();
	for (FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == Name)
		{
			V.VarType.PinSubCategoryMemberReference.MemberName = Name;
			V.VarType.PinSubCategoryMemberReference.MemberParent = SelfClass;
			break;
		}
	}

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::RemoveEventDispatcher(UBlueprint* Blueprint, FName Name)
{
	if (!Blueprint || Name.IsNone()) return false;
	UEdGraph* Found = nullptr;
	for (UEdGraph* G : Blueprint->DelegateSignatureGraphs)
	{
		if (G && G->GetFName() == Name) { Found = G; break; }
	}
	if (Found)
	{
		FBlueprintEditorUtils::RemoveGraph(Blueprint, Found, EGraphRemoveFlags::Recompile);
	}
	// Also remove the matching variable (if present)
	bool bHasVar = false;
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		if (V.VarName == Name) { bHasVar = true; break; }
	}
	if (bHasVar)
	{
		FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, Name);
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Found != nullptr || bHasVar;
}

bool UBPGraphSurgery::RemoveFunctionGraph(UBlueprint* Blueprint, FName FunctionName)
{
	if (!Blueprint || FunctionName.IsNone()) return false;
	UEdGraph* Found = nullptr;
	for (UEdGraph* G : Blueprint->FunctionGraphs)
	{
		if (G && G->GetFName() == FunctionName)
		{
			Found = G;
			break;
		}
	}
	if (!Found)
	{
		UE_LOG(LogTemp, Error, TEXT("RemoveFunctionGraph: '%s' not found"), *FunctionName.ToString());
		return false;
	}
	FBlueprintEditorUtils::RemoveGraph(Blueprint, Found, EGraphRemoveFlags::Recompile);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

TArray<FString> UBPGraphSurgery::DumpBlueprintVariables(UBlueprint* Blueprint)
{
	TArray<FString> Lines;
	if (!Blueprint)
	{
		Lines.Add(TEXT("[ERR] null Blueprint"));
		return Lines;
	}

	// Determinism: sort by variable name
	TArray<const FBPVariableDescription*> SortedVars;
	for (const FBPVariableDescription& V : Blueprint->NewVariables)
	{
		SortedVars.Add(&V);
	}
	SortedVars.Sort([](const FBPVariableDescription& A, const FBPVariableDescription& B) {
		return A.VarName.ToString() < B.VarName.ToString();
	});

	Lines.Add(FString::Printf(TEXT("== variables (%d) =="), SortedVars.Num()));
	for (const FBPVariableDescription* V : SortedVars)
	{
		FString SubObj;
		if (UObject* SubObject = V->VarType.PinSubCategoryObject.Get())
		{
			SubObj = SubObject->GetPathName();
		}
		// Read default from CDO (since post-compile, NewVariables[].DefaultValue is reset).
		// Fall back to NewVariables string when there's no CDO or property can't be found.
		FString DefaultStr = ReadVarDefaultFromCDO(Blueprint, V->VarName);
		if (DefaultStr.IsEmpty())
		{
			DefaultStr = V->DefaultValue;
		}
		// Add guid -- rename detection (Phase 2.5)
		Lines.Add(FString::Printf(TEXT("  var[%s] category=%s subobject=%s default=%s guid=%s"),
			*V->VarName.ToString(),
			*PinTypeToCategoryString(V->VarType),
			*SubObj,
			*DefaultStr,
			*V->VarGuid.ToString(EGuidFormats::Digits)));
	}
	return Lines;
}

TArray<FString> UBPGraphSurgery::DumpWidgetProperties(UWidgetBlueprint* WidgetBlueprint)
{
	TArray<FString> Lines;
	if (!WidgetBlueprint || !WidgetBlueprint->WidgetTree)
	{
		Lines.Add(TEXT("[ERR] null WBP or WidgetTree"));
		return Lines;
	}

	TArray<UWidget*> Widgets;
	WidgetBlueprint->WidgetTree->GetAllWidgets(Widgets);

	// Determinism: sort by name
	Widgets.Sort([](const UWidget& A, const UWidget& B) {
		return A.GetName() < B.GetName();
	});

	for (UWidget* W : Widgets)
	{
		if (!W) continue;
		UClass* WClass = W->GetClass();
		UObject* CDO = WClass->GetDefaultObject();

		FString ParentName;
		if (UPanelWidget* P = W->GetParent()) ParentName = P->GetName();
		const bool bIsRoot = (WidgetBlueprint->WidgetTree && WidgetBlueprint->WidgetTree->RootWidget == W);
		// Class is a full path -- consistent representation between built-in (`/Script/UMG.Button`) and user (`/Game/.../W_X.W_X_C`).
		Lines.Add(FString::Printf(TEXT("== widget: %s [%s] parent=%s is_root=%s =="),
			*W->GetName(), *WClass->GetPathName(),
			*ParentName, bIsRoot ? TEXT("true") : TEXT("false")));

		// Widget's own properties -- only those that differ from CDO
		TArray<FProperty*> WidgetProps;
		for (TFieldIterator<FProperty> It(WClass); It; ++It)
		{
			WidgetProps.Add(*It);
		}
		WidgetProps.Sort([](FProperty& A, FProperty& B) {
			return A.GetName() < B.GetName();
		});

		for (FProperty* P : WidgetProps)
		{
			if (!P->HasAnyPropertyFlags(CPF_Edit)) continue;
			if (P->HasAnyPropertyFlags(CPF_Transient)) continue;
			// The Slot property is an instance reference (path) -- paths differ per BP, so merge comparison is meaningless.
			// Slot-specific changes are handled separately under the slot_props area.
			if (P->GetName() == TEXT("Slot")) continue;
			const void* InstVal = P->ContainerPtrToValuePtr<void>(W);
			const void* DefVal = P->ContainerPtrToValuePtr<void>(CDO);
			if (P->Identical(InstVal, DefVal, 0)) continue;

			FString ValStr;
			P->ExportTextItem_Direct(ValStr, InstVal, DefVal, W, PPF_None);
			// Compress multiline values to a single line
			ValStr.ReplaceInline(TEXT("\r"), TEXT(""));
			ValStr.ReplaceInline(TEXT("\n"), TEXT("\\n"));
			Lines.Add(FString::Printf(TEXT("  prop[%s] = %s"), *P->GetName(), *ValStr));
		}

		// Slot property -- only when widget is inside a parent panel
		if (W->Slot)
		{
			UClass* SlotClass = W->Slot->GetClass();
			UObject* SlotCDO = SlotClass->GetDefaultObject();

			TArray<FProperty*> SlotProps;
			for (TFieldIterator<FProperty> It(SlotClass); It; ++It)
			{
				SlotProps.Add(*It);
			}
			SlotProps.Sort([](FProperty& A, FProperty& B) {
				return A.GetName() < B.GetName();
			});

			for (FProperty* P : SlotProps)
			{
				if (!P->HasAnyPropertyFlags(CPF_Edit)) continue;
				if (P->HasAnyPropertyFlags(CPF_Transient)) continue;
				const void* I = P->ContainerPtrToValuePtr<void>(W->Slot);
				const void* D = P->ContainerPtrToValuePtr<void>(SlotCDO);
				if (P->Identical(I, D, 0)) continue;

				FString V;
				P->ExportTextItem_Direct(V, I, D, W->Slot, PPF_None);
				V.ReplaceInline(TEXT("\r"), TEXT(""));
				V.ReplaceInline(TEXT("\n"), TEXT("\\n"));
				Lines.Add(FString::Printf(TEXT("  slot.%s = %s"), *P->GetName(), *V));
			}
		}
	}
	return Lines;
}

FString UBPGraphSurgery::GetBlueprintCompileStatus(UBlueprint* Blueprint)
{
	if (!Blueprint) return TEXT("Unknown");
	switch (Blueprint->Status)
	{
		case BS_UpToDate:             return TEXT("UpToDate");
		case BS_UpToDateWithWarnings: return TEXT("UpToDateWithWarnings");
		case BS_Dirty:                return TEXT("Dirty");
		case BS_Error:                return TEXT("Error");
		case BS_BeingCreated:         return TEXT("BeingCreated");
		case BS_Unknown:
		default:                      return TEXT("Unknown");
	}
}

TArray<FString> UBPGraphSurgery::DumpPinAudit(UBlueprint* Blueprint)
{
	TArray<FString> Lines;
	if (!Blueprint) return Lines;

	auto Process = [&Lines](UEdGraph* G, const TCHAR* Kind)
	{
		if (!G) return;
		for (UEdGraphNode* N : G->Nodes)
		{
			for (UEdGraphPin* P : N->Pins)
			{
				if (P->LinkedTo.Num() > 0) continue;  // linked -> defaults are meaningless

				const bool HasV = !P->DefaultValue.IsEmpty();
				const bool HasT = !P->DefaultTextValue.IsEmpty();
				const bool HasO = (P->DefaultObject != nullptr);
				const bool HasA = !P->AutogeneratedDefaultValue.IsEmpty();
				if (!HasV && !HasT && !HasO && !HasA) continue;

				// P0 fix (review A-#5): apply escaping consistently -- same as DumpAllGraphsRich
				FString DvStr = HasV ? FString::Printf(TEXT("\"%s\""), *DumpEscape(P->DefaultValue)) : TEXT("-");
				FString DtStr = HasT ? FString::Printf(TEXT("\"%s\""), *DumpEscape(P->DefaultTextValue.ToString())) : TEXT("-");
				FString DobjStr = HasO ? FString::Printf(TEXT("\"%s\""), *DumpEscape(P->DefaultObject->GetPathName())) : TEXT("-");
				FString AdvStr = HasA ? FString::Printf(TEXT("\"%s\""), *DumpEscape(P->AutogeneratedDefaultValue)) : TEXT("-");

				Lines.Add(FString::Printf(
					TEXT("pin_audit kind=%s graph=%s node=%s [%s] pin=%s | dv=%s dt=%s dobj=%s adv=%s"),
					Kind, *G->GetName(), *N->GetName(), *N->GetClass()->GetName(),
					*P->PinName.ToString(), *DvStr, *DtStr, *DobjStr, *AdvStr));
			}
		}
	};

	for (UEdGraph* G : Blueprint->UbergraphPages)        Process(G, TEXT("ubergraph"));
	for (UEdGraph* G : Blueprint->FunctionGraphs)        Process(G, TEXT("function"));
	for (UEdGraph* G : Blueprint->MacroGraphs)           Process(G, TEXT("macro"));
	for (UEdGraph* G : Blueprint->DelegateSignatureGraphs) Process(G, TEXT("delegate"));

	return Lines;
}

// Forward decl — definition lives in the anonymous namespace below alongside FillNodeMeta.
namespace
{
	void GetNodeMetaPairs(UEdGraphNode* N, UBlueprint* OwningBP,
	                      TArray<TPair<FString, FString>>& Out);
}

TArray<FString> UBPGraphSurgery::DumpAllGraphsRich(UBlueprint* Blueprint)
{
	TArray<FString> Lines;
	if (!Blueprint) { Lines.Add(TEXT("[ERR] null Blueprint")); return Lines; }

	auto DumpOne = [&Lines, Blueprint](UEdGraph* G, const TCHAR* Kind)
	{
		if (!G) return;
		Lines.Add(FString::Printf(TEXT("== graph[%s]: %s (%d nodes) =="), Kind, *G->GetName(), G->Nodes.Num()));
		for (UEdGraphNode* N : G->Nodes)
		{
			// Skip nodes with empty GetName() -- auto-spawned sub-nodes (e.g. the CustomEvent
			// that K2Node_AssignDelegate creates and wires to its Delegate pin) sometimes have
			// an empty name in UE 5.2.1. Including them in the IR produces empty-id patches and
			// trips verify_patches_reflected. They're owned by their parent node and don't need
			// independent IR representation.
			FString NodeName = N->GetName();
			if (NodeName.IsEmpty())
			{
				UE_LOG(LogTemp, Warning,
					TEXT("DumpAllGraphsRich: skipping node with empty name (class=%s)"),
					*N->GetClass()->GetName());
				continue;
			}

			// Add guid -- rename detection (Phase 2.5)
			Lines.Add(FString::Printf(TEXT("  [%s] %s  pos=(%d,%d) guid=%s"),
				*N->GetClass()->GetName(), *NodeName, N->NodePosX, N->NodePosY,
				*N->NodeGuid.ToString(EGuidFormats::Digits)));

			// meta — uses GetNodeMetaPairs (shared with DumpAllAsJson).
			TArray<TPair<FString, FString>> MetaKV;
			GetNodeMetaPairs(N, Blueprint, MetaKV);
			if (MetaKV.Num() > 0)
			{
				FString MetaLine = TEXT("    meta");
				for (const TPair<FString, FString>& P : MetaKV)
				{
					MetaLine += FString::Printf(TEXT(" %s=\"%s\""), *P.Key, *P.Value);
				}
				Lines.Add(MetaLine);
			}

			for (UEdGraphPin* P : N->Pins)
			{
				FString LinksStr;
				for (int32 LIdx = 0; LIdx < P->LinkedTo.Num(); ++LIdx)
				{
					UEdGraphPin* L = P->LinkedTo[LIdx];
					UEdGraphNode* OwningNode = L->GetOwningNode();
					if (!OwningNode || OwningNode->GetName().IsEmpty())
					{
						// Skip links whose other end is an auto-spawned empty-name node
						// (matches the empty-name-node skip above).
						continue;
					}
					LinksStr += FString::Printf(TEXT("%s.%s@%d "),
						*OwningNode->GetName(), *L->PinName.ToString(), LIdx);
				}
				// Unify defaults with quote + DumpEscape — all default forms (value/text/obj) escape consistently.
				FString TextSfx, ObjSfx;
				if (!P->DefaultTextValue.IsEmpty())
				{
					TextSfx = FString::Printf(TEXT(" text=\"%s\""), *DumpEscape(P->DefaultTextValue.ToString()));
				}
				if (P->DefaultObject)
				{
					ObjSfx = FString::Printf(TEXT(" obj=\"%s\""), *DumpEscape(P->DefaultObject->GetPathName()));
				}
				Lines.Add(FString::Printf(TEXT("    pin[%s] dir=%d default=\"%s\"%s%s -> %s"),
					*P->PinName.ToString(), (int32)P->Direction, *DumpEscape(P->DefaultValue),
					*TextSfx, *ObjSfx, *LinksStr));
			}
		}
	};

	for (UEdGraph* G : Blueprint->UbergraphPages)        DumpOne(G, TEXT("ubergraph"));
	for (UEdGraph* G : Blueprint->FunctionGraphs)        DumpOne(G, TEXT("function"));
	for (UEdGraph* G : Blueprint->MacroGraphs)           DumpOne(G, TEXT("macro"));
	for (UEdGraph* G : Blueprint->DelegateSignatureGraphs) DumpOne(G, TEXT("delegate"));

	return Lines;
}

// ============================================================================
// JSON IR dump — single-call canonical IR producer.
// Replaces the regex-parsed line-based pipeline. Mirrors the IR v4 schema
// produced by lib/extract_ir.py from the line-based dumps; this version
// emits the same structure directly without a parsing step.
// ============================================================================

namespace
{
	// Single source of truth for per-K2Node meta extraction. Returns ordered
	// (key, value) pairs. Order matters for line-dump determinism (older callers
	// expect cascade-order keys). Used by:
	//   - FillNodeMeta (writes into a JSON object — DumpAllAsJson)
	//   - DumpAllGraphsRich (formats as `meta key="value" ...` line)
	void GetNodeMetaPairs(UEdGraphNode* N, UBlueprint* OwningBP,
	                      TArray<TPair<FString, FString>>& Out)
	{
		// PromotableOperator subclass-of-CallFunction must be checked first —
		// otherwise the parent branch grabs it and emits `function` instead of
		// the operator-specific `operator` meta key.
		if (UK2Node_PromotableOperator* PO = Cast<UK2Node_PromotableOperator>(N))
		{
			if (UFunction* Fn = PO->GetTargetFunction())
			{
				Out.Emplace(TEXT("operator"), Fn->GetName());
			}
		}
		else if (UK2Node_CallFunction* CF = Cast<UK2Node_CallFunction>(N))
		{
			if (UFunction* Fn = CF->GetTargetFunction())
			{
				if (UClass* Owner = Fn->GetOuterUClass())
				{
					// BP-internal function: the owner is one of the BP's own
					// generated/skeleton classes, whose path includes the BP's
					// asset location. That makes the IR non-deterministic when
					// the same BP is staged under different paths (e.g. _swap_a
					// vs _swap_b during a merge). Normalize self-calls to "Self".
					FString OwnerPath;
					if (OwningBP && (Owner == OwningBP->GeneratedClass
						|| Owner == OwningBP->SkeletonGeneratedClass))
					{
						OwnerPath = TEXT("Self");
					}
					else
					{
						OwnerPath = Owner->GetPathName();
					}
					Out.Emplace(TEXT("function"),
						FString::Printf(TEXT("%s.%s"), *OwnerPath, *Fn->GetName()));
				}
			}
		}
		else if (UK2Node_VariableGet* VG = Cast<UK2Node_VariableGet>(N))
		{
			Out.Emplace(TEXT("variable"), VG->VariableReference.GetMemberName().ToString());
			Out.Emplace(TEXT("op"), TEXT("get"));
			// MemberParentClass takes precedence over IsSelfContext — a self-context
			// VariableGet whose Self pin is wired to an external BP instance still
			// resolves the variable on that external class.
			FString OwnerPath;
			if (UClass* MP = VG->VariableReference.GetMemberParentClass())
			{
				OwnerPath = (OwningBP && (MP == OwningBP->GeneratedClass || MP == OwningBP->SkeletonGeneratedClass))
					? FString(TEXT("Self")) : MP->GetPathName();
			}
			else if (VG->VariableReference.IsSelfContext())
			{
				OwnerPath = TEXT("Self");
			}
			Out.Emplace(TEXT("variable_class"), OwnerPath);
		}
		else if (UK2Node_VariableSet* VS = Cast<UK2Node_VariableSet>(N))
		{
			Out.Emplace(TEXT("variable"), VS->VariableReference.GetMemberName().ToString());
			Out.Emplace(TEXT("op"), TEXT("set"));
			FString OwnerPath;
			if (UClass* MP = VS->VariableReference.GetMemberParentClass())
			{
				OwnerPath = (OwningBP && (MP == OwningBP->GeneratedClass || MP == OwningBP->SkeletonGeneratedClass))
					? FString(TEXT("Self")) : MP->GetPathName();
			}
			else if (VS->VariableReference.IsSelfContext())
			{
				OwnerPath = TEXT("Self");
			}
			Out.Emplace(TEXT("variable_class"), OwnerPath);
		}
		else if (UK2Node_CustomEvent* CE = Cast<UK2Node_CustomEvent>(N))
		{
			Out.Emplace(TEXT("event_name"), CE->CustomFunctionName.ToString());
		}
		// ComponentBoundEvent subclass-of-Event must be checked before Event — otherwise
		// the parent branch grabs it and emits event_func/parent_class instead of
		// the component-specific component_name/delegate_name pair.
		else if (UK2Node_ComponentBoundEvent* CBE = Cast<UK2Node_ComponentBoundEvent>(N))
		{
			Out.Emplace(TEXT("component_name"), CBE->ComponentPropertyName.ToString());
			Out.Emplace(TEXT("delegate_name"), CBE->DelegatePropertyName.ToString());
		}
		else if (UK2Node_Event* Ev = Cast<UK2Node_Event>(N))
		{
			Out.Emplace(TEXT("event_func"), Ev->EventReference.GetMemberName().ToString());
			FString ParentPath;
			if (UClass* Pc = Ev->EventReference.GetMemberParentClass())
			{
				ParentPath = Pc->GetPathName();
			}
			Out.Emplace(TEXT("parent_class"), ParentPath);
		}
		else if (UK2Node_DynamicCast* DC = Cast<UK2Node_DynamicCast>(N))
		{
			FString TargetPath;
			if (UClass* T = DC->TargetType)
			{
				if (OwningBP && (T == OwningBP->GeneratedClass || T == OwningBP->SkeletonGeneratedClass))
				{
					TargetPath = TEXT("Self");
				}
				else
				{
					TargetPath = T->GetPathName();
				}
			}
			Out.Emplace(TEXT("target_class"), TargetPath);
		}
		else if (UK2Node_GetSubsystem* GS = Cast<UK2Node_GetSubsystem>(N))
		{
			// CustomClass is protected — work around via the ResultPin's type.
			FString SubPath;
			if (UEdGraphPin* RP = GS->GetResultPin())
			{
				if (UClass* SC = Cast<UClass>(RP->PinType.PinSubCategoryObject.Get()))
				{
					SubPath = SC->GetPathName();
				}
			}
			Out.Emplace(TEXT("subsystem_class"), SubPath);
		}
		else if (UK2Node_MacroInstance* MI = Cast<UK2Node_MacroInstance>(N))
		{
			FString MacroPath;
			if (UEdGraph* MG = MI->GetMacroGraph())
			{
				UBlueprint* MacroBP = FBlueprintEditorUtils::FindBlueprintForGraphChecked(MG);
				if (MacroBP && MacroBP != OwningBP)
				{
					MacroPath = FString::Printf(TEXT("%s:%s"), *MacroBP->GetPathName(), *MG->GetName());
				}
				else
				{
					MacroPath = FString::Printf(TEXT(":%s"), *MG->GetName());
				}
			}
			Out.Emplace(TEXT("macro_path"), MacroPath);
		}
		else if (UK2Node_MakeStruct* MS = Cast<UK2Node_MakeStruct>(N))
		{
			Out.Emplace(TEXT("struct_path"),
				MS->StructType ? MS->StructType->GetPathName() : FString());
		}
		else if (UK2Node_SetFieldsInStruct* SF = Cast<UK2Node_SetFieldsInStruct>(N))
		{
			Out.Emplace(TEXT("struct_path"),
				SF->StructType ? SF->StructType->GetPathName() : FString());
		}
		else if (UK2Node_BreakStruct* BS = Cast<UK2Node_BreakStruct>(N))
		{
			Out.Emplace(TEXT("struct_path"),
				BS->StructType ? BS->StructType->GetPathName() : FString());
		}
		else if (UK2Node_BaseMCDelegate* DG = Cast<UK2Node_BaseMCDelegate>(N))
		{
			// Covers Call/Add/Remove/Assign/Clear delegate (all derived from BaseMCDelegate).
			Out.Emplace(TEXT("delegate_name"), DG->DelegateReference.GetMemberName().ToString());
		}
		else if (UK2Node_SwitchEnum* SE = Cast<UK2Node_SwitchEnum>(N))
		{
			Out.Emplace(TEXT("enum_path"),
				SE->GetEnum() ? SE->GetEnum()->GetPathName() : FString());
		}
		else if (N && N->GetClass()->GetName() == TEXT("K2Node_CreateWidget"))
		{
			FString ClassPath;
			if (UK2Node_ConstructObjectFromClass* CO = Cast<UK2Node_ConstructObjectFromClass>(N))
			{
				if (UEdGraphPin* ClassPin = CO->GetClassPin())
				{
					if (ClassPin->DefaultObject)
					{
						UObject* Def = ClassPin->DefaultObject;
						if (OwningBP && (Def == OwningBP->GeneratedClass || Def == OwningBP->SkeletonGeneratedClass))
						{
							ClassPath = TEXT("Self");
						}
						else
						{
							ClassPath = Def->GetPathName();
						}
					}
				}
			}
			Out.Emplace(TEXT("widget_class"), ClassPath);
		}
		else if (UK2Node_FormatText* FT = Cast<UK2Node_FormatText>(N))
		{
			// Format string lives on the Format pin's DefaultValue.
			if (UEdGraphPin* FormatPin = FT->FindPin(TEXT("Format")))
			{
				Out.Emplace(TEXT("format"), FormatPin->DefaultValue);
			}
		}
		// Self / SwitchString / SwitchInteger / IfThenElse / Knot / GetArrayItem: no meta needed.
	}

	// Wrapper kept for the JSON dump call site.
	void FillNodeMeta(UEdGraphNode* N, TSharedRef<FJsonObject>& MetaObj, UBlueprint* OwningBP)
	{
		TArray<TPair<FString, FString>> KV;
		GetNodeMetaPairs(N, OwningBP, KV);
		for (const TPair<FString, FString>& P : KV)
		{
			MetaObj->SetStringField(P.Key, P.Value);
		}
	}
}

FString UBPGraphSurgery::DumpAllAsJson(UBlueprint* Blueprint)
{
	if (!Blueprint)
	{
		return TEXT("{}");
	}

	TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
	Root->SetNumberField(TEXT("version"), 4);

	// ---- graphs ----
	TSharedRef<FJsonObject> GraphsObj = MakeShared<FJsonObject>();

	auto AddGraph = [&](UEdGraph* G, const TCHAR* Kind)
	{
		if (!G) return;

		TSharedRef<FJsonObject> GraphObj = MakeShared<FJsonObject>();
		GraphObj->SetStringField(TEXT("kind"), Kind);

		TSharedRef<FJsonObject> NodesObj = MakeShared<FJsonObject>();
		TArray<TSharedPtr<FJsonValue>> LinksArr;

		for (UEdGraphNode* N : G->Nodes)
		{
			// Same skip rule as DumpAllGraphsRich — auto-spawned sub-nodes (e.g. AssignDelegate's
			// internal CustomEvent) sometimes have empty GetName() in UE 5.2.1; including them
			// produces empty-id patches that trip verify.
			FString NodeName = N->GetName();
			if (NodeName.IsEmpty()) continue;

			TSharedRef<FJsonObject> NodeObj = MakeShared<FJsonObject>();
			NodeObj->SetStringField(TEXT("class"), N->GetClass()->GetName());

			TArray<TSharedPtr<FJsonValue>> PosArr;
			PosArr.Add(MakeShared<FJsonValueNumber>(N->NodePosX));
			PosArr.Add(MakeShared<FJsonValueNumber>(N->NodePosY));
			NodeObj->SetArrayField(TEXT("pos"), PosArr);

			NodeObj->SetStringField(TEXT("guid"), N->NodeGuid.ToString(EGuidFormats::Digits));

			TSharedRef<FJsonObject> MetaObj = MakeShared<FJsonObject>();
			FillNodeMeta(N, MetaObj, Blueprint);
			NodeObj->SetObjectField(TEXT("meta"), MetaObj);

			TSharedRef<FJsonObject> PinsObj = MakeShared<FJsonObject>();
			for (UEdGraphPin* P : N->Pins)
			{
				TSharedRef<FJsonObject> PinObj = MakeShared<FJsonObject>();
				PinObj->SetNumberField(TEXT("dir"), (int32)P->Direction);
				PinObj->SetStringField(TEXT("default"), P->DefaultValue);
				if (!P->DefaultTextValue.IsEmpty())
				{
					PinObj->SetStringField(TEXT("default_text"), P->DefaultTextValue.ToString());
				}
				if (P->DefaultObject)
				{
					// "Self" normalization for self-referencing default objects
					// (BP class / SKEL class / CDO of either) — see GetNodeMetaPairs.
					UObject* Def = P->DefaultObject;
					FString DefaultObjStr;
					if (Blueprint && (Def == Blueprint->GeneratedClass
						|| Def == Blueprint->SkeletonGeneratedClass
						|| (Blueprint->GeneratedClass && Def == Blueprint->GeneratedClass->GetDefaultObject())
						|| (Blueprint->SkeletonGeneratedClass && Def == Blueprint->SkeletonGeneratedClass->GetDefaultObject())))
					{
						DefaultObjStr = TEXT("Self");
					}
					else
					{
						DefaultObjStr = Def->GetPathName();
					}
					PinObj->SetStringField(TEXT("default_object"), DefaultObjStr);
				}
				// P2-B.2 — pin metadata depth. Visual / behavioural attributes that
				// are part of the pin schema but not its connection/value. Emitted
				// only when non-default to keep the IR diff minimal.
				if (P->bAdvancedView)
				{
					PinObj->SetBoolField(TEXT("advanced"), true);
				}
				if (P->bHidden)
				{
					PinObj->SetBoolField(TEXT("hidden"), true);
				}
				if (P->bOrphanedPin)
				{
					PinObj->SetBoolField(TEXT("orphaned"), true);
				}
				if (!P->PinFriendlyName.IsEmpty())
				{
					PinObj->SetStringField(TEXT("friendly_name"), P->PinFriendlyName.ToString());
				}
				PinsObj->SetObjectField(P->PinName.ToString(), PinObj);

				// Emit links from output pins only (graph link list dedup).
				if (P->Direction == EGPD_Output)
				{
					for (int32 LIdx = 0; LIdx < P->LinkedTo.Num(); ++LIdx)
					{
						UEdGraphPin* L = P->LinkedTo[LIdx];
						UEdGraphNode* OwningNode = L ? L->GetOwningNode() : nullptr;
						if (!OwningNode || OwningNode->GetName().IsEmpty()) continue;

						TSharedRef<FJsonObject> LinkObj = MakeShared<FJsonObject>();
						TArray<TSharedPtr<FJsonValue>> FromArr;
						FromArr.Add(MakeShared<FJsonValueString>(NodeName));
						FromArr.Add(MakeShared<FJsonValueString>(P->PinName.ToString()));
						LinkObj->SetArrayField(TEXT("from"), FromArr);
						LinkObj->SetNumberField(TEXT("from_idx"), LIdx);
						TArray<TSharedPtr<FJsonValue>> ToArr;
						ToArr.Add(MakeShared<FJsonValueString>(OwningNode->GetName()));
						ToArr.Add(MakeShared<FJsonValueString>(L->PinName.ToString()));
						LinkObj->SetArrayField(TEXT("to"), ToArr);
						LinksArr.Add(MakeShared<FJsonValueObject>(LinkObj));
					}
				}
			}
			NodeObj->SetObjectField(TEXT("pins"), PinsObj);

			NodesObj->SetObjectField(NodeName, NodeObj);
		}

		GraphObj->SetObjectField(TEXT("nodes"), NodesObj);
		GraphObj->SetArrayField(TEXT("links"), LinksArr);
		GraphsObj->SetObjectField(G->GetName(), GraphObj);
	};

	for (UEdGraph* G : Blueprint->UbergraphPages)        AddGraph(G, TEXT("ubergraph"));
	for (UEdGraph* G : Blueprint->FunctionGraphs)        AddGraph(G, TEXT("function"));
	for (UEdGraph* G : Blueprint->MacroGraphs)           AddGraph(G, TEXT("macro"));
	for (UEdGraph* G : Blueprint->DelegateSignatureGraphs) AddGraph(G, TEXT("delegate"));

	Root->SetObjectField(TEXT("graphs"), GraphsObj);

	// ---- variables ----
	TSharedRef<FJsonObject> VarsObj = MakeShared<FJsonObject>();
	{
		TArray<const FBPVariableDescription*> SortedVars;
		for (const FBPVariableDescription& V : Blueprint->NewVariables)
		{
			SortedVars.Add(&V);
		}
		SortedVars.Sort([](const FBPVariableDescription& A, const FBPVariableDescription& B) {
			return A.VarName.ToString() < B.VarName.ToString();
		});
		for (const FBPVariableDescription* V : SortedVars)
		{
			FString SubObj;
			if (UObject* SubObject = V->VarType.PinSubCategoryObject.Get())
			{
				// "Self" normalization: if the variable's subobject points at the
				// BP's own GeneratedClass (or its CDO), the path includes the BP's
				// staging location, breaking determinism across merges. Collapse
				// to "Self".
				if (Blueprint && (SubObject == Blueprint->GeneratedClass
					|| SubObject == Blueprint->SkeletonGeneratedClass
					|| (Blueprint->GeneratedClass && SubObject == Blueprint->GeneratedClass->GetDefaultObject())))
				{
					SubObj = TEXT("Self");
				}
				else
				{
					SubObj = SubObject->GetPathName();
				}
			}
			FString DefaultStr = ReadVarDefaultFromCDO(Blueprint, V->VarName);
			if (DefaultStr.IsEmpty())
			{
				DefaultStr = V->DefaultValue;
			}
			TSharedRef<FJsonObject> VarObj = MakeShared<FJsonObject>();
			VarObj->SetStringField(TEXT("category"), PinTypeToCategoryString(V->VarType));
			VarObj->SetStringField(TEXT("subobject"), SubObj);
			VarObj->SetStringField(TEXT("default"), DefaultStr);
			VarObj->SetStringField(TEXT("guid"), V->VarGuid.ToString(EGuidFormats::Digits));
			VarsObj->SetObjectField(V->VarName.ToString(), VarObj);
		}
	}
	Root->SetObjectField(TEXT("variables"), VarsObj);

	// ---- widgets (only WidgetBlueprint) ----
	TSharedRef<FJsonObject> WidgetsObj = MakeShared<FJsonObject>();
	if (UWidgetBlueprint* WBP = Cast<UWidgetBlueprint>(Blueprint))
	{
		if (WBP->WidgetTree)
		{
			TArray<UWidget*> Widgets;
			WBP->WidgetTree->GetAllWidgets(Widgets);
			Widgets.Sort([](const UWidget& A, const UWidget& B) { return A.GetName() < B.GetName(); });

			for (UWidget* W : Widgets)
			{
				if (!W) continue;
				UClass* WClass = W->GetClass();
				UObject* CDO = WClass->GetDefaultObject();
				FString ParentName;
				if (UPanelWidget* P = W->GetParent()) ParentName = P->GetName();
				const bool bIsRoot = (WBP->WidgetTree->RootWidget == W);

				TSharedRef<FJsonObject> WObj = MakeShared<FJsonObject>();
				WObj->SetStringField(TEXT("class"), WClass->GetPathName());
				WObj->SetStringField(TEXT("parent"), ParentName);
				WObj->SetBoolField(TEXT("is_root"), bIsRoot);

				TSharedRef<FJsonObject> PropsObj = MakeShared<FJsonObject>();
				TArray<FProperty*> WidgetProps;
				for (TFieldIterator<FProperty> It(WClass); It; ++It) { WidgetProps.Add(*It); }
				WidgetProps.Sort([](FProperty& A, FProperty& B) { return A.GetName() < B.GetName(); });

				for (FProperty* P : WidgetProps)
				{
					if (!P->HasAnyPropertyFlags(CPF_Edit)) continue;
					if (P->HasAnyPropertyFlags(CPF_Transient)) continue;
					if (P->GetName() == TEXT("Slot")) continue;
					const void* InstVal = P->ContainerPtrToValuePtr<void>(W);
					const void* DefVal = P->ContainerPtrToValuePtr<void>(CDO);
					if (P->Identical(InstVal, DefVal, 0)) continue;

					FString ValStr;
					P->ExportTextItem_Direct(ValStr, InstVal, DefVal, W, PPF_None);
					ValStr.ReplaceInline(TEXT("\r"), TEXT(""));
					ValStr.ReplaceInline(TEXT("\n"), TEXT("\\n"));
					PropsObj->SetStringField(P->GetName(), ValStr);
				}
				WObj->SetObjectField(TEXT("props"), PropsObj);

				TSharedRef<FJsonObject> SlotPropsObj = MakeShared<FJsonObject>();
				if (W->Slot)
				{
					UClass* SlotClass = W->Slot->GetClass();
					UObject* SlotCDO = SlotClass->GetDefaultObject();
					TArray<FProperty*> SlotProps;
					for (TFieldIterator<FProperty> It(SlotClass); It; ++It) { SlotProps.Add(*It); }
					SlotProps.Sort([](FProperty& A, FProperty& B) { return A.GetName() < B.GetName(); });

					for (FProperty* P : SlotProps)
					{
						if (!P->HasAnyPropertyFlags(CPF_Edit)) continue;
						if (P->HasAnyPropertyFlags(CPF_Transient)) continue;
						const void* I = P->ContainerPtrToValuePtr<void>(W->Slot);
						const void* D = P->ContainerPtrToValuePtr<void>(SlotCDO);
						if (P->Identical(I, D, 0)) continue;

						FString V;
						P->ExportTextItem_Direct(V, I, D, W->Slot, PPF_None);
						V.ReplaceInline(TEXT("\r"), TEXT(""));
						V.ReplaceInline(TEXT("\n"), TEXT("\\n"));
						SlotPropsObj->SetStringField(P->GetName(), V);
					}
				}
				WObj->SetObjectField(TEXT("slot_props"), SlotPropsObj);

				WidgetsObj->SetObjectField(W->GetName(), WObj);
			}
		}
	}
	Root->SetObjectField(TEXT("widgets"), WidgetsObj);

	FString Out;
	TSharedRef<TJsonWriter<TCHAR>> Writer = TJsonWriterFactory<TCHAR>::Create(&Out);
	FJsonSerializer::Serialize(Root, Writer);
	return Out;
}

// =========================================================================
// /Primitive helpers
// =========================================================================


// =========================================================================
// Class settings (P2-A) -- parent class + implemented interfaces.
// =========================================================================

namespace
{
	UClass* ResolveClassFromPath(const FString& Path)
	{
		if (Path.IsEmpty()) return nullptr;
		// Engine/cpp class: "/Script/Module.ClassName"
		// BP-generated class: "/Game/.../X.X_C"
		UClass* Cls = LoadObject<UClass>(nullptr, *Path);
		if (Cls) return Cls;
		// Fallback: FindObject (asset already loaded)
		return FindObject<UClass>(nullptr, *Path);
	}
}

FString UBPGraphSurgery::DumpClassSettings(UBlueprint* Blueprint)
{
	TSharedPtr<FJsonObject> Root = MakeShared<FJsonObject>();
	if (!Blueprint)
	{
		FString Out; TSharedRef<TJsonWriter<TCHAR>> W = TJsonWriterFactory<TCHAR>::Create(&Out);
		FJsonSerializer::Serialize(Root.ToSharedRef(), W);
		return Out;
	}

	const UClass* PC = Blueprint->ParentClass;
	Root->SetStringField(TEXT("parent_class"), PC ? PC->GetPathName() : FString());

	TArray<TSharedPtr<FJsonValue>> Ifaces;
	for (const FBPInterfaceDescription& Desc : Blueprint->ImplementedInterfaces)
	{
		if (Desc.Interface)
		{
			Ifaces.Add(MakeShared<FJsonValueString>(Desc.Interface->GetPathName()));
		}
	}
	Root->SetArrayField(TEXT("interfaces"), Ifaces);

	FString Out;
	TSharedRef<TJsonWriter<TCHAR>> Writer = TJsonWriterFactory<TCHAR>::Create(&Out);
	FJsonSerializer::Serialize(Root.ToSharedRef(), Writer);
	return Out;
}

bool UBPGraphSurgery::SetBlueprintParentClass(UBlueprint* Blueprint, FString NewParentClassPath)
{
	if (!Blueprint) return false;
	UClass* NewParent = ResolveClassFromPath(NewParentClassPath);
	if (!NewParent)
	{
		UE_LOG(LogTemp, Warning, TEXT("SetBlueprintParentClass: could not resolve class %s"), *NewParentClassPath);
		return false;
	}
	if (Blueprint->ParentClass == NewParent) return true; // idempotent

	Blueprint->Modify();
	Blueprint->ParentClass = NewParent;
	// Compile is necessary so the new parent's UClass (and its UPROPERTY chain)
	// becomes reachable through Blueprint->GeneratedClass. Without it, downstream
	// SetExternalMember(... ParentClass) attaches to a class the recompiled BP
	// won't accept. Subsequent set_node_meta + remove_variable patches restore
	// the individual nodes/variables to a consistent state.
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	FKismetEditorUtilities::CompileBlueprint(Blueprint);
	return true;
}

bool UBPGraphSurgery::AddBlueprintInterface(UBlueprint* Blueprint, FString InterfaceClassPath)
{
	if (!Blueprint) return false;
	UClass* IfaceCls = ResolveClassFromPath(InterfaceClassPath);
	if (!IfaceCls) return false;
	// Idempotent.
	for (const FBPInterfaceDescription& D : Blueprint->ImplementedInterfaces)
	{
		if (D.Interface == IfaceCls) return true;
	}
	return FBlueprintEditorUtils::ImplementNewInterface(Blueprint, FTopLevelAssetPath(IfaceCls));
}

bool UBPGraphSurgery::RemoveBlueprintInterface(UBlueprint* Blueprint, FString InterfaceClassPath)
{
	if (!Blueprint) return false;
	UClass* IfaceCls = ResolveClassFromPath(InterfaceClassPath);
	if (!IfaceCls) return false;
	FBlueprintEditorUtils::RemoveInterface(Blueprint, FTopLevelAssetPath(IfaceCls), /*bPreserveFunctions*/false);
	return true;
}

bool UBPGraphSurgery::SetVariableNodeReference(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName NewVarName)
{
	if (!Blueprint) return false;
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = nullptr;
	for (UEdGraphNode* N : Graph->Nodes)
	{
		if (N && N->GetName() == NodeName) { Node = N; break; }
	}
	if (!Node) return false;

	// Resolve against the BP's current class hierarchy (self + inherited).
	UClass* SelfClass = Blueprint->GeneratedClass ? Blueprint->GeneratedClass : Blueprint->ParentClass;

	// Resolve target class chain. We try (a) self-member first only if the BP-local
	// variable with NewVarName actually exists; otherwise SetExternalMember on the
	// first ancestor class that declares a property with that name.
	auto FindOwningAncestor = [&](FName VarName) -> UClass*
	{
		UClass* Cls = Blueprint->ParentClass;
		while (Cls)
		{
			if (FindFProperty<FProperty>(Cls, VarName)) return Cls;
			Cls = Cls->GetSuperClass();
		}
		return nullptr;
	};
	const bool bSelfHasVar = Blueprint->NewVariables.ContainsByPredicate(
		[&](const FBPVariableDescription& V) { return V.VarName == NewVarName; });
	UClass* OwningAncestor = bSelfHasVar ? nullptr : FindOwningAncestor(NewVarName);

	auto Apply = [&](FMemberReference& Ref)
	{
		if (bSelfHasVar)
		{
			Ref.SetSelfMember(NewVarName);
		}
		else if (OwningAncestor)
		{
			Ref.SetExternalMember(NewVarName, OwningAncestor);
		}
		else
		{
			// Last-resort: self with the new name. Will be invalid until BP gets the var,
			// but at least the dump reflects the intent.
			Ref.SetSelfMember(NewVarName);
		}
	};

	if (UK2Node_VariableGet* VG = Cast<UK2Node_VariableGet>(Node))
	{
		Apply(VG->VariableReference);
		// ReconstructNode renames the value pin to match the new VariableReference.
		// Without this, downstream connect patches (which use the new pin name)
		// fail to find the pin even though the reference itself is valid.
		VG->ReconstructNode();
	}
	else if (UK2Node_VariableSet* VS = Cast<UK2Node_VariableSet>(Node))
	{
		Apply(VS->VariableReference);
		VS->ReconstructNode();
	}
	else
	{
		return false; // not a variable node
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SetVariableNodeReferenceByClass(UBlueprint* Blueprint, FString GraphName, FString NodeName,
                                                      FName NewVarName, FString OwnerClassPath)
{
	if (!Blueprint) return false;
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = nullptr;
	for (UEdGraphNode* N : Graph->Nodes)
	{
		if (N && N->GetName() == NodeName) { Node = N; break; }
	}
	if (!Node) return false;
	const bool bSelf = OwnerClassPath.IsEmpty() || OwnerClassPath == TEXT("Self");
	UClass* OwnerCls = nullptr;
	if (!bSelf)
	{
		OwnerCls = FindObject<UClass>(nullptr, *OwnerClassPath);
		if (!OwnerCls) OwnerCls = LoadObject<UClass>(nullptr, *OwnerClassPath);
		if (!OwnerCls)
		{
			UE_LOG(LogTemp, Warning, TEXT("SetVariableNodeReferenceByClass: owner '%s' not found"), *OwnerClassPath);
			return false;
		}
	}
	auto Apply = [&](FMemberReference& Ref)
	{
		if (bSelf)
		{
			// Same chain as baseline SetVariableNodeReference: prefer self-local,
			// fall back to inherited via class chain, else last-resort SetSelfMember.
			const bool bSelfHasVar = Blueprint->NewVariables.ContainsByPredicate(
				[&](const FBPVariableDescription& V) { return V.VarName == NewVarName; });
			UClass* InheritedOwner = nullptr;
			if (!bSelfHasVar)
			{
				UClass* Cls = Blueprint->ParentClass;
				while (Cls)
				{
					if (FindFProperty<FProperty>(Cls, NewVarName)) { InheritedOwner = Cls; break; }
					Cls = Cls->GetSuperClass();
				}
			}
			if (bSelfHasVar)            Ref.SetSelfMember(NewVarName);
			else if (InheritedOwner)    Ref.SetExternalMember(NewVarName, InheritedOwner);
			else                        Ref.SetSelfMember(NewVarName);
		}
		else
		{
			Ref.SetExternalMember(NewVarName, OwnerCls);
		}
	};

	if (UK2Node_VariableGet* VG = Cast<UK2Node_VariableGet>(Node))
	{
		Apply(VG->VariableReference);
		VG->ReconstructNode();
	}
	else if (UK2Node_VariableSet* VS = Cast<UK2Node_VariableSet>(Node))
	{
		Apply(VS->VariableReference);
		VS->ReconstructNode();
	}
	else
	{
		return false;
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgery::SetCallFunctionReference(UBlueprint* Blueprint, FString GraphName, FString NodeName,
                                               FString FunctionClassPath, FName FunctionName)
{
	if (!Blueprint) return false;
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = nullptr;
	for (UEdGraphNode* N : Graph->Nodes)
	{
		if (N && N->GetName() == NodeName) { Node = N; break; }
	}
	if (!Node) return false;
	UK2Node_CallFunction* CF = Cast<UK2Node_CallFunction>(Node);
	if (!CF) return false;
	UClass* FuncCls = (FunctionClassPath == TEXT("Self"))
		? Blueprint->GeneratedClass
		: FindObject<UClass>(nullptr, *FunctionClassPath);
	if (!FuncCls && FunctionClassPath != TEXT("Self")) FuncCls = LoadObject<UClass>(nullptr, *FunctionClassPath);
	if (!FuncCls) return false;
	UFunction* Fn = FuncCls->FindFunctionByName(FunctionName);
	if (!Fn) return false;

	// P2-Z: full pin reset. UE's ReconstructNode merges OldPins → NewPins by name,
	// which leaves stranded pins from the previous function signature when the new
	// function's signature differs (e.g. LaunchURL's `URL` pin survives a switch
	// to PrepareForCapture). The compiler then errors on the orphaned pin.
	// Burn down all current pins explicitly, then re-allocate from the new
	// signature.
	for (UEdGraphPin* OldPin : CF->Pins)
	{
		if (OldPin)
		{
			OldPin->BreakAllPinLinks(/*bNotifyNodes*/ true);
		}
	}
	// Move pins to a holding array so RemovePin / GC can clean them up.
	TArray<UEdGraphPin*> OldPinsCopy = CF->Pins;
	CF->Pins.Empty();
	for (UEdGraphPin* OldPin : OldPinsCopy)
	{
		if (OldPin)
		{
			OldPin->MarkAsGarbage();
		}
	}

	CF->SetFromFunction(Fn);
	CF->AllocateDefaultPins();
	// ReconstructNode at this point is a no-op for pin shape (we already rebuilt
	// from scratch), but it lets K2Node_CallFunction subclasses run any post-pin
	// hooks they expect (e.g. ExpandNode setup).
	CF->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

FString UBPGraphSurgery::AddNodeFromFunctionByClass(UBlueprint* Blueprint, FString GraphName,
                                                    FString K2NodeClassPath, FString FunctionClassPath,
                                                    FName FunctionName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UClass* NodeCls = LoadClass<UK2Node>(nullptr, *K2NodeClassPath);
	if (!NodeCls)
	{
		UE_LOG(LogTemp, Warning, TEXT("AddNodeFromFunctionByClass: cannot resolve %s"), *K2NodeClassPath);
		return FString();
	}
	UK2Node* Node = NewObject<UK2Node>(Graph, NodeCls);
	if (UK2Node_CallFunction* CF = Cast<UK2Node_CallFunction>(Node))
	{
		UClass* FuncCls = nullptr;
		if (FunctionClassPath == TEXT("Self"))
		{
			FuncCls = Blueprint->GeneratedClass;
		}
		else if (!FunctionClassPath.IsEmpty())
		{
			FuncCls = LoadClass<UObject>(nullptr, *FunctionClassPath);
		}
		if (FuncCls && !FunctionName.IsNone())
		{
			CF->FunctionReference.SetExternalMember(FunctionName, FuncCls);
		}
	}
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	Node->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeExecutionSequence(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_ExecutionSequence* Node = NewObject<UK2Node_ExecutionSequence>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeMakeArray(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_MakeArray* Node = NewObject<UK2Node_MakeArray>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeSetFieldsInStruct(UBlueprint* Blueprint, FString GraphName, FString StructPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UScriptStruct* S = FindObject<UScriptStruct>(nullptr, *StructPath);
	if (!S) S = LoadObject<UScriptStruct>(nullptr, *StructPath);
	if (!S) return FString();
	UK2Node_SetFieldsInStruct* Node = NewObject<UK2Node_SetFieldsInStruct>(Graph);
	Node->StructType = S;
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	Node->ReconstructNode();
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeSelect(UBlueprint* Blueprint, FString GraphName, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	UK2Node_Select* Node = NewObject<UK2Node_Select>(Graph);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

FString UBPGraphSurgery::AddNodeCreateWidget(UBlueprint* Blueprint, FString GraphName, FString WidgetClassPath, int32 PosX, int32 PosY)
{
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return FString();
	// K2Node_CreateWidget header is private to UMGEditor — load via class path.
	UClass* CWClass = LoadClass<UK2Node>(nullptr, TEXT("/Script/UMGEditor.K2Node_CreateWidget"));
	if (!CWClass) return FString();
	UClass* WidgetCls = nullptr;
	if (!WidgetClassPath.IsEmpty())
	{
		WidgetCls = (WidgetClassPath == TEXT("Self"))
			? Blueprint->GeneratedClass
			: FindObject<UClass>(nullptr, *WidgetClassPath);
		if (!WidgetCls && WidgetClassPath != TEXT("Self"))
			WidgetCls = LoadObject<UClass>(nullptr, *WidgetClassPath);
	}
	UK2Node* Node = NewObject<UK2Node>(Graph, CWClass);
	FinalizeNodePlacement(Node, PosX, PosY, Graph);
	if (WidgetCls)
	{
		Node->AllocateDefaultPins();
		if (UK2Node_ConstructObjectFromClass* CO = Cast<UK2Node_ConstructObjectFromClass>(Node))
		{
			if (UEdGraphPin* ClassPin = CO->GetClassPin())
			{
				ClassPin->DefaultObject = WidgetCls;
			}
		}
		Node->ReconstructNode();
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Node->GetName();
}

bool UBPGraphSurgery::SetPinMeta(UBlueprint* Blueprint, FString GraphName, FString NodeName, FName PinName,
                                 int32 AdvancedFlag, int32 HiddenFlag, int32 OrphanedFlag, FString FriendlyName)
{
	if (!Blueprint) return false;
	UEdGraph* Graph = GetGraphByName(Blueprint, GraphName);
	if (!Graph) return false;
	UEdGraphNode* Node = nullptr;
	for (UEdGraphNode* N : Graph->Nodes)
	{
		if (N && N->GetName() == NodeName) { Node = N; break; }
	}
	if (!Node) return false;
	UEdGraphPin* Pin = FindOrSplitPin(Node, PinName);
	if (!Pin) return false;

	// -1 = leave unchanged. 0 / 1 = explicit set.
	if (AdvancedFlag >= 0) Pin->bAdvancedView = (AdvancedFlag != 0);
	if (HiddenFlag   >= 0) Pin->bHidden       = (HiddenFlag   != 0);
	if (OrphanedFlag >= 0) Pin->bOrphanedPin  = (OrphanedFlag != 0);
	if (!FriendlyName.IsEmpty())
	{
		Pin->PinFriendlyName = FText::FromString(FriendlyName);
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}
