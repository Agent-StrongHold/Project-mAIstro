"""Unit tests for the bounded, cursor-fair page-walking combinator.

`fair_page_scan` is the one fix shared by #1098/#1056/#1109/#1127/#1143: these
tests exercise it directly, independent of any store, so the paging/bound/
propagation contract is pinned once rather than re-derived per call site.
"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro.graph.durable_runs.fair_scan import (
    DEFAULT_MAX_INSPECTED,
    DEFAULT_PAGE_SIZE,
    ScanContinuation,
    ScanPage,
    _dropped_rows,
    _skipped_rows,
    _take,
    _Taken,
    _Walk,
    _walk,
    fair_page_scan,
)

pytestmark = [pytest.mark.contract("behavioral")]


def _int_store(values: list[int], *, page_size_cap: int | None = None):
    """A fake keyset-paginated store over plain ints, cursor == the int itself."""
    calls: list[tuple[int | None, int]] = []

    async def fetch_page(cursor: int | None, page_size: int) -> list[int]:
        calls.append((cursor, page_size))
        if page_size_cap is not None:
            page_size = min(page_size, page_size_cap)
        start = (
            0
            if cursor is None
            else next((i for i, v in enumerate(values) if v > cursor), len(values))
        )
        return values[start : start + page_size]

    return fetch_page, calls


async def test_finds_eligible_items_past_a_long_ineligible_prefix() -> None:
    """The core fix: eligibility filtered after a fixed-size query would have
    missed this; paging with an advancing cursor cannot."""
    values = list(range(250))  # 0..249, all ineligible except 249
    fetch_page, calls = _int_store(values, page_size_cap=50)

    found = await fair_page_scan(
        fetch_page=fetch_page,
        cursor_of=lambda item: item,
        eligible=lambda item: item == 249,
        limit=1,
        page_size=50,
    )

    assert found == [249]
    # More than one page was required: the prefix (249 items) exceeds one
    # 50-item page, so this proves cursor advancement, not just a big page.
    assert len(calls) > 1


async def test_stops_once_limit_eligible_items_are_found() -> None:
    values = list(range(20))
    fetch_page, calls = _int_store(values)

    found = await fair_page_scan(
        fetch_page=fetch_page,
        cursor_of=lambda item: item,
        eligible=lambda item: item % 2 == 0,
        limit=3,
        page_size=100,
    )

    assert found == [0, 2, 4]
    assert len(calls) == 1  # one page (size 100) already covers all 20 rows


async def test_empty_page_ends_the_scan() -> None:
    fetch_page, _calls = _int_store([])

    found = await fair_page_scan(
        fetch_page=fetch_page,
        cursor_of=lambda item: item,
        eligible=lambda item: True,
        limit=5,
    )

    assert found == []


async def test_a_short_but_nonempty_page_does_not_end_the_scan() -> None:
    """A page shorter than requested must not be treated as "no more data":
    CanonicalDurableRunStore.list_due can legitimately return a short page
    after re-checking freshness, without that meaning the walk is done."""
    # Requested page_size is 5, but each fetch returns only 2 rows -- fewer
    # than requested, yet real data remains beyond it.
    pages = [[1, 2], [3, 4], [5]]
    calls: list[int | None] = []

    async def fetch_page(cursor, page_size):
        calls.append(cursor)
        index = len(calls) - 1
        return pages[index] if index < len(pages) else []

    found = await fair_page_scan(
        fetch_page=fetch_page,
        cursor_of=lambda item: item,
        eligible=lambda item: True,
        limit=5,
        page_size=5,
    )

    assert found == [1, 2, 3, 4, 5]
    assert len(calls) == 3  # each short page still triggered the next fetch


async def test_max_inspected_bounds_one_call_even_with_nothing_eligible() -> None:
    """An arbitrarily large run of ineligible rows cannot turn one call into
    an unbounded scan (#1056's stop condition)."""
    values = list(range(10_000))
    fetch_page, calls = _int_store(values)

    found = await fair_page_scan(
        fetch_page=fetch_page,
        cursor_of=lambda item: item,
        eligible=lambda _item: False,
        limit=1,
        page_size=100,
        max_inspected=250,
    )

    assert found == []
    total_inspected = sum(min(page_size, 250) for _cursor, page_size in calls)
    assert total_inspected <= 250


async def test_cursor_advances_across_calls_are_not_required_for_one_scan_to_finish() -> None:
    """No cursor is retained between separate `fair_page_scan` calls: durable
    eligibility, not scan memory, is the source of truth after a restart."""
    values = [1, 2, 3]
    fetch_page, calls = _int_store(values)

    first = await fair_page_scan(
        fetch_page=fetch_page, cursor_of=lambda item: item, eligible=lambda item: item == 3, limit=1
    )
    second = await fair_page_scan(
        fetch_page=fetch_page, cursor_of=lambda item: item, eligible=lambda item: item == 3, limit=1
    )

    assert first == [3]
    assert second == [3]
    # Both calls started from cursor=None -- no state carried between them.
    assert calls[0][0] is None
    assert calls[len(calls) // 2][0] is None


class TestAContinuationCrossesAPrefixLongerThanTheBound:
    """The review finding on the first cut: a bounded scan that restarts from
    the top every tick is the starvation defect one size up. With ordered
    rows 0..2000, only row 2000 eligible, `limit=1` and the default 2,000-row
    ceiling, three successive calls returned `[[], [], []]` — each restarted
    at `None` and fetched the identical twenty pages. A continuation held
    across ticks is what turns the ceiling into a pace.
    """

    async def test_a_row_behind_the_ceiling_is_reached_on_the_next_tick(self) -> None:
        values = list(range(DEFAULT_MAX_INSPECTED + 1))  # 0..2000
        fetch_page, calls = _int_store(values)
        scan: ScanContinuation[int] = ScanContinuation()

        def _tick():
            return fair_page_scan(
                fetch_page=fetch_page,
                cursor_of=lambda item: item,
                eligible=lambda item: item == DEFAULT_MAX_INSPECTED,
                limit=1,
                continuation=scan,
            )

        first = await _tick()
        assert first == []
        assert scan.resume_after == DEFAULT_MAX_INSPECTED - 1, (
            "the tick stopped at the ceiling and must resume after the last row it inspected"
        )
        resumed_from = len(calls)

        second = await _tick()

        assert second == [DEFAULT_MAX_INSPECTED]
        assert calls[resumed_from][0] == DEFAULT_MAX_INSPECTED - 1, (
            "the second tick must start where the first stopped, not at the top"
        )

    async def test_the_control_row_just_inside_the_ceiling_is_reached_in_one_tick(self) -> None:
        values = list(range(DEFAULT_MAX_INSPECTED + 1))
        fetch_page, _calls = _int_store(values)
        scan: ScanContinuation[int] = ScanContinuation()

        found = await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda item: item == DEFAULT_MAX_INSPECTED - 1,
            limit=1,
            continuation=scan,
        )

        assert found == [DEFAULT_MAX_INSPECTED - 1]

    async def test_a_stop_at_the_limit_resumes_after_the_last_inspected_row_not_the_page(
        self,
    ) -> None:
        """Resuming after the *page* would skip the rest of the page the limit
        was reached in — a second starvation, page-sized. The cursor advances
        per row."""
        values = list(range(10))
        fetch_page, calls = _int_store(values)
        scan: ScanContinuation[int] = ScanContinuation()

        first = await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda item: item % 2 == 0,
            limit=1,
            page_size=10,
            continuation=scan,
        )
        second = await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda item: item % 2 == 0,
            limit=1,
            page_size=10,
            continuation=scan,
        )

        assert (first, second) == ([0], [2])
        assert calls[1][0] == 0

    async def test_walking_off_the_end_restarts_from_the_top(self) -> None:
        """The one restart the scan performs itself: once it has seen the end
        of the store, the rows before this tick's starting point are owed a
        turn, so the next tick starts at the top."""
        values = [1, 2, 3, 4]
        fetch_page, calls = _int_store(values)
        scan: ScanContinuation[int] = ScanContinuation(resume_after=2)

        found = await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda item: item == 1,
            limit=1,
            continuation=scan,
        )

        assert found == []
        assert scan.resume_after is None
        assert calls[0][0] == 2

        again = await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda item: item == 1,
            limit=1,
            continuation=scan,
        )

        assert again == [1]

    async def test_a_position_past_the_end_costs_one_empty_tick_then_restarts(self) -> None:
        """A stale position — the store shrank, or the ordering moved — is
        harmless: keyset paging reads strictly after it, finds nothing, and the
        scan resets itself."""
        values = [1, 2, 3]
        fetch_page, _calls = _int_store(values)
        scan: ScanContinuation[int] = ScanContinuation(resume_after=999)

        assert (
            await fair_page_scan(
                fetch_page=fetch_page,
                cursor_of=lambda item: item,
                eligible=lambda item: True,
                limit=1,
                continuation=scan,
            )
            == []
        )
        assert scan.resume_after is None

    async def test_a_fetch_failure_leaves_the_continuation_where_it_was(self) -> None:
        """The tick aborts (#1143's infrastructure-wide class); the position
        it had reached before the failure is still the right place to resume."""
        scan: ScanContinuation[int] = ScanContinuation(resume_after=7)

        async def fetch_page(_cursor, _page_size):
            raise ConnectionError("database connection lost")

        with pytest.raises(ConnectionError):
            await fair_page_scan(
                fetch_page=fetch_page,
                cursor_of=lambda item: item,
                eligible=lambda _item: True,
                limit=1,
                continuation=scan,
            )

        assert scan.resume_after == 7


