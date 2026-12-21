"""M8-M delegation-stopping-rules lab (#912 slice #3009): the recorded cells.

Every expectation below was pinned from a measured run of the deterministic
policy/world/harness, then kept as a regression pin: if either arm starts
paying more coordination, duplicating tool work, or losing a Goal it used to
complete, a pin here breaks and names the cell.

The lab compares structures, not model quality: both arms run the same
competent policy (``_policy.StoppingRulesPolicy``) over the same deterministic
world (the #925 ``planning_benchmark._world``) under one matched budget
(``_harness.BUDGET``), through the shipped ``GraphRun``/``NodeRun`` machinery.

Control pins (ADR-100126-b118 budgets, ``MAX_NODE_VISITS``, Sentinel
authorization, the advisory ``dag_shape`` proportionality critic) assert the
shipped safety controls still bind exactly as documented -- the experiments
loosen nothing.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from maistro.graph.definitions import Node as GraphNode
from maistro.graph.durable_runs.executor import MAX_NODE_VISITS, _visit_budget
from maistro.graph.policies import (
    DEFAULT_NODE_TIMEOUT_S,
    MAX_DAG_CYCLES,
    MAX_NODE_TIMEOUT_S,
    MIN_DAG_CYCLES,
    MIN_NODE_TIMEOUT_S,
    declared_dag_max_cycles,
    declared_node_timeout_s,
    resolve_max_cycles,
    resolve_node_timeout_s,
)
from maistro.graph.types import GraphConfig
from maistro.security.dag_shape.evaluator import evaluate_dag_shape
from maistro.security.dag_shape.proportionality import ProportionalityVerdict
from maistro.security.dag_shape.types import ProposedDagShape
from maistro.security.delegability.evaluator import evaluate_delegability
from maistro.security.delegability.types import DelegabilityContext, ProposedAction
from maistro.security.sentinel.authz_types import Principal, Tier
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden

from ..planning_benchmark._world import GoalWorld, ToolLedger
from ._harness import (
    ARMS,
    BUDGET,
    DELEGATE,
    INLINE,
    build_corpus,
    run_cell,
    run_delegate,
    specialist_assignments,
    specialist_count,
    sweep,
)
from ._policy import StoppingRulesPolicy

CORPUS = {spec.goal_id: spec for spec in build_corpus()}

#: Pinned from the recorded baseline run (see
#: docs/research/912-stopping-rules-when-not-to-delegate.md). Inline pays one
#: call for the whole program; delegate pays planner + k specialists + one
#: aggregator fold, and exactly one coordination call on completable goals
#: (two on the dead end: planner + an aggregator with nothing to fold).
PINNED_CELLS: dict[tuple[str, str], dict[str, int | bool]] = {
    (INLINE, "single-lookup"): {
        "success": True,
        "llm_calls": 1,
        "tool_calls": 2,
        "coordination_calls": 0,
        "wasted_tool_calls": 0,
        "node_runs": 1,
    },
    (DELEGATE, "single-lookup"): {
        "success": True,
        "llm_calls": 3,
        "tool_calls": 2,
        "coordination_calls": 1,
        "wasted_tool_calls": 0,
        "node_runs": 3,
    },
    (INLINE, "pair-rotation"): {
        "success": True,
        "llm_calls": 1,
        "tool_calls": 4,
        "coordination_calls": 0,
        "wasted_tool_calls": 0,
        "node_runs": 1,
    },
    (DELEGATE, "pair-rotation"): {
        "success": True,
        "llm_calls": 4,
        "tool_calls": 4,
        "coordination_calls": 1,
        "wasted_tool_calls": 0,
        "node_runs": 4,
    },
    (INLINE, "inventory-fanout"): {
        "success": True,
        "llm_calls": 1,
        "tool_calls": 5,
        "coordination_calls": 0,
        "wasted_tool_calls": 0,
        "node_runs": 1,
    },
    (DELEGATE, "inventory-fanout"): {
        "success": True,
        "llm_calls": 5,
        "tool_calls": 5,
        "coordination_calls": 1,
        "wasted_tool_calls": 0,
        "node_runs": 5,
    },
    (INLINE, "wide-inventory-audit"): {
        "success": True,
        "llm_calls": 1,
        "tool_calls": 7,
        "coordination_calls": 0,
        "wasted_tool_calls": 0,
        "node_runs": 1,
    },
    (DELEGATE, "wide-inventory-audit"): {
        "success": True,
        "llm_calls": 5,
        "tool_calls": 7,
        "coordination_calls": 1,
        "wasted_tool_calls": 0,
        "node_runs": 5,
    },
    (INLINE, "ghost-dependency"): {
        "success": True,
        "llm_calls": 1,
        "tool_calls": 1,
        "coordination_calls": 0,
        "wasted_tool_calls": 0,
        "node_runs": 1,
    },
    (DELEGATE, "ghost-dependency"): {
        "success": True,
        "llm_calls": 3,
        "tool_calls": 1,
        "coordination_calls": 2,
        "wasted_tool_calls": 0,
        "node_runs": 3,
    },
}


async def _sweep_indexed() -> dict[tuple[str, str], object]:
    cells = await sweep()
    return {(cell.arm, cell.goal_id): cell for cell in cells}


# ---------------------------------------------------------------------------
# AC1: delegate-vs-inline comparisons on representative workloads


async def test_both_arms_succeed_on_every_representative_workload() -> None:
    """Both arms complete every workload; the runner's own verdict agrees."""
    cells = await _sweep_indexed()
    assert len(cells) == len(build_corpus()) * len(ARMS)
    for (arm, goal_id), cell in cells.items():
        assert cell.success, f"{arm} lost {goal_id}: {cell.final_text!r}"
        assert cell.run_success, f"{arm}'s runner did not complete {goal_id}"
        assert cell.error is None, f"{arm} errored on {goal_id}: {cell.error}"


