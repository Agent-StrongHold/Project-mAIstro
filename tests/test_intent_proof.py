"""Intent proof: Accepted ADRs must name tests, and those tests must hold."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-intent-proof.py"


@pytest.fixture(scope="module")
def intent():
    spec = importlib.util.spec_from_file_location("check_intent_proof", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_adr(directory: Path, name: str, *, created: str, status: str, tests: list[str]) -> Path:
    tests_block = (
        "tests: []" if not tests else "tests:\n" + "\n".join(f"  - {item}" for item in tests)
    )
    adr_id = "-".join(name.removesuffix(".md").split("-")[:3])
    path = directory / name
    path.write_text(
        "\n".join(
            [
                "---",
                f"id: {adr_id}",
                'title: "fixture"',
                "repo: maistro-engine",
                "kind: adr",
                f"status: {status}",
                f"created: {created}",
                "substrate: []",
                "implements: []",
                "related: []",
                "supersedes: []",
                "blocks: []",
                "blocked-by: []",
                "contracts: []",
                tests_block,
                "layer: Governance",
                "owners:",
                "  - '@owner'",
                "---",
                "",
                "# fixture",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.ac("SPEC-123026-2ed6/AC-10")
def test_factory_era_accepted_adr_without_tests_fails(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    _write_adr(
        adr_dir,
        "ADR-123026-aaaa-missing-tests.md",
        created="2026-12-30",
        status="Accepted",
        tests=[],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=False)
    assert report["failures"]
    assert any("ADR-123026-aaaa" in item for item in report["failures"])


def test_pre_factory_accepted_adr_without_tests_is_recorded(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    _write_adr(
        adr_dir,
        "ADR-010126-bbbb-legacy-gap.md",
        created="2026-01-01",
        status="Accepted",
        tests=[],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=False)
    assert report["failures"] == []
    assert report["recorded_gaps"] == ["ADR-010126-bbbb"]


@pytest.mark.ac("SPEC-123026-2ed6/AC-11")
def test_missing_cited_test_fails(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    _write_adr(
        adr_dir,
        "ADR-123026-cccc-missing-file.md",
        created="2026-12-30",
        status="Accepted",
        tests=["tests/test_does_not_exist.py"],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=False)
    assert any("tests/test_does_not_exist.py" in item for item in report["failures"])


@pytest.mark.ac("SPEC-123026-2ed6/AC-11")
def test_cited_failing_test_fails_when_run(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    tests_dir = tmp_path / "tests"
    adr_dir.mkdir()
    tests_dir.mkdir()
    failing = tests_dir / "test_intent_fixture.py"
    failing.write_text("def test_intent_fixture() -> None:\n    assert False\n", encoding="utf-8")
    _write_adr(
        adr_dir,
        "ADR-123026-dddd-failing-test.md",
        created="2026-12-30",
        status="Accepted",
        tests=["tests/test_intent_fixture.py"],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=True)
    assert any("tests/test_intent_fixture.py" in item for item in report["failures"])


def test_cited_passing_test_holds_when_run(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    tests_dir = tmp_path / "tests"
    adr_dir.mkdir()
    tests_dir.mkdir()
    passing = tests_dir / "test_intent_fixture.py"
    passing.write_text("def test_intent_fixture() -> None:\n    assert True\n", encoding="utf-8")
    _write_adr(
        adr_dir,
        "ADR-123026-eeee-passing-test.md",
        created="2026-12-30",
        status="Accepted",
        tests=["tests/test_intent_fixture.py"],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=True)
    assert report["failures"] == []


@pytest.mark.ac("SPEC-123026-2ed6/AC-11")
def test_pre_factory_cited_tests_must_collect(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    tests_dir = tmp_path / "tests"
    adr_dir.mkdir()
    tests_dir.mkdir()
    broken = tests_dir / "test_intent_collect.py"
    broken.write_text("def test_intent_collect(:\n    assert True\n", encoding="utf-8")
    _write_adr(
        adr_dir,
        "ADR-010126-gggg-uncollectable.md",
        created="2026-01-01",
        status="Accepted",
        tests=["tests/test_intent_collect.py"],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=True)
    assert any("failed collection" in item for item in report["failures"])


def test_proposed_adr_without_tests_does_not_fail(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    _write_adr(
        adr_dir,
        "ADR-123026-ffff-proposed.md",
        created="2026-12-30",
        status="Proposed",
        tests=[],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=False)
    assert report["failures"] == []
    assert report["recorded_gaps"] == []
