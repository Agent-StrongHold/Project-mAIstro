"""Epic #20 (M3-B) disposition references (#2936).

`docs/planning/epic-20-m3-b-disposition.md` is the epic's explicit deferral log and
final disposition. A deferral log whose references do not resolve is worse than none: a
reader trusts an owner issue that is closed, or a test path that was deleted, and the
"explicit" deferral becomes an implicit one again. These tests pin the log's internal
consistency against the tree it lives in — every cited path, ADR and SPEC resolves, every
issue number has a verified-reference row with a state, every deferral row carries an owner,
a target and evidence, and the disposition follows from the child states it records.

GitHub itself is not consulted: the document records a dated capture, and this module checks
that the document is coherent with itself and the tree, not that GitHub still agrees.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "planning" / "epic-20-m3-b-disposition.md"
KNOWN_GAPS = ROOT / "KNOWN-GAPS.md"
SECURITY = ROOT / "SECURITY.md"

#: ``PR #N`` is matched before bare ``#N`` so a pull request is never read as an issue.
_PR_REF = re.compile(r"PR #(\d+)")
_ISSUE_REF = re.compile(r"(?<![A-Za-z0-9_])#(\d+)(?!\d)")
_ROW_ID = re.compile(r"^\| (D\d+) \|")
_REF_ROW = re.compile(r"^\| (PR #\d+|#\d+) \| ([A-Za-z]+)[^|]*\| ([^|]+)\|", re.MULTILINE)
_PATH_TOKEN = re.compile(
    r"`([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+\.(?:py|md|json|ts|tsx|yml|yaml|sh|txt))`"
)
_DECISION_ID = re.compile(r"\b((?:ADR|SPEC)-(\d{6}-[0-9a-f]{4}|\d{3}))\b")
_KNOWN_GAPS_SECTION = re.compile(r"(?ms)^### (.+?)\n(.*?)(?=^### |^## |\Z)")


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table_rows(text: str, first_cell: re.Pattern[str]) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for line in text.splitlines():
        match = first_cell.match(line)
        if match:
            rows[match.group(1)] = _cells(line)
    return rows


def _split_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    matches = list(re.finditer(r"(?m)^## (.+?)\n", text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[match.group(1)] = text[match.end() : end]
    return sections


@pytest.fixture(scope="module")
def doc() -> str:
    assert DOC.exists(), f"{DOC.relative_to(ROOT)} is missing"
    return DOC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def sections(doc) -> dict[str, str]:
    return _split_sections(doc)


@pytest.fixture(scope="module")
def references(sections) -> dict[str, str]:
    """Reference key (``#7`` or ``PR #266``) -> state token (OPEN / CLOSED / MERGED)."""
    table = sections["5. Verified references"]
    states = {key: state for key, state, _title in _REF_ROW.findall(table)}
    assert states, "the verified-reference table parsed to nothing"
    return states


def _cited_refs(text: str) -> set[str]:
    refs = {f"PR #{n}" for n in _PR_REF.findall(text)}
    text_without_prs = _PR_REF.sub("", text)
    refs |= {f"#{n}" for n in _ISSUE_REF.findall(text_without_prs)}
    return refs


class TestReferencesResolve:
    def test_every_cited_issue_and_pr_has_a_verified_reference_row(self, doc, references) -> None:
        body = doc.split("## 5. Verified references")[0]
        cited = _cited_refs(body)
        assert cited, "the document cites no issues at all; the parser is broken"
        missing = sorted(cited - references.keys(), key=lambda s: (s.startswith("PR"), s))
        assert not missing, f"cited but not in the verified-reference table: {missing}"

    def test_reference_rows_carry_a_known_state(self, references) -> None:
        for key, state in references.items():
            if key.startswith("PR #"):
                assert state == "MERGED", (
                    f"{key} is a pull request and must read MERGED, not {state}"
                )
            else:
                assert state in {"OPEN", "CLOSED"}, (
                    f"{key} state {state!r} is neither OPEN nor CLOSED"
                )
            assert re.fullmatch(r"(PR )?#\d+", key), f"malformed reference key {key!r}"

    def test_every_cited_path_exists_on_the_tree(self, doc) -> None:
        tokens = set(_PATH_TOKEN.findall(doc))
        assert tokens, "no path tokens found; the document cites no evidence"
        missing = sorted(t for t in tokens if not (ROOT / t.split("::")[0]).exists())
        assert not missing, f"cited paths that do not exist on this tree: {missing}"

    def test_every_cited_adr_and_spec_resolves(self, doc) -> None:
        ids = {m[0] for m in _DECISION_ID.findall(doc)}
        assert ids, "no ADR/SPEC ids cited"
        missing = []
        for decision_id in ids:
            kind, number = decision_id.split("-", 1)
            folder = "adr" if kind == "ADR" else "specs"
            if not list((ROOT / "docs" / folder).glob(f"{kind}-{number}-*.md")):
                missing.append(decision_id)
        assert not missing, f"cited decisions with no document under docs/: {missing}"


class TestDeferralLog:
    def test_every_deferral_row_has_owner_target_and_evidence(self, sections, references) -> None:
        table = sections["2. Explicit deferral log"]
        rows = _table_rows(table, _ROW_ID)
        assert len(rows) >= 20, f"expected the seeded deferral rows, found {len(rows)}"
        for row_id, cells in rows.items():
            assert len(cells) == 5, f"{row_id} has {len(cells)} cells, expected 5"
            _id, gap, owner, target, evidence = cells
            assert gap and evidence, f"{row_id} must name the gap and the evidence"
            owner_refs = _cited_refs(owner)
            assert owner_refs, f"{row_id} owner {owner!r} names no tracking issue"
            assert set(owner_refs) <= references.keys(), f"{row_id} owner cites an unverified ref"
            assert target and target != "n/a", f"{row_id} needs a target"
            assert _PATH_TOKEN.search(evidence) or _cited_refs(evidence), (
                f"{row_id} evidence cites neither a path nor an issue"
            )

    def test_rows_owned_by_an_open_issue_target_that_issues_milestone(
        self, sections, references
    ) -> None:
        """A residual owned by an open issue is tracked work, not a post-release deferral."""
        table = sections["2. Explicit deferral log"]
        for row_id, cells in _table_rows(table, _ROW_ID).items():
            _id, _gap, owner, target, _evidence = cells
            if owner.startswith("Unassigned"):
                continue
            open_owners = [r for r in _cited_refs(owner) if references.get(r) == "OPEN"]
            if open_owners:
                assert not target.startswith("post-v1.1"), (
                    f"{row_id} is owned by open {open_owners} but targets {target!r}"
                )

    def test_the_log_is_append_only_in_numbering(self, sections) -> None:
        ids = [int(k[1:]) for k in _table_rows(sections["2. Explicit deferral log"], _ROW_ID)]
        assert ids == list(range(1, len(ids) + 1)), f"deferral rows are not D1..D{len(ids)}: {ids}"


class TestDisposition:
    def test_disposition_follows_the_child_states_it_records(self, sections, references) -> None:
        section = sections["1. Final disposition of #20: stays open"]
        child_rows = _table_rows(section, re.compile(r"^\| (#\d+) \| (OPEN|CLOSED)[^|]*\|"))
        assert len(child_rows) == 20, f"expected the 20 direct children, found {len(child_rows)}"
        open_children = [key for key, cells in child_rows.items() if cells[1] == "OPEN"]
        for key, cells in child_rows.items():
            recorded = references.get(key)
            assert recorded, f"{key} is a child in section 1 but has no reference row"
            assert cells[1].startswith(recorded), (
                f"{key} is {cells[1]} in section 1, {recorded} in section 5"
            )
        if open_children:
            assert "stays open" in section, (
                f"{open_children} are open, so the disposition must say the epic stays open"
            )
        else:
            assert "stays open" not in section, "every child is closed; the disposition is stale"
        assert references["#20"] == "OPEN"

    def test_open_children_are_work_not_deferrals(self, sections) -> None:
        """The four reopened children are recorded OPEN with the slice that re-proves them."""
        section = sections["1. Final disposition of #20: stays open"]
        for child in ("#93", "#94", "#95", "#773"):
            row = _table_rows(section, re.compile(rf"^\| ({child}) \| (OPEN|CLOSED)[^|]*\|"))
            assert row and row[child][1] == "OPEN", f"{child} should be recorded OPEN"
            assert row[child][-1] == "#2933", f"{child} must name slice #2933, got {row[child][-1]}"


_STALE_TO_FRESH: dict[str, tuple[str, str]] = {
    # section heading -> (wording that was false on the tree, wording that replaced it)
    "Security controls specified but not reachable": (
        "operate (#346)",
        "epic #17",
    ),
    "Recurring schedules created through the API survive a restart (was: did not)": (
        "has no timezone column",
        "PR #266",
    ),
    "Reliability signals declared without a producer": (
        "three primitives have no production call path",
        "graph/node.py",
    ),
    "Conductor degraded modes": ("under F3 (#302)", "unrelated RSI issue"),
    "Design Studio production availability and Canvas boundary": (
        "does not inject the required Canvas store",
        "PgCanvasStore",
    ),
    "Generic Workspace backlog control plane (#82)": ("finish under #82/#103", "row D14"),
}


def _squash(text: str) -> str:
    """Prose re-wraps between edits; compare wording, not line breaks."""
    return " ".join(text.split())


def known_gaps_defects(text: str) -> list[str]:
    """Stale-wording defects in ``KNOWN-GAPS.md``: a false claim that came back, or its
    replacement gone. Returns one message per defect so a failure names the row."""
    sections = {m[0]: _squash(m[1]) for m in _KNOWN_GAPS_SECTION.findall(text)}
    defects: list[str] = []
    for heading, (stale, fresh) in _STALE_TO_FRESH.items():
        body = sections.get(heading)
        if body is None:
            defects.append(f"section {heading!r} is missing")
            continue
        if stale in body:
            defects.append(f"{heading!r}: stale wording {stale!r} is back")
        if fresh not in body:
            defects.append(f"{heading!r}: replacement evidence {fresh!r} is gone")
    release_notes = _squash(text.split("## Release-Notes Text", 1)[-1])
    if "unconfigured in the default shipped service" in release_notes:
        defects.append("release notes still claim the Canvas data routes are unconfigured")
    if "return `503` truthfully without one" not in release_notes:
        defects.append("release notes lost the truthful no-database 503 sentence")
    return defects


def readme_scan_row_defects(text: str) -> list[str]:
    """The ``Scan (agents, skills)`` capability row in ``README.md``: the skill-scan claim
    itself is true (``packages/hive-conductor/backend/routes/skills.py``), but its owner
    cite was #346 — the shipped-Docker-image closeout issue — so the row must carry the
    D21 residual pointer instead of a false issue token."""
    row = next(
        (line for line in text.splitlines() if line.startswith("| **Scan (agents, skills)**")),
        "",
    )
    defects: list[str] = []
    if not row:
        defects.append("the 'Scan (agents, skills)' capability row is missing from README.md")
        return defects
    if "#346" in row:
        defects.append(
            "README.md Scan row cites #346, which owns shipped Docker images, not skill scanning"
        )
    if "epic-20-m3-b-disposition.md" not in row:
        defects.append("README.md Scan row lost the D21 residual link")
    return defects


class TestKnownGapsAgreesWithTheDisposition:
    def test_every_entry_this_slice_repaired_still_reads_true(self) -> None:
        assert not known_gaps_defects(KNOWN_GAPS.read_text(encoding="utf-8"))

    def test_the_checker_flags_the_pre_repair_wording(self) -> None:
        """Show the check fails on the regression it names, not only on a missing file.

        The sentences are the pre-repair wording, re-wrapped across lines exactly as the
        retired release-notes source carried it, so a line break cannot hide a stale claim.
        """
        current = KNOWN_GAPS.read_text(encoding="utf-8")
        reverted = current.replace("epic #17", "operate (#346)").replace(
            "return `503` truthfully without one", "are unconfigured in the default shipped service"
        )
        reverted = reverted.replace(
            "One follow-up from the same ADR remains",
            "the Hive schedule row has no\ntimezone column, so recurrence there is evaluated in UTC. "
            "One follow-up from the same ADR remains",
        )
        defects = known_gaps_defects(reverted)
        assert any("operate (#346)" in d for d in defects), defects
        assert any("has no timezone column" in d for d in defects), defects
        assert any("unconfigured" in d for d in defects), defects
        assert not known_gaps_defects(current)

    def test_stale_owner_cites_are_gone_from_security_md(self) -> None:
        text = SECURITY.read_text(encoding="utf-8")
        for stale, ref in (
            ("today (#346)", "#346"),
            ("at load (#346)", "#346"),
            ("the registry (#346)", "#346"),
            ("skills/scan` (#347)", "#347"),
        ):
            assert stale not in text, f"SECURITY.md still cites {ref} as an owner: {stale!r}"

    def test_readme_scan_row_carries_the_d21_residual_not_the_docker_image_issue(self) -> None:
        """README's skill-scan capability row: verified true, but its owner cite was #346 —
        "[M1 closeout] Build and scan every shipped Docker image", which owns nothing about
        skill scanning. The row must keep the residual pointer instead (D21)."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        assert not readme_scan_row_defects(readme)
        stale = readme.replace(
            "content-only (residual tracked as [epic-20 deferral D21]"
            "(docs/planning/epic-20-m3-b-disposition.md))",
            "skills run the parser's `security_scan` (#346).",
        )
        defects = readme_scan_row_defects(stale)
        assert any("#346" in d for d in defects), defects
        assert any("residual link" in d for d in defects), defects
