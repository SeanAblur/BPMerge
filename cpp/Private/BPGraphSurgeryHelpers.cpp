// Copyright (c) 2026 xkdlaldfjtnl. MIT licensed.
//
// `UBPGraphSurgeryHelpers` — Inject*/Replace*/widget-tree macro helpers.
// Implementation file. Decls in cpp/Public/BPGraphSurgeryHelpers.h.
// These are NOT used by the merge pipeline; see header for details.

#include "BPGraphSurgeryHelpers.h"

#include "WidgetBlueprint.h"
#include "Kismet/KismetSystemLibrary.h"
#include "Kismet/GameplayStatics.h"
#include "Subsystems/SubsystemBlueprintLibrary.h"
#include "K2Node.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_CallFunction.h"
#include "K2Node_ComponentBoundEvent.h"
#include "K2Node_GetSubsystem.h"
#include "K2Node_IfThenElse.h"
#include "K2Node_Event.h"
#include "GameFramework/Actor.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraph/EdGraphPin.h"
#include "EdGraphSchema_K2.h"
#include "Components/Button.h"
#include "Components/PanelWidget.h"
#include "Components/TextBlock.h"
#include "Blueprint/WidgetTree.h"
#include "UObject/UnrealType.h"
#include "Engine/MemberReference.h"

namespace
{
	// Helper: shared path for pre-compile + Button property + OnClicked delegate + ComponentBoundEvent creation.
	// Used only by the Inject*OnClicked* helpers below.
	static UK2Node_ComponentBoundEvent* CreateOnClickedBoundEvent(
		UWidgetBlueprint* WBP,
		FName ButtonName,
		UEdGraph*& OutEventGraph)
	{
		OutEventGraph = nullptr;
		if (!WBP)
		{
			UE_LOG(LogTemp, Error, TEXT("OnClicked inject: null WBP"));
			return nullptr;
		}

		FKismetEditorUtilities::CompileBlueprint(WBP);
		if (WBP->Status == BS_Error)
		{
			UE_LOG(LogTemp, Error, TEXT("OnClicked inject: pre-compile failed on %s"), *WBP->GetName());
			return nullptr;
		}

		UClass* GenClass = WBP->GeneratedClass;
		if (!GenClass)
		{
			UE_LOG(LogTemp, Error, TEXT("OnClicked inject: GeneratedClass null"));
			return nullptr;
		}

		FObjectProperty* WidgetProp = nullptr;
		for (TFieldIterator<FObjectProperty> It(GenClass); It; ++It)
		{
			if (It->GetFName() == ButtonName) { WidgetProp = *It; break; }
		}
		if (!WidgetProp)
		{
			UE_LOG(LogTemp, Error, TEXT("OnClicked inject: property '%s' missing on %s"),
				*ButtonName.ToString(), *GenClass->GetName());
			return nullptr;
		}

		UClass* ButtonClass = WidgetProp->PropertyClass;
		FMulticastDelegateProperty* ClickedDelegate = nullptr;
		for (TFieldIterator<FMulticastDelegateProperty> It(ButtonClass); It; ++It)
		{
			if (It->GetFName() == FName(TEXT("OnClicked"))) { ClickedDelegate = *It; break; }
		}
		if (!ClickedDelegate)
		{
			UE_LOG(LogTemp, Error, TEXT("OnClicked inject: OnClicked delegate missing on %s"),
				*ButtonClass->GetName());
			return nullptr;
		}

		if (WBP->UbergraphPages.Num() == 0)
		{
			UE_LOG(LogTemp, Error, TEXT("OnClicked inject: no ubergraph"));
			return nullptr;
		}
		UEdGraph* EventGraph = WBP->UbergraphPages[0];
		OutEventGraph = EventGraph;

		UK2Node_ComponentBoundEvent* EventNode = NewObject<UK2Node_ComponentBoundEvent>(EventGraph);
		EventGraph->AddNode(EventNode, false, false);
		EventNode->InitializeComponentBoundEventParams(WidgetProp, ClickedDelegate);
		EventNode->CreateNewGuid();
		EventNode->PostPlacedNewNode();
		EventNode->AllocateDefaultPins();
		return EventNode;
	}

	static UK2Node_CallFunction* PlaceCallFunction(
		UEdGraph* EventGraph,
		UFunction* TargetFn,
		int32 PosX,
		int32 PosY)
	{
		UK2Node_CallFunction* Node = NewObject<UK2Node_CallFunction>(EventGraph);
		Node->SetFromFunction(TargetFn);
		EventGraph->AddNode(Node, false, false);
		Node->CreateNewGuid();
		Node->PostPlacedNewNode();
		Node->AllocateDefaultPins();
		Node->NodePosX = PosX;
		Node->NodePosY = PosY;
		return Node;
	}
}

