"""Locate maistro-engine monorepo root for operator-local .env discovery."""

from __future__ import annotations

import os
from pathlib import Path


def find_maistro_engine_root(start: Path | None = None) -> Path | None:
    """Walk parents for root ``docker-compose.yml`` defining ``maistro-engine``."""
    env = os.environ.get("MAISTRO_REPO_ROOT", "").strip()
    if env:
        candidate = Path(env).expanduser().resolve()
        if _is_engine_root(candidate):
            return candidate
    cur = (start or Path.cwd()).resolve()
    for directory in [cur, *cur.parents]:
        if _is_engine_root(directory):
            return directory
    return None


def _is_engine_root(directory: Path) -> bool:
    compose = directory / "docker-compose.yml"
    if not compose.is_file():
        return False
    try:
        text = compose.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if "maistro-engine:" not in text:
        return False
    pyproject = directory / "pyproject.toml"
    if not pyproject.is_file():
        return True
    try:
        project_text = pyproject.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return 'name = "maistro-workspace"' in project_text
