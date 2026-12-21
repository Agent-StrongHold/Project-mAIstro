"""Shared filesystem defaults for the fusion nodes (#2827).

The worktree root resolves the platform temp root at import instead of
hardcoding ``/tmp`` — the same platform-root rule the sandbox paths follow —
so a deployment on a non-``/tmp`` OS still gets a sane default and bandit's
B108 never fires on a literal.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

FUSION_WORKTREE_ROOT = Path(tempfile.gettempdir()) / "maistro-fusion"
