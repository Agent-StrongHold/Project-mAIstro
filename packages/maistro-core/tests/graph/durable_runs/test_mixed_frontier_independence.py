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
(``run_durable_graph`` / ``store.submit_external_result`` /
``resume_durable_graph``):

- the completing branch is durably COMPLETED with an accepted outcome and its
  own TraversalCommit while the run parks WAITING (the former strict-xfail
  reproduction, which failed pre-fix for exactly the documented reason);
- settling the external pause continues the mixed run to COMPLETED exactly
  once — no second settlement of the already-committed sibling;
- a fan-in fed by both branches defers while one branch parks and executes
  once, with both branches' outputs, after the pause settles.

The same contract holds when a sibling *fails retryably* instead of completing
(``_fold_failures``): the retries defer behind the parked interaction exactly
as routed successors do, so the pause entry stays durable and settleable.
Pre-fix that fold dropped the parked sibling; probed at the pre-fix commit
(``failures=1``, ``max_attempts=2``):

- ``run_durable_graph`` raised ``ValueError: cannot terminalize a Graph Run
  while logical frontier work is owed`` (``executor.py:1341``);
- the last persisted record was ``run.status=running`` with
  ``active_node_ids=()`` and ``pauses={}`` — the Run stranded, the pause gone;
- the ``wait`` NodeRun stayed open (``waiting``) forever, and a late
  ``submit_external_result`` was refused with ``is not parked for an external
  result``;
- with a fan-in, the join had already been committed COMPLETED on partial
  evidence — ``{'text': '+retried-ok'}``, i.e. the parked branch's output
  absent (both outputs absent in the shape where nothing else completed).

The remaining tests below pin the repaired behavior (pause durable, retries
deferred, fan-in waiting), the independently-completed leg of the same fold,
the exhausted-retry boundary, the same fold through the human-decision seam
(``submit_hitl_answer``: the parking commit is seam-agnostic, and that shape
stranded identically pre-fix), and — in
``test_pg_external_settlement_replicas.py`` — that the repaired park survives a
real PostgreSQL replica switch.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel

from maistro.graph import Edge
from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    RunStatus,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HARNESS,
    PAUSE_AWAITING_HUMAN_ANSWER,
    now_utc,
    pause_until,
    resumed_pause,
)

from .._canonical_helpers import graph_from_dag, hitl_authorization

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


class _TimedPoll(BaseNode[_In, _WaitOut]):
    """Parks WAITING on a timer-resumable pause with a future wakeup.

    Unlike ``_ExternalWait`` (receipt answer-gated, immediately due), this is
    the poll contract the timer sweep owns: the pause carries its own absolute
    ``resume_at`` and the node re-enters only when that wakeup has elapsed
    (``resumed_pause`` is stamped from the persisted pause carry).
    """

    kind: ClassVar[str] = "test.mixed_frontier.timed_poll"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _WaitOut

    def __init__(self) -> None:
        self.calls = 0
        self.wakeup_at = now_utc()

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _WaitOut:
        from datetime import timedelta

        self.calls += 1
        if resumed_pause(ctx):
            return _WaitOut(wait="polled")
        self.wakeup_at = now_utc() + timedelta(seconds=60)
        pause_until(
            PAUSE_AWAITING_HARNESS,
            resume_at=self.wakeup_at,
            metadata={"poll": "timed"},
        )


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


class _FlakyOut(BaseModel):
    flaky: str = "retried-ok"


class _FlakyJoinIn(BaseModel):
    wait: str = ""
    flaky: str = ""


class _FlakyJoin(BaseNode[_FlakyJoinIn, _Out]):
    kind: ClassVar[str] = "test.mixed_frontier.flaky_join"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _FlakyJoinIn
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _FlakyJoinIn, ctx: NodeContext) -> _Out:
        return _Out(text=f"{inputs.wait}+{inputs.flaky}")


class _Flaky(BaseNode[_In, _FlakyOut]):
    """Fails the first ``failures`` visits with a retryable error, then succeeds."""

    kind: ClassVar[str] = "test.mixed_frontier.flaky"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _FlakyOut

    def __init__(self, failures: int) -> None:
        self.remaining = failures
        self.calls = 0

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _FlakyOut:
        del inputs, ctx
        self.calls += 1
        if self.remaining > 0:
            self.remaining -= 1
            raise ValueError("transient failure")
        return _FlakyOut()


