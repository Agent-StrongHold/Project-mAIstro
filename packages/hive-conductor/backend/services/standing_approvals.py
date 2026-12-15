"""Standing approvals: earned, audited, revocable "let the agent do this" grants (D5).

The UX concept calls this *earned trust*; code says **standing approval** so it
never collides with provider trust tiers (``maistro.security.trust``).

Three halves, each with one owner:

1. **The offer is a projection.** :func:`decision_streaks` reads the canonical
   :class:`~maistro.capabilities.approval_store.ApprovalStore` history (the
   settled human decisions, newest first) and counts, per principal and action
   kind, consecutive approvals since that principal's last denial or
   withdrawal. Nothing is persisted to make an offer: it appears when the
   history says it should (``OFFER_STREAK_MIN`` approvals, zero denials in the
   streak, no live grant, no "Not now" in the last ``DECLINE_QUIET``) and
   disappears when the history changes.
2. **The grant is an explicit user record.** Opting in writes one row to a
   service-owned ``JsonStore`` and one audit entry; revoking stamps the row and
   writes another. A grant can only be minted for an offer the server computes
   *now* for the caller — a client cannot name an action kind it has not earned.
3. **Enforcement is a policy decorator behind a flag that defaults OFF.**
   :func:`with_standing_approvals` turns a ``REQUIRE_APPROVAL`` verdict into
   ``ALLOW`` only when ``HIVE_STANDING_APPROVAL_ENFORCEMENT`` is on, the
   effect's host-resolved reversibility is ``internal`` or ``reversible``, the
   verdict demands neither separation of duties nor step-up assurance, and the
   invoking principal holds a live grant for the exact content address. It is
   never applied to irreversible or destructive effects.

**Content addressing (SPEC-080226-510f).** The action kind is the approval's
``action`` (``invoke:<capability>``); the grant is keyed additionally on a
SHA-256 of the Binding's capability, provider pin, config, and — for host tools
— the host-owned ToolContract (schema, policy version, reversibility). Change
any of those and the digest changes, so an updated tool neither inherits a grant
nor continues an old streak. Native provider *code* hashing is not available
from this seam yet; the contract fingerprint is the strongest identity the host
owns today.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import stores

from maistro.capabilities.approval_store import ApprovalStatus, ApprovalStore
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import BindingStore
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationPolicyContext,
    PolicyEvaluator,
)
from maistro.policy.types import Decision, PolicyVerdict
from services.model_store import JsonStore

logger = logging.getLogger("hive.standing_approvals")

#: Feature flag for enforcement. Offers and grants work regardless; nothing is
#: auto-approved until this is explicitly on (pending security review).
ENFORCEMENT_ENV = "HIVE_STANDING_APPROVAL_ENFORCEMENT"

#: Consecutive approvals (zero denials) of one action kind before an offer.
#: Same band as the learned-landing proposal (``LEARNED_STREAK_MIN``).
OFFER_STREAK_MIN = 3

#: How long "Not now" keeps one offer quiet.
DECLINE_QUIET = timedelta(days=30)

#: Reversibility classes a standing approval may ever cover.
ELIGIBLE_REVERSIBILITY: frozenset[str] = frozenset({"internal", "reversible"})

#: Legacy binding effects that are never eligible regardless of tool tier.
_INELIGIBLE_EFFECTS: frozenset[str] = frozenset({"destroy"})

GRANTS_STORE = "standing_approvals"
DECLINES_STORE = "standing_approval_declines"
grant_store: JsonStore = stores.register_json_store(JsonStore(GRANTS_STORE))
decline_store: JsonStore = stores.register_json_store(JsonStore(DECLINES_STORE))

_LEGACY_TOOL_PREFIX = "legacy_tool:"


class StandingApprovalError(ValueError):
    """A standing-approval request the caller is not entitled to make."""


class StandingApprovalNotFound(LookupError):
    """No grant with that id is visible to the caller."""


def enforcement_enabled() -> bool:
    """Whether standing approvals may substitute for a human decision."""
    return os.environ.get(ENFORCEMENT_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


# --- content address --------------------------------------------------------


def _contract_fingerprint(capability: str) -> dict[str, Any] | None:
    """The host-owned ToolContract identity behind a legacy tool capability."""
    if not capability.startswith(_LEGACY_TOOL_PREFIX):
        return None
    from services.governed_tools import hive_tool_contract, hive_tool_reversibility

    name = capability[len(_LEGACY_TOOL_PREFIX) :]
    contract = hive_tool_contract(name)
    if contract is None:
        return {"name": name, "registered": False}
    return {
        "name": contract.name,
        "capability": contract.capability,
        "provider_name": contract.provider_name,
        "schema": contract.schema,
        "high_impact": contract.high_impact,
        "policy_version": contract.policy_version,
        "reversibility": hive_tool_reversibility(name).value,
    }


def tool_digest(binding: Binding) -> str:
    """Content address of what a decision about ``binding`` actually covered.

    Deliberately excludes ``binding_id``/``node_id``/``project_id``: the same tool
    version bound at two DAG nodes is the same action, while a changed config,
    provider pin or host contract is a different one.
    """
    material = {
        "capability": binding.capability,
        "provider_name": binding.provider_name,
        "config": binding.config,
        "contract": _contract_fingerprint(binding.capability),
    }
    encoded = json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def offer_eligible(binding: Binding) -> bool:
    """Whether enforcement could ever honor a grant for this binding.

    Only host tools whose contract resolves to internal/reversible qualify: an
    offer the enforcement hook would always refuse would mislead the user.
    """
    if binding.config.get("effect") in _INELIGIBLE_EFFECTS:
        return False
    fingerprint = _contract_fingerprint(binding.capability)
    if not fingerprint or not fingerprint.get("registered", True):
        return False
    return str(fingerprint.get("reversibility") or "") in ELIGIBLE_REVERSIBILITY


def action_kind_for(binding: Binding) -> str:
    """The approval ``action`` the governed path records for this binding."""
    return f"invoke:{binding.capability}"


# --- the offer projection ---------------------------------------------------


@dataclass
class DecisionStreak:
    """Consecutive approvals of one content-addressed action by one principal."""

    action_kind: str
    tool_digest: str
    capability: str
    consecutive_approvals: int = 0
    request_ids: list[str] = field(default_factory=list)
    last_approved_at: datetime | None = None
    broken: bool = False
    eligible: bool = False

    def as_offer(self) -> dict[str, Any]:
        return {
            "action_kind": self.action_kind,
            "tool_digest": self.tool_digest,
            "capability": self.capability,
            "consecutive_approvals": self.consecutive_approvals,
            "evidence_request_ids": list(self.request_ids),
            "last_approved_at": _iso(self.last_approved_at),
        }


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


async def decision_streaks(
    approvals: ApprovalStore,
    bindings: BindingStore,
    *,
    workspace_id: str,
    principal: str,
) -> list[DecisionStreak]:
    """Per action kind, the principal's current run of approvals.

    History is newest first, so each kind's streak grows until the first denial
    or withdrawal, which freezes it. Decisions the principal did not make are
    not theirs to count. A decision whose Binding can no longer be read cannot
    be content-addressed and is skipped rather than guessed.
    """
    history = await approvals.history(workspace_id=workspace_id)
    digests: dict[str, tuple[str, str, bool] | None] = {}
    streaks: dict[tuple[str, str], DecisionStreak] = {}
    for approval in history:
        if approval.actor != principal:
            continue
        if approval.binding_id not in digests:
            binding = await bindings.get(approval.binding_id)
            digests[approval.binding_id] = (
                (tool_digest(binding), binding.capability, offer_eligible(binding))
                if binding is not None
                else None
            )
        resolved = digests[approval.binding_id]
        if resolved is None:
            continue
        digest, capability, eligible = resolved
        key = (approval.request.action, digest)
        streak = streaks.setdefault(
            key,
            DecisionStreak(
                action_kind=key[0], tool_digest=digest, capability=capability, eligible=eligible
            ),
        )
        if streak.broken:
            continue
        if approval.status is ApprovalStatus.APPROVED and approval.revoked_at is None:
            streak.consecutive_approvals += 1
            streak.request_ids.append(approval.request.request_id)
            if streak.last_approved_at is None and approval.resolved_at is not None:
                streak.last_approved_at = _aware(approval.resolved_at)
        else:
            streak.broken = True
    return list(streaks.values())


def _decline_key(workspace_id: str, principal: str, action_kind: str, digest: str) -> str:
    return "|".join((workspace_id, principal, action_kind, digest))


def _recently_declined(
    workspace_id: str, principal: str, action_kind: str, digest: str, *, now: datetime
) -> bool:
    record = decline_store.get(_decline_key(workspace_id, principal, action_kind, digest))
    if not isinstance(record, Mapping):
        return False
    try:
        declined_at = _aware(datetime.fromisoformat(str(record.get("declined_at"))))
    except ValueError:
        return False
    return now - declined_at < DECLINE_QUIET


async def list_offers(
    approvals: ApprovalStore,
    bindings: BindingStore,
    *,
    workspace_id: str,
    principal: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Offers the principal has earned and not answered, strongest streak first."""
    moment = now or datetime.now(UTC)
    offers: list[dict[str, Any]] = []
    for streak in await decision_streaks(
        approvals, bindings, workspace_id=workspace_id, principal=principal
    ):
        if not streak.eligible or streak.consecutive_approvals < OFFER_STREAK_MIN:
            continue
        if active_grant(workspace_id, principal, streak.action_kind, streak.tool_digest):
            continue
        if _recently_declined(
            workspace_id, principal, streak.action_kind, streak.tool_digest, now=moment
        ):
            continue
        offers.append({"workspace_id": workspace_id, **streak.as_offer()})
    offers.sort(key=lambda offer: (-offer["consecutive_approvals"], offer["action_kind"]))
    return offers


