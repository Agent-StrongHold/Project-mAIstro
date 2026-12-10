"""PG multi-replica external-interaction settlement (#2721).

The external-result and HITL settlement seams write the Graph continuation
first and mirror the canonical spine second, under a *process-local* lock.
On PostgreSQL two replicas share neither the lock nor a transaction, so the
acceptance asks for proofs a single-process suite cannot give:

- duplicate delivery of the same completion from two replicas settles the
  pause exactly once and the Run continues exactly once;
- an at-least-once redelivery on a peer replica replays idempotently, and a
  conflicting payload is refused without touching the accepted result;
- a crash between the continuation write and the spine mirror is repaired
  from committed rows alone by a replica that shares nothing with the writer;
- answer/cancel/timeout races across replicas persist exactly one winner;
- a second human answer arriving in the continuation-committed /
  spine-mirror-lost window cannot overwrite the committed answer evidence;
- a sibling's retryable failure cannot destroy a parked interaction: the park
  is durable in PostgreSQL (readable on a peer replica that never saw it), the
  peer settles it, and the deferred retry runs after settlement.

Each replica owns an independent pool, ``PgRunStore`` and
``PgGraphContinuationStore`` over the same database — the restarted-process
shape of ``test_pg_spine_crash_windows.py``, applied to the settlement seams.
The duplicate races are made deterministic with an ``asyncio.Barrier`` in
front of both replicas' continuation writes: both reads provably happen
before either write, so the version guard is exercised, not dodged.

Skipped unless ``MAISTRO_TEST_PG_DSN`` names a migrated database — except where
``MAISTRO_REQUIRE_PG_LEGS`` promises one, which is where a silent skip would be an
unexecuted leg banked as evidence (#2724; see :func:`_require_pg_leg`).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    ExternalHumanRecipient,
    HitlAuthorization,
    InteractionAssurance,
    InteractionAssuranceFloor,
    interaction_request_from_pause,
    recover_queued_graph_runs,
    resume_due_graph_runs,
    run_durable_graph,
    settle_interaction,
)
from maistro.graph.durable_runs import canonical_store as canonical_store_module
from maistro.graph.durable_runs.hitl import HitlDeadlineElapsed
from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HARNESS,
    now_utc,
    pause_until,
    resumed_pause,
)
from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import postgres_dsn, provision_workspace

pytestmark = [pytest.mark.contract("behavioral")]

_WORKSPACE = "ws-pg-external-settle"
_DEADLINE = datetime(2030, 1, 1, tzinfo=UTC)
_BEFORE = _DEADLINE - timedelta(days=1)
_AFTER = _DEADLINE + timedelta(days=1)


class _ProcessKilled(BaseException):
    """Not an `Exception`, so no executor boundary can absorb the crash."""


class _In(BaseModel):
    pass


class _Out(BaseModel):
    text: str = "done"


class _ExternalWait(BaseNode[_In, _Out]):
    """Parks WAITING on a system-owned pause; consumes the delivered result."""

    kind: ClassVar[str] = "test.pg_external_settle.external_wait"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        if isinstance(answers, Mapping) and answers.get(ctx.node_id):
            return _Out(text="answered")
        # Immediately due, so the resumed visit re-enters this body instead of
        # replaying the parked Attempt until its poll timer elapses.
        pause_until(PAUSE_AWAITING_HARNESS, resume_at=now_utc(), metadata={"handle_id": "h-1"})


class _Ask(BaseNode[_In, _Out]):
    """Parks PAUSED on a human pause; completes once the answer is recorded."""

    kind: ClassVar[str] = "test.pg_external_settle.ask"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        if isinstance(answers, Mapping) and answers.get(ctx.node_id):
            return _Out(text="answered")
        pause_until(
            "awaiting_human_answer",
            resume_at=_DEADLINE,
            metadata={"question": "Ship it?", "timeout_seconds": 1},
        )


class _RedispatchWait(BaseNode[_In, _Out]):
    """Parks WAITING; a timer re-entry re-dispatches with a fresh receipt.

    Models a changed external request: the first dispatch persists receipt
    ``h-1``; re-entering the node (its poll timer elapsed) issues a new
    dispatch and persists receipt ``h-2`` in its place. A completion bound to
    the superseded receipt must no longer settle the pause.
    """

    kind: ClassVar[str] = "test.pg_external_settle.redispatch"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        if isinstance(answers, Mapping) and answers.get(ctx.node_id):
            return _Out(text="answered")
        handle = "h-2" if resumed_pause(ctx) else "h-1"
        pause_until(PAUSE_AWAITING_HARNESS, resume_at=now_utc(), metadata={"handle_id": handle})


class _Start(BaseNode[_In, _Out]):
    """Entry node whose only job is to fan the frontier out."""

    kind: ClassVar[str] = "test.pg_external_settle.start"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        del inputs, ctx
        return _Out(text="started")


class _Flaky(BaseNode[_In, _Out]):
    """Fails the first ``failures`` visits with a retryable error, then succeeds."""

    kind: ClassVar[str] = "test.pg_external_settle.flaky"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    def __init__(self, failures: int = 1) -> None:
        self.remaining = failures
        self.calls = 0

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        del inputs, ctx
        self.calls += 1
        if self.remaining > 0:
            self.remaining -= 1
            raise ValueError("transient failure")
        return _Out(text="retried-ok")


def _mixed_nodes(flaky: _Flaky) -> dict[str, BaseNode[Any, Any]]:
    """start fans out to {flaky (retry budget 2), work (external park)}."""
    return {"start": _Start(), "flaky": flaky, "work": _ExternalWait()}


def _mixed_graph(project_id: str) -> Graph:
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=project_id,
        name="mixed retry and park",
        nodes=[
            Node(node_id="start", node_type=_Start.kind),
            Node(node_id="flaky", node_type=_Flaky.kind, policies={"max_attempts": 2}),
            Node(node_id="work", node_type=_ExternalWait.kind),
        ],
        edges=[
            Edge(edge_id="s-f", from_node="start", to_node="flaky"),
            Edge(edge_id="s-w", from_node="start", to_node="work", metadata={"parallel": True}),
        ],
        metadata={"entry_node": "start"},
    )


@dataclass
class _Replica:
    """One process's view of the same durable authorities."""

    pool: Any
    run_store: PgRunStore
    continuations: PgGraphContinuationStore

    def durable(self) -> CanonicalDurableRunStore:
        return CanonicalDurableRunStore(self.run_store, self.continuations)


