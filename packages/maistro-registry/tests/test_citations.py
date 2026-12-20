"""Unit tests for governing citation authority checks and identity baseline ratchet."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import date

import pytest

from maistro_registry.citations import (
    CitationBaseline,
    CitationProblem,
    _replacement_chain,
    _walk_replacement,
    check_citations,
    check_governing_references,
)
from maistro_registry.schema import FrontMatter, Kind, Layer, Repo, Status


def _fm(
    doc_id: str,
    status: Status,
    *,
    kind: Kind = Kind.ADR,
    substrate: list[str] | None = None,
    implements: list[str] | None = None,
    related: list[str] | None = None,
    superseded_by: list[str] | None = None,
) -> FrontMatter:
    return FrontMatter(
        id=doc_id,
        title=f"Title {doc_id}",
        repo=Repo.ENGINE,
        kind=kind,
        status=status,
        created=date(2025, 1, 1),
        substrate=substrate or [],
        implements=implements or [],
        related=related or [],
        superseded_by=superseded_by or [],
        layer=Layer.GOVERNANCE,
        owners=["@core"],
    )


def test_citation_problem_is_frozen_and_renders() -> None:
    p = CitationProblem(
        "maistro-engine#SPEC-001", "substrate", "maistro-engine#ADR-001", "not accepted"
    )
    assert p.render() == "maistro-engine#SPEC-001.substrate -> maistro-engine#ADR-001: not accepted"
    with pytest.raises(FrozenInstanceError):
        p.reason = "changed"  # type: ignore[misc]


def test_check_citations_active_vs_inactive_sources_and_targets() -> None:
    active_ok = _fm("ADR-001", Status.ACCEPTED)
    impl_ok = _fm("SPEC-002", Status.IMPLEMENTED, kind=Kind.SPEC)
    proposed = _fm("ADR-003", Status.PROPOSED)
    wont_impl = _fm("ADR-004", Status.WILL_NOT_IMPLEMENT)  # lexicographically > "Superseded"

    # Active source citing active, missing (ignored — linker's job), proposed (< Superseded), and WNI (> Superseded)
    spec = _fm(
        "SPEC-010",
        Status.ACCEPTED,
        kind=Kind.SPEC,
        substrate=[
            "maistro-engine#ADR-001",
            "maistro-engine#ADR-999",
            "maistro-engine#ADR-003",
        ],
        implements=[
            "maistro-engine#SPEC-002",
            "maistro-engine#ADR-004",
        ],
        related=["maistro-engine#ADR-003"],
    )
    # Inactive source citing proposed is NOT checked
    draft_spec = _fm(
        "SPEC-011",
        Status.PROPOSED,
        kind=Kind.SPEC,
        substrate=["maistro-engine#ADR-003"],
    )

    problems = check_citations([active_ok, impl_ok, proposed, wont_impl, spec, draft_spec])
    assert [(p.source, p.field_name, p.target) for p in problems] == [
        ("maistro-engine#SPEC-010", "substrate", "maistro-engine#ADR-003"),
        ("maistro-engine#SPEC-010", "implements", "maistro-engine#ADR-004"),
    ]
    assert "is Proposed and cannot govern an active document" in problems[0].reason
    assert "is Will Not Implement and cannot govern an active document" in problems[1].reason


def test_supersession_chain_single_active_replacement() -> None:
    new_adr = _fm("ADR-002", Status.ACCEPTED)
    old_adr = _fm("ADR-001", Status.SUPERSEDED, superseded_by=["maistro-engine#ADR-002"])
    spec = _fm("SPEC-001", Status.IMPLEMENTED, kind=Kind.SPEC, substrate=["maistro-engine#ADR-001"])

    problems = check_citations([old_adr, new_adr, spec])
    assert len(problems) == 1
    assert "is Superseded by maistro-engine#ADR-002" in problems[0].reason


def test_supersession_chain_edge_cases() -> None:
    # 1) No successor
    dangling = _fm("ADR-010", Status.SUPERSEDED)
    # 2) Cycle (A -> B -> A)
    cyc_a = _fm("ADR-011", Status.SUPERSEDED, superseded_by=["maistro-engine#ADR-012"])
    cyc_b = _fm("ADR-012", Status.SUPERSEDED, superseded_by=["maistro-engine#ADR-011"])
    # 3) Missing successor followed by non-active successor (< "Superseded" and > "Superseded") — tests continue vs break
    prop = _fm("ADR-013", Status.PROPOSED)
    wni = _fm("ADR-014", Status.WILL_NOT_IMPLEMENT)
    mixed = _fm(
        "ADR-015",
        Status.SUPERSEDED,
        superseded_by=[
            "maistro-engine#ADR-998",
            "maistro-engine#ADR-013",
            "maistro-engine#ADR-014",
        ],
    )
    # 4) Contradictory multiple active replacements (len(authorities) == 2 > 1)
    act_a = _fm("ADR-020", Status.ACCEPTED)
    act_b = _fm("ADR-021", Status.IMPLEMENTED)
    split = _fm(
        "ADR-022",
        Status.SUPERSEDED,
        superseded_by=["maistro-engine#ADR-020", "maistro-engine#ADR-021"],
    )
    # 5) Converging diamond (two paths to same active authority -> single replacement)
    mid_1 = _fm("ADR-031", Status.SUPERSEDED, superseded_by=["maistro-engine#ADR-020"])
    mid_2 = _fm("ADR-032", Status.SUPERSEDED, superseded_by=["maistro-engine#ADR-020"])
    diamond = _fm(
        "ADR-030",
        Status.SUPERSEDED,
        superseded_by=["maistro-engine#ADR-031", "maistro-engine#ADR-032"],
    )

    fms = [dangling, cyc_a, cyc_b, prop, wni, mixed, act_a, act_b, split, mid_1, mid_2, diamond]
    refs = [
        ("matrix", "substrate", "maistro-engine#ADR-010"),
        ("matrix", "substrate", "maistro-engine#ADR-011"),
        ("matrix", "substrate", "maistro-engine#ADR-015"),
        ("matrix", "substrate", "maistro-engine#ADR-022"),
        ("matrix", "substrate", "maistro-engine#ADR-030"),
    ]
    problems = check_governing_references(refs, fms)
    by_target = {p.target: p.reason for p in problems}
    assert "names no replacement" in by_target["maistro-engine#ADR-010"]
    assert "cycles at maistro-engine#ADR-011" in by_target["maistro-engine#ADR-011"]
    assert "does not exist" in by_target["maistro-engine#ADR-015"]
    assert (
        "chain ends at maistro-engine#ADR-013, which is Proposed"
        in by_target["maistro-engine#ADR-015"]
    )
    assert (
        "chain ends at maistro-engine#ADR-014, which is Will Not Implement"
        in by_target["maistro-engine#ADR-015"]
    )
    assert "more than one active replacement" in by_target["maistro-engine#ADR-022"]
    assert "is Superseded by maistro-engine#ADR-020" in by_target["maistro-engine#ADR-030"]

    # Cache hit short-circuits directly (kills L90 AddNot)
    sentinel_auth = {"maistro-engine#ADR-999": act_a}
    cache = {"maistro-engine#ADR-010": (sentinel_auth, ("cached-problem",))}
    got_auth, got_probs = _walk_replacement(dangling, (), {}, cache)
    assert got_auth == sentinel_auth
    assert got_probs == ("cached-problem",)

    # Fail-closed fallback when _walk_replacement returns empty authorities & empty problems (L150/L154)
    empty_cache_fm = _fm("ADR-040", Status.SUPERSEDED)
    replacement, err = _replacement_chain(
        empty_cache_fm, {"maistro-engine#ADR-040": empty_cache_fm}
    )
    assert replacement is None and err is not None


def test_replacement_chain_empty_walk_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    fm = _fm("ADR-050", Status.SUPERSEDED)
    monkeypatch.setattr("maistro_registry.citations._walk_replacement", lambda *_a, **_k: ({}, ()))
    rep, err = _replacement_chain(fm, {})
    assert rep is None
    assert err == "maistro-engine#ADR-050 has no active replacement"


def test_citation_baseline_frozen_of_and_partition() -> None:
    p1 = CitationProblem("S1", "substrate", "T1", "r1")
    p2 = CitationProblem("S2", "substrate", "T2", "r2")
    p3 = CitationProblem("S3", "implements", "T3", "r3")

    baseline = CitationBaseline.of([p1, p2])
    assert baseline.entries == frozenset({"S1.substrate -> T1", "S2.substrate -> T2"})
    with pytest.raises(FrozenInstanceError):
        baseline.entries = frozenset()  # type: ignore[misc]

    # p1 persists, p2 is fixed (stale), p3 is newly introduced (unbaselined)
    new, stale = baseline.partition([p1, p3])
    assert new == [p3]
    assert stale == ["S2.substrate -> T2"]
