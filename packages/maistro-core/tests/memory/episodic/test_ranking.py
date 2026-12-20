"""Tests for hybrid BM25 + vector retrieval ranking (SPEC-243 / ADR-080 part D)."""

from __future__ import annotations

from typing import Any, cast

import pytest

from maistro.memory.episodic.ranking import keyword_overlap, no_vector, rank, score
from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryTier


def _mem(memory_id: str, weight: float, content: str = "content") -> EpisodicMemory:
    return EpisodicMemory(
        memory_id=memory_id,
        tier=MemoryTier.OBSERVATION,
        weight=weight,
        content=content,
        scope=MemoryScope.AGENT,
        agent_id="agent-1",
    )


def test_keyword_overlap_handles_empty_and_partial_matches() -> None:
    assert keyword_overlap("", _mem("m1", 1.0, "alpha beta")) == 0.0
    assert keyword_overlap("   ", _mem("m1", 1.0, "alpha beta")) == 0.0
    assert keyword_overlap("alpha beta", _mem("m1", 1.0, "")) == 0.0
    assert keyword_overlap("alpha beta", _mem("m1", 1.0, "   ")) == 0.0

    # 2 of 4 distinct query words match -> exact 0.5 (distinct from +, -, *, //, %, |, ^, <<, >>)
    mem = _mem("m1", 1.0, "Beta alpha extra1 extra2 extra3")
    assert keyword_overlap("alpha beta gamma delta", mem) == pytest.approx(0.5)
    # 1 of 3 matches -> 1/3 (kills //, *, -, +, |, ^, etc.)
    assert keyword_overlap("alpha beta gamma", _mem("m2", 1.0, "gamma zeta")) == pytest.approx(
        1.0 / 3.0
    )


def test_no_vector_returns_exact_zero() -> None:
    assert no_vector("anything", _mem("m1", 1.0)) == 0.0


def test_score_is_sum_of_lexical_and_vector_times_weight() -> None:
    mem = _mem("m1", weight=0.5)

    result = score("q", mem, lexical_fn=lambda q, m: 0.4, vector_fn=lambda q, m: 0.2)

    assert result == (0.4 + 0.2) * 0.5
    # Default lexical/vector functions work together
    assert score("alpha beta", _mem("m2", weight=0.8, content="alpha")) == pytest.approx(0.4)
    # Keyword-only lexical_fn/vector_fn kills *, -> /,
    with pytest.raises(TypeError):
        cast(Any, score)("q", mem, keyword_overlap)


def test_score_is_zero_for_zero_weight_regardless_of_relevance() -> None:
    mem = _mem("m1", weight=0.0)

    result = score("q", mem, lexical_fn=lambda q, m: 1.0, vector_fn=lambda q, m: 1.0)

    assert result == 0.0


def test_rank_sorts_descending_and_truncates_to_k() -> None:
    memories = [_mem("low", weight=0.1), _mem("high", weight=0.9), _mem("mid", weight=0.5)]

    ranked = rank(
        "q",
        memories,
        k=2,
        lexical_fn=lambda q, m: 0.5,
        vector_fn=lambda q, m: 0.0,
    )

    assert [m.memory_id for m in ranked] == ["high", "mid"]


def test_rank_drops_scores_at_or_below_min_score_and_enforces_keyword_only() -> None:
    zero = _mem("zero", weight=1.0)
    negative = _mem("neg", weight=1.0)
    positive = _mem("pos", weight=1.0)

    scores = {"zero": 0.0, "neg": -0.5, "pos": 0.25}
    ranked = rank(
        "q",
        [zero, negative, positive],
        k=5,
        lexical_fn=lambda q, m: scores[m.memory_id],
        vector_fn=lambda q, m: 0.0,
    )
    assert [m.memory_id for m in ranked] == ["pos"]

    # Explicit min_score boundary drops exact equality
    at_bound = rank(
        "q",
        [positive],
        k=5,
        lexical_fn=lambda q, m: 0.25,
        vector_fn=lambda q, m: 0.0,
        min_score=0.25,
    )
    assert at_bound == []

    # Keyword-only k kills *, -> /,
    with pytest.raises(TypeError):
        cast(Any, rank)("q", [positive], 2)


def test_wisdom_tier_outranks_observation_tier_at_equal_relevance() -> None:
    wisdom = _mem("wisdom", weight=0.9)
    observation = _mem("observation", weight=0.3)

    ranked = rank(
        "q",
        [observation, wisdom],
        k=2,
        lexical_fn=lambda q, m: 0.5,
        vector_fn=lambda q, m: 0.5,
    )

    assert ranked[0].memory_id == "wisdom"
