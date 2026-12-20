"""Contract tests for maistro.delivery.protocols."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from maistro.delivery.protocols import Channel, ChannelHealth
from maistro.delivery.types import DeliveryPayload, DeliveryResult, DeliveryTarget


class _DummyChannel:
    name = "dummy"

    async def send(self, target: DeliveryTarget, payload: DeliveryPayload) -> DeliveryResult:
        return DeliveryResult(
            target=target,
            status="sent",
            provider_message_id="msg-1",
            error=None,
            attempts=1,
        )

    async def health(self) -> ChannelHealth:
        return ChannelHealth(healthy=True)


def test_channel_health_frozen_and_protocol_runtime_checkable() -> None:
    health = ChannelHealth(healthy=True)
    assert health.healthy is True
    assert health.detail == ""
    with pytest.raises(FrozenInstanceError):
        health.healthy = False  # type: ignore[misc]

    assert isinstance(_DummyChannel(), Channel)
    assert not isinstance(object(), Channel)