def _flaky_mixed_graph(*, with_join: bool = False) -> Graph:
    """start fans out to {flaky (retry budget 2), wait (external pause)} [+ join]."""
    nodes = [
        Node(node_id="start", node_type=_Compute.kind),
        Node(node_id="flaky", node_type=_Flaky.kind, policies={"max_attempts": 2}),
        Node(node_id="wait", node_type=_ExternalWait.kind),
    ]
    edges = [
        Edge(edge_id="s-f", from_node="start", to_node="flaky"),
        Edge(
            edge_id="s-w",
            from_node="start",
            to_node="wait",
            metadata={"parallel": True},
        ),
    ]
    if with_join:
        nodes.append(Node(node_id="join", node_type=_FlakyJoin.kind))
        edges.extend(
            [
                Edge(edge_id="f-j", from_node="flaky", to_node="join"),
                Edge(edge_id="w-j", from_node="wait", to_node="join"),
            ]
        )
    return Graph(
        graph_id="flaky-mixed-frontier",
        workspace_id="test-workspace",
        project_id="test-project",
        name="flaky-mixed-frontier",
        nodes=nodes,
        edges=edges,
        metadata={"entry_node": "start"},
    )


def _flaky_resolver(nodes: dict[str, BaseNode[Any, Any]]):
    return lambda node_id, _graph: nodes[node_id]


async def test_retryable_failure_beside_external_pause_keeps_the_pause_settleable() -> None:
    """A sibling's transient failure must not destroy a parked interaction.

    Pre-fix, ``_fold_failures`` dropped the paused sibling: the pause entry
    vanished from the durable state, terminalization raised ``cannot
    terminalize a Graph Run while logical frontier work is owed`` with the Run
    persisted as running, and ``submit_external_result`` was refused forever
    ("is not parked for an external result") — the interaction could never
    settle. Now the retries defer behind the park exactly as routed successors
    do: the run parks WAITING with the pause entry durable, the deferred retry
    executes after settlement, and the run completes.
    """
    flaky = _Flaky(failures=1)
    nodes: dict[str, BaseNode[Any, Any]] = {
        "start": _Compute(),
        "flaky": flaky,
        "wait": _ExternalWait(),
    }
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _flaky_mixed_graph(),
        store=store,
        node_resolver=_flaky_resolver(nodes),
        actor_principal_id="test-actor",
    )

    # The park survives the retryable failure: pause entry durable, run
    # WAITING on the paused member only, failed visit recorded as evidence.
    assert record.run.status is RunStatus.WAITING
    assert record.graph_state.active_node_ids == ("wait",)
    pause = record.graph_state.metadata["pauses"]["wait"]
    assert pause["metadata"]["handle_id"] == "h-1"
    flaky_failed = [n for n in record.node_runs if n.node_id == "flaky"]
    assert [n.status for n in flaky_failed] == [RunStatus.FAILED]
    assert flaky.calls == 1
    # The frontier shrink is authoritative: one commit whose resulting frontier
    # is the parked frontier, chained through the advancing commit.
    commits = record.traversal_commits
    assert commits[-1].resulting_frontier == ("wait",)
    assert commits[-1].prior_commit_id == commits[0].traversal_commit_id
    assert commits[-1].resulting_frontier == record.graph_state.active_node_ids

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=_flaky_resolver(nodes),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    flaky_runs = [n for n in resumed.node_runs if n.node_id == "flaky"]
    assert [n.status for n in flaky_runs] == [RunStatus.FAILED, RunStatus.COMPLETED]
    assert flaky.calls == 2  # the deferred retry executed exactly once
    assert "deferred_frontier" not in resumed.graph_state.metadata


class _HumanAsk(BaseNode[_In, _WaitOut]):
    """Parks PAUSED on a human answer; consumes the submitted answer on resume."""

    kind: ClassVar[str] = "test.mixed_frontier.ask"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _WaitOut

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _WaitOut:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        if isinstance(answers, dict) and answers.get(ctx.node_id):
            return _WaitOut(wait="answered")
        pause_until(PAUSE_AWAITING_HUMAN_ANSWER, metadata={"question": "Proceed?"})


