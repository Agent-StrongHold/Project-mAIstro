"""Email Provider: governed outbound email for external interactions (#2707).

This module owns the SMTP wire protocol and nothing else. It is reachable only
beneath the canonical Capability -> Provider -> authorized Binding -> Invocation
boundary (#55): :func:`maistro.capabilities.email_delivery.invoke_email_delivery`
resolves it and executes it inside one recorded Invocation. There is no
send-a-mail helper exported here for a caller to reach around that boundary, and
nothing in this module opens a socket outside :class:`SmtpEmailTransport` -- the
single place an outbound SMTP connection may be made.

Why the link is resolved at send time
-------------------------------------
An invitation URL carries the one-time token #2713 mints. An ``Invocation``
persists its ``request`` and ``result`` in the durable effect ledger, so a
request model that carried the URL would copy every outstanding invitation token
into the audit database. :class:`EmailSendRequest` therefore carries an
``invitation_ref`` (an opaque reference, not a secret) with a ``{{invitation_link}}``
placeholder in the body, and the Binding-owned
:class:`~maistro.capabilities.email.InvitationLinkResolver` substitutes the real
URL inside the transport path only. The token reaches the recipient's mailbox and
never reaches a receipt, an event, a log line, or a repr.

Failure classification
----------------------
The provider distinguishes "the message provably never left" from "we cannot say":

* a transport failure before the body was handed over (DNS, refused connection,
  TLS handshake, rejected envelope, missing/revoked credential) raises
  :class:`~maistro.capabilities.invocation.EffectNotApplied`, so the Invocation
  records FAILED and a later Attempt may retry under the same delivery id;
* a failure after the server accepted the message is a plain exception, so the
  Invocation records UNKNOWN and the canonical retry guard refuses a blind
  second send rather than inviting the same human twice.

Credentials arrive through :class:`~maistro.capabilities.credential_routing.CredentialRouting`
immediately before the call (``smtp`` pool, Binding-scoped refs) and are passed
to the transport as an argument: they are never stored on the provider, the
envelope, the request, or the result.
"""

from __future__ import annotations

import asyncio
import contextlib
import smtplib
import ssl
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from maistro.capabilities.binding import Binding, ResolvedCapabilityProvider
from maistro.capabilities.credential_routing import CredentialBackedProvider
from maistro.capabilities.email import (
    EMAIL_CAPABILITY,
    INVITATION_LINK_PLACEHOLDER,
    EmailTransport,
    InvitationLinkResolver,
    SmtpEnvelope,
    get_email_transport,
    get_invitation_link_resolver,
    is_address_allowed,
    valid_email_address,
)
from maistro.capabilities.invocation import EffectNotApplied
from maistro.capabilities.types import Unavailable

EMAIL_PROVIDER_NAME = "smtp"
#: The credential pool this provider consumes (#58). Distinct from the
#: capability-provider name it also carries.
EMAIL_CREDENTIAL_PROVIDER = "smtp"

#: Security modes a Binding may declare. ``"none"`` is refused unless the
#: provider operator also sets ``allow_insecure`` -- opportunistic plaintext is
#: not a shipping default for messages carrying an invitation link.
_SECURITY_MODES = frozenset({"starttls", "tls", "none"})


