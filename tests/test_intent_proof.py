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


def test_missing_front_matter_fails_the_intent_proof(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    (adr_dir / "ADR-123026-hhhh-no-front-matter.md").write_text(
        "# no front matter\n", encoding="utf-8"
    )
    with pytest.raises(intent.IntentProofError, match="front matter"):
        intent.load_adrs(adr_dir)
    code = intent.main(["--adr-dir", str(adr_dir), "--repo-root", str(tmp_path)])
    assert code == 1


def test_front_matter_ignores_blank_lines_and_non_list_tests(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    (adr_dir / "ADR-123026-iiii-odd-front-matter.md").write_text(
        "\n".join(
            [
                "---",
                "id: ADR-123026-iiii",
                "",
                "status: Accepted",
                "created: 2026-01-01",
                "tests: not-a-list",
                "---",
                "",
            ]
        ),
        encoding="utf-8",
    )
    records = intent.load_adrs(adr_dir)
    assert records[0]["tests"] == []
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=False)
    assert report["recorded_gaps"] == ["ADR-123026-iiii"]


def test_citation_outside_the_repository_fails(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    outside = tmp_path.parent / "outside-intent.py"
    outside.write_text("def test_outside() -> None:\n    assert True\n", encoding="utf-8")
    _write_adr(
        adr_dir,
        "ADR-123026-jjjj-outside.md",
        created="2026-12-30",
        status="Accepted",
        tests=[str(outside)],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=False)
    assert any("outside the repository" in item for item in report["failures"])


def test_duplicate_and_hive_citations_are_queued_once(intent, tmp_path: Path) -> None:
    adr_dir = tmp_path / "adr"
    tests_dir = tmp_path / "tests"
    hive_dir = tmp_path / "packages" / "hive-conductor"
    adr_dir.mkdir()
    tests_dir.mkdir()
    hive_dir.mkdir(parents=True)
    passing = tests_dir / "test_intent_fixture.py"
    passing.write_text("def test_intent_fixture() -> None:\n    assert True\n", encoding="utf-8")
    hive_test = hive_dir / "test_hive_citation.py"
    hive_test.write_text("def test_hive_citation() -> None:\n    assert True\n", encoding="utf-8")
    _write_adr(
        adr_dir,
        "ADR-123026-kkkk-first.md",
        created="2026-12-30",
        status="Accepted",
        tests=["tests/test_intent_fixture.py", "packages/hive-conductor/test_hive_citation.py"],
    )
    _write_adr(
        adr_dir,
        "ADR-123026-llll-second.md",
        created="2026-12-30",
        status="Accepted",
        tests=["tests/test_intent_fixture.py"],
    )
    report = intent.evaluate(adr_dir, repo_root=tmp_path, run_tests=True)
    assert report["failures"] == []
    assert report["ran"] == ["tests/test_intent_fixture.py"]
    assert report["skipped_runs"] == ["packages/hive-conductor/test_hive_citation.py"]


def test_main_reports_gaps_skips_and_failures(
    intent, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adr_dir = tmp_path / "adr"
    hive_dir = tmp_path / "packages" / "hive-conductor"
    adr_dir.mkdir()
    hive_dir.mkdir(parents=True)
    hive_test = hive_dir / "test_hive_citation.py"
    hive_test.write_text("def test_hive_citation() -> None:\n    assert True\n", encoding="utf-8")
    _write_adr(
        adr_dir,
        "ADR-010126-mmmm-legacy.md",
        created="2026-01-01",
        status="Accepted",
        tests=[],
    )
    _write_adr(
        adr_dir,
        "ADR-123026-nnnn-hive.md",
        created="2026-12-30",
        status="Accepted",
        tests=["packages/hive-conductor/test_hive_citation.py"],
    )
    code = intent.main(["--adr-dir", str(adr_dir), "--repo-root", str(tmp_path), "--run-tests"])
    captured = capsys.readouterr()
    assert code == 0
    assert "ADR-010126-mmmm" in captured.out
    assert "packages/hive-conductor/test_hive_citation.py" in captured.out
    assert "intent proof held" in captured.out

    _write_adr(
        adr_dir,
        "ADR-123026-oooo-missing.md",
        created="2026-12-30",
        status="Accepted",
        tests=[],
    )
    code = intent.main(["--adr-dir", str(adr_dir), "--repo-root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "intent proof failed" in captured.err


def test_intent_proof_script_runs_as_main() -> None:
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0
    assert "intent proof held" in proc.stdout
