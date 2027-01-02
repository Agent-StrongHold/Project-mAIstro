"""Policy enforcement and causal audit events around canonical capability Invocations."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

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
from maistro.capabilities.authority import parse_assurance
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


@dataclass(frozen=True)
class StandingApproval:
    """A durable owner grant that approves one class of run-scoped effect."""

    flag: str
    enabled_by: str
    enabled_at: datetime


#: Composition-time resolver ``(binding, run_id, effect_key) -> grant``. It must
#: read its grant from durable state and answer ``None`` for any effect the
#: grant does not cover. ``invoke`` takes no approval argument of its own.
StandingApprovalResolver = Callable[[Binding, str, str], Awaitable[StandingApproval | None]]


def _agent_verdict(decision: Any, verdict: PolicyVerdict) -> PolicyVerdict:
    """Apply a delegated-agent effect decision on top of the policy verdict."""
    if decision is None:
        return verdict
    if decision.outcome == "refuse":
        raise InvocationDenied(decision.reason)
    if decision.outcome == "ask":
        if verdict.decision is Decision.REQUIRE_APPROVAL:
            return verdict
        return PolicyVerdict(
            Decision.REQUIRE_APPROVAL,
            reason=decision.reason,
            rule="agent.always-ask",
        )
    return verdict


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
        standing_approval: StandingApprovalResolver | None = None,
        agent_gate: Any = None,
    ) -> None:
        self._invocations = invocation_service
        self._events = event_store
        self._policy = policy_evaluator
        self._approvals = approval_store
        self._standing_approval = standing_approval
        self._agent_gate = agent_gate

    def with_policy_evaluator(
        self, policy_evaluator: PolicyEvaluator
    ) -> GovernedInvocationExecutionService:
        """Share lifecycle/event authorities while narrowing policy for a consumer."""
        return GovernedInvocationExecutionService(
            invocation_service=self._invocations,
            event_store=self._events,
            policy_evaluator=policy_evaluator,
            approval_store=self._approvals,
            standing_approval=self._standing_approval,
            agent_gate=self._agent_gate,
        )

    def install_standing_approval(self, resolver: StandingApprovalResolver) -> None:
        """Install the standing-approval resolver at composition time.

        A composition root calls this before handing the service to consumers,
        which keeps an injected effect context's identity intact. The first
        resolver installed stays; a later call cannot replace it.
        """
        if self._standing_approval is None:
            self._standing_approval = resolver

    def install_agent_gate(self, gate: Any) -> None:
        """Install the delegated-agent effect gate once, at composition time."""
        if self._agent_gate is None:
            self._agent_gate = gate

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

    @staticmethod
    def _normalize_scope(
        *,
        scope_kind: Literal["node", "run"],
        run_id: str,
        node_run_id: str | None,
        attempt_id: str | None,
        effect_key: str,
        effect_scope: str | None,
    ) -> str | None:
        if scope_kind == "run":
            if node_run_id is not None or attempt_id is not None:
                raise ValueError("run scope cannot carry node_run_id or attempt_id")
            return f"run:{run_id}:{effect_key}"
        return effect_scope

    async def _record_agent_spend(
        self,
        decision: Any,
        invocation: Invocation,
        actor_id: str,
        run_id: str,
    ) -> None:
        if decision is None or self._agent_gate is None:
            return
        if invocation.status.value != "completed":
            return
        charged = await self._charged_model_spend(decision, invocation, actor_id)
        await self._agent_gate.record(
            charged,
            agent_id=actor_id,
            invocation_id=invocation.invocation_id,
            scope=run_id,
        )

    async def _charged_model_spend(
        self, decision: Any, invocation: Invocation, actor_id: str
    ) -> Any:
        if getattr(decision, "action", "") != "spend.model" or self._agent_gate is None:
            return decision
        cost = await self._model_charge_cents(decision, invocation, actor_id)
        return replace(
            decision,
            budget_owner=decision.budget_owner or actor_id,
            model_cost_cents=cost,
        )

    async def _model_charge_cents(
        self, decision: Any, invocation: Invocation, actor_id: str
    ) -> int:
        cost = int(getattr(decision, "model_cost_cents", 0) or 0)
        usage = invocation.usage
        if usage is not None and usage.cost_cents is not None:
            return max(cost, math.ceil(usage.cost_cents))
        if cost > 0 or self._agent_gate is None:
            return cost
        remaining = await self._agent_gate.remaining_model_cents(actor_id)
        return remaining if remaining else cost

    async def _agent_effect(
        self,
        *,
        actor_id: str,
        effect_key: str,
        request: Any,
        capability: str,
        scope: str,
        hold_key: str = "",
        user_requested: bool = False,
    ) -> Any:
        if self._agent_gate is None or not actor_id:
            return None
        from maistro.workspaces.agent_delegation.identity import is_agent_id

        if not is_agent_id(actor_id):
            return None
        return await self._agent_gate.decide(
            actor_id,
            effect_key=effect_key,
            request=request,
            capability=capability,
            scope=scope,
            hold_key=hold_key,
            user_requested=user_requested,
        )

    async def _release_agent_hold(self, decision: Any) -> None:
        if decision is None or self._agent_gate is None:
            return
        release = getattr(self._agent_gate, "release", None)
        if release is not None:
            await release(decision)

    async def _evaluate_policy(
        self,
        *,
        binding: Binding,
        request: Any,
        context: InvocationPolicyContext,
    ) -> tuple[PolicyVerdict, EventEnvelope]:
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
            context=context,
            verdict=verdict,
        )
        if verdict.decision is Decision.DENY:
            raise InvocationDenied(verdict.reason or "capability invocation denied by policy")
        return verdict, policy_event

    async def _authorize_scope_approval(
        self,
        *,
        scope_kind: Literal["node", "run"],
        binding: Binding,
        run_id: str,
        node_run_id: str | None,
        attempt_id: str | None,
        effect_key: str,
        effect_scope: str | None,
        request: Any,
        verdict: PolicyVerdict,
        policy_event: EventEnvelope,
        actor_id: str,
    ) -> EventEnvelope:
        if scope_kind == "run":
            if verdict.decision is Decision.REQUIRE_APPROVAL:
                return await self._authorize_run_scoped(
                    binding=binding,
                    context=InvocationPolicyContext(
                        run_id=run_id,
                        node_run_id="",
                        attempt_id="",
                        effect_key=effect_key,
                        effect_scope=effect_scope,
                        approved=True,
                    ),
                    request=request,
                    verdict=verdict,
                    policy_event=policy_event,
                )
            return policy_event
        node_id = node_run_id or ""
        attempt = attempt_id or ""
        existing_approval = await self._find_approval(
            binding=binding,
            run_id=run_id,
            node_run_id=node_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )
        if existing_approval is None and verdict.decision is not Decision.REQUIRE_APPROVAL:
            return policy_event
        return await self._enforce_approval(
            binding=binding,
            run_id=run_id,
            node_run_id=node_id,
            attempt_id=attempt,
            effect_key=effect_key,
            effect_scope=effect_scope,
            request=request,
            verdict=verdict,
            policy_event=policy_event,
            actor_id=actor_id,
            existing=existing_approval,
        )

    async def _standing_grant(
        self, binding: Binding, context: InvocationPolicyContext, verdict: PolicyVerdict
    ) -> StandingApproval | None:
        """The standing grant covering this effect, when the verdict admits one.

        A standing flag carries no per-decision authentication evidence and no
        separation of duties, so a verdict demanding either is never satisfied
        by it. A resolver outage grants nothing.
        """
        if (
            self._standing_approval is None
            or verdict.require_distinct_approver
            or verdict.required_assurance.strip()
        ):
            return None
        try:
            return await self._standing_approval(binding, context.run_id, context.effect_key)
        except Exception:
            logger.warning("standing approval resolver failed; refusing", exc_info=True)
            return None

    async def _authorize_run_scoped(
        self,
        *,
        binding: Binding,
        context: InvocationPolicyContext,
        request: Any,
        verdict: PolicyVerdict,
        policy_event: EventEnvelope,
    ) -> EventEnvelope:
        """Satisfy a run-scoped REQUIRE_APPROVAL from a standing grant, or refuse.

        ADR-122826-b452: only an effect the composition-time resolver covers may
        proceed, and only after policy accepts it again with ``approved=True``.
        No DurableApproval is minted on this path.
        """
        grant = await self._standing_grant(binding, context, verdict)
        if grant is None:
            raise InvocationApprovalRequired(
                f"run-scoped invocation for Binding {binding.binding_id!r} requires approval "
                f"under policy {verdict.rule!r}: {verdict.reason}"
            )
        try:
            approved_verdict = await self._policy(binding, request, context)
        except Exception:
            approved_verdict = PolicyVerdict(
                Decision.DENY,
                reason="capability invocation policy unavailable",
                rule="invocation.fail-closed",
            )
        approved_policy_event = await self._append_policy_event(
            binding=binding,
            context=context,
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
                type="capability.invocation.standing_approval_satisfied",
                workspace_id=binding.workspace_id,
                project_id=binding.project_id,
                run_id=context.run_id,
                correlation_id=context.run_id,
                causation_id=approved_policy_event.event_id,
                source="maistro.capabilities",
                actor_id=grant.enabled_by,
                payload={
                    "flag": grant.flag,
                    "enabled_by": grant.enabled_by,
                    "enabled_at": grant.enabled_at.isoformat(),
                    "binding_id": binding.binding_id,
                    "effect_key": context.effect_key,
                    "rule": verdict.rule,
                },
            )
        )
        return approved_policy_event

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
        scope_kind: Literal["node", "run"] = "node",
        resolver: ProviderResolver,
        executor: ProviderExecutor,
        usage_from: UsageExtractor | None = None,
        expected_effect: ExpectedEffectEvidence | None = None,
        actor_id: str = "",
        user_requested: bool = False,
    ) -> Invocation:
        effect_scope = self._normalize_scope(
            scope_kind=scope_kind,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
        )
        context = InvocationPolicyContext(
            run_id=run_id,
            node_run_id=node_run_id or "",
            attempt_id=attempt_id or "",
            effect_key=effect_key,
            effect_scope=effect_scope,
        )
        agent_decision = await self._agent_effect(
            actor_id=actor_id,
            effect_key=effect_key,
            request=request,
            capability=binding.capability,
            scope=run_id,
            hold_key=f"{effect_scope or node_run_id or run_id}:{effect_key}",
            user_requested=user_requested,
        )
        try:
            policy_event = await self._authorize_after_agent_gate(
                agent_decision=agent_decision,
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
                scope_kind=scope_kind,
                request=request,
                context=context,
                actor_id=actor_id,
            )
            # Keep the canonical Invocation call on this method: the
            # direct-effect census keys the governed seam by this scope.
            try:
                invocation = await self._invocations.invoke(
                    binding=binding,
                    run_id=run_id,
                    node_run_id=node_run_id,
                    attempt_id=attempt_id,
                    effect_key=effect_key,
                    effect_scope=effect_scope,
                    scope_kind=scope_kind,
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
            return await self._settle_governed_invocation(
                invocation,
                agent_decision=agent_decision,
                actor_id=actor_id,
                run_id=run_id,
                causation_id=policy_event.event_id,
            )
        except InvocationApprovalPending:
            raise
        except BaseException:
            await self._release_agent_hold(agent_decision)
            raise

    async def _authorize_after_agent_gate(
        self,
        *,
        agent_decision: Any,
        binding: Binding,
        run_id: str,
        node_run_id: str | None,
        attempt_id: str | None,
        effect_key: str,
        effect_scope: str | None,
        scope_kind: Literal["node", "run"],
        request: Any,
        context: InvocationPolicyContext,
        actor_id: str,
    ) -> EventEnvelope:
        verdict, policy_event = await self._evaluate_policy(
            binding=binding,
            request=request,
            context=context,
        )
        verdict = _agent_verdict(agent_decision, verdict)
        return await self._authorize_scope_approval(
            scope_kind=scope_kind,
            binding=binding,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key=effect_key,
            effect_scope=effect_scope,
            request=request,
            verdict=verdict,
            policy_event=policy_event,
            actor_id=actor_id,
        )

    async def _settle_governed_invocation(
        self,
        invocation: Invocation,
        *,
        agent_decision: Any,
        actor_id: str,
        run_id: str,
        causation_id: str,
    ) -> Invocation:
        await self._append_terminal_event(
            invocation,
            causation_id=causation_id,
        )
        if invocation.status is InvocationStatus.COMPLETED:
            await self._record_agent_spend(agent_decision, invocation, actor_id, run_id)
        elif invocation.status is InvocationStatus.FAILED:
            await self._release_agent_hold(agent_decision)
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
            # #2886 (ADR-122826-b452): durable approvals stay node-shaped.
            # Their requester is the requesting NodeRun and their subject
            # names the NodeRun/Attempt that will consume the decision, so a
            # node-scoped effect that arrives without that identity is
            # refused, not parked: minting one would fabricate a requester.
            # DurableApproval's identity validator backstops this at the row,
            # but only as a raw ValidationError thrown across the governed
            # contract; refusing here keeps the refusal on the contract
            # exception, after the policy decision event and before any
            # Invocation is written. Run-scoped effects never reach this
            # branch; `_authorize_run_scoped` decides them.
            raise InvocationApprovalRequired(
                f"capability invocation for Binding {binding.binding_id!r} requires "
                "approval but carries no NodeRun/Attempt identity: unattended "
                "effects cannot park a durable approval (ADR-122826-b452); change the "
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
                required_assurance=required_assurance,
                binding=binding,
                run_id=run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                effect_key=effect_key,
                effect_scope=effect_scope,
                request=request,
                verdict=verdict,
                policy_event=policy_event,
                actor_id=actor_id,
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

    @staticmethod
    def _assurance_terms(verdict: PolicyVerdict) -> tuple[str, datetime]:
        """Resolve a verdict's assurance demands into durable record terms.

        The floor is copied from the verdict that demanded the approval, never
        from the request or the caller: a model-populated ``assurance`` field in
        an effect payload cannot lower it, and a policy that names a level nobody
        can rank (``"email"``, ``"reply"``) fails closed here rather than parking
        a request no answer could ever satisfy (#2712 AC-1/AC-3).

        The window is the verdict's, clamped to the canonical ceiling: a policy
        may shorten a decision's life, never make it immortal.
        """

        declared = verdict.required_assurance.strip().lower()
        if declared and parse_assurance(declared) is None:
            raise InvocationDenied(
                f"policy requires unknown assurance level {verdict.required_assurance!r} "
                f"(rule {verdict.rule!r})"
            )
        window = APPROVAL_DECISION_WINDOW
        if verdict.approval_window_seconds is not None:
            window = min(
                timedelta(seconds=max(verdict.approval_window_seconds, 0)),
                MAX_APPROVAL_DECISION_WINDOW,
            )
        return declared, datetime.now(UTC) + window

    async def _handle_existing_approval(
        self,
        *,
        approval: DurableApproval,
        request_digest: str,
        required_assurance: str,
        binding: Binding,
        run_id: str,
        node_run_id: str,
        attempt_id: str,
        effect_key: str,
        effect_scope: str | None,
        request: Any,
        verdict: PolicyVerdict,
        policy_event: EventEnvelope,
        actor_id: str,
    ) -> EventEnvelope:
        """Resume a matching approval or preserve its pending/denied decision.

        The canonical assurance gate runs before anything resumes
        (:func:`maistro.capabilities.approval_store.approval_policy_violation`):
        revocation, the exact request digest, the decision window, separation of
        duties, and the policy's assurance floor verified against the durable
        record rather than a label the caller supplied. A refusal is a denial and
        not a re-park: an approval that cannot authorize this effect must not
        quietly mint a second request for the same logical effect.
        """

        violation = approval_policy_violation(
            approval,
            request_digest=request_digest,
            invoking_actor=actor_id,
            required_assurance=required_assurance,
            require_distinct_approver=verdict.require_distinct_approver,
        )
        if violation is not None:
            raise InvocationDenied(f"approval {approval.request.request_id!r} {violation}")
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
    "StandingApproval",
    "StandingApprovalResolver",
]