async def test_a_non_positive_limit_is_a_noop_and_never_fetches() -> None:
    async def fetch_page(_cursor, _page_size):
        raise AssertionError("must not be called for a non-positive limit")

    assert (
        await fair_page_scan(
            fetch_page=fetch_page, cursor_of=lambda item: item, eligible=lambda _item: True, limit=0
        )
        == []
    )


async def test_a_failure_fetching_a_page_propagates_uncaught() -> None:
    """The infrastructure-wide failure class #1143 requires recovery callers
    to let abort the tick: a failure from the store/session itself, not from
    one candidate's own processing."""

    async def fetch_page(_cursor, _page_size):
        raise ConnectionError("database connection lost")

    with pytest.raises(ConnectionError, match="database connection lost"):
        await fair_page_scan(
            fetch_page=fetch_page, cursor_of=lambda item: item, eligible=lambda _item: True, limit=1
        )


class TestAPageThatFiltersItsOwnRows:
    """A fetcher that drops rows reports progress separately from results.

    `CanonicalDurableRunStore.list_due` reads a page of due-index ids and then
    removes the ones whose canonical Run has gone terminal. A page of stale
    ids therefore comes back empty while having moved through the index, and
    an empty list is also what the end of the index looks like. Read as the
    same thing, the walk resets to the top on every tick and never gets past
    a stale prefix longer than one page.
    """

    async def test_an_empty_page_that_moved_does_not_end_the_walk(self) -> None:
        """The review's repro: 100 stale rows ahead of one live row."""
        pages: list[tuple[int | None, int]] = []

        async def fetch_page(cursor, page_size):
            pages.append((cursor, page_size))
            if cursor is None:
                # Every id on this page assembled into a terminal Run.
                return ScanPage(items=[], resume_after=100, inspected=100)
            return ScanPage(items=[101], resume_after=101, inspected=1)

        scan: ScanContinuation[int] = ScanContinuation()
        found = await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda _item: True,
            limit=1,
            continuation=scan,
        )

        assert found == [101]
        assert [cursor for cursor, _size in pages] == [None, 100]
        assert scan.resume_after == 101

    async def test_the_inspection_ceiling_still_counts_dropped_rows(self) -> None:
        """A dropped row is work done. Counting only yielded rows would let
        one tick walk an unbounded number of stale rows."""
        fetched = 0

        async def fetch_page(cursor, page_size):
            nonlocal fetched
            fetched += 1
            start = 0 if cursor is None else cursor
            return ScanPage(items=[], resume_after=start + page_size, inspected=page_size)

        scan: ScanContinuation[int] = ScanContinuation()
        assert (
            await fair_page_scan(
                fetch_page=fetch_page,
                cursor_of=lambda item: item,
                eligible=lambda _item: True,
                limit=1,
                page_size=100,
                max_inspected=250,
                continuation=scan,
            )
            == []
        )

        assert fetched == 3
        assert scan.resume_after == 250

    async def test_an_exhausted_page_restarts_from_the_top(self) -> None:
        """Only the index actually ending means start over next tick."""
        scan: ScanContinuation[int] = ScanContinuation(resume_after=40)

        async def fetch_page(_cursor, _page_size):
            return ScanPage(items=[], resume_after=55, inspected=15, exhausted=True)

        assert (
            await fair_page_scan(
                fetch_page=fetch_page,
                cursor_of=lambda item: item,
                eligible=lambda _item: True,
                limit=1,
                continuation=scan,
            )
            == []
        )
        assert scan.resume_after is None

    async def test_a_page_that_yields_but_cannot_place_itself_still_ends(self) -> None:
        """A fetcher that yields nothing and reports no position cannot be
        paged past; ending the walk restarts from the top rather than spinning
        on the same cursor."""
        calls = 0

        async def fetch_page(_cursor, _page_size):
            nonlocal calls
            calls += 1
            return ScanPage(items=[], resume_after=None, inspected=3)

        scan: ScanContinuation[int] = ScanContinuation(resume_after=9)
        assert (
            await fair_page_scan(
                fetch_page=fetch_page,
                cursor_of=lambda item: item,
                eligible=lambda _item: True,
                limit=1,
                continuation=scan,
            )
            == []
        )
        assert calls == 1
        assert scan.resume_after is None

    async def test_a_page_position_past_its_last_kept_row_is_taken(self) -> None:
        """Rows dropped *after* the last one kept are still paged past."""
        seen: list[int | None] = []

        async def fetch_page(cursor, _page_size):
            seen.append(cursor)
            if cursor is None:
                return ScanPage(items=[3], resume_after=50, inspected=50)
            return ScanPage(items=[], resume_after=None, inspected=0, exhausted=True)

        scan: ScanContinuation[int] = ScanContinuation()
        assert await fair_page_scan(
            fetch_page=fetch_page,
            cursor_of=lambda item: item,
            eligible=lambda _item: True,
            limit=2,
            continuation=scan,
        ) == [3]
        assert seen == [None, 50]


