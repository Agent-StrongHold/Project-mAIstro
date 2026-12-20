"""The pass-through half of the durable hybrid store, and its merge bound (#188).

`DurableHybridLearningStore` wraps `PgLearningStore` so a scoped similarity read
composes with keyword search in one query. Most of `LearningStore` is not part
of that: it is forwarded verbatim, spelled out rather than routed through
`__getattr__` because the container type-checks against the protocol and a
dynamic forward satisfies the runtime while leaving mypy unable to see any of
it.

Spelled-out forwarding only helps if it is *correct*, and a hand-written
delegation is exactly the place a wrong argument order or a dropped keyword
hides — so each one is held to passing what it was given and returning what it
got back. The similarity path itself runs against a real PostgreSQL in
`tests/migrations/test_memory_embeddings.py`; these need no server.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from maistro.memory.exposure import Actor
from maistro.memory.learnings.durable_hybrid import DurableHybridLearningStore
from maistro.memory.learnings.lifecycle import StageTransition
from maistro.memory.vectors import EMBEDDING_DIMENSIONS
from maistro.types.memory import Learning, LearningStage


def _learning(learning_id: int, text: str = "do not do X") -> Learning:
    return Learning(id=learning_id, category="tool", learning=text, tool_name="bash")


class _Store:
    """Records every forwarded call, and answers with something identifiable."""

    def __init__(self, *, similar: list[Learning] | None = None) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self._similar = similar or []
        self.promoted: Learning | None = None

    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    async def store(self, learning: Learning) -> int:
        self._record("store", learning)
        return 7

    async def text_of(self, learning_id: int) -> str:
        self._record("text_of", learning_id)
        return "persisted text"

    async def set_embedding(self, learning_id: int, vector: list[float]) -> None:
        self._record("set_embedding", learning_id, vector)

    async def find_similar(self, vector: list[float], **kwargs: Any) -> list[Learning]:
        self._record("find_similar", vector, **kwargs)
        return list(self._similar)

    async def find_relevant(self, user_text: str, **kwargs: Any) -> list[Learning]:
        self._record("find_relevant", user_text, **kwargs)
        return [_learning(1), _learning(2), _learning(3)]

    async def mark_used(self, learning_ids: list[int]) -> None:
        self._record("mark_used", learning_ids)

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        self._record("mark_outcome", learning_ids, success, org_id=org_id)

    async def check_auto_promotions(
        self,
        threshold: int = 5,
        *,
        org_id: str = "",
        min_confidence: float = 0.5,
        actor: Actor = Actor.AGENT,
    ) -> list[Learning]:
        self._record(
            "check_auto_promotions",
            threshold,
            org_id=org_id,
            min_confidence=min_confidence,
            actor=actor,
        )
        return [_learning(11)]

    async def promote_learning(
        self,
        learning_id: int,
        *,
        org_id: str = "",
        validated_by: str = "",
        evaluator_version: str = "",
        validated_at: datetime | None = None,
        validation_run_ids: Sequence[str] = (),
        validation_content_hash: str = "",
        authority: Actor = Actor.AGENT,
    ) -> Learning | None:
        self._record(
            "promote_learning",
            learning_id,
            org_id=org_id,
            validated_by=validated_by,
            evaluator_version=evaluator_version,
            validated_at=validated_at,
            validation_run_ids=validation_run_ids,
            validation_content_hash=validation_content_hash,
            authority=authority,
        )
        return self.promoted

    async def get_promoted(
        self,
        task_type: str | None = None,
        *,
        org_id: str = "",
        team_id: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[Learning]:
        self._record(
            "get_promoted",
            task_type,
            org_id=org_id,
            team_id=team_id,
            user_id=user_id,
            agent_id=agent_id,
        )
        return [_learning(12)]

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Learning]:
        self._record("list_all", org_id, limit)
        return [_learning(13)]

    async def list_ineffective(self, min_uses: int) -> list[Learning]:
        self._record("list_ineffective", min_uses)
        return [_learning(14)]

    async def mark_anti_pattern(
        self, learning_id: int, confidence_floor: float, *, org_id: str = ""
    ) -> bool:
        self._record("mark_anti_pattern", learning_id, confidence_floor, org_id=org_id)
        return True

    async def advance_stage(
        self,
        learning_id: int,
        *,
        to_stage: LearningStage,
        actor: str,
        reason: str = "",
        org_id: str = "",
        authority: Actor = Actor.AGENT,
    ) -> Learning:
        self._record(
            "advance_stage",
            learning_id,
            to_stage=to_stage,
            actor=actor,
            reason=reason,
            org_id=org_id,
            authority=authority,
        )
        return _learning(14)

    async def stage_history(self, learning_id: int, *, org_id: str = "") -> list[StageTransition]:
        self._record("stage_history", learning_id, org_id=org_id)
        return [
            StageTransition(
                learning_id=learning_id,
                org_id=org_id,
                from_stage=LearningStage.VALIDATED,
                to_stage=LearningStage.REPERTOIRE,
                actor="curator",
            )
        ]


class _Embeddings:
    dimension = EMBEDDING_DIMENSIONS

    async def embed(self, text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:  # pragma: no cover - unused
        return [[0.0] * EMBEDDING_DIMENSIONS for _ in texts]


@pytest.fixture
def wrapped() -> tuple[DurableHybridLearningStore, _Store]:
    store = _Store()
    return DurableHybridLearningStore(store, _Embeddings()), store  # type: ignore[arg-type]


# --- the forwarded half ----------------------------------------------------


async def test_mark_used_forwards_the_ids_it_was_given(wrapped) -> None:
    hybrid, store = wrapped

    await hybrid.mark_used([4, 5])

    assert store.calls == [("mark_used", ([4, 5],), {})]


async def test_mark_outcome_forwards_the_org_it_was_scoped_to(wrapped) -> None:
    """`org_id` is keyword-only downstream, and dropping it here would widen a
    scoped write into an unscoped one."""
    hybrid, store = wrapped

    await hybrid.mark_outcome([4], success=False, org_id="org-1")

    assert store.calls == [("mark_outcome", ([4], False), {"org_id": "org-1"})]


async def test_check_auto_promotions_forwards_and_returns(wrapped) -> None:
    hybrid, store = wrapped

    promoted = await hybrid.check_auto_promotions(
        3, org_id="org-1", min_confidence=0.9, actor=Actor.SYSTEM
    )

    assert store.calls == [
        (
            "check_auto_promotions",
            (3,),
            {"org_id": "org-1", "min_confidence": 0.9, "actor": Actor.SYSTEM},
        )
    ]
    assert [item.id for item in promoted] == [11]


async def test_promote_learning_forwards_the_whole_validation_verdict(wrapped) -> None:
    """The Gauntlet's promotion seam (M4-B2): every verdict field arrives intact.

    A hand-written delegation that dropped or reordered a keyword would write a
    promoted learning whose provenance says nothing about the trials that earned
    it — exactly the failure the acceptance criteria forbid — so the wrapper is
    held to forwarding all seven arguments verbatim and returning what it got.
    """
    hybrid, store = wrapped
    validated_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    store.promoted = _learning(11)

    promoted = await hybrid.promote_learning(
        11,
        org_id="org-1",
        validated_by="independent-trials",
        evaluator_version="1.4.2",
        validated_at=validated_at,
        validation_run_ids=("run-eval-1", "run-eval-2"),
        validation_content_hash="deadbeef",
        authority=Actor.SYSTEM,
    )

    assert promoted is not None
    assert promoted.id == 11
    assert store.calls == [
        (
            "promote_learning",
            (11,),
            {
                "org_id": "org-1",
                "validated_by": "independent-trials",
                "evaluator_version": "1.4.2",
                "validated_at": validated_at,
                "validation_run_ids": ("run-eval-1", "run-eval-2"),
                "validation_content_hash": "deadbeef",
                "authority": Actor.SYSTEM,
            },
        )
    ]


async def test_get_promoted_forwards_and_returns(wrapped) -> None:
    hybrid, store = wrapped

    promoted = await hybrid.get_promoted("build", org_id="org-1")

    assert store.calls == [
        (
            "get_promoted",
            ("build",),
            {"org_id": "org-1", "team_id": None, "user_id": None, "agent_id": None},
        )
    ]
    assert [item.id for item in promoted] == [12]


async def test_list_all_forwards_positionally_and_returns(wrapped) -> None:
    """Downstream takes both positionally; a keyword here would be a TypeError
    the type checker cannot see through a dynamic forward."""
    hybrid, store = wrapped

    listed = await hybrid.list_all("org-1", 5)

    assert store.calls == [("list_all", ("org-1", 5), {})]
    assert [item.id for item in listed] == [13]


async def test_list_ineffective_forwards_the_threshold_and_returns(wrapped) -> None:
    """The #121 capture sweep's read goes to the durable twin it was handed,
    not to some in-memory side channel -- the twin is the store that survives
    the process, so it is the one whose ineffective rows answer."""
    hybrid, store = wrapped

    ineffective = await hybrid.list_ineffective(3)

    assert store.calls == [("list_ineffective", (3,), {})]
    assert [item.id for item in ineffective] == [14]


async def test_mark_anti_pattern_forwards_id_floor_and_org(wrapped) -> None:
    """`org_id` binds the reclassification: dropping it on the way through
    would let a guessed id from another scope be reclassified."""
    hybrid, store = wrapped

    assert await hybrid.mark_anti_pattern(9, 0.6, org_id="org-9") is True

    assert store.calls == [("mark_anti_pattern", (9, 0.6), {"org_id": "org-9"})]


async def test_advance_stage_forwards_the_whole_ladder_call(wrapped) -> None:
    """The ladder call is keyword-only downstream; dropping one of the six
    arguments here would silently move the wrong rung, lose the actor the
    audit ledger exists to record, or flatten the ADR-057 principal to the
    default instead of the caller's authority (#390)."""
    hybrid, store = wrapped

    advanced = await hybrid.advance_stage(
        9,
        to_stage=LearningStage.VALIDATED,
        actor="gauntlet-7",
        reason="passed",
        org_id="org-1",
        authority=Actor.SYSTEM,
    )

    assert store.calls == [
        (
            "advance_stage",
            (9,),
            {
                "to_stage": LearningStage.VALIDATED,
                "actor": "gauntlet-7",
                "reason": "passed",
                "org_id": "org-1",
                "authority": Actor.SYSTEM,
            },
        )
    ]
    assert advanced.id == 14


