"""AC3 (#2721): independent branches proceed beside an externally paused sibling.

Issue #2721 acceptance criterion "independent branches proceed" asks that an
unanswered external pause never blocks an independent branch. The canonical
executor used to fail this in the *mixed* frontier — one frontier member
completing while a sibling parks — because the pause checkpoint shrank
``graph_state.active_node_ids`` to the paused members without recording a
TraversalCommit for the completed sibling, violating the durable-record
invariant

    commits[-1].resulting_frontier == graph_state.active_node_ids
    (packages/maistro-core/src/maistro/graph/durable_runs/types.py)

and failing the whole Run: one branch's pause cost its independent sibling its
durable outcome. The uniform pause case (every frontier member pauses, e.g.
``test_frontier_hitl.py``) keeps the frontier equal to the prior commit's and
was unaffected; the all-compute fan-out (``test_frontier_execution.py``) never
enters the pause path.

``authoritative_fold._commit_parked_frontier`` now commits the completed
subset in the same durable checkpoint that parks the paused members — one
TraversalCommit whose resulting frontier is the parked frontier, with routed
successors deferred until the pause settles. These tests prove the three legs
of the criterion end to end on the real durable executor
(``run_durable_graph`` / ``submit_external_result`` / ``resume_durable_graph``):

- the completing branch is durably COMPLETED with an accepted outcome and its
  own TraversalCommit while the run parks WAITING (the former strict-xfail
  reproduction, which failed pre-fix for exactly the documented reason);
- settling the external pause continues the mixed run to COMPLETED exactly
  once — no second settlement of the already-committed sibling;
- a fan-in fed by both branches defers while one branch parks and executes
  once, with both branches' outputs, after the pause settles.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel

from maistro.graph.definitions import Graph
from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    RunStatus,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import PAUSE_AWAITING_HARNESS, now_utc, pause_until

from .._canonical_helpers import graph_from_dag

_RECEIPT = {"handle_id": "h-1"}


class _In(BaseModel):
    pass


class _Out(BaseModel):
    text: str = "ok"


class _WaitOut(BaseModel):
    wait: str = "answered"


class _ComputeOut(BaseModel):
    compute: str = "computed"


class _ExternalWait(BaseNode[_In, _WaitOut]):
    """Parks WAITING on a system-owned pause; consumes the delivered result."""

    kind: ClassVar[str] = "test.mixed_frontier.wait"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _WaitOut

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _WaitOut:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        if isinstance(answers, dict) and answers.get(ctx.node_id):
            return _WaitOut(wait="answered")
        # Immediately due, so the resumed visit re-enters this body instead of
        # replaying the parked Attempt until its poll timer elapses.
        pause_until(PAUSE_AWAITING_HARNESS, resume_at=now_utc(), metadata=dict(_RECEIPT))


class _Compute(BaseNode[_In, _ComputeOut]):
    kind: ClassVar[str] = "test.mixed_frontier.compute"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _ComputeOut

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _ComputeOut:
        return _ComputeOut(compute="computed")


class _JoinIn(BaseModel):
    wait: str = ""
    compute: str = ""


class _Join(BaseNode[_JoinIn, _Out]):
    kind: ClassVar[str] = "test.mixed_frontier.join"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _JoinIn
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _JoinIn, ctx: NodeContext) -> _Out:
        return _Out(text=f"{inputs.wait}+{inputs.compute}")


def _resolver(node_id: str, dag: dict[str, Any]) -> BaseNode[Any, Any]:
    nodes = {
        "wait": _ExternalWait(),
        "compute": _Compute(),
        "start": _Compute(),
        "join": _Join(),
    }
    return nodes[node_id]


def _mixed_dag(*, with_join: bool = False) -> dict[str, Any]:
    dag: dict[str, Any] = {
        "id": "mixed-frontier",
        "entry_node": "start",
        "nodes": [
            {"id": "start", "kind": _Compute.kind},
            {"id": "wait", "kind": _ExternalWait.kind},
            {"id": "compute", "kind": _Compute.kind},
        ],
        "edges": [
            {"id": "s-w", "from_node": "start", "to_node": "wait"},
            {"id": "s-c", "from_node": "start", "to_node": "compute", "parallel": True},
        ],
    }
    if with_join:
        dag["nodes"].append({"id": "join", "kind": _Join.kind})
        dag["edges"].extend(
            [
                {"id": "w-j", "from_node": "wait", "to_node": "join"},
                {"id": "c-j", "from_node": "compute", "to_node": "join"},
            ]
        )
    return dag


async def _run_mixed(store: InMemoryDurableRunStore, *, with_join: bool = False):
    graph: Graph = graph_from_dag(_mixed_dag(with_join=with_join), project_id="test-project")
    record = await run_durable_graph(
        graph,
        store=store,
        node_resolver=lambda node_id, _graph: _resolver(node_id, _mixed_dag()),
        actor_principal_id="test-actor",
    )
    return record


def _by_node(record) -> dict[str, RunStatus]:
    return {node_run.node_id: node_run.status for node_run in record.node_runs}


async def test_independent_compute_branch_proceeds_beside_an_external_pause() -> None:
    """The completing sibling is durably accepted while the run parks WAITING.

    Pre-fix this was the strict-xfail reproduction: the pause checkpoint
    shrank the frontier to paused-only without committing the completed
    sibling, violating the latest-TraversalCommit-frontier invariant and
    failing the Run. The fix commits the completed subset in the same
    checkpoint that parks the pause.
    """
    store = InMemoryDurableRunStore()
    record = await _run_mixed(store)

    assert record.run.status is RunStatus.WAITING
    by_node = _by_node(record)
    assert by_node["compute"] is RunStatus.COMPLETED
    assert by_node["wait"] is RunStatus.WAITING

    # The park is the canonical external seam: receipt persisted, run parked
    # on the paused member only.
    pause = record.graph_state.metadata["pauses"]["wait"]
    assert pause["metadata"]["handle_id"] == "h-1"
    assert record.graph_state.active_node_ids == ("wait",)

    # The completed sibling carries durable acceptance: its own TraversalCommit
    # whose resulting frontier is the parked frontier, with an accepted
    # outcome — one logical resolution, not a discarded branch.
    compute_run = next(n for n in record.node_runs if n.node_id == "compute")
    assert compute_run.accepted_outcome is not None
    assert compute_run.accepted_outcome.logical_status is RunStatus.COMPLETED
    commits = record.traversal_commits
    assert len(commits) == 2
    parked = commits[-1]
    assert parked.ordered_source_node_run_ids == (compute_run.node_run_id,)
    assert parked.resulting_frontier == ("wait",)
    assert parked.prior_commit_id == commits[0].traversal_commit_id
    assert parked.resulting_frontier == record.graph_state.active_node_ids


async def test_settled_external_pause_continues_mixed_frontier_to_completion() -> None:
    """Settlement continues the mixed run exactly once, to COMPLETED.

    Pre-fix the run never reached WAITING (it failed at the mixed fold), so
    no settlement was possible; post-fix the parked pause settles through the
    canonical seam and the resumed walk completes both branches.
    """
    store = InMemoryDurableRunStore()
    record = await _run_mixed(store)
    assert record.run.status is RunStatus.WAITING

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED
    assert settled.graph_state.active_node_ids == ("wait",)

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=lambda node_id, _graph: _resolver(node_id, _mixed_dag()),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    by_node = _by_node(resumed)
    assert by_node["wait"] is RunStatus.COMPLETED
    assert by_node["compute"] is RunStatus.COMPLETED
    # The compute branch's commit from the parked fold survives settlement:
    # exactly one accepted outcome for it across the whole run.
    compute_runs = [n for n in resumed.node_runs if n.node_id == "compute"]
    assert len(compute_runs) == 1
    assert compute_runs[0].accepted_outcome is not None
    # The chain grew through settlement without rewriting history: the parked
    # commit keeps its identity and every later commit links through it.
    parked = record.traversal_commits[-1]
    assert resumed.traversal_commits[1].traversal_commit_id == parked.traversal_commit_id
    for commit in resumed.traversal_commits[2:]:
        assert commit.commit_sequence > parked.commit_sequence


async def test_mixed_frontier_fanin_defers_until_pause_settles() -> None:
    """A fan-in fed by both branches waits for the parked branch, then joins once.

    The completed branch's fan-in successor must not run while its other
    predecessor parks (one pause, one join), and must run exactly once with
    both branches' outputs after settlement.
    """
    store = InMemoryDurableRunStore()
    record = await _run_mixed(store, with_join=True)

    assert record.run.status is RunStatus.WAITING
    by_node = _by_node(record)
    assert by_node["compute"] is RunStatus.COMPLETED
    assert by_node["wait"] is RunStatus.WAITING
    assert "join" not in by_node  # deferred: fan-in waits for the live branch

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED
    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=lambda node_id, _graph: _resolver(node_id, _mixed_dag()),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    by_node = _by_node(resumed)
    assert by_node["join"] is RunStatus.COMPLETED
    join_runs = [n for n in resumed.node_runs if n.node_id == "join"]
    assert len(join_runs) == 1
    join_run = join_runs[0]
    # The join output names both branches' outputs: the compute branch's
    # committed result survived the park and reached the fan-in.
    assert join_run.result == {"text": "answered+computed"}
    assert join_run.accepted_outcome is not None
    assert join_run.accepted_outcome.result == {"text": "answered+computed"}
