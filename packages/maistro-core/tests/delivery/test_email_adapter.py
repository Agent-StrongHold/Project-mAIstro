"""Governed email adapter: Binding/Invocation egress, refusal, and retry class (#2707).

Every case here asks a question the issue's acceptance criteria actually depend
on, and none of them reach a real mail server: the provider's transport seam is
registered by name, so the whole boundary above it (Binding resolution, credential
routing, policy, the durable Invocation ledger) runs for real. The SMTP wire path
itself is exercised by ``test_email_smtp_loopback.py``.
"""

from __future__ import annotations

import ast
import inspect
from email.message import EmailMessage
from pathlib import Path

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.credential_routing import CredentialBackedProvider
from maistro.capabilities.effect_context import (
    CapabilityEffectContext,
    binding_scope_policy,
    new_effect_context,
)
from maistro.capabilities.email import (
    EMAIL_CAPABILITY,
    EmailTransport,
    InvitationLinkResolver,
    register_email_transport,
    register_invitation_link_resolver,
)
from maistro.capabilities.email_delivery import invoke_email_delivery
from maistro.capabilities.invocation import EffectNotApplied, InvocationStatus
from maistro.capabilities.providers import email as email_provider
from maistro.capabilities.providers.email import (
    EmailProvider,
    EmailSendRequest,
    SmtpEnvelope,
    execute_email_send,
    render_message,
    resolve_email_provider,
)
from maistro.credentials.router import CredentialRouter
from maistro.credentials.types import CredentialRecord
from maistro.delivery.email import EmailChannel, email_request
from maistro.delivery.governed import DeliveryIdentity, GovernedChannel, delivery_identity
from maistro.delivery.receipts import redact_error
from maistro.delivery.types import DeliveryPayload, DeliveryTarget

INVITATION_BODY = "Open {{invitation_link}} to decide before Friday."
TOKEN = "tok-9f3" + "a7Xq"  # split so this file cannot trip a secret scanner
LINK = f"https://maistro.example/invite/inv-7?token={TOKEN}"


class RecordingTransport:
    """A transport that records envelopes and can be told how to fail."""

    name = "recording"

    def __init__(self, *, error: Exception | None = None) -> None:
        self.envelopes: list[SmtpEnvelope] = []
        self.passwords: list[str] = []
        self.error = error

    async def deliver(self, envelope: SmtpEnvelope, password: str) -> str:
        if self.error is not None:
            raise self.error
        self.envelopes.append(envelope)
        self.passwords.append(password)
        return str(envelope.message["Message-ID"])


class StaticResolver:
    name = "static"

    def __init__(self, link: str = LINK) -> None:
        self.link = link
        self.refs: list[str] = []

    def resolve_link(self, invitation_ref: str) -> str:
        self.refs.append(invitation_ref)
        return self.link


def _router() -> CredentialRouter:
    router = CredentialRouter()
    router.add(
        workspace_id="ws-1",
        project_id="pr-1",
        record=CredentialRecord(key_id="smtp-1", provider="smtp", api_key="relay-secret"),
    )
    return router


def _binding(**config: object) -> Binding:
    merged: dict[str, object] = {
        "smtp_host": "smtp.internal.example",
        "from_address": "invites@example.com",
        "transport": "recording",
        "link_resolver": "static",
    }
    merged.update(config)
    disabled = bool(merged.pop("disabled", False))
    return Binding(
        workspace_id="ws-1",
        project_id="pr-1",
        capability=EMAIL_CAPABILITY,
        config=merged,
        credential_refs=("smtp-1",),
        disabled=disabled,
    )


def _effects(transport: RecordingTransport, resolver: StaticResolver) -> CapabilityEffectContext:
    register_email_transport("recording", transport)
    register_invitation_link_resolver("static", resolver)
    return new_effect_context(policy_evaluator=binding_scope_policy, credentials=_router())


async def _wired(
    transport: RecordingTransport,
    resolver: StaticResolver,
    **config: object,
) -> tuple[CapabilityEffectContext, EmailChannel, Binding]:
    """One channel whose Binding went through the canonical store.

    The store is what makes revocation and scope real, so every sending case
    registers its Binding there rather than handing the channel a floating
    object -- which is exactly how a deployment wires it (#2707).
    """

    effects = _effects(transport, resolver)
    binding = _binding(**config)
    await effects.bindings.put(binding)
    return effects, EmailChannel(effects=effects, binding=binding), binding


