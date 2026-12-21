"""M8-M S5 research harness — hierarchical delegation and depth economics.

Issue #3012 (slice ``m8m-hierarchy-depth`` of epic #912, initiative #879).
Hypothesis under study: quality per unit of cost and coordination overhead as
a function of *delegation depth* — does a deeper hierarchy of orchestrators
beat one capable agent inline, and where does another level stop paying?

This module is a RESEARCH ARTIFACT, not product code. Unlike the M8-D2
synthesis harness it *executes*: every arm below runs a real canonical
``Graph -> Run -> NodeRun -> Attempt`` through the shipped durable executor
(``run_durable_graph`` on the in-memory durable store), with the real
``agent.synth_dag`` node enforcing the real hard depth cap, the real
``agent.delegate_remote`` node pausing on a real in-process delegation, and
the real ``a2a`` hop budget. What is scripted is the *model*: the synthesizer,
the sub-objective planner, the proportionality judge and the leaf workers are
deterministic stand-ins with fixed per-call token bills. They are fixtures for
validating the machinery and for making the *structural* economics of depth
measurable (M8 guardrail 3): the counts, the cap refusal, the failure
propagation and the token *ratios* are real properties of the canonical
executor; the absolute token numbers and any quality claim about real models
are not evidence and must never be quoted as such (M8 guardrail 5).

Canonical seams exercised (pinned by an AST allowlist test):

- ``maistro.graph.depth`` — the depth taxonomy ``get_role``/``can_spawn`` that
  ``agent.synth_dag`` enforces, plus the two production-unused helpers
  ``compute_subgraph_depths``/``validate_depth`` (banked in
  ``quality/vulture-baseline.json``), exercised here as the *planning oracle*
  and cross-checked against the depths the executor actually records.
- ``maistro.graph.nodes.agent_synth_dag`` — the executable hierarchy seam:
  ``AgentSynthDagNode`` with its shipped default ``_DEFAULT_MAX_DEPTH`` (the
  harness never passes ``max_depth``), dispatching each synthesized sub-graph
  as a canonical child Run with ``synth_depth`` threaded one level deeper.
- ``maistro.graph.durable_runs`` — ``run_durable_graph``/``InMemoryDurableRunStore``
  and ``executor.MAX_NODE_VISITS`` (pinned, never raised).
- ``maistro.graph.node_types`` — the ``subgraph`` NodeTypeSpec, probed read-only
  to establish what it is (a classification label) and is not (a node kind).
- ``maistro.graph.nodes.agent_delegate_remote`` + ``maistro.a2a`` — the
  pause-while-a-peer-runs-the-subgraph primitive and its hop budget
  ``DelegationBudget`` (the second depth cap in the tree).

Deliberately NOT exercised: ``orchestrator/hierarchy.py`` (ADR-101, Proposed).
It exports an agent and POSTs it to a *foreign* harness; it creates no nested
canonical Run, ``graph/depth.py`` does not govern it, no foreign harness exists
in CI, and a loopback arm would measure the loopback (benchmark theater). It is
excluded with this rationale in the research note.

Nested synthesis has a shape constraint the harness encodes rather than hides:
a synthesized ``GraphConfig`` carries no per-node inputs and ``SynthDagIn.objective``
is required, so a child Run can only contain a delegating ``agent.synth_dag``
behind a planner node that *emits* the next objective (``[planner ->
agent.synth_dag]``). Every hierarchy level therefore costs one planning call,
one synthesis call, one shape review, one Run, two NodeRuns and two Attempts
before any leaf work happens — the fixed per-level overhead this harness
measures.

The experiment record, the depth-helper disposition and the leaf's terminal
disposition live in ``docs/research/912-multi-agent-organization-delegation-topology.md``.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.a2a.broker import DelegationBudget, DelegationRefused
from maistro.a2a.delegate import A2ADelegator
from maistro.graph.definitions import Graph, Node
from maistro.graph.depth import (
    DepthRole,
    can_spawn,
    compute_subgraph_depths,
    get_role,
    validate_depth,
)
from maistro.graph.durable_runs import InMemoryDurableRunStore, run_durable_graph
from maistro.graph.durable_runs.executor import MAX_NODE_VISITS
from maistro.graph.node_types import build_default_node_type_registry
from maistro.graph.nodes import BaseNode, NodeContext, get_node, list_kinds, register_node
from maistro.graph.nodes.agent_delegate_remote import AgentDelegateRemoteNode
from maistro.graph.nodes.agent_synth_dag import _DEFAULT_MAX_DEPTH, AgentSynthDagNode
from maistro.graph.synth import SynthRequest, SynthResult
from maistro.graph.types import GraphConfig
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import InMemoryRunStore, RunStatus
from maistro.security.dag_shape.proportionality import ProportionalityVerdict
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

#: Explicit evidence-only contract marker, asserted by a test. Nothing outside
#: this module may treat M8-M output as authorization: admission authority
#: stays with the canonical registry/Run store, execution authority with the
#: canonical runtime. The harness changes no cap, no budget and no policy.
ADVISORY_ONLY = True

#: The complete allowlist of maistro surfaces this research module may import.
#: Nothing here constructs a scheduler, a Goal store, an event authority or an
#: authorization path; the two authority objects it builds (Sentinel, Warden)
#: are the node's own shipped review seams in their documented COMPATIBILITY
#: construction (#1165), identical to the synth node's unit tests.
MAISTRO_IMPORT_ALLOWLIST = frozenset(
    {
        "maistro.a2a.broker",
        "maistro.a2a.delegate",
        "maistro.graph.definitions",
        "maistro.graph.depth",
        "maistro.graph.durable_runs",
        "maistro.graph.durable_runs.executor",
        "maistro.graph.node_types",
        "maistro.graph.nodes",
        "maistro.graph.nodes.agent_delegate_remote",
        "maistro.graph.nodes.agent_synth_dag",
        "maistro.graph.synth",
        "maistro.graph.types",
        "maistro.projects.scope_store",
        "maistro.runs",
        "maistro.security.dag_shape.proportionality",
        "maistro.security.sentinel.policy",
        "maistro.security.warden.detector",
        "maistro.testing",
    }
)

#: Shipped caps the experiment runs *inside*. Pinned by tests, never overridden.
PINNED_MAX_DEPTH = 3
PINNED_MAX_NODE_VISITS = 8
PINNED_A2A_HOPS = 3

# Fixture token bills — one unit is one scripted model call's billed tokens.
# The ratios between arms are the finding; the absolutes are fixtures.
SYNTH_TOKENS = 400
PLANNER_TOKENS = 300
LEAF_TOKENS_PER_SUBTASK = 200

DEFAULT_SUBTASKS = 4

_WORKSPACE = "ws-m8m-hierarchy"
_PROJECT = "project-m8m-hierarchy"
_ROOT_NODE_ID = "root-delegate"
_SYNTH_KIND = "agent.synth_dag"
_REPO_ROOT = Path(__file__).resolve().parents[4]
_SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "maistro"


# ---------------------------------------------------------------------------
# Scripted model stand-ins (fixtures; see module docstring)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelCall:
    """One scripted model call: who, under which Run, at which observed depth."""

    caller: str
    run_id: str
    depth: int
    tokens: int
    ok: bool


@dataclass
class Script:
    """The per-arm script: which leaf fails, and the call log."""

    fail_leaf: str | None = None
    calls: list[ModelCall] = field(default_factory=list)

    def bill(self, caller: str, ctx: NodeContext, tokens: int, *, ok: bool = True) -> None:
        depth = int((ctx.metadata or {}).get("synth_depth", 0))
        self.calls.append(ModelCall(caller, ctx.run_id, depth, tokens, ok))


_SCRIPT = Script()


@contextlib.contextmanager
def scripted(*, fail_leaf: str | None = None) -> Iterator[Script]:
    """Install a fresh script for one arm; the log is the arm's cost record."""
    global _SCRIPT
    _SCRIPT = Script(fail_leaf=fail_leaf)
    try:
        yield _SCRIPT
    finally:
        _SCRIPT = Script()