async def test_stage_history_forwards_the_org_it_was_scoped_to(wrapped) -> None:
    """The audit read scopes exactly like every other read (#117); a dropped
    org_id would let one tenant read another tenant's provenance."""
    hybrid, store = wrapped

    history = await hybrid.stage_history(9, org_id="org-1")

    assert store.calls == [("stage_history", (9,), {"org_id": "org-1"})]
    assert [row.to_stage for row in history] == [LearningStage.REPERTOIRE]


# --- the merge bound -------------------------------------------------------


async def test_the_merge_stops_at_max_results() -> None:
    """Similarity leads and keyword follows, but the caller's bound holds.

    Without the bound the merged list is "similarity results plus every keyword
    result", which is up to twice what the caller asked for -- and the callers
    are prompt builders with a context budget.
    """
    store = _Store(similar=[_learning(90), _learning(91)])
    hybrid = DurableHybridLearningStore(store, _Embeddings())  # type: ignore[arg-type]

    found = await hybrid.find_relevant("why did it fail", max_results=3)

    # Two from similarity, then the loop takes one keyword result and breaks.
    assert [item.id for item in found] == [90, 91, 1]


class _HybridSpyEmbed(_Embeddings):
    def __init__(self, embedded_texts: list[str], *, boom: bool = False) -> None:
        self._embedded_texts = embedded_texts
        self._boom = boom

    async def embed(self, text: str) -> list[float]:
        if self._boom:
            raise RuntimeError("embed down")
        self._embedded_texts.append(text)
        return await super().embed(text)


