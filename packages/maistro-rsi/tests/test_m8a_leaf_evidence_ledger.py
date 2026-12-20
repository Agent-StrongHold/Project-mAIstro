"""M8-A slice ``m8a-leaf-evidence-ledger`` gate — the 16-leaf evidence ledger (#2968).

Epic #880, initiative #879, tracker #878. The first of the epic's seven
synthesis slices closes contract items 1, 2 and 6 *as a record*: one
authoritative ledger row per leaf (the 16 leaves #881-#894, #896, #897, plus
follow-up #918) in ``docs/research/880-advanced-verification-assurance.md``,
every disposition copied from the leaf's own record, and the two records that
live under ``docs/testing/`` (#883, #892) registered in the research index.

This module is the "path scan, not eyeballed" the slice's acceptance names.
It reads repository markdown and nothing else — it imports nothing from
``maistro``, scores nothing, and authorizes nothing (M8 guardrails 1-2). It
fails when:

- a leaf row is missing, duplicated, or the two ledger tables disagree;
- a ledger disposition differs from the single terminal disposition the cited
  source line states, or that line is not inside the record's disposition
  section;
- a cited ``path`` / ``path:line`` / ``path:first-last`` does not resolve at
  the head the test runs on;
- the research index stops registering a leaf, or an index row contradicts
  the ledger; or
- the epic note's acceptance table again marks the leaf-disposition row
  UNVERIFIED.

The negative tests at the bottom mutate the real ledger text in memory and
prove each rule rejects the mutation it exists for, so a green run here is not
a parser that accepts anything.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
RESEARCH = REPO_ROOT / "docs" / "research"
EPIC_NOTE = RESEARCH / "880-advanced-verification-assurance.md"
RESEARCH_INDEX = RESEARCH / "README.md"

DISPOSITIONS: Final[tuple[str, ...]] = ("GRADUATE", "INCUBATE", "REJECT", "WATCH")
LEAVES: Final[tuple[int, ...]] = (
    881,
    882,
    883,
    884,
    885,
    886,
    887,
    888,
    889,
    890,
    891,
    892,
    893,
    894,
    896,
    897,
    918,
)
LEDGER_HEADING: Final[re.Pattern[str]] = re.compile(r"^## 16-leaf evidence ledger\b.*$", re.M)
NEXT_HEADING: Final[re.Pattern[str]] = re.compile(r"^## ", re.M)
HEADING_LINE: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})\s+(.*)$")
TABLE_SEPARATOR: Final[re.Pattern[str]] = re.compile(r"^\s*\|?\s*-{3,}.*\|")
CODE_SPAN: Final[re.Pattern[str]] = re.compile(r"`([^`\n]+)`")
#: ``path`` | ``path:12`` | ``path:12-34`` — a repo path (or a bare file name
#: resolved by unique name), optionally with a line or a line range.
CITATION: Final[re.Pattern[str]] = re.compile(
    r"^(?P<path>[\w./-]+?(?:/|\.(?:py|md|json|toml|tla|cfg|ya?ml|sql|sh)))"
    r"(?::(?P<first>\d+)(?:-(?P<last>\d+))?)?$"
)
BOLD_SPAN: Final[re.Pattern[str]] = re.compile(r"\*\*([^*]+)\*\*")
HEADING_DISPOSITION: Final[re.Pattern[str]] = re.compile(
    r"^#+\s*dispositions?\s*:\s*(GRADUATE|INCUBATE|REJECT|WATCH)\b", re.I
)
DISPOSITION_SECTION: Final[re.Pattern[str]] = re.compile(r"^#{1,6}\s*dispositions?\b", re.I | re.M)
SKIP_DIRS: Final[frozenset[str]] = frozenset(
    {".git", ".venv", "node_modules", "__pycache__", "site-packages"}
)


class LedgerError(AssertionError):
    """One ledger rule was violated; the message names the leaf and the rule."""


# --------------------------------------------------------------------------
# parsing helpers (pure: text in, structure out — so the negative tests can
# feed them mutated text without touching the real files)
# --------------------------------------------------------------------------


def ledger_section(text: str) -> str:
    """The ledger section of the epic note: from its heading to the next ``##``."""
    match = LEDGER_HEADING.search(text)
    if match is None:
        raise LedgerError(f"epic note lost its ledger heading ({LEDGER_HEADING.pattern!r})")
    rest = text[match.end() :]
    nxt = NEXT_HEADING.search(rest)
    return text[match.start() : match.end() + (nxt.start() if nxt else len(rest))]


