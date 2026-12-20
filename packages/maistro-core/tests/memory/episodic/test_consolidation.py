"""Tests for memory consolidation (SPEC-241 / ADR-080 part B)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

import maistro.memory.episodic.consolidation as consolidation_mod
from maistro.memory.episodic.consolidation import (
    BatchReport,
    ConsolidationResult,
    ContradictionFlag,
    MergeProposal,
    _weighted_merge_weight,
    apply_contradiction,
    apply_merge,
    consolidate,
    consolidate_pair,
    run_batch,
)
from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryTier


def _mem(memory_id: str, content: str, weight: float = 0.3) -> EpisodicMemory:
    return EpisodicMemory(
        memory_id=memory_id,
        tier=MemoryTier.OBSERVATION,
        weight=weight,
        content=content,
        scope=MemoryScope.AGENT,
        agent_id="agent-1",
    )


def test_consolidate_merges_pairs_above_similarity_threshold() -> None:
    a = _mem("a", "the sky is blue", weight=0.4)
    b = _mem("b", "the sky is blue today", weight=0.6)

    result = consolidate(
        [a, b],
        similarity_fn=lambda x, y: 0.9,
        contradiction_fn=lambda x, y: False,
    )

    assert len(result.merges) == 1
    assert result.merges[0].primary.memory_id == "a"
    assert result.merges[0].absorbed[0].memory_id == "b"
    assert result.contradictions == []


def test_consolidate_flags_contradictions_instead_of_merging() -> None:
    a = _mem("a", "the sky is blue")
    b = _mem("b", "the sky is green")

    result = consolidate(
        [a, b],
        similarity_fn=lambda x, y: 0.95,
        contradiction_fn=lambda x, y: True,
    )

    assert result.merges == []
    assert len(result.contradictions) == 1
    assert result.contradictions[0].confidence_delta > 0


def test_consolidate_does_not_merge_or_flag_unrelated_memories() -> None:
    a = _mem("a", "the sky is blue")
    b = _mem("b", "the ocean is deep")

    result = consolidate(
        [a, b],
        similarity_fn=lambda x, y: 0.1,
        contradiction_fn=lambda x, y: False,
    )

    assert result.merges == []
    assert result.contradictions == []


def test_apply_merge_marks_absorbed_deleted_never_purged() -> None:
    a = _mem("a", "x", weight=0.4)
    b = _mem("b", "x", weight=0.6)

    result = consolidate(
        [a, b], similarity_fn=lambda x, y: 1.0, contradiction_fn=lambda x, y: False
    )
    primary, absorbed = apply_merge(result.merges[0])

    assert primary.memory_id == "a"
    assert primary.weight == result.merges[0].merged_weight
    assert absorbed[0].memory_id == "b"
    assert absorbed[0].deleted is True


def test_apply_contradiction_lowers_both_sides_and_flags_for_review() -> None:
    a = _mem("a", "x", weight=0.5)
    b = _mem("b", "y", weight=0.5)

    result = consolidate([a, b], similarity_fn=lambda x, y: 0.0, contradiction_fn=lambda x, y: True)
    new_a, new_b = apply_contradiction(result.contradictions[0])

    assert new_a.weight < a.weight
    assert new_b.weight < b.weight
    assert new_a.flagged_for_review is True
    assert new_b.flagged_for_review is True


def test_consolidate_pair_runs_immediate_trigger_for_single_pair() -> None:
    new_memory = _mem("new", "the sky is blue")
    existing = _mem("existing", "the sky is green")

    result = consolidate_pair(
        new_memory,
        existing,
        similarity_fn=lambda x, y: 0.0,
        contradiction_fn=lambda x, y: True,
    )

    assert len(result.contradictions) == 1


def test_run_batch_reports_merged_and_flagged_counts_and_applies_writes() -> None:
    a = _mem("a", "x", weight=0.4)
    b = _mem("b", "x", weight=0.6)
    c = _mem("c", "contradicts a")
    d = _mem("d", "contradicts b")

    applied_merges = []
    applied_contradictions = []

    def similarity_fn(x: EpisodicMemory, y: EpisodicMemory) -> float:
        return 1.0 if {x.memory_id, y.memory_id} == {"a", "b"} else 0.0

    def contradiction_fn(x: EpisodicMemory, y: EpisodicMemory) -> bool:
        return {x.memory_id, y.memory_id} == {"c", "d"}

    report = run_batch(
        [a, b, c, d],
        similarity_fn=similarity_fn,
        contradiction_fn=contradiction_fn,
        apply_store_merge=applied_merges.append,
        apply_store_contradiction=applied_contradictions.append,
    )

    assert report.merged == 1
    assert report.flagged == 1
    assert len(applied_merges) == 1
    assert len(applied_contradictions) == 1


def test_consolidation_dataclasses_are_frozen() -> None:
    a = _mem("a", "alpha", weight=0.4)
    b = _mem("b", "beta", weight=0.6)
    merge = MergeProposal(primary=a, absorbed=[b], merged_weight=0.52)
    flag = ContradictionFlag(a=a, b=b, confidence_delta=0.2)
    res = ConsolidationResult(merges=[merge], contradictions=[flag])
    report = BatchReport(merged=1, flagged=1)

    with pytest.raises(FrozenInstanceError):
        merge.merged_weight = 0.0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        flag.confidence_delta = 0.0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        res.merges = []  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        report.merged = 0  # type: ignore[misc]


def test_weighted_merge_weight_formula_and_zero_boundaries() -> None:
    # Zero total weight returns exact 0.0 (not 1.0 or -1.0).
    assert _weighted_merge_weight([_mem("a", "x", 0.0), _mem("b", "y", 0.0)]) == 0.0
    # Total weight == 1.0 does not take the zero branch: (0.04 + 0.64) / 1.0 = 0.68.
    assert _weighted_merge_weight([_mem("a", "x", 0.2), _mem("b", "y", 0.8)]) == pytest.approx(0.68)
    # Non-unit total weight separates all arithmetic operators: (0.09 + 0.81) / 1.2 = 0.75.
    assert _weighted_merge_weight([_mem("a", "x", 0.3), _mem("b", "y", 0.9)]) == pytest.approx(0.75)
    # Negative total weight still computes the ratio rather than taking the zero branch.
    assert _weighted_merge_weight([_mem("a", "x", -0.2), _mem("b", "y", -0.6)]) == pytest.approx(
        -0.5
    )


def test_consolidate_inner_loop_continues_past_absorbed_and_contradictions_and_exact_threshold() -> (
    None
):
    a = _mem("a", "a", weight=0.4)
    b = _mem("b", "b", weight=0.5)
    c = _mem("c", "c", weight=0.6)
    d = _mem("d", "d", weight=0.7)

    # (a, b) contradicts -> inner loop must continue to (a, c) which merges c at exact 0.85 threshold.
    # Then outer i=1 (b) sees c in absorbed_ids -> inner loop must continue to (b, d) and merge d.
    def sim(x: EpisodicMemory, y: EpisodicMemory) -> float:
        pair = (x.memory_id, y.memory_id)
        if pair in {("a", "c"), ("b", "d")}:
            return 0.85
        return 0.0

    def contra(x: EpisodicMemory, y: EpisodicMemory) -> bool:
        return (x.memory_id, y.memory_id) == ("a", "b")

    res = consolidate(
        memories=[a, b, c, d],
        similarity_fn=sim,
        contradiction_fn=contra,
    )
    assert [(f.a.memory_id, f.b.memory_id) for f in res.contradictions] == [("a", "b")]
    assert [(m.primary.memory_id, m.absorbed[0].memory_id) for m in res.merges] == [
        ("a", "c"),
        ("b", "d"),
    ]


def test_apply_contradiction_exact_subtraction_and_zero_floor() -> None:
    # Exact subtraction separates `-` from `*` and `%`.
    flag = ContradictionFlag(
        a=_mem("a", "x", weight=0.7),
        b=_mem("b", "y", weight=0.8),
        confidence_delta=0.25,
    )
    new_a, new_b = apply_contradiction(flag)
    assert new_a.weight == pytest.approx(0.45)
    assert new_b.weight == pytest.approx(0.55)

    # Clamps to 0.0 (not -1.0) when delta exceeds weight.
    low_flag = ContradictionFlag(
        a=_mem("a", "x", weight=0.05),
        b=_mem("b", "y", weight=0.05),
        confidence_delta=0.5,
    )
    clamped_a, clamped_b = apply_contradiction(low_flag)
    assert clamped_a.weight == 0.0
    assert clamped_b.weight == 0.0


def test_keyword_only_signatures_accept_named_primary_and_reject_positional_callbacks() -> None:
    a = _mem("a", "x", weight=0.5)
    b = _mem("b", "y", weight=0.5)
    sim = lambda x, y: 0.0  # noqa: E731
    contra = lambda x, y: False  # noqa: E731

    # Passing leading params by keyword kills `*,` -> `/,` (positional-only).
    assert consolidate(memories=[a, b], similarity_fn=sim, contradiction_fn=contra).merges == []
    assert (
        consolidate_pair(
            new_memory=a, existing=b, similarity_fn=sim, contradiction_fn=contra
        ).merges
        == []
    )
    assert (
        run_batch(
            memories=[a, b],
            similarity_fn=sim,
            contradiction_fn=contra,
            apply_store_merge=lambda _: None,
            apply_store_contradiction=lambda _: None,
        ).merged
        == 0
    )

    with pytest.raises(TypeError):
        consolidate([a, b], sim, contra)  # type: ignore[misc]
    with pytest.raises(TypeError):
        consolidate_pair(a, b, sim, contra)  # type: ignore[misc]
    with pytest.raises(TypeError):
        run_batch([a, b], sim, contra, lambda _: None, lambda _: None)  # type: ignore[misc]

    assert consolidation_mod.SIMILARITY_MERGE_THRESHOLD == 0.85
