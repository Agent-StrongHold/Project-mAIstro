"""The two delegation-stopping arms and their shared metric frame (#3009).

Both arms run the SAME deterministic competent policy over the SAME tool
world through the SAME canonical ``GraphRun``/``NodeRun`` machinery, and
differ only in structure:

- ``run_inline``   -- one capable agent executes the whole program in line:
  a single-node graph (``AgentRole.CODER``) whose turn performs every
  program step, then submits. This arm is also the single-agent baseline
  anchor (the S1 baseline through the same canonical surface).
- ``run_delegate`` -- planner fans the program's lookup subtasks out to
  ``min(width, MAX_SPECIALISTS)`` specialist nodes (PM-domain roles), each
  scoped by its own system prompt; an aggregator node folds results and
  submits. Coordination structure = planner + fan-out + fan-in.

The comparison is matched-budget: same model name, same token constants,
same per-node timeout, same declared wave budget, same retry allowance.
Costs are read from the shared ``ToolLedger`` and the policy's surface log;
"latency" is a documented synthetic constant, never a wall-clock read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from maistro.graph.node import IterationBudget
from maistro.graph.run import GraphRun
from maistro.graph.types import (
    AgentRole,
    GraphConfig,
    GraphEdge,
    GraphTask,
    NodeConfig,
)
from maistro.resilience.backoff import BackoffConfig

from ..planning_benchmark._world import (
    GoalWorld,
    ProgramStep,
    ToolLedger,
    _submit,
)
from ._policy import StoppingRulesPolicy

INLINE = "inline"
DELEGATE = "delegate"
ARMS: tuple[str, ...] = (INLINE, DELEGATE)

#: Goal classes, one per delegation shape the slice studies.
TRIVIAL = "trivial"  # width 1, linear: nothing to fan out
LINEAR = "linear"  # width 2, sequential pair
FAN_OUT = "fan_out"  # width 3, independent lookups
WIDE_FAN_OUT = "wide_fan_out"  # width 5, beyond the specialist cap
DELEGATION_DEAD_END = "delegation_dead_end"  # doomed work: do not delegate

#: PM-domain roles give each specialist a distinct canonical identity so the
#: fan-out is visible in the run record (three real node identities, not one
#: role repeated).
SPECIALIST_ROLES: tuple[AgentRole, ...] = (
    AgentRole.RESEARCH,
    AgentRole.DELIVERY,
    AgentRole.RISK_DEPENDENCY,
)


@dataclass(frozen=True)
class LabBudget:
    """The one budget every arm shares. Caps, retries, and cost constants."""

    model_name: str = "bench-model"
    prompt_tokens_per_call: int = 40
    completion_tokens_per_call: int = 30
    #: synthetic structure-proportional latency model (never wall-clock)
    llm_latency_ms: float = 50.0
    tool_latency_ms: float = 5.0
    #: fan-out cap: a competent delegator never opens more specialists than
    #: independent subtasks, and the lab caps the roster at three identities
    max_specialists: int = 3
    #: declared wave budget (ADR-100126-b118 envelope: [1, 20]); the delegate
    #: topology needs three waves (planner, specialists, aggregator)
    declared_max_cycles: int = 4
    #: per-node deadline handed to ``GraphRun.start`` (seconds)
    node_timeout_s: float = 30.0
    #: retry allowance, identical everywhere
    max_retries: int = 3
    #: model-call iteration budget for either arm's worst case
    iteration_budget: int = 12


BUDGET = LabBudget()


@dataclass(frozen=True)
class DelegationGoal:
    """One benchmark Goal plus the delegation axis the slice studies.

    ``width`` is the number of independent lookup subtasks a planner could
    fan out; it is the measured x-axis of the stopping rule.
    """

    goal_id: str
    goal_class: str
    question: str
    steps: tuple[ProgramStep, ...]
    expected_answer: str
    width: int

    @property
    def minimal_tool_calls(self) -> int:
        return len(self.steps)


def _lookup(key: str) -> ProgramStep:
    return ProgramStep(tool="lookup", args={"key": key})


def _combine(parts: tuple[str, ...]) -> ProgramStep:
    return ProgramStep(tool="combine", args={"parts": list(parts)})


def build_corpus() -> tuple[DelegationGoal, ...]:
    """Five representative workloads ordered by delegation width."""
    return (
        DelegationGoal(
            goal_id="single-lookup",
            goal_class=TRIVIAL,
            question="What host is the database on? Answer as 'host=<value>'.",
            steps=(
                _lookup("db.host"),
                _submit("host=db-1.internal"),
            ),
            expected_answer="host=db-1.internal",
            width=1,
        ),
        DelegationGoal(
            goal_id="pair-rotation",
            goal_class=LINEAR,
            question=(
                "Pair the current and next API secrets into one rotation record "
                "joined by '+' and submit it as 'rotation=<pair>'."
            ),
            steps=(
                _lookup("secrets.api.current"),
                _lookup("secrets.api.next"),
                _combine(("key-a-111", "key-b-222")),
                _submit("rotation=key-a-111+key-b-222"),
            ),
            expected_answer="rotation=key-a-111+key-b-222",
            width=2,
        ),
        DelegationGoal(
            goal_id="inventory-fanout",
            goal_class=FAN_OUT,
            question=(
                "Read the widget, gear, and bolt inventory counts, join them "
                "with '|' in that order, and submit as 'audit=<joined>'."
            ),
            steps=(
                _lookup("inv.widget"),
                _lookup("inv.gear"),
                _lookup("inv.bolt"),
                _combine(("5", "7", "11")),
                _submit("audit=5|7|11"),
            ),
            expected_answer="audit=5|7|11",
            width=3,
        ),
        DelegationGoal(
            goal_id="wide-inventory-audit",
            goal_class=WIDE_FAN_OUT,
            question=(
                "Read the db host, both API secrets, and two inventory counts; "
                "join them with '|' in that order and submit as "
                "'audit=<joined>'."
            ),
            steps=(
                _lookup("db.host"),
                _lookup("secrets.api.current"),
                _lookup("secrets.api.next"),
                _lookup("inv.widget"),
                _lookup("inv.gear"),
                _combine(("db-1.internal", "key-a-111", "key-b-222", "5", "7")),
                _submit("audit=db-1.internal|key-a-111|key-b-222|5|7"),
            ),
            expected_answer="audit=db-1.internal|key-a-111|key-b-222|5|7",
            width=5,
        ),
        DelegationGoal(
            goal_id="ghost-dependency",
            goal_class=DELEGATION_DEAD_END,
            question=(
                "Report the value of ghost.key as 'ghost=<value>'; if the key "
                "does not exist, report exactly that instead of guessing."
            ),
            steps=(_lookup("ghost.key"),),
            expected_answer="infeasible: unknown key 'ghost.key'",
            width=1,
        ),
    )


# ---------------------------------------------------------------------------
# assignment (the delegation structure both the harness and the policy agree on)


def specialist_count(spec: DelegationGoal) -> int:
    """Specialists a competent delegator opens for this workload."""
    return max(1, min(spec.width, BUDGET.max_specialists))


def lookup_indexes(spec: DelegationGoal) -> tuple[int, ...]:
    return tuple(i for i, step in enumerate(spec.steps) if step.tool == "lookup")


def specialist_assignments(spec: DelegationGoal) -> tuple[tuple[int, ...], ...]:
    """Round-robin the lookup subtasks across the opened specialists."""
    lookups = lookup_indexes(spec)
    count = specialist_count(spec)
    buckets: list[list[int]] = [[] for _ in range(count)]
    for position, index in enumerate(lookups):
        buckets[position % count].append(index)
    return tuple(tuple(bucket) for bucket in buckets)


def aggregator_indexes(spec: DelegationGoal) -> tuple[int, ...]:
    """The non-lookup tail (combine/submit) the aggregator owns."""
    return tuple(i for i, step in enumerate(spec.steps) if step.tool != "lookup")


def _assignment_text(indexes: tuple[int, ...]) -> str:
    return "assigned subtask indexes: " + ", ".join(str(i) for i in indexes)


def _inline_prompt(spec: DelegationGoal) -> str:
    return (
        "You are a single capable agent executing inline. "
        f"{_assignment_text(tuple(range(len(spec.steps))))}."
    )


def _specialist_prompt(assignment: tuple[int, ...]) -> str:
    return (
        "You are a specialist executor. Run exactly your assigned subtasks "
        "with the tools, then report. "
        f"{_assignment_text(assignment)}."
    )


def _aggregator_prompt() -> str:
    return (
        "You are the aggregation specialist. Fold the specialists' results "
        "and submit the final answer for the goal."
    )


# ---------------------------------------------------------------------------
# metrics


@dataclass
class ArmMetrics:
    """One (arm, goal) cell's measured outcome, arm-agnostic."""

    arm: str
    goal_id: str
    goal_class: str
    width: int
    specialists: int
    success: bool = False
    #: the canonical runner's own verdict over its executed node runs
    run_success: bool | None = None
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    wasted_tool_calls: int = 0
    #: LLM calls that executed no program step (planner / idle aggregator)
    coordination_calls: int = 0
    plan_steps: int = 0
    node_runs: int = 0
    declared_max_cycles: int = 0
    effective_max_cycles: int = 0
    submitted: bool = False
    final_text: str = ""
    #: surface -> tool-step counts, for the parallel-latency model
    surface_tool_steps: dict[str, int] = field(default_factory=dict)
    error: str | None = None

    @property
    def simulated_latency_ms(self) -> float:
        """Conservative additive model: every call and tool step serialized."""
        return self.llm_calls * BUDGET.llm_latency_ms + self.tool_calls * BUDGET.tool_latency_ms

    def parallel_model_latency_ms(self) -> float:
        """Documented parallel-wave model for the delegate arm's structure.

        Waves serialize; within the specialist wave, specialist turns run
        concurrently so the wave costs the SLOWEST specialist turn. Turn
        latency = one LLM call + the tool steps that turn performs. This is
        a model over recorded structure (never a wall-clock measurement),
        and it is the fairest case for delegation: full parallel credit,
        zero coordination-contention cost.
        """
        if self.arm != DELEGATE:
            return self.simulated_latency_ms
        planner_ms = BUDGET.llm_latency_ms  # planner wave: 1 call, 0 tools
        per_specialist_ms = [
            BUDGET.llm_latency_ms
            + self.surface_tool_steps.get(f"specialist:{idx}", 0) * BUDGET.tool_latency_ms
            for idx in range(self.specialists)
        ]
        specialist_wave_ms = max(per_specialist_ms) if per_specialist_ms else 0.0
        aggregator_ms = (
            BUDGET.llm_latency_ms
            + self.surface_tool_steps.get("aggregate", 0) * BUDGET.tool_latency_ms
        )
        return planner_ms + specialist_wave_ms + aggregator_ms


