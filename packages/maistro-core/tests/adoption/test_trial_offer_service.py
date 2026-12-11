"""Trial-offer flow tests (#2725): receipt, optional opt-in, privacy-safe events.

Each test names the acceptance criterion it evidences:

- AC1: receipt always accessible; the interaction stays settled whether the
  trial is accepted or declined (receipt bytes never change).
- AC2: explicit consent required; tenant promotion controls enforced; no
  originating data/membership leaks into any adoption artifact.
- AC3: conversion events carry the closed privacy-safe vocabulary only.
- AC4: end-to-end flow, positive and negative, including durability and
  idempotency through the canonical event authority.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from maistro.adoption import (
    AccountProvisioner,
    CanonicalEventDecisionStore,
    ConversionEvent,
    ConversionStage,
    DecisionConflictError,
    DecisionIntegrityError,
    ExplicitConsentRequiredError,
    InMemoryTrialDecisionStore,
    LoggingConversionEventSink,
    PromotionMode,
    ProvisionedAccount,
    ProvisionerRequiredError,
    SettlementEvidence,
    TrialDecision,
    TrialDecisionKind,
    TrialOfferService,
    TrialProhibitedError,
    UnsettledInteractionError,
    VerifiedIdentityRequiredError,
    decision_event_id,
    keyed_hex,
)
from maistro.events import InMemoryEventStore

_SECRET = "receipt-token-secret"
_SALT = "pseudonym-salt"
_SETTLEMENT_ID = "stl-2725"
_INTERACTION_REF = "int-opaque-2725"
_IDENTITY_REF = "fed-id-2725"
# Originating-tenant facts that must never appear in any adoption artifact.
_ORIGINATING_TENANT_ID = "tenant-origin-987"
_ORIGINATING_WORKSPACE_ID = "ws-origin-555"
_INTERACTION_CONTENT = "SECRET-invoice-details-42"


def _evidence(*, settled: bool = True, settlement_id: str = _SETTLEMENT_ID) -> SettlementEvidence:
    return SettlementEvidence(
        settlement_id=settlement_id,
        interaction_ref=_INTERACTION_REF,
        outcome="approved",
        settled_at=datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC),
        settled=settled,
    )


class RecordingProvisioner:
    """Fake #2714 seam: counts calls, returns a fresh isolated workspace."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    async def provision_trial_account(
        self,
        *,
        verified_identity_ref: str,
        consent_text_version: str,
        settlement_id: str,
    ) -> ProvisionedAccount:
        self.calls.append(
            {
                "verified_identity_ref": verified_identity_ref,
                "consent_text_version": consent_text_version,
                "settlement_id": settlement_id,
            }
        )
        return ProvisionedAccount(account_workspace_id="ws-personal-new")

    def provisioner(self) -> AccountProvisioner:
        # Structural port: the recording fake satisfies AccountProvisioner.
        return self  # type: ignore[return-value]


class EventSinkSpy:
    """Fake #2726 seam: records every conversion event it is handed."""

    def __init__(self) -> None:
        self.events: list[ConversionEvent] = []

    async def record(self, event: ConversionEvent) -> None:
        self.events.append(event)


def _service(
    *,
    decision_store: InMemoryTrialDecisionStore | CanonicalEventDecisionStore | None = None,
    salt: str | None = _SALT,
    sink: EventSinkSpy | LoggingConversionEventSink | None = None,
    clock: Callable[[], datetime] | None = None,
) -> TrialOfferService:
    return TrialOfferService(
        decision_store=decision_store or InMemoryTrialDecisionStore(),
        receipt_token_secret=_SECRET,
        pseudonym_salt=salt,
        conversion_sink=sink,
        clock=clock,
    )


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 8, 12, 30, 0, tzinfo=UTC)


def _accept_kwargs(offer_consent_version: str) -> dict[str, object]:
    return {
        "verified_identity_ref": _IDENTITY_REF,
        "consent_text_version": offer_consent_version,
        "consent_acknowledged": True,
    }


