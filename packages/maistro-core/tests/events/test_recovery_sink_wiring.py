"""Production recovery dispositions carry canonical envelope identity (#61/#2468).

Before this wiring the sweep and the graph recovery ticks handed the reconciler
the compatibility ``EventBus`` directly. The bus's recovery projection mints a
fresh event id per delivery and carries no Workspace scope, so a replayed
recovery disposition -- recovery is deliberately at-least-once -- became a
second canonical fact in a second stream. These tests prove the Container's
canonical recovery sink persists dispositions first with stable identity, keeps
one Workspace sequence across replays, and fails closed when canonical
persistence fails, plus the negative regression for deliberately bypassing the
canonical publisher.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from maistro.container import Container, create_container
from maistro.events.bus import EventBus
from maistro.events.publisher import CANONICAL_EVENT_METADATA, CanonicalEventPublisher
from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import InMemoryRunStore
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.recovery_events import (
    RECOVERY_EVENT_TYPE,
    CanonicalRecoveryEventSink,
    RecoveryDispositionEvent,
)
from maistro.types.config import AgentConfig


async def _container() -> Container:
    return await create_container(AgentConfig(router_api_key="test-key"))


async def _expired_attempt(container: Container, workspace: str) -> tuple[Any, Any, Any]:
    """One leased RUNNING Attempt whose holder has stopped renewing."""
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="one step",
        nodes=[Node(node_id="step", node_type="agent")],
    )
    run = await container.run_store.create_run(graph, initial_status=RunStatus.QUEUED)
    run = await container.run_store.transition_run(run.run_id, RunStatus.RUNNING)
    node_run = await container.run_store.create_node_run(run.run_id, node_id="step")
    await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    node_run = await container.run_store.transition_node_run(
        node_run.node_run_id, RunStatus.RUNNING
    )
    attempt = await container.run_store.create_attempt(
        node_run.node_run_id,
        executor_id="worker-1",
        lease_holder="worker-1",
        lease_ttl=timedelta(seconds=30),
    )
    attempt = await container.run_store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=attempt.execution_lease.fencing_token,
    )
    return root.project_id, node_run, attempt


class _FailingStore:
    """An EventStore whose durable append always fails."""

    async def append(self, event: Any) -> Any:
        return await self.append_with_disposition(event)

    async def append_with_disposition(self, event: Any) -> Any:
        raise RuntimeError("durable store unavailable")

    async def get(self, event_id: str) -> Any:
        return None

    async def list_stream(
        self, stream_id: str, *, after_sequence: int = 0, limit: int = 100
    ) -> list[Any]:
        return []


async def test_container_wires_one_canonical_authority_for_recovery_and_effects() -> None:
    """The recovery sink, governed effects and bus bridge share one store."""
    container = await _container()

    assert isinstance(container.canonical_event_publisher, CanonicalEventPublisher)
    sink = container.canonical_recovery_sink()
    assert isinstance(sink, CanonicalRecoveryEventSink)
    assert container.canonical_event_publisher.store is container.capability_effects.event_store
    assert container.canonical_event_publisher.store is not None
    # The sink is rebuilt per call over the Run store current at that moment,
    # not a store captured at composition: a recovery sweep may run against a
    # reopened durable store.
    assert container.canonical_recovery_sink() is not sink


async def test_swept_attempt_persists_one_workspace_scoped_envelope() -> None:
    """The ordinary recovery sweep persists the disposition before delivery."""
    container = await _container()
    workspace = "ws-sweep-envelope"
    project_id, node_run, attempt = await _expired_attempt(container, workspace)
    after = datetime.now(UTC) + timedelta(minutes=1)

    assert await container.recover_abandoned_attempts(now=after) == 1

    store = container.canonical_event_publisher.store
    stream = await store.list_stream(f"workspace:{workspace}")
    recovered = [event for event in stream if event.type == RECOVERY_EVENT_TYPE]
    assert len(recovered) == 1
    event = recovered[0]
    assert event.workspace_id == workspace
    assert event.project_id == project_id
    assert event.run_id == node_run.run_id
    assert event.node_run_id == node_run.node_run_id
    assert event.attempt_id == attempt.attempt_id
    assert event.sequence == 1
    assert event.payload["disposition"] == "recovered_and_parked"

    # Legacy handlers observe only the post-commit projection, carrying the
    # canonical identity instead of a second delivery id.
    projected = container.event_bus.get_history()[-1]
    assert projected.event_id == event.event_id
    assert projected.payload[CANONICAL_EVENT_METADATA]["sequence"] == 1


async def test_replayed_recovery_fact_keeps_one_sequence_and_one_legacy_delivery() -> None:
    """At-least-once sweep replay must not mint a second canonical fact."""
    container = await _container()
    workspace = "ws-replay-one"
    _project_id, node_run, attempt = await _expired_attempt(container, workspace)
    after = datetime.now(UTC) + timedelta(minutes=1)
    await container.recover_abandoned_attempts(now=after)

    # Another replica rediscovers the same settled Attempt and re-emits the
    # identical logical disposition, as crash recovery legitimately does.
    fact = RecoveryDispositionEvent(
        run_id=node_run.run_id,
        node_run_id=node_run.node_run_id,
        attempt_id=attempt.attempt_id,
        attempt_status="running",
        node_run_status="running",
        cancellation_cause="recovered",
        disposition="recovered_and_parked",
        error=None,
        source="maistro.container.recover_abandoned_attempts",
    )
    sink = container.canonical_recovery_sink()
    assert sink is not None
    first = await sink.emit(fact)
    replay = await sink.emit(fact)

    assert replay.event_id == first.event_id
    assert replay.sequence == first.sequence == 1
    deliveries = [
        event
        for event in container.event_bus.get_history()
        if event.event_type == RECOVERY_EVENT_TYPE
    ]
    assert len(deliveries) == 1
    store = container.canonical_event_publisher.store
    stream = await store.list_stream(f"workspace:{workspace}")
    assert len([event for event in stream if event.type == RECOVERY_EVENT_TYPE]) == 1


async def test_canonical_persistence_failure_is_never_reported_as_published() -> None:
    """A failed canonical append raises; the legacy bus observes nothing."""
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-fail-closed")
    project = await projects.create(
        workspace_id="ws-fail-closed", parent_project_id=root.project_id, name="P"
    )
    runs = InMemoryRunStore(project_store=projects)
    graph = Graph(
        workspace_id="ws-fail-closed",
        project_id=project.project_id,
        name="one step",
        nodes=[Node(node_id="step", node_type="agent")],
    )
    run = await runs.create_run(graph, initial_status=RunStatus.QUEUED)
    fact = RecoveryDispositionEvent(
        run_id=run.run_id,
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        attempt_status="failed",
        node_run_status="waiting",
        cancellation_cause="recovered",
        disposition="parked",
        error="worker exited",
        source="wiring-test",
    )
    legacy_bus = EventBus()
    sink = CanonicalRecoveryEventSink(
        runs, CanonicalEventPublisher(_FailingStore(), legacy_bus=legacy_bus)
    )

    with pytest.raises(RuntimeError, match="durable store unavailable"):
        await sink.emit(fact)

    assert legacy_bus.get_history() == []


async def test_bypassing_the_canonical_publisher_mints_a_second_canonical_fact() -> None:
    """Negative regression: the pre-#2468 bus bridge duplicates on replay.

    Deliberately routes the same recovery fact through the compatibility bus
    twice -- what the sweep did before the canonical recovery sink was
    injected -- to show the defect the injection prevents: each delivery
    projects a legacy ``Event`` with a fresh event id and no Workspace scope,
    so the store records two canonical facts and allocates two sequences.
    """
    container = await _container()
    workspace = "ws-bypass-regression"
    _project_id, node_run, attempt = await _expired_attempt(container, workspace)
    fact = RecoveryDispositionEvent(
        run_id=node_run.run_id,
        node_run_id=node_run.node_run_id,
        attempt_id=attempt.attempt_id,
        attempt_status="running",
        node_run_status="running",
        cancellation_cause="recovered",
        disposition="recovered_and_parked",
        error=None,
        source="maistro.container.recover_abandoned_attempts",
    )

    await container.event_bus.emit(fact)
    await container.event_bus.emit(fact)

    store = container.canonical_event_publisher.store
    legacy = await store.list_stream("scope:legacy:system")
    duplicated = [event for event in legacy if event.type == RECOVERY_EVENT_TYPE]
    assert len(duplicated) == 2
    assert duplicated[0].event_id != duplicated[1].event_id
    assert duplicated[0].workspace_id == ""
    assert duplicated[1].sequence == 2


PG_DATABASE_URL = os.environ.get("MAISTRO_TEST_DATABASE_URL", "")


def _require_postgres() -> str:
    """The PG URL, or a skip — mirroring the sibling PG evidence suites."""
    if PG_DATABASE_URL:
        return PG_DATABASE_URL
    pytest.skip("MAISTRO_TEST_DATABASE_URL is unset; PostgreSQL evidence needs a real server")


async def test_pg_swept_attempt_persists_identity_that_survives_store_restart() -> None:
    """The #61/#2468 PG oracle: the sweep's envelope is durable with stable identity.

    The Container sweep must persist exactly one Workspace-scoped
    ``run.recovery_disposition`` envelope carrying the full Workspace / Project /
    Run / NodeRun / Attempt identity into the backend-selected PostgreSQL store,
    and a restarted process (new pool, new store instance) must read back the
    same event id and sequence. A sweep replay over the same settled Attempt
    must not allocate a second Workspace sequence.
    """
    import asyncpg

    from maistro.events.pg_envelope import PgEventStore

    url = _require_postgres()
    pool = await asyncpg.create_pool(url, min_size=1, max_size=4)
    try:
        container = await create_container(AgentConfig(router_api_key="test-key"), pg_pool=pool)
        workspace = f"ws-pg-sweep-{uuid4().hex}"
        project_id, node_run, attempt = await _expired_attempt(container, workspace)
        after = datetime.now(UTC) + timedelta(minutes=1)

        assert await container.recover_abandoned_attempts(now=after) == 1

        store = container.canonical_event_publisher.store
        assert isinstance(store, PgEventStore)
        stream = f"workspace:{workspace}"
        persisted = [
            event for event in await store.list_stream(stream) if event.type == RECOVERY_EVENT_TYPE
        ]
        assert len(persisted) == 1
        event = persisted[0]
        assert event.workspace_id == workspace
        assert event.project_id == project_id
        assert event.run_id == node_run.run_id
        assert event.node_run_id == node_run.node_run_id
        assert event.attempt_id == attempt.attempt_id
        assert event.event_id.startswith("recovery-")
        assert event.sequence == 1

        # The sweep is idempotent: the settled Attempt is not reclaimed again,
        # so no second canonical fact can appear for the same disposition.
        assert await container.recover_abandoned_attempts(now=after) == 0
        still = [
            event for event in await store.list_stream(stream) if event.type == RECOVERY_EVENT_TYPE
        ]
        assert len(still) == 1 and still[0].event_id == event.event_id
    finally:
        await pool.close()

    # A restarted process — a new pool and a fresh store instance — reads the
    # same canonical fact back with its identity and sequence intact.
    restarted_pool = await asyncpg.create_pool(url, min_size=1, max_size=4)
    try:
        reloaded = await PgEventStore(restarted_pool).get(event.event_id)
        assert reloaded is not None
        assert reloaded.event_id == event.event_id
        assert reloaded.sequence == 1
        assert reloaded.workspace_id == workspace
        assert reloaded.payload["disposition"] == "recovered_and_parked"
        await restarted_pool.execute(
            "DELETE FROM canonical_event_log WHERE stream_id = $1", f"workspace:{workspace}"
        )
    finally:
        await restarted_pool.close()