def _human_mixed_graph() -> Graph:
    """start fans out to {flaky (retry budget 2), ask (human HITL pause)}."""
    return Graph(
        graph_id="flaky-human-mixed-frontier",
        workspace_id="test-workspace",
        project_id="test-project",
        name="flaky-human-mixed-frontier",
        nodes=[
            Node(node_id="start", node_type=_Compute.kind),
            Node(node_id="flaky", node_type=_Flaky.kind, policies={"max_attempts": 2}),
            Node(node_id="ask", node_type=_HumanAsk.kind),
        ],
        edges=[
            Edge(edge_id="s-f", from_node="start", to_node="flaky"),
            Edge(edge_id="s-a", from_node="start", to_node="ask", metadata={"parallel": True}),
        ],
        metadata={"entry_node": "start"},
    )


async def test_retryable_failure_beside_human_pause_keeps_the_pause_answerable() -> None:
    """The same fold through the human-decision seam: the pause stays answerable.

    ``_commit_parked_frontier`` is seam-agnostic: a human pause (run PAUSED)
    parks beside a retryable failure exactly as an external one does (run
    WAITING). Pre-fix this shape stranded the same way — the retry fold popped
    the pause entry, terminalization raised ``cannot terminalize a Graph Run
    while logical frontier work is owed`` — so the answer door was gone with
    it. Now the answer settles through ``submit_hitl_answer`` and the resumed
    walk runs the deferred retry once and completes; the retry never ran while
    the human answer was owed.
    """
    flaky = _Flaky(failures=1)
    nodes: dict[str, BaseNode[Any, Any]] = {
        "start": _Compute(),
        "flaky": flaky,
        "ask": _HumanAsk(),
    }
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _human_mixed_graph(),
        store=store,
        node_resolver=_flaky_resolver(nodes),
        actor_principal_id="test-actor",
    )

    # The park survives the retryable failure through the HITL seam: run PAUSED
    # on the asking member only, pause entry durable as kind ``hitl``, the
    # failed visit kept as evidence, the retry deferred behind the answer.
    assert record.run.status is RunStatus.PAUSED
    assert record.graph_state.active_node_ids == ("ask",)
    pause = record.graph_state.metadata["pauses"]["ask"]
    assert pause["kind"] == "hitl"
    assert pause["metadata"]["question"] == "Proceed?"
    assert tuple(record.graph_state.metadata["deferred_frontier"]) == ("flaky",)
    assert [n.status for n in record.node_runs if n.node_id == "flaky"] == [RunStatus.FAILED]
    assert flaky.calls == 1  # the retry did not run while the answer was owed
    assert record.traversal_commits[-1].resulting_frontier == ("ask",)

    answered = await store.submit_hitl_answer(
        record.run_id, "ask", {"answer": "yes"}, authorization=hitl_authorization()
    )
    assert answered.run.status is RunStatus.QUEUED
    assert answered.graph_state.active_node_ids == ("ask",)

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=_flaky_resolver(nodes),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    assert [n.status for n in resumed.node_runs if n.node_id == "flaky"] == [
        RunStatus.FAILED,
        RunStatus.COMPLETED,
    ]
    assert flaky.calls == 2  # the deferred retry executed exactly once
    ask_run = next(n for n in resumed.node_runs if n.node_id == "ask")
    assert ask_run.status is RunStatus.COMPLETED
    assert ask_run.accepted_outcome is not None
    assert resumed.hitl_answers["ask"]["answer"] == "yes"
    assert "pauses" not in resumed.graph_state.metadata
    assert "deferred_frontier" not in resumed.graph_state.metadata


async def test_retry_success_beside_pause_fanin_joins_once_with_both_outputs() -> None:
    """The fan-in join waits for the paused branch and joins once, with both outputs.

    Pre-fix the join was committed COMPLETED during the stranded walk with the
    parked branch's output absent (probed: ``{'text': '+retried-ok'}``), and
    the walk then crashed terminalizing — corrupt durable evidence. Now the
    join is deferred until the pause settles and the retry succeeds, and it
    runs exactly once with both branches' real outputs.
    """
    flaky = _Flaky(failures=1)
    nodes: dict[str, BaseNode[Any, Any]] = {
        "start": _Compute(),
        "flaky": flaky,
        "wait": _ExternalWait(),
        "join": _FlakyJoin(),
    }
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _flaky_mixed_graph(with_join=True),
        store=store,
        node_resolver=_flaky_resolver(nodes),
        actor_principal_id="test-actor",
    )

    assert record.run.status is RunStatus.WAITING
    assert record.graph_state.metadata["pauses"]["wait"]["metadata"]["handle_id"] == "h-1"
    # No join NodeRun exists while one predecessor is parked and the other owes
    # a retry: the join must not execute against partial inputs.
    assert "join" not in _by_node(record)

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=_flaky_resolver(nodes),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    join_runs = [n for n in resumed.node_runs if n.node_id == "join"]
    assert len(join_runs) == 1
    assert join_runs[0].result == {"text": "answered+retried-ok"}
    assert join_runs[0].accepted_outcome is not None
    assert flaky.calls == 2
    assert "deferred_frontier" not in resumed.graph_state.metadata
    assert "deferred_fanins" not in resumed.graph_state.metadata


