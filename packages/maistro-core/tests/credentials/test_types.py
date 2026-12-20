"""Direct unit tests for maistro.credentials.types defaults and wait_seconds math."""

from __future__ import annotations

import pytest

from maistro.credentials import types as cred_types
from maistro.credentials.types import (
    CredentialRecord,
    PoolExhaustedError,
    PoolStats,
    SelectionStrategy,
)


def test_credential_types_defaults_and_wait_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = CredentialRecord(key_id="k1", provider="openai", api_key="sk-test")
    assert rec.priority == 0

    err = PoolExhaustedError(message="empty")
    assert err.total_keys == 0
    assert err.blocked_keys == 0
    assert err.cooling_down_keys == 0
    assert err.wait_seconds == 0.0

    monkeypatch.setattr(cred_types.time, "monotonic", lambda: 100.0)
    # Past cooldown -> clamped to exact 0.0 (not 1.0 or -1.0)
    assert PoolExhaustedError(message="past", soonest_available_at=95.0).wait_seconds == 0.0
    # Sub-second future -> 0.5 (not clamped up to 1.0)
    assert PoolExhaustedError(
        message="soon", soonest_available_at=100.5
    ).wait_seconds == pytest.approx(0.5)
    # 210.0 - 100.0 == 110.0 != 210.0 % 100.0 (10.0)
    assert PoolExhaustedError(
        message="later", soonest_available_at=210.0
    ).wait_seconds == pytest.approx(110.0)

    stats = PoolStats(provider="openai", strategy=SelectionStrategy.FILL_FIRST)
    assert stats.total_keys == 0
    assert stats.available_keys == 0
    assert stats.blocked_keys == 0
    assert stats.cooling_down_keys == 0
    assert stats.total_use_count == 0
    assert stats.total_error_count == 0
