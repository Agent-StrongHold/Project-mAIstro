"""Tests for maistro.cli._install — `maistro install` subcommand."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from maistro.cli._install import install_main

REPO_ROOT = Path(__file__).resolve().parents[4]
MINIMAL_ANSWERS = REPO_ROOT / "docs" / "install" / "examples" / "answers-v1-minimal.yaml"


class TestInstallMain:
    def test_delegates_to_bootstrap_when_installed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        run_mock = MagicMock()
        cli_module = ModuleType("maistro_bootstrap.cli")
        cli_module.run = run_mock  # type: ignore[attr-defined]
        bootstrap_module = ModuleType("maistro_bootstrap")
        monkeypatch.setitem(sys.modules, "maistro_bootstrap", bootstrap_module)
        monkeypatch.setitem(sys.modules, "maistro_bootstrap.cli", cli_module)

        install_main(MagicMock(args=[]))

        run_mock.assert_called_once_with()

    def test_exits_with_error_when_not_installed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "maistro_bootstrap", None)
        monkeypatch.setitem(sys.modules, "maistro_bootstrap.cli", None)

        with pytest.raises(SystemExit) as exc_info:
            install_main(MagicMock(args=[]))

        assert exc_info.value.code == 1

    def test_install_forwards_answers_file_to_bootstrap(self) -> None:
        pytest.importorskip("maistro_bootstrap")
        maistro = Path(sys.executable).with_name("maistro")
        result = subprocess.run(
            [
                str(maistro),
                "install",
                "--answers-file",
                str(MINIMAL_ANSWERS),
                "--json",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        combined = result.stdout + result.stderr
        assert "unexpected extra argument" not in combined
        assert "No such option: --answers-file" not in combined
        assert result.returncode == 0, combined
        assert "maistro_install_plan" in combined