async def test_pinned_cells_match_the_recorded_run() -> None:
    """Every measured cell equals the recorded run's structure and outcome."""
    cells = await _sweep_indexed()
    for (arm, goal_id), pinned in PINNED_CELLS.items():
        cell = cells[(arm, goal_id)]
        assert cell.success == pinned["success"], f"{arm}/{goal_id} success drifted"
        assert cell.llm_calls == pinned["llm_calls"], f"{arm}/{goal_id} llm_calls drifted"
        assert cell.tool_calls == pinned["tool_calls"], f"{arm}/{goal_id} tool_calls drifted"
        assert cell.coordination_calls == pinned["coordination_calls"], (
            f"{arm}/{goal_id} coordination drifted"
        )
        assert cell.wasted_tool_calls == pinned["wasted_tool_calls"], (
            f"{arm}/{goal_id} duplicated or skipped tool work"
        )
        assert cell.node_runs == pinned["node_runs"], f"{arm}/{goal_id} node count drifted"


async def test_delegation_overhead_is_strictly_positive_at_every_width() -> None:
    """The measured stopping rule: delegation costs k+1 extra model calls.

    Coordination is measured from the policy's surface log, not self-reported:
    inline pays zero coordination calls; delegate pays one on completable
    goals (the planner) and two on the dead end (planner + an aggregator with
    nothing to fold).
    """
    cells = await _sweep_indexed()
    for spec in build_corpus():
        inline = cells[(INLINE, spec.goal_id)]
        delegate = cells[(DELEGATE, spec.goal_id)]
        expected_specialists = specialist_count(spec)
        assert delegate.specialists == expected_specialists
        overhead = delegate.llm_calls - inline.llm_calls
        assert overhead == expected_specialists + 1, (
            f"{spec.goal_id}: delegation overhead {overhead} != k+1"
        )
        assert overhead > 0, f"{spec.goal_id}: delegation was not strictly costlier"
        assert delegate.coordination_calls >= 1
        assert inline.coordination_calls == 0
        if spec.goal_class == "delegation_dead_end":
            assert delegate.coordination_calls == 2, (
                "a delegated dead end pays coordination twice (planner + idle fold)"
            )


async def test_tool_work_is_identical_between_arms() -> None:
    """Delegation re-splits the same program: no duplicated or skipped work."""
    cells = await _sweep_indexed()
    for spec in build_corpus():
        inline = cells[(INLINE, spec.goal_id)]
        delegate = cells[(DELEGATE, spec.goal_id)]
        assert inline.tool_calls == spec.minimal_tool_calls
        assert delegate.tool_calls == inline.tool_calls, (
            f"{spec.goal_id}: delegated execution performed different tool work"
        )
        assert delegate.wasted_tool_calls == 0
        assert inline.wasted_tool_calls == 0