def _leaf_kinds(count: int = DEFAULT_SUBTASKS) -> list[str]:
    return [f"test.m8m.leaf.{name}" for name in "abcdefgh"[:count]]


class _NoIn(BaseModel):
    pass


class _LeafOut(BaseModel):
    text: str
    subtask: str


class _PlannerOut(BaseModel):
    objective: str
    text: str


def _make_leaf(leaf_kind: str) -> type[BaseNode]:
    class _Leaf(BaseNode[_NoIn, _LeafOut]):
        kind: ClassVar[str] = leaf_kind
        kind_category: ClassVar = "sync.transform"
        input_schema: ClassVar[type[BaseModel]] = _NoIn
        output_schema: ClassVar[type[BaseModel]] = _LeafOut

        async def _execute(self, inputs: _NoIn, ctx: NodeContext) -> _LeafOut:
            fails = _SCRIPT.fail_leaf == leaf_kind
            _SCRIPT.bill(leaf_kind, ctx, LEAF_TOKENS_PER_SUBTASK, ok=not fails)
            if fails:
                raise RuntimeError(f"scripted model failure for {leaf_kind}")
            return _LeafOut(text=f"{leaf_kind} ok", subtask=leaf_kind)

    return _Leaf


for _kind in _leaf_kinds():
    with contextlib.suppress(ValueError):
        register_node(_make_leaf(_kind))


class _PlannerNode(BaseNode[_NoIn, _PlannerOut]):
    """The orchestrator level that emits the next objective for a nested delegate.

    A synthesized config carries no inputs, so a nested ``agent.synth_dag`` can
    only be reached behind a node whose output names its ``objective``. This is
    that node: one planning call per hierarchy level, billed like a model call.
    """

    kind: ClassVar[str] = "test.m8m.plan"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _NoIn
    output_schema: ClassVar[type[BaseModel]] = _PlannerOut

    async def _execute(self, inputs: _NoIn, ctx: NodeContext) -> _PlannerOut:
        _SCRIPT.bill(self.kind, ctx, PLANNER_TOKENS)
        depth = int((ctx.metadata or {}).get("synth_depth", 0))
        return _PlannerOut(objective=f"m8m level {depth + 1}", text=f"plan for level {depth + 1}")


