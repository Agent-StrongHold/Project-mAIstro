"""Shared email/communication contract primitives (#2707).

This module is the *contract* half of governed email delivery: the capability
name, the invitation-link placeholder, the address/identity helpers, and the
resolver seam an application implements to turn an opaque invitation reference
into a real URL. It deliberately imports nothing from
:mod:`maistro.capabilities.providers.email` so both the provider (the wire
protocol) and the delivery adapters (the governed channel surface) can depend on
one definition instead of each keeping a copy.

Why these helpers live here rather than in ``security.redact``
--------------------------------------------------------------
Masking a recipient and hashing a delivery id are privacy *contract* rules for
this adapter class, not general log hygiene: they define what a delivery receipt
is allowed to say. ``security.redact`` remains the engine-wide secret scrubber
and is still applied on top (see :func:`maistro.delivery.receipts.redact_error`).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol, runtime_checkable

#: The capability a governed email Binding authorizes. Namespaced like every
#: other capability-effect slot (``jira.search``, ``discovery.source``) so
#: ``check_direct_effects`` and the Binding store see one effect class.
EMAIL_CAPABILITY = "communication.email"

#: Placeholder an invitation body carries instead of a token-bearing URL. The
#: provider substitutes it at send time so the durable Invocation record --
#: which persists its request -- never stores an outstanding invitation token.
INVITATION_LINK_PLACEHOLDER = "{{invitation_link}}"

#: Separator that keeps a delivery id from colliding with any other hash of the
#: same tuple elsewhere in the engine, and records the derivation version.
_DELIVERY_ID_NAMESPACE = "maistro:delivery:v1"

_DELIVERY_ID_LENGTH = 40

_ADDRESS_RE = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]{1,64}@[A-Za-z0-9.-]{1,253}$",
    flags=re.ASCII,
)


@runtime_checkable
class InvitationLinkResolver(Protocol):
    """Application-owned seam that turns an invitation reference into a URL.

    #2713 owns invitation issuance: it mints the opaque one-time token and
    decides how a reference maps to a link. #2707 only needs to call it inside
    the transport path, so that the token never enters a request model, a
    receipt, an event, or a log line. An empty return is treated as a refusal
    by the provider: a silently link-less invitation email is a failure, not a
    degraded success.
    """

    def resolve_link(self, invitation_ref: str) -> str:
        """Return the full https invitation URL for ``invitation_ref``."""
        ...


@dataclass(frozen=True, slots=True)
class SmtpEnvelope:
    """A rendered message plus its transport parameters -- no credential.

    Deliberately without a ``password`` field: the only secret in this path is
    passed as a separate argument to :meth:`EmailTransport.deliver`, so no
    envelope repr, log line, or persisted row can carry it.
    """

    host: str
    port: int
    security: str
    username: str
    from_address: str
    recipient: str
    message: EmailMessage
    timeout_s: float
    require_auth: bool


@runtime_checkable
class EmailTransport(Protocol):
    """The single seam permitted to hand a message to a mail server.

    One async method, deliberately: a deployment that fronts SendGrid, SES or a
    Graph transport replaces this seam and keeps every governed property above it
    (Binding scope, credential routing, the durable receipt) untouched. That is
    the extension point #2707 asks for, and it is why nothing outside a
    governed channel may send mail.
    """

    async def deliver(self, envelope: SmtpEnvelope, password: str) -> str:
        """Send ``envelope`` and return the provider-reported message id."""
        ...


def stable_delivery_id(
    *,
    workspace_id: str,
    interaction_id: str,
    channel: str,
    recipient: str,
    revision: str = "1",
) -> str:
    """One logical delivery's permanent id, identical after a restart.

    A pure function of the logical identity -- never of a timestamp, a UUID4, or
    process state -- so the same invitation re-driven by a different Attempt or
    a different replica derives the same id. That id is what the canonical
    effect ledger keys on, which is the whole of "no duplicate logical
    invitation on restart": a replay is the *same* effect identity, and the
    ledger replays its recorded outcome instead of sending twice.

    The id is an identifier, not a credential: it grants nothing to anyone who
    reads it, and it is safe to appear in a ``Message-ID`` and in logs.
    """

    parts = "\x1f".join(
        (
            workspace_id.strip().lower(),
            interaction_id.strip(),
            channel.strip().lower(),
            recipient.strip().lower(),
            revision.strip(),
        )
    )
    digest = hashlib.sha256(f"{_DELIVERY_ID_NAMESPACE}\x1f{parts}".encode()).hexdigest()
    return digest[:_DELIVERY_ID_LENGTH]


def _dotted_label(value: str) -> bool:
    """Whether ``value`` is a bare/double-dot shape no DNS label may have."""

    return ".." in value or value.startswith(".") or value.endswith(".")


def _routable_domain(domain: str) -> bool:
    """Whether ``domain`` has at least one dot and no bare/double-dot shape."""

    return "." in domain and not _dotted_label(domain)


def valid_email_address(value: str) -> bool:
    """Structurally valid single address, and nothing that can forge headers.

    Deliberately strict about the shapes that matter (no whitespace, control
    characters, or a second ``@``) and deliberately not an RFC 5322 parser: a
    rejected address costs one retry, an address that smuggles a header into
    the message costs the recipient.
    """

    if not value or value != value.strip():
        return False
    if any(char in value for char in "\r\n\x00"):
        return False
    if not _ADDRESS_RE.match(value):
        return False
    local, _, domain = value.rpartition("@")
    if not local or _dotted_label(local) or _dotted_label(domain):
        return False
    return _routable_domain(domain)


def is_address_allowed(recipient: str, allowed_domains: tuple[str, ...]) -> bool:
    """Whether a Binding that declares ``allowed_domains`` may mail ``recipient``.

    An empty declaration means unrestricted, which is the normal case for
    external interactions -- the recipient is a human outside the tenant. When a
    deployment *does* restrict destinations (an internal-only relay, a pilot),
    the check runs at the provider boundary before any connection, so the
    Binding -- not the caller -- remains the authorization.
    """

    if not allowed_domains:
        return True
    _, _, domain = recipient.rpartition("@")
    return domain.strip().lower() in {d.strip().lower() for d in allowed_domains}


def mask_address(value: str) -> str:
    """A recipient rendered for an operator view: enough to correlate, not to export.

    ``a***@example.com`` keeps the mailbox's shape (so an operator can tell two
    recipients apart) without turning a receipt listing into a subscriber
    export. Local parts shorter than three characters are fully masked.
    """

    local, sep, domain = value.rpartition("@")
    if not sep or not domain:
        return "***"
    head = "" if len(local) < 3 else local[0]
    return f"{head}***@{domain}"


_EMAIL_TRANSPORTS: dict[str, EmailTransport] = {}
_EMAIL_LINK_RESOLVERS: dict[str, InvitationLinkResolver] = {}


def register_email_transport(name: str, transport: EmailTransport) -> None:
    """Publish a mail transport under a name a Binding may select.

    A Binding's ``config`` is JSON: it is persisted into the Invocation ledger as
    part of the resolved-provider snapshot, so it can name a transport but never
    carry one. The object itself lives here, installed by a composition root --
    the same way ``configure_process_delivery_registry`` publishes the process
    channel registry. Secrets stay out of both: a credential is selected per-call
    from the scoped pool (#58), never registered here.
    """

    key = name.strip().lower()
    if not key:
        raise ValueError("email transport name must be non-empty")
    _EMAIL_TRANSPORTS[key] = transport


def get_email_transport(name: str) -> EmailTransport | None:
    """The registered transport for ``name``, or None when nothing registered it."""

    return _EMAIL_TRANSPORTS.get(name.strip().lower())


def register_invitation_link_resolver(name: str, resolver: InvitationLinkResolver) -> None:
    """Publish the #2713-owned invitation resolver a Binding may name.

    The resolver is the only component that ever sees a live invitation token,
    and it is reached from inside the transport path -- which is what keeps an
    outstanding token out of a request model, a receipt, an event, and a log.
    """

    key = name.strip().lower()
    if not key:
        raise ValueError("invitation link resolver name must be non-empty")
    _EMAIL_LINK_RESOLVERS[key] = resolver


def get_invitation_link_resolver(name: str) -> InvitationLinkResolver | None:
    """The registered resolver for ``name``, or None when nothing registered it."""

    return _EMAIL_LINK_RESOLVERS.get(name.strip().lower())


__all__ = [
    "EMAIL_CAPABILITY",
    "INVITATION_LINK_PLACEHOLDER",
    "EmailTransport",
    "InvitationLinkResolver",
    "SmtpEnvelope",
    "get_email_transport",
    "get_invitation_link_resolver",
    "is_address_allowed",
    "mask_address",
    "register_email_transport",
    "register_invitation_link_resolver",
    "stable_delivery_id",
    "valid_email_address",
]
