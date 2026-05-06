"""
Bootstrap: register a dummy `unreal` module + fix sys.path so `from lib.X import ...`
resolves to the repo's lib/ directory regardless of cwd.

Imported by both conftest.py (pytest) and __init__.py side effects when stdlib
unittest is used (see test modules — they import this first).
"""
import os
import sys
import types


# 1) Add repo root to sys.path so `from lib.X import ...` works.
_HERE = os.path.dirname(os.path.abspath(__file__))         # tests/unit/
_TESTS = os.path.dirname(_HERE)                            # tests/
_ROOT = os.path.dirname(_TESTS)                            # repo root
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# 2) Register a dummy `unreal` module so `import unreal` in lib/* succeeds.
#    None of the symbols accessed by diff_ir / merge3 / html_diff actually call into UE,
#    but apply_patches.py does `S = unreal.BPGraphSurgery` at module level. Provide a
#    permissive stand-in that returns no-op callables for any attribute access.
if "unreal" not in sys.modules:
    class _NoOp:
        """Returns itself for any attribute / call / subscription. Never raises."""
        def __getattr__(self, name):
            return _NoOp()

        def __call__(self, *args, **kwargs):
            return _NoOp()

        def __iter__(self):
            return iter([])

        def __bool__(self):
            return False

    fake = types.ModuleType("unreal")
    # Common top-level names accessed at import time.
    fake.BPGraphSurgery = _NoOp()
    fake.WidgetBlueprint = type("WidgetBlueprint", (), {})
    fake.Name = lambda x: x
    fake.log = lambda *a, **kw: None
    fake.log_warning = lambda *a, **kw: None
    fake.log_error = lambda *a, **kw: None
    # Permissive fallback for anything else.
    fake.__getattr__ = lambda name: _NoOp()
    sys.modules["unreal"] = fake