def _payload(**metadata: str) -> DeliveryPayload:
    base = {
        "interaction_id": "int-1",
        "subject": "A decision needs you",
        "invitation_ref": "inv-7",
        "recipient": "sam.rex@example.org",
        "workspace_id": "ws-1",
    }
    base.update(metadata)
    return DeliveryPayload(text=INVITATION_BODY, metadata=base)


def _target() -> DeliveryTarget:
    return DeliveryTarget(channel="email", address="sam.rex@example.org", config_ref="ws-1")


# --- the happy path is still only one effect, through the boundary -------------


async def test_send_files_one_invocation_and_delivers_the_invitation_link() -> None:
    transport, resolver = RecordingTransport(), StaticResolver()
    _, channel, _ = await _wired(transport, resolver)

    result = await channel.send(_target(), _payload())

    assert result.status == "sent"
    assert result.attempts == 1
    assert result.provider_message_id is not None
    assert len(transport.envelopes) == 1
    body = transport.envelopes[0].message.get_body().get_content()
    assert LINK in body
    assert "{{invitation_link}}" not in body
    assert transport.envelopes[0].message["To"] == "sam.rex@example.org"
    assert transport.envelopes[0].message["From"] == "invites@example.com"
    # The link is resolved exactly once, inside the transport path.
    assert resolver.refs == ["inv-7"]


async def test_durable_request_record_never_carries_the_invitation_token() -> None:
    """AC-3: the ledger stores an effect, not a copy of the secret it delivered."""

    effects, channel, _ = await _wired(RecordingTransport(), StaticResolver())
    identity = delivery_identity(_target(), _payload())
    assert identity is not None

    await invoke_email_delivery(
        effects,
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        attempt_id=identity.attempt_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
        request=email_request(identity=identity, target=_target(), payload=_payload()),
    )

    invocation = await effects.invocations.latest_effect(
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
    )
    assert invocation is not None
    record = invocation.model_dump_json()
    assert TOKEN not in record
    assert "relay-secret" not in record
    assert "{{invitation_link}}" in record
    # The receipt names the recipient's domain only, never the mailbox.
    assert invocation.result is not None
    assert invocation.result["recipient_domain"] == "example.org"
    assert "sam.rex" not in str(invocation.result)


async def test_channel_conforms_structurally_to_the_delivery_protocol() -> None:
    from maistro.delivery.protocols import Channel

    _, channel_obj, _ = await _wired(RecordingTransport(), StaticResolver())
    channel: object = channel_obj
    assert isinstance(channel, Channel)
    assert channel.__class__.name == "email"  # type: ignore[attr-defined]


# --- refusal: what must never leave -------------------------------------------


async def test_send_without_a_stable_identity_is_dropped_before_any_egress() -> None:
    transport = RecordingTransport()
    effects = _effects(transport, StaticResolver())
    channel = EmailChannel(effects=effects, binding=_binding())

    result = await channel.send(_target(), DeliveryPayload(text="hi", metadata={"subject": "s"}))

    assert result.status == "dropped"
    assert result.attempts == 0
    assert transport.envelopes == []
    assert "stable logical id" in (result.error or "")


async def test_disabled_binding_refuses_and_records_no_effect() -> None:
    transport = RecordingTransport()
    _, channel, _ = await _wired(transport, StaticResolver(), disabled=True)

    result = await channel.send(_target(), _payload())

    assert result.status == "dropped"
    assert transport.envelopes == []
    assert "disabled" in (result.error or "")


async def test_a_revoked_binding_stops_a_queued_delivery() -> None:
    """Revocation reaches a delivery staged earlier, not just a new process.

    An invitation that is still queued when an operator withdraws the Binding
    must not go out afterwards: the channel re-resolves its authorization at send
    time through the canonical BindingStore, which is the same door every other
    capability effect crosses.
    """

    transport = RecordingTransport()
    effects, channel, binding = await _wired(transport, StaticResolver())
    await effects.bindings.revoke(binding.binding_id)

    result = await channel.send(_target(), _payload())

    assert result.status == "dropped"
    assert transport.envelopes == []
    assert "authorization refused" in (result.error or "")


async def test_recipient_outside_the_binding_domains_is_refused_before_connecting() -> None:
    transport = RecordingTransport()
    _, channel, _ = await _wired(transport, StaticResolver(), recipient_domains=["partner.example"])

    result = await channel.send(_target(), _payload())

    assert result.status == "failed", result.error
    assert transport.envelopes == []
    assert "allowed domains" in (result.error or "")


