"""Contract tests for maistro.types.session."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, is_dataclass

import pytest

from maistro.types.session import SessionConfig, SessionMessage


def test_session_message_frozen_dataclass_contract() -> None:
    assert is_dataclass(SessionMessage)
    msg = SessionMessage(role="user", content="hello")
    assert msg.role == "user"
    assert msg.content == "hello"
    with pytest.raises(FrozenInstanceError):
        msg.role = "assistant"  # type: ignore[misc]


def test_session_config_defaults_and_immutability() -> None:
    assert is_dataclass(SessionConfig)
    cfg = SessionConfig()
    assert cfg.max_messages == 20
    assert cfg.ttl_seconds == 86400
    with pytest.raises(FrozenInstanceError):
        cfg.max_messages = 10  # type: ignore[misc]