bool UBPGraphSurgeryHelpers::InjectCustomEventWithPrintString(UWidgetBlueprint* WidgetBlueprint, FString EventName, FString Message)
{
	if (!WidgetBlueprint)
	{
		UE_LOG(LogTemp, Error, TEXT("BPGraphSurgery: null WidgetBlueprint"));
		return false;
	}

	UEdGraph* EventGraph = nullptr;
	if (WidgetBlueprint->UbergraphPages.Num() > 0)
	{
		EventGraph = WidgetBlueprint->UbergraphPages[0];
	}
	if (!EventGraph)
	{
		UE_LOG(LogTemp, Error, TEXT("BPGraphSurgery: no Ubergraph page in %s"), *WidgetBlueprint->GetName());
		return false;
	}

	// 1) CustomEvent node
	UK2Node_CustomEvent* EventNode = NewObject<UK2Node_CustomEvent>(EventGraph);
	EventNode->CustomFunctionName = FName(*EventName);
	EventGraph->AddNode(EventNode, /*bFromUI*/ false, /*bSelectNewNode*/ false);
	EventNode->CreateNewGuid();
	EventNode->PostPlacedNewNode();
	EventNode->AllocateDefaultPins();
	EventNode->NodePosX = -400;
	EventNode->NodePosY = 0;

	// 2) CallFunction -> KismetSystemLibrary::PrintString
	UFunction* PrintFn = UKismetSystemLibrary::StaticClass()->FindFunctionByName(TEXT("PrintString"));
	if (!PrintFn)
	{
		UE_LOG(LogTemp, Error, TEXT("BPGraphSurgery: PrintString function not found"));
		return false;
	}
	UK2Node_CallFunction* CallNode = NewObject<UK2Node_CallFunction>(EventGraph);
	CallNode->SetFromFunction(PrintFn);
	EventGraph->AddNode(CallNode, /*bFromUI*/ false, /*bSelectNewNode*/ false);
	CallNode->CreateNewGuid();
	CallNode->PostPlacedNewNode();
	CallNode->AllocateDefaultPins();
	CallNode->NodePosX = 0;
	CallNode->NodePosY = 0;

	// 3) InString parameter default value
	if (UEdGraphPin* InStringPin = CallNode->FindPin(TEXT("InString")))
	{
		InStringPin->DefaultValue = Message;
	}

	// 4) Exec connection: CustomEvent.Then -> CallFunction.Exec
	UEdGraphPin* ThenPin = EventNode->FindPin(UEdGraphSchema_K2::PN_Then);
	UEdGraphPin* ExecPin = CallNode->FindPin(UEdGraphSchema_K2::PN_Execute);
	if (!ThenPin || !ExecPin)
	{
		UE_LOG(LogTemp, Error, TEXT("BPGraphSurgery: missing exec pins ThenPin=%p ExecPin=%p"), ThenPin, ExecPin);
		return false;
	}
	ThenPin->MakeLinkTo(ExecPin);

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	UE_LOG(LogTemp, Display, TEXT("BPGraphSurgery: injected CustomEvent(%s) -> PrintString(\"%s\") into %s"),
		*EventName, *Message, *WidgetBlueprint->GetName());
	return true;
}

