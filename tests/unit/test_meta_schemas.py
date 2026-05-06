"""P2-B.1: META_SCHEMAS validator tests."""

import unittest

from tests.unit import _bootstrap  # noqa: F401

from lib.meta_schemas import META_SCHEMAS, MetaValidationError, validate_meta


class TestValidateMeta(unittest.TestCase):

    def test_required_key_missing_raises(self):
        with self.assertRaises(MetaValidationError) as ctx:
            validate_meta("K2Node_CallFunction", {})
        self.assertIn("function", str(ctx.exception))

    def test_required_key_empty_raises(self):
        with self.assertRaises(MetaValidationError):
            validate_meta("K2Node_CallFunction", {"function": ""})

    def test_required_key_none_raises(self):
        with self.assertRaises(MetaValidationError):
            validate_meta("K2Node_CallFunction", {"function": None})

    def test_required_key_present_ok(self):
        validate_meta(
            "K2Node_CallFunction",
            {"function": "/Script/Engine.KismetSystemLibrary.PrintString"},
        )

    def test_no_required_keys_no_meta_ok(self):
        validate_meta("K2Node_IfThenElse", {})
        validate_meta("K2Node_IfThenElse", None)

    def test_string_type_enforced(self):
        with self.assertRaises(MetaValidationError):
            validate_meta(
                "K2Node_CallFunction",
                {"function": 12345},
            )

    def test_name_like_type_enforced(self):
        with self.assertRaises(MetaValidationError):
            validate_meta(
                "K2Node_CustomEvent",
                {"event_name": ["wrong-type"]},
            )

    def test_unknown_class_skipped(self):
        # K2Node classes outside the schema dict pass through — backward compat.
        validate_meta("K2Node_Unknown_Custom", {"anything": "goes"})
        validate_meta("K2Node_Unknown_Custom", {})

    def test_optional_keys_allowed_when_absent(self):
        # K2Node_Event has parent_class as optional.
        validate_meta(
            "K2Node_Event",
            {"event_func": "ReceiveBeginPlay"},
        )

    def test_unknown_keys_tolerated(self):
        # The validator's job is to catch wrong-keys / missing-required.
        # An unrecognized key is *not* an error — diff_ir might emit fields a
        # future cpp version understands.
        validate_meta(
            "K2Node_CallFunction",
            {"function": "/X.Y", "future_field": "whatever"},
        )

    def test_variable_node_required(self):
        with self.assertRaises(MetaValidationError):
            validate_meta("K2Node_VariableGet", {})
        validate_meta("K2Node_VariableGet", {"variable": "MyVar"})
        validate_meta("K2Node_VariableSet", {"variable": "MyVar", "op": "set"})

    def test_format_text_required(self):
        with self.assertRaises(MetaValidationError):
            validate_meta("K2Node_FormatText", {})
        validate_meta("K2Node_FormatText", {"format": "Hello {name}"})

    def test_promotable_operator_required(self):
        with self.assertRaises(MetaValidationError):
            validate_meta("K2Node_PromotableOperator", {})
        validate_meta("K2Node_PromotableOperator", {"operator": "Add_IntInt"})

    def test_component_bound_event_both_required(self):
        with self.assertRaises(MetaValidationError):
            validate_meta("K2Node_ComponentBoundEvent", {"component_name": "Btn"})
        validate_meta(
            "K2Node_ComponentBoundEvent",
            {"component_name": "Btn", "delegate_name": "OnClicked"},
        )


class TestSchemasCoverSupportedDispatch(unittest.TestCase):
    """The 25 supported K2Node classes (per apply_patches._K2NODE_DISPATCH)
    should all have schemas. Otherwise validate_meta silently skips and we
    lose the type-check guarantee for that class."""

    def test_all_dispatch_entries_have_schema(self):
        from lib.apply_patches import _K2NODE_DISPATCH
        missing = [cls for cls in _K2NODE_DISPATCH.keys() if cls not in META_SCHEMAS]
        self.assertEqual(
            missing, [],
            f"K2Node classes in _K2NODE_DISPATCH without META_SCHEMAS entry: {missing}",
        )


if __name__ == "__main__":
    unittest.main()
