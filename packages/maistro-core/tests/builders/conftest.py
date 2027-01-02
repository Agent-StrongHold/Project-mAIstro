"""Shared builders test defaults for canonical Run admission."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

TEST_ACTOR_PRINCIPAL_ID = DEFAULT_TEST_ACTOR_PRINCIPAL_ID


@pytest.fixture(autouse=True)
def _default_builders_actor_principal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default missing principals for compatibility canonical entrypoints in builders."""
    import maistro.runs.access as run_access
    import maistro.runs.store_boundary as store_boundary

    original = store_boundary.require_admitted_actor

    def _require(actor_principal_id: str | None) -> str:
        if actor_principal_id is None or not str(actor_principal_id).strip():
            return DEFAULT_TEST_ACTOR_PRINCIPAL_ID
        return original(actor_principal_id)

    # create_run resolves admission identity through the access seam, which
    # reads require_admitted_actor from the store boundary.
    monkeypatch.setattr(store_boundary, "require_admitted_actor", _require)
    monkeypatch.setattr(run_access, "require_admitted_actor", _require)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """Minimal git worktree for hunk-apply tests."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "builders@test.local"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Builders Test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    file_path = tmp_path / "sample.txt"
    file_path.write_text("alpha\nbravo\ncharlie\ndelta\n", encoding="utf-8")
    subprocess.run(["git", "add", "sample.txt"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path