def markdown_tables(section: str) -> list[list[list[str]]]:
    """Every pipe table in ``section`` as a list of rows of stripped cells."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in section.splitlines():
        if line.lstrip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if TABLE_SEPARATOR.match(line):
                continue
            current.append(cells)
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def leaf_of(cell: str) -> int:
    match = re.search(r"#(\d{3,4})", cell)
    if match is None:
        raise LedgerError(f"leaf cell does not name an issue number: {cell!r}")
    return int(match.group(1))


def disposition_of(cell: str) -> str:
    token = cell.replace("**", "").strip()
    if token not in DISPOSITIONS:
        raise LedgerError(f"disposition cell is not exactly one terminal disposition: {cell!r}")
    return token


@dataclass(frozen=True)
class LedgerRow:
    leaf: int
    disposition: str
    source: str  # the ``path:line`` citation in the Source record column
    cells: tuple[str, ...]


def ledger_rows(section: str) -> list[LedgerRow]:
    """Rows of the evidence-and-disposition table, keyed by leaf, in file order."""
    heading_row = [r for t in markdown_tables(section) for r in t if r and r[0] == "Leaf"]
    evidence = next((r for r in heading_row if "Terminal disposition" in r), None)
    if evidence is None:
        raise LedgerError("ledger lost its evidence-and-terminal-disposition table")
    col = {name: i for i, name in enumerate(evidence)}
    rows: list[LedgerRow] = []
    for table in markdown_tables(section):
        if table[0] != evidence:
            continue
        for cells in table[1:]:
            leaf = leaf_of(cells[col["Leaf"]])
            source = cells[col["Source record (disposition line)"]].strip("`")
            rows.append(
                LedgerRow(
                    leaf=leaf,
                    disposition=disposition_of(cells[col["Terminal disposition"]]),
                    source=source,
                    cells=tuple(cells),
                )
            )
    return rows


def experiment_leaves(section: str) -> list[int]:
    """Leaf order of the experiment-record table (the first table)."""
    for table in markdown_tables(section):
        if table[0] and table[0][0] == "Leaf" and "Hypothesis" in table[0][0] + " ".join(table[0]):
            return [leaf_of(r[0]) for r in table[1:]]
    raise LedgerError("ledger lost its experiment-record table")


def asserted_dispositions(line: str) -> set[str]:
    """Terminal dispositions a source line *asserts* (bold span or heading)."""
    found = {t for span in BOLD_SPAN.findall(line) for t in DISPOSITIONS if t in span}
    heading = HEADING_DISPOSITION.match(line.strip())
    if heading:
        found.add(heading.group(1).upper())
    return found


def disposition_section_bounds(lines: list[str]) -> tuple[int, int]:
    """``[first, last)`` line numbers (1-based, end exclusive) of the record's disposition section."""
    first = next(
        (i for i, line in enumerate(lines, start=1) if DISPOSITION_SECTION.search(line)), None
    )
    if first is None:
        raise LedgerError("record has no disposition section heading")
    for offset in range(first + 1, len(lines) + 1):
        if offset > len(lines) or HEADING_LINE.match(lines[offset - 1]):
            return first, offset
    return first, len(lines) + 1


# --------------------------------------------------------------------------
# resolution helpers (the only functions that touch the file system)
# --------------------------------------------------------------------------

#: Where a bare file-name citation may live; everything else in the tree is
#: build output or dependencies a ledger must never cite.
CITATION_ROOTS: Final[tuple[str, ...]] = (
    "packages",
    "formal",
    "docs",
    "tests",
    "scripts",
    "extensions",
    "quality",
)


@functools.cache
def _unique_path(name: str) -> Path:
    hits = [
        p
        for root in CITATION_ROOTS
        if (REPO_ROOT / root).is_dir()
        for p in (REPO_ROOT / root).rglob(name)
        if not any(part in SKIP_DIRS for part in p.relative_to(REPO_ROOT).parts)
    ]
    if len(hits) != 1:
        raise LedgerError(
            f"bare file name {name!r} resolves to {len(hits)} files, expected exactly 1"
        )
    return hits[0]


