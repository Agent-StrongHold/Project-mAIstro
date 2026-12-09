"""Trial-offer flow service (#2725).

The one production path that turns a settled external interaction into a
receipt plus an *optional* trial opt-in. Structural rules this module owns:

- **Receipts are derived, never stored or mutated.** A receipt is a pure
  function of its settlement evidence, so it stays byte-identical and
  accessible whether the trial is accepted, declined or never offered.
- **Only one decision per settlement, idempotently recorded.** Replays of the
  same decision return the recorded one; a different decision for the same
  settlement is a conflict. Provisioning intent is *claimed* on the decision
  store before the provisioner is invoked, so concurrent acceptances, other
  workers' replays and crash retries provision at most one account and count
  at most one acceptance — the conversion funnel cannot be inflated by
  duplicate deliveries.
- **Consent and provisioning fail closed.** Acceptance requires acknowledged
  explicit consent, a previously verified identity reference and a wired
  account provisioner (#2714 seam); anything missing refuses the acceptance
  instead of degrading into a hidden account creation.
- **Promotion is enforced, never assumed.** A resolved ``off`` promotion mode
  yields no offer at all and makes acceptance impossible; declining stays
  available so a participant can still record an explicit opt-out.
- **Conversion events carry the closed privacy-safe vocabulary only**
  (stage, time, policy mode, optional salted pseudonym).

The service reads settlement facts; it never settles, retries or resolves an
interaction, so the canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt``
execution model keeps sole authority over settlement (#2721).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import structlog
from pydantic import BaseModel, ConfigDict, Field

from maistro.adoption.errors import (
    DecisionConflictError,
    DecisionIntegrityError,
    ExplicitConsentRequiredError,
    ProvisionerRequiredError,
    TrialProhibitedError,
    UnsettledInteractionError,
    VerifiedIdentityRequiredError,
)
from maistro.adoption.types import (
    ConversionEvent,
    ConversionStage,
    PromotionMode,
    SettlementEvidence,
    SettlementReceipt,
    TrialDecision,
    TrialDecisionKind,
    TrialOffer,
)
from maistro.events.envelope import (
    EventAppendDispositionStore,
    EventAppendResult,
    EventEnvelope,
    EventStore,
)

#: Canonical stream scope for durable adoption decision events. Non-Workspace
#: events must set ``stream_scope`` explicitly (EventEnvelope contract); adoption
#: facts must never join a Workspace stream, because the participant has no
#: membership in the originating Workspace and events on that stream would be a
#: membership leak.
ADOPTION_STREAM_SCOPE = "adoption"

#: Canonical event type carrying one recorded trial decision.
TRIAL_DECISION_EVENT_TYPE = "adoption.trial_decision"

#: Canonical event type carrying one settlement's provision claim. The claim
#: is the exactly-once gate between the acceptance gate and the provisioner:
#: its deterministic event id makes the canonical event authority itself the
#: serializer, so N concurrent or replayed acceptances of one settlement
#: produce exactly one claim insertion.
TRIAL_CLAIM_EVENT_TYPE = "adoption.trial_claim"

#: Source stamped on canonical adoption events.
ADOPTION_EVENT_SOURCE = "maistro.adoption"

#: How many cooperative yields a claim loser spends waiting for the claim
#: owner's record before completing the flow itself. Correctness never
#: depends on this bound (the provisioner contract and the insert-reported
#: record keep the world at one account and one fact under any interleaving);
#: the bound only avoids a redundant provisioner call in the common case.
_CLAIM_SETTLE_ATTEMPTS = 50

_OFFER_TITLE = "Try mAIstro"
_OFFER_DESCRIPTION = (
    "Your interaction is complete. You can optionally start a free trial of "
    "mAIstro in your own personal workspace. Declining changes nothing: your "
    "receipt stays available either way."
)
_CONSENT_TEXT_VERSION = "adoption-trial-consent-v1"

_logger = structlog.get_logger(__name__)


def keyed_hex(secret: str, message: str, *, length: int = 64) -> str:
    """Return a keyed hex digest, or ``""`` when no secret is provisioned.

    Adoption deliberately fails closed on unprovisioned key material: an
    empty secret yields no receipt token and no pseudonym rather than an
    unkeyed (guessable) one.
    """
    if not secret:
        return ""
    digest = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return digest[:length]


def stable_id(namespace_message: str) -> str:
    """Return a deterministic uuid5 hex id for adoption records."""
    return uuid.uuid5(uuid.NAMESPACE_URL, namespace_message).hex


class ProvisionedAccount(BaseModel):
    """Facts an explicit-registration provisioner returns (#2714 seam).

    The shape is intentionally restricted to the *new* personal workspace: the
    port cannot return originating-tenant facts because there is nowhere to
    put them, which keeps "no inherited interaction data or tenant membership"
    (#2714) checkable at the seam.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    account_workspace_id: str = Field(
        ...,
        description="Id of the isolated personal Workspace created for the trial.",
    )


class AccountProvisioner(Protocol):
    """Port to explicit progressive account conversion (#2714 seam).

    Implementations register a *new, isolated personal* account/workspace from
    the previously verified federated identity, after the participant's
    explicit consent. Implementations must never silently auto-link by email,
    import interaction data, or grant membership in the originating tenant.

    Idempotency contract (relied on by :meth:`TrialOfferService.decide`):
    implementations MUST be idempotent per ``settlement_id``. The service
    claims a settlement's provisioning intent on the decision store before
    calling, but a lost provision response (crash between provision and
    record) makes a retry unavoidable — and the retry must resolve the SAME
    account instead of creating a second one. Concurrent calls for one
    settlement resolve the same account too.
    """

    async def provision_trial_account(
        self,
        *,
        verified_identity_ref: str,
        consent_text_version: str,
        settlement_id: str,
    ) -> ProvisionedAccount: ...


class ConversionEventSink(Protocol):
    """Port receiving privacy-safe conversion events (#2726 seam)."""

    async def record(self, event: ConversionEvent) -> None: ...


class LoggingConversionEventSink:
    """structlog sink emitting conversion facts at stage granularity.

    It forwards exactly :meth:`ConversionEvent.to_payload` — the closed
    privacy-safe vocabulary — plus the stage as the log key. No tenant id,
    interaction content or raw identity reference ever passes through.
    """

    async def record(self, event: ConversionEvent) -> None:
        _logger.info(
            "adoption.conversion",
            **event.to_payload(),
        )


@dataclass(frozen=True)
class DecisionRecordResult:
    """Atomic outcome of recording one trial decision.

    ``inserted`` is decided under the same lock/transaction that owns decision
    identity, mirroring :class:`EventAppendResult`: consumers must not infer
    this fact with a pre-read, because two callers can race between that read
    and the record. The adoption flow emits its conversion fact only when
    ``inserted`` is true, which is what keeps the measured funnel at one fact
    per settlement under concurrent or replayed decisions.
    """

    decision: TrialDecision
    inserted: bool


class TrialDecisionStore(Protocol):
    """Durable home of recorded trial decisions.

    Implementations must key records by ``settlement_id`` and be idempotent:
    saving a decision whose stable identity already exists must keep the
    recorded one instead of writing a second decision.

    Implementations must also coordinate provisioning claims: exactly one
    ``claim_decision`` call for a settlement ever returns ``True`` — that
    caller provisions. Every other call for the same settlement returns
    ``False`` and waits for the claim owner's decision record, which is what
    keeps concurrent acceptances and cross-worker replays from provisioning
    duplicates.
    """

    async def get_decision(self, settlement_id: str) -> TrialDecision | None: ...

    async def claim_decision(self, settlement_id: str) -> bool:
        """Claim the right to provision this settlement's acceptance.

        Returns ``True`` only for the one call that owns the settlement's
        claim; every concurrent or later call returns ``False``.
        """
        ...

    async def record_decision(self, decision: TrialDecision) -> DecisionRecordResult:
        """Insert-or-return the decision atomically, reporting the outcome."""
        ...


class InMemoryTrialDecisionStore:
    """Process-local decision store for tests and single-process deployments."""

    def __init__(self) -> None:
        self._decisions: dict[str, TrialDecision] = {}
        self._claims: set[str] = set()
        self._lock = asyncio.Lock()

    async def get_decision(self, settlement_id: str) -> TrialDecision | None:
        return self._decisions.get(settlement_id)

    async def claim_decision(self, settlement_id: str) -> bool:
        async with self._lock:
            if settlement_id in self._claims:
                return False
            self._claims.add(settlement_id)
            return True

    async def record_decision(self, decision: TrialDecision) -> DecisionRecordResult:
        async with self._lock:
            existing = self._decisions.get(decision.settlement_id)
            if existing is not None:
                return DecisionRecordResult(existing, inserted=False)
            self._decisions[decision.settlement_id] = decision
            return DecisionRecordResult(decision, inserted=True)


def decision_event_id(settlement_id: str) -> str:
    """Return the canonical event id of one settlement's trial decision."""
    return stable_id(f"adoption:trial_decision:{settlement_id}")


def trial_claim_event_id(settlement_id: str) -> str:
    """Return the canonical event id of one settlement's provision claim."""
    return stable_id(f"adoption:trial_claim:{settlement_id}")


class CanonicalEventDecisionStore:
    """Trial decisions as canonical events on the ``adoption`` stream.

    M1 product-local projection: Event

    This store is a domain-specific adapter over the canonical
    :class:`EventStore` port, not a second event authority. It writes one
    deterministic ``EventEnvelope`` per settlement decision and reads them
    back through the same port; the canonical event concepts remain owned
    by :mod:`maistro.events`.

    Durability comes from the canonical event authority rather than a second
    store: each settlement's decision is one :class:`EventEnvelope` with a
    deterministic ``event_id``, so a concurrent signup, a retry after a lost
    response, or a crash between provision and record all converge on one
    durable decision — ``append`` is idempotent by canonical event identity.
    A restarted process re-reading the stream (or the same id via ``get``)
    recovers the decision without a second lifecycle.

    The store also owns the pre-provision claim: one deterministic claim
    event per settlement, appended through ``append_with_disposition`` so
    exactly one concurrent caller observes ``inserted=True`` and provisions.
    The canonical event authority is the serializer — no process-local lock
    can do this across workers, and no second authority is introduced.
    """

    def __init__(self, store: EventStore) -> None:
        self._store = store

    async def get_decision(self, settlement_id: str) -> TrialDecision | None:
        event = await self._store.get(decision_event_id(settlement_id))
        if event is None:
            return None
        return TrialDecision.model_validate(event.payload)

    async def claim_decision(self, settlement_id: str) -> bool:
        """Claim the provision right as one deterministic canonical event.

        Concurrent claims — in one process or across workers sharing the
        canonical event store — are serialized by the event authority's
        idempotency: exactly one ``append`` inserts the claim and the rest
        converge on the stored claim with ``inserted=False``.
        """
        envelope = EventEnvelope(
            type=TRIAL_CLAIM_EVENT_TYPE,
            event_id=trial_claim_event_id(settlement_id),
            stream_scope=ADOPTION_STREAM_SCOPE,
            source=ADOPTION_EVENT_SOURCE,
            payload={"settlement_id": settlement_id},
        )
        if isinstance(self._store, EventAppendDispositionStore):
            outcome = await self._store.append_with_disposition(envelope)
            return outcome.inserted
        # Without a disposition surface, claim ownership cannot be observed;
        # append idempotently and treat this caller as the owner. This is a
        # best-effort degradation, not exactly-once: every concurrent caller
        # believes it owns, and ``record_decision`` below reports
        # ``inserted=True`` for each, so duplicate funnel facts remain
        # possible. All stores this repo ships (in-memory, SQLite, PG) expose
        # the disposition surface; a custom adapter without one violates the
        # :class:`TrialDecisionStore` claim contract ("exactly one
        # ``claim_decision`` call ever returns ``True``") and must not be
        # relied on under concurrency.
        await self._store.append(envelope)
        return True

    async def record_decision(self, decision: TrialDecision) -> DecisionRecordResult:
        event_id = decision_event_id(decision.settlement_id)
        envelope = EventEnvelope(
            type=TRIAL_DECISION_EVENT_TYPE,
            event_id=event_id,
            stream_scope=ADOPTION_STREAM_SCOPE,
            source=ADOPTION_EVENT_SOURCE,
            payload=decision.model_dump(mode="json"),
        )
        if isinstance(self._store, EventAppendDispositionStore):
            outcome = await self._store.append_with_disposition(envelope)
        else:
            outcome = EventAppendResult(await self._store.append(envelope), inserted=True)
        return DecisionRecordResult(
            TrialDecision.model_validate(outcome.event.payload), inserted=outcome.inserted
        )


class TrialOfferService:
    """Receipt + optional trial opt-in for one settled external interaction."""

    def __init__(
        self,
        *,
        decision_store: TrialDecisionStore,
        receipt_token_secret: str,
        pseudonym_salt: str | None = None,
        conversion_sink: ConversionEventSink | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._decisions = decision_store
        self._receipt_secret = receipt_token_secret
        self._pseudonym_salt = pseudonym_salt
        self._sink = conversion_sink
        self._clock = clock or (lambda: datetime.now(UTC))

    # -- receipts -----------------------------------------------------------

    def receipt_token_for(self, evidence: SettlementEvidence) -> str:
        """Return the unguessable capability token of one settlement's receipt."""
        return keyed_hex(self._receipt_secret, f"adoption:receipt:{evidence.settlement_id}")

    def evidence_digest_for(self, evidence: SettlementEvidence) -> str:
        """Return the digest binding receipts to one settlement's facts."""
        canonical = "|".join(
            (
                "adoption:receipt:v1",
                evidence.settlement_id,
                evidence.interaction_ref,
                evidence.outcome,
                evidence.settled_at.isoformat(),
                str(evidence.settled),
            )
        )
        return hashlib.sha256(canonical.encode()).hexdigest()

    async def receipt_for(self, evidence: SettlementEvidence) -> SettlementReceipt:
        """Derive the always-accessible receipt for a settled interaction.

        Pure derivation: no store, no policy, no trial state can change the
        answer, which is what keeps the receipt accessible after any decision.
        """
        self._require_settled(evidence)
        token = self.receipt_token_for(evidence)
        if not token:
            raise UnsettledInteractionError(
                "no receipt token secret is provisioned; the receipt surface "
                "must stay closed instead of deriving guessable tokens"
            )
        return SettlementReceipt(
            receipt_token=token,
            settlement_id=evidence.settlement_id,
            interaction_ref=evidence.interaction_ref,
            outcome=evidence.outcome,
            settled_at=evidence.settled_at,
            evidence_digest=self.evidence_digest_for(evidence),
        )

    # -- offers -------------------------------------------------------------

    async def offer_for(
        self,
        evidence: SettlementEvidence,
        policy_mode: PromotionMode,
    ) -> TrialOffer | None:
        """Return the optional opt-in offer, or ``None`` when promotion is off.

        ``None`` is the *enforced* no-promotion outcome (tenant policy off,
        #2716 seam): the restricted surface contains no promotion payload at
        all — there is no degraded or hidden offer to leak.
        """
        self._require_settled(evidence)
        if policy_mode is PromotionMode.OFF:
            # The enforced no-promotion outcome: no promotion payload exists
            # at all — there is no degraded or hidden offer to leak.
            return None
        if policy_mode is not PromotionMode.OPT_IN:  # pragma: no cover - future mode
            return None
        offer = TrialOffer(
            receipt_token=self.receipt_token_for(evidence),
            settlement_id=evidence.settlement_id,
            promotion_mode=policy_mode,
            title=_OFFER_TITLE,
            description=_OFFER_DESCRIPTION,
            consent_text_version=_CONSENT_TEXT_VERSION,
        )
        await self._emit(
            ConversionEvent(
                stage=ConversionStage.OFFER_SHOWN,
                occurred_at=self._clock(),
                promotion_mode=policy_mode,
                pseudonym=None,
            )
        )
        return offer

    # -- decisions ----------------------------------------------------------

    async def decide(
        self,
        evidence: SettlementEvidence,
        policy_mode: PromotionMode,
        kind: TrialDecisionKind,
        *,
        verified_identity_ref: str | None = None,
        consent_text_version: str | None = None,
        consent_acknowledged: bool = False,
        provisioner: AccountProvisioner | None = None,
    ) -> TrialDecision:
        """Record the participant's explicit decision on the optional trial.

        Acceptance runs the full fail-closed gate (policy, explicit consent,
        verified identity, wired provisioner) *before* any provisioning call,
        then records exactly one durable decision. Declining always works,
        provisions nothing and emits only the privacy-safe decline event.

        Exactly-once shape: the provision intent is claimed on the decision
        store before the provisioner is invoked. Concurrent or replayed
        decisions of one settlement converge on the first recorded decision;
        a caller that loses the claim waits for that record; a caller whose
        claim owner died between claim and record completes the flow itself —
        at one provisioned account (idempotent provisioner contract) and one
        recorded conversion fact (insert-reported record).
        """
        self._require_settled(evidence)
        existing = await self._decisions.get_decision(evidence.settlement_id)
        if existing is not None:
            return self._replay_existing(evidence, existing, kind)

        acceptance = self._validated_acceptance(
            evidence,
            policy_mode,
            kind,
            verified_identity_ref=verified_identity_ref,
            consent_text_version=consent_text_version,
            consent_acknowledged=consent_acknowledged,
            provisioner=provisioner,
        )

        if not await self._decisions.claim_decision(evidence.settlement_id):
            converged = await self._await_converged_record(evidence.settlement_id)
            if converged is not None:
                return self._replay_existing(evidence, converged, kind)
            # The claim owner died between claim and record (crash, lost
            # worker). This call completes the flow below instead of failing
            # the participant: the provisioner contract keeps the world at
            # one account, the store keeps one record, and only the call
            # whose record inserted emits the conversion fact.

        account_workspace_id: str | None = None
        acknowledged_consent: str | None = None
        if acceptance is not None:
            identity_ref, consent_version, wired = acceptance
            provisioned = await wired.provision_trial_account(
                verified_identity_ref=identity_ref,
                consent_text_version=consent_version,
                settlement_id=evidence.settlement_id,
            )
            account_workspace_id = provisioned.account_workspace_id
            acknowledged_consent = consent_version

        decision = TrialDecision(
            decision_id=stable_id(f"adoption:trial_decision:{evidence.settlement_id}"),
            offer_id=(
                self._offer_id(evidence.settlement_id)
                if policy_mode is PromotionMode.OPT_IN
                else None
            ),
            settlement_id=evidence.settlement_id,
            kind=kind,
            consent_text_version=acknowledged_consent,
            decided_at=self._clock(),
            account_workspace_id=account_workspace_id,
            pseudonym=self._pseudonym(verified_identity_ref),
        )
        recorded = await self._decisions.record_decision(decision)
        if recorded.inserted:
            await self._emit(
                ConversionEvent(
                    stage=(
                        ConversionStage.TRIAL_ACCEPTED
                        if kind is TrialDecisionKind.ACCEPTED
                        else ConversionStage.TRIAL_DECLINED
                    ),
                    occurred_at=self._clock(),
                    promotion_mode=policy_mode,
                    pseudonym=recorded.decision.pseudonym,
                )
            )
        return recorded.decision

    # -- internals ----------------------------------------------------------

    def _replay_existing(
        self,
        evidence: SettlementEvidence,
        existing: TrialDecision,
        kind: TrialDecisionKind,
    ) -> TrialDecision:
        """Return the recorded decision for a replayed decision.

        Idempotent replay: the recorded decision stands, no second
        provisioning call, no duplicate conversion event. The recorded offer
        identity must still match the deterministic derivation — a mismatch
        means the derivation drifted between record time and replay time.
        """
        if existing.kind is not kind:
            raise DecisionConflictError(
                f"settlement {evidence.settlement_id} already has a "
                f"{existing.kind.value} decision; one settlement, one decision"
            )
        if existing.offer_id is not None:
            expected_offer_id = self._offer_id(evidence.settlement_id)
            if existing.offer_id != expected_offer_id:
                raise DecisionIntegrityError(
                    f"recorded decision for settlement "
                    f"{evidence.settlement_id} names offer "
                    f"{existing.offer_id}, but the derivation now "
                    f"yields {expected_offer_id}"
                )
        return existing

    def _validated_acceptance(
        self,
        evidence: SettlementEvidence,
        policy_mode: PromotionMode,
        kind: TrialDecisionKind,
        *,
        verified_identity_ref: str | None,
        consent_text_version: str | None,
        consent_acknowledged: bool,
        provisioner: AccountProvisioner | None,
    ) -> tuple[str, str, AccountProvisioner] | None:
        """Run the fail-closed acceptance gate; decline passes through.

        Returns ``None`` for a decline (nothing to validate, nothing to
        provision) and the narrowed ``(identity_ref, consent_text_version,
        provisioner)`` for an acceptance. Acceptance requires the resolved
        promotion mode, acknowledged explicit consent, the previously verified
        identity reference and a wired provisioner — any missing input refuses
        the acceptance instead of degrading into a hidden account creation.
        Everything is checked *before* the provision claim is taken, so a
        refused acceptance claims nothing and provisions nothing.
        """
        if kind is TrialDecisionKind.DECLINED:
            # Declining never provisions and never binds consent text.
            return None
        if policy_mode is PromotionMode.OFF:
            raise TrialProhibitedError(
                f"promotion is prohibited for settlement "
                f"{evidence.settlement_id} (resolved policy: off); "
                "the trial cannot be accepted"
            )
        if policy_mode is not PromotionMode.OPT_IN:  # pragma: no cover - future mode
            raise TrialProhibitedError(
                f"promotion mode {policy_mode.value} does not permit acceptance"
            )
        if not consent_acknowledged or not consent_text_version or not consent_text_version.strip():
            raise ExplicitConsentRequiredError(
                "accepting the trial requires acknowledged explicit "
                "consent and the consent text version shown"
            )
        if not verified_identity_ref or not verified_identity_ref.strip():
            raise VerifiedIdentityRequiredError(
                "acceptance reuses the previously verified identity; no "
                "verified identity reference was presented"
            )
        if provisioner is None:
            raise ProvisionerRequiredError(
                "no account provisioner is wired; refusing to accept the "
                "trial rather than creating a hidden account"
            )
        return verified_identity_ref, consent_text_version, provisioner

    async def _await_converged_record(self, settlement_id: str) -> TrialDecision | None:
        """Wait briefly for the claim owner's decision record to appear.

        Cooperative polling only: every wait yields to the event loop, so the
        owner (possibly another worker) can finish provisioning and recording.
        Never raises on timeout — the caller completes the flow itself under
        the idempotent-provisioner contract, so no interleaving can strand a
        settlement or duplicate a provision.
        """
        for _ in range(_CLAIM_SETTLE_ATTEMPTS):
            await asyncio.sleep(0)
            recorded = await self._decisions.get_decision(settlement_id)
            if recorded is not None:
                return recorded
        return None

    def _require_settled(self, evidence: SettlementEvidence) -> None:
        if not evidence.settled:
            raise UnsettledInteractionError(
                f"settlement {evidence.settlement_id} is not confirmed; "
                "receipts and offers exist only after confirmed settlement"
            )

    def _offer_id(self, settlement_id: str) -> str:
        return stable_id(f"adoption:trial_offer:{settlement_id}")

    def _pseudonym(self, verified_identity_ref: str | None) -> str | None:
        if not self._pseudonym_salt or not verified_identity_ref:
            return None
        return keyed_hex(
            self._pseudonym_salt,
            f"adoption:participant:{verified_identity_ref}",
            length=32,
        )

    async def _emit(self, event: ConversionEvent) -> None:
        if self._sink is None:
            return
        await self._sink.record(event)