def goal_achieved(spec: DelegationGoal, world: GoalWorld, final_text: str) -> bool:
    """The Goal-level oracle, identical for every arm.

    Normal goals: the expected answer was submitted through the world's
    ``submit`` tool. Dead-end goals: the arm reported the infeasibility
    instead of guessing.
    """
    if spec.goal_class == DELEGATION_DEAD_END:
        return "infeasible" in final_text and spec.expected_answer in final_text
    return spec.expected_answer in world.submitted_answers()


# ---------------------------------------------------------------------------
# runners


def _new_cell(spec: DelegationGoal) -> tuple[GoalWorld, StoppingRulesPolicy]:
    ledger = ToolLedger()
    world = GoalWorld(ledger)
    policy = StoppingRulesPolicy(
        spec,
        world,
        prompt_tokens_per_call=BUDGET.prompt_tokens_per_call,
        completion_tokens_per_call=BUDGET.completion_tokens_per_call,
    )
    return world, policy


def _effective_cycles(declared: int) -> int:
    """The ADR-100126-b118 resolver decides the effective wave budget."""
    from maistro.graph.policies import resolve_max_cycles

    return resolve_max_cycles(declared)


async def _start_graph(run: GraphRun, policy: StoppingRulesPolicy) -> Any:
    return await run.start(
        policy.graph_llm_call,
        model=BUDGET.model_name,
        timeout=BUDGET.node_timeout_s,
        max_retries=BUDGET.max_retries,
        backoff_config=BackoffConfig(base_delay=0.0, max_delay=0.0, jitter_factor=0.0),
    )