async def _fresh_replica() -> _Replica:
    asyncpg = pytest.importorskip("asyncpg")
    from maistro.persistence import _register_json_codecs

    dsn = postgres_dsn()
    assert dsn, "caller must skip when no PostgreSQL is configured"
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_register_json_codecs)
    return _Replica(
        pool,
        PgRunStore(pool, project_store=PgProjectScopeStore(pool)),
        PgGraphContinuationStore(pool),
    )


def _require_pg_leg(pg_pool: Any) -> Any:
    """The shared pool, or a skip — fatal where the runner promised a server.

    The whole content of this suite *is* the PostgreSQL leg, so ``pg_pool is
    None`` here means the leg did not run at all. ``maistro-core``'s shared
    ``pg_pool`` fixture deliberately yields ``None`` instead of skipping (a
    backend-parametrized suite must skip only its postgres parametrization), so
    the translation is this file's job, and it follows the convention every other
    repository PG leg already honors: under ``MAISTRO_REQUIRE_PG_LEGS`` a missing
    DSN is an error, everywhere else it is a skip.

    The flag is not decoration. CI sets it in the jobs that own a server, and
    #2724's certification batteries run this file with it, because a skipped leg
    is untested rather than passing: a run that exported
    ``MAISTRO_REQUIRE_PG_LEGS`` but forgot ``MAISTRO_TEST_PG_DSN`` reported
    ``12 skipped`` at exit 0, which is how a certification round banks the
    cross-replica half of ``race`` and the cancellation typed-contract refusal
    without executing either (recorded in
    ``docs/testing/issue-2724-current-attempt.md``).
    """
    if pg_pool is not None:
        return pg_pool
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        msg = (
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: the "
            "#2724 multi-replica settlement leg cannot run and must not be silently "
            "skipped"
        )
        raise RuntimeError(msg)
    pytest.skip("MAISTRO_TEST_PG_DSN is not set")