bool UBPGraphSurgeryHelpers::InjectOnClickedPrintHandler(UWidgetBlueprint* WidgetBlueprint, FName ButtonName, FString Message)
{
	if (!WidgetBlueprint)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: null WBP"));
		return false;
	}

	// Pre-compile -- the FObjectProperty must exist on GeneratedClass for binding to succeed
	FKismetEditorUtilities::CompileBlueprint(WidgetBlueprint);
	if (WidgetBlueprint->Status == BS_Error)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: pre-compile failed for %s -- stale GeneratedClass would mis-match buttons"), *WidgetBlueprint->GetName());
		return false;
	}

	UClass* GenClass = WidgetBlueprint->GeneratedClass;
	if (!GenClass)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: GeneratedClass null"));
		return false;
	}

	// Find the FObjectProperty for the target Button widget
	FObjectProperty* WidgetProp = nullptr;
	for (TFieldIterator<FObjectProperty> It(GenClass); It; ++It)
	{
		if (It->GetFName() == ButtonName)
		{
			WidgetProp = *It;
			break;
		}
	}
	if (!WidgetProp)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: property '%s' not found on %s"),
			*ButtonName.ToString(), *GenClass->GetName());
		return false;
	}

	// Find the Button::OnClicked delegate property
	UClass* ButtonClass = WidgetProp->PropertyClass;
	FMulticastDelegateProperty* ClickedDelegate = nullptr;
	for (TFieldIterator<FMulticastDelegateProperty> It(ButtonClass); It; ++It)
	{
		if (It->GetFName() == FName(TEXT("OnClicked")))
		{
			ClickedDelegate = *It;
			break;
		}
	}
	if (!ClickedDelegate)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: OnClicked delegate missing on %s"),
			*ButtonClass->GetName());
		return false;
	}

	UEdGraph* EventGraph = nullptr;
	if (WidgetBlueprint->UbergraphPages.Num() > 0)
	{
		EventGraph = WidgetBlueprint->UbergraphPages[0];
	}
	if (!EventGraph)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: no ubergraph"));
		return false;
	}

	// ComponentBoundEvent node
	UK2Node_ComponentBoundEvent* EventNode = NewObject<UK2Node_ComponentBoundEvent>(EventGraph);
	EventGraph->AddNode(EventNode, /*bFromUI*/ false, /*bSelectNewNode*/ false);
	EventNode->InitializeComponentBoundEventParams(WidgetProp, ClickedDelegate);
	EventNode->CreateNewGuid();
	EventNode->PostPlacedNewNode();
	EventNode->AllocateDefaultPins();
	EventNode->NodePosX = -400;
	EventNode->NodePosY = 200;

	// PrintString CallFunction
	UFunction* PrintFn = UKismetSystemLibrary::StaticClass()->FindFunctionByName(TEXT("PrintString"));
	if (!PrintFn)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: PrintString not found"));
		return false;
	}
	UK2Node_CallFunction* CallNode = NewObject<UK2Node_CallFunction>(EventGraph);
	CallNode->SetFromFunction(PrintFn);
	EventGraph->AddNode(CallNode, /*bFromUI*/ false, /*bSelectNewNode*/ false);
	CallNode->CreateNewGuid();
	CallNode->PostPlacedNewNode();
	CallNode->AllocateDefaultPins();
	CallNode->NodePosX = 0;
	CallNode->NodePosY = 200;

	if (UEdGraphPin* InStringPin = CallNode->FindPin(TEXT("InString")))
	{
		InStringPin->DefaultValue = Message;
	}

	UEdGraphPin* ThenPin = EventNode->FindPin(UEdGraphSchema_K2::PN_Then);
	UEdGraphPin* ExecPin = CallNode->FindPin(UEdGraphSchema_K2::PN_Execute);
	if (!ThenPin || !ExecPin)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedPrintHandler: missing exec pins"));
		return false;
	}
	ThenPin->MakeLinkTo(ExecPin);

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	UE_LOG(LogTemp, Display, TEXT("InjectOnClickedPrintHandler: %s.OnClicked -> PrintString(\"%s\")"),
		*ButtonName.ToString(), *Message);
	return true;
}

bool UBPGraphSurgeryHelpers::MoveWidgetToPanelAtIndex(UWidget* Widget, UPanelWidget* NewParent, int32 Index)
{
	if (!Widget || !NewParent) return false;
	// Remove from existing parent -- UWidget::RemoveFromParent is runtime; at design-time call panel->RemoveChild directly
	if (UPanelWidget* OldParent = Widget->GetParent())
	{
		OldParent->RemoveChild(Widget);
	}
	if (Index < 0 || Index >= NewParent->GetChildrenCount())
	{
		NewParent->AddChild(Widget);
	}
	else
	{
		NewParent->InsertChildAt(Index, Widget);
	}
	return true;
}

bool UBPGraphSurgeryHelpers::SetButtonTextContent(UWidgetBlueprint* WidgetBlueprint, UWidget* Button, FString Text, int32 FontSize)
{
	if (!WidgetBlueprint || !WidgetBlueprint->WidgetTree || !Button) return false;
	UButton* Btn = Cast<UButton>(Button);
	if (!Btn) return false;

	// Remove existing children
	if (Btn->GetChildrenCount() > 0)
	{
		for (int32 i = Btn->GetChildrenCount() - 1; i >= 0; --i)
		{
			Btn->RemoveChildAt(i);
		}
	}

	UTextBlock* Tb = WidgetBlueprint->WidgetTree->ConstructWidget<UTextBlock>(UTextBlock::StaticClass());
	Tb->SetText(FText::FromString(Text));
	FSlateFontInfo Font = Tb->GetFont();
	Font.Size = FontSize;
	Tb->SetFont(Font);
	Tb->SetJustification(ETextJustify::Center);
	Btn->AddChild(Tb);
	return true;
}

