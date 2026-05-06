"""
Regression sentinels for two correctness fixes in merge3 / resolve_with_policy.

1. set_default* variant collision — `set_default`, `set_default_object`, and
   `set_default_text` operate on different cpp pin fields. Treating them as the
   same key would spuriously fire `default_clash` when ours sets one variant and
   theirs sets another.

2. resolve_with_policy apply-order — extras pulled from conflicts under
   --resolve=ours/theirs must re-sort with the merged list, otherwise a `set_pos`
   from theirs can land before its `add_node`.
"""
import os as _os, sys as _sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_HERE)))
_sys.path.insert(0, _HERE)
import _bootstrap  # noqa: F401

import unittest

from lib.merge3 import merge_patches, sort_patches


class TestSetDefaultVariantNoCollision(unittest.TestCase):

    def test_different_variants_same_pin_no_conflict(self):
        """Ours sets `default` (string), theirs sets `default_text` (FText) on
        the same pin → both should auto-merge. Pre-fix this fired `default_clash`
        because they shared the merge key."""
        ours = [{"op": "set_default", "graph": "EventGraph", "id": "N1",
                 "pin": "p", "value": "hello"}]
        theirs = [{"op": "set_default_text", "graph": "EventGraph", "id": "N1",
                   "pin": "p", "text": "hi"}]
        merged, conflicts = merge_patches(ours, theirs)
        self.assertEqual(conflicts, [],
                         f"different variants should not conflict; got: {conflicts}")
        self.assertEqual(len(merged), 2,
                         f"both patches should land in merged; got: {merged}")

    def test_same_variant_different_value_still_clashes(self):
        """Ours and theirs both `set_default` on the same pin with different
        values → must still produce default_clash (no false negative)."""
        ours = [{"op": "set_default", "graph": "EventGraph", "id": "N1",
                 "pin": "p", "value": "hello"}]
        theirs = [{"op": "set_default", "graph": "EventGraph", "id": "N1",
                   "pin": "p", "value": "goodbye"}]
        merged, conflicts = merge_patches(ours, theirs)
        self.assertEqual(len(conflicts), 1)
        self.assertTrue(conflicts[0]["reason"].startswith("default_clash"),
                        f"expected default_clash, got: {conflicts[0]}")

    def test_same_variant_same_value_dedups(self):
        """Same variant + same value → dedup (no conflict, single patch in merged)."""
        ours = [{"op": "set_default_text", "graph": "EventGraph", "id": "N1",
                 "pin": "p", "text": "shared"}]
        theirs = [{"op": "set_default_text", "graph": "EventGraph", "id": "N1",
                   "pin": "p", "text": "shared"}]
        merged, conflicts = merge_patches(ours, theirs)
        self.assertEqual(conflicts, [])
        self.assertEqual(len(merged), 1, f"expected dedup, got {merged}")


class TestSortPatchesApplyOrder(unittest.TestCase):

    def test_sort_patches_preserves_apply_order_after_splice(self):
        """sort_patches must place add_node before set_pos / connect referencing it.
        Simulates resolve_with_policy splicing conflict-derived patches into merged."""
        merged = [
            {"op": "add_node", "graph": "G", "id": "N1", "class": "K2Node_IfThenElse",
             "pos": [0, 0], "meta": {}},
        ]
        # Simulate an "extra" patch pulled from a conflict — appends at the end before sort.
        extra_set_pos = {"op": "set_pos", "graph": "G", "id": "N1", "pos": [100, 100]}
        out = sort_patches(merged + [extra_set_pos])
        # add_node (rank 3) must precede set_pos (rank 4).
        ops = [p["op"] for p in out]
        self.assertEqual(ops.index("add_node"), 0)
        self.assertEqual(ops.index("set_pos"), 1)

    def test_sort_patches_pure_function(self):
        """sort_patches must not mutate the input list."""
        original = [
            {"op": "remove_node", "graph": "G", "id": "N1"},
            {"op": "add_node", "graph": "G", "id": "N2", "class": "K2Node_Self",
             "pos": [0, 0], "meta": {}},
        ]
        snapshot = list(original)  # shallow copy
        out = sort_patches(original)
        self.assertEqual(original, snapshot, "input list mutated")
        # Output: add_node (rank 3) before remove_node (rank 10)
        self.assertEqual(out[0]["op"], "add_node")
        self.assertEqual(out[1]["op"], "remove_node")

    def test_merge_patches_still_returns_sorted(self):
        """The fix moved sorting out of merge_patches into sort_patches. Verify
        merge_patches still produces sorted output (delegates to sort_patches)."""
        ours = [
            {"op": "remove_node", "graph": "G", "id": "N1"},
            {"op": "add_node", "graph": "G", "id": "N2", "class": "K2Node_Self",
             "pos": [0, 0], "meta": {}},
        ]
        theirs = []
        merged, _ = merge_patches(ours, theirs)
        ops = [p["op"] for p in merged]
        # add_node (rank 3) must come before remove_node (rank 10)
        self.assertLess(ops.index("add_node"), ops.index("remove_node"))


if __name__ == "__main__":
    unittest.main()
