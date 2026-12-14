"""Evidence-gated pack search — the Evolve domain that replaces the tournaments (#2829).

M3-E retires the Elo tournament over ``PipelineGenome`` populations and replaces
the *search* with an evidence-gated search over packs:

* **A trial is a pack variant.** Proposals come from workspace telemetry and
  recorded eval failures, never from a random mutation roll.
* **Evaluation runs on the eval gates** (the proxy benchmark harness — free or
  local inference by default) and stamps every measurement with a content
  ``eval_hash`` over the exact inputs that produced it.
* **Promotion is gated by evidence and tier.** Nothing is promoted without a
  matching eval hash: the promotion request carries the hash it claims to
  promote under and the gate refuses any claim the recorded evidence does not
  corroborate. A ``preferred`` promotion additionally requires a recorded
  human approval (surfaced through Attention).
* **Spend is bounded by the budget ledger.** Evaluation charges the ledger
  before work starts; an exhausted ledger stops the search with a truthful
  reason instead of an obscure failure.
* **The old populations are archived read-only.** The retired tournament
  domain is carried as an immutable export — the seed material for variants —
  and no mutator can change it.

Placement: this module lives beside ``services.evolve_domain_store`` in the
Conductor's Evolve service layer. That store already established the placement
precedent for Evolve-owned durable domain state that the canonical spine
composes with (ADR-088's operational contract); the pack search domain is the
same kind of object. ``maistro_evolve`` keeps ownership of the quarantined
tournament search, the eval harness this module drives, and the durable
snapshot contract; migrating this domain into that package is part of the
pack-contract closeout recorded in ADR-088. The canonical
``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine remains the sole
execution authority — this module holds no scheduler and mints no identity.

Publication discipline: every node follows *pure compute → durable exactly-once
publication → idempotent ``apply_publication``*. Nothing mutates the domain
before the publication fence, the loser of a publication race adopts the
winner's payload, and journal replay applies the same payloads — so restart +
replay yield the identical domain state.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: The retirement date recorded in ADR-088 for the quarantined tournament
#: search. After this date the tournament code path is deleted, not merely
#: flag-gated; until then ``EVOLVE_SEARCH_MODE=tournament`` is the only way to
#: reach it and the pack search is the default search.
TOURNAMENT_RETIREMENT_DATE = "2027-03-31"

#: Snapshot kinds the pack search owns inside the shared Evolve domain store.
PACK_SNAPSHOT_KIND_ADMISSION = "pack_admission"
PACK_SNAPSHOT_KIND_COMMITTED = "pack_committed"
PACK_SNAPSHOT_KINDS = (PACK_SNAPSHOT_KIND_ADMISSION, PACK_SNAPSHOT_KIND_COMMITTED)

#: Effect kinds the pack search publishes under the shared
#: ``(workspace_id, effect_kind, node_run_id, benchmark)`` exactly-once key.
PACK_EFFECT_PROPOSE = "pack.propose"
PACK_EFFECT_EVALUATION = "pack.evaluation"
PACK_EFFECT_PROMOTION = "pack.promotion"
PACK_EFFECT_APPROVAL = "pack.approval"
PACK_EFFECT_KINDS = (
    PACK_EFFECT_PROPOSE,
    PACK_EFFECT_EVALUATION,
    PACK_EFFECT_PROMOTION,
    PACK_EFFECT_APPROVAL,
)

_PACK_STATE_VERSION = 1


class PromotionTier(StrEnum):
    """Pack promotion tiers (the pack contract's tier ladder, #2829).

    ``candidate`` is the evidence-gated default: a full eval evidence record
    promotes a trial as a candidate without human involvement. ``preferred``
    additionally requires a recorded human approval surfaced in Attention —
    winning an evaluation alone never confers it.
    """

    CANDIDATE = "candidate"
    PREFERRED = "preferred"


class TrialOrigin(BaseModel):
    """Where a proposed trial came from (the search is propose-from-evidence)."""

    source: Literal["telemetry", "eval_failure", "seed"]
    detail: str = ""
    evidence_refs: list[str] = Field(default_factory=list)


class PackTrial(BaseModel):
    """One trial: a pack variant with an executable materialization.

    ``changes`` is the declared pack delta this trial carries (the variant of
    the agent defaults it runs with); ``materialization`` is the executable
    ``PipelineGenome`` payload the eval gates actually evaluate. ``pack_id``
    names the pack the trial varies — until the pack contract issue lands its
    closed id enum this is a caller-supplied identifier, recorded verbatim.
    """

    model_config = ConfigDict(frozen=True)

    trial_id: str
    pack_id: str
    name: str
    base_ref: str
    changes: dict[str, Any] = Field(default_factory=dict)
    materialization: dict[str, Any]
    materialization_digest: str
    origin: TrialOrigin
    created_at: str


class EvalGateResult(BaseModel):
    """One benchmark measurement of one trial, with its content eval hash."""

    model_config = ConfigDict(frozen=True)

    benchmark: str
    score: float
    samples: int
    method: str
    cost_usd: float
    eval_hash: str


class TrialEvidence(BaseModel):
    """The full evidence record one evaluation NodeRun produced for one trial."""

    model_config = ConfigDict(frozen=True)

    trial_id: str
    results: list[EvalGateResult]
    objective_version: str
    fidelity: str
    run_id: str
    node_run_id: str
    attempt_id: str
    measured_at: str


class PromotionRequest(BaseModel):
    """A claim that a trial earned promotion, carrying the hash it claims under.

    The request is recorded by the evaluation that produced the evidence; the
    promotion gate is the separate authority that validates the claim. A
    request whose hash no recorded evidence corroborates is refused — that is
    the "nothing is promoted without a matching eval hash" fence.
    """

    model_config = ConfigDict(frozen=True)

    trial_id: str
    benchmark: str
    eval_hash: str
    tier: PromotionTier
    requested_at: str


class PackPromotionRecord(BaseModel):
    """The full evidence record of one completed pack promotion."""

    model_config = ConfigDict(frozen=True)

    promotion_id: str
    trial_id: str
    pack_id: str
    tier: PromotionTier
    benchmark: str
    score: float
    samples: int
    eval_hash: str
    objective_version: str
    approver: str | None
    run_id: str
    node_run_id: str
    attempt_id: str
    promoted_at: str


class PromotionRefusal(BaseModel):
    """A refused promotion attempt with its truthful reason."""

    model_config = ConfigDict(frozen=True)

    trial_id: str
    tier: PromotionTier
    benchmark: str
    # The claimed hash the refusal answers: the durable record shows what was
    # claimed and why the gate refused it.
    eval_hash: str = ""
    reason: str


class ApprovalRequest(BaseModel):
    """A pending or decided human approval for one ``preferred`` promotion.

    The status vocabulary is an approval record's two-word vocabulary, not a
    second execution lifecycle: the canonical Run/NodeRun/Attempt spine stays
    the only execution state. A pending request is surfaced in Attention; the
    recorded decision is final.
    """

    model_config = ConfigDict(frozen=True)

    request_id: str
    trial_id: str
    benchmark: str
    eval_hash: str
    status: Literal["pending", "approved", "rejected"]
    requested_at: str
    approver: str | None = None
    decided_at: str | None = None


class RetiredPopulation(BaseModel):
    """The archived read-only export of the retired tournament domain.

    Carried as opaque serialized genome/tournament records exactly as
    ``maistro_evolve.durable_snapshot.export_domain_state`` produced them.
    Nothing in this domain mutates it: it is the search's seed material and
    the historical record of what the tournaments left behind.
    """

    model_config = ConfigDict(frozen=True)

    population: list[str] = Field(default_factory=list)
    tournament: dict[str, Any] = Field(default_factory=dict)
    membership_ids: list[str] = Field(default_factory=list)
    retired_at: str
    retired_from_run_id: str = ""


class BudgetEntry(BaseModel):
    """One charged spend against the search budget."""

    model_config = ConfigDict(frozen=True)

    amount_usd: float
    reason: str
    charged_at: str


class BudgetExhausted(Exception):
    """The budget ledger refused a charge; carries the truthful stop reason."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.reason = message


class BudgetLedger(BaseModel):
    """The bounded-spend ledger for one search domain.

    Every evaluation charge is recorded with its reason. A charge that would
    exceed ``budget_usd`` raises :class:`BudgetExhausted` whose reason states
    the spend so far and the refused work — the search stops with a truthful
    reason, never silently.
    """

    budget_usd: float
    spent_usd: float = 0.0
    entries: list[BudgetEntry] = Field(default_factory=list)

    @property
    def remaining_usd(self) -> float:
        return max(self.budget_usd - self.spent_usd, 0.0)

    def can_afford(self, amount_usd: float) -> bool:
        return self.spent_usd + max(amount_usd, 0.0) <= self.budget_usd

    def charge(self, amount_usd: float, reason: str, *, now: str) -> BudgetEntry:
        """Record one spend, or refuse it with the truthful reason."""
        amount = max(float(amount_usd), 0.0)
        if self.spent_usd + amount > self.budget_usd:
            raise BudgetExhausted(
                f"budget exhausted: charged ${self.spent_usd:.4f} of the "
                f"${self.budget_usd:.4f} budget; refusing {reason} "
                f"(needed ${amount:.4f}, remaining ${self.remaining_usd:.4f})"
            )
        entry = BudgetEntry(amount_usd=amount, reason=reason, charged_at=now)
        self.entries.append(entry)
        self.spent_usd = round(self.spent_usd + amount, 6)
        return entry

    def refusal_reason(self, amount_usd: float, reason: str) -> str:
        """The truthful stop reason for a charge that would exceed the budget."""
        amount = max(float(amount_usd), 0.0)
        return (
            f"budget exhausted: charged ${self.spent_usd:.4f} of the "
            f"${self.budget_usd:.4f} budget; refusing {reason} "
            f"(needed ${amount:.4f}, remaining ${self.remaining_usd:.4f})"
        )

    def apply_charge(self, entry: BudgetEntry) -> BudgetEntry:
        """Apply a published charge (replay/winner adoption path).

        The charge was affordability-checked before the work started; applying
        it again through the ledger still fails closed if the journal no
        longer fits the budget, rather than silently inflating recorded
        spend.
        """
        return self.charge(entry.amount_usd, entry.reason, now=entry.charged_at)

    def summary(self) -> dict[str, Any]:
        return {
            "budget_usd": self.budget_usd,
            "spent_usd": self.spent_usd,
            "remaining_usd": self.remaining_usd,
            "charges": len(self.entries),
        }


def content_digest(payload: Mapping[str, Any]) -> str:
    """Stable sha256 over a JSON-able mapping (sorted keys, compact separators)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def eval_evidence_hash(
    *,
    trial_id: str,
    benchmark: str,
    score: float,
    samples: int,
    method: str,
    objective_version: str,
    materialization_digest: str,
) -> str:
    """The content hash binding one measurement to its exact inputs.

    Same evidence recomputes the same hash; any movement in trial identity,
    benchmark, score, sample count, verified method, objective version or the
    materialized variant content changes the hash. Promotion requires the
    request's hash to match the recorded one — that equality is the fence.
    """
    return content_digest(
        {
            "kind": "evolve.pack.eval_evidence.v1",
            "trial_id": trial_id,
            "benchmark": benchmark,
            "score": float(score),
            "samples": int(samples),
            "method": method,
            "objective_version": objective_version,
            "materialization_digest": materialization_digest,
        }
    )


def _deterministic_id(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}-{content_digest(payload)[:12]}"


def _default_clock() -> str:
    return datetime.now(UTC).isoformat()


def apply_pack_changes(
    materialization: Mapping[str, Any], changes: Mapping[str, Any]
) -> dict[str, Any]:
    """Apply a pack delta onto the seed materialization (deep-copied).

    ``node_changes`` patches per-node defaults of the materialized graph by
    node id; any other key overwrites the same top-level field of the
    materialization. Pure: the input mapping is never mutated.
    """
    merged = json.loads(json.dumps(dict(materialization)))
    topology_nodes = merged.get("topology", {}).get("nodes")
    node_changes = changes.get("node_changes")
    if isinstance(node_changes, Mapping) and isinstance(topology_nodes, list):
        for node in topology_nodes:
            if not isinstance(node, dict):
                continue
            patch = node_changes.get(str(node.get("id")))
            if isinstance(patch, Mapping):
                node.update(json.loads(json.dumps(dict(patch))))
    for key, value in changes.items():
        if key == "node_changes":
            continue
        merged[key] = json.loads(json.dumps(value))
    return merged


def build_proposed_trials(
    *,
    pack_id: str,
    base_ref: str,
    trial_ids: Sequence[str],
    telemetry_refs: Sequence[str],
    failure_refs: Sequence[str],
    seed_materialization: Mapping[str, Any],
    changes_catalog: Sequence[Mapping[str, Any]],
    created_at: str,
    rejection_correction: str = "",
) -> list[PackTrial]:
    """Propose pack variants from telemetry and eval failure refs (pure).

    Deterministic: the same refs and catalog produce the same trials. Every
    telemetry/failure ref yields one variant applying the next catalog delta;
    when no refs exist a single seed trial proposes the conservative baseline
    variant so a cycle always has search work. The caller publishes the result
    under the propose exactly-once key before adopting it into the domain.
    """
    # A human rejection's correction (#2870) is search signal: it rides in
    # every proposed trial's origin so the durable proposal record carries
    # the corrective feedback that shaped the cycle.
    correction_detail = (
        f"; rejection correction: {rejection_correction}" if rejection_correction else ""
    )
    trials: list[PackTrial] = []
    refs: list[tuple[Literal["telemetry", "eval_failure"], str]] = [
        ("telemetry", ref) for ref in telemetry_refs
    ] + [("eval_failure", ref) for ref in failure_refs]
    if not refs:
        if not trial_ids:
            return trials
        origin = TrialOrigin(
            source="seed",
            detail="no telemetry or eval-failure refs; conservative baseline variant",
            evidence_refs=[base_ref],
        )
        trials.append(
            PackTrial(
                trial_id=trial_ids[0],
                pack_id=pack_id,
                name="baseline-conservative",
                base_ref=base_ref,
                changes=dict(changes_catalog[0]) if changes_catalog else {},
                materialization=dict(seed_materialization),
                materialization_digest=content_digest(dict(seed_materialization)),
                origin=origin,
                created_at=created_at,
            )
        )
        return trials
    for index, (source, ref) in enumerate(refs):
        if index >= len(trial_ids) or index >= len(changes_catalog):
            break
        delta = changes_catalog[index % len(changes_catalog)]
        materialization = apply_pack_changes(seed_materialization, delta)
        trials.append(
            PackTrial(
                trial_id=trial_ids[index],
                pack_id=pack_id,
                name=f"{source}-variant-{index + 1}",
                base_ref=base_ref,
                changes=dict(delta),
                materialization=materialization,
                materialization_digest=content_digest(materialization),
                origin=TrialOrigin(
                    source=source,
                    detail=f"{ref}{correction_detail}",
                    evidence_refs=[ref],
                ),
                created_at=created_at,
            )
        )
    return trials


def build_trial_evidence(
    *,
    trial: PackTrial,
    benchmark_results: Iterable[Mapping[str, Any]],
    objective_version: str,
    fidelity: str,
    run_id: str,
    node_run_id: str,
    attempt_id: str,
    measured_at: str,
) -> TrialEvidence:
    """Build one evaluation's full evidence record, hashing each measurement.

    Pure: the eval hash is computed from the recorded inputs, so the durable
    publication payload carries exactly the fields replay re-verifies.
    """
    results: list[EvalGateResult] = []
    for item in benchmark_results:
        benchmark = str(item.get("benchmark", ""))
        score = float(item.get("score", 0.0))
        samples = int(item.get("samples", 0))
        method = str(item.get("method", "unverified"))
        results.append(
            EvalGateResult(
                benchmark=benchmark,
                score=score,
                samples=samples,
                method=method,
                cost_usd=float(item.get("cost_usd", 0.0)),
                eval_hash=eval_evidence_hash(
                    trial_id=trial.trial_id,
                    benchmark=benchmark,
                    score=score,
                    samples=samples,
                    method=method,
                    objective_version=objective_version,
                    materialization_digest=trial.materialization_digest,
                ),
            )
        )
    return TrialEvidence(
        trial_id=trial.trial_id,
        results=results,
        objective_version=objective_version,
        fidelity=fidelity,
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        measured_at=measured_at,
    )


def build_promotion_requests(
    *,
    evidence: TrialEvidence,
    tier: PromotionTier,
    requested_at: str,
    benchmarks: Sequence[str] | None = None,
) -> list[PromotionRequest]:
    """One promotion request per measured benchmark (pure).

    The request records the eval hash it claims under — the exact hash the
    promotion gate will demand evidence for.
    """
    wanted = set(benchmarks) if benchmarks is not None else None
    requests: list[PromotionRequest] = []
    for result in evidence.results:
        if wanted is not None and result.benchmark not in wanted:
            continue
        requests.append(
            PromotionRequest(
                trial_id=evidence.trial_id,
                benchmark=result.benchmark,
                eval_hash=result.eval_hash,
                tier=tier,
                requested_at=requested_at,
            )
        )
    return requests


class PackSearchDomain:
    """The Evolve pack-search domain: trials, evidence, promotions, budget.

    Domain state only — execution stays on the canonical spine. Mutators are
    the idempotent ``adopt_*``/``apply_publication`` family the publication
    fence feeds; the pure ``build_*``/``resolve_*`` functions above compute
    what gets published.
    """

    def __init__(
        self,
        *,
        pack_id: str,
        budget: BudgetLedger,
        clock: Callable[[], str] | None = None,
        retired_population: RetiredPopulation | None = None,
    ) -> None:
        self.pack_id = pack_id
        self.budget = budget
        self._clock = clock or _default_clock
        self._retired_population = retired_population
        self._trials: dict[str, PackTrial] = {}
        self._trial_order: list[str] = []
        self._evidence: dict[str, TrialEvidence] = {}
        self._promotion_requests: list[PromotionRequest] = []
        self._promotions: dict[str, PackPromotionRecord] = {}
        self._refusals: list[PromotionRefusal] = []
        self._approvals: dict[str, ApprovalRequest] = {}

    # ------------------------------------------------------------------
    # adoption mutators (idempotent; the publication fence feeds these)
    # ------------------------------------------------------------------

    def adopt_proposed_trials(self, trials: Iterable[PackTrial]) -> None:
        """Adopt proposed trials; existing trial ids are never replaced."""
        for trial in trials:
            if trial.trial_id in self._trials:
                continue
            self._trials[trial.trial_id] = trial
            self._trial_order.append(trial.trial_id)

    def adopt_evidence(self, evidence: TrialEvidence) -> None:
        """Adopt one evaluation's evidence; the trial id is the idempotency key."""
        self._evidence[evidence.trial_id] = evidence

    def adopt_promotion_requests(self, requests: Iterable[PromotionRequest]) -> None:
        """Adopt recorded promotion claims; duplicates by content are dropped."""
        existing = {
            (item.trial_id, item.benchmark, item.eval_hash, item.tier.value)
            for item in self._promotion_requests
        }
        for request in requests:
            key = (request.trial_id, request.benchmark, request.eval_hash, request.tier.value)
            if key in existing:
                continue
            existing.add(key)
            self._promotion_requests.append(request)

    def adopt_promotion_outcomes(
        self,
        *,
        promotion: PackPromotionRecord | None,
        refusal: PromotionRefusal | None,
        approval_request: ApprovalRequest | None,
    ) -> None:
        if promotion is not None:
            self._promotions[promotion.promotion_id] = promotion
        if refusal is not None:
            self._refusals.append(refusal)
        if approval_request is not None:
            self._approvals[approval_request.request_id] = approval_request

    def adopt_approval(self, request: ApprovalRequest) -> None:
        self._approvals[request.request_id] = request

    # ------------------------------------------------------------------
    # promotion gate (pure compute over domain state)
    # ------------------------------------------------------------------

    def promotion_requests(self) -> list[PromotionRequest]:
        return list(self._promotion_requests)

    def unresolved_promotion_requests(self) -> list[PromotionRequest]:
        """Requests neither promoted nor finally refused yet (the promote node's work).

        A preferred-tier refusal is parked, not terminal: once the recorded
        human approval lands, the same request re-enters the queue and the
        gate completes the promotion. Every other refusal (missing evidence,
        hash mismatch) is final — re-running it would produce the same refusal.
        """
        handled = {record.promotion_id for record in self._promotions.values()}
        approved_keys = {
            (item.trial_id, item.eval_hash)
            for item in self._approvals.values()
            if item.status == "approved"
        }
        refused = {
            (item.trial_id, item.benchmark, item.eval_hash, item.tier.value)
            for item in self._refusals
            if (item.trial_id, item.eval_hash) not in approved_keys
        }
        pending_approvals = {
            item.trial_id for item in self._approvals.values() if item.status == "pending"
        }
        unresolved: list[PromotionRequest] = []
        for request in self._promotion_requests:
            key = (request.trial_id, request.benchmark, request.eval_hash, request.tier.value)
            if request.tier is PromotionTier.PREFERRED and request.trial_id in pending_approvals:
                continue
            if _promotion_id_for(request) in handled or key in refused:
                continue
            unresolved.append(request)
        return unresolved

    def resolve_promotion_request(
        self,
        request: PromotionRequest,
        *,
        run_id: str,
        node_run_id: str,
        attempt_id: str,
        promoted_at: str,
    ) -> dict[str, Any]:
        """Resolve one request under the evidence + tier gates (pure).

        Returns the publication payload for one outcome: ``promotion`` (the
        full evidence record), or ``refusal`` (the truthful reason), plus the
        ``approval_request`` a preferred refusal opens. Refusal reasons name
        the failed gate: unknown trial, missing evidence, non-matching eval
        hash, or preferred without a recorded human approval.
        """
        trial = self._trials.get(request.trial_id)
        if trial is None:
            return _refusal_payload(request, f"unknown trial {request.trial_id!r}")
        evidence = self._evidence.get(request.trial_id)
        if evidence is None:
            return _refusal_payload(
                request,
                f"no evaluation evidence recorded for trial {request.trial_id!r}; "
                "nothing is promoted without a matching eval hash",
            )
        gate_result = next(
            (result for result in evidence.results if result.benchmark == request.benchmark),
            None,
        )
        if gate_result is None:
            return _refusal_payload(
                request,
                f"no recorded evidence for benchmark {request.benchmark!r} on trial "
                f"{request.trial_id!r}; nothing is promoted without a matching eval hash",
            )
        if gate_result.eval_hash != request.eval_hash:
            return _refusal_payload(
                request,
                "promotion refused: the claimed eval hash does not match the recorded "
                f"evidence for benchmark {request.benchmark!r} on trial "
                f"{request.trial_id!r}; nothing is promoted without a matching eval hash",
            )
        if request.tier is PromotionTier.PREFERRED:
            approval = self.approval_for(trial_id=request.trial_id, eval_hash=request.eval_hash)
            if approval is None:
                approval_request = ApprovalRequest(
                    request_id=_approval_request_id(request.trial_id, request.eval_hash),
                    trial_id=request.trial_id,
                    benchmark=request.benchmark,
                    eval_hash=request.eval_hash,
                    status="pending",
                    requested_at=self._clock(),
                )
                return {
                    "refusal": PromotionRefusal(
                        trial_id=request.trial_id,
                        tier=request.tier,
                        benchmark=request.benchmark,
                        eval_hash=request.eval_hash,
                        reason=(
                            "preferred promotion requires a recorded human approval surfaced "
                            "in Attention; evaluation evidence alone never confers the "
                            "preferred tier"
                        ),
                    ).model_dump(),
                    "approval_request": approval_request.model_dump(),
                }
        promotion = PackPromotionRecord(
            promotion_id=_promotion_id_for(request),
            trial_id=trial.trial_id,
            pack_id=trial.pack_id,
            tier=request.tier,
            benchmark=request.benchmark,
            score=gate_result.score,
            samples=gate_result.samples,
            eval_hash=gate_result.eval_hash,
            objective_version=evidence.objective_version,
            approver=approval.approver if request.tier is PromotionTier.PREFERRED else None,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            promoted_at=promoted_at,
        )
        return {"promotion": promotion.model_dump()}

    def promotions(self) -> list[PackPromotionRecord]:
        return list(self._promotions.values())

    def refusals(self) -> list[PromotionRefusal]:
        return list(self._refusals)

    # ------------------------------------------------------------------
    # approvals
    # ------------------------------------------------------------------

    def approval_for(self, *, trial_id: str, eval_hash: str) -> ApprovalRequest | None:
        return next(
            (
                item
                for item in self._approvals.values()
                if item.trial_id == trial_id
                and item.eval_hash == eval_hash
                and item.status == "approved"
            ),
            None,
        )

    def pending_approvals(self) -> list[ApprovalRequest]:
        return [item for item in self._approvals.values() if item.status == "pending"]

    def approvals(self) -> list[ApprovalRequest]:
        return list(self._approvals.values())

    def approval_request(self, request_id: str) -> ApprovalRequest | None:
        return self._approvals.get(request_id)

    # ------------------------------------------------------------------
    # retirement archive
    # ------------------------------------------------------------------

    def retire_population(
        self,
        *,
        population: Sequence[str],
        tournament: Mapping[str, Any],
        membership_ids: Sequence[str],
        retired_from_run_id: str = "",
    ) -> RetiredPopulation:
        """Archive the retired tournament domain read-only (once)."""
        if self._retired_population is not None:
            raise ValueError(
                "the retired population archive is already recorded and read-only; "
                "it is never re-archived or mutated"
            )
        self._retired_population = RetiredPopulation(
            population=list(population),
            tournament=dict(tournament),
            membership_ids=list(membership_ids),
            retired_at=self._clock(),
            retired_from_run_id=retired_from_run_id,
        )
        return self._retired_population

    @property
    def retired_population(self) -> RetiredPopulation | None:
        return self._retired_population

    # ------------------------------------------------------------------
    # lookups
    # ------------------------------------------------------------------

    def trials(self) -> list[PackTrial]:
        return [self._trials[trial_id] for trial_id in self._trial_order]

    def trial(self, trial_id: str) -> PackTrial | None:
        return self._trials.get(trial_id)

    def evidence_for(self, trial_id: str) -> TrialEvidence | None:
        return self._evidence.get(trial_id)

    def promotion_request_for_hash(self, eval_hash: str) -> TrialEvidence | None:
        """The evidence record whose eval hash matches ``eval_hash``, if any."""
        for evidence in self._evidence.values():
            for result in evidence.results:
                if result.eval_hash == eval_hash:
                    return evidence
        return None

    # ------------------------------------------------------------------
    # exact serialization / replay
    # ------------------------------------------------------------------

    def export_state(self) -> dict[str, Any]:
        """The exact domain state; a restored domain exports this identically."""
        return {
            "version": _PACK_STATE_VERSION,
            "pack_id": self.pack_id,
            "budget": self.budget.model_dump(),
            "retired_population": (
                self._retired_population.model_dump() if self._retired_population else None
            ),
            "trials": [trial.model_dump() for trial in self.trials()],
            "evidence": [item.model_dump() for item in self._evidence.values()],
            "promotion_requests": [item.model_dump() for item in self._promotion_requests],
            "promotions": [item.model_dump() for item in self._promotions.values()],
            "refusals": [item.model_dump() for item in self._refusals],
            "approvals": [item.model_dump() for item in self._approvals.values()],
        }

    @classmethod
    def restore_state(
        cls, state: Mapping[str, Any], *, clock: Callable[[], str] | None = None
    ) -> PackSearchDomain:
        """Rebuild the exact domain from :meth:`export_state` output."""
        budget = BudgetLedger.model_validate(state["budget"])
        domain = cls(pack_id=str(state["pack_id"]), budget=budget, clock=clock)
        retired = state.get("retired_population")
        if retired:
            domain._retired_population = RetiredPopulation.model_validate(retired)
        for trial_payload in state.get("trials", []):
            trial = PackTrial.model_validate(trial_payload)
            domain._trials[trial.trial_id] = trial
            domain._trial_order.append(trial.trial_id)
        for evidence_payload in state.get("evidence", []):
            evidence = TrialEvidence.model_validate(evidence_payload)
            domain._evidence[evidence.trial_id] = evidence
        domain._promotion_requests = [
            PromotionRequest.model_validate(item) for item in state.get("promotion_requests", [])
        ]
        for promotion_payload in state.get("promotions", []):
            record = PackPromotionRecord.model_validate(promotion_payload)
            domain._promotions[record.promotion_id] = record
        domain._refusals = [
            PromotionRefusal.model_validate(item) for item in state.get("refusals", [])
        ]
        for approval_payload in state.get("approvals", []):
            approval = ApprovalRequest.model_validate(approval_payload)
            domain._approvals[approval.request_id] = approval
        return domain

    def apply_publication(self, effect_kind: str, payload: Mapping[str, Any]) -> None:
        """Apply one durable publication payload (live adopt + journal replay).

        Live nodes and journal replay feed the same payloads through this one
        path, so restart + replay reconstruct the identical domain state.
        Unknown effect kinds are a replay-integrity failure, never a silent
        skip.
        """
        if effect_kind == PACK_EFFECT_PROPOSE:
            self._apply_proposal(payload)
            return
        if effect_kind == PACK_EFFECT_EVALUATION:
            self._apply_evaluation(payload)
            return
        if effect_kind == PACK_EFFECT_PROMOTION:
            self._apply_promotion(payload)
            return
        if effect_kind == PACK_EFFECT_APPROVAL:
            self._apply_approval(payload)
            return
        raise ValueError(f"unknown pack effect kind {effect_kind!r}: replay cannot proceed")

    def _apply_proposal(self, payload: Mapping[str, Any]) -> None:
        self.adopt_proposed_trials(
            PackTrial.model_validate(item) for item in payload.get("trials", [])
        )

    def _apply_evaluation(self, payload: Mapping[str, Any]) -> None:
        evidence_payload = payload.get("evidence")
        if evidence_payload:
            self.adopt_evidence(TrialEvidence.model_validate(evidence_payload))
        self.adopt_promotion_requests(
            PromotionRequest.model_validate(item) for item in payload.get("promotion_requests", [])
        )
        charge_payload = payload.get("budget_charge")
        if charge_payload:
            # The recorded spend is part of the published effect, so a
            # restart replays the exact ledger the live process recorded.
            self.budget.apply_charge(BudgetEntry.model_validate(charge_payload))

    def _apply_promotion(self, payload: Mapping[str, Any]) -> None:
        outcomes = payload.get("outcomes")
        if isinstance(outcomes, list):
            # One promote NodeRun publishes all its request outcomes in a
            # single exactly-once publication.
            for item in outcomes:
                self._apply_promotion_outcome(item)
            return
        self._apply_promotion_outcome(payload)

    def _apply_promotion_outcome(self, payload: Mapping[str, Any]) -> None:
        self.adopt_promotion_outcomes(
            promotion=(
                PackPromotionRecord.model_validate(payload["promotion"])
                if payload.get("promotion")
                else None
            ),
            refusal=(
                PromotionRefusal.model_validate(payload["refusal"])
                if payload.get("refusal")
                else None
            ),
            approval_request=(
                ApprovalRequest.model_validate(payload["approval_request"])
                if payload.get("approval_request")
                else None
            ),
        )

    def _apply_approval(self, payload: Mapping[str, Any]) -> None:
        decision = payload.get("decision")
        if decision:
            self.adopt_approval(ApprovalRequest.model_validate(decision))
            return
        request = payload.get("request")
        if request:
            self.adopt_approval(ApprovalRequest.model_validate(request))
            return
        raise ValueError("pack.approval publication carries neither request nor decision")

    def summary(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "trials": len(self._trials),
            "evaluated": len(self._evidence),
            "promotions": len(self._promotions),
            "refusals": len(self._refusals),
            "pending_approvals": len(self.pending_approvals()),
            "budget": self.budget.summary(),
            "retired_population_size": (
                len(self._retired_population.population) if self._retired_population else 0
            ),
        }


def _promotion_id_for(request: PromotionRequest) -> str:
    return _deterministic_id(
        "pack-promo",
        {
            "trial_id": request.trial_id,
            "benchmark": request.benchmark,
            "eval_hash": request.eval_hash,
            "tier": request.tier.value,
        },
    )


def _approval_request_id(trial_id: str, eval_hash: str) -> str:
    return _deterministic_id("pack-approval", {"trial_id": trial_id, "eval_hash": eval_hash})


def _refusal_payload(request: PromotionRequest, reason: str) -> dict[str, Any]:
    return {
        "refusal": PromotionRefusal(
            trial_id=request.trial_id,
            tier=request.tier,
            benchmark=request.benchmark,
            eval_hash=request.eval_hash,
            reason=reason,
        ).model_dump()
    }


def build_approval_decision(
    request: ApprovalRequest, *, approved: bool, approver: str, decided_at: str
) -> ApprovalRequest:
    """The decided form of one approval request (pure; the decision is final)."""
    if request.status != "pending":
        raise ValueError(
            f"approval request {request.request_id!r} is already {request.status}; "
            "a recorded decision is final"
        )
    return request.model_copy(
        update={
            "status": "approved" if approved else "rejected",
            "approver": approver,
            "decided_at": decided_at,
        }
    )
