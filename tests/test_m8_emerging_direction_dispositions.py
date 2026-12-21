"""M8-G..M8-M emerging-direction families end in terminal dispositions (#2966).

Slice ``m8-emerging-directions-disposition`` of epic #878: every candidate
direction/leaf inside the seven emerging-direction family notes (906-912)
must finish with exactly one terminal disposition — GRADUATE, INCUBATE,
REJECT, or WATCH — with the reason or next required evidence recorded, and
the ``docs/research/README.md`` index must say the same thing the notes say
("update the note first, then this table").

These are structural contract tests over the disposition ledgers, not
prose spot-checks: they enumerate the candidates each note itself defines
(bold-letter bullets, candidate tables, or per-candidate headings), then
require every enumerated candidate to appear exactly once in that note's
disposition table/headings carrying exactly one terminal keyword. Removing a
row, double-dispositioning a direction, or leaving the index row stale all
fail loudly.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "docs" / "research"
README = RESEARCH / "README.md"

TERMINAL = ("GRADUATE", "INCUBATE", "REJECT", "WATCH")
#: Word-boundary, case-sensitive: disposition cells shout their keyword.
_TERMINAL_RE = re.compile(r"\b(GRADUATE|INCUBATE|REJECT|WATCH)\b")

#: note file -> (disposition section heading, candidate enumeration source,
#: exact expected candidate count). Enumeration source is either
#: ``"headings"`` (### Name — DISPOSITION headings), ``"bullets"`` (bold
#: ``- **A.`` letter bullets in the named section), or ``"table"`` (first
#: column of the candidate table in the named section).
NOTES: dict[str, dict[str, Any]] = {
    "906-information-flow-provenance-agent-security.md": {
        "dispositions": "Candidate dispositions",
        "candidates": ("headings", None),
        "count": 8,
        "index_label": "WATCH (per candidate)",
    },
    "907-autonomous-swe-orchestration-multi-agent-repo-execution.md": {
        "dispositions": "Dispositions",
        "candidates": ("rows", "Dispositions"),
        "count": 10,
        "index_label": "WATCH (per direction)",
    },
    "908-persistent-agent-self-models-and-learned-capability-awareness.md": {
        "dispositions": "Direction dispositions",
        "candidates": ("bullets", "Canonical seams"),
        "count": 8,
        "index_label": "WATCH (per direction)",
    },
    "909-human-agent-interaction-generative-ui-mixed-initiative.md": {
        "dispositions": "Direction dispositions",
        "candidates": ("bullets", "Candidate research directions"),
        "count": 9,
        "index_label": "WATCH (per direction)",
    },
    "910-autonomous-knowledge-acquisition.md": {
        "dispositions": "Leaf dispositions",
        "candidates": ("table", "Candidate leaves"),
        "count": 7,
        "index_label": "WATCH (per leaf)",
    },
    "911-optimization-search-synthesis-learned-improvement.md": {
        "dispositions": "Family dispositions",
        "candidates": ("bullets", "Candidate research families"),
        "count": 8,
        "index_label": "WATCH (per family)",
    },
    "912-multi-agent-organization-delegation-topology.md": {
        "dispositions": "Dispositions",
        "candidates": ("rows", "Dispositions"),
        "count": 9,
        "index_label": "WATCH (per direction)",
    },
}

_LETTER_BULLET_RE = re.compile(r"^- \*\*([A-Z])\.")
_LETTER_CELL_RE = re.compile(r"^\*{0,2}([A-Z])\.")
_HEADING_DISPOSITION_RE = re.compile(r"^### (.+?) — (GRADUATE|INCUBATE|REJECT|WATCH)\s*$")


def _split_sections(text: str) -> dict[str, str]:
    """Map ``## Heading`` -> body text (### headings stay inside the body)."""
    sections: dict[str, str] = {}
    current = "(preamble)"
    body: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            sections[current] = "\n".join(body)
            current = line[3:].strip()
            body = []
        else:
            body.append(line)
    sections[current] = "\n".join(body)
    return sections


