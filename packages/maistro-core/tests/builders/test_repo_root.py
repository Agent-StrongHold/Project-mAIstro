"""Monorepo root discovery for Builders gateway .env loading."""

from __future__ import annotations

from pathlib import Path

from maistro.builders.repo_root import find_maistro_engine_root


def test_find_maistro_engine_root_honors_env(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "engine"
    root.mkdir()
    (root / "docker-compose.yml").write_text("services:\n  maistro-engine:\n    image: x\n")
    (root / "pyproject.toml").write_text('name = "maistro-workspace"\n')
    monkeypatch.setenv("MAISTRO_REPO_ROOT", str(root))
    assert find_maistro_engine_root() == root.resolve()
