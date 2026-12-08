"""Issue #2726 (M7-B8): certification of the merged adoption -> referral funnel.

Rounds 1-7 of this lane recorded BLOCKED because the commercial production
path did not exist. It does now: develop ``e074944a`` ships the trial-offer
flow (B3, #2725, :mod:`maistro.adoption`) and the full-month qualification
evaluator (B6, #2718, :mod:`maistro.referral`), plus the owner-ratified D2
economics (ADR-120826-5aba, #2731). This module stops re-asserting absence
and instead *certifies* the acceptance criteria against that reachable
production behaviour, composed the way the funnel is defined::

    offer_shown -> trial_accepted -> trial_started -> paid activation
                -> [one full paid month] -> reward eligibility

What this module is, and is not
-------------------------------
- It composes production modules; it owns no authority, store, scheduler or
  policy. The billing provider stays the sole authority on money, the
  evaluator stays a pure fold, and the trial flow stays a reader of
  settlement facts.
- It asserts cross-slice facts the per-slice suites cannot see: that a
  decision the trial flow records is the same fact the evaluator reads as
  ``trial_started``; that replayed or concurrent deliveries do not duplicate
  a funnel fact or a reward; that the D2 economics the ADR ratifies are the
  behaviour the engine exhibits.
- Two criteria fail against the merged path today. They are kept as
  ``xfail(strict=True)`` with the reproduction in the reason, so the failure
  is executable evidence rather than prose, and the marker must be removed
  by whoever reconciles it (an ``XPASS`` is a hard failure under ``strict``):

  * **AC2, concurrent acceptance.** ``TrialOfferService.decide`` reads the
    decision store, provisions, then saves
    (``maistro/adoption/service.py`` lines 361 -> 482 -> 389) with no claim
    between the read and the provision. Eight concurrent acceptances of one
    settlement converge on one *record* but provision eight isolated
    workspaces and emit eight ``trial_accepted`` conversion events, so the
    funnel over-counts and the module docstring's "Provisioning runs at most
    once" (line 11) does not hold under interleaving. Replayed events are
    certified separately and do pass.
  * **AC3, mid-cycle cancellation.** ADR-120826-5aba ("Mid-cycle cancellation
    by the referred customer", lines 171-173) says a referred customer who
    cancels mid-month without a refund "still counts: the month was paid and
    not reversed. The qualification stands." The merged evaluator refuses
    with ``terminated_before_month_completed``
    (``maistro/referral/qualification.py`` line 580), pinned by
    ``tests/referral/test_qualification.py`` line 168 from the #2718 issue
    text. The ADR is ``Proposed``, not ``Accepted``, so this module does not
    pick a winner; it records the divergence and leaves the reconciliation
    (amend the ADR to carve out membership termination, or widen B6) to the
    owner.

Criteria that remain unreachable are named, not guessed: self-referral is
the attribution lane's (#2717, unmerged) decision, durable exactly-once
settlement is #2723 (unmerged), and the tenant-policy *authority* that
resolves a promotion mode is #2716 (unmerged). What is reachable for those
criteria — the enforcement seams and the closed vocabularies — is asserted
structurally so a future change cannot quietly move the decision.
"""

from __future__ import annotations

import asyncio
import dataclasses
import itertools
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from maistro.adoption import (
    CanonicalEventDecisionStore,
    ConversionEvent,
    ConversionStage,
    InMemoryTrialDecisionStore,
    PromotionMode,
    ProvisionedAccount,
    SettlementEvidence,
    TrialDecision,
    TrialDecisionKind,
    TrialOfferService,
    TrialProhibitedError,
)
from maistro.events import InMemoryEventStore
from maistro.referral import (
    CHARGEBACK,
    MEMBERSHIP_TERMINATED,
    PAYMENT_REFUNDED,
    PAYMENT_SETTLED,
    REASON_FREE_TRIAL_ONLY,
    REASON_MONTH_NOT_COMPLETE,
    REASON_NO_QUALIFYING_PAYMENT,
    REASON_QUALIFYING_PAYMENT_REVERSED,
    REASON_REVERSED_AFTER_COMPLETION,
    TRIAL_STARTED,
    BillingEvent,
    ReferralQualification,
    evaluate_referral_qualification,
)