async def test_pinned_unknown_provider_name_is_unavailable() -> None:
    """A Binding may pin ``smtp``, but not a provider this adapter is not."""

    from maistro.capabilities.types import Unavailable

    binding = _binding().model_copy(update={"provider_name": "sendgrid"})
    provider = await resolve_email_provider(binding)

    assert isinstance(provider, Unavailable)
    assert "pins unsupported" in provider.reason


def test_channel_refuses_a_binding_that_authorizes_another_capability() -> None:
    effects = _effects(RecordingTransport(), StaticResolver())
    foreign = _binding().model_copy(update={"capability": "jira.search"})

    with pytest.raises(ValueError, match="requires capability"):
        EmailChannel(effects=effects, binding=foreign)


def test_governed_base_requires_name_and_capability() -> None:
    effects = _effects(RecordingTransport(), StaticResolver())

    class Unnamed(GovernedChannel):
        pass

    with pytest.raises(ValueError, match="name and capability"):
        Unnamed(effects=effects, binding=_binding())


async def test_unnamed_governed_base_deliver_is_not_a_silent_success() -> None:
    """A subclass that forgets to dispatch must fail loudly, not send nothing."""

    effects = _effects(RecordingTransport(), StaticResolver())
    binding = _binding()
    await effects.bindings.put(binding)

    class Hollow(GovernedChannel):
        """A channel that never dispatches -- the mistake the base must catch."""

        name = "hollow"
        capability = EMAIL_CAPABILITY

    channel = Hollow(effects=effects, binding=binding)
    result = await channel.send(_target(), _payload())

    assert result.status == "failed"
    assert "NotImplementedError" in (result.error or "")


# --- the seams refuse rather than degrade -------------------------------------


@pytest.mark.parametrize(
    "address",
    ["..x@example.org", "x..y@example.org", "user@.example.org", "user@example..org", "a@b"],
)
def test_address_validation_refuses_the_shapes_that_break_delivery(address: str) -> None:
    from maistro.capabilities.email import valid_email_address

    assert valid_email_address(address) is False


def test_transport_and_resolver_registries_reject_anonymous_names() -> None:
    from maistro.capabilities.email import (
        get_email_transport,
        get_invitation_link_resolver,
        register_email_transport,
        register_invitation_link_resolver,
    )

    with pytest.raises(ValueError, match="non-empty"):
        register_email_transport("  ", RecordingTransport())
    with pytest.raises(ValueError, match="non-empty"):
        register_invitation_link_resolver("", StaticResolver())
    assert get_email_transport("never-registered") is None
    assert get_invitation_link_resolver("never-registered") is None


async def test_governed_egress_helper_refuses_a_foreign_binding() -> None:
    """A Binding that authorizes another capability cannot send mail."""

    from maistro.capabilities.email_delivery import invoke_email_delivery
    from maistro.capabilities.providers.email import EmailSendRequest

    effects = _effects(RecordingTransport(), StaticResolver())
    foreign = _binding().model_copy(update={"capability": "jira.search"})

    with pytest.raises(ValueError, match="unexpected email capability"):
        await invoke_email_delivery(
            effects,
            binding=foreign,
            run_id="r",
            node_run_id="n",
            attempt_id="a",
            effect_key="k",
            request=EmailSendRequest(
                delivery_id="abcdef1234567890",
                recipient="sam@example.org",
                subject="s",
                body="b",
            ),
        )


def test_email_request_requires_a_subject_and_a_real_address() -> None:
    identity = DeliveryIdentity(
        delivery_id="abcdef1234567890",
        run_id="r",
        node_run_id="n",
        attempt_id="a",
        effect_scope="int",
    )
    no_subject = DeliveryPayload(
        text="Open {{invitation_link}}", metadata={"recipient": "a@b.example"}
    )
    with pytest.raises(ValueError, match="subject"):
        email_request(identity=identity, target=_target(), payload=no_subject)

    bad_address = DeliveryPayload(
        text="x", metadata={"subject": "s", "recipient": "not-an-address"}
    )
    with pytest.raises(ValueError, match="recipient"):
        email_request(identity=identity, target=_target(), payload=bad_address)


async def test_a_header_smuggling_subject_refuses_before_the_ledger_opens() -> None:
    """Injection is caught outside the effect boundary, not inside it.

    If the newline survived to message rendering, the Invocation would already
    exist and record UNKNOWN -- an ambiguous effect that refuses its own retry,
    for a message that provably never left. Validating the request keeps that
    contradiction out of the durable ledger.
    """

    transport = RecordingTransport()
    effects, channel, _ = await _wired(transport, StaticResolver())
    payload = _payload(subject="Decide\nBcc: victim@elsewhere.test")
    identity = delivery_identity(_target(), payload)
    assert identity is not None

    result = await channel.send(_target(), payload)

    assert result.status == "failed"
    assert transport.envelopes == []
    row = await effects.invocations.latest_effect(
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
    )
    assert row is None, "a rejected request must not leave an ambiguous effect behind"