async def test_fair_scan_mutation_contracts() -> None:
    # L53/L56 defaults
    assert DEFAULT_MAX_INSPECTED == 2000
    assert DEFAULT_PAGE_SIZE == 100

    # L101/L129/L135 frozen dataclasses ScanPage, _Walk, _Taken
    page = ScanPage(items=[1])
    with pytest.raises(FrozenInstanceError):
        page.exhausted = True  # type: ignore[misc]
    walk = _Walk(items=[1], resume_after=None)
    with pytest.raises(FrozenInstanceError):
        walk.resume_after = 1  # type: ignore[misc]
    taken = _Taken(items=[1], cursor=1, inspected=1, at_limit=False)
    with pytest.raises(FrozenInstanceError):
        taken.at_limit = True  # type: ignore[misc]

    # L185 limit <= 0 or max_inspected <= 0 returns [] without fetching; (1, 1) fetches
    calls = 0

    async def _one_item(_cursor: int | None, _page_size: int) -> list[int]:
        nonlocal calls
        calls += 1
        return [1]

    for lim, max_insp in ((0, 5), (-1, 5), (5, 0), (5, -1)):
        assert (
            await fair_page_scan(
                fetch_page=_one_item,
                cursor_of=lambda x: x,
                eligible=lambda _x: True,
                limit=lim,
                max_inspected=max_insp,
            )
            == []
        )
    assert calls == 0
    assert await fair_page_scan(
        fetch_page=_one_item,
        cursor_of=lambda x: x,
        eligible=lambda _x: True,
        limit=1,
        max_inspected=1,
    ) == [1]
    assert calls == 1

    # L206 keyword-only * on _walk
    assert inspect.signature(_walk).parameters["start"].kind is inspect.Parameter.KEYWORD_ONLY

    # L215 inspected < max_inspected -> != when inspected overshoots max_inspected
    overshoot_calls = 0

    async def _overshoot(_cursor: int | None, _ps: int) -> ScanPage[int, int]:
        nonlocal overshoot_calls
        overshoot_calls += 1
        if overshoot_calls > 3:
            raise AssertionError("infinite loop")
        return ScanPage(items=[1], resume_after=1, inspected=10, exhausted=False)

    await fair_page_scan(
        fetch_page=_overshoot,
        cursor_of=lambda x: x,
        eligible=lambda _x: False,
        limit=5,
        max_inspected=5,
    )
    assert overshoot_calls == 1

    # L216 max_inspected - inspected vs ^ (6 - 1 == 5 != 6 ^ 1 == 7)
    requested_sizes: list[int] = []

    async def _two_pages(cursor: int | None, ps: int) -> list[int]:
        requested_sizes.append(ps)
        if cursor is None:
            return [1]
        return []

    await fair_page_scan(
        fetch_page=_two_pages,
        cursor_of=lambda x: x,
        eligible=lambda _x: False,
        limit=5,
        page_size=10,
        max_inspected=6,
    )
    assert requested_sizes == [6, 5]

    # L232 limit - len(found) vs +, |, ^, << (limit=5, page1 yields 2 -> remaining=3, not 7/20)
    async def _multi_page(cursor: int | None, _ps: int) -> list[int]:
        if cursor is None:
            return [1, 2]
        if cursor == 2:
            return [3, 4, 5, 6, 7, 8, 9, 10]
        return []

    res_multi = await fair_page_scan(
        fetch_page=_multi_page,
        cursor_of=lambda x: x,
        eligible=lambda _x: True,
        limit=5,
        page_size=10,
        max_inspected=20,
    )
    assert res_multi == [1, 2, 3, 4, 5]

    # L258 _skipped_rows min 1 when inspected is None or 0
    assert _skipped_rows(ScanPage(items=[], resume_after=1, inspected=None)) == 1
    assert _skipped_rows(ScanPage(items=[], resume_after=1, inspected=0)) == 1
    assert _skipped_rows(ScanPage(items=[], resume_after=1, inspected=3)) == 3

    # L263/L265 _dropped_rows: None, <, ==, > (5 - 2 == 3 kills all binary ops & comparisons)
    assert _dropped_rows(ScanPage(items=[1, 2], inspected=None)) == 0
    assert _dropped_rows(ScanPage(items=[1, 2], inspected=1)) == 0
    assert _dropped_rows(ScanPage(items=[1, 2], inspected=2)) == 0
    assert _dropped_rows(ScanPage(items=[1, 2], inspected=5)) == 3

    # L288/L289 _take: remaining=0 stops at 1 (kills >= -> ==/is), remaining=260 (>256 kills is), at_limit=True
    t0 = _take([1, 2, 3], lambda x: x, lambda _x: True, 0)
    assert t0 == _Taken(items=[1], cursor=1, inspected=1, at_limit=True)
    t2 = _take([1, 2, 3], lambda x: x, lambda _x: True, 2)
    assert t2 == _Taken(items=[1, 2], cursor=2, inspected=2, at_limit=True)
    t260 = _take(list(range(270)), lambda x: x, lambda _x: True, 260)
    assert len(t260.items) == 260 and t260.at_limit is True
