"""Sentinel policy enforcement: pre-call and post-call security pipeline.

Pre-call: check permissions and resource limits, validate + repair args, audit log.
Post-call: Warden scan tool result, PII filter, token optimize, audit log.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any, Literal

from maistro.observability.metrics import maistro_security_block_total
from maistro.security._types import (
    AuditEntry,
    GateResult,
    SentinelVerdict,
    Violation,
    WardenVerdict,
)
from maistro.security.sentinel.approval_effects import (
    EffectApprovalRecord,
    check_effect_approval_gate,
)
from maistro.security.sentinel.approver_graph import ApproverGraph
from maistro.security.sentinel.argument_limits import ToolArgumentLimits, check_argument_limits
from maistro.security.sentinel.authz_types import AuthzDecision, Principal, Tier
from maistro.security.sentinel.delegation import (
    DelegationAuthority,
    DelegationDecision,
    DelegationRequest,
    utc_now,
)
from maistro.security.sentinel.elevation import ElevationStore, hash_args
from maistro.security.sentinel.integrity import DecisionSigner
from maistro.security.sentinel.permission_source import PermissionSource, resolve_live_table
from maistro.security.sentinel.pii_filter import scan_and_redact
from maistro.security.sentinel.rlphd import RlphdModel, RlphdThresholdStore, RlphdVerdict
from maistro.security.sentinel.token_optimizer import optimize_result
from maistro.security.sentinel.validator import validate_and_repair
from maistro.security.warden.detector import WardenContext
from maistro.security.warden.sanitizer import strip_terminal_escapes
from maistro.security.warden.sequence import SequenceScanner

logger = logging.getLogger("maistro.sentinel")

if TYPE_CHECKING:
    from maistro.events.durable_log import EventLogStore
    from maistro.security._types import AuditLog, AuthContext, PermissionTable
    from maistro.security.warden.detector import Warden

#: Stable identifier for the Sentinel policy in the ADR-037 event contract.
#: The snapshot (not this label) is what carries the tunables a decision read.
_POLICY_ID = "maistro.sentinel"


def _bounded_inputs_hash(args: dict[str, Any] | None, limits: ToolArgumentLimits) -> str:
    """Never serialize a rejected JSON bomb merely to produce audit evidence.

    Empty means unavailable (absent, non-JSON, or over the resource ceiling),
    not a digest of rejected arguments. The signed violation explains the refusal.
    """
    if args is None or check_argument_limits(args, limits=limits) is not None:
        return ""
    return hash_args(args)


def check_permission(
    auth_context: AuthContext,
    tool_name: str,
    permission_table: PermissionTable,
    *,
    allow_on_miss: bool = False,
) -> bool:
    """Resolve one tool authorization against ``permission_table``.

    Default is fail-closed (ADR-072726-0d6b, implemented for #1165): a tool
    absent from the table is denied, so an omitted or empty deployment table
    can never authorize every tool. ``allow_on_miss=True`` is the explicit
    compatibility mode for non-production/test/demo wiring that predates the
    fail-closed default; production composition roots must not pass it, and
    no configuration field routes to it.
    """
    if allow_on_miss and tool_name not in permission_table:
        return True
    return auth_context.can_use_tool(tool_name, permission_table)


def _principal_auth_context(principal: Principal) -> AuthContext:
    from maistro.security._types import AuthContext as _AuthContext

    return _AuthContext(user_id=principal.id, roles=frozenset(principal.roles))


def _delegation_detail(auth: AuthContext) -> str:
    """Audit provenance for a delegated call: the host grant it rests on.

    A delegated invocation is authorized by a host grant, not by the agent
    that asked for it, so the call audit names that grant. Only the host's
    own reference is recorded -- never request content.
    """
    if not auth.delegation_grant_ref:
        return ""
    return f"delegation_grant_ref={auth.delegation_grant_ref}"


def _join_detail(*parts: str) -> str:
    """Join audit detail fragments, skipping the empty ones."""
    return "; ".join(part for part in parts if part)


class Sentinel:
    """Policy enforcement at every boundary crossing.

    Pre-call: checks permission and argument resource limits, then validates args.
    Post-call: scans result for threats + PII, optimizes tokens, logs audit.
    """

    def __init__(
        self,
        *,
        warden: Warden,
        permission_table: PermissionTable,
        permission_source: PermissionSource | None = None,
        audit_log: AuditLog | None = None,
        tier_policy: dict[tuple[str, str], Tier] | None = None,
        approver_graph: ApproverGraph | None = None,
        elevation_store: ElevationStore | None = None,
        rlphd_model: RlphdModel | None = None,
        rlphd_threshold_store: RlphdThresholdStore | None = None,
        argument_limits: ToolArgumentLimits | None = None,
        allow_on_miss: bool = False,
        integrity_signer: DecisionSigner | None = None,
        event_log: EventLogStore | None = None,
        delegation_authority: DelegationAuthority | None = None,
        sequence_scanner: SequenceScanner | None = None,
    ) -> None:
        self._warden = warden
        self._permission_table = permission_table
        # Live permission authority (#1165, ADR-072726-0d6b): wired by
        # production composition roots so a decision consults canonical
        # capability state at the moment it is made, and a runtime capability
        # disable/revoke lands on the very next decision without a restart.
        # When set, it supersedes the static table; when it cannot decide,
        # the decision denies (fail-closed) -- the static table is never used
        # to rescue an unavailable source, because a stale snapshot must not
        # outvote a revoke.
        self._permission_source = permission_source
        self._audit_log = audit_log
        self._tier_policy = tier_policy or {}
        self._approver_graph = approver_graph
        self._elevation_store = elevation_store
        self._rlphd_model = rlphd_model
        self._rlphd_threshold_store = rlphd_threshold_store
        self._argument_limits = argument_limits or ToolArgumentLimits.from_environment()
        # Every Sentinel instance signs its decisions. Deployments may inject a
        # durable-key-backed signer; the default still protects the audit record
        # and exposes only public verification material.
        self._integrity_signer = integrity_signer or DecisionSigner()
        # The ADR-037 `policy.decision` event is appended to the existing
        # ADR-086 durable event log, never to a second event authority. A
        # standalone Sentinel (tests, embedded callers) has no log until a
        # composition root attaches one; the durable audit record is still
        # written and signed in either case.
        self._event_log = event_log
        # AgentIdentity manifests are requests, never grants. A missing host
        # authority therefore refuses delegation rather than consulting roster
        # state as an implicit allow-list.
        self._delegation_authority = delegation_authority
        # Fail-closed default (ADR-072726-0d6b, #1165): a tool absent from the
        # permission table is DENIED. allow_on_miss=True is the explicit
        # compatibility mode for non-production/test/demo wiring; it is never
        # set by a production composition root and no configuration field can
        # arm it, so the warning below is the loud trace of a permissive
        # construction.
        self._allow_on_miss = allow_on_miss
        # Observe-only aggregate scan over the caller's tool-result window (epic
        # #906, #2985). Unset by default, so every existing construction keeps
        # its exact behavior; when set, the verdict rides on GateResult and
        # never changes the allow/block decision or the sanitized text.
        self._sequence_scanner = sequence_scanner
        if allow_on_miss:
            logger.warning(
                "Sentinel armed in allow-on-miss COMPATIBILITY mode: tools absent "
                "from the permission table are ALLOWED. Non-production/test/demo "
                "use only (ADR-072726-0d6b); production wiring must configure an "
                "explicit permission source instead."
            )

    @property
    def verification_keyring(self) -> dict[str, str]:
        """Publishable verification-key reference set for pinned verification."""
        return self._integrity_signer.keyring

    def attach_event_log(self, event_log: EventLogStore) -> None:
        """Attach the canonical durable event log used for `policy.decision`."""
        self._event_log = event_log

    async def _effective_table(self) -> PermissionTable | None:
        """The permission table for THIS decision, or None when undecidable.

        A wired source is consulted live on every call -- that is the #1165
        runtime-revoke path: canonical capability/binding state changes reach
        the next decision without a process restart. With no source wired,
        the static construction table applies (unchanged legacy shape).
        """
        if self._permission_source is None:
            return self._permission_table
        return await resolve_live_table(self._permission_source)

    async def _permission_denial_reason(
        self,
        action: str,
        principal: Principal,
        table: PermissionTable | None,
    ) -> str | None:
        """Why this (action, principal) is denied right now, or None when permitted.

        ``table`` is the already-resolved permission table for this decision,
        including ``None`` for an unavailable source: it is never re-resolved
        here, so authorization and its signed snapshot always rest on the same
        read and an unavailable source denies fail-closed.
        """
        if table is None:
            return f"permission source unavailable for '{action}'; denied fail-closed"
        authorized = check_permission(
            _principal_auth_context(principal), action, table, allow_on_miss=self._allow_on_miss
        )
        if not authorized:
            return f"principal '{principal.id}' lacks capability for '{action}'"
        return None

    def _policy_snapshot(self, table: PermissionTable | None) -> str:
        """Capture the exact policy inputs used for this decision."""
        snapshot = {
            "permission_table": None
            if table is None
            else {name: sorted(roles) for name, roles in sorted(table.items())},
            "tier_policy": {
                f"{action}:{scope}": tier.value
                for (action, scope), tier in sorted(self._tier_policy.items())
            },
        }
        return json.dumps(snapshot, sort_keys=True, separators=(",", ":"))

    async def authorize_delegation(
        self,
        *,
        principal: Principal,
        owner_id: str,
        delegating_agent_id: str,
        target_agent_id: str,
        goal_id: str,
        run_id: str,
        invocation_id: str,
        scope: str,
        requested_actions: frozenset[str],
        artifact: str,
    ) -> DelegationDecision:
        """Resolve delegated authority from host policy, never agent metadata."""
        if self._delegation_authority is None:
            return DelegationDecision(False, reason="delegation authority is not configured")
        request = DelegationRequest(
            principal=principal,
            owner_id=owner_id,
            delegating_agent_id=delegating_agent_id,
            target_agent_id=target_agent_id,
            goal_id=goal_id,
            run_id=run_id,
            invocation_id=invocation_id,
            scope=scope,
            action="agent.delegate",
            requested_actions=requested_actions,
            artifact=artifact,
            requested_at=utc_now(),
        )
        result = self._delegation_authority.authorize(request, now=request.requested_at)
        if hasattr(result, "__await__"):
            result = await result
        return result

    def resolve_tier(
        self,
        action: str,
        principal: Principal,
        *,
        reversibility: str = "reversible",
        default: Tier | None = None,
    ) -> Tier:
        """Resolve host policy; caller declarations are never inputs.

        ``default`` is used for compatibility adapters whose untrusted shape
        must be denied unless a host policy entry explicitly opts it in.
        """
        for scope in (*principal.scopes, *principal.roles):
            tier = self._tier_policy.get((action, scope))
            if tier is not None:
                return tier
        if default is not None:
            return default
        if reversibility == "irreversible":
            return Tier.SELF_ELEVATION
        return Tier.OPEN

    async def _check_authorize_denials(
        self,
        action: str,
        principal: Principal,
        *,
        tier: Tier,
        table: dict[str, frozenset[str]] | None,
        within_budget: bool,
    ) -> AuthzDecision | None:
        denial_reason = await self._permission_denial_reason(action, principal, table)
        if denial_reason is not None:
            return AuthzDecision(
                tier=tier,
                authorized=False,
                needs="none",
                approver_scope=None,
                within_budget=within_budget,
                rlphd=None,
                reason=denial_reason,
            )
        if not within_budget:
            return AuthzDecision(
                tier=tier,
                authorized=False,
                needs="none",
                approver_scope=None,
                within_budget=False,
                rlphd=None,
                reason="over budget",
            )
        if tier == Tier.BLOCKED:
            return AuthzDecision(
                tier=tier,
                authorized=False,
                needs="none",
                approver_scope=None,
                within_budget=True,
                rlphd=None,
                reason="action is blocked",
            )
        return None

    async def _resolve_post_gate_decision(
        self,
        action: str,
        principal: Principal,
        *,
        tier: Tier,
        args: dict[str, Any] | None,
        rlphd_features: dict[str, float] | None,
        task_id: str | None,
    ) -> AuthzDecision:
        needs = self._resolve_needs(tier, principal)
        if tier == Tier.SELF_ELEVATION:
            cleared = await self._check_elevation_grant(
                action, principal, needs, args, task_id=task_id
            )
            if cleared is not None:
                return cleared

        approver_scope: str | None = None
        if tier == Tier.DELEGATED and self._approver_graph is not None:
            requester_scope = principal.scopes[0] if principal.scopes else principal.id
            approver_scope = self._approver_graph.resolve(action, requester_scope)

        rlphd_verdict: RlphdVerdict | None = None
        if tier == Tier.DELEGATED:
            rlphd_verdict, auto_acted_decision = await self._try_rlphd(
                action, principal, approver_scope, rlphd_features
            )
            if auto_acted_decision is not None:
                return auto_acted_decision

        return AuthzDecision(
            tier=tier,
            authorized=True,
            needs=needs,
            approver_scope=approver_scope,
            within_budget=True,
            rlphd=rlphd_verdict,
            reason="",
        )

    async def authorize(
        self,
        action: str,
        principal: Principal,
        *,
        reversibility: str = "reversible",
        within_budget: bool = True,
        args: dict[str, Any] | None = None,
        rlphd_features: dict[str, float] | None = None,
        task_id: str | None = None,
        effect_class: str | None = None,
        approval_record: EffectApprovalRecord | Mapping[str, Any] | None = None,
        autonomy_mode: str = "autonomous",
        run_id: str | None = None,
        grant_digest: str | None = None,
    ) -> AuthzDecision:
        """ADR-068 steps 1-4, with a signed ``policy.decision`` record."""
        tier = self.resolve_tier(action, principal, reversibility=reversibility)
        table = await self._effective_table()
        policy_snapshot = self._policy_snapshot(table)
        # The signed contract names the inputs the decision was taken on, so a
        # later reader can tell whether a record covers *this* call or a
        # different one. Hashed, never raw: args can carry secrets.
        inputs_hash = _bounded_inputs_hash(args, self._argument_limits)

        early_denial = await self._check_authorize_denials(
            action,
            principal,
            tier=tier,
            table=table,
            within_budget=within_budget,
        )
        if early_denial is not None:
            return await self._record_authorization(
                action, principal, early_denial, policy_snapshot, inputs_hash, task_id=task_id
            )

        # SECURITY-REVIEW: Mandatory approval effects (SPEC-121626-52fd @AC-10)
        # cannot be bypassed by Tier.OPEN, autonomy_mode="autonomous", prior
        # elevation grants, or RLPHD auto-action.
        effect_pause = await self._enforce_authorize_effect_gate(
            action=action,
            principal=principal,
            tier=tier,
            policy_snapshot=policy_snapshot,
            inputs_hash=inputs_hash,
            task_id=task_id,
            effect_class=effect_class,
            approval_record=approval_record,
            autonomy_mode=autonomy_mode,
            run_id=run_id,
            grant_digest=grant_digest,
        )
        if effect_pause is not None:
            return effect_pause

        decision = await self._resolve_post_gate_decision(
            action,
            principal,
            tier=tier,
            args=args,
            rlphd_features=rlphd_features,
            task_id=task_id,
        )
        return await self._record_authorization(
            action, principal, decision, policy_snapshot, inputs_hash, task_id=task_id
        )

    async def _record_authorization(
        self,
        action: str,
        principal: Principal,
        decision: AuthzDecision,
        policy_snapshot: str,
        inputs_hash: str = "",
        *,
        task_id: str | None = None,
    ) -> AuthzDecision:
        verdict = "allowed" if decision.authorized else "denied"
        if decision.needs != "none" and decision.authorized:
            verdict = "elevate"
        payload_data: dict[str, Any] = {
            "tier": decision.tier.value,
            "authorized": decision.authorized,
            "needs": decision.needs,
            "approver_scope": decision.approver_scope,
            "within_budget": decision.within_budget,
            "reason": decision.reason,
            "rlphd": asdict(decision.rlphd) if decision.rlphd is not None else None,
            "principal": asdict(principal),
        }
        if task_id is not None:
            payload_data["task_id"] = task_id
        entry = await self._log_audit(
            boundary="policy.decision",
            user_id=principal.id,
            team_id=principal.scopes[0] if principal.scopes else "",
            tool_name=action,
            action=action,
            principal_id=principal.id,
            verdict=verdict,
            detail=decision.reason,
            policy_snapshot=policy_snapshot,
            payload=json.dumps(
                payload_data,
                sort_keys=True,
                separators=(",", ":"),
            ),
            inputs_hash=inputs_hash,
        )
        return replace(decision, integrity=entry.integrity)

    def _resolve_needs(
        self, tier: Tier, principal: Principal
    ) -> Literal["none", "self_elevation", "scoped_2fa", "delegated", "admin"]:
        if tier in (Tier.OPEN, Tier.ROLE_AUTO):
            return "none"
        if tier == Tier.SELF_ELEVATION:
            return "scoped_2fa" if principal.kind == "agent" else "self_elevation"
        if tier == Tier.DELEGATED:
            return "delegated"
        return "admin"  # Tier.ADMIN

    async def _check_elevation_grant(
        self,
        action: str,
        principal: Principal,
        needs: Literal["none", "self_elevation", "scoped_2fa", "delegated", "admin"],
        args: dict[str, Any] | None,
        *,
        task_id: str | None = None,
    ) -> AuthzDecision | None:
        """Return a cleared AuthzDecision if a prior elevation grant covers this call, else None."""
        if self._elevation_store is None:
            return None
        args_hash = hash_args(args) if needs == "scoped_2fa" and args else None
        grant = await self._elevation_store.find_valid(
            principal.id, action, args_hash, task_id=task_id
        )
        if grant is None:
            return None
        return AuthzDecision(
            tier=Tier.SELF_ELEVATION,
            authorized=True,
            needs="none",
            approver_scope=None,
            within_budget=True,
            rlphd=None,
            reason="cleared by a prior elevation grant",
        )

    async def _try_rlphd(
        self,
        action: str,
        principal: Principal,
        approver_scope: str | None,
        rlphd_features: dict[str, float] | None,
    ) -> tuple[RlphdVerdict | None, AuthzDecision | None]:
        """Predict and maybe auto-act at the DELEGATED tier; returns (verdict, auto_acted_decision)."""
        if self._rlphd_model is None or self._rlphd_threshold_store is None:
            return None, None
        opted_in = await self._rlphd_threshold_store.opted_in(principal.id, action)
        if not opted_in:
            return None, None
        theta = await self._rlphd_threshold_store.get_theta(principal.id, action, "delegated")
        p = self._rlphd_model.predict(rlphd_features or {})
        auto_acted = p >= theta
        verdict = RlphdVerdict(p=p, theta=theta, auto_acted=auto_acted)
        if not auto_acted:
            return verdict, None
        decision = AuthzDecision(
            tier=Tier.DELEGATED,
            authorized=True,
            needs="none",
            approver_scope=approver_scope,
            within_budget=True,
            rlphd=verdict,
            reason="auto-acted by RLPHD prediction",
        )
        return verdict, decision

    async def _deny_expired_delegation(
        self,
        *,
        tool_name: str,
        auth: AuthContext,
        detail: str,
    ) -> SentinelVerdict | None:
        """Fail closed when the delegated grant lapsed; ``None`` means still live.

        Expiry is re-checked on every tool call, not only when the delegation
        began, so a grant that lapses mid-run stops authorizing. Kept as its
        own method so ``pre_call`` does not accumulate another branch.
        """
        expires_at = getattr(auth, "delegation_expires_at", None)
        if expires_at is None or utc_now() < expires_at:
            return None
        violations = (
            Violation(
                boundary="pre_call",
                rule="delegation_expired",
                severity="error",
                detail=(
                    f"Delegated authority expired at {expires_at.isoformat()}; denied fail-closed"
                ),
            ),
        )
        await self._log_audit(
            boundary="pre_call",
            user_id=auth.user_id,
            org_id=auth.org_id,
            team_id=auth.team_id,
            tool_name=tool_name,
            verdict="denied",
            violations=violations,
            detail=detail,
        )
        return SentinelVerdict(allowed=False, violations=violations)

    async def _deny_missing_permission(
        self,
        *,
        tool_name: str,
        args: dict[str, Any],
        auth: AuthContext,
        table: dict[str, frozenset[str]] | None,
        delegation_detail: str,
    ) -> SentinelVerdict | None:
        if table is not None and check_permission(
            auth, tool_name, table, allow_on_miss=self._allow_on_miss
        ):
            return None
        violations = (
            Violation(
                boundary="pre_call",
                rule="permission_denied",
                severity="error",
                detail=(
                    "Permission source unavailable; denied fail-closed"
                    if table is None
                    else f"User '{auth.user_id}' lacks permission for tool '{tool_name}'"
                ),
            ),
        )
        await self._log_audit(
            boundary="pre_call",
            user_id=auth.user_id,
            org_id=auth.org_id,
            team_id=auth.team_id,
            tool_name=tool_name,
            verdict="denied",
            violations=violations,
            policy_snapshot=self._policy_snapshot(table),
            inputs_hash=_bounded_inputs_hash(args, self._argument_limits),
            detail=delegation_detail,
        )
        return SentinelVerdict(allowed=False, violations=violations)

    async def _deny_effect_approval(
        self,
        *,
        tool_name: str,
        args: dict[str, Any],
        auth: AuthContext,
        table: dict[str, frozenset[str]] | None,
        delegation_detail: str,
        effect_class: str | None,
        approval_record: EffectApprovalRecord | Mapping[str, Any] | None,
        autonomy_mode: str,
        run_id: str | None,
        grant_digest: str | None,
    ) -> SentinelVerdict | None:
        if effect_class is None:
            return None
        gate_decision = check_effect_approval_gate(
            effect_class,
            approval_record=approval_record,
            autonomy_mode=autonomy_mode,
            run_id=run_id,
            grant_digest=grant_digest,
        )
        if not gate_decision.requires_hitl:
            return None
        violations = (
            Violation(
                boundary="pre_call",
                rule="approval_required_effect",
                severity="error",
                detail=gate_decision.reason,
            ),
        )
        await self._log_audit(
            boundary="pre_call",
            user_id=auth.user_id,
            org_id=auth.org_id,
            team_id=auth.team_id,
            tool_name=tool_name,
            verdict="denied",
            violations=violations,
            detail=_join_detail(delegation_detail, gate_decision.reason),
            policy_snapshot=self._policy_snapshot(table),
            inputs_hash=_bounded_inputs_hash(args, self._argument_limits),
        )
        if gate_decision.gate_event is not None:
            await self._emit_gate_queued_event(
                action=tool_name,
                principal_id=auth.user_id,
                gate_event=gate_decision.gate_event,
            )
        return SentinelVerdict(allowed=False, violations=violations)

    async def _deny_argument_limits(
        self,
        *,
        tool_name: str,
        args: dict[str, Any],
        auth: AuthContext,
        table: dict[str, frozenset[str]] | None,
        delegation_detail: str,
    ) -> SentinelVerdict | None:
        limit_violation = check_argument_limits(args, limits=self._argument_limits)
        if limit_violation is None:
            return None
        violations = (limit_violation,)
        await self._log_audit(
            boundary="pre_call",
            user_id=auth.user_id,
            org_id=auth.org_id,
            team_id=auth.team_id,
            tool_name=tool_name,
            verdict="denied",
            violations=violations,
            detail=_join_detail(delegation_detail, limit_violation.detail),
            policy_snapshot=self._policy_snapshot(table),
            inputs_hash="",
        )
        return SentinelVerdict(allowed=False, violations=violations)

    async def pre_call(
        self,
        tool_name: str,
        args: dict[str, Any],
        auth: AuthContext,
        schema: dict[str, Any],
        *,
        effect_class: str | None = None,
        approval_record: EffectApprovalRecord | Mapping[str, Any] | None = None,
        autonomy_mode: str = "autonomous",
        run_id: str | None = None,
        grant_digest: str | None = None,
    ) -> SentinelVerdict:
        table = await self._effective_table()
        delegation_detail = _delegation_detail(auth)
        expired = await self._deny_expired_delegation(
            tool_name=tool_name, auth=auth, detail=delegation_detail
        )
        if expired is not None:
            return expired

        perm_denied = await self._deny_missing_permission(
            tool_name=tool_name,
            args=args,
            auth=auth,
            table=table,
            delegation_detail=delegation_detail,
        )
        if perm_denied is not None:
            return perm_denied

        effect_denied = await self._deny_effect_approval(
            tool_name=tool_name,
            args=args,
            auth=auth,
            table=table,
            delegation_detail=delegation_detail,
            effect_class=effect_class,
            approval_record=approval_record,
            autonomy_mode=autonomy_mode,
            run_id=run_id,
            grant_digest=grant_digest,
        )
        if effect_denied is not None:
            return effect_denied

        limit_denied = await self._deny_argument_limits(
            tool_name=tool_name,
            args=args,
            auth=auth,
            table=table,
            delegation_detail=delegation_detail,
        )
        if limit_denied is not None:
            return limit_denied

        schema_verdict = validate_and_repair(args, schema)
        violations = tuple(schema_verdict.violations)
        verdict = SentinelVerdict(
            allowed=schema_verdict.allowed,
            repaired=schema_verdict.repaired,
            repaired_data=schema_verdict.repaired_data,
            violations=violations,
        )
        await self._log_audit(
            boundary="pre_call",
            user_id=auth.user_id,
            org_id=auth.org_id,
            team_id=auth.team_id,
            tool_name=tool_name,
            verdict="allowed" if verdict.allowed else "denied",
            violations=violations,
            detail=_join_detail(
                delegation_detail,
                f"repaired={schema_verdict.repaired}" if schema_verdict.repaired else "",
            ),
            repaired_data=schema_verdict.repaired_data if schema_verdict.repaired else None,
            policy_snapshot=self._policy_snapshot(table),
            inputs_hash=hash_args(args),
        )
        return verdict

    async def post_call(
        self,
        tool_name: str,
        result: str,
        auth: AuthContext,
        *,
        context: list[WardenContext] | None = None,
    ) -> str:
        """Return sanitized output after scanning its bounded prior context."""
        outcome = await self.process_output(tool_name, result, auth, context=context)
        if outcome.blocked:
            return "[Tool result blocked by Warden -- contained injection attempt]"
        return outcome.sanitized_text

    async def process_output(
        self,
        tool_name: str,
        result: str,
        auth: AuthContext,
        *,
        context: list[WardenContext] | None = None,
        compress_tool_result: bool = True,
    ) -> GateResult:
        """Apply the post-call policy and return its structured security outcome.

        ``post_call`` remains the compatibility API for agent strategies. Output
        projection boundaries use this method so they can distinguish a refusal
        from an allowed, explicitly sanitized value without repeating Warden or
        PII policy logic.

        Final-answer boundaries pass ``compress_tool_result=False``: Warden and
        PII processing still run, but the tool-result token optimization (which
        caps output at ``MAX_RESULT_LENGTH``) is skipped so the client receives
        the complete sanitized answer rather than a truncated tool result.
        """
        violations: list[Violation] = []
        processed = strip_terminal_escapes(result)

        # SECURITY-REVIEW: agent/tool output is untrusted until Warden and PII
        # processing complete; do not log or persist ``result`` before this gate.
        scan_kwargs = {"context": context} if context else {}
        warden_verdict = await self._warden.scan(processed, "tool_result", **scan_kwargs)
        if not warden_verdict.clean:
            violations.append(
                Violation(
                    boundary="post_call",
                    rule="warden_tool_result",
                    severity="error",
                    detail="Untrusted output refused by Warden",
                )
            )
            maistro_security_block_total.inc(
                gate="sentinel_output",
                reason="unsafe_output",
            )
            logger.warning("Untrusted output blocked by Sentinel")
            await self._log_audit(
                boundary="post_call",
                user_id=auth.user_id,
                org_id=auth.org_id,
                team_id=auth.team_id,
                tool_name=tool_name,
                verdict="flagged",
                violations=tuple(violations),
            )
            return GateResult(
                sanitized_text="",
                warden_verdict=warden_verdict,
                blocked=True,
                block_reason="unsafe_output",
            )

        processed, pii_matches = scan_and_redact(processed)
        if pii_matches:
            violations.append(
                Violation(
                    boundary="post_call",
                    rule="pii_detected",
                    severity="warning",
                    detail=f"Redacted {len(pii_matches)} PII pattern(s): "
                    + ", ".join(m.pii_type for m in pii_matches),
                )
            )

        if compress_tool_result:
            processed = optimize_result(processed, tool_name)

        sequence_verdict = None
        if self._sequence_scanner is not None and context:
            # The window holds sanitized results, so the current result joins it
            # after redaction and compression -- the same text the caller will
            # append. A failure to aggregate is recorded, never raised: the
            # per-message decision above already stands.
            sequence_verdict = await self._sequence_scanner.scan(
                (*context, WardenContext(processed))
            )
            if not sequence_verdict.clean:
                # Content-free evidence only: flags, fragment indexes and sizes.
                logger.warning(
                    "Sequence scanner flagged the tool-result window "
                    "(fragments=%d, bytes=%d, truncated=%s): %s",
                    sequence_verdict.fragment_count,
                    sequence_verdict.scanned_bytes,
                    sequence_verdict.truncated,
                    [(finding.flag, finding.contributing) for finding in sequence_verdict.findings],
                )

        await self._log_audit(
            boundary="post_call",
            user_id=auth.user_id,
            org_id=auth.org_id,
            team_id=auth.team_id,
            tool_name=tool_name,
            verdict="clean" if not violations else "flagged",
            violations=tuple(violations),
        )

        return GateResult(
            sanitized_text=processed,
            warden_verdict=warden_verdict,
            sequence_verdict=sequence_verdict,
        )

    async def record_output_handler_outcome(
        self,
        tool_name: str,
        outcome: Literal["failed", "error", "invalid_result"],
    ) -> None:
        """Record a static, identity-free terminal handler outcome."""
        rules = {
            "failed": "handler_failed",
            "error": "handler_error",
            "invalid_result": "handler_invalid_result",
        }
        await self._log_audit(
            boundary="post_call",
            user_id="",
            team_id="",
            tool_name=tool_name,
            verdict="error",
            violations=(
                Violation(
                    boundary="post_call",
                    rule=rules[outcome],
                    severity="error",
                ),
            ),
        )

    async def record_output_security_error(self, tool_name: str) -> None:
        """Record a static, identity-free fail-closed output-gate outcome."""
        await self._log_audit(
            boundary="post_call",
            user_id="",
            team_id="",
            tool_name=tool_name,
            verdict="error",
            violations=(
                Violation(
                    boundary="post_call",
                    rule="output_security_error",
                    severity="error",
                ),
            ),
        )

    async def _log_audit(
        self,
        *,
        boundary: str,
        user_id: str,
        org_id: str = "",
        team_id: str = "",
        tool_name: str,
        verdict: str,
        violations: tuple[Violation, ...] = (),
        detail: str = "",
        repaired_data: dict[str, Any] | None = None,
        action: str = "",
        principal_id: str = "",
        policy_snapshot: str = "",
        payload: str = "",
        inputs_hash: str = "",
    ) -> AuditEntry:
        if repaired_data and not detail:
            detail = f"repaired_data_keys={list(repaired_data.keys())}"
        entry = AuditEntry(
            boundary=boundary,
            user_id=user_id,
            team_id=team_id,
            org_id=org_id,
            tool_name=tool_name,
            verdict=verdict,
            violations=violations,
            detail=detail,
            action=action or tool_name,
            principal_id=principal_id or user_id,
            policy_snapshot=policy_snapshot,
            payload=payload,
            inputs_hash=inputs_hash,
        )
        # Sign before handing the record to any audit implementation. This
        # keeps the guarantee independent of whether storage is durable.
        entry = replace(entry, integrity=self._integrity_signer.sign(entry))
        if self._audit_log is not None:
            try:
                await self._audit_log.log(entry)
            except Exception:
                logger.error("Security audit log write failed")
        await self._emit_policy_event(entry)
        return entry

    async def _emit_policy_event(self, entry: AuditEntry) -> None:
        """Append the ADR-037 `policy.decision` event for a signed record.

        Decision durability must not depend on the event log: the signed audit
        write above is the authoritative record, so a failing event backend is
        reported loudly but does not turn a policy decision into an exception.
        The payload carries only public material and the same `inputs_hash` the
        signature commits to, allowing an event reader to correlate the event
        with the durable decision record without reading secrets.
        """
        if self._event_log is None:
            return
        integrity = entry.integrity
        try:
            await self._event_log.append(
                "policy.decision",
                entity_type="policy_decision",
                entity_id=entry.action or entry.tool_name or "",
                source="maistro.security.sentinel",
                payload={
                    "policy_id": _POLICY_ID,
                    "boundary": entry.boundary,
                    "decision": entry.verdict,
                    "inputs_hash": entry.inputs_hash,
                    "action": entry.action or entry.tool_name,
                    "principal_id": entry.principal_id,
                    "policy_snapshot": entry.policy_snapshot,
                    "integrity": (
                        {
                            "key_id": integrity.key_id,
                            "algorithm": integrity.algorithm,
                            "signature": integrity.signature,
                            "public_key": integrity.public_key,
                        }
                        if integrity is not None
                        else None
                    ),
                },
            )
        except Exception:
            logger.error("Policy decision event append failed")

    async def _enforce_authorize_effect_gate(
        self,
        *,
        action: str,
        principal: Principal,
        tier: Tier,
        policy_snapshot: str,
        inputs_hash: str,
        task_id: str | None,
        effect_class: str | None,
        approval_record: EffectApprovalRecord | Mapping[str, Any] | None,
        autonomy_mode: str,
        run_id: str | None,
        grant_digest: str | None,
    ) -> AuthzDecision | None:
        if effect_class is None:
            return None
        gate_decision = check_effect_approval_gate(
            effect_class,
            approval_record=approval_record,
            autonomy_mode=autonomy_mode,
            run_id=run_id,
            grant_digest=grant_digest,
        )
        if not gate_decision.requires_hitl:
            return None
        escalated_tier = Tier.ADMIN if tier == Tier.ADMIN else Tier.DELEGATED
        requester_scope = principal.scopes[0] if principal.scopes else principal.id
        gate_approver_scope = (
            self._approver_graph.resolve(action, requester_scope)
            if self._approver_graph is not None
            else None
        )
        decision = AuthzDecision(
            tier=escalated_tier,
            authorized=False,
            needs="admin" if escalated_tier == Tier.ADMIN else "delegated",
            approver_scope=gate_approver_scope,
            within_budget=True,
            rlphd=None,
            reason=gate_decision.reason,
        )
        recorded = await self._record_authorization(
            action, principal, decision, policy_snapshot, inputs_hash, task_id=task_id
        )
        if gate_decision.gate_event is not None:
            await self._emit_gate_queued_event(
                action=action,
                principal_id=principal.id,
                gate_event=gate_decision.gate_event,
            )
        return recorded

    async def _emit_gate_queued_event(
        self,
        *,
        action: str,
        principal_id: str,
        gate_event: Mapping[str, Any],
    ) -> None:
        """Emit a canonical ``gate.queued`` event when a mandatory effect pauses for HITL."""
        if self._event_log is None:
            return
        try:
            await self._event_log.append(
                "gate.queued",
                entity_type="approval_gate",
                entity_id=action,
                source="maistro.security.sentinel",
                payload={
                    **dict(gate_event),
                    "action": action,
                    "principal_id": principal_id,
                },
            )
        except Exception:
            logger.error("Gate queued event append failed")


def _detection_layer(verdict: WardenVerdict) -> str:
    for flag in verdict.flags:
        if flag.startswith("llm_classification"):
            return "Layer 3 (LLM)"
        if flag.startswith("prescriptive_"):
            return "Layer 2.5 (Semantic)"
        if flag.startswith("high_instruction") or flag.startswith("encoded_"):
            return "Layer 2 (Heuristic)"
    return "Layer 1 (Pattern)"
