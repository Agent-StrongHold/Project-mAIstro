"""The abandoned-Attempt sweep persists recovery dispositions on PostgreSQL (#2468).

The supported PostgreSQL Container oracle for #2468: an expired RUNNING
Attempt swept by `recover_abandoned_attempts` lands exactly one canonical
EventEnvelope row in `canonical_event_log` with the full
Workspace/Project/Run/NodeRun/Attempt correlation, and a replica reopening
the same database observes the same event_id at the same Workspace sequence.
A replica re-announcing the same logical disposition dedupes on the
deterministic event_id — no second sequence, no second row.

Skipped unless `MAISTRO_TEST_PG_DSN` names a migrated database; the
`coverage (PostgreSQL)` producer runs this leg against the migrated chain.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from maistro.events.publisher import CANONICAL_EVENT_METADATA
from maistro.graph import Graph, Node
from maistro.runs.model import AttemptStatus, CancellationCause, RunStatus
from maistro.runs.recovery_events import RECOVERY_EVENT_TYPE, recovery_event
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID, grant_workspace_membership
from maistro.testing.postgres import postgres_dsn
from maistro.types.config import AgentConfig

requires_postgres = pytest.mark.skipif(
    not postgres_dsn(),
    reason="set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database to run these",
)


def _require_postgres() -> str:
    """The DSN, or a skip — fatal where the caller promised a server.

    `MAISTRO_REQUIRE_PG_LEGS` is set by the `coverage (PostgreSQL)` producer,
    where a silent skip would leave the canonical-persistence leg unmeasured
    and green.
    """
    dsn = postgres_dsn()
    if dsn:
        return dsn
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        msg = (
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
            "the recovery canonical-event leg cannot run and must not be silently skipped"
        )
        raise RuntimeError(msg)
    pytest.skip("MAISTRO_TEST_PG_DSN is not set; the PG recovery leg needs a real server")


@pytest.fixture
async def pg_pool():
    import asyncpg

    pool = await asyncpg.create_pool(_require_postgres(), min_size=1, max_size=4)
    try:
        yield pool
    finally:
        await pool.close()


async def _expired_running_attempt(container: Any, workspace: str) -> tuple[str, str, str, Any]:
    """A RUNNING Run/NodeRun holding one leased Attempt, on the Container's spine."""
    store = container.run_store
    # The admission fence (#37) refuses a Root Project for a Workspace id
    # nothing canonical owns, so provision the Workspace the way the
    # container itself does at composition: `create` files the Root Project
    # that `create_root` then treats as create-or-return.
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    await grant_workspace_membership(container.workspace_store, workspace)
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="one step",
        nodes=[Node(node_id="step", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        run = await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="step")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        node_run = await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-pg-recovery", lease_ttl=timedelta(seconds=30)
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None
    return (
        run.run_id,
        node_run.node_run_id,
        attempt.attempt_id,
        lease.expires_at + timedelta(seconds=1),
    )


async def _disposition_rows(pg_pool: Any, workspace: str) -> list[Any]:
    return await pg_pool.fetch(
        """SELECT event_id, sequence, type, workspace_id, project_id, run_id,
                  node_run_id, attempt_id, correlation_id, payload
           FROM canonical_event_log
           WHERE workspace_id = $1
           ORDER BY sequence ASC""",
        workspace,
    )


@requires_postgres
@pytest.mark.ac("ADR-082826-08f0/AC-7")
async def test_the_sweep_persists_one_canonical_disposition_that_a_replica_rediscovers(
    pg_pool,
) -> None:
    """AC oracle #2468: one envelope, persisted, reopenable, idempotent."""
    from maistro.container import create_container

    workspace = f"ws-pg-recovery-{uuid4().hex}"
    container = await create_container(AgentConfig(router_api_key="test-key"), pg_pool=pg_pool)
    try:
        run_id, node_run_id, attempt_id, after = await _expired_running_attempt(
            container, workspace
        )

        assert await container.recover_abandoned_attempts(now=after) == 1

        rows = await _disposition_rows(pg_pool, workspace)
        assert len(rows) == 1
        row = rows[0]
        assert row["type"] == RECOVERY_EVENT_TYPE
        assert row["sequence"] == 1
        assert row["workspace_id"] == workspace
        assert row["run_id"] == run_id
        assert row["node_run_id"] == node_run_id
        assert row["attempt_id"] == attempt_id
        assert row["correlation_id"] == run_id
        payload = json.loads(row["payload"])
        assert payload["disposition"] == "recovered_and_parked"
        assert payload["cancellation_cause"] == CancellationCause.RECOVERED.value

        settled = await container.run_store.get_attempt(attempt_id)
        assert settled is not None
        assert settled.status.value == "cancelled"
        parked = await container.run_store.get_node_run(node_run_id)
        assert parked is not None and parked.status is RunStatus.WAITING
        parked_run = await container.run_store.get_run(run_id)
        assert parked_run is not None and parked_run.status is RunStatus.WAITING
        event_id = row["event_id"]
        fact = recovery_event(
            attempt=settled,
            node_run=parked,
            cancellation=CancellationCause.RECOVERED,
            source="maistro.container.recover_abandoned_attempts",
        )
    finally:
        await container.aclose()

    # A replica reopens the same database: the same event_id is still there at
    # the same Workspace sequence, and re-announcing the same logical
    # disposition inserts nothing and allocates no sequence.
    replica = await create_container(AgentConfig(router_api_key="test-key"), pg_pool=pg_pool)
    try:
        store = replica.canonical_event_publisher.store
        reopened = await store.get(event_id)
        assert reopened is not None
        assert reopened.sequence == 1
        assert reopened.run_id == run_id
        assert reopened.node_run_id == node_run_id
        assert reopened.attempt_id == attempt_id

        envelope = await replica.recovery_event_sink.emit(fact)
        assert envelope.event_id == event_id
        assert envelope.sequence == 1

        assert (
            await pg_pool.fetchval(
                "SELECT count(*) FROM canonical_event_log WHERE workspace_id = $1", workspace
            )
            == 1
        )
        stream = await store.list_stream(f"workspace:{workspace}")
        assert [(event.event_id, event.sequence) for event in stream] == [(event_id, 1)]
    finally:
        await replica.aclose()


@requires_postgres
@pytest.mark.ac("ADR-082826-08f0/AC-7")
async def test_pg_interrupted_reclaim_replays_through_two_configured_containers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Death after Attempt commit is healed by the ordinary sweep, not sink.emit.

    Both restarted replicas select the stranded terminal Attempt before either
    reconciles it. The store serializes parking and the canonical publisher
    serializes the event identity: one Workspace sequence, one legacy delivery.
    """
    import asyncpg

    from maistro.container import create_container
    from maistro.events.pg_envelope import PgEventStore
    from maistro.runs.pg_store import PgRunStore

    url = _require_postgres()
    workspace = f"ws-pg-interrupted-{uuid4().hex}"
    initial_pool = await asyncpg.create_pool(url, min_size=1, max_size=4)
    initial = None
    try:
        initial = await create_container(
            AgentConfig(router_api_key="test-key"), pg_pool=initial_pool
        )
        # A caller-supplied pool can fall back to memory on an unmigrated DB;
        # that must never masquerade as process-restart recovery evidence.
        assert isinstance(initial.run_store, PgRunStore)
        assert isinstance(initial.canonical_event_publisher.store, PgEventStore)
        run_id, node_run_id, attempt_id, after = await _expired_running_attempt(initial, workspace)
        attempt = await initial.run_store.get_attempt(attempt_id)
        await initial.run_store.transition_attempt(
            attempt_id, AttemptStatus.RUNNING, fencing_token=attempt.execution_lease.fencing_token
        )
        project_id = (await initial.run_store.get_run(run_id)).project_id

        # The physical reclaim commits, then this process dies before logical
        # reconciliation. No canonical envelope or legacy projection exists.
        reclaimed = await initial.run_store.reclaim_expired_attempts(now=after)
        assert [item.attempt_id for item in reclaimed] == [attempt_id]
        assert reclaimed[0].cancellation_cause is CancellationCause.RECOVERED
        assert (
            await initial.canonical_event_publisher.store.list_stream(f"workspace:{workspace}")
            == []
        )
        assert (await initial.run_store.get_run(run_id)).status is RunStatus.RUNNING
    finally:
        if initial is not None:
            await initial.aclose()
        await initial_pool.close()

    pools = []
    replicas = []
    deliveries = []
    selected = asyncio.Barrier(2)
    try:
        for _ in range(2):
            pool = await asyncpg.create_pool(url, min_size=1, max_size=4)
            pools.append(pool)
            replica = await create_container(AgentConfig(router_api_key="test-key"), pg_pool=pool)
            replicas.append(replica)
            assert isinstance(replica.run_store, PgRunStore)
            assert isinstance(replica.canonical_event_publisher.store, PgEventStore)

            async def observe(event: Any) -> None:
                if event.event_type == RECOVERY_EVENT_TYPE:
                    deliveries.append(event)

            replica.event_bus.subscribe(observe)
            select = replica._replayable_terminal_attempt

            async def select_before_reconcile(
                selected_node_id: str,
                *,
                moment: datetime,
                allow_stranded_recovered: bool = True,
                _select: Any = select,
            ) -> Any:
                terminal = await _select(
                    selected_node_id,
                    moment=moment,
                    allow_stranded_recovered=allow_stranded_recovered,
                )
                if selected_node_id == node_run_id and terminal is not None:
                    # Scheduling control only: selection and every write still
                    # run through production code on independent PG pools.
                    await selected.wait()
                return terminal

            monkeypatch.setattr(replica, "_replayable_terminal_attempt", select_before_reconcile)

        async with asyncio.timeout(30):
            await asyncio.gather(
                *(replica.recover_abandoned_attempts(now=after) for replica in replicas)
            )

        history = await replicas[0].canonical_event_publisher.store.list_stream(
            f"workspace:{workspace}"
        )
        assert len(history) == 1
        event = history[0]
        assert event.type == RECOVERY_EVENT_TYPE
        assert event.sequence == 1
        assert (
            event.workspace_id,
            event.project_id,
            event.run_id,
            event.node_run_id,
            event.attempt_id,
        ) == (workspace, project_id, run_id, node_run_id, attempt_id)
        assert event.payload["disposition"] == "recovered_and_parked"
        assert [delivery.event_id for delivery in deliveries] == [event.event_id]
        assert deliveries[0].payload[CANONICAL_EVENT_METADATA]["sequence"] == 1
        for replica in replicas:
            assert (await replica.run_store.get_run(run_id)).status is RunStatus.WAITING
            assert (await replica.run_store.get_node_run(node_run_id)).status is RunStatus.WAITING
            assert await replica.recover_abandoned_attempts(now=after) == 0
            reloaded = await replica.canonical_event_publisher.store.get(event.event_id)
            assert reloaded is not None and reloaded.sequence == 1
        assert len(deliveries) == 1
        rows = await pools[0].fetch(
            "SELECT id FROM event_log WHERE source_event_id = $1", event.event_id
        )
        assert len(rows) == 1
    finally:
        for replica in replicas:
            await replica.aclose()
        for pool in pools:
            await pool.close()