def resolve_citation(citation: str) -> tuple[Path, int | None, int | None]:
    """Resolve ``path[:line[-line]]`` against the repo; raise if it does not exist."""
    match = CITATION.match(citation)
    if match is None:
        raise LedgerError(f"not a path citation: {citation!r}")
    rel = match.group("path")
    path = REPO_ROOT / rel
    if not path.exists() and "/" not in rel:
        path = _unique_path(rel)
    if not path.exists():
        raise LedgerError(f"cited path does not exist: {citation}")
    first = int(match.group("first")) if match.group("first") else None
    last = int(match.group("last")) if match.group("last") else None
    if first is not None:
        if not path.is_file():
            raise LedgerError(f"line citation on a directory: {citation}")
        total = len(path.read_text(encoding="utf-8").splitlines())
        if first < 1 or (last or first) > total:
            raise LedgerError(f"cited lines out of range ({total} lines in file): {citation}")
    return path, first, last


def citations_in(text: str) -> list[str]:
    """Every backtick span in ``text`` that is shaped like a path citation."""
    return [m.group(1) for m in CODE_SPAN.finditer(text) if CITATION.match(m.group(1))]


def validate_row_against_source(row: LedgerRow) -> None:
    """The ledger disposition is the one the cited source line asserts, inside the section."""
    if ":" not in row.source:
        raise LedgerError(f"#{row.leaf}: source record citation has no line: {row.source!r}")
    path, first, last = resolve_citation(row.source)
    assert first is not None
    lines = path.read_text(encoding="utf-8").splitlines()
    section_first, section_last = disposition_section_bounds(lines)
    if not section_first <= first < section_last:
        raise LedgerError(
            f"#{row.leaf}: cited line {first} is outside the disposition section "
            f"[{section_first}, {section_last}) of {row.source}"
        )
    end = last if last is not None else first
    asserted = asserted_dispositions("\n".join(lines[first - 1 : end]))
    if asserted != {row.disposition}:
        raise LedgerError(
            f"#{row.leaf}: ledger says {row.disposition} but {row.source} asserts {sorted(asserted)}"
        )
    # The record's *held* disposition is the first one its section asserts;
    # later tokens are "move to X" conditions and must not have been mistaken for it.
    for line in lines[section_first - 1 : section_last - 1]:
        first_asserted = asserted_dispositions(line)
        if first_asserted:
            if first_asserted != {row.disposition}:
                raise LedgerError(
                    f"#{row.leaf}: the record holds {sorted(first_asserted)} first, ledger says {row.disposition}"
                )
            break


def validate_ledger(text: str) -> list[LedgerRow]:
    """All structural rules over the epic note text; returns the validated rows."""
    section = ledger_section(text)
    rows = ledger_rows(section)
    seen = [r.leaf for r in rows]
    if seen != list(LEAVES):
        raise LedgerError(f"ledger leaves {seen} != the 16 leaves + #918 in order {list(LEAVES)}")
    if experiment_leaves(section) != list(LEAVES):
        raise LedgerError(
            f"experiment-record table leaves {experiment_leaves(section)} != {list(LEAVES)}"
        )
    for citation in citations_in(section):
        resolve_citation(citation)
    for row in rows:
        validate_row_against_source(row)
    return rows


def index_rows(index_text: str) -> list[list[str]]:
    return [r for t in markdown_tables(index_text) for r in t if r and r[0] != "Note"]


def validate_research_index(index_text: str, rows: list[LedgerRow]) -> None:
    """Every leaf is discoverable from the index and no index row contradicts the ledger."""
    for row in rows:
        record = resolve_citation(row.source)[0]
        if record.is_relative_to(RESEARCH):
            relative = record.relative_to(RESEARCH).as_posix()  # sibling note: ``881-....md``
        else:
            relative = (
                f"../{record.relative_to(RESEARCH.parent).as_posix()}"  # ``../testing/....md``
            )
        if f"]({relative})" not in index_text:
            raise LedgerError(f"#{row.leaf}: research index does not link its record {relative}")
    for cells in index_rows(index_text):
        joined = " | ".join(cells)
        for row in rows:
            if re.search(rf"(?<![\d#])#{row.leaf}(?!\d)", joined):
                held = [d for d in DISPOSITIONS if d in cells[-1]]
                if not held or held[0] != row.disposition:
                    raise LedgerError(
                        f"index row for #{row.leaf} says {cells[-1]!r}; ledger holds {row.disposition}"
                    )


