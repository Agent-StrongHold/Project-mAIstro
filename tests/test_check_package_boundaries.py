"""Tests for the package-boundary gate (#2832 criterion 2).

The gate's whole job is to fail when one of the four Factory surfaces
(install, lanes, evolve, RSI) reaches into another's internals, so these
tests prove exactly that, in both directions:

- ``test_deliberate_violation_is_flagged`` — a synthetic tree in which
  evolve imports a dotted rsi submodule is flagged; this is the named test
  the acceptance criterion maps to ("Boundary lint ... fails on a deliberate
  violation").
- ``test_current_tree_matches_the_bank_exactly`` — the real tree has no edge
  outside the bank and no banked edge that stopped scanning, so the gate is
  green today and its bank cannot silently rot.
- ``test_public_package_face_is_allowed`` and
  ``test_from_import_of_a_real_submodule_is_internal`` — pin the
  internal/public line the criterion turns on: the bare package import is
  composition, a submodule reach (directly or through ``from``) is an
  internal import.
- ``test_lanes_module_is_sealed_on_both_sides`` — the lanes surface is a
  core module with no public face: satellites importing it and it importing
  satellites are both violations.
- ``test_stale_bank_rows_fail`` and ``test_bank_is_a_multiset`` — the bank
  may only shrink: a row the scan no longer finds fails until pruned, and
  duplicate rows are consumed per-copy, never collapsed.

Fails on regression: a scan that misses dotted submodule imports, misresolves
``from`` imports, treats the public face as internal (or vice versa), or a
bank that grew or drifted away from the scanned reality.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-package-boundaries.py"


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("check_package_boundaries_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return path


def test_current_tree_matches_the_bank_exactly(gate) -> None:
    scanned = gate.scan(ROOT / "packages")
    new, stale = gate.compare(gate.BANKED, scanned)
    assert new == []
    assert stale == []


def test_deliberate_violation_is_flagged(gate, tmp_path: Path) -> None:
    _write(tmp_path / "maistro_rsi" / "promotion_gate.py", "GATE = 'rsi'\n")
    _write(
        tmp_path / "maistro_evolve" / "cycle.py",
        "import maistro_rsi.promotion_gate  # deliberate internal reach\n",
    )
    scanned = gate.scan(tmp_path)
    assert "evolve|rsi|cycle.py|maistro_rsi.promotion_gate" in scanned
    # The repo bank does not apply to a synthetic tree (the bank is bound to
    # the real packages/ tree); judge the deliberate violation edge-by-edge.
    new, stale = gate.compare([], scanned)
    assert new and not stale


def test_deliberate_violation_fails_the_gate_exit_code(gate, tmp_path: Path) -> None:
    _write(tmp_path / "maistro_rsi" / "promotion_gate.py", "GATE = 'rsi'\n")
    _write(tmp_path / "maistro_evolve" / "cycle.py", "import maistro_rsi.promotion_gate\n")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--scan-root", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "is not banked" in proc.stderr


def test_clean_synthetic_tree_passes(gate, tmp_path: Path) -> None:
    _write(tmp_path / "maistro_rsi" / "promotion_gate.py", "GATE = 'rsi'\n")
    _write(tmp_path / "maistro_evolve" / "cycle.py", "X = 1\n")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--scan-root", str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "package boundaries hold" in proc.stdout


def test_public_package_face_is_allowed(gate, tmp_path: Path) -> None:
    _write(
        tmp_path / "maistro_rsi" / "__init__.py", "from maistro_rsi.promotion_gate import GATE\n"
    )
    _write(tmp_path / "maistro_rsi" / "promotion_gate.py", "GATE = 'rsi'\n")
    _write(
        tmp_path / "maistro_evolve" / "cycle.py",
        "import maistro_rsi\nfrom maistro_rsi import GATE\n",
    )
    assert gate.scan(tmp_path) == []


def test_from_import_of_a_real_submodule_is_internal(gate, tmp_path: Path) -> None:
    _write(tmp_path / "maistro_rsi" / "promotion_gate.py", "GATE = 'rsi'\n")
    _write(tmp_path / "maistro_evolve" / "__init__.py", "")
    _write(
        tmp_path / "maistro_evolve" / "cycle.py",
        "from maistro_rsi import promotion_gate\n",
    )
    scanned = gate.scan(tmp_path)
    assert "evolve|rsi|cycle.py|maistro_rsi.promotion_gate" in scanned


def test_from_import_of_a_public_name_is_not_internal(gate, tmp_path: Path) -> None:
    # `reexported` exists only as a name in the package face (no module file),
    # so `from maistro_rsi import reexported` is public composition, not an
    # internal reach.
    _write(tmp_path / "maistro_rsi" / "__init__.py", "reexported = 1\n")
    _write(tmp_path / "maistro_evolve" / "__init__.py", "")
    _write(tmp_path / "maistro_evolve" / "cycle.py", "from maistro_rsi import reexported\n")
    assert gate.scan(tmp_path) == []


def test_lanes_module_is_sealed_on_both_sides(gate, tmp_path: Path) -> None:
    _write(tmp_path / "maistro" / "tasks" / "lanes.py", "import maistro_evolve  # sealed\n")
    _write(tmp_path / "maistro_bootstrap" / "cli.py", "import maistro.tasks.lanes\n")
    scanned = gate.scan(tmp_path)
    assert "lanes|satellite|maistro/tasks/lanes.py|maistro_evolve" in scanned
    assert "install|lanes|cli.py|maistro.tasks.lanes" in scanned


def test_stale_bank_rows_fail(gate) -> None:
    new, stale = gate.compare(["rsi|evolve|gone.py|maistro_evolve.cycle"], [])
    assert new == []
    assert stale == ["rsi|evolve|gone.py|maistro_evolve.cycle"]


def test_bank_is_a_multiset(gate) -> None:
    # Two banked copies, one scanned edge: exactly one copy stays stale.
    bank = ["rsi|evolve|local_loop.py|maistro_evolve.cycle"] * 2
    new, stale = gate.compare(bank, ["rsi|evolve|local_loop.py|maistro_evolve.cycle"])
    assert new == []
    assert stale == ["rsi|evolve|local_loop.py|maistro_evolve.cycle"]


def test_banked_rows_silence_matching_edges(gate, tmp_path: Path) -> None:
    # A pre-banked edge passes: the gate ratchets from reality, it does not
    # forbid what already existed at landing time.
    row = "rsi|evolve|local_loop.py|maistro_evolve.cycle"
    _write(tmp_path / "maistro_evolve" / "cycle.py", "CYCLE = 1\n")
    _write(
        tmp_path / "maistro_rsi" / "local_loop.py",
        "import maistro_evolve.cycle  # banked\n",
    )
    scanned = gate.scan(tmp_path)
    assert scanned == [row]
    new, stale = gate.compare([row], scanned)
    assert new == [] and stale == []


def test_install_self_imports_are_not_sibling_edges(gate, tmp_path: Path) -> None:
    # rsi reaching into its own package is not a boundary crossing.
    _write(tmp_path / "maistro_rsi" / "__init__.py", "from maistro_rsi import runner\n")
    _write(tmp_path / "maistro_rsi" / "runner.py", "R = 1\n")
    assert gate.scan(tmp_path) == []


@pytest.mark.parametrize("surface", ["install", "evolve", "rsi"])
def test_every_satellite_package_is_a_scanned_surface(gate, surface: str) -> None:
    assert surface in gate.PACKAGES
    assert "lanes" in gate.PACKAGES.values() or gate.LANES_MODULE