@pytest.fixture
async def replicas(pg_pool: Any) -> AsyncIterator[tuple[_Replica, _Replica, str]]:
    pg_pool = _require_pg_leg(pg_pool)
    await provision_workspace(pg_pool, _WORKSPACE)
    projects = PgProjectScopeStore(pg_pool)
    root = await projects.create_root(_WORKSPACE)
    project = await projects.create(
        workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="External settlement"
    )
    a = await _fresh_replica()
    b = await _fresh_replica()
    try:
        yield a, b, project.project_id
    finally:
        await a.pool.close()
        await b.pool.close()


async def _allow_membership(_principal: str, _workspace_id: str) -> bool:
    return True


def _authorization() -> HitlAuthorization:
    return HitlAuthorization(
        effective_principal="test-hitl-operator",
        workspace_ids=frozenset({_WORKSPACE}),
        membership_check=_allow_membership,
    )


def _graph(project_id: str, node: BaseNode[Any, Any], node_id: str) -> Graph:
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=project_id,
        name="external settlement",
        nodes=[Node(node_id=node_id, node_type=node.kind, policies={"max_attempts": 1})],
    )


async def _park(replica: _Replica, project_id: str, node: BaseNode[Any, Any], node_id: str) -> str:
    graph = _graph(project_id, node, node_id)
    admitted = await replica.run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    parked = await run_durable_graph(
        graph,
        store=replica.durable(),
        run_store=replica.run_store,
        run_id=admitted.run_id,
        node_resolver=lambda _node_id, _graph: node,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    return parked.run_id


def _synchronize_writes(a: _Replica, b: _Replica) -> Callable[[], None]:
    """Force both replicas to read the parked state before either writes.

    Each settlement reads the record, mutates it, then calls
    ``continuations.update``. Holding both updates at a barrier guarantees
    both reads happened before either write: the exact duplicate-delivery
    interleaving, deterministically, without sleeps. The returned callable
    restores the real writes; the race is one-shot, and later checkpoint
    writes (the recovery walker's) must not wait on a spent barrier.
    """
    barrier = asyncio.Barrier(2)
    originals: list[tuple[_Replica, Any]] = []
    for replica in (a, b):
        real_update = replica.continuations.update
        originals.append((replica, real_update))

        async def synced_update(continuation: Any, _real: Any = real_update) -> Any:
            await asyncio.wait_for(barrier.wait(), timeout=30)
            return await _real(continuation)

        replica.continuations.update = synced_update  # type: ignore[method-assign]

    def restore() -> None:
        for replica, real_update in originals:
            replica.continuations.update = real_update  # type: ignore[method-assign]

    return restore


async def _resume_queued(replica: _Replica, node: BaseNode[Any, Any]) -> int:
    return await recover_queued_graph_runs(
        store=replica.durable(),
        run_store=replica.run_store,
        node_resolver_factory=lambda _run: lambda _node_id, _graph: node,
        eligible=lambda _run: True,
    )


async def test_duplicate_external_delivery_settles_once_and_continues(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _ExternalWait(), "work")
    parked = await a.durable().get(run_id)
    assert parked is not None and parked.run.status is RunStatus.WAITING
    receipt = {"status": "completed", "handle_id": "h-1", "result": "done"}

    restore = _synchronize_writes(a, b)
    outcomes = await asyncio.gather(
        a.durable().submit_external_result(run_id, "work", dict(receipt)),
        b.durable().submit_external_result(run_id, "work", dict(receipt)),
        return_exceptions=True,
    )
    restore()

    # Both replicas read the same parked version; the continuation's version
    # guard admits exactly one writer and refuses the other.
    winners = [o for o in outcomes if not isinstance(o, BaseException)]
    losers = [o for o in outcomes if isinstance(o, BaseException)]
    assert len(winners) == 1 and len(losers) == 1
    assert isinstance(losers[0], ValueError) and "version regression" in str(losers[0])
    assert winners[0].run.status is RunStatus.QUEUED

    # One logical resolution: exactly one version advance, one answer.
    settled = await b.durable().get(run_id)
    assert settled is not None
    assert settled.version == parked.version + 1
    assert settled.hitl_answers["work"]["result"] == "done"

    # One continuation: the queued tick finishes the Run exactly once.
    assert await _resume_queued(b, _ExternalWait()) == 1
    completed = await b.durable().get(run_id)
    assert completed is not None and completed.run.status is RunStatus.COMPLETED
    assert await _resume_queued(b, _ExternalWait()) == 0


async def test_redelivery_on_a_peer_replica_replays_and_conflicts_refuse(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _ExternalWait(), "work")
    receipt = {"status": "completed", "handle_id": "h-1", "result": "done"}
    delivered = await a.durable().submit_external_result(run_id, "work", receipt)
    assert delivered.run.status is RunStatus.QUEUED

    # The peer never saw the write; an at-least-once redelivery of the same
    # receipt replays as a no-op against the committed evidence.
    replayed = await b.durable().submit_external_result(run_id, "work", dict(receipt))
    assert replayed.version == delivered.version
    assert replayed.hitl_answers == delivered.hitl_answers

    conflicting = {**receipt, "result": "different"}
    with pytest.raises(ValueError, match="different result"):
        await b.durable().submit_external_result(run_id, "work", conflicting)
    unchanged = await b.durable().get(run_id)
    assert unchanged == delivered

    assert await _resume_queued(b, _ExternalWait()) == 1
    completed = await b.durable().get(run_id)
    assert completed is not None and completed.run.status is RunStatus.COMPLETED
    assert completed.hitl_answers["work"]["result"] == "done"


async def test_external_result_mirror_crash_is_reconciled_and_continues(
    replicas: tuple[_Replica, _Replica, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _ExternalWait(), "work")
    receipt = {"status": "completed", "handle_id": "h-1", "result": "done"}

    async def crashing_mirror(record: Any, *, run_store: Any) -> None:
        raise _ProcessKilled

    monkeypatch.setattr(canonical_store_module, "mirror_lifecycle", crashing_mirror)
    with pytest.raises(_ProcessKilled):
        await a.durable().submit_external_result(run_id, "work", receipt)
    monkeypatch.undo()

    # Exactly the window, read on the peer's independent connections: the
    # answer is committed on the continuation, the spine never heard of it.
    stranded = await b.run_store.get_run(run_id)
    assert stranded is not None and stranded.status is RunStatus.WAITING
    residue = await b.continuations.get(run_id)
    assert residue is not None and residue.status is RunStatus.QUEUED

    # The reconcile sweep rebuilds the lost mirror from committed evidence.
    assert await b.durable().reconcile_persistence() == 1
    repaired = await b.run_store.get_run(run_id)
    assert repaired is not None and repaired.status is RunStatus.QUEUED
    assert await b.durable().reconcile_persistence() == 0

    assert await _resume_queued(b, _ExternalWait()) == 1
    completed = await b.durable().get(run_id)
    assert completed is not None and completed.run.status is RunStatus.COMPLETED
    assert completed.hitl_answers["work"]["result"] == "done"


@pytest.mark.parametrize("outcome", ["answered", "cancelled", "timed_out"])
async def test_external_human_contract_cannot_revive_settled_work_on_peer(
    replicas: tuple[_Replica, _Replica, str], outcome: str
) -> None:
    """#2724: compose A1's external-human contract with A8's real-PG store.

    Keep the request derived *before* settlement, just as a stale browser or
    delayed delivery would. A fresh peer must consult canonical state rather
    than treating that once-valid request as authority to revive the Run.
    The answered case is the positive control: the same typed request and
    resolution can continue live work, so a blanket refusal cannot pass.

    This is library-seam evidence, not gateway/OIDC/assurance certification:
    the fixture supplies operator authorization and no provider is contacted.
    """
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _Ask(), "ask")
    parked = await a.durable().get(run_id)
    assert parked is not None and parked.run.status is RunStatus.PAUSED
    request = interaction_request_from_pause(
        parked,
        "ask",
        recipient=ExternalHumanRecipient(subject_ref="external:certification-recipient"),
        assurance=InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
    )
    answer = {"answer": "yes"}

    if outcome == "answered":
        accepted = await settle_interaction(
            b.durable(), request, answer, at=_BEFORE, authorization=_authorization()
        )
        assert accepted.run_id == run_id
        assert accepted.run.status is RunStatus.QUEUED
        assert accepted.hitl_answers["ask"]["answer"] == "yes"
        assert await _resume_queued(b, _Ask()) == 1
        completed = await a.durable().get(run_id)
        assert completed is not None and completed.run.status is RunStatus.COMPLETED
        assert await _resume_queued(a, _Ask()) == 0
        return

    expected_status = RunStatus.CANCELLED if outcome == "cancelled" else RunStatus.TIMED_OUT
    if outcome == "cancelled":
        await a.durable().cancel_hitl(run_id, "ask", at=_BEFORE, authorization=_authorization())
    else:
        await a.durable().timeout_hitl(run_id, "ask", at=_AFTER, authorization=_authorization())

    # New independent pool/store objects: no process-local request or lock
    # from the terminalizing replica can supply the refusal on this reader.
    peer = await _fresh_replica()
    try:
        terminal = await peer.durable().get(run_id)
        assert terminal is not None and terminal.run.status is expected_status
        assert terminal.node_runs[-1].status is expected_status
        assert terminal.hitl_answers == {}
        assert terminal.attempts == parked.attempts
        assert terminal.graph_state.metadata["hitl_settlements"]["ask"]["outcome"] == outcome

        with pytest.raises(ValueError, match="not paused on HITL"):
            await settle_interaction(
                peer.durable(),
                request,
                answer,
                # Backdating cannot bypass the terminal-state check, either.
                at=_BEFORE,
                authorization=_authorization(),
            )
        assert await peer.durable().get(run_id) == terminal
        assert await _resume_queued(peer, _Ask()) == 0
        assert await a.durable().get(run_id) == terminal
    finally:
        await peer.pool.close()


class _IndependentBranchBlocked(AssertionError):
    """The human pause deferred runnable independent successors, not a setup failure."""


@pytest.mark.parametrize(
    "branch_depth",
    [
        pytest.param(1, id="single-hop-control"),
        pytest.param(
            3,
            id="multi-hop-requirement",
            marks=pytest.mark.xfail(
                strict=True,
                raises=_IndependentBranchBlocked,
                reason="A8 (#2721): a human pause defers independent routed successors",
            ),
        ),
    ],
)
async def test_external_human_independent_branch_progress_survives_peer_settlement(
    replicas: tuple[_Replica, _Replica, str], branch_depth: int
) -> None:
    """#2724 AC1: an unanswered external human cannot hold an independent branch.

    Derive A1's external-human request from committed PG state on a peer. The
    one-hop sibling is a control, not general independent-progress proof: a
    three-hop branch must also finish before any answer, not merely after it.
    Recovery must finish that same Run without rerunning the completed sibling.
    This is canonical-seam evidence, not HTTP/OIDC or real-process restart proof.
    """
    a, b, project_id = replicas
    nodes = {"start": _Start(), "ask": _Ask(), "independent": _Start()}
    successors = [f"independent-{index}" for index in range(2, branch_depth + 1)]
    nodes.update({node_id: _Start() for node_id in successors})
    chain = ["independent", *successors]
    graph = Graph(
        workspace_id=_WORKSPACE,
        project_id=project_id,
        name="external human with independent work",
        nodes=[Node(node_id=node_id, node_type=node.kind) for node_id, node in nodes.items()],
        edges=[
            Edge(edge_id="s-a", from_node="start", to_node="ask"),
            Edge(
                edge_id="s-i",
                from_node="start",
                to_node="independent",
                metadata={"parallel": True},
            ),
            *(
                Edge(edge_id=f"{source}-next", from_node=source, to_node=target)
                for source, target in pairwise(chain)
            ),
        ],
        metadata={"entry_node": "start"},
    )
    admitted = await a.run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    await run_durable_graph(
        graph,
        store=a.durable(),
        run_store=a.run_store,
        run_id=admitted.run_id,
        node_resolver=lambda node_id, _graph: nodes[node_id],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    # The walker has returned, the external human has not answered, and a peer
    # that shares no locks or store objects sees completed independent work.
    parked = await b.durable().get(admitted.run_id)
    assert parked is not None and parked.run.status is RunStatus.PAUSED
    assert parked.hitl_answers == {}
    assert parked.graph_state.active_node_ids == ("ask",)
    sibling_rows = tuple(n for n in parked.node_runs if n.node_id == "independent")
    assert len(sibling_rows) == 1 and sibling_rows[0].status is RunStatus.COMPLETED
    sibling_attempts = tuple(
        attempt for attempt in parked.attempts if attempt.node_run_id == sibling_rows[0].node_run_id
    )
    assert len(sibling_attempts) == 1
    canonical_sibling = await b.run_store.get_node_run(sibling_rows[0].node_run_id)
    assert canonical_sibling == sibling_rows[0]
    missing = [
        node_id
        for node_id in successors
        if not any(
            n.node_id == node_id and n.status is RunStatus.COMPLETED for n in parked.node_runs
        )
    ]
    if missing:
        # Only this precise progress failure is expected. The post-answer control
        # below must still prove the branch is valid and runs to completion.
        assert missing == successors
        assert tuple(parked.graph_state.metadata["deferred_frontier"]) == (successors[0],)
    request = interaction_request_from_pause(
        parked,
        "ask",
        recipient=ExternalHumanRecipient(subject_ref="external:certification-recipient"),
        assurance=InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
    )
    settled = await settle_interaction(
        b.durable(), request, {"answer": "yes"}, at=_BEFORE, authorization=_authorization()
    )
    assert settled.run_id == admitted.run_id and settled.run.status is RunStatus.QUEUED

    async def recover(replica: _Replica) -> int:
        return await recover_queued_graph_runs(
            store=replica.durable(),
            run_store=replica.run_store,
            node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
            eligible=lambda run: run.run_id == admitted.run_id,
        )

    assert await recover(b) == 1
    completed = await a.durable().get(admitted.run_id)
    assert completed is not None and completed.run.status is RunStatus.COMPLETED
    assert completed.hitl_answers["ask"]["answer"] == "yes"
    for node_id in chain:
        rows = [n for n in completed.node_runs if n.node_id == node_id]
        assert len(rows) == 1 and rows[0].status is RunStatus.COMPLETED
    assert tuple(n for n in completed.node_runs if n.node_id == "independent") == sibling_rows
    assert (
        tuple(
            attempt
            for attempt in completed.attempts
            if attempt.node_run_id == sibling_rows[0].node_run_id
        )
        == sibling_attempts
    )
    assert await recover(a) == 0
    assert await a.durable().get(admitted.run_id) == completed
    if missing:
        raise _IndependentBranchBlocked(
            f"{missing} completed only after the human answered; ready independent "
            "successors were deferred while the external-human request was unanswered"
        )


async def test_answer_and_cancel_race_across_replicas_has_one_winner(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _Ask(), "ask")
    parked = await a.durable().get(run_id)
    assert parked is not None and parked.run.status is RunStatus.PAUSED

    restore = _synchronize_writes(a, b)
    outcomes = await asyncio.gather(
        a.durable().submit_hitl_answer(
            run_id, "ask", {"answer": "yes"}, at=_BEFORE, authorization=_authorization()
        ),
        b.durable().cancel_hitl(run_id, "ask", at=_BEFORE, authorization=_authorization()),
        return_exceptions=True,
    )
    restore()
    winners = [o for o in outcomes if not isinstance(o, BaseException)]
    losers = [o for o in outcomes if isinstance(o, BaseException)]
    assert len(winners) == 1 and len(losers) == 1
    assert isinstance(losers[0], ValueError) and "version regression" in str(losers[0])

    persisted = await b.durable().get(run_id)
    assert persisted is not None
    assert persisted.version == parked.version + 1
    if persisted.run.status is RunStatus.QUEUED:
        assert persisted.hitl_answers["ask"]["answer"] == "yes"
        assert "hitl_settlements" not in persisted.graph_state.metadata
        assert await _resume_queued(b, _Ask()) == 1
        completed = await b.durable().get(run_id)
        assert completed is not None and completed.run.status is RunStatus.COMPLETED
    else:
        assert persisted.run.status is RunStatus.CANCELLED
        assert persisted.hitl_answers == {}
        evidence = persisted.graph_state.metadata["hitl_settlements"]["ask"]
        assert evidence["outcome"] == "cancelled"
        assert await _resume_queued(b, _Ask()) == 0


async def test_elapsed_deadline_wins_answer_and_timeout_race_across_replicas(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _Ask(), "ask")

    outcomes = await asyncio.gather(
        a.durable().submit_hitl_answer(
            run_id, "ask", {"answer": "late"}, at=_AFTER, authorization=_authorization()
        ),
        b.durable().timeout_hitl(run_id, "ask", at=_AFTER, authorization=_authorization()),
        return_exceptions=True,
    )
    # The late answer is refused by the durable deadline before any write;
    # the timeout settles deterministically regardless of interleaving.
    assert isinstance(outcomes[0], HitlDeadlineElapsed)
    assert not isinstance(outcomes[1], BaseException)
    persisted = await b.durable().get(run_id)
    assert persisted is not None and persisted.run.status is RunStatus.TIMED_OUT
    assert persisted.hitl_answers == {}
    evidence = persisted.graph_state.metadata["hitl_settlements"]["ask"]
    assert evidence["outcome"] == "timed_out"
    assert await _resume_queued(b, _Ask()) == 0


async def test_second_answer_in_the_mirror_crash_window_cannot_overwrite(
    replicas: tuple[_Replica, _Replica, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for the one-logical-resolution guard (#2721).

    The first answer committed on the continuation; the spine mirror died
    with the writer. A second replica answering the still-PAUSED spine must
    be refused -- before the guard it overwrote the committed answer, giving
    one pause two logical resolutions. The reconcile sweep, not a second
    answer, is the repair for the interrupted mirror.
    """
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _Ask(), "ask")

    async def crashing_mirror(record: Any, *, run_store: Any) -> None:
        raise _ProcessKilled

    monkeypatch.setattr(canonical_store_module, "mirror_lifecycle", crashing_mirror)
    with pytest.raises(_ProcessKilled):
        await a.durable().submit_hitl_answer(
            run_id, "ask", {"answer": "first"}, at=_BEFORE, authorization=_authorization()
        )
    monkeypatch.undo()

    stranded = await b.run_store.get_run(run_id)
    assert stranded is not None and stranded.status is RunStatus.PAUSED
    with pytest.raises(ValueError, match="already has a durable answer"):
        await b.durable().submit_hitl_answer(
            run_id, "ask", {"answer": "second"}, at=_BEFORE, authorization=_authorization()
        )

    assert await b.durable().reconcile_persistence() == 1
    assert await _resume_queued(b, _Ask()) == 1
    completed = await b.durable().get(run_id)
    assert completed is not None and completed.run.status is RunStatus.COMPLETED
    assert completed.hitl_answers["ask"]["answer"] == "first"


async def test_request_change_invalidates_stale_external_approval(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    """AC5: a changed request (new dispatch receipt) refuses the stale approval.

    The node first parks receipt ``h-1``. Its poll timer re-enters it and it
    re-dispatches, persisting receipt ``h-2`` in place of ``h-1``. A completion
    bound to the superseded ``h-1`` receipt is refused without touching the
    pause; only the current request's ``h-2`` completion settles.
    """
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _RedispatchWait(), "work")
    v1 = await a.durable().get(run_id)
    assert v1 is not None and v1.run.status is RunStatus.WAITING
    assert v1.graph_state.metadata["pauses"]["work"]["metadata"]["handle_id"] == "h-1"

    # Timer re-entry re-dispatches: the persisted receipt becomes h-2.
    assert (
        await resume_due_graph_runs(
            store=a.durable(),
            run_store=a.run_store,
            node_resolver_factory=lambda _run: lambda _nid, _g: _RedispatchWait(),
            eligible=lambda _run: True,
        )
        == 1
    )
    v2 = await a.durable().get(run_id)
    assert v2 is not None and v2.run.status is RunStatus.WAITING
    assert v2.graph_state.metadata["pauses"]["work"]["metadata"]["handle_id"] == "h-2"

    # The stale v1 approval cannot settle the changed request, on any replica.
    with pytest.raises(ValueError, match="receipt does not match"):
        await b.durable().submit_external_result(
            run_id, "work", {"status": "completed", "handle_id": "h-1", "result": "stale"}
        )
    unchanged = await b.durable().get(run_id)
    assert unchanged is not None
    assert unchanged.version == v2.version
    assert unchanged.hitl_answers == {}
    assert unchanged.run.status is RunStatus.WAITING

    # The current request's completion settles and continues exactly once.
    settled = await b.durable().submit_external_result(
        run_id, "work", {"status": "completed", "handle_id": "h-2", "result": "fresh"}
    )
    assert settled.run.status is RunStatus.QUEUED
    assert await _resume_queued(b, _RedispatchWait()) == 1
    completed = await b.durable().get(run_id)
    assert completed is not None and completed.run.status is RunStatus.COMPLETED
    assert completed.hitl_answers["work"]["result"] == "fresh"


async def test_forged_receipt_refused_on_peer_replica(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    """AC5 negative at the multi-replica seam: a forged receipt cannot settle.

    A completion whose receipt does not match the persisted dispatch is
    refused on a peer replica that never saw the park; the pause, version and
    answer evidence are untouched. The matching receipt then settles.
    """
    a, b, project_id = replicas
    run_id = await _park(a, project_id, _ExternalWait(), "work")
    parked = await a.durable().get(run_id)
    assert parked is not None and parked.run.status is RunStatus.WAITING

    with pytest.raises(ValueError, match="receipt does not match"):
        await b.durable().submit_external_result(
            run_id, "work", {"status": "completed", "handle_id": "h-forged", "result": "x"}
        )
    unchanged = await b.durable().get(run_id)
    assert unchanged is not None
    assert unchanged.version == parked.version
    assert unchanged.hitl_answers == {}
    assert unchanged.run.status is RunStatus.WAITING

    settled = await b.durable().submit_external_result(
        run_id, "work", {"status": "completed", "handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED
    assert settled.hitl_answers["work"]["result"] == "done"


async def test_sibling_retry_keeps_the_parked_pause_durable_across_replicas(
    replicas: tuple[_Replica, _Replica, str],
) -> None:
    """AC3 + AC1 on PostgreSQL: a retryable sibling cannot destroy a parked interaction.

    One frontier holds a node with a retry budget that fails transiently and a
    sibling that parks on an external interaction. The fold that re-queues the
    retry used to discard the parked sibling: the pause entry vanished from the
    durable record, the walk died terminalizing (``cannot terminalize a Graph
    Run while logical frontier work is owed``) with the Run stranded RUNNING,
    and ``submit_external_result`` was refused forever (``is not parked for an
    external result``) — the interaction could never settle on any replica.

    Repaired, the park is durable *state*: a peer replica that never saw the
    write reads the pause plus the deferred retry, settles the interaction, and
    its own recovery sweep runs the deferred retry once and completes the Run.
    That is also the "no worker held waiting" leg: the walk that parked returns
    control, and a different process finishes the Run.
    """
    a, b, project_id = replicas
    flaky = _Flaky(failures=1)
    nodes = _mixed_nodes(flaky)
    graph = _mixed_graph(project_id)
    admitted = await a.run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    parked = await run_durable_graph(
        graph,
        store=a.durable(),
        run_store=a.run_store,
        run_id=admitted.run_id,
        node_resolver=lambda node_id, _graph: nodes[node_id],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert parked.run.status is RunStatus.WAITING

    # Read back on the peer's independent connections: the parked frontier is
    # one durable record — pause entry, deferred retry, and the commit whose
    # resulting frontier is the parked one.
    peer = await b.durable().get(admitted.run_id)
    assert peer is not None
    assert peer.run.status is RunStatus.WAITING
    assert peer.graph_state.active_node_ids == ("work",)
    assert peer.graph_state.metadata["pauses"]["work"]["metadata"]["handle_id"] == "h-1"
    assert tuple(peer.graph_state.metadata["deferred_frontier"]) == ("flaky",)
    assert peer.traversal_commits[-1].resulting_frontier == ("work",)
    flaky_rows = [n for n in peer.node_runs if n.node_id == "flaky"]
    assert [n.status for n in flaky_rows] == [RunStatus.FAILED]

    # The peer settles the interaction, then its own sweep finishes the Run:
    # the deferred retry runs exactly once and nothing is left owed.
    settled = await b.durable().submit_external_result(
        admitted.run_id,
        "work",
        {"status": "completed", "handle_id": "h-1", "result": "done"},
    )
    assert settled.run.status is RunStatus.QUEUED
    assert (
        await recover_queued_graph_runs(
            store=b.durable(),
            run_store=b.run_store,
            node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
            eligible=lambda run: run.run_id == admitted.run_id,
        )
        == 1
    )

    completed = await b.durable().get(admitted.run_id)
    assert completed is not None
    assert completed.run.status is RunStatus.COMPLETED
    assert [n.status for n in completed.node_runs if n.node_id == "flaky"] == [
        RunStatus.FAILED,
        RunStatus.COMPLETED,
    ]
    assert flaky.calls == 2
    work_runs = [n for n in completed.node_runs if n.node_id == "work"]
    assert len(work_runs) == 1
    assert work_runs[0].status is RunStatus.COMPLETED
    assert work_runs[0].accepted_outcome is not None
    assert completed.hitl_answers["work"]["result"] == "done"
    assert "deferred_frontier" not in completed.graph_state.metadata
    assert "pauses" not in completed.graph_state.metadata
