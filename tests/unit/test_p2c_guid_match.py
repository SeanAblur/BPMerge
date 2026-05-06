"""P2-C: NodeGuid-based identity fallback in diff_ir."""

import unittest

from tests.unit import _bootstrap  # noqa: F401

from lib.diff_ir import diff_ir, _node_guid_rewrite


def _ir_with_node(node_id, guid):
    return {
        "version": 5,
        "class_settings": {"parent_class": "/X.Y", "interfaces": []},
        "graphs": {
            "G": {
                "kind": "function",
                "nodes": {
                    node_id: {
                        "class": "K2Node_CallFunction",
                        "pos": [0, 0],
                        "guid": guid,
                        "meta": {"function": "/X.Y.Z"},
                        "pins": {},
                    },
                },
                "links": [],
            },
        },
        "variables": {},
        "widgets": {},
    }


class TestGuidRewrite(unittest.TestCase):

    def test_same_guid_different_id_rewritten(self):
        base = _ir_with_node("K2Node_CallFunction_0", "GUID_AAAA")
        after = _ir_with_node("K2Node_CallFunction_5", "GUID_AAAA")
        rewritten = _node_guid_rewrite(base["graphs"]["G"], after["graphs"]["G"])
        self.assertIn("K2Node_CallFunction_0", rewritten["nodes"])
        self.assertNotIn("K2Node_CallFunction_5", rewritten["nodes"])

    def test_different_guid_no_rewrite(self):
        base = _ir_with_node("K2Node_CallFunction_0", "GUID_AAAA")
        after = _ir_with_node("K2Node_CallFunction_5", "GUID_BBBB")
        rewritten = _node_guid_rewrite(base["graphs"]["G"], after["graphs"]["G"])
        # Different guid → no rename. after_id stays as-is.
        self.assertIn("K2Node_CallFunction_5", rewritten["nodes"])

    def test_no_guid_no_rewrite(self):
        # Empty / missing guids — nothing to match against.
        base = _ir_with_node("A", "")
        after = _ir_with_node("B", "")
        rewritten = _node_guid_rewrite(base["graphs"]["G"], after["graphs"]["G"])
        self.assertIn("B", rewritten["nodes"])

    def test_collision_with_existing_id_skipped(self):
        # If the rewrite target already exists in `after` (different node), don't
        # rewrite — would collide and silently drop a node.
        base = _ir_with_node("X", "GUID_AAAA")
        after = {
            "kind": "function",
            "nodes": {
                "X": {"class": "K2Node_Y", "pos": [0, 0], "guid": "GUID_OTHER",
                      "meta": {}, "pins": {}},
                "Y": {"class": "K2Node_Y", "pos": [0, 0], "guid": "GUID_AAAA",
                      "meta": {}, "pins": {}},
            },
            "links": [],
        }
        rewritten = _node_guid_rewrite(base["graphs"]["G"], after)
        # Both should remain; rewrite skipped to avoid collision.
        self.assertIn("X", rewritten["nodes"])
        self.assertIn("Y", rewritten["nodes"])

    def test_links_rewritten_too(self):
        base_g = _ir_with_node("K2Node_A_0", "GUID_AAAA")["graphs"]["G"]
        # after carries the same node under a different id, plus a link from it.
        after_g = {
            "kind": "function",
            "nodes": {
                "K2Node_A_3": {"class": "K2Node_CallFunction", "pos": [0, 0],
                               "guid": "GUID_AAAA", "meta": {}, "pins": {}},
                "K2Node_B_0": {"class": "K2Node_CallFunction", "pos": [0, 0],
                               "guid": "GUID_BBBB", "meta": {}, "pins": {}},
            },
            "links": [
                {"from": ["K2Node_A_3", "out"], "from_idx": 0,
                 "to":   ["K2Node_B_0", "in"]},
            ],
        }
        rewritten = _node_guid_rewrite(base_g, after_g)
        self.assertEqual(rewritten["links"][0]["from"][0], "K2Node_A_0")


class TestDiffWithGuidRewrite(unittest.TestCase):

    def test_diff_treats_renamed_node_as_unchanged(self):
        base = _ir_with_node("K2Node_CallFunction_0", "GUID_SAME")
        after = _ir_with_node("K2Node_CallFunction_99", "GUID_SAME")
        patches = diff_ir(base, after)
        # Without P2-C this would be remove_node + add_node. With P2-C: zero
        # patches (the IRs are logically equivalent).
        self.assertEqual(patches, [])


if __name__ == "__main__":
    unittest.main()