# --- failure observability ----------------------------------------------------


async def test_a_failed_delivery_logs_the_ledger_class_without_the_recipient(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """AC-2 + AC-3 in one line: the failure is announced, the mailbox is not.

    A return value a caller may ignore is not observability. The warning carries
    the ledger's own classification -- which of "provably never sent" and "cannot
    be proven absent" an operator is looking at -- and masks the recipient, so a
    log stream does not become a subscriber export.
    """

    transport = RecordingTransport(error=EffectNotApplied("relay unreachable"))
    _, channel, _ = await _wired(transport, StaticResolver())

    with caplog.at_level("WARNING", logger="maistro.delivery.governed"):
        result = await channel.send(_target(), _payload())

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert result.status == "failed"
    assert "retryable" in text
    assert "attention needed True" in text
    assert "s***@example.org" in text
    assert "sam.rex@example.org" not in text


async def test_an_ambiguous_delivery_is_logged_as_ambiguous(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = RecordingTransport(error=RuntimeError("connection lost after DATA"))
    _, channel, _ = await _wired(transport, StaticResolver())

    with caplog.at_level("WARNING", logger="maistro.delivery.governed"):
        await channel.send(_target(), _payload())

    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "ambiguous" in text


async def test_a_successful_delivery_logs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    """A quiet success: the failure channel is not a per-send telemetry firehose."""

    _, channel, _ = await _wired(RecordingTransport(), StaticResolver())

    with caplog.at_level("WARNING", logger="maistro.delivery.governed"):
        assert (await channel.send(_target(), _payload())).status == "sent"

    assert caplog.records == []


# --- failure classification is what makes retries safe ------------------------


async def test_pre_egress_transport_failure_is_recorded_failed_and_may_be_resent() -> None:
    """A transport that proves nothing left is retryable; the ledger says so.

    ``EffectNotApplied`` is the contract a transport uses to say exactly that:
    the shipped SMTP transport translates connect/auth/recipient-refusal into it,
    and any other exception is treated as an unknown outcome by design.
    """

    effects, channel, _ = await _wired(
        RecordingTransport(error=EffectNotApplied("connection refused")),
        StaticResolver(),
    )

    result = await channel.send(_target(), _payload())

    assert result.status == "failed"
    identity = delivery_identity(_target(), _payload())
    assert identity is not None
    invocation = await effects.invocations.latest_effect(
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
    )
    assert invocation is not None
    assert invocation.status is InvocationStatus.FAILED


async def test_ambiguous_transport_failure_is_recorded_unknown_not_sent() -> None:
    effects, channel, _ = await _wired(
        RecordingTransport(error=RuntimeError("connection lost after DATA")),
        StaticResolver(),
    )

    result = await channel.send(_target(), _payload())

    identity = delivery_identity(_target(), _payload())
    assert identity is not None
    invocation = await effects.invocations.latest_effect(
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
    )
    assert invocation is not None
    assert invocation.status is InvocationStatus.UNKNOWN
    assert result.status == "failed"
    assert "RuntimeError" in (result.error or "")


async def test_second_send_after_a_failed_effect_re_drives_the_same_delivery_id() -> None:
    """Retry is a new Attempt over the same logical effect, not a new invitation."""

    failing = RecordingTransport(error=EffectNotApplied("no route to relay"))
    _, channel, _ = await _wired(failing, StaticResolver())

    first = await channel.send(_target(), _payload())
    assert first.status == "failed"

    working = RecordingTransport()
    register_email_transport("recording", working)
    second = await channel.send(_target(), _payload())

    assert second.status == "sent"
    assert len(working.envelopes) == 1
    assert working.envelopes[0].message["Message-ID"] is not None


# --- no raw egress, stated as a property of the tree --------------------------


_EGRESS_MODULES = frozenset({"smtplib", "socket", "ssl", "httpx", "aiosmtplib", "urllib"})
_ADAPTER_DIR = Path(inspect.getfile(EmailChannel)).parent


def _imported_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_delivery_package_holds_no_socket_or_http_client() -> None:
    """AC-4: the adapter layer cannot reach a wire; only the provider can.

    Checked by AST over every module in the package rather than by a flag, so a
    future channel that imports ``smtplib`` beside the boundary fails this test
    instead of passing review.
    """

    offenders = {
        path.name: sorted(_imported_names(path) & _EGRESS_MODULES)
        for path in sorted(_ADAPTER_DIR.glob("*.py"))
        if _imported_names(path) & _EGRESS_MODULES
    }

    assert offenders == {}


def test_only_the_email_provider_imports_smtp() -> None:
    provider_dir = Path(inspect.getfile(EmailProvider)).parent
    assert "smtplib" in _imported_names(provider_dir / "email.py")
    for path in sorted(_ADAPTER_DIR.glob("*.py")):
        assert not _imported_names(path) & {"smtplib", "ssl"}, path.name


def test_no_send_helper_is_exported_beyond_the_boundary() -> None:
    """There is no reachable ``send_email``-shaped API to route around an Invocation."""

    import maistro.delivery as delivery

    offenders = [
        name
        for name in delivery.__all__
        if callable(getattr(delivery, name, None)) and name.startswith("send")
    ]
    assert offenders == []
    assert "EmailChannel" in delivery.__all__


def test_smtp_envelope_has_no_password_field() -> None:
    fields = {f.name for f in __import__("dataclasses").fields(SmtpEnvelope)}

    assert "password" not in fields
    assert {"host", "port", "security", "from_address", "recipient", "message"} <= fields


# --- provider resolution: configuration mistakes refuse, they do not degrade --


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        ({"smtp_host": ""}, "smtp_host"),
        ({"from_address": "not-an-address"}, "from_address"),
        ({"security": "plaintext"}, "security"),
        ({"security": "none"}, "allow_insecure"),
        ({"smtp_port": 70000}, "port"),
        ({"timeout_s": 0}, "timeout_s"),
        ({"transport": "unregistered"}, "transport"),
        ({"link_resolver": "missing"}, "invitation link resolver"),
    ],
)
async def test_unusable_email_binding_configuration_is_unavailable(
    config: dict[str, object], reason: str
) -> None:
    from maistro.capabilities.types import Unavailable

    provider = await resolve_email_provider(_binding(**config))

    assert isinstance(provider, Unavailable)
    assert reason in provider.reason


