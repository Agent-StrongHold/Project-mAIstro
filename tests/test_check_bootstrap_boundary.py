"""Tests for the #2824 bootstrap install/loop package-boundary gate.

The script is a CI gate (`scripts/check-bootstrap-boundary.py`), so it must
fail on every standard Python import form — absolute, parent-package alias,
and relative (both inside regular modules and inside ``__init__.py``) — when
install-wizard code imports the builders loop or vice versa, while allowing
intra-surface imports and external dependencies.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-bootstrap-boundary.py"


@pytest.fixture(scope="module")
def boundary():
    spec = importlib.util.spec_from_file_location("check_bootstrap_boundary", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_tree(
    tmp_path: Path,
    install_files: dict[str, str],
    builder_files: dict[str, str],
) -> tuple[Path, Path]:
    pkg = tmp_path / "packages" / "maistro-bootstrap" / "src" / "maistro_bootstrap"
    builders = pkg / "builders"
    pkg.mkdir(parents=True, exist_ok=True)
    builders.mkdir(parents=True, exist_ok=True)
    for rel, content in install_files.items():
        target = pkg / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for rel, content in builder_files.items():
        target = builders / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return tmp_path, pkg


def test_real_repository_passes_boundary_check(boundary, capsys) -> None:
    assert boundary.main() == 0
    out = capsys.readouterr().out
    assert "bootstrap boundary OK:" in out
    assert "no cross-imports" in out


def test_clean_tree_allows_intra_surface_and_external_imports(
    boundary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    root, pkg = _make_tree(
        tmp_path,
        install_files={
            "__init__.py": "from . import cli\n",
            "cli.py": "import os\nfrom maistro_bootstrap.schema import InstallAnswersV1\n",
            "schema.py": "from . import cli\n",
        },
        builder_files={
            "__init__.py": "from . import agent_loop\n",
            "agent_loop.py": (
                "import pathlib\n"
                "from maistro.types import RunId\n"
                "from maistro_bootstrap.builders import session\n"
                "from .errors import *\n"
            ),
            "errors.py": "class BuilderError(Exception):\n    pass\n",
            "session.py": "from .errors import BuilderError\n",
        },
    )
    monkeypatch.setattr(boundary, "ROOT", root)
    monkeypatch.setattr(boundary, "PKG", pkg)

    assert boundary.main() == 0
    out = capsys.readouterr().out
    assert "3 install modules, 4 builders modules, no cross-imports" in out


@pytest.mark.parametrize(
    ("install_rel", "stmt"),
    [
        ("cli.py", "import maistro_bootstrap.builders.session\n"),
        ("cli.py", "from maistro_bootstrap.builders import session\n"),
        ("cli.py", "from maistro_bootstrap import builders\n"),
        ("cli.py", "from . import builders\n"),
        ("cli.py", "from .builders import session\n"),
        ("__init__.py", "from . import builders\n"),
        ("__init__.py", "from .builders import session\n"),
    ],
)
def test_install_importing_builders_fails(
    boundary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    install_rel: str,
    stmt: str,
) -> None:
    root, pkg = _make_tree(
        tmp_path,
        install_files={install_rel: stmt},
        builder_files={"__init__.py": ""},
    )
    monkeypatch.setattr(boundary, "ROOT", root)
    monkeypatch.setattr(boundary, "PKG", pkg)

    assert boundary.main() == 1
    out = capsys.readouterr().out
    assert "bootstrap boundary check FAILED (#2824):" in out
    assert "INSTALL->LOOP:" in out


@pytest.mark.parametrize(
    ("builder_rel", "stmt"),
    [
        ("agent_loop.py", "import maistro_bootstrap.repo_root\n"),
        ("agent_loop.py", "from maistro_bootstrap.repo_root import find_maistro_engine_root\n"),
        ("agent_loop.py", "from maistro_bootstrap import repo_root\n"),
        ("agent_loop.py", "from ..repo_root import find_maistro_engine_root\n"),
        ("agent_loop.py", "from .. import repo_root\n"),
        ("__init__.py", "from ..repo_root import find_maistro_engine_root\n"),
        ("__init__.py", "from .. import repo_root\n"),
    ],
)
def test_builders_importing_install_fails(
    boundary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    builder_rel: str,
    stmt: str,
) -> None:
    root, pkg = _make_tree(
        tmp_path,
        install_files={"repo_root.py": ""},
        builder_files={builder_rel: stmt},
    )
    monkeypatch.setattr(boundary, "ROOT", root)
    monkeypatch.setattr(boundary, "PKG", pkg)

    assert boundary.main() == 1
    out = capsys.readouterr().out
    assert "bootstrap boundary check FAILED (#2824):" in out
    assert "LOOP->INSTALL:" in out


def test_over_level_relative_import_does_not_crash_or_wrap(
    boundary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pkg = _make_tree(
        tmp_path,
        install_files={"cli.py": "from .... import sibling\n"},
        builder_files={"agent_loop.py": "from .....outside import mod\n"},
    )
    monkeypatch.setattr(boundary, "ROOT", root)
    monkeypatch.setattr(boundary, "PKG", pkg)

    assert boundary.main() == 0


def test_syntax_error_exits_with_message(
    boundary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pkg = _make_tree(
        tmp_path,
        install_files={"broken.py": "def broken(:\n"},
        builder_files={},
    )
    monkeypatch.setattr(boundary, "ROOT", root)
    monkeypatch.setattr(boundary, "PKG", pkg)

    with pytest.raises(SystemExit, match="SYNTAX ERROR:"):
        boundary.main()


def test_missing_package_directory_skips_cleanly(
    boundary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(boundary, "ROOT", tmp_path)
    monkeypatch.setattr(boundary, "PKG", tmp_path / "does-not-exist")

    assert boundary.main() == 0
    assert "SKIP:" in capsys.readouterr().out