# ---------------------------------------------------------------------------
# One fixed funnel timeline, so every assertion is a function of named
# instants rather than of the machine's clock. No trial duration is asserted
# anywhere: that is the open D1 decision (#2708) and the evaluator does not
# model it.
# ---------------------------------------------------------------------------

_T_SETTLED = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_T_OFFER = datetime(2026, 12, 8, 12, 5, tzinfo=UTC)
_T_ACCEPTED = datetime(2026, 12, 8, 12, 10, tzinfo=UTC)
_T_PAID = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
#: The provider stated no period, so the qualifying month is the UTC calendar
#: month starting at the settlement instant (B6 derived-period rule).
_MONTH_END = datetime(2027, 2, 5, 9, 0, tzinfo=UTC)

_SETTLEMENT_ID = "stl-b8-funnel"
_INTERACTION_REF = "int-b8-opaque"
_IDENTITY_REF = "id-b8-participant"
_TRIAL_EVENT = "evt-b8-trial-started"
_PAYMENT_EVENT = "evt-b8-payment-settled"
_PAYMENT_ID = "pay-b8-qualifying"

_CONSENT_VERSION = "adoption-trial-consent-v1"

#: The same instant rendered in other timezones: a replay is a replay.
_PLUS_ONE = timezone(timedelta(hours=1))
_MINUS_FIVE = timezone(timedelta(hours=-5))


class _Provisioner:
    """Fake #2714 seam that counts calls and, optionally, yields like I/O."""

    def __init__(self, *, yields: bool) -> None:
        self.calls = 0
        self._yields = yields

    async def provision_trial_account(
        self, *, verified_identity_ref: str, consent_text_version: str, settlement_id: str
    ) -> ProvisionedAccount:
        self.calls += 1
        if self._yields:
            # A real provisioner crosses the network here; a fake that never
            # suspends hides every interleaving the campaign cares about.
            await asyncio.sleep(0)
        return ProvisionedAccount(account_workspace_id=f"ws-personal-{self.calls}")


class _FunnelSink:
    """Fake #2726 seam: every privacy-safe conversion fact the flow emits."""

    def __init__(self) -> None:
        self.events: list[ConversionEvent] = []

    async def record(self, event: ConversionEvent) -> None:
        self.events.append(event)

    def stages(self) -> list[str]:
        return [event.stage.value for event in self.events]


def _service(
    *,
    store: InMemoryTrialDecisionStore | CanonicalEventDecisionStore | None = None,
    sink: _FunnelSink,
    provisioner: _Provisioner | None = None,
) -> tuple[TrialOfferService, _Provisioner]:
    clock = iter((_T_OFFER, _T_ACCEPTED))
    provisioner = provisioner or _Provisioner(yields=False)
    service = TrialOfferService(
        decision_store=store or InMemoryTrialDecisionStore(),
        receipt_token_secret="b8-receipt-secret",
        pseudonym_salt="b8-pseudonym-salt",
        conversion_sink=sink,
        clock=lambda: next(clock, _T_ACCEPTED),
    )
    return service, provisioner


def _evidence() -> SettlementEvidence:
    return SettlementEvidence(
        settlement_id=_SETTLEMENT_ID,
        interaction_ref=_INTERACTION_REF,
        outcome="approved",
        settled_at=_T_SETTLED,
        settled=True,
    )


async def _accepted_trial_with_sink(*, yields: bool = False) -> tuple[_FunnelSink, TrialDecision]:
    """Run offer -> accept through the production flow; return what it recorded."""
    sink = _FunnelSink()
    provisioner = _Provisioner(yields=yields)
    service, _ = _service(store=None, sink=sink, provisioner=provisioner)
    evidence = _evidence()
    offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
    assert offer is not None
    decision = await service.decide(
        evidence,
        PromotionMode.OPT_IN,
        TrialDecisionKind.ACCEPTED,
        verified_identity_ref=_IDENTITY_REF,
        consent_text_version=offer.consent_text_version,
        consent_acknowledged=True,
        provisioner=provisioner,
    )
    return sink, decision


