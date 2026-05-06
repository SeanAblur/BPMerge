"""P2-B.2: pin metadata depth tests."""

import unittest

from tests.unit import _bootstrap  # noqa: F401

from lib.diff_ir import diff_ir
from lib.merge3 import merge_patches


def _ir(pin_attrs):
    """Make a minimal v5 IR with one node + one pin carrying pin_attrs."""
    return {
        "version": 5,
        "class_settings": {"parent_class": "/X.Y", "interfaces": []},
        "graphs": {
            "G": {
                "kind": "function",
                "nodes": {
                    "K2Node_CallFunction_0": {
                        "class": "K2Node_CallFunction",
                        "pos": [0, 0],
                        "meta": {"function": "/X.Y.Z"},
                        "pins": {
                            "P": dict({"dir": 0, "default": ""}, **pin_attrs),
                        },
                    },
                },
                "links": [],
            },
        },
        "variables": {},
        "widgets": {},
    }


class TestPinMetaDiff(unittest.TestCase):

    def test_advanced_change_emits_set_pin_meta(self):
        base = _ir({})
        after = _ir({"advanced": True})
        patches = diff_ir(base, after)
        spm = [p for p in patches if p["op"] == "set_pin_meta"]
        self.assertEqual(len(spm), 1)
        self.assertEqual(spm[0]["fields"], {"advanced": True})

    def test_hidden_clear_to_default_emits_explicit_false(self):
        # Going from True -> absent (default False) should emit a patch
        # with hidden=False so apply can clear it.
        base = _ir({"hidden": True})
        after = _ir({})
        patches = diff_ir(base, after)
        spm = [p for p in patches if p["op"] == "set_pin_meta"]
        self.assertEqual(len(spm), 1)
        self.assertEqual(spm[0]["fields"], {"hidden": False})

    def test_friendly_name_change(self):
        base = _ir({})
        after = _ir({"friendly_name": "Pretty"})
        patches = diff_ir(base, after)
        spm = [p for p in patches if p["op"] == "set_pin_meta"]
        self.assertEqual(len(spm), 1)
        self.assertEqual(spm[0]["fields"], {"friendly_name": "Pretty"})

    def test_no_change_no_patch(self):
        base = _ir({"advanced": True})
        after = _ir({"advanced": True})
        patches = diff_ir(base, after)
        self.assertFalse(any(p["op"] == "set_pin_meta" for p in patches))

    def test_multiple_attrs_consolidated(self):
        base = _ir({})
        after = _ir({"advanced": True, "hidden": True, "friendly_name": "X"})
        patches = diff_ir(base, after)
        spm = [p for p in patches if p["op"] == "set_pin_meta"]
        self.assertEqual(len(spm), 1)
        self.assertEqual(
            spm[0]["fields"],
            {"advanced": True, "hidden": True, "friendly_name": "X"},
        )


class TestPinMetaConflict(unittest.TestCase):

    def test_both_sides_agree_dedup(self):
        po = [{"op": "set_pin_meta", "graph": "G", "id": "N",
               "pin": "P", "fields": {"advanced": True}}]
        pt = [{"op": "set_pin_meta", "graph": "G", "id": "N",
               "pin": "P", "fields": {"advanced": True}}]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(conflicts, [])
        self.assertEqual(sum(1 for p in merged if p["op"] == "set_pin_meta"), 1)

    def test_conflict_when_fields_differ(self):
        po = [{"op": "set_pin_meta", "graph": "G", "id": "N",
               "pin": "P", "fields": {"advanced": True}}]
        pt = [{"op": "set_pin_meta", "graph": "G", "id": "N",
               "pin": "P", "fields": {"advanced": False}}]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["reason"], "pin_meta_clash")


if __name__ == "__main__":
    unittest.main()