class EmailSendRequest(BaseModel):
    """One outbound email as a durable effect record.

    ``extra="forbid"`` plus ``frozen`` keep a foreign or mutated payload out of
    the ledger. Nothing here is a secret: ``recipient`` is the effect target,
    ``invitation_ref`` is an opaque reference, and ``body`` carries the
    ``{{invitation_link}}`` placeholder rather than a token-bearing URL.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    delivery_id: str = Field(min_length=8, description="Stable logical delivery id")
    recipient: str = Field(min_length=3, description="External recipient address")
    subject: str = Field(min_length=1, max_length=998)
    body: str = Field(min_length=1)
    invitation_ref: str = ""
    interaction_id: str = ""

    @field_validator("delivery_id", "recipient", "subject", "body")
    @classmethod
    def _require_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("email request fields cannot be blank")
        return value

    @field_validator("delivery_id", "subject", "invitation_ref", "interaction_id")
    @classmethod
    def _require_single_line(cls, value: str) -> str:
        """Refuse a header-smuggling value before an effect is even admitted.

        These four fields all reach message *headers*. The stdlib refuses a
        newline in a header at render time, which would be after the Invocation
        row exists -- turning a caller's typo into an UNKNOWN effect that refuses
        its own retry even though nothing was sent. Validating here moves the
        refusal to before the boundary, where it is a clean rejection. (``body``
        is exempt: newlines are what a body is made of, and it is a MIME part.)
        """

        if any(char in value for char in "\r\n\x00"):
            raise ValueError("email request fields cannot span lines")
        return value

    @field_validator("recipient")
    @classmethod
    def _require_address(cls, value: str) -> str:
        if not valid_email_address(value):
            raise ValueError("email request recipient is not a valid address")
        return value


@dataclass(frozen=True)
class EmailProvider:
    """SMTP provider bound to what its Binding declared.

    A Binding's ``config`` supplies host/port/username/from-address/security;
    the credential supplies the password. ``transport`` and ``link_resolver``
    are injectable seams: the transport so a deployment (or a test) can reach a
    different mail protocol without a second egress path, the resolver because
    minting an invitation URL is #2713's job, not this module's.
    """

    host: str
    port: int
    security: str
    username: str
    from_address: str
    timeout_s: float
    require_auth: bool
    allow_insecure: bool
    recipient_domains: tuple[str, ...]
    reply_to: str = ""
    transport: EmailTransport | None = None
    link_resolver: InvitationLinkResolver | None = None

    @property
    def name(self) -> str:
        return EMAIL_PROVIDER_NAME

    @property
    def slot(self) -> str:
        return EMAIL_CAPABILITY

    @property
    def trust_tier(self) -> str:
        return "t2"

    @property
    def credential_provider(self) -> str:
        return EMAIL_CREDENTIAL_PROVIDER

    @property
    def transport_or_default(self) -> EmailTransport:
        """The injected transport, or the shipped SMTP one.

        Exposed as a property so the executor never has to guess whether an
        adapter replaced it, and so a construction site cannot silently drop
        the transport seam.
        """

        return self.transport if self.transport is not None else SmtpEmailTransport()


def _config_string(config: dict[str, Any], key: str, default: str = "") -> str:
    value = config.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else default


def _config_int(config: dict[str, Any], key: str, default: int) -> int:
    value = config.get(key, default)
    return (
        int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default
    )


def _config_domains(config: dict[str, Any], key: str) -> tuple[str, ...]:
    raw = config.get(key)
    if isinstance(raw, str):
        parts: Iterable[Any] = raw.split(",")
    elif isinstance(raw, (list, tuple)):
        parts = raw
    else:
        parts = ()
    return tuple(str(part).strip().lower() for part in parts if str(part).strip())


async def resolve_email_provider(binding: Binding) -> ResolvedCapabilityProvider | Unavailable:
    """Build the Binding's provider, or report why it cannot send.

    Resolution is where configuration mistakes become refusals: a missing host,
    an unusable address, or a plaintext relay that was not explicitly allowed
    must surface as ``Unavailable`` before any Invocation is admitted, not as a
    mid-flight connection error.
    """

    config = binding.config
    transport, link_resolver, surface_error = _surfaces(config)
    error = (
        _pin_error(binding)
        or _relay_error(config)
        or _identity_error(config)
        or _delivery_policy_error(config)
        or surface_error
    )
    if error:
        return _unavailable(binding, error)
    security = _config_string(config, "security", "starttls").lower()
    allow_insecure = config.get("allow_insecure") is True
    return EmailProvider(
        host=_config_string(config, "smtp_host") or _config_string(config, "host"),
        port=_config_int(config, "smtp_port", 465 if security == "tls" else 587),
        security=security,
        username=_config_string(config, "username"),
        from_address=_config_string(config, "from_address") or _config_string(config, "sender"),
        timeout_s=float(_config_int(config, "timeout_s", 15)),
        require_auth=config.get("require_auth", True) is not False,
        allow_insecure=allow_insecure,
        recipient_domains=_config_domains(config, "recipient_domains"),
        reply_to=_config_string(config, "reply_to"),
        transport=transport,
        link_resolver=link_resolver,
    )


def _named_surface(raw: str, lookup: Any, kind: str) -> tuple[Any | None, str]:
    """Resolve a Binding-named adapter surface, or say why it cannot be used.

    A name with nothing behind it is a refusal rather than a silent default: a
    deployment that meant to mail through its own relay must not fall back to a
    stdlib SMTP connection it never authorized, and an invitation that names a
    resolver which never registered must not send a link-less email.
    """

    if not raw:
        return None, ""
    found = lookup(raw)
    if found is None:
        return None, f"email {kind} {raw!r} is not registered in this process"
    return found, ""


def _pin_error(binding: Binding) -> str:
    """Why this Binding pins a provider this resolver does not ship, or ""."""

    if binding.provider_name and binding.provider_name != EMAIL_PROVIDER_NAME:
        return f"Binding pins unsupported email provider {binding.provider_name!r}"
    return ""


def _relay_error(config: dict[str, Any]) -> str:
    """Why the declared relay coordinates cannot carry a message, or ""."""

    host = _config_string(config, "smtp_host") or _config_string(config, "host")
    if not host:
        return "email Binding config requires smtp_host"
    security = _config_string(config, "security", "starttls").lower()
    if security not in _SECURITY_MODES:
        return f"email Binding config security must be one of {sorted(_SECURITY_MODES)}"
    return ""


def _identity_error(config: dict[str, Any]) -> str:
    """Why the declared sender identity is unusable, or ""."""

    from_address = _config_string(config, "from_address") or _config_string(config, "sender")
    if not valid_email_address(from_address):
        return "email Binding config requires a valid from_address"
    return ""


def _delivery_policy_error(config: dict[str, Any]) -> str:
    """Why the declared delivery policy (plaintext, port, timeout) is refused, or ""."""

    security = _config_string(config, "security", "starttls").lower()
    if security == "none" and config.get("allow_insecure") is not True:
        return "email Binding refuses security='none' unless allow_insecure is set explicitly"
    port = _config_int(config, "smtp_port", 465 if security == "tls" else 587)
    if not 0 < port < 65536:
        return "email Binding smtp_port must be a valid TCP port"
    if float(_config_int(config, "timeout_s", 15)) <= 0:
        return "email Binding timeout_s must be positive"
    return ""


def _surfaces(
    config: dict[str, Any],
) -> tuple[EmailTransport | None, InvitationLinkResolver | None, str]:
    """Resolve the Binding-named transport and link resolver, or the first error."""

    transport, transport_error = _named_surface(
        _config_string(config, "transport"), get_email_transport, "transport"
    )
    if transport_error:
        return None, None, transport_error
    link_resolver, resolver_error = _named_surface(
        _config_string(config, "link_resolver"),
        get_invitation_link_resolver,
        "invitation link resolver",
    )
    if resolver_error:
        return None, None, resolver_error
    return transport, link_resolver, ""


def _unavailable(binding: Binding, reason: str) -> Unavailable:
    return Unavailable(slot=binding.capability, reason=reason)


def _resolve_link(provider: EmailProvider, request: EmailSendRequest) -> str:
    """Substitute the invitation link, or refuse when it cannot be resolved.

    A request that names an ``invitation_ref`` with no resolver, or a resolver
    that answers with nothing, is refused before any connection: an invitation
    email whose link silently degraded to a dead sentence is worse than a
    failure the outbox can retry (#2707 AC-1).
    """

    body = request.body
    has_placeholder = INVITATION_LINK_PLACEHOLDER in body
    if not request.invitation_ref and not has_placeholder:
        return body
    if provider.link_resolver is None:
        raise EffectNotApplied(
            "email request needs an invitation link but no resolver is configured"
        )
    link = provider.link_resolver.resolve_link(request.invitation_ref)
    if not link:
        raise EffectNotApplied("invitation link resolver returned no link, nothing was sent")
    return body.replace(INVITATION_LINK_PLACEHOLDER, link)


def render_message(provider: EmailProvider, request: EmailSendRequest) -> EmailMessage:
    """Render the wire message for one request.

    The ``Message-ID`` is derived from the stable delivery id, which is what
    makes a reply attributable (#2707 AC-5) and makes a duplicate send
    recognizable to the mail server. Nothing secret is emitted: the link is the
    only token-bearing text, it appears in the body, and it never appears in an
    identifier.
    """

    body = _resolve_link(provider, request)
    message = EmailMessage()
    message["From"] = provider.from_address
    message["To"] = request.recipient
    message["Subject"] = request.subject
    if provider.reply_to:
        message["Reply-To"] = provider.reply_to
    message["Message-ID"] = f"<{request.delivery_id}@maistro.delivery>"
    message["Auto-Submitted"] = "auto-generated"
    if request.interaction_id:
        # nosemgrep: python.django.security.injection.raw-html-format.raw-html-format -- RFC 5322 threading header, not HTML; interaction_id is validated single-line and extra-forbid at the model boundary above
        message["In-Reply-To"] = f"<interaction:{request.interaction_id}>"
    message.set_content(body)
    return message


def _unwrap(provider: Any) -> tuple[EmailProvider, str]:
    """The resolved provider plus the credential selected for it (#58).

    ``CredentialRouting`` wraps the provider so the password exists only on this
    call frame: it is never a field of the provider, the envelope, the request,
    or the result, so no repr, Invocation snapshot, or log line can reach it. An
    unwrapped provider is accepted only for a Binding that declared
    ``require_auth=False`` -- an anonymous relay is a real deployment -- and
    never as a way to authenticate outside the scoped pool.
    """

    if isinstance(provider, CredentialBackedProvider):
        base = provider.base
        if not isinstance(base, EmailProvider):
            raise TypeError(f"email Invocation received foreign provider {type(base)!r}")
        return base, provider.credential.api_key
    if isinstance(provider, EmailProvider):
        return provider, ""
    raise TypeError(f"email Invocation received foreign provider {type(provider)!r}")


@dataclass(frozen=True)
class SmtpEmailTransport:
    """Stdlib SMTP transport -- the only SMTP connection in the engine.

    ``smtplib`` is synchronous, so the blocking call runs on a worker thread.
    Pre-body failures are translated to
    :class:`~maistro.capabilities.invocation.EffectNotApplied`; a failure whose
    message may already have been accepted is re-raised unchanged so the
    canonical service records UNKNOWN instead of assuming it is safe to resend.
    """

    async def deliver(self, envelope: SmtpEnvelope, password: str) -> str:
        return await asyncio.to_thread(_smtp_deliver, envelope, password)


def _connect(envelope: SmtpEnvelope) -> smtplib.SMTP:
    context = ssl.create_default_context()
    if envelope.security == "tls":
        return smtplib.SMTP_SSL(
            envelope.host, envelope.port, timeout=envelope.timeout_s, context=context
        )
    smtp = smtplib.SMTP(envelope.host, envelope.port, timeout=envelope.timeout_s)
    if envelope.security == "starttls":
        smtp.starttls(context=context)
    return smtp


def _smtp_deliver(envelope: SmtpEnvelope, password: str) -> str:
    """Perform one SMTP transaction; return the accepted message id."""

    refused: dict[str, tuple[int, bytes]] = {}
    try:
        smtp = _connect(envelope)
    except (OSError, smtplib.SMTPException) as exc:
        # Nothing reached any mailbox: the connection itself failed.
        raise EffectNotApplied(f"smtp connect failed, no effect occurred: {exc}") from exc
    try:
        if envelope.require_auth:
            try:
                smtp.login(envelope.username, password)
            except smtplib.SMTPNotSupportedError as exc:
                raise EffectNotApplied(f"smtp relay refuses authentication: {exc}") from exc
            except smtplib.SMTPAuthenticationError as exc:
                # Auth is refused before any recipient is named -- provably
                # nothing was delivered, and the pool may rotate to another key.
                raise EffectNotApplied(f"smtp authentication refused: {exc}") from exc
        try:
            refused = smtp.send_message(envelope.message)
        except (
            smtplib.SMTPRecipientsRefused,
            smtplib.SMTPSenderRefused,
            smtplib.SMTPDataError,
        ) as exc:
            raise EffectNotApplied(f"smtp refused the envelope, no effect occurred: {exc}") from exc
    finally:
        with contextlib.suppress(Exception):
            # A failed goodbye is not a send failure: the message was already
            # accepted (or provably refused) when this returns.
            smtp.quit()
    if refused:
        # ``send_message`` returns per-recipient 4xx/5xx rejections: the server
        # examined and declined this envelope, so the effect did not happen.
        raise EffectNotApplied(f"smtp rejected the recipient: {sorted(refused)}")
    return str(envelope.message["Message-ID"] or envelope.message["message-id"] or "")


async def execute_email_send(
    provider: ResolvedCapabilityProvider,
    request: object,
) -> dict[str, Any]:
    """Send one email beneath the canonical Invocation authority."""

    email, password = _unwrap(provider)
    if not isinstance(request, EmailSendRequest):
        raise TypeError(f"email Invocation received foreign request {type(request)!r}")
    if not is_address_allowed(request.recipient, email.recipient_domains):
        # The Binding is the allow/deny control; a recipient it never allowed
        # is refused before any connection, exactly like an out-of-scope Binding.
        raise EffectNotApplied("recipient is not on the email Binding's allowed domains")
    if email.require_auth and not password:
        raise EffectNotApplied("email Binding has no authorized credential, nothing was sent")
    envelope = SmtpEnvelope(
        host=email.host,
        port=email.port,
        security=email.security,
        username=email.username,
        from_address=email.from_address,
        recipient=request.recipient,
        message=render_message(email, request),
        timeout_s=email.timeout_s,
        require_auth=email.require_auth,
    )
    transport = email.transport_or_default
    message_id = await transport.deliver(envelope, password)
    return _receipt(request, message_id)


def _receipt(request: EmailSendRequest, message_id: str) -> dict[str, Any]:
    """The durable result of one send, minus anything it does not need.

    The recipient's domain is recorded for correlation, never its local part,
    and neither the subject nor the body appears here: the receipt has to be
    readable by an operator without becoming a copy of the invitation.
    """

    domain = request.recipient.rsplit("@", 1)[-1].lower()
    return {
        "delivery_id": request.delivery_id,
        "provider_message_id": message_id,
        "recipient_domain": domain,
        "has_invitation": bool(request.invitation_ref),
        "delivered_at": datetime.now(UTC).isoformat(),
    }


if TYPE_CHECKING:

    def _vulture_email_request_contract() -> None:
        """Keep reflection-owned Pydantic validators visible to src-only scans.

        Pydantic invokes these by descriptor, so a Vulture pass over
        ``packages/*/src`` sees no caller -- which is exactly how an unreviewed
        address or blank-field guard could be deleted without anything noticing.
        """

        _ = EmailSendRequest._require_text
        _ = EmailSendRequest._require_single_line
        _ = EmailSendRequest._require_address

    _ = _vulture_email_request_contract


__all__ = [
    "EMAIL_CAPABILITY",
    "EMAIL_CREDENTIAL_PROVIDER",
    "EMAIL_PROVIDER_NAME",
    "EmailProvider",
    "EmailSendRequest",
    "EmailTransport",
    "SmtpEmailTransport",
    "SmtpEnvelope",
    "execute_email_send",
    "render_message",
    "resolve_email_provider",
]
