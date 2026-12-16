"""Monorepo root discovery for Builders gateway .env loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro.builders.repo_root import _is_engine_root, find_maistro_engine_root


def test_find_maistro_engine_root_honors_env(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "engine"
    root.mkdir()
    (root / "docker-compose.yml").write_text("services:\n  maistro-engine:\n    image: x\n")
    (root / "pyproject.toml").write_text('name = "maistro-workspace"\n')
    monkeypatch.setenv("MAISTRO_REPO_ROOT", str(root))
    assert find_maistro_engine_root() == root.resolve()


def test_find_maistro_engine_root_walk_and_validation_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MAISTRO_REPO_ROOT", raising=False)

    # 1) Walk up from nested start directory (with cwd pointed elsewhere to kill `start and Path.cwd()`)
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)

    engine = tmp_path / "repo"
    nested = engine / "a" / "b"
    nested.mkdir(parents=True)
    (engine / "docker-compose.yml").write_text("services:\n  maistro-engine:\n")
    # No pyproject.toml -> still accepted as engine root (kills L34-35)
    assert find_maistro_engine_root(start=nested) == engine.resolve()

    # With start=None, falls back to cwd
    monkeypatch.chdir(nested)
    assert find_maistro_engine_root() == engine.resolve()

    # 2) Non-matching pyproject.toml rejects root
    (engine / "pyproject.toml").write_text('name = "something-else"\n')
    assert _is_engine_root(engine) is False

    # 3) Missing docker-compose.yml or compose without "maistro-engine:" returns False
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert _is_engine_root(empty_dir) is False
    assert find_maistro_engine_root(start=empty_dir) is None

    wrong_compose = tmp_path / "wrong"
    wrong_compose.mkdir()
    (wrong_compose / "docker-compose.yml").write_text("services:\n  other:\n")
    assert _is_engine_root(wrong_compose) is False

    # 4) OSError reading docker-compose.yml -> False (kills L29-30)
    unreadable_compose = tmp_path / "bad_compose"
    unreadable_compose.mkdir()
    c_path = unreadable_compose / "docker-compose.yml"
    c_path.write_text("maistro-engine:\n")
    orig_read_text = Path.read_text

    def _fail_compose(self: Path, *args: object, **kwargs: object) -> str:
        if self == c_path:
            raise OSError("unreadable")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _fail_compose)
    assert _is_engine_root(unreadable_compose) is False

    # 5) OSError reading pyproject.toml -> True (kills L38-39)
    unreadable_pyproj = tmp_path / "bad_pyproj"
    unreadable_pyproj.mkdir()
    (unreadable_pyproj / "docker-compose.yml").write_text("maistro-engine:\n")
    p_path = unreadable_pyproj / "pyproject.toml"
    p_path.write_text('name = "something-else"\n')

    def _fail_pyproj(self: Path, *args: object, **kwargs: object) -> str:
        if self == p_path:
            raise OSError("unreadable")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _fail_pyproj)
    assert _is_engine_root(unreadable_pyproj) is True