def validate_acceptance_table(text: str) -> None:
    """No acceptance row about leaf dispositions is still marked UNVERIFIED."""
    for table in markdown_tables(text):
        if table[0] and table[0][0] == "Epic acceptance requirement":
            for cells in table[1:]:
                if "disposition" in cells[0].lower() and "UNVERIFIED" in " ".join(cells):
                    raise LedgerError(
                        f"leaf-disposition acceptance row still UNVERIFIED: {cells[0]!r}"
                    )
            return
    raise LedgerError("epic note lost its acceptance table")


# --------------------------------------------------------------------------
# the gate
# --------------------------------------------------------------------------


def test_ledger_has_one_row_per_leaf_in_both_tables_in_order() -> None:
    rows = validate_ledger(EPIC_NOTE.read_text(encoding="utf-8"))
    assert [r.leaf for r in rows] == list(LEAVES)
    assert len(set(LEAVES)) == 17 and 895 not in LEAVES and 898 not in LEAVES


def test_every_ledger_disposition_is_the_one_its_source_record_asserts() -> None:
    rows = validate_ledger(EPIC_NOTE.read_text(encoding="utf-8"))
    held = {r.disposition for r in rows}
    assert held <= set(DISPOSITIONS), held
    # The consolidated tally the ledger states in prose: 2 / 11 / 3 / 0 over the 16 leaves.
    leaves16 = [r for r in rows if r.leaf != 918]
    tally = {d: sum(1 for r in leaves16 if r.disposition == d) for d in DISPOSITIONS}
    assert tally == {"GRADUATE": 2, "INCUBATE": 11, "REJECT": 0, "WATCH": 3}, tally
    assert {r.leaf for r in leaves16 if r.disposition == "GRADUATE"} == {882, 893}
    assert {r.leaf for r in leaves16 if r.disposition == "WATCH"} == {886, 891, 897}


def test_every_path_and_line_citation_in_the_ledger_resolves() -> None:
    section = ledger_section(EPIC_NOTE.read_text(encoding="utf-8"))
    citations = citations_in(section)
    assert len(citations) >= 60, len(citations)
    for citation in citations:
        resolve_citation(citation)  # raises on a missing path or an out-of-range line
    # Every row's source citation is a line citation inside docs/, not a bare mention.
    for row in ledger_rows(section):
        path, first, _ = resolve_citation(row.source)
        assert path.is_relative_to(REPO_ROOT / "docs") and first is not None, row.source


def test_research_index_registers_every_leaf_and_agrees_with_the_ledger() -> None:
    rows = validate_ledger(EPIC_NOTE.read_text(encoding="utf-8"))
    validate_research_index(RESEARCH_INDEX.read_text(encoding="utf-8"), rows)
    index = RESEARCH_INDEX.read_text(encoding="utf-8")
    # The two docs/testing-only records are now reachable from the index by pointer notes.
    for pointer in (
        "883-deterministic-crash-failpoint-testing.md",
        "892-adapter-store-provider-conformance-suites.md",
    ):
        assert f"]({pointer})" in index, pointer
        assert (RESEARCH / pointer).is_file(), pointer


@pytest.mark.parametrize(
    ("pointer", "record", "line"),
    [
        ("883-deterministic-crash-failpoint-testing.md", "failpoint-matrix-evidence.md", 140),
        ("892-adapter-store-provider-conformance-suites.md", "conformance-suite-evidence.md", 176),
    ],
)
def test_pointer_records_quote_the_authoritative_disposition_line(
    pointer: str, record: str, line: int
) -> None:
    text = (RESEARCH / pointer).read_text(encoding="utf-8")
    assert f"](../testing/{record})" in text, "pointer must link the authoritative record"
    assert f"docs/testing/{record}:{line}" in text, (
        "pointer must quote the disposition line it relies on"
    )
    authoritative = (
        (REPO_ROOT / "docs" / "testing" / record).read_text(encoding="utf-8").splitlines()
    )
    assert asserted_dispositions(authoritative[line - 1]) == {"INCUBATE"}
    assert "pointer-only record" in text


