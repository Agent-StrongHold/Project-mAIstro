"""Coverage for maistro.security.strikes.InMemoryStrikeTracker (was 0%)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

import maistro.security.strikes as strikes_mod
from maistro.security.strikes import (
    DISABLED,
    ELEVATED,
    LOCKED,
    NORMAL,
    InMemoryStrikeTracker,
    StrikeRecord,
)


async def test_get_unknown_user_returns_none() -> None:
    tracker = InMemoryStrikeTracker()
    assert await tracker.get("nobody") is None


async def test_first_violation_elevates_scrutiny_without_locking() -> None:
    tracker = InMemoryStrikeTracker()
    record = await tracker.record_violation(user_id="u1", flags=("pii",), boundary="user_input")

    assert record.strike_count == 1
    assert record.scrutiny_level == ELEVATED
    assert record.disabled is False
    assert record.is_locked is False
    assert len(record.violations) == 1
    assert record.violations[0].flags == ("pii",)
    assert record.violations[0].boundary == "user_input"


async def test_second_violation_locks_account_for_8_hours() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("a",))
    record = await tracker.record_violation(user_id="u1", flags=("b",))

    assert record.strike_count == 2
    assert record.scrutiny_level == LOCKED
    assert record.is_locked is True
    assert record.locked_until is not None
    delta = record.locked_until - datetime.now(UTC)
    assert timedelta(hours=7, minutes=58) < delta <= timedelta(hours=8)


async def test_third_violation_disables_account_permanently() -> None:
    tracker = InMemoryStrikeTracker()
    for _ in range(3):
        record = await tracker.record_violation(user_id="u1", flags=("x",))

    assert record.strike_count == 3
    assert record.scrutiny_level == DISABLED
    assert record.disabled is True
    assert record.is_locked is True


async def test_disabled_account_remains_locked_even_without_locked_until() -> None:
    tracker = InMemoryStrikeTracker()
    for _ in range(3):
        await tracker.record_violation(user_id="u1", flags=("x",))
    record = await tracker.get("u1")
    assert record is not None
    record.locked_until = None
    assert record.is_locked is True  # disabled overrides lack of lockout timestamp


async def test_lockout_expires_after_window() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("a",))
    record = await tracker.record_violation(user_id="u1", flags=("b",))
    assert record.is_locked is True

    record.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    assert record.is_locked is False


async def test_submit_appeal_fails_for_unknown_user() -> None:
    tracker = InMemoryStrikeTracker()
    assert await tracker.submit_appeal("ghost", "please reinstate me") is False


async def test_submit_appeal_fails_for_user_with_zero_strikes() -> None:
    # A record with strike_count 0 never exists fresh out of record_violation,
    # so reach that state via remove_strikes instead.
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="clean", flags=("x",))
    await tracker.remove_strikes("clean")
    assert await tracker.submit_appeal("clean", "text") is False


async def test_submit_appeal_succeeds_and_records_text() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("a",))

    ok = await tracker.submit_appeal("u1", "it was a false positive")
    assert ok is True

    record = await tracker.get("u1")
    assert record is not None
    assert record.last_appeal == "it was a false positive"
    assert record.last_appeal_at is not None


async def test_remove_strikes_unknown_user_returns_none() -> None:
    tracker = InMemoryStrikeTracker()
    assert await tracker.remove_strikes("ghost") is None


async def test_remove_strikes_full_reset_clears_disabled_and_lock() -> None:
    tracker = InMemoryStrikeTracker()
    for _ in range(3):
        await tracker.record_violation(user_id="u1", flags=("x",))

    record = await tracker.remove_strikes("u1")
    assert record is not None
    assert record.strike_count == 0
    assert record.scrutiny_level == NORMAL
    assert record.disabled is False
    assert record.locked_until is None


async def test_remove_strikes_partial_count_recalculates_level() -> None:
    tracker = InMemoryStrikeTracker()
    for _ in range(3):
        await tracker.record_violation(user_id="u1", flags=("x",))

    record = await tracker.remove_strikes("u1", count=1)
    assert record is not None
    assert record.strike_count == 2
    assert record.scrutiny_level == LOCKED
    # _recalculate_level's count==2 branch never clears `disabled` -- dropping from
    # 3 strikes to 2 leaves the account disabled until `enable()` is called explicitly.
    assert record.disabled is True


async def test_remove_strikes_never_goes_negative() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("x",))
    record = await tracker.remove_strikes("u1", count=99)
    assert record is not None
    assert record.strike_count == 0


async def test_unlock_unknown_user_returns_none() -> None:
    tracker = InMemoryStrikeTracker()
    assert await tracker.unlock("ghost") is None


async def test_unlock_clears_lock_but_keeps_elevated_if_strikes_remain() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("a",))
    await tracker.record_violation(user_id="u1", flags=("b",))

    record = await tracker.unlock("u1")
    assert record is not None
    assert record.locked_until is None
    assert record.scrutiny_level == ELEVATED
    assert record.is_locked is False


async def test_unlock_does_not_clear_disabled_state() -> None:
    tracker = InMemoryStrikeTracker()
    for _ in range(3):
        await tracker.record_violation(user_id="u1", flags=("x",))

    record = await tracker.unlock("u1")
    assert record is not None
    assert record.disabled is True
    assert record.is_locked is True  # unlock() doesn't touch `disabled`; enable() does


async def test_enable_unknown_user_returns_none() -> None:
    tracker = InMemoryStrikeTracker()
    assert await tracker.enable("ghost") is None


async def test_enable_clears_disabled_and_lock() -> None:
    tracker = InMemoryStrikeTracker()
    for _ in range(3):
        await tracker.record_violation(user_id="u1", flags=("x",))

    record = await tracker.enable("u1")
    assert record is not None
    assert record.disabled is False
    assert record.locked_until is None
    assert record.scrutiny_level == ELEVATED
    assert record.is_locked is False


async def test_to_dict_serializes_all_fields() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("a", "b"), detail="bad input")
    record = await tracker.get("u1")
    assert record is not None

    d = record.to_dict()
    assert d["user_id"] == "u1"
    assert d["strike_count"] == 1
    assert d["scrutiny_level"] == ELEVATED
    assert d["disabled"] is False
    assert d["is_locked"] is False
    assert d["violation_count"] == 1
    assert d["last_violation_at"] is not None
    assert d["locked_until"] is None


async def test_violations_accumulate_across_multiple_records() -> None:
    tracker = InMemoryStrikeTracker()
    await tracker.record_violation(user_id="u1", flags=("a",), detail="first")
    await tracker.record_violation(user_id="u1", flags=("b",), detail="second")

    record = await tracker.get("u1")
    assert record is not None
    assert len(record.violations) == 2
    assert [v.detail for v in record.violations] == ["first", "second"]


async def test_strikes_mutation_hardening_boundaries_logging_and_recalculation(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tracker = InMemoryStrikeTracker()

    # record_violation requires keyword-only arguments.
    with pytest.raises(TypeError):
        await tracker.record_violation("u1", ("x",))  # type: ignore[misc]

    # Exact lockout boundary: datetime.now(UTC) == locked_until is NOT locked.
    fixed_now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now

    monkeypatch.setattr(strikes_mod, "datetime", _FrozenDateTime)
    boundary_record = StrikeRecord(user_id="b", locked_until=fixed_now)
    assert boundary_record.is_locked is False

    # 4th violation (strike_count > 3) still sets DISABLED & disabled=True.
    for _ in range(3):
        await tracker.record_violation(user_id="u4", flags=("x",))
    rec4 = await tracker.get("u4")
    assert rec4 is not None
    rec4.disabled = False
    rec4.scrutiny_level = NORMAL
    rec4 = await tracker.record_violation(user_id="u4", flags=("y",))
    assert rec4.strike_count == 4
    assert rec4.scrutiny_level == DISABLED
    assert rec4.disabled is True

    # Negative pre-increment strike_count reaching 0 stays NORMAL (kills == 1 -> <= 1).
    rec_zero = StrikeRecord(user_id="uz", strike_count=-1, scrutiny_level=NORMAL)
    tracker._records["uz"] = rec_zero
    await tracker.record_violation(user_id="uz", flags=("z",))
    assert rec_zero.strike_count == 0
    assert rec_zero.scrutiny_level == NORMAL

    # Appeal log truncates at exactly 100 chars (kills [:99] and [:101]).
    long_appeal = "a" * 99 + "B" + "C" + "d" * 19
    with caplog.at_level(logging.INFO, logger="maistro.strikes"):
        assert await tracker.submit_appeal("u4", long_appeal) is True
    assert ("a" * 99 + "B") in caplog.text
    assert "BC" not in caplog.text

    # unlock() and enable() exact >= 1 boundary: count 0 -> NORMAL, count 1 -> ELEVATED.
    for fn_name in ("unlock", "enable"):
        t = InMemoryStrikeTracker()
        t._records["c0"] = StrikeRecord(
            user_id="c0",
            strike_count=0,
            scrutiny_level=LOCKED,
            disabled=(fn_name == "enable"),
        )
        t._records["c1"] = StrikeRecord(
            user_id="c1",
            strike_count=1,
            scrutiny_level=LOCKED,
            disabled=(fn_name == "enable"),
        )
        r0 = await getattr(t, fn_name)("c0")
        r1 = await getattr(t, fn_name)("c1")
        assert r0 is not None and r0.scrutiny_level == NORMAL
        assert r1 is not None and r1.scrutiny_level == ELEVATED

    # _recalculate_level via remove_strikes across 4->3, 5->4, and 3->1 transitions.
    t2 = InMemoryStrikeTracker()
    t2._records["r4"] = StrikeRecord(
        user_id="r4", strike_count=4, scrutiny_level=NORMAL, disabled=False
    )
    r3 = await t2.remove_strikes("r4", count=1)
    assert r3 is not None and r3.strike_count == 3
    assert r3.scrutiny_level == DISABLED and r3.disabled is True

    t2._records["r5"] = StrikeRecord(
        user_id="r5", strike_count=5, scrutiny_level=NORMAL, disabled=False
    )
    r4 = await t2.remove_strikes("r5", count=1)
    assert r4 is not None and r4.strike_count == 4
    assert r4.scrutiny_level == DISABLED and r4.disabled is True

    t2._records["r3"] = StrikeRecord(
        user_id="r3",
        strike_count=3,
        scrutiny_level=DISABLED,
        disabled=True,
        locked_until=fixed_now + timedelta(hours=1),
    )
    r1 = await t2.remove_strikes("r3", count=2)
    assert r1 is not None and r1.strike_count == 1
    assert r1.scrutiny_level == ELEVATED
    assert r1.disabled is False
    assert r1.locked_until is None
