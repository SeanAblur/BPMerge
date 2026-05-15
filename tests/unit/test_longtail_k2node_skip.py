"""
Long-tail K2Node soft-skip validation.

Goal: confirm that K2Node classes outside the 22-supported set don't crash apply_patches.
The dispatch raises UnsupportedOp; apply_patches catches it and calls log_warning, then
continues with the rest of the patch list.

This test exercises the failure path the README's Limitations section promises:
"long tail (PromotableOperator, GetArrayItem, CreateWidget, MakeMap, etc.) skipped+warned
during apply".

It also validates the supported set: every class in `apply_patches._K2NODE_DISPATCH`
should NOT raise UnsupportedOp when given a well-formed patch (classes with required
meta fields are given valid placeholders).
"""

import unittest
from unittest.mock import patch

from tests.unit import _bootstrap  # noqa: F401 — registers dummy `unreal` module

from lib.apply_patches import apply_patches, UnsupportedOp


# Long-tail K2Node classes — most likely to appear in production UE 5.2 BPs but
# NOT in the dispatch table of `_add_node_dispatch`. Each entry: (class, sample_meta).
LONGTAIL_CLASSES = [
    # Flow control
    ("K2Node_DoOnce", {}),
    # Container / format
    ("K2Node_MakeMap", {"key_type": "Name", "value_type": "int"}),
    ("K2Node_MakeSet", {"element_type": "Name"}),
    # UMG / spawning
    ("K2Node_SpawnActorFromClass", {"actor_class": "/Game/Actors/BP_Foo.BP_Foo_C"}),
    ("K2Node_ConstructObjectFromClass", {"object_class": "/Script/Engine.Object"}),
    # Timeline / async
    ("K2Node_Timeline", {"timeline_name": "MyTimeline"}),
    ("K2Node_AsyncAction", {"proxy_factory_function": "AsyncWait"}),
    # Cast variants
    ("K2Node_PureCast", {"target_class": "/Script/Engine.Actor"}),
    ("K2Node_ClassDynamicCast", {"target_class": "/Script/Engine.Actor"}),
    # Function plumbing
    ("K2Node_FunctionEntry", {}),
    ("K2Node_FunctionResult", {}),
    ("K2Node_LocalVariable", {"variable": "TempLocal"}),
    # Misc
    ("K2Node_Literal", {"value": "42"}),
    ("K2Node_GetDataTableRow", {}),
    ("K2Node_EnumLiteral", {"enum_path": "/Script/Engine.ETouchType"}),
]


# Currently-supported classes — should dispatch without UnsupportedOp.
# Each given valid placeholder meta so `_add_node_dispatch` finds what it needs.
SUPPORTED_CLASSES = [
    ("K2Node_CallFunction", {"function": "/Script/Engine.KismetSystemLibrary.PrintString"}),
    ("K2Node_IfThenElse", {}),
    ("K2Node_CustomEvent", {"event_name": "MyEvent"}),
    ("K2Node_Event", {"event_func": "ReceiveBeginPlay"}),
    ("K2Node_VariableGet", {"variable": "MyVar"}),
    ("K2Node_VariableSet", {"variable": "MyVar"}),
    ("K2Node_DynamicCast", {"target_class": "/Script/Engine.Actor"}),
    ("K2Node_GetSubsystem", {"subsystem_class": "/Script/Engine.GameInstance"}),
    ("K2Node_MacroInstance", {"macro_path": "/Engine/EditorBlueprintResources/StandardMacros.StandardMacros:ForEachLoop"}),
    ("K2Node_Self", {}),
    ("K2Node_MakeStruct", {"struct_path": "/Script/CoreUObject.Vector"}),
    ("K2Node_BreakStruct", {"struct_path": "/Script/CoreUObject.Vector"}),
    ("K2Node_CallDelegate", {"delegate_name": "OnClicked"}),
    ("K2Node_AddDelegate", {"delegate_name": "OnClicked"}),
    ("K2Node_RemoveDelegate", {"delegate_name": "OnClicked"}),
    ("K2Node_AssignDelegate", {"delegate_name": "OnClicked"}),
    ("K2Node_ClearDelegate", {"delegate_name": "OnClicked"}),
    ("K2Node_ComponentBoundEvent", {"component_name": "Btn", "delegate_name": "OnClicked"}),
    ("K2Node_SwitchEnum", {"enum_path": "/Script/Engine.ETouchType"}),
    ("K2Node_SwitchString", {}),
    ("K2Node_SwitchInteger", {}),
    ("K2Node_Knot", {}),
    ("K2Node_GetArrayItem", {}),
    ("K2Node_PromotableOperator", {"operator": "Add_IntInt"}),
    ("K2Node_FormatText", {"format": "Hello {name}"}),
    # P2-D additions
    ("K2Node_CallArrayFunction", {"function": "/Script/Engine.KismetArrayLibrary.Array_Add"}),
    ("K2Node_CallMaterialParameterCollectionFunction", {"function": "/Script/Engine.KismetMaterialLibrary.SetScalarParameterValue"}),
    ("K2Node_CommutativeAssociativeBinaryOperator", {"function": "/Script/Engine.KismetMathLibrary.Add_IntInt"}),
    ("K2Node_CallParentFunction", {"function": "/Script/MyGame.X.Y"}),
    ("K2Node_Message", {"function": "/Script/MyGame.X.Y"}),
    ("K2Node_ExecutionSequence", {}),
    ("K2Node_MakeArray", {}),
    ("K2Node_SetFieldsInStruct", {"struct_path": "/Script/CoreUObject.Vector"}),
    ("K2Node_Select", {}),
    ("K2Node_CreateWidget", {"widget_class": "/Game/UI/W_Sample.W_Sample_C"}),
]


