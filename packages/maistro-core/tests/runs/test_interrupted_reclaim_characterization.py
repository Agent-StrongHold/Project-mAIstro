"""Characterize recovery interrupted after physical reclaim, before reconciliation (#1863 / #232 P5a)."""

# The ``postgres`` legs are the #232 R1 proof boundary (#232 dispatch scope, R1):
# the same two nodes run against the real ``PgRunStore`` on pools this test
# process built itself — the "crashed" walker and the recovery replica share no
# connection, transaction or cached object, and every post-crash read is an
# independent committed read on the replica's own pool. Memory/SQLite reopen
# already proved the same window on the other supported backends; PostgreSQL is
# the canonical durability target, so the interrupted-reclaim characterization
# must hold there too. No subprocess harness and no production change: the
# recovery seams are the shipped ones.

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from maistro.container import Container, create_container
from maistro.graph import Graph, Node
from maistro.runs.model import Attempt, AttemptStatus, CancellationCause, RunStatus
from maistro.runs.reconciliation import AttemptLifecycleReconciler
from maistro.runs.recovered_disposition import is_typed_recovered_attempt
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID, grant_workspace_membership
from maistro.types.config import AgentConfig


class _InjectedCrash(BaseException):
    """Simulate process loss after reclaim committed but before reconciliation."""


def _config(backend: str, tmp_path: Path) -> AgentConfig:
    database_url = "memory://"
    if backend == "sqlite":
        database_url = f"sqlite:///{tmp_path / 'interrupted-reclaim.sqlite3'}"
    return AgentConfig(router_api_key="test-key", database_url=database_url)


async def _running_leased_attempt(
    container: Container, *, workspace: str
) -> tuple[str, str, Attempt]:
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    await grant_workspace_membership(container.workspace_store, workspace)
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="interrupted reclaim",
        nodes=[Node(node_id="step", node_type="test.interrupted_reclaim")],
    )
    run = await container.run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    await container.run_store.transition_run(run.run_id, RunStatus.RUNNING)
    node_run = await container.run_store.create_node_run(run.run_id, node_id="step")
    await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    attempt = await container.run_store.create_attempt(
        node_run.node_run_id,
        executor_id="worker-1",
        lease_holder="worker-1",
        lease_ttl=timedelta(seconds=30),
    )
    assert attempt.execution_lease is not None
    attempt = await container.run_store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=attempt.execution_lease.fencing_token,
    )
    assert attempt.execution_lease is not None
    assert attempt.execution_lease.expires_at is not None
    return run.run_id, node_run.node_run_id, attempt


async def _interrupt_after_reclaim(
    container: Container,
    attempt: Attempt,
    monkeypatch: pytest.MonkeyPatch,
) -> Attempt:
    assert attempt.execution_lease is not None
    assert attempt.execution_lease.expires_at is not None
    expired_at = attempt.execution_lease.expires_at + timedelta(seconds=1)
    original = container.run_store.reclaim_expired_attempts
    observed: list[tuple[str, AttemptStatus]] = []

    async def crash_after_commit(**kwargs: Any) -> list[Attempt]:
        reclaimed = await original(**kwargs)
        observed.extend((item.attempt_id, item.status) for item in reclaimed)
        raise _InjectedCrash

    monkeypatch.setattr(container.run_store, "reclaim_expired_attempts", crash_after_commit)
    with pytest.raises(_InjectedCrash):
        await container.recover_abandoned_attempts(now=expired_at, limit=1)
    monkeypatch.undo()

    assert observed == [(attempt.attempt_id, AttemptStatus.CANCELLED)]
    persisted = await container.run_store.get_attempt(attempt.attempt_id)
    assert persisted is not None
    assert persisted.status is AttemptStatus.CANCELLED
    assert is_typed_recovered_attempt(persisted)
    assert persisted.execution_lease == attempt.execution_lease
    assert persisted.ordinal == attempt.ordinal
    return persisted


async def _fresh_owner(
    backend: str,
    config: AgentConfig,
    prior: Container,
    retained_store: Any,
) -> Container:
    await prior.aclose()
    fresh = await create_container(config)
    if backend == "memory":
        fresh.run_store = retained_store
    return fresh


async def _fresh_pg_pool() -> Any:
    """A pool this test process built itself, as a restarted worker would.

    Not the shared ``pg_pool`` fixture: the R1 boundary is that recovery shares
    no connection with the walker whose process was lost, exactly like the
    shipped ``_fresh_pool`` harness in ``test_pg_spine_crash_windows.py``.
    """
    asyncpg = pytest.importorskip("asyncpg")
    from maistro.persistence import _register_json_codecs
    from maistro.testing.postgres import postgres_dsn

    dsn = postgres_dsn()
    assert dsn, "caller must skip when no PostgreSQL is configured"
    return await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_register_json_codecs)


def _wire_pg_stores(container: Container, pool: Any) -> None:
    """Aim one container's spine stores at the real ``PgRunStore`` on ``pool``.

    Unrelated Container services stay memory-backed; every recovery lifecycle
    read and write goes through the production PostgreSQL store on this pool,
    the same replica shape ``test_pg_spine_crash_windows.py`` ships. Workspace
    and Project scoping live on the same pool so admission sees one authority.
    """
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.runs.pg_store import PgRunStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    projects = PgProjectScopeStore(pool)
    container.project_scope_store = projects
    container.workspace_store = PgWorkspaceStore(pool, project_store=projects)
    container.run_store = PgRunStore(pool, project_store=projects)