int32 UBPGraphSurgeryHelpers::ReplaceCallFunction(UWidgetBlueprint* WBP,
	UClass* OldFuncOwner, FName OldFuncName,
	UClass* NewFuncOwner, FName NewFuncName,
	TMap<FName, FName> ExplicitPinMap)
{
	if (!WBP || !OldFuncOwner || !NewFuncOwner) return 0;
	UFunction* NewFn = NewFuncOwner->FindFunctionByName(NewFuncName);
	if (!NewFn)
	{
		UE_LOG(LogTemp, Error, TEXT("ReplaceCallFunction: new fn %s::%s not found"),
			*NewFuncOwner->GetName(), *NewFuncName.ToString());
		return 0;
	}

	int32 ReplacedCount = 0;
	for (UEdGraph* Graph : WBP->UbergraphPages)
	{
		TArray<UEdGraphNode*> NodesCopy = Graph->Nodes;
		for (UEdGraphNode* Node : NodesCopy)
		{
			UK2Node_CallFunction* CallNode = Cast<UK2Node_CallFunction>(Node);
			if (!CallNode) continue;
			UFunction* CurFn = CallNode->GetTargetFunction();
			if (!CurFn) continue;
			if (CurFn->GetOuterUClass() != OldFuncOwner) continue;
			if (CurFn->GetFName() != OldFuncName) continue;

			// Create new node
			UK2Node_CallFunction* NewNode = NewObject<UK2Node_CallFunction>(Graph);
			NewNode->SetFromFunction(NewFn);
			Graph->AddNode(NewNode, false, false);
			NewNode->CreateNewGuid();
			NewNode->PostPlacedNewNode();
			NewNode->AllocateDefaultPins();
			NewNode->NodePosX = CallNode->NodePosX;
			NewNode->NodePosY = CallNode->NodePosY;

			// Transplant pins
			for (UEdGraphPin* OldPin : CallNode->Pins)
			{
				FName OldPinName = OldPin->PinName;
				FName NewPinName = OldPinName;
				if (const FName* Mapped = ExplicitPinMap.Find(OldPinName))
				{
					if (Mapped->IsNone()) continue; // skip
					NewPinName = *Mapped;
				}
				UEdGraphPin* NewPin = NewNode->FindPin(NewPinName);
				if (!NewPin) continue;

				// Transplant LinkedTo
				TArray<UEdGraphPin*> LinkedCopy = OldPin->LinkedTo;
				for (UEdGraphPin* LinkedPin : LinkedCopy)
				{
					// Only transplant when both type and direction are compatible. With OR instead of AND, since LinkedPin.Direction
					// is always opposite to OldPin/NewPin, the second clause becomes constant true and the type check is effectively ignored,
					// which produces invalid connections in pin-map-based type-divergent mappings.
					if (NewPin->PinType == LinkedPin->PinType && NewPin->Direction != LinkedPin->Direction)
					{
						OldPin->BreakLinkTo(LinkedPin);
						NewPin->MakeLinkTo(LinkedPin);
					}
					else
					{
						// Incompatible -> keep original connection. Although OldPin will be deleted, report so LinkedPin.LinkedTo doesn't dangle.
						UE_LOG(LogTemp, Warning,
							TEXT("ReplaceCallFunction: pin '%s' incompatible type/direction -- link to %s.%s dropped"),
							*OldPin->PinName.ToString(),
							*LinkedPin->GetOwningNode()->GetName(),
							*LinkedPin->PinName.ToString());
					}
				}
				// Default value -- only when types match
				if (OldPin->PinType == NewPin->PinType && !OldPin->DefaultValue.IsEmpty())
				{
					NewPin->DefaultValue = OldPin->DefaultValue;
				}
			}

			Graph->RemoveNode(CallNode);
			++ReplacedCount;
			UE_LOG(LogTemp, Display, TEXT("ReplaceCallFunction: %s::%s -> %s::%s in %s"),
				*OldFuncOwner->GetName(), *OldFuncName.ToString(),
				*NewFuncOwner->GetName(), *NewFuncName.ToString(),
				*Graph->GetName());
		}
	}
	if (ReplacedCount > 0)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WBP);
	}
	return ReplacedCount;
}