async def test_default_transport_and_tls_mode_are_the_secure_shape() -> None:
    provider = await resolve_email_provider(_binding(transport=None, link_resolver=None))
    assert isinstance(provider, EmailProvider)
    assert provider.security == "starttls"
    assert provider.port == 587
    assert provider.transport is None  # falls back to the shipped SmtpEmailTransport
    assert type(provider.transport_or_default).__name__ == "SmtpEmailTransport"


async def test_tls_port_default_and_reply_to_are_binding_owned() -> None:
    provider = await resolve_email_provider(
        _binding(security="tls", reply_to="replies@example.com")
    )

    assert isinstance(provider, EmailProvider)
    assert provider.port == 465
    assert provider.reply_to == "replies@example.com"


# --- rendering -----------------------------------------------------------------


def test_render_message_names_the_delivery_in_message_id() -> None:
    provider = EmailProvider(
        host="h",
        port=25,
        security="none",
        username="",
        from_address="invites@example.com",
        timeout_s=5.0,
        require_auth=False,
        allow_insecure=True,
        recipient_domains=(),
        link_resolver=StaticResolver(),
    )
    request = EmailSendRequest(
        delivery_id="abcdef1234567890",
        recipient="sam@example.org",
        subject="Decide",
        body=INVITATION_BODY,
        invitation_ref="inv-7",
        interaction_id="int-1",
    )

    message = render_message(provider, request)

    assert message["Message-ID"] == "<abcdef1234567890@maistro.delivery>"
    assert message["Auto-Submitted"] == "auto-generated"
    assert LINK in message.get_body().get_content()


def test_invitation_request_refuses_header_injection_and_blanks() -> None:
    with pytest.raises(ValueError, match="valid address"):
        EmailSendRequest(
            delivery_id="abcdef1234567890",
            recipient="sam@example.org\nBcc: victim@elsewhere.test",
            subject="Decide",
            body="hi",
        )
    with pytest.raises(ValueError, match="cannot be blank"):
        EmailSendRequest(
            delivery_id="abcdef1234567890",
            recipient="sam@example.org",
            subject="   ",
            body="hi",
        )