async def test_exhausted_retry_beside_pause_fails_the_run_only_after_settlement() -> None:
    """An exhausted retry budget still fails the Run — after the park settles.

    The canonical all-or-nothing retry rule is unchanged: when the deferred
    retry exhausts its budget the Run fails. The boundary is *when*: pre-fix
    the run failed immediately and destroyed the parked sibling; now the
    interaction settles first (its pause stayed settleable), and only the
    second failure terminalizes the Run. Deterministic: no join exists in this
    shape, and every open NodeRun settles with the Run.
    """
    flaky = _Flaky(failures=2)  # budget 2, both visits fail
    nodes: dict[str, BaseNode[Any, Any]] = {
        "start": _Compute(),
        "flaky": flaky,
        "wait": _ExternalWait(),
    }
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _flaky_mixed_graph(),
        store=store,
        node_resolver=_flaky_resolver(nodes),
        actor_principal_id="test-actor",
    )

    # First failure is retryable: the run parks with the pause intact.
    assert record.run.status is RunStatus.WAITING
    assert record.graph_state.metadata["pauses"]["wait"]["metadata"]["handle_id"] == "h-1"
    assert flaky.calls == 1

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=_flaky_resolver(nodes),
    )
    assert resumed.run.status is RunStatus.FAILED
    assert flaky.calls == 2
    flaky_runs = [n for n in resumed.node_runs if n.node_id == "flaky"]
    assert [n.status for n in flaky_runs] == [RunStatus.FAILED, RunStatus.FAILED]
    wait_run = next(n for n in resumed.node_runs if n.node_id == "wait")
    assert wait_run.status is RunStatus.COMPLETED
    assert wait_run.accepted_outcome is not None
    assert "join" not in _by_node(resumed)


def _tri_graph() -> Graph:
    """start fans out to {ok (completes), flaky (retry budget 2), wait (parks)}."""
    return Graph(
        graph_id="flaky-mixed-frontier-tri",
        workspace_id="test-workspace",
        project_id="test-project",
        name="flaky-mixed-frontier-tri",
        nodes=[
            Node(node_id="start", node_type=_Compute.kind),
            Node(node_id="ok", node_type=_Compute.kind),
            Node(node_id="flaky", node_type=_Flaky.kind, policies={"max_attempts": 2}),
            Node(node_id="wait", node_type=_ExternalWait.kind),
        ],
        edges=[
            Edge(edge_id="s-o", from_node="start", to_node="ok", metadata={"parallel": True}),
            Edge(edge_id="s-f", from_node="start", to_node="flaky", metadata={"parallel": True}),
            Edge(edge_id="s-w", from_node="start", to_node="wait", metadata={"parallel": True}),
        ],
        metadata={"entry_node": "start"},
    )