int32 UBPGraphSurgeryHelpers::ReplaceCallFunctionByPath(UWidgetBlueprint* WBP,
	FString OldOwnerPath, FName OldFuncName,
	FString NewOwnerPath, FName NewFuncName,
	TMap<FName, FName> ExplicitPinMap)
{
	UClass* OldOwner = FindObject<UClass>(nullptr, *OldOwnerPath);
	if (!OldOwner) OldOwner = LoadObject<UClass>(nullptr, *OldOwnerPath);
	UClass* NewOwner = FindObject<UClass>(nullptr, *NewOwnerPath);
	if (!NewOwner) NewOwner = LoadObject<UClass>(nullptr, *NewOwnerPath);
	if (!OldOwner || !NewOwner)
	{
		UE_LOG(LogTemp, Error, TEXT("ReplaceCallFunctionByPath: class path lookup failed Old=%s New=%s"),
			*OldOwnerPath, *NewOwnerPath);
		return 0;
	}
	return ReplaceCallFunction(WBP, OldOwner, OldFuncName, NewOwner, NewFuncName, ExplicitPinMap);
}

UK2Node* UBPGraphSurgeryHelpers::InjectBranchAfterNode(UEdGraphNode* AnchorNode, FString TrueMsg, FString FalseMsg, bool DefaultCondition)
{
	if (!AnchorNode) return nullptr;
	UEdGraph* Graph = AnchorNode->GetGraph();
	if (!Graph) return nullptr;

	UEdGraphPin* AnchorThen = AnchorNode->FindPin(UEdGraphSchema_K2::PN_Then);
	if (!AnchorThen)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectBranchAfterNode: anchor has no 'then' pin"));
		return nullptr;
	}

	// Look up PrintString before mutating the graph -- on failure return nullptr without touching anchor/orphan state
	UFunction* PrintFn = UKismetSystemLibrary::StaticClass()->FindFunctionByName(TEXT("PrintString"));
	if (!PrintFn)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectBranchAfterNode: PrintString function not found"));
		return nullptr;
	}

	// Preserve any previous link from anchor.then -- old targets will be shifted to orphan zone
	TArray<UEdGraphPin*> OldLinked = AnchorThen->LinkedTo;
	for (UEdGraphPin* L : OldLinked) AnchorThen->BreakLinkTo(L);

	// Shift the now-orphaned target nodes downward so they don't overlap the main chain
	TSet<UEdGraphNode*> OrphanNodes;
	for (UEdGraphPin* L : OldLinked)
	{
		if (UEdGraphNode* Owner = L->GetOwningNode()) OrphanNodes.Add(Owner);
	}
	for (UEdGraphNode* Orphan : OrphanNodes)
	{
		Orphan->NodePosY += 600; // orphan zone
	}

	// Branch node (400 right of anchor, same Y)
	UK2Node_IfThenElse* Branch = NewObject<UK2Node_IfThenElse>(Graph);
	Graph->AddNode(Branch, false, false);
	Branch->CreateNewGuid();
	Branch->PostPlacedNewNode();
	Branch->AllocateDefaultPins();
	Branch->NodePosX = AnchorNode->NodePosX + 400;
	Branch->NodePosY = AnchorNode->NodePosY;

	UEdGraphPin* BranchExec = Branch->FindPin(UEdGraphSchema_K2::PN_Execute);
	UEdGraphPin* BranchCond = Branch->FindPin(UEdGraphSchema_K2::PN_Condition);
	UEdGraphPin* BranchThen = Branch->FindPin(UEdGraphSchema_K2::PN_Then);          // true branch
	UEdGraphPin* BranchElse = Branch->FindPin(UEdGraphSchema_K2::PN_Else);          // false branch

	if (BranchExec) AnchorThen->MakeLinkTo(BranchExec);
	if (BranchCond) BranchCond->DefaultValue = DefaultCondition ? TEXT("true") : TEXT("false");

	auto MakePrint = [&](FString Msg, int32 YOffset, UEdGraphPin* FromThen) -> UK2Node_CallFunction*
	{
		UK2Node_CallFunction* Call = NewObject<UK2Node_CallFunction>(Graph);
		Call->SetFromFunction(PrintFn);
		Graph->AddNode(Call, false, false);
		Call->CreateNewGuid();
		Call->PostPlacedNewNode();
		Call->AllocateDefaultPins();
		Call->NodePosX = Branch->NodePosX + 400;
		Call->NodePosY = Branch->NodePosY + YOffset;
		if (UEdGraphPin* InStr = Call->FindPin(TEXT("InString"))) InStr->DefaultValue = Msg;
		if (UEdGraphPin* Exec = Call->FindPin(UEdGraphSchema_K2::PN_Execute); Exec && FromThen)
		{
			FromThen->MakeLinkTo(Exec);
		}
		return Call;
	};

	// True branch above, false branch below -- vertical spacing 280
	MakePrint(TrueMsg, -140, BranchThen);
	MakePrint(FalseMsg, 180, BranchElse);

	if (UBlueprint* BP = FBlueprintEditorUtils::FindBlueprintForGraph(Graph))
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(BP);
	}
	return Branch;
}