with contextlib.suppress(ValueError):
    register_node(_PlannerNode)


class _InlineIn(BaseModel):
    subtasks: int = DEFAULT_SUBTASKS


class _InlineOut(BaseModel):
    text: str
    subtasks: list[str]


class _InlineNode(BaseNode[_InlineIn, _InlineOut]):
    """The depth-0 baseline: one agent does the whole workload in one call.

    Under the failure probe the single agent fails the workload as a whole —
    the inline mirror of "one subtask's model call failed".
    """

    kind: ClassVar[str] = "test.m8m.inline"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _InlineIn
    output_schema: ClassVar[type[BaseModel]] = _InlineOut

    async def _execute(self, inputs: _InlineIn, ctx: NodeContext) -> _InlineOut:
        fails = _SCRIPT.fail_leaf is not None
        _SCRIPT.bill(self.kind, ctx, LEAF_TOKENS_PER_SUBTASK * inputs.subtasks, ok=not fails)
        if fails:
            raise RuntimeError("scripted model failure for the inline agent")
        return _InlineOut(text="all subtasks ok", subtasks=_leaf_kinds(inputs.subtasks))


with contextlib.suppress(ValueError):
    register_node(_InlineNode)

INLINE_KIND = _InlineNode.kind
PLANNER_KIND = _PlannerNode.kind
LEAF_KINDS = _leaf_kinds()


def _level_of(objective: str) -> int:
    return int(objective.rsplit(" ", 1)[-1])


class _ScriptedSynthesizer:
    """Emits the arm's hierarchy shape level by level.

    Levels below the arm's depth delegate again (``[planner -> synth]``); the
    arm's last level fans out to the leaf roster. Synthesis is billed as one
    model call because that is what an LLM-backed orchestrator level costs; a
    rule-based synthesizer would drop that bill without changing any count.
    """

    def __init__(self, depth: int, subtasks: int) -> None:
        self._depth = depth
        self._subtasks = subtasks
        self.calls = 0

    async def synthesize(self, request: SynthRequest) -> SynthResult:
        self.calls += 1
        level = _level_of(request.objective)
        # Billed under the delegating level: the synthesizer runs before any
        # child Run exists, so its call belongs to the level that delegated.
        _SCRIPT.bill(
            _SYNTH_KIND,
            NodeContext(
                run_id=f"synth-level-{level}",
                dag_id="m8m",
                node_id=_SYNTH_KIND,
                metadata={"synth_depth": level - 1},
            ),
            SYNTH_TOKENS,
        )
        if level < self._depth:
            config = GraphConfig(
                nodes=[PLANNER_KIND, _SYNTH_KIND],
                edges=[{"from_node": PLANNER_KIND, "to_node": _SYNTH_KIND}],
                entry=PLANNER_KIND,
            )
            rationale = f"level {level}: plan the next objective, then delegate"
        else:
            leaves = _leaf_kinds(self._subtasks)
            # The durable executor walks from the entry along edges and routes
            # ONE eligible sequential edge plus every parallel edge: a synthesized
            # fan-out must be wired from its entry with ``parallel`` edges, or it
            # silently shrinks (observed: one NodeRun for a four-leaf unwired
            # config, two for a sequentially wired one).
            config = GraphConfig(
                nodes=leaves,
                edges=[
                    {"from_node": leaves[0], "to_node": leaf, "parallel": True}
                    for leaf in leaves[1:]
                ],
                entry=leaves[0],
            )
            rationale = f"level {level}: fan the objective out to {self._subtasks} workers"
        return SynthResult(
            graph_config=config, rationale=rationale, synthesized_kinds=list(config.nodes)
        )


class _AlwaysJustifiedJudge:
    """Rule-based proportionality critic (no model call): counts coordination events."""

    def __init__(self) -> None:
        self.calls = 0

    async def judge(self, shape: Any) -> ProportionalityVerdict:
        self.calls += 1
        return ProportionalityVerdict(justified=True, reason="focused depth fixture")


def _compat_sentinel() -> Sentinel:
    """COMPATIBILITY construction (#1165), as in the synth node's own tests.

    The bare node fails closed without a governed permission source; this
    harness measures depth economics, not permission-table misses, so it uses
    the documented compatibility construction rather than bypassing the seam.
    """
    return Sentinel(warden=Warden(), permission_table={}, allow_on_miss=True)


def _wired_synth_node(store: InMemoryDurableRunStore, resolver: Any, synth: Any, judge: Any) -> Any:
    """The real node with its shipped depth default — ``max_depth`` is never passed."""
    return AgentSynthDagNode(
        sentinel=_compat_sentinel(),
        synthesizer=synth,
        proportionality_judge=judge,
        run_store=store,
        node_resolver=resolver,
    )


