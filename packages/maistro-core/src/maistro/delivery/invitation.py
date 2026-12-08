"""Invitation composition and email-reply intake for governed delivery (#2707).

Two halves, both about what an *email* is allowed to do in a system whose
resolution authority is the canonical graph (ADR-086, #2721).

Composing an invitation
-----------------------
:func:`compose_invitation` builds the ``DeliveryTarget`` + ``DeliveryPayload``
for one logical invitation. It derives the stable delivery id from the
interaction identity, so the same interaction re-driven after a restart produces
the same id -- which is what lets the effect ledger answer "was this already
sent?" instead of a process-local set that dies with the worker. The body keeps
the ``{{invitation_link}}`` placeholder; #2713's resolver substitutes the
token-bearing URL inside the transport path only.

Email replies are observations, never resolutions
-------------------------------------------------
AC-5 of #2707 says an email reply cannot settle an interaction by default, and
"by default" is implemented here as *structurally*: :class:`ReplyIngress` is
constructed with an event store and nothing else. It has no approval store, no
NodeRun handle, no settlement callback, and no flag that would grant one. A reply
is hashed, attributed to its delivery id, and appended to the canonical event
stream as ``communication.email.reply_received`` with an explicit
``authority: "none"``.

That is also the prompt-injection boundary SPEC-002 requires: reply *content* is
never carried into an event, a receipt, or an agent context, because anyone who
can reply to the invitation address can otherwise type into the graph. Settling a
waiting NodeRun stays the single canonical resolution path (#2721); if that ever
grows an email-authorized route, it will pass an authority object into a
different seam, and this refusal stays the default.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Literal

from maistro.capabilities.email import (
    EMAIL_CAPABILITY,
    INVITATION_LINK_PLACEHOLDER,
    stable_delivery_id,
    valid_email_address,
)
from maistro.delivery.receipts import redact_error
from maistro.delivery.types import DeliveryPayload, DeliveryTarget
from maistro.events.envelope import EventEnvelope, EventStore

#: Marker the durable reply event carries: an email reply grants no authority.
REPLY_AUTHORITY_NONE = "none"

#: The Message-ID domain this engine mints delivery ids under (#2707 AC-5: a
#: reply must be attributable to the delivery it answers).
DELIVERY_MESSAGE_DOMAIN = "maistro.delivery"


def compose_invitation(
    *,
    workspace_id: str,
    interaction_id: str,
    recipient: str,
    subject: str,
    body: str,
    invitation_ref: str,
    revision: str = "1",
    expires_label: str = "",
) -> tuple[DeliveryTarget, DeliveryPayload]:
    """Build the governed gateway call for one external interaction invitation.

    Raises rather than composing a message that cannot work: an invitation without a
    owning Workspace (its deliveries would alias across tenants), an invitation body
    with no link placeholder has no way to carry the link, an invalid recipient
    has no way to be delivered, and a blank interaction id has no stable identity
    to deduplicate on. All three are refusals *before* egress, which is the only
    place they can be caught cheaply.
    """

    if not workspace_id.strip():
        raise ValueError("an invitation requires the Workspace that owns it")
    if not interaction_id.strip():
        raise ValueError("an invitation requires an interaction id to deduplicate on")
    if not valid_email_address(recipient):
        raise ValueError("an invitation requires a valid recipient address")
    if INVITATION_LINK_PLACEHOLDER not in body:
        raise ValueError("an invitation body must carry the {{invitation_link}} placeholder")
    if not invitation_ref.strip():
        raise ValueError("an invitation requires an invitation reference")
    delivery_id = stable_delivery_id(
        workspace_id=workspace_id,
        interaction_id=interaction_id,
        channel="email",
        recipient=recipient,
        revision=revision,
    )
    text = body if not expires_label else f"{body.rstrip()}\n\n{expires_label.strip()}"
    payload = DeliveryPayload(
        text=text,
        metadata={
            "delivery_id": delivery_id,
            "task_id": delivery_id,
            "interaction_id": interaction_id,
            "invitation_ref": invitation_ref,
            "recipient": recipient,
            "subject": subject,
            "revision": revision,
            "workspace_id": workspace_id,
        },
    )
    return DeliveryTarget(channel="email", address=recipient, config_ref=workspace_id), payload


@dataclass(frozen=True)
class EmailReply:
    """The structural facts of an inbound reply -- and no content.

    ``body`` deliberately does not exist on this type. The reply is an event that
    something arrived, correlated to the delivery it answers; its text is not
    carried, because an address that can receive an invitation can also be
    written to by anyone.
    """

    message_id: str
    in_reply_to: str
    from_address: str
    received_at: float = field(default_factory=time.time)

    @property
    def delivery_id(self) -> str:
        """The delivery this reply answers, read from its ``In-Reply-To``."""

        return delivery_id_from_message_id(self.in_reply_to)

    @property
    def sender_hash(self) -> str:
        """A non-reversible correlation tag for the sender."""

        return hashlib.sha256(self.from_address.strip().lower().encode()).hexdigest()[:16]


def delivery_id_from_message_id(value: str) -> str:
    """Extract the delivery id from a ``<id@maistro.delivery>`` message id.

    An unparseable or unrelated value yields ``""``: an unattributable reply is
    still worth recording as an observation, and it must never be guessed onto
    someone else's delivery.
    """

    raw = value.strip().removeprefix("<").removesuffix(">")
    local, at, domain = raw.rpartition("@")
    if not at or domain.strip().lower() != DELIVERY_MESSAGE_DOMAIN:
        return ""
    return local.strip()


@dataclass(frozen=True)
class ReplyDisposition:
    """What the engine decided to do with one inbound reply.

    ``settled`` is a ``Literal[False]``: no code path in this module can produce
    ``True``. :meth:`ReplyIngress.record` is the whole of what a reply may do.
    """

    delivery_id: str
    settled: Literal[False]
    reason: str
    event_id: str = ""
    recorded_at: float = field(default_factory=time.time)


class ReplyIngress:
    """Record an email reply on the canonical event stream, granting nothing.

    Holds an effect context for its event store and nothing else -- there is no
    approval store, no NodeRun handle, and no settlement callback to call, so
    "email replies cannot settle by default" is a property of the type rather
    than a default an operator can forget to set.
    """

    def __init__(self, events: EventStore) -> None:
        self._events = events

    async def record(self, reply: EmailReply, *, workspace_id: str = "") -> ReplyDisposition:
        """Append one ``communication.email.reply_received`` observation."""

        delivery_id = reply.delivery_id
        event = EventEnvelope(
            type="communication.email.reply_received",
            workspace_id=workspace_id,
            # An inbound reply may arrive before -- or without -- any tenant
            # context (an unauthenticated ingress endpoint). A canonical event
            # must still name a stream, so it is ordered by the delivery it
            # answers rather than being dropped or refused.
            stream_scope="" if workspace_id else f"delivery:{delivery_id or reply.message_id}",
            source=f"maistro.delivery.{EMAIL_CAPABILITY}",
            correlation_id=delivery_id or reply.message_id,
            payload={
                "delivery_id": delivery_id,
                "channel": "email",
                "sender_hash": reply.sender_hash,
                "address_valid": valid_email_address(reply.from_address),
                "authority": REPLY_AUTHORITY_NONE,
                "settled": False,
                # The reply's own timestamp rather than the ingest time: an
                # operator comparing when a human answered against when the
                # invitation expired needs the inbound clock, and it is the one
                # fact about a reply (besides its attribution) that is not PII.
                "reply_received_at": reply.received_at,
                "reason": "email replies are not an authorized resolution channel",
            },
        )
        await self._events.append(event)
        return ReplyDisposition(
            delivery_id=delivery_id,
            settled=False,
            reason=redact_error(str(event.payload["reason"])),
            event_id=event.event_id,
        )


__all__ = [
    "DELIVERY_MESSAGE_DOMAIN",
    "REPLY_AUTHORITY_NONE",
    "EmailReply",
    "ReplyDisposition",
    "ReplyIngress",
    "compose_invitation",
    "delivery_id_from_message_id",
]
