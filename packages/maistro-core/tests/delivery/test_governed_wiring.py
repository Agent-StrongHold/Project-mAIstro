"""Wiring: the governed channels a real Container actually registers (#2707).

The adapter layer only counts as a production path if the process entry point
builds it, and the retrying gateway only counts if a channel's own verdict survives
it. These cases drive both: ``create_container`` with an operator-declared email
Binding, then a delivery through ``maistro.delivery.dispatch`` -- the same call an
external-interaction node will make -- and read the result back out of the
Container's own effect ledger.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.email import (
    EMAIL_CAPABILITY,
    register_email_transport,
    register_invitation_link_resolver,
)
from maistro.capabilities.providers.email import SmtpEnvelope
from maistro.container import create_container
from maistro.credentials.router import CredentialRouter
from maistro.credentials.types import CredentialRecord
from maistro.delivery import ChannelRegistry
from maistro.delivery.dispatch import dispatch
from maistro.delivery.email import EmailChannel
from maistro.delivery.protocols import ChannelHealth
from maistro.delivery.types import DeliveryPayload, DeliveryTarget
from maistro.delivery.wiring import (
    get_process_delivery_registry,
    register_governed_channels,
    wire_process_delivery_gateway,
)
from maistro.types.config import AgentConfig

LINK = "https://invite.maistro.example/i/" + "abc123"


class CapturingTransport:
    """The relay this deployment configured: it records instead of connecting."""

    def __init__(self) -> None:
        self.envelopes: list[SmtpEnvelope] = []

    async def deliver(self, envelope: SmtpEnvelope, password: str) -> str:
        if password != "pool-secret":
            raise AssertionError("the routed credential must reach the transport")
        self.envelopes.append(envelope)
        return str(envelope.message["Message-ID"])


class Resolver:
    def resolve_link(self, invitation_ref: str) -> str:
        return f"{LINK}?ref={invitation_ref}"


def _email_binding(*, workspace_id: str = "ws-1") -> Binding:
    return Binding(
        binding_id=f"email-{workspace_id}",
        workspace_id=workspace_id,
        project_id="pr-1",
        capability=EMAIL_CAPABILITY,
        node_id="communication.delivery",
        config={
            "smtp_host": "relay.example",
            "from_address": "invitations@example.com",
            "transport": "capturing",
            "link_resolver": "app",
        },
        credential_refs=("smtp-1",),
    )


def _credentials(workspace_id: str = "ws-1") -> CredentialRouter:
    router = CredentialRouter()
    router.add(
        workspace_id=workspace_id,
        project_id="pr-1",
        record=CredentialRecord(key_id="smtp-1", provider="smtp", api_key="pool-secret"),
    )
    return router


@pytest.fixture(autouse=True)
def _isolate_process_registry() -> Iterator[None]:
    import maistro.delivery.wiring as wiring

    wiring._process_registry = None
    yield
    wiring._process_registry = None


def test_only_bindings_that_authorize_a_channel_register_one() -> None:
    from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context

    effects = new_effect_context(policy_evaluator=binding_scope_policy)
    transport = CapturingTransport()
    register_email_transport("capturing", transport)
    register_invitation_link_resolver("app", Resolver())
    registry = ChannelRegistry()

    names = register_governed_channels(
        effects,
        [
            _email_binding(),
            Binding(workspace_id="ws-1", project_id="pr-1", capability="jira.search"),
        ],
        registry=registry,
    )

    assert names == ["email"]
    assert registry.list_channels() == ["email"]
    assert isinstance(registry.get("email"), EmailChannel)


def test_an_unregistered_email_channel_leaves_the_log_default_only() -> None:
    """No email Binding means no email channel -- and no implicit relay."""

    from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context

    effects = new_effect_context(policy_evaluator=binding_scope_policy)
    registry = wire_process_delivery_gateway()

    register_governed_channels(effects, [], registry=registry)

    assert registry.list_channels() == ["log"]
    with pytest.raises(KeyError):
        registry.get("email")


async def test_container_registers_the_channel_and_the_send_lands_in_its_ledger() -> None:
    transport = CapturingTransport()
    register_email_transport("capturing", transport)
    register_invitation_link_resolver("app", Resolver())
    binding = _email_binding()

    container = await create_container(
        AgentConfig(router_api_key="k", workspace_id="ws-1"),
        capability_bindings=[binding],
        capability_credentials=_credentials(),
    )
    try:
        registry = get_process_delivery_registry()
        assert "email" in registry.list_channels()
        assert isinstance(registry.get("email"), EmailChannel)

        result = await dispatch(
            registry,
            DeliveryTarget(channel="email", address="sam.rex@example.org", config_ref="ws-1"),
            DeliveryPayload(
                text="Open {{invitation_link}} to answer.",
                metadata={
                    "interaction_id": "int-container-1",
                    "workspace_id": "ws-1",
                    "subject": "An answer is needed",
                    "invitation_ref": "inv-1",
                    "recipient": "sam.rex@example.org",
                    "run_id": "run-1",
                    "node_run_id": "node-1",
                    "attempt_id": "attempt-1",
                },
            ),
        )

        assert result.status == "sent", result.error
        assert len(transport.envelopes) == 1
        assert LINK in transport.envelopes[0].message.get_body().get_content()

        channel = registry.get("email")
        assert isinstance(channel, EmailChannel)
        identity = channel.binding
        assert identity.binding_id == binding.binding_id
        invocation = await container.capability_effects.invocations.latest_effect(
            binding=binding,
            run_id="run-1",
            node_run_id="node-1",
            effect_key=_delivery_id(),
            effect_scope="int-container-1",
        )
        assert invocation is not None
        assert invocation.result is not None
        assert invocation.result["delivery_id"] == _delivery_id()
    finally:
        await container.aclose()


def _delivery_id() -> str:
    from maistro.delivery.governed import delivery_identity

    target = DeliveryTarget(channel="email", address="sam.rex@example.org", config_ref="ws-1")
    payload = DeliveryPayload(
        text="Open {{invitation_link}} to answer.",
        metadata={
            "interaction_id": "int-container-1",
            "workspace_id": "ws-1",
            "subject": "An answer is needed",
            "invitation_ref": "inv-1",
            "recipient": "sam.rex@example.org",
            "run_id": "run-1",
            "node_run_id": "node-1",
            "attempt_id": "attempt-1",
        },
    )
    identity = delivery_identity(target, payload)
    assert identity is not None
    return identity.delivery_id


# --- dispatch honors the channel's own verdict ---------------------------------


class _VerdictChannel:
    """A channel that reports instead of raising, which is how governed channels do."""

    name = "verdict"

    def __init__(self, *, status: str) -> None:
        self.status = status
        self.calls = 0

    async def send(self, target: DeliveryTarget, payload: DeliveryPayload) -> object:
        from maistro.delivery.types import DeliveryResult

        self.calls += 1
        return DeliveryResult(
            target=target,
            status=self.status,  # type: ignore[arg-type]
            provider_message_id="pm-1" if self.status == "sent" else None,
            error=None if self.status == "sent" else f"channel said {self.status}",
            attempts=1,
        )

    async def health(self) -> ChannelHealth:
        return ChannelHealth(healthy=True)


def _registry_with(channel: object) -> ChannelRegistry:
    registry = ChannelRegistry()
    registry.register(channel)  # type: ignore[arg-type]
    return registry


async def test_a_dropped_verdict_does_not_burn_the_retry_budget() -> None:
    channel = _VerdictChannel(status="dropped")

    result = await dispatch(
        _registry_with(channel),
        DeliveryTarget(channel="verdict", address="a"),
        DeliveryPayload(text="t", metadata={"task_id": "x"}),
        max_attempts=3,
    )

    assert result.status == "dropped"
    assert channel.calls == 1, "a structural refusal must not be retried three times"


async def test_a_failed_verdict_is_retried_then_reported_with_its_reason() -> None:
    channel = _VerdictChannel(status="failed")

    result = await dispatch(
        _registry_with(channel),
        DeliveryTarget(channel="verdict", address="a"),
        DeliveryPayload(text="t", metadata={"task_id": "y"}),
        max_attempts=2,
    )

    assert result.status == "failed"
    assert channel.calls == 2
    assert "channel said failed" in (result.error or "")


async def test_a_failing_channel_trips_the_breaker_and_stops_retrying() -> None:
    """The breaker stays the authority it already was for exception channels.

    A channel that *reports* failure (rather than raising) used to be invisible to
    it -- the delivery looked like a success. Now the same open-breaker drop
    applies, so a dead relay stops being dialed max_attempts times per payload.
    """

    from maistro.agents.circuit_breaker import CircuitBreaker

    channel = _VerdictChannel(status="failed")
    breaker = CircuitBreaker(name="relay", failure_threshold=1, recovery_timeout=60.0)
    registry = _registry_with(channel)
    target = DeliveryTarget(channel="verdict", address="a")
    payload = DeliveryPayload(text="t", metadata={"task_id": "breaker-1"})

    first = await dispatch(registry, target, payload, breaker=breaker, max_attempts=2)
    second = await dispatch(registry, target, payload, breaker=breaker, max_attempts=2)

    assert first.status == "failed"
    assert channel.calls == 2
    assert second.status == "dropped"
    assert channel.calls == 2, "an open breaker must not dial the relay again"


async def test_a_sent_verdict_reports_the_channel_message_id() -> None:
    channel = _VerdictChannel(status="sent")

    result = await dispatch(
        _registry_with(channel),
        DeliveryTarget(channel="verdict", address="a"),
        DeliveryPayload(text="t", metadata={"task_id": "z"}),
    )

    assert result.status == "sent"
    assert result.provider_message_id == "pm-1"
    assert result.attempts == 1