def _make_resolver(store: InMemoryDurableRunStore, synth: Any, judge: Any) -> Any:
    """Resolve delegating nodes to the wired real node, leaf kinds to the catalog."""

    def resolve(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
        node_type = next(n.node_type for n in graph.nodes if n.node_id == node_id)
        if node_type == _SYNTH_KIND:
            return _wired_synth_node(store, resolve, synth, judge)
        return get_node(node_type)()

    return resolve


# ---------------------------------------------------------------------------
# Arms and measurement
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ArmSpec:
    """One experiment arm: how deep to delegate, how wide the workload is."""

    name: str
    depth: int
    subtasks: int = DEFAULT_SUBTASKS
    fail_leaf: str | None = None


@dataclass(frozen=True)
class ArmRecord:
    """What one arm cost and delivered, measured from canonical records only."""

    arm: str
    depth: int
    subtasks: int
    fail_leaf: str | None
    run_status: str
    runs: int
    runs_completed: int
    runs_failed: int
    child_runs_linked: int
    node_runs: int
    attempts: int
    synth_calls: int
    review_calls: int
    planner_calls: int
    model_calls: int
    tokens: int
    cost_hint_total: float
    critical_path_rounds: int
    subtasks_delivered: int
    child_launch_depths_witnessed: tuple[int, ...]
    child_final_synth_depths: tuple[int, ...]
    leaf_depths: tuple[int, ...]
    cap_refusals: tuple[str, ...]


def _root_graph(spec: ArmSpec) -> Graph:
    if spec.depth == 0:
        nodes = [
            Node(node_id=INLINE_KIND, node_type=INLINE_KIND, inputs={"subtasks": spec.subtasks})
        ]
    else:
        nodes = [
            Node(
                node_id=_ROOT_NODE_ID,
                node_type=_SYNTH_KIND,
                inputs={"objective": "m8m level 1"},
            )
        ]
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=_PROJECT,
        name=f"m8m hierarchy {spec.name}",
        nodes=nodes,
        edges=[],
        metadata={"entry_node": nodes[0].node_id},
    )


async def _all_records(store: InMemoryDurableRunStore) -> list[Any]:
    seen: dict[str, Any] = {}
    for status in RunStatus:
        for record in await store.list_by_status(status):
            seen[record.run_id] = record
    return list(seen.values())


def _longest_path_nodes(graph: Graph) -> int:
    """Nodes on the longest directed path; parallel siblings do not add rounds."""
    successors: dict[str, list[str]] = {n.node_id: [] for n in graph.nodes}
    for edge in graph.edges:
        successors[edge.from_node].append(edge.to_node)
    memo: dict[str, int] = {}

    def longest(node_id: str) -> int:
        if node_id not in memo:
            memo[node_id] = 1 + max((longest(nxt) for nxt in successors[node_id]), default=0)
        return memo[node_id]

    return max((longest(n.node_id) for n in graph.nodes), default=0)


def _cost_hint(node_type: str) -> float:
    try:
        return float(get_node(node_type).cost_hint)
    except KeyError:  # pragma: no cover - every kind here is registered
        return 1.0


def _cap_refusal(error: str | None) -> str | None:
    return error if error and "recursion depth cap reached" in error else None


def _child_depth(record: Any) -> int:
    return int(record.graph_state.blackboard_snapshot["metadata"]["synth_depth"])


async def _measure(
    spec: ArmSpec,
    store: InMemoryDurableRunStore,
    script: Script,
    synth: _ScriptedSynthesizer,
    judge: _AlwaysJustifiedJudge,
) -> ArmRecord:
    records = await _all_records(store)
    (root,) = [record for record in records if record.run.parent_run_id is None]
    node_types: dict[str, str] = {}
    rounds = 0
    for record in records:
        graph = record.run.graph.materialize()
        node_types.update({n.node_id: n.node_type for n in graph.nodes})
        rounds += _longest_path_nodes(graph)
    node_runs = [nr for record in records for nr in record.node_runs]
    attempts = [attempt for record in records for attempt in record.attempts]
    refusals = tuple(
        sorted(error for nr in node_runs if (error := _cap_refusal(nr.error)) is not None)
    )
    child_depths = tuple(
        sorted(_child_depth(record) for record in records if record.run.parent_run_id is not None)
    )
    leaf_calls = [
        call for call in script.calls if call.caller in LEAF_KINDS or call.caller == INLINE_KIND
    ]
    # The depth each node *observed* at visit time is the launch depth of the
    # Run it ran in: a planner at level L sees L, the leaves see d. Together
    # they witness every child launch depth 1..d.
    planner_depths = {call.depth for call in script.calls if call.caller == PLANNER_KIND}
    witnessed = tuple(sorted(d for d in planner_depths | {c.depth for c in leaf_calls} if d > 0))
    if spec.depth == 0:
        delivered = spec.subtasks if root.status is RunStatus.COMPLETED else 0
    else:
        delivered = sum(1 for call in leaf_calls if call.ok)
    return ArmRecord(
        arm=spec.name,
        depth=spec.depth,
        subtasks=spec.subtasks,
        fail_leaf=spec.fail_leaf,
        run_status=root.status.value,
        runs=len(records),
        runs_completed=sum(1 for r in records if r.status is RunStatus.COMPLETED),
        runs_failed=sum(1 for r in records if r.status is RunStatus.FAILED),
        child_runs_linked=len(child_depths),
        node_runs=len(node_runs),
        attempts=len(attempts),
        synth_calls=synth.calls,
        review_calls=judge.calls,
        planner_calls=sum(1 for call in script.calls if call.caller == PLANNER_KIND),
        model_calls=len(script.calls),
        tokens=sum(call.tokens for call in script.calls),
        cost_hint_total=sum(_cost_hint(node_types[nr.node_id]) for nr in node_runs),
        critical_path_rounds=rounds,
        subtasks_delivered=delivered,
        child_launch_depths_witnessed=witnessed,
        child_final_synth_depths=child_depths,
        leaf_depths=tuple(sorted({call.depth for call in leaf_calls})),
        cap_refusals=refusals,
    )


