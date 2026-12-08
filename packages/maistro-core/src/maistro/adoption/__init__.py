"""Post-settlement adoption: receipt + optional trial opt-in (#2725).

After an external interaction is confirmed settled, this flow serves the
always-accessible success receipt and an optional opt-in trial offer, records
the participant's explicit decision idempotently, and emits privacy-safe
conversion events. It composes with, but never replaces, the sibling
contracts: settlement comes from the canonical run path (#2721), explicit
registration from the account conversion port (#2714), trial entitlement
policy from #2715, tenant promotion policy from #2716, and funnel reporting
from #2726. The flow introduces no scheduler, no settlement authority and no
authorization path of its own.
"""

from maistro.adoption.errors import (
    AdoptionError,
    DecisionConflictError,
    DecisionIntegrityError,
    ExplicitConsentRequiredError,
    ProvisionerRequiredError,
    TrialProhibitedError,
    UnsettledInteractionError,
    VerifiedIdentityRequiredError,
)
from maistro.adoption.service import (
    ADOPTION_EVENT_SOURCE,
    ADOPTION_STREAM_SCOPE,
    TRIAL_DECISION_EVENT_TYPE,
    AccountProvisioner,
    CanonicalEventDecisionStore,
    ConversionEventSink,
    InMemoryTrialDecisionStore,
    LoggingConversionEventSink,
    ProvisionedAccount,
    TrialDecisionStore,
    TrialOfferService,
    decision_event_id,
    keyed_hex,
    stable_id,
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

__all__ = [
    "ADOPTION_EVENT_SOURCE",
    "ADOPTION_STREAM_SCOPE",
    "TRIAL_DECISION_EVENT_TYPE",
    "AccountProvisioner",
    "AdoptionError",
    "CanonicalEventDecisionStore",
    "ConversionEvent",
    "ConversionEventSink",
    "ConversionStage",
    "DecisionConflictError",
    "DecisionIntegrityError",
    "ExplicitConsentRequiredError",
    "InMemoryTrialDecisionStore",
    "LoggingConversionEventSink",
    "PromotionMode",
    "ProvisionedAccount",
    "ProvisionerRequiredError",
    "SettlementEvidence",
    "SettlementReceipt",
    "TrialDecision",
    "TrialDecisionKind",
    "TrialDecisionStore",
    "TrialOffer",
    "TrialOfferService",
    "TrialProhibitedError",
    "UnsettledInteractionError",
    "VerifiedIdentityRequiredError",
    "decision_event_id",
    "keyed_hex",
    "stable_id",
]
