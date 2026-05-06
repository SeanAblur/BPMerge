"""Pure-Python unit tests for lib/merge3.py — covers all 12 conflict rules + dedup + rename rewrite."""
import os as _os, sys as _sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_HERE)))
_sys.path.insert(0, _HERE)
import _bootstrap  # noqa: F401

import unittest
from lib.merge3 import merge_patches


def _add_node(graph, nid, cls="K2Node_IfThenElse", pos=(0, 0), meta=None):
    return {"op": "add_node", "graph": graph, "id": nid, "class": cls,
            "pos": list(pos), "meta": meta or {}}


def _set_pos(graph, nid, pos):
    return {"op": "set_pos", "graph": graph, "id": nid, "pos": list(pos)}


def _set_default(graph, nid, pin, value):
    return {"op": "set_default", "graph": graph, "id": nid, "pin": pin, "value": value}


def _connect(graph, src_node, src_pin, dst_node, dst_pin, idx=0):
    return {"op": "connect", "graph": graph,
            "from": [src_node, src_pin], "from_idx": idx,
            "to": [dst_node, dst_pin]}


def _ops(patches):
    return [p["op"] for p in patches]


def _reasons(conflicts):
    return [c["reason"] for c in conflicts]


class TestMergeDedup(unittest.TestCase):
    def test_both_sides_same_add(self):
        """Both sides add an identical node → merged once, no conflict."""
        po = [_add_node("G", "N1")]
        pt = [_add_node("G", "N1")]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(conflicts, [])
        adds = [p for p in merged if p["op"] == "add_node"]
        self.assertEqual(len(adds), 1)

    def test_both_sides_same_default(self):
        po = [_set_default("G", "N1", "P", "42")]
        pt = [_set_default("G", "N1", "P", "42")]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(conflicts, [])
        sd = [p for p in merged if p["op"] == "set_default"]
        self.assertEqual(len(sd), 1)

    def test_disjoint_changes(self):
        """Each side touches a different node — both included, no conflict."""
        po = [_add_node("G", "N1")]
        pt = [_add_node("G", "N2")]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(conflicts, [])
        ids = sorted(p["id"] for p in merged if p["op"] == "add_node")
        self.assertEqual(ids, ["N1", "N2"])


class TestMergeConflictRules(unittest.TestCase):
    """Cover all 12 conflict reason strings exposed by merge_patches."""

    def test_add_id_collision(self):
        po = [_add_node("G", "N1", cls="K2Node_IfThenElse")]
        pt = [_add_node("G", "N1", cls="K2Node_CallFunction", meta={"function": "/Script/Engine.X.Y"})]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("add_id_collision", _reasons(conflicts))

    def test_pos_clash(self):
        po = [_set_pos("G", "N1", (0, 0))]
        pt = [_set_pos("G", "N1", (100, 100))]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("pos_clash", _reasons(conflicts))

    def test_default_clash(self):
        po = [_set_default("G", "N1", "P", "1")]
        pt = [_set_default("G", "N1", "P", "2")]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("default_clash", _reasons(conflicts))

    def test_graph_kind_clash(self):
        po = [{"op": "add_graph", "graph": "X", "kind": "function"}]
        pt = [{"op": "add_graph", "graph": "X", "kind": "macro"}]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("graph_kind_clash", _reasons(conflicts))

    def test_var_type_clash(self):
        po = [{"op": "add_variable", "name": "V", "category": "bool", "subobject": "", "default": ""}]
        pt = [{"op": "add_variable", "name": "V", "category": "int", "subobject": "", "default": ""}]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("var_type_clash", _reasons(conflicts))

    def test_var_rename_clash(self):
        po = [{"op": "rename_variable", "old": "A", "new": "B"}]
        pt = [{"op": "rename_variable", "old": "A", "new": "C"}]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("var_rename_clash", _reasons(conflicts))

    def test_var_default_clash(self):
        po = [{"op": "set_variable_default", "name": "V", "default": "1"}]
        pt = [{"op": "set_variable_default", "name": "V", "default": "2"}]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("var_default_clash", _reasons(conflicts))

    def test_widget_class_clash(self):
        po = [{"op": "add_widget", "name": "W", "class": "Button", "parent": "Root"}]
        pt = [{"op": "add_widget", "name": "W", "class": "Image", "parent": "Root"}]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("widget_class_clash", _reasons(conflicts))

    def test_widget_prop_clash(self):
        po = [{"op": "set_widget_property", "widget": "W", "property": "Text", "value": "A"}]
        pt = [{"op": "set_widget_property", "widget": "W", "property": "Text", "value": "B"}]
        _, conflicts = merge_patches(po, pt)
        self.assertIn("widget_prop_clash", _reasons(conflicts))

    def test_remove_vs_modify(self):
        po = [{"op": "remove_node", "graph": "G", "id": "N1"}]
        pt = [_set_pos("G", "N1", (50, 50))]
        _, conflicts = merge_patches(po, pt)
        # Reason text includes "remove_vs_modify" prefix with side info.
        self.assertTrue(any(r.startswith("remove_vs_modify") for r in _reasons(conflicts)))

    def test_remove_vs_link(self):
        po = [{"op": "remove_node", "graph": "G", "id": "N1"}]
        pt = [_connect("G", "N1", "Out", "N2", "In")]
        _, conflicts = merge_patches(po, pt)
        self.assertTrue(any(r.startswith("remove_vs_link") for r in _reasons(conflicts)))

    def test_remove_var_vs_use(self):
        """One side removes V, the other side uses it via VariableGet → conflict."""
        po = [{"op": "remove_variable", "name": "V"}]
        pt = [_add_node("G", "GetV", cls="K2Node_VariableGet", meta={"variable": "V"})]
        _, conflicts = merge_patches(po, pt)
        self.assertTrue(any(r.startswith("remove_var_vs_var_use") for r in _reasons(conflicts)))