def _tables(body: str) -> list[list[list[str]]]:
    """Parse consecutive ``|``-delimited lines into cell tables."""
    tables: list[list[list[str]]] = []
    rows: list[list[str]] = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            rows.append([cell.strip() for cell in stripped.strip("|").split("|")])
        elif rows:
            tables.append(rows)
            rows = []
    if rows:
        tables.append(rows)
    return tables


def _disposition_column(table: list[list[str]]) -> int:
    """Index of the ``Disposition`` column in a parsed table's header row."""
    for cell in table[0]:
        if cell.lower().startswith("disposition"):
            return table[0].index(cell)
    raise AssertionError(f"table has no Disposition column: {table[0]}")


def _terminal_keywords(cell: str) -> list[str]:
    return _TERMINAL_RE.findall(cell.replace("**", ""))


def _find_section(sections: dict[str, str], name: str) -> str:
    """Return the body of the first ``## `` section whose heading starts with ``name``."""
    matches = [title for title in sections if title.startswith(name)]
    assert matches, f"no section starting with {name!r} found (have: {sorted(sections)})"
    assert len(matches) == 1, f"section prefix {name!r} is ambiguous: {matches}"
    return sections[matches[0]]


def _enumerated_candidates(sections: dict[str, str], spec: dict[str, Any]) -> list[str]:
    kind, section = spec["candidates"]
    if kind == "headings":  # per-candidate ### headings in the disposition section
        body = _find_section(sections, spec["dispositions"])
        return [
            m.group(1)
            for line in body.splitlines()
            if (m := _HEADING_DISPOSITION_RE.match(line.strip()))
        ]
    if kind == "rows":  # candidates are enumerated by the disposition table itself
        return []
    body = _find_section(sections, section)
    if kind == "bullets":
        return [
            m.group(1) for line in body.splitlines() if (m := _LETTER_BULLET_RE.match(line.strip()))
        ]
    # kind == "table": first data column of the candidate table
    for table in _tables(body):
        header = [cell.lower() for cell in table[0]]
        if "direction" in header or "leaf" in header:
            return [row[0] for row in table[2:]]
    raise AssertionError(f"no candidate table found in section {section!r}")


def _disposition_rows(sections: dict[str, str], spec: dict[str, Any]) -> list[list[str]]:
    body = _find_section(sections, spec["dispositions"])
    found: list[list[str]] = []
    for table in _tables(body):
        if len(table) < 2:
            continue
        try:
            col = _disposition_column(table)
        except AssertionError:
            continue
        found.extend(
            table[2:]
            if table[1] and set(table[1]) <= {"---", ":---", "---:", ":---:"}
            else table[1:]
        )
        assert col is not None
    if not found:
        raise AssertionError(f"no disposition table found in section {spec['dispositions']!r}")
    return found


def _assert_single_terminal(cell: str, where: str) -> str:
    keywords = _terminal_keywords(cell)
    assert len(keywords) == 1, (
        f"{where}: expected exactly one terminal disposition, got {keywords!r} in {cell!r}"
    )
    return keywords[0]


