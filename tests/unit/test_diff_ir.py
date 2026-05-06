"""Pure-Python unit tests for lib/diff_ir.py — no UE editor required."""
# Inline bootstrap so this works under both `python -m unittest discover` (which loads
# test modules as top-level, breaking relative imports) and direct invocation.
import os as _os, sys as _sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_HERE)))  # repo root for `lib.*`
_sys.path.insert(0, _HERE)  # tests/unit for `_bootstrap`
import _bootstrap  # noqa: F401  — registers dummy `unreal`

import unittest
from lib.diff_ir import diff_ir


def _empty_ir():
    return {"version": 4, "graphs": {}, "variables": {}, "widgets": {}}


def _ir_with_graph(graph_name="EventGraph", kind="ubergraph", nodes=None, links=None):
    ir = _empty_ir()
    ir["graphs"][graph_name] = {
        "kind": kind,
        "nodes": nodes or {},
        "links": links or [],
    }
    return ir


def _node(cls="K2Node_IfThenElse", pos=(0, 0), meta=None, pins=None, guid=None):
    n = {"class": cls, "pos": list(pos), "meta": meta or {}, "pins": pins or {}}
    if guid:
        n["guid"] = guid
    return n


def _pin(dir_=1, default=""):
    p = {"dir": dir_, "default": default}
    return p


def _ops(patches):
    return [p["op"] for p in patches]


class TestDiffEmpty(unittest.TestCase):
    def test_empty_vs_empty(self):
        self.assertEqual(diff_ir(_empty_ir(), _empty_ir()), [])

    def test_same_graph_no_changes(self):
        base = _ir_with_graph(nodes={"N1": _node()})
        after = _ir_with_graph(nodes={"N1": _node()})
        self.assertEqual(diff_ir(base, after), [])


class TestDiffNodes(unittest.TestCase):
    def test_add_node_in_existing_graph(self):
        base = _ir_with_graph()
        after = _ir_with_graph(nodes={"N1": _node(cls="K2Node_IfThenElse", pos=(10, 20))})
        patches = diff_ir(base, after)
        adds = [p for p in patches if p["op"] == "add_node"]
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["id"], "N1")
        self.assertEqual(adds[0]["class"], "K2Node_IfThenElse")
        self.assertEqual(adds[0]["pos"], [10, 20])
        self.assertEqual(adds[0]["graph"], "EventGraph")

    def test_remove_node(self):
        base = _ir_with_graph(nodes={"N1": _node()})
        after = _ir_with_graph()
        patches = diff_ir(base, after)
        self.assertIn("remove_node", _ops(patches))

    def test_set_pos_only(self):
        base = _ir_with_graph(nodes={"N1": _node(pos=(0, 0))})
        after = _ir_with_graph(nodes={"N1": _node(pos=(100, 200))})
        patches = diff_ir(base, after)
        pos_patches = [p for p in patches if p["op"] == "set_pos"]
        self.assertEqual(len(pos_patches), 1)
        self.assertEqual(pos_patches[0]["pos"], [100, 200])

    def test_pin_default_change(self):
        base = _ir_with_graph(nodes={"N1": _node(pins={"In": _pin(default="0")})})
        after = _ir_with_graph(nodes={"N1": _node(pins={"In": _pin(default="42")})})
        patches = diff_ir(base, after)
        sd = [p for p in patches if p["op"] == "set_default"]
        self.assertEqual(len(sd), 1)
        self.assertEqual(sd[0]["value"], "42")
        self.assertEqual(sd[0]["pin"], "In")


class TestDiffLinks(unittest.TestCase):
    def test_connect(self):
        base = _ir_with_graph(nodes={"N1": _node(), "N2": _node()})
        after = _ir_with_graph(
            nodes={"N1": _node(), "N2": _node()},
            links=[{"from": ["N1", "Out"], "from_idx": 0, "to": ["N2", "In"]}],
        )
        patches = diff_ir(base, after)
        cons = [p for p in patches if p["op"] == "connect"]
        self.assertEqual(len(cons), 1)
        self.assertEqual(cons[0]["from"], ["N1", "Out"])
        self.assertEqual(cons[0]["to"], ["N2", "In"])
        self.assertEqual(cons[0]["from_idx"], 0)

    def test_disconnect(self):
        base = _ir_with_graph(
            nodes={"N1": _node(), "N2": _node()},
            links=[{"from": ["N1", "Out"], "from_idx": 0, "to": ["N2", "In"]}],
        )
        after = _ir_with_graph(nodes={"N1": _node(), "N2": _node()})
        patches = diff_ir(base, after)
        disc = [p for p in patches if p["op"] == "disconnect"]
        self.assertEqual(len(disc), 1)

    def test_multilink_from_idx_preserved(self):
        """Two links from the same output pin must yield two distinct connect patches."""
        base = _ir_with_graph(nodes={"S": _node(), "A": _node(), "B": _node()})
        after = _ir_with_graph(
            nodes={"S": _node(), "A": _node(), "B": _node()},
            links=[
                {"from": ["S", "Then"], "from_idx": 0, "to": ["A", "Exec"]},
                {"from": ["S", "Then"], "from_idx": 1, "to": ["B", "Exec"]},
            ],
        )
        patches = diff_ir(base, after)
        cons = [p for p in patches if p["op"] == "connect"]
        self.assertEqual(len(cons), 2)
        idxs = sorted(p["from_idx"] for p in cons)
        self.assertEqual(idxs, [0, 1])

    def test_remove_node_skips_link_removal_on_dead_endpoint(self):
        """Removing a node should not emit disconnect patches for its now-dead links."""
        base = _ir_with_graph(
            nodes={"N1": _node(), "N2": _node()},
            links=[{"from": ["N1", "Out"], "from_idx": 0, "to": ["N2", "In"]}],
        )
        after = _ir_with_graph(nodes={"N2": _node()})  # N1 removed
        patches = diff_ir(base, after)
        disc = [p for p in patches if p["op"] == "disconnect"]
        self.assertEqual(disc, [], "Disconnects for a removed-node endpoint should be suppressed")


