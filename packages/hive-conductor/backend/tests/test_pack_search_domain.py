"""Evidence-gated pack search domain (#2829, M3-E).

The contract under test:

* a trial is a pack variant proposed from telemetry and eval failures
  (deterministically);
* every evaluation stamps a content ``eval_hash`` over its exact inputs, and
  nothing is promoted without a matching eval hash;
* a ``preferred`` promotion requires a recorded human approval surfaced in
  Attention;
* spend is bounded by the budget ledger, which stops with a truthful reason;
* the retired tournament population is archived read-only;
* export/restore and publication replay are exact — a restored domain exports
  the identical state, so restart + replay yield the identical domain state.

These are domain tests: the canonical Run/NodeRun/Attempt mapping lives in
``test_evolution_pack_search.py``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from services.pack_search import (
    PACK_EFFECT_APPROVAL,
    PACK_EFFECT_EVALUATION,
    PACK_EFFECT_PROMOTION,
    PACK_EFFECT_PROPOSE,
    ApprovalRequest,
    BudgetExhausted,
    BudgetLedger,
    PackPromotionRecord,
    PackSearchDomain,
    PackTrial,
    PromotionRefusal,
    PromotionRequest,
    PromotionTier,
    TrialEvidence,
    apply_pack_changes,
    build_approval_decision,
    build_promotion_requests,
    build_proposed_trials,
    build_trial_evidence,
    eval_evidence_hash,
)

pytestmark = pytest.mark.contract("behavioral")

_PACK_ID = "evolve-agent-defaults"
_FIXED_CLOCK = "2026-12-12T00:00:00+00:00"


def _clock() -> str:
    return _FIXED_CLOCK


def _ledger(budget: float = 10.0) -> BudgetLedger:
    return BudgetLedger(budget_usd=budget)


def _domain(budget: float = 10.0) -> PackSearchDomain:
    return PackSearchDomain(pack_id=_PACK_ID, budget=_ledger(budget), clock=_clock)


def _seed_materialization() -> dict[str, Any]:
    return {
        "id": "seed",
        "name": "seed",
        "topology": {
            "nodes": [
                {
                    "id": "n1",
                    "role": "worker",
                    "strategy": "react",
                    "model": "test-model",
                    "temperature": 0.4,
                    "max_tokens": 512,
                    "system_prompt": "seed prompt",
                    "max_tool_rounds": 3,
                    "fixer": None,
                }
            ],
            "edges": [],
            "entry_node": "n1",
            "max_cycles": 1,
            "beam_width": 1,
            "use_scout": False,
        },
        "eval_weights": {},
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-01T00:00:00+00:00",
    }


def _catalog() -> list[dict[str, Any]]:
    return [
        {"node_changes": {"n1": {"temperature": 0.6}}},
        {"node_changes": {"n1": {"temperature": 0.2}}},
    ]


def _propose(domain: PackSearchDomain) -> list[PackTrial]:
    trials = build_proposed_trials(
        pack_id=domain.pack_id,
        base_ref="seed",
        trial_ids=["t1", "t2"],
        telemetry_refs=["telemetry:retired_tournament_export"],
        failure_refs=["eval_failure:proxy_ifeval:g1:score=0.250"],
        seed_materialization=_seed_materialization(),
        changes_catalog=_catalog(),
        created_at=_clock(),
    )
    domain.adopt_proposed_trials(trials)
    return trials


def _propose_one(domain: PackSearchDomain) -> PackTrial:
    """One proposed trial: the single-ref window the promotion tests use."""
    trials = build_proposed_trials(
        pack_id=domain.pack_id,
        base_ref="seed",
        trial_ids=["t1"],
        telemetry_refs=[],
        failure_refs=["eval_failure:proxy_ifeval:g1:score=0.250"],
        seed_materialization=_seed_materialization(),
        changes_catalog=_catalog(),
        created_at=_clock(),
    )
    domain.adopt_proposed_trials(trials)
    return trials[0]


def _evaluate(domain: PackSearchDomain, trial: PackTrial, score: float) -> TrialEvidence:
    evidence = build_trial_evidence(
        trial=trial,
        benchmark_results=[
            {
                "benchmark": "proxy_ifeval",
                "score": score,
                "samples": 3,
                "method": "structured-call-match",
                "cost_usd": 0.01,
            }
        ],
        objective_version="pack-objective-v1:test",
        fidelity="proxy",
        run_id="run-1",
        node_run_id="evolve-pack-evaluate-1",
        attempt_id="attempt-1",
        measured_at=_clock(),
    )
    domain.adopt_evidence(evidence)
    return evidence


# --- eval hash ----------------------------------------------------------------


def test_eval_hash_is_deterministic_and_content_bound() -> None:
    kwargs: dict[str, Any] = {
        "trial_id": "t1",
        "benchmark": "proxy_ifeval",
        "score": 0.7,
        "samples": 3,
        "method": "structured-call-match",
        "objective_version": "objective-v1:a",
        "materialization_digest": "digest",
    }
    assert eval_evidence_hash(**kwargs) == eval_evidence_hash(**kwargs)
    for key, value in (
        ("score", 0.8),
        ("samples", 4),
        ("method", "llm-judge"),
        ("objective_version", "objective-v1:b"),
        ("materialization_digest", "other"),
        ("trial_id", "t2"),
        ("benchmark", "proxy_bfcl"),
    ):
        changed = dict(kwargs)
        changed[key] = value
        assert eval_evidence_hash(**changed) != eval_evidence_hash(**kwargs), key


# --- proposals ----------------------------------------------------------------


def test_propose_is_deterministic_from_telemetry_and_eval_failures() -> None:
    first = _propose(_domain())
    second = _propose(_domain())
    assert [trial.model_dump() for trial in first] == [trial.model_dump() for trial in second]
    assert [trial.origin.source for trial in first] == ["telemetry", "eval_failure"]
    assert first[0].origin.evidence_refs == ["telemetry:retired_tournament_export"]
    assert first[1].origin.evidence_refs == ["eval_failure:proxy_ifeval:g1:score=0.250"]
    # The variant actually changed the pack defaults it runs with.
    assert first[0].materialization["topology"]["nodes"][0]["temperature"] == 0.6
    assert first[1].materialization["topology"]["nodes"][0]["temperature"] == 0.2
    assert first[0].materialization_digest != first[1].materialization_digest


def test_propose_without_refs_yields_the_conservative_seed_variant() -> None:
    trials = build_proposed_trials(
        pack_id=_PACK_ID,
        base_ref="seed",
        trial_ids=["t1"],
        telemetry_refs=[],
        failure_refs=[],
        seed_materialization=_seed_materialization(),
        changes_catalog=_catalog(),
        created_at=_clock(),
    )
    assert len(trials) == 1
    assert trials[0].origin.source == "seed"
    # The seed variant runs the pack defaults unchanged.
    assert trials[0].materialization == _seed_materialization()


def test_rejection_correction_rides_every_proposed_trial_origin() -> None:
    """A human rejection's correction is search signal (#2870).

    The correction recorded when a denial reopened the cadence rides in every
    proposed trial's origin detail, so the durable proposal record carries
    the corrective feedback that shaped the cycle — declared input, not just
    a status string. The pure signal stays in ``evidence_refs``.
    """
    correction = "stop dodging the exact-match rule"
    trials = build_proposed_trials(
        pack_id=_PACK_ID,
        base_ref="seed",
        trial_ids=["t1", "t2"],
        telemetry_refs=["telemetry:retired_tournament_export"],
        failure_refs=["eval_failure:proxy_ifeval:g1:score=0.250"],
        seed_materialization=_seed_materialization(),
        changes_catalog=_catalog(),
        created_at=_clock(),
        rejection_correction=correction,
    )
    assert len(trials) == 2
    for trial in trials:
        assert trial.origin.detail.endswith(f"; rejection correction: {correction}")
        assert all(correction not in ref for ref in trial.origin.evidence_refs)


def test_apply_pack_changes_is_pure() -> None:
    seed = _seed_materialization()
    frozen = json.dumps(seed, sort_keys=True)
    merged = apply_pack_changes(seed, {"node_changes": {"n1": {"temperature": 0.9}}})
    assert merged["topology"]["nodes"][0]["temperature"] == 0.9
    assert json.dumps(seed, sort_keys=True) == frozen


# --- promotion evidence gates -------------------------------------------------


def test_promote_refuses_when_the_trial_has_no_evidence() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    refusal = domain.resolve_promotion_request(
        PromotionRequest(
            trial_id=trial.trial_id,
            benchmark="proxy_ifeval",
            eval_hash="whatever",
            tier=PromotionTier.CANDIDATE,
            requested_at=_clock(),
        ),
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    assert "refusal" in refusal
    assert "no evaluation evidence" in refusal["refusal"]["reason"]
    assert "matching eval hash" in refusal["refusal"]["reason"]


def test_promote_refuses_without_a_matching_eval_hash() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    _evaluate(domain, trial, score=0.9)
    mismatched = PromotionRequest(
        trial_id=trial.trial_id,
        benchmark="proxy_ifeval",
        # A claim that carries no recorded evidence: the gate refuses it.
        eval_hash="0" * 64,
        tier=PromotionTier.CANDIDATE,
        requested_at=_clock(),
    )
    payload = domain.resolve_promotion_request(
        mismatched,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    assert "promotion" not in payload
    reason = payload["refusal"]["reason"]
    assert "does not match the recorded evidence" in reason
    assert "matching eval hash" in reason


def test_promote_refuses_a_benchmark_it_never_measured() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    _evaluate(domain, trial, score=0.9)
    payload = domain.resolve_promotion_request(
        PromotionRequest(
            trial_id=trial.trial_id,
            benchmark="proxy_bfcl",
            eval_hash="0" * 64,
            tier=PromotionTier.CANDIDATE,
            requested_at=_clock(),
        ),
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    assert "no recorded evidence for benchmark 'proxy_bfcl'" in payload["refusal"]["reason"]


def test_candidate_promotion_carries_the_full_evidence_record() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    evidence = _evaluate(domain, trial, score=0.9)
    (request,) = build_promotion_requests(
        evidence=evidence, tier=PromotionTier.CANDIDATE, requested_at=_clock()
    )
    payload = domain.resolve_promotion_request(
        request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    record = PackPromotionRecord.model_validate(payload["promotion"])
    assert record.trial_id == trial.trial_id
    assert record.pack_id == _PACK_ID
    assert record.tier is PromotionTier.CANDIDATE
    assert record.benchmark == "proxy_ifeval"
    assert record.score == 0.9
    assert record.samples == 3
    assert record.eval_hash == evidence.results[0].eval_hash
    assert record.objective_version == evidence.objective_version
    assert record.approver is None
    assert record.run_id == "run-1"
    assert record.node_run_id == "evolve-pack-promote"
    assert record.attempt_id == "attempt-1"
    assert record.promoted_at == _FIXED_CLOCK
    domain.adopt_promotion_outcomes(promotion=record, refusal=None, approval_request=None)
    assert domain.promotions() == [record]


# --- preferred tier + human approval -----------------------------------------


def test_preferred_promotion_requires_a_recorded_human_approval() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    evidence = _evaluate(domain, trial, score=0.9)
    (request,) = build_promotion_requests(
        evidence=evidence, tier=PromotionTier.PREFERRED, requested_at=_clock()
    )
    payload = domain.resolve_promotion_request(
        request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    # Refused, and the refusal opens the pending approval Attention projects.
    assert "promotion" not in payload
    assert "human approval" in payload["refusal"]["reason"]
    approval = payload["approval_request"]
    assert approval["status"] == "pending"
    assert approval["trial_id"] == trial.trial_id
    assert approval["eval_hash"] == evidence.results[0].eval_hash

    # Still refused while the approval is only pending.
    domain.adopt_promotion_outcomes(
        promotion=None,
        refusal=PromotionRefusal.model_validate(payload["refusal"]),
        approval_request=None,
    )
    domain.adopt_approval(ApprovalRequest.model_validate(approval))
    assert domain.pending_approvals()
    again = domain.resolve_promotion_request(
        request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-2",
        promoted_at=_clock(),
    )
    assert "promotion" not in again

    # The recorded human decision (durable publication payload) completes it.
    pending = domain.pending_approvals()[0]
    decided = build_approval_decision(
        pending, approved=True, approver="human-1", decided_at=_clock()
    )
    domain.apply_publication(PACK_EFFECT_APPROVAL, {"decision": decided.model_dump()})
    final = domain.resolve_promotion_request(
        request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-3",
        promoted_at=_clock(),
    )
    record = PackPromotionRecord.model_validate(final["promotion"])
    assert record.tier is PromotionTier.PREFERRED
    assert record.approver == "human-1"


def test_an_approved_decision_is_final() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    evidence = _evaluate(domain, trial, score=0.9)
    (request,) = build_promotion_requests(
        evidence=evidence, tier=PromotionTier.PREFERRED, requested_at=_clock()
    )
    payload = domain.resolve_promotion_request(
        request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    pending = ApprovalRequest.model_validate(payload["approval_request"])
    decided = build_approval_decision(
        pending, approved=False, approver="human-1", decided_at=_clock()
    )
    with pytest.raises(ValueError, match="already"):
        build_approval_decision(decided, approved=True, approver="human-2", decided_at=_clock())


# --- budget ledger ------------------------------------------------------------


def test_budget_ledger_bounds_spend_and_names_the_refusal() -> None:
    ledger = BudgetLedger(budget_usd=0.005)
    ledger.charge(0.004, "evaluate pack trial t1", now=_clock())
    assert ledger.spent_usd == pytest.approx(0.004)
    assert ledger.remaining_usd == pytest.approx(0.001)
    with pytest.raises(BudgetExhausted) as excinfo:
        ledger.charge(0.004, "evaluate pack trial t2", now=_clock())
    reason = excinfo.value.reason
    assert "budget exhausted" in reason
    assert "$0.0040" in reason and "$0.0050" in reason
    assert "evaluate pack trial t2" in reason
    # The refused charge is not recorded.
    assert len(ledger.entries) == 1
    assert ledger.can_afford(0.004) is False
    assert ledger.can_afford(0.001) is True


# --- retirement archive -------------------------------------------------------


def test_retired_population_archive_is_read_only() -> None:
    domain = _domain()
    retired = domain.retire_population(
        population=["genome-json-1", "genome-json-2"],
        tournament={"ratings": {"g1": 1000.0}},
        membership_ids=["g1", "g2"],
        retired_from_run_id="run-0",
    )
    assert domain.retired_population is retired
    with pytest.raises(ValueError, match="read-only"):
        domain.retire_population(population=["other"], tournament={}, membership_ids=["x"])
    exported = domain.export_state()
    assert exported["retired_population"]["population"] == ["genome-json-1", "genome-json-2"]


# --- exact serialization / replay --------------------------------------------


def _reference_domain() -> PackSearchDomain:
    """A domain that has lived a full proposal→evaluation→promotion cycle."""
    domain = _domain(budget=0.01)
    trial = _propose_one(domain)
    evidence = _evaluate(domain, trial, score=0.9)
    domain.budget.charge(0.004, "evaluate pack trial t1", now=_clock())
    request = build_promotion_requests(
        evidence=evidence, tier=PromotionTier.CANDIDATE, requested_at=_clock()
    )[0]
    domain.adopt_promotion_requests([request])
    payload = domain.resolve_promotion_request(
        request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    domain.apply_publication(PACK_EFFECT_PROMOTION, payload)
    return domain


def test_export_restore_roundtrip_is_exact() -> None:
    reference = _reference_domain()
    restored = PackSearchDomain.restore_state(reference.export_state(), clock=_clock)
    assert restored.export_state() == reference.export_state()


def test_publication_replay_reconstructs_the_identical_domain() -> None:
    """Replay of the recorded publications rebuilds the live domain exactly.

    This is the restart+replay contract at domain level: the payloads the
    live nodes published are the same payloads a restarted process applies.
    """
    reference = _reference_domain()
    replayed = _domain(budget=0.01)
    for effect_kind, payload in (
        (
            PACK_EFFECT_PROPOSE,
            {"trials": [trial.model_dump() for trial in reference.trials()]},
        ),
        (
            PACK_EFFECT_EVALUATION,
            {
                "evidence": reference.evidence_for("t1").model_dump(),
                "promotion_requests": [
                    item.model_dump() for item in reference.promotion_requests()
                ],
                "budget_charge": reference.budget.entries[0].model_dump(),
            },
        ),
        (
            PACK_EFFECT_PROMOTION,
            {"outcomes": [{"promotion": record.model_dump()} for record in reference.promotions()]},
        ),
    ):
        replayed.apply_publication(effect_kind, payload)
    assert replayed.export_state() == reference.export_state()


def test_replay_refuses_an_unknown_effect_kind() -> None:
    domain = _domain()
    with pytest.raises(ValueError, match="unknown pack effect kind"):
        domain.apply_publication("battle", {})


def test_replay_of_duplicate_proposals_is_idempotent() -> None:
    domain = _domain()
    trials = _propose(domain)
    domain.apply_publication(PACK_EFFECT_PROPOSE, {"trials": [t.model_dump() for t in trials]})
    assert len(domain.trials()) == len(trials)


# --- unresolved-request bookkeeping ------------------------------------------


def test_unresolved_requests_exclude_handled_and_pending_approval_work() -> None:
    domain = _domain()
    trial = _propose_one(domain)
    evidence = _evaluate(domain, trial, score=0.9)
    candidate = build_promotion_requests(
        evidence=evidence, tier=PromotionTier.CANDIDATE, requested_at=_clock()
    )[0]
    preferred_request = PromotionRequest(
        trial_id=trial.trial_id,
        benchmark="proxy_ifeval",
        eval_hash=evidence.results[0].eval_hash,
        tier=PromotionTier.PREFERRED,
        requested_at=_clock(),
    )
    domain.adopt_promotion_requests([candidate, preferred_request])
    unresolved = domain.unresolved_promotion_requests()
    assert candidate in unresolved and preferred_request in unresolved
    # Resolve the candidate: it leaves the queue...
    payload = domain.resolve_promotion_request(
        candidate,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    domain.apply_publication(PACK_EFFECT_PROMOTION, payload)
    unresolved = domain.unresolved_promotion_requests()
    assert candidate not in unresolved
    # ...the preferred one opens its approval and then parks as pending work.
    preferred_payload = domain.resolve_promotion_request(
        preferred_request,
        run_id="run-1",
        node_run_id="evolve-pack-promote",
        attempt_id="attempt-1",
        promoted_at=_clock(),
    )
    domain.apply_publication(PACK_EFFECT_PROMOTION, preferred_payload)
    assert domain.unresolved_promotion_requests() == []
    assert domain.pending_approvals()