class _HybridMutationStore(_Store):
    def __init__(
        self,
        set_emb_calls: list[tuple[int, list[float]]],
        *,
        persisted_text: str | None = "persisted-body",
        similar: list[Learning] | None = None,
        keyword_items: list[Learning] | None = None,
    ) -> None:
        super().__init__(similar=similar)
        self._set_emb_calls = set_emb_calls
        self._persisted_text = persisted_text
        self._keyword_items = keyword_items if keyword_items is not None else []
        self.keyword_yielded = 0

    async def store(self, learning: Learning) -> int:
        return 42

    async def text_of(self, learning_id: int) -> str | None:
        return self._persisted_text

    async def set_embedding(self, learning_id: int, vector: list[float]) -> None:
        self._set_emb_calls.append((learning_id, vector))

    async def find_relevant(self, *args: Any, **kwargs: Any) -> Any:
        def _gen():
            for item in self._keyword_items:
                self.keyword_yielded += 1
                yield item

        return _gen()


@pytest.mark.asyncio
async def test_durable_hybrid_mutation_contracts() -> None:
    # L82/L87/L150/L156/L157/L168/L195/L214/L219/L225/L246 keyword-only params & defaults
    sig_fr = inspect.signature(DurableHybridLearningStore.find_relevant)
    assert sig_fr.parameters["agent_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_fr.parameters["max_results"].default == 10
    assert (
        inspect.signature(DurableHybridLearningStore.produced_by).parameters["org_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    sig_cap = inspect.signature(DurableHybridLearningStore.check_auto_promotions)
    assert sig_cap.parameters["threshold"].default == 5
    assert sig_cap.parameters["org_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert (
        inspect.signature(DurableHybridLearningStore.promote_learning).parameters["org_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(DurableHybridLearningStore.get_promoted).parameters["org_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(DurableHybridLearningStore.mark_anti_pattern).parameters["org_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert inspect.signature(DurableHybridLearningStore.list_all).parameters["limit"].default == 200
    assert (
        inspect.signature(DurableHybridLearningStore.advance_stage).parameters["to_stage"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(DurableHybridLearningStore.stage_history).parameters["org_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # L70 (if persisted:) & L73 (except Exception on store embedding)
    embedded_texts: list[str] = []
    set_emb_calls: list[tuple[int, list[float]]] = []

    st_empty = _HybridMutationStore(set_emb_calls, persisted_text="")
    dh_empty = DurableHybridLearningStore(st_empty, _HybridSpyEmbed(embedded_texts))  # type: ignore[arg-type]
    assert await dh_empty.store(_learning(1)) == 42
    assert embedded_texts == [] and set_emb_calls == []

    st_ok = _HybridMutationStore(set_emb_calls, persisted_text="hello")
    dh_ok = DurableHybridLearningStore(st_ok, _HybridSpyEmbed(embedded_texts))  # type: ignore[arg-type]
    assert await dh_ok.store(_learning(1)) == 42
    assert embedded_texts == ["hello"] and len(set_emb_calls) == 1

    dh_boom = DurableHybridLearningStore(st_ok, _HybridSpyEmbed(embedded_texts, boom=True))  # type: ignore[arg-type]
    assert await dh_boom.store(_learning(1)) == 42

    # L114 (except Exception on find_relevant embedding) falls back to keyword results
    st_fb = _HybridMutationStore(set_emb_calls, keyword_items=[_learning(7)])
    dh_fb = DurableHybridLearningStore(st_fb, _HybridSpyEmbed(embedded_texts, boom=True))  # type: ignore[arg-type]
    assert [x.id for x in await dh_fb.find_relevant("q")] == [7]

    # L126/L130/L131/L133 dedup with id=None, duplicate from similar, duplicate inside keyword, and trailing distinct item
    none_sim = _learning(1)
    none_sim.id = None
    none_kw = _learning(2)
    none_kw.id = None
    st_dedup = _HybridMutationStore(
        set_emb_calls,
        similar=[none_sim, _learning(10)],
        keyword_items=[none_kw, _learning(10), _learning(20), _learning(20), _learning(30)],
    )
    dh_dedup = DurableHybridLearningStore(st_dedup, _HybridSpyEmbed(embedded_texts))  # type: ignore[arg-type]
    merged = await dh_dedup.find_relevant("q", max_results=10)
    assert [x.id for x in merged] == [None, 10, None, 20, 30]

    # L128 (>= vs ==, >, is) & L129 (break vs continue stops consuming generator):
    # Case A: len(found) == max_results (2 == 2) -> stops after first yielded item (kills > and continue)
    st_eq = _HybridMutationStore(
        set_emb_calls,
        similar=[_learning(1), _learning(2)],
        keyword_items=[_learning(3), _learning(4), _learning(5)],
    )
    dh_eq = DurableHybridLearningStore(st_eq, _HybridSpyEmbed(embedded_texts))  # type: ignore[arg-type]
    assert [x.id for x in await dh_eq.find_relevant("q", max_results=2)] == [1, 2]
    assert st_eq.keyword_yielded == 1

    # Case B: len(found) > max_results (3 > 2) -> stops after first yielded item (kills == and is)
    st_gt = _HybridMutationStore(
        set_emb_calls,
        similar=[_learning(1), _learning(2), _learning(3)],
        keyword_items=[_learning(4), _learning(5)],
    )
    dh_gt = DurableHybridLearningStore(st_gt, _HybridSpyEmbed(embedded_texts))  # type: ignore[arg-type]
    assert [x.id for x in await dh_gt.find_relevant("q", max_results=2)] == [1, 2]
    assert st_gt.keyword_yielded == 1