async def run_arm(spec: ArmSpec) -> ArmRecord:
    """Execute one arm through the canonical runtime and measure it."""
    store = InMemoryDurableRunStore()
    synth = _ScriptedSynthesizer(spec.depth, spec.subtasks)
    judge = _AlwaysJustifiedJudge()
    resolver = _make_resolver(store, synth, judge)
    with scripted(fail_leaf=spec.fail_leaf) as script:
        await run_durable_graph(
            _root_graph(spec),
            store=store,
            node_resolver=resolver,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        return await _measure(spec, store, script, synth, judge)


@dataclass(frozen=True)
class HierarchyReport:
    """The frozen experiment record: deterministic, byte-stable, advisory."""

    advisory_only: bool
    pinned_max_depth: int
    pinned_max_node_visits: int
    pinned_a2a_hops: int
    subtasks: int
    arms: tuple[ArmRecord, ...]
    failure_probe: tuple[ArmRecord, ...]

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.to_json().encode()).hexdigest()


async def _run_arms(specs: tuple[ArmSpec, ...]) -> tuple[ArmRecord, ...]:
    return tuple([await run_arm(spec) for spec in specs])


async def build_report() -> HierarchyReport:
    within_cap = await _run_arms(tuple(ArmSpec(name=f"depth-{d}", depth=d) for d in range(4)))
    cap_proof = await run_arm(ArmSpec(name="depth-4-cap", depth=4))
    # A non-entry leaf fails: the entry completes, the failing sibling is one of
    # the parallel wave, so the other siblings still run (observed below).
    probe = await _run_arms(
        tuple(
            ArmSpec(name=f"depth-{d}-one-leaf-fails", depth=d, fail_leaf=LEAF_KINDS[1])
            for d in range(4)
        )
    )
    return HierarchyReport(
        advisory_only=ADVISORY_ONLY,
        pinned_max_depth=PINNED_MAX_DEPTH,
        pinned_max_node_visits=PINNED_MAX_NODE_VISITS,
        pinned_a2a_hops=PINNED_A2A_HOPS,
        subtasks=DEFAULT_SUBTASKS,
        arms=(*within_cap, cap_proof),
        failure_probe=probe,
    )


def _by_name(report: HierarchyReport, name: str) -> ArmRecord:
    return next(record for record in report.arms if record.arm == name)


# ---------------------------------------------------------------------------
# The A2A delegation primitive and its hop budget (the second depth cap)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DelegationHopRecord:
    """Coordination cost of one in-process ``agent.delegate_remote`` hop."""

    child_runs: int
    child_node_runs: int
    child_attempts_after_dispatch: int
    child_attempts_after_settle: int
    dispatch_status: str
    settle_status: str
    child_status: str
    receipt_attached: bool


async def run_delegation_hop() -> DelegationHopRecord:
    """Dispatch one real in-process delegation, then settle it with one answer.

    The parent Run and NodeRun exist canonically; the real node reserves the
    child Run, writes its opaque ``agent.remote_work`` NodeRun and a yielded
    transport Attempt, dispatches through the real ``A2ADelegator`` and pauses.
    A resumed answer is scanned at the Warden boundary, written as a settling
    Attempt, and accepted onto the child's NodeRun — the child completes.
    """
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root(_WORKSPACE)
    project = await project_store.create(
        workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="Project"
    )
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id=_WORKSPACE,
        project_id=project.project_id,
        name="Delegating pipeline",
        nodes=[Node(node_id="delegate-1", node_type="agent.delegate_remote")],
    )
    parent = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    parent_node_run = await store.create_node_run(parent.run_id, node_id="delegate-1")
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["researcher"])
    node = AgentDelegateRemoteNode(a2a_delegator=delegator, run_store=store)
    ctx = NodeContext(
        run_id=parent.run_id,
        dag_id="dag-1",
        node_id="delegate-1",
        node_run_id=parent_node_run.node_run_id,
        project_id=project.project_id,
    )
    inputs = {"from_agent": "planner", "task": "research X", "to_agent": "researcher"}
    dispatched = await node.run(inputs, ctx)
    child_id = str(dispatched.metadata.get("run_id") or "")
    runs = [run for status in RunStatus for run in await store.list_by_status(status)]
    child_runs = [run for run in runs if run.parent_run_id == parent.run_id]
    child_node_runs = await store.list_node_runs(child_id)
    after_dispatch = sum([len(await store.list_attempts(nr.node_run_id)) for nr in child_node_runs])
    answer = {
        "status": "completed",
        "task_id": str(dispatched.metadata.get("task_id") or ""),
        "result": "researched",
        "_pause": {"run_id": child_id},
    }
    resumed_ctx = ctx.model_copy(update={"metadata": {"hitl_answers": {"delegate-1": answer}}})
    settled = await node.run(inputs, resumed_ctx)
    child = await store.get_run(child_id)
    child_node_runs = await store.list_node_runs(child_id)
    after_settle = sum([len(await store.list_attempts(nr.node_run_id)) for nr in child_node_runs])
    return DelegationHopRecord(
        child_runs=len(child_runs),
        child_node_runs=len(child_node_runs),
        child_attempts_after_dispatch=after_dispatch,
        child_attempts_after_settle=after_settle,
        dispatch_status=dispatched.status,
        settle_status=settled.status,
        child_status=child.status.value if child is not None else "",
        receipt_attached=bool(child and child.provenance.get("a2a_task_id")),
    )