async def test_completed_and_retryable_siblings_both_survive_a_parked_member() -> None:
    """The full three-way mixed frontier: acceptance, retry and park in one fold.

    ``_fold_failures`` is the fold that decides all three dispositions at once.
    Each must survive the others: the independent sibling keeps its durable
    acceptance (AC3), the parked interaction keeps its pause entry (AC1), and
    the retry is deferred rather than dropped — and the retry must not be
    executed while the sibling is still awaiting an external answer.
    """
    flaky = _Flaky(failures=1)
    nodes: dict[str, BaseNode[Any, Any]] = {
        "start": _Compute(),
        "ok": _Compute(),
        "flaky": flaky,
        "wait": _ExternalWait(),
    }
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _tri_graph(),
        store=store,
        node_resolver=_flaky_resolver(nodes),
        actor_principal_id="test-actor",
    )

    assert record.run.status is RunStatus.WAITING
    assert record.graph_state.active_node_ids == ("wait",)
    assert record.graph_state.metadata["pauses"]["wait"]["metadata"]["handle_id"] == "h-1"
    assert tuple(record.graph_state.metadata["deferred_frontier"]) == ("flaky",)
    ok_runs = [n for n in record.node_runs if n.node_id == "ok"]
    assert [n.status for n in ok_runs] == [RunStatus.COMPLETED]
    assert ok_runs[0].accepted_outcome is not None
    assert [n.status for n in record.node_runs if n.node_id == "flaky"] == [RunStatus.FAILED]
    # The independent sibling's acceptance is committed in the parking commit.
    parked = record.traversal_commits[-1]
    assert parked.ordered_source_node_run_ids == (ok_runs[0].node_run_id,)
    assert parked.resulting_frontier == record.graph_state.active_node_ids

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=_flaky_resolver(nodes),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    assert [n for n in resumed.node_runs if n.node_id == "ok"] == ok_runs  # accepted once
    assert [n.status for n in resumed.node_runs if n.node_id == "flaky"] == [
        RunStatus.FAILED,
        RunStatus.COMPLETED,
    ]
    assert flaky.calls == 2
    assert "deferred_frontier" not in resumed.graph_state.metadata


class _TriJoinIn(BaseModel):
    # Fan-in inputs merge by output field name: ``ok`` runs the compute node,
    # so its output arrives under ``compute``.
    compute: str = ""
    wait: str = ""


class _TriJoin(BaseNode[_TriJoinIn, _Out]):
    """Fan-in fed by the independently completing branch and the parked branch."""

    kind: ClassVar[str] = "test.mixed_frontier.tri_join"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _TriJoinIn
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _TriJoinIn, ctx: NodeContext) -> _Out:
        return _Out(text=f"{inputs.compute}+{inputs.wait}")


def _fanin_tri_graph() -> Graph:
    """start fans out to {ok, flaky(retry budget 2), wait(parks)}; ok+wait fan in to join."""
    return Graph(
        graph_id="flaky-mixed-fanin",
        workspace_id="test-workspace",
        project_id="test-project",
        name="flaky-mixed-fanin",
        nodes=[
            Node(node_id="start", node_type=_Compute.kind),
            Node(node_id="ok", node_type=_Compute.kind),
            Node(node_id="flaky", node_type=_Flaky.kind, policies={"max_attempts": 2}),
            Node(node_id="wait", node_type=_ExternalWait.kind),
            Node(node_id="join", node_type=_TriJoin.kind),
        ],
        edges=[
            Edge(edge_id="s-o", from_node="start", to_node="ok", metadata={"parallel": True}),
            Edge(edge_id="s-f", from_node="start", to_node="flaky", metadata={"parallel": True}),
            Edge(edge_id="s-w", from_node="start", to_node="wait", metadata={"parallel": True}),
            Edge(edge_id="o-j", from_node="ok", to_node="join"),
            Edge(edge_id="w-j", from_node="wait", to_node="join"),
        ],
        metadata={"entry_node": "start"},
    )


async def test_retry_fold_defers_a_fanin_whose_other_predecessor_is_parked() -> None:
    """The fan-in partition must treat a parked sibling as live owed work.

    ``ok`` completes and routes ``join``; ``flaky`` fails retryably; ``wait``
    parks. ``join`` also reads ``wait``, so routing it from the completed
    branch alone must not make it executable: it is deferred until the pause
    settles, then runs once with both predecessors' real outputs — the
    independently completed branch's output included. Without the
    parked member in the partition's live roots, ``join`` is scheduled with
    ``wait``'s output absent — the same corrupt-join family the fold's
    lost-park bug produced.
    """
    flaky = _Flaky(failures=1)
    nodes: dict[str, BaseNode[Any, Any]] = {
        "start": _Compute(),
        "ok": _Compute(),
        "flaky": flaky,
        "wait": _ExternalWait(),
        "join": _TriJoin(),
    }
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _fanin_tri_graph(),
        store=store,
        node_resolver=_flaky_resolver(nodes),
        actor_principal_id="test-actor",
    )

    assert record.run.status is RunStatus.WAITING
    assert "join" not in _by_node(record)
    assert tuple(record.graph_state.metadata["deferred_fanins"]) == ("join",)
    assert tuple(record.graph_state.metadata["deferred_frontier"]) == ("flaky",)
    assert record.graph_state.metadata["pauses"]["wait"]["metadata"]["handle_id"] == "h-1"

    settled = await store.submit_external_result(
        record.run_id, "wait", {"handle_id": "h-1", "result": "done"}
    )
    assert settled.run.status is RunStatus.QUEUED

    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=_flaky_resolver(nodes),
    )
    assert resumed.run.status is RunStatus.COMPLETED
    join_runs = [n for n in resumed.node_runs if n.node_id == "join"]
    assert len(join_runs) == 1
    assert join_runs[0].result == {"text": "computed+answered"}
    assert flaky.calls == 2
    assert "deferred_frontier" not in resumed.graph_state.metadata
    assert "deferred_fanins" not in resumed.graph_state.metadata


