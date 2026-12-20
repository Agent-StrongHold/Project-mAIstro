"""Contract tests for maistro.delivery.types."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from maistro.delivery.types import DeliveryPayload, DeliveryResult, DeliveryTarget


def test_delivery_dataclasses_are_frozen() -> None:
    target = DeliveryTarget(channel="email", address="a@example.com")
    assert target.config_ref is None
    with pytest.raises(FrozenInstanceError):
        target.channel = "slack"  # type: ignore[misc]

    payload = DeliveryPayload(text="hi")
    assert payload.metadata == {}
    with pytest.raises(FrozenInstanceError):
        payload.text = "bye"  # type: ignore[misc]

    result = DeliveryResult(
        target=target,
        status="sent",
        provider_message_id="m1",
        error=None,
        attempts=1,
    )
    with pytest.raises(FrozenInstanceError):
        result.attempts = 2  # type: ignore[misc]
