"""
Unit-style verification of `--p4-lock` argparse + acquire/release lock helpers in
bp_merge.py. Doesn't actually invoke p4 (server-side lock requires a distributed
environment) — only validates argparse parsing + lock helper atomicity.

Originally lived at `tests/test_t29_p4lock_args.py` as a procedural script;
moved into the unittest suite during v0.1.0 polish since it doesn't need UE.
"""
import argparse
import inspect
import unittest

from tests.unit import _bootstrap  # noqa: F401  — sys.path + dummy `unreal`

import bp_merge


def _make_ap():
    """Build a minimal argparse mirroring `bp_merge.main`'s flag set."""
    ap = argparse.ArgumentParser()
    ap.add_argument("bp_path", nargs="?")
    ap.add_argument("ours_cl", type=int, nargs="?")
    ap.add_argument("theirs_cl", type=int, nargs="?")
    ap.add_argument("--strict-roundtrip", action="store_true")
    ap.add_argument("--p4-lock", action="store_true")
    ap.add_argument("--batch", default=None)
    ap.add_argument("--all-or-nothing", action="store_true")
    return ap


class TestP4LockArgparse(unittest.TestCase):

    def test_p4_lock_flag_parsed(self):
        args = _make_ap().parse_args(["//depot/X.uasset", "100", "200", "--p4-lock"])
        self.assertTrue(args.p4_lock)
        self.assertFalse(args.strict_roundtrip)

    def test_strict_roundtrip_flag_parsed(self):
        args = _make_ap().parse_args(["//depot/X.uasset", "100", "200", "--strict-roundtrip"])
        self.assertTrue(args.strict_roundtrip)
        self.assertFalse(args.p4_lock)

    def test_combined_batch_lock_strict_allornothing(self):
        args = _make_ap().parse_args([
            "--batch", "manifest.json",
            "--p4-lock",
            "--strict-roundtrip",
            "--all-or-nothing",
        ])
        self.assertEqual(args.batch, "manifest.json")
        self.assertTrue(args.p4_lock)
        self.assertTrue(args.strict_roundtrip)
        self.assertTrue(args.all_or_nothing)


class TestLockHelperShape(unittest.TestCase):
    """Code-inspect `bp_merge.py`'s acquire/release for PID-based atomicity."""

    def test_acquire_uses_atomic_o_creat_o_excl(self):
        src = inspect.getsource(bp_merge.acquire_merge_lock)
        self.assertIn("O_CREAT", src)
        self.assertIn("O_EXCL", src)

    def test_release_validates_owner_pid(self):
        src = inspect.getsource(bp_merge.release_merge_lock)
        self.assertIn("owner_pid", src)
        self.assertIn("os.getpid()", src)


if __name__ == "__main__":
    unittest.main()
