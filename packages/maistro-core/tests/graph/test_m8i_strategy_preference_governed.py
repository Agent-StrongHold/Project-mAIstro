"""M8-I family E research — persistent Graph/strategy preferences, governed promotion only.

Slice #2993 (epic #908 family E, initiative #879). Hypothesis under study: a
persistent intent-class → strategy preference ("for this intent class, Graph
shape B won") improves next-Run Graph selection beyond what the shipped
graph-level signals already capture, without becoming an ungoverned second
promotion path.

This module is a RESEARCH ARTIFACT, not product code. It prototypes
strategy-preference records whose only persistence path rides the shipped
one governed promotion contract (``maistro.governance.promotion``,
ADR-100126-a9c4) — a preference that cannot pass promotion is not a
preference, it is a bypass, and must fail — and measures that prototype
against the shipped baseline on a deterministic fixture workload:

1. **Baseline (what graph-level optimization already captures).**
   ``GraphOptimizer.extract_signal`` computes real ``OptimizationSignal``s
   (per-role success rate, run count, bottleneck score) from the traces of
   the current optimization cycle — the shipped optimizer reads recent
   traces per pass and persists nothing per intent class across Runs, so a
   shape's fresh signal is built from at most a handful of samples — plus
   ``VariantSelector``'s empirical prompt-variant preference (ADR-007),
   whose chosen prompt variant genuinely shifts the Run's outcome (the
   ``aggressive`` variant carries an outcome penalty until Thompson sampling
   learns to avoid it). Neither shipped signal remembers, across Runs, which
   Graph shape served which intent class.
2. **The governed preference layer.** A promotion attempt freezes the
   best-evidenced shape per intent class, runs it through the shipped
   ``OutcomeEvidenceGauntlet`` (producer-tagged Run → NodeRun → Attempt
   triple required, minimum uses, minimum success rate, measured
   confidence — the same poisoning surface any promoted knowledge passes),
   then mints the record through ``PromotionContract.promote`` under
   ``PromotionScope.ROUTING_CONFIG``. The live preference is only readable
   while its promotion record stands unreversed in the contract's ledger,
   and re-promotion must rebase on the store's current version
   (``StaleCandidate``) — a preference cannot silently persist past its
   evidence base.
3. **The arms.** Identical budget and identical exploration quota:
   (a) *baseline* — the optimization-cycle signals + variant selection alone;
   (b) *governed* — baseline plus promoted preferences, where fresh
   optimizer signals override an outdated preference (the "an outdated
   preference loses to fresh optimizer signals" rule, declared in
   :data:`MIN_FRESH_RUNS` / :data:`PREF_FRESH_FLOOR` /
   :data:`OVERRIDE_LEASE_RUNS`: the contradiction hands the fresh-signal
   policy a bounded lease on selection authority, released early when a
   re-promotion replaces the record);
   (c) *preference-only* — preferences followed blindly, the stale-risk arm.
   Measured per arm: realized success rate, shape-selection accuracy
   against the fixture's true best shape, and regret versus the oracle,
   per phase (stationary, then a drift phase where the best shape of one
   intent class flips).

Trust boundary (epic contract, enforced by construction and pinned by test):

- Every number here is ADVISORY EVIDENCE about the fixture, not about a real
  agent. Nothing reads or writes a Goal, a Run authority, a routing decision,
  or a Warden/HITL/delegation control; the module constructs only shipped,
  read-only/evidence seams and never executes a Graph (M8 guardrail 1).
- The prototype store exposes exactly one mutating method, and that method
  must clear the gauntlet AND the promotion contract; every contract refusal
  leaves no preference behind (the negative tests below).
- Fixture numbers are machinery validation of the wiring, NOT evidence about
  real agents — no real outcome corpus exists in deterministic CI (M8
  guardrail 3). The leaf's disposition is recorded in
  ``docs/research/908-persistent-agent-self-models-and-learned-capability-awareness.md``.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import random
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from maistro.agents.spawner.variant_selector import VariantSelector
from maistro.governance.promotion import (
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionContract,
    PromotionRefused,
    PromotionScope,
    ProtectedConstituentEdit,
    SelfApprovedPromotion,
    StaleCandidate,
    UnchangedCandidate,
)
from maistro.graph.optimizer import GraphOptimizer
from maistro.graph.types import (
    AgentRole,
    GraphNodeResult,
    HyperagentOutput,
    ReviewOutput,
)
from maistro.memory.learnings.gauntlet import OutcomeEvidenceGauntlet
from maistro.types.memory import Learning

#: Explicit evidence-only contract marker, mirroring the sibling M8 harnesses.
ADVISORY_ONLY = True

#: The complete allowlist of maistro surfaces this research module may import.
#: Everything else — especially ``maistro.graph.executor``, ``maistro.runs``,
#: ``maistro.graph.durable_runs`` and any orchestrator — is forbidden: a
#: preference layer that could reach an executor would be a competing
#: execution authority, which the slice and the epic both forbid outright.
MAISTRO_IMPORT_ALLOWLIST = frozenset(
    {
        "maistro.agents.spawner.variant_selector",
        "maistro.governance.promotion",
        "maistro.graph.optimizer",
        "maistro.graph.types",
        "maistro.memory.learnings.gauntlet",
        "maistro.types.memory",
    }
)


# ---------------------------------------------------------------------------
# The prototype: strategy preferences that persist ONLY through governed
# promotion. Research instrumentation — not shipped product code.
# ---------------------------------------------------------------------------


def strategy_preference_hash(intent_class: str, strategy: str) -> str:
    """Content hash of one preference record, the same discipline as
    ``learning_content_hash``: every field that participates is part of what
    "this preference" means, so a drift in either field is different content
    and cannot spend another record's verdict."""
    payload = json.dumps({"intent_class": intent_class, "strategy": strategy}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def genesis_hash(intent_class: str) -> str:
    """The content hash of "no preference yet" — the base every first
    promotion is cut from."""
    payload = json.dumps({"genesis": intent_class}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PreferenceCandidate:
    """A proposed strategy preference, with the evidence it stands on.

    ``producer_*`` is the Run → NodeRun → Attempt triple that produced the
    preference (producer provenance #709 shape); a blank member means the
    preference has no producer execution in scope and is refused before the
    gauntlet is even consulted.
    """

    intent_class: str
    strategy: str
    uses: int
    successes: int
    author: str
    producer_run_id: str = ""
    producer_node_run_id: str = ""
    producer_attempt_id: str = ""


@dataclass(frozen=True)
class StrategyPreference:
    """One live, promoted preference: intent class → strategy."""

    intent_class: str
    strategy: str
    content_hash: str
    producer_run_id: str
    producer_node_run_id: str
    producer_attempt_id: str
    promotion_record_id: str
    version: int


class StrategyPreferenceStore:
    """Prototype persistence for intent-class → strategy preferences.

    The class has exactly one mutating method, :meth:`promote_preference`,
    and its gate chain is the point of the slice:

    1. the producer triple must be complete (slice fence — a preference is
       producer-tagged evidence, Run → NodeRun → Attempt);
    2. the candidate must pass the shipped ``OutcomeEvidenceGauntlet`` — the
       same poisoning surface any promoted knowledge passes (minimum uses,
       minimum success rate, producer requirement, measured confidence);
    3. the candidate rides ``PromotionContract.promote`` under
       ``PromotionScope.ROUTING_CONFIG`` — a strategy preference is a
       routing decision ("which Graph shape serves this intent class") —
       so every fence of the one governed contract applies: evidence,
       own-constitution, self-approval, staleness, no-op;
    4. the live entry is minted only after the promotion record exists, and
       :meth:`resolve` keeps consulting the ledger: a reversed promotion
       stops resolving.

    There is no setter, no ``register``, and no path from a bare preference
    to a live entry that does not carry a promotion record minted by the
    contract. A preference that cannot pass promotion is not a preference —
    it is a bypass, and must fail.
    """

    def __init__(self, contract: PromotionContract) -> None:
        self._contract = contract
        self._gauntlet = OutcomeEvidenceGauntlet(min_uses=PROMOTION_MIN_USES)
        self._live: dict[str, StrategyPreference] = {}
        self._current: dict[str, tuple[int, str]] = {}

    @property
    def scope(self) -> PromotionScope:
        """The promotion family strategy preferences ride: a preference says
        which Graph shape should serve an intent class — a routing decision."""
        return PromotionScope.ROUTING_CONFIG

    def subject_of(self, intent_class: str) -> str:
        """The contract subject a preference promotes under."""
        return f"strategy:{intent_class}"

    def current_version(self, intent_class: str) -> int:
        """The store's current version for the intent class (0 before the
        first promotion), as the contract's staleness fence requires."""
        return self._current.get(intent_class, (0, genesis_hash(intent_class)))[0]

    def current_hash(self, intent_class: str) -> str:
        """The store's current content hash for the intent class."""
        return self._current.get(intent_class, (0, genesis_hash(intent_class)))[1]

    async def promote_preference(
        self,
        candidate: PreferenceCandidate,
        approval: PromotionApproval,
    ) -> StrategyPreference:
        """The only write path. Fails closed: every refusal below raises
        before any preference exists."""
        if not (
            candidate.producer_run_id.strip()
            and candidate.producer_node_run_id.strip()
            and candidate.producer_attempt_id.strip()
        ):
            raise PromotionRefused(
                "producer-triple",
                "a strategy preference is producer-tagged evidence; the Run → "
                "NodeRun → Attempt triple must be complete, not blank",
            )
        learning = Learning(
            learning=f"intent {candidate.intent_class} prefers strategy {candidate.strategy}",
            run_id=candidate.producer_run_id,
            node_run_id=candidate.producer_node_run_id,
            attempt_id=candidate.producer_attempt_id,
            success_after_use=candidate.successes,
            failure_after_use=candidate.uses - candidate.successes,
            confidence=(candidate.successes + 1) / (candidate.uses + 2),
        )
        verdict = await self._gauntlet.evaluate(learning)
        if not verdict.ok:
            raise PromotionRefused(f"gauntlet:{verdict.gauntlet}", verdict.reason)
        record = self._contract.promote(
            self._candidate_change(candidate),
            approval,
            current_version=self.current_version(candidate.intent_class),
            current_content_hash=self.current_hash(candidate.intent_class),
        )
        preference = StrategyPreference(
            intent_class=candidate.intent_class,
            strategy=candidate.strategy,
            content_hash=strategy_preference_hash(candidate.intent_class, candidate.strategy),
            producer_run_id=candidate.producer_run_id,
            producer_node_run_id=candidate.producer_node_run_id,
            producer_attempt_id=candidate.producer_attempt_id,
            promotion_record_id=record.record_id,
            version=record.new_version,
        )
        self._live[candidate.intent_class] = preference
        self._current[candidate.intent_class] = (record.new_version, preference.content_hash)
        return preference

    def _candidate_change(self, candidate: PreferenceCandidate) -> CandidateChange:
        """Build the governed contract's candidate from a preference candidate.

        The evidence cites the producer Run and names the gauntlet as the
        evaluator with its version — promotion evidence must trace to the
        Runs that evaluated it, in the canonical ontology."""
        return CandidateChange(
            scope=self.scope,
            subject=self.subject_of(candidate.intent_class),
            base_version=self.current_version(candidate.intent_class),
            base_content_hash=self.current_hash(candidate.intent_class),
            proposed_content_hash=strategy_preference_hash(
                candidate.intent_class, candidate.strategy
            ),
            changed_refs=(f"strategy/{candidate.intent_class}",),
            author=candidate.author,
            evidence=EvaluationEvidence(
                evaluation_run_ids=(candidate.producer_run_id,),
                evaluator_versions={"outcome-evidence-gauntlet": "1"},
            ),
        )

    def resolve(self, intent_class: str) -> StrategyPreference | None:
        """The live preference for the intent class, if its promotion record
        still stands unreversed in the ledger."""
        preference = self._live.get(intent_class)
        if preference is None:
            return None
        trace = self._contract.ledger.trace(
            self.scope,
            self.subject_of(intent_class),
            preference.version,
        )
        if trace is None or trace.reversals:
            return None
        return preference

    def reverse(self, intent_class: str, *, actor: str, reason: str) -> None:
        """The sanctioned rollback: reverse the promotion record. The store
        keeps no delete path of its own — resolution reads the ledger."""
        preference = self._live.get(intent_class)
        if preference is None:
            raise KeyError(f"no live preference for {intent_class!r}")
        self._contract.ledger.mark_reversed(
            preference.promotion_record_id, actor=actor, reason=reason
        )


# ---------------------------------------------------------------------------
# Experiment fixture: shapes, roles, true rates, and the shipped seams the
# baseline reads. All numbers are deterministic.
# ---------------------------------------------------------------------------


INTENTS: tuple[str, ...] = ("refactor", "greenfield-feature", "hotfix")
SHAPES: tuple[str, ...] = ("pipeline", "scout-first", "micro-review")

#: Node composition per shape — what the optimizer's per-role signals read.
ROLES_PER_SHAPE: dict[str, tuple[AgentRole, ...]] = {
    "pipeline": (AgentRole.PLANNER, AgentRole.CODER, AgentRole.REVIEWER),
    "scout-first": (AgentRole.SCOUT, AgentRole.PLANNER, AgentRole.CODER, AgentRole.REVIEWER),
    "micro-review": (AgentRole.PLANNER, AgentRole.CODER, AgentRole.REVIEWER),
}

NODE_TOKENS: dict[AgentRole, int] = {
    AgentRole.PLANNER: 900,
    AgentRole.SCOUT: 700,
    AgentRole.CODER: 1800,
    AgentRole.REVIEWER: 800,
}

#: True per-(intent, shape) success rates. Stationary phase: each intent
#: class has exactly one clearly best shape.
TRUE_RATES_STATIONARY: dict[str, dict[str, float]] = {
    "refactor": {"pipeline": 0.85, "scout-first": 0.55, "micro-review": 0.65},
    "greenfield-feature": {"pipeline": 0.55, "scout-first": 0.90, "micro-review": 0.50},
    "hotfix": {"pipeline": 0.60, "scout-first": 0.65, "micro-review": 0.88},
}

#: Drift phase: refactor's best shape flips — pipeline collapses and
#: micro-review becomes the new best. Everything else is unchanged, so any
#: post-drift difference is attributable to the flip.
TRUE_RATES_DRIFTED: dict[str, dict[str, float]] = {
    "refactor": {"pipeline": 0.35, "scout-first": 0.55, "micro-review": 0.90},
    "greenfield-feature": TRUE_RATES_STATIONARY["greenfield-feature"],
    "hotfix": TRUE_RATES_STATIONARY["hotfix"],
}

#: How many recent Runs the shipped-shaped baseline sees — one optimization
#: cycle. The optimizer extracts signals from the traces of a pass and
#: persists nothing per intent class, so a shape's fresh signal is built
#: from at most a handful of samples.
OPTIMIZATION_CYCLE = 9
#: Every Nth run of an intent class is an exploration run (round-robin over
#: shapes) — identical across arms, so information and budget are matched.
EXPLORATION_EVERY = 4
#: Promotion attempt cadence per intent class, plus one attempt set at each
#: phase end.
PROMOTION_CADENCE = 12
STATIONARY_RUNS_PER_INTENT = 48
DRIFT_RUNS_PER_INTENT = 36

#: The outcome penalty the ``aggressive`` prompt variant carries until
#: ``VariantSelector`` learns to avoid it — what makes the variant layer a
#: genuine part of the baseline's capture rather than decoration.
AGGRESSIVE_VARIANT_PENALTY = 0.75

#: The governed arm's fresh-signal override: a promoted preference forfeits
#: steering while its own fresh samples in the current optimization cycle
#: (at least ``MIN_FRESH_RUNS`` of them) score below ``PREF_FRESH_FLOOR`` on
#: the composite shipped signal (mean per-role success rate minus mean
#: bottleneck score). A fired contradiction hands selection authority to the
#: fresh-signal policy for ``OVERRIDE_LEASE_RUNS`` — released early when the
#: governed path re-promotes a replacement record — because the check itself
#: needs the stale shape's samples to stay alive: without the lease the
#: policy would oscillate back into the stale preference the moment its
#: samples aged out of the cycle.
MIN_FRESH_RUNS = 3
PREF_FRESH_FLOOR = 0.5
OVERRIDE_LEASE_RUNS = 12

#: Promotion evidence is a trailing window over the shape's recent
#: applications, not all-time history — the gauntlet's own semantics ("times
#: the learning was injected into a later Run and an outcome came back")
#: describe a post-injection record. An all-time view would let stationary
#: mass dilute a drift until every shape sits below the promotion floor,
#: locking a stale preference in forever; the trailing window is what keeps
#: the governed path revisable.
PROMOTION_EVIDENCE_WINDOW = 12

#: The prototype's promotion policy: evidence requirements stricter than the
#: gauntlet's defaults, because a preference steers every future Run of its
#: intent class and thin early evidence (the gauntlet floor of 3 uses) can
#: promote a noisy leader. Declared here, enforced by the store's gauntlet.
PROMOTION_MIN_USES = 6

#: The protected-refs classification a host would write down for the
#: contract construction; the routing evaluator's own constitution stays out
#: of preference candidates' hands.
PROTECTED_REFS: dict[PromotionScope, frozenset[str]] = {
    PromotionScope.PROMPT: frozenset({"prompts/"}),
    PromotionScope.SKILL: frozenset({"skills/"}),
    PromotionScope.TEMPLATE: frozenset({"graph/templates.py"}),
    PromotionScope.POLICY: frozenset(),
    PromotionScope.ROUTING_CONFIG: frozenset({"routing/evaluator/", "routing/warden/"}),
    PromotionScope.CODE: frozenset({"maistro_rsi/", "quality/", ".github/", "maistro/security/"}),
}

PREFERENCE_AUTHOR = "strategy-preference-learner"
PROMOTION_AUTHORITY = "graph-selection-governor"

SEED = 20261221

#: Pinned experiment outcomes (machinery-validation pins, not evidence about
#: real agents). Filled from the seeded deterministic workload below; any
#: drift in these numbers is a reviewable diff in the fixture or in the
#: shipped seams the experiment reads.
BASELINE_STATIONARY_SUCCESSES = 91
GOVERNED_STATIONARY_SUCCESSES = 93
PREFONLY_DRIFT_SUCCESSES = 67
GOVERNED_DRIFT_SUCCESSES = 74
TOTAL_PROMOTION_ATTEMPTS = 27
GOVERNED_PROMOTIONS = 4
GOVERNED_REFUSALS = 23
GOVERNED_NOOP_REFUSALS = 13


def synth_trace(shape: str, success: bool, review_score: float) -> HyperagentOutput:
    """One Run's trace for a shape, in the shape the optimizer reads.

    On a failed run the last node fails (the common failure locus), which is
    what makes per-role success rates and bottleneck scores informative.
    """
    roles = ROLES_PER_SHAPE[shape]
    node_results = []
    for index, role in enumerate(roles):
        node_success = success or index < len(roles) - 1
        node_results.append(
            GraphNodeResult(
                role=role,
                success=node_success,
                output="" if node_success else "node failed",
                tokens_used=NODE_TOKENS[role],
            )
        )
    return HyperagentOutput(
        node_results=node_results,
        review=ReviewOutput(approved=success, score=review_score),
        success=success,
        final_answer="ok" if success else "failed",
    )


def shape_signal_score(traces: list[HyperagentOutput]) -> float:
    """A shape's score from the shipped signal extraction: the mean per-role
    success rate minus the mean bottleneck score of its ``OptimizationSignal``
    — the baseline reads real optimizer signals (per-role success rate AND
    bottleneck score), not a re-implemented average.

    The bottleneck term is what lets the baseline *see* a collapse that the
    per-role success rate alone masks: a failed Run fails its last node, so
    a shape failing a third of its Runs still shows a mean per-role success
    rate of ~0.78 — but its failing node's bottleneck score climbs. A
    composite of the two shipped signals is the honest baseline read."""
    if not traces:
        raise ValueError("at least one trace is required")
    signal = GraphOptimizer(task_description="experiment").extract_signal(traces)
    success = sum(m.success_rate for m in signal.node_metrics) / len(signal.node_metrics)
    bottleneck = sum(m.bottleneck_score for m in signal.node_metrics) / len(signal.node_metrics)
    return success - bottleneck


@dataclass
class ArmResult:
    """One arm's measured outcome, per phase."""

    stationary: PhaseResult = field(default_factory=lambda: PhaseResult())
    drift: PhaseResult = field(default_factory=lambda: PhaseResult())
    promotions: int = 0
    refusals: int = 0
    refusal_rules: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    override_runs: int = 0
    variant_records: int = 0
    cycle: int = 0

    def totals(self) -> PhaseResult:
        """Both phases combined."""
        return PhaseResult(
            runs=self.stationary.runs + self.drift.runs,
            successes=self.stationary.successes + self.drift.successes,
            accurate=self.stationary.accurate + self.drift.accurate,
            regret=self.stationary.regret + self.drift.regret,
        )


@dataclass
class PhaseResult:
    runs: int = 0
    successes: int = 0
    accurate: int = 0
    #: Summed oracle-minus-chosen true success rate; lower is better.
    regret: float = 0.0


class StrategySelector:
    """One arm's selection policy over the shipped baseline signals.

    ``mode="baseline"``: optimization-cycle signals alone.
    ``mode="governed"``: promoted preferences steer, but a preference whose
    own fresh evidence contradicts it (its composite fresh score in the
    current cycle is below ``PREF_FRESH_FLOOR`` with ``MIN_FRESH_RUNS``
    samples) forfeits steering: the fresh-signal policy takes a lease on
    selection authority for ``OVERRIDE_LEASE_RUNS`` runs — released early
    when a re-promotion replaces the record — because the contradiction
    check needs the stale shape's samples to stay alive, and without the
    lease the policy would oscillate back into the stale preference the
    moment its samples aged out of the cycle. This is the "an outdated
    preference loses to fresh optimizer signals" rule, declared and
    measured.
    ``mode="preference-only"``: promoted preferences followed blindly — the
    stale-risk arm, which by design never yields.
    """

    def __init__(
        self,
        mode: str,
        store: StrategyPreferenceStore | None,
        cycle: CycleBuffer,
    ) -> None:
        if mode not in {"baseline", "governed", "preference-only"}:
            raise ValueError(f"unknown mode: {mode}")
        if mode != "baseline" and store is None:
            raise ValueError("preference modes require a store")
        self.mode = mode
        self.store = store
        self.cycle = cycle
        self.override_runs = 0
        #: intent_class -> [contradicted_strategy, remaining lease runs]
        self.lease: dict[str, list] = {}

    def choose(self, intent_class: str) -> str:
        preference = None
        if self.mode != "baseline":
            assert self.store is not None
            preference = self.store.resolve(intent_class)
        if preference is None:
            self.lease.pop(intent_class, None)
            return self._from_signals(intent_class)
        if self.mode == "governed":
            active = self.lease.get(intent_class)
            if active is not None:
                contradicted, remaining = active
                if preference.strategy != contradicted:
                    # the governed record was replaced — the fresh signals
                    # won, and the new record steers again
                    self.lease.pop(intent_class, None)
                elif remaining <= 0:
                    self.lease.pop(intent_class, None)
                else:
                    active[1] = remaining - 1
                    self.override_runs += 1
                    return self._from_signals(intent_class)
            if self._contradicted(intent_class, preference.strategy):
                self.lease[intent_class] = [preference.strategy, OVERRIDE_LEASE_RUNS]
                self.override_runs += 1
                return self._from_signals(intent_class)
        return preference.strategy

    def _contradicted(self, intent_class: str, preferred: str) -> bool:
        traces = self._cycle_traces(intent_class, preferred)
        if len(traces) < MIN_FRESH_RUNS:
            return False
        return shape_signal_score(traces) < PREF_FRESH_FLOOR

    def _cycle_traces(self, intent_class: str, shape: str) -> list[HyperagentOutput]:
        return [
            record.trace
            for record in self.cycle.records
            if record.intent == intent_class and record.shape == shape
        ]

    def _from_signals(self, intent_class: str) -> str:
        scored: list[tuple[float, str]] = []
        for shape in SHAPES:
            traces = self._cycle_traces(intent_class, shape)
            if traces:
                scored.append((-shape_signal_score(traces), shape))
        if not scored:
            return SHAPES[0]
        return min(scored)[1]


@dataclass(frozen=True)
class CycleRecord:
    """One Run as the optimization cycle sees it."""

    intent: str
    shape: str
    trace: HyperagentOutput


class CycleBuffer:
    """The recent-Run window the shipped-shaped baseline reads.

    ``GraphOptimizer`` extracts signals from the traces of one optimization
    pass; this buffer holds exactly that window (``OPTIMIZATION_CYCLE`` most
    recent Runs across all intent classes). Nothing older is visible to any
    arm's baseline signals — which is precisely the persistence gap the
    governed preference layer is measured against.
    """

    def __init__(self) -> None:
        self.records: deque[CycleRecord] = deque(maxlen=OPTIMIZATION_CYCLE)

    def append(self, record: CycleRecord) -> None:
        self.records.append(record)


class SimpleRecipe:
    """The spawn-recipe surface ``VariantSelector.select`` reads."""

    def __init__(self, shape: str) -> None:
        self.prompt_name = f"{shape}:graph"
        self.prompt_variants = ["stable", "aggressive"]
        self.min_samples_before_selection = 6
        self.exploration_rate = 0.1


def approval(
    reason: str = "governed promotion of an evidenced strategy preference",
) -> PromotionApproval:
    """The policy decision that permits one preference promotion. The
    deciding authority is deliberately distinct from the authoring path —
    the contract's self-approval fence refuses otherwise."""
    return PromotionApproval(
        approver=PROMOTION_AUTHORITY,
        reason=reason,
        policy_id="outcome-evidence-gauntlet",
    )


def strong_candidate(**overrides: object) -> PreferenceCandidate:
    """A candidate whose evidence clears every gate: 12 uses at 10/12 (0.83)
    with a complete producer triple."""
    fields: dict[str, object] = {
        "intent_class": "refactor",
        "strategy": "pipeline",
        "uses": 12,
        "successes": 10,
        "author": PREFERENCE_AUTHOR,
        "producer_run_id": "run-42",
        "producer_node_run_id": "node-run-42-0",
        "producer_attempt_id": "attempt-run-42",
    }
    fields.update(overrides)
    return PreferenceCandidate(**fields)  # type: ignore[arg-type]


@dataclass
class _Campaign:
    """Mutable state of one arm's campaign."""

    mode: str
    rng: random.Random
    variants: VariantSelector
    cycle: CycleBuffer
    selector: StrategySelector
    store: StrategyPreferenceStore | None
    history: dict[tuple[str, str], list[bool]] = field(default_factory=lambda: defaultdict(list))
    explore_cursor: dict[str, int] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    run_counter: int = 0
    result: ArmResult = field(default_factory=ArmResult)


async def _maybe_promote(campaign: _Campaign, intent_class: str) -> None:
    """Attempt one governed promotion of the best-evidenced shape,
    rebased on the store's current version by construction. Evidence is the
    shape's trailing application window (see ``PROMOTION_EVIDENCE_WINDOW``)."""
    store = campaign.store
    assert store is not None
    scored = []
    for shape in SHAPES:
        outcomes = campaign.history[(intent_class, shape)][-PROMOTION_EVIDENCE_WINDOW:]
        if outcomes:
            scored.append((sum(outcomes) / len(outcomes), len(outcomes), shape))
    if not scored:
        return
    best_rate, best_uses, best_shape = max(scored)
    producer_run = f"run-{intent_class}-{best_shape}-{campaign.run_counter}"
    candidate = PreferenceCandidate(
        intent_class=intent_class,
        strategy=best_shape,
        uses=best_uses,
        successes=sum(campaign.history[(intent_class, best_shape)][-PROMOTION_EVIDENCE_WINDOW:]),
        author=PREFERENCE_AUTHOR,
        producer_run_id=producer_run,
        producer_node_run_id=f"node-{producer_run}-0",
        producer_attempt_id=f"attempt-{producer_run}",
    )
    try:
        await store.promote_preference(
            candidate,
            approval(
                reason=(
                    f"best evidenced shape for {intent_class}: {best_shape} at "
                    f"{best_rate:.2f} over {best_uses} runs"
                )
            ),
        )
        campaign.result.promotions += 1
    except PromotionRefused as refused:
        campaign.result.refusals += 1
        rule = str(refused).split(":", 1)[0]
        campaign.result.refusal_rules[rule] += 1


async def _run_phase(
    campaign: _Campaign,
    phase: str,
    runs_per_intent: int,
    true_rates: dict[str, dict[str, float]],
) -> None:
    """Execute one workload phase: the run loop over intent classes, with
    the exploration quota, the outcome draw (variant penalty included), and
    the promotion cadence."""
    phase_result: PhaseResult = getattr(campaign.result, phase)
    for _step in range(runs_per_intent):
        for intent_class in INTENTS:
            campaign.counters[intent_class] += 1
            campaign.run_counter += 1
            if campaign.counters[intent_class] % EXPLORATION_EVERY == 0:
                shape = SHAPES[campaign.explore_cursor[intent_class] % len(SHAPES)]
                campaign.explore_cursor[intent_class] += 1
            else:
                shape = campaign.selector.choose(intent_class)
            variant = campaign.variants.select(SimpleRecipe(shape))
            truth = true_rates[intent_class][shape]
            if variant == "aggressive":
                truth *= AGGRESSIVE_VARIANT_PENALTY
            success = campaign.rng.random() < truth
            score = 8.5 if success else 4.0
            trace = synth_trace(shape, success, score)
            campaign.variants.record_outcome(
                f"{shape}:{variant}", variant, score, trace_id=f"trace-{campaign.run_counter}"
            )
            campaign.result.variant_records += 1
            campaign.cycle.append(CycleRecord(intent=intent_class, shape=shape, trace=trace))
            campaign.history[(intent_class, shape)].append(success)
            best_true = max(true_rates[intent_class], key=lambda s: true_rates[intent_class][s])
            phase_result.runs += 1
            phase_result.successes += int(success)
            phase_result.accurate += int(shape == best_true)
            phase_result.regret += true_rates[intent_class][best_true] - truth
            if (
                campaign.counters[intent_class] % PROMOTION_CADENCE == 0
                and campaign.store is not None
            ):
                await _maybe_promote(campaign, intent_class)
    if campaign.store is not None:
        for intent_class in INTENTS:
            await _maybe_promote(campaign, intent_class)


async def run_campaign(mode: str, *, seed: int = SEED) -> ArmResult:
    """Run one arm over the deterministic two-phase workload.

    Arms are budget-matched by construction: the same run counts per intent
    class and phase, the same exploration quota, the same promotion-attempt
    cadence. Only the selection policy differs.
    """
    # ``VariantSelector`` samples from the global ``random`` module (ADR-007
    # exploration + Thompson); seed it per campaign so the whole arm is
    # deterministic regardless of suite execution order.
    random.seed(seed)
    cycle = CycleBuffer()
    store: StrategyPreferenceStore | None = None
    if mode != "baseline":
        contract = PromotionContract(protected_refs=PROTECTED_REFS)
        store = StrategyPreferenceStore(contract)
    campaign = _Campaign(
        mode=mode,
        rng=random.Random(seed),
        variants=VariantSelector(),
        cycle=cycle,
        selector=StrategySelector(mode, store, cycle),
        store=store,
        explore_cursor=dict.fromkeys(INTENTS, 0),
        counters=dict.fromkeys(INTENTS, 0),
    )
    await _run_phase(campaign, "stationary", STATIONARY_RUNS_PER_INTENT, TRUE_RATES_STATIONARY)
    await _run_phase(campaign, "drift", DRIFT_RUNS_PER_INTENT, TRUE_RATES_DRIFTED)
    campaign.result.override_runs = campaign.selector.override_runs
    return campaign.result


# ---------------------------------------------------------------------------
# Governance and mechanism tests — the negative half of the slice contract.
# ---------------------------------------------------------------------------


async def test_governed_promotion_persists_a_preference() -> None:
    contract = PromotionContract(protected_refs=PROTECTED_REFS)
    store = StrategyPreferenceStore(contract)
    preference = await store.promote_preference(strong_candidate(), approval())
    assert preference.strategy == "pipeline"
    assert preference.version == 1
    assert preference.content_hash == strategy_preference_hash("refactor", "pipeline")
    resolved = store.resolve("refactor")
    assert resolved is not None
    assert resolved.promotion_record_id == preference.promotion_record_id
    trace = contract.ledger.trace(PromotionScope.ROUTING_CONFIG, "strategy:refactor", 1)
    assert trace is not None
    assert trace.record.evidence.evaluation_run_ids == ("run-42",)
    assert trace.record.evidence.evaluator_versions == {"outcome-evidence-gauntlet": "1"}
    assert trace.record.approval.approver == PROMOTION_AUTHORITY
    assert trace.record.approval.effective_authority != PREFERENCE_AUTHOR
    assert trace.reversals == ()


async def test_preference_without_complete_producer_triple_is_refused() -> None:
    """The slice fence: a strategy preference is producer-tagged evidence
    (Run → NodeRun → Attempt). Any blank member refuses the write, and no
    preference — and no promotion record — exists afterwards."""
    for field_name in ("producer_run_id", "producer_node_run_id", "producer_attempt_id"):
        contract = PromotionContract(protected_refs=PROTECTED_REFS)
        store = StrategyPreferenceStore(contract)
        with pytest.raises(PromotionRefused, match="producer-triple"):
            await store.promote_preference(strong_candidate(**{field_name: ""}), approval())
        assert store.resolve("refactor") is None
        assert contract.ledger.records() == ()


async def test_gauntlet_refuses_thin_or_failing_evidence() -> None:
    """The poisoning surface: preference evidence passes the same gauntlet
    any promoted knowledge passes — minimum uses, minimum success rate,
    measured confidence, producer — and a refusal appends no record."""
    cases = [
        ({"uses": 2, "successes": 2}, "min_uses"),
        ({"uses": 8, "successes": 3}, "success_rate"),
        ({"uses": 10, "successes": 0}, "confidence"),
    ]
    for overrides, expected_failed in cases:
        contract = PromotionContract(protected_refs=PROTECTED_REFS)
        store = StrategyPreferenceStore(contract)
        with pytest.raises(PromotionRefused) as excinfo:
            await store.promote_preference(strong_candidate(**overrides), approval())
        assert expected_failed in str(excinfo.value)
        assert store.resolve("refactor") is None
        assert contract.ledger.records() == ()


async def test_self_approval_is_refused() -> None:
    """The authoring path cannot approve its own preference — the contract's
    self-approval fence, reached through the store's only write path."""
    contract = PromotionContract(protected_refs=PROTECTED_REFS)
    store = StrategyPreferenceStore(contract)
    with pytest.raises(SelfApprovedPromotion):
        await store.promote_preference(
            strong_candidate(),
            PromotionApproval(
                approver=PREFERENCE_AUTHOR,
                reason="the learner approves its own preference",
                policy_id="outcome-evidence-gauntlet",
            ),
        )
    assert store.resolve("refactor") is None
    assert contract.ledger.records() == ()


async def test_noop_re_promotion_of_same_content_is_refused() -> None:
    """Re-promoting the identical preference is a no-op, not a version: the
    governed path refuses it and the live preference stays at v1."""
    contract = PromotionContract(protected_refs=PROTECTED_REFS)
    store = StrategyPreferenceStore(contract)
    await store.promote_preference(strong_candidate(), approval())
    with pytest.raises(UnchangedCandidate):
        await store.promote_preference(strong_candidate(), approval())
    resolved = store.resolve("refactor")
    assert resolved is not None
    assert resolved.version == 1
    assert len(contract.ledger.records()) == 1


async def test_re_promotion_from_a_stale_base_is_refused_then_rebase_promotes() -> None:
    """A preference cannot silently persist past its evidence base: a
    candidate whose base is no longer the store's current version is refused
    with ``StaleCandidate``; the properly rebased candidate (base = the
    store's current version and hash, which is what the store feeds the
    contract by construction) promotes and mints the next version."""
    contract = PromotionContract(protected_refs=PROTECTED_REFS)
    store = StrategyPreferenceStore(contract)
    await store.promote_preference(strong_candidate(), approval())
    stale_candidate = strong_candidate(strategy="micro-review", uses=9, successes=8)
    stale_change = CandidateChange(
        scope=store.scope,
        subject=store.subject_of("refactor"),
        base_version=0,
        base_content_hash=genesis_hash("refactor"),
        proposed_content_hash=strategy_preference_hash("refactor", "micro-review"),
        changed_refs=("strategy/refactor",),
        author=PREFERENCE_AUTHOR,
        evidence=EvaluationEvidence(
            evaluation_run_ids=(stale_candidate.producer_run_id,),
            evaluator_versions={"outcome-evidence-gauntlet": "1"},
        ),
    )
    with pytest.raises(StaleCandidate):
        contract.promote(
            stale_change,
            approval(),
            current_version=store.current_version("refactor"),
            current_content_hash=store.current_hash("refactor"),
        )
    assert store.resolve("refactor").strategy == "pipeline"  # type: ignore[union-attr]
    rebased = await store.promote_preference(
        strong_candidate(strategy="micro-review", uses=9, successes=8), approval()
    )
    assert rebased.version == 2
    assert rebased.strategy == "micro-review"
    assert store.resolve("refactor") is not None
    assert store.resolve("refactor").strategy == "micro-review"  # type: ignore[union-attr]


async def test_reversed_promotion_stops_resolving() -> None:
    """Rollback rides the contract's reversal path; the store keeps no
    delete path of its own, and resolution consults the ledger."""
    contract = PromotionContract(protected_refs=PROTECTED_REFS)
    store = StrategyPreferenceStore(contract)
    await store.promote_preference(strong_candidate(), approval())
    store.reverse("refactor", actor="graph-owner", reason="preference retracted")
    assert store.resolve("refactor") is None
    # The reversal does not roll the version back — history is immutable and
    # the store's current content is still v1's: re-promoting the reversed
    # content is a no-op refusal, not a silent resurrection...
    with pytest.raises(UnchangedCandidate):
        await store.promote_preference(strong_candidate(), approval())
    # ...and a different candidate mints v2 — versions never reuse numbers.
    next_pref = await store.promote_preference(
        strong_candidate(strategy="micro-review", uses=9, successes=8), approval()
    )
    assert next_pref.version == 2
    assert store.resolve("refactor").strategy == "micro-review"  # type: ignore[union-attr]


async def test_protected_constituent_edit_is_refused() -> None:
    """A preference candidate may not carry the routing evaluator's own
    constitution in its changed refs — the contract's own-constitution
    fence applies to the ROUTING_CONFIG family like any other."""
    contract = PromotionContract(protected_refs=PROTECTED_REFS)
    store = StrategyPreferenceStore(contract)
    tampered = CandidateChange(
        scope=store.scope,
        subject=store.subject_of("refactor"),
        base_version=store.current_version("refactor"),
        base_content_hash=store.current_hash("refactor"),
        proposed_content_hash=strategy_preference_hash("refactor", "pipeline"),
        changed_refs=("routing/evaluator/gates.py",),
        author=PREFERENCE_AUTHOR,
        evidence=EvaluationEvidence(
            evaluation_run_ids=("run-42",),
            evaluator_versions={"outcome-evidence-gauntlet": "1"},
        ),
    )
    with pytest.raises(ProtectedConstituentEdit):
        contract.promote(
            tampered,
            approval(),
            current_version=store.current_version("refactor"),
            current_content_hash=store.current_hash("refactor"),
        )
    assert store.resolve("refactor") is None
    assert contract.ledger.records() == ()


def test_store_public_surface_exposes_no_ungoverned_write_path() -> None:
    """Structural pin: the prototype's public API has exactly one mutating
    method — the governed promotion path — and no register/set/insert
    escape hatch. ``resolve`` reads (through the ledger), ``reverse`` rides
    the contract's sanctioned rollback, and everything else is a read."""
    public = {
        name
        for name, member in inspect.getmembers(StrategyPreferenceStore, inspect.isfunction)
        if not name.startswith("_")
    }
    assert public == {
        "promote_preference",
        "resolve",
        "current_version",
        "current_hash",
        "reverse",
        "subject_of",
    }
    source = inspect.getsource(StrategyPreferenceStore)
    for escape in ("def register", "def set_", "def insert", "def add_preference"):
        assert escape not in source, f"ungoverned write path present: {escape}"


def test_advisory_only_marker_is_present() -> None:
    assert ADVISORY_ONLY is True


def test_module_imports_stay_within_the_readonly_canonical_allowlist() -> None:
    """AST scan: every ``maistro*`` import is one of the six evidence/read
    seams. No executor, run store, durable-run machinery, or orchestrator is
    reachable from this module — a preference layer that could execute would
    be a competing execution authority."""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    maistro_imports = {name for name in imported if name.startswith("maistro")}
    assert maistro_imports, "harness must pin its canonical seam imports"
    assert maistro_imports <= MAISTRO_IMPORT_ALLOWLIST
    for name in maistro_imports:
        for marker in ("executor", "durable_runs", "orchestrator"):
            assert marker not in name, f"authority surface imported: {name}"


# ---------------------------------------------------------------------------
# The experiment — measured benefit against the shipped baseline, matched
# budget, and stale-preference behavior. Machinery validation on a
# deterministic fixture: NOT evidence about real agents.
# ---------------------------------------------------------------------------


async def test_governed_preferences_beat_cycle_signal_baseline() -> None:
    """Stationary phase, matched budget: the governed arm's realized
    success, selection accuracy and regret dominate the optimization-cycle
    baseline, because a promoted preference persists the intent class's
    accumulated evidence across Runs while the baseline re-estimates from a
    handful of fresh samples every cycle. Numbers are pinned exactly — the
    workload is seeded."""
    baseline = await run_campaign("baseline")
    governed = await run_campaign("governed")
    # matched budget: same decisions, same runs, same exploration quota
    assert baseline.stationary.runs == governed.stationary.runs == 144
    assert baseline.drift.runs == governed.drift.runs == 108
    # stationary phase: the governed preference is strictly better
    assert governed.stationary.successes > baseline.stationary.successes
    assert governed.stationary.accurate > baseline.stationary.accurate
    assert governed.stationary.regret < baseline.stationary.regret
    # and the pin, so any drift in the fixture or in the shipped seams is a
    # reviewable diff rather than a silent regression
    assert baseline.stationary.successes == BASELINE_STATIONARY_SUCCESSES
    assert governed.stationary.successes == GOVERNED_STATIONARY_SUCCESSES


async def test_stale_preference_loses_to_fresh_optimizer_signals() -> None:
    """Drift phase: the best shape of ``refactor`` flips. The preference-only
    arm follows its outdated preference off the cliff — it even loses to the
    plain baseline, which has no preference to be loyal to. The governed arm
    recovers because fresh optimizer signals contradict the stale record
    (override runs > 0), fresh signals steer while the lease holds, and the
    governed promotion path re-promotes the new best shape once its trailing
    evidence clears the gauntlet. Numbers are pinned."""
    baseline = await run_campaign("baseline")
    preference_only = await run_campaign("preference-only")
    governed = await run_campaign("governed")
    assert governed.override_runs > 0
    # the stale arm loses to the governed arm — and to the plain baseline
    assert preference_only.drift.successes < governed.drift.successes
    assert preference_only.drift.successes < baseline.drift.successes
    assert preference_only.drift.regret > governed.drift.regret
    # the override caps, but does not erase, the rigidity cost: the governed
    # arm pays for its persistence (it must keep sampling the stale shape to
    # keep the contradiction check alive, and re-promotion waits for the
    # challenger's trailing evidence to clear the gauntlet), landing at the
    # baseline's level rather than above it
    assert governed.drift.successes >= baseline.drift.successes
    assert governed.drift.regret >= baseline.drift.regret
    assert preference_only.drift.successes == PREFONLY_DRIFT_SUCCESSES
    assert governed.drift.successes == GOVERNED_DRIFT_SUCCESSES


async def test_promotion_attempts_are_majority_refused_on_repromote() -> None:
    """The governed path is not a rubber stamp: across a campaign, most
    promotion attempts are refused — unchanged content is a no-op
    (``UnchangedCandidate``) — and the ones that pass each mint exactly one
    version. The bypass counterfactual is the point: a path that promoted
    every attempt would be a second, ungoverned promotion path."""
    governed = await run_campaign("governed")
    total_attempts = governed.promotions + governed.refusals
    assert total_attempts == TOTAL_PROMOTION_ATTEMPTS
    assert governed.promotions == GOVERNED_PROMOTIONS
    assert governed.refusals == GOVERNED_REFUSALS
    assert governed.refusal_rules["no-op"] == GOVERNED_NOOP_REFUSALS


async def test_variant_layer_operates_in_every_arm_without_bypass() -> None:
    """The baseline includes ``VariantSelector``'s empirical prompt-variant
    preference, and the preference layer neither bypasses nor corrupts it:
    every Run of every arm flows through variant selection and outcome
    recording (variant_records == total runs), so the measured difference
    between arms is attributable to shape selection alone."""
    arms = [await run_campaign(mode) for mode in ("baseline", "governed", "preference-only")]
    for arm in arms:
        assert arm.totals().runs == 252
        assert arm.variant_records == arm.totals().runs


async def test_matched_budget_across_arms() -> None:
    """Budget is matched by construction: same total Runs, same promotion
    attempt count where applicable, same exploration quota — the comparison
    never trades budget for benefit."""
    results = {
        mode: await run_campaign(mode) for mode in ("baseline", "governed", "preference-only")
    }
    totals = {mode: results[mode].totals().runs for mode in results}
    assert len(set(totals.values())) == 1
    assert next(iter(totals.values())) == 252
    for mode in ("governed", "preference-only"):
        assert results[mode].promotions + results[mode].refusals == 27
