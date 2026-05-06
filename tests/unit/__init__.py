# Bootstrap runs as a side-effect when this package is imported, so any test in
# tests/unit/ that uses `from tests.unit ...` or runs via `python -m unittest
# discover tests/unit` gets sys.modules['unreal'] mocked + sys.path fixed before
# the lib.* imports happen.
from . import _bootstrap  # noqa: F401
