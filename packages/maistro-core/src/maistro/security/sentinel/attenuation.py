"""Capability attenuation over delegated authority (epic #906 / issue #2982).

A research prototype for the M8-G slice ``capability-attenuation-delegation``:
delegated work must not confer more capability than the delegating agent itself
holds. The shipped seam already refuses anything the host never granted —
``InMemoryDelegationAuthority.authorize`` intersects the requested actions with
the host grant — but nothing checks *monotonicity against the delegating
agent's own envelope*: a caller holding ``read`` can still ask the host for a
grant whose ``actions`` include ``write``, and the intersection would hand the
child a capability the caller never had.

:class:`AttenuatingDelegationAuthority` closes exactly that gap as a **wrapper,
not a fork**:

- it implements the same :class:`DelegationAuthority` seam and delegates every
  allow/refuse decision to the wrapped authority — attenuation consults the
  existing authority only and creates no second authorization path;
- attenuation can only *narrow*: an inner refusal passes through verbatim, and
  an inner allow is refused when the effective envelope exceeds the delegating
  agent's own actions (an escalation is a refusal, never a silent narrowing —
  the same contract as :func:`maistro.a2a.delegation_context.attenuate_scopes`);
- the shipped ``DelegationAuthority``/``DelegationGrant``/``DelegationRequest``
  types are unchanged; the caller envelope arrives through an injected
  resolver, derived from host permission state the caller supplies at wiring
  (see :func:`permission_table_caller_actions`), not from agent metadata.

Because the wrapper sits *under* the existing consultation points, both
delegation paths are covered without touching ``Agent`` or the broker:

- in-process: ``Agent._delegate`` → ``Sentinel.authorize_delegation`` → the
  authority Sentinel was constructed with;
- remote: ``A2ABroker.delegate`` → the ``delegation_authority`` it was given.

Slice disposition (epic #906 contract): **INCUBATE**. The prototype proves
enforceable escalation refusal at the shipped decision point with the shipped
types unchanged; any production rollout routes to the Sentinel/authorization
owners (ADR-068), not to a new authority. Measured against the shipped
host-grant-intersection baseline, the per-decision overhead is one caller
envelope resolution plus a set difference; the structural tests below pin the
wrapper to exactly one consultation of the wrapped authority per decision.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from maistro.security.sentinel.delegation import (
    DelegationAuthority,
    DelegationDecision,
    DelegationRequest,
)

if TYPE_CHECKING:
    from maistro.security._types import PermissionTable


#: Resolves the delegating agent's own capability envelope for one request.
#:
#: ``None`` means the envelope could not be established: the wrapper refuses
#: fail-closed, because a monotonicity check that cannot state the caller's
#: ceiling proves nothing. A total resolver (e.g. the permission-table one
#: below) never returns ``None``.
CallerEnvelopeSource = Callable[[DelegationRequest], frozenset[str] | None]

#: The refusal an unknown caller envelope produces. Distinct from the
#: escalation refusal so audit evidence shows which side of the monotonicity
#: check failed.
_UNKNOWN_ENVELOPE_REASON = (
    "capability attenuation refused delegation: the delegating agent's own "
    "capability envelope could not be resolved; refused fail-closed"
)


def _escalation_reason(escalated_actions: frozenset[str]) -> str:
    return (
        "capability attenuation refused escalation: the delegated envelope "
        "exceeds the delegating agent's own actions: " + ", ".join(sorted(escalated_actions))
    )


class AttenuatingDelegationAuthority:
    """Wrap a :class:`DelegationAuthority` and refuse capability escalation.

    The wrapped authority remains the only decision point for whether a
    delegation is allowed at all; this wrapper adds the caller-to-child
    monotonicity check the shipped seam does not express. It satisfies the
    ``DelegationAuthority`` protocol for both shipped authority shapes: a
    synchronous inner decision passes straight through attenuation, and an
    awaitable inner decision (the durable authorities) is attenuated after the
    await — mirroring the ``hasattr(result, "__await__")`` narrowing Sentinel
    and the broker already apply.
    """

    def __init__(
        self,
        inner: DelegationAuthority,
        caller_actions: CallerEnvelopeSource,
    ) -> None:
        self._inner = inner
        self._caller_actions = caller_actions

    def authorize(
        self, request: DelegationRequest, *, now: datetime
    ) -> DelegationDecision | Awaitable[DelegationDecision]:
        decision = self._inner.authorize(request, now=now)
        if hasattr(decision, "__await__"):
            return self._attenuate_after_await(request, decision)
        return self._attenuate(request, decision)

    async def _attenuate_after_await(
        self, request: DelegationRequest, awaitable: Any
    ) -> DelegationDecision:
        return self._attenuate(request, await awaitable)

    def _attenuate(
        self, request: DelegationRequest, decision: DelegationDecision
    ) -> DelegationDecision:
        # Attenuation never widens: the wrapped authority's refusal stands
        # verbatim, with its reason intact for audit evidence.
        if not decision.allowed:
            return decision
        caller = self._caller_actions(request)
        if caller is None:
            return DelegationDecision(False, reason=_UNKNOWN_ENVELOPE_REASON)
        escalated_actions = decision.effective_actions - caller
        if escalated_actions:
            return DelegationDecision(False, reason=_escalation_reason(escalated_actions))
        # Within the caller's envelope: the inner decision travels unchanged —
        # same grant_ref, expiry, and provenance, so the audit record still
        # names the host grant the delegation rests on.
        return decision


def permission_table_caller_actions(table: PermissionTable) -> CallerEnvelopeSource:
    """Resolve the delegating agent's envelope from the shipped permission table.

    The returned resolver derives the caller's allowed actions with the same
    primitive the Sentinel enforces (``AuthContext.can_use_tool``, fail-closed
    on miss, ADR-072726-0d6b), keyed by the request's own ``principal`` — the
    identity ``Agent._authorize_delegation`` and the broker already bind to the
    delegation request. The ceiling is therefore host permission state, not a
    second authority and not agent-declared metadata.
    """

    from maistro.security._types import AuthContext

    def resolve(request: DelegationRequest) -> frozenset[str]:
        auth = AuthContext(user_id=request.principal.id, roles=frozenset(request.principal.roles))
        return frozenset(tool for tool in table if auth.can_use_tool(tool, table))

    return resolve


__all__ = [
    "AttenuatingDelegationAuthority",
    "CallerEnvelopeSource",
    "permission_table_caller_actions",
]
