from __future__ import annotations

import logging
import math
import random
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .archive import CandidateArchive, apply_objective
from .attribution import EvalContext, ProducerKind, ProducerLedger, producer_identity
from .crossover import crossover_and_mutate
from .evidence_manifest import build_evidence_manifest, publish_evidence_manifest
from .fitness import compute_fitness, passes_hard_gate
from .harness import EvalHarness, evidence_method
from .hyper_mutator import entry_node, hyper_mutate, slot_lineage
from .mutate import MUTATION_OPERATOR_NAMES
from .novelty import MAPElitesGrid, NoveltyArchive, behavior_descriptor
from .objective import DEFAULT_OBJECTIVE, EvaluationObjective
from .optimizer import extract_signal, optimize_topology
from .pareto import (
    ObjectiveVector,
    crowding_distance,
    epsilon_indicator,
    hypervolume,
    non_dominated_sort,
    objective_vector_for,
    render_front_scatter,
    render_front_table,
)
from .population import IslandPopulation, PopulationStore, migrate_islands
from .promotion import (
    BEST_OF_N_KEY,
    EVIDENCE_CYCLE_KEY,
    HISTORY_KEY,
    OBJECTIVE_VERSION_KEY,
    SAMPLES_KEY,
    objective_version,
)
from .reflect import reflective_improve
from .retrodiction import (
    PrefilterConfig,
    PrefilterDecision,
    RetrodictionPrefilter,
    TraceLedger,
)
from .tournament import EloTournament
from .types import EvalResult, FitnessComponents, PipelineGenome

logger = logging.getLogger("maistro_evolve.cycle")

# Hard, non-overridable ceilings on per-cycle resource/compute consumption.
# These are RSI safety bounds (not tuning knobs): an evolution loop with no
# enforced upper limit on eval batch size, population size, or self-improve
# fan-out can be pointed at an unboundedly large config and consume
# unboundedly large compute/cost in a single run_cycle() call. Pydantic's
# Field(le=...) rejects out-of-range values at construction time — there is
# no way to build an EvolutionConfig that exceeds these caps.
MAX_EVAL_BATCH_SIZE = 50
MAX_POPULATION_SIZE = 200
MAX_TOURNAMENT_SIZE = 20
MAX_SELF_IMPROVE_TOP_N = 10
MAX_SELF_IMPROVE_CANDIDATES = 10
MAX_REFLECT_HISTORY_WINDOW = 20
MAX_ISLAND_COUNT = 20
MAX_MIGRATION_INTERVAL = 100


class EvolutionConfig(BaseModel):
    population_size: int = Field(default=20, gt=0, le=MAX_POPULATION_SIZE)
    mutation_rate: float = 0.3
    cull_pct: float = 0.3
    breed_pct: float = 0.2
    eval_batch_size: int = Field(default=5, ge=0, le=MAX_EVAL_BATCH_SIZE)
    target_benchmarks: list[str] = [
        "proxy_ifeval",
        "proxy_bfcl",
        "proxy_swebench",
        "proxy_tau_bench",
    ]
    tournament_size: int = Field(default=3, gt=0, le=MAX_TOURNAMENT_SIZE)
    self_improve: bool = True
    self_improve_top_n: int = Field(default=3, ge=0, le=MAX_SELF_IMPROVE_TOP_N)
    self_improve_candidates: int = Field(default=2, ge=0, le=MAX_SELF_IMPROVE_CANDIDATES)
    self_improve_accept_margin: float = 0.0
    reflect_history_window: int = Field(default=5, ge=0, le=MAX_REFLECT_HISTORY_WINDOW)
    node_attribution: bool = True
    # Island model (FunSearch-style structural diversity, SPEC-070226-5ce3).
    # island_count=1 degenerates to the pre-spec single-pool behavior.
    island_count: int = Field(default=1, ge=1, le=MAX_ISLAND_COUNT)
    migration_interval: int = Field(default=5, ge=1, le=MAX_MIGRATION_INTERVAL)
    # Hyper-mutation (ADR-070126-6386 v2): genomes whose entry node carries a
    # typed FixerGenome route their self-improve step through the LLM
    # hyper-mutator (guided slot proposals) INSTEAD of free-text reflection —
    # reflection rewrites node.system_prompt, which genome_to_competitor ignores
    # when a fixer is present, so reflecting those genomes would burn expensive
    # code_rsi evals mutating an inert string. Shares the self_improve_* budget
    # knobs above.
    hyper_mutate: bool = True
    # Operator context threaded into the hyper-mutator's meta-prompt.
    goal: str = ""
    user_preferences: str = ""
    # The run's routable model roster. When set, breeding/mutation only assigns
    # models from it — mutating a lineage onto a model the gateway can't serve is
    # a guaranteed-0 evaluation whose dead gene then spreads (observed live: a
    # drifted `gemini-2.5-flash` child burned evals on 429s two generations deep).
    # Empty ⇒ the generic MODEL_REGISTRY (unit-test/offline behavior).
    allowed_models: list[str] = []
    # Weight of the NEWEST benchmark sample when a genome is re-evaluated:
    # score = alpha*new + (1-alpha)*old (exponential moving average). 1.0
    # restores the raw-overwrite behavior; lower = stickier history. Damps
    # agent-nondeterminism noise on repeat sampling (a genome scored 0.76 then
    # 0.0 across two identical evals in a live run).
    eval_ema_alpha: float = Field(default=0.5, gt=0.0, le=1.0)
    # M4-A8 producer attribution (#115): stamp every candidate with the
    # generator/mutation/prompt/search operator that produced it and credit
    # evaluation results back to those producers in an append-only ledger.
    # Bookkeeping only — changes no selection/breeding behavior on its own.
    producer_attribution: bool = True
    # Favor productive operators: when True, breeding draws a weighted SUBSET
    # of the mutation operators per child (ledger-ranked, exploration-floored)
    # instead of always applying every operator. Opt-in because it changes
    # search dynamics; attribution bookkeeping works with it on or off.
    favor_productive_operators: bool = False
    # Diversity floor for operator favoring: collectively the non-favored
    # operators keep at least this share of selection probability, so a
    # productive operator can never starve the others of exploration.
    producer_exploration_floor: float = Field(default=0.2, ge=0.0, le=1.0)
    # Regressions at/above this count (with regression-majority signal) mark a
    # producer as a repeated regressor: its weight is demoted, never zeroed,
    # and the negative credit is never decayed away.
    producer_regression_limit: int = Field(default=3, ge=1)
    # Size of the mutation-operator subset drawn per child when
    # favor_productive_operators is enabled (clamped to the registry size).
    mutation_operators_per_child: int = Field(default=3, ge=1)
    # M4-A5 retrodiction prefilter: before spending a fresh isolated
    # execution / frontier call, replay the candidate against prior cycle
    # traces (content-addressed in a TraceLedger). "enforce" skips known
    # total-failure repeats and deprioritizes low-information repeats;
    # "shadow" records the same verdicts but still evaluates everything, so
    # the false-negative rate is measured before the filter is trusted;
    # "off" disables it. The prefilter never feeds promotion — winners still
    # go through the real evaluator plus the human approval gate.
    retrodiction: Literal["enforce", "shadow", "off"] = "enforce"
    # How many already-evaluated genomes get a FRESH independent sample per
    # cycle (#854). The cycle used to evaluate every genome exactly once —
    # a lucky first sample became permanent and the EMA never ran through the
    # real cycle. Each cycle now re-samples the genomes whose evidence is
    # weakest/oldest (best-of-N-pending confirmations first), producing the
    # repeated independent evidence the promotion policy requires.
    reconfirm_per_cycle: int = Field(default=2, ge=0, le=MAX_EVAL_BATCH_SIZE)

    # Parent/survival selection policy (epic #911 slice E). ``scalarized`` is
    # the pre-slice behavior: everything ranks by the scalarized fitness
    # total, parents draw through the Elo tournament. ``pareto`` and
    # ``quality_diversity`` rank parents and protect survivors along the
    # measured (quality, cost, latency) Pareto front instead — QD adds the
    # novelty/MAP-Elites signals from ``novelty.py``. Selection is
    # intra-campaign only: NO mode confers promotion authority, and the
    # default keeps every existing behavior bit-for-bit.
    selection_mode: Literal["scalarized", "pareto", "quality_diversity"] = "scalarized"
    # QD behavior-descriptor dimensions: indices into the genome trait vector
    # (``diversity.trait_vector``, 11 dims) forming the MAP-Elites grid axes.
    # Default (node count, edge count) — structural complexity, the behavior
    # axes a cost/quality trade-off most plausibly lives along.
    qd_behavior_dims: tuple[int, int] = Field(default=(0, 8))
    # MAP-Elites grid resolution per axis.
    qd_bins: int = Field(default=4, ge=2, le=16)

    # Where the run publishes its evidence manifest (results + metered
    # cost/security tax/RHAE + verdict conformance + the ordered public
    # trace). None ⇒ nothing is published: the manifest is an artifact an
    # operator asks for, not a side effect every evolution run should have.
    evidence_dir: str | None = None