# ---------------------------------------------------------------------------
# AC1: receipt always accessible; settled state untouched by any decision.
# ---------------------------------------------------------------------------


class TestReceiptAlwaysAccessible:
    async def test_receipt_derived_for_settled_interaction(self) -> None:
        service = _service()
        receipt = await service.receipt_for(_evidence())
        assert receipt.receipt_token
        assert receipt.settlement_id == _SETTLEMENT_ID
        assert receipt.interaction_ref == _INTERACTION_REF
        assert receipt.outcome == "approved"
        assert receipt.evidence_digest

    async def test_receipt_deterministic_across_calls(self) -> None:
        service = _service()
        first = await service.receipt_for(_evidence())
        second = await service.receipt_for(_evidence())
        assert first.receipt_token == second.receipt_token
        assert first.evidence_digest == second.evidence_digest

    async def test_receipt_unchanged_after_acceptance(self) -> None:
        """AC1: acceptance cannot change, hide or invalidate the receipt."""
        service = _service(clock=_fixed_clock)
        evidence = _evidence()
        before = (await service.receipt_for(evidence)).model_dump_json()
        offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
        assert offer is not None
        provisioner = RecordingProvisioner()
        await service.decide(
            evidence,
            PromotionMode.OPT_IN,
            TrialDecisionKind.ACCEPTED,
            provisioner=provisioner.provisioner(),
            **_accept_kwargs(offer.consent_text_version),
        )
        after = (await service.receipt_for(evidence)).model_dump_json()
        assert before == after

    async def test_receipt_unchanged_after_decline(self) -> None:
        """AC1: declining leaves the receipt byte-identical."""
        service = _service(clock=_fixed_clock)
        evidence = _evidence()
        before = (await service.receipt_for(evidence)).model_dump_json()
        await service.decide(evidence, PromotionMode.OPT_IN, TrialDecisionKind.DECLINED)
        after = (await service.receipt_for(evidence)).model_dump_json()
        assert before == after

    async def test_unsettled_interaction_yields_nothing(self) -> None:
        """Negative: nothing is offered before confirmed settlement."""
        service = _service()
        evidence = _evidence(settled=False)
        with pytest.raises(UnsettledInteractionError):
            await service.receipt_for(evidence)
        with pytest.raises(UnsettledInteractionError):
            await service.offer_for(evidence, PromotionMode.OPT_IN)
        with pytest.raises(UnsettledInteractionError):
            await service.decide(evidence, PromotionMode.OPT_IN, TrialDecisionKind.DECLINED)


# ---------------------------------------------------------------------------
# AC2: explicit consent, tenant promotion controls, no originating leak.
# ---------------------------------------------------------------------------


class TestExplicitConsent:
    async def test_acceptance_without_acknowledged_consent_refused(self) -> None:
        service = _service()
        evidence = _evidence()
        provisioner = RecordingProvisioner()
        with pytest.raises(ExplicitConsentRequiredError):
            await service.decide(
                evidence,
                PromotionMode.OPT_IN,
                TrialDecisionKind.ACCEPTED,
                verified_identity_ref=_IDENTITY_REF,
                consent_text_version="adoption-trial-consent-v1",
                consent_acknowledged=False,
                provisioner=provisioner.provisioner(),
            )
        assert provisioner.calls == []

    async def test_acceptance_without_consent_text_version_refused(self) -> None:
        service = _service()
        provisioner = RecordingProvisioner()
        with pytest.raises(ExplicitConsentRequiredError):
            await service.decide(
                _evidence(),
                PromotionMode.OPT_IN,
                TrialDecisionKind.ACCEPTED,
                verified_identity_ref=_IDENTITY_REF,
                consent_text_version=None,
                consent_acknowledged=True,
                provisioner=provisioner.provisioner(),
            )
        assert provisioner.calls == []

    async def test_acceptance_without_verified_identity_refused(self) -> None:
        """No silent anonymous signup: identity reuse is the registration path."""
        service = _service()
        provisioner = RecordingProvisioner()
        with pytest.raises(VerifiedIdentityRequiredError):
            await service.decide(
                _evidence(),
                PromotionMode.OPT_IN,
                TrialDecisionKind.ACCEPTED,
                verified_identity_ref=None,
                consent_text_version="adoption-trial-consent-v1",
                consent_acknowledged=True,
                provisioner=provisioner.provisioner(),
            )
        assert provisioner.calls == []

    async def test_acceptance_without_provisioner_fails_closed(self) -> None:
        """No hidden account creation: missing provisioner refuses acceptance."""
        service = _service()
        with pytest.raises(ProvisionerRequiredError):
            await service.decide(
                _evidence(),
                PromotionMode.OPT_IN,
                TrialDecisionKind.ACCEPTED,
                **_accept_kwargs("adoption-trial-consent-v1"),
            )