def a2a_hop_budget_trace() -> tuple[bool, ...]:
    """Which hops the shipped ``DelegationBudget`` allows: 3 yes, the 4th no."""
    budget = _fresh_budget()
    allowed: list[bool] = []
    for hop in range(4):
        try:
            budget.check(f"hop-{hop}")
        except DelegationRefused:
            allowed.append(False)
        else:
            allowed.append(True)
        budget = budget.spend(f"hop-{hop}")
    return tuple(allowed)


def _fresh_budget() -> DelegationBudget:
    return DelegationBudget(
        deadline=datetime.now(UTC) + timedelta(hours=1), token_budget=1_000, trace_id="m8m"
    )


# ---------------------------------------------------------------------------
# Evidence contract
# ---------------------------------------------------------------------------


def _maistro_imports() -> set[str]:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return {name for name in imported if name.startswith("maistro")}


class TestEvidenceContract:
    def test_advisory_only_marker(self) -> None:
        assert ADVISORY_ONLY is True

    def test_import_allowlist(self) -> None:
        """The harness reaches only the listed maistro surfaces (AST-pinned)."""
        maistro = _maistro_imports()
        assert maistro == MAISTRO_IMPORT_ALLOWLIST, maistro ^ MAISTRO_IMPORT_ALLOWLIST

    def test_no_cap_is_passed_or_mutated(self) -> None:
        """The harness never configures ``max_depth`` and never assigns a cap."""
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        caps = {"max_depth", "MAX_NODE_VISITS", "_DEFAULT_MAX_DEPTH"}
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id
                in {
                    "AgentSynthDagNode",
                    "DelegationBudget",
                }
            ):
                assert "max_depth" not in {kw.arg for kw in node.keywords}, node.func.id
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute):
                        assert target.attr not in caps, f"harness assigns {target.attr}"
            if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Attribute):
                assert node.target.attr not in caps

    def test_shipped_caps_are_what_the_experiment_runs_inside(self) -> None:
        assert _DEFAULT_MAX_DEPTH == PINNED_MAX_DEPTH
        assert MAX_NODE_VISITS == PINNED_MAX_NODE_VISITS
        assert _fresh_budget().max_depth == PINNED_A2A_HOPS
        node = _wired_synth_node(
            InMemoryDurableRunStore(),
            lambda node_id, graph: get_node(node_id)(),
            _ScriptedSynthesizer(1, 1),
            _AlwaysJustifiedJudge(),
        )
        assert node._max_depth == PINNED_MAX_DEPTH  # the shipped default, read-only

    async def test_report_is_deterministic_across_invocations(self) -> None:
        first = await build_report()
        second = await build_report()
        assert first == second
        assert first.digest == second.digest
        assert first.advisory_only is True


# ---------------------------------------------------------------------------
# Depth taxonomy: the unused helpers as planning oracle vs the live gate
# ---------------------------------------------------------------------------


