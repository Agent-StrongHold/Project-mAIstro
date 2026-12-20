"""Sentinel: policy enforcement at every boundary."""

from maistro.security.sentinel.approval_effects import (
    APPROVAL_REQUIRED_EFFECTS,
    EffectApprovalDecision,
    EffectApprovalRecord,
    check_effect_approval_gate,
    requires_human_approval,
)
from maistro.security.sentinel.attenuation import (
    AttenuatingDelegationAuthority,
    CallerEnvelopeSource,
    permission_table_caller_actions,
)
from maistro.security.sentinel.delegation import (
    DelegationAuthority,
    DelegationDecision,
    DelegationGrant,
    DelegationRequest,
    InMemoryDelegationAuthority,
)
from maistro.security.sentinel.integrity import (
    DecisionSignature,
    DecisionSigner,
    IntegrityStatus,
    VerificationKey,
    inspect_decision,
    verify_decision,
)

__all__ = [
    "APPROVAL_REQUIRED_EFFECTS",
    "AttenuatingDelegationAuthority",
    "CallerEnvelopeSource",
    "DecisionSignature",
    "DecisionSigner",
    "DelegationAuthority",
    "DelegationDecision",
    "DelegationGrant",
    "DelegationRequest",
    "EffectApprovalDecision",
    "EffectApprovalRecord",
    "InMemoryDelegationAuthority",
    "IntegrityStatus",
    "VerificationKey",
    "check_effect_approval_gate",
    "inspect_decision",
    "permission_table_caller_actions",
    "requires_human_approval",
    "verify_decision",
]