async def _accepted_trial() -> TrialDecision:
    """The recorded trial acceptance the billing feed is built from."""
    _sink, decision = await _accepted_trial_with_sink()
    return decision


def _accept_kwargs(offer_version: str) -> dict[str, Any]:
    return {
        "verified_identity_ref": _IDENTITY_REF,
        "consent_text_version": offer_version,
        "consent_acknowledged": True,
    }


def _billing_history(decision: TrialDecision) -> list[BillingEvent]:
    """The provider's billing feed for the customer whose trial ``decision`` accepted.

    The accepted trial *is* the ``trial_started`` fact: the flow's recorded
    ``decided_at`` is the instant the evaluator reads. Nothing here is a
    reward, an entitlement or a duration.
    """
    return [
        BillingEvent(event_id=_TRIAL_EVENT, kind=TRIAL_STARTED, occurred_at=decision.decided_at),
        BillingEvent(
            event_id=_PAYMENT_EVENT,
            kind=PAYMENT_SETTLED,
            occurred_at=_T_PAID,
            payment_id=_PAYMENT_ID,
            amount_paid_minor=1999,
            currency="USD",
        ),
    ]


def _reversal(kind: str, at: datetime, event_id: str) -> BillingEvent:
    return BillingEvent(
        event_id=event_id, kind=kind, occurred_at=at, reverses_payment_id=_PAYMENT_ID
    )


# ---------------------------------------------------------------------------
# AC1: production E2E proves no reward before the full paid month.
# ---------------------------------------------------------------------------


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
async def test_ac1_funnel_facts_are_privacy_safe_before_any_billing_is_read() -> None:
    """The measured funnel is the closed conversion vocabulary, nothing else."""
    sink, decision = await _accepted_trial_with_sink()

    assert sink.stages() == [
        ConversionStage.OFFER_SHOWN.value,
        ConversionStage.TRIAL_ACCEPTED.value,
    ]
    for event in sink.events:
        payload = event.to_payload()
        assert set(payload) == {"stage", "occurred_at", "promotion_mode", "pseudonym"}
        serialized = json.dumps(payload)
        for secret in (_IDENTITY_REF, _SETTLEMENT_ID, _INTERACTION_REF, "ws-personal"):
            assert secret not in serialized
    # The pseudonym is the only participant identifier reporting may see, and
    # it is a keyed digest, not the identity reference.
    assert decision.pseudonym is not None and len(decision.pseudonym) == 32
    assert decision.pseudonym != _IDENTITY_REF
    int(decision.pseudonym, 16)


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
@pytest.mark.parametrize(
    ("evaluated_at", "expected_reasons"),
    [
        (_T_OFFER, (REASON_NO_QUALIFYING_PAYMENT,)),  # offer only: no trial, no payment
        (_T_ACCEPTED, (REASON_NO_QUALIFYING_PAYMENT, REASON_FREE_TRIAL_ONLY)),
        (_T_PAID, (REASON_MONTH_NOT_COMPLETE,)),  # paid activation itself
        (_MONTH_END - timedelta(seconds=1), (REASON_MONTH_NOT_COMPLETE,)),
    ],
    ids=["offer", "trial-started", "paid-activation", "one-second-before-month-end"],
)
async def test_ac1_no_reward_is_eligible_before_the_full_paid_month(
    evaluated_at: datetime, expected_reasons: tuple[str, ...]
) -> None:
    """Negative proof: at every earlier funnel stage the verdict is a named refusal."""
    decision = await _accepted_trial()

    verdict = evaluate_referral_qualification(_billing_history(decision), evaluated_at=evaluated_at)

    assert verdict.qualifies_now is False
    assert verdict.month_completed is False
    assert verdict.revoked_at is None
    assert verdict.reasons == expected_reasons
    if evaluated_at >= _T_PAID:
        assert verdict.paid_activation_at == _T_PAID
        assert verdict.month_ends_at == _MONTH_END
        assert verdict.qualifying_event_id == _PAYMENT_EVENT
    else:
        assert verdict.paid_activation_at is None
        assert verdict.month_ends_at is None


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
async def test_ac1_reward_is_eligible_exactly_at_the_exclusive_month_boundary() -> None:
    """Positive proof: the full month, once elapsed and unreversed, is eligible."""
    decision = await _accepted_trial()

    verdict = evaluate_referral_qualification(_billing_history(decision), evaluated_at=_MONTH_END)

    assert verdict.qualifies_now is True
    assert verdict.month_completed is True
    assert verdict.reasons == ()
    assert verdict.revoked_at is None
    assert verdict.paid_activation_at == _T_PAID
    assert verdict.month_ends_at == _MONTH_END
    assert verdict.qualifying_event_id == _PAYMENT_EVENT


