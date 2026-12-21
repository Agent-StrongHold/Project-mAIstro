"""Canonical Graph/Run execution adapter for the Evolve product path (#51).

Evolve keeps ownership of population, genome, fitness, lineage and tournament
state. This module maps one evolution cycle to one canonical Run, each genome
evaluation to a NodeRun, each actual tournament pair to a NodeRun, and cycle
finalization to a NodeRun. The public durable Graph entry point supplies the
physical Attempt layer beneath every NodeRun.

The standalone ``EvolutionCycle.run_cycle`` API remains a library surface. The
Conductor no longer calls it directly because that would make the Evolve loop a
second execution lifecycle alongside Run/NodeRun/Attempt.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import random
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from copy import deepcopy
from itertools import pairwise
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from maistro.graph.definitions import Edge, Graph, Node
from maistro.graph.durable_runs import (
    DurableRunRecord,
    NodeResolver,
    recover_queued_graph_runs,
    resume_due_graph_runs,
    run_durable_graph,
)
from maistro.graph.nodes.base import BaseNode, NodeContext
from maistro.runs.model import TERMINAL_RUN_STATUSES, Run, RunStatus
from services.evolve_domain_store import EvolveDomainPublication, EvolveDomainSnapshot
from services.pack_search import (
    PACK_EFFECT_EVALUATION,
    PACK_EFFECT_PROMOTION,
    PACK_EFFECT_PROPOSE,
    PACK_SNAPSHOT_KIND_ADMISSION,
    PACK_SNAPSHOT_KIND_COMMITTED,
    BudgetEntry,
    PackTrial,
    PromotionTier,
    build_promotion_requests,
    build_proposed_trials,
    build_trial_evidence,
    content_digest,
)
from services.scan_continuations import scan_continuation

logger = logging.getLogger(__name__)

_ADMISSION_SOURCE = "evolve"
_EVALUATE_KIND = "evolve.evaluate_genome"
_PAIR_KIND = "evolve.plan_tournament_pairs"
_BATTLE_KIND = "evolve.tournament_pair"
_FINALIZE_KIND = "evolve.finalize_cycle"

# Evidence-gated pack search node kinds (#2829). One cycle is still one
# canonical Run; the tournament's evaluate/pair/battle/finalize work becomes
# propose/evaluate/promote over pack trials.
_PACK_PROPOSE_KIND = "evolve.pack.propose"
_PACK_EVALUATE_KIND = "evolve.pack.evaluate"
_PACK_PROMOTE_KIND = "evolve.pack.promote"

#: The search mode the Evolution cadence runs (ADR-088 retirement path).
#: ``tournament`` is the quarantined Elo search (default while the pack
#: contract closeout is pending, retirement date
#: ``services.pack_search.TOURNAMENT_RETIREMENT_DATE``); ``pack`` is the
#: evidence-gated pack search that replaces it. Unknown values fail closed.
_TOURNAMENT_SEARCH_MODE = "tournament"
_PACK_SEARCH_MODE = "pack"
_EVOLVE_SEARCH_MODE_ENV = "EVOLVE_SEARCH_MODE"


class CanonicalExecutionUnavailable(RuntimeError):
    """The engine cannot admit Evolve work onto the canonical Run spine."""

    def __init__(self, message: str, *, availability: str = "unavailable") -> None:
        super().__init__(message)
        self.availability = availability


class EvolveRecoveryBlocked(RuntimeError):
    """A stranded/due Evolve Run cannot be safely resumed by this process (#1064).

    Evolve's population/tournament/cycle domain state is process-local (an
    in-memory ``PopulationStore``/``EloTournament`` unless a deployment opts a
    SQLite ``db_path`` into ``PopulationStore``, which this app does not).
    There is therefore no durable cross-process domain state a genuinely
    different process could reconstruct. Raising this — rather than silently
    resuming against a fabricated fresh population/tournament (silent domain
    corruption) — is the honest disposition. See ``_recovery_resolver``'s
    docstring for exactly how each recovery seam disposes of this: a Run
    already RUNNING/WAITING reaches a terminal FAILED Run with this
    diagnostic; a Run still QUEUED is isolated and retried on a later tick,
    never resumed against the wrong population and never faked as success.
    """


class FinalizeReconciliationRequired(RuntimeError):
    """A prior finalize Attempt mutated domain state but never committed (#1064).

    ``_finalize_cycle`` cannot stage its many mutations (cull, breed,
    self-improve, migrate, lineage) on a private copy the way evaluation
    stages a single genome, so a fault partway through leaves population/
    tournament state partially advanced with no committed NodeRun evidence.
    Blindly retrying would redo mutations already applied (double cull,
    double breed, a second paid self-improve pass); silently succeeding on
    retry would hide that the first attempt's effects are unaccounted for.
    Neither is safe, so a retry of a NodeRun found in this state fails
    closed with this diagnostic instead, requiring explicit operator
    reconciliation of the affected population before the cycle can be
    retried as a new logical Run.
    """


class _EvaluateInput(BaseModel):
    genome_id: str


class _EvaluateOutput(BaseModel):
    # Deliberately omit genome_id. Canonical predecessor outputs override a
    # successor's static inputs, so emitting it would make evaluation N+1
    # inherit evaluation N's genome instead of its own Graph parameter.
    benchmarks: dict[str, float] = Field(default_factory=dict)
    evaluation_run_id: str
    evaluation_node_run_id: str
    evaluation_attempt_id: str


class _IgnoreInput(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _PairPlanOutput(BaseModel):
    # The selected order is execution state, not Evolve domain state. Carry it
    # in the canonical NodeRun result so process recovery never depends on an
    # in-memory random shuffle surviving.
    pairs: list[tuple[str, str]] = Field(default_factory=list)
    pair_index: int = 0
    pair_count: int
    has_battles: bool


class _BattleInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pairs: list[tuple[str, str]]
    pair_index: int = 0


class _BattleOutput(BaseModel):
    # Re-emit the plan and cursor so every next battle can reconstruct its work
    # exclusively from its persisted immediate-predecessor result.
    pairs: list[tuple[str, str]] = Field(default_factory=list)
    pair_index: int
    genome_a_id: str
    genome_b_id: str
    benchmarks: list[str] = Field(default_factory=list)
    has_more: bool = False
    # The logical NodeRun this battle was published under. Canonical
    # publication evidence (#1064), mirroring evaluation's
    # evaluation_node_run_id: lets later inspection confirm which NodeRun a
    # domain GenomeBattle came from without re-deriving it from timing.
    battle_node_run_id: str = ""


class _FinalizeOutput(BaseModel):
    population_size: int
    new_genome_ids: list[str] = Field(default_factory=list)


def _append_execution_ref(genome: Any, ctx: NodeContext) -> None:
    """Attach canonical evaluation evidence to the domain object that consumed it."""
    refs = genome.harness_params.setdefault("evaluation_runs", [])
    ref = {
        "run_id": ctx.run_id,
        "node_run_id": ctx.node_run_id,
        "attempt_id": ctx.attempt_id,
    }
    if not any(item.get("attempt_id") == ctx.attempt_id for item in refs if isinstance(item, dict)):
        refs.append(ref)


def _published_evaluation_ref(genome: Any, node_run_id: str) -> dict[str, str] | None:
    """Return evidence when this logical evaluation NodeRun already published domain state."""
    for item in genome.harness_params.get("evaluation_runs", []):
        if not isinstance(item, dict) or str(item.get("node_run_id") or "") != node_run_id:
            continue
        run_id = str(item.get("run_id") or "")
        attempt_id = str(item.get("attempt_id") or "")
        if run_id and attempt_id:
            return {
                "run_id": run_id,
                "node_run_id": node_run_id,
                "attempt_id": attempt_id,
            }
    return None


_EVALUATION_PAYLOAD_GENOME = "genome_id"
_EVALUATION_PAYLOAD_SCORES = "scores"
_EVALUATION_PAYLOAD_SAMPLES = "eval_samples"
_EVALUATION_PAYLOAD_HISTORY = "eval_history"
_EVALUATION_PAYLOAD_COST = "cost_usd"
_EVALUATION_PAYLOAD_LATENCY = "avg_latency_seconds"
_EVALUATION_PAYLOAD_REF = "execution_ref"


def _evaluation_receipt_payload(
    *, genome_id: str, working: Any, ctx: NodeContext
) -> dict[str, Any]:
    """The durable form of one evaluation's folded domain mutation (#1064)."""
    return {
        _EVALUATION_PAYLOAD_GENOME: genome_id,
        _EVALUATION_PAYLOAD_SCORES: dict(working.eval_scores),
        _EVALUATION_PAYLOAD_SAMPLES: dict(working.harness_params.get("eval_samples") or {}),
        _EVALUATION_PAYLOAD_HISTORY: {
            key: list(values)
            for key, values in dict(working.harness_params.get("eval_history") or {}).items()
            if isinstance(values, list)
        },
        _EVALUATION_PAYLOAD_COST: working.harness_params.get("total_cost_usd", 0.0),
        _EVALUATION_PAYLOAD_LATENCY: working.harness_params.get("avg_latency_seconds", 0.0),
        _EVALUATION_PAYLOAD_REF: {
            "run_id": ctx.run_id,
            "node_run_id": ctx.node_run_id,
            "attempt_id": ctx.attempt_id,
        },
    }


def _apply_evaluation_receipt(genome: Any, payload: dict[str, Any]) -> Any:
    """Fold a winning evaluation receipt into a genome copy, exactly once (#1064).

    Receipt values are SET, never re-folded: the winning publisher already
    did the EMA/cost/latency/sample-count arithmetic over the committed pre-state, and the
    payload is that arithmetic's durable result. Setting it is idempotent —
    a replayed receipt applies the same values — while re-folding would
    double-apply. The execution ref joins the same ledger
    ``_append_execution_ref`` writes, so lineage provenance survives the
    restart too.
    """
    from datetime import UTC, datetime

    working = deepcopy(genome)
    working.eval_scores.update(
        {str(k): float(v) for k, v in dict(payload.get(_EVALUATION_PAYLOAD_SCORES) or {}).items()}
    )
    harness = working.harness_params
    harness["eval_samples"] = {
        str(k): int(v)
        for k, v in dict(payload.get(_EVALUATION_PAYLOAD_SAMPLES) or {}).items()
        if isinstance(v, (int, float))
    }
    harness["eval_history"] = {
        str(k): [float(x) for x in values]
        for k, values in dict(payload.get(_EVALUATION_PAYLOAD_HISTORY) or {}).items()
        if isinstance(values, list)
    }
    harness["total_cost_usd"] = float(payload.get(_EVALUATION_PAYLOAD_COST) or 0.0)
    harness["avg_latency_seconds"] = float(payload.get(_EVALUATION_PAYLOAD_LATENCY) or 0.0)
    ref = payload.get(_EVALUATION_PAYLOAD_REF)
    if isinstance(ref, dict) and ref.get("run_id") and ref.get("attempt_id"):
        refs = harness.setdefault("evaluation_runs", [])
        if not any(
            isinstance(item, dict) and item.get("attempt_id") == ref.get("attempt_id")
            for item in refs
        ):
            refs.append(dict(ref))
    working.updated_at = datetime.now(UTC).isoformat()
    return working


@contextlib.contextmanager
def _model_call_context(llm_call: Any, ctx: NodeContext | None) -> Iterator[Any]:
    """Bind the production adapter without changing injected library callables."""
    builder = getattr(llm_call, "for_context", None)
    if builder is None:
        yield llm_call
    else:
        if ctx is None:
            raise ValueError("governed Evolve model work requires a canonical NodeContext")
        with builder(ctx) as bound:
            yield bound


async def _evaluate_one(
    cycle: Any,
    population: Any,
    config: Any,
    llm_call: Any,
    genome_id: str,
    ctx: NodeContext,
    *,
    domain_store: Any = None,
    workspace_id: str | None = None,
) -> _EvaluateOutput:
    """Evaluate one genome and publish domain changes at most once per logical NodeRun."""
    from datetime import UTC, datetime

    genome = population.get(genome_id)
    if genome is None:
        raise ValueError(f"evolution genome {genome_id!r} disappeared before evaluation")

    # Process-loss recovery creates a fresh Attempt beneath the same NodeRun.
    # If the prior process committed the domain state but died before its
    # Attempt could be terminalized, the persisted NodeRun marker is the
    # idempotency key: accept the already-published score instead of evaluating
    # and folding it a second time. A genuine logical retry is a new NodeRun, so
    # it still evaluates normally.
    published = _published_evaluation_ref(genome, ctx.node_run_id)
    if published is not None:
        return _EvaluateOutput(
            benchmarks=dict(genome.eval_scores),
            evaluation_run_id=published["run_id"],
            evaluation_node_run_id=published["node_run_id"],
            evaluation_attempt_id=published["attempt_id"],
        )

    # Evaluation is physical work beneath one Attempt. Stage every score/cost
    # mutation on a private copy so an exception anywhere in the Attempt leaves
    # the population unchanged. A later logical retry therefore gets a new
    # NodeRun/Attempt and re-evaluates the last committed genome rather than
    # folding over a partial failed score.
    working = deepcopy(genome)
    with _model_call_context(llm_call, ctx) as bound_llm:
        results = await cycle.harness.evaluate_genome(
            working,
            config.target_benchmarks,
            bound_llm,
        )
    for result in results:
        cycle._fold_score(
            working,
            result.benchmark,
            result.score,
            bool(result.metadata.get("stub")),
            config.eval_ema_alpha,
        )
        working.harness_params["total_cost_usd"] = (
            working.harness_params.get("total_cost_usd", 0.0) + result.cost_usd
        )
        working.harness_params["avg_latency_seconds"] = (
            working.harness_params.get("avg_latency_seconds", 0.0) + result.duration_seconds
        ) / max(len(working.eval_scores), 1)

    _append_execution_ref(working, ctx)
    working.updated_at = datetime.now(UTC).isoformat()

    # Durable publication (#1064): journal the folded scores BEFORE they land
    # in the population, under the same (workspace, NodeRun) key every other
    # publisher races on. The winner applies its own computation; a loser —
    # typically the fresh Attempt of a NodeRun whose publishing process died
    # between this insert and its Attempt terminal — folds the WINNING
    # receipt instead, so the committed scores are applied exactly once no
    # matter which process survived to terminalize. A restart that finds no
    # in-memory ref (the dead process's population is gone) reconstructs the
    # scored genome from this row via ``restore_or_initialize_domain_state``
    # or this receipt path; without the row, evaluation publications were
    # invisible across a restart and recovery resumed against unscored
    # genomes.
    durable = _durable_store_or_none(domain_store, workspace_id)
    if durable is not None:
        inserted = await durable.record_evaluation_publication(
            str(workspace_id),
            EvolveDomainPublication(
                effect_kind="evaluation",
                node_run_id=ctx.node_run_id,
                attempt_id=ctx.attempt_id,
                run_id=ctx.run_id,
                payload=_evaluation_receipt_payload(genome_id=genome_id, working=working, ctx=ctx),
            ),
        )
        if not inserted:
            receipt = await durable.find_evaluation_publication(str(workspace_id), ctx.node_run_id)
            if (
                receipt is None
                or receipt.run_id != ctx.run_id
                or receipt.payload.get(_EVALUATION_PAYLOAD_GENOME) != genome_id
            ):
                raise EvolveRecoveryBlocked(
                    f"evaluation publication for NodeRun {ctx.node_run_id!r} is missing or "
                    "incompatible with the recovering Run/genome"
                )
            working = _apply_evaluation_receipt(genome, receipt.payload)

    population.add(working)
    return _EvaluateOutput(
        benchmarks=dict(working.eval_scores),
        evaluation_run_id=ctx.run_id,
        evaluation_node_run_id=ctx.node_run_id,
        evaluation_attempt_id=ctx.attempt_id,
    )


class _EvaluateNode(BaseNode[_EvaluateInput, _EvaluateOutput]):
    kind: ClassVar[str] = _EVALUATE_KIND
    input_schema: ClassVar[type[BaseModel]] = _EvaluateInput
    output_schema: ClassVar[type[BaseModel]] = _EvaluateOutput
    display_name: ClassVar[str] = "Evaluate Evolve genome"
    description: ClassVar[str] = "Evaluate one genome and record canonical execution provenance."

    def __init__(
        self,
        *,
        cycle: Any,
        population: Any,
        config: Any,
        llm_call: Any,
        domain_store: Any = None,
        workspace_id: str | None = None,
    ) -> None:
        self._cycle = cycle
        self._population = population
        self._config = config
        self._llm_call = llm_call
        self._domain_store = domain_store
        self._workspace_id = workspace_id

    async def _execute(self, inputs: _EvaluateInput, ctx: NodeContext) -> _EvaluateOutput:
        return await _evaluate_one(
            self._cycle,
            self._population,
            self._config,
            self._llm_call,
            inputs.genome_id,
            ctx,
            domain_store=self._domain_store,
            workspace_id=self._workspace_id,
        )


class _TournamentWork:
    """Apply tournament semantics to the cycle's frozen membership snapshot."""

    def __init__(
        self,
        *,
        cycle: Any,
        population: Any,
        membership_ids: Sequence[str] | None = None,
        battle_slots: int | None = None,
        domain_store: Any = None,
        workspace_id: str | None = None,
        pair_seed: str | None = None,
    ) -> None:
        self._cycle = cycle
        self._population = population
        # The default keeps this helper convenient for focused unit tests. The
        # production resolver always supplies the admission-time snapshot.
        self._membership_ids = tuple(
            membership_ids
            if membership_ids is not None
            else (str(genome.id) for genome in population.list_all())
        )
        self._battle_slots = battle_slots
        # Durable publication ledger (#1064). ``None`` keeps the historical
        # process-local behavior for library/test callers that never attach
        # one; the production resolver always supplies the service's store.
        self._domain_store = domain_store
        self._workspace_id = workspace_id
        # Deterministic pairing seed (#1064): a function of the logical
        # cycle identity, identical in every process that executes this
        # cycle, so planning is reconstructible.
        self._pair_seed = pair_seed

    def prepare(self) -> _PairPlanOutput:
        scored = []
        for genome_id in self._membership_ids:
            genome = self._population.get(genome_id)
            if genome is None:
                raise RuntimeError(
                    f"frozen evolution genome {genome_id!r} disappeared before pair planning"
                )
            if genome.eval_scores:
                scored.append(genome)
        shuffled = list(scored)
        # Tournament pairing only — not a cryptographic use of randomness.
        # Seeded from the logical cycle identity when one was supplied
        # (#1064): the same logical cycle plans the same pairing in any
        # process, so a pair-planning Attempt killed before its output
        # commits re-plans identically on resume instead of silently
        # re-pairing the cycle, and an uninterrupted execution is
        # byte/semantically comparable to a kill+resume of the same logical
        # cycle. Different cycles (different workspace/cycle/membership)
        # still vary; library callers without a seed keep process-local
        # variety.
        rng = random.Random(self._pair_seed or None)  # DevSkim: ignore DS148264 until 2027-12-31
        rng.shuffle(shuffled)  # DevSkim: ignore DS148264 until 2027-12-31
        pairs = [
            (shuffled[index].id, shuffled[index + 1].id) for index in range(0, len(shuffled) - 1, 2)
        ]
        return _PairPlanOutput(
            pairs=pairs,
            pair_index=0,
            pair_count=len(pairs),
            has_battles=bool(pairs),
        )

    def _validate_pair_plan(self, inputs: _BattleInput) -> tuple[Any, Any, list[str]]:
        """Shared plan/capacity validation for both battle publication paths.

        Every guard here runs BEFORE any battle is recorded: a malformed plan
        must fail the canonical Attempt rather than leave an un-routable or
        half-applied domain side effect.
        """
        if inputs.pair_index < 0 or inputs.pair_index >= len(inputs.pairs):
            raise RuntimeError(
                "tournament graph requested a battle outside its persisted pair plan"
            )
        if self._battle_slots is not None and inputs.pair_index >= self._battle_slots:
            raise RuntimeError("tournament graph requested a battle beyond its immutable capacity")
        if (
            self._battle_slots is not None
            and inputs.pair_index == self._battle_slots - 1
            and inputs.pair_index + 1 < len(inputs.pairs)
        ):
            raise RuntimeError(
                "tournament pair plan has_more=True but the immutable graph has no successor"
            )

        genome_a_id, genome_b_id = inputs.pairs[inputs.pair_index]
        genome_a = self._population.get(genome_a_id)
        genome_b = self._population.get(genome_b_id)
        if genome_a is None or genome_b is None:
            raise ValueError("a tournament genome disappeared after pair selection")
        common = sorted(set(genome_a.eval_scores) & set(genome_b.eval_scores))
        return genome_a, genome_b, common

    def run_pair(self, inputs: _BattleInput, ctx: NodeContext | None = None) -> _BattleOutput:
        genome_a, genome_b, common = self._validate_pair_plan(inputs)

        node_run_id = ctx.node_run_id if ctx is not None else None
        attempt_id = ctx.attempt_id if ctx is not None else None
        for benchmark in common:
            # Idempotent per (node_run_id, benchmark): a recovered Attempt for
            # the same logical NodeRun that already published this
            # benchmark's battle is a no-op here rather than a second
            # win/loss/Elo update (#1064). Each benchmark commits
            # independently, so a fault partway through this loop on retry
            # only replays the benchmarks that never published, not the ones
            # that did.
            self._cycle.tournament.record_battle(
                benchmark=benchmark,
                genome_a_id=genome_a.id,
                genome_b_id=genome_b.id,
                score_a=genome_a.eval_scores[benchmark],
                score_b=genome_b.eval_scores[benchmark],
                node_run_id=node_run_id,
                attempt_id=attempt_id,
            )

        next_index = inputs.pair_index + 1
        return _BattleOutput(
            pairs=list(inputs.pairs),
            pair_index=next_index,
            genome_a_id=genome_a.id,
            genome_b_id=genome_b.id,
            benchmarks=common,
            has_more=next_index < len(inputs.pairs),
            battle_node_run_id=node_run_id or "",
        )

    async def run_pair_durable(self, inputs: _BattleInput, ctx: NodeContext) -> _BattleOutput:
        """Publish one pair's battles through the durable effect ledger (#1064).

        Journal-first, per benchmark: the durable row is the exactly-once
        authority, its primary key is the fence two concurrent publishers
        race on, and the in-memory mutation only happens for the benchmark
        this call actually inserted. A process that dies after the durable
        insert but before mutating its in-memory tournament loses nothing:
        on restart the tournament is rebuilt by replaying the journal, and a
        recovered Attempt for the same NodeRun finds every already-published
        benchmark's row and records no second battle, second counter update,
        or second Elo update.
        """
        if self._domain_store is None or not self._workspace_id:
            return self.run_pair(inputs, ctx)
        genome_a, genome_b, common = self._validate_pair_plan(inputs)
        for benchmark in common:
            inserted = await self._domain_store.record_battle_publication(
                self._workspace_id,
                EvolveDomainPublication(
                    effect_kind="battle",
                    node_run_id=ctx.node_run_id,
                    benchmark=benchmark,
                    attempt_id=ctx.attempt_id,
                    run_id=ctx.run_id,
                    payload={
                        "genome_a_id": genome_a.id,
                        "genome_b_id": genome_b.id,
                        "score_a": genome_a.eval_scores[benchmark],
                        "score_b": genome_b.eval_scores[benchmark],
                    },
                ),
            )
            if not inserted:
                # The winning receipt, not this worker's volatile scores or
                # Attempt identity, is the committed effect. Validate it even
                # when already mirrored locally: a cached battle cannot make
                # a different Run or pair compatible with this NodeRun.
                published = await self._domain_store.find_battle_publication(
                    self._workspace_id, ctx.node_run_id, benchmark
                )
                if (
                    published is None
                    or published.run_id != ctx.run_id
                    or published.payload.get("genome_a_id") != genome_a.id
                    or published.payload.get("genome_b_id") != genome_b.id
                ):
                    raise EvolveRecoveryBlocked(
                        f"battle publication for NodeRun {ctx.node_run_id!r} is missing or "
                        "incompatible with the recovering Run/pair"
                    )
                # record_battle's logical key also makes repeated local
                # mirroring a no-op (no second counter or Elo update).
                self._cycle.tournament.record_battle(
                    benchmark=benchmark,
                    genome_a_id=published.payload["genome_a_id"],
                    genome_b_id=published.payload["genome_b_id"],
                    score_a=published.payload["score_a"],
                    score_b=published.payload["score_b"],
                    node_run_id=published.node_run_id,
                    attempt_id=published.attempt_id,
                )
                continue
            self._cycle.tournament.record_battle(
                benchmark=benchmark,
                genome_a_id=genome_a.id,
                genome_b_id=genome_b.id,
                score_a=genome_a.eval_scores[benchmark],
                score_b=genome_b.eval_scores[benchmark],
                node_run_id=ctx.node_run_id,
                attempt_id=ctx.attempt_id,
            )

        next_index = inputs.pair_index + 1
        return _BattleOutput(
            pairs=list(inputs.pairs),
            pair_index=next_index,
            genome_a_id=genome_a.id,
            genome_b_id=genome_b.id,
            benchmarks=common,
            has_more=next_index < len(inputs.pairs),
            battle_node_run_id=ctx.node_run_id,
        )


class _PairPlanNode(BaseNode[_IgnoreInput, _PairPlanOutput]):
    kind: ClassVar[str] = _PAIR_KIND
    input_schema: ClassVar[type[BaseModel]] = _IgnoreInput
    output_schema: ClassVar[type[BaseModel]] = _PairPlanOutput
    display_name: ClassVar[str] = "Plan Evolve tournament pairs"
    description: ClassVar[str] = "Persist this cycle's scored tournament pair ordering."

    def __init__(self, tournament_work: _TournamentWork) -> None:
        self._tournament_work = tournament_work

    async def _execute(self, inputs: _IgnoreInput, ctx: NodeContext) -> _PairPlanOutput:
        return self._tournament_work.prepare()


class _BattleNode(BaseNode[_BattleInput, _BattleOutput]):
    kind: ClassVar[str] = _BATTLE_KIND
    input_schema: ClassVar[type[BaseModel]] = _BattleInput
    output_schema: ClassVar[type[BaseModel]] = _BattleOutput
    display_name: ClassVar[str] = "Run Evolve tournament pair"
    description: ClassVar[str] = "Record one persisted tournament pair as canonical work."

    def __init__(
        self,
        tournament_work: _TournamentWork,
        *,
        has_more_successor: bool,
        completion_successor: bool,
    ) -> None:
        self._tournament_work = tournament_work
        self._has_more_successor = has_more_successor
        self._completion_successor = completion_successor

    async def _execute(self, inputs: _BattleInput, ctx: NodeContext) -> _BattleOutput:
        has_more = inputs.pair_index + 1 < len(inputs.pairs)
        if has_more and not self._has_more_successor:
            raise RuntimeError(
                "tournament battle returned has_more=True but has no executable successor"
            )
        if not has_more and not self._completion_successor:
            raise RuntimeError(
                "tournament battle completed without an executable finalization successor"
            )
        # Validate graph capacity before recording tournament evidence so a
        # malformed immutable graph cannot leave a domain battle half-applied.
        return await self._tournament_work.run_pair_durable(inputs, ctx)


def _source_evaluation_refs(population: Any, genome: Any) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = []
    seen: set[str] = set()
    for parent_id in (
        getattr(genome, "parent_a_id", None),
        getattr(genome, "parent_b_id", None),
    ):
        if not parent_id:
            continue
        parent = population.get(parent_id)
        if parent is None:
            continue
        for item in parent.harness_params.get("evaluation_runs", []):
            if not isinstance(item, dict):
                continue
            attempt_id = str(item.get("attempt_id") or "")
            if not attempt_id or attempt_id in seen:
                continue
            seen.add(attempt_id)
            refs.append(
                {
                    "run_id": str(item.get("run_id") or ""),
                    "node_run_id": str(item.get("node_run_id") or ""),
                    "attempt_id": attempt_id,
                }
            )
    return refs


def _publish_tournament_elos(cycle: Any, population: Any) -> None:
    """Fold completed battle-domain ratings into genomes before fitness is computed."""
    for genome in population.list_all():
        if not genome.eval_scores:
            continue
        battles = cycle.tournament.get_total_battles(genome.id)
        # Gate on battle evidence (#853): fitness's Elo term fires only when
        # elo_battles > 0, so publish both together or not at all.
        if battles > 0:
            genome.harness_params["avg_elo"] = cycle.tournament.get_avg_elo(genome.id)
            genome.harness_params["elo_battles"] = battles
            population.add(genome)


def _finalize_marker_id(node_run_id: str) -> str:
    return f"finalize:{node_run_id}"


def _exportable(population: Any, tournament: Any) -> bool:
    """True when both domain objects can serialize for a durable snapshot (#1064).

    A snapshot with a partial export would restore a corrupted domain, so a
    store of doubles (which lack the export surface) captures no snapshot at
    all rather than a lie. The production service always supplies real
    ``PopulationStore``/``EloTournament`` objects, which both support it.
    """
    return bool(
        getattr(population, "export_genomes_snapshot", None)
        and getattr(tournament, "export_snapshot", None)
    )


async def _capture_domain_snapshot(
    *,
    domain_store: Any,
    workspace_id: str,
    run_id: str,
    kind: str,
    population: Any,
    tournament: Any,
    membership_ids: Sequence[str],
    completed_cycles: int,
) -> EvolveDomainSnapshot:
    """Serialize the full domain at a publication boundary into the durable store (#1064).

    ``kind`` is ``admission`` (pre-cycle: the compensation reference a
    restart falls back to when the cycle's finalize never durably committed)
    or ``committed`` (post-finalize: the state the next cycle starts from).
    ``last_battle_seq`` pins the journal head at capture so a restore replays
    exactly the battle rows published after this snapshot, never the ones it
    already carries.

    The export choreography itself is Evolve's own
    ``maistro_evolve.durable_snapshot.export_domain_state``: the package
    owning the stores owns their serialization contract, so this seam only
    pins the journal head and persists the result.
    """
    from maistro_evolve.durable_snapshot import export_domain_state

    export = export_domain_state(population, tournament)
    head = await domain_store.battle_journal_head(workspace_id)
    snapshot = EvolveDomainSnapshot(
        workspace_id=workspace_id,
        run_id=run_id,
        kind=kind,
        membership_ids=list(membership_ids),
        membership_hash=_membership_hash(membership_ids),
        completed_cycles=completed_cycles,
        genomes=export.genomes,
        tournament=export.tournament_state,
        cycle_markers=export.cycle_markers,
        last_battle_seq=head,
    )
    await domain_store.save_snapshot(snapshot)
    return snapshot


def _durable_store_or_none(domain_store: Any, workspace_id: str | None) -> Any:
    """The active durable domain seam for this cycle, or ``None`` (#1064).

    A no-store caller keeps the historical process-local publication path;
    a store without a workspace cannot key its ledger and is equally inert.
    """
    return domain_store if domain_store is not None and workspace_id else None


async def _reconcile_finalize_marker(
    *,
    domain_store: Any,
    workspace_id: str | None,
    population: Any,
    ctx: NodeContext,
    marker_id: str,
    retry_after_compensation: bool = False,
) -> _FinalizeOutput | None:
    """Decide this finalize NodeRun's disposition before any mutation (#1064).

    Returns the already-committed output when this logical NodeRun has
    durably (or process-locally) committed; ``None`` when it is fresh — or
    interrupted-and-compensated — and may proceed to mutate. Raises
    ``FinalizeReconciliationRequired`` when a prior Attempt faulted partway
    through and no compensation has happened: blind retry would double-apply
    whatever already committed, and silent success would fake canonical
    evidence.

    ``retry_after_compensation`` marks the one case a faulted/in_progress
    marker may transparently resume: the recovering process restored this
    population from the durable snapshot plus the journal replay, so the
    faulted attempt's partial in-process mutations died with that process and
    the domain is back at the exact pre-finalize base. Re-running the mutation
    sequence over that base applies each mutation once, logically — the
    compensation the recovery contract asks for — while the same refusal as
    before still covers the same-process case, where the population really is
    partially mutated under this marker.
    """
    durable = _durable_store_or_none(domain_store, workspace_id)
    if durable is not None:
        # Durable evidence outranks this process's memory (#1064): a prior
        # process may have committed or faulted this finalize and died
        # before anything landed here. The marker's durable payload is the
        # cross-process truth; the in-memory marker below remains the
        # process-local cache for the no-store path.
        committed = await durable.get_finalize_marker(workspace_id, ctx.node_run_id)
        if committed is not None:
            status = str(committed.payload.get("status"))
            if status == "committed":
                return _FinalizeOutput.model_validate(committed.payload.get("output"))
            if retry_after_compensation:
                # The compensated base replaces the dead process's partial
                # state; reset the marker and re-run the sequence over it.
                await durable.upsert_finalize_marker(
                    workspace_id,
                    ctx.node_run_id,
                    {"status": "in_progress", "retried_after_compensation": True},
                    run_id=ctx.run_id,
                )
                return None
            raise FinalizeReconciliationRequired(
                f"finalize NodeRun {ctx.node_run_id!r} previously {status} after "
                "partially mutating domain state; refusing to retry automatically"
            )
    prior = population.get_cycle_marker(marker_id)
    if prior is not None:
        status = prior.get("status")
        if status == "committed":
            return _FinalizeOutput.model_validate(prior["output"])
        if retry_after_compensation:
            population.record_cycle_marker(
                marker_id, {"status": "in_progress", "retried_after_compensation": True}
            )
            if durable is not None:
                await durable.upsert_finalize_marker(
                    workspace_id,
                    ctx.node_run_id,
                    {"status": "in_progress", "retried_after_compensation": True},
                    run_id=ctx.run_id,
                )
            return None
        raise FinalizeReconciliationRequired(
            f"finalize NodeRun {ctx.node_run_id!r} previously faulted after "
            "partially mutating domain state; refusing to retry automatically"
        )
    population.record_cycle_marker(marker_id, {"status": "in_progress"})
    if durable is not None:
        await durable.upsert_finalize_marker(
            workspace_id,
            ctx.node_run_id,
            {"status": "in_progress"},
            run_id=ctx.run_id,
        )
    return None


async def _record_finalize_faulted(
    *,
    domain_store: Any,
    workspace_id: str | None,
    population: Any,
    ctx: NodeContext,
    marker_id: str,
) -> None:
    """Mark this finalize faulted everywhere evidence lives (#1064).

    The fault path of the mutation sequence: the domain may be partially
    mutated, so every later Attempt for this NodeRun — in this process or a
    restarted one — must see "faulted" rather than a missing marker that
    reads as retryable work.
    """
    population.record_cycle_marker(marker_id, {"status": "faulted"})
    durable = _durable_store_or_none(domain_store, workspace_id)
    if durable is not None:
        await durable.upsert_finalize_marker(
            workspace_id,
            ctx.node_run_id,
            {"status": "faulted"},
            run_id=ctx.run_id,
        )


async def _publish_finalize_committed(
    *,
    domain_store: Any,
    workspace_id: str,
    population: Any,
    cycle: Any,
    ctx: NodeContext,
    output: _FinalizeOutput,
    completed_cycles: int | None = None,
) -> None:
    """Persist committed finalize evidence to the durable ledger (#1064).

    Committed domain *snapshot* first, committed *marker* second: if the
    snapshot cannot be written durably, this finalize's success is
    unprovable across a restart (a restore would fall back to the pre-cycle
    admission snapshot while the marker claimed completion), so the store
    records faulted-with-uncertain-state and the caller fails closed — the
    compensation reference plus that honest marker is exactly the explicit
    reconciliable disposition the recovery contract requires.
    """
    try:
        await _capture_domain_snapshot(
            domain_store=domain_store,
            workspace_id=workspace_id,
            run_id=ctx.run_id,
            kind="committed",
            population=population,
            tournament=cycle.tournament,
            membership_ids=_population_membership(population),
            # The SERVICE's cumulative completed-cycle count, not the
            # per-run ``EvolutionCycle``'s local counter: that counter is a
            # fresh 0 incremented once by this cycle's mutations, so it would
            # always persist 1 and a restart's
            # ``restore_or_initialize_domain_state`` would reset the service
            # count, reusing earlier cycle numbers and pairing seeds.
            completed_cycles=(
                int(completed_cycles)
                if completed_cycles is not None
                else getattr(cycle, "_cycle_count", 0)
            ),
        )
    except Exception:
        await domain_store.upsert_finalize_marker(
            workspace_id,
            ctx.node_run_id,
            {"status": "faulted", "reason": "committed snapshot capture failed"},
            run_id=ctx.run_id,
        )
        raise
    await domain_store.upsert_finalize_marker(
        workspace_id,
        ctx.node_run_id,
        {"status": "committed", "output": output.model_dump()},
        run_id=ctx.run_id,
    )


async def _finalize_cycle(
    cycle: Any,
    population: Any,
    config: Any,
    llm_call: Any,
    ctx: NodeContext | None = None,
    *,
    domain_store: Any = None,
    workspace_id: str | None = None,
    retry_after_compensation: bool = False,
    completed_cycles: int | None = None,
) -> _FinalizeOutput:
    """Run post-tournament domain semantics without creating another lifecycle.

    Idempotent publication mirrors ``_evaluate_one`` (#1064): before mutating
    anything, check whether this logical NodeRun already committed. Unlike
    evaluation, finalize cannot stage its many mutations (cull, breed,
    self-improve, migrate, lineage) on a private copy and commit them
    atomically at the end -- ``PopulationStore``/``IslandPopulation`` mutate
    in place. So a fault *partway through* this function is recorded as an
    explicit "faulted" marker rather than left to a blind retry, which would
    otherwise double-apply whatever already committed. A later Attempt for
    the same NodeRun that finds a faulted marker fails closed with
    ``FinalizeReconciliationRequired`` instead of silently re-mutating or
    silently succeeding — unless ``retry_after_compensation`` says this
    caller resumed over a restored (compensated) base, the one case where
    re-running the sequence applies each mutation once, logically.
    """
    marker_id = _finalize_marker_id(ctx.node_run_id) if ctx is not None else None
    if marker_id is not None:
        assert ctx is not None
        committed = await _reconcile_finalize_marker(
            domain_store=domain_store,
            workspace_id=workspace_id,
            population=population,
            ctx=ctx,
            marker_id=marker_id,
            retry_after_compensation=retry_after_compensation,
        )
        if committed is not None:
            return committed

    try:
        with _model_call_context(llm_call, ctx) as bound_llm:
            new_ids = await _apply_finalize_mutations(cycle, population, config, bound_llm)
    except Exception:
        if marker_id is not None:
            assert ctx is not None
            await _record_finalize_faulted(
                domain_store=domain_store,
                workspace_id=workspace_id,
                population=population,
                ctx=ctx,
                marker_id=marker_id,
            )
        raise

    output = _FinalizeOutput(
        population_size=len(population.list_all()),
        new_genome_ids=new_ids,
    )
    if marker_id is not None:
        population.record_cycle_marker(
            marker_id, {"status": "committed", "output": output.model_dump()}
        )
    durable = _durable_store_or_none(domain_store, workspace_id)
    if durable is not None:
        assert ctx is not None
        await _publish_finalize_committed(
            domain_store=durable,
            workspace_id=str(workspace_id),
            population=population,
            cycle=cycle,
            ctx=ctx,
            output=output,
            completed_cycles=completed_cycles,
        )
    return output


async def _apply_finalize_mutations(
    cycle: Any, population: Any, config: Any, llm_call: Any
) -> list[str]:
    """The actual cull/breed/self-improve/migrate/lineage mutation sequence.

    Split out of ``_finalize_cycle`` purely so that function's fault-marker
    try/except stays a thin, readable wrapper around this -- not a behavior
    change. Returns the sorted ids of genomes created by this finalize.
    """
    from maistro_evolve.population import IslandPopulation, migrate_islands

    before = {genome.id for genome in population.list_all()}
    _publish_tournament_elos(cycle, population)
    cycle._compute_all_fitness(population)
    # Archive (M4-A6): cull becomes archival — every removed genome keeps an
    # immutable, inspectable snapshot; None (no archive on this cycle) is the
    # exact pre-archive behavior.
    population.cull_bottom(config.cull_pct, archive=getattr(cycle, "archive", None))

    if cycle._island_pop is None or cycle._island_pop.island_count != config.island_count:
        cycle._island_pop = IslandPopulation(config.island_count)
    island_pop = cycle._island_pop

    for genome in population.list_all():
        island_pop.assign(genome)

    island_size_cap = max(1, config.population_size // config.island_count)
    for island_id in island_pop.all_islands():
        cycle._breed_island(island_pop, island_id, population, config, island_size_cap)

    await cycle._self_improve_top(population, config, llm_call)
    for genome in population.list_all():
        island_pop.assign(genome)

    cycle._cycle_count += 1
    if cycle._cycle_count % config.migration_interval == 0:
        migrate_islands(island_pop, population)

    after = population.list_all()
    new_ids = sorted(genome.id for genome in after if genome.id not in before)
    new_id_set = set(new_ids)
    for genome in after:
        if genome.id not in new_id_set:
            continue
        refs = _source_evaluation_refs(population, genome)
        if refs:
            genome.harness_params["source_evaluation_runs"] = refs
            population.add(genome)
    return new_ids


class _FinalizeNode(BaseNode[_IgnoreInput, _FinalizeOutput]):
    kind: ClassVar[str] = _FINALIZE_KIND
    input_schema: ClassVar[type[BaseModel]] = _IgnoreInput
    output_schema: ClassVar[type[BaseModel]] = _FinalizeOutput
    display_name: ClassVar[str] = "Finalize Evolve cycle"
    description: ClassVar[str] = "Compute fitness, breed, improve, and migrate domain state."

    def __init__(
        self,
        *,
        cycle: Any,
        population: Any,
        config: Any,
        llm_call: Any,
        domain_store: Any = None,
        workspace_id: str | None = None,
        retry_after_compensation: bool = False,
        completed_cycles: int | None = None,
    ) -> None:
        self._cycle = cycle
        self._population = population
        self._config = config
        self._llm_call = llm_call
        self._domain_store = domain_store
        self._workspace_id = workspace_id
        self._retry_after_compensation = retry_after_compensation
        self._completed_cycles = completed_cycles

    async def _execute(self, inputs: _IgnoreInput, ctx: NodeContext) -> _FinalizeOutput:
        return await _finalize_cycle(
            self._cycle,
            self._population,
            self._config,
            self._llm_call,
            ctx,
            domain_store=self._domain_store,
            workspace_id=self._workspace_id,
            retry_after_compensation=self._retry_after_compensation,
            completed_cycles=self._completed_cycles,
        )


def _population_membership(population: Any) -> tuple[str, ...]:
    """Capture the admission-time member ids used by one immutable cycle plan."""
    return tuple(sorted(str(genome.id) for genome in population.list_all()))


def _membership_hash(membership_ids: Sequence[str]) -> str:
    encoded = "\n".join(membership_ids).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _evaluation_ids(
    population: Any,
    config: Any,
    membership_ids: Sequence[str] | None = None,
) -> list[str]:
    ids = membership_ids if membership_ids is not None else _population_membership(population)
    unevaluated = []
    for genome_id in ids:
        genome = population.get(genome_id)
        if genome is None:
            raise RuntimeError(
                f"frozen evolution genome {genome_id!r} disappeared while building the graph"
            )
        if genome.fitness_score is None or not genome.eval_scores:
            unevaluated.append(genome)
    return [genome.id for genome in unevaluated[: config.eval_batch_size]]


def _build_graph(
    *,
    workspace_id: str,
    project_id: str,
    population: Any,
    config: Any,
    membership_ids: Sequence[str] | None = None,
) -> Graph:
    frozen_membership = tuple(
        membership_ids if membership_ids is not None else _population_membership(population)
    )
    evaluation_ids = _evaluation_ids(population, config, frozen_membership)
    nodes: list[Node] = []
    edges: list[Edge] = []

    evaluation_node_ids: list[str] = []
    for index, genome_id in enumerate(evaluation_ids, start=1):
        node_id = f"evolve-evaluate-{index}"
        evaluation_node_ids.append(node_id)
        nodes.append(
            Node(
                node_id=node_id,
                node_type=_EVALUATE_KIND,
                name=f"Evaluate genome {genome_id}",
                parameters={"genome_id": genome_id},
            )
        )

    # Battle capacity is derived from the same admission snapshot as pair
    # planning, never from the live store after evaluation begins.
    battle_slots = len(frozen_membership) // 2
    pair_plan_id = "evolve-plan-pairs" if battle_slots else None
    if pair_plan_id is not None:
        nodes.append(
            Node(
                node_id=pair_plan_id,
                node_type=_PAIR_KIND,
                name="Plan tournament pairs",
            )
        )

    battle_node_ids: list[str] = []
    for index in range(1, battle_slots + 1):
        node_id = f"evolve-battle-{index}"
        battle_node_ids.append(node_id)
        nodes.append(
            Node(
                node_id=node_id,
                node_type=_BATTLE_KIND,
                name=f"Tournament pair {index}",
            )
        )

    final_id = "evolve-finalize"
    nodes.append(
        Node(
            node_id=final_id,
            node_type=_FINALIZE_KIND,
            name="Finalize cycle",
        )
    )

    for left, right in pairwise(evaluation_node_ids):
        edges.append(Edge(from_node=left, to_node=right))

    after_evaluations = pair_plan_id or final_id
    if evaluation_node_ids:
        edges.append(Edge(from_node=evaluation_node_ids[-1], to_node=after_evaluations))

    if pair_plan_id is not None:
        edges.append(
            Edge(
                from_node=pair_plan_id,
                to_node=battle_node_ids[0],
                condition="has_battles == True",
            )
        )
        edges.append(
            Edge(
                from_node=pair_plan_id,
                to_node=final_id,
                condition="has_battles == False",
            )
        )

    for index, battle_id in enumerate(battle_node_ids):
        if index + 1 < len(battle_node_ids):
            edges.append(
                Edge(
                    from_node=battle_id,
                    to_node=battle_node_ids[index + 1],
                    condition="has_more == True",
                )
            )
        edges.append(
            Edge(
                from_node=battle_id,
                to_node=final_id,
                condition="has_more == False",
            )
        )

    entry = evaluation_node_ids[0] if evaluation_node_ids else pair_plan_id or final_id
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="Evolve cycle",
        nodes=nodes,
        edges=edges,
        metadata={
            "entry_node": entry,
            "execution_owner": "canonical_run",
            "product": "evolve",
            "evolve_membership_ids": list(frozen_membership),
            "evolve_membership_count": len(frozen_membership),
            "evolve_membership_hash": _membership_hash(frozen_membership),
            "evolve_battle_capacity": battle_slots,
        },
    )


def _pair_seed(workspace_id: str, cycle_number: Any, membership_ids: Sequence[str]) -> str:
    """The deterministic pairing identity of one logical cycle (#1064).

    A function only of facts every process that executes this cycle can
    reconstruct from durable state (workspace, cycle number, frozen
    membership), so pair planning is identical uninterrupted vs kill+resume
    and a planning Attempt killed before its output commits re-plans
    identically instead of silently re-pairing the cycle.
    """
    return (
        f"evolve-pairs:{workspace_id}:{int(cycle_number or 1)}:{_membership_hash(membership_ids)}"
    )


def _resolver(
    *,
    cycle: Any,
    population: Any,
    config: Any,
    llm_call: Any,
    membership_ids: Sequence[str] | None = None,
    battle_slots: int | None = None,
    domain_store: Any = None,
    workspace_id: str | None = None,
    pair_seed: str | None = None,
    finalize_retry_after_compensation: bool = False,
    completed_cycles: int | None = None,
) -> NodeResolver:
    tournament_work = _TournamentWork(
        cycle=cycle,
        population=population,
        membership_ids=membership_ids,
        battle_slots=battle_slots,
        domain_store=domain_store,
        workspace_id=workspace_id,
        pair_seed=pair_seed,
    )
    evaluate = _EvaluateNode(
        cycle=cycle,
        population=population,
        config=config,
        llm_call=llm_call,
        domain_store=domain_store,
        workspace_id=workspace_id,
    )
    pair_plan = _PairPlanNode(tournament_work)
    finalize = _FinalizeNode(
        cycle=cycle,
        population=population,
        config=config,
        llm_call=llm_call,
        domain_store=domain_store,
        workspace_id=workspace_id,
        retry_after_compensation=finalize_retry_after_compensation,
        completed_cycles=completed_cycles,
    )

    def resolve(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
        spec = next((item for item in graph.nodes if item.node_id == node_id), None)
        if spec is None:
            raise KeyError(f"unknown evolution graph node {node_id!r}")
        if spec.node_type == _EVALUATE_KIND:
            return evaluate
        if spec.node_type == _PAIR_KIND:
            return pair_plan
        if spec.node_type == _BATTLE_KIND:
            return _BattleNode(
                tournament_work,
                has_more_successor=any(
                    edge.from_node == node_id and edge.condition == "has_more == True"
                    for edge in graph.edges
                ),
                completion_successor=any(
                    edge.from_node == node_id and edge.condition == "has_more == False"
                    for edge in graph.edges
                ),
            )
        if spec.node_type == _FINALIZE_KIND:
            return finalize
        raise KeyError(f"unsupported evolution node type {spec.node_type!r}")

    return resolve


def canonical_execution_owner(container: Any | None = None) -> Any:
    """Return the already-constructed Container that owns canonical Runs.

    Evolve may inspect this owner, but never constructs or replaces it. The
    same admission check is used by startup/status and by cycle execution so a
    truthful status cannot drift from the path that admits work.
    """
    if container is None:
        from services.engine import get_engine

        try:
            engine = get_engine()
        except RuntimeError as exc:
            raise CanonicalExecutionUnavailable(
                "Evolve requires the canonical engine Container (#51): engine is not started"
            ) from exc
        port = getattr(engine, "agent_port", None)
        if port is None:
            # Keep isolated engine doubles compatible with the public accessor's
            # underlying seam while production uses `agent_port` above.
            port = getattr(engine, "_agent_port", None)
        container = getattr(port, "container", None)

    if container is None:
        raise CanonicalExecutionUnavailable(
            "Evolve requires the canonical engine Container (#51): no Container is available",
            availability="degraded",
        )

    missing = [
        name
        for name in ("run_store", "graph_run_store", "project_scope_store")
        if getattr(container, name, None) is None
    ]
    if missing:
        raise CanonicalExecutionUnavailable(
            f"Evolve canonical execution spine is unavailable (#51): missing {', '.join(missing)}",
            availability="degraded",
        )
    return container


def _engine_container() -> Any:
    return canonical_execution_owner()


async def run_canonical_evolution_cycle(
    *,
    population: Any,
    tournament: Any,
    config: Any,
    harness: Any,
    llm_call: Any = None,
    actor_principal_id: str | None = None,
    cycle_number: int | None = None,
    container: Any | None = None,
    archive: Any | None = None,
    domain_store: Any = None,
    parent_run_id: str | None = None,
    rejection_correction: str = "",
) -> DurableRunRecord:
    """Execute one Evolve cycle as canonical Graph -> Run -> NodeRun -> Attempt work.

    ``archive`` (a ``maistro_evolve.archive.CandidateArchive``) is Evolve
    domain state like the population/tournament: when supplied, the cycle's
    finalize step archives culled genomes and snapshots created children, so
    candidate lineage and retirement survive population turnover (M4-A6).

    ``domain_store`` (an ``EvolveDomainStore``) is the durable publication
    ledger (#1064): admission captures a pre-cycle domain snapshot here, and
    battle/finalize publication keys become durable so a genuinely new
    process can reconstruct the exact domain references and recover this
    Run instead of refusing it. ``None`` keeps the historical process-local
    behavior for library/test callers.

    ``parent_run_id`` is the stacked-generation dependency edge (#2870):
    generation N is admitted as a canonical child of generation N-1's Run and
    consumes its results through the shared domain state, so the stack of
    dependent Runs is readable from canonical data alone.
    """
    from maistro_evolve.cycle import EvolutionCycle

    owner = canonical_execution_owner(container)
    # This snapshot is the cycle's domain boundary. Later seeds may mutate the
    # live population, but they cannot add evaluation or tournament work here.
    membership_ids = _population_membership(population)

    workspace_id = str(owner.config.workspace_id)
    project = await owner.project_scope_store.root_for_workspace(workspace_id)
    cycle = EvolutionCycle(harness=harness, tournament=tournament, archive=archive)
    if cycle.harness.fidelity != "real":
        logger.warning(
            "evolve_cycle_fidelity: this run's fitness signal is '%s' — "
            "proxy scoring, not official benchmarks",
            cycle.harness.fidelity,
        )

    graph = _build_graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        population=population,
        config=config,
        membership_ids=membership_ids,
    )
    battle_slots = len(membership_ids) // 2
    provenance = {
        "admission_source": _ADMISSION_SOURCE,
        "executor": "durable_graph",
        "product": "evolve",
        "cycle_number": cycle_number,
        "evolve_membership_ids": list(membership_ids),
        "evolve_membership_count": len(membership_ids),
        "evolve_membership_hash": _membership_hash(membership_ids),
        "evolve_battle_capacity": battle_slots,
        "evolve_parent_run_id": parent_run_id,
        # A rejection's correction (#2870) is a declared, durable cycle input:
        # on the retired tournament path it rides in Run provenance (the live
        # pack path consumes it in the propose node's trial origins).
        "evolve_rejection_correction": rejection_correction,
    }
    if parent_run_id is not None:
        # Stacked generations are filed beneath a terminal parent (generation
        # N-1 completed before N is admitted), so the identity-bound
        # post-terminal fact records why (#1621's one designed carve-out; the
        # guard still refuses a fact naming a different Run).
        provenance["post_terminal_child"] = {
            "parent_run_id": parent_run_id,
            "relation": "evolve-generation",
        }
    admitted = await owner.run_store.create_run(
        graph,
        parent_run_id=parent_run_id,
        actor_principal_id=actor_principal_id,
        provenance=provenance,
        initial_status=RunStatus.QUEUED,
    )
    if domain_store is not None and _exportable(population, tournament):
        # Admission boundary (#1064): durably capture the exact pre-cycle
        # domain this Run was admitted against, before its first mutation.
        # A restart that finds no committed post-finalize snapshot restores
        # THIS state — the compensation reference — and this Run's frozen
        # membership is verified against it, so recovery can never resume
        # against a fabricated population. Only real domain objects (which
        # support export) produce one; doubles capture none, unchanged.
        await _capture_domain_snapshot(
            domain_store=domain_store,
            workspace_id=workspace_id,
            run_id=admitted.run_id,
            kind="admission",
            population=population,
            tournament=tournament,
            membership_ids=membership_ids,
            completed_cycles=max((cycle_number or 1) - 1, 0),
        )
    return await run_durable_graph(
        graph,
        store=owner.graph_run_store,
        node_resolver=_resolver(
            cycle=cycle,
            population=population,
            config=config,
            llm_call=llm_call,
            membership_ids=membership_ids,
            battle_slots=battle_slots,
            domain_store=domain_store,
            workspace_id=workspace_id,
            pair_seed=_pair_seed(workspace_id, cycle_number, membership_ids),
            # Cumulative service count this cycle's committed snapshot must
            # persist: cycle_number is 1-based cumulative, so after finalize
            # ``cycle_number`` cycles have completed. The temp EvolutionCycle's
            # own counter resets to 1 every run and would regress the restore.
            completed_cycles=max(cycle_number or 1, 1),
        ),
        actor_principal_id=actor_principal_id,
        run_id=admitted.run_id,
        provenance=provenance,
        run_store=owner.run_store,
    )


def _recovery_resolver(run: Run) -> NodeResolver:
    """Rebuild an Evolve node resolver from durable Run facts for one candidate.

    Evolve's node resolver has always been a closure over LIVE domain objects
    (``EvolutionCycle``, ``PopulationStore``, ``EloTournament``, config,
    llm_call) built fresh inside ``run_canonical_evolution_cycle`` and handed
    straight to ``run_durable_graph`` (#1064) -- nothing reconstructs it for a
    persisted Run at startup/recovery. This is the shipped resolver that
    closes that gap.

    What it reconstructs: the frozen membership/battle-capacity plan (durable
    Run provenance, #1065), the *default* config/harness this app always uses
    for a cycle (``services.evolution._run_one_cycle_locked`` hardcodes both),
    and the live ``PopulationStore``/``EloTournament`` restored by the Evolve
    service from its durable domain snapshot and publication journal. Startup
    wires the configured durable store and calls
    ``restore_or_initialize_domain_state`` before recovery. A process with no
    durable store/snapshot may initialize a fresh domain, but that domain
    cannot satisfy a stranded Run's frozen membership and recovery fails
    closed; the resolver does not treat fresh state as reconstructed state.

    Rather than silently resuming against a *fabricated* fresh population/
    tournament (which would corrupt the domain with a different logical
    population under the same Run), this raises :class:`EvolveRecoveryBlocked`
    whenever the required restored state or exact membership is unavailable
    in this process.
    What the shared recovery seam (``maistro.graph.durable_runs.recovery``)
    does with that failure depends on which half of recovery called it:

    * ``resume_due_graph_runs`` (a RUNNING/WAITING Run whose Attempt lease or
      timed wait has elapsed -- the crash-mid-node case this issue is really
      about) defers resolver construction into the executor's own failure
      boundary (``_lazy_resolver``), which turns this into a terminal FAILED
      Run carrying a stable, sanitized diagnostic. Never an indefinite hang.
    * ``recover_queued_graph_runs`` (a Run stranded before its first NodeRun
      even started) calls the resolver eagerly and, finding nothing yet
      claimed, isolates the failure as candidate-local and leaves the Run
      QUEUED for a later tick -- the identical documented contract the
      legacy DAG adapter's own resolver already gets there. That is a
      bounded, observable retry (logged every tick), not silent progress and
      never resumption against the wrong population; it resolves itself once
      this process's Evolve service finishes starting, or stays visibly
      retried (never faked as success) if it never will.

    Either way, only a process that still holds the exact frozen membership
    this Run was admitted against may resume it; every other process
    (including a genuine second replica) fails closed the same way, which is
    what keeps concurrent recovery attempts from two replicas from both
    publishing the same NodeRun mutation.
    """
    from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle
    from maistro_evolve.harness import EvalHarness
    from services.evolution import EvolutionServiceNotStarted, get_evolution_service

    graph = run.graph.materialize()
    membership_ids = [str(item) for item in run.provenance.get("evolve_membership_ids") or []]
    if not membership_ids:
        membership_ids = [str(item) for item in graph.metadata.get("evolve_membership_ids") or []]
    battle_slots = run.provenance.get("evolve_battle_capacity")
    if battle_slots is None:
        battle_slots = graph.metadata.get("evolve_battle_capacity")
    if battle_slots is None:
        battle_slots = len(membership_ids) // 2

    try:
        service = get_evolution_service()
    except EvolutionServiceNotStarted as exc:
        raise EvolveRecoveryBlocked(
            f"Evolve Run {run.run_id!r} cannot be recovered: the Evolve service has not "
            "started in this process"
        ) from exc

    if run.provenance.get("search_mode") == _PACK_SEARCH_MODE:
        return _pack_recovery_resolver(run, service)

    population = service.population
    tournament = service.tournament
    if population is None or tournament is None:
        raise EvolveRecoveryBlocked(
            f"Evolve Run {run.run_id!r} cannot be recovered: this process has no live "
            "population/tournament domain state"
        )

    missing = [genome_id for genome_id in membership_ids if population.get(genome_id) is None]
    # The live membership must equal the frozen plan exactly, not merely
    # contain it (#1064). ``_apply_finalize_mutations`` operates over
    # ``population.list_all()`` wholesale -- cull/breed/self-improve/migrate
    # all see every genome currently in the store, never just the ones this
    # Run's node resolver was handed. On the live path that is safe only
    # because ``_cycle_lock`` keeps ``seed_population``/a later cycle from
    # adding genomes while a cycle is in flight; recovery holds that same
    # lock (see the module-level docstring above), but a seed request that
    # landed and released the lock *before* a stranded Run was noticed can
    # still have added genomes this Run's plan never admitted. Accepting
    # that drift here would let recovered finalization cull, breed from,
    # self-improve, or migrate genomes that were never part of this Run.
    live_ids = {str(genome.id) for genome in population.list_all()}
    extra = sorted(live_ids - set(membership_ids))
    finalize_committed = run.run_id in service.committed_finalize_run_ids
    if (missing or extra) and finalize_committed:
        # This Run's own finalize durably committed (#1064): the marker is
        # written BEFORE the finalize Attempt can terminalize, so the worst
        # finalization crash window leaves a restored population that IS the
        # Run's committed post-finalize domain — culled members legitimately
        # missing, bred/migrated members legitimately extra. Refusing here
        # would strand committed evidence behind an unterminal Attempt
        # forever; the remaining work is exactly the idempotent finalize
        # replay, whose durable marker returns the committed output without
        # re-mutating anything. Drift from any OTHER source is still refused:
        # the marker carries this Run's run_id, matched from the ledger.
        logger.info(
            "evolve_recovery_committed_finalize: Run %s membership diverged from its frozen "
            "plan (missing=%d extra=%d) but its finalize publication is durably committed; "
            "resuming over the committed domain",
            run.run_id,
            len(missing),
            len(extra),
        )
        missing = []
        extra = []
    if missing:
        raise EvolveRecoveryBlocked(
            f"Evolve Run {run.run_id!r} cannot be recovered: this process's live population "
            f"is missing {len(missing)} of its {len(membership_ids)} frozen member genome(s) "
            "-- it is not the population this Run was admitted against"
        )
    if extra:
        raise EvolveRecoveryBlocked(
            f"Evolve Run {run.run_id!r} cannot be recovered: this process's live population "
            f"has {len(extra)} genome(s) outside its {len(membership_ids)} frozen member "
            "genome(s) -- a later seed or cycle added members after this Run was admitted, "
            "and recovered finalization must never touch genomes that were not part of this "
            "Run's plan"
        )

    config = EvolutionConfig(self_improve=True, self_improve_top_n=3)
    harness = EvalHarness(benchmark_fidelity="proxy")
    # getattr, not the property: an archive-less service (double or a service
    # initialized before M4-A6) recovers exactly as pre-archive runs did —
    # archiving is optional domain state, never a recovery prerequisite.
    archive = getattr(service, "archive", None)
    cycle = EvolutionCycle(harness=harness, tournament=tournament, archive=archive)
    llm_call = service.build_llm_call()
    workspace_id = str(
        getattr(run, "workspace_id", None) or getattr(graph, "workspace_id", "") or ""
    )

    return _resolver(
        cycle=cycle,
        population=population,
        config=config,
        llm_call=llm_call,
        membership_ids=membership_ids,
        battle_slots=battle_slots,
        domain_store=getattr(service, "domain_store", None),
        workspace_id=workspace_id,
        # The same logical-cycle pairing seed admission used (#1064),
        # derived from the durable Run facts — never from this process's
        # memory — so a pair plan re-planned under recovery is identical to
        # the one the killed process was computing.
        pair_seed=_pair_seed(workspace_id, run.provenance.get("cycle_number"), membership_ids),
        # Same cumulative count admission captured (#1064): the durable Run
        # provenance's cycle_number, never the fresh recovery cycle's local
        # counter that resets to 1 each process.
        completed_cycles=max(int(run.provenance.get("cycle_number") or 1), 1),
        # A finalize marker found faulted/in_progress is transparently
        # retried ONLY when this process's domain was restored from the
        # durable store (#1064): the restore rebuilt the exact pre-finalize
        # base, so the faulted attempt's partial in-process mutations were
        # compensated by the restart and the sequence re-applies once,
        # logically. A process holding partially-mutated live memory (no
        # restore) still refuses — there the population really is half-
        # mutated under the marker.
        finalize_retry_after_compensation=service.domain_restore is not None,
    )


def _admitted_by_evolve(run: Run) -> bool:
    return run.provenance.get("admission_source") == _ADMISSION_SOURCE


def _current_evolution_service() -> Any | None:
    """The live ``_EvolutionService`` singleton, or ``None`` if not started.

    ``None`` is a real, expected answer here (unlike inside
    ``_recovery_resolver``, which must fail a *candidate* closed): a recovery
    tick that finds no service yet has nothing to serialize against and
    nothing to reconcile -- every candidate it touches will fail closed on
    its own via ``_recovery_resolver`` raising ``EvolveRecoveryBlocked``.
    """
    from services.evolution import EvolutionServiceNotStarted, get_evolution_service

    try:
        return get_evolution_service()
    except EvolutionServiceNotStarted:
        return None


@contextlib.asynccontextmanager
async def _serialized_against_live_cycles(service: Any | None) -> AsyncIterator[None]:
    """Hold the same lock ``seed_population``/a live cycle hold while mutating (#1064).

    Both recovery seams execute evaluate/battle/finalize graph nodes
    immediately, exactly like a live cycle, against the same
    ``PopulationStore``/``EloTournament`` that ``seed_population`` and
    ``_run_one_cycle_locked`` already serialize through
    ``_EvolutionService._cycle_lock``. Without holding that same lock here, a
    recovery tick that overlaps a live cycle or a seed request could
    interleave evaluation, battle, and finalize node execution with culling,
    breeding, and rating updates, corrupting the shared domain state despite
    the normal execution path's own serialization.

    No live service means nothing can mutate through this seam either --
    every candidate's resolver fails closed with ``EvolveRecoveryBlocked``
    before touching any domain object -- so there is nothing to serialize.
    """
    if service is None:
        yield
        return
    async with service.cycle_lock:
        yield


async def _reconcile_recovered_runs(service: Any, run_store: Any, run_ids: Sequence[str]) -> None:
    """Fold recovery's dispositions into the service state ``/evolution/status`` reads (#1064).

    ``recover_queued_graph_runs``/``resume_due_graph_runs`` mutate this
    Run's population/tournament domain state directly but return only a
    count, bypassing the ``cycle_count``/``last_run_id``/``last_run_status``
    bookkeeping ``_run_one_cycle_locked`` performs for a live cycle. Without
    this, a stranded/due Run recovered to a terminal status left
    ``/evolution/status`` reporting the prior cycle's facts, and the next
    live admission could reuse the recovered cycle's ``cycle_number``. Only a
    Run this tick actually attempted (a resolver was built for it) and that
    is now terminal is folded in; a Run left QUEUED/WAITING (isolated for a
    later tick) has nothing new to report.
    """
    for run_id in run_ids:
        run = await run_store.get_run(run_id)
        if run is None or run.status not in TERMINAL_RUN_STATUSES:
            continue
        service.record_recovered_run(run_id, run.status, error=run.error)


def _tracking_recovery_resolver_factory(sink: list[str]) -> Any:
    """Wrap ``_recovery_resolver`` to record which Runs this tick attempted.

    ``node_resolver_factory`` is the only per-candidate seam the shared
    recovery primitive exposes; recording each candidate's ``run_id`` here is
    how the tick later knows which Runs to reconcile status for, without
    changing ``recover_queued_graph_runs``/``resume_due_graph_runs`` (shared
    with the legacy DAG adapter) to return more than a count.
    """

    def factory(run: Run) -> NodeResolver:
        sink.append(run.run_id)
        return _recovery_resolver(run)

    return factory


async def recover_stranded_evolution_runs(*, limit: int = 100) -> int:
    """Recover only canonical Runs admitted by this Evolve adapter (#1064).

    Mirrors ``services.canonical_dag_runner.recover_stranded_dag_runs``: bring
    a Run stranded around checkpoint 1 (admitted QUEUED, never reached
    RUNNING) back onto the executor. Dispositions split along the documented
    ``_recovery_resolver`` seam (see its docstring): a RUNNING/WAITING Run
    this process cannot honestly resume terminalizes FAILED with a stable
    sanitized diagnostic, while a QUEUED candidate the resolver cannot yet
    satisfy here (e.g. the frozen population lives on another replica) is
    isolated as a candidate-local failure and stays QUEUED for a later
    tick -- the same bounded, observable retry contract
    ``recover_queued_graph_runs`` already gives the legacy DAG adapter.
    Such a candidate is never silently resumed, never corrupted into a
    false COMPLETED, and logged on every tick it is skipped (#1064).
    """
    try:
        owner = canonical_execution_owner()
    except CanonicalExecutionUnavailable:
        return 0
    service = _current_evolution_service()
    attempted: list[str] = []
    async with _serialized_against_live_cycles(service):
        if service is not None:
            await service.refresh_committed_finalize_evidence()
        recovered = await recover_queued_graph_runs(
            store=owner.graph_run_store,
            run_store=owner.run_store,
            node_resolver_factory=_tracking_recovery_resolver_factory(attempted),
            eligible=_admitted_by_evolve,
            admission_source=_ADMISSION_SOURCE,
            limit=limit,
            events=owner.event_bus,
            # Held across ticks, mirroring the legacy-DAG wrapper (#1127):
            # the scan is bounded per call, so without one, at least `limit`
            # earlier unrecoverable candidates would be reselected on every
            # tick and starve every later queued Run.
            scan=scan_continuation("recover_queued_graph_runs", owner.run_store),
        )
        if service is not None and attempted:
            await _reconcile_recovered_runs(service, owner.run_store, attempted)
    return recovered


async def wake_due_evolution_runs(*, limit: int = 100) -> int:
    """Wake elapsed Evolve continuations through the canonical resume seam (#1064).

    Mirrors ``services.canonical_dag_runner.wake_due_dag_runs``. The resolver
    is rebuilt per Run from durable facts every time -- which node
    implementation resumes a Run is never this process's memory of a prior
    call, only what the Run itself durably records.
    """
    try:
        owner = canonical_execution_owner()
    except CanonicalExecutionUnavailable:
        return 0
    service = _current_evolution_service()
    attempted: list[str] = []
    async with _serialized_against_live_cycles(service):
        if service is not None:
            await service.refresh_committed_finalize_evidence()
        resumed = await resume_due_graph_runs(
            store=owner.graph_run_store,
            run_store=owner.run_store,
            node_resolver_factory=_tracking_recovery_resolver_factory(attempted),
            eligible=_admitted_by_evolve,
            limit=limit,
            events=owner.event_bus,
            scan=scan_continuation("resume_due_graph_runs", owner.graph_run_store),
        )
        if service is not None and attempted:
            await _reconcile_recovered_runs(service, owner.run_store, attempted)
    return resumed


# ---------------------------------------------------------------------------
# Evidence-gated pack search (#2829, M3-E)
#
# The tournament search above is quarantined behind ``resolve_search_mode``
# with the retirement date recorded in ``services.pack_search``/ADR-088. This
# section is the search that replaces it: one canonical Run per cycle whose
# NodeRuns are propose (pack variants from telemetry and eval failures),
# evaluate (on the eval gates, free/local by default, budget-bounded) and
# promote (by tier, refused without a matching eval hash, ``preferred`` gated
# on a recorded human approval surfaced in Attention). Publication stays on
# the same ``(workspace_id, effect_kind, node_run_id, benchmark)``
# exactly-once key, now under the ``pack.*`` effect kinds; the charter and
# the governed model call are unchanged.
# ---------------------------------------------------------------------------


def resolve_search_mode() -> str:
    """The search mode this deployment runs (ADR-088 retirement path).

    ``EVOLVE_SEARCH_MODE`` selects ``pack`` (the evidence-gated pack search)
    or ``tournament`` (the quarantined Elo search; the default while the pack
    contract closeout recorded in ADR-088 is pending). Unknown values fail
    closed instead of silently falling back to a search the operator did not
    name.
    """
    raw = (os.environ.get(_EVOLVE_SEARCH_MODE_ENV) or "").strip().lower()
    if raw in ("", _TOURNAMENT_SEARCH_MODE):
        return _TOURNAMENT_SEARCH_MODE
    if raw == _PACK_SEARCH_MODE:
        return _PACK_SEARCH_MODE
    raise ValueError(
        f"{_EVOLVE_SEARCH_MODE_ENV}={raw!r} is not a search mode; expected "
        f"{_PACK_SEARCH_MODE!r} or {_TOURNAMENT_SEARCH_MODE!r}"
    )


class PackSearchCycleConfig(BaseModel):
    """The declared inputs of one pack-search cycle.

    Everything here is durable Run provenance: recovery rebuilds the exact
    same config from it instead of trusting process memory.
    """

    trials_per_cycle: int = Field(default=3, ge=1, le=10)
    target_benchmarks: list[str] = Field(default_factory=lambda: ["proxy_ifeval", "proxy_bfcl"])
    tier: PromotionTier = PromotionTier.CANDIDATE
    harness_fidelity: str = "proxy"
    per_trial_reserve_usd: float = Field(default=0.0, ge=0.0)
    telemetry_refs: list[str] = Field(default_factory=list)
    failure_refs: list[str] = Field(default_factory=list)
    seed_materialization: dict[str, Any] = Field(default_factory=dict)
    base_ref: str = ""
    changes_catalog: list[dict[str, Any]] = Field(default_factory=list)
    # The correction recorded when a human rejection reopened the cadence
    # (#2870, Codex review): declared cycle input, durable in Run provenance,
    # consumed by the propose node so the next generation reflects it.
    rejection_correction: str = ""


class _PackProposeInput(BaseModel):
    telemetry_refs: list[str] = Field(default_factory=list)
    failure_refs: list[str] = Field(default_factory=list)


class _PackProposeOutput(BaseModel):
    trial_ids: list[str] = Field(default_factory=list)
    trial_count: int
    has_trials: bool


class _PackEvaluateInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trial_ids: list[str] = Field(default_factory=list)
    trial_index: int


class _PackEvaluateOutput(BaseModel):
    # Deliberately omits trial_index: canonical predecessor outputs override a
    # successor's static inputs, so emitting it would make evaluate N+1 inherit
    # evaluate N's index instead of its own Graph parameter.
    trial_ids: list[str] = Field(default_factory=list)
    trial_count: int
    trial_id: str = ""
    evaluated: bool
    benchmark: str = ""
    score: float = 0.0
    eval_hash: str = ""
    cost_usd: float = 0.0
    skip_reason: str = ""
    has_more: bool = False


class _PackPromoteInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    trial_ids: list[str] = Field(default_factory=list)
    trial_count: int = 0


class _PackPromoteOutput(BaseModel):
    promotion_ids: list[str] = Field(default_factory=list)
    refusal_count: int = 0
    pending_approval_ids: list[str] = Field(default_factory=list)
    budget_exhausted: bool = False
    budget_stop_reason: str = ""


class _PackSearchWork:
    """Cycle-scoped context shared by the pack search node implementations."""

    def __init__(
        self,
        *,
        domain: Any,
        config: PackSearchCycleConfig,
        harness: Any,
        llm_call: Any,
        domain_store: Any,
        workspace_id: str,
    ) -> None:
        self.domain = domain
        self.config = config
        self.harness = harness
        self.llm_call = llm_call
        self.domain_store = domain_store
        self.workspace_id = workspace_id
        self.objective_version = (
            "pack-objective-v1:"
            + content_digest(
                {
                    "benchmarks": sorted(config.target_benchmarks),
                    "fidelity": config.harness_fidelity,
                    "tier": config.tier.value,
                }
            )[:16]
        )

    def now(self) -> str:
        return self.domain._clock()


async def _publish_pack_effect(
    work: _PackSearchWork,
    ctx: NodeContext,
    effect_kind: str,
    benchmark: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Exactly-once pack publication under the shared domain-store key.

    Returns the winning payload: ours when this call won the insert, the
    stored winner's when a concurrent/recovering Attempt of the same logical
    NodeRun published first. Publication stays keyed by
    ``(workspace_id, effect_kind, node_run_id, benchmark)`` — the same key
    every other Evolve publisher races on (#2829)."""
    durable = work.domain_store
    if durable is None:
        return payload
    workspace_id = str(work.workspace_id)
    inserted = await durable.record_pack_publication(
        workspace_id,
        effect_kind,
        EvolveDomainPublication(
            effect_kind=effect_kind,
            node_run_id=ctx.node_run_id,
            benchmark=benchmark,
            attempt_id=ctx.attempt_id,
            run_id=ctx.run_id,
            payload=payload,
        ),
    )
    if inserted:
        return payload
    found = await durable.find_pack_publication(
        workspace_id, effect_kind, ctx.node_run_id, benchmark
    )
    if found is None or found.run_id != ctx.run_id:
        raise EvolveRecoveryBlocked(
            f"pack {effect_kind!r} publication for NodeRun {ctx.node_run_id!r} is missing "
            "or incompatible with the recovering Run"
        )
    return found.payload


class _PackProposeNode(BaseNode[_PackProposeInput, _PackProposeOutput]):
    kind: ClassVar[str] = _PACK_PROPOSE_KIND
    input_schema: ClassVar[type[BaseModel]] = _PackProposeInput
    output_schema: ClassVar[type[BaseModel]] = _PackProposeOutput
    display_name: ClassVar[str] = "Propose pack trials"
    description: ClassVar[str] = (
        "Propose pack variants from telemetry and eval failures; publish them "
        "exactly once before adopting them into the search domain."
    )

    def __init__(self, work: _PackSearchWork) -> None:
        self._work = work

    async def _execute(self, inputs: _PackProposeInput, ctx: NodeContext) -> _PackProposeOutput:
        config = self._work.config
        trial_ids = [
            f"{ctx.run_id}-trial-{index}" for index in range(1, config.trials_per_cycle + 1)
        ]
        trials = build_proposed_trials(
            pack_id=self._work.domain.pack_id,
            base_ref=config.base_ref,
            trial_ids=trial_ids,
            telemetry_refs=config.telemetry_refs,
            failure_refs=config.failure_refs,
            seed_materialization=config.seed_materialization,
            changes_catalog=config.changes_catalog,
            created_at=self._work.now(),
            rejection_correction=config.rejection_correction,
        )
        winner = await _publish_pack_effect(
            self._work,
            ctx,
            PACK_EFFECT_PROPOSE,
            "",
            {"trials": [trial.model_dump() for trial in trials]},
        )
        self._work.domain.apply_publication(PACK_EFFECT_PROPOSE, winner)
        adopted = [PackTrial.model_validate(item) for item in winner.get("trials", [])]
        return _PackProposeOutput(
            trial_ids=[trial.trial_id for trial in adopted],
            trial_count=len(adopted),
            has_trials=bool(adopted),
        )


class _PackEvaluateNode(BaseNode[_PackEvaluateInput, _PackEvaluateOutput]):
    kind: ClassVar[str] = _PACK_EVALUATE_KIND
    input_schema: ClassVar[type[BaseModel]] = _PackEvaluateInput
    output_schema: ClassVar[type[BaseModel]] = _PackEvaluateOutput
    display_name: ClassVar[str] = "Evaluate pack trial"
    description: ClassVar[str] = (
        "Evaluate one pack trial on the eval gates through the governed model "
        "seam; charge the budget ledger first and publish the evidence with "
        "its eval hashes exactly once."
    )

    def __init__(self, work: _PackSearchWork) -> None:
        self._work = work

    async def _execute(self, inputs: _PackEvaluateInput, ctx: NodeContext) -> _PackEvaluateOutput:
        trial_count = len(inputs.trial_ids)
        has_more = inputs.trial_index < trial_count
        if inputs.trial_index > len(inputs.trial_ids):
            raise ValueError(
                f"pack evaluate node {inputs.trial_index} has no trial: its graph "
                f"parameter indexes past the {len(inputs.trial_ids)} proposed trial(s)"
            )
        trial_id = inputs.trial_ids[inputs.trial_index - 1]

        # Process-loss recovery creates a fresh Attempt beneath the same
        # NodeRun. If the prior process published the evidence but died before
        # its Attempt could terminalize, the durable publication is the
        # idempotency key: adopt it instead of evaluating (and charging) again.
        durable = self._work.domain_store
        if durable is not None:
            published = await durable.find_pack_publication(
                str(self._work.workspace_id),
                PACK_EFFECT_EVALUATION,
                ctx.node_run_id,
                "",
            )
            if published is not None and published.run_id == ctx.run_id:
                self._work.domain.apply_publication(PACK_EFFECT_EVALUATION, published.payload)
                return _evaluation_output(
                    self._work,
                    published.payload,
                    inputs.trial_ids,
                    trial_count,
                    has_more,
                )

        trial = self._work.domain.trial(trial_id)
        if trial is None:
            raise EvolveRecoveryBlocked(
                f"pack trial {trial_id!r} is absent from this process's search domain; "
                "evaluation cannot proceed against a fabricated trial"
            )
        reserve = self._work.config.per_trial_reserve_usd
        reserve_reason = f"evaluate pack trial {trial_id} on {self._work.config.target_benchmarks}"
        budget = self._work.domain.budget
        if not budget.can_afford(reserve):
            # The truthful stop: the ledger cannot afford the reserve, the
            # trial is not evaluated, and the reason is recorded on this
            # NodeRun's durable output for every later inspection.
            return _PackEvaluateOutput(
                trial_ids=inputs.trial_ids,
                trial_count=trial_count,
                trial_id=trial_id,
                evaluated=False,
                skip_reason=budget.refusal_reason(reserve, reserve_reason),
                has_more=has_more,
            )

        working_payload = trial.materialization
        from maistro_evolve.harness import evidence_method
        from maistro_evolve.types import PipelineGenome

        working = PipelineGenome.model_validate(working_payload)
        working.id = trial_id
        with _model_call_context(self._work.llm_call, ctx) as bound_llm:
            results = await self._work.harness.evaluate_genome(
                working,
                self._work.config.target_benchmarks,
                bound_llm,
            )
        evidence = build_trial_evidence(
            trial=trial,
            benchmark_results=[
                {
                    "benchmark": result.benchmark,
                    "score": result.score,
                    "samples": result.samples_evaluated,
                    "method": evidence_method(result),
                    "cost_usd": result.cost_usd,
                }
                for result in results
            ],
            objective_version=self._work.objective_version,
            fidelity=getattr(self._work.harness, "fidelity", "proxy"),
            run_id=ctx.run_id,
            node_run_id=ctx.node_run_id,
            attempt_id=ctx.attempt_id,
            measured_at=self._work.now(),
        )
        requests = build_promotion_requests(
            evidence=evidence,
            tier=self._work.config.tier,
            requested_at=self._work.now(),
        )
        # The recorded spend is part of the published effect: the winner of the
        # exactly-once fence applies the charge once, and a restart replays it
        # from the journal, so the ledger a restarted process reconstructs is
        # the ledger the live process recorded.
        charge = BudgetEntry(
            amount_usd=reserve,
            reason=reserve_reason,
            charged_at=self._work.now(),
        )
        winner = await _publish_pack_effect(
            self._work,
            ctx,
            PACK_EFFECT_EVALUATION,
            "",
            {
                "evidence": evidence.model_dump(),
                "promotion_requests": [request.model_dump() for request in requests],
                "budget_charge": charge.model_dump(),
            },
        )
        self._work.domain.apply_publication(PACK_EFFECT_EVALUATION, winner)
        return _evaluation_output(self._work, winner, inputs.trial_ids, trial_count, has_more)


def _evaluation_output(
    work: _PackSearchWork,
    payload: Mapping[str, Any],
    trial_ids: list[str],
    trial_count: int,
    has_more: bool,
) -> _PackEvaluateOutput:
    """The NodeRun output for one evaluation, from the winning payload."""
    evidence_payload = payload.get("evidence") or {}
    results = evidence_payload.get("results") or []
    best = max(results, key=lambda item: float(item.get("score", 0.0)), default=None)
    return _PackEvaluateOutput(
        trial_ids=list(trial_ids),
        trial_count=trial_count,
        trial_id=str(evidence_payload.get("trial_id", "")),
        evaluated=bool(results),
        benchmark=str(best.get("benchmark", "")) if best else "",
        score=float(best.get("score", 0.0)) if best else 0.0,
        eval_hash=str(best.get("eval_hash", "")) if best else "",
        cost_usd=sum(float(item.get("cost_usd", 0.0)) for item in results),
        has_more=has_more,
    )


class _PackPromoteNode(BaseNode[_PackPromoteInput, _PackPromoteOutput]):
    kind: ClassVar[str] = _PACK_PROMOTE_KIND
    input_schema: ClassVar[type[BaseModel]] = _PackPromoteInput
    output_schema: ClassVar[type[BaseModel]] = _PackPromoteOutput
    display_name: ClassVar[str] = "Promote pack trials"
    description: ClassVar[str] = (
        "Promote pack trials by tier under the evidence gates: refused without "
        "a matching eval hash; a preferred promotion needs a recorded human "
        "approval surfaced in Attention."
    )

    def __init__(self, work: _PackSearchWork) -> None:
        self._work = work

    async def _execute(self, inputs: _PackPromoteInput, ctx: NodeContext) -> _PackPromoteOutput:
        domain = self._work.domain
        outcomes: list[dict[str, Any]] = []
        for request in domain.unresolved_promotion_requests():
            outcomes.append(
                domain.resolve_promotion_request(
                    request,
                    run_id=ctx.run_id,
                    node_run_id=ctx.node_run_id,
                    attempt_id=ctx.attempt_id,
                    promoted_at=self._work.now(),
                )
            )
        winner = await _publish_pack_effect(
            self._work,
            ctx,
            PACK_EFFECT_PROMOTION,
            "",
            {"outcomes": outcomes},
        )
        domain.apply_publication(PACK_EFFECT_PROMOTION, winner)

        # End-of-cycle domain boundary (#2829): the committed pack snapshot is
        # the compensation base the next process restores; it carries the
        # journal head at capture, so replay applies exactly the rows after it.
        await _capture_pack_domain_snapshot(
            domain_store=self._work.domain_store,
            workspace_id=str(self._work.workspace_id),
            run_id=ctx.run_id,
            kind=PACK_SNAPSHOT_KIND_COMMITTED,
            domain=domain,
        )

        resolved = winner.get("outcomes") or []
        promotion_ids = [
            str(item["promotion"]["promotion_id"]) for item in resolved if item.get("promotion")
        ]
        pending_ids = [
            str(item["approval_request"]["request_id"])
            for item in resolved
            if item.get("approval_request")
        ]
        budget = domain.budget
        exhausted = not budget.can_afford(self._work.config.per_trial_reserve_usd)
        stop_reason = (
            f"budget exhausted: charged ${budget.spent_usd:.4f} of the "
            f"${budget.budget_usd:.4f} budget; remaining "
            f"${budget.remaining_usd:.4f}"
            if exhausted
            else ""
        )
        return _PackPromoteOutput(
            promotion_ids=promotion_ids,
            refusal_count=sum(1 for item in resolved if item.get("refusal")),
            pending_approval_ids=pending_ids,
            budget_exhausted=exhausted,
            budget_stop_reason=stop_reason,
        )


async def _capture_pack_domain_snapshot(
    *,
    domain_store: Any,
    workspace_id: str,
    run_id: str,
    kind: str,
    domain: Any,
) -> None:
    """Capture the pack domain boundary into the shared durable snapshot table."""
    if domain_store is None:
        return
    snapshot = EvolveDomainSnapshot(
        version=1,
        workspace_id=workspace_id,
        run_id=run_id,
        kind=kind,
        pack_state=domain.export_state(),
        last_pack_seq=await _pack_journal_head(domain_store, workspace_id),
    )
    await domain_store.save_snapshot(snapshot)


async def _pack_journal_head(domain_store: Any, workspace_id: str) -> int:
    """The pack publication journal head, 0 when no store backs this deployment."""
    if domain_store is None:
        return 0
    return int(await domain_store.pack_journal_head(workspace_id))


def _build_pack_search_graph(
    *,
    workspace_id: str,
    project_id: str,
    trials_per_cycle: int,
) -> Graph:
    """One canonical Run: propose -> evaluate (per trial slot) -> promote."""
    nodes: list[Node] = [
        Node(
            node_id="evolve-pack-propose",
            node_type=_PACK_PROPOSE_KIND,
            name="Propose pack trials",
        )
    ]
    edges: list[Edge] = []
    evaluate_ids: list[str] = []
    for index in range(1, trials_per_cycle + 1):
        node_id = f"evolve-pack-evaluate-{index}"
        evaluate_ids.append(node_id)
        nodes.append(
            Node(
                node_id=node_id,
                node_type=_PACK_EVALUATE_KIND,
                name=f"Evaluate pack trial {index}",
                parameters={"trial_index": index},
            )
        )
    promote_id = "evolve-pack-promote"
    nodes.append(
        Node(
            node_id=promote_id,
            node_type=_PACK_PROMOTE_KIND,
            name="Promote pack trials",
        )
    )
    first_evaluate = evaluate_ids[0]
    edges.append(
        Edge(
            from_node="evolve-pack-propose", to_node=first_evaluate, condition="has_trials == True"
        )
    )
    edges.append(
        Edge(
            from_node="evolve-pack-propose",
            to_node=promote_id,
            condition="has_trials == False",
        )
    )
    for left, right in pairwise(evaluate_ids):
        edges.append(Edge(from_node=left, to_node=right, condition="has_more == True"))
    for node_id in evaluate_ids:
        edges.append(Edge(from_node=node_id, to_node=promote_id, condition="has_more == False"))
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="Evolve pack search cycle",
        nodes=nodes,
        edges=edges,
        metadata={
            "entry_node": "evolve-pack-propose",
            "execution_owner": "canonical_run",
            "product": "evolve",
            "search_mode": _PACK_SEARCH_MODE,
            "evolve_pack_trials_per_cycle": trials_per_cycle,
        },
    )


def _pack_resolver(
    *,
    domain: Any,
    config: PackSearchCycleConfig,
    harness: Any,
    llm_call: Any,
    domain_store: Any,
    workspace_id: str,
) -> NodeResolver:
    """Resolve the pack search node implementations for one cycle Run."""
    work = _PackSearchWork(
        domain=domain,
        config=config,
        harness=harness,
        llm_call=llm_call,
        domain_store=domain_store,
        workspace_id=workspace_id,
    )
    propose = _PackProposeNode(work)
    evaluate = _PackEvaluateNode(work)
    promote = _PackPromoteNode(work)

    def resolve(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
        spec = next((item for item in graph.nodes if item.node_id == node_id), None)
        if spec is None:
            raise KeyError(f"unknown pack search graph node {node_id!r}")
        if spec.node_type == _PACK_PROPOSE_KIND:
            return propose
        if spec.node_type == _PACK_EVALUATE_KIND:
            return evaluate
        if spec.node_type == _PACK_PROMOTE_KIND:
            return promote
        raise KeyError(f"unsupported pack search node type {spec.node_type!r}")

    return resolve


async def run_canonical_pack_search_cycle(
    *,
    domain: Any,
    config: PackSearchCycleConfig | None = None,
    harness: Any | None = None,
    llm_call: Any = None,
    actor_principal_id: str | None = None,
    cycle_number: int | None = None,
    container: Any | None = None,
    domain_store: Any = None,
    parent_run_id: str | None = None,
) -> DurableRunRecord:
    """Execute one evidence-gated pack-search cycle as canonical Graph -> Run -> NodeRun -> Attempt work.

    ``domain`` is the :class:`services.pack_search.PackSearchDomain` this
    process restored or initialized (Evolve domain state; the canonical spine
    stays the sole execution authority). ``config`` carries the cycle's
    declared inputs and is persisted in the Run provenance verbatim so a
    recovery process rebuilds the exact resolver. ``harness`` defaults to the
    proxy-fidelity eval gates — free or local inference by default. The
    charter, the governed model call and the exactly-once publication key are
    unchanged from the tournament path.

    ``parent_run_id`` is the stacked-generation dependency edge (#2870): the
    cycle consumes its parent generation's committed evidence through the
    restored domain and is admitted as a canonical child of that Run.
    """
    resolved_config = config or PackSearchCycleConfig()
    owner = canonical_execution_owner(container)
    workspace_id = str(owner.config.workspace_id)
    project = await owner.project_scope_store.root_for_workspace(workspace_id)
    if harness is None:
        from maistro_evolve.harness import EvalHarness

        harness = EvalHarness(benchmark_fidelity=resolved_config.harness_fidelity)

    graph = _build_pack_search_graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        trials_per_cycle=resolved_config.trials_per_cycle,
    )
    provenance = {
        "admission_source": _ADMISSION_SOURCE,
        "executor": "durable_graph",
        "product": "evolve",
        "search_mode": _PACK_SEARCH_MODE,
        "cycle_number": cycle_number,
        "pack_id": domain.pack_id,
        "pack_search_config": resolved_config.model_dump(),
        "evolve_parent_run_id": parent_run_id,
    }
    if parent_run_id is not None:
        # Stacked generations are filed beneath a terminal parent (generation
        # N-1 completed before N is admitted), so the identity-bound
        # post-terminal fact records why (#1621's one designed carve-out).
        provenance["post_terminal_child"] = {
            "parent_run_id": parent_run_id,
            "relation": "evolve-generation",
        }
    admitted = await owner.run_store.create_run(
        graph,
        parent_run_id=parent_run_id,
        actor_principal_id=actor_principal_id,
        provenance=provenance,
        initial_status=RunStatus.QUEUED,
    )
    await _capture_pack_domain_snapshot(
        domain_store=domain_store,
        workspace_id=workspace_id,
        run_id=admitted.run_id,
        kind=PACK_SNAPSHOT_KIND_ADMISSION,
        domain=domain,
    )
    return await run_durable_graph(
        graph,
        store=owner.graph_run_store,
        node_resolver=_pack_resolver(
            domain=domain,
            config=resolved_config,
            harness=harness,
            llm_call=llm_call,
            domain_store=domain_store,
            workspace_id=workspace_id,
        ),
        actor_principal_id=actor_principal_id,
        run_id=admitted.run_id,
        provenance=provenance,
        run_store=owner.run_store,
    )


def _pack_recovery_resolver(run: Run, service: Any) -> NodeResolver:
    """Rebuild the pack search resolver from durable Run facts (#2829).

    The Run's provenance carries the exact ``PackSearchCycleConfig`` admission
    persisted; the search domain must be the one this process restored from
    the durable store — a fabricated fresh domain fails closed exactly like
    the tournament resolver's membership checks.
    """
    from maistro_evolve.harness import EvalHarness

    if getattr(service, "domain_restore", None) is None:
        raise EvolveRecoveryBlocked(
            f"Evolve pack Run {run.run_id!r} cannot be recovered: this process has not "
            "restored its search domain from the durable store"
        )
    domain = getattr(service, "pack_domain", None)
    if domain is None:
        raise EvolveRecoveryBlocked(
            f"Evolve pack Run {run.run_id!r} cannot be recovered: this process has no "
            "pack search domain state"
        )
    config_payload = dict(run.provenance.get("pack_search_config") or {})
    if not config_payload:
        raise EvolveRecoveryBlocked(
            f"Evolve pack Run {run.run_id!r} cannot be recovered: its provenance carries "
            "no pack_search_config"
        )
    config = PackSearchCycleConfig.model_validate(config_payload)
    harness = EvalHarness(benchmark_fidelity=config.harness_fidelity)
    workspace_id = str(
        getattr(run, "workspace_id", None)
        or getattr(run.graph.materialize(), "workspace_id", "")
        or ""
    )
    return _pack_resolver(
        domain=domain,
        config=config,
        harness=harness,
        llm_call=service.build_llm_call(),
        domain_store=getattr(service, "domain_store", None),
        workspace_id=workspace_id,
    )


__all__ = [
    "recover_stranded_evolution_runs",
    "resolve_search_mode",
    "run_canonical_evolution_cycle",
    "run_canonical_pack_search_cycle",
    "wake_due_evolution_runs",
]