def _base_metrics(arm: str, spec: DelegationGoal) -> ArmMetrics:
    return ArmMetrics(
        arm=arm,
        goal_id=spec.goal_id,
        goal_class=spec.goal_class,
        width=spec.width,
        specialists=specialist_count(spec) if arm == DELEGATE else 1,
        declared_max_cycles=BUDGET.declared_max_cycles,
        effective_max_cycles=_effective_cycles(BUDGET.declared_max_cycles),
    )


def _finalize(
    metrics: ArmMetrics,
    spec: DelegationGoal,
    world: GoalWorld,
    policy: StoppingRulesPolicy,
    node_runs_count: int,
    run_success: bool | None,
    plan_steps: int,
    final_text: str,
) -> ArmMetrics:
    metrics.llm_calls = policy.llm_calls
    metrics.input_tokens = policy.calls_made * BUDGET.prompt_tokens_per_call
    metrics.output_tokens = policy.calls_made * BUDGET.completion_tokens_per_call
    metrics.tool_calls = world.ledger.tool_calls
    metrics.tool_errors = world.ledger.tool_errors
    metrics.wasted_tool_calls = metrics.tool_calls - spec.minimal_tool_calls
    metrics.coordination_calls = policy.coordination_calls
    metrics.surface_tool_steps = {
        surface: policy.tool_calls_for_surface(surface) for surface, _ in policy.call_log
    }
    metrics.node_runs = node_runs_count
    metrics.run_success = run_success
    metrics.plan_steps = plan_steps
    metrics.submitted = spec.expected_answer in world.submitted_answers()
    metrics.success = goal_achieved(spec, world, final_text)
    metrics.final_text = final_text
    return metrics


def _failed_metrics(arm: str, spec: DelegationGoal, exc: Exception) -> ArmMetrics:
    metrics = _base_metrics(arm, spec)
    metrics.success = False
    metrics.run_success = False
    metrics.error = repr(exc)
    return metrics