def test_email_request_is_json_safe_for_the_durable_ledger() -> None:
    request = EmailSendRequest(
        delivery_id="abcdef1234567890",
        recipient="sam@example.org",
        subject="Decide",
        body=INVITATION_BODY,
        invitation_ref="inv-7",
    )

    dumped = request.model_dump_json()

    assert "invitation_ref" in dumped
    assert "{{invitation_link}}" in dumped


def test_delivery_identity_prefers_metadata_and_binds_a_logical_scope() -> None:
    identity = delivery_identity(
        _target(), _payload(run_id="r9", node_run_id="n9", attempt_id="a9")
    )

    assert identity is not None
    assert (identity.run_id, identity.node_run_id, identity.attempt_id) == ("r9", "n9", "a9")
    assert identity.effect_scope == "int-1"
    assert len(identity.delivery_id) == 40


def test_delivery_identity_derives_ids_from_the_ambient_execution() -> None:
    from maistro.observability.correlation import bind_execution_context

    with bind_execution_context(run_id="r1", node_run_id="n1", attempt_id="a1"):
        identity = delivery_identity(_target(), _payload())

    assert identity is not None
    assert (identity.run_id, identity.node_run_id, identity.attempt_id) == ("r1", "n1", "a1")


def test_socket_import_is_unreachable_from_the_adapter_package() -> None:
    """A belt-and-braces runtime probe beside the AST test: the guard is real."""

    sources = {path.name: path.read_text() for path in sorted(_ADAPTER_DIR.glob("*.py"))}

    assert not [name for name, text in sources.items() if "socket.socket(" in text]
    assert not [name for name in sources if name == "smtp.py"]


def test_identity_defaults_when_metadata_is_absent() -> None:
    identity = DeliveryIdentity(
        delivery_id="d" * 12,
        run_id="",
        node_run_id="",
        attempt_id="",
        effect_scope="",
    )

    assert identity.delivery_id == "d" * 12
    assert identity.effect_scope == ""


# --- delivery scope: a channel's Binding is not a process-wide permit ----------


async def test_a_delivery_addressed_to_another_workspace_is_dropped_before_authorizing() -> None:
    """The Binding's own ids must not be what authorizes a send (P1, #2747).

    Re-resolving with the Binding's workspace made the store's scope check
    tautological: any delivery handed to this channel was "in scope" by
    construction, so one workspace's channel could mail another's invitation
    under that Binding's credential. The delivery now has to *name* the
    workspace it belongs to, and a mismatch is dropped before the ledger opens.
    """

    transport = RecordingTransport()
    effects, channel, _ = await _wired(transport, StaticResolver())
    target = DeliveryTarget(channel="email", address="sam.rex@example.org", config_ref="ws-2")
    payload = _payload(workspace_id="ws-2")

    result = await channel.send(target, payload)

    assert result.status == "dropped"
    assert result.attempts == 0
    assert "outside the channel Binding's workspace" in (result.error or "")
    assert transport.envelopes == []
    identity = delivery_identity(target, payload)
    assert identity is not None
    row = await effects.invocations.latest_effect(
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
    )
    assert row is None, "a scope refusal must not leave an effect row behind"


async def test_a_delivery_that_declares_no_workspace_is_dropped() -> None:
    """Fail closed: an unscoped delivery is not assumed to belong to the Binding."""

    transport = RecordingTransport()
    _, channel, _ = await _wired(transport, StaticResolver())
    metadata = {k: v for k, v in _payload().metadata.items() if k != "workspace_id"}
    payload = DeliveryPayload(text=INVITATION_BODY, metadata=metadata)

    result = await channel.send(
        DeliveryTarget(channel="email", address="sam.rex@example.org"), payload
    )

    assert result.status == "dropped"
    assert "outside the channel Binding's workspace" in (result.error or "")
    assert transport.envelopes == []


async def test_the_workspace_scope_may_come_from_the_payload_metadata() -> None:
    """``config_ref`` is one source of the scope; the composed payload is the other.

    ``compose_invitation_delivery`` sets both to the same workspace, and an
    out-of-band caller that only fills the payload metadata is still in scope --
    the check reads the delivery, it does not demand one particular field.
    """

    transport = RecordingTransport()
    _, channel, _ = await _wired(transport, StaticResolver())

    result = await channel.send(
        DeliveryTarget(channel="email", address="sam.rex@example.org"), _payload()
    )

    assert result.status == "sent", result.error
    assert len(transport.envelopes) == 1


# --- recipient privacy survives a provider's own error text --------------------