@pytest.mark.parametrize("note", sorted(NOTES), ids=lambda n: n[:3])
def test_every_candidate_direction_carries_exactly_one_terminal_disposition(note: str) -> None:
    spec = NOTES[note]
    sections = _split_sections((RESEARCH / note).read_text(encoding="utf-8"))
    assert spec["dispositions"] in sections, f"{note}: missing {spec['dispositions']!r} section"

    candidates = _enumerated_candidates(sections, spec)

    if spec["candidates"][0] == "headings":
        # 906-style: the ### headings ARE the dispositions; the regex on each
        # heading enforces exactly one terminal keyword, so pin the count.
        assert len(candidates) == spec["count"], (
            f"{note}: expected {spec['count']} dispositioned candidates"
        )
        return

    rows = _disposition_rows(sections, spec)

    if spec["candidates"][0] == "bullets":
        assert len(candidates) == spec["count"], (
            f"{note}: expected {spec['count']} enumerated candidate directions"
        )
        dispositioned = [_LETTER_CELL_RE.match(row[0]) for row in rows]
        letters = [m.group(1) for m in dispositioned if m]
        assert sorted(letters) == sorted(candidates), (
            f"{note}: enumerated candidate letters {sorted(candidates)} but dispositioned {sorted(letters)}"
        )
        assert all(m for m in dispositioned), (
            f"{note}: disposition row without a letter-prefixed direction: {rows!r}"
        )
    elif spec["candidates"][0] == "table":
        # 910-style: candidate names must match disposition rows one-to-one.
        assert len(candidates) == spec["count"], (
            f"{note}: expected {spec['count']} enumerated candidate leaves"
        )
        dispositioned = [row[0] for row in rows]
        assert sorted(dispositioned) == sorted(candidates), (
            f"{note}: candidate leaves and disposition rows disagree:\n"
            f"  candidates:    {sorted(candidates)}\n  dispositioned: {sorted(dispositioned)}"
        )
    else:  # "rows": the disposition table is the enumeration; pin its size
        assert len(rows) == spec["count"], (
            f"{note}: expected {spec['count']} dispositioned rows, got {len(rows)}"
        )

    for row in rows:
        _assert_single_terminal(row[-1], f"{note}: row {row[0]!r}")


@pytest.mark.parametrize("note", sorted(NOTES), ids=lambda n: n[:3])
def test_readme_index_label_matches_note_disposition_granularity(note: str) -> None:
    """The index must carry each note's disposition and its granularity.

    "update the note first, then this table": a note that gains a
    per-direction disposition table must not stay labelled ``WATCH (epic)``,
    and every label's disposition word must be one of the four terminal ones.
    """
    expected_label = NOTES[note]["index_label"]
    text = README.read_text(encoding="utf-8")
    row = next(
        (
            line
            for line in text.splitlines()
            if f"]({note})" in line and line.strip().startswith("|")
        ),
        None,
    )
    assert row is not None, f"{README.name}: no index row links {note}"
    label = row.strip().strip("|").split("|")[-1].strip()
    assert label == expected_label, (
        f"{README.name}: index label {label!r} != expected {expected_label!r}"
    )
    _assert_single_terminal(label, f"{README.name}: row for {note}")


def test_readme_disposition_summary_counts_stay_accurate() -> None:
    """The index prose quantifies the ledger; it must stay true.

    "Two leaves hold a GRADUATE disposition ... seven are INCUBATE ... and the
    rest are WATCH. No leaf currently holds a REJECT disposition." Count the
    index's leaf-level rows (rows marked ``(family)``/``(epic)`` are
    family-level dispositions, not leaves) and check the sentence's numbers.
    """
    text = README.read_text(encoding="utf-8")
    sections = _split_sections(text)
    index = sections["Research note index"]
    leaf_counts = dict.fromkeys(TERMINAL, 0)
    reject_all = 0
    for table in _tables(index):
        if not table or "note" not in " ".join(table[0]).lower():
            continue
        data = (
            table[2:]
            if table[1] and set(table[1]) <= {"---", ":---", "---:", ":---:"}
            else table[1:]
        )
        for row in data:
            label = row[-1].strip()
            keyword = _assert_single_terminal(label, "README index row")
            if keyword == "REJECT":
                reject_all += 1
            is_family_level = bool(re.search(r"\((family|epic)\)$", label))
            if not is_family_level:
                leaf_counts[keyword] += 1
    assert leaf_counts["GRADUATE"] == 2, (
        f"index holds {leaf_counts['GRADUATE']} leaf-level GRADUATE rows, prose claims two"
    )
    assert leaf_counts["INCUBATE"] == 7, (
        f"index holds {leaf_counts['INCUBATE']} leaf-level INCUBATE rows, prose claims seven"
    )
    assert reject_all == 0, f"index holds {reject_all} REJECT rows, prose claims none"
