"""Mutation-grade unit tests for maistro_bootstrap.repo_root."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro_bootstrap.repo_root import _is_engine_root, find_maistro_engine_root


def _make_engine_root(
    root: Path,
    *,
    compose_text: str = "services:\n  maistro-engine:\n    image: x\n",
    pyproject_text: str | None = '[project]\nname = "maistro-workspace"\n',
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "docker-compose.yml").write_text(compose_text, encoding="utf-8")
    if pyproject_text is not None:
        (root / "pyproject.toml").write_text(pyproject_text, encoding="utf-8")
    return root


def test_is_engine_root_all_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Missing docker-compose.yml -> False
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _is_engine_root(empty) is False

    # compose unreadable (OSError) -> False
    unreadable_compose = _make_engine_root(tmp_path / "bad_compose")
    orig_read_text = Path.read_text

    def _fail_compose(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "docker-compose.yml" and self.parent == unreadable_compose:
            raise OSError("cannot read compose")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _fail_compose)
    assert _is_engine_root(unreadable_compose) is False
    monkeypatch.undo()

    # compose missing 'maistro-engine:' -> False
    no_service = _make_engine_root(tmp_path / "no_service", compose_text="services:\n  other: {}\n")
    assert _is_engine_root(no_service) is False

    # compose valid, no pyproject.toml -> True
    no_pp = _make_engine_root(tmp_path / "no_pp", pyproject_text=None)
    assert _is_engine_root(no_pp) is True

    # compose valid, pyproject.toml unreadable (OSError) -> True
    unreadable_pp = _make_engine_root(tmp_path / "bad_pp")

    def _fail_pp(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "pyproject.toml" and self.parent == unreadable_pp:
            raise OSError("cannot read pyproject")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _fail_pp)
    assert _is_engine_root(unreadable_pp) is True
    monkeypatch.undo()

    # compose valid, pyproject.toml has wrong name -> False
    wrong_pp = _make_engine_root(tmp_path / "wrong_pp", pyproject_text='name = "other"\n')
    assert _is_engine_root(wrong_pp) is False

    # compose valid, pyproject.toml has maistro-workspace -> True
    valid = _make_engine_root(tmp_path / "valid")
    assert _is_engine_root(valid) is True


def test_find_maistro_engine_root_env_and_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_root = _make_engine_root(tmp_path / "env_root")
    walk_root = _make_engine_root(tmp_path / "walk_root")
    nested = walk_root / "a" / "b"
    nested.mkdir(parents=True)
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()

    # Env var set to valid engine root takes priority
    monkeypatch.setenv("MAISTRO_REPO_ROOT", str(env_root))
    assert find_maistro_engine_root(start=nested) == env_root.resolve()

    # Env var set to non-engine root falls back to start walk
    monkeypatch.setenv("MAISTRO_REPO_ROOT", str(unrelated))
    assert find_maistro_engine_root(start=nested) == walk_root.resolve()

    # Env var unset + start=None uses Path.cwd()
    monkeypatch.delenv("MAISTRO_REPO_ROOT", raising=False)
    monkeypatch.chdir(nested)
    assert find_maistro_engine_root() == walk_root.resolve()

    # Explicit start overrides cwd (kills `start and Path.cwd()`)
    monkeypatch.chdir(unrelated)
    assert find_maistro_engine_root(start=nested) == walk_root.resolve()

    # No engine root anywhere in ancestry -> None
    assert find_maistro_engine_root(start=unrelated) is None
