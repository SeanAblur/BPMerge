"""Pure-Python unit tests for lib/html_diff.py — verifies HTML rendering against IR/patch JSON files."""
import os as _os, sys as _sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_HERE)))
_sys.path.insert(0, _HERE)
import _bootstrap  # noqa: F401

import json
import os
import tempfile
import unittest

from lib.html_diff import render_diff


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


class TestHtmlDiff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bpmerge_html_diff_")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _empty_irs(self):
        empty = {"version": 4, "graphs": {}, "variables": {}, "widgets": {}}
        for name in ("ir_base.json", "ir_ours.json", "ir_theirs.json"):
            _write_json(os.path.join(self.tmp, name), empty)

    def test_render_minimal_no_inputs(self):
        """No input files at all — render_diff still produces a valid HTML skeleton."""
        out = render_diff(self.tmp)
        self.assertTrue(os.path.exists(out))
        with open(out, encoding="utf-8") as f:
            html = f.read()
        self.assertIn("<html", html)
        self.assertIn("BP Merge Diff", html)
        # No patches/conflicts means the muted "(no patches)" / "(no conflicts...)" placeholders.
        self.assertIn("no patches", html)

    def test_render_with_patches(self):
        self._empty_irs()
        merged = [
            {"op": "add_node", "graph": "G", "id": "N1", "class": "K2Node_IfThenElse",
             "pos": [0, 0], "meta": {}},
            {"op": "set_default", "graph": "G", "id": "N1", "pin": "P", "value": "42"},
        ]
        _write_json(os.path.join(self.tmp, "merged.json"), merged)
        out = render_diff(self.tmp)
        with open(out, encoding="utf-8") as f:
            html = f.read()
        self.assertIn("add_node", html)
        self.assertIn("set_default", html)
        self.assertIn("K2Node_IfThenElse", html)
        # Op-class CSS hook used by the renderer.
        self.assertIn("op-add_node", html)

    def test_render_with_conflicts(self):
        self._empty_irs()
        _write_json(os.path.join(self.tmp, "merged.json"), [])
        conflicts = [
            {"reason": "default_clash", "key": ["set_default", "G", "N1", "P"],
             "ours": {"op": "set_default", "graph": "G", "id": "N1", "pin": "P", "value": "1"},
             "theirs": {"op": "set_default", "graph": "G", "id": "N1", "pin": "P", "value": "2"}}
        ]
        _write_json(os.path.join(self.tmp, "conflicts.json"), conflicts)
        out = render_diff(self.tmp)
        with open(out, encoding="utf-8") as f:
            html = f.read()
        self.assertIn("default_clash", html)
        self.assertIn("conflict-reason", html)

    def test_render_with_variables(self):
        empty = {"version": 4, "graphs": {}, "variables": {}, "widgets": {}}
        base = dict(empty); base["variables"] = {"X": {"category": "int", "default": "0"}}
        ours = dict(empty); ours["variables"] = {"X": {"category": "int", "default": "5"}}
        theirs = dict(empty); theirs["variables"] = {"X": {"category": "int", "default": "0"}, "Y": {"category": "bool", "default": "False"}}
        _write_json(os.path.join(self.tmp, "ir_base.json"), base)
        _write_json(os.path.join(self.tmp, "ir_ours.json"), ours)
        _write_json(os.path.join(self.tmp, "ir_theirs.json"), theirs)
        _write_json(os.path.join(self.tmp, "merged.json"), [])
        out = render_diff(self.tmp)
        with open(out, encoding="utf-8") as f:
            html = f.read()
        self.assertIn("X", html)
        self.assertIn("Y", html)


if __name__ == "__main__":
    unittest.main()