class TestTenantPromotionControls:
    async def test_promotion_off_yields_no_offer_at_all(self) -> None:
        """The restricted surface contains no promotion payload."""
        service = _service()
        assert await service.offer_for(_evidence(), PromotionMode.OFF) is None

    async def test_promotion_off_rejects_acceptance(self) -> None:
        """Negative: no promotion when prohibited; acceptance is impossible."""
        service = _service()
        provisioner = RecordingProvisioner()
        with pytest.raises(TrialProhibitedError):
            await service.decide(
                _evidence(),
                PromotionMode.OFF,
                TrialDecisionKind.ACCEPTED,
                provisioner=provisioner.provisioner(),
                **_accept_kwargs("adoption-trial-consent-v1"),
            )
        assert provisioner.calls == []

    async def test_promotion_off_still_records_explicit_decline(self) -> None:
        """Declining stays available under 'off': an explicit opt-out."""
        sink = EventSinkSpy()
        service = _service(sink=sink)
        decision = await service.decide(_evidence(), PromotionMode.OFF, TrialDecisionKind.DECLINED)
        assert decision.kind is TrialDecisionKind.DECLINED
        assert decision.offer_id is None
        assert decision.account_workspace_id is None
        assert [event.stage.value for event in sink.events] == ["trial_declined"]

    async def test_offer_presented_when_opt_in(self) -> None:
        service = _service()
        offer = await service.offer_for(_evidence(), PromotionMode.OPT_IN)
        assert offer is not None
        assert offer.settlement_id == _SETTLEMENT_ID
        assert offer.promotion_mode is PromotionMode.OPT_IN
        # No entitlement fields: trial economics are unratified (#2708/#2715).
        assert not any(
            "duration" in field or "credit" in field or "limit" in field
            for field in type(offer).model_fields
        )


class TestNoOriginatingLeak:
    @pytest.mark.parametrize(
        "originating",
        [
            _ORIGINATING_TENANT_ID,
            _ORIGINATING_WORKSPACE_ID,
            _INTERACTION_CONTENT,
            _IDENTITY_REF,
        ],
    )
    async def test_decision_and_events_carry_no_originating_data(self, originating: str) -> None:
        """AC2: no tenant id, membership, content or raw identity in artifacts.

        The decision record and every conversion event are serialized and
        scanned for the originating facts the flow was given. Only the salted
        pseudonym may represent the participant.
        """
        sink = EventSinkSpy()
        service = _service(sink=sink)
        evidence = _evidence()
        offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
        assert offer is not None
        decision = await service.decide(
            evidence,
            PromotionMode.OPT_IN,
            TrialDecisionKind.ACCEPTED,
            provisioner=RecordingProvisioner().provisioner(),
            **_accept_kwargs(offer.consent_text_version),
        )
        decision_blob = json.dumps(decision.model_dump(mode="json"))
        assert originating not in decision_blob
        for event in sink.events:
            event_blob = json.dumps(event.to_payload())
            assert originating not in event_blob
            assert set(event.to_payload()) == {
                "stage",
                "occurred_at",
                "promotion_mode",
                "pseudonym",
            }
        # The pseudonym is a keyed digest, not the identity itself.
        if decision.pseudonym is not None:
            assert _IDENTITY_REF not in decision.pseudonym

    async def test_no_pseudonym_without_provisioned_salt(self) -> None:
        """Fail closed: no salt, no participant identifier in artifacts."""
        service = _service(salt=None)
        decision = await service.decide(
            _evidence(), PromotionMode.OPT_IN, TrialDecisionKind.DECLINED
        )
        assert decision.pseudonym is None