async def test_a_provider_error_that_quotes_the_mailbox_is_masked_in_the_result() -> None:
    """AC-3: a routine SMTP refusal must not carry the recipient downstream.

    ``SMTPRecipientsRefused`` renders as a dict keyed by the full address, so an
    error string built from it re-introduces exactly the mailbox the rest of the
    adapter is careful to mask -- into the receipt *and* the warning log.
    """

    transport = RecordingTransport(
        error=EffectNotApplied("smtp rejected the recipient: ['sam.rex@example.org']")
    )
    _, channel, _ = await _wired(transport, StaticResolver())

    result = await channel.send(_target(), _payload())

    assert result.status == "failed"
    assert "sam.rex@example.org" not in (result.error or "")
    assert "s***@example.org" in (result.error or "")


def test_redact_error_masks_every_address_an_error_quotes() -> None:
    text = redact_error(
        {"sam.rex@example.org": (550, b"unknown user"), "ab@relay.test": (452, b"mailbox full")}
    )

    assert "sam.rex@example.org" not in text
    assert "s***@example.org" in text
    assert "ab@relay.test" not in text
    assert "***@relay.test" in text, "a short local part is fully masked, as receipts do"
    assert "550" in text, "the classification an operator needs survives the masking"


# --- the shipped SMTP transport's own decisions (no relay, no socket) ----------


def _wire_message(message_id: str = "<abcdef1234567890@maistro.delivery>") -> EmailMessage:
    message = EmailMessage()
    message["Message-ID"] = message_id
    message.set_content("body")
    return message


def _envelope(*, security: str = "none", port: int = 587) -> SmtpEnvelope:
    return SmtpEnvelope(
        host="smtp.internal.example",
        port=port,
        security=security,
        username="relay-user",
        from_address="invites@example.com",
        recipient="sam.rex@example.org",
        message=_wire_message(),
        timeout_s=5.0,
        require_auth=False,
    )


class _FakeSocket:
    """A stand-in for ``smtplib.SMTP`` recording what the transport asked for."""

    def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.tls_context: object = None
        self.refusals: dict[str, tuple[int, bytes]] = {}
        self.quit_called = False

    def starttls(self, context: object = None) -> None:
        self.tls_context = context

    def send_message(self, message: object) -> dict[str, tuple[int, bytes]]:
        return self.refusals

    def quit(self) -> None:
        self.quit_called = True


def test_tls_mode_connects_through_the_implicit_tls_constructor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``security="tls"`` opens TLS from the first byte; it never STARTTLSes."""

    opened: list[_FakeSocket] = []

    def _fake_ssl(
        host: str, port: int, timeout: float | None = None, context: object = None
    ) -> _FakeSocket:
        conn = _FakeSocket(host, port, timeout)
        conn.tls_context = context
        opened.append(conn)
        return conn

    monkeypatch.setattr(email_provider.smtplib, "SMTP_SSL", _fake_ssl)

    conn = email_provider._connect(_envelope(security="tls", port=465))

    assert conn is opened[0]
    assert (conn.host, conn.port, conn.timeout) == ("smtp.internal.example", 465, 5.0)
    assert conn.tls_context is not None, "an implicit-TLS connection verifies the relay"


def test_starttls_mode_upgrades_a_plain_connection_and_none_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[_FakeSocket] = []

    def _fake_smtp(host: str, port: int, timeout: float | None = None) -> _FakeSocket:
        conn = _FakeSocket(host, port, timeout)
        opened.append(conn)
        return conn

    monkeypatch.setattr(email_provider.smtplib, "SMTP", _fake_smtp)

    upgraded = email_provider._connect(_envelope(security="starttls"))
    plaintext = email_provider._connect(_envelope(security="none"))

    assert upgraded.tls_context is not None
    assert plaintext.tls_context is None, "security='none' is the operator's explicit choice"
    assert [conn.port for conn in opened] == [587, 587]


def test_a_recipient_the_server_declines_is_a_proven_no_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``send_message`` *returning* refusals is still "nothing was delivered".

    A 5xx per recipient means the server examined and declined this envelope, so
    the effect provably did not happen and a later Attempt may retry it -- the
    opposite of the UNKNOWN a bare exception would record.
    """

    conn = _FakeSocket("smtp.internal.example", 587)
    conn.refusals = {"sam.rex@example.org": (550, b"5.1.1 unknown user")}
    monkeypatch.setattr(email_provider.smtplib, "SMTP", lambda *a, **k: conn)

    with pytest.raises(EffectNotApplied, match="rejected the recipient"):
        email_provider._smtp_deliver(_envelope(), "")

    assert conn.quit_called is True, "a refused send still closes the connection"


# --- provider unwrapping and the refusals ahead of any connection --------------


