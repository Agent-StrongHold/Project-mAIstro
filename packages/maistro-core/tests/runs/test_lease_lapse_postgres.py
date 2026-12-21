"""Real PostgreSQL 17/18 lease-lapse and fault-barrier fencing proofs (#2678).

Exercises ``AttemptExecutionService`` against a live migrated PostgreSQL
database using independent ``asyncpg`` pools (worker 1 pool, recovery / worker 2
pool, and witness pool) so no connection state or in-memory shortcut hides
cross-process fencing behavior:

1. Blocked renewal behind a fault barrier while a second worker reclaims:
   Worker 1 initiates instrumented downstream effects in a loop while its
   ``renew_lease`` call is held behind an async fault barrier. The monotonic
   lease watchdog stops Worker 1 by expiry (zero downstream effects initiated
   after expiry), Worker 1 surfaces ``ExecutionLeaseLapsed`` without writing
   ``RECOVERED`` or terminalizing Attempt 1, and Pool 2 reclaims Attempt 1 as
   ``CANCELLED + RECOVERED`` naming Worker 1's exact holder and executes
   Attempt 2 to ``COMPLETED`` with zero overlap.
2. Definitive refusal from real PostgreSQL after competing recovery:
   Worker 1's lease lapses while paused, Pool 2 reclaims Attempt 1 in
   PostgreSQL, and Worker 1's next ``renew_lease`` hits real PostgreSQL and
   raises ``InvalidLifecycleTransition``. Worker 1 stops immediately via the
   lapse path, initiates zero further downstream effects, never retries on the
   stale token, and leaves canonical recovery's lifecycle intact.

Skipped locally when ``MAISTRO_TEST_PG_DSN`` is unset; ``MAISTRO_REQUIRE_PG_LEGS=1``
(set in CI's PostgreSQL 17/18 matrix) turns a missing DSN or missing ``asyncpg``
into a hard test failure rather than a silent skip.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from maistro.graph import Graph, Node
from maistro.persistence import _register_json_codecs
from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.runs.execution import AttemptExecutionService, ExecutionLeaseLapsed
from maistro.runs.lifecycle import reclaimed_attempt_error
from maistro.runs.model import AttemptStatus, CancellationCause, RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.runtime import PythonExecutionRuntime
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import POSTGRES_DSN_ENV, postgres_dsn, provision_workspace

try:
    import asyncpg
except ImportError:  # pragma: no cover - guarded by _require_postgres
    asyncpg = None


def _require_postgres() -> tuple[str, Any]:
    dsn = postgres_dsn()
    require = bool(os.environ.get("MAISTRO_REQUIRE_PG_LEGS"))
    if not dsn:
        if require:
            pytest.fail(
                f"MAISTRO_REQUIRE_PG_LEGS is set but {POSTGRES_DSN_ENV} is empty: "
                "a skipped PostgreSQL lease-lapse leg is untested, not passing (#2678)"
            )
        pytest.skip(f"set {POSTGRES_DSN_ENV} to a migrated PostgreSQL database to run this")
    if asyncpg is None:
        if require:
            pytest.fail("MAISTRO_REQUIRE_PG_LEGS is set but asyncpg is unavailable (#2678)")
        pytest.skip("asyncpg is required for PostgreSQL tests")
    return dsn, asyncpg


async def _make_pool(dsn: str, driver: Any) -> Any:
    return await driver.create_pool(dsn, min_size=1, max_size=2, init=_register_json_codecs)


async def _prepare_running_node_run(pool: Any) -> tuple[PgRunStore, str, str]:
    workspace_id = f"ws-lease-2678-{uuid4().hex[:10]}"
    await provision_workspace(pool, workspace_id)
    projects = PgProjectScopeStore(pool)
    root = await projects.create_root(workspace_id)
    project = await projects.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name="Lease Lapse PG",
    )
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name="Lease lapse proof",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    store = PgRunStore(pool, project_store=projects)
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    return store, run.run_id, node_run.node_run_id


@pytest.mark.asyncio
async def test_blocked_renewal_behind_fault_barrier_stops_effects_while_second_worker_reclaims_on_postgres() -> (
    None
):
    """Independent PG pools: blocked renewal stops stale worker before second worker executes."""
    dsn, driver = _require_postgres()
    pool_worker1 = await _make_pool(dsn, driver)
    pool_worker2 = await _make_pool(dsn, driver)
    pool_witness = await _make_pool(dsn, driver)
    try:
        store1, run_id, node_run_id = await _prepare_running_node_run(pool_worker1)
        store2 = PgRunStore(pool_worker2, project_store=PgProjectScopeStore(pool_worker2))
        witness = PgRunStore(pool_witness, project_store=PgProjectScopeStore(pool_witness))

        ttl = timedelta(seconds=0.35)
        service1 = AttemptExecutionService(
            store=store1,
            runtime=PythonExecutionRuntime(),
            lease_ttl=ttl,
        )
        service2 = AttemptExecutionService(
            store=store2,
            runtime=PythonExecutionRuntime(),
            lease_ttl=ttl,
        )

        renewal_blocked = asyncio.Event()
        release_barrier = asyncio.Event()
        worker1_started = asyncio.Event()
        worker1_effects: list[datetime] = []
        worker2_effects: list[datetime] = []

        async def _fault_barrier_renew(*_args: Any, **_kwargs: Any) -> Any:
            renewal_blocked.set()
            try:
                await release_barrier.wait()
            except asyncio.CancelledError:
                # Cancellation-resistant barrier simulates a hung socket/driver teardown.
                await release_barrier.wait()
            raise ConnectionError("fault barrier released after lapse")

        store1.renew_lease = _fault_barrier_renew  # type: ignore[method-assign]

        async def _worker1_work(*_args: Any, **_kwargs: Any) -> str:
            worker1_started.set()
            while True:
                worker1_effects.append(datetime.now(UTC))
                await asyncio.sleep(0.015)

        worker1_task = asyncio.create_task(
            service1.execute(
                node_run_id,
                {"worker": 1},
                {},
                executor=_worker1_work,
                executor_id="pg-stale-worker-1",
            )
        )
        await asyncio.wait_for(worker1_started.wait(), timeout=10.0)
        await asyncio.wait_for(renewal_blocked.wait(), timeout=10.0)

        attempts_before = await witness.list_attempts(node_run_id)
        assert len(attempts_before) == 1
        attempt1 = attempts_before[0]
        assert attempt1.status is AttemptStatus.RUNNING
        assert attempt1.execution_lease is not None
        assert attempt1.execution_lease.expires_at is not None
        lease_expires_at = attempt1.execution_lease.expires_at
        holder_before = attempt1.execution_lease.holder

        # Worker 1 must unwind with ExecutionLeaseLapsed by expiry without waiting
        # for the cancellation-resistant fault barrier to release.
        with pytest.raises(ExecutionLeaseLapsed):
            await asyncio.wait_for(worker1_task, timeout=5.0)
        worker1_stopped_at = datetime.now(UTC)

        # Wait out any sub-millisecond remainder until the durable lease is past due,
        # then have the independent second pool reclaim and execute Attempt 2.
        wait_remaining = (lease_expires_at - datetime.now(UTC)).total_seconds()
        if wait_remaining > 0:
            await asyncio.sleep(wait_remaining + 0.02)

        reclaimed = await store2.reclaim_expired_attempts()
        assert attempt1.attempt_id in [item.attempt_id for item in reclaimed]
        await store2.apply_recovered_attempt_disposition(attempt1.attempt_id)

        settled1 = await witness.get_attempt(attempt1.attempt_id)
        assert settled1 is not None
        assert settled1.status is AttemptStatus.CANCELLED
        assert settled1.cancellation_cause is CancellationCause.RECOVERED
        assert settled1.error == reclaimed_attempt_error(holder_before)

        # Second worker runs cleanly on the parked NodeRun.
        await store2.transition_run(run_id, RunStatus.QUEUED)
        await store2.transition_run(run_id, RunStatus.RUNNING)
        await store2.transition_node_run(node_run_id, RunStatus.QUEUED)
        await store2.transition_node_run(node_run_id, RunStatus.RUNNING)

        async def _worker2_work(*_args: Any, **_kwargs: Any) -> dict[str, str]:
            worker2_effects.append(datetime.now(UTC))
            return {"winner": "pg-worker-2"}

        attempt2 = await service2.execute(
            node_run_id,
            {"worker": 2},
            {},
            executor=_worker2_work,
            executor_id="pg-worker-2",
        )
        assert attempt2.status is AttemptStatus.COMPLETED
        assert worker1_effects, "worker 1 should have initiated effects before its lease lapsed"
        assert worker2_effects, "worker 2 should have executed after reclamation"
        assert max(worker1_effects) <= worker1_stopped_at
        assert max(worker1_effects) <= min(worker2_effects), (
            "stale worker initiated a downstream effect after competing recovery started worker 2"
        )
        release_barrier.set()
    finally:
        await pool_witness.close()
        await pool_worker2.close()
        await pool_worker1.close()


@pytest.mark.asyncio
async def test_definitive_refusal_from_competing_postgres_recovery_stops_stale_holder_effects() -> (
    None
):
    """Independent PG pools: definitive refusal from real PG stops stale worker immediately."""
    dsn, driver = _require_postgres()
    pool_worker1 = await _make_pool(dsn, driver)
    pool_reclaimer = await _make_pool(dsn, driver)
    pool_witness = await _make_pool(dsn, driver)
    try:
        store1, _run_id, node_run_id = await _prepare_running_node_run(pool_worker1)
        store2 = PgRunStore(pool_reclaimer, project_store=PgProjectScopeStore(pool_reclaimer))
        witness = PgRunStore(pool_witness, project_store=PgProjectScopeStore(pool_witness))

        ttl = timedelta(seconds=1.2)
        service1 = AttemptExecutionService(
            store=store1,
            runtime=PythonExecutionRuntime(),
            lease_ttl=ttl,
        )

        worker1_started = asyncio.Event()
        first_renew_entered = asyncio.Event()
        allow_real_pg_renew = asyncio.Event()
        renew_calls = 0
        effects_after_refusal = 0
        refusal_observed = False
        real_pg_renew = store1.renew_lease

        async def _gated_real_pg_renew(attempt_id: str, **kwargs: Any) -> Any:
            nonlocal renew_calls, refusal_observed
            renew_calls += 1
            first_renew_entered.set()
            await allow_real_pg_renew.wait()
            try:
                return await real_pg_renew(attempt_id, **kwargs)
            except Exception:
                refusal_observed = True
                raise

        store1.renew_lease = _gated_real_pg_renew  # type: ignore[method-assign]

        async def _worker1_work(*_args: Any, **_kwargs: Any) -> str:
            nonlocal effects_after_refusal
            worker1_started.set()
            while True:
                await asyncio.sleep(0.15)
                if refusal_observed:
                    effects_after_refusal += 1

        worker1_task = asyncio.create_task(
            service1.execute(
                node_run_id,
                {"worker": 1},
                {},
                executor=_worker1_work,
                executor_id="pg-refused-worker-1",
            )
        )
        await asyncio.wait_for(worker1_started.wait(), timeout=10.0)
        await asyncio.wait_for(first_renew_entered.wait(), timeout=10.0)

        attempt1 = (await witness.list_attempts(node_run_id))[0]
        assert attempt1.execution_lease is not None
        assert attempt1.execution_lease.expires_at is not None

        # Competing reclaimer settles Attempt 1 in PostgreSQL once past expiry
        # (using explicit `now` past expires_at so the real PG row transitions
        # to CANCELLED + RECOVERED while Worker 1's local deadline is still live).
        reclaimed = await store2.reclaim_expired_attempts(
            now=attempt1.execution_lease.expires_at + timedelta(seconds=1)
        )
        assert [item.attempt_id for item in reclaimed] == [attempt1.attempt_id]
        await store2.apply_recovered_attempt_disposition(attempt1.attempt_id)

        # Now let Worker 1's renewal hit real PostgreSQL — PG refuses with
        # InvalidLifecycleTransition and Worker 1 must stop immediately.
        allow_real_pg_renew.set()
        with pytest.raises(ExecutionLeaseLapsed) as caught:
            await asyncio.wait_for(worker1_task, timeout=5.0)
        assert "InvalidLifecycleTransition" in str(caught.value)
        assert renew_calls == 1, "must not retry renew_lease on a definitively refused token"
        assert effects_after_refusal == 0, (
            "stale worker must stop immediately on definitive PostgreSQL refusal"
        )

        settled = await witness.get_attempt(attempt1.attempt_id)
        assert settled is not None
        assert settled.status is AttemptStatus.CANCELLED
        assert settled.cancellation_cause is CancellationCause.RECOVERED
        assert settled.error == reclaimed_attempt_error(attempt1.execution_lease.holder)
    finally:
        await pool_witness.close()
        await pool_reclaimer.close()
        await pool_worker1.close()
