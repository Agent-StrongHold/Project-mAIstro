"""Durable delivery: no duplicate logical invitation across restart, race or replay (#2707 AC-6).

The claim under test is the one the issue closes on: a process that dies with an
invitation half-delivered must not send a second one when it comes back. These
cases run against a real SQLite file (the same ``capability_invocations`` ledger
the Container selects on a durable backend), and re-open it from a *new* effect
context -- a new connection, a new service graph, a new transport object -- so the
only thing the second "process" has in common with the first is the durable record.

The transport counters are the point of each case: a status could be replayed
from a cache, but ``calls == 1`` says one email left the process for one logical
invitation, however many times it was driven.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path

import aiosqlite
import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    CapabilityEffectContext,
    binding_scope_policy,
    new_effect_context,
    new_sqlite_effect_context,
)
from maistro.capabilities.email import (
    EMAIL_CAPABILITY,
    register_email_transport,
    register_invitation_link_resolver,
)
from maistro.capabilities.invocation import EffectNotApplied, InvocationStatus
from maistro.capabilities.providers.email import SmtpEnvelope
from maistro.credentials.router import CredentialRouter
from maistro.credentials.types import CredentialRecord
from maistro.delivery.email import EmailChannel
from maistro.delivery.governed import delivery_identity
from maistro.delivery.receipts import DeliveryLedger, redact_error
from maistro.delivery.types import DeliveryPayload, DeliveryTarget

LINK = "https://invite.maistro.example/i/" + "deadbeefcafe"
BODY = "Open {{invitation_link}} to answer."
BINDING_ID = "binding-email-durable"


class CountingTransport:
    """Counts deliveries; the restart cases assert on that count, not a status."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls = 0
        self.envelopes: list[SmtpEnvelope] = []
        self.error = error

    async def deliver(self, envelope: SmtpEnvelope, password: str) -> str:
        # ``calls`` counts times the relay was dialed -- that is what a duplicate
        # invitation would have to show -- while ``envelopes`` keeps only the
        # messages that actually went out.
        del password
        self.calls += 1
        if self.error is not None:
            raise self.error
        self.envelopes.append(envelope)
        return str(envelope.message["Message-ID"])


class StaticResolver:
    def resolve_link(self, invitation_ref: str) -> str:
        del invitation_ref
        return LINK


def _credentials() -> CredentialRouter:
    router = CredentialRouter()
    router.add(
        workspace_id="ws-1",
        project_id="pr-1",
        record=CredentialRecord(key_id="smtp-1", provider="smtp", api_key="pw"),
    )
    return router


async def _open_process(
    db: Path, transport: CountingTransport, live: list[aiosqlite.Connection]
) -> EmailChannel:
    """Bring up one "process" over ``db`` and return its governed email channel.

    A deployment that already registered its Binding reads it back instead of
    re-putting it: a Binding identity is immutable, and re-putting a changed copy
    is exactly the error the canonical store is supposed to raise.
    """

    register_email_transport("counting", transport)
    register_invitation_link_resolver("static", StaticResolver())
    conn = await aiosqlite.connect(db)
    live.append(conn)
    effects = await new_sqlite_effect_context(
        conn,
        credentials=_credentials(),
        policy_evaluator=binding_scope_policy,
    )
    existing = await effects.bindings.get(BINDING_ID)
    if existing is not None:
        return EmailChannel(effects=effects, binding=existing)
    binding = Binding(
        binding_id=BINDING_ID,
        workspace_id="ws-1",
        project_id="pr-1",
        capability=EMAIL_CAPABILITY,
        node_id="communication.delivery",
        config={
            "smtp_host": "relay.example",
            "from_address": "invites@example.com",
            "transport": "counting",
            "link_resolver": "static",
        },
        credential_refs=("smtp-1",),
    )
    await effects.bindings.put(binding)
    return EmailChannel(effects=effects, binding=binding)


@pytest.fixture()
async def process(tmp_path: Path) -> AsyncIterator[Callable[[CountingTransport], Coroutine]]:
    """Spawn a "process" per call; close every connection it opened afterwards."""

    live: list[aiosqlite.Connection] = []

    async def spawn(transport: CountingTransport) -> EmailChannel:
        return await _open_process(tmp_path / "effects.db", transport, live)

    yield spawn

    for conn in live:
        await conn.close()


def _call(node_run_id: str = "node-1") -> tuple[DeliveryTarget, DeliveryPayload]:
    target = DeliveryTarget(channel="email", address="sam.rex@example.org", config_ref="ws-1")
    payload = DeliveryPayload(
        text=BODY,
        metadata={
            "interaction_id": "int-durable-1",
            "workspace_id": "ws-1",
            "subject": "An answer is needed",
            "invitation_ref": "inv-1",
            "recipient": "sam.rex@example.org",
            "run_id": "run-1",
            "node_run_id": node_run_id,
            "attempt_id": f"attempt-{node_run_id}",
        },
    )
    return target, payload


def _identity():
    identity = delivery_identity(*_call())
    assert identity is not None
    return identity


