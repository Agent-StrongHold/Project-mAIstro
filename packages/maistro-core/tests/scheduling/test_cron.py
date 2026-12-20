"""POSIX cron: correctness against a brute-force oracle, plus DST rules.

`next_fire` advances a whole month/day/hour when a coarse field cannot match,
which is what makes it fast — and what could make it skip a fire. The oracle
property scans minute by minute and asserts the two agree, so the fast walk
is verified rather than merely reviewed.
"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.scheduling import cron as cron_mod
from maistro.scheduling.cron import (
    _GAP_HORIZON_DAYS,
    _GAP_MAX_FIRES,
    _MAX_SEARCH_STEPS,
    _PARSE_CACHE_SIZE,
    CronExpression,
    CronParseError,
    _exists_in_zone,
    _parse_field,
    _parse_int,
    _parse_term,
    _zone,
    minimum_gap,
    parse_cron,
)

NY = ZoneInfo("America/New_York")


def _brute_force_next(expression: str, after: datetime, *, limit_minutes: int) -> datetime | None:
    """Naive oracle: the first minute strictly after `after` that matches."""
    parsed = parse_cron(expression)
    cursor = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(limit_minutes):
        if parsed.matches(cursor):
            return cursor
        cursor += timedelta(minutes=1)
    return None


_MINUTES = st.sampled_from(["*", "0", "30", "*/15", "0,30", "5-10", "0-59/20"])
_HOURS = st.sampled_from(["*", "0", "9", "*/6", "9-17", "0,12"])
_DOM = st.sampled_from(["*", "1", "15", "1,15", "*/10", "28-31"])
_MONTHS = st.sampled_from(["*", "1", "2", "*/3", "JAN", "1,6,12"])
_DOW = st.sampled_from(["*", "0", "1", "5", "MON", "1-5", "0,6", "7"])


@st.composite
def _cron(draw: st.DrawFn) -> str:
    return " ".join((draw(_MINUTES), draw(_HOURS), draw(_DOM), draw(_MONTHS), draw(_DOW)))


@settings(max_examples=200, deadline=None)
@given(
    expression=_cron(),
    offset_minutes=st.integers(min_value=0, max_value=370 * 24 * 60),
)
def test_next_fire_agrees_with_brute_force_scan(expression: str, offset_minutes: int) -> None:
    """The fast advance never skips a fire the minute-by-minute scan finds."""
    start = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=offset_minutes)
    # Two years of minutes covers every generated expression, Feb-29 included.
    expected = _brute_force_next(expression, start, limit_minutes=2 * 366 * 24 * 60)
    assert expected is not None, "oracle found no fire; widen the scan window"
    actual = parse_cron(expression).next_fire(start)
    assert actual.replace(tzinfo=None) == expected.replace(tzinfo=None)


@settings(max_examples=100, deadline=None)
@given(expression=_cron(), offset_minutes=st.integers(min_value=0, max_value=100_000))
def test_next_fire_is_strictly_after_and_matches(expression: str, offset_minutes: int) -> None:
    start = datetime(2026, 3, 1, tzinfo=UTC) + timedelta(minutes=offset_minutes)
    parsed = parse_cron(expression)
    fire = parsed.next_fire(start)
    assert fire > start
    assert parsed.matches(fire)


# --- the two bugs this module exists to kill --------------------------------


def test_day_of_week_zero_is_sunday_not_monday() -> None:
    """The shipped matcher indexed DOW by date.weekday() (Monday=0), so every
    `0`-means-Sunday expression fired a day late."""
    fire = parse_cron("0 9 * * 0").next_fire(datetime(2026, 8, 19, tzinfo=UTC))
    assert fire.strftime("%A") == "Sunday"
    assert fire == datetime(2026, 8, 23, 9, 0, tzinfo=UTC)


def test_day_of_week_seven_is_also_sunday() -> None:
    assert parse_cron("0 9 * * 7").next_fire(datetime(2026, 8, 19, tzinfo=UTC)) == parse_cron(
        "0 9 * * 0"
    ).next_fire(datetime(2026, 8, 19, tzinfo=UTC))


def test_restricted_dom_and_dow_are_ored_not_anded() -> None:
    """POSIX: `0 0 1 * 1` is "the 1st, OR any Monday". The shipped matcher
    ANDed them, turning ~5 fires a month into one every seven months."""
    parsed = parse_cron("0 0 1 * 1")
    assert parsed.matches(datetime(2026, 9, 1, 0, 0))  # a Tuesday, but the 1st
    assert parsed.matches(datetime(2026, 9, 7, 0, 0))  # a Monday, not the 1st
    assert not parsed.matches(datetime(2026, 9, 8, 0, 0))  # neither

    fires = []
    cursor = datetime(2026, 8, 31, 12, tzinfo=UTC)
    for _ in range(6):
        cursor = parsed.next_fire(cursor)
        fires.append(cursor)
    # Five distinct September days (the 1st plus four Mondays), not one.
    assert len({f.day for f in fires if f.month == 9}) >= 5


def test_unrestricted_day_field_does_not_gate_the_other() -> None:
    assert parse_cron("0 0 * * 1").matches(datetime(2026, 9, 7, 0, 0))
    assert not parse_cron("0 0 * * 1").matches(datetime(2026, 9, 8, 0, 0))
    assert parse_cron("0 0 15 * *").matches(datetime(2026, 9, 15, 0, 0))


# --- names, steps, ranges ---------------------------------------------------


def test_named_month_and_day_fields() -> None:
    assert (
        parse_cron("0 9 * * MON").next_fire(datetime(2026, 8, 19, tzinfo=UTC)).strftime("%A")
        == "Monday"
    )
    assert parse_cron("0 0 1 jan *").next_fire(datetime(2026, 6, 1, tzinfo=UTC)) == datetime(
        2027, 1, 1, 0, 0, tzinfo=UTC
    )


def test_leap_day_expression_converges() -> None:
    """`0 0 29 2 *` is the pathological case for a minute-stepping search."""
    assert parse_cron("0 0 29 2 *").next_fire(datetime(2026, 3, 1, tzinfo=UTC)) == datetime(
        2028, 2, 29, 0, 0, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "expression",
    [
        "* * * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "0 0 0 * *",
        "0 0 * 13 *",
        "10-5 * * * *",
        "*/0 * * * *",
        "0 0 * * FUNDAY",
        "",
    ],
)
def test_invalid_expressions_are_rejected(expression: str) -> None:
    with pytest.raises(CronParseError):
        parse_cron(expression)


def test_unknown_timezone_is_rejected() -> None:
    with pytest.raises(CronParseError):
        parse_cron("0 9 * * *").next_fire(
            datetime(2026, 8, 19, tzinfo=UTC), timezone="Mars/Olympus"
        )


# --- DST ---------------------------------------------------------------------


def test_wall_time_is_stable_across_a_dst_transition() -> None:
    """07:00 local stays 07:00 local — the whole point of storing a timezone."""
    # 2026-03-08 02:00 is the US spring-forward; straddle it.
    before = parse_cron("0 7 * * *").next_fire(
        datetime(2026, 3, 6, 12, tzinfo=NY), timezone="America/New_York"
    )
    after = parse_cron("0 7 * * *").next_fire(
        datetime(2026, 3, 8, 12, tzinfo=NY), timezone="America/New_York"
    )
    assert before.hour == 7 and after.hour == 7
    # ...even though the UTC offset moved under it.
    assert before.utcoffset() != after.utcoffset()


def test_nonexistent_wall_time_in_the_spring_forward_gap_is_skipped() -> None:
    """02:30 does not exist on the US spring-forward day; the schedule fires at
    its next valid occurrence rather than at a time nobody asked for."""
    fire = parse_cron("30 2 * * *").next_fire(
        datetime(2026, 3, 7, 12, tzinfo=NY), timezone="America/New_York"
    )
    assert fire.date() == datetime(2026, 3, 9).date()
    assert (fire.hour, fire.minute) == (2, 30)


def test_ambiguous_wall_time_in_the_fall_back_fires_once() -> None:
    """01:30 happens twice on the fall-back day; only the first fires."""
    first = parse_cron("30 1 * * *").next_fire(
        datetime(2026, 10, 31, 12, tzinfo=NY), timezone="America/New_York"
    )
    assert (first.month, first.day, first.hour, first.minute) == (11, 1, 1, 30)
    following = parse_cron("30 1 * * *").next_fire(first, timezone="America/New_York")
    assert (following.month, following.day) == (11, 2)


def test_naive_after_is_read_as_wall_time_in_the_zone() -> None:
    fire = parse_cron("0 9 * * *").next_fire(
        datetime(2026, 8, 19, 8, 0), timezone="America/New_York"
    )
    assert (fire.hour, fire.tzinfo) == (9, NY)


# --- the parse cache (#1200) -------------------------------------------------


def test_a_parse_is_memoized_so_catchup_walking_does_not_reparse() -> None:
    """Catch-up enumeration reads the expression once per occurrence; the
    audit behind #1200 measured 50,000 reparses of the same expression at
    ~0.64s of synchronous event-loop work in one evaluation. One immutable
    compiled value per expression string is what closes that."""
    first = parse_cron("*/5 * * * *")
    second = parse_cron("*/5 * * * *")
    assert first is second
    # Distinct expressions are distinct values; the cache is keyed on the
    # whole string, not a normalized prefix.
    assert parse_cron("*/6 * * * *") is not first


def test_an_unparsable_expression_is_not_cached() -> None:
    """`lru_cache` cannot memoize exceptions, so probing invalid expressions
    costs a reparse but no memory — and cannot poison the cache for the valid
    expression a caller corrects the input to."""
    for _ in range(2):
        with pytest.raises(CronParseError):
            parse_cron("*/5 * * *")
    assert parse_cron("*/5 * * * *").next_fire(datetime(2026, 8, 21, tzinfo=UTC)) == datetime(
        2026, 8, 21, 0, 5, tzinfo=UTC
    )


class TestCronMutationContracts:
    """Mutation-contract tests covering every constant, bound, operator, and minimum_gap edge."""

    def test_constants_signatures_cache_and_frozen_dataclasses(self) -> None:
        assert _PARSE_CACHE_SIZE == 1024
        assert _MAX_SEARCH_STEPS == 100_000
        assert _GAP_HORIZON_DAYS == 4 * 366
        assert _GAP_MAX_FIRES == 512
        assert _zone.cache_info().maxsize == 256
        assert _zone("UTC") is _zone("UTC")

        assert (
            inspect.signature(_parse_int).parameters["low"].kind is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(_parse_term).parameters["low"].kind is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(_parse_field).parameters["low"].kind is inspect.Parameter.KEYWORD_ONLY
        )
        assert inspect.signature(CronExpression.next_fire).parameters["timezone"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )
        assert inspect.signature(minimum_gap).parameters["timezone"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )

        expr = parse_cron("0 9 * * *")
        with pytest.raises(FrozenInstanceError):
            expr.source = "x"  # type: ignore[misc]
        with pytest.raises(FrozenInstanceError):
            expr.minute.restricted = False  # type: ignore[misc]

    def test_field_bounds_ranges_steps_and_weekday_mapping(self) -> None:
        # Exact field bounds: hour 0..23 (kills low=-1, high=22), dom 1..31 (kills high=32),
        # month 1..12 (kills low=0), dow 0..7 (kills low=-1, high=8)
        assert 23 in parse_cron("0 23 * * *").hour.values
        with pytest.raises(CronParseError):
            parse_cron("0 -1 * * *")
        with pytest.raises(CronParseError):
            parse_cron("0 0 32 * *")
        with pytest.raises(CronParseError):
            parse_cron("0 0 * 0 *")
        with pytest.raises(CronParseError):
            parse_cron("0 0 * * -1")
        with pytest.raises(CronParseError):
            parse_cron("0 0 * * 8")

        # Term "< '*'" must NOT match wildcard (kills L119 term <= "*")
        with pytest.raises(CronParseError):
            parse_cron("! * * * *")

        # Step == 1 valid (kills L116 step < 2 and step <= 1); step == 0 invalid
        assert parse_cron("*/1 * * * *").minute.values == frozenset(range(60))
        with pytest.raises(CronParseError):
            parse_cron("*/0 * * * *")

        # Inclusive upper bounds for *, a-b, and a/s (kills high+2, high+0, bit-op & sub/mul mutants)
        # Note: use even high/end too so high|1 != high+1 and high^1 != high+1!
        assert _parse_term("*", low=0, high=4, field="f", names={}) == {0, 1, 2, 3, 4}
        assert _parse_term("*/2", low=0, high=4, field="f", names={}) == {0, 2, 4}
        assert _parse_term("2-4", low=0, high=6, field="f", names={}) == {2, 3, 4}
        assert _parse_term("2-4/2", low=0, high=6, field="f", names={}) == {2, 4}
        assert _parse_term("5-5", low=0, high=6, field="f", names={}) == {
            5
        }  # kills L125 start == end / >= / is
        with pytest.raises(CronParseError):
            _parse_term("5-3", low=0, high=6, field="f", names={})
        # a/s with step=2 (kills step > 2, step < 1, high+2, high+0, bitwise/arith on high+1)
        assert _parse_term("1/2", low=0, high=4, field="f", names={}) == {1, 3}
        assert _parse_term("2/2", low=0, high=4, field="f", names={}) == {2, 4}
        assert _parse_term("2/1", low=0, high=4, field="f", names={}) == {2}

        # Weekday mapping across all 7 days (kills L163 (weekday() ^ 1) % 7; e.g. Tue weekday=1 -> dow=2 vs 0)
        # 2026-08-16 is Sunday (dow=0) .. 2026-08-22 is Saturday (dow=6)
        for offset in range(7):
            day = datetime(2026, 8, 16 + offset, 9, 0, tzinfo=UTC)
            assert parse_cron(f"0 9 * * {offset}").matches(day)
            assert not parse_cron(f"0 9 * * {(offset + 1) % 7}").matches(day)

    def test_naive_after_dst_gap_single_minute_and_exists_in_zone(self) -> None:
        # Naive `after` is treated as wall-clock in the target timezone, NOT converted from UTC
        # (kills L191 AddNot and IsNot_Is)
        naive_ny = datetime(2026, 8, 21, 8, 55)
        nxt = parse_cron("0 9 * * *").next_fire(naive_ny, timezone="America/New_York")
        assert nxt == datetime(2026, 8, 21, 9, 0, tzinfo=NY)

        # Spring-forward gap in America/New_York: 2026-03-08 02:00..02:59 does not exist.
        # For `* * * * *` starting at 01:59, next valid wall time is 03:00 (not 03:01!)
        # (kills L212 cursor += timedelta(minutes=2))
        gap_next = parse_cron("* * * * *").next_fire(
            datetime(2026, 3, 8, 1, 59, tzinfo=NY), timezone="America/New_York"
        )
        assert gap_next == datetime(2026, 3, 8, 3, 0, tzinfo=NY)

        # _exists_in_zone: wall time strictly after round-trip returns False (kills L242 == -> <=)
        assert not _exists_in_zone(datetime(2026, 6, 1, 12, 0, tzinfo=UTC), NY)
        assert _exists_in_zone(datetime(2026, 6, 1, 12, 0, tzinfo=NY), NY)

    def test_minimum_gap_contracts_dense_sparse_and_unbounded(self) -> None:
        # Every minute -> 1 minute
        assert minimum_gap("* * * * *") == timedelta(minutes=1)
        # Every hour -> 1 hour
        assert minimum_gap("0 * * * *") == timedelta(hours=1)
        # Twice a day at uneven spacing (09:00 and 11:30) -> minimum is 2h30m, NOT 21h30m
        assert minimum_gap("0,30 9,11 * * *") == timedelta(minutes=30)
        assert minimum_gap("0 9 * * *") == timedelta(days=1)
        # Feb 29 fires once in 4 years (2028-02-29) within the 4*366-day horizon from 2027-01-01
        # -> only 1 fire within horizon, so previous is set once and cursor > horizon breaks -> timedelta.max
        assert minimum_gap("0 0 29 2 *") == timedelta.max
        # Annual on Jan 1 at 00:00: anchor is 2027-01-01 00:00, fires 2028-01-01, 2029-01-01, 2030-01-01, 2031-01-01
        # Notice 2028 is leap (366 days), 2029 is 365 days -> exact min gap is 365 days (kills anchor month/day/year mutants & horizon bounds!)
        assert minimum_gap("0 0 1 1 *") == timedelta(days=365)
        # Same-zone subtraction follows PEP 495 wall-clock arithmetic (24h across DST in same ZoneInfo)
        assert minimum_gap("30 3 * * *", timezone="America/New_York") == timedelta(days=1)
        # Boundary test right near horizon: 2027-01-01 + 4*366 days = 2031-01-04 00:00
        # `0 0 4 1 *` fires 2027-01-04, 2028-01-04, 2029-01-04, 2030-01-04, 2031-01-04 (EXACTLY AT HORIZON!)
        # With anchor 2027-01-01, `0 0 1 1 *` does NOT fire on 2027-01-01 (next_fire is strictly after),
        # whereas `0 0 2 1 *` fires 2027-01-02 (kills anchor day=2 vs 1 -> if anchor were Jan 2, 2027-01-02 is skipped!).
        # Specifically for anchor year=2027, month=1, day=1:
        #   `0 0 2 1 *` fires 2027-01-02, 2028-01-02 (365d), 2029-01-02 (366d), 2030-01-02 (365d), 2031-01-02 (365d)
        #   Wait: what distinguishes anchor=2027-01-01 from 2026-01-01 / 2028-01-01 and horizon=cursor+4*366?
        #   On 2027-01-01..2031-01-04 (1464 days):
        #     `0 0 4 1 *` fires on 2031-01-04 == horizon!
        #     With cursor > horizon (strict >), 2031-01-04 IS included (4th gap); with cursor >= horizon, 2031-01-04 is excluded.
        #     Even sharper: construct a cron that fires at 2027-01-01 00:01 and 2031-01-04 00:00? Can't do two different dates easily,
        #     except with a monthly/yearly Feb 29? No, use DOW!
        #     2027-01-04 is Monday (dow=1), 2031-01-04 is Saturday (dow=6)!
        #     Wait: `0 0 4 1 *` fires every Jan 4, so gap is 365d either way.
        #     What cron fires ONLY on 2027-01-04 and 2031-01-04? No, `minimum_gap` stops after 512 fires or horizon.
        #     To distinguish anchor year 2027 vs 2026 vs 2028, month 1 vs 2, day 1 vs 2, AND `cursor > horizon` vs `>=` / `==` / `break->continue`:
        #     Check `0 0 29 2 *`: from 2027-01-01, fires 2028-02-29 (inside 2031-01-04) and next is 2032-02-29 (> horizon) -> timedelta.max.
        #     From 2028-01-01, horizon is 2032-01-04 -> still 1 fire. From 2026-01-01, horizon is 2030-01-04 -> still 1 fire.
        #     To distinguish exact anchor date (2027, 1, 1) and exact horizon (cursor + 4*366 days):
        #     Spy on `CronExpression.next_fire` via monkeypatch!
        assert minimum_gap("0 0 2 1 *") == timedelta(days=365)

    def test_minimum_gap_exact_anchor_horizon_and_break_contract(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Spy on parse_cron to control the exact sequence of fires returned by next_fire,
        # deterministically verifying anchor=(2027, 1, 1), horizon=anchor + timedelta(days=1464),
        # strict `cursor > horizon` (exact horizon is INCLUDED; horizon + 1s BREAKS without continuing).
        anchor = datetime(2027, 1, 1, tzinfo=_zone("UTC"))
        horizon = anchor + timedelta(days=4 * 366)
        calls: list[datetime] = []
        # Fire 1: horizon - 10s, Fire 2: exact horizon (gap = 10s, INCLUDED because `>` not `>=`),
        # Fire 3: horizon + 1s (BREAKS immediately — Fire 4 at horizon + 2s must NEVER be fetched!)
        seq = [
            horizon - timedelta(seconds=10),
            horizon,
            horizon + timedelta(seconds=1),
            horizon + timedelta(seconds=2),
        ]

        class _StubExpr:
            def next_fire(self, after: datetime, *, timezone: str = "UTC") -> datetime:
                calls.append(after)
                return seq[len(calls) - 1]

        monkeypatch.setattr(cron_mod, "parse_cron", lambda _expr: _StubExpr())
        gap = minimum_gap("stub")
        assert calls[0] == anchor
        assert len(calls) == 3  # stopped at Fire 3 (kills break->continue & ZeroIterationForLoop)
        assert gap == timedelta(seconds=10)

        # Also verify exact horizon + 1s on the FIRST fire returns timedelta.max (kills > -> ==, is, is not, <, <=)
        calls.clear()
        seq2 = [horizon + timedelta(seconds=1)]

        class _StubPast:
            def next_fire(self, after: datetime, *, timezone: str = "UTC") -> datetime:
                calls.append(after)
                return seq2[0]

        monkeypatch.setattr(cron_mod, "parse_cron", lambda _expr: _StubPast())
        assert minimum_gap("stub") == timedelta.max
        assert len(calls) == 1

        # Final 3 killable mutants:
        # 1. L131 Add_BitOr / Add_BitXor: odd high=59 with step=2 ("57/2") must include 59
        #    (59+1=60 includes 59; 59|1=59 and 59^1=58 drop 59!)
        assert parse_cron("57/2 * * * *").minute.values == frozenset({57, 59})

        # 2. L212 cursor += timedelta(minutes=1) -> minutes=2 inside spring-forward DST gap:
        #    America/New_York 2026-03-08 02:59 doesn't exist; +1m lands on 03:00 EDT (matches minute 0),
        #    whereas +2m skips over 03:00 to 03:01 and doesn't fire until 03:59 EDT!
        expr = parse_cron("0,59 2,3 * * *")
        after = datetime(2026, 3, 8, 1, 0, tzinfo=ZoneInfo("America/New_York"))
        fired = expr.next_fire(after, timezone="America/New_York")
        assert (fired.hour, fired.minute) == (3, 0)
