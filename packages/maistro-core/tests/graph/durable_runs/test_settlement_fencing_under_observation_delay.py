"""Settlement fencing under observation delay (#3125; SPEC-121926-183c AC-4).

`CanonicalDurableRunStore` settles a Run two ways. The walker -- the durable
executor -- writes a terminal continuation and then mirrors the terminal Run
onto the canonical spine. A reconciler that observes a terminal continuation
over a still-RUNNING Run waits out `TERMINAL_SETTLE_QUIET_PERIOD` (per spine
silence and per continuation version), records a publication intent on the
continuation, mirrors the terminal Run itself and publishes one recovery
event. The quiet interval is an observation delay, not evidence: it says
nothing about whether a writer is alive on the other side of it. These tests
prove what the delay does and does not fence.

The writer is a real `run_durable_graph` walk parked at a barrier, by its own
store handle, before and after each of its settlement writes. At each barrier
the spine's last write is read and a controlled tick clock is advanced to 59,
60 and 61 seconds past it, and two independent reconcilers -- separate store
instances over the same authorities, as two replicas would be -- race one tick
at each moment. The Attempt lease is the one ownership fact the reconcilers
honour beyond elapsed time, so it is driven both ways: live (a lease whose
expiry lies beyond the tick moment) and expired.

What the matrix pins, per barrier:

- ``mid_node`` -- the walk is parked inside its second node, past the frontier
  checkpoint that cleared its own recovery claim, so the Attempt lease is the
  one ownership fact the sweep reads. Live lease: at 59, 60 and 61 seconds both
  reconcilers leave the continuation byte-identical -- no overwrite of live
  ownership. Expired lease: exactly one reconciler claims; the released writer
  is *contained* rather than version-refused (its post-frontier reload adopts
  the claim's version), and the proof is that the result is still exactly one
  COMPLETED Run with each node executed once and nothing left due. That absence
  of a version refusal is recorded as a residual in the case's docstring.
- ``before_continuation`` -- the terminal record is computed, nothing written.
  No Attempt lease exists here (the Attempt is terminal), so elapsed time is
  the only guard: 59 seconds leaves the writer alone; 60 and 61 seconds let the
  stalled-frontier claim win, which is the documented quiet-period boundary
  (#1861). The claim costs the writer its checkpoint and nothing else: one
  execution, one terminal result after recovery, an idempotent re-tick.
- ``after_continuation`` -- the terminal continuation is committed, the spine
  mirror is not. One tick at 59/60/61 seconds cannot settle it (per-version
  observation restarts at the first sighting); a second tick one full period
  later races two reconcilers into the intent write, and exactly one terminal
  transition, one intent and one recovery event result.
- ``after_mirror`` -- both writes are committed. There is nothing left to
  settle at any offset; the reconcilers are idempotent.

The PostgreSQL leg hands the writer and each reconciler their own pool, so a
reconciler tick reads what the others wrote through independent connections.
It is a required case: it skips only when no server is configured, and a skip
is not evidence (ADR-121926-3807).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.events.envelope import InMemoryEventStore
from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    InMemoryGraphContinuationStore,
    resume_due_graph_runs,
    run_durable_graph,
)
from maistro.graph.durable_runs import attempt_executor as attempt_executor_module
from maistro.graph.durable_runs.attempt_executor import (
    GRAPH_ATTEMPT_LEASE_TTL,
    GRAPH_RECOVERY_CLAIM_TTL,
)
from maistro.graph.durable_runs.canonical_store import TERMINAL_SETTLE_QUIET_PERIOD
from maistro.graph.durable_runs.continuation import GraphContinuation, GraphContinuationStore
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import AttemptStatus, InMemoryRunStore, RunStatus
from maistro.runs.lifecycle import has_live_execution_lease
from maistro.runs.model import TERMINAL_RUN_STATUSES
from maistro.runs.recovery_events import CanonicalEventStoreSink, CanonicalRecoveryEventSink
from maistro.runs.store import RunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import postgres_dsn

pytestmark = [pytest.mark.contract("behavioral")]

_WORKSPACE = "ws-settlement-fencing-observation-delay"
#: The three moments around the quiet boundary, as offsets from the spine's
#: last write. `_spine_is_quiet` is `>=`, so 60 is the first settling second.
_OFFSETS = (59, 60, 61)
#: A lease that outlives every offset above, so "live" is a property of the
#: lease at the tick moment rather than of how fast the test machine runs.
_LIVE_LEASE_TTL = timedelta(minutes=10)

_BARRIERS = ("mid_node", "before_continuation", "after_continuation", "after_mirror")


class _In(BaseModel):
    pass


class _Out(BaseModel):
    text: str = "done"


class _Gate:
    """Parks the walker at each armed barrier until the test releases it."""

    def __init__(self, *barriers: str) -> None:
        self.barriers = frozenset(barriers)
        self.reached: dict[str, asyncio.Event] = {name: asyncio.Event() for name in barriers}
        self.hits: dict[str, int] = dict.fromkeys(barriers, 0)
        self.release = asyncio.Event()

    async def hold(self, barrier: str) -> None:
        """Block once at ``barrier`` if it is armed; a no-op otherwise."""
        if barrier not in self.barriers or self.reached[barrier].is_set():
            return
        self.hits[barrier] += 1
        self.reached[barrier].set()
        await self.release.wait()

    async def wait_for(self, barrier: str) -> None:
        await asyncio.wait_for(self.reached[barrier].wait(), timeout=20)

    def open(self) -> None:
        self.release.set()


class _Step(BaseNode[_In, _Out]):
    """The physical node; its executions are counted across every case."""

    kind: ClassVar[str] = "test.settlement_fencing.step"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out
    executions: ClassVar[list[str]] = []
    gate: ClassVar[_Gate | None] = None

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        type(self).executions.append(ctx.node_id)
        if ctx.node_id == "second" and type(self).gate is not None:
            await type(self).gate.hold("mid_node")
        return _Out()


class _GatedContinuations:
    """The walker's continuation handle: the real store, parked after its
    terminal continuation commits and before control returns to the mirror."""

    def __init__(self, inner: GraphContinuationStore, gate: _Gate) -> None:
        self._inner = inner
        self._gate = gate

    async def update(self, continuation: GraphContinuation) -> GraphContinuation:
        stored = await self._inner.update(continuation)
        if continuation.status in TERMINAL_RUN_STATUSES:
            await self._gate.hold("after_continuation")
        return stored

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _BarrierStore(CanonicalDurableRunStore):
    """The walker's durable store, parked around its terminal settlement."""

    def __init__(
        self,
        run_store: RunStore,
        continuations: GraphContinuationStore,
        gate: _Gate,
    ) -> None:
        super().__init__(run_store, continuations)
        self._gate = gate

    async def update(self, record: Any) -> Any:
        settling = record.run.status in TERMINAL_RUN_STATUSES
        if settling:
            await self._gate.hold("before_continuation")
        stored = await super().update(record)
        if settling:
            await self._gate.hold("after_mirror")
        return stored


