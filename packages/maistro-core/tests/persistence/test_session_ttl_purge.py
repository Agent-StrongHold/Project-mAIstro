"""Session TTL is enforced by deletion, not only by a read filter (M3).

Both SQL session stores implemented TTL as `timestamp > cutoff` in
`get_history` and never issued a DELETE. Expired conversation content was
therefore hidden from reads but retained forever: the table grew without
bound and user messages outlived their stated lifetime. The only DELETE was
session-id-scoped and nothing scheduled called it.

`security/pg_strikes.py:187-190` already had the right shape — clear the
expired window as part of the normal path rather than deferring to a sweeper
that does not exist.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import aiosqlite
import pytest

from maistro.persistence.pg_sessions import _APPEND_PURGE_MIN_INTERVAL_S, PgSessionStore
from maistro.persistence.sqlite_sessions import SqliteSessionStore


@pytest.fixture
async def store():
    conn = await aiosqlite.connect(":memory:")
    st = SqliteSessionStore(conn, ttl_seconds=100)
    await st.ensure_schema()
    yield st
    await conn.close()


async def _row_count(store: SqliteSessionStore) -> int:
    cursor = await store._conn.execute("SELECT COUNT(*) FROM sessions")
    (n,) = await cursor.fetchone()
    return int(n)


async def _insert_at(store: SqliteSessionStore, session_id: str, seq: int, ts: float) -> None:
    await store._conn.execute(
        "INSERT INTO sessions (session_id, seq, role, content, timestamp) VALUES (?, ?, ?, ?, ?)",
        (session_id, seq, "user", "secret message", ts),
    )
    await store._conn.commit()


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_expired_rows_are_deleted_not_merely_hidden(store: SqliteSessionStore) -> None:
    """The core of M3. Fails without the fix: the row is invisible but present.

    Asserting on the row count rather than on `get_history` is the whole
    point — `get_history` filtered correctly *before* the fix too, so a test
    written against it would pass either way and prove nothing.
    """
    await _insert_at(store, "s1", 0, time.time() - 10_000)  # long expired

    assert await _row_count(store) == 1
    assert await store.get_history("s1") == [], "read filter was already working"

    removed = await store.purge_expired()

    assert removed == 1
    assert await _row_count(store) == 0, "expired content was retained on disk"


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_live_rows_survive_the_purge(store: SqliteSessionStore) -> None:
    """Control: the purge must not be a `DELETE FROM sessions`."""
    await _insert_at(store, "s1", 0, time.time())

    await store.purge_expired()

    assert await _row_count(store) == 1
    assert len(await store.get_history("s1")) == 1


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_append_purges_inline(store: SqliteSessionStore) -> None:
    """A purge method nothing calls repeats the original defect.

    The finding is not "there is no DELETE statement" — it is that nothing
    ever deletes. Adding an unreferenced `purge_expired()` would have left
    that exactly as true, so the purge has to run on the normal path.
    """
    await _insert_at(store, "old", 0, time.time() - 10_000)
    assert await _row_count(store) == 1

    await store.append_messages("new", [{"role": "user", "content": "hi"}])

    remaining = await store._conn.execute("SELECT session_id FROM sessions")
    ids = {r[0] for r in await remaining.fetchall()}
    assert ids == {"new"}, f"expired row survived an append: {ids}"


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_purge_respects_an_explicit_ttl(store: SqliteSessionStore) -> None:
    await _insert_at(store, "s1", 0, time.time() - 50)

    assert await store.purge_expired(ttl_seconds=1_000) == 0
    assert await store.purge_expired(ttl_seconds=10) == 1


@pytest.fixture(params=["sqlite", "postgres"])
async def turn_store(request: pytest.FixtureRequest, pg_pool: Any) -> AsyncIterator[Any]:
    if request.param == "sqlite":
        conn = await aiosqlite.connect(":memory:")
        st = SqliteSessionStore(conn, ttl_seconds=3600)
        await st.ensure_schema()
        try:
            yield st
        finally:
            await conn.close()
        return
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    yield PgSessionStore(pg_pool, ttl_seconds=3600)


async def _age_session(store: Any, session_id: str, seconds: float) -> None:
    if isinstance(store, PgSessionStore):
        async with store._pool.acquire() as conn:
            for table in ("sessions", "session_turns"):
                await conn.execute(
                    f"UPDATE {table} SET timestamp = timestamp - make_interval(secs => $2) "
                    "WHERE session_id = $1",
                    session_id,
                    seconds,
                )
        return
    for table in ("sessions", "session_turns"):
        await store._conn.execute(
            f"UPDATE {table} SET timestamp = timestamp - ? WHERE session_id = ?",
            (seconds, session_id),
        )
    await store._conn.commit()


async def _session_ids(store: Any, table: str) -> set[str]:
    query = f"SELECT session_id FROM {table}"
    if isinstance(store, PgSessionStore):
        async with store._pool.acquire() as conn:
            return {r["session_id"] for r in await conn.fetch(query)}
    cursor = await store._conn.execute(query)
    return {r[0] for r in await cursor.fetchall()}


def _let_the_append_purge_interval_elapse(store: Any) -> None:
    """Move a PgSessionStore past its append-purge interval.

    PgSessionStore drives retention from `append_messages` at most once per
    `_APPEND_PURGE_MIN_INTERVAL_S` per store, so that a busy deployment does
    not scan for expired rows on every turn. The first append of a store's
    life takes that slot. Rewinding the store's record of its last purge is
    the same as the interval passing, without the test sleeping through it.
    The SQLite twin purges on every append and needs nothing.
    """
    if isinstance(store, PgSessionStore):
        store._last_append_purge_mono -= _APPEND_PURGE_MIN_INTERVAL_S


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
async def test_append_past_the_ttl_deletes_expired_messages_and_turn_markers(
    turn_store: Any,
) -> None:
    """The retention inventory records sessions and session_turns as ttl_purge
    driven by append_messages (#325). This is the evidence for that entry, on
    the SQLite twin and on PgSessionStore, the store the PostgreSQL container
    wires: an ordinary append removes rows past the TTL from both tables. On
    PostgreSQL "an ordinary append" means the first one after the store's
    append-purge interval, which is what the helper above stands in for.
    """
    await turn_store.append_messages("old", [{"role": "user", "content": "hi"}], turn_id="t-old")
    await _age_session(turn_store, "old", 7200)
    assert await _session_ids(turn_store, "sessions") == {"old"}
    assert await _session_ids(turn_store, "session_turns") == {"old"}
    _let_the_append_purge_interval_elapse(turn_store)

    await turn_store.append_messages("new", [{"role": "user", "content": "yo"}], turn_id="t-new")

    assert await _session_ids(turn_store, "sessions") == {"new"}
    assert await _session_ids(turn_store, "session_turns") == {"new"}


@pytest.mark.contract("behavioral")
@pytest.mark.scope("integration")
async def test_a_postgres_append_inside_the_interval_leaves_the_purge_to_the_next_one(
    pg_pool: Any,
) -> None:
    """The other side of the interval: an append that arrives inside it does
    not purge, the expired rows stay hidden from reads meanwhile, and an
    explicit `purge_expired` is never subject to the interval.
    """
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    store = PgSessionStore(pg_pool, ttl_seconds=3600)
    await store.append_messages("old", [{"role": "user", "content": "hi"}], turn_id="t-old")
    await _age_session(store, "old", 7200)

    await store.append_messages("new", [{"role": "user", "content": "yo"}], turn_id="t-new")

    assert await _session_ids(store, "sessions") == {"old", "new"}
    assert await store.get_history("old") == [], "expired rows must stay hidden from reads"

    assert await store.purge_expired() == 1
    assert await _session_ids(store, "sessions") == {"new"}
    assert await _session_ids(store, "session_turns") == {"new"}


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_a_purge_publishes_the_conversation_tables_stored_volume(
    store: SqliteSessionStore,
) -> None:
    """The TTL is driven inline on every append, so a TTL silently widened to
    never-expire would look identical to a healthy one in delete counts. The
    stored level of `sessions` and `session_turns`, and how far back the
    retained conversation reaches, is what actually shows the TTL enforcing
    itself (#325)."""
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import (
        retention_oldest_record_timestamp,
        retention_table_rows,
    )

    def _series(metric: Any, table: str) -> list[float]:
        return [
            float(s["value"])
            for s in metric.collect()
            if s.get("labels", {}) == {"table": table, "backend": "sqlite"}
        ]

    retention_health._LAST_PROBE.clear()
    fresh_ts = time.time() - 10
    await _insert_at(store, "s1", 0, time.time() - 10_000)  # expired
    await _insert_at(store, "s1", 1, fresh_ts)  # retained

    await store.purge_expired()

    assert _series(retention_table_rows, "sessions") == [1.0]
    assert _series(retention_oldest_record_timestamp, "sessions") == [pytest.approx(fresh_ts)]
    # `session_turns` is purged by the same call and publishes alongside.
    assert _series(retention_table_rows, "session_turns") == [0.0]
    assert _series(retention_oldest_record_timestamp, "session_turns") == []


class _HealthFakePool:
    """The sliver of asyncpg.Pool the post-purge health probe touches.

    Answers the existence check, the count/oldest scan and the size probe with
    the shapes asyncpg really returns — in particular `MIN(timestamp)` over a
    TIMESTAMPTZ column, which arrives as a `datetime`, never a float.
    """

    def __init__(self, oldest: datetime) -> None:
        self._oldest = oldest

    def acquire(self) -> Any:
        oldest = self._oldest

        class _Conn:
            async def execute(self, query: str, *args: object) -> str:
                return "DELETE 0"

            def transaction(self) -> Any:
                return _Acquire()

            async def fetchrow(self, query: str, *args: object) -> Any:
                if "MAX(seq)" in query:
                    return {"next_seq": 0}
                if "to_regclass" in query:
                    return {"ok": True}
                if "pg_total_relation_size" in query:
                    return {"b": 8192}
                return {"n": 2, "oldest": oldest}

        class _Acquire:
            async def __aenter__(self) -> _Conn:
                return _Conn()

            async def __aexit__(self, *exc: object) -> bool:
                return False

        return _Acquire()


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_the_postgres_probe_decodes_timestamptz_as_datetime() -> None:
    """Migrations 005/023 type both conversation `timestamp` columns as
    TIMESTAMPTZ, which asyncpg returns as `datetime` objects. The probe's
    `unix_s` conversion floated one, caught the TypeError, and published no
    oldest-record series for tables that have one — the postgres twin of the
    SQLite volume test above."""
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import retention_oldest_record_timestamp

    oldest = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    store = PgSessionStore(_HealthFakePool(oldest))  # type: ignore[arg-type]
    retention_health._LAST_PROBE.clear()

    await store.purge_expired()

    samples = [
        float(s["value"])
        for s in retention_oldest_record_timestamp.collect()
        if s.get("labels", {}) == {"table": "sessions", "backend": "postgres"}
    ]
    assert samples == [pytest.approx(oldest.timestamp())]
    turns = [
        float(s["value"])
        for s in retention_oldest_record_timestamp.collect()
        if s.get("labels", {}) == {"table": "session_turns", "backend": "postgres"}
    ]
    assert turns == [pytest.approx(oldest.timestamp())]


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
async def test_a_postgres_append_publishes_the_stored_volume_after_commit() -> None:
    """Normal traffic drives retention through `append_messages`' inline
    `_purge_through` and never reaches `purge_expired`, so an append path that
    skips the probe deletes expired history while publishing nothing — and
    leaves the gauges stale until someone calls `purge_expired` by hand. The
    twin SQLite append publishes after its purge; the postgres append must
    publish after its transaction commits, too."""
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import retention_oldest_record_timestamp

    oldest = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    store = PgSessionStore(_HealthFakePool(oldest))  # type: ignore[arg-type]
    retention_health._LAST_PROBE.clear()

    await store.append_messages("s1", [{"role": "user", "content": "hi"}])

    samples = [
        float(s["value"])
        for s in retention_oldest_record_timestamp.collect()
        if s.get("labels", {}) == {"table": "sessions", "backend": "postgres"}
    ]
    assert samples == [pytest.approx(oldest.timestamp())]
