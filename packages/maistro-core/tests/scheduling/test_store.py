"""Schedule persistence, asserted identically against every implementation.

Every test runs against all three stores, because the failure this layer
exists to prevent — a schedule that quietly stops existing — is exactly what a
store that drifts from its protocol reintroduces.

PostgreSQL joined the list in #231. It is the only one two processes can
share; `test_concurrent_record_fire_does_not_lose_an_increment` covers two
replicas racing on it. Two *callers* racing on one store — a tick and a manual
fire — is reachable on every backend, and SQLite lost that race until #1199,
so `test_concurrent_record_fire_on_one_store_does_not_lose_an_increment` runs
against all three.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
import pytest

from maistro.scheduling.model import PendingFire, Schedule
from maistro.scheduling.store import (
    _MAX_RECOVERED_OCCURRENCES,
    InMemoryScheduleStore,
    ScheduleStore,
    SqliteScheduleStore,
    _advance,
    _advanced_cursors,
    _is_due,
    _merged,
    _reserve,
    _settle_pending,
)

NOON = datetime(2026, 8, 21, 12, 0, tzinfo=UTC)


def _schedule(**overrides: object) -> Schedule:
    defaults: dict[str, object] = {
        "workspace_id": "w1",
        "project_id": "p1",
        "cron": "0 * * * *",
        "graph_template_id": "daily-status",
    }
    return Schedule(**{**defaults, **overrides})  # type: ignore[arg-type]


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def store(
    request: pytest.FixtureRequest, tmp_path, pg_pool: Any
) -> AsyncIterator[ScheduleStore]:
    if request.param == "memory":
        yield InMemoryScheduleStore()
        return
    if request.param == "postgres":
        if pg_pool is None:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        from maistro.scheduling.pg_store import PgScheduleStore

        yield PgScheduleStore(pg_pool)
        return
    async with aiosqlite.connect(tmp_path / "schedules.db") as conn:
        sqlite_store = SqliteScheduleStore(conn)
        await sqlite_store.ensure_schema()
        yield sqlite_store


async def test_put_and_get_round_trip(store: ScheduleStore) -> None:
    schedule = _schedule(name="briefing", timezone="America/New_York", inputs={"k": "v"})
    await store.put(schedule)
    loaded = await store.get(schedule.schedule_id)
    assert loaded is not None
    assert loaded.name == "briefing"
    assert loaded.timezone == "America/New_York"
    assert loaded.inputs == {"k": "v"}
    assert loaded.graph_template_id == "daily-status"


async def test_get_unknown_returns_none(store: ScheduleStore) -> None:
    assert await store.get("nope") is None


async def test_put_replaces_an_existing_schedule(store: ScheduleStore) -> None:
    schedule = _schedule(name="before")
    await store.put(schedule)
    await store.put(schedule.model_copy(update={"name": "after"}))
    loaded = await store.get(schedule.schedule_id)
    assert loaded is not None and loaded.name == "after"
    assert len(await store.list_for_project(workspace_id="w1", project_id="p1")) == 1


async def test_delete(store: ScheduleStore) -> None:
    schedule = await store.put(_schedule())
    assert await store.delete(schedule.schedule_id) is True
    assert await store.delete(schedule.schedule_id) is False
    assert await store.get(schedule.schedule_id) is None


async def test_list_is_scoped_to_one_project(store: ScheduleStore) -> None:
    await store.put(_schedule(name="mine"))
    await store.put(_schedule(name="other-project", project_id="p2"))
    await store.put(_schedule(name="other-workspace", workspace_id="w2"))
    listed = await store.list_for_project(workspace_id="w1", project_id="p1")
    assert [s.name for s in listed] == ["mine"]


async def test_list_and_tombstone_follow_canonical_definition(store: ScheduleStore) -> None:
    """A deleted schedule disappears from the list; re-creation clears its tombstone."""
    first = await store.put(_schedule(name="first"))
    second = await store.put(_schedule(name="second"))
    assert {row.schedule_id for row in await store.list_all()} == {
        first.schedule_id,
        second.schedule_id,
    }

    assert await store.delete(first.schedule_id) is True
    assert first.schedule_id in await store.tombstoned_ids()
    assert {row.schedule_id for row in await store.list_all()} == {second.schedule_id}

    restored = await store.put(first)
    assert restored.schedule_id == first.schedule_id
    assert first.schedule_id not in await store.tombstoned_ids()
    assert {row.schedule_id for row in await store.list_all()} == {
        first.schedule_id,
        second.schedule_id,
    }


# --- due-ness ---------------------------------------------------------------


async def test_due_returns_schedules_whose_cursor_has_arrived(store: ScheduleStore) -> None:
    await store.put(_schedule(name="ready", next_due_at=NOON - timedelta(minutes=1)))
    await store.put(_schedule(name="later", next_due_at=NOON + timedelta(hours=1)))
    assert [s.name for s in await store.due(now=NOON)] == ["ready"]


async def test_a_schedule_with_no_cursor_is_due(store: ScheduleStore) -> None:
    """An unknown cursor must be evaluated, never treated as not-due — that is
    how a freshly created schedule would never fire."""
    await store.put(_schedule(name="fresh", next_due_at=None))
    assert [s.name for s in await store.due(now=NOON)] == ["fresh"]


async def test_disabled_schedules_are_never_due(store: ScheduleStore) -> None:
    await store.put(_schedule(name="paused", enabled=False, next_due_at=NOON - timedelta(days=1)))
    assert await store.due(now=NOON) == []


# --- fire cursor ----------------------------------------------------------------


async def test_record_fire_advances_the_cursor(store: ScheduleStore) -> None:
    schedule = await store.put(_schedule(runs_so_far=2))
    advanced = await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON,
        run_id="run-123",
        next_due_at=NOON + timedelta(hours=1),
    )
    assert advanced is not None
    assert advanced.last_fired_at == NOON
    assert advanced.last_run_id == "run-123"
    assert advanced.runs_so_far == 3
    assert advanced.next_due_at == NOON + timedelta(hours=1)
    # ...and it is the persisted state, not just the returned object.
    reloaded = await store.get(schedule.schedule_id)
    assert reloaded is not None and reloaded.runs_so_far == 3


async def test_record_fire_can_advance_by_several_backfilled_fires(
    store: ScheduleStore,
) -> None:
    schedule = await store.put(_schedule())
    advanced = await store.record_fire(
        schedule.schedule_id, fired_at=NOON, run_id=None, next_due_at=None, fires=3
    )
    assert advanced is not None and advanced.runs_so_far == 3


async def test_disable_on_exhaustion_stops_the_schedule_being_due(
    store: ScheduleStore,
) -> None:
    schedule = await store.put(_schedule(max_runs=1))
    await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON,
        run_id="run-1",
        next_due_at=NOON + timedelta(hours=1),
        disable=True,
    )
    reloaded = await store.get(schedule.schedule_id)
    assert reloaded is not None
    assert reloaded.enabled is False and reloaded.next_due_at is None
    assert await store.due(now=NOON + timedelta(days=1)) == []


async def test_serialized_fire_count_disables_after_concurrent_admissions(
    store: ScheduleStore,
) -> None:
    """Exhaustion must use the stored count, not either ticker's snapshot.

    Two admitters can each claim a different occurrence from the same stale
    schedule snapshot. Neither local ``disable`` decision reaches ``max_runs``
    alone, but the serialized store writes do.
    """
    schedule = await store.put(_schedule(max_runs=2))

    await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON,
        run_id="run-1",
        next_due_at=NOON + timedelta(hours=1),
        fires=1,
        disable=False,
    )
    await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON + timedelta(hours=1),
        run_id="run-2",
        next_due_at=NOON + timedelta(hours=2),
        fires=1,
        disable=False,
    )

    exhausted = await store.get(schedule.schedule_id)
    assert exhausted is not None
    assert exhausted.runs_so_far == 2
    assert exhausted.enabled is False
    assert exhausted.next_due_at is None


async def test_record_fire_on_unknown_schedule_returns_none(store: ScheduleStore) -> None:
    assert (await store.record_fire("nope", fired_at=NOON, run_id=None, next_due_at=None)) is None


def test_advance_truncates_recovered_occurrences_past_the_cap() -> None:
    """`_advance` bounds the recovered-occurrence ledger rather than growing it
    forever (#1533 review).

    A schedule that keeps crashing mid-fire credits one pre-horizon claim at a
    time; once the ledger is already at `_MAX_RECOVERED_OCCURRENCES`, crediting
    one more must drop the single oldest entry rather than let the set grow
    without bound — and the newest entry, the one this call is here to credit,
    must survive the trim.
    """
    from maistro.scheduling.store import _MAX_RECOVERED_OCCURRENCES, _advance

    base = datetime(2026, 1, 1, tzinfo=UTC)
    oldest = base
    existing = frozenset(base + timedelta(minutes=i) for i in range(_MAX_RECOVERED_OCCURRENCES))
    assert len(existing) == _MAX_RECOVERED_OCCURRENCES
    schedule = _schedule(recovered_occurrences=existing)
    newest = base + timedelta(minutes=_MAX_RECOVERED_OCCURRENCES)

    advanced = _advance(
        schedule,
        fired_at=None,
        run_id=None,
        next_due_at=None,
        fires=None,
        disable=False,
        recovered=frozenset({newest}),
    )

    assert len(advanced.recovered_occurrences) == _MAX_RECOVERED_OCCURRENCES
    assert newest in advanced.recovered_occurrences
    assert oldest not in advanced.recovered_occurrences
    assert min(advanced.recovered_occurrences) == base + timedelta(minutes=1)
    assert max(advanced.recovered_occurrences) == newest


# --- the actual defect --------------------------------------------------------


async def test_sqlite_schedules_survive_a_reconnect(tmp_path) -> None:
    """The whole point: a schedule created before a restart still exists,
    still enabled, with its cursor intact."""
    path = tmp_path / "durable.db"
    async with aiosqlite.connect(path) as first:
        store = SqliteScheduleStore(first)
        await store.ensure_schema()
        schedule = await store.put(_schedule(name="briefing", cron="0 7 * * 1-5"))
        await store.record_fire(
            schedule.schedule_id,
            fired_at=NOON,
            run_id="run-abc",
            next_due_at=NOON + timedelta(hours=19),
        )

    async with aiosqlite.connect(path) as second:
        reopened = SqliteScheduleStore(second)
        await reopened.ensure_schema()
        survivor = await reopened.get(schedule.schedule_id)

    assert survivor is not None
    assert survivor.name == "briefing" and survivor.enabled is True
    assert survivor.last_run_id == "run-abc"
    assert survivor.next_due_at == NOON + timedelta(hours=19)


async def test_postgres_schedules_are_visible_to_a_second_store(pg_pool: Any) -> None:
    """The property SQLite cannot have: two store handles, one schedule.

    `SqliteScheduleStore` is scoped to "one conductor" by its own docstring.
    A second scheduler replica reading the same row is the whole reason this
    backend exists, so it is asserted rather than assumed.
    """
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.scheduling.pg_store import PgScheduleStore

    writer = PgScheduleStore(pg_pool)
    reader = PgScheduleStore(pg_pool)
    schedule = await writer.put(_schedule(name="briefing", cron="0 7 * * 1-5"))
    await writer.record_fire(
        schedule.schedule_id,
        fired_at=NOON,
        run_id="run-abc",
        next_due_at=NOON + timedelta(hours=19),
    )

    seen = await reader.get(schedule.schedule_id)
    assert seen is not None
    assert seen.last_run_id == "run-abc"
    assert seen.next_due_at == NOON + timedelta(hours=19)


async def test_concurrent_record_fire_does_not_lose_an_increment(pg_pool: Any) -> None:
    """Two replicas advancing the same cursor must not both write the same count.

    `runs_so_far` is what `max_runs` exhaustion is computed from, so a lost
    update is not a cosmetic counter error — it is a schedule that fires more
    times than it was configured for. The row lock in `record_fire` is what
    makes this hold; without it both tasks read the same value and write it+1.
    """
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.scheduling.pg_store import PgScheduleStore

    store = PgScheduleStore(pg_pool)
    schedule = await store.put(_schedule(name="hourly"))

    replicas = 8
    await asyncio.gather(
        *(
            store.record_fire(
                schedule.schedule_id,
                fired_at=NOON + timedelta(minutes=n),
                run_id=f"run-{n}",
                next_due_at=NOON + timedelta(hours=n + 1),
            )
            for n in range(replicas)
        )
    )

    final = await store.get(schedule.schedule_id)
    assert final is not None
    assert final.runs_so_far == replicas


def test_every_implementation_satisfies_the_protocol() -> None:
    from maistro.scheduling.pg_store import PgScheduleStore

    assert isinstance(InMemoryScheduleStore(), ScheduleStore)
    assert isinstance(PgScheduleStore(None), ScheduleStore)  # type: ignore[arg-type]


HOUR = timedelta(hours=1)


class TestFireReservation:
    """`reserve_fire` / `settle_pending_fire` (#1119, #1120): the slot held
    before the Run, spent only when the Run exists.

    Conformance across memory, SQLite, and PostgreSQL: the hold is atomic
    against concurrent callers, a release is a real undo, and a confirmation
    counts the run, links it, and disables on exhaustion in the one write
    that removes the marker — never before the Run exists.
    """

    async def test_a_reservation_holds_the_run_without_spending_it(
        self, store: ScheduleStore
    ) -> None:
        schedule = await store.put(
            _schedule(max_runs=3, last_fired_at=NOON, next_due_at=NOON + HOUR)
        )

        reserved = await store.reserve_fire(schedule.schedule_id, fire_id="tok-1")

        assert reserved is not None
        assert reserved.runs_so_far == 0, "the hold spends nothing (#1120)"
        assert reserved.enabled is True
        assert reserved.last_fired_at == NOON
        assert reserved.next_due_at == NOON + HOUR
        assert [marker.fire_id for marker in reserved.pending_fires] == ["tok-1"]
        assert await store.get(schedule.schedule_id) == reserved

    async def test_the_held_slot_is_counted_until_it_is_settled(self, store: ScheduleStore) -> None:
        """A held marker answers the exhaustion checks, spent or not.

        This is the last-run race (#1119) preserved under the marker design:
        the second caller of two concurrent fires on the last run is refused
        even though the first has not created its Run yet.
        """
        from maistro.scheduling.store import ScheduleExhausted

        schedule = await store.put(_schedule(max_runs=1))
        reserved = await store.reserve_fire(schedule.schedule_id, fire_id="tok-1")
        assert reserved is not None
        assert reserved.pending_fires != ()

        with pytest.raises(ScheduleExhausted, match="all 1 of its runs"):
            await store.reserve_fire(schedule.schedule_id, fire_id="tok-2")
        # The refusal itself spent and changed nothing.
        assert await store.get(schedule.schedule_id) == reserved

    async def test_a_release_leaves_no_trace_at_all(self, store: ScheduleStore) -> None:
        schedule = await store.put(
            _schedule(max_runs=1, last_fired_at=NOON, next_due_at=NOON + HOUR)
        )
        reserved = await store.reserve_fire(schedule.schedule_id, fire_id="tok-1")
        assert reserved is not None
        assert reserved.pending_fires != ()

        released = await store.settle_pending_fire(schedule.schedule_id, "tok-1", run_id=None)

        assert released is not None
        assert released.pending_fires == ()
        assert released.runs_so_far == 0
        assert released.enabled is True
        assert released.next_due_at == NOON + HOUR
        assert released == schedule, "a release leaves no trace, updated_at included"

    async def test_a_confirmation_spends_the_run_and_disables_on_exhaustion(
        self, store: ScheduleStore
    ) -> None:
        schedule = await store.put(
            _schedule(max_runs=1, last_fired_at=NOON, next_due_at=NOON + HOUR)
        )
        reserved = await store.reserve_fire(schedule.schedule_id, fire_id="tok-1")
        assert reserved is not None

        confirmed = await store.settle_pending_fire(schedule.schedule_id, "tok-1", run_id="run-1")

        assert confirmed is not None
        assert confirmed.last_run_id == "run-1"
        assert confirmed.runs_so_far == 1
        assert confirmed.pending_fires == ()
        # The disable lands in the same write as the count and the link —
        # never in the hold, so a crash before the Run cannot brick the
        # schedule (#1120).
        assert confirmed.enabled is False
        assert confirmed.next_due_at is None
        assert confirmed.last_fired_at == NOON, "the recurrence cursor never moved"

    async def test_a_confirmation_without_a_marker_answers_none(self, store: ScheduleStore) -> None:
        """A marker recovery raced to: nothing left to close, not an error."""
        schedule = await store.put(_schedule())

        assert (
            await store.settle_pending_fire(schedule.schedule_id, "tok-gone", run_id="run-1")
            is None
        )
        assert await store.get(schedule.schedule_id) == schedule

    async def test_an_exhausted_schedule_cannot_be_reserved(self, store: ScheduleStore) -> None:
        from maistro.scheduling.store import ScheduleExhausted

        schedule = await store.put(_schedule(max_runs=1, runs_so_far=1))

        with pytest.raises(ScheduleExhausted, match="all 1 of its runs"):
            await store.reserve_fire(schedule.schedule_id, fire_id="tok-1")
        assert await store.get(schedule.schedule_id) == schedule

    async def test_concurrent_reservations_never_exceed_max_runs(
        self, store: ScheduleStore
    ) -> None:
        from maistro.scheduling.store import ScheduleExhausted

        schedule = await store.put(_schedule(max_runs=2))

        outcomes = await asyncio.gather(
            *(store.reserve_fire(schedule.schedule_id, fire_id=f"tok-{i}") for i in range(5)),
            return_exceptions=True,
        )

        claimed = [item for item in outcomes if isinstance(item, Schedule)]
        refused = [item for item in outcomes if isinstance(item, ScheduleExhausted)]
        assert len(claimed) == 2 and len(refused) == 3
        recorded = await store.get(schedule.schedule_id)
        assert recorded is not None
        assert len(recorded.pending_fires) == 2
        assert recorded.runs_so_far == 0, "the holds spend nothing until settle"
        assert recorded.enabled is True

        # Both confirmations land, and exhaustion disables in the second.
        first = await store.settle_pending_fire(
            schedule.schedule_id, recorded.pending_fires[0].fire_id, run_id="run-1"
        )
        second = await store.settle_pending_fire(
            schedule.schedule_id, recorded.pending_fires[1].fire_id, run_id="run-2"
        )
        assert first is not None and second is not None
        assert second.runs_so_far == 2
        assert second.enabled is False
        assert second.last_run_id == "run-2"

    async def test_an_unknown_schedule_reserves_and_settles_to_none(
        self, store: ScheduleStore
    ) -> None:
        assert await store.reserve_fire("missing", fire_id="tok-1") is None
        assert await store.settle_pending_fire("missing", "tok-1", run_id=None) is None

    async def test_a_pending_marker_survives_the_payload_round_trip(
        self, store: ScheduleStore
    ) -> None:
        """The marker is durable state: it serializes with the row and reads
        back as held, on every backend (#1120). Recovery — not a re-read —
        is the only thing that clears it."""
        from maistro.scheduling.model import PendingFire

        stamped = NOON
        before = NOON - timedelta(minutes=5)
        schedule = await store.put(
            _schedule(
                max_runs=2,
                pending_fires=(
                    PendingFire(
                        fire_id="tok-1", fires=1, stamped_at=stamped, updated_at_before=before
                    ),
                ),
            )
        )

        loaded = await store.get(schedule.schedule_id)

        assert loaded is not None
        assert loaded.pending_fires == (
            PendingFire(fire_id="tok-1", fires=1, stamped_at=stamped, updated_at_before=before),
        )


async def test_a_crash_between_reserve_and_run_leaves_no_firing_behind(tmp_path) -> None:
    """The #1120 crash window, read after a restart.

    A holder that dies between `reserve_fire` and its Run insert commits
    nothing but the marker: the durable row a restart finds shows no firing
    at all — no spent quota, no disable, no pointer — so a firing that never
    existed cannot brick a bounded schedule. (The in-process failure paths
    release their marker through `except BaseException`; only a dead process
    skips that, which is what this simulates by never settling.)
    """
    path = tmp_path / "crash-window.db"
    async with aiosqlite.connect(path) as conn:
        store = SqliteScheduleStore(conn)
        await store.ensure_schema()
        schedule = await store.put(
            _schedule(max_runs=1, last_fired_at=NOON, next_due_at=NOON + HOUR)
        )
        reserved = await store.reserve_fire(schedule.schedule_id, fire_id="crash-1")
        assert reserved is not None
        assert [marker.fire_id for marker in reserved.pending_fires] == ["crash-1"]

    # The "restart": a brand-new store instance on the same durable file.
    async with aiosqlite.connect(path) as conn:
        restarted = SqliteScheduleStore(conn)
        after = await restarted.get(schedule.schedule_id)

    assert after is not None
    assert after.runs_so_far == 0, "no firing was spent (#1120)"
    assert after.enabled is True, "no firing disabled the schedule (#1120)"
    assert after.last_run_id is None
    assert after.last_fired_at == NOON
    assert after.next_due_at == NOON + HOUR
    assert [marker.fire_id for marker in after.pending_fires] == ["crash-1"]


class _FakeTransaction:
    async def __aenter__(self) -> _FakeTransaction:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None


class _FakeConnection:
    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.executed: list[tuple[str, tuple[object, ...]]] = []

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction()

    async def fetchval(self, _query: str, _schedule_id: str) -> object:
        return self.payload

    async def execute(self, query: str, *args: object) -> None:
        self.executed.append((query, args))


class _FakeAcquire:
    def __init__(self, connection: _FakeConnection) -> None:
        self.connection = connection

    async def __aenter__(self) -> _FakeConnection:
        return self.connection

    async def __aexit__(self, *_args: object) -> None:
        return None


class _FakePool:
    def __init__(self, payload: object) -> None:
        self.connection = _FakeConnection(payload)

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.connection)


async def test_postgres_reservation_and_settlement_use_locked_transactions() -> None:
    """The PG adapter's quota methods issue both row-lock reads and writes."""
    from maistro.runs.evidence_json import json_of
    from maistro.scheduling.pg_store import PgScheduleStore

    schedule = _schedule(max_runs=2)
    pool = _FakePool(json_of(schedule))
    store = PgScheduleStore(pool)  # type: ignore[arg-type]

    reserved = await store.reserve_fire(schedule.schedule_id, fire_id="tok-1")
    assert reserved is not None
    assert reserved.runs_so_far == 0
    assert [marker.fire_id for marker in reserved.pending_fires] == ["tok-1"]
    # The fake connection answers every read with one payload, so carry the
    # reserved row — marker included — into the settle's locked read.
    pool.connection.payload = json_of(reserved)

    settled = await store.settle_pending_fire(schedule.schedule_id, "tok-1", run_id="run-1")
    assert settled is not None
    assert settled.last_run_id == "run-1"
    assert settled.runs_so_far == 1
    assert len(pool.connection.executed) == 2
    assert all("UPDATE schedules" in query for query, _args in pool.connection.executed)


async def test_postgres_reservation_and_settlement_return_none_for_missing_rows() -> None:
    from maistro.scheduling.pg_store import PgScheduleStore

    pool = _FakePool(None)
    store = PgScheduleStore(pool)  # type: ignore[arg-type]

    assert await store.reserve_fire("missing", fire_id="tok-1") is None
    assert await store.settle_pending_fire("missing", "tok-1", run_id=None) is None
    assert pool.connection.executed == []


# --- the due cursor without a fire (#1199) ------------------------------------


async def test_record_fire_without_a_fired_at_moves_only_the_due_cursor(
    store: ScheduleStore,
) -> None:
    """An evaluation that fired nothing still learned when the next occurrence
    is. Recording that must not stamp `last_fired_at` — that cursor is where
    enumeration resumes, and moving it for a fire that did not happen would
    skip whatever it moved past."""
    schedule = await store.put(
        _schedule(last_fired_at=NOON - timedelta(hours=1), last_run_id="run-0", runs_so_far=1)
    )
    advanced = await store.record_fire(
        schedule.schedule_id,
        fired_at=None,
        run_id=None,
        next_due_at=NOON + timedelta(hours=1),
        fires=0,
    )
    assert advanced is not None
    assert advanced.last_fired_at == NOON - timedelta(hours=1)
    assert advanced.last_run_id == "run-0"
    assert advanced.runs_so_far == 1
    assert advanced.next_due_at == NOON + timedelta(hours=1)
    reloaded = await store.get(schedule.schedule_id)
    assert reloaded is not None
    assert reloaded.last_fired_at == NOON - timedelta(hours=1)
    assert reloaded.next_due_at == NOON + timedelta(hours=1)
    # ...and `due()` reads the recorded cursor: not before it, yes at it.
    assert await store.due(now=NOON) == []
    assert [s.schedule_id for s in await store.due(now=NOON + timedelta(hours=1))] == [
        schedule.schedule_id
    ]


async def test_an_older_occurrence_cannot_regress_the_link(store: ScheduleStore) -> None:
    """The stored linkage belongs to the newest consumed occurrence, and a
    stale replica's write does not change which occurrence that is (#1269).

    Two replicas can hold different cursor snapshots; the store serializes
    their writes, but serialization alone lets the stale one land second and
    overwrite a newer winner's `last_run_id` with its older Run — the pointer
    `_canonical_active_run` consults when it decides whether overlap policy
    applies. An occurrence older than the recorded cursor therefore moves the
    counters (its fire was real) while the linkage stays with the newer
    occurrence; an equal or newer occurrence advances exactly as before.
    """
    schedule = await store.put(_schedule())
    await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON + timedelta(hours=1),
        run_id="run-newer",
        next_due_at=NOON + timedelta(hours=2),
    )

    stale = await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON,
        run_id="run-older",
        next_due_at=NOON + timedelta(hours=1),
    )

    assert stale is not None
    assert stale.last_fired_at == NOON + timedelta(hours=1)
    assert stale.last_run_id == "run-newer"
    assert stale.runs_so_far == 2
    # Persisted, not just returned: the next replica to read the row must see
    # the newer link too.
    reloaded = await store.get(schedule.schedule_id)
    assert reloaded is not None
    assert reloaded.last_fired_at == NOON + timedelta(hours=1)
    assert reloaded.last_run_id == "run-newer"

    # A write at the recorded cursor itself is not stale: the common crash
    # recovery re-stamps the occurrence that already holds the link.
    equal = await store.record_fire(
        schedule.schedule_id,
        fired_at=NOON + timedelta(hours=1),
        run_id="run-newer",
        next_due_at=NOON + timedelta(hours=2),
    )
    assert equal is not None
    assert equal.last_run_id == "run-newer"
    assert equal.last_fired_at == NOON + timedelta(hours=1)


# --- write serialization (#1199) ----------------------------------------------


async def test_concurrent_record_fire_on_one_store_does_not_lose_an_increment(
    store: ScheduleStore,
) -> None:
    """A tick and a manual fire advancing the same cursor at once.

    Both used to be reachable on SQLite as a read, a model copy, and a write
    with nothing between the read and the write — so two callers interleaving
    at the awaits both read `runs_so_far = n` and both wrote `n + 1`. The
    counter is what `max_runs` exhaustion is computed from, and the same lost
    update dropped the other caller's `last_run_id` and `next_due_at`.
    """
    schedule = await store.put(_schedule(name="hourly"))

    callers = 8
    await asyncio.gather(
        *(
            store.record_fire(
                schedule.schedule_id,
                fired_at=NOON + timedelta(minutes=n),
                run_id=f"run-{n}",
                next_due_at=NOON + timedelta(hours=n + 1),
            )
            for n in range(callers)
        )
    )

    final = await store.get(schedule.schedule_id)
    assert final is not None
    assert final.runs_so_far == callers
    # The cursors that survive are the newest occurrence's, not whoever's
    # write happened to land last: serialization lets a replica holding a
    # stale snapshot commit after a newer one (#1269), so `_advance` accepts
    # a linkage only from an occurrence at or past the stored cursor. Link
    # and due stamp stay a pair — both from the same newest write — while
    # every caller's increment is counted.
    assert final.last_run_id is not None
    winner = int(final.last_run_id.removeprefix("run-"))
    assert final.last_fired_at == NOON + timedelta(minutes=winner)
    assert final.next_due_at == NOON + timedelta(hours=winner + 1)


async def test_concurrent_put_and_record_fire_on_one_sqlite_connection(tmp_path) -> None:
    """Every SQLite writer goes through the one write-critical section.

    `put` and `delete` are locked too, not only `record_fire`: SQLite opens a
    transaction implicitly on a connection's first DML statement, so a `put`
    left mid-flight across an `await` would make `record_fire`'s own `BEGIN
    IMMEDIATE` raise "cannot start a transaction within a transaction" rather
    than merely race with it. Forces the interleaving deterministically: the
    connection's `commit()` is paused after `put`'s INSERT has executed and
    `record_fire` is started inside that window.
    """
    conn = await aiosqlite.connect(tmp_path / "put-vs-fire.db")
    try:
        store = SqliteScheduleStore(conn)
        await store.ensure_schema()
        schedule = await store.put(_schedule(name="hourly"))

        paused_before_commit = asyncio.Event()
        release_commit = asyncio.Event()
        real_commit = conn.commit

        async def commit_after_release() -> None:
            paused_before_commit.set()
            await release_commit.wait()
            await real_commit()

        conn.commit = commit_after_release  # type: ignore[method-assign]
        put_task = asyncio.ensure_future(store.put(_schedule(name="other")))
        try:
            await paused_before_commit.wait()
            fire_task = asyncio.ensure_future(
                store.record_fire(
                    schedule.schedule_id,
                    fired_at=NOON,
                    run_id="run-1",
                    next_due_at=NOON + timedelta(hours=1),
                )
            )
            await asyncio.sleep(0)
            release_commit.set()
            _, advanced = await asyncio.gather(put_task, fire_task)
        finally:
            conn.commit = real_commit  # type: ignore[method-assign]

        assert advanced is not None and advanced.runs_so_far == 1
        reloaded = await store.get(schedule.schedule_id)
        assert reloaded is not None and reloaded.last_run_id == "run-1"
        assert len(await store.list_for_project(workspace_id="w1", project_id="p1")) == 2
    finally:
        await conn.close()


async def test_sqlite_record_fire_from_two_connections_does_not_lose_an_increment(
    tmp_path,
) -> None:
    """The cross-process half: two connections to one file, which is what a
    manual fire from a second process looks like. The in-process lock cannot
    see the other connection; `BEGIN IMMEDIATE` taking SQLite's write lock
    before the read is what makes the second connection wait instead of
    reading a count it is about to overwrite."""
    path = tmp_path / "two-writers.db"
    async with aiosqlite.connect(path) as first, aiosqlite.connect(path) as second:
        store_a = SqliteScheduleStore(first)
        await store_a.ensure_schema()
        store_b = SqliteScheduleStore(second)
        schedule = await store_a.put(_schedule(name="hourly"))

        callers = 6
        await asyncio.gather(
            *(
                (store_a if n % 2 else store_b).record_fire(
                    schedule.schedule_id,
                    fired_at=NOON + timedelta(minutes=n),
                    run_id=f"run-{n}",
                    next_due_at=NOON + timedelta(hours=n + 1),
                )
                for n in range(callers)
            )
        )

        final = await store_a.get(schedule.schedule_id)
        assert final is not None and final.runs_so_far == callers


async def test_a_failed_sqlite_write_rolls_back_and_frees_the_critical_section(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that raises inside the critical section must leave nothing
    behind: not a half-applied row, and not an open transaction that would
    make the next writer's `BEGIN IMMEDIATE` fail."""
    async with aiosqlite.connect(tmp_path / "rollback.db") as conn:
        store = SqliteScheduleStore(conn)
        await store.ensure_schema()
        schedule = await store.put(_schedule(name="hourly"))

        async def refuse(_schedule: Schedule) -> None:
            raise RuntimeError("disk said no")

        monkeypatch.setattr(store, "_upsert", refuse)
        with pytest.raises(RuntimeError, match="disk said no"):
            await store.record_fire(
                schedule.schedule_id,
                fired_at=NOON,
                run_id="run-1",
                next_due_at=NOON + timedelta(hours=1),
            )
        monkeypatch.undo()

        untouched = await store.get(schedule.schedule_id)
        assert untouched is not None and untouched.runs_so_far == 0
        advanced = await store.record_fire(
            schedule.schedule_id,
            fired_at=NOON,
            run_id="run-1",
            next_due_at=NOON + timedelta(hours=1),
        )
        assert advanced is not None and advanced.runs_so_far == 1


# --- put keeps the recorded cursors (Codex, #1199) ---------------------------


async def test_put_keeps_the_cursors_record_fire_wrote(store: ScheduleStore) -> None:
    """A definition refresh is read-then-put with an await between the halves.
    A fire that lands in that gap must survive the stale copy being written:
    `put` keeps the row's cursors and returns the row as stored."""
    schedule = await store.put(_schedule(name="before"))
    await store.record_fire(
        schedule.schedule_id, fired_at=NOON, run_id="run-1", next_due_at=NOON + timedelta(hours=1)
    )

    stale = schedule.model_copy(update={"name": "after"})
    returned = await store.put(stale)

    loaded = await store.get(schedule.schedule_id)
    assert loaded is not None and loaded.name == "after", "the definition is the caller's"
    assert loaded.runs_so_far == 1, "the fire count is the store's"
    assert loaded.last_fired_at == NOON
    assert loaded.last_run_id == "run-1"
    assert loaded.next_due_at == NOON + timedelta(hours=1)
    assert loaded.created_at == schedule.created_at
    assert returned == loaded, "put returns the row as stored, cursors included"


async def test_put_with_a_new_recurrence_clears_the_due_cursor(store: ScheduleStore) -> None:
    """The recorded due moment was computed under the old rule; `due()` reads
    an empty cursor as "evaluate now", and the enumeration cursor still
    bounds what that evaluation may fire."""
    schedule = await store.put(_schedule(name="hourly"))
    await store.record_fire(
        schedule.schedule_id, fired_at=NOON, run_id="run-1", next_due_at=NOON + timedelta(hours=1)
    )

    rescheduled = await store.put(schedule.model_copy(update={"cron": "*/5 * * * *"}))

    assert rescheduled.next_due_at is None
    assert rescheduled.last_fired_at == NOON and rescheduled.runs_so_far == 1
    assert [s.schedule_id for s in await store.due(now=NOON)] == [schedule.schedule_id]


async def test_put_on_a_new_row_stores_the_supplied_cursors(store: ScheduleStore) -> None:
    """Only an existing row has cursors to keep; an imported schedule keeps
    its history."""
    imported = await store.put(
        _schedule(runs_so_far=4, last_run_id="run-4", last_fired_at=NOON, next_due_at=None)
    )
    loaded = await store.get(imported.schedule_id)
    assert loaded is not None
    assert (loaded.runs_so_far, loaded.last_run_id, loaded.last_fired_at) == (4, "run-4", NOON)


async def test_a_due_cursor_write_counts_no_fire_by_default(store: ScheduleStore) -> None:
    """`fires` follows `fired_at` when omitted: nothing consumed, nothing
    counted, so a caller recording only the due cursor cannot spend a
    bounded schedule's run."""
    schedule = await store.put(_schedule(max_runs=1))
    recorded = await store.record_fire(
        schedule.schedule_id, fired_at=None, run_id=None, next_due_at=NOON + timedelta(hours=1)
    )
    assert recorded is not None and recorded.runs_so_far == 0 and recorded.enabled is True
    assert recorded.next_due_at == NOON + timedelta(hours=1)

    fired = await store.record_fire(
        schedule.schedule_id, fired_at=NOON, run_id="run-1", next_due_at=None
    )
    assert fired is not None and fired.runs_so_far == 1, "a consumed occurrence is one fire"


async def test_sqlite_schedule_store_on_its_own_connection_waits_for_a_sibling_writer(
    tmp_path,
) -> None:
    """Production gives the schedule store its own connection (#1199), so a
    sibling store paused between DML and commit on the spine connection is a
    writer to wait for, not a transaction to collide with or roll back."""
    path = tmp_path / "own-connection.db"
    async with aiosqlite.connect(path) as spine, aiosqlite.connect(path) as own:
        store = SqliteScheduleStore(own)
        await store.ensure_schema()
        schedule = await store.put(_schedule(name="hourly"))
        await spine.execute("CREATE TABLE sibling (k TEXT PRIMARY KEY)")
        await spine.commit()

        # The sibling: DML issued, commit not yet — the window a
        # `SqliteRunStore.create_run` leaves open across its await.
        await spine.execute("BEGIN IMMEDIATE")
        await spine.execute("INSERT INTO sibling (k) VALUES ('run-1')")

        fire = asyncio.ensure_future(
            store.record_fire(
                schedule.schedule_id,
                fired_at=NOON,
                run_id="run-1",
                next_due_at=NOON + timedelta(hours=1),
            )
        )
        await asyncio.sleep(0.05)
        assert not fire.done(), "held at SQLite's write lock, not failed"
        await spine.commit()

        advanced = await fire
        assert advanced is not None and advanced.runs_so_far == 1
        async with spine.execute("SELECT k FROM sibling") as cursor:
            assert await cursor.fetchall() == [("run-1",)], "the sibling's write survived"


async def test_sqlite_schedule_store_sharing_a_sibling_connection_collides(tmp_path) -> None:
    """The contrast, and why the container opens the extra connection: on the
    sibling's own connection the schedule store's `BEGIN IMMEDIATE` fails
    inside that sibling's transaction, and its rollback would be the
    sibling's. The failure is loud and the sibling's row is not rolled back
    by the schedule store, because the store never began."""
    async with aiosqlite.connect(tmp_path / "shared.db") as conn:
        store = SqliteScheduleStore(conn)
        await store.ensure_schema()
        schedule = await store.put(_schedule(name="hourly"))
        await conn.execute("CREATE TABLE sibling (k TEXT PRIMARY KEY)")
        await conn.commit()

        await conn.execute("BEGIN IMMEDIATE")
        await conn.execute("INSERT INTO sibling (k) VALUES ('run-1')")
        with pytest.raises(aiosqlite.OperationalError, match="within a transaction"):
            await store.record_fire(
                schedule.schedule_id, fired_at=NOON, run_id="run-1", next_due_at=None
            )


async def test_schedule_store_mutation_contracts() -> None:
    """Exact contracts for kw-only signatures, reserve/settle/advance math, and commit cancellation."""
    kw = inspect.Parameter.KEYWORD_ONLY
    for cls in (ScheduleStore, InMemoryScheduleStore, SqliteScheduleStore):
        assert inspect.signature(cls.list_for_project).parameters["workspace_id"].kind is kw
        assert inspect.signature(cls.due).parameters["now"].kind is kw
        assert inspect.signature(cls.record_fire).parameters["fired_at"].kind is kw
        assert inspect.signature(cls.record_fire).parameters["disable"].default is False
        assert inspect.signature(cls.reserve_fire).parameters["fires"].default == 1
        assert inspect.signature(cls.settle_pending_fire).parameters["run_id"].kind is kw

    assert inspect.signature(_reserve).parameters["fires"].kind is kw
    assert inspect.signature(_settle_pending).parameters["run_id"].kind is kw
    assert inspect.signature(_advance).parameters["fired_at"].kind is kw
    assert inspect.signature(_advanced_cursors).parameters["fired_at"].kind is kw
    assert inspect.signature(_is_due).parameters["now"].kind is kw
    assert _MAX_RECOVERED_OCCURRENCES == 1024

    # L190: (1 + 1) + 2 = 4 <= 5 succeeds, whereas (1 + 1) << 2 = 8 > 5 would raise
    base = _schedule(runs_so_far=1, max_runs=5)
    r1 = _reserve(base, fires=1, fire_id="f-1")
    r2 = _reserve(r1, fires=2, fire_id="f-2")
    assert len(r2.pending_fires) == 2

    # L220 & L223: exact fire_id lookup + exact filtering
    p_b = PendingFire(fire_id="b", fires=1, stamped_at=NOON, updated_at_before=NOON)
    p_c = PendingFire(fire_id="c", fires=2, stamped_at=NOON, updated_at_before=NOON)
    s_bc = _schedule(pending_fires=(p_b, p_c), runs_so_far=0, max_runs=None)
    settled_c = _settle_pending(s_bc, "c", run_id="run-c")
    assert settled_c is not None
    assert settled_c.runs_so_far == 2
    assert settled_c.enabled is True
    assert [m.fire_id for m in settled_c.pending_fires] == ["b"]

    s_cb = _schedule(pending_fires=(p_c, p_b), runs_so_far=0, max_runs=5)
    settled_b = _settle_pending(s_cb, "b", run_id="run-b")
    assert settled_b is not None
    assert settled_b.runs_so_far == 1
    assert settled_b.enabled is True
    assert [m.fire_id for m in settled_b.pending_fires] == ["c"]

    # L226: exhaustion when > max_runs AND when == max_runs outside small-int cache
    s_over = _schedule(pending_fires=(p_c,), runs_so_far=2, max_runs=3)
    settled_over = _settle_pending(s_over, "c", run_id="run-over")
    assert settled_over is not None and settled_over.enabled is False

    s_big = _schedule(pending_fires=(p_b,), runs_so_far=299, max_runs=300)
    settled_big = _settle_pending(s_big, "b", run_id="run-big")
    assert settled_big is not None and settled_big.enabled is False

    # L241: updated_at == marker.stamped_at restores updated_at_before ONLY on exact equality
    t_before = NOON - timedelta(minutes=10)
    t_stamp = NOON
    m_eq = PendingFire(fire_id="m", fires=1, stamped_at=t_stamp, updated_at_before=t_before)
    s_later = _schedule(pending_fires=(m_eq,), updated_at=t_stamp + timedelta(seconds=1))
    rel_later = _settle_pending(s_later, "m", run_id=None)
    assert rel_later is not None and rel_later.updated_at != t_before

    s_earlier = _schedule(pending_fires=(m_eq,), updated_at=t_stamp - timedelta(seconds=1))
    rel_earlier = _settle_pending(s_earlier, "m", run_id=None)
    assert rel_earlier is not None and rel_earlier.updated_at != t_before

    # L299, L300, L301, L302, L309, L312: _advance recovered math, cap, exhaustion, and equal fired_at
    t1 = NOON - timedelta(hours=4)
    t2 = NOON - timedelta(hours=3)
    t3 = NOON - timedelta(hours=2)
    t4 = NOON - timedelta(hours=1)
    s_adv = _schedule(
        runs_so_far=2,
        max_runs=10,
        last_fired_at=NOON,
        last_run_id="run-old",
        recovered_occurrences=frozenset({t1, t2}),
    )
    adv = _advance(
        s_adv,
        fired_at=datetime(2026, 8, 21, 12, 0, tzinfo=UTC),
        run_id="run-same-ts",
        next_due_at=NOON + timedelta(hours=1),
        fires=1,
        disable=False,
        recovered=frozenset({t2, t3, t4}),
    )
    assert adv.runs_so_far == 5  # 2 + 1 + len({t3, t4})
    assert adv.recovered_occurrences == frozenset({t1, t2, t3, t4})
    assert adv.last_run_id == "run-same-ts"
    assert adv.enabled is True

    adv_later = _advance(
        s_adv,
        fired_at=NOON + timedelta(minutes=1),
        run_id="run-newer",
        next_due_at=NOON + timedelta(hours=2),
        fires=2,
        disable=False,
    )
    assert adv_later.last_run_id == "run-newer"
    assert adv_later.last_fired_at == NOON + timedelta(minutes=1)

    adv_over = _advance(
        _schedule(runs_so_far=2, max_runs=3),
        fired_at=NOON,
        run_id="run-x",
        next_due_at=NOON + timedelta(hours=1),
        fires=2,
        disable=False,
    )
    assert adv_over.enabled is False

    adv_big = _advance(
        _schedule(runs_so_far=299, max_runs=300),
        fired_at=NOON,
        run_id="run-300",
        next_due_at=NOON + timedelta(hours=1),
        fires=1,
        disable=False,
    )
    assert adv_big.enabled is False

    # Cap at exact 1024 newest occurrences
    many = frozenset(NOON + timedelta(minutes=i) for i in range(1025))
    adv_capped = _advance(
        _schedule(),
        fired_at=None,
        run_id=None,
        next_due_at=None,
        fires=0,
        disable=False,
        recovered=many,
    )
    assert len(adv_capped.recovered_occurrences) == 1024
    assert NOON not in adv_capped.recovered_occurrences

    # L375: cron ordering > (kills != -> <)
    stored_cron = _schedule(cron="0 * * * *", next_due_at=NOON)
    updated_cron = stored_cron.model_copy(update={"cron": "5 * * * *"})
    assert _merged(stored_cron, updated_cron).next_due_at is None

    # L416: exact non-interned equality in InMemoryScheduleStore.list_for_project
    mem = InMemoryScheduleStore()
    await mem.put(_schedule(workspace_id="ws-a", project_id="proj-b"))
    await mem.put(_schedule(workspace_id="ws-b", project_id="proj-a"))
    s_b = await mem.put(_schedule(workspace_id="ws-b", project_id="proj-b"))
    await mem.put(_schedule(workspace_id="ws-c", project_id="proj-b"))
    ws_q = "".join(["ws", "-", "b"])
    proj_q = "".join(["proj", "-", "b"])
    listed = await mem.list_for_project(workspace_id=ws_q, project_id=proj_q)
    assert [s.schedule_id for s in listed] == [s_b.schedule_id]

    # L549, L551, L555, L557: _resolved_commit failure with and without cancellation
    class _FailingConn:
        def __init__(self, *, cancel_before_fail: bool = False) -> None:
            self.rolled_back = False
            self.cancel_before_fail = cancel_before_fail
            self.commit_started = asyncio.Event()
            self.release_commit = asyncio.Event()

        async def commit(self) -> None:
            self.commit_started.set()
            if self.cancel_before_fail:
                await self.release_commit.wait()
            raise RuntimeError("disk full")

        async def rollback(self) -> None:
            self.rolled_back = True

    conn_fail = _FailingConn()
    sqlite_fail = SqliteScheduleStore(conn_fail)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="disk full"):
        await sqlite_fail._resolved_commit()
    assert conn_fail.rolled_back is True

    conn_cancel = _FailingConn(cancel_before_fail=True)
    sqlite_cancel = SqliteScheduleStore(conn_cancel)  # type: ignore[arg-type]
    task = asyncio.create_task(sqlite_cancel._resolved_commit())
    await conn_cancel.commit_started.wait()
    task.cancel()
    await asyncio.sleep(0)
    conn_cancel.release_commit.set()
    with pytest.raises(asyncio.CancelledError) as cancel_exc:
        await task
    assert isinstance(cancel_exc.value.__cause__, RuntimeError)
    assert conn_cancel.rolled_back is True