@dataclass
class _Spine:
    """Writer and two reconcilers over one set of authorities."""

    run_store: RunStore
    continuations: GraphContinuationStore
    observer_a_run_store: RunStore
    observer_a_continuations: GraphContinuationStore
    observer_b_run_store: RunStore
    observer_b_continuations: GraphContinuationStore
    project_id: str

    def walker(self, gate: _Gate) -> _BarrierStore:
        return _BarrierStore(self.run_store, _GatedContinuations(self.continuations, gate), gate)

    def observers(self, events: InMemoryEventStore) -> tuple[CanonicalDurableRunStore, ...]:
        """Two reconcilers as two replicas: own instances, own evaluation state."""
        sink = CanonicalRecoveryEventSink(
            self.observer_a_run_store, CanonicalEventStoreSink(events)
        )
        return (
            CanonicalDurableRunStore(
                self.observer_a_run_store, self.observer_a_continuations, events=sink
            ),
            CanonicalDurableRunStore(
                self.observer_b_run_store, self.observer_b_continuations, events=sink
            ),
        )


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def spine(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[_Spine]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(_WORKSPACE)
    project = await projects.create(
        workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="Settlement fencing"
    )
    if request.param == "postgres":
        dsn = postgres_dsn()
        if not dsn:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        asyncpg = pytest.importorskip("asyncpg")
        from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
        from maistro.persistence import _register_json_codecs
        from maistro.projects.pg_scope_store import PgProjectScopeStore
        from maistro.runs.pg_store import PgRunStore
        from maistro.testing.postgres import provision_workspace

        async def _pool() -> Any:
            return await asyncpg.create_pool(
                dsn, min_size=1, max_size=2, init=_register_json_codecs
            )

        walker_pool, observer_a_pool, observer_b_pool = (
            await _pool(),
            await _pool(),
            await _pool(),
        )
        try:
            async with walker_pool.acquire() as conn:
                await conn.execute(
                    "TRUNCATE canonical_attempts, canonical_node_runs, canonical_runs, "
                    "canonical_project_resources, canonical_project_memberships, "
                    "canonical_projects, graph_continuations RESTART IDENTITY CASCADE"
                )
            await provision_workspace(walker_pool, _WORKSPACE)
            pg_projects = PgProjectScopeStore(walker_pool)
            pg_root = await pg_projects.create_root(_WORKSPACE)
            pg_project = await pg_projects.create(
                workspace_id=_WORKSPACE,
                parent_project_id=pg_root.project_id,
                name="Settlement fencing",
            )

            def _handle(pool: Any) -> tuple[RunStore, GraphContinuationStore]:
                return (
                    PgRunStore(pool, project_store=PgProjectScopeStore(pool)),
                    PgGraphContinuationStore(pool),
                )

            a_runs, a_continuations = _handle(observer_a_pool)
            b_runs, b_continuations = _handle(observer_b_pool)
            yield _Spine(
                PgRunStore(walker_pool, project_store=pg_projects),
                PgGraphContinuationStore(walker_pool),
                a_runs,
                a_continuations,
                b_runs,
                b_continuations,
                pg_project.project_id,
            )
        finally:
            await walker_pool.close()
            await observer_a_pool.close()
            await observer_b_pool.close()
        return
    if request.param == "sqlite":
        import aiosqlite

        from maistro.graph.durable_runs import SqliteGraphContinuationStore
        from maistro.runs.sqlite_store import SqliteRunStore

        async with aiosqlite.connect(tmp_path / "spine.db") as conn:
            sqlite_runs = SqliteRunStore(conn, project_store=projects)
            await sqlite_runs.ensure_schema()
            sqlite_continuations = SqliteGraphContinuationStore(conn)
            await sqlite_continuations.ensure_schema()
            yield _Spine(
                sqlite_runs,
                sqlite_continuations,
                sqlite_runs,
                SqliteGraphContinuationStore(conn),
                sqlite_runs,
                SqliteGraphContinuationStore(conn),
                project.project_id,
            )
        return
    continuations = InMemoryGraphContinuationStore()
    run_store = InMemoryRunStore(project_store=projects)
    yield _Spine(
        run_store,
        continuations,
        run_store,
        continuations,
        run_store,
        continuations,
        project.project_id,
    )


def _graph(spine: _Spine, *, two_steps: bool = False) -> Graph:
    nodes = [Node(node_id="step", node_type=_Step.kind, policies={"max_attempts": 1})]
    edges: list[Any] = []
    if two_steps:
        nodes = [
            Node(node_id="first", node_type=_Step.kind, policies={"max_attempts": 1}),
            Node(node_id="second", node_type=_Step.kind, policies={"max_attempts": 1}),
        ]
        edges = [Edge(edge_id="first-second", from_node="first", to_node="second")]
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=spine.project_id,
        name="settlement fencing",
        nodes=nodes,
        edges=edges,
    )


