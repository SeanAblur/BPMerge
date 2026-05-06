"""P2-Z: residual issue regressions.

These tests pin the behaviours that resolved 4 of the 5 LY_RenderModal residual
issues so they don't silently regress:
  - set_default_object empty path means *clear*, not *no-op*. Tested via the
    diff path: an empty after value generates a set_default_object patch with
    object_path="" — the cpp helper's behaviour itself is exercised at the
    integration layer (LY_RenderModal sample).
  - verify's connect matcher accepts a same-(from,to) plain match when the
    multi-link from_idx index has shifted (e.g. after ReconstructNode rewrites
    a node's pin set).

The 5th residual issue (same-id node with a different bound UFunction) is
intentionally NOT auto-rebound — see lib/diff_ir._REBINDABLE_META_KEYS_BY_CLASS
for the rationale.
"""

import unittest

from tests.unit import _bootstrap  # noqa: F401

from lib.diff_ir import diff_ir
from lib.verify import verify_patches_reflected


def _ir_with_pin_default_object(node_id, pin_name, default_object):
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
                        "meta": {"function": "/X.Y.Z"},
                        "pins": {
                            pin_name: dict(
                                {"dir": 0, "default": ""},
                                **({"default_object": default_object}
                                   if default_object else {}),
                            ),
                        },
                    },
                },
                "links": [],
            },
        },
        "variables": {},
        "widgets": {},
    }


class TestEmptyDefaultObjectDiff(unittest.TestCase):

    def test_clearing_default_object_emits_empty_path_patch(self):
        # base has a default_object; after has none — the diff must generate a
        # set_default_object patch with object_path="" so the apply layer can
        # explicitly clear it.
        base = _ir_with_pin_default_object("N", "P", "/Script/Engine.Default__Foo")
        after = _ir_with_pin_default_object("N", "P", "")
        patches = diff_ir(base, after)
        sdo = [p for p in patches if p["op"] == "set_default_object"]
        self.assertEqual(len(sdo), 1)
        self.assertEqual(sdo[0]["object_path"], "")


class TestConnectMatcherFanoutTolerance(unittest.TestCase):
    """When ReconstructNode swaps a node's multi-link fan-out order, verify's
    connect matcher should accept a plain (from, to) match even if from_idx
    differs from the patch."""

    def test_plain_match_accepted_when_idx_shifts(self):
        # Patch: connect with from_idx=0
        patches = [
            {"op": "connect", "graph": "G",
             "from": ["A", "out"], "from_idx": 0,
             "to":   ["B", "in"]},
        ]
        # Result IR: same logical link but at from_idx=1 (e.g. fan-out shifted)
        result_ir = {
            "graphs": {
                "G": {
                    "nodes": {
                        "A": {"class": "X", "pos": [0, 0], "meta": {}, "pins": {}},
                        "B": {"class": "X", "pos": [0, 0], "meta": {}, "pins": {}},
                    },
                    "links": [
                        {"from": ["A", "out"], "from_idx": 1, "to": ["B", "in"]},
                    ],
                },
            },
            "variables": {}, "widgets": {},
        }
        issues = verify_patches_reflected(result_ir, patches, id_map={})
        self.assertEqual(issues, [], f"connect should pass via plain-match fallback; got {issues}")

    def test_missing_link_still_fails(self):
        # Same patch as above but the result has NO matching link at all.
        patches = [
            {"op": "connect", "graph": "G",
             "from": ["A", "out"], "from_idx": 0,
             "to":   ["B", "in"]},
        ]
        result_ir = {
            "graphs": {
                "G": {
                    "nodes": {
                        "A": {"class": "X", "pos": [0, 0], "meta": {}, "pins": {}},
                        "B": {"class": "X", "pos": [0, 0], "meta": {}, "pins": {}},
                    },
                    "links": [],
                },
            },
            "variables": {}, "widgets": {},
        }
        issues = verify_patches_reflected(result_ir, patches, id_map={})
        self.assertEqual(len(issues), 1)
        self.assertIn("missing in G", issues[0])


if __name__ == "__main__":
    unittest.main()