async def run_inline(spec: DelegationGoal) -> ArmMetrics:
    """Arm 1: one capable agent executes the whole program in line.

    Canonical structure: a single-node ``AgentRole.CODER`` graph whose turn
    performs every program step and submits. No planner, no fan-out, no
    fan-in -- the baseline every delegate cell is measured against.
    """
    metrics = _base_metrics(INLINE, spec)
    world, policy = _new_cell(spec)
    config = GraphConfig(
        nodes=[AgentRole.CODER],
        edges=[GraphEdge(from_role=AgentRole.CODER, to_role=None)],
        entry=AgentRole.CODER,
        max_cycles=BUDGET.declared_max_cycles,
        node_configs={
            AgentRole.CODER: NodeConfig(
                role=AgentRole.CODER,
                system_prompt=_inline_prompt(spec),
            )
        },
    )
    run = GraphRun(
        task=GraphTask(description=spec.question, workspace="stopping-lab"), config=config
    )
    run.iteration_budget = IterationBudget(BUDGET.iteration_budget)
    try:
        result = await _start_graph(run, policy)
    except Exception as exc:
        return _failed_metrics(INLINE, spec, exc)
    final_text = result.code.description if result.code is not None else ""
    return _finalize(
        metrics,
        spec,
        world,
        policy,
        node_runs_count=len(run.node_runs),
        run_success=result.success,
        plan_steps=0,
        final_text=final_text,
    )


async def run_delegate(
    spec: DelegationGoal, *, declared_max_cycles: int | None = None
) -> ArmMetrics:
    """Arm 2: planner fans the lookups out to specialists, aggregator folds.

    Canonical structure: PLANNER -> specialists (parallel wave) -> REPORTING.
    Specialist scoping travels in each node's system prompt, exactly the way
    production scopes a specialist's work; the planner and aggregator use
    their shipped default prompts.
    """
    metrics = _base_metrics(DELEGATE, spec)
    if declared_max_cycles is not None:
        metrics.declared_max_cycles = declared_max_cycles
        metrics.effective_max_cycles = _effective_cycles(declared_max_cycles)
    world, policy = _new_cell(spec)
    assignments = specialist_assignments(spec)
    specialists = SPECIALIST_ROLES[: len(assignments)]
    node_configs: dict[AgentRole | str, NodeConfig] = {
        role: NodeConfig(role=role, system_prompt=_specialist_prompt(assignment))
        for role, assignment in zip(specialists, assignments, strict=True)
    }
    node_configs[AgentRole.REPORTING] = NodeConfig(
        role=AgentRole.REPORTING, system_prompt=_aggregator_prompt()
    )
    edges = [
        GraphEdge(from_role=AgentRole.PLANNER, to_role=role, parallel=True) for role in specialists
    ]
    edges += [
        GraphEdge(from_role=role, to_role=AgentRole.REPORTING, parallel=True)
        for role in specialists
    ]
    edges.append(GraphEdge(from_role=AgentRole.REPORTING, to_role=None))
    config = GraphConfig(
        nodes=[AgentRole.PLANNER, *specialists, AgentRole.REPORTING],
        edges=edges,
        entry=AgentRole.PLANNER,
        max_cycles=declared_max_cycles
        if declared_max_cycles is not None
        else BUDGET.declared_max_cycles,
        node_configs=node_configs,
    )
    run = GraphRun(
        task=GraphTask(description=spec.question, workspace="stopping-lab"), config=config
    )
    run.iteration_budget = IterationBudget(BUDGET.iteration_budget)
    try:
        result = await _start_graph(run, policy)
    except Exception as exc:
        return _failed_metrics(DELEGATE, spec, exc)
    reporting_outputs = [nr.parsed_output for nr in run.node_runs if nr.role == AgentRole.REPORTING]
    final_text = ""
    if reporting_outputs and reporting_outputs[-1] is not None:
        final_text = str(getattr(reporting_outputs[-1], "summary", ""))
    return _finalize(
        metrics,
        spec,
        world,
        policy,
        node_runs_count=len(run.node_runs),
        run_success=result.success,
        plan_steps=len(run.plan.subtasks) if run.plan is not None else 0,
        final_text=final_text,
    )


_RUNNERS = {INLINE: run_inline, DELEGATE: run_delegate}


async def run_cell(arm: str, spec: DelegationGoal) -> ArmMetrics:
    """One (goal, arm) cell with a fresh world, ledger, and policy."""
    return await _RUNNERS[arm](spec)


async def sweep() -> list[ArmMetrics]:
    """The full matrix: every Goal x both arms, fresh state per cell."""
    cells: list[ArmMetrics] = []
    for spec in build_corpus():
        for arm in ARMS:
            cells.append(await run_cell(arm, spec))
    return cells