# ---------------------------------------------------------------------------
# AC2: no duplicates under concurrent or replayed events.
# ---------------------------------------------------------------------------


@pytest.mark.scope("integration")
async def test_ac2_replayed_and_reordered_deliveries_yield_one_identical_record() -> None:
    """Replays (including other-timezone renderings) and any arrival order agree."""
    decision = await _accepted_trial()
    trial, payment = _billing_history(decision)
    deliveries = [
        trial,
        dataclasses.replace(trial, occurred_at=trial.occurred_at.astimezone(_PLUS_ONE)),
        payment,
        dataclasses.replace(payment, occurred_at=_T_PAID.astimezone(_PLUS_ONE)),
        dataclasses.replace(payment, occurred_at=_T_PAID.astimezone(_MINUS_FIVE)),
    ]
    # Two instants, five deliveries, three timezone renderings: a replay is a replay.
    assert len({event.occurred_at for event in deliveries}) == 2
    assert len({event.occurred_at.utcoffset() for event in deliveries}) == 3

    records = {
        evaluate_referral_qualification(order, evaluated_at=_MONTH_END)
        for order in itertools.permutations(deliveries)
    }

    assert len(records) == 1
    (record,) = records
    assert record.qualifies_now is True
    assert record.qualifying_event_id == _PAYMENT_EVENT
    assert record.ignored_event_ids == (_TRIAL_EVENT, _PAYMENT_EVENT)
    assert record.excluded_future_event_ids == ()
    assert record.reversal_event_ids == ()


@pytest.mark.scope("integration")
@pytest.mark.xfail(
    strict=True,
    reason=(
        "AC2 reproduced against develop e074944a: TrialOfferService.decide reads the "
        "store (service.py:361), provisions (:482) and only then saves (:389) with no "
        "claim in between, so N concurrent acceptances of one settlement provision N "
        "isolated workspaces and emit N trial_accepted conversion events while the "
        "record converges on one identity. Eight concurrent accepts: 8 provisioner "
        "calls, 8 trial_accepted events. Owner: #2725 (B3). Remove this marker with "
        "the fix."
    ),
)
async def test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted() -> None:
    """Concurrent acceptance of one settlement must not duplicate a funnel fact."""
    sink = _FunnelSink()
    provisioner = _Provisioner(yields=True)
    service, _ = _service(
        store=CanonicalEventDecisionStore(InMemoryEventStore()), sink=sink, provisioner=provisioner
    )
    evidence = _evidence()
    offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
    assert offer is not None

    decisions = await asyncio.gather(
        *[
            service.decide(
                evidence,
                PromotionMode.OPT_IN,
                TrialDecisionKind.ACCEPTED,
                provisioner=provisioner,
                **_accept_kwargs(offer.consent_text_version),
            )
            for _ in range(8)
        ]
    )

    # The record converges (idempotent store) — this half holds today.
    assert len({recorded.decision_id for recorded in decisions}) == 1
    assert len({recorded.account_workspace_id for recorded in decisions}) == 1
    # ...but provisioning and the funnel count do not — this half fails today.
    assert provisioner.calls == 1
    assert sink.stages().count(ConversionStage.TRIAL_ACCEPTED.value) == 1