UK2Node* UBPGraphSurgeryHelpers::InjectBranchAfterOnClicked(UWidgetBlueprint* WBP, FName WidgetName, FString TrueMsg, FString FalseMsg, bool DefaultCondition)
{
	if (!WBP) return nullptr;
	UK2Node_ComponentBoundEvent* Anchor = nullptr;
	for (UEdGraph* G : WBP->UbergraphPages)
	{
		for (UEdGraphNode* N : G->Nodes)
		{
			if (UK2Node_ComponentBoundEvent* CBE = Cast<UK2Node_ComponentBoundEvent>(N))
			{
				if (CBE->ComponentPropertyName == WidgetName)
				{
					Anchor = CBE;
					break;
				}
			}
		}
		if (Anchor) break;
	}
	if (!Anchor)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectBranchAfterOnClicked: no ComponentBoundEvent for widget %s"),
			*WidgetName.ToString());
		return nullptr;
	}
	return InjectBranchAfterNode(Anchor, TrueMsg, FalseMsg, DefaultCondition);
}

bool UBPGraphSurgeryHelpers::InjectBeginPlayPrintToBlueprint(UBlueprint* Blueprint, FString Message)
{
	if (!Blueprint) return false;
	UEdGraph* EventGraph = nullptr;
	if (Blueprint->UbergraphPages.Num() > 0)
	{
		EventGraph = Blueprint->UbergraphPages[0];
	}
	if (!EventGraph) return false;

	// Find existing BeginPlay node or create a new one
	UK2Node_Event* BeginPlayNode = nullptr;
	for (UEdGraphNode* Node : EventGraph->Nodes)
	{
		if (UK2Node_Event* Ev = Cast<UK2Node_Event>(Node))
		{
			if (Ev->EventReference.GetMemberName() == FName(TEXT("ReceiveBeginPlay")))
			{
				BeginPlayNode = Ev;
				break;
			}
		}
	}
	if (!BeginPlayNode)
	{
		BeginPlayNode = NewObject<UK2Node_Event>(EventGraph);
		// GeneratedClass may be null pre-compile. Blueprint->ParentClass is valid right after asset load, so prefer it.
		UClass* ParentClass = Blueprint->GeneratedClass ? Blueprint->GeneratedClass->GetSuperClass() : Blueprint->ParentClass.Get();
		if (!ParentClass) ParentClass = AActor::StaticClass();
		BeginPlayNode->EventReference.SetExternalMember(FName(TEXT("ReceiveBeginPlay")), ParentClass);
		BeginPlayNode->bOverrideFunction = true;
		EventGraph->AddNode(BeginPlayNode, false, false);
		BeginPlayNode->CreateNewGuid();
		BeginPlayNode->PostPlacedNewNode();
		BeginPlayNode->AllocateDefaultPins();
		BeginPlayNode->NodePosX = -400;
		BeginPlayNode->NodePosY = 0;
	}

	UFunction* PrintFn = UKismetSystemLibrary::StaticClass()->FindFunctionByName(TEXT("PrintString"));
	if (!PrintFn) return false;
	UK2Node_CallFunction* Call = NewObject<UK2Node_CallFunction>(EventGraph);
	Call->SetFromFunction(PrintFn);
	EventGraph->AddNode(Call, false, false);
	Call->CreateNewGuid();
	Call->PostPlacedNewNode();
	Call->AllocateDefaultPins();
	// Place 400px to the right of the Event node (same for existing/new)
	Call->NodePosX = BeginPlayNode->NodePosX + 400;
	Call->NodePosY = BeginPlayNode->NodePosY;
	if (UEdGraphPin* InStr = Call->FindPin(TEXT("InString"))) InStr->DefaultValue = Message;

	UEdGraphPin* EvThen = BeginPlayNode->FindPin(UEdGraphSchema_K2::PN_Then);
	UEdGraphPin* CallExec = Call->FindPin(UEdGraphSchema_K2::PN_Execute);
	if (EvThen && CallExec) EvThen->MakeLinkTo(CallExec);

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return true;
}

