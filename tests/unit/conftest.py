"""
Shared setup for unit tests.

The lib modules under test (diff_ir, merge3, html_diff) are pure-Python and have no
runtime dependency on the `unreal` Python module. However, sibling modules in lib/
(extract_ir, apply_patches, verify, auto_arrange) do `import unreal` at module level,
so importing anything via `lib.*` triggers a chain that eventually fails outside UE.

This file registers a dummy `unreal` module in `sys.modules` BEFORE any test module
is collected, so the imports succeed and we can exercise pure-Python code paths
without booting Unreal Editor.

Putting this logic in conftest.py (a pytest-recognized name) means it runs at
collection time. For the stdlib `unittest` runner we additionally apply the same
shim from `tests/unit/__init__.py` (see _bootstrap.py).
"""
from . import _bootstrap  # noqa: F401  — side-effect: registers dummy unreal
