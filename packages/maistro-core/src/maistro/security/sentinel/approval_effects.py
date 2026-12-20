"""Mandatory human-approval effects enforced by Sentinel (SPEC-121626-52fd @AC-10).

Certain high-impact effect classes cannot be bypassed by autonomous execution
modes, open tier policies, or RLPHD auto-action. Every attempt targeting an
effect in :data:`APPROVAL_REQUIRED_EFFECTS` must either carry an explicit,
scope-bound :class:`EffectApprovalRecord` or pause for canonical HITL approval
and emit a ``gate.queued`` payload.
"""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

#: Effect classes that always require explicit human approval, even under
#: ``autonomy_mode="autonomous"``.
APPROVAL_REQUIRED_EFFECTS: frozenset[str] = frozenset(
    {
        "privilege_expansion",
        "spend_ceiling_raise",
        "policy_change",
        "adr_change",
        "risk_exception",
        "requirements_change",
        "protected_merge",
    }
)


@dataclass(frozen=True)
class EffectApprovalRecord:
    """Explicit recorded human approval for one mandatory-approval effect."""

    effect_class: str
    approved_by: str
    reason: str
    run_id: str | None = None
    grant_digest: str | None = None
    approved_at: datetime | None = None
    decision_id: str = ""

    def __post_init__(self) -> None:
        if not self.effect_class.strip():
            raise ValueError("EffectApprovalRecord.effect_class must be non-empty")
        if not self.approved_by.strip():
            raise ValueError("EffectApprovalRecord.approved_by must be non-empty")
        if not self.reason.strip():
            raise ValueError("EffectApprovalRecord.reason must be non-empty")


@dataclass(frozen=True)
class EffectApprovalDecision:
    """Outcome of checking a mandatory-approval effect gate."""

    allowed: bool
    requires_hitl: bool
    effect_class: str
    autonomy_mode: str
    reason: str
    gate_event: dict[str, Any] | None = None


def requires_human_approval(effect_class: str) -> bool:
    """Return True iff *effect_class* requires non-bypassable human approval."""
    return effect_class.strip().lower() in APPROVAL_REQUIRED_EFFECTS


def _extract_record_fields(
    approval_record: EffectApprovalRecord | Mapping[str, Any],
) -> tuple[str, str, str, str | None, str | None, str]:
    if isinstance(approval_record, EffectApprovalRecord):
        return (
            approval_record.effect_class.strip().lower(),
            approval_record.approved_by.strip(),
            approval_record.reason.strip(),
            approval_record.run_id.strip() if isinstance(approval_record.run_id, str) else None,
            (
                approval_record.grant_digest.strip()
                if isinstance(approval_record.grant_digest, str)
                else None
            ),
            approval_record.decision_id.strip(),
        )
    raw_effect = approval_record.get("effect_class", "")
    raw_approver = approval_record.get("approved_by", "")
    raw_reason = approval_record.get("reason", "")
    raw_run_id = approval_record.get("run_id")
    raw_digest = approval_record.get("grant_digest")
    raw_decision_id = approval_record.get("decision_id", "")
    return (
        raw_effect.strip().lower() if isinstance(raw_effect, str) else "",
        raw_approver.strip() if isinstance(raw_approver, str) else "",
        raw_reason.strip() if isinstance(raw_reason, str) else "",
        raw_run_id.strip() if isinstance(raw_run_id, str) else None,
        raw_digest.strip() if isinstance(raw_digest, str) else None,
        raw_decision_id.strip() if isinstance(raw_decision_id, str) else "",
    )


def _hitl_pause(
    *,
    effect_class: str,
    autonomy_mode: str,
    reason: str,
    run_id: str | None,
    grant_digest: str | None,
) -> EffectApprovalDecision:
    return EffectApprovalDecision(
        allowed=False,
        requires_hitl=True,
        effect_class=effect_class,
        autonomy_mode=autonomy_mode,
        reason=reason,
        gate_event={
            "event": "gate.queued",
            "effect_class": effect_class,
            "autonomy_mode": autonomy_mode,
            "run_id": run_id,
            "grant_digest": grant_digest,
            "reason": reason,
        },
    )


def _run_id_binding_mismatch(run_id: str | None, rec_run_id: str | None) -> str | None:
    if run_id is None:
        return None
    expected_run = run_id.strip()
    if not expected_run or rec_run_id != expected_run:
        return "approval record run_id does not match the active run"
    return None


