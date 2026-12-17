"""Behavioral tests for Slice 2E advisory window-aware quota pacing (UNKNOWN != 0%)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from maistro.quota.pacing import QuotaPaceStatus, compute_quota_pace

_START = datetime(2026, 12, 16, 0, 0, 0, tzinfo=UTC)
_END = datetime(2026, 12, 17, 0, 0, 0, tzinfo=UTC)  # 24h window


class TestQuotaPacingHonesty:
    @pytest.mark.ac("SPEC-121626-52fd/AC-14")
    def test_stale_or_missing_telemetry_is_unknown_never_zero(self) -> None:
        stale_snap = compute_quota_pace(
            provider="openrouter",
            window="daily",
            cap=1_000_000,
            used=100_000,
            window_start=_START,
            window_end=_END,
            now=_START + timedelta(hours=6),
            stale=True,
        )
        assert stale_snap.status is QuotaPaceStatus.UNKNOWN
        assert stale_snap.used is None
        assert stale_snap.remaining is None
        assert stale_snap.eligible_for_dispatch is False
        assert stale_snap.advisory_only is True

        # Missing both used and remaining -> UNKNOWN, used=None (never 0!)
        missing_snap = compute_quota_pace(
            provider="openrouter",
            window="daily",
            cap=1_000_000,
            window_start=_START,
            window_end=_END,
            now=_START + timedelta(hours=6),
        )
        assert missing_snap.status is QuotaPaceStatus.UNKNOWN
        assert missing_snap.used is None
        assert missing_snap.eligible_for_dispatch is False

        # Missing cap, contradictory used+remaining, NaN/negative, or invalid/naive window -> UNKNOWN
        for kwargs in (
            {"cap": None, "used": 100},
            {"cap": 100, "used": 60, "remaining": 60},
            {"cap": 100, "used": math.nan},
            {"cap": 100, "remaining": -5},
            {"cap": 100, "used": 10, "window_start": None, "window_end": _END},
            {"cap": 100, "used": 10, "window_start": _END, "window_end": _START},
            {
                "cap": 100,
                "used": 10,
                "window_start": datetime(2026, 12, 16, 0, 0),
                "window_end": datetime(2026, 12, 17, 0, 0),
            },
            {
                "cap": 100,
                "used": 10,
                "window_start": _START,
                "window_end": _END,
                "now": datetime(2026, 12, 16, 6, 0),
            },
        ):
            base = {
                "provider": "prov",
                "window": "daily",
                "window_start": _START,
                "window_end": _END,
                "now": _START + timedelta(hours=6),
            }
            base.update(kwargs)
            snap = compute_quota_pace(**base)  # type: ignore[arg-type]
            assert snap.status is QuotaPaceStatus.UNKNOWN
            assert snap.used is None
            assert snap.eligible_for_dispatch is False

    def test_ok_hot_exhausted_expired_not_started_zero_elapsed_and_unlimited(self) -> None:
        # OK: 6h elapsed (25% of 24h), 20% used -> burn_ratio = 0.8 -> OK
        ok_snap = compute_quota_pace(
            provider="mistral",
            window="daily",
            cap=1000.0,
            used=200.0,
            window_start=_START,
            window_end=_END,
            now=_START + timedelta(hours=6),
        )
        assert ok_snap.status is QuotaPaceStatus.OK
        assert ok_snap.remaining == pytest.approx(800.0)
        assert ok_snap.hours_left == pytest.approx(18.0)
        assert ok_snap.per_hour_budget == pytest.approx(800.0 / 18.0)
        assert ok_snap.burn_ratio == pytest.approx(0.8)
        assert ok_snap.variance_pct == pytest.approx(-20.0)
        assert ok_snap.pressure_multiplier == pytest.approx(0.75 / 0.8)
        assert ok_snap.eligible_for_dispatch is True
        event = ok_snap.to_stream_event()
        assert event["event"] == "quota.pace"
        assert event["status"] == "ok"

        # HOT: 6h elapsed (25%), 50% used (supplied via remaining) -> burn_ratio = 2.0 -> HOT
        hot_snap = compute_quota_pace(
            provider="mistral",
            window="daily",
            cap=1000.0,
            remaining=500.0,
            window_start=_START,
            window_end=_END,
            now=_START + timedelta(hours=6),
        )
        assert hot_snap.status is QuotaPaceStatus.HOT
        assert hot_snap.used == pytest.approx(500.0)
        assert hot_snap.burn_ratio == pytest.approx(2.0)
        assert hot_snap.variance_pct == pytest.approx(100.0)
        assert hot_snap.pressure_multiplier == pytest.approx(0.75 / 0.5)
        assert hot_snap.eligible_for_dispatch is True

        # EXHAUSTED
        exhausted = compute_quota_pace(
            provider="mistral",
            window="daily",
            cap=1000.0,
            used=1000.0,
            remaining=0.0,
            window_start=_START,
            window_end=_END,
            now=_START + timedelta(hours=6),
        )
        assert exhausted.status is QuotaPaceStatus.EXHAUSTED
        assert exhausted.eligible_for_dispatch is False
        assert exhausted.per_hour_budget == 0.0

        # EXPIRED
        expired = compute_quota_pace(
            provider="mistral",
            window="daily",
            cap=1000.0,
            used=200.0,
            window_start=_START,
            window_end=_END,
            now=_END,
        )
        assert expired.status is QuotaPaceStatus.EXPIRED
        assert expired.eligible_for_dispatch is False
        assert expired.hours_left == 0.0

        # NOT_STARTED
        not_started = compute_quota_pace(
            provider="mistral",
            window="daily",
            cap=1000.0,
            used=0.0,
            window_start=_START,
            window_end=_END,
            now=_START - timedelta(minutes=10),
        )
        assert not_started.status is QuotaPaceStatus.NOT_STARTED
        assert not_started.eligible_for_dispatch is False

        # ZERO_ELAPSED
        zero_elapsed = compute_quota_pace(
            provider="mistral",
            window="daily",
            cap=1000.0,
            used=0.0,
            window_start=_START,
            window_end=_END,
            now=_START,
        )
        assert zero_elapsed.status is QuotaPaceStatus.ZERO_ELAPSED
        assert zero_elapsed.eligible_for_dispatch is True
        assert zero_elapsed.burn_ratio == 0.0

        # UNLIMITED
        unlimited = compute_quota_pace(
            provider="local-vllm",
            window="none",
            unlimited=True,
            used=42.0,
        )
        assert unlimited.status is QuotaPaceStatus.UNLIMITED
        assert unlimited.eligible_for_dispatch is True
        assert unlimited.used == 42.0
        assert unlimited.pressure_multiplier == 0.25

    def test_rejects_invalid_provider_window_or_threshold(self) -> None:
        with pytest.raises(ValueError, match="provider"):
            compute_quota_pace(provider=" ", window="daily")
        with pytest.raises(ValueError, match="hot_burn_threshold"):
            compute_quota_pace(provider="p", window="daily", hot_burn_threshold=0.0)
        with pytest.raises(ValueError, match="hot_burn_threshold"):
            compute_quota_pace(provider="p", window="daily", hot_burn_threshold=True)  # type: ignore[arg-type]