def test_acceptance_table_no_longer_marks_the_leaf_disposition_row_unverified() -> None:
    validate_acceptance_table(EPIC_NOTE.read_text(encoding="utf-8"))


def test_ledger_section_cites_this_gate_so_a_reader_can_re_run_it() -> None:
    section = ledger_section(EPIC_NOTE.read_text(encoding="utf-8"))
    assert Path(__file__).name in section
    assert "not measured" in section.lower(), (
        "axes a leaf never measured must be labelled, not invented"
    )


# --------------------------------------------------------------------------
# negative controls: each rule must reject the mutation it exists for
# --------------------------------------------------------------------------


def _mutate(drop: Callable[[str], str]) -> str:
    return drop(EPIC_NOTE.read_text(encoding="utf-8"))


def test_validator_rejects_a_dropped_leaf_row() -> None:
    def drop_row(text: str) -> str:
        return re.sub(r"^\| #890 \| No unique defect:.*\n", "", text, count=1, flags=re.M)

    with pytest.raises(LedgerError, match=r"ledger leaves .* != the 16 leaves"):
        validate_ledger(_mutate(drop_row))


def test_validator_rejects_a_dropped_experiment_record_row() -> None:
    def drop_row(text: str) -> str:
        return re.sub(r"^\| #890 \| CrossHair can find.*\n", "", text, count=1, flags=re.M)

    with pytest.raises(LedgerError, match=r"experiment-record table leaves .* != "):
        validate_ledger(_mutate(drop_row))


def test_validator_rejects_a_duplicated_leaf_row() -> None:
    def dup_row(text: str) -> str:
        row = re.search(r"^\| #884 \| None new:.*\n", text, flags=re.M).group(0)
        return text.replace(row, row + row, 1)

    with pytest.raises(LedgerError, match=r"ledger leaves .* != the 16 leaves"):
        validate_ledger(_mutate(dup_row))


def test_validator_rejects_a_flipped_disposition() -> None:
    def flip(text: str) -> str:
        return re.sub(
            r"^(\| #884 \|.*\|) \*\*INCUBATE\*\* (\| `docs/research/884-)",
            r"\1 **GRADUATE** \2",
            text,
            count=1,
            flags=re.M,
        )

    with pytest.raises(
        LedgerError, match=r"#884: ledger says GRADUATE but .* asserts \['INCUBATE'\]"
    ):
        validate_ledger(_mutate(flip))


def test_validator_rejects_a_citation_to_a_missing_path() -> None:
    def break_path(text: str) -> str:
        return text.replace(
            "`docs/research/891-z3-smt-fire-decision.md:97`",
            "`docs/research/891-z3-smt-fire-decision-missing.md:97`",
            1,
        )

    with pytest.raises(LedgerError, match="cited path does not exist"):
        validate_ledger(_mutate(break_path))


def test_validator_rejects_an_out_of_range_line() -> None:
    def break_line(text: str) -> str:
        return text.replace(
            "`docs/research/891-z3-smt-fire-decision.md:97`",
            "`docs/research/891-z3-smt-fire-decision.md:99999`",
            1,
        )

    with pytest.raises(LedgerError, match="out of range"):
        validate_ledger(_mutate(break_line))


def test_validator_rejects_a_source_line_outside_the_disposition_section() -> None:
    def wrong_section(text: str) -> str:
        return text.replace(
            "`docs/research/891-z3-smt-fire-decision.md:97`",
            "`docs/research/891-z3-smt-fire-decision.md:18`",
            1,
        )

    with pytest.raises(
        LedgerError, match=r"#891: cited line 18 is outside the disposition section"
    ):
        validate_ledger(_mutate(wrong_section))


def test_validator_rejects_a_mislabelled_disposition_cell() -> None:
    def two_tokens(text: str) -> str:
        return text.replace(
            "| **INCUBATE** | `docs/research/887-postgresql-concurrency-race-harness.md:184` |",
            "| **INCUBATE** (not WATCH) | `docs/research/887-postgresql-concurrency-race-harness.md:184` |",
            1,
        )

    assert two_tokens(EPIC_NOTE.read_text(encoding="utf-8")) != EPIC_NOTE.read_text(
        encoding="utf-8"
    )
    with pytest.raises(LedgerError, match="not exactly one terminal disposition"):
        validate_ledger(_mutate(two_tokens))