# ---------------------------------------------------------------------------
# AC3: self-referral, refunds, chargebacks and early cancellation.
# ---------------------------------------------------------------------------


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
@pytest.mark.parametrize("kind", [PAYMENT_REFUNDED, CHARGEBACK])
async def test_ac3_reversal_before_vesting_voids_the_reward(kind: str) -> None:
    """A refund or chargeback inside the qualifying month pays nothing (D2 table)."""
    decision = await _accepted_trial()
    reversal = _reversal(kind, at=_T_PAID + timedelta(days=10), event_id=f"evt-b8-{kind}")

    verdict = evaluate_referral_qualification(
        [*_billing_history(decision), reversal], evaluated_at=_MONTH_END
    )

    assert verdict.qualifies_now is False
    assert verdict.month_completed is False
    assert verdict.revoked_at is None
    assert verdict.reasons == (REASON_QUALIFYING_PAYMENT_REVERSED,)
    assert verdict.reversal_event_ids == (reversal.event_id,)
    assert verdict.unmatched_reversal_ids == ()


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
@pytest.mark.parametrize("kind", [PAYMENT_REFUNDED, CHARGEBACK])
async def test_ac3_reversal_after_vesting_revokes_the_completed_month(kind: str) -> None:
    """D2: a post-vesting reversal reverses the reward and keeps the evidence."""
    decision = await _accepted_trial()
    vested = evaluate_referral_qualification(_billing_history(decision), evaluated_at=_MONTH_END)
    assert vested.qualifies_now is True
    reversed_at = _MONTH_END + timedelta(days=3)
    reversal = _reversal(kind, at=reversed_at, event_id=f"evt-b8-late-{kind}")

    verdict = evaluate_referral_qualification(
        [*_billing_history(decision), reversal], evaluated_at=reversed_at + timedelta(hours=1)
    )

    assert verdict.qualifies_now is False
    assert verdict.month_completed is True
    assert verdict.revoked_at == reversed_at
    assert verdict.reasons == (REASON_REVERSED_AFTER_COMPLETION,)
    assert verdict.reversal_event_ids == (reversal.event_id,)


@pytest.mark.scope("unit")
def test_ac3_self_referral_cannot_be_decided_by_the_evaluator_or_the_trial_flow() -> None:
    """Self-referral is #2717's decision; the merged vocabulary cannot make it.

    ADR-120826-5aba assigns the self-referral prohibition to the attribution
    lane (#2717, unmerged). Both merged records are identity-free by
    construction, so neither the evaluator nor the trial flow can grow into a
    second attribution authority without this test noticing.
    """
    billing_fields = {field.name for field in dataclasses.fields(BillingEvent)}
    decision_fields = set(TrialDecision.model_fields)
    forbidden = {"customer", "customer_id", "referrer", "referral", "tenant", "tenant_id", "email"}

    assert not billing_fields & forbidden
    assert not {name for name in decision_fields if name != "pseudonym"} & forbidden
    # The one identifier either record may carry is a keyed pseudonym; the
    # billing vocabulary is closed and has no attribution kind at all.
    assert "pseudonym" in decision_fields
    assert not billing_fields & {"identity", "identity_ref", "workspace_id"}


@pytest.mark.xfail(
    strict=True,
    reason=(
        "AC3 early cancellation: ADR-120826-5aba lines 171-173 ('Mid-cycle cancellation "
        "by the referred customer') say a referred customer who cancels mid-month without "
        "a refund 'still counts: the month was paid and not reversed. The qualification "
        "stands.' The merged evaluator refuses with terminated_before_month_completed "
        "(qualification.py:580, :652), pinned by tests/referral/test_qualification.py:168 "
        "from the #2718 issue text. The ADR is Proposed, so B8 records the divergence "
        "rather than choosing. Remove this marker with the reconciliation."
    ),
)
@pytest.mark.scope("integration")
async def test_ac3_mid_cycle_cancellation_without_refund_keeps_qualification_per_adr_d2() -> None:
    """D2 reading: a paid, un-refunded month that the customer cancelled still counts."""
    decision = await _accepted_trial()
    cancelled = BillingEvent(
        event_id="evt-b8-cancelled-mid-month",
        kind=MEMBERSHIP_TERMINATED,
        occurred_at=_T_PAID + timedelta(days=10),
    )

    verdict = evaluate_referral_qualification(
        [*_billing_history(decision), cancelled], evaluated_at=_MONTH_END
    )

    assert verdict.qualifies_now is True, verdict.reasons


# ---------------------------------------------------------------------------
# AC4: tenant opt-out respected (enforcement seam; the authority is #2716).
# ---------------------------------------------------------------------------


