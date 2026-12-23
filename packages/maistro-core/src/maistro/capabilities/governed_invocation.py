"""Policy enforcement and causal audit events around canonical capability Invocations."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from maistro.capabilities.approval_store import (
    APPROVAL_DECISION_WINDOW,
    MAX_APPROVAL_DECISION_WINDOW,
    ApprovalStatus,
    ApprovalStore,
    DurableApproval,
    approval_policy_violation,
    approval_request_digest,
    redact_approval_value,
)
from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.expected_effect import ExpectedEffectEvidence
from maistro.capabilities.invocation import (
    Invocation,
    InvocationExecutionService,
    InvocationStatus,
    InvocationUsage,
    ProviderExecutor,
    ProviderReconciliationAdapter,
    ProviderResolver,
    ReconciliationDisposition,
    UsageExtractor,
)
from maistro.capabilities.providers.extension_attribution import (
    InvalidAttribution,
    attribution_from_payload,
)
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.events.envelope import EventEnvelope, EventStore
from maistro.policy.types import Decision, PolicyVerdict

logger = logging.getLogger(__name__)


def _extension_provenance(binding: Binding | ResolvedBinding) -> dict[str, Any]:
    """The declared extension attribution on this binding, as Event provenance.

    M9-I1 (#976): a wiring that carries an extension package identity (an
    adapter Binding bootstrapped from a declaring spec) rides into the terminal
    audit event under ``provenance["extension"]`` — beside the canonical
    caller/Workspace/Run/NodeRun/Attempt/Invocation fields, never inside the
    correlation namespace. The fragment is decoded fail-soft: telemetry
    enrichment must never break the effect ledger, so a missing or malformed
    payload omits the fragment (with a warning) instead of failing the event.
    """

    raw = binding.config.get("extension_attribution")
    if raw is None:
        return {}
    try:
        return attribution_from_payload(raw).provenance_payload()
    except InvalidAttribution as exc:
        logger.warning(
            "binding %s carries a malformed extension attribution; "
            "omitting it from event provenance: %s",
            binding.binding_id,
            exc,
        )
        return {}


@dataclass(frozen=True)
class InvocationPolicyContext:
    """Canonical execution identity available to capability policy evaluation.

    ``approved`` is false for the ordinary prospective evaluation. When a
    durable human approval already exists for the exact logical effect payload,
    the evaluator is called once more with ``approved=True`` before provider
    dispatch. Stateful evaluators such as ``SequencePolicyEngine.charge`` must
    use that flag so the approved action is committed to cumulative policy state.
    """

    run_id: str
    node_run_id: str
    attempt_id: str
    effect_key: str
    effect_scope: str | None = None
    approved: bool = False


PolicyEvaluator = Callable[[Binding, Any, InvocationPolicyContext], Awaitable[PolicyVerdict]]


class InvocationDenied(PermissionError):
    """Policy explicitly denied a capability Invocation."""


class InvocationApprovalRequired(PermissionError):
    """Policy requires human approval before an Invocation may proceed."""


class InvocationApprovalPending(InvocationApprovalRequired):
    """A durable approval request exists and execution may release its worker."""

    def __init__(self, request_id: str, message: str) -> None:
        self.request_id = request_id
        super().__init__(message)


class GovernedInvocationExecutionService:
    """Apply policy once, record the decision, then cross the Invocation boundary.

    Physical provider-call lifecycle and effect idempotency remain delegated to
    :class:`InvocationExecutionService`. When an ApprovalStore is supplied,
    REQUIRE_APPROVAL is keyed to the logical effect so a later Attempt reuses
    the same durable human decision rather than manufacturing another request.

    The container composes this wrapper for canonical effect consumers; the
    model egress composition uses the default M1 policy path in production.
    Policy events and approvals remain governed side effects; neither path may
    bypass the Invocation service or its effect identity. Stronger policy and
    durable approval stores can be supplied by later compositions without
    introducing a second execution authority.
    """

    def __init__(
        self,
        *,
        invocation_service: InvocationExecutionService,
        event_store: EventStore,
        policy_evaluator: PolicyEvaluator,
        approval_store: ApprovalStore | None = None,
    ) -> None:
        self._invocations = invocation_service
        self._events = event_store
        self._policy = policy_evaluator
        self._approvals = approval_store

    def with_policy_evaluator(
        self, policy_evaluator: PolicyEvaluator
    ) -> GovernedInvocationExecutionService:
        """Share lifecycle/event authorities while narrowing policy for a consumer."""
        return GovernedInvocationExecutionService(
            invocation_service=self._invocations,
            event_store=self._events,
            policy_evaluator=policy_evaluator,
            approval_store=self._approvals,
        )

    async def latest_effect(
        self,
        *,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        effect_key: str,
        effect_scope: str | None = None,
    ) -> Invocation | None:
        """Expose canonical effect history without bypassing governed execution.

        A non-``None`` ``effect_scope`` widens the read across NodeRuns, exactly
        as it does on the service beneath. A caller that dispatched under an
        EFFECT_KEY contract has to be able to ask the same question it was
        admitted under, or the lookup silently misses its own completed
        effect.
        """

        return await self._invocations.latest_effect(
            binding=binding,
            run_id=run_id,
            node_run_id=node_run_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )

    async def discover_ambiguous(self, *, stale_before: datetime) -> list[Invocation]:
        """Expose stale-effect discovery through the governed composition root."""

        return await self._invocations.discover_ambiguous(stale_before=stale_before)

    async def record_expected_effect_observation(
        self, invocation_id: str, observed_post_state: Any
    ) -> Invocation:
        """Persist tool prediction observations without exposing the store."""

        return await self._invocations.record_expected_effect_observation(
            invocation_id, observed_post_state
        )

    @staticmethod
    def expected_effect_mismatch_event(invocation: Invocation, *, tool_name: str) -> EventEnvelope:
        """Build mismatch evidence through the canonical Invocation authority."""

        return cast(
            EventEnvelope,
            InvocationExecutionService.expected_effect_mismatch_event(
                invocation, tool_name=tool_name
            ),
        )

    async def reconcile(
        self,
        invocation_id: str,
        *,
        disposition: ReconciliationDisposition,
        source: str,
        actor: str,
        reason: str,
        evidence: Any | None,
        workspace_id: str,
        project_id: str,
        result: Any | None = None,
        stale_before: datetime | None = None,
        usage: InvocationUsage | None = None,
    ) -> Invocation:
        """Resolve evidence without creating a provider-dispatch bypass."""

        settled = await self._invocations.reconcile(
            invocation_id,
            disposition=disposition,
            source=source,
            actor=actor,
            reason=reason,
            evidence=evidence,
            workspace_id=workspace_id,
            project_id=project_id,
            result=result,
            stale_before=stale_before,
            usage=usage,
        )
        await self._append_reconciliation_event(settled)
        return settled

    async def reconcile_with_provider(
        self,
        invocation_id: str,
        adapter: ProviderReconciliationAdapter,
        *,
        stale_before: datetime | None = None,
    ) -> Invocation:
        """Delegate provider evidence while retaining Invocation authority."""

        settled = await self._invocations.reconcile_with_provider(
            invocation_id, adapter, stale_before=stale_before
        )
        await self._append_reconciliation_event(settled)
        return settled

    async def _append_reconciliation_event(self, invocation: Invocation) -> None:
        """Announce a reconciled terminal state on the event stream (#1118 review).

        Consumers that saw `capability.invocation.unknown` (or nothing, after a
        process death) would otherwise never learn the canonical row settled.
        The event id carries the status, so an already-announced state is a
        no-op and a reconciliation that left the row UNKNOWN announces nothing
        new.
        """
        if invocation.status not in {InvocationStatus.COMPLETED, InvocationStatus.FAILED}:
            return
        await self._append_terminal_event(
            invocation,
            causation_id=(
                f"capability-reconciliation-{invocation.invocation_id}-"
                f"{len(invocation.reconciliation_history)}"
            ),
        )

    async def invoke(
        self,
        *,
        binding: Binding,
        run_id: str,
        node_run_id: str | None,
        attempt_id: str | None,
        effect_key: str,
        request: Any,
        effect_scope: str | None = None,
        resolver: ProviderResolver,
        executor: ProviderExecutor,
        usage_from: UsageExtractor | None = None,
        expected_effect: ExpectedEffectEvidence | None = None,
        actor_id: str = "",
    ) -> Invocation:
        effect_scope = self._normalize_scope(
            scope_kind=scope_kind,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )
        try:
            verdict = await self._policy(binding, request, context)
        except Exception:
            # A policy dependency outage removes authority. Record the refusal
            # through the same audit stream instead of falling through to a
            # provider call or leaking a permissive default.
            verdict = PolicyVerdict(
                Decision.DENY,
                reason="capability invocation policy unavailable",
                rule="invocation.fail-closed",
            )
        policy_event = await self._append_policy_event(
            binding=binding,
            request=request,
            context=context,
        )
        policy_event = await self._authorize_scope_approval(
            scope_kind=scope_kind,
            binding=binding,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )
        if existing_approval is not None or verdict.decision is Decision.REQUIRE_APPROVAL:
            policy_event = await self._enforce_approval(
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
                request=request,
                verdict=verdict,
                policy_event=policy_event,
                existing=existing_approval,
            )

        try:
            invocation = await self._invocations.invoke(
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
                request=request,
                resolver=resolver,
                executor=executor,
                usage_from=usage_from,
                expected_effect=expected_effect,
                actor_id=actor_id,
            )
        except (asyncio.CancelledError, Exception):
            await self._append_latest_terminal_event(
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id or "",
                effect_key=effect_key,
                effect_scope=effect_scope,
                causation_id=policy_event.event_id,
            )
            raise

        await self._append_terminal_event(
            invocation,
            causation_id=policy_event.event_id,
        )
        return invocation

    async def _append_policy_event(
        self,
        *,
        binding: Binding,
        context: InvocationPolicyContext,
        verdict: PolicyVerdict,
        # "" and not None: EventEnvelope.causation_id is a plain `str` field on a
        # dataclass, so it does not validate, and the event store's column is
        # `causation_id TEXT NOT NULL DEFAULT ''`. Defaulting to None let the
        # first policy event of every invocation (the uncaused one, from the
        # `invoke` entry path) carry a None straight through construction and
        # into an INSERT that would violate NOT NULL. In-memory stores never
        # noticed; a SQL-backed one would fail on the common path.
        causation_id: str = "",
    ) -> EventEnvelope:
        return await self._events.append(
            EventEnvelope(
                type="capability.invocation.policy_decision",
                workspace_id=binding.workspace_id,
                project_id=binding.project_id,
                run_id=context.run_id,
                node_run_id=context.node_run_id,
                attempt_id=context.attempt_id,
                correlation_id=context.run_id,
                causation_id=causation_id,
                source="maistro.capabilities",
                payload={
                    "binding_id": binding.binding_id,
                    "capability": binding.capability,
                    "effect_key": context.effect_key,
                    "approved": context.approved,
                    "decision": verdict.decision.value,
                    "reason": verdict.reason,
                    "rule": verdict.rule,
                },
            )
        )

    async def _find_approval(
        self,
        *,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        effect_key: str,
        effect_scope: str | None = None,
    ) -> DurableApproval | None:
        if self._approvals is None:
            return None
        return await self._approvals.find_effect(
            run_id=run_id,
            node_run_id=node_run_id,
            binding_id=binding.binding_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )

    async def _enforce_approval(
        self,
        *,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        attempt_id: str,
        effect_key: str,
        effect_scope: str | None = None,
        request: Any,
        verdict: PolicyVerdict,
        policy_event: EventEnvelope,
        actor_id: str,
        existing: DurableApproval | None = None,
    ) -> EventEnvelope:
        if self._approvals is None:
            raise InvocationApprovalRequired(
                verdict.reason or "capability invocation requires approval"
            )
        if not node_run_id.strip() or not attempt_id.strip():
            # #2886 (ADR-121426-1c9d): durable approvals are node-shaped by
            # decision. Their requester is the requesting NodeRun and their
            # subject names the NodeRun/Attempt that will consume the
            # decision, so an effect that arrives without that identity — an
            # unattended (run-scoped) caller such as a post-run evaluator
            # acting on a Run with no NodeRun of its own — must be refused,
            # not parked: minting one would fabricate a requester (the blank
            # NodeRun) and granting one would leave a request no one can
            # legitimately answer. DurableApproval's identity validator
            # already backstops this at the row, but only as a raw
            # ValidationError thrown across the governed contract, which no
            # governed consumer catches as an approval outcome; refusing here
            # keeps the refusal on the contract exception, after the policy
            # decision event above has recorded the verdict and the requested
            # binding and before any Invocation is written. Expanding
            # approvals to run-scoped subjects waits for a real approver
            # principal (#2882's delegation grant) and is recorded in the
            # ADR.
            raise InvocationApprovalRequired(
                f"capability invocation for Binding {binding.binding_id!r} requires "
                "approval but carries no NodeRun/Attempt identity: unattended "
                "effects are not approvable (ADR-121426-1c9d); change the "
                "binding's policy or dispatch the effect from canonical execution"
            )

        request_digest = approval_request_digest(request)
        required_assurance, expires_at = self._assurance_terms(verdict)
        if existing is None:
            existing = await self._approvals.find_effect(
                run_id=run_id,
                node_run_id=node_run_id,
                binding_id=binding.binding_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
            )
        if existing is not None:
            return await self._handle_existing_approval(
                approval=existing,
                request_digest=request_digest,
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
                request=request,
                verdict=verdict,
                policy_event=policy_event,
            )

        approval_request = ApprovalRequest(
            action=f"invoke:{binding.capability}",
            params={
                "binding_id": binding.binding_id,
                "effect_key": effect_key,
                "request_digest": request_digest,
                "request": redact_approval_value(request),
                # What the decision must prove, recorded with the ask so the
                # reviewer sees the same floor the server will enforce (#2712).
                "required_assurance": required_assurance,
                "require_distinct_approver": verdict.require_distinct_approver,
            },
            tier="policy",
            requester=node_run_id,
            rationale=verdict.reason,
        )
        approval = await self._approvals.create(
            DurableApproval(
                request=approval_request,
                workspace_id=binding.workspace_id,
                project_id=binding.project_id,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                binding_id=binding.binding_id,
                effect_key=effect_key,
                effect_scope=effect_scope or node_run_id,
                request_digest=request_digest,
                required_assurance=required_assurance,
                require_distinct_approver=verdict.require_distinct_approver,
                expires_at=expires_at,
            )
        )
        await self._emit_approval_required(
            approval=approval,
            binding=binding,
            attempt_id=attempt_id,
            verdict=verdict,
            policy_event=policy_event,
        )
        raise InvocationApprovalPending(
            approval.request.request_id,
            verdict.reason or "capability invocation requires approval",
        )

    async def _handle_existing_approval(
        self,
        *,
        approval: DurableApproval,
        request_digest: str,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        attempt_id: str,
        effect_key: str,
        effect_scope: str | None,
        request: Any,
        verdict: PolicyVerdict,
        policy_event: EventEnvelope,
    ) -> EventEnvelope:
        """Resume a matching approval or preserve its pending/denied decision."""
        if approval.request_digest != request_digest:
            raise InvocationDenied(
                f"approval {approval.request.request_id!r} does not match the current request"
            )
        if approval.status is ApprovalStatus.APPROVED:
            return await self._resume_approved_effect(
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
                request=request,
                policy_event=policy_event,
                approval=approval,
            )
        if approval.status is ApprovalStatus.DENIED:
            raise InvocationDenied(f"approval {approval.request.request_id!r} was denied")
        await self._emit_approval_required(
            approval=approval,
            binding=binding,
            attempt_id=attempt_id,
            verdict=verdict,
            policy_event=policy_event,
        )
        raise InvocationApprovalPending(
            approval.request.request_id,
            verdict.reason or "capability invocation requires approval",
        )

    async def _resume_approved_effect(
        self,
        *,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        attempt_id: str,
        effect_key: str,
        effect_scope: str | None = None,
        request: Any,
        policy_event: EventEnvelope,
        approval: DurableApproval,
    ) -> EventEnvelope:
        """Re-run policy for an already-approved effect and record its satisfaction.

        Policy is asked again with ``approved=True`` rather than trusted from the
        stored decision: an approval authorises this exact request, it does not
        exempt it from a policy that has since started denying it.
        """
        approved_context = InvocationPolicyContext(
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
            approved=True,
        )
        approved_verdict = await self._policy(binding, request, approved_context)
        approved_policy_event = await self._append_policy_event(
            binding=binding,
            context=approved_context,
            verdict=approved_verdict,
            causation_id=policy_event.event_id,
        )
        if approved_verdict.decision is not Decision.ALLOW:
            raise InvocationDenied(
                approved_verdict.reason
                or "approved capability invocation was not accepted by policy"
            )
        await self._events.append(
            EventEnvelope(
                type="capability.invocation.approval_satisfied",
                workspace_id=binding.workspace_id,
                project_id=binding.project_id,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                correlation_id=run_id,
                causation_id=approved_policy_event.event_id,
                source="maistro.capabilities",
                payload={
                    "request_id": approval.request.request_id,
                    "actor": approval.actor,
                    "binding_id": binding.binding_id,
                    "effect_key": effect_key,
                    # Which floor the decision had to clear, and the level it
                    # actually carried: an audit reader must be able to tell a
                    # step-up approval from an unproven one (#2712).
                    "required_assurance": approval.required_assurance,
                    "assurance": approval.assurance,
                    "evidence_id": approval.evidence_id,
                },
            )
        )
        return approved_policy_event

    async def _emit_approval_required(
        self,
        *,
        approval: DurableApproval,
        binding: Binding,
        attempt_id: str,
        verdict: PolicyVerdict,
        policy_event: EventEnvelope,
    ) -> None:
        await self._events.append(
            EventEnvelope(
                type="capability.invocation.approval_required",
                workspace_id=binding.workspace_id,
                project_id=binding.project_id,
                run_id=approval.run_id,
                node_run_id=approval.node_run_id,
                attempt_id=attempt_id,
                correlation_id=approval.run_id,
                causation_id=policy_event.event_id,
                source="maistro.capabilities",
                payload={
                    "request_id": approval.request.request_id,
                    "binding_id": binding.binding_id,
                    "capability": binding.capability,
                    "effect_key": approval.effect_key,
                    "reason": verdict.reason,
                    "rule": verdict.rule,
                    # The ask carries its own floor, so a reviewer (and the
                    # invitation lane that renders it) can state what a decision
                    # must prove instead of guessing (#2712).
                    "required_assurance": approval.required_assurance,
                },
            )
        )

    async def _append_latest_terminal_event(
        self,
        *,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        effect_key: str,
        causation_id: str,
        effect_scope: str | None = None,
    ) -> None:
        invocation = await self.latest_effect(
            binding=binding,
            run_id=run_id,
            node_run_id=node_run_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )
        if invocation is None or invocation.status not in {
            InvocationStatus.COMPLETED,
            InvocationStatus.FAILED,
            InvocationStatus.UNKNOWN,
        }:
            return
        await self._append_terminal_event(
            invocation,
            causation_id=causation_id,
        )

    async def _append_terminal_event(
        self,
        invocation: Invocation,
        *,
        causation_id: str,
    ) -> None:
        """Append one idempotent terminal audit fact for a persisted Invocation.

        Provenance reads the Invocation's own resolved snapshot, not the
        caller's Binding: a programmatically registered declaring adapter
        (#976) then leaves the same extension attribution evidence as a
        bootstrapped one, because the snapshot captured the identity of the
        adapter that actually resolved.
        """

        await self._events.append(
            EventEnvelope(
                event_id=(
                    f"capability-invocation-{invocation.invocation_id}-{invocation.status.value}"
                ),
                type=f"capability.invocation.{invocation.status.value}",
                workspace_id=invocation.binding.workspace_id,
                project_id=invocation.binding.project_id,
                run_id=invocation.run_id,
                node_run_id=invocation.node_run_id or "",
                attempt_id=invocation.attempt_id or "",
                invocation_id=invocation.invocation_id,
                correlation_id=invocation.run_id,
                causation_id=causation_id,
                source="maistro.capabilities",
                provenance=_extension_provenance(invocation.binding),
                payload={
                    "binding_id": invocation.binding.binding_id,
                    "capability": invocation.binding.capability,
                    "effect_key": invocation.effect_key,
                    "provider_name": invocation.binding.provider_name,
                    "status": invocation.status.value,
                    "error": invocation.error,
                },
            )
        )


__all__ = [
    "GovernedInvocationExecutionService",
    "InvocationApprovalPending",
    "InvocationApprovalRequired",
    "InvocationDenied",
    "InvocationPolicyContext",
    "PolicyEvaluator",
]