class TestSemanticAutoRewrite(unittest.TestCase):
    """rename A→B on one side + use(A) on the other → auto-rewritten to use(B), no conflict."""

    def test_rename_rewrites_other_sides_variable_get(self):
        po = [{"op": "rename_variable", "old": "A", "new": "B"}]
        pt = [_add_node("G", "Get1", cls="K2Node_VariableGet", meta={"variable": "A"})]
        merged, conflicts = merge_patches(po, pt)
        # No conflict, theirs's add_node now references "B".
        self.assertEqual([c for c in conflicts if c["reason"].startswith("remove_var")], [])
        rewritten = [p for p in merged
                     if p["op"] == "add_node"
                     and p.get("class") == "K2Node_VariableGet"]
        self.assertEqual(len(rewritten), 1)
        self.assertEqual(rewritten[0]["meta"]["variable"], "B")

    def test_rename_rewrites_set_variable_default(self):
        po = [{"op": "rename_variable", "old": "A", "new": "B"}]
        pt = [{"op": "set_variable_default", "name": "A", "default": "5"}]
        merged, _ = merge_patches(po, pt)
        svd = [p for p in merged if p["op"] == "set_variable_default"]
        self.assertEqual(len(svd), 1)
        self.assertEqual(svd[0]["name"], "B")


class TestApplyOrder(unittest.TestCase):
    """merged result must be sorted in the documented apply order:
    rename/add_var → add_graph → add_widget → add_node → set_pos → set_default* →
    set_variable_default → set_widget_property* → connect → disconnect → remove_node →
    remove_widget → remove_graph → remove_variable
    """

    def test_apply_order_rank_monotonic(self):
        order = {
            "rename_variable": 0, "add_variable": 0,
            "add_graph": 1, "add_widget": 2, "add_node": 3,
            "set_pos": 4, "set_default": 5, "set_default_object": 5, "set_default_text": 5,
            "set_variable_default": 6,
            "set_widget_property": 7, "set_widget_slot_property": 7,
            "connect": 8, "disconnect": 9,
            "remove_node": 10, "remove_widget": 11, "remove_graph": 12, "remove_variable": 13,
        }
        po = [
            {"op": "remove_node", "graph": "G", "id": "Old"},
            _connect("G", "S", "Out", "D", "In"),
            _set_default("G", "N", "P", "v"),
            _add_node("G", "N"),
            {"op": "add_variable", "name": "V", "category": "int", "subobject": "", "default": "0"},
        ]
        pt = []
        merged, _ = merge_patches(po, pt)
        ranks = [order[p["op"]] for p in merged]
        self.assertEqual(ranks, sorted(ranks),
                         msg=f"merged ops out of order: {[p['op'] for p in merged]}")


if __name__ == "__main__":
    unittest.main()