@pytest.mark.scope("integration")
async def test_ac4_resolved_off_promotion_is_respected_across_the_funnel() -> None:
    """An ``off`` mode yields no promotion fact, no acceptance and no provisioning."""
    store = InMemoryTrialDecisionStore()
    sink = _FunnelSink()
    service, provisioner = _service(store=store, sink=sink)
    evidence = _evidence()

    assert await service.offer_for(evidence, PromotionMode.OFF) is None
    assert sink.stages() == []  # no offer_shown: nothing to measure as promotion

    with pytest.raises(TrialProhibitedError):
        await service.decide(
            evidence,
            PromotionMode.OFF,
            TrialDecisionKind.ACCEPTED,
            provisioner=provisioner,
            **_accept_kwargs(_CONSENT_VERSION),
        )
    assert provisioner.calls == 0
    assert await store.get_decision(_SETTLEMENT_ID) is None
    assert sink.stages() == []

    # Declining stays available so the explicit opt-out is recorded.
    declined = await service.decide(evidence, PromotionMode.OFF, TrialDecisionKind.DECLINED)
    assert declined.offer_id is None
    assert await store.get_decision(_SETTLEMENT_ID) == declined
    assert sink.stages() == [ConversionStage.TRIAL_DECLINED.value]
    assert sink.events[0].promotion_mode is PromotionMode.OFF


# ---------------------------------------------------------------------------
# AC5: exact evidence and economics; no graph-runtime commercial dependency.
# ---------------------------------------------------------------------------


@pytest.mark.scope("unit")
@pytest.mark.parametrize(
    ("amount", "eligible_at_month_end"),
    [(0, False), (1, True), (1999, True), (None, True)],
    ids=["fully-discounted", "nominal", "list", "amount-unreported"],
)
async def test_ac5_discount_economics_follow_the_ratified_d2_rules(
    amount: int | None, eligible_at_month_end: bool
) -> None:
    """D2: qualification is duration and settlement, not price; a 100% discount is unpaid."""
    decision = await _accepted_trial()
    trial, payment = _billing_history(decision)
    history = [
        trial,
        dataclasses.replace(
            payment, amount_paid_minor=amount, currency="USD" if amount is not None else None
        ),
    ]

    verdict = evaluate_referral_qualification(history, evaluated_at=_MONTH_END)

    assert verdict.qualifies_now is eligible_at_month_end
    if not eligible_at_month_end:
        assert verdict.reasons == (REASON_NO_QUALIFYING_PAYMENT, REASON_FREE_TRIAL_ONLY)
        assert verdict.qualifying_event_id is None


@pytest.mark.scope("unit")
def test_ac5_engine_decides_eligibility_and_prices_nothing() -> None:
    """D2 engine/Stronghold boundary: no engine code computes a reward amount."""
    qualification_fields = {field.name for field in dataclasses.fields(ReferralQualification)}
    monetary = {"amount", "amount_minor", "price", "credit", "reward", "reward_amount", "currency"}
    assert not qualification_fields & monetary
    # The only money the engine reads is the provider's settled amount after
    # discounts — never a list price or a plan-tier label.
    billing_fields = {field.name for field in dataclasses.fields(BillingEvent)}
    assert billing_fields & monetary == {"currency"}
    assert "amount_paid_minor" in billing_fields
    assert not billing_fields & {"plan", "tier", "list_price", "reward"}


@pytest.mark.scope("integration")
def test_ac5_graph_runtime_import_closure_is_commercial_free_at_runtime() -> None:
    """Importing every graph-runtime module loads no commercial module.

    The AST gate in ``test_graph_runtime_commercial_purity.py`` reads direct
    imports; this runs the transitive import closure in a fresh interpreter,
    now that the commercial packages actually exist to be imported.
    """
    probe = (
        "import importlib, json, pkgutil, sys, maistro.graph\n"
        "for _, name, _ in pkgutil.walk_packages(maistro.graph.__path__, 'maistro.graph.'):\n"
        "    importlib.import_module(name)\n"
        "commercial = ('maistro.adoption', 'maistro.referral', 'maistro.protocols.coins')\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.startswith(commercial))))\n"
    )

    completed = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=300, check=False
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == []
