"""Governed egress for outbound email (#2707).

Mirrors :mod:`maistro.capabilities.pm_polling` and
:mod:`maistro.capabilities.discovery_source`: one send is one Binding-authorized,
policy-evaluated, durably recorded Invocation tied to the calling
Run/NodeRun/Attempt, with the credential selected at provider resolution and
rotated on the call's real outcome (#58).

This is the only way an email leaves the engine. There is intentionally no
``send_email(...)`` convenience above it and none below it that a caller can
reach without a Binding: "no raw egress" is enforced by the absence of any other
path, not by a runtime flag someone can forget to set.

The ``effect_key`` is the caller's stable delivery id, so the canonical
effect ledger -- not a node-local cache -- is what makes a retried or
restarted invitation the same logical send.
"""

from __future__ import annotations

from typing import Any

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.email import EMAIL_CAPABILITY
from maistro.capabilities.invocation import Invocation
from maistro.capabilities.providers.email import (
    EmailSendRequest,
    execute_email_send,
    resolve_email_provider,
)


async def invoke_email_delivery(
    effects: CapabilityEffectContext,
    *,
    binding: Binding,
    run_id: str,
    node_run_id: str,
    attempt_id: str,
    effect_key: str,
    request: EmailSendRequest,
    effect_scope: str | None = None,
    actor_id: str = "",
) -> Invocation:
    """Route one email through Binding, credential, policy and Invocation.

    ``effect_scope`` carries the logical invitation identity (an interaction id,
    not a NodeRun) so a recovery Attempt under a different NodeRun collides with
    the canonical row instead of inviting the same human twice (#1194 semantics).
    """

    if binding.capability != EMAIL_CAPABILITY:
        raise ValueError(f"unexpected email capability {binding.capability!r}")
    routing = effects.credential_routing()

    async def execute(provider: Any, payload: Any) -> Any:
        return await execute_email_send(provider, payload)

    return await effects.invocations.invoke(
        binding=binding,
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        effect_key=effect_key,
        effect_scope=effect_scope,
        request=request,
        resolver=routing.resolver(resolve_email_provider),
        executor=routing.executor(execute),
        actor_id=actor_id,
    )


__all__ = ["EMAIL_CAPABILITY", "invoke_email_delivery"]