class FitnessEvidenceDriftError(RuntimeError):
    """A genome's fitness moved although its exact evidence did not (#853).

    ``compute_fitness`` is a pure function of (genome evidence, population
    evidence, objective). If the recorded evidence hash and objective version
    are unchanged but the total moved, the scoring arithmetic itself changed
    mid-campaign — exactly the "same evidence, different number" defect the
    issue forbids. The cycle refuses to continue rather than rank candidates
    against incomparable numbers.
    """


class FitnessEvidenceRecord(BaseModel):
    """One genome's fitness evidence as computed in a specific cycle (#853).

    ``EvolutionCycle.fitness_evidence`` keeps the latest record per genome so
    the determinism contract is enforced in production, not only in tests:
    recomputing from unchanged evidence (same ``evidence_hash`` under the same
    ``objective_version``) must reproduce the same ``total`` bit-for-bit, so
    repeated identical evidence across cycles can never manufacture a fitness
    gain — any movement is traceable to a recorded evidence or objective
    change (AC5/AC8).
    """

    genome_id: str
    total: float
    # Gated measured task quality — recorded beside ``total`` so an auditor
    # can see context terms never entered the capability number.
    capability_score: float
    objective_version: str
    evidence_hash: str
    # Which components had no measurement, scored pessimistically.
    missing_evidence: tuple[str, ...] = ()
    # The objective's component -> role mapping, snapshotting the semantic
    # split in force when the score was computed.
    component_roles: dict[str, str] = Field(default_factory=dict)


class SelectionReport(BaseModel):
    """One cycle's multi-objective selection record (epic #911 slice E).

    Produced when ``selection_mode`` is ``pareto``/``quality_diversity`` —
    never in the default ``scalarized`` mode, whose behavior this slice must
    not disturb. The report is the slice's per-campaign evidence artifact:
    the measured (quality, cost, latency) front, its tabular and scatter
    visualization, and the matched-budget comparison against what the
    scalarized ruler would have kept from the identical evidence set.

    Comparison semantics (matched budget): both policies select the same
    ``survivor_count`` candidates from the same measured evidence — selection
    consumes no evaluations, so equal budgets mean the identical measurement
    set, and any front divergence is attributable to the selection policy
    alone. Hypervolume is measured against the pessimistic origin (a
    candidate with no measured evidence occupies no volume); the ε-indicator
    is reported symmetrically because neither direction alone orders two
    non-dominated sets.
    """

    cycle_index: int
    selection_mode: str
    # Measured candidates the front was computed over: evaluated, gate-passing
    # genomes. Gated-out candidates are excluded by constraint semantics (the
    # hard gate is not tradeable, #853); never-evaluated candidates are
    # excluded by the pessimistic-evidence rule — absence of evidence cannot
    # occupy front volume.
    measured_count: int
    survivor_count: int
    front_size: int
    front_ids: list[str] = []
    # Front members protected from this cycle's cull (pareto survivor policy).
    protected_ids: list[str] = []
    # Matched-budget comparison (None when fewer than 2 measured candidates —
    # a one-point front has no divergence to quantify).
    hv_pareto_set: float | None = None
    hv_scalarized_set: float | None = None
    epsilon_pareto_over_scalarized: float | None = None
    epsilon_scalarized_over_pareto: float | None = None
    # QD mode bookkeeping: archive size and the MAP-Elites elite set (cell
    # "i,j" -> genome id). Empty in pareto mode.
    novelty_pool_size: int = 0
    qd_elites: dict[str, str] = {}
    # Deterministic visualizations of the measured front.
    front_table: str = ""
    front_scatter: str = ""