def _skip_postgres_without_dsn(backend: str, pg_pool: Any) -> None:
    if backend == "postgres" and pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")


@pytest.mark.parametrize("backend", ["memory", "sqlite", "postgres"])
async def test_recovery_tick_rediscovers_reclaim_committed_before_reconcile(
    backend: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pg_pool: Any,
) -> None:
    _skip_postgres_without_dsn(backend, pg_pool)
    config = _config(backend, tmp_path)
    first = await create_container(config)
    fresh: Container | None = None
    walker_pool: Any = None
    recovery_pool: Any = None
    try:
        if backend == "postgres":
            walker_pool = await _fresh_pg_pool()
            _wire_pg_stores(first, walker_pool)
        run_id, node_run_id, attempt = await _running_leased_attempt(
            first, workspace=f"ws-interrupted-reclaim-{backend}"
        )
        retained_store = first.run_store
        cancelled = await _interrupt_after_reclaim(first, attempt, monkeypatch)

        before_run = await retained_store.get_run(run_id)
        before_node = await retained_store.get_node_run(node_run_id)
        assert before_run is not None and before_run.status is RunStatus.RUNNING
        assert before_node is not None and before_node.status is RunStatus.RUNNING

        fresh = await _fresh_owner(backend, config, first, retained_store)
        if backend == "postgres":
            # Process loss: the walker's pool is dead before anything recovery
            # reads, so the pre-tick check below is an independent committed
            # read on the fresh replica's own pool.
            await walker_pool.close()
            walker_pool = None
            recovery_pool = await _fresh_pg_pool()
            _wire_pg_stores(fresh, recovery_pool)
        first = fresh
        stored_before_tick = await fresh.run_store.get_attempt(attempt.attempt_id)
        assert stored_before_tick == cancelled

        # Rediscovery parks via disposition; parking is not a settlement (#1850).
        assert (
            await fresh.recover_abandoned_attempts(
                now=attempt.execution_lease.expires_at + timedelta(seconds=2), limit=1
            )
            == 0
        )

        recovered_run = await fresh.run_store.get_run(run_id)
        recovered_node = await fresh.run_store.get_node_run(node_run_id)
        recovered_attempt = await fresh.run_store.get_attempt(attempt.attempt_id)

        assert recovered_run is not None and recovered_run.status is RunStatus.WAITING
        assert recovered_node is not None and recovered_node.status is RunStatus.WAITING
        assert recovered_attempt == cancelled
        assert await fresh.run_store.list_attempts(node_run_id) == [cancelled]

        snapshot = (
            recovered_run.model_dump(mode="json"),
            recovered_node.model_dump(mode="json"),
            recovered_attempt.model_dump(mode="json"),
        )
        assert await fresh.recover_abandoned_attempts(limit=1) == 0
        after_run = await fresh.run_store.get_run(run_id)
        after_node = await fresh.run_store.get_node_run(node_run_id)
        after_attempt = await fresh.run_store.get_attempt(attempt.attempt_id)
        assert after_run is not None and after_node is not None and after_attempt is not None
        assert (
            after_run.model_dump(mode="json"),
            after_node.model_dump(mode="json"),
            after_attempt.model_dump(mode="json"),
        ) == snapshot
    finally:
        await first.aclose()
        if fresh is not None and fresh is not first:
            await fresh.aclose()
        if walker_pool is not None:
            await walker_pool.close()
        if recovery_pool is not None:
            await recovery_pool.close()


@pytest.mark.parametrize("backend", ["memory", "sqlite", "postgres"])
async def test_explicit_recovered_reconcile_parks_same_reclaimed_evidence(
    backend: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pg_pool: Any,
) -> None:
    _skip_postgres_without_dsn(backend, pg_pool)
    config = _config(backend, tmp_path)
    first = await create_container(config)
    fresh: Container | None = None
    walker_pool: Any = None
    recovery_pool: Any = None
    try:
        if backend == "postgres":
            walker_pool = await _fresh_pg_pool()
            _wire_pg_stores(first, walker_pool)
        run_id, node_run_id, attempt = await _running_leased_attempt(
            first, workspace=f"ws-reclaim-positive-control-{backend}"
        )
        retained_store = first.run_store
        cancelled = await _interrupt_after_reclaim(first, attempt, monkeypatch)

        fresh = await _fresh_owner(backend, config, first, retained_store)
        if backend == "postgres":
            # Process loss before the explicit reconcile: the reload below is
            # an independent committed read on the fresh replica's own pool.
            await walker_pool.close()
            walker_pool = None
            recovery_pool = await _fresh_pg_pool()
            _wire_pg_stores(fresh, recovery_pool)
        first = fresh
        reloaded = await fresh.run_store.get_attempt(attempt.attempt_id)
        assert reloaded == cancelled

        parked = await AttemptLifecycleReconciler(fresh.run_store).reconcile(
            reloaded, cancellation=CancellationCause.RECOVERED
        )

        recovered_run = await fresh.run_store.get_run(run_id)
        persisted_attempt = await fresh.run_store.get_attempt(attempt.attempt_id)
        assert parked.node_run_id == node_run_id
        assert parked.status is RunStatus.WAITING
        assert recovered_run is not None and recovered_run.status is RunStatus.WAITING
        assert persisted_attempt == cancelled
        assert await fresh.run_store.list_attempts(node_run_id) == [cancelled]
    finally:
        await first.aclose()
        if fresh is not None and fresh is not first:
            await fresh.aclose()
        if walker_pool is not None:
            await walker_pool.close()
        if recovery_pool is not None:
            await recovery_pool.close()
