"""Cleanup worker settlement of expired HITL pauses (#3335)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.container import create_container
from maistro.events.envelope import EventEnvelope, InMemoryEventStore
from maistro.events.publisher import CanonicalEventPublisher
from maistro.graph.durable_runs.hitl import (
    CLEANUP_HITL_ACTION,
    CLEANUP_HITL_REASON,
    CLEANUP_WORKER_ID,
    HITL_EXPIRY_ANNOUNCEMENT_KEY,
    HITL_EXPIRY_EVENT_TYPE,
    HitlAuthorization,
    HitlDeadlinePending,
    HitlDelegationEvidence,
    HitlSettlementError,
    announce_pending_hitl_expiries,
    cleanup_hitl_authorization,
    expire_cleanup_hitl_pauses,
    expire_hitl_pauses,
    hitl_expiry_event_id,
)
from maistro.graph.durable_runs.stores import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.runs.lifecycle import transition_attempt, transition_node_run
from maistro.runs.model import Attempt, AttemptStatus, NodeRun, RunStatus
from maistro.types import AgentConfig

from .._canonical_helpers import durable_record

pytestmark = [pytest.mark.contract("behavioral")]

_DEADLINE = datetime(2026, 8, 30, 20, 0, tzinfo=UTC)
_BEFORE = _DEADLINE - timedelta(seconds=1)
_AFTER = _DEADLINE + timedelta(seconds=1)


def _paused_node_run(run_id: str) -> NodeRun:
    node_run = NodeRun(run_id=run_id, node_id="ask", ordinal=1)
    node_run = transition_node_run(node_run, RunStatus.QUEUED, at=_BEFORE)
    node_run = transition_node_run(node_run, RunStatus.RUNNING, at=_BEFORE)
    return transition_node_run(node_run, RunStatus.PAUSED, at=_BEFORE)


def _yielded_attempt(node_run: NodeRun) -> Attempt:
    attempt = Attempt(node_run_id=node_run.node_run_id, ordinal=1)
    attempt = transition_attempt(attempt, AttemptStatus.RUNNING, at=_BEFORE)
    return transition_attempt(
        attempt,
        AttemptStatus.YIELDED,
        at=_BEFORE,
        result={
            "status": "paused",
            "paused_reason": "awaiting_human_answer",
            "resume_at": _DEADLINE.isoformat(),
            "metadata": {"question": "Ship it?", "timeout_seconds": 1},
        },
    )


def _paused_record(run_id: str, *, workspace_id: str = "test-workspace") -> DurableRunRecord:
    node_run = _paused_node_run(run_id)
    attempt = _yielded_attempt(node_run)
    record = durable_record(
        {
            "id": "hitl-timeout",
            "nodes": [{"id": "ask", "kind": "human.ask_question"}],
            "edges": [],
        },
        run_id=run_id,
        status=RunStatus.PAUSED,
        active_node_id="ask",
        workspace_id=workspace_id,
        node_runs=(node_run,),
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "ask": {
                    "kind": "hitl",
                    "metadata": {"question": "Ship it?", "timeout_seconds": 1},
                    "paused_at": _BEFORE.isoformat(),
                    "resume_at": _DEADLINE.isoformat(),
                }
            },
            "pause": {
                "kind": "hitl",
                "metadata": {"question": "Ship it?", "timeout_seconds": 1},
                "paused_at": _BEFORE.isoformat(),
                "resume_at": _DEADLINE.isoformat(),
            },
        },
        resume_at=_DEADLINE,
    )
    return DurableRunRecord.model_validate(
        {**record.model_dump(mode="python"), "attempts": (attempt,)}
    )


async def _store_with_pause(run_id: str = "cleanup-pause") -> InMemoryDurableRunStore:
    store = InMemoryDurableRunStore()
    await store.create(_paused_record(run_id))
    return store


def _publisher() -> tuple[InMemoryEventStore, CanonicalEventPublisher]:
    events = InMemoryEventStore()
    return events, CanonicalEventPublisher(events)


async def test_cleanup_worker_settles_an_expired_pause_without_an_api_call() -> None:
    store = await _store_with_pause()
    events, publisher = _publisher()

    settled = await expire_cleanup_hitl_pauses(store, events=publisher, now=_AFTER)

    assert [record.run_id for record in settled] == ["cleanup-pause"]
    current = await store.get("cleanup-pause")
    assert current is not None
    assert current.run.status is RunStatus.TIMED_OUT
    assert current.hitl_answers == {}
    stored = await events.get(hitl_expiry_event_id("cleanup-pause", "ask"))
    assert stored is not None


async def test_cleanup_settlement_records_the_worker_reason_and_event() -> None:
    store = await _store_with_pause("cleanup-evidence")
    events, publisher = _publisher()

    [settled] = await expire_cleanup_hitl_pauses(store, events=publisher, now=_AFTER)

    evidence = settled.graph_state.metadata["hitl_settlements"]["ask"]
    assert evidence["outcome"] == "timed_out"
    assert evidence["decided_by"] == CLEANUP_WORKER_ID
    assert evidence["reason"] == CLEANUP_HITL_REASON
    event = await events.get(hitl_expiry_event_id("cleanup-evidence", "ask"))
    assert event is not None
    assert event.type == HITL_EXPIRY_EVENT_TYPE
    assert event.payload["worker"] == CLEANUP_WORKER_ID
    assert event.payload["reason"] == CLEANUP_HITL_REASON
    assert event.payload["run_id"] == "cleanup-evidence"
    assert event.payload["node_id"] == "ask"
    assert event.source == CLEANUP_WORKER_ID


async def test_cleanup_worker_cannot_settle_before_the_stored_deadline() -> None:
    store = await _store_with_pause("cleanup-early")
    events, publisher = _publisher()

    settled = await expire_cleanup_hitl_pauses(store, events=publisher, now=_BEFORE)

    assert settled == []
    current = await store.get("cleanup-early")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED
    with pytest.raises(HitlDeadlinePending):
        await store.timeout_hitl(
            "cleanup-early",
            "ask",
            authorization=cleanup_hitl_authorization(),
            at=_BEFORE,
        )
    assert await events.get(hitl_expiry_event_id("cleanup-early", "ask")) is None


async def test_cleanup_worker_cannot_answer_a_pause() -> None:
    store = await _store_with_pause("cleanup-answer")
    authorization = cleanup_hitl_authorization()

    with pytest.raises(HitlSettlementError, match="cannot answer"):
        await store.submit_hitl_answer(
            "cleanup-answer",
            "ask",
            {"answer": "yes"},
            authorization=authorization,
            at=_BEFORE,
        )
    current = await store.get("cleanup-answer")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED
    assert current.hitl_answers == {}


async def test_cleanup_worker_cannot_cancel_a_pause() -> None:
    store = await _store_with_pause("cleanup-cancel")

    with pytest.raises(HitlSettlementError, match="cannot cancel"):
        await store.cancel_hitl(
            "cleanup-cancel",
            "ask",
            authorization=cleanup_hitl_authorization(),
            at=_AFTER,
        )
    current = await store.get("cleanup-cancel")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED


async def test_a_lost_expiry_event_is_announced_on_the_next_cleanup_tick() -> None:
    store = await _store_with_pause("cleanup-replay")
    events, publisher = _publisher()

    class _FailingPublisher:
        async def emit(self, event: EventEnvelope) -> EventEnvelope:
            raise RuntimeError("event store unavailable")

    with pytest.raises(RuntimeError, match="event store unavailable"):
        await expire_cleanup_hitl_pauses(store, events=_FailingPublisher(), now=_AFTER)

    current = await store.get("cleanup-replay")
    assert current is not None
    assert current.run.status is RunStatus.TIMED_OUT
    assert await events.get(hitl_expiry_event_id("cleanup-replay", "ask")) is None

    settled = await expire_cleanup_hitl_pauses(store, events=publisher, now=_AFTER)
    assert settled == []
    replayed = await events.get(hitl_expiry_event_id("cleanup-replay", "ask"))
    assert replayed is not None
    assert replayed.payload["worker"] == CLEANUP_WORKER_ID


async def test_operator_expiry_still_requires_workspace_authorization() -> None:
    store = await _store_with_pause("operator-scope")

    expired = await expire_hitl_pauses(
        store,
        now=_AFTER,
        authorization=cleanup_hitl_authorization(),
    )

    # The Cleanup worker is a separate entry point. The operator tick stays
    # bound to an explicit Workspace page and must not inherit system scope.
    assert expired == []
    current = await store.get("operator-scope")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED


async def test_container_cleanup_tick_settles_the_graph_store_pause() -> None:
    store = await _store_with_pause("container-cleanup")
    events, publisher = _publisher()
    container = await create_container(AgentConfig(router_api_key="test-key"))
    container.graph_run_store = store
    container.canonical_event_publisher = publisher

    settled = await container.expire_due_hitl_pauses(now=_AFTER)

    assert settled == 1
    current = await store.get("container-cleanup")
    assert current is not None
    assert current.run.status is RunStatus.TIMED_OUT
    event = await events.get(hitl_expiry_event_id("container-cleanup", "ask"))
    assert event is not None
    assert event.payload["reason"] == CLEANUP_HITL_REASON


async def _allow_membership(_principal: str, _workspace_id: str) -> bool:
    return True


def test_cleanup_authorization_rejects_foreign_system_scope() -> None:
    with pytest.raises(ValueError, match="reserved for the Cleanup worker"):
        HitlAuthorization(
            effective_principal="alice",
            workspace_ids=frozenset(),
            membership_check=_allow_membership,
            action=CLEANUP_HITL_ACTION,
            system_scope=True,
        )
    with pytest.raises(ValueError, match="may only expire HITL pauses"):
        HitlAuthorization(
            effective_principal=CLEANUP_WORKER_ID,
            workspace_ids=frozenset(),
            membership_check=_allow_membership,
            action="hitl.settle",
            system_scope=True,
        )
    with pytest.raises(ValueError, match="cannot carry delegation evidence"):
        HitlAuthorization(
            effective_principal=CLEANUP_WORKER_ID,
            workspace_ids=frozenset({"ws"}),
            membership_check=_allow_membership,
            action=CLEANUP_HITL_ACTION,
            system_scope=True,
            delegation_evidence=HitlDelegationEvidence(
                issuer="did:key:issuer",
                subject=CLEANUP_WORKER_ID,
                workspace_ids=frozenset({"ws"}),
                actions=frozenset({CLEANUP_HITL_ACTION}),
                expires_at=_AFTER,
                token_id="token-1",
            ),
        )


async def test_cleanup_membership_fallback_denies_every_workspace() -> None:
    authorization = cleanup_hitl_authorization()
    assert await authorization.membership_check(CLEANUP_WORKER_ID, "any-workspace") is False


async def test_container_cleanup_tick_is_a_noop_without_a_graph_store() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    container.graph_run_store = None
    assert await container.expire_due_hitl_pauses() == 0


async def test_cleanup_expiry_ignores_a_non_positive_limit() -> None:
    store = await _store_with_pause("cleanup-limit")
    assert await expire_cleanup_hitl_pauses(store, now=_AFTER, limit=0) == []
    current = await store.get("cleanup-limit")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED


async def test_cleanup_skips_a_due_candidate_whose_deadline_has_not_elapsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = await _store_with_pause("cleanup-not-due")
    record = await store.get("cleanup-not-due")
    assert record is not None

    async def _due(*_args: object, **_kwargs: object) -> list[DurableRunRecord]:
        return [record]

    monkeypatch.setattr("maistro.graph.durable_runs.hitl._due_candidates", _due)
    settled = await expire_cleanup_hitl_pauses(store, now=_BEFORE)
    assert settled == []
    current = await store.get("cleanup-not-due")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED


async def test_cleanup_continues_when_timeout_loses_the_pause() -> None:
    store = await _store_with_pause("cleanup-lost")

    async def _gone(*_args: object, **_kwargs: object) -> DurableRunRecord:
        raise ValueError("pause already settled")

    store.timeout_hitl = _gone  # type: ignore[method-assign]
    settled = await expire_cleanup_hitl_pauses(store, now=_AFTER)
    assert settled == []
    current = await store.get("cleanup-lost")
    assert current is not None
    assert current.run.status is RunStatus.PAUSED


async def test_pending_expiry_announcements_stop_at_the_limit() -> None:
    store = InMemoryDurableRunStore()
    await store.create(_paused_record("cleanup-page-a"))
    await store.create(_paused_record("cleanup-page-b"))
    events, publisher = _publisher()

    class _FailingPublisher:
        async def emit(self, event: EventEnvelope) -> EventEnvelope:
            raise RuntimeError("event store unavailable")

    with pytest.raises(RuntimeError, match="event store unavailable"):
        await expire_cleanup_hitl_pauses(store, events=_FailingPublisher(), now=_AFTER)

    announced = await announce_pending_hitl_expiries(store, events=publisher, limit=1)
    assert announced == 1
    remaining = 0
    for run_id in ("cleanup-page-a", "cleanup-page-b"):
        current = await store.get(run_id)
        assert current is not None
        status = current.graph_state.metadata[HITL_EXPIRY_ANNOUNCEMENT_KEY]["status"]
        remaining += status == "pending"
    assert remaining == 1
    assert await announce_pending_hitl_expiries(store, events=None, limit=1) == 0
    assert await announce_pending_hitl_expiries(store, events=publisher, limit=0) == 0
    assert await events.get(hitl_expiry_event_id("cleanup-page-a", "ask")) or await events.get(
        hitl_expiry_event_id("cleanup-page-b", "ask")
    )


async def test_announce_skips_a_record_that_disappears_after_emit() -> None:
    store = await _store_with_pause("cleanup-vanish")
    events, publisher = _publisher()

    class _FailingPublisher:
        async def emit(self, event: EventEnvelope) -> EventEnvelope:
            raise RuntimeError("event store unavailable")

    with pytest.raises(RuntimeError, match="event store unavailable"):
        await expire_cleanup_hitl_pauses(store, events=_FailingPublisher(), now=_AFTER)

    original_get = store.get

    async def _missing(run_id: str) -> DurableRunRecord | None:
        del run_id
        return None

    class _VanishAfterEmit:
        async def emit(self, event: EventEnvelope) -> EventEnvelope:
            stored = await publisher.emit(event)
            store.get = _missing  # type: ignore[method-assign]
            return stored

    assert await announce_pending_hitl_expiries(store, events=_VanishAfterEmit(), limit=1) == 0
    store.get = original_get  # type: ignore[method-assign]
    current = await store.get("cleanup-vanish")
    assert current is not None
    assert current.graph_state.metadata[HITL_EXPIRY_ANNOUNCEMENT_KEY]["status"] == "pending"
    assert await events.get(hitl_expiry_event_id("cleanup-vanish", "ask")) is not None


async def test_announce_skips_a_pending_record_that_lost_its_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = await _store_with_pause("cleanup-marker")
    events, publisher = _publisher()

    class _FailingPublisher:
        async def emit(self, event: EventEnvelope) -> EventEnvelope:
            raise RuntimeError("event store unavailable")

    with pytest.raises(RuntimeError, match="event store unavailable"):
        await expire_cleanup_hitl_pauses(store, events=_FailingPublisher(), now=_AFTER)

    pending = await store.get("cleanup-marker")
    assert pending is not None

    async def _records(*_args: object, **_kwargs: object) -> list[DurableRunRecord]:
        return [pending]

    monkeypatch.setattr("maistro.graph.durable_runs.hitl._pending_expiry_records", _records)
    monkeypatch.setattr(
        "maistro.graph.durable_runs.hitl._pending_expiry_announcement", lambda _record: None
    )
    assert await announce_pending_hitl_expiries(store, events=publisher, limit=1) == 0
    assert await events.get(hitl_expiry_event_id("cleanup-marker", "ask")) is None


@pytest.mark.asyncio
async def test_a_pending_announcement_behind_older_timeouts_is_still_found() -> None:
    store = InMemoryDurableRunStore()
    events, publisher = _publisher()
    for index in range(3):
        run_id = f"announced-{index}"
        record = _paused_record(run_id)
        await store.create(record)
        await expire_cleanup_hitl_pauses(store, events=publisher, now=_AFTER)
    pending = _paused_record("still-pending")
    await store.create(pending)

    class _FailingPublisher:
        async def emit(self, event: EventEnvelope) -> EventEnvelope:
            raise RuntimeError("event store unavailable")

    with pytest.raises(RuntimeError, match="event store unavailable"):
        await expire_cleanup_hitl_pauses(store, events=_FailingPublisher(), now=_AFTER)
    found = await announce_pending_hitl_expiries(store, events=publisher, limit=1)
    assert found == 1
    assert await events.get(hitl_expiry_event_id("still-pending", "ask")) is not None