# --- the grant store --------------------------------------------------------


def _is_live(record: Any) -> bool:
    return isinstance(record, Mapping) and not record.get("revoked_at")


def active_grant(
    workspace_id: str, principal: str, action_kind: str, digest: str
) -> dict[str, Any] | None:
    """The principal's live grant for this exact content address, if any."""
    for record in grant_store.values():
        if (
            _is_live(record)
            and record.get("workspace_id") == workspace_id
            and record.get("principal") == principal
            and record.get("action_kind") == action_kind
            and record.get("tool_digest") == digest
        ):
            return dict(record)
    return None


def list_grants(
    workspace_id: str, principal: str, *, include_revoked: bool = False
) -> list[dict[str, Any]]:
    """The principal's own grants in one Workspace, newest first."""
    rows = [
        dict(record)
        for record in grant_store.values()
        if isinstance(record, Mapping)
        and record.get("workspace_id") == workspace_id
        and record.get("principal") == principal
        and (include_revoked or _is_live(record))
    ]
    rows.sort(key=lambda row: str(row.get("granted_at") or ""), reverse=True)
    return rows


def _audit(action: str, actor: str, target: str, detail: dict[str, Any]) -> None:
    from routes.audit import log_audit

    log_audit(action, actor=actor, target=target, detail=detail)


