"""Window-aware advisory hourly quota pacing (SPEC-121626-52fd @AC-14).

Computes advisory hourly budget, burn ratio, variance, and shadow-pressure
multipliers across provider quota windows while enforcing the strict
``UNKNOWN != 0%`` honesty invariant: stale or missing telemetry produces
``QuotaPaceStatus.UNKNOWN`` with ``used=None`` and ``eligible_for_dispatch=False``
rather than fabricating zero usage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from maistro.router.scarcity import SHADOW_PRESSURE_CAP, SHADOW_PRESSURE_FLOOR


class QuotaPaceStatus(StrEnum):
    """Lifecycle and burn-rate state for one provider quota window."""

    OK = "ok"
    HOT = "hot"
    EXHAUSTED = "exhausted"
    EXPIRED = "expired"
    NOT_STARTED = "not_started"
    UNLIMITED = "unlimited"
    ZERO_ELAPSED = "zero_elapsed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class QuotaPaceSnapshot:
    """Advisory quota pacing projection ready for routing and Workshop SSE."""

    provider: str
    window: str
    unit: str
    source: str
    status: QuotaPaceStatus
    remaining: float | None
    cap: float | None
    used: float | None
    hours_left: float | None
    per_hour_budget: float | None
    burn_ratio: float | None
    variance_pct: float | None
    pressure_multiplier: float | None
    advisory_only: bool = True
    eligible_for_dispatch: bool = False

    def to_stream_event(self) -> dict[str, Any]:
        """Serialize into a canonical ``quota.pace`` Workshop stream payload."""
        return {
            "event": "quota.pace",
            "provider": self.provider,
            "window": self.window,
            "unit": self.unit,
            "source": self.source,
            "status": self.status.value,
            "remaining": self.remaining,
            "cap": self.cap,
            "used": self.used,
            "hours_left": self.hours_left,
            "per_hour_budget": self.per_hour_budget,
            "burn_ratio": self.burn_ratio,
            "variance_pct": self.variance_pct,
            "pressure_multiplier": self.pressure_multiplier,
            "advisory_only": self.advisory_only,
            "eligible_for_dispatch": self.eligible_for_dispatch,
        }


def _is_valid_non_negative(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def _is_tz_aware(dt: object) -> bool:
    return isinstance(dt, datetime) and dt.tzinfo is not None and dt.utcoffset() is not None


def _unknown_snapshot(
    *,
    provider: str,
    window: str,
    unit: str,
    source: str,
    advisory_only: bool,
) -> QuotaPaceSnapshot:
    return QuotaPaceSnapshot(
        provider=provider,
        window=window,
        unit=unit,
        source=source,
        status=QuotaPaceStatus.UNKNOWN,
        remaining=None,
        cap=None,
        used=None,
        hours_left=None,
        per_hour_budget=None,
        burn_ratio=None,
        variance_pct=None,
        pressure_multiplier=None,
        advisory_only=advisory_only,
        eligible_for_dispatch=False,
    )


def _is_optional_non_negative(value: float | None) -> bool:
    return value is None or _is_valid_non_negative(value)


def _reconcile_usage_numbers(
    cap_f: float,
    used: float | None,
    remaining: float | None,
) -> tuple[float, float, float] | None:
    if used is not None and remaining is not None:
        used_f = float(used)
        rem_f = float(remaining)
        tolerance = max(1e-6, cap_f * 1e-4)
        if abs((used_f + rem_f) - cap_f) > tolerance:
            return None
        return cap_f, used_f, rem_f

    if used is not None:
        used_f = float(used)
        return cap_f, used_f, max(0.0, cap_f - used_f)

    assert remaining is not None
    rem_f = float(remaining)
    return cap_f, max(0.0, cap_f - rem_f), rem_f


def _resolve_usage_numbers(
    *,
    cap: float | None,
    used: float | None,
    remaining: float | None,
) -> tuple[float, float, float] | None:
    if cap is None or not _is_valid_non_negative(cap):
        return None
    if used is None and remaining is None:
        return None
    if not (_is_optional_non_negative(used) and _is_optional_non_negative(remaining)):
        return None
    return _reconcile_usage_numbers(float(cap), used, remaining)


def _clamp_pressure(window_left_fraction: float, quota_left_fraction: float) -> float:
    raw = window_left_fraction / quota_left_fraction
    return min(SHADOW_PRESSURE_CAP, max(SHADOW_PRESSURE_FLOOR, raw))


def _resolve_window_bounds(
    window_start: datetime | None,
    window_end: datetime | None,
    now: datetime | None,
) -> tuple[datetime, datetime, datetime, float] | None:
    if not _is_tz_aware(window_start) or not _is_tz_aware(window_end):
        return None
    assert window_start is not None and window_end is not None
    effective_now = now if now is not None else datetime.now(UTC)
    if not _is_tz_aware(effective_now):
        return None
    total_s = (window_end - window_start).total_seconds()
    if total_s <= 0.0:
        return None
    return window_start, window_end, effective_now, total_s


def _compute_active_window_snapshot(
    *,
    provider: str,
    window: str,
    unit: str,
    source: str,
    cap_f: float,
    used_f: float,
    rem_f: float,
    elapsed_s: float,
    remaining_s: float,
    total_s: float,
    hot_burn_threshold: float,
    advisory_only: bool,
) -> QuotaPaceSnapshot:
    hours_left = remaining_s / 3600.0
    if cap_f == 0.0 or rem_f <= 0.0:
        return QuotaPaceSnapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            status=QuotaPaceStatus.EXHAUSTED,
            remaining=0.0,
            cap=cap_f,
            used=used_f,
            hours_left=hours_left,
            per_hour_budget=0.0,
            burn_ratio=None,
            variance_pct=None,
            pressure_multiplier=None,
            advisory_only=advisory_only,
            eligible_for_dispatch=False,
        )

    window_left_fraction = remaining_s / total_s
    quota_left_fraction = min(1.0, rem_f / cap_f)
    per_hour_budget = rem_f / hours_left
    pressure = _clamp_pressure(window_left_fraction, quota_left_fraction)

    if elapsed_s <= 0.0:
        return QuotaPaceSnapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            status=QuotaPaceStatus.ZERO_ELAPSED,
            remaining=rem_f,
            cap=cap_f,
            used=used_f,
            hours_left=hours_left,
            per_hour_budget=per_hour_budget,
            burn_ratio=0.0,
            variance_pct=0.0,
            pressure_multiplier=pressure,
            advisory_only=advisory_only,
            eligible_for_dispatch=True,
        )

    elapsed_fraction = elapsed_s / total_s
    used_fraction = used_f / cap_f
    burn_ratio = used_fraction / elapsed_fraction
    variance_pct = (burn_ratio - 1.0) * 100.0
    status = QuotaPaceStatus.HOT if burn_ratio >= hot_burn_threshold else QuotaPaceStatus.OK
    return QuotaPaceSnapshot(
        provider=provider,
        window=window,
        unit=unit,
        source=source,
        status=status,
        remaining=rem_f,
        cap=cap_f,
        used=used_f,
        hours_left=hours_left,
        per_hour_budget=per_hour_budget,
        burn_ratio=burn_ratio,
        variance_pct=variance_pct,
        pressure_multiplier=pressure,
        advisory_only=advisory_only,
        eligible_for_dispatch=True,
    )


def _validate_pace_params(provider: str, window: str, hot_burn_threshold: float) -> None:
    if not provider.strip() or not window.strip():
        raise ValueError("provider and window must be non-empty strings")
    if (
        isinstance(hot_burn_threshold, bool)
        or not math.isfinite(hot_burn_threshold)
        or hot_burn_threshold <= 0.0
    ):
        raise ValueError("hot_burn_threshold must be a positive finite number")


def _unlimited_snapshot(
    *,
    provider: str,
    window: str,
    unit: str,
    source: str,
    used: float | None,
    advisory_only: bool,
) -> QuotaPaceSnapshot:
    used_opt = float(used) if (used is not None and _is_valid_non_negative(used)) else None
    return QuotaPaceSnapshot(
        provider=provider,
        window=window,
        unit=unit,
        source=source,
        status=QuotaPaceStatus.UNLIMITED,
        remaining=None,
        cap=None,
        used=used_opt,
        hours_left=None,
        per_hour_budget=None,
        burn_ratio=None,
        variance_pct=None,
        pressure_multiplier=SHADOW_PRESSURE_FLOOR,
        advisory_only=advisory_only,
        eligible_for_dispatch=True,
    )


def _out_of_window_snapshot(
    *,
    provider: str,
    window: str,
    unit: str,
    source: str,
    cap_f: float,
    used_f: float,
    rem_f: float,
    w_start: datetime,
    w_end: datetime,
    effective_now: datetime,
    total_s: float,
    advisory_only: bool,
) -> QuotaPaceSnapshot | None:
    if effective_now < w_start:
        return QuotaPaceSnapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            status=QuotaPaceStatus.NOT_STARTED,
            remaining=rem_f,
            cap=cap_f,
            used=used_f,
            hours_left=total_s / 3600.0,
            per_hour_budget=None,
            burn_ratio=None,
            variance_pct=None,
            pressure_multiplier=None,
            advisory_only=advisory_only,
            eligible_for_dispatch=False,
        )
    if effective_now >= w_end:
        return QuotaPaceSnapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            status=QuotaPaceStatus.EXPIRED,
            remaining=rem_f,
            cap=cap_f,
            used=used_f,
            hours_left=0.0,
            per_hour_budget=0.0,
            burn_ratio=None,
            variance_pct=None,
            pressure_multiplier=None,
            advisory_only=advisory_only,
            eligible_for_dispatch=False,
        )
    return None


def compute_quota_pace(
    *,
    provider: str,
    window: str,
    unit: str = "tokens",
    source: str = "telemetry",
    cap: float | None = None,
    used: float | None = None,
    remaining: float | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    now: datetime | None = None,
    stale: bool = False,
    unlimited: bool = False,
    hot_burn_threshold: float = 1.25,
    advisory_only: bool = True,
) -> QuotaPaceSnapshot:
    """Compute advisory hourly quota pacing with strict ``UNKNOWN != 0%`` honesty."""
    _validate_pace_params(provider, window, hot_burn_threshold)

    if stale:
        return _unknown_snapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            advisory_only=advisory_only,
        )

    if unlimited:
        return _unlimited_snapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            used=used,
            advisory_only=advisory_only,
        )

    usage = _resolve_usage_numbers(cap=cap, used=used, remaining=remaining)
    bounds = _resolve_window_bounds(window_start, window_end, now)
    if usage is None or bounds is None:
        return _unknown_snapshot(
            provider=provider,
            window=window,
            unit=unit,
            source=source,
            advisory_only=advisory_only,
        )

    cap_f, used_f, rem_f = usage
    w_start, w_end, effective_now, total_s = bounds
    out_of_window = _out_of_window_snapshot(
        provider=provider,
        window=window,
        unit=unit,
        source=source,
        cap_f=cap_f,
        used_f=used_f,
        rem_f=rem_f,
        w_start=w_start,
        w_end=w_end,
        effective_now=effective_now,
        total_s=total_s,
        advisory_only=advisory_only,
    )
    if out_of_window is not None:
        return out_of_window

    return _compute_active_window_snapshot(
        provider=provider,
        window=window,
        unit=unit,
        source=source,
        cap_f=cap_f,
        used_f=used_f,
        rem_f=rem_f,
        elapsed_s=(effective_now - w_start).total_seconds(),
        remaining_s=(w_end - effective_now).total_seconds(),
        total_s=total_s,
        hot_burn_threshold=hot_burn_threshold,
        advisory_only=advisory_only,
    )


__all__ = [
    "QuotaPaceSnapshot",
    "QuotaPaceStatus",
    "compute_quota_pace",
]
