"""Fair deadline progress across Workspace filters (#3123).

`CanonicalDurableRunStore.list_hitl_due` used to slice one global due-index
prefix at the caller's limit and only then apply the caller's authorization:
six doublings of that prefix (``_CANDIDATE_PAGES``) read at most 64x the
requested work from the top of the index on every tick, so an authorized row
behind 32 earlier foreign or denied rows was never assembled at ``limit=1`` —
permanently, because every tick re-read the same prefix. The defect is the
same bounded-prefix starvation class #1056/#1109 fixed on their own seams, one
layer down: eligibility (here, Workspace scope and the live membership
predicate) must be applied to indexed candidates *before* the limit, and the
rows it rejects must be paged past with a keyset cursor whose position
outlives the tick, so the per-tick inspection bound is a pace rather than a
ceiling.

These tests run the expiry seam end to end — through `expire_hitl_pauses`, the
entrypoint the shipped ``POST /v1/hitl/expire`` route drives — against all
three continuation backends, for the same reason `test_hitl_paused_index` does:
the fix is a statement about keyset ordering and cursor comparison, and each
backend orders and compares the ``(hitl_deadline_at, run_id)`` cursor its own
way. The canonical Run stays the settlement authority throughout: no test
below asserts anything a settlement fence (version regression, terminal
status) does not itself enforce.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
import pytest

from maistro.graph import Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    HitlAuthorization,
    HitlDelegationEvidence,
    RunStatus,
    expire_hitl_pauses,
)
from maistro.graph.durable_runs.continuation import (
    GraphContinuation,
    GraphContinuationStore,
    InMemoryGraphContinuationStore,
    SqliteGraphContinuationStore,
)
from maistro.graph.durable_runs.fair_scan import DEFAULT_MAX_INSPECTED, cursor_time
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.projects.scope_store import InMemoryProjectScopeStore, ProjectScopeStore
from maistro.runs import InMemoryRunStore
from maistro.runs.model import NodeRun
from maistro.runs.store import RunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

pytestmark = [pytest.mark.contract("behavioral")]

WORKSPACE = "workspace-hitl-due-fair"
DENIED_WORKSPACE = "workspace-hitl-due-fair-denied"
FOREIGN_WORKSPACE = "workspace-hitl-due-fair-foreign"
BASE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
DEADLINE = BASE + timedelta(hours=1)
NOW = DEADLINE + timedelta(seconds=1)


async def _allow(principal: str, workspace_id: str) -> bool:
    """Live membership for every scoped Workspace except the denied one."""
    return workspace_id != DENIED_WORKSPACE


def _authorization() -> HitlAuthorization:
    return HitlAuthorization(
        effective_principal="test-hitl-operator",
        workspace_ids=frozenset({WORKSPACE, DENIED_WORKSPACE}),
        membership_check=_allow,
    )


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def continuations(
    request: pytest.FixtureRequest, tmp_path: Any, pg_pool: Any
) -> AsyncIterator[GraphContinuationStore]:
    """The due index behind the canonical store, on every shipped backend."""
    if request.param == "memory":
        yield InMemoryGraphContinuationStore()
        return
    if request.param == "sqlite":
        async with aiosqlite.connect(tmp_path / "continuations.db") as conn:
            store = SqliteGraphContinuationStore(conn)
            await store.ensure_schema()
            yield store
        return
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore

    yield PgGraphContinuationStore(pg_pool)


class _CountingContinuations:
    """Wrap a continuation store, counting the due-index rows handed to walks.

    The unbounded-scan evidence (#3123): with the fix, reaching a row behind
    a backlog costs reading that backlog once, not re-reading a growing
    prefix of it on every widening iteration of every tick.
    """

    def __init__(self, inner: GraphContinuationStore) -> None:
        self._inner = inner
        self.due_reads = 0
        self.due_rows_read = 0

    async def list_hitl_due_run_ids(
        self, *, now: datetime, limit: int = 100, after: tuple[str, str] | None = None
    ) -> list[str]:
        self.due_reads += 1
        ids = await self._inner.list_hitl_due_run_ids(now=now, limit=limit, after=after)
        self.due_rows_read += len(ids)
        return ids

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def _fixture(
    continuations: GraphContinuationStore,
) -> tuple[ProjectScopeStore, RunStore, dict[str, str]]:
    """Use the same persistent scope and Run owners as the continuation index."""
    from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.runs.pg_store import PgRunStore
    from maistro.runs.sqlite_store import SqliteRunStore
    from maistro.testing.postgres import provision_workspace

    projects: ProjectScopeStore
    run_store: RunStore
    if isinstance(continuations, SqliteGraphContinuationStore):
        projects = SqliteProjectScopeStore(continuations._conn)
        await projects.ensure_schema()
        run_store = SqliteRunStore(continuations._conn, project_store=projects)
        await run_store.ensure_schema()
    elif isinstance(continuations, PgGraphContinuationStore):
        projects = PgProjectScopeStore(continuations._pool)
        for workspace_id in (WORKSPACE, DENIED_WORKSPACE, FOREIGN_WORKSPACE):
            await provision_workspace(continuations._pool, workspace_id)
        run_store = PgRunStore(continuations._pool, project_store=projects)
    else:
        projects = InMemoryProjectScopeStore()
        run_store = InMemoryRunStore(project_store=projects)
    project_ids = {}
    for workspace_id in (WORKSPACE, DENIED_WORKSPACE, FOREIGN_WORKSPACE):
        root = await projects.create_root(workspace_id)
        project = await projects.create(
            workspace_id=workspace_id, parent_project_id=root.project_id, name="Deadline fairness"
        )
        project_ids[workspace_id] = project.project_id
    return projects, run_store, project_ids


@asynccontextmanager
async def _independent_store(
    run_store: RunStore, continuations: GraphContinuationStore
) -> AsyncIterator[CanonicalDurableRunStore]:
    """Cold adapters over independent database connections, without shared locks/caches."""
    from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.runs.pg_store import PgRunStore
    from maistro.runs.sqlite_store import SqliteRunStore

    if isinstance(continuations, SqliteGraphContinuationStore):
        async with continuations._conn.execute("PRAGMA database_list") as cursor:
            path = (await cursor.fetchone())[2]
        async with aiosqlite.connect(path) as conn:
            projects = SqliteProjectScopeStore(conn)
            await projects.ensure_schema()
            runs = SqliteRunStore(conn, project_store=projects)
            await runs.ensure_schema()
            index = SqliteGraphContinuationStore(conn)
            await index.ensure_schema()
            yield CanonicalDurableRunStore(runs, index)
    elif isinstance(continuations, PgGraphContinuationStore):
        import asyncpg

        from maistro.persistence import _register_json_codecs
        from maistro.testing.postgres import postgres_dsn

        pool = await asyncpg.create_pool(
            postgres_dsn(), min_size=1, max_size=4, init=_register_json_codecs
        )
        try:
            yield CanonicalDurableRunStore(
                PgRunStore(pool, project_store=PgProjectScopeStore(pool)),
                PgGraphContinuationStore(pool),
            )
        finally:
            await pool.close()
    else:
        yield CanonicalDurableRunStore(run_store, continuations)


async def _plant_due_row(
    run_store: RunStore,
    continuations: GraphContinuationStore,
    *,
    workspace_id: str,
    project_id: str,
    deadline: datetime,
) -> str:
    """One canonical spine Run paused on an elapsed human pause.

    Planted the way persistence writes them — the Run on the spine, the pause
    facts in the frontier, the deadline projection denormalized beside them —
    so the expiry walk meets exactly the rows production meets.
    """
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="deadline fairness",
        nodes=[Node(node_id="ask", node_type="human.ask_question")],
    )
    admitted = await run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    run = await run_store.transition_run(admitted.run_id, RunStatus.RUNNING)
    run = await run_store.transition_run(run.run_id, RunStatus.PAUSED)
    node_run = await run_store.create_node_run(run.run_id, node_id="ask")
    await run_store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    await run_store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    await run_store.transition_node_run(node_run.node_run_id, RunStatus.PAUSED)
    run = await run_store.get_run(run.run_id)
    assert run is not None
    node_runs: tuple[NodeRun, ...] = tuple(await run_store.list_node_runs(run.run_id))
    state = GraphExecutionState(
        run_id=run.run_id,
        active_node_ids=("ask",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "ask": {
                    "kind": "hitl",
                    "metadata": {"question": "Ship it?"},
                    "paused_at": BASE.isoformat(),
                    "resume_at": deadline.isoformat(),
                }
            },
        },
    )
    record = DurableRunRecord(run=run, graph_state=state, node_runs=node_runs, version=1)
    await continuations.create(GraphContinuation.of(record))
    return run.run_id


async def _plant_backlog(
    run_store: RunStore,
    continuations: GraphContinuationStore,
    project_ids: dict[str, str],
    *,
    foreign: int,
    denied: int,
) -> str:
    """``foreign + denied`` due rows ahead of one eligible row, in deadline order.

    The rejected rows share one earlier deadline — a tie group the walk must
    page through — so they deterministically sort ahead of the eligible row
    however the backend breaks the tie. Returns the eligible run's id.
    """
    rejected_deadline = DEADLINE - timedelta(seconds=1)
    for _ in range(foreign):
        await _plant_due_row(
            run_store,
            continuations,
            workspace_id=FOREIGN_WORKSPACE,
            project_id=project_ids[FOREIGN_WORKSPACE],
            deadline=rejected_deadline,
        )
    for _ in range(denied):
        await _plant_due_row(
            run_store,
            continuations,
            workspace_id=DENIED_WORKSPACE,
            project_id=project_ids[DENIED_WORKSPACE],
            deadline=rejected_deadline,
        )
    return await _plant_due_row(
        run_store,
        continuations,
        workspace_id=WORKSPACE,
        project_id=project_ids[WORKSPACE],
        deadline=DEADLINE,
    )


async def _foreign_run_ids(run_store: RunStore, continuations: GraphContinuationStore) -> list[str]:
    rows = await continuations.list_hitl_due_run_ids(now=NOW, limit=100_000)
    foreign: list[str] = []
    for run_id in rows:
        run = await run_store.get_run(run_id)
        if run is not None and run.workspace_id == FOREIGN_WORKSPACE:
            foreign.append(run_id)
    return foreign


async def test_thirty_two_foreign_and_denied_rows_cannot_hide_the_eligible_row(
    continuations: GraphContinuationStore,
) -> None:
    """32 earlier foreign or denied due rows, tied deadlines, limit one, one tick.

    The authorized row 33 is reached on the first tick: the authorization
    scope is applied to indexed candidates before the limit, and the rejected
    prefix — foreign Workspaces and Workspaces the live membership predicate
    denies — is paged past, not re-read.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    store = CanonicalDurableRunStore(run_store, continuations)
    eligible_id = await _plant_backlog(
        run_store,
        continuations,
        project_ids,
        foreign=24,
        denied=8,
    )
    foreign_ids = await _foreign_run_ids(run_store, continuations)
    assert len(foreign_ids) == 24

    due = await store.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)

    assert [record.run_id for record in due] == [eligible_id]
    # Zero foreign settlements: discovery mutated nothing it rejected.
    for foreign_id in foreign_ids:
        run = await run_store.get_run(foreign_id)
        assert run is not None and run.status is RunStatus.PAUSED


