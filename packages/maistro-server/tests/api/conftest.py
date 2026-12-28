"""Path bootstrap for the API test tree.

pytest runs with ``--import-mode=importlib`` (root ``pyproject.toml``), so it
does not put this directory on ``sys.path`` and the shared test double in
``_identity_test_support.py`` would not be importable from the test modules.
Registering the directory here — conftest loads before any test module —
keeps the sibling-module imports working without adding an ``__init__.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