async def _admit(spine: _Spine, *, two_steps: bool = False) -> str:
    graph = _graph(spine, two_steps=two_steps)
    run = await spine.run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    return run.run_id


async def _start_walk(
    spine: _Spine, gate: _Gate, run_id: str, *, two_steps: bool = False
) -> asyncio.Task[Any]:
    _Step.gate = gate
    _Step.executions = []
    graph = _graph(spine, two_steps=two_steps)
    return asyncio.create_task(
        run_durable_graph(
            graph,
            store=spine.walker(gate),
            node_resolver=lambda _node_id, _graph: _Step(),
            run_id=run_id,
            run_store=spine.run_store,
        )
    )


def _last_spine_write(record: Any) -> datetime:
    """The newest spine moment `_spine_is_quiet` reads for this record."""
    moments = [record.run.updated_at, *(node_run.updated_at for node_run in record.node_runs)]
    moments.extend(
        attempt.finished_at or attempt.started_at or attempt.created_at
        for attempt in record.attempts
    )
    return max(moments)


async def _race_one_tick(spine: _Spine, observers: tuple[Any, ...], moment: datetime) -> list[int]:
    """Two reconcilers evaluate one tick at the same controlled moment."""
    return list(
        await asyncio.gather(
            *(observer.reconcile_persistence(now=moment) for observer in observers)
        )
    )


