"""M8-C/M8-D/M8-E closeout contract (issue #2965, epic #878 slice 4).

Slice ``m8-cognition-families-closeout`` drives the M8-C memory/retrieval
family (#901, leaves #920-#924), the M8-D planning/Graph-synthesis family
(#903, leaves #925-#929), and the M8-E uncertainty/calibration family
(#904, leaves #930-#933) to terminal dispositions. This module pins the
slice's acceptance structurally, so the closeout cannot silently regress:

1. every in-scope leaf carries exactly one terminal disposition
   (GRADUATE / INCUBATE / REJECT / WATCH), owned by its research note;
2. WATCH leaves name their reassessment trigger;
3. INCUBATE leaves name the next required evidence;
4. every in-scope note links a reproducible artifact that exists on disk
   (a research harness under ``packages/*/tests`` or a benchmark script
   under ``scripts/``);
5. the research README index lists every in-scope note (no orphans) and
   its disposition cell agrees with the note's own disposition for leaf
   notes;
6. the family epic notes' per-leaf disposition blocks agree with the leaf
   notes -- the README rule is that dispositions are owned by the
   individual notes, so an epic block that contradicts its leaves is a
   stale disposition, not a second owner.

Leaves #932 and #933 deliberately have no note files of their own; the
M8-E epic note (#904) owns their dispositions and its harnesses are their
artifacts. That split is asserted here rather than assumed.

This module imports nothing from ``maistro``: it is a documentation
contract gate, not research machinery, and cannot reach a canonical
authority.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
RESEARCH = REPO_ROOT / "docs" / "research"

EPIC_903 = "903-planning-goal-decomposition-graph-synthesis.md"
EPIC_904 = "904-uncertainty-calibration-abstention.md"

#: Leaf -> note file. #932/#933 are covered by EPIC_904 (see module docstring).
LEAF_NOTES: dict[int, str] = {
    920: "920-hybrid-vector-graph-retrieval.md",
    921: "921-reranking-query-rewriting.md",
    922: "922-adaptive-context-budgeting.md",
    923: "923-episodic-consolidation-temporal-forgetting.md",
    924: "924-provenance-trust-uncertainty-memory-selection.md",
    925: "925-planning-strategy-benchmark.md",
    926: "926-graph-synthesis-from-goals.md",
    927: "927-observation-driven-replanning.md",
    928: "928-bounded-plan-search.md",
    929: "929-graph-pattern-induction-reuse.md",
    930: "930-answer-variation-uncertainty-signals.md",
    931: "931-historical-outcome-calibration.md",
}

#: Every note file the three families contribute to docs/research/.
IN_SCOPE_NOTES: tuple[str, ...] = (EPIC_903, EPIC_904, *LEAF_NOTES.values())

TERMINAL = ("GRADUATE", "INCUBATE", "REJECT", "WATCH")
_TERMINAL_RE = re.compile(r"\b(GRADUATE|INCUBATE|REJECT|WATCH)\b")
#: Escalation/flip contexts name a *target* state, not the leaf's state.
_ESCALATION_RE = re.compile(
    r"(?:Move to|Escalate to|Would flip to|flip to)\s+"
    r"(?:GRADUATE|INCUBATE|REJECT|WATCH)(?:/(?:GRADUATE|INCUBATE|REJECT|WATCH))*",
)
#: Negated tokens are the argument against a state, not the state itself.
_NEGATION_RE = re.compile(r"(?:Why\s+not|not)\s+(?:GRADUATE|INCUBATE|REJECT|WATCH)")
#: What a WATCH disposition must name: the condition that triggers reassessment.
_REASSESSMENT_TRIGGER_RE = re.compile(
    r"(?:move to|escalate to|flip to)\s+\**?incubate\**?|triggers for reassessment|reassess when",
    re.IGNORECASE,
)
#: What an INCUBATE disposition must name: the next required evidence.
_NEXT_EVIDENCE_RE = re.compile(r"next required evidence|graduation would need", re.IGNORECASE)
#: A reproducible artifact: backtick-quoted path under packages/*/tests or scripts/.
_ARTIFACT_RE = re.compile(r"`((?:packages/[^`\n]+|scripts/[^`\n]+))`")


def _read(name: str) -> str:
    return (RESEARCH / name).read_text(encoding="utf-8")


def _disposition_section(text: str) -> str:
    """The ``## Disposition(s)`` section, up to the next ``## `` heading."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(r"^## Disposition", line))
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