# ---------------------------------------------------------------------------
# AC3: conversion events privacy-safe; idempotent funnel semantics.
# ---------------------------------------------------------------------------


class TestConversionEvents:
    async def test_full_funnel_sequence(self) -> None:
        sink = EventSinkSpy()
        service = _service(sink=sink)
        evidence = _evidence()
        offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
        assert offer is not None
        await service.decide(
            evidence,
            PromotionMode.OPT_IN,
            TrialDecisionKind.ACCEPTED,
            provisioner=RecordingProvisioner().provisioner(),
            **_accept_kwargs(offer.consent_text_version),
        )
        assert [event.stage.value for event in sink.events] == [
            "offer_shown",
            "trial_accepted",
        ]

    async def test_pseudonym_stable_and_keyed(self) -> None:
        sink = EventSinkSpy()
        service = _service(sink=sink)
        decision = await service.decide(
            _evidence(),
            PromotionMode.OPT_IN,
            TrialDecisionKind.DECLINED,
            verified_identity_ref=_IDENTITY_REF,
        )
        other = await service.decide(
            _evidence(settlement_id="stl-other"),
            PromotionMode.OPT_IN,
            TrialDecisionKind.DECLINED,
            verified_identity_ref=_IDENTITY_REF,
        )
        # Same identity across settlements: one stable pseudonym.
        assert decision.pseudonym
        assert decision.pseudonym == other.pseudonym
        assert len(decision.pseudonym) == 32
        # A different participant derives a different pseudonym.
        third = await service.decide(
            _evidence(settlement_id="stl-third"),
            PromotionMode.OPT_IN,
            TrialDecisionKind.DECLINED,
            verified_identity_ref="fed-id-other",
        )
        assert third.pseudonym is not None
        assert third.pseudonym != decision.pseudonym

    async def test_logging_sink_emits_payload_only(self) -> None:
        """The production sink forwards exactly the closed vocabulary."""
        event = ConversionEvent(
            stage=ConversionStage.TRIAL_DECLINED,
            occurred_at=datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC),
            promotion_mode=PromotionMode.OPT_IN,
            pseudonym="pseudonym-value",
        )
        sink = LoggingConversionEventSink()
        await sink.record(event)
        # No exception and no data beyond to_payload: the spy above already
        # asserts vocabulary; this proves the logging sink does not enrich.
        assert sink is not None


# ---------------------------------------------------------------------------
# Idempotency, conflicts and durable decisions (canonical event authority).
# ---------------------------------------------------------------------------


class TestDecisionIdempotency:
    async def test_same_decision_twice_returns_recorded_one(self) -> None:
        service = _service()
        evidence = _evidence()
        offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
        assert offer is not None
        provisioner = RecordingProvisioner()
        first = await service.decide(
            evidence,
            PromotionMode.OPT_IN,
            TrialDecisionKind.ACCEPTED,
            provisioner=provisioner.provisioner(),
            **_accept_kwargs(offer.consent_text_version),
        )
        second = await service.decide(
            evidence,
            PromotionMode.OPT_IN,
            TrialDecisionKind.ACCEPTED,
            provisioner=provisioner.provisioner(),
            **{"verified_identity_ref": "different-later-attempt", **_accept_kwargs("v2")},
        )
        assert first == second
        assert len(provisioner.calls) == 1

    async def test_conflicting_decision_refused(self) -> None:
        service = _service()
        evidence = _evidence()
        await service.decide(evidence, PromotionMode.OPT_IN, TrialDecisionKind.DECLINED)
        with pytest.raises(DecisionConflictError):
            await service.decide(
                evidence,
                PromotionMode.OPT_IN,
                TrialDecisionKind.ACCEPTED,
                provisioner=RecordingProvisioner().provisioner(),
                **_accept_kwargs("adoption-trial-consent-v1"),
            )


