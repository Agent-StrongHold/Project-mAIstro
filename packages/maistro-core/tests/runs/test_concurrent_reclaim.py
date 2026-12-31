"""Two recovery replicas divide expired Attempts and reclaim each one once (#3381).

A sequential second sweep already returns nothing. That does not show two
replicas sweeping at the same moment. PostgreSQL uses two pools so the
``FOR UPDATE SKIP LOCKED`` claim is the thing under test.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest

from maistro.graph import Graph, Node
from maistro.runs.model import AttemptStatus, CancellationCause, RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.runs.store import RunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import postgres_dsn

pytestmark = [pytest.mark.contract("behavioral")]

_ATTEMPTS = 4


async def _expired_attempts(store: RunStore, workspace: str, project_id: str) -> list[str]:
    ids: list[str] = []
    for index in range(_ATTEMPTS):
        graph = Graph(
            workspace_id=workspace,
            project_id=project_id,
            name=f"replica-{index}",
            nodes=[Node(node_id="step", node_type="agent")],
        )
        run = await store.create_run(
            graph,
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await store.transition_run(run.run_id, RunStatus.RUNNING)
        node_run = await store.create_node_run(run.run_id, node_id="step")
        await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
        await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        attempt = await store.create_attempt(
            node_run.node_run_id,
            lease_holder=f"worker-{index}",
            lease_ttl=timedelta(seconds=30),
        )
        assert attempt.execution_lease is not None
        await store.transition_attempt(
            attempt.attempt_id,
            AttemptStatus.RUNNING,
            fencing_token=attempt.execution_lease.fencing_token,
        )
        ids.append(attempt.attempt_id)
    return ids


async def _second_postgres_store() -> tuple[Any, PgRunStore]:
    import asyncpg

    from maistro.persistence import _register_json_codecs
    from maistro.projects.pg_scope_store import PgProjectScopeStore

    pool = await asyncpg.create_pool(
        postgres_dsn(), min_size=1, max_size=2, init=_register_json_codecs
    )
    return pool, PgRunStore(pool, project_store=PgProjectScopeStore(pool))


async def test_two_replicas_reclaim_each_expired_attempt_once(spine: Any) -> None:
    store, workspace, project_id = spine
    attempt_ids = await _expired_attempts(store, workspace, project_id)
    expiries = []
    for attempt_id in attempt_ids:
        attempt = await store.get_attempt(attempt_id)
        assert attempt is not None and attempt.execution_lease is not None
        assert attempt.execution_lease.expires_at is not None
        expiries.append(attempt.execution_lease.expires_at)
    moment = max(expiries) + timedelta(seconds=1)

    other_pool = None
    other: RunStore = store
    if isinstance(store, PgRunStore):
        other_pool, other = await _second_postgres_store()
    try:
        left, right = await asyncio.gather(
            store.reclaim_expired_attempts(now=moment, limit=_ATTEMPTS),
            other.reclaim_expired_attempts(now=moment, limit=_ATTEMPTS),
        )
    finally:
        if other_pool is not None:
            await other_pool.close()

    claimed = [attempt.attempt_id for attempt in (*left, *right)]
    assert sorted(claimed) == sorted(attempt_ids)
    assert len(claimed) == len(set(claimed))
    for attempt_id in attempt_ids:
        settled = await store.get_attempt(attempt_id)
        assert settled is not None
        assert settled.status is AttemptStatus.CANCELLED
        assert settled.cancellation_cause is CancellationCause.RECOVERED
    assert await store.reclaim_expired_attempts(now=moment, limit=_ATTEMPTS) == []