async def test_ready_successors_progress_beside_a_timer_wait_and_wakeup_preserved() -> None:
    """#2724 AC1 through the timer seam: the chain spends while the poll parks.

    The progressing-park is not human-only: a timer-resumable pause with a
    future wakeup parks the run exactly once — chain work behind it executes
    (no ``deferred_frontier``), the re-park restores the parked member to the
    frontier and preserves the pause's own wakeup, an early resume (tick
    before the wakeup) neither re-polls the node nor loses the wakeup, and
    the resume at the wakeup re-polls once and completes the Run.
    """
    from datetime import timedelta

    poll = _TimedPoll()
    nodes = {
        "start": _Compute(),
        "poll": poll,
        "chain1": _Compute(),
        "chain2": _Compute(),
    }
    dag = {
        "id": "timed-poll-with-chain",
        "entry_node": "start",
        "nodes": [
            {"id": "start", "kind": _Compute.kind},
            {"id": "poll", "kind": _TimedPoll.kind},
            {"id": "chain1", "kind": _Compute.kind},
            {"id": "chain2", "kind": _Compute.kind},
        ],
        "edges": [
            {"id": "s-p", "from_node": "start", "to_node": "poll"},
            {"id": "s-c", "from_node": "start", "to_node": "chain1", "parallel": True},
            {"id": "c1-c2", "from_node": "chain1", "to_node": "chain2"},
        ],
    }
    resolver = lambda node_id, _graph: nodes[node_id]  # noqa: E731 — test-local mapping

    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        graph_from_dag(dag, project_id="test-project"),
        store=store,
        node_resolver=resolver,
        actor_principal_id="test-actor",
    )
    assert poll.calls == 1
    assert record.run.status is RunStatus.WAITING
    assert record.graph_state.active_node_ids == ("poll",)
    assert _by_node(record)["chain1"] is RunStatus.COMPLETED
    assert _by_node(record)["chain2"] is RunStatus.COMPLETED
    assert "deferred_frontier" not in record.graph_state.metadata
    # The wakeup is the pause's own future timestamp, preserved by the repark.
    assert record.resume_at == poll.wakeup_at
    assert record.graph_state.metadata["pauses"]["poll"]["metadata"]["poll"] == "timed"
    commit = record.traversal_commits[-1]
    assert commit.resulting_frontier == ("poll",)
    assert commit.resulting_frontier == record.graph_state.active_node_ids

    # A tick before the wakeup must not re-enter the node's body, and must
    # not consume or shift the wakeup.
    early_tick = poll.wakeup_at - timedelta(seconds=1)
    await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=resolver,
        now=early_tick,
    )
    parked_again = await store.get(record.run_id)
    assert parked_again is not None and parked_again.run.status is RunStatus.WAITING
    assert parked_again.resume_at == poll.wakeup_at
    assert parked_again.graph_state.metadata["pauses"]["poll"]["metadata"]["poll"] == "timed"

    # The node body is not re-entered by the early resume: the second dispatch
    # only happens once the wakeup has elapsed, and it completes the Run.
    resumed = await resume_durable_graph(
        record.run_id,
        store=store,
        node_resolver=resolver,
        now=poll.wakeup_at,
    )
    assert resumed.run.status is RunStatus.COMPLETED
    assert poll.calls == 2
    by_node = _by_node(resumed)
    assert by_node["poll"] is RunStatus.COMPLETED
    assert "pauses" not in resumed.graph_state.metadata
    assert "deferred_frontier" not in resumed.graph_state.metadata
