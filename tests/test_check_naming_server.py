"""The old engine name cannot return unmarked (#2672).

`scripts/check-naming-server.py` holds the tree to the maistro-engine ->  # legacy-name: maistro-engine
maistro-server rename. Before #2672 the old token appeared 3,321 times
across docs, packages, tests, CI, and deploy templates — and nothing
blocked it from coming back with the next copy-pasted snippet. These tests
pin the three behaviors that make the gate real:

1. an occurrence without a marker is a failure, in every written form;
2. a `legacy-name:` marker admits exactly the line it is on (migration
   notes, compat paths) — and nothing else;
3. the read-only historical records (repair notes, the provenance-pinned
   benchmark corpus, the vendored IFEval tooling) are excluded by a stated
   reason, not silently.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-naming-server.py"


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("_check_naming_server", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 1. What counts as an occurrence
# ---------------------------------------------------------------------------


class TestScanText:
    @pytest.mark.parametrize(
        "line",
        [
            "image: maistro-engine:local",  # legacy-name: maistro-engine
            "image: ${MAISTRO_ENGINE_IMAGE:-maistro-engine:local}",  # legacy-name: maistro-engine
            "def find_maistro_engine_root() -> Path | None:",  # legacy-name: maistro-engine
            'title="Maistro Engine"',  # legacy-name: maistro-engine
            "the Maistro engine serves /v2/chat",  # legacy-name: maistro-engine
            "maistro.engine was here",  # legacy-name: maistro-engine
            "MAISTROENGINE glued",  # legacy-name: maistro-engine
        ],
    )
    def test_every_written_form_is_a_hit(self, check, line: str) -> None:
        """Hyphen, underscore, dot, space, glued, any case — all one name."""
        assert check.scan_text(line) == [1]

    def test_the_marker_admits_its_own_line(self, check) -> None:
        hits = check.scan_text(
            'PREVIOUS_NAME_DIR="$HOME/.maistro/maistro-engine"  # legacy-name: maistro-engine'
        )
        assert hits == []

    def test_a_marker_on_another_line_does_not_admit(self, check) -> None:
        """The marker is per-line: a comment above must not launder the hit
        below it."""
        text = "# legacy-name: see below\nimage: maistro-engine:local\n"
        assert check.scan_text(text) == [2]

    def test_the_word_engine_alone_is_not_a_hit(self, check) -> None:
        """`engine` is an ordinary word (design engine, search engine); only
        the old product token is governed."""
        assert check.scan_text("get_design_engine() resolves the design engine") == []

    def test_the_new_name_is_not_a_hit(self, check) -> None:
        assert check.scan_text("container_name: maistro-server") == []


# ---------------------------------------------------------------------------
# 2. Exclusions are reasoned, not silent
# ---------------------------------------------------------------------------


class TestExclusions:
    def test_every_exclusion_states_a_reason(self, check) -> None:
        assert check.EXCLUDED_PREFIXES
        for _prefix, reason in check.EXCLUDED_PREFIXES:
            assert isinstance(reason, str) and reason.strip()

    def test_exact_and_prefix_forms_are_excluded(self, check) -> None:
        assert check.excluded("75-repair-notes.md") is not None
        assert check.excluded("REPAIR-NOTES-1838-round7.md") is not None
        corpus = (
            "packages/maistro-evolve/src/maistro_evolve/benchmarks/corpora/repo_history_tasks.json"
        )
        assert check.excluded(corpus) is not None

    def test_a_live_file_is_not_excluded(self, check) -> None:
        assert check.excluded("docker-compose.yml") is None
        assert check.excluded("docs/adr/README.md") is None

    def test_a_nested_path_inside_an_excluded_tree_is_excluded(self, check) -> None:
        nested = "packages/maistro-evolve/src/maistro_evolve/benchmarks/third_party/ifeval/NOTICE"
        assert check.excluded(nested) is not None


# ---------------------------------------------------------------------------
# 3. The whole-tree check, against synthetic repositories
# ---------------------------------------------------------------------------


def _git_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    for name, content in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


class TestCheck:
    def test_an_unmarked_occurrence_fails_with_a_located_message(
        self, check, tmp_path, monkeypatch
    ) -> None:
        root = _git_repo(
            tmp_path,
            {"deploy/override.yml": "image: maistro-engine:local\n"},  # legacy-name: maistro-engine
        )
        monkeypatch.setattr(check, "ROOT", root)
        failures = check.check()
        assert failures == [
            "deploy/override.yml:1: old engine name without a `legacy-name:` marker (#2672)"
        ]

    def test_a_marked_occurrence_passes(self, check, tmp_path, monkeypatch) -> None:
        root = _git_repo(
            tmp_path,
            {
                # The marker is part of the tracked content, as in MIGRATION.md.
                "MIGRATION.md": (
                    "renamed maistro-engine to maistro-server  <!-- legacy-name: maistro-engine -->\n"
                )
            },
        )
        monkeypatch.setattr(check, "ROOT", root)
        assert check.check() == []

    def test_a_file_named_after_the_old_name_fails_even_when_empty(
        self, check, tmp_path, monkeypatch
    ) -> None:
        """A rename that hides the token in a path would otherwise ship an
        unusable module name — the file NAME itself is governed."""
        name = "scripts/test_maistro_engine.py"  # legacy-name: maistro-engine
        root = _git_repo(tmp_path, {name: ""})
        monkeypatch.setattr(check, "ROOT", root)
        failures = check.check()
        assert any("file NAME carries the old name" in f for f in failures)

    def test_excluded_records_are_skipped(self, check, tmp_path, monkeypatch) -> None:
        root = _git_repo(
            tmp_path,
            {
                "REPAIR-NOTES-999.md": "shipped maistro-engine with libexpat1\n",  # legacy-name: maistro-engine
                "packages/maistro-evolve/src/maistro_evolve/benchmarks/corpora/x.json": (
                    "repo: maistro-engine\n"  # legacy-name: maistro-engine
                ),
            },
        )
        monkeypatch.setattr(check, "ROOT", root)
        assert check.check() == []


# ---------------------------------------------------------------------------
# 4. This repository is clean — the AC-4 end-to-end proof
# ---------------------------------------------------------------------------


def test_this_tree_has_no_unmarked_old_name() -> None:
    """The gate runs against the real checkout and must pass: the rename is
    complete and every deliberate occurrence carries its marker. A future
    reintroduction fails here before it reaches CI."""
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
