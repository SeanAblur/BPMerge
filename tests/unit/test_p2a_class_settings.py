"""
P2-A: class_settings + node-meta rebind diff/merge tests.

Synthetic IRs only — these tests don't touch UE. They verify that diff_ir
generates the right ops in the right order and that merge3 detects the
two new conflicts (parent_class_clash, node_meta_clash).
"""

import unittest

from tests.unit import _bootstrap  # noqa: F401

from lib.diff_ir import diff_ir
from lib.merge3 import merge_patches


def _empty_ir(parent_class="", interfaces=None):
    return {
        "version": 5,
        "class_settings": {
            "parent_class": parent_class,
            "interfaces": list(interfaces or []),
        },
        "graphs": {"EventGraph": {"kind": "ubergraph", "nodes": {}, "links": []}},
        "variables": {},
        "widgets": {},
    }


def _ir_with_var_node(parent_class, var_name, *, node_id="K2Node_VariableGet_0"):
    """One-node IR with a single VariableGet node referencing the named var."""
    ir = _empty_ir(parent_class)
    ir["graphs"]["EventGraph"]["nodes"] = {
        node_id: {
            "class": "K2Node_VariableGet",
            "pos": [0, 0],
            "meta": {"op": "get", "variable": var_name, "variable_class": "Self"},
            "pins": {var_name: {"dir": 1, "default": ""}, "self": {"dir": 1, "default": ""}},
        }
    }
    return ir


class TestClassSettingsDiff(unittest.TestCase):

    def test_parent_class_change_emits_set_parent_class(self):
        base = _empty_ir(parent_class="/Script/UMG.UserWidget")
        after = _empty_ir(parent_class="/Script/Ablur.LYRenderModalBase")
        patches = diff_ir(base, after)
        spc = [p for p in patches if p["op"] == "set_parent_class"]
        self.assertEqual(len(spc), 1)
        self.assertEqual(spc[0]["parent_class"], "/Script/Ablur.LYRenderModalBase")

    def test_no_parent_change_emits_no_op(self):
        base = _empty_ir(parent_class="/Script/UMG.UserWidget")
        after = _empty_ir(parent_class="/Script/UMG.UserWidget")
        patches = diff_ir(base, after)
        self.assertFalse(any(p["op"] == "set_parent_class" for p in patches))

    def test_interface_add_remove(self):
        base = _empty_ir(parent_class="/Script/UMG.UserWidget",
                         interfaces=["/Game/I/IA.IA_C"])
        after = _empty_ir(parent_class="/Script/UMG.UserWidget",
                          interfaces=["/Game/I/IB.IB_C"])
        patches = diff_ir(base, after)
        adds = [p for p in patches if p["op"] == "add_interface"]
        rems = [p for p in patches if p["op"] == "remove_interface"]
        self.assertEqual([p["interface"] for p in adds], ["/Game/I/IB.IB_C"])
        self.assertEqual([p["interface"] for p in rems], ["/Game/I/IA.IA_C"])


class TestNodeMetaRebindDiff(unittest.TestCase):

    def test_variableget_rename_emits_set_node_meta(self):
        # Same node id on both sides; meta.variable changes (the LY_RenderModal pattern).
        base = _ir_with_var_node("/Script/UMG.UserWidget", "Aspect Ratio")
        after = _ir_with_var_node("/Script/Ablur.LYRenderModalBase", "AspectRatio")
        patches = diff_ir(base, after)
        snm = [p for p in patches if p["op"] == "set_node_meta"]
        self.assertEqual(len(snm), 1)
        self.assertEqual(snm[0]["class"], "K2Node_VariableGet")
        self.assertEqual(snm[0]["meta"], {"variable": "AspectRatio"})

    def test_no_meta_change_no_set_node_meta(self):
        base = _ir_with_var_node("/Script/UMG.UserWidget", "X")
        after = _ir_with_var_node("/Script/UMG.UserWidget", "X")
        patches = diff_ir(base, after)
        self.assertFalse(any(p["op"] == "set_node_meta" for p in patches))