bool UBPGraphSurgeryHelpers::InjectOnClickedCallSubsystemFunction(
	UWidgetBlueprint* WidgetBlueprint,
	FName ButtonName,
	FString SubsystemClassPath,
	FName FunctionName)
{
	UClass* SubsystemClass = LoadObject<UClass>(nullptr, *SubsystemClassPath);
	if (!SubsystemClass)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedCallSubsystemFunction: class not found '%s'"), *SubsystemClassPath);
		return false;
	}

	UFunction* TargetFn = SubsystemClass->FindFunctionByName(FunctionName);
	if (!TargetFn)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedCallSubsystemFunction: function '%s' not on %s"),
			*FunctionName.ToString(), *SubsystemClass->GetName());
		return false;
	}

	UEdGraph* EventGraph = nullptr;
	UK2Node_ComponentBoundEvent* EventNode = CreateOnClickedBoundEvent(WidgetBlueprint, ButtonName, EventGraph);
	if (!EventNode) return false;
	EventNode->NodePosX = -900;
	EventNode->NodePosY = 400;

	// K2Node_GetSubsystem -- typed ReturnValue (subclass pointer). Use the dedicated K2 node instead of USubsystemBlueprintLibrary.
	UK2Node_GetSubsystem* GetSubNode = NewObject<UK2Node_GetSubsystem>(EventGraph);
	GetSubNode->Initialize(SubsystemClass);
	EventGraph->AddNode(GetSubNode, false, false);
	GetSubNode->CreateNewGuid();
	GetSubNode->PostPlacedNewNode();
	GetSubNode->AllocateDefaultPins();
	GetSubNode->NodePosX = -500;
	GetSubNode->NodePosY = 600;

	UK2Node_CallFunction* CallNode = PlaceCallFunction(EventGraph, TargetFn, 0, 400);

	// Subsystem (GetSub output -> CallNode self)
	UEdGraphPin* SubReturnPin = GetSubNode->GetResultPin();
	UEdGraphPin* CallSelfPin = CallNode->FindPin(UEdGraphSchema_K2::PN_Self);
	if (SubReturnPin && CallSelfPin)
	{
		SubReturnPin->MakeLinkTo(CallSelfPin);
	}

	// Exec: Event.Then -> Call.Execute
	UEdGraphPin* ThenPin = EventNode->FindPin(UEdGraphSchema_K2::PN_Then);
	UEdGraphPin* ExecPin = CallNode->FindPin(UEdGraphSchema_K2::PN_Execute);
	if (!ThenPin || !ExecPin)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedCallSubsystemFunction: missing exec pins"));
		return false;
	}
	ThenPin->MakeLinkTo(ExecPin);

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	UE_LOG(LogTemp, Display, TEXT("InjectOnClickedCallSubsystemFunction: %s.OnClicked -> %s::%s"),
		*ButtonName.ToString(), *SubsystemClass->GetName(), *FunctionName.ToString());
	return true;
}

bool UBPGraphSurgeryHelpers::InjectOnClickedCallSelfFunction(
	UWidgetBlueprint* WidgetBlueprint,
	FName ButtonName,
	FName FunctionName)
{
	if (!WidgetBlueprint || !WidgetBlueprint->GeneratedClass)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedCallSelfFunction: null WBP or GenClass"));
		return false;
	}

	UEdGraph* EventGraph = nullptr;
	UK2Node_ComponentBoundEvent* EventNode = CreateOnClickedBoundEvent(WidgetBlueprint, ButtonName, EventGraph);
	if (!EventNode) return false;
	EventNode->NodePosX = -500;
	EventNode->NodePosY = 400;

	// Self function -- look up on GeneratedClass (and parent)
	UFunction* TargetFn = WidgetBlueprint->GeneratedClass->FindFunctionByName(FunctionName);
	if (!TargetFn)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedCallSelfFunction: function '%s' not on %s"),
			*FunctionName.ToString(), *WidgetBlueprint->GeneratedClass->GetName());
		return false;
	}

	UK2Node_CallFunction* CallNode = PlaceCallFunction(EventGraph, TargetFn, 0, 400);
	// Self pin uses default (this widget). No extra connection needed.

	UEdGraphPin* ThenPin = EventNode->FindPin(UEdGraphSchema_K2::PN_Then);
	UEdGraphPin* ExecPin = CallNode->FindPin(UEdGraphSchema_K2::PN_Execute);
	if (!ThenPin || !ExecPin)
	{
		UE_LOG(LogTemp, Error, TEXT("InjectOnClickedCallSelfFunction: missing exec pins"));
		return false;
	}
	ThenPin->MakeLinkTo(ExecPin);

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBlueprint);
	UE_LOG(LogTemp, Display, TEXT("InjectOnClickedCallSelfFunction: %s.OnClicked -> self.%s"),
		*ButtonName.ToString(), *FunctionName.ToString());
	return true;
}