def _make_patch(idx, cls, meta):
    return {
        "op": "add_node",
        "graph": "EventGraph",
        "id": f"node_{idx}",
        "class": cls,
        "pos": [100 * idx, 100],
        "meta": meta,
    }


class _FakeBP:
    """Minimal stand-in for an unreal Blueprint object — extract_ir returns empty IR for it."""
    pass


class TestLongtailSoftSkip(unittest.TestCase):

    def setUp(self):
        # apply_patches does `from .extract_ir import extract_ir` inside the function,
        # so we patch the source module's symbol — that's what the import resolves to.
        self.extract_patcher = patch(
            "lib.extract_ir.extract_ir",
            return_value={"graphs": {}, "variables": {}, "widgets": {}},
        )
        self.extract_patcher.start()

    def tearDown(self):
        self.extract_patcher.stop()

    def test_longtail_classes_soft_skip_without_crash(self):
        """Each long-tail class must hit the UnsupportedOp soft-skip path — not raise to caller."""
        patches = [_make_patch(i, cls, meta) for i, (cls, meta) in enumerate(LONGTAIL_CLASSES)]

        warnings = []
        with patch("lib.apply_patches.unreal.log_warning", side_effect=lambda msg: warnings.append(msg)):
            try:
                apply_patches(_FakeBP(), patches)
            except Exception as e:
                self.fail(f"apply_patches raised on long-tail classes (should soft-skip): {e!r}")

        # Each long-tail patch should produce one warning.
        self.assertEqual(
            len(warnings), len(LONGTAIL_CLASSES),
            f"expected {len(LONGTAIL_CLASSES)} skip warnings, got {len(warnings)}: {warnings}",
        )
        # Every warning should mention "skip" and the class name.
        for cls, _ in LONGTAIL_CLASSES:
            matches = [w for w in warnings if cls in w]
            self.assertTrue(
                matches,
                f"no skip warning mentioned class {cls!r}; warnings: {warnings}",
            )

    def test_supported_classes_dispatch_without_unsupported(self):
        """Each currently-supported class must NOT raise UnsupportedOp."""
        patches = [_make_patch(i, cls, meta) for i, (cls, meta) in enumerate(SUPPORTED_CLASSES)]

        warnings = []
        with patch("lib.apply_patches.unreal.log_warning", side_effect=lambda msg: warnings.append(msg)):
            apply_patches(_FakeBP(), patches)

        # Any warning here would mean a regression — a supported class started raising UnsupportedOp.
        self.assertEqual(
            warnings, [],
            f"supported classes generated unexpected skip warnings (regression): {warnings}",
        )

    def test_mixed_supported_and_longtail_partial_apply(self):
        """A mixed patch list: supported classes apply, long-tail soft-skip, no overall failure."""
        all_patches = []
        for i, (cls, meta) in enumerate(SUPPORTED_CLASSES):
            all_patches.append(_make_patch(i, cls, meta))
        for i, (cls, meta) in enumerate(LONGTAIL_CLASSES):
            all_patches.append(_make_patch(1000 + i, cls, meta))

        warnings = []
        with patch("lib.apply_patches.unreal.log_warning", side_effect=lambda msg: warnings.append(msg)):
            try:
                apply_patches(_FakeBP(), all_patches)
            except Exception as e:
                self.fail(f"mixed patch apply crashed: {e!r}")

        # Exactly one warning per long-tail class, none from supported.
        self.assertEqual(len(warnings), len(LONGTAIL_CLASSES))


if __name__ == "__main__":
    unittest.main()