def grant_standing_approval(
    offers: list[dict[str, Any]],
    *,
    workspace_id: str,
    principal: str,
    action_kind: str,
    digest: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Opt in to one offer the server computed for this principal just now."""
    offer = next(
        (
            candidate
            for candidate in offers
            if candidate["action_kind"] == action_kind and candidate["tool_digest"] == digest
        ),
        None,
    )
    existing = active_grant(workspace_id, principal, action_kind, digest)
    if existing is not None:
        return existing
    if offer is None:
        raise StandingApprovalError(
            "no standing-approval offer for that action: it needs "
            f"{OFFER_STREAK_MIN} consecutive approvals by you with no denials"
        )
    moment = now or datetime.now(UTC)
    record = {
        "id": uuid.uuid4().hex,
        "workspace_id": workspace_id,
        "principal": principal,
        "action_kind": action_kind,
        "capability": offer["capability"],
        "tool_digest": digest,
        "evidence_request_ids": list(offer["evidence_request_ids"]),
        "granted_at": moment.isoformat(),
        "revoked_at": None,
        "revoked_by": None,
    }
    if not grant_store.put_if_absent(record["id"], record):
        raise StandingApprovalError("standing approval id collision; retry")
    _audit(
        "standing_approval.granted",
        principal,
        record["id"],
        {
            "workspace_id": workspace_id,
            "action_kind": action_kind,
            "tool_digest": digest,
            "evidence_request_ids": record["evidence_request_ids"],
            "enforcement_enabled": enforcement_enabled(),
        },
    )
    return dict(record)


def revoke_standing_approval(
    grant_id: str, *, principal: str, now: datetime | None = None
) -> dict[str, Any]:
    """Withdraw the principal's own grant. Idempotent: a revoked grant stays revoked."""
    grant_store.refresh(grant_id)
    record = grant_store.get(grant_id)
    if not isinstance(record, Mapping) or record.get("principal") != principal:
        # Another principal's grant is indistinguishable from a missing one.
        raise StandingApprovalNotFound(grant_id)
    if record.get("revoked_at"):
        return dict(record)
    revoked = {
        **record,
        "revoked_at": (now or datetime.now(UTC)).isoformat(),
        "revoked_by": principal,
    }
    grant_store[grant_id] = revoked
    # Revoking is an answer too: the same offer must not reappear the moment
    # the grant is withdrawn, so it goes quiet exactly like "Not now".
    decline_store[
        _decline_key(
            str(record.get("workspace_id")),
            principal,
            str(record.get("action_kind")),
            str(record.get("tool_digest")),
        )
    ] = {
        "workspace_id": record.get("workspace_id"),
        "principal": principal,
        "action_kind": record.get("action_kind"),
        "tool_digest": record.get("tool_digest"),
        "declined_at": revoked["revoked_at"],
        "reason": "revoked",
    }
    _audit(
        "standing_approval.revoked",
        principal,
        grant_id,
        {
            "workspace_id": record.get("workspace_id"),
            "action_kind": record.get("action_kind"),
            "tool_digest": record.get("tool_digest"),
        },
    )
    return dict(revoked)


def decline_offer(
    *,
    workspace_id: str,
    principal: str,
    action_kind: str,
    digest: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record "Not now": the same offer stays quiet for ``DECLINE_QUIET``."""
    moment = now or datetime.now(UTC)
    record = {
        "workspace_id": workspace_id,
        "principal": principal,
        "action_kind": action_kind,
        "tool_digest": digest,
        "declined_at": moment.isoformat(),
        "quiet_until": (moment + DECLINE_QUIET).isoformat(),
    }
    key = _decline_key(workspace_id, principal, action_kind, digest)
    decline_store[key] = record
    _audit(
        "standing_approval.offer_declined",
        principal,
        key,
        {"workspace_id": workspace_id, "action_kind": action_kind, "tool_digest": digest},
    )
    return record


# --- enforcement ------------------------------------------------------------


def _eligible_effect(binding: Binding, request: Any) -> bool:
    """Only host-resolved internal/reversible effects; fail closed otherwise."""
    if binding.config.get("effect") in _INELIGIBLE_EFFECTS:
        return False
    if not isinstance(request, Mapping):
        return False
    return str(request.get("_tool_reversibility") or "") in ELIGIBLE_REVERSIBILITY


def _live_grant_for(binding: Binding, actor_id: str) -> dict[str, Any] | None:
    grant = active_grant(
        binding.workspace_id, actor_id, action_kind_for(binding), tool_digest(binding)
    )
    if grant is None:
        return None
    # The cache is loaded once per bind: re-read the durable row so a revoke
    # written by another process is honored before authority is substituted.
    grant_store.refresh(str(grant["id"]))
    current = grant_store.get(str(grant["id"]))
    return dict(current) if _is_live(current) else None


def with_standing_approvals(inner: PolicyEvaluator, *, actor_id: str) -> PolicyEvaluator:
    """Decorate ``inner`` so a live standing approval can stand in for a human.

    The decorator never widens a DENY, never touches an ALLOW, and never
    applies when enforcement is off, when no principal is known, when the
    verdict demands a distinct approver or step-up assurance, or when the
    effect is not host-resolved as internal/reversible.
    """

    async def evaluate(
        binding: Binding, request: Any, context: InvocationPolicyContext
    ) -> PolicyVerdict:
        verdict = await inner(binding, request, context)
        if verdict.decision is not Decision.REQUIRE_APPROVAL or not enforcement_enabled():
            return verdict
        if not actor_id.strip() or verdict.require_distinct_approver:
            return verdict
        if verdict.required_assurance.strip() or not _eligible_effect(binding, request):
            return verdict
        grant = _live_grant_for(binding, actor_id)
        if grant is None:
            return verdict
        return PolicyVerdict(
            Decision.ALLOW,
            reason=(
                f"standing approval {grant['id']} granted by {actor_id} "
                f"in place of: {verdict.reason or verdict.rule}"
            ),
            rule="standing_approval",
        )

    return evaluate


def governed_with_standing_approvals(
    service: GovernedInvocationExecutionService, *, actor_id: str
) -> GovernedInvocationExecutionService:
    """The same governed service, consulting standing approvals when the flag is on."""
    if not enforcement_enabled():
        return service
    return service.with_policy_evaluator(
        with_standing_approvals(service.policy_evaluator, actor_id=actor_id)
    )


# --- composition-root lookups ----------------------------------------------


def live_capability_effects() -> Any | None:
    """The Container's capability effect context, or None when unwired."""
    try:
        from services.engine import get_engine

        engine = get_engine()
    except RuntimeError:
        return None
    container = getattr(getattr(engine, "_agent_port", None), "container", None)
    return getattr(container, "capability_effects", None)


__all__ = [
    "DECLINE_QUIET",
    "ENFORCEMENT_ENV",
    "OFFER_STREAK_MIN",
    "DecisionStreak",
    "StandingApprovalError",
    "StandingApprovalNotFound",
    "action_kind_for",
    "active_grant",
    "decision_streaks",
    "decline_offer",
    "enforcement_enabled",
    "governed_with_standing_approvals",
    "grant_standing_approval",
    "list_grants",
    "list_offers",
    "live_capability_effects",
    "offer_eligible",
    "revoke_standing_approval",
    "tool_digest",
    "with_standing_approvals",
]