async def test_restart_redrives_the_invitation_without_sending_it_twice(process) -> None:
    first = CountingTransport()
    channel = await process(first)
    sent = await channel.send(*_call())
    assert sent.status == "sent"
    assert first.calls == 1
    message_id = str(first.envelopes[0].message["Message-ID"])

    # A new process, a new transport object, the same durable ledger.
    second = CountingTransport()
    restarted = await process(second)
    replay = await restarted.send(*_call())

    assert replay.status == "sent"
    assert second.calls == 0, "a completed delivery must not reach the relay again"
    assert replay.provider_message_id == message_id

    identity = _identity()
    receipt = await restarted.ledger.receipt(
        delivery_id=identity.delivery_id,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_scope=identity.effect_scope,
        recipient="sam.rex@example.org",
    )
    assert receipt.status == "sent"
    assert receipt.settled is True
    assert receipt.needs_attention is False
    assert receipt.recipient_mask == "s***@example.org"


async def test_a_new_noderun_of_the_same_interaction_does_not_invite_again(process) -> None:
    """Recovery under a different NodeRun is the same logical effect.

    Physical identity changes on every Attempt; the invitation's does not. Without
    a stable logical scope, a recovered Graph node would silently send a second
    copy of one invitation.
    """

    transport = CountingTransport()
    channel = await process(transport)

    assert (await channel.send(*_call("node-1"))).status == "sent"
    assert (await channel.send(*_call("node-2"))).status == "sent"
    assert transport.calls == 1


async def test_two_workers_racing_one_invitation_send_it_once(process) -> None:
    """The durable claim, not a process-local lock, decides the winner.

    Two workers -- two connections, two transport objects, one ledger -- drive the
    same interaction at the same moment. Exactly one may reach a relay. Which one
    wins is not the contract; that only one sends is.
    """

    first, second = CountingTransport(), CountingTransport()
    worker_a = await process(first)
    worker_b = await process(second)

    results = await asyncio.gather(
        worker_a.send(*_call("node-1")),
        worker_b.send(*_call("node-2")),
    )

    statuses = [result.status for result in results]
    assert first.calls + second.calls == 1, (first.calls, second.calls)
    assert "sent" in statuses
    assert "dropped" in statuses or statuses.count("sent") == 2


async def test_an_unknown_outcome_survives_restart_and_refuses_a_second_send(
    process,
) -> None:
    """AC-6's hard half: after a crash mid-DATA, the next process does not resend."""

    lost = CountingTransport(error=RuntimeError("connection lost after DATA"))
    channel = await process(lost)
    identity = _identity()

    first = await channel.send(*_call())
    assert first.status == "failed"
    row = await channel.effects.invocations.latest_effect(
        binding=channel.binding,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_key=identity.delivery_id,
        effect_scope=identity.effect_scope,
    )
    assert row is not None
    assert row.status is InvocationStatus.UNKNOWN

    healthy = CountingTransport()
    restarted = await process(healthy)
    retry = await restarted.send(*_call())

    assert healthy.calls == 0, "an outcome that cannot be proven absent must not be repeated"
    assert retry.status == "dropped"
    assert "unsafe to repeat" in (retry.error or "")

    receipt = await restarted.ledger.receipt(
        delivery_id=identity.delivery_id,
        run_id=identity.run_id,
        node_run_id=identity.node_run_id,
        effect_scope=identity.effect_scope,
        recipient="sam.rex@example.org",
    )
    assert receipt.status == "ambiguous"
    assert receipt.needs_attention is True


async def test_a_provable_no_send_is_redriven_after_restart_exactly_once(process) -> None:
    """The mirror case: nothing left the process, so recovery must actually retry.

    A restart that refused everything would be idempotent and useless; the
    FAILED/UNKNOWN split is what makes both acceptance clauses true at once.
    """

    down = CountingTransport(error=EffectNotApplied("relay unreachable"))
    channel = await process(down)

    assert (await channel.send(*_call())).status == "failed"
    assert down.calls == 1

    up = CountingTransport()
    restarted = await process(up)

    assert (await restarted.send(*_call())).status == "sent"
    assert up.calls == 1


async def test_receipt_reads_none_for_a_delivery_that_was_never_staged(process) -> None:
    channel = await process(CountingTransport())

    receipt = await channel.ledger.receipt(
        delivery_id="0" * 40,
        run_id="run-1",
        node_run_id="node-1",
        effect_scope="int-never",
    )

    assert receipt.status == "none"
    assert receipt.needs_attention is False
    assert receipt.provider_message_id == ""


def test_ledger_refuses_a_binding_that_is_not_a_communication_effect() -> None:
    effects: CapabilityEffectContext = new_effect_context(policy_evaluator=binding_scope_policy)
    foreign = Binding(workspace_id="ws-1", project_id="pr-1", capability="jira.search")

    with pytest.raises(ValueError, match="communication"):
        DeliveryLedger(effects, binding=foreign, channel="email")


def test_redact_error_scrubs_and_bounds_an_operator_visible_failure() -> None:
    raw = "smtp auth failed password=hunter2hunter2hunter2 " + "x" * 900

    redacted = redact_error(raw)

    assert len(redacted) <= 400
    assert "hunter2" not in redacted
    assert "\n" not in redacted


def test_redact_error_folds_whitespace_and_accepts_empties() -> None:
    assert redact_error(None) == ""
    assert redact_error("  a\n b\tc ") == "a b c"