def _resolved_provider(
    *,
    transport: EmailTransport | None = None,
    link_resolver: InvitationLinkResolver | None = None,
    reply_to: str = "",
    require_auth: bool = False,
) -> EmailProvider:
    """A provider shaped the way ``resolve_email_provider`` shapes one."""

    return EmailProvider(
        host="smtp.internal.example",
        port=25,
        security="none",
        username="",
        from_address="invites@example.com",
        timeout_s=5.0,
        require_auth=require_auth,
        allow_insecure=True,
        recipient_domains=(),
        reply_to=reply_to,
        transport=transport,
        link_resolver=link_resolver,
    )


def _request(**overrides: str) -> EmailSendRequest:
    base = {
        "delivery_id": "abcdef1234567890",
        "recipient": "sam.rex@example.org",
        "subject": "A decision needs you",
        "body": "Plain body, no link.",
    }
    base.update(overrides)
    return EmailSendRequest(**base)


async def test_an_anonymous_relay_binding_sends_without_a_credential() -> None:
    """``require_auth=False`` is a real deployment, not a misconfiguration.

    The unwrapped provider is accepted exactly there, and the transport is handed
    an empty password rather than a pool lookup that could only fail.
    """

    transport = RecordingTransport()

    receipt = await execute_email_send(_resolved_provider(transport=transport), _request())

    assert len(transport.envelopes) == 1
    assert transport.passwords == [""]
    assert receipt["delivery_id"] == "abcdef1234567890"
    assert receipt["recipient_domain"] == "example.org"
    assert receipt["has_invitation"] is False


async def test_a_binding_that_requires_auth_never_connects_without_a_credential() -> None:
    transport = RecordingTransport()

    with pytest.raises(EffectNotApplied, match="no authorized credential"):
        await execute_email_send(
            _resolved_provider(transport=transport, require_auth=True), _request()
        )

    assert transport.envelopes == []


async def test_foreign_requests_and_providers_are_refused_by_the_adapter() -> None:
    """The adapter names what it was handed instead of sending something else."""

    transport = RecordingTransport()
    wrapped_foreign = CredentialBackedProvider(
        base=object(),  # type: ignore[arg-type]
        credential=CredentialRecord(key_id="smtp-1", provider="smtp", api_key="relay-secret"),
        workspace_id="ws-1",
        project_id="pr-1",
    )

    with pytest.raises(TypeError, match="foreign request"):
        await execute_email_send(_resolved_provider(transport=transport), object())
    with pytest.raises(TypeError, match="foreign provider"):
        await execute_email_send(object(), _request())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="foreign provider"):
        await execute_email_send(wrapped_foreign, _request())

    assert transport.envelopes == []


# --- rendering and link resolution: refuse, never degrade ----------------------


def test_a_plain_body_is_rendered_verbatim_with_no_threading_header() -> None:
    """No invitation and no interaction: nothing is substituted, nothing added."""

    message = render_message(_resolved_provider(), _request())

    assert message.get_body().get_content().strip() == "Plain body, no link."
    assert message["Message-ID"] == "<abcdef1234567890@maistro.delivery>"
    assert "In-Reply-To" not in message, "threading is claimed only for a real interaction"
    assert "Reply-To" not in message


def test_reply_to_is_the_bindings_address_not_the_payloads() -> None:
    message = render_message(_resolved_provider(reply_to="replies@example.com"), _request())

    assert message["Reply-To"] == "replies@example.com"


def test_an_invitation_with_no_resolver_is_refused_before_connecting() -> None:
    with pytest.raises(EffectNotApplied, match="no resolver is configured"):
        render_message(_resolved_provider(), _request(body=INVITATION_BODY, invitation_ref="inv-7"))


def test_a_resolver_that_returns_no_link_refuses_the_send() -> None:
    resolver = StaticResolver(link="")

    with pytest.raises(EffectNotApplied, match="returned no link"):
        render_message(
            _resolved_provider(link_resolver=resolver),
            _request(body=INVITATION_BODY, invitation_ref="inv-7"),
        )

    assert resolver.refs == ["inv-7"], "the resolver was asked, and its empty answer is a refusal"


async def test_a_comma_separated_domain_allowlist_comes_from_the_binding() -> None:
    """Operators write allowlists as one string; the Binding is still the authority."""

    provider = await resolve_email_provider(
        _binding(recipient_domains=" Partner.Example ,other.test , ")
    )

    assert isinstance(provider, EmailProvider)
    assert provider.recipient_domains == ("partner.example", "other.test")