def test_index_validator_rejects_a_leaf_dropped_from_the_index() -> None:
    rows = validate_ledger(EPIC_NOTE.read_text(encoding="utf-8"))
    index = RESEARCH_INDEX.read_text(encoding="utf-8")
    # #884 is registered only by its record link in the prose list.
    without_884 = index.replace(
        "](884-tla-plus-model-checking-execution-concurrency.md)", "](removed.md)"
    )
    assert without_884 != index
    with pytest.raises(LedgerError, match=r"#884: research index does not link its record"):
        validate_research_index(without_884, rows)


def test_index_validator_accepts_a_leaf_reachable_only_through_its_testing_record() -> None:
    # #883's row links both its pointer note and the authoritative record; either makes
    # the leaf discoverable, which is the rule — not the pointer file specifically.
    rows = validate_ledger(EPIC_NOTE.read_text(encoding="utf-8"))
    index = RESEARCH_INDEX.read_text(encoding="utf-8")
    without_pointer = index.replace(
        "](883-deterministic-crash-failpoint-testing.md)", "](removed.md)"
    )
    validate_research_index(without_pointer, rows)  # does not raise


def test_index_validator_rejects_a_row_that_contradicts_the_ledger() -> None:
    rows = validate_ledger(EPIC_NOTE.read_text(encoding="utf-8"))
    index = RESEARCH_INDEX.read_text(encoding="utf-8")
    contradicted = index.replace(
        ", epic #880 | INCUBATE |\n| [891", ", epic #880 | WATCH |\n| [891", 1
    )
    assert contradicted != index
    with pytest.raises(
        LedgerError, match=r"index row for #883 says 'WATCH'; ledger holds INCUBATE"
    ):
        validate_research_index(contradicted, rows)


def test_acceptance_validator_rejects_an_unverified_disposition_row() -> None:
    text = EPIC_NOTE.read_text(encoding="utf-8")
    relapsed = text.replace(
        "| Terminal disposition per leaf | Verified at a2d6ae9c:",
        "| Terminal disposition per leaf | other leaves' dispositions **UNVERIFIED**. Verified at a2d6ae9c:",
        1,
    )
    assert relapsed != text
    with pytest.raises(LedgerError, match="still UNVERIFIED"):
        validate_acceptance_table(relapsed)


def test_source_line_parser_reads_each_record_shape_and_ignores_plain_words() -> None:
    assert asserted_dispositions("## Disposition: INCUBATE") == {"INCUBATE"}
    assert asserted_dispositions("## Dispositions") == set()
    assert asserted_dispositions("**GRADUATE** — for this seam, at this scope.") == {"GRADUATE"}
    assert asserted_dispositions("- **WATCH.** The property is well-defined") == {"WATCH"}
    assert asserted_dispositions(
        "- **#885 (differential reference-model testing): INCUBATE** — the prototype"
    ) == {"INCUBATE"}
    assert asserted_dispositions(
        "- #888 (replay / checkpoint): **INCUBATE** — the prototype works"
    ) == {"INCUBATE"}
    # Plain prose "move to REJECT" conditions are not assertions.
    assert asserted_dispositions("- Move to **REJECT** if product state moves") == {"REJECT"}
    assert (
        asserted_dispositions("REJECT would require the suite to have found only artifacts")
        == set()
    )
    assert (
        asserted_dispositions("Not GRADUATE: a protocol-level model is **not** equivalence")
        == set()
    )


def test_citation_classifier_takes_paths_and_ignores_symbols() -> None:
    assert citations_in(
        "`docs/research/881-execution-lifecycle-state-machines.md:146` `packages/maistro-core/tests/failpoints/`"
    ) == [
        "docs/research/881-execution-lifecycle-state-machines.md:146",
        "packages/maistro-core/tests/failpoints/",
    ]
    assert (
        citations_in(
            "`maistro.runs.lifecycle` `round(score, 4)` `/30.0` `at=` `POST /tasks` `LEAF`"
        )
        == []
    )
    assert resolve_citation("_failpoints.py")[0].is_file()
    assert resolve_citation("docs/research/models/884-execution-lease/ConsumerClaimLease.tla")[
        0
    ].is_file()
