"""
extract_ir JSON-passthrough validation.

The cpp `DumpAllAsJson` produces IR v4 directly; extract_ir.py just deserializes
+ canonicalizes. These tests mock the cpp call with hand-crafted JSON strings
and assert the canonicalization is correct.
"""
import json
import unittest
from unittest.mock import patch

from tests.unit import _bootstrap  # noqa: F401

from lib.extract_ir import extract_ir, ir_to_json


def _mock_cpp(json_str, class_settings_json=""):
    """Patch unreal.BPGraphSurgery.{dump_all_as_json, dump_class_settings}.

    class_settings_json defaults to "" so extract_ir falls back to the empty
    {"parent_class":"", "interfaces":[]} stub — matching legacy v4 fixtures
    that don't carry the class_settings section.
    """
    from contextlib import ExitStack
    class _MultiPatch:
        def __enter__(self_):
            self_._stack = ExitStack().__enter__()
            self_._stack.enter_context(patch(
                "lib.extract_ir.unreal.BPGraphSurgery.dump_all_as_json",
                return_value=json_str,
            ))
            self_._stack.enter_context(patch(
                "lib.extract_ir.unreal.BPGraphSurgery.dump_class_settings",
                return_value=class_settings_json,
            ))
            return self_
        def __exit__(self_, *exc):
            return self_._stack.__exit__(*exc)
    return _MultiPatch()


class _FakeBP:
    pass


class TestExtractIRJsonPassthrough(unittest.TestCase):

    def test_empty_input_returns_empty_ir(self):
        with _mock_cpp(""):
            ir = extract_ir(_FakeBP())
        self.assertEqual(ir, {
            "version": 5,
            "class_settings": {"parent_class": "", "interfaces": []},
            "graphs": {}, "variables": {}, "widgets": {},
        })

    def test_minimal_graph_passes_through(self):
        cpp_out = json.dumps({
            "version": 4,
            "graphs": {
                "EventGraph": {
                    "kind": "ubergraph",
                    "nodes": {
                        "K2Node_Knot_0": {
                            "class": "K2Node_Knot",
                            "pos": [100, 200],
                            "guid": "AAAA0000BBBB1111CCCC2222DDDD3333",
                            "meta": {},
                            "pins": {
                                "InputPin": {"dir": 0, "default": ""},
                                "OutputPin": {"dir": 1, "default": ""},
                            },
                        },
                    },
                    "links": [],
                },
            },
            "variables": {},
            "widgets": {},
        })
        with _mock_cpp(cpp_out):
            ir = extract_ir(_FakeBP())

        self.assertEqual(ir["version"], 5)
        # class_settings auto-inserted with empty defaults when cpp dump_class_settings is absent.
        self.assertEqual(ir.get("class_settings"), {"parent_class": "", "interfaces": []})
        node = ir["graphs"]["EventGraph"]["nodes"]["K2Node_Knot_0"]
        self.assertEqual(node["class"], "K2Node_Knot")
        self.assertEqual(node["pos"], [100, 200])
        self.assertEqual(node["guid"], "AAAA0000BBBB1111CCCC2222DDDD3333")
        self.assertEqual(set(node["pins"]), {"InputPin", "OutputPin"})

    def test_links_canonicalize_sort_order(self):
        # cpp emits links in node-iteration order; extract_ir must sort them so
        # diff_ir's set-based link comparison is stable across re-saves.
        cpp_out = json.dumps({
            "version": 4,
            "graphs": {
                "EventGraph": {
                    "kind": "ubergraph",
                    "nodes": {},
                    "links": [
                        {"from": ["B", "out"], "from_idx": 0, "to": ["X", "in"]},
                        {"from": ["A", "out"], "from_idx": 1, "to": ["Y", "in"]},
                        {"from": ["A", "out"], "from_idx": 0, "to": ["Z", "in"]},
                    ],
                },
            },
            "variables": {},
            "widgets": {},
        })
        with _mock_cpp(cpp_out):
            ir = extract_ir(_FakeBP())

        links = ir["graphs"]["EventGraph"]["links"]
        self.assertEqual(len(links), 3)
        # Sorted by (from_node, from_pin, from_idx, to_node, to_pin)
        self.assertEqual(links[0]["from"], ["A", "out"])
        self.assertEqual(links[0]["from_idx"], 0)
        self.assertEqual(links[1]["from"], ["A", "out"])
        self.assertEqual(links[1]["from_idx"], 1)
        self.assertEqual(links[2]["from"], ["B", "out"])

    def test_empty_guid_dropped(self):
        # A 32-zero guid (legacy "no guid" sentinel) and an empty-string guid
        # should both be removed so rename detection treats the node/var as
        # GUID-less (matches v3 behavior).
        cpp_out = json.dumps({
            "version": 4,
            "graphs": {
                "G": {
                    "kind": "function",
                    "nodes": {
                        "N1": {
                            "class": "K2Node_Self", "pos": [0, 0],
                            "guid": "00000000000000000000000000000000",
                            "meta": {}, "pins": {},
                        },
                        "N2": {
                            "class": "K2Node_Self", "pos": [0, 0],
                            "guid": "",
                            "meta": {}, "pins": {},
                        },
                        "N3": {
                            "class": "K2Node_Self", "pos": [0, 0],
                            "guid": "DEADBEEFCAFE0123456789ABCDEF0123",
                            "meta": {}, "pins": {},
                        },
                    },
                    "links": [],
                },
            },
            "variables": {
                "V_NoGuid": {"category": "bool", "subobject": "", "default": "false", "guid": ""},
                "V_ZeroGuid": {"category": "bool", "subobject": "", "default": "true",
                               "guid": "00000000000000000000000000000000"},
                "V_Real": {"category": "int", "subobject": "", "default": "0",
                           "guid": "11112222333344445555666677778888"},
            },
            "widgets": {},
        })
        with _mock_cpp(cpp_out):
            ir = extract_ir(_FakeBP())

        nodes = ir["graphs"]["G"]["nodes"]
        self.assertNotIn("guid", nodes["N1"])
        self.assertNotIn("guid", nodes["N2"])
        self.assertEqual(nodes["N3"]["guid"], "DEADBEEFCAFE0123456789ABCDEF0123")

        vars_ = ir["variables"]
        self.assertNotIn("guid", vars_["V_NoGuid"])
        self.assertNotIn("guid", vars_["V_ZeroGuid"])
        self.assertEqual(vars_["V_Real"]["guid"], "11112222333344445555666677778888")

    def test_missing_top_level_keys_get_defaults(self):
        # If cpp ever emits a partial document (e.g. a pure Actor BP with no
        # widgets), make sure the Python side still produces all 4 top-level keys.
        cpp_out = json.dumps({"version": 4, "graphs": {}})  # no variables, no widgets
        with _mock_cpp(cpp_out):
            ir = extract_ir(_FakeBP())
        self.assertIn("variables", ir)
        self.assertIn("widgets", ir)
        self.assertEqual(ir["variables"], {})
        self.assertEqual(ir["widgets"], {})

    def test_ir_to_json_roundtrip(self):
        ir = {
            "version": 4,
            "graphs": {"G": {"kind": "ubergraph", "nodes": {}, "links": []}},
            "variables": {},
            "widgets": {},
        }
        s = ir_to_json(ir)
        parsed = json.loads(s)
        self.assertEqual(parsed, ir)


if __name__ == "__main__":
    unittest.main()