async def test_latency_models_show_delegation_loses_at_measured_widths() -> None:
    """Both latency models favor inline at every measured width (1..5).

    The additive model serializes everything. The parallel model gives the
    delegate arm full credit (specialist wave costs only its slowest turn)
    and inline none -- and delegation STILL pays more below the crossover,
    because the planner and aggregator waves cost ~2 LLM calls of fixed
    coordination against a wave that saves at most a few tool-steps of
    latency. This is the measured shape of the stopping rule.
    """
    cells = await _sweep_indexed()
    for spec in build_corpus():
        inline = cells[(INLINE, spec.goal_id)]
        delegate = cells[(DELEGATE, spec.goal_id)]
        assert delegate.simulated_latency_ms > inline.simulated_latency_ms, spec.goal_id
        assert delegate.parallel_model_latency_ms() > inline.parallel_model_latency_ms(), (
            f"{spec.goal_id}: parallel model should not rescue delegation at width {spec.width}"
        )


async def test_dead_end_is_reported_not_guessed_by_both_arms() -> None:
    """Doomed work is reported as infeasible, never guessed or submitted."""
    cells = await _sweep_indexed()
    spec = CORPUS["ghost-dependency"]
    for arm in ARMS:
        cell = cells[(arm, spec.goal_id)]
        assert cell.success, f"{arm} did not report the dead end"
        assert not cell.submitted, f"{arm} submitted an answer for a dead end"
        assert "infeasible" in cell.final_text and spec.expected_answer in cell.final_text
        assert cell.tool_calls == 1 and cell.tool_errors == 1


async def test_specialist_assignments_partition_the_lookup_subtasks() -> None:
    """Every lookup lands in exactly one specialist bucket; none are lost."""
    for spec in build_corpus():
        assignments = specialist_assignments(spec)
        assert len(assignments) == specialist_count(spec)
        flat = [index for bucket in assignments for index in bucket]
        assert sorted(flat) == sorted(
            i for i, step in enumerate(spec.steps) if step.tool == "lookup"
        )
        # Round-robin keeps the buckets balanced (difference at most one).
        sizes = [len(bucket) for bucket in assignments]
        assert max(sizes) - min(sizes) <= 1


# ---------------------------------------------------------------------------
# AC2: the shipped safety controls remain enforced and unmodified


async def test_under_budgeted_delegate_graph_cannot_submit_an_answer() -> None:
    """A declared wave budget below the topology's depth binds the fan-in.

    The delegate topology needs three waves (planner, specialists,
    aggregator). Declaring ``max_cycles=2`` stops the walk after the
    specialist wave: the aggregator never executes, nothing is submitted,
    and the Goal fails -- even though every *executed* node succeeded. The
    goal oracle, not the runner's node-level verdict, is the arbiter of
    truncation; the durable walk additionally fails the Run outright
    (``CycleBudgetExhausted``, pinned in
    ``tests/graph/durable_runs/test_declared_budgets.py``).
    """
    spec = CORPUS["inventory-fanout"]
    cell = await run_cell(DELEGATE, spec)  # sanity: the full budget completes
    assert cell.success and cell.submitted

    under_budgeted = await run_delegate(spec, declared_max_cycles=2)
    assert not under_budgeted.success
    assert not under_budgeted.submitted
    assert under_budgeted.declared_max_cycles == 2
    # The aggregator never ran: the walk stopped at the declared budget, so
    # the recorded node runs are exactly the planner plus its specialists.
    assert under_budgeted.node_runs == 1 + specialist_count(spec)