async def test_tied_deadlines_walk_the_whole_tie_group_in_run_id_order(
    continuations: GraphContinuationStore,
) -> None:
    """Tied deadlines page by (deadline, run_id), skipping nothing.

    Six eligible rows share one deadline (behind a tied rejection prefix).
    Walking them one per tick must return each exactly once, in the index's
    own run-id order inside the tie group — a cursor that compared only the
    deadline would re-offer the whole group forever.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    store = CanonicalDurableRunStore(run_store, continuations)
    planted = [
        await _plant_backlog(
            run_store,
            continuations,
            project_ids,
            foreign=2,
            denied=0,
        )
    ]
    planted.extend(
        [
            await _plant_due_row(
                run_store,
                continuations,
                workspace_id=WORKSPACE,
                project_id=project_ids[WORKSPACE],
                deadline=DEADLINE,
            )
            for _ in range(5)
        ]
    )
    expected_order = sorted(planted)

    seen: list[str] = []
    for _ in range(len(expected_order)):
        due = await store.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)
        assert len(due) == 1
        seen.append(due[0].run_id)

    assert seen == expected_order


async def test_due_index_keyset_pages_forward_inside_a_tie_group(
    continuations: GraphContinuationStore,
) -> None:
    """The backend cursor is the store's own keyset spelling: strictly after,
    per page, no skips and no repeats inside one deadline."""
    _projects, run_store, project_ids = await _fixture(continuations)
    ids = [
        await _plant_due_row(
            run_store,
            continuations,
            workspace_id=WORKSPACE,
            project_id=project_ids[WORKSPACE],
            deadline=DEADLINE,
        )
        for _ in range(4)
    ]
    ordered = sorted(ids)

    page = await continuations.list_hitl_due_run_ids(now=NOW, limit=2)
    assert page == ordered[:2]

    rest = await continuations.list_hitl_due_run_ids(
        now=NOW,
        limit=2,
        after=(cursor_time(DEADLINE), ordered[1]),
    )
    assert rest == ordered[2:]


@pytest.mark.parametrize("prefix", [32, 3_200])
@pytest.mark.parametrize("rejected", ["foreign", "denied"])
async def test_rejected_rows_reach_the_eligible_row_in_bounded_ticks(
    continuations: GraphContinuationStore,
    prefix: int,
    rejected: str,
) -> None:
    """Expiry reaches 32/3,200 foreign or denied rows within the keyset bound.

    ``expire_hitl_pauses`` — the entrypoint the shipped ``POST /v1/hitl/expire``
    route drives — must settle the eligible row within the keyset-page count
    plus one tick, with at most DEFAULT_MAX_INSPECTED index rows read per tick.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    counting = _CountingContinuations(continuations)
    store = CanonicalDurableRunStore(run_store, counting)
    eligible_id = await _plant_backlog(
        run_store,
        counting,
        project_ids,
        foreign=prefix if rejected == "foreign" else 0,
        denied=prefix if rejected == "denied" else 0,
    )
    rejected_ids = [
        run_id
        for run_id in await continuations.list_hitl_due_run_ids(now=NOW, limit=prefix + 1)
        if run_id != eligible_id
    ]
    assert len(rejected_ids) == prefix

    reads_before = counting.due_rows_read

    settled_ids: list[str] = []
    ticks = 0
    while ticks < prefix // DEFAULT_MAX_INSPECTED + 2:
        ticks += 1
        tick_reads = counting.due_rows_read
        settled = await expire_hitl_pauses(
            store,
            limit=1,
            now=NOW,
            authorization=_authorization(),
        )
        assert counting.due_rows_read - tick_reads <= DEFAULT_MAX_INSPECTED
        if settled:
            settled_ids.extend(record.run_id for record in settled)
            break
    assert settled_ids == [eligible_id]
    # The walk resumes after the last inspected row, so the backlog costs
    # one pass, not a re-read per tick. This is stricter than pages + one tick.
    assert ticks <= prefix // DEFAULT_MAX_INSPECTED + 1
    # Linear evidence: every due row read at most once (plus page-boundary
    # slack) during the expiry ticks, across the whole scenario.
    assert counting.due_rows_read - reads_before <= prefix + 1 + 2 * 100
    # Zero foreign or denied settlements.
    for rejected_id in rejected_ids:
        run = await run_store.get_run(rejected_id)
        assert run is not None and run.status is RunStatus.PAUSED