bool UBPGraphSurgeryHelpers::AddClassMemberVariable(UBlueprint* Blueprint, FName VariableName,
	FString HeldClassPath, FString DefaultClassPath)
{
	if (!Blueprint || VariableName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("AddClassMemberVariable: invalid args"));
		return false;
	}

	UClass* HeldClass = LoadObject<UClass>(nullptr, *HeldClassPath);
	if (!HeldClass)
	{
		UE_LOG(LogTemp, Error, TEXT("AddClassMemberVariable: held class not found %s"), *HeldClassPath);
		return false;
	}

	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		if (Var.VarName == VariableName)
		{
			UE_LOG(LogTemp, Error, TEXT("AddClassMemberVariable: variable '%s' already exists on %s"),
				*VariableName.ToString(), *Blueprint->GetName());
			return false;
		}
	}

	FEdGraphPinType PinType;
	PinType.PinCategory = UEdGraphSchema_K2::PC_Class;
	PinType.PinSubCategoryObject = HeldClass;

	const bool bAdded = FBlueprintEditorUtils::AddMemberVariable(Blueprint, VariableName, PinType);
	if (!bAdded)
	{
		UE_LOG(LogTemp, Error, TEXT("AddClassMemberVariable: AddMemberVariable failed"));
		return false;
	}

	if (!DefaultClassPath.IsEmpty())
	{
		bool bDefaultSet = false;
		for (FBPVariableDescription& Var : Blueprint->NewVariables)
		{
			if (Var.VarName == VariableName)
			{
				Var.DefaultValue = DefaultClassPath;
				bDefaultSet = true;
				break;
			}
		}
		if (!bDefaultSet)
		{
			UE_LOG(LogTemp, Warning, TEXT("AddClassMemberVariable: variable added but default value not set"));
		}
	}

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	UE_LOG(LogTemp, Display, TEXT("AddClassMemberVariable: %s : TSubclassOf<%s> = %s on %s"),
		*VariableName.ToString(), *HeldClass->GetName(),
		*DefaultClassPath, *Blueprint->GetName());
	return true;
}

bool UBPGraphSurgeryHelpers::RemoveMemberVariable(UBlueprint* Blueprint, FName VariableName)
{
	if (!Blueprint || VariableName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("RemoveMemberVariable: invalid args"));
		return false;
	}

	bool bFound = false;
	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		if (Var.VarName == VariableName) { bFound = true; break; }
	}
	if (!bFound)
	{
		UE_LOG(LogTemp, Error, TEXT("RemoveMemberVariable: variable '%s' not found on %s"),
			*VariableName.ToString(), *Blueprint->GetName());
		return false;
	}

	FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, VariableName);
	UE_LOG(LogTemp, Display, TEXT("RemoveMemberVariable: removed '%s' from %s"),
		*VariableName.ToString(), *Blueprint->GetName());
	return true;
}

bool UBPGraphSurgeryHelpers::OverrideInheritedClassDefault(UBlueprint* Blueprint, FName PropertyName, FString ClassPath)
{
	if (!Blueprint || PropertyName.IsNone())
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideInheritedClassDefault: invalid args"));
		return false;
	}

	UClass* ClassValue = LoadObject<UClass>(nullptr, *ClassPath);
	if (!ClassValue)
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideInheritedClassDefault: class not found %s"), *ClassPath);
		return false;
	}

	FKismetEditorUtilities::CompileBlueprint(Blueprint);

	UClass* GenClass = Blueprint->GeneratedClass;
	if (!GenClass)
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideInheritedClassDefault: no GeneratedClass on %s"),
			*Blueprint->GetName());
		return false;
	}

	UObject* CDO = GenClass->GetDefaultObject();
	if (!CDO)
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideInheritedClassDefault: no CDO on %s"), *GenClass->GetName());
		return false;
	}

	FProperty* Prop = GenClass->FindPropertyByName(PropertyName);
	if (!Prop)
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideInheritedClassDefault: property '%s' not found on %s"),
			*PropertyName.ToString(), *GenClass->GetName());
		return false;
	}

	FClassProperty* ClassProp = CastField<FClassProperty>(Prop);
	if (!ClassProp)
	{
		UE_LOG(LogTemp, Error, TEXT("OverrideInheritedClassDefault: '%s' is not a ClassProperty (got %s)"),
			*PropertyName.ToString(), *Prop->GetClass()->GetName());
		return false;
	}

	void* PropPtr = ClassProp->ContainerPtrToValuePtr<void>(CDO);
	ClassProp->SetObjectPropertyValue(PropPtr, ClassValue);

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

	UE_LOG(LogTemp, Display, TEXT("OverrideInheritedClassDefault: %s.%s = %s"),
		*Blueprint->GetName(), *PropertyName.ToString(), *ClassPath);
	return true;
}
