"""The Workshop Python package is workspace membership for the Vite UI."""

from __future__ import annotations

import tomllib
from pathlib import Path

import maistro_workshop

PACKAGE = Path(__file__).resolve().parents[1]


def test_version_matches_the_package_manifest() -> None:
    manifest = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))
    assert maistro_workshop.__version__ == manifest["project"]["version"]


def test_the_product_ui_is_the_frontend_app() -> None:
    frontend = PACKAGE / "frontend" / "package.json"
    assert frontend.is_file()
    assert (PACKAGE / "frontend" / "src" / "App.tsx").is_file()