@pytest.mark.parametrize("prefix", [32, 3_200])
@pytest.mark.parametrize("rejected", ["foreign", "denied"])
async def test_restart_reaches_the_eligible_row_within_bounded_ticks(
    continuations: GraphContinuationStore,
    prefix: int,
    rejected: str,
) -> None:
    """Cold scope/Run/continuation adapters retain reachability without a cursor.

    SQLite reopens the database file; PostgreSQL opens an independent pool.
    The new worker inherits no process-local scan position or store locks.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    eligible_id = await _plant_backlog(
        run_store,
        continuations,
        project_ids,
        foreign=prefix if rejected == "foreign" else 0,
        denied=prefix if rejected == "denied" else 0,
    )
    # Establish a position before restarting; the cold worker does not inherit it.
    before_restart = CanonicalDurableRunStore(run_store, continuations)
    await before_restart.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)
    async with _independent_store(run_store, continuations) as restarted:
        settled = []
        for _ in range(prefix // DEFAULT_MAX_INSPECTED + 1):
            settled = await expire_hitl_pauses(
                restarted, authorization=_authorization(), now=NOW, limit=1
            )
            if settled:
                break
        assert [record.run_id for record in settled] == [eligible_id]
    persisted = await run_store.get_run(eligible_id)
    assert persisted is not None and persisted.status is RunStatus.TIMED_OUT


@pytest.mark.parametrize("prefix", [32, 3_200])
@pytest.mark.parametrize("rejected", ["foreign", "denied"])
async def test_two_workers_converge_on_one_settlement(
    continuations: GraphContinuationStore,
    prefix: int,
    rejected: str,
) -> None:
    """Two workers over the same backends settle the due row once.

    Both walk the index and may offer the same candidate; the canonical
    settlement fence (continuation version regression / terminal status)
    makes exactly one timeout win and the other tick skip it.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    eligible_id = await _plant_backlog(
        run_store,
        continuations,
        project_ids,
        foreign=prefix if rejected == "foreign" else 0,
        denied=prefix if rejected == "denied" else 0,
    )
    authorization = _authorization()
    settled_ids: list[str] = []
    async with (
        _independent_store(run_store, continuations) as worker_a,
        _independent_store(run_store, continuations) as worker_b,
    ):
        for _ in range(prefix // DEFAULT_MAX_INSPECTED + 2):
            settled_a, settled_b = await asyncio.gather(
                expire_hitl_pauses(worker_a, limit=1, now=NOW, authorization=authorization),
                expire_hitl_pauses(worker_b, limit=1, now=NOW, authorization=authorization),
            )
            settled_ids.extend(record.run_id for record in [*settled_a, *settled_b])
    assert settled_ids == [eligible_id]
    settled_run = await run_store.get_run(eligible_id)
    assert settled_run is not None and settled_run.status is RunStatus.TIMED_OUT
    foreign_ids = await _foreign_run_ids(run_store, continuations)
    for foreign_id in foreign_ids:
        run = await run_store.get_run(foreign_id)
        assert run is not None and run.status is RunStatus.PAUSED


async def test_a_limit_stop_resumes_after_the_last_inspected_row(
    continuations: GraphContinuationStore,
) -> None:
    """A walk stopped by the limit mid-page does not skip the rest of the page.

    The cursor advances per inspected row, not per page: the next tick offers
    the rows behind the stop, in order, with no repeats.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    store = CanonicalDurableRunStore(run_store, continuations)
    planted = [
        await _plant_due_row(
            run_store,
            continuations,
            workspace_id=WORKSPACE,
            project_id=project_ids[WORKSPACE],
            deadline=DEADLINE,
        )
        for _ in range(3)
    ]
    expected_order = sorted(planted)

    first = await store.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)
    second = await store.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)
    third = await store.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)

    assert [first[0].run_id, second[0].run_id, third[0].run_id] == expected_order


async def test_expiry_discovery_does_not_consume_delegated_evidence(
    continuations: GraphContinuationStore,
) -> None:
    """Due-list visibility validates delegated evidence; settlement consumes it.

    The walk rechecks live membership per candidate without spending one-use
    authority on candidates that may still be rejected by canonical state.
    """
    _projects, run_store, project_ids = await _fixture(continuations)
    store = CanonicalDurableRunStore(run_store, continuations)
    eligible_id = await _plant_backlog(
        run_store,
        continuations,
        project_ids,
        foreign=4,
        denied=0,
    )
    consumed: list[str] = []
    evidence = HitlDelegationEvidence(
        issuer="did:key:issuer",
        subject="service",
        workspace_ids=frozenset({WORKSPACE, DENIED_WORKSPACE}),
        actions=frozenset({"hitl.settle"}),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        token_id="hitl-token-3123",
    )

    async def validate(_token: HitlDelegationEvidence) -> bool:
        return True

    async def consume(token: HitlDelegationEvidence) -> None:
        consumed.append(token.token_id)

    authorization = HitlAuthorization(
        effective_principal="service",
        workspace_ids=frozenset({WORKSPACE, DENIED_WORKSPACE}),
        membership_check=_allow,
        delegation_evidence=evidence,
        evidence_validator=validate,
        evidence_consumer=consume,
    )

    due = await store.list_hitl_due(authorization=authorization, now=NOW, limit=1)

    assert [record.run_id for record in due] == [eligible_id]
    assert consumed == []


async def test_missing_canonical_rows_still_advance_the_index_cursor(
    continuations: GraphContinuationStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Residual index entries without an assembled Run must not pin a page."""
    _projects, run_store, project_ids = await _fixture(continuations)
    counting = _CountingContinuations(continuations)
    store = CanonicalDurableRunStore(run_store, counting)
    eligible_id = await _plant_backlog(
        run_store,
        continuations,
        project_ids,
        foreign=100,
        denied=0,
    )
    original_get = store.get

    async def missing_run(run_id: str) -> DurableRunRecord | None:
        # Model canonical deletion between reading the index and assembly.
        # The indexed position still exists and is safe to page past.
        return await original_get(run_id) if run_id == eligible_id else None

    monkeypatch.setattr(store, "get", missing_run)
    due = await store.list_hitl_due(authorization=_authorization(), now=NOW, limit=1)
    assert [record.run_id for record in due] == [eligible_id]
    assert counting.due_rows_read == 101
