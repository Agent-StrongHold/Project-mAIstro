"""Relevance-gated recall from the user model (#1047).

Authorized access does not imply context injection: these tests pin the
structural zero (a fact with no task/persona/Workspace link scores exactly
0.0 and is never injected), the hard gates (review state, expiry,
non-reusability, sensitivity cap, confidence floor), and the fact that
Persona shapes ranking without ever changing whose facts a query can see.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryTier
from maistro.memory.user_model import (
    EvidenceRef,
    FactSensitivity,
    FactState,
    InMemoryUserModelStore,
    RecallQuery,
    ScoredFact,
    UserModelFact,
    promote_evidence,
    recall,
    score_fact,
)
from maistro.memory.user_model.retrieval import (
    _MIN_TERM_LEN,
    _RECENCY_HALF_LIFE_DAYS,
    _SENSITIVITY_RANK,
    _recency,
    _surfaceable,
    _temporally_valid,
    _terms,
)
from maistro.security.sentinel.audit import InMemoryAuditLog

_NOW = datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)


def _memory(user_id: str, content: str, **kw: object) -> EpisodicMemory:
    fields: dict[str, object] = {
        "tier": MemoryTier.OPINION,
        "content": content,
        "user_id": user_id,
        "agent_id": "agent-1",
        "scope": MemoryScope.AGENT,
        "project_id": "proj-a",
        "run_id": "run-1",
    }
    fields.update(kw)
    return EpisodicMemory(**fields)  # type: ignore[arg-type]


async def _store_with(user: str, statement: str, **promote_kw: object) -> InMemoryUserModelStore:
    store = InMemoryUserModelStore()
    await promote_evidence(
        _memory(user, statement),
        acting_user_id=user,
        store=store,
        audit_log=InMemoryAuditLog(),
        **promote_kw,
    )
    return store


def _query(owner: str, task: str = "", **kw: object) -> RecallQuery:
    return RecallQuery(owner_user_id=owner, task_text=task, now=_NOW, **kw)  # type: ignore[arg-type]


async def test_task_relevant_fact_is_recalled_and_ranked_first() -> None:
    store = await _store_with("alice", "owns a Canon 7D camera body")

    scored = await recall(store, _query("alice", "set up tethered capture for my camera"))

    assert [item.fact.statement for item in scored] == ["owns a Canon 7D camera body"]
    assert scored[0].score > 0.0


async def test_unrelated_task_scores_structural_zero_and_is_not_injected() -> None:
    """The #1047 non-injection criterion, pinned as an exact structural zero.

    No overlap term, persona term or Workspace affinity exists, so no
    confidence or recency value can push the fact through: an unrelated task
    receives nothing without any tuning.
    """
    store = await _store_with("alice", "owns a Canon 7D camera body")
    fact = (await store.list_for_user("alice"))[0]

    unrelated = _query("alice", "refactor the payment parser module")
    assert score_fact(fact, unrelated) == 0.0
    assert await recall(store, unrelated) == []

    # The zero is structural, not tuned: a maximal-confidence twin of the
    # fact with the same observation stamps still scores zero for the
    # unrelated task.
    confident = UserModelFact(
        lineage_id=fact.lineage_id,
        revision=2,
        supersedes=fact.fact_id,
        owner_user_id="alice",
        kind=fact.kind,
        statement=fact.statement,
        confidence=1.0,
        first_observed=fact.first_observed,
        last_observed=fact.last_observed,
        last_reinforced=fact.last_reinforced,
    )
    assert score_fact(confident, unrelated) == 0.0


async def test_persona_hints_lift_relevant_facts_without_task_overlap() -> None:
    """A photography Persona surfaces camera facts the task text alone missed."""
    store = await _store_with(
        "alice", "owns a Canon 7D camera body", persona_hints=("photography", "camera gear")
    )
    fact = (await store.list_for_user("alice"))[0]

    blogger = _query(
        "alice",
        "draft the restaurant review",
        persona_hints=("photography", "camera", "lenses"),
    )
    assert score_fact(fact, blogger) > 0.0
    general = _query("alice", "draft the restaurant review")
    assert score_fact(fact, general) == 0.0


async def test_expired_fact_is_not_recalled() -> None:
    store = InMemoryUserModelStore()
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-expired",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="status",
            statement="lives in Austin",
            valid_from=_NOW - timedelta(days=400),
            valid_until=_NOW - timedelta(days=30),
        )
    )

    assert await recall(store, _query("alice", "austin weather today")) == []

    # Inside its window the same kind of fact recalls: expiry, not the
    # statement, kept the first one out.
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-live",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="status",
            statement="currently lives in Austin",
            valid_until=_NOW + timedelta(days=30),
        )
    )
    recalled = await recall(store, _query("alice", "austin"))
    assert [item.fact.lineage_id for item in recalled] == ["lin-live"]


async def test_sensitive_facts_need_an_explicit_surface_opt_in() -> None:
    store = InMemoryUserModelStore()
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-health",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="health",
            statement="takes metformin daily",
            sensitivity=FactSensitivity.SENSITIVE,
        )
    )

    assert await recall(store, _query("alice", "metformin prescription refill")) == []
    opted_in = _query(
        "alice", "metformin prescription refill", max_sensitivity=FactSensitivity.SENSITIVE
    )
    assert len(await recall(store, opted_in)) == 1


async def test_owner_marked_private_facts_are_never_surfaced() -> None:
    from maistro.memory.user_model.service import UserModelService

    store = await _store_with("alice", "owns a Canon 7D camera body")
    service = UserModelService(store=store, audit_log=InMemoryAuditLog())
    lineage = (await store.list_for_user("alice"))[0].lineage_id

    await service.mark_not_reusable(
        lineage, acting_user_id="alice", reason="keep this out of task context"
    )

    assert await recall(store, _query("alice", "which camera should I take")) == []
    # The fact is kept, not deleted: the owner still sees it in their model.
    kept = (await service.facts("alice"))[0]
    assert kept.statement == "owns a Canon 7D camera body"
    assert kept.reusable is False


async def test_confidence_floor_gates_low_confidence_facts() -> None:
    store = InMemoryUserModelStore()
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-weak",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="preference",
            statement="prefers dark mode terminals",
            confidence=0.2,
        )
    )

    assert (
        await recall(store, _query("alice", "dark mode terminal setup", min_confidence=0.5)) == []
    )
    assert (
        len(await recall(store, _query("alice", "dark mode terminal setup", min_confidence=0.1)))
        == 1
    )


async def test_reinforced_fact_outranks_an_unreinforced_twin() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    # Two independent observations of the same fact: the lineage is
    # reinforced, raising both its confidence and its recency stamp.
    await promote_evidence(
        _memory("alice", "owns a Canon 7D camera", run_id="run-1"),
        acting_user_id="alice",
        store=store,
        audit_log=audit,
    )
    fresh = await promote_evidence(
        _memory("alice", "owns a Canon 7D camera", run_id="run-2"),
        acting_user_id="alice",
        store=store,
        audit_log=audit,
    )
    assert fresh.revision == 2 and fresh.confidence > 0.5
    stale = UserModelFact(
        lineage_id="lin-stale",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="possession",
        statement="has a Canon 7D camera",
        confidence=0.5,
        first_observed=_NOW - timedelta(days=120),
        last_observed=_NOW - timedelta(days=120),
        last_reinforced=_NOW - timedelta(days=120),
    )
    await store.append_revision(stale)

    scored = await recall(store, _query("alice", "canon camera"))
    assert [item.fact.lineage_id for item in scored] == [fresh.lineage_id, "lin-stale"]
    assert scored[0].score > scored[1].score


@pytest.mark.parametrize("owner,task", [("bob", "which camera should I take"), ("alice", "")])
async def test_recall_never_crosses_owners(owner: str, task: str) -> None:
    """Persona/task affinity cannot widen authorization to another owner."""
    store = await _store_with("alice", "owns a Canon 7D camera body")

    assert await recall(store, _query(owner, task)) == []
    assert await recall(store, _query("BOB", "owns a Canon 7D camera body")) == []


def test_a_query_without_owner_clock_or_calibrated_confidence_is_refused() -> None:
    """A query no scorer could answer is a constructor error, not a silent 0.0.

    A blank owner would widen recall to every principal; a naive ``now``
    would shift every temporal-validity window by the local offset; an
    out-of-range confidence floor would gate nothing or everything.
    """
    with pytest.raises(ValueError, match="owner_user_id"):
        RecallQuery(owner_user_id="   ", now=_NOW)
    naive = datetime(2026, 10, 4, 12, 0, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        RecallQuery(owner_user_id="alice", now=naive)
    with pytest.raises(ValueError, match="min_confidence"):
        RecallQuery(owner_user_id="alice", now=_NOW, min_confidence=1.5)
    with pytest.raises(ValueError, match="min_confidence"):
        RecallQuery(owner_user_id="alice", now=_NOW, min_confidence=-0.1)


async def test_a_fact_that_is_not_yet_valid_is_not_surfaced() -> None:
    """Temporal validity has a lower bound too: ``valid_from`` in the future.

    The expiry tests above pin the upper bound; without this arc a fact
    scheduled to become true next month would be recalled today.
    """
    store = InMemoryUserModelStore()
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-future",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="status",
            statement="relocates to Lisbon in November",
            valid_from=_NOW + timedelta(days=30),
        )
    )

    assert await recall(store, _query("alice", "where should I stay in lisbon")) == []
    opened = RecallQuery(
        owner_user_id="alice",
        task_text="where should I stay in lisbon",
        now=_NOW + timedelta(days=31),
    )
    assert [item.fact.lineage_id for item in await recall(store, opened)] == ["lin-future"]


async def test_under_review_facts_are_not_surfaced() -> None:
    """UNDER_REVIEW means the model is contradicting itself: not asserted."""
    store = InMemoryUserModelStore()
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-review",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="possession",
            statement="drives a manual transmission car",
            state=FactState.UNDER_REVIEW,
        )
    )

    assert await recall(store, _query("alice", "rent or drive a car in the city")) == []


async def test_exclude_kinds_remove_matching_facts_from_recall() -> None:
    """Negative evidence: "do not surface possessions here" is honoured.

    The same fact is recalled without the exclusion, so the kind filter —
    not a scoring accident — is what kept it out.
    """
    store = InMemoryUserModelStore()
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-gear",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="possession",
            statement="owns a Canon 7D camera body",
        )
    )
    query = _query("alice", "which camera should I take")

    assert len(await recall(store, query)) == 1
    excluded = _query("alice", "which camera should I take", exclude_kinds=("possession",))
    assert await recall(store, excluded) == []


async def test_limit_caps_recall_without_changing_the_ranking() -> None:
    store = await _store_with("alice", "owns a Canon 7D camera body")
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-grip",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="possession",
            statement="owns a Canon 7D camera battery grip",
        )
    )
    query = _query("alice", "which camera body and grip")

    everything = await recall(store, query)
    assert len(everything) == 2
    capped = await recall(store, _query("alice", "which camera body and grip", limit=1))
    assert [item.fact.fact_id for item in capped] == [item.fact.fact_id for item in everything[:1]]


async def test_recall_order_is_deterministic() -> None:
    store = await _store_with("alice", "owns a Canon 7D camera body")
    await store.append_revision(
        UserModelFact(
            lineage_id="lin-lens",
            revision=1,
            supersedes=None,
            owner_user_id="alice",
            kind="possession",
            statement="owns a Canon 7D camera battery grip",
        )
    )

    first = await recall(store, _query("alice", "which camera body and grip"))
    second = await recall(store, _query("alice", "which camera body and grip"))
    assert len(first) == 2
    assert [item.fact.fact_id for item in first] == [item.fact.fact_id for item in second]
    assert [item.score for item in first] == [item.score for item in second]


def test_user_model_retrieval_mutation_contracts() -> None:
    """Exact contracts for constants, term folding, recency math, validity gates, and scoring formula."""
    assert _RECENCY_HALF_LIFE_DAYS == 30.0
    assert _MIN_TERM_LEN == 3
    assert _SENSITIVITY_RANK == {
        FactSensitivity.NORMAL: 0,
        FactSensitivity.PERSONAL: 1,
        FactSensitivity.SENSITIVE: 2,
    }

    # Frozen dataclasses + exact min_confidence == 1.0 boundary
    q_max = RecallQuery(owner_user_id="alice", now=_NOW, min_confidence=1.0)
    with pytest.raises(FrozenInstanceError):
        q_max.owner_user_id = "bob"  # type: ignore[misc]

    t0 = _NOW - timedelta(days=90)
    base_fact = UserModelFact(
        lineage_id="lin-m",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha beta shared books",
        persona_hints=("shared", "gamma", "delta"),
        confidence=0.8,
        sensitivity=FactSensitivity.NORMAL,
        first_observed=t0,
        last_observed=_NOW - timedelta(days=15),
        last_reinforced=_NOW - timedelta(days=15),
        evidence=(
            EvidenceRef(
                memory_id="m1",
                workspace_id="ws-b",
                project_id="p1",
                run_id="r1",
            ),
        ),
    )
    sf = ScoredFact(fact=base_fact, score=1.0)
    with pytest.raises(FrozenInstanceError):
        sf.score = 2.0  # type: ignore[misc]

    # _terms exact boundaries: len < 3 dropped, stopwords dropped, len == 3 kept, plural folding >= 5 not ending in ss
    assert _terms("ab the cat") == frozenset({"cat"})
    assert _terms("lens") == frozenset({"lens"})
    assert _terms("books") == frozenset({"books", "book"})
    assert _terms("classes") == frozenset({"classes", "classe"})
    assert _terms("brass") == frozenset({"brass"})
    assert _terms("apple") == frozenset({"apple"})

    # _recency: future timestamp clamps to 0.0 days -> 1.0; non-integer 36h and > 30d half-lives
    future_fact = UserModelFact(
        lineage_id="lin-f",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha",
        first_observed=t0,
        last_observed=_NOW,
        last_reinforced=_NOW + timedelta(days=5),
    )
    assert _recency(future_fact, _NOW) == 1.0

    fact_36h = UserModelFact(
        lineage_id="lin-36h",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha",
        first_observed=t0,
        last_observed=_NOW - timedelta(hours=36),
        last_reinforced=_NOW - timedelta(hours=36),
    )
    assert _recency(fact_36h, _NOW) == pytest.approx(0.5 ** (1.5 / 30.0), rel=1e-9)

    fact_45d = UserModelFact(
        lineage_id="lin-45d",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha",
        first_observed=t0,
        last_observed=_NOW - timedelta(days=45),
        last_reinforced=_NOW - timedelta(days=45),
    )
    assert _recency(fact_45d, _NOW) == pytest.approx(0.5 ** (45.0 / 30.0), rel=1e-9)

    # _temporally_valid & _surfaceable exact boundaries
    bounded_fact = UserModelFact(
        lineage_id="lin-b",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha",
        confidence=0.5,
        sensitivity=FactSensitivity.NORMAL,
        first_observed=t0,
        last_observed=_NOW,
        last_reinforced=_NOW,
        valid_from=_NOW,
        valid_until=_NOW + timedelta(hours=1),
    )
    assert _temporally_valid(bounded_fact, _NOW) is True
    assert _temporally_valid(bounded_fact, _NOW + timedelta(hours=1)) is False
    assert (
        _surfaceable(
            bounded_fact,
            RecallQuery(
                owner_user_id="alice",
                now=_NOW,
                min_confidence=0.5,
                max_sensitivity=FactSensitivity.PERSONAL,
            ),
        )
        is True
    )

    # Unsurfaceable fact returns exact 0.0 (not -1.0)
    inactive = UserModelFact(
        lineage_id="lin-i",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha",
        first_observed=t0,
        last_observed=_NOW,
        last_reinforced=_NOW,
        state=FactState.SUPERSEDED,
    )
    assert (
        score_fact(inactive, RecallQuery(owner_user_id="alice", task_text="alpha", now=_NOW)) == 0.0
    )

    # Exact score formula: task_overlap=2 (alpha, beta), persona_overlap=3 (shared in both, alpha in stmt only, gamma in hints only; 'other' unmatched), affinity=1
    ws_b = "".join(["ws", "-", "b"])
    q_exact = RecallQuery(
        owner_user_id="alice",
        task_text="alpha beta",
        persona_hints=("shared", "alpha", "gamma", "other"),
        workspace_id=ws_b,
        now=_NOW,
    )
    expected = (2.0 + 0.5 * 3.0 + 0.25 * 1.0) * 0.8 * (0.5 ** (15.0 / 30.0))
    assert score_fact(base_fact, q_exact) == pytest.approx(expected, rel=1e-9)

    # Workspace affinity boundaries: empty workspace_id, workspace_id < evidence, workspace_id > evidence
    empty_ev_fact = UserModelFact(
        lineage_id="lin-e",
        revision=1,
        supersedes=None,
        owner_user_id="alice",
        kind="preference",
        statement="alpha",
        confidence=1.0,
        first_observed=t0,
        last_observed=_NOW,
        last_reinforced=_NOW,
        evidence=(EvidenceRef(memory_id="m0", workspace_id="", project_id="p1", run_id="r1"),),
    )
    assert score_fact(
        empty_ev_fact,
        RecallQuery(owner_user_id="alice", task_text="alpha", workspace_id="", now=_NOW),
    ) == pytest.approx(1.0, rel=1e-9)

    for ws_miss in ("ws-a", "ws-c"):
        q_miss = RecallQuery(
            owner_user_id="alice",
            task_text="alpha",
            workspace_id=ws_miss,
            now=_NOW,
        )
        assert score_fact(base_fact, q_miss) == pytest.approx(
            1.0 * 0.8 * (0.5 ** (15.0 / 30.0)), rel=1e-9
        )

    # Zero task_overlap + zero persona_overlap -> 0.0 even with matching workspace affinity
    assert (
        score_fact(
            base_fact,
            RecallQuery(owner_user_id="alice", task_text="zzz", workspace_id=ws_b, now=_NOW),
        )
        == 0.0
    )

    # Persona-only match (task_overlap=0, persona_overlap=1, affinity=0)
    assert score_fact(
        base_fact,
        RecallQuery(owner_user_id="alice", task_text="", persona_hints=("gamma",), now=_NOW),
    ) == pytest.approx(0.5 * 0.8 * (0.5 ** (15.0 / 30.0)), rel=1e-9)