def _grant_digest_binding_mismatch(
    grant_digest: str | None,
    rec_digest: str | None,
) -> str | None:
    if grant_digest is None:
        return None
    expected_digest = grant_digest.strip()
    if (
        not expected_digest
        or rec_digest is None
        or not hmac.compare_digest(rec_digest, expected_digest)
    ):
        return "approval record grant_digest does not match the active delegation grant"
    return None


def _approval_binding_mismatch(
    *,
    normalized_effect: str,
    rec_effect: str,
    approved_by: str,
    rec_reason: str,
    rec_run_id: str | None,
    rec_digest: str | None,
    run_id: str | None,
    grant_digest: str | None,
) -> str | None:
    if rec_effect != normalized_effect:
        return (
            f"approval record effect_class '{rec_effect}' does not match "
            f"requested effect '{normalized_effect}'"
        )
    if not approved_by or not rec_reason:
        return "approval record must include non-empty approved_by and reason"
    if not rec_run_id and not rec_digest:
        return "approval record must bind to a non-empty run_id or grant_digest"
    run_mismatch = _run_id_binding_mismatch(run_id, rec_run_id)
    if run_mismatch is not None:
        return run_mismatch
    return _grant_digest_binding_mismatch(grant_digest, rec_digest)


def check_effect_approval_gate(
    effect_class: str,
    *,
    approval_record: EffectApprovalRecord | Mapping[str, Any] | None = None,
    autonomy_mode: str = "autonomous",
    run_id: str | None = None,
    grant_digest: str | None = None,
) -> EffectApprovalDecision:
    """Enforce mandatory HITL approval for high-impact effects.

    Even in ``autonomy_mode="autonomous"``, any effect in
    :data:`APPROVAL_REQUIRED_EFFECTS` fails closed and pauses for HITL unless
    *approval_record* explicitly approves the same *effect_class* and matches
    the execution binding (``run_id`` and/or ``grant_digest``).
    """
    # SECURITY-REVIEW: Fail-closed mandatory HITL gate. Case/whitespace is
    # normalized so variant spellings cannot evade APPROVAL_REQUIRED_EFFECTS,
    # and grant_digest comparison uses constant-time hmac.compare_digest.
    normalized = effect_class.strip().lower()
    if not normalized:
        return _hitl_pause(
            effect_class="",
            autonomy_mode=autonomy_mode,
            reason="effect_class must be non-empty; paused for HITL review",
            run_id=run_id,
            grant_digest=grant_digest,
        )

    if not requires_human_approval(normalized):
        return EffectApprovalDecision(
            allowed=True,
            requires_hitl=False,
            effect_class=normalized,
            autonomy_mode=autonomy_mode,
            reason=f"effect class '{normalized}' does not require mandatory approval",
        )

    if approval_record is None:
        return _hitl_pause(
            effect_class=normalized,
            autonomy_mode=autonomy_mode,
            reason=(
                f"effect '{normalized}' requires explicit human approval "
                f"(non-bypassable in autonomy_mode='{autonomy_mode}')"
            ),
            run_id=run_id,
            grant_digest=grant_digest,
        )

    rec_effect, approved_by, rec_reason, rec_run_id, rec_digest, _decision_id = (
        _extract_record_fields(approval_record)
    )
    mismatch = _approval_binding_mismatch(
        normalized_effect=normalized,
        rec_effect=rec_effect,
        approved_by=approved_by,
        rec_reason=rec_reason,
        rec_run_id=rec_run_id,
        rec_digest=rec_digest,
        run_id=run_id,
        grant_digest=grant_digest,
    )
    if mismatch is not None:
        return _hitl_pause(
            effect_class=normalized,
            autonomy_mode=autonomy_mode,
            reason=mismatch,
            run_id=run_id,
            grant_digest=grant_digest,
        )

    return EffectApprovalDecision(
        allowed=True,
        requires_hitl=False,
        effect_class=normalized,
        autonomy_mode=autonomy_mode,
        reason=f"effect '{normalized}' cleared by explicit approval from '{approved_by}'",
    )


__all__ = [
    "APPROVAL_REQUIRED_EFFECTS",
    "EffectApprovalDecision",
    "EffectApprovalRecord",
    "check_effect_approval_gate",
    "requires_human_approval",
]