class TestApplyOrder(unittest.TestCase):
    """The patch list must order set_parent_class *before* set_node_meta and
    *both before* remove_variable so that VariableGet/Set nodes can rebind to
    the inherited variable before the local var is removed."""

    def test_canonical_order(self):
        base = _ir_with_var_node("/Script/UMG.UserWidget", "Aspect Ratio")
        base["variables"] = {"Aspect Ratio": {"category": "bool", "subobject": "", "default": ""}}
        after = _ir_with_var_node("/Script/Ablur.LYRenderModalBase", "AspectRatio")
        # No "AspectRatio" var locally — it's inherited from parent.
        patches = diff_ir(base, after)
        ops_in_order = [p["op"] for p in patches]
        self.assertIn("set_parent_class", ops_in_order)
        self.assertIn("set_node_meta", ops_in_order)
        self.assertIn("remove_variable", ops_in_order)
        i_parent = ops_in_order.index("set_parent_class")
        i_meta   = ops_in_order.index("set_node_meta")
        i_remvar = ops_in_order.index("remove_variable")
        self.assertLess(i_parent, i_meta,   "set_parent_class must precede set_node_meta")
        self.assertLess(i_meta,   i_remvar, "set_node_meta must precede remove_variable")

    def test_disconnect_before_meta_before_connect(self):
        # Two-node graph: VariableGet → Func.A ; after: same node ids but the var
        # was renamed and the destination pin name changed. We expect
        # disconnect (old) → set_node_meta → connect (new).
        def _ir(var_name, conn_pin):
            ir = _ir_with_var_node("/Script/UMG.UserWidget", var_name)
            ir["graphs"]["EventGraph"]["nodes"]["K2Node_CallFunction_0"] = {
                "class": "K2Node_CallFunction",
                "pos": [200, 0], "meta": {},
                "pins": {conn_pin: {"dir": 0, "default": ""}},
            }
            ir["graphs"]["EventGraph"]["links"] = [
                {"from": ["K2Node_VariableGet_0", var_name], "from_idx": 0,
                 "to":   ["K2Node_CallFunction_0", conn_pin]},
            ]
            return ir
        base = _ir("Aspect Ratio", "Aspect Ratio")
        after = _ir("AspectRatio", "AspectRatio")
        # Force parent change so set_node_meta can fire (only on common nodes with
        # rebindable meta keys whose value changed).
        after["class_settings"]["parent_class"] = "/Script/Ablur.LYRenderModalBase"
        patches = diff_ir(base, after)
        ops = [p["op"] for p in patches]
        i_disc = ops.index("disconnect") if "disconnect" in ops else -1
        i_meta = ops.index("set_node_meta") if "set_node_meta" in ops else -1
        i_conn = ops.index("connect") if "connect" in ops else -1
        self.assertGreaterEqual(i_disc, 0, "expected a disconnect for old pin name")
        self.assertGreaterEqual(i_meta, 0, "expected set_node_meta for variable rename")
        self.assertGreaterEqual(i_conn, 0, "expected a connect for new pin name")
        self.assertLess(i_disc, i_meta, "disconnect must precede set_node_meta")
        self.assertLess(i_meta, i_conn, "set_node_meta must precede connect")


class TestMergeConflicts(unittest.TestCase):

    def test_parent_class_clash(self):
        po = [{"op": "set_parent_class", "parent_class": "/Script/A.X"}]
        pt = [{"op": "set_parent_class", "parent_class": "/Script/A.Y"}]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["reason"], "parent_class_clash")
        self.assertFalse(any(p["op"] == "set_parent_class" for p in merged))

    def test_parent_class_agree_dedups(self):
        po = [{"op": "set_parent_class", "parent_class": "/Script/A.Z"}]
        pt = [{"op": "set_parent_class", "parent_class": "/Script/A.Z"}]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(conflicts, [])
        self.assertEqual(sum(1 for p in merged if p["op"] == "set_parent_class"), 1)

    def test_node_meta_clash(self):
        po = [{"op": "set_node_meta", "graph": "EventGraph",
               "id": "K2Node_VariableGet_0", "class": "K2Node_VariableGet",
               "meta": {"variable": "X"}}]
        pt = [{"op": "set_node_meta", "graph": "EventGraph",
               "id": "K2Node_VariableGet_0", "class": "K2Node_VariableGet",
               "meta": {"variable": "Y"}}]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["reason"], "node_meta_clash")

    def test_interface_independent(self):
        # Different interfaces — keys differ, both go through, no conflict.
        po = [{"op": "add_interface", "interface": "/Game/I/IA.IA_C"}]
        pt = [{"op": "add_interface", "interface": "/Game/I/IB.IB_C"}]
        merged, conflicts = merge_patches(po, pt)
        self.assertEqual(conflicts, [])
        ifaces = sorted(p["interface"] for p in merged if p["op"] == "add_interface")
        self.assertEqual(ifaces, ["/Game/I/IA.IA_C", "/Game/I/IB.IB_C"])


if __name__ == "__main__":
    unittest.main()
