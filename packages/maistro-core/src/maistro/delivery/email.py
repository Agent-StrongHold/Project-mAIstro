"""Governed email Channel: the shipped communication adapter for #2707.

An :class:`EmailChannel` is the ``Channel`` the outbound gateway registers for
address-of-record email, and it owns exactly two things:

* turning a :class:`~maistro.delivery.types.DeliveryPayload` into an
  :class:`~maistro.capabilities.providers.email.EmailSendRequest` -- the durable
  effect payload, which carries an ``invitation_ref`` and the
  ``{{invitation_link}}`` placeholder instead of a token-bearing URL;
* handing that request to
  :func:`maistro.capabilities.email_delivery.invoke_email_delivery`, the only
  function in the engine that may resolve an email provider and send.

The channel opens no socket, imports no SMTP module, and holds no credential.
"no raw egress" is therefore structural: a reader of this file can see that every
send becomes one canonical Invocation under the ``communication.email`` Binding,
and a reviewer can see a violation the moment one appears elsewhere.

Failure observability is inherited from the boundary rather than invented here:
a provider that proves nothing left records FAILED (a later Attempt may re-drive
the same delivery id), a provider that cannot prove it records UNKNOWN, and
:meth:`~maistro.delivery.receipts.DeliveryLedger.receipt` reads either back after
a restart.
"""

from __future__ import annotations

from maistro.capabilities.binding import Binding
from maistro.capabilities.email import (
    EMAIL_CAPABILITY,
    valid_email_address,
)
from maistro.capabilities.email_delivery import invoke_email_delivery
from maistro.capabilities.invocation import Invocation
from maistro.capabilities.providers.email import (
    EmailSendRequest,
    resolve_email_provider,
)
from maistro.capabilities.types import Unavailable
from maistro.delivery.governed import DeliveryIdentity, GovernedChannel
from maistro.delivery.protocols import ChannelHealth
from maistro.delivery.receipts import redact_error
from maistro.delivery.types import DeliveryPayload, DeliveryTarget
from maistro.observability.correlation import current_execution_context

#: The maximum subject length accepted for an outbound invitation. RFC 5322 leaves
#: a subject unbounded in practice; a fixed ceiling keeps a hostile or buggy
#: caller from turning an outbound message into a data channel.
_MAX_SUBJECT_CHARS = 256


class EmailChannel(GovernedChannel):
    """Outbound email whose physical send is one governed Invocation."""

    name = "email"
    capability = EMAIL_CAPABILITY

    async def deliver(
        self,
        identity: DeliveryIdentity,
        binding: Binding,
        target: DeliveryTarget,
        payload: DeliveryPayload,
    ) -> Invocation:
        """Dispatch one send under this channel's Binding."""

        request = email_request(identity=identity, target=target, payload=payload)
        context = current_execution_context()
        return await invoke_email_delivery(
            self.effects,
            binding=binding,
            run_id=identity.run_id,
            node_run_id=identity.node_run_id,
            attempt_id=identity.attempt_id,
            effect_key=identity.delivery_id,
            effect_scope=identity.effect_scope,
            request=request,
            actor_id=payload.metadata.get("actor_id") or context.actor_id,
        )

    async def health(self) -> ChannelHealth:
        """Whether the Binding still resolves a usable mail provider.

        Runs the same resolver the Invocation will, so a deployment whose relay
        configuration went missing learns it from ``/health`` and a gateway
        ``send`` rather than from a queue that fills with failures. It performs
        no egress: resolution is configuration only.
        """

        base = await super().health()
        if not base.healthy:
            return base
        provider = await resolve_email_provider(self.binding)
        if isinstance(provider, Unavailable):
            return ChannelHealth(healthy=False, detail=redact_error(provider.reason))
        return ChannelHealth(healthy=True, detail=f"email provider {provider.name}")


def email_request(
    *,
    identity: DeliveryIdentity,
    target: DeliveryTarget,
    payload: DeliveryPayload,
) -> EmailSendRequest:
    """Project a gateway payload onto the durable email effect request.

    The recipient comes from the ``DeliveryTarget`` (the address the gateway was
    told to reach), never from caller-supplied body text. The subject is bounded,
    and the body keeps its ``{{invitation_link}}`` placeholder: substituting the
    live token here would write an outstanding invitation into the effect ledger.
    """

    metadata = payload.metadata
    recipient = (metadata.get("recipient") or target.address).strip()
    subject = metadata.get("subject", "").strip()[:_MAX_SUBJECT_CHARS]
    if not subject:
        raise ValueError("email delivery requires a subject")
    if not valid_email_address(recipient):
        raise ValueError("email delivery requires a valid recipient address")
    return EmailSendRequest(
        delivery_id=identity.delivery_id,
        recipient=recipient,
        subject=subject,
        body=payload.text,
        invitation_ref=metadata.get("invitation_ref", ""),
        interaction_id=metadata.get("interaction_id", ""),
    )


__all__ = ["EmailChannel", "email_request"]