class TestDepthHelpersOracleAgainstTheLiveGate:
    @pytest.mark.parametrize("parent_depth", range(4))
    def test_compute_subgraph_depths_matches_the_spawn_permission(self, parent_depth: int) -> None:
        role = get_role(parent_depth, PINNED_MAX_DEPTH)
        if can_spawn(role):
            assert (
                compute_subgraph_depths(parent_depth, PINNED_MAX_DEPTH, 3) == [parent_depth + 1] * 3
            )
        else:
            with pytest.raises(ValueError, match="Cannot spawn subgraphs"):
                compute_subgraph_depths(parent_depth, PINNED_MAX_DEPTH, 3)

    def test_validate_depth_answers_a_different_question_than_can_spawn(self) -> None:
        """``validate_depth`` accepts *being* at the cap; ``can_spawn`` refuses *spawning* there."""
        for depth in range(PINNED_MAX_DEPTH + 1):
            validate_depth(depth, PINNED_MAX_DEPTH)
        with pytest.raises(ValueError, match="exceeds max_depth"):
            validate_depth(PINNED_MAX_DEPTH + 1, PINNED_MAX_DEPTH)
        assert can_spawn(get_role(PINNED_MAX_DEPTH, PINNED_MAX_DEPTH)) is False
        assert get_role(PINNED_MAX_DEPTH, PINNED_MAX_DEPTH) is DepthRole.LEAF

    def test_helpers_have_no_production_caller_and_are_banked(self) -> None:
        """The banked vulture rows are accurate: nothing under ``src`` calls them."""
        assert _SRC_ROOT.is_dir()
        depth_module = _SRC_ROOT / "graph" / "depth.py"
        callers = [
            str(path.relative_to(_SRC_ROOT))
            for path in _SRC_ROOT.rglob("*.py")
            if path != depth_module
            and any(
                helper in path.read_text(encoding="utf-8")
                for helper in ("compute_subgraph_depths(", "validate_depth(")
            )
        ]
        assert callers == []
        ledger = (_REPO_ROOT / "quality" / "vulture-baseline.json").read_text(encoding="utf-8")
        assert "unused function 'compute_subgraph_depths'" in ledger
        assert "unused function 'validate_depth'" in ledger

    async def test_observed_child_launch_depths_equal_the_oracle_plan(self) -> None:
        report = await build_report()
        for record in report.arms:
            if record.arm == "depth-4-cap":
                continue
            planned: list[int] = []
            for parent in range(record.depth):
                planned.extend(compute_subgraph_depths(parent, PINNED_MAX_DEPTH, 1))
            assert list(record.child_launch_depths_witnessed) == planned, record.arm
            if record.depth:
                assert record.leaf_depths == (record.depth,), record.arm

    async def test_the_persisted_synth_depth_of_a_run_is_launch_depth_plus_its_spawns(
        self,
    ) -> None:
        """Executor accounting, measured: after a synth node dispatches, the durable fold
        charges the level to the *dispatching* Run's blackboard so a later spawner in
        the same graph starts deeper. A child Run's final ``synth_depth`` is therefore
        its launch depth plus the number of levels it spawned — not its own depth."""
        report = await build_report()
        expected = {
            "depth-1": (1,),
            "depth-2": (2, 2),
            "depth-3": (2, 3, 3),
            "depth-4-cap": (2, 3, 3),
        }
        for name, depths in expected.items():
            assert _by_name(report, name).child_final_synth_depths == depths, name


# ---------------------------------------------------------------------------
# The experiment: depth economics inside the hard cap
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def report() -> HierarchyReport:
    return asyncio.run(build_report())