def _resolve_terminal(text: str) -> str:
    """Resolve a note's terminal disposition deterministically.

    Order: a token carried by the ``## Disposition:`` heading wins; otherwise
    the first terminal token in the section after escalation/flip and negation
    contexts are stripped (those name what the disposition is *not* and what
    it would take to *change*, not what it is).
    """
    section = _disposition_section(text)
    heading, _, body = section.partition("\n")
    m = _TERMINAL_RE.search(heading)
    if m:
        return m.group(1)
    cleaned = _NEGATION_RE.sub(" ", _ESCALATION_RE.sub(" ", body))
    m = _TERMINAL_RE.search(cleaned)
    assert m, f"no terminal disposition token found in section:\n{section[:400]}"
    return m.group(1)


def _leaf_ids() -> list[int]:
    return sorted(LEAF_NOTES)


@pytest.mark.parametrize("leaf", _leaf_ids())
def test_in_scope_leaf_note_carries_terminal_disposition(leaf: int) -> None:
    """Every M8-C/D/E leaf resolves to exactly one terminal disposition."""
    disposition = _resolve_terminal(_read(LEAF_NOTES[leaf]))
    assert disposition in TERMINAL


@pytest.mark.parametrize("leaf", _leaf_ids())
def test_leaf_disposition_is_explicitly_stated(leaf: int) -> None:
    """The resolved disposition is stated, not merely compatible.

    A note whose section never states its disposition would resolve by the
    first stray token; pin that the token appears inside a bold span or the
    heading, which is how every in-scope note states it.
    """
    section = _disposition_section(_read(LEAF_NOTES[leaf]))
    disposition = _resolve_terminal(_read(LEAF_NOTES[leaf]))
    stated = re.search(rf"\*\*{disposition}\b", section) or re.search(
        rf"^## Disposition:\s*{disposition}\b", section
    )
    assert stated, (
        f"leaf #{leaf} resolves to {disposition} but never states it "
        f"(**{disposition}** or '## Disposition: {disposition}')"
    )


def test_in_scope_leaf_notes_and_epics_exist() -> None:
    """The note set for the three families is exactly the pinned files."""
    missing = [n for n in IN_SCOPE_NOTES if not (RESEARCH / n).is_file()]
    assert missing == [], f"missing in-scope research notes: {missing}"


@pytest.mark.parametrize("leaf", _leaf_ids())
def test_watch_leaf_names_reassessment_trigger(leaf: int) -> None:
    """WATCH is terminal only when the note names what would reassess it."""
    text = _read(LEAF_NOTES[leaf])
    if _resolve_terminal(text) != "WATCH":
        pytest.skip(f"leaf #{leaf} is {_resolve_terminal(text)}, not WATCH")
    section = _disposition_section(text)
    assert _REASSESSMENT_TRIGGER_RE.search(section), (
        f"leaf #{leaf} is WATCH without a reassessment trigger "
        f"(move/escalate-to-INCUBATE condition or 'triggers for reassessment')"
    )


@pytest.mark.parametrize("leaf", [925, 928, 929])
def test_incubate_leaf_names_next_required_evidence(leaf: int) -> None:
    """INCUBATE is terminal only when the note names the next evidence."""
    text = _read(LEAF_NOTES[leaf])
    assert _resolve_terminal(text) == "INCUBATE"
    section = _disposition_section(text)
    assert _NEXT_EVIDENCE_RE.search(section), (
        f"leaf #{leaf} is INCUBATE without naming its next required evidence"
    )


@pytest.mark.parametrize("name", IN_SCOPE_NOTES)
def test_note_links_a_reproducible_artifact_on_disk(name: str) -> None:
    """Every in-scope note cites at least one artifact that actually exists."""
    text = _read(name)
    candidates = [
        m.group(1)
        for m in _ARTIFACT_RE.finditer(text)
        if "/tests/" in m.group(1) or m.group(1).startswith("scripts/")
    ]
    assert candidates, f"{name} cites no test-harness or benchmark artifact"
    on_disk = [p for p in candidates if (REPO_ROOT / p).exists()]
    assert on_disk, f"{name} cites artifacts, none on disk: tried {candidates[:5]}"