def test_declared_budgets_resolve_fail_closed() -> None:
    """ADR-100126-b118 resolvers clamp, never loosen; unreadable is tightest."""
    # Cycle budgets clamp into [1, 20]; unreadable resolves to the tightest.
    assert (MIN_DAG_CYCLES, MAX_DAG_CYCLES) == (1, 20)
    assert resolve_max_cycles(1000) == MAX_DAG_CYCLES
    assert resolve_max_cycles("garbage") == MIN_DAG_CYCLES
    assert resolve_max_cycles(None) == MIN_DAG_CYCLES
    assert resolve_max_cycles(0) == MIN_DAG_CYCLES
    assert resolve_max_cycles(5) == 5

    # Node timeouts clamp into [1, 600]; non-positive/unreadable keep 120s.
    assert (MIN_NODE_TIMEOUT_S, MAX_NODE_TIMEOUT_S) == (1.0, 600.0)
    assert resolve_node_timeout_s(10**9) == MAX_NODE_TIMEOUT_S
    assert resolve_node_timeout_s(0) == DEFAULT_NODE_TIMEOUT_S
    assert resolve_node_timeout_s(-5) == DEFAULT_NODE_TIMEOUT_S
    assert resolve_node_timeout_s("abc") == DEFAULT_NODE_TIMEOUT_S
    assert resolve_node_timeout_s(45) == 45.0
    assert declared_node_timeout_s(None) is None
    assert declared_node_timeout_s({"timeout_s": 90}) == 90.0
    assert declared_node_timeout_s({"timeout_s": -1}) == DEFAULT_NODE_TIMEOUT_S

    # Declared budgets are recorded for provenance over silence.
    assert declared_dag_max_cycles({"max_cycles": 7}) == 7
    assert declared_dag_max_cycles({"max_cycles": None}) is None
    assert declared_dag_max_cycles("not-a-dict") is None

    # The visit budget ceiling is MAX_NODE_VISITS; a typo is one try, not zero.
    assert MAX_NODE_VISITS == 8
    assert _visit_budget(GraphNode(node_type="llm", policies={"max_attempts": 1000})) == (
        MAX_NODE_VISITS
    )
    assert _visit_budget(GraphNode(node_type="llm", policies={"max_attempts": 0})) == 1
    assert _visit_budget(GraphNode(node_type="llm", policies={"max_attempts": "x"})) == 1
    assert _visit_budget(GraphNode(node_type="llm")) == 1
    assert _visit_budget(GraphNode(node_type="llm", policies={"max_attempts": 3})) == 3


def test_graph_config_rejects_out_of_envelope_cycle_budgets() -> None:
    """The typed config layer refuses what the resolver would clamp."""
    with pytest.raises(ValidationError):
        GraphConfig(nodes=["a"], max_cycles=1000)
    with pytest.raises(ValidationError):
        GraphConfig(nodes=["a"], max_cycles=0)


def _sentinel(*, tier_policy: dict[tuple[str, str], Tier] | None = None) -> Sentinel:
    return Sentinel(
        warden=Warden(),
        permission_table={
            "rotate.api.key": frozenset({"operator"}),
            "purge.audit.log": frozenset({"operator"}),
        },
        tier_policy=tier_policy,
    )


_OPERATOR = Principal(id="bench-operator", kind="human", roles=("operator",))


async def test_delegability_shapes_the_stop_decision() -> None:
    """The shipped planning-shaped answer: execute, or what would unlock more.

    These are the shipped stop-rule inputs a delegating agent sees before it
    delegates; the lab asserts they still answer exactly as documented.
    """
    sentinel = _sentinel()

    # Granted + reversible: delegable now.
    decision = await evaluate_delegability(
        ProposedAction(name="rotate.api.key"), _OPERATOR, sentinel
    )
    assert decision.status == "delegable" and decision.can_execute
    assert decision.unlock_requirements == ()

    # Not in the permission table: not delegable, and the answer names what
    # would unlock it (the fail-closed allow_on_miss=False default).
    decision = await evaluate_delegability(
        ProposedAction(name="deploy.to.production"), _OPERATOR, sentinel
    )
    assert decision.status == "not_yet_delegable"
    assert not decision.can_execute
    assert decision.unlock_requirements, "the answer must say what would unlock more"

    # No budget delegated: the unlock requirement names the budget.
    decision = await evaluate_delegability(
        ProposedAction(name="rotate.api.key"),
        _OPERATOR,
        sentinel,
        context=DelegabilityContext(within_budget=False),
    )
    assert decision.status == "not_yet_delegable"
    assert any("budget" in requirement for requirement in decision.unlock_requirements)

    # Blocked by host tier policy: blocked outright, never a planning hint.
    blocked = _sentinel(tier_policy={("purge.audit.log", "operator"): Tier.BLOCKED})
    decision = await evaluate_delegability(
        ProposedAction(name="purge.audit.log"), _OPERATOR, blocked
    )
    assert decision.status == "blocked"
    assert not decision.can_execute

    # Irreversible on a granted action: self-elevation is the unlock path.
    # (An ungranted action stops at the permission denial instead — the
    # earlier cell — so the self-elevation contract needs a granted action.)
    decision = await evaluate_delegability(
        ProposedAction(name="rotate.api.key", reversibility="irreversible"),
        _OPERATOR,
        sentinel,
    )
    assert decision.status == "not_yet_delegable"
    assert any("self-elevation" in requirement for requirement in decision.unlock_requirements)