class TestDepthEconomicsWithinTheCap:
    def test_every_within_cap_arm_completes_and_delivers_the_whole_workload(
        self, report: HierarchyReport
    ) -> None:
        for depth in range(4):
            record = _by_name(report, f"depth-{depth}")
            assert record.run_status == "completed", record
            assert record.subtasks_delivered == report.subtasks
            assert record.runs_failed == 0
            assert record.cap_refusals == ()

    def test_each_level_adds_a_fixed_coordination_cost(self, report: HierarchyReport) -> None:
        """Depth d costs, relative to the inline baseline: d Runs, d synthesis calls,
        d shape reviews, d-1 planning calls, and 2(d-1) + k NodeRuns/Attempts under
        the root — the leaf work is unchanged."""
        for depth in range(4):
            record = _by_name(report, f"depth-{depth}")
            expected_node_runs = 1 if depth == 0 else 1 + 2 * (depth - 1) + report.subtasks
            assert record.runs == 1 + depth
            assert record.node_runs == expected_node_runs
            assert record.attempts == record.node_runs
            assert record.synth_calls == depth
            assert record.review_calls == depth
            assert record.planner_calls == max(0, depth - 1)
            assert record.child_runs_linked == depth
            assert record.child_launch_depths_witnessed == tuple(range(1, depth + 1))
            assert record.leaf_depths == ((depth,) if depth else (0,))

    def test_leaf_work_is_identical_across_arms_so_cost_differences_are_pure_overhead(
        self, report: HierarchyReport
    ) -> None:
        leaf_tokens = LEAF_TOKENS_PER_SUBTASK * report.subtasks
        for depth in range(4):
            record = _by_name(report, f"depth-{depth}")
            overhead = depth * SYNTH_TOKENS + max(0, depth - 1) * PLANNER_TOKENS
            assert record.tokens == leaf_tokens + overhead, record.arm
            expected_calls = 1 if depth == 0 else report.subtasks + 2 * depth - 1
            assert record.model_calls == expected_calls, record.arm
        flat = _by_name(report, "depth-0")
        depth3 = _by_name(report, "depth-3")
        # 800 -> 2600: the leaf work is 31% of the depth-3 bill; 69% is coordination.
        assert depth3.tokens == flat.tokens + 3 * SYNTH_TOKENS + 2 * PLANNER_TOKENS
        assert depth3.tokens / flat.tokens == 3.25
        assert flat.tokens / depth3.tokens == 800 / 2600
        assert depth3.cost_hint_total > flat.cost_hint_total

    def test_latency_proxy_grows_linearly_with_depth(self, report: HierarchyReport) -> None:
        """Critical-path model rounds: inline 1; a delegated fan-out costs an entry
        round plus the parallel leaf round; each orchestrator level adds plan+delegate.
        Depth d: 2d + 1."""
        expected = {0: 1, 1: 3, 2: 5, 3: 7}
        for depth, rounds in expected.items():
            assert _by_name(report, f"depth-{depth}").critical_path_rounds == rounds

    def test_the_hard_cap_refuses_the_fourth_level_and_the_refusal_propagates(
        self, report: HierarchyReport
    ) -> None:
        record = _by_name(report, "depth-4-cap")
        assert record.run_status == "failed"
        # Four Runs were admitted (root + three children); the fourth-level
        # synth node refused at depth 3 and nothing beyond it was synthesized.
        assert record.runs == 4
        assert record.child_launch_depths_witnessed == (1, 2, 3)
        assert record.synth_calls == 3
        assert record.planner_calls == 3
        assert len(record.cap_refusals) == 1
        assert "depth=3" in record.cap_refusals[0]
        assert "max_depth=3" in record.cap_refusals[0]
        # Correlated failure by construction: every Run in the chain FAILED.
        assert record.runs_failed == 4
        assert record.subtasks_delivered == 0
        # No retries anywhere: the synth node is NON_RETRYABLE and leaves are PURE.
        assert record.attempts == record.node_runs

    def test_one_failing_leaf_sinks_the_whole_chain(self, report: HierarchyReport) -> None:
        """The canonical fold gives no partial credit: a delegated hierarchy
        fails as a unit, and the number of Runs that fail grows with depth."""
        for depth in range(4):
            record = next(r for r in report.failure_probe if r.depth == depth)
            assert record.run_status == "failed"
            assert record.runs_failed == depth + 1, record.arm
            assert record.runs == depth + 1
            assert record.attempts == record.node_runs
            if depth:
                # Sibling leaves still ran and completed; only their Run is FAILED.
                assert record.subtasks_delivered == report.subtasks - 1, record.arm
            else:
                assert record.subtasks_delivered == 0
        deep = next(r for r in report.failure_probe if r.depth == 3)
        assert deep.leaf_depths == (3,)

    def test_depth_buys_no_quality_for_a_decomposable_workload(
        self, report: HierarchyReport
    ) -> None:
        """Quality (subtasks delivered / subtasks) is 1.0 at every depth inside the cap,
        while cost, rounds and coordination all rise: the hierarchy is pure
        overhead on this workload class."""
        base = _by_name(report, "depth-0")
        for depth in range(1, 4):
            record = _by_name(report, f"depth-{depth}")
            assert record.subtasks_delivered == base.subtasks_delivered
            assert record.tokens > base.tokens
            assert record.critical_path_rounds > base.critical_path_rounds
            assert record.model_calls > base.model_calls
            assert record.node_runs > base.node_runs


# ---------------------------------------------------------------------------
# What the `subgraph` node type is (and is not)
# ---------------------------------------------------------------------------


class TestSubgraphNodeTypeIsAClassificationNotASeam:
    def test_registry_resolves_subgraph_with_a_strategy(self) -> None:
        spec = build_default_node_type_registry().resolve("subgraph")
        assert spec.executor_strategy == "subgraph"
        assert spec.binding_strategy == "none"

    def test_no_node_kind_or_executor_consumes_it(self) -> None:
        assert "subgraph" not in set(list_kinds())
        with pytest.raises(KeyError):
            get_node("subgraph")
        readers = [
            str(path.relative_to(_SRC_ROOT))
            for path in _SRC_ROOT.rglob("*.py")
            if path.name != "node_types.py"
            and "executor_strategy" in path.read_text(encoding="utf-8")
        ]
        assert readers == []


# ---------------------------------------------------------------------------
# The pause-and-resume delegation primitive and its hop budget
# ---------------------------------------------------------------------------


class TestDelegateRemoteHop:
    async def test_one_in_process_hop_cost_and_settlement(self) -> None:
        record = await run_delegation_hop()
        assert record.dispatch_status == "paused"
        assert record.settle_status == "completed"
        assert record.child_status == "completed"
        assert record.child_runs == 1
        assert record.child_node_runs == 1
        # Yielded transport Attempt at dispatch, settling Attempt on the answer.
        assert record.child_attempts_after_dispatch == 1
        assert record.child_attempts_after_settle == 2
        assert record.receipt_attached is True

    def test_hop_budget_allows_three_hops_and_refuses_the_fourth(self) -> None:
        assert a2a_hop_budget_trace() == (True, True, True, False)

    def test_the_hop_budget_is_a_separate_cap_from_the_depth_taxonomy(self) -> None:
        """``DelegationBudget`` counts A2A hops; ``graph.depth`` counts nested
        child Runs. Neither is derived from the other; both default to 3."""
        assert _fresh_budget().max_depth == PINNED_A2A_HOPS
        assert get_role(0, PINNED_MAX_DEPTH) is DepthRole.ROOT