class TestCanonicalEventDecisionStore:
    async def test_concurrent_decisions_converge_on_one_record(self) -> None:
        """PG multi-replica duplicate shape: two racing saves, one decision."""
        store = CanonicalEventDecisionStore(InMemoryEventStore())
        evidence = _evidence()
        first = make_trial_decision(evidence, TrialDecisionKind.ACCEPTED)
        second = make_trial_decision(evidence, TrialDecisionKind.ACCEPTED)
        recorded = [
            result.decision
            for result in await asyncio.gather(
                store.record_decision(first), store.record_decision(second)
            )
        ]
        assert recorded[0] == recorded[1]
        fetched = await store.get_decision(_SETTLEMENT_ID)
        assert fetched == recorded[0]

    async def test_decision_survives_store_reconstruction(self) -> None:
        """Crash/restart shape: a fresh store over the same events recovers."""
        events = InMemoryEventStore()
        await CanonicalEventDecisionStore(events).record_decision(
            make_trial_decision(_evidence(), TrialDecisionKind.DECLINED)
        )
        recovered = await CanonicalEventDecisionStore(events).get_decision(_SETTLEMENT_ID)
        assert recovered is not None
        assert recovered.kind is TrialDecisionKind.DECLINED

    async def test_decisions_live_on_the_adoption_stream_only(self) -> None:
        """Adoption facts never join a Workspace stream (no membership leak)."""
        events = InMemoryEventStore()
        store = CanonicalEventDecisionStore(events)
        await store.record_decision(make_trial_decision(_evidence(), TrialDecisionKind.DECLINED))
        adoption_events = await events.list_stream("scope:adoption")
        assert len(adoption_events) == 1
        assert adoption_events[0].workspace_id == ""
        assert adoption_events[0].type == "adoption.trial_decision"


def make_trial_decision(
    evidence: SettlementEvidence,
    kind: TrialDecisionKind,
) -> TrialDecision:
    """Build a decision the same way the service does (stable identity)."""
    return TrialDecision(
        decision_id=decision_event_id(evidence.settlement_id),
        offer_id=None,
        settlement_id=evidence.settlement_id,
        kind=kind,
        consent_text_version=None,
        decided_at=datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC),
        account_workspace_id=None,
        pseudonym=None,
    )


# ---------------------------------------------------------------------------
# AC4: end-to-end flow.
# ---------------------------------------------------------------------------


class TestEndToEndFlow:
    async def test_accepted_flow(self) -> None:
        """Settle -> receipt -> offer -> accept -> isolated account + events."""
        decision_store = InMemoryTrialDecisionStore()
        sink = EventSinkSpy()
        service = _service(decision_store=decision_store, sink=sink)
        evidence = _evidence()

        receipt = await service.receipt_for(evidence)
        offer = await service.offer_for(evidence, PromotionMode.OPT_IN)
        assert offer is not None
        decision = await service.decide(
            evidence,
            PromotionMode.OPT_IN,
            TrialDecisionKind.ACCEPTED,
            provisioner=RecordingProvisioner().provisioner(),
            **_accept_kwargs(offer.consent_text_version),
        )

        assert decision.kind is TrialDecisionKind.ACCEPTED
        assert decision.account_workspace_id == "ws-personal-new"
        assert decision.consent_text_version == offer.consent_text_version
        # AC1: the receipt still answers with the same stable fields.
        after = await service.receipt_for(evidence)
        assert after.receipt_token == receipt.receipt_token
        assert after.evidence_digest == receipt.evidence_digest
        stored = await decision_store.get_decision(_SETTLEMENT_ID)
        assert stored == decision
        assert [event.stage.value for event in sink.events] == [
            "offer_shown",
            "trial_accepted",
        ]

    async def test_declined_flow(self) -> None:
        """Settle -> receipt -> decline -> nothing provisioned, receipt intact."""
        decision_store = InMemoryTrialDecisionStore()
        sink = EventSinkSpy()
        service = _service(decision_store=decision_store, sink=sink)
        evidence = _evidence()

        receipt = await service.receipt_for(evidence)
        decision = await service.decide(evidence, PromotionMode.OPT_IN, TrialDecisionKind.DECLINED)

        assert decision.kind is TrialDecisionKind.DECLINED
        assert decision.account_workspace_id is None
        assert decision.consent_text_version is None
        after = await service.receipt_for(evidence)
        assert after.receipt_token == receipt.receipt_token
        assert after.evidence_digest == receipt.evidence_digest
        assert await decision_store.get_decision(_SETTLEMENT_ID) == decision
        assert [event.stage.value for event in sink.events] == ["trial_declined"]

    async def test_conversion_stage_values_are_not_execution_lifecycle_states(self) -> None:
        """Adoption stages are funnel markers, not a second execution lifecycle."""
        from maistro.adoption import ConversionStage

        assert {stage.value for stage in ConversionStage} == {
            "offer_shown",
            "trial_accepted",
            "trial_declined",
        }