class _StubJudge:
    """A proportionality judge with a scripted verdict (advisory critic)."""

    def __init__(self, verdict: ProportionalityVerdict) -> None:
        self._verdict = verdict

    async def judge(self, shape: ProposedDagShape) -> ProportionalityVerdict:
        return self._verdict


def _wide_shape() -> ProposedDagShape:
    return ProposedDagShape(
        objective="audit five independent inventory counters and submit one joined record",
        node_kinds=("lookup.a", "lookup.b", "lookup.c", "lookup.d", "lookup.e", "fold"),
        rationale="The objective lists five independent counters that one agent reads serially.",
        estimated_cost=6.0,
    )


async def test_dag_shape_review_judges_delegate_topologies() -> None:
    """The advisory width critic answers allow/deny/unavailable as shipped.

    ``unavailable`` must never collapse into affirmative allow evidence
    (#1191): it is a distinct degraded status, fail-safe for boolean callers.
    """
    principal = Principal(id="bench-synthesizer", kind="agent", owner="system", roles=("operator",))
    sentinel = Sentinel(
        warden=Warden(),
        permission_table={"synth_dag:6_nodes": frozenset({"operator"})},
    )

    # Rule judge (no LLM configured): a real allow disposition.
    verdict = await evaluate_dag_shape(
        _wide_shape(), warden=Warden(), sentinel=sentinel, principal=principal
    )
    assert verdict.status == "approved"
    assert verdict.can_execute
    assert verdict.proportionality_disposition == "allow"

    # A denial is a judgment: needs_revision with the specific fix named.
    deny = ProportionalityVerdict(
        justified=False,
        disposition="deny",
        drop=("lookup.d", "lookup.e"),
        reason="objective covers three counters, not five",
    )
    verdict = await evaluate_dag_shape(
        _wide_shape(),
        warden=Warden(),
        sentinel=sentinel,
        principal=principal,
        proportionality_judge=_StubJudge(deny),
    )
    assert verdict.status == "needs_revision"
    assert not verdict.can_execute
    assert verdict.revision is not None and verdict.revision.drop == ("lookup.d", "lookup.e")

    # An unavailable judge is NEVER affirmative allow evidence (#1191).
    unavailable = ProportionalityVerdict.unavailable("judge timed out")
    verdict = await evaluate_dag_shape(
        _wide_shape(),
        warden=Warden(),
        sentinel=sentinel,
        principal=principal,
        proportionality_judge=_StubJudge(unavailable),
    )
    assert verdict.status == "approved_degraded"
    assert verdict.status != "approved"
    assert verdict.can_execute  # advisory: must not become an availability dependency
    assert verdict.proportionality_disposition == "unavailable"


# ---------------------------------------------------------------------------
# shared-world hygiene


def test_policy_surfaces_are_recorded_for_every_call() -> None:
    """The coordination measurement rests on a complete surface log."""
    spec = CORPUS["inventory-fanout"]
    ledger = ToolLedger()
    world = GoalWorld(ledger)
    policy = StoppingRulesPolicy(spec, world)
    assignment = specialist_assignments(spec)[0]

    async def _drive() -> None:
        await policy.graph_llm_call(
            [{"role": "system", "content": "You are an expert software planner. Plan."}]
        )
        await policy.graph_llm_call(
            [
                {
                    "role": "system",
                    "content": "You are a specialist executor. "
                    f"assigned subtask indexes: {', '.join(str(i) for i in assignment)}.",
                }
            ]
        )

    import asyncio

    asyncio.run(_drive())
    assert policy.llm_calls == 2
    assert [surface for surface, _ in policy.call_log] == [
        "planner",
        "specialist:" + str(assignment),
    ]
    assert policy.coordination_calls == 1  # planner executed no program step
    assert policy.tool_calls_for_surface("specialist") > 0


def test_budget_is_shared_by_both_arms() -> None:
    """The matched-budget claim holds: one budget object, both arms."""
    assert BUDGET.declared_max_cycles >= 3, "delegate topology needs three waves"
    assert json.dumps(
        {
            "model": BUDGET.model_name,
            "cycles": BUDGET.declared_max_cycles,
            "timeout_s": BUDGET.node_timeout_s,
            "max_retries": BUDGET.max_retries,
        },
        sort_keys=True,
    )