async def _physical(spine: _Spine, run_id: str) -> tuple[Any, list[Any], list[Any]]:
    run = await spine.observer_a_run_store.get_run(run_id)
    node_runs = await spine.observer_a_run_store.list_node_runs(run_id)
    attempts = []
    for node_run in node_runs:
        attempts.extend(await spine.observer_a_run_store.list_attempts(node_run.node_run_id))
    return run, node_runs, attempts


async def _assert_one_completed_result(
    spine: _Spine, run_id: str, *, expected_executions: list[str]
) -> None:
    run, node_runs, attempts = await _physical(spine, run_id)
    assert run is not None and run.status is RunStatus.COMPLETED
    assert run.result == {"text": "done"}
    assert sorted(item.node_id for item in node_runs) == sorted(expected_executions)
    assert all(item.status is RunStatus.COMPLETED for item in node_runs)
    assert len(attempts) == len(expected_executions)
    assert all(item.status is AttemptStatus.COMPLETED and item.ordinal == 1 for item in attempts)
    assert sorted(_Step.executions) == sorted(expected_executions)
    assert len(_Step.executions) == len(expected_executions)


# --------------------------------------------------------------------------- #
# mid_node: the Attempt is open under a lease
# --------------------------------------------------------------------------- #


@pytest.mark.ac("SPEC-121926-183c/AC-4")
async def test_a_live_lease_holder_is_not_overridden_at_the_quiet_boundary(
    spine: _Spine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At 59, 60 and 61 seconds a lease-valid writer retains authority.

    The walk is parked inside its *second* node: by then the first frontier
    checkpoint has cleared the writer's own recovery claim, so the Attempt
    lease is the one ownership fact the sweep reads. The body is parked with
    the heartbeat renewing, and the lease TTL is stretched past every offset
    so liveness is a property of the lease at the tick moment, not of how
    fast this machine runs. Elapsed spine silence beyond the whole quiet
    period is not a claim while that lease is live: both reconcilers return
    without a repair at every offset, the continuation stays byte-identical,
    and the released writer finishes its own settlement on its own lineage
    with each node executed exactly once.
    """
    monkeypatch.setattr(attempt_executor_module, "GRAPH_ATTEMPT_LEASE_TTL", _LIVE_LEASE_TTL)
    run_id = await _admit(spine, two_steps=True)
    gate = _Gate("mid_node")
    events = InMemoryEventStore()
    observers = spine.observers(events)

    walk = await _start_walk(spine, gate, run_id, two_steps=True)
    await gate.wait_for("mid_node")
    record = await spine.walker(gate).get(run_id)
    parked = await spine.continuations.get(run_id)
    assert parked is not None and parked.status is RunStatus.RUNNING
    assert parked.resume_at is None, "the first frontier checkpoint cleared the claim"
    assert parked.graph_state.active_node_ids == ("second",)
    assert _Step.executions == ["first", "second"]
    _, node_runs, attempts = await _physical(spine, run_id)
    assert [item.status for item in node_runs] == [RunStatus.COMPLETED, RunStatus.RUNNING]
    [open_attempt] = [item for item in attempts if item.status is AttemptStatus.RUNNING]
    assert open_attempt.execution_lease is not None
    last_write = _last_spine_write(record)

    for offset in _OFFSETS:
        moment = last_write + timedelta(seconds=offset)
        assert has_live_execution_lease(attempts, moment), f"lease must be live at +{offset}s"
        assert await _race_one_tick(spine, observers, moment) == [0, 0]
        assert await spine.continuations.get(run_id) == parked

    still = await spine.observer_a_run_store.get_run(run_id)
    assert still is not None and still.status is RunStatus.RUNNING

    gate.open()
    finished = await asyncio.wait_for(walk, timeout=20)
    assert finished.status is RunStatus.COMPLETED
    await _assert_one_completed_result(spine, run_id, expected_executions=["first", "second"])
    final = await spine.continuations.get(run_id)
    assert final is not None and final.status is RunStatus.COMPLETED
    # Every version between the parked one and this one is the writer's own.
    assert final.version > parked.version
    assert final.resume_at is None
    assert await events.list_stream(f"workspace:{_WORKSPACE}") == []

    # Restart: nothing left to repair, and re-ticking changes nothing.
    for observer in observers:
        assert await observer.reconcile_persistence(now=last_write + timedelta(hours=1)) == 0
    assert await spine.continuations.get(run_id) == final


@pytest.mark.ac("SPEC-121926-183c/AC-4")
async def test_an_expired_lease_holder_is_claimed_once_and_cannot_corrupt_the_result(
    spine: _Spine,
) -> None:
    """After expiry, one reconciler claims; the stale writer is contained, not refused.

    Same barrier under the production 30-second lease. The sweep judges the
    lease by its own tick moment, so at 59, 60 and 61 seconds past the spine's
    last write the parked writer is stale by the system's own rule. With a
    non-empty frontier the lease -- not the quiet period -- is the guard, so
    the first moment past it is the boundary: exactly one of two racing
    reconcilers claims the continuation at 59 seconds (the other's version is
    refused), and the standing claim is then left to its holder at 60 and 61.

    What the released writer does is pinned exactly, and it is **not** a
    version refusal. Its Attempt settles under its own fencing token (the
    claim is a continuation fence, not an Attempt one), and `_walk_frontier`
    reloads the record after the frontier executes, so the writer's
    checkpoint is built on the claim's version and lands *over* it: the claim
    is superseded, not regressed. The result is still correct -- one COMPLETED
    Run, each node executed exactly once, nothing left due -- because the
    writer's own fresh evidence is what the reload adopted. In production a
    lease that has truly expired means the heartbeat stopped; the Attempt
    fence (`_terminalize_if_open` refuses an already-terminal row) is then
    what rejects a thawed writer's effect, which the reclaim path owns. The
    version fence's absence here is recorded as a residual, not a passed
    check: the `before_continuation` case below is where it does fire.
    """
    assert timedelta(seconds=_OFFSETS[0]) > GRAPH_ATTEMPT_LEASE_TTL, "precondition: default lease"
    run_id = await _admit(spine, two_steps=True)
    gate = _Gate("mid_node")
    events = InMemoryEventStore()
    observers = spine.observers(events)

    walk = await _start_walk(spine, gate, run_id, two_steps=True)
    await gate.wait_for("mid_node")
    record = await spine.walker(gate).get(run_id)
    parked = await spine.continuations.get(run_id)
    assert parked is not None and parked.resume_at is None
    _, _, attempts = await _physical(spine, run_id)
    last_write = _last_spine_write(record)

    for offset in _OFFSETS:
        moment = last_write + timedelta(seconds=offset)
        assert not has_live_execution_lease(attempts, moment), f"lease expired at +{offset}s"

    boundary = last_write + timedelta(seconds=_OFFSETS[0])
    assert sorted(await _race_one_tick(spine, observers, boundary)) == [0, 1]
    claimed = await spine.continuations.get(run_id)
    assert claimed is not None
    assert claimed.status is RunStatus.RUNNING
    assert claimed.resume_at == boundary
    assert claimed.version == parked.version + 1

    for offset in _OFFSETS[1:]:
        assert await _race_one_tick(spine, observers, last_write + timedelta(seconds=offset)) == [
            0,
            0,
        ]
        assert await spine.continuations.get(run_id) == claimed

    gate.open()
    finished = await asyncio.wait_for(walk, timeout=20)
    assert finished.status is RunStatus.COMPLETED
    await _assert_one_completed_result(spine, run_id, expected_executions=["first", "second"])
    final = await spine.continuations.get(run_id)
    assert final is not None and final.status is RunStatus.COMPLETED
    assert final.version > claimed.version
    assert final.resume_at is None, "the superseded claim left nothing due"
    assert await events.list_stream(f"workspace:{_WORKSPACE}") == []

    # Restart: no due work, no repair, on either seam.
    due = boundary + GRAPH_RECOVERY_CLAIM_TTL
    for observer in observers:
        assert (
            await resume_due_graph_runs(
                store=observer,
                run_store=spine.observer_a_run_store,
                node_resolver_factory=lambda _run: lambda _node_id, _graph: _Step(),
                now=due,
            )
            == 0
        )
    assert await _race_one_tick(spine, observers, due + timedelta(hours=1)) == [0, 0]
    assert await spine.continuations.get(run_id) == final


# --------------------------------------------------------------------------- #
# before_continuation: terminal record computed, nothing written
# --------------------------------------------------------------------------- #


@pytest.mark.ac("SPEC-121926-183c/AC-4")
async def test_a_writer_paused_before_its_terminal_continuation_write(
    spine: _Spine,
) -> None:
    """Elapsed time is the only guard here; the quiet boundary is exact.

    No Attempt lease exists at this barrier (the Attempt is terminal), so at
    59 seconds the stalled-frontier repair holds off and the writer completes
    on its own lineage. At 60 and 61 seconds the claim wins -- the documented
    boundary from #1861 -- and the proof is that the claim is *safe*: exactly
    one reconciler claims, the stale writer's terminal write is refused, the
    original physical work settles exactly once after recovery, and a
    re-tick is idempotent.
    """
    run_id = await _admit(spine)
    gate = _Gate("before_continuation")
    events = InMemoryEventStore()
    observers = spine.observers(events)

    walk = await _start_walk(spine, gate, run_id)
    await gate.wait_for("before_continuation")
    record = await spine.walker(gate).get(run_id)
    assert record.run.status is RunStatus.RUNNING
    assert record.graph_state.active_node_ids == ()
    assert [item.status for item in record.node_runs] == [RunStatus.COMPLETED]
    assert not has_live_execution_lease(list(record.attempts), datetime.now(UTC))
    parked = await spine.continuations.get(run_id)
    assert parked is not None and parked.status is RunStatus.RUNNING and parked.resume_at is None
    last_write = _last_spine_write(record)

    # 59 seconds: inside the period, nothing moves.
    assert await _race_one_tick(spine, observers, last_write + timedelta(seconds=59)) == [0, 0]
    assert await spine.continuations.get(run_id) == parked

    # 60 seconds: the boundary. One reconciler claims; the other defers.
    boundary = last_write + timedelta(seconds=60)
    assert sorted(await _race_one_tick(spine, observers, boundary)) == [0, 1]
    claimed = await spine.continuations.get(run_id)
    assert claimed is not None
    assert claimed.version == parked.version + 1
    assert claimed.resume_at == boundary
    assert claimed.status is RunStatus.RUNNING

    # 61 seconds: a standing claim belongs to its holder until it elapses.
    assert await _race_one_tick(spine, observers, last_write + timedelta(seconds=61)) == [0, 0]
    assert await spine.continuations.get(run_id) == claimed

    gate.open()
    with pytest.raises(ValueError, match="version regression"):
        await asyncio.wait_for(walk, timeout=20)

    assert _Step.executions == ["step"]
    run = await spine.observer_a_run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.RUNNING

    due = boundary + GRAPH_RECOVERY_CLAIM_TTL
    [observer] = observers[:1]
    assert (
        await resume_due_graph_runs(
            store=observer,
            run_store=spine.observer_a_run_store,
            node_resolver_factory=lambda _run: lambda _node_id, _graph: _Step(),
            now=due,
        )
        == 1
    )
    await _assert_one_completed_result(spine, run_id, expected_executions=["step"])
    final = await spine.continuations.get(run_id)
    assert final is not None and final.status is RunStatus.COMPLETED

    assert await _race_one_tick(spine, observers, due + timedelta(hours=1)) == [0, 0]
    assert await spine.continuations.get(run_id) == final
    assert await events.list_stream(f"workspace:{_WORKSPACE}") == []


# --------------------------------------------------------------------------- #
# after_continuation: terminal continuation committed, spine not mirrored
# --------------------------------------------------------------------------- #


@pytest.mark.ac("SPEC-121926-183c/AC-4")
async def test_a_writer_paused_between_its_continuation_and_spine_settlement_writes(
    spine: _Spine,
) -> None:
    """Per-version observation holds the reconcilers off for one whole period.

    The terminal continuation is durable and the Run still reads RUNNING: the
    exact crash residue `_reconcile_terminal_graph` repairs. One tick at 59,
    60 or 61 seconds cannot settle it -- the first sighting of this version
    starts the clock, it does not end it -- so the released writer's own spine
    mirror lands. Held one more full period, the second tick races two
    reconcilers into the intent write: one intent, one terminal transition,
    one recovery event, and the released writer's mirror is a no-op against
    the already-settled Run. A further tick repairs nothing.
    """
    run_id = await _admit(spine)
    gate = _Gate("after_continuation")
    events = InMemoryEventStore()
    observers = spine.observers(events)

    walk = await _start_walk(spine, gate, run_id)
    await gate.wait_for("after_continuation")
    record = await spine.walker(gate).get(run_id)
    parked = await spine.continuations.get(run_id)
    assert parked is not None and parked.status is RunStatus.COMPLETED
    assert parked.resume_at is None
    assert "terminal_recovery_event" not in parked.graph_state.metadata
    run = await spine.observer_a_run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.RUNNING
    assert not has_live_execution_lease(list(record.attempts), datetime.now(UTC))
    last_write = _last_spine_write(record)

    for offset in _OFFSETS:
        moment = last_write + timedelta(seconds=offset)
        assert await _race_one_tick(spine, observers, moment) == [0, 0]
        assert await spine.observer_a_run_store.get_run(run_id) == run
    assert await spine.continuations.get(run_id) == parked

    # One full period after the first sighting. The sighting is taken only once
    # the spine is quiet, so it begins at +60 -- the first quiet moment -- not
    # at the +59 tick that merely observed a not-yet-quiet spine.
    settled_at = last_write + timedelta(seconds=_OFFSETS[1]) + TERMINAL_SETTLE_QUIET_PERIOD
    outcomes = await _race_one_tick(spine, observers, settled_at)
    assert sum(outcomes) >= 1
    settled_run = await spine.observer_a_run_store.get_run(run_id)
    assert settled_run is not None and settled_run.status is RunStatus.COMPLETED
    assert settled_run.result == {"text": "done"}
    settled = await spine.continuations.get(run_id)
    assert settled is not None and settled.status is RunStatus.COMPLETED
    intent = settled.graph_state.metadata["terminal_recovery_event"]
    assert intent == {
        "status": "completed",
        "disposition": f"graph_terminal_graph:v{parked.version}",
    }
    published = await events.list_stream(f"workspace:{_WORKSPACE}")
    assert len(published) == 1
    assert _Step.executions == ["step"]

    gate.open()
    finished = await asyncio.wait_for(walk, timeout=20)
    assert finished.status is RunStatus.COMPLETED
    assert finished.run.result == {"text": "done"}
    await _assert_one_completed_result(spine, run_id, expected_executions=["step"])
    assert await spine.continuations.get(run_id) == settled
    assert await events.list_stream(f"workspace:{_WORKSPACE}") == published

    # Restart: both reconcilers agree nothing is left to repair.
    assert await _race_one_tick(spine, observers, settled_at + timedelta(hours=1)) == [0, 0]
    assert await spine.continuations.get(run_id) == settled


@pytest.mark.ac("SPEC-121926-183c/AC-4")
async def test_a_second_tick_settles_the_residue_while_the_writer_is_held(
    spine: _Spine,
) -> None:
    """The companion: the writer never comes back, and recovery still closes it.

    Same barrier, same first tick, but the writer is cancelled at the barrier
    instead of released. The second tick settles the Run from the NodeRun
    evidence the walker already mirrored; the cancelled writer's coroutine
    never reaches its spine mirror. One terminal result, one event, idempotent
    re-tick -- the no-stranding half of the boundary above.
    """
    run_id = await _admit(spine)
    gate = _Gate("after_continuation")
    events = InMemoryEventStore()
    observers = spine.observers(events)

    walk = await _start_walk(spine, gate, run_id)
    await gate.wait_for("after_continuation")
    record = await spine.walker(gate).get(run_id)
    last_write = _last_spine_write(record)

    assert await _race_one_tick(spine, observers, last_write + timedelta(seconds=61)) == [0, 0]
    settled_at = last_write + timedelta(seconds=61) + TERMINAL_SETTLE_QUIET_PERIOD
    assert settled_at - (last_write + timedelta(seconds=61)) >= TERMINAL_SETTLE_QUIET_PERIOD
    assert sorted(await _race_one_tick(spine, observers, settled_at)) in ([0, 1], [1, 1])

    walk.cancel()
    with pytest.raises(asyncio.CancelledError):
        await walk

    await _assert_one_completed_result(spine, run_id, expected_executions=["step"])
    settled = await spine.continuations.get(run_id)
    assert settled is not None and settled.status is RunStatus.COMPLETED
    assert len(await events.list_stream(f"workspace:{_WORKSPACE}")) == 1
    assert await _race_one_tick(spine, observers, settled_at + timedelta(hours=1)) == [0, 0]
    assert await spine.continuations.get(run_id) == settled


# --------------------------------------------------------------------------- #
# after_mirror: both settlement writes committed
# --------------------------------------------------------------------------- #


@pytest.mark.ac("SPEC-121926-183c/AC-4")
async def test_a_writer_paused_after_its_spine_settlement_write_has_nothing_left_to_fence(
    spine: _Spine,
) -> None:
    """Both writes are durable: no reconciler finds work at any offset.

    The walker has not yet returned to its caller, which is the only sense in
    which it is still live. The continuation and the Run agree, so every tick
    is idempotent, the writer returns its own result, and no recovery event
    is published for a Run that never needed recovery.
    """
    run_id = await _admit(spine)
    gate = _Gate("after_mirror")
    events = InMemoryEventStore()
    observers = spine.observers(events)

    walk = await _start_walk(spine, gate, run_id)
    await gate.wait_for("after_mirror")
    record = await spine.walker(gate).get(run_id)
    assert record.run.status is RunStatus.COMPLETED
    settled = await spine.continuations.get(run_id)
    assert settled is not None and settled.status is RunStatus.COMPLETED
    assert "terminal_recovery_event" not in settled.graph_state.metadata
    last_write = _last_spine_write(record)

    for offset in _OFFSETS:
        assert await _race_one_tick(spine, observers, last_write + timedelta(seconds=offset)) == [
            0,
            0,
        ]
    assert await spine.continuations.get(run_id) == settled
    assert await events.list_stream(f"workspace:{_WORKSPACE}") == []

    gate.open()
    finished = await asyncio.wait_for(walk, timeout=20)
    assert finished.status is RunStatus.COMPLETED
    await _assert_one_completed_result(spine, run_id, expected_executions=["step"])
    assert await spine.continuations.get(run_id) == settled
    assert await _race_one_tick(spine, observers, last_write + timedelta(hours=1)) == [0, 0]