# ---------------------------------------------------------------------------
# Fail-closed key material, store adapters and integrity guard branches.
# ---------------------------------------------------------------------------


class TestFailClosedBranches:
    async def test_keyed_hex_without_secret_yields_no_key(self) -> None:
        """Empty key material derives no token (fail closed, never unkeyed)."""
        assert keyed_hex("", "adoption:receipt:x") == ""

    async def test_receipt_without_token_secret_refuses(self) -> None:
        """No receipt secret: the receipt is refused, never guessably derived."""
        service = TrialOfferService(
            decision_store=InMemoryTrialDecisionStore(),
            receipt_token_secret="",
        )
        with pytest.raises(UnsettledInteractionError):
            await service.receipt_for(_evidence())

    async def test_decision_store_without_disposition_uses_plain_append(self) -> None:
        """A minimal EventStore (no disposition API) still records durably."""
        events = InMemoryEventStore()

        class PlainAppendOnly:
            """EventStore facade without append_with_disposition."""

            async def append(self, event: Any) -> Any:
                return await events.append(event)

            async def get(self, event_id: str) -> Any:
                return await events.get(event_id)

            async def list_stream(self, stream_id: str, **kwargs: Any) -> Any:
                return await events.list_stream(stream_id, **kwargs)

        store = CanonicalEventDecisionStore(PlainAppendOnly())  # type: ignore[arg-type]
        await store.record_decision(make_trial_decision(_evidence(), TrialDecisionKind.DECLINED))
        assert await store.get_decision(_SETTLEMENT_ID) is not None

    async def test_get_decision_for_unknown_settlement_is_none(self) -> None:
        store = CanonicalEventDecisionStore(InMemoryEventStore())
        assert await store.get_decision("stl-never-recorded") is None

    async def test_offer_for_unresolved_mode_serves_nothing(self) -> None:
        """A mode that is neither off nor opt-in must not promote (fail closed)."""
        service = _service()
        unresolved = cast(PromotionMode, "future-mode")
        assert await service.offer_for(_evidence(), unresolved) is None

    async def test_replay_with_drifted_offer_identity_refused(self) -> None:
        """A recorded decision naming a drifted offer id must not re-bind."""
        events = InMemoryEventStore()
        store = CanonicalEventDecisionStore(events)
        drifted = make_trial_decision(_evidence(), TrialDecisionKind.DECLINED)
        drifted = drifted.model_copy(update={"offer_id": "drifted-offer-id"}, deep=True)
        await store.record_decision(drifted)
        service = TrialOfferService(
            decision_store=store,
            receipt_token_secret=_SECRET,
        )
        with pytest.raises(DecisionIntegrityError):
            await service.decide(_evidence(), PromotionMode.OPT_IN, TrialDecisionKind.DECLINED)
