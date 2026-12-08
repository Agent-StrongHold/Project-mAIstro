"""A real SMTP conversation through the governed email path (#2707 AC-1, AC-2).

``smtplib`` is the shipped transport, and a claim about "real email delivery"
should not rest on a mock of the one component that has to be right. These cases
run the actual provider against an in-process loopback SMTP server: a genuine
socket, a genuine EHLO/MAIL/RCPT/DATA exchange, the genuine
``asyncio.to_thread`` boundary the transport uses, and the canonical Invocation
ledger underneath. The server never leaves 127.0.0.1, so no test needs a mail
relay, a credential, or the internet.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context
from maistro.capabilities.email import EMAIL_CAPABILITY
from maistro.capabilities.invocation import InvocationStatus
from maistro.credentials.router import CredentialRouter
from maistro.credentials.types import CredentialRecord
from maistro.delivery.email import EmailChannel
from maistro.delivery.types import DeliveryPayload, DeliveryTarget

RELAY_PASSWORD = "relay-" + "pw-42"
TOKEN = "invtok-" + "0kq9z7"
LINK = f"https://invite.maistro.example/i/{TOKEN}"
BODY = "Hi Sam,\n\nOpen {{invitation_link}} to review the request.\n\n-- mAIstro"


@dataclass
class LoopbackSmtp:
    """A minimal SMTP server that captures what it was handed.

    ``rcpt_code`` selects the delivery outcome: 250 accepts the recipient, 550
    refuses it -- which the provider must classify as a provable no-send rather
    than an unknown one, because nothing was queued.
    """

    rcpt_code: int = 250
    require_auth: bool = False
    messages: list[str] = field(default_factory=list)
    saw_auth: list[str] = field(default_factory=list)
    _server: asyncio.Server | None = None
    _task: asyncio.Task[None] | None = None

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        sockets = self._server.sockets or []
        return int(sockets[0].getsockname()[1])

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        if self._task is not None:
            self._task.cancel()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"220 loopback ESMTP maistro-test\r\n")
        await writer.drain()
        collecting = False
        lines: list[str] = []
        while True:
            raw = await reader.readline()
            if not raw:
                break
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if collecting:
                # While a message body is in flight, nothing is answered except
                # at the terminating dot -- replying to a body line would let the
                # client read a 250 for a message that was never captured.
                if line != ".":
                    lines.append(line)
                    continue
                self.messages.append("\r\n".join(lines))
                lines = []
                collecting = False
                writer.write(b"250 queued\r\n")
                await writer.drain()
                continue
            reply = await self._respond(line)
            if line.upper().startswith("DATA"):
                collecting = True
            if reply:
                writer.write(reply.encode())
                await writer.drain()
            if line.upper().startswith("QUIT"):
                break
        writer.close()

    async def _respond(self, line: str) -> str:
        upper = line.upper()
        if upper.startswith(("EHLO", "HELO")):
            # Only a continuation-prefixed capability line is real: an
            # un-prefixed "AUTH ..." line ends the EHLO reply and every later
            # capability would be dropped by smtplib.
            extra = "250-AUTH LOGIN\r\n" if self.require_auth else ""
            return f"250-loopback PIPELINING\r\n{extra}250 8BITMIME\r\n"
        if upper.startswith("AUTH"):
            self.saw_auth.append(line)
            return "334 " + base64.b64encode(b"Password:").decode() + "\r\n"
        if self.saw_auth and len(self.saw_auth) == 1 and not upper.startswith(("EHLO", "AUTH")):
            # The base64 password blob smtplib sends after the 334 challenge.
            self.saw_auth.append(line)
            return "235 authentication supported\r\n"
        if upper.startswith("MAIL FROM"):
            return "250 sender ok\r\n"
        if upper.startswith("RCPT TO"):
            if self.rcpt_code == 250:
                return "250 recipient ok\r\n"
            return f"{self.rcpt_code} 5.1.1 recipient refused\r\n"
        if upper.startswith("DATA"):
            return "354 send text, end with <CR><LF>.<CR><LF>\r\n"
        if upper.startswith("QUIT"):
            return "221 bye\r\n"
        return "250 ok\r\n"


async def _effects(server: LoopbackSmtp, port: int, *, allow_insecure: bool = True):
    router = CredentialRouter()
    router.add(
        workspace_id="ws-1",
        project_id="pr-1",
        record=CredentialRecord(key_id="smtp-live", provider="smtp", api_key=RELAY_PASSWORD),
    )
    binding = Binding(
        workspace_id="ws-1",
        project_id="pr-1",
        capability=EMAIL_CAPABILITY,
        config={
            "smtp_host": "127.0.0.1",
            "smtp_port": port,
            "security": "none",
            "allow_insecure": allow_insecure,
            "from_address": "invitations@maistro.example",
            "require_auth": server.require_auth,
            "timeout_s": 5,
            "link_resolver": "loopback",
        },
        credential_refs=("smtp-live",),
    )
    from maistro.capabilities.email import register_invitation_link_resolver

    class Resolver:
        def resolve_link(self, invitation_ref: str) -> str:
            return f"{LINK}&ref={invitation_ref}"

    register_invitation_link_resolver("loopback", Resolver())
    effects = new_effect_context(policy_evaluator=binding_scope_policy, credentials=router)
    await effects.bindings.put(binding)
    return effects, binding


def _call() -> tuple[DeliveryTarget, DeliveryPayload]:
    target = DeliveryTarget(channel="email", address="sam.rex@example.org", config_ref="ws-1")
    payload = DeliveryPayload(
        text=BODY,
        metadata={
            "interaction_id": "int-loop-1",
            "workspace_id": "ws-1",
            "subject": "Sam, a decision needs your review",
            "invitation_ref": "inv-loop-7",
            "recipient": "sam.rex@example.org",
        },
    )
    return target, payload


async def test_a_real_smtp_session_carries_the_invitation_link() -> None:
    server = LoopbackSmtp()
    port = await server.start()
    try:
        effects, binding = await _effects(server, port)
        channel = EmailChannel(effects=effects, binding=binding)

        result = await channel.send(*_call())

        assert result.status == "sent", result.error
        assert len(server.messages) == 1
        wire = server.messages[0]
        assert TOKEN in wire  # the recipient actually receives the link
        assert "To: sam.rex@example.org" in wire
        assert "Subject: Sam, a decision needs your review" in wire
        assert "Auto-Submitted: auto-generated" in wire
        assert result.provider_message_id in wire
        # ...and the durable ledger holds the placeholder, never the token.
        identity = _identity()
        invocation = await effects.invocations.latest_effect(
            binding=binding,
            run_id=identity.run_id,
            node_run_id=identity.node_run_id,
            effect_key=identity.delivery_id,
            effect_scope=identity.effect_scope,
        )
        assert invocation is not None
        assert TOKEN not in invocation.model_dump_json()
        assert RELAY_PASSWORD not in invocation.model_dump_json()
    finally:
        await server.stop()


def _identity():
    """The stable identity these cases drive, derived exactly as the channel does."""

    from maistro.delivery.governed import delivery_identity

    identity = delivery_identity(*_call())
    assert identity is not None
    return identity


async def test_recipient_rejection_is_a_provable_no_effect_and_stays_retryable() -> None:
    """AC-2 + the retry rule: a 5xx at RCPT means nothing was queued."""

    server = LoopbackSmtp(rcpt_code=550)
    port = await server.start()
    try:
        effects, binding = await _effects(server, port)
        channel = EmailChannel(effects=effects, binding=binding)

        result = await channel.send(*_call())

        assert result.status == "failed"
        assert server.messages == []
        identity = _identity()
        receipt = await channel.ledger.receipt(
            delivery_id=identity.delivery_id,
            run_id=identity.run_id,
            node_run_id=identity.node_run_id,
            effect_scope=identity.effect_scope,
            recipient="sam.rex@example.org",
        )
        assert receipt.status == "retryable"
        assert receipt.needs_attention is True
        assert receipt.recipient_mask == "s***@example.org"
        invocation = await effects.invocations.latest_effect(
            binding=binding,
            run_id=identity.run_id,
            node_run_id=identity.node_run_id,
            effect_key=identity.delivery_id,
            effect_scope=identity.effect_scope,
        )
        assert invocation is not None
        assert invocation.status is InvocationStatus.FAILED
    finally:
        await server.stop()


async def test_authenticated_relay_uses_the_routed_credential_and_records_never_it() -> None:
    server = LoopbackSmtp(require_auth=True)
    port = await server.start()
    try:
        effects, binding = await _effects(server, port)
        channel = EmailChannel(effects=effects, binding=binding)

        result = await channel.send(*_call())

        assert result.status == "sent", result.error
        assert len(server.messages) == 1
        assert any("AUTH" in line.upper() for line in server.saw_auth)
        identity = _identity()
        row = await effects.invocations.latest_effect(
            binding=binding,
            run_id=identity.run_id,
            node_run_id=identity.node_run_id,
            effect_key=identity.delivery_id,
            effect_scope=identity.effect_scope,
        )
        assert row is not None, "a real send must leave a durable effect record"
        assert RELAY_PASSWORD not in row.model_dump_json()
    finally:
        await server.stop()


async def test_tls_is_required_by_default_and_plaintext_needs_an_explicit_flag() -> None:
    server = LoopbackSmtp()
    port = await server.start()
    try:
        # A relay configured for plaintext without the explicit flag never gets
        # a connection: the refusal is at provider resolution, before egress.
        effects, binding = await _effects(server, port, allow_insecure=False)

        channel = EmailChannel(effects=effects, binding=binding)
        result = await channel.send(*_call())

        assert result.status == "dropped"
        assert server.messages == []
    finally:
        await server.stop()


@pytest.mark.parametrize("code", [550, 551, 553])
async def test_envelope_refusals_never_queue_a_message(code: int) -> None:
    server = LoopbackSmtp(rcpt_code=code)
    port = await server.start()
    try:
        effects, binding = await _effects(server, port)
        channel = EmailChannel(effects=effects, binding=binding)

        result = await channel.send(*_call())

        assert result.status == "failed"
        assert server.messages == []
    finally:
        await server.stop()