class EvolutionCycle:
    def __init__(
        self,
        harness: EvalHarness | None = None,
        tournament: EloTournament | None = None,
        archive: CandidateArchive | None = None,
        ledger: ProducerLedger | None = None,
        objective: EvaluationObjective | None = None,
    ) -> None:
        self.harness = harness or EvalHarness()
        self.tournament = tournament or EloTournament()
        # M4-A6 candidate archive. Optional: ``None`` preserves the exact
        # pre-archive library behavior; when supplied, culled genomes are
        # archived (inspectable/branchable) and every created child is
        # snapshotted so lineage survives population turnover.
        self.archive = archive
        # Campaign-owned scoring objective (#853): every genome in the
        # population is measured with THIS ruler, never with a genome-carried
        # weight vector. Pass a custom objective per campaign/cycle to change
        # policy deliberately; there is no per-genome override path.
        self.objective = objective or DEFAULT_OBJECTIVE
        # Latest fitness evidence per genome id (#853): the cross-cycle
        # determinism guard's memory — see _check_fitness_recomputability.
        self.fitness_evidence: dict[str, FitnessEvidenceRecord] = {}
        # M4-A8: append-only producer credit ledger (process-local, same
        # posture as the Elo tournament — see attribution.ProducerLedger).
        self.ledger = ledger or ProducerLedger()
        self._island_pop: IslandPopulation | None = None
        self._cycle_count: int = 0
        # Monotonic per-evaluation ordinal (#104): one genome can be
        # evaluated twice within a single cycle (first eval, then #854
        # reconfirmation), and both runs share the genome id and cycle
        # count. The published evidence needs its own identity so the
        # second manifest cannot replace the first sample's.
        self._evaluation_seq: int = 0
        # Prior-cycle trace evidence for the retrodiction prefilter (M4-A5).
        # The ledger deliberately outlives individual run_cycle() calls — the
        # point is replaying THIS cycle's candidates against traces recorded
        # by PRIOR cycles. The prefilter itself is rebuilt per run_cycle()
        # from EvolutionConfig (mode may change between cycles).
        self._ledger = TraceLedger()
        self._prefilter: RetrodictionPrefilter | None = None
        # Multi-objective selection state (epic #911 slice E). Populated only
        # when a cycle runs with selection_mode != "scalarized": the latest
        # fitness components per genome (the measured vectors' source), the
        # pareto/novelty rankings the breeding seam reads, the campaign's
        # append-only novelty record, and the per-cycle selection reports.
        self._last_components: dict[str, FitnessComponents] = {}
        self._pareto_rank: dict[str, int] = {}
        self._pareto_crowding: dict[str, float] = {}
        self._novelty_by_id: dict[str, float] = {}
        self._novelty_archive = NoveltyArchive()
        self._map_elites: MAPElitesGrid | None = None
        self._qd_grid_dims: tuple[int, int] | None = None
        self._qd_grid_bins: int | None = None
        self.selection_reports: list[SelectionReport] = []

    @property
    def prefilter_stats(self) -> dict[str, Any] | None:
        """Cumulative prefilter accounting (decisions, measured savings,
        measured false-negative risk), or None when the prefilter is off."""
        if self._prefilter is None:
            return None
        return self._prefilter.stats.summary()

    def _eval_context(self, config: EvolutionConfig) -> EvalContext:
        """The comparable evaluation scope of this cycle's harness + targets."""
        return EvalContext.from_harness(self.harness, config.target_benchmarks)

    def _register_child(
        self,
        population: PopulationStore,
        child: PipelineGenome,
        objective: str = "",
    ) -> PipelineGenome:
        """Admit one newly-created candidate.

        Applies the run's source objective, adds it to the population, and
        snapshots it into the archive (M4-A6) so its record — parents,
        operator, objective, prompt version — outlives whatever the cull later
        does to it.

        Bred children deepcopy their parents' harness_params, so a fresh
        candidate would inherit the parent's pareto/novelty stamps (#911
        slice E). A candidate that has not been measured has no ranking:
        those stamps are cleared here and re-stamped by the cycle that
        actually evaluates the child (mirrors _run_tournament_battles popping
        inherited avg_elo).
        """
        apply_objective(child, objective)
        for key in ("pareto_rank", "pareto_crowding", "novelty"):
            child.harness_params.pop(key, None)
        population.add(child)
        if self.archive is not None:
            self.archive.record(child, event="created")
        return child

    @staticmethod
    def _fold_score(
        genome: PipelineGenome, benchmark: str, score: float, stub: bool, alpha: float
    ) -> None:
        """Fold a new benchmark sample into the genome's score as an exponential
        moving average: ``alpha*new + (1-alpha)*old``.

        Agent-backed benchmarks (code_rsi) are nondeterministic — a genome scored
        0.76 at acceptance and 0.0 on re-evaluation in a live run — so a raw
        overwrite makes fitness a lottery over the LAST sample. The EMA damps
        that noise while still weighting recent behavior highest. Two rules:
        the first real sample stands alone (nothing to blend), and a STUB sample
        (transient gateway/agent failure — SPEC-202: noise, not evidence) never
        overwrites or dilutes real signal; it only stands in when there is no
        real score yet.
        """
        prior = genome.eval_scores.get(benchmark)
        if stub and prior is not None:
            return
        if prior is None:
            genome.eval_scores[benchmark] = score
        else:
            genome.eval_scores[benchmark] = round(alpha * score + (1 - alpha) * prior, 4)
        samples: dict[str, int] = genome.harness_params.setdefault("eval_samples", {})
        samples[benchmark] = samples.get(benchmark, 0) + 1
        # Full sample history per benchmark — the raw material for the
        # uncertainty bound (sample std) in the #854 governed-promotion policy.
        history: list[float] = genome.harness_params.setdefault(HISTORY_KEY, {}).setdefault(
            benchmark, []
        )
        history.append(score)

    def _stamp_evidence(self, genome: PipelineGenome, cfg: EvolutionConfig) -> None:
        """Stamp freshly-folded evidence with the objective it was measured
        under and the cycle that measured it (#854 evidence currency)."""
        genome.harness_params[OBJECTIVE_VERSION_KEY] = objective_version(cfg.target_benchmarks)
        genome.harness_params[EVIDENCE_CYCLE_KEY] = self._cycle_count

    async def _eval_and_fold(
        self,
        genome: PipelineGenome,
        cfg: EvolutionConfig,
        llm_call: Any,
    ) -> list[Any]:
        """Evaluate one genome across the config's benchmarks, EMA-folding each
        result into its evidence (shared by first-eval, reconfirmation, and
        the retrodiction-prefiltered eval path, which replays the returned
        results into the trace ledger)."""
        results = await self.harness.evaluate_genome(genome, cfg.target_benchmarks, llm_call)
        for r in results:
            self._fold_score(
                genome,
                r.benchmark,
                r.score,
                bool(r.metadata.get("stub")),
                cfg.eval_ema_alpha,
            )
            # Fold the score's verification provenance alongside it
            # (#384): champion selection must be able to name the
            # evidence behind every number in ``eval_scores``. A result
            # without an evidence record is recorded as "unverified"
            # rather than silently dropped — the absence itself is the
            # provenance. Shared by first-eval and reconfirmation, so a
            # fresh #854 sample refreshes the evidence it was measured
            # with instead of leaving stale provenance behind.
            genome.eval_evidence[r.benchmark] = evidence_method(r)
            genome.harness_params["total_cost_usd"] = (
                genome.harness_params.get("total_cost_usd", 0.0) + r.cost_usd
            )
            genome.harness_params["avg_latency_seconds"] = (
                genome.harness_params.get("avg_latency_seconds", 0.0) + r.duration_seconds
            ) / max(len(genome.eval_scores), 1)
            # M4-A8: credit the producing operator for this verified result.
            # Append-only on the ledger side; the candidate's own history
            # (origin, lineage) is never rewritten by it. Shared by first
            # evals and #854 reconfirmations alike — every verified sample is
            # evidence about the producer that built the candidate.
            if cfg.producer_attribution:
                self.ledger.credit(
                    genome,
                    r.benchmark,
                    r.score,
                    context=self._eval_context(cfg),
                    stub=bool(r.metadata.get("stub")),
                )
        self._stamp_evidence(genome, cfg)
        genome.updated_at = datetime.now(UTC).isoformat()
        self._publish_evidence(genome, results, cfg)
        return results

    def _decide_batch(
        self,
        batch: list[PipelineGenome],
        config: EvolutionConfig,
        population: PopulationStore,
    ) -> dict[str, PrefilterDecision]:
        """Run the retrodiction prefilter over the eval batch, recording each
        decision (with trace-id evidence) on the genome."""
        decisions: dict[str, PrefilterDecision] = {}
        prefilter = self._prefilter
        if prefilter is None:
            return decisions
        for genome in batch:
            decision = prefilter.decide(genome, config.target_benchmarks)
            decisions[genome.id] = decision
            genome.harness_params["retrodiction"] = decision.summary()
            population.add(genome)
        return decisions

    async def _evaluate_one(
        self,
        genome: PipelineGenome,
        population: PopulationStore,
        config: EvolutionConfig,
        llm_call: Any,
        prefilter: RetrodictionPrefilter | None,
        decision: PrefilterDecision | None,
    ) -> None:
        results = await self._eval_and_fold(genome, config, llm_call)
        population.add(genome)
        if prefilter is not None:
            # Real results become replayable evidence for later cycles (stub
            # results are refused inside record()).
            if results:
                self._ledger.record(genome, results, cycle_index=self._cycle_count)
            if decision is not None and decision.verdict != "allow":
                # The filter tried to reject (shadow) or park (deprioritize)
                # this candidate, yet it was fully evaluated: reconcile the
                # outcome so the false-negative rate is measured against
                # candidates that later succeed, not assumed away.
                prefilter.observe_outcome(decision, passes_hard_gate(genome), genome_id=genome.id)

    async def _evaluate_unevaluated(
        self,
        population: PopulationStore,
        config: EvolutionConfig,
        llm_call: Any = None,
    ) -> None:
        all_genomes = population.list_all()
        unevaluated = [g for g in all_genomes if g.fitness_score is None or not g.eval_scores]
        batch = unevaluated[: config.eval_batch_size]

        # M4-A5 retrodiction prefilter: replay each proposed candidate against
        # prior cycle traces BEFORE spending harness executions. Decisions are
        # recorded on the genome (harness_params["retrodiction"]) with the
        # trace ids and reason codes that caused them. Novel work runs first,
        # low-information repeats are deprioritized to the back of the batch,
        # and known-total-failure repeats are skipped in enforce mode. A
        # candidate with no/partial evidence is never filtered, and nothing
        # here touches promotion: winners still require the real evaluator
        # path plus the human approval gate (promote_audited).
        decisions = self._decide_batch(batch, config, population)
        prefilter = self._prefilter

        def _triage_rank(genome: PipelineGenome) -> int:
            decision = decisions.get(genome.id)
            if decision is not None and prefilter is not None and prefilter.deprioritizes(decision):
                return 1
            return 0

        # Stable sort: novel candidates keep their original order and run
        # before deprioritized repeats.
        for genome in sorted(batch, key=_triage_rank):
            decision = decisions.get(genome.id)
            if decision is not None and prefilter is not None and prefilter.would_filter(decision):
                # Enforce-rejected: an exact repeat of a payload whose recorded
                # evidence already fails the hard gate on every requested
                # benchmark. Its prior traces stay in the ledger; the skipped
                # rerun is the measured saving, not a new evaluation result.
                continue
            await self._evaluate_one(genome, population, config, llm_call, prefilter, decision)

        prefilter = self._prefilter
        if prefilter is not None and prefilter.stats.candidates_seen:
            logger.info("retrodiction_prefilter stats: %s", self.prefilter_stats)

    async def _reconfirm_candidates(
        self,
        population: PopulationStore,
        config: EvolutionConfig,
        llm_call: Any = None,
    ) -> None:
        """Take fresh independent samples of already-evaluated genomes (#854).

        Priority: genomes still pending fresh confirmation after a best-of-N
        acceptance (the winner's-curse guard needs post-acceptance evidence),
        then the fewest-sampled, then the stalest evidence. This is the
        production step that makes repeated evaluation/EMA actually run
        through the cycle instead of leaving every genome with one permanent
        lucky (or unlucky) sample.
        """
        if config.reconfirm_per_cycle <= 0:
            return
        candidates = [g for g in population.list_all() if g.eval_scores]
        if not candidates:
            return

        def _priority(g: PipelineGenome) -> tuple[int, int, int]:
            params = g.harness_params
            samples: dict[str, int] = params.get(SAMPLES_KEY, {})
            pending: dict[str, Any] | None = params.get(BEST_OF_N_KEY)
            confirmed = 1 if pending is None else 0
            min_samples = min(samples.values()) if samples else 0
            evidence_cycle = int(params.get(EVIDENCE_CYCLE_KEY, -1))
            return (confirmed, min_samples, evidence_cycle)

        candidates.sort(key=_priority)
        for genome in candidates[: config.reconfirm_per_cycle]:
            await self._eval_and_fold(genome, config, llm_call)
            population.add(genome)

    def _publish_evidence(
        self,
        genome: PipelineGenome,
        results: list[EvalResult],
        config: EvolutionConfig,
    ) -> None:
        """Publish this evaluation's evidence manifest, when a target is configured.

        The manifest is the falsifiable artifact behind the run's numbers:
        which benchmark produced which score over how many samples, the
        metered cost/security tax/RHAE block, the verdict-conformance report
        that shows the pass/fail rule was host-owned, and the ordered public
        trace of what the run did. It is verified before it is written, and
        refused rather than published when it does not verify.

        One directory per run (``<evidence_dir>/<run_id>/manifest.json``) so a
        later run cannot overwrite an earlier run's evidence.
        """
        if not config.evidence_dir:
            return
        if not results:
            # No benchmark produced a result, so there is no run to publish
            # evidence about. Nothing is written rather than an empty
            # manifest that would look like a run.
            logger.warning(
                "evolve_cycle_evidence: no results to publish evidence for "
                "(genome %s) — nothing written",
                genome.id,
            )
            return
        # One evaluation, one identity: first eval and #854 reconfirmation
        # within the same cycle would otherwise publish under the same run
        # id and the atomic replace would silently discard the first
        # sample's manifest while fitness retained both samples.
        self._evaluation_seq += 1
        run_id = f"{genome.id}-cycle-{self._cycle_count}-eval-{self._evaluation_seq}"
        manifest = build_evidence_manifest(
            run_id=run_id,
            results=results,
            verdict_conformance=self.harness.verdict_conformance(),
        )
        publish_evidence_manifest(manifest, Path(config.evidence_dir) / run_id)

    async def _run_tournament_battles(
        self,
        population: PopulationStore,
        config: EvolutionConfig,
    ) -> None:
        all_genomes = population.list_all()
        if len(all_genomes) < 2:
            return

        scored = [g for g in all_genomes if g.eval_scores]
        if len(scored) < 2:
            return

        pairs_to_battle: list[tuple[PipelineGenome, PipelineGenome]] = []
        shuffled = list(scored)
        # Tournament pairing only — not a cryptographic use of randomness.
        random.shuffle(shuffled)  # DevSkim: ignore DS148264 until 2027-12-31
        for i in range(0, len(shuffled) - 1, 2):
            pairs_to_battle.append((shuffled[i], shuffled[i + 1]))

        for a, b in pairs_to_battle:
            common_benchmarks = set(a.eval_scores.keys()) & set(b.eval_scores.keys())
            for bench in common_benchmarks:
                self.tournament.record_battle(
                    benchmark=bench,
                    genome_a_id=a.id,
                    genome_b_id=b.id,
                    score_a=a.eval_scores[bench],
                    score_b=b.eval_scores[bench],
                )

        for g in scored:
            battles = self.tournament.get_total_battles(g.id)
            # Record Elo only WITH battle evidence (#853): writing the 1200
            # default for a never-battled genome used to hand every genome a
            # 0.5-strength Elo bonus for existing. No battles → no Elo evidence
            # → fitness scores the term pessimistically (missing credit).
            # The else-branch matters too: crossover/mutation deepcopy the
            # parent's harness_params, so without it a newly bred genome
            # inherits the parent's avg_elo/elo_battles and collects the
            # parent's Elo bonus without ever battling.
            if battles > 0:
                g.harness_params["avg_elo"] = self.tournament.get_avg_elo(g.id)
                g.harness_params["elo_battles"] = battles
            else:
                g.harness_params.pop("avg_elo", None)
                g.harness_params.pop("elo_battles", None)

    def _check_fitness_recomputability(self, genome_id: str, components: FitnessComponents) -> None:
        """Enforce cross-cycle recomputability from the recorded evidence (#853).

        Records the components' provenance fields (capability, objective
        version, evidence hash, missing-evidence names, component roles) and,
        when a previous record exists, refuses a score that moved under an
        unchanged hash + version — a material gain with no recorded reason is
        a broken ruler, not a better candidate.
        """
        previous = self.fitness_evidence.get(genome_id)
        self.fitness_evidence[genome_id] = FitnessEvidenceRecord(
            genome_id=genome_id,
            total=components.total,
            capability_score=components.capability_score,
            objective_version=components.objective_version,
            evidence_hash=components.evidence_hash,
            missing_evidence=tuple(components.missing_evidence),
            component_roles=dict(components.component_roles),
        )
        if previous is None:
            return
        unchanged = (
            previous.evidence_hash == components.evidence_hash
            and previous.objective_version == components.objective_version
        )
        if unchanged and previous.total != components.total:
            raise FitnessEvidenceDriftError(
                f"genome {genome_id}: fitness moved {previous.total!r} -> "
                f"{components.total!r} although evidence_hash and "
                f"objective_version are unchanged ({components.objective_version}) — "
                "identical evidence must recompute identically (#853)"
            )

    def _compute_all_fitness(self, population: PopulationStore) -> list[PipelineGenome]:
        all_genomes = population.list_all()
        components_by_id: dict[str, FitnessComponents] = {}
        for g in all_genomes:
            # Score under the campaign objective — identical ruler for every
            # candidate and every cycle (#853).
            components = compute_fitness(g, all_genomes, self.objective)
            self._check_fitness_recomputability(g.id, components)
            g.fitness_score = components.total
            g.updated_at = datetime.now(UTC).isoformat()
            population.add(g)
            components_by_id[g.id] = components
        # The measured evidence this cycle just produced, kept for the
        # multi-objective selection step (pareto/QD modes read the components'
        # measured terms, not the scalarized total).
        self._last_components = components_by_id
        return population.list_all()

    # --- Multi-objective selection (epic #911 slice E) ----------------------

    def _pareto_tournament_select(self, member_ids: list[str], tournament_size: int) -> str | None:
        """Draw one parent by tournament over the measured Pareto ranking.

        Mirrors ``EloTournament.tournament_select``'s shape (sample k, keep the
        best) with the multi-objective key: lower front rank wins, then higher
        crowding distance (spread along the front, NSGA-II), then higher
        novelty (QD tie-breaker; empty in pareto mode), then id — the id term
        makes identical candidate sets resolve identically instead of by
        sampling order. Unranked members (never evaluated, or gated out)
        rank worst and cannot win against any measured, gate-passing member —
        the pessimistic-evidence rule at the parent seam.
        """
        if not member_ids:
            return None
        candidates = random.sample(member_ids, min(tournament_size, len(member_ids)))
        return max(
            candidates,
            key=lambda gid: (
                -self._pareto_rank.get(gid, len(member_ids)),
                self._pareto_crowding.get(gid, 0.0),
                self._novelty_by_id.get(gid, 0.0),
                gid,
            ),
        )

    def _measured_vectors(
        self, genome_map: dict[str, PipelineGenome]
    ) -> dict[str, ObjectiveVector]:
        """Measured objective vectors for this cycle's eligible candidates.

        Eligible = evaluated (non-empty benchmark evidence) AND gate-passing.
        Both exclusions are constraint semantics, not scoring: a gated-out
        genome is disqualified under any weighting (#853), and a never-
        evaluated genome has no measured evidence to trade — absence of
        evidence cannot occupy front volume.
        """
        measured: dict[str, ObjectiveVector] = {}
        for gid, components in self._last_components.items():
            genome = genome_map.get(gid)
            if genome is None or not genome.eval_scores or not components.passed_hard_gate:
                continue
            measured[gid] = objective_vector_for(components, self.objective.missing_evidence_credit)
        return measured

    def _stamp_front_rankings(
        self,
        genome_map: dict[str, PipelineGenome],
        population: PopulationStore,
        measured: dict[str, ObjectiveVector],
        ids: list[str],
        rank_by_index: dict[int, int],
        crowding_by_index: dict[int, float],
    ) -> None:
        """Stamp pareto rank/crowding onto measured genomes; clear the stamps
        from everything else.

        Bred children deepcopy their parents' harness_params, so an inherited
        stamp would describe the parent, not the child (the same reason
        _run_tournament_battles pops inherited avg_elo). A stamp exists only
        for genomes this cycle actually measured.
        """
        for i, gid in enumerate(ids):
            self._pareto_rank[gid] = rank_by_index[i]
            self._pareto_crowding[gid] = crowding_by_index.get(i, 0.0)
            genome = genome_map[gid]
            genome.harness_params["pareto_rank"] = rank_by_index[i]
            genome.harness_params["pareto_crowding"] = round(crowding_by_index.get(i, 0.0), 6)
            if math.isinf(crowding_by_index.get(i, 0.0)):
                genome.harness_params["pareto_crowding"] = "inf"
            population.add(genome)
        for gid, genome in genome_map.items():
            if gid in measured:
                continue
            for key in ("pareto_rank", "pareto_crowding", "novelty"):
                genome.harness_params.pop(key, None)

    def _qd_signals(
        self,
        genome_map: dict[str, PipelineGenome],
        ids: list[str],
        cfg: EvolutionConfig,
    ) -> dict[str, str]:
        """Quality-diversity signals for the measured set: novelty against the
        campaign's behavior record plus the current population, and the
        MAP-Elites grid. Novelty is computed for every measured candidate
        BEFORE any descriptor is recorded, so a candidate is never scored
        against its own entry; the grid keeps one measured-quality elite per
        behavior cell. Returns the elite map (cell "i,j" -> genome id)."""
        for dim in cfg.qd_behavior_dims:
            if not 0 <= dim <= 10:
                raise ValueError(
                    f"qd_behavior_dims indices must be trait-vector dims 0..10, got {dim}"
                )
        if (
            self._map_elites is None
            or self._qd_grid_dims != cfg.qd_behavior_dims
            or self._qd_grid_bins != cfg.qd_bins
        ):
            self._map_elites = MAPElitesGrid(cfg.qd_behavior_dims, cfg.qd_bins)
            self._qd_grid_dims = cfg.qd_behavior_dims
            self._qd_grid_bins = cfg.qd_bins
        descriptors = {gid: behavior_descriptor(genome_map[gid]) for gid in ids}
        for gid in ids:
            novelty = self._novelty_archive.novelty(gid, descriptors[gid], descriptors)
            self._novelty_by_id[gid] = novelty
            genome_map[gid].harness_params["novelty"] = round(novelty, 6)
        for gid in ids:
            self._novelty_archive.record(gid, descriptors[gid])
            self._map_elites.record(
                gid,
                descriptors[gid],
                self._last_components[gid].capability_score,
            )
        return {
            f"{cell[0]},{cell[1]}": elite[0]
            for cell, elite in sorted(self._map_elites.elites().items())
        }

    def _matched_budget_comparison(
        self,
        measured: dict[str, ObjectiveVector],
        ids: list[str],
        cfg: EvolutionConfig,
    ) -> tuple[int, list[str], float | None, float | None, float | None, float | None]:
        """Matched-budget survivor comparison: both policies keep the same
        count from the identical evidence set (selection consumes no
        evaluations, so equal budgets mean the identical measurement set), so
        any front divergence is attributable to the selection policy alone.

        Returns (survivor_count, pareto_keep, hv_pareto, hv_scalarized,
        epsilon(pareto, scalarized), epsilon(scalarized, pareto)); the
        hypervolumes/ε are None below 2 measured candidates — a one-point
        front has no divergence to quantify.
        """
        survivor_count = max(1, int(len(ids) * (1 - cfg.cull_pct)))
        pareto_keep = sorted(
            ids,
            key=lambda gid: (
                self._pareto_rank[gid],
                -self._pareto_crowding[gid],
                gid,
            ),
        )[:survivor_count]
        scalarized_keep = sorted(
            ids,
            key=lambda gid: (-self._last_components[gid].total, gid),
        )[:survivor_count]

        hv_pareto: float | None = None
        hv_scalar: float | None = None
        eps_ps: float | None = None
        eps_sp: float | None = None
        if len(ids) >= 2:
            pareto_tuples = [measured[g].as_tuple() for g in pareto_keep]
            scalar_tuples = [measured[g].as_tuple() for g in scalarized_keep]
            origin = (0.0, 0.0, 0.0)
            hv_pareto = hypervolume(pareto_tuples, origin)
            hv_scalar = hypervolume(scalar_tuples, origin)
            eps_ps = epsilon_indicator(pareto_tuples, scalar_tuples)
            eps_sp = epsilon_indicator(scalar_tuples, pareto_tuples)
        return survivor_count, pareto_keep, hv_pareto, hv_scalar, eps_ps, eps_sp

    @staticmethod
    def _front_rankings(
        vectors: list[ObjectiveVector],
    ) -> tuple[list[list[int]], dict[int, int], dict[int, float]]:
        """Non-dominated fronts over the measured vectors, plus the per-index
        rank and crowding-distance maps that the genome stamps and the
        survivor ordering read. Pure function of the vectors (deterministic)."""
        fronts = non_dominated_sort(vectors)
        rank_by_index = {idx: rank for rank, front in enumerate(fronts) for idx in front}
        crowding_by_index: dict[int, float] = {}
        for front in fronts:
            crowding_by_index.update(crowding_distance(vectors, front))
        return fronts, rank_by_index, crowding_by_index

    def _selection_bookkeeping(
        self, population: PopulationStore, cfg: EvolutionConfig
    ) -> SelectionReport | None:
        """Compute the cycle's multi-objective selection state and report.

        Populates the pareto/novelty rankings the breeding seam and survival
        protection read, stamps them onto genomes for observability, records
        behaviors into the campaign novelty archive (QD), and — when the mode
        is not ``scalarized`` — builds the per-cycle ``SelectionReport`` with
        the matched-budget comparison. Scalarized mode clears the rankings and
        returns None: that path's behavior must stay exactly as before this
        slice.
        """
        self._pareto_rank = {}
        self._pareto_crowding = {}
        self._novelty_by_id = {}
        if cfg.selection_mode == "scalarized":
            return None

        genome_map = {g.id: g for g in population.list_all()}
        measured = self._measured_vectors(genome_map)
        if not measured:
            # No eligible candidates this cycle (everything failed the hard
            # gate or no genome has evaluation evidence). There is no front to
            # sort, no rankings to stamp, and no protected set — fall through
            # to an unprotected cull so a bad first generation degrades
            # gracefully instead of aborting run_cycle with an IndexError.
            return None
        ids = sorted(measured)
        vectors = [measured[gid] for gid in ids]
        fronts, rank_by_index, crowding_by_index = self._front_rankings(vectors)
        front_ids = [ids[i] for i in fronts[0]]

        self._stamp_front_rankings(
            genome_map, population, measured, ids, rank_by_index, crowding_by_index
        )
        qd_elites = (
            self._qd_signals(genome_map, ids, cfg)
            if cfg.selection_mode == "quality_diversity"
            else {}
        )
        (
            survivor_count,
            pareto_keep,
            hv_pareto,
            hv_scalar,
            eps_ps,
            eps_sp,
        ) = self._matched_budget_comparison(measured, ids, cfg)

        report = SelectionReport(
            cycle_index=self._cycle_count,
            selection_mode=cfg.selection_mode,
            measured_count=len(ids),
            survivor_count=survivor_count,
            front_size=len(front_ids),
            front_ids=front_ids,
            protected_ids=pareto_keep,
            hv_pareto_set=hv_pareto,
            hv_scalarized_set=hv_scalar,
            epsilon_pareto_over_scalarized=eps_ps,
            epsilon_scalarized_over_pareto=eps_sp,
            novelty_pool_size=len(self._novelty_archive),
            qd_elites=qd_elites,
            front_table=render_front_table(
                ids, vectors, [rank_by_index[i] for i in range(len(ids))]
            ),
            front_scatter=render_front_scatter(ids, vectors),
        )
        self.selection_reports.append(report)
        # The report's production read path (mirrors the prefilter stats log):
        # every selection decision this cycle made, one structured line — this
        # is what an operator diffs between cycles, alongside the persisted
        # report objects on ``cycle.selection_reports``.
        logger.info(
            "evolve_selection: cycle=%s mode=%s measured=%s front=%s (%s) "
            "survivors=%s protected=%s novelty_pool=%s qd_elites=%s",
            report.cycle_index,
            report.selection_mode,
            report.measured_count,
            report.front_size,
            report.front_ids,
            report.survivor_count,
            report.protected_ids,
            report.novelty_pool_size,
            report.qd_elites,
        )
        logger.info(
            "evolve_selection_comparison: hv_pareto=%s hv_scalarized=%s "
            "epsilon(pareto,scalarized)=%s epsilon(scalarized,pareto)=%s",
            report.hv_pareto_set,
            report.hv_scalarized_set,
            report.epsilon_pareto_over_scalarized,
            report.epsilon_scalarized_over_pareto,
        )
        logger.debug(
            "evolve_selection_front:\n%s\n%s",
            report.front_table,
            report.front_scatter,
        )
        return report

    def _select_mutation_operators(self, config: EvolutionConfig) -> list[str] | None:
        """Draw the mutation-operator subset for one child when operator
        favoring is enabled: ledger-weighted (productive operators drawn more
        often), sequentially without replacement, with the exploration floor
        keeping every operator selectable (diversity preservation). None ⇒
        the legacy apply-everything path.
        """
        if not config.favor_productive_operators:
            return None
        context_key = self._eval_context(config).key()
        chosen: list[str] = []
        pool = list(MUTATION_OPERATOR_NAMES)
        k = min(config.mutation_operators_per_child, len(pool))
        while len(chosen) < k and pool:
            pick = self.ledger.select_operator(
                pool,
                context_key,
                kind=ProducerKind.MUTATION_OPERATOR,
                exploration_floor=config.producer_exploration_floor,
                repeated_regression_limit=config.producer_regression_limit,
                rng=random,
            )
            chosen.append(pick)
            pool = [name for name in pool if name != pick]
        return chosen

    def _spawn_island_child(
        self,
        pa: PipelineGenome | None,
        pb: PipelineGenome | None,
        config: EvolutionConfig,
        operators: Sequence[str] | None,
        origin_context: EvalContext | None,
        population: PopulationStore,
        island_pop: IslandPopulation,
        island_id: int,
    ) -> bool:
        """Crossover two parents and register the child on its island.

        Returns False when either parent is missing (tournament sampling can
        yield fewer distinct genomes than slots to fill); otherwise True.
        Shared by both breeding paths so attribution stamping, registration,
        and island placement cannot drift apart.
        """
        if pa is None or pb is None:
            return False
        child = crossover_and_mutate(
            pa,
            pb,
            config.mutation_rate,
            models=config.allowed_models or None,
            operators=operators,
            origin_context=origin_context,
        )
        # _register_child stamps the run's source objective and snapshots the
        # child into the candidate archive (M4-A6) before admission.
        self._register_child(population, child, objective=config.goal)
        # Use force_assign: mutation chains rewrite parent_a_id, so
        # assign() would fall back to round-robin and place the child
        # on the wrong island.
        island_pop.force_assign(child.id, island_id)
        return True

    def _breed_island_for_mode(
        self,
        island_pop: IslandPopulation,
        island_id: int,
        population: PopulationStore,
        config: EvolutionConfig,
        cap: int,
    ) -> None:
        """Dispatch island breeding by selection mode (epic #911 slice E).

        Multi-objective modes breed through the pareto/QD tournament when the
        island holds at least two measured candidates; otherwise — and always
        in the default scalarized mode — the legacy path runs unchanged.
        """
        if config.selection_mode == "scalarized":
            self._breed_island(island_pop, island_id, population, config, cap)
            return
        self._breed_island_multi_objective(island_pop, island_id, population, config, cap)

    def _breed_island_multi_objective(
        self,
        island_pop: IslandPopulation,
        island_id: int,
        population: PopulationStore,
        config: EvolutionConfig,
        cap: int,
    ) -> None:
        """Multi-objective parent draw (epic #911 slice E): tournament over the
        measured (quality, cost, latency) front ranking — rank, then crowding,
        then novelty (QD). With too few measured candidates for front selection
        pressure, the legacy Elo/fallback paths are the honest early-cycle
        behavior. Parents pair through the same crossover/mutation pipeline as
        every other path; nothing here promotes."""
        members = island_pop.get_members(island_id)
        ranked_members = [mid for mid in members if mid in self._pareto_rank]
        if len(ranked_members) < 2:
            self._breed_island(island_pop, island_id, population, config, cap)
            return
        needed = max(0, cap - len(members))
        if needed == 0:
            return
        genome_map = {g.id: g for g in population.list_all()}
        origin_context = self._eval_context(config) if config.producer_attribution else None
        operators = self._select_mutation_operators(config)
        self._spawn_pareto_children(
            ranked_members,
            needed,
            genome_map,
            config,
            operators,
            origin_context,
            population,
            island_pop,
            island_id,
        )

    def _spawn_pareto_children(
        self,
        ranked_members: list[str],
        needed: int,
        genome_map: dict[str, PipelineGenome],
        config: EvolutionConfig,
        operators: Sequence[str] | None,
        origin_context: EvalContext | None,
        population: PopulationStore,
        island_pop: IslandPopulation,
        island_id: int,
    ) -> None:
        """Multi-objective parent draw (epic #911 slice E): tournament over the
        measured (quality, cost, latency) front ranking — rank, then crowding,
        then novelty (QD). Parents pair through the same crossover/mutation
        pipeline as every other path; nothing here promotes."""
        parent_ids: list[str] = []
        for _ in range(needed * 2):
            selected = self._pareto_tournament_select(ranked_members, config.tournament_size)
            if selected:
                parent_ids.append(selected)
        for i in range(0, min(needed, len(parent_ids) - 1), 2):
            a = genome_map.get(parent_ids[i])
            b = genome_map.get(parent_ids[i + 1] if i + 1 < len(parent_ids) else parent_ids[0])
            self._spawn_island_child(
                a, b, config, operators, origin_context, population, island_pop, island_id
            )

    def _breed_island(
        self,
        island_pop: IslandPopulation,
        island_id: int,
        population: PopulationStore,
        config: EvolutionConfig,
        cap: int,
    ) -> None:
        """Breed within a single island until it reaches `cap` members."""
        members = island_pop.get_members(island_id)
        needed = max(0, cap - len(members))
        if needed == 0:
            return

        genome_map = {g.id: g for g in population.list_all()}
        origin_context = self._eval_context(config) if config.producer_attribution else None
        operators = self._select_mutation_operators(config)

        if self.tournament.get_stats()["total_genomes_rated"] >= 2:
            parent_ids: list[str] = []
            for _ in range(needed * 2):
                selected = self.tournament.tournament_select(
                    members, tournament_size=config.tournament_size
                )
                if selected:
                    parent_ids.append(selected)
            for i in range(0, min(needed, len(parent_ids) - 1), 2):
                a = genome_map.get(parent_ids[i])
                b = genome_map.get(parent_ids[i + 1] if i + 1 < len(parent_ids) else parent_ids[0])
                self._spawn_island_child(
                    a, b, config, operators, origin_context, population, island_pop, island_id
                )
        else:
            island_scored = [
                g
                for mid in members
                if (g := genome_map.get(mid)) is not None and g.fitness_score is not None
            ]
            island_scored.sort(key=lambda g: g.fitness_score or 0.0, reverse=True)
            pool_size = max(2, int(config.population_size * config.breed_pct))
            breeding_pool = island_scored[:pool_size]
            for _ in range(needed):
                pa: PipelineGenome | None
                pb: PipelineGenome | None
                if len(breeding_pool) >= 2:
                    pa, pb = random.sample(breeding_pool, 2)
                else:
                    pa = breeding_pool[0] if breeding_pool else None
                    pb = None
                self._spawn_island_child(
                    pa, pb, config, operators, origin_context, population, island_pop, island_id
                )

    async def _hyper_mutate_one(
        self,
        genome: PipelineGenome,
        population: PopulationStore,
        config: EvolutionConfig,
        llm_call: Any,
        all_genomes: list[PipelineGenome],
    ) -> None:
        """Guided slot mutation for one typed-fixer genome (propose→verify; an
        accepted challenger joins as a child). Keeps a bounded proposal history in
        harness_params so future rounds see the OPRO-style trajectory."""
        window = config.reflect_history_window
        stored: list[tuple[str, float]] = genome.harness_params.get("hyper_history", [])
        outcome = await hyper_mutate(
            genome,
            self.harness,
            llm_call,
            benchmarks=config.target_benchmarks,
            num_candidates=config.self_improve_candidates,
            accept_margin=config.self_improve_accept_margin,
            lineage=slot_lineage(genome, all_genomes),
            goal=config.goal,
            preferences=config.user_preferences,
            history=[(exc, sc) for exc, sc in stored][-window:] if window > 0 else [],
            prefilter=self._prefilter,
        )
        if outcome is None:
            return
        self._credit_verified_outcome(
            outcome,
            config,
            producer_name="hyper_mutator",
            kind=ProducerKind.SEARCH_OPERATOR,
        )
        if outcome.accepted and outcome.challenger is not None:
            # Winner's-curse provenance (#854): this challenger was selected as
            # the max of N siblings — exactly the genome most likely to be a
            # lucky sample. It stays promotion-ineligible (best-of-N guard in
            # promotion.selection_eligibility) until it gathers fresh samples
            # beyond the round that selected it.
            outcome.challenger.harness_params[BEST_OF_N_KEY] = {
                "benchmark": outcome.benchmark,
                "claimed_score": outcome.best_candidate_score,
                "candidates": outcome.candidate_count,
                "samples_at_acceptance": dict(
                    outcome.challenger.harness_params.get(SAMPLES_KEY, {})
                ),
            }
            self._register_child(population, outcome.challenger, objective=config.goal)
        if window > 0 and outcome.best_candidate_slots and outcome.best_candidate_score is not None:
            import json as _json

            entry: tuple[str, float] = (
                _json.dumps(outcome.best_candidate_slots)[:160],
                outcome.best_candidate_score,
            )
            updated = [*stored, entry][-window:]
            genome.harness_params["hyper_history"] = updated
            if outcome.accepted and outcome.challenger is not None:
                outcome.challenger.harness_params["hyper_history"] = updated
        genome.harness_params["last_hyper_mutation"] = outcome.summary()
        genome.updated_at = datetime.now(UTC).isoformat()
        population.add(genome)

    def _credit_verified_outcome(
        self,
        outcome: Any,
        config: EvolutionConfig,
        *,
        producer_name: str,
        kind: ProducerKind,
    ) -> None:
        """M4-A8: credit a propose-then-verify outcome (reflect/hyper-mutator)
        to its producing operator. An accepted challenger earns improvement
        credit; a verified-but-rejected best proposal retains its negative or
        neutral credit, so repeated failed proposals demote the operator just
        like persisted regressions do."""
        if not config.producer_attribution or outcome is None:
            return
        if outcome.best_candidate_score is None:
            return
        context = self._eval_context(config)
        if outcome.accepted and outcome.challenger is not None:
            self.ledger.credit(
                outcome.challenger,
                outcome.benchmark,
                outcome.best_candidate_score,
                context=context,
                accepted=True,
            )
        elif not outcome.accepted and outcome.challenger_id is None:
            self.ledger.credit_rejected_proposal(
                producer_identity(producer_name, kind),
                context,
                outcome.benchmark,
                outcome.baseline_score,
                outcome.best_candidate_score,
            )

    async def _self_improve_top(
        self,
        population: PopulationStore,
        config: EvolutionConfig,
        llm_call: Any = None,
    ) -> None:
        if not config.self_improve or llm_call is None:
            return

        all_genomes = population.list_all()
        scored = [g for g in all_genomes if g.fitness_score is not None and g.fitness_score > 0]
        if not scored:
            return

        scored.sort(key=lambda g: g.fitness_score or 0.0, reverse=True)
        top = scored[: config.self_improve_top_n]

        for genome in top:
            # Typed-fixer genomes route through the hyper-mutator (see the
            # hyper_mutate config comment): free-text reflection would rewrite a
            # system_prompt that genome_to_competitor ignores for these genomes.
            node = entry_node(genome)
            if config.hyper_mutate and node is not None and node.fixer is not None:
                await self._hyper_mutate_one(genome, population, config, llm_call, all_genomes)
                continue

            from .types import EvalResult

            eval_results = [EvalResult(benchmark=k, score=v) for k, v in genome.eval_scores.items()]
            signal = extract_signal(genome, eval_results)

            window = config.reflect_history_window
            # History entries are (benchmark, excerpt, score); filter to the genome's
            # current weakest benchmark so OPRO trajectory stays coherent across cycles
            # where the target benchmark shifts (benchmark-specific, SPEC-070226-83bd).
            stored_history: list[tuple[str, str, float]] = genome.harness_params.get(
                "reflection_history", []
            )
            target_set = set(config.target_benchmarks)
            relevant = {b: s for b, s in genome.eval_scores.items() if b in target_set}
            expected_bench = min(relevant, key=lambda b: relevant[b]) if relevant else None
            if window > 0 and expected_bench is not None:
                bench_entries = [
                    (exc, sc) for bm, exc, sc in stored_history if bm == expected_bench
                ]
                prompt_history = bench_entries[-window:]
            else:
                prompt_history = []

            # Propose-then-verify (GEPA-style): the parent is never mutated in
            # place; an accepted challenger joins the pool as its child.
            # The prefilter triages proposed challengers against prior traces
            # before their verification evals (frontier-call spend).
            outcome = await reflective_improve(
                genome,
                self.harness,
                llm_call,
                benchmarks=config.target_benchmarks,
                num_candidates=config.self_improve_candidates,
                accept_margin=config.self_improve_accept_margin,
                prompt_history=prompt_history,
                node_attribution=config.node_attribution,
                prefilter=self._prefilter,
            )
            self._credit_verified_outcome(
                outcome,
                config,
                producer_name="reflective_improve",
                kind=ProducerKind.PROMPT_OPERATOR,
            )
            if outcome is not None and outcome.accepted and outcome.challenger is not None:
                # Winner's-curse provenance (#854) — same guard as the
                # hyper-mutator path above.
                outcome.challenger.harness_params[BEST_OF_N_KEY] = {
                    "benchmark": outcome.benchmark,
                    "claimed_score": outcome.best_candidate_score,
                    "candidates": outcome.candidate_count,
                    "samples_at_acceptance": dict(
                        outcome.challenger.harness_params.get(SAMPLES_KEY, {})
                    ),
                }
                self._register_child(population, outcome.challenger, objective=config.goal)

            # Persist new (benchmark, excerpt, score) entry so future cycles have a
            # coherent per-benchmark trajectory (window=0 disables persistence entirely).
            if (
                window > 0
                and outcome is not None
                and outcome.best_candidate_prompt_excerpt is not None
                and outcome.best_candidate_score is not None
            ):
                new_entry: tuple[str, str, float] = (
                    outcome.benchmark,
                    outcome.best_candidate_prompt_excerpt,
                    outcome.best_candidate_score,
                )
                updated_history = [*stored_history, new_entry][-window:]
                genome.harness_params["reflection_history"] = updated_history
                # Propagate to accepted challenger so its next cycle sees the trajectory.
                if outcome.accepted and outcome.challenger is not None:
                    outcome.challenger.harness_params["reflection_history"] = updated_history

            topo_signal = await optimize_topology(genome, signal, llm_call)
            genome.harness_params["last_optimization"] = {
                "signal": signal,
                "reflection": outcome.summary() if outcome is not None else None,
                "topology_suggestion": topo_signal,
                "timestamp": datetime.now(UTC).isoformat(),
            }

            genome.updated_at = datetime.now(UTC).isoformat()
            population.add(genome)

    def _prefilter_for_mode(self, cfg: EvolutionConfig) -> RetrodictionPrefilter | None:
        """Rebuild the M4-A5 prefilter per cycle from config.

        The trace ledger persists across cycles on this EvolutionCycle
        instance; only the mode wrapper is recreated.
        """
        if cfg.retrodiction == "off":
            return None
        if cfg.retrodiction == "shadow":
            return RetrodictionPrefilter(self._ledger, PrefilterConfig(mode="shadow"))
        return RetrodictionPrefilter(self._ledger, PrefilterConfig(mode="enforce"))

    async def run_cycle(
        self,
        population: PopulationStore,
        llm_call: Any = None,
        config: EvolutionConfig | None = None,
    ) -> PopulationStore:
        cfg = config or EvolutionConfig()

        # M4-A5: rebuild the prefilter per cycle from config; the trace ledger
        # persists across cycles on this EvolutionCycle instance.
        self._prefilter = self._prefilter_for_mode(cfg)

        if self.harness.fidelity != "real":
            logger.warning(
                "evolve_cycle_fidelity: this run's fitness signal is '%s' — "
                "heuristic/lite scoring against handcrafted samples, not the "
                "official benchmarks. See SPEC-202.",
                self.harness.fidelity,
            )

        await self._evaluate_unevaluated(population, cfg, llm_call)

        # Fresh independent samples for already-evaluated genomes: this is what
        # turns the EMA estimator and the promotion policy's independent-
        # evidence floor into behavior the real cycle actually exercises (#854).
        await self._reconfirm_candidates(population, cfg, llm_call)

        await self._run_tournament_battles(population, cfg)

        self._compute_all_fitness(population)

        # Multi-objective selection bookkeeping (epic #911 slice E): pareto/
        # QD modes compute fronts, stamp rankings, build the selection report
        # (with the matched-budget comparison) and return the survivor
        # protection set; scalarized mode returns None and changes nothing.
        selection_report = self._selection_bookkeeping(population, cfg)

        population.cull_bottom(
            cfg.cull_pct,
            archive=self.archive,
            protect=set(selection_report.protected_ids) if selection_report else None,
        )

        # Initialize or reset island population when island_count changes.
        if self._island_pop is None or self._island_pop.island_count != cfg.island_count:
            self._island_pop = IslandPopulation(cfg.island_count)
        island_pop = self._island_pop

        # Assign all current genomes to islands (idempotent for known genomes).
        for genome in population.list_all():
            island_pop.assign(genome)

        # Per-island breeding: each island fills to its size cap independently.
        # With island_count=1, island 0 == the full population → identical to
        # the pre-island single-pool behavior (regression guard, SPEC-070226-5ce3).
        island_size_cap = max(1, cfg.population_size // cfg.island_count)
        for iid in island_pop.all_islands():
            self._breed_island_for_mode(island_pop, iid, population, cfg, island_size_cap)

        # Assign any children produced by self-improve to their parent's island.
        await self._self_improve_top(population, cfg, llm_call)
        for genome in population.list_all():
            island_pop.assign(genome)

        # Migration: share the best genome from each island to all others.
        self._cycle_count += 1
        if self._cycle_count % cfg.migration_interval == 0:
            migrate_islands(island_pop, population)

        return population