class TestDiffVariables(unittest.TestCase):
    def test_add_variable(self):
        base = _empty_ir()
        after = _empty_ir()
        after["variables"]["Speed"] = {
            "category": "float", "subobject": "", "default": "1.0", "guid": "AAA"
        }
        patches = diff_ir(base, after)
        adds = [p for p in patches if p["op"] == "add_variable"]
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["name"], "Speed")
        self.assertEqual(adds[0]["category"], "float")

    def test_remove_variable(self):
        base = _empty_ir()
        base["variables"]["Speed"] = {"category": "float", "subobject": "", "default": "1.0", "guid": "AAA"}
        after = _empty_ir()
        patches = diff_ir(base, after)
        self.assertIn("remove_variable", _ops(patches))

    def test_rename_variable_via_guid(self):
        """Same GUID, different name → rename_variable (not remove + add)."""
        base = _empty_ir()
        base["variables"]["OldName"] = {"category": "int", "subobject": "", "default": "0", "guid": "GUID-X"}
        after = _empty_ir()
        after["variables"]["NewName"] = {"category": "int", "subobject": "", "default": "0", "guid": "GUID-X"}
        patches = diff_ir(base, after)
        self.assertIn("rename_variable", _ops(patches))
        self.assertNotIn("add_variable", _ops(patches))
        self.assertNotIn("remove_variable", _ops(patches))
        rn = [p for p in patches if p["op"] == "rename_variable"][0]
        self.assertEqual(rn["old"], "OldName")
        self.assertEqual(rn["new"], "NewName")

    def test_var_default_change(self):
        base = _empty_ir()
        base["variables"]["X"] = {"category": "int", "subobject": "", "default": "0", "guid": "G"}
        after = _empty_ir()
        after["variables"]["X"] = {"category": "int", "subobject": "", "default": "99", "guid": "G"}
        patches = diff_ir(base, after)
        svd = [p for p in patches if p["op"] == "set_variable_default"]
        self.assertEqual(len(svd), 1)
        self.assertEqual(svd[0]["default"], "99")


class TestDiffWidgets(unittest.TestCase):
    def test_add_widget(self):
        base = _empty_ir()
        after = _empty_ir()
        after["widgets"]["MyButton"] = {
            "class": "Button", "parent": "Root", "props": {}, "slot_props": {},
        }
        patches = diff_ir(base, after)
        aw = [p for p in patches if p["op"] == "add_widget"]
        self.assertEqual(len(aw), 1)
        self.assertEqual(aw[0]["name"], "MyButton")
        self.assertEqual(aw[0]["class"], "Button")

    def test_widget_property_change(self):
        base = _empty_ir()
        base["widgets"]["MyButton"] = {
            "class": "Button", "parent": "Root", "props": {"Text": "Old"}, "slot_props": {},
        }
        after = _empty_ir()
        after["widgets"]["MyButton"] = {
            "class": "Button", "parent": "Root", "props": {"Text": "New"}, "slot_props": {},
        }
        patches = diff_ir(base, after)
        sets = [p for p in patches if p["op"] == "set_widget_property"]
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0]["value"], "New")

    def test_widget_slot_property_change(self):
        base = _empty_ir()
        base["widgets"]["W"] = {
            "class": "Image", "parent": "Box", "props": {}, "slot_props": {"Padding": "(0,0,0,0)"},
        }
        after = _empty_ir()
        after["widgets"]["W"] = {
            "class": "Image", "parent": "Box", "props": {}, "slot_props": {"Padding": "(8,4,8,4)"},
        }
        patches = diff_ir(base, after)
        sets = [p for p in patches if p["op"] == "set_widget_slot_property"]
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0]["value"], "(8,4,8,4)")


class TestDiffGraphs(unittest.TestCase):
    def test_add_function_graph_skips_auto_entry_result(self):
        """A new function graph emits add_graph + nodes excluding auto-created Entry/Result."""
        base = _empty_ir()
        after = _ir_with_graph(
            graph_name="MyFunc", kind="function",
            nodes={
                "Entry": _node(cls="K2Node_FunctionEntry"),
                "Result": _node(cls="K2Node_FunctionResult"),
                "Body": _node(cls="K2Node_IfThenElse"),
            },
        )
        patches = diff_ir(base, after)
        ops = _ops(patches)
        self.assertIn("add_graph", ops)
        # Only Body (non-auto) should appear as add_node.
        adds = [p for p in patches if p["op"] == "add_node"]
        self.assertEqual([p["id"] for p in adds], ["Body"])

    def test_remove_graph(self):
        base = _ir_with_graph(graph_name="OldFn", kind="function", nodes={"N": _node()})
        after = _empty_ir()
        patches = diff_ir(base, after)
        self.assertIn("remove_graph", _ops(patches))


if __name__ == "__main__":
    unittest.main()