def _index_rows() -> dict[str, str]:
    """filename -> full row text, from the README's research note index."""
    readme = (RESEARCH / "README.md").read_text(encoding="utf-8")
    lines = readme.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "## Research note index")
    rows: dict[str, str] = {}
    row_re = re.compile(r"^\|\s*\[\d+[^\]]*\]\(([^)]+\.md)\)")
    for line in lines[start + 1 :]:
        m = row_re.match(line)
        if m:
            rows[m.group(1)] = line
        elif rows and not line.startswith("|"):
            break
    return rows


@pytest.mark.parametrize("name", IN_SCOPE_NOTES)
def test_readme_index_lists_every_in_scope_note(name: str) -> None:
    """No in-scope note may be an orphan; the index is the artifact-link surface."""
    rows = _index_rows()
    assert name in rows, f"{name} exists in docs/research but the README index omits it"


@pytest.mark.parametrize("leaf", _leaf_ids())
def test_readme_index_disposition_cell_agrees_with_leaf_note(leaf: int) -> None:
    """The index's disposition cell mirrors the note that owns the leaf."""
    row = _index_rows()[LEAF_NOTES[leaf]]
    cell = row.rstrip().rstrip("|").split("|")[-1].strip()
    disposition = _resolve_terminal(_read(LEAF_NOTES[leaf]))
    assert re.search(rf"\b{disposition}\b", cell), (
        f"README index row for leaf #{leaf} says {cell!r}; the note resolves to {disposition}"
    )


def _epic_row_paragraph(epic: str, leaf: int) -> str:
    """The epic note's full per-leaf row for ``leaf`` (rows wrap across lines).

    A row starts at its ``- ``/``**D`` bullet line and runs to the next row's
    bullet or the end of the dispositions section.
    """
    section = _disposition_section(_read(epic))
    lines = section.splitlines()
    starts = [i for i, line in enumerate(lines) if f"#{leaf}" in line]
    assert starts, f"{epic} states no per-leaf row for #{leaf}"
    start = starts[0]
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith(("- ", "**D"))),
        len(lines),
    )
    return " ".join(lines[start:end])


def _epic_row_token(epic: str, leaf: int) -> str:
    """The terminal token the epic note states for one leaf."""
    paragraph = _epic_row_paragraph(epic, leaf)
    cleaned = _NEGATION_RE.sub(" ", _ESCALATION_RE.sub(" ", paragraph))
    m = _TERMINAL_RE.search(cleaned)
    assert m, f"{epic}'s row for #{leaf} carries no terminal token: {paragraph!r}"
    return m.group(1)


@pytest.mark.parametrize("leaf", [925, 926, 927, 928, 929])
def test_epic_903_per_leaf_dispositions_agree_with_leaf_notes(leaf: int) -> None:
    """The M8-D epic's disposition block mirrors its leaves (leaves own state)."""
    assert _epic_row_token(EPIC_903, leaf) == _resolve_terminal(_read(LEAF_NOTES[leaf]))


@pytest.mark.parametrize("leaf", [930, 931])
def test_epic_904_per_leaf_dispositions_agree_with_leaf_notes(leaf: int) -> None:
    """The M8-E epic's #930/#931 rows mirror the leaves' own notes."""
    assert _epic_row_token(EPIC_904, leaf) == _resolve_terminal(_read(LEAF_NOTES[leaf]))


@pytest.mark.parametrize("leaf", [932, 933])
def test_epic_904_untethered_leaves_carry_watch_and_trigger(leaf: int) -> None:
    """#932/#933 have no own note; the epic's WATCH row must name a trigger."""
    assert _epic_row_token(EPIC_904, leaf) == "WATCH"
    row = _epic_row_paragraph(EPIC_904, leaf)
    assert _REASSESSMENT_TRIGGER_RE.search(row), (
        f"epic #904's #{leaf} row is WATCH without a reassessment trigger"
    )
    # The leaf's own state lives only here; keep the note reference honest.
    assert _NEXT_EVIDENCE_RE.search(row) or _REASSESSMENT_TRIGGER_RE.search(row)
