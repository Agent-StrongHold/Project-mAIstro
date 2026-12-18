"""Coverage for PgStrikeTracker / PgRateLimiter (mocked asyncpg pool boundary)."""

from __future__ import annotations

import inspect
import sys
import types
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest  # type: ignore[import-not-found]

from maistro.security.pg_strikes import LOCKOUT_DURATION, PgRateLimiter, PgStrikeTracker


class FakeRecord(dict):
    """Mimics asyncpg.Record: supports both ``row["x"]`` and ``row.get("x")``."""


class Call:
    def __init__(self, method: str, query: str, args: tuple[Any, ...]) -> None:
        self.method = method
        self.query = query
        self.args = args


class _TxnCtx:
    async def __aenter__(self) -> _TxnCtx:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


class FakeConnection:
    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._fetchrow_results: list[FakeRecord | None] = []
        #: `_read` joins the violation rows onto the record, so the fake needs
        #: `fetch` as well as `fetchrow` (#134). Defaults to empty rather than
        #: raising: most tests here assert the SQL a call emits, not the
        #: violations it reads back.
        self._fetch_results: list[list[FakeRecord]] = []

    def queue_fetchrow(self, row: dict[str, Any] | None) -> None:
        self._fetchrow_results.append(FakeRecord(row) if row is not None else None)

    def queue_fetch(self, rows: list[dict[str, Any]]) -> None:
        self._fetch_results.append([FakeRecord(r) for r in rows])

    async def fetchrow(self, query: str, *args: Any) -> FakeRecord | None:
        self.calls.append(Call("fetchrow", query, args))
        return self._fetchrow_results.pop(0) if self._fetchrow_results else None

    async def fetch(self, query: str, *args: Any) -> list[FakeRecord]:
        self.calls.append(Call("fetch", query, args))
        return self._fetch_results.pop(0) if self._fetch_results else []

    async def execute(self, query: str, *args: Any) -> None:
        self.calls.append(Call("execute", query, args))

    def transaction(self) -> _TxnCtx:
        return _TxnCtx()


class _AcquireCtx:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakeConnection:
        return self._conn

    async def __aexit__(self, *exc: Any) -> None:
        return None


class FakePool:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn
        self.execute_calls: list[str] = []

    def acquire(self) -> _AcquireCtx:
        return _AcquireCtx(self._conn)

    async def execute(self, query: str, *args: Any) -> None:
        self.execute_calls.append(query)

    async def fetchrow(self, query: str, *args: Any) -> FakeRecord | None:
        return await self._conn.fetchrow(query, *args)


def strike_row(**overrides: Any) -> dict[str, Any]:
    """A full `security_strikes` row.

    `_read` builds a `StrikeRecord` from every column, so a partial fixture row
    raises KeyError rather than testing anything (#134). Spelling the whole row
    out once also means a new column shows up here as one edit instead of eight
    silent gaps.
    """
    row: dict[str, Any] = {
        "user_id": "u1",
        "strike_count": 1,
        "scrutiny_level": "elevated",
        "locked_until": None,
        "disabled": False,
        "last_violation_at": None,
        "last_appeal": "",
        "last_appeal_at": None,
    }
    row.update(overrides)
    return row


@pytest.fixture
def conn() -> FakeConnection:
    return FakeConnection()


@pytest.fixture
def fake_pool(conn: FakeConnection) -> FakePool:
    return FakePool(conn)


@pytest.fixture
def patch_asyncpg(monkeypatch: pytest.MonkeyPatch, fake_pool: FakePool) -> FakePool:
    fake_asyncpg = types.ModuleType("asyncpg")

    async def create_pool(*args: Any, **kwargs: Any) -> FakePool:
        return fake_pool

    fake_asyncpg.create_pool = create_pool  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "asyncpg", fake_asyncpg)
    return fake_pool


async def test_get_pool_creates_and_caches_pool(
    patch_asyncpg: FakePool, fake_pool: FakePool
) -> None:
    tracker = PgStrikeTracker(db_url="postgres://x")
    pool1 = await tracker._get_pool()
    pool2 = await tracker._get_pool()
    assert pool1 is fake_pool
    assert pool2 is fake_pool
    assert tracker._pool is fake_pool


async def test_get_pool_raises_and_logs_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_asyncpg = types.ModuleType("asyncpg")

    async def create_pool(*args: Any, **kwargs: Any) -> FakePool:
        raise RuntimeError("connection refused")

    fake_asyncpg.create_pool = create_pool  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "asyncpg", fake_asyncpg)

    tracker = PgStrikeTracker(db_url="postgres://x")
    with pytest.raises(RuntimeError, match="connection refused"):
        await tracker._get_pool()


def test_init_uses_explicit_db_url_over_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://env")
    tracker = PgStrikeTracker(db_url="postgres://explicit")
    assert tracker._db_url == "postgres://explicit"


def test_init_falls_back_to_database_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DEPLOY_TARGET_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgres://env-db")
    tracker = PgStrikeTracker()
    assert tracker._db_url == "postgres://env-db"


def test_init_ignores_deploy_target_db_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DEPLOY_TARGET_DB_URL", "postgres://deploy-target")
    tracker = PgStrikeTracker()
    assert tracker._db_url is None


def test_rate_limiter_uses_database_url_and_ignores_deploy_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DEPLOY_TARGET_DB_URL", "postgres://deploy-target")
    limiter = PgRateLimiter()
    assert limiter._db_url is None

    monkeypatch.setenv("DATABASE_URL", "postgres://canonical")
    assert PgRateLimiter()._db_url == "postgres://canonical"


async def test_record_violation_first_strike_sets_elevated(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    # Twice: the upsert reads one row, then `_read` re-reads the escalated one.
    conn.queue_fetchrow(strike_row(strike_count=1))
    conn.queue_fetchrow(strike_row(strike_count=1))
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.record_violation(user_id="u1", flags=("flag_a",), detail="d")
    assert result.user_id == "u1"
    assert result.strike_count == 1
    assert result.scrutiny_level == "elevated"
    executed_queries = [c.query for c in conn.calls if c.method == "execute"]
    assert any("scrutiny_level='elevated'" in q for q in executed_queries)


async def test_record_violation_second_strike_locks_account(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow(strike_row(strike_count=2))
    conn.queue_fetchrow(strike_row(strike_count=2, scrutiny_level="locked"))
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.record_violation(user_id="u1", flags=("flag_a", "flag_b"))
    assert result.strike_count == 2
    executed_queries = [c.query for c in conn.calls if c.method == "execute"]
    assert any("scrutiny_level='locked'" in q for q in executed_queries)


async def test_record_violation_third_strike_disables_account(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow(strike_row(strike_count=3))
    conn.queue_fetchrow(strike_row(strike_count=3, scrutiny_level="disabled", disabled=True))
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.record_violation(user_id="u1", flags=("flag_a",))
    assert result.strike_count == 3
    assert result.disabled is True
    executed_queries = [c.query for c in conn.calls if c.method == "execute"]
    assert any("disabled=TRUE" in q for q in executed_queries)


async def test_record_violation_inserts_violation_row_with_truncated_detail(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow(strike_row(strike_count=1))
    conn.queue_fetchrow(strike_row(strike_count=1))
    tracker = PgStrikeTracker(db_url="postgres://x")
    long_detail = "x" * 2000
    await tracker.record_violation(
        user_id="u1", flags=("f",), boundary="tool_result", detail=long_detail
    )
    insert_calls = [
        c
        for c in conn.calls
        if c.method == "execute" and "INSERT INTO security_violations" in c.query
    ]
    assert len(insert_calls) == 1
    args = insert_calls[0].args
    assert args[0] == "u1"
    assert args[1] == ["f"]
    assert args[2] == "tool_result"
    assert args[3] == long_detail[:1000]
    assert len(args[3]) == 1000


async def test_get_returns_none_for_unknown_user(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.get("ghost")
    assert result is None


async def test_get_marks_disabled_user_as_locked(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow(strike_row(disabled=True, locked_until=None))
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.get("u1")
    assert result is not None
    assert result.is_locked is True


async def test_get_marks_user_with_future_lockout_as_locked(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    future = datetime.now(UTC) + timedelta(hours=1)
    conn.queue_fetchrow(strike_row(disabled=False, locked_until=future))
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.get("u1")
    assert result is not None
    assert result.is_locked is True


async def test_get_marks_user_with_expired_lockout_as_not_locked(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    past = datetime.now(UTC) - timedelta(hours=1)
    conn.queue_fetchrow(strike_row(disabled=False, locked_until=past))
    tracker = PgStrikeTracker(db_url="postgres://x")
    result = await tracker.get("u1")
    assert result is not None
    assert result.is_locked is False


async def test_is_locked_returns_false_for_unknown_user(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    tracker = PgStrikeTracker(db_url="postgres://x")
    assert await tracker.is_locked("ghost") is False


async def test_is_locked_returns_true_for_disabled_user(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow(strike_row(disabled=True, locked_until=None))
    tracker = PgStrikeTracker(db_url="postgres://x")
    assert await tracker.is_locked("u1") is True


async def test_unlock_returns_updated_record_and_preserves_elevated_state(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"user_id": "u1"})
    conn.queue_fetchrow(strike_row(strike_count=2, scrutiny_level="elevated", locked_until=None))
    tracker = PgStrikeTracker(db_url="postgres://x")

    record = await tracker.unlock("u1")

    assert record is not None
    assert record.locked_until is None
    assert record.scrutiny_level == "elevated"
    assert record.disabled is False
    assert any("locked_until = NULL" in call.query for call in conn.calls)


async def test_admin_lifecycle_unknown_user_returns_none(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    tracker = PgStrikeTracker(db_url="postgres://x")
    assert await tracker.unlock("ghost") is None
    assert await tracker.enable("ghost") is None
    assert await tracker.remove_strikes("ghost") is None


async def test_enable_clears_disabled_account(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"user_id": "u1"})
    conn.queue_fetchrow(strike_row(strike_count=3, scrutiny_level="elevated", disabled=False))
    tracker = PgStrikeTracker(db_url="postgres://x")

    record = await tracker.enable("u1")

    assert record is not None
    assert record.disabled is False
    assert record.scrutiny_level == "elevated"
    assert record.is_locked is False


async def test_remove_strikes_recalculates_and_preserves_disabled_at_two(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"user_id": "u1"})
    conn.queue_fetchrow(strike_row(strike_count=2, scrutiny_level="locked", disabled=True))
    tracker = PgStrikeTracker(db_url="postgres://x")

    record = await tracker.remove_strikes("u1", count=1)

    assert record is not None
    assert record.strike_count == 2
    assert record.scrutiny_level == "locked"
    assert record.disabled is True
    assert any(
        "GREATEST(0, strike_count - COALESCE($2, strike_count))" in call.query
        for call in conn.calls
    )


async def test_submit_appeal_persists_appeal_for_struck_user(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"user_id": "u1"})
    tracker = PgStrikeTracker(db_url="postgres://x")

    result = await tracker.submit_appeal("u1", "please review")

    assert result is True
    calls = [call for call in conn.calls if call.method == "fetchrow"]
    assert len(calls) == 1
    assert "last_appeal = $2" in calls[0].query
    assert "strike_count > 0" in calls[0].query
    assert calls[0].args == ("u1", "please review")


async def test_submit_appeal_refuses_without_strikes(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow(None)
    tracker = PgStrikeTracker(db_url="postgres://x")

    assert await tracker.submit_appeal("u1", "please review") is False


def test_lockout_duration_is_eight_hours() -> None:
    assert timedelta(hours=8) == LOCKOUT_DURATION


async def test_rate_limiter_get_pool_creates_and_caches(
    patch_asyncpg: FakePool, fake_pool: FakePool
) -> None:
    limiter = PgRateLimiter(db_url="postgres://x")
    pool1 = await limiter._get_pool()
    pool2 = await limiter._get_pool()
    assert pool1 is fake_pool
    assert pool2 is fake_pool


def test_rate_limiter_init_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DEPLOY_TARGET_DB_URL", raising=False)
    limiter = PgRateLimiter()
    assert limiter._db_url is None
    assert limiter._window_seconds == 60
    assert limiter._max_requests == 60


async def test_rate_limiter_check_and_record_allows_under_limit(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"count": 1})
    limiter = PgRateLimiter(db_url="postgres://x", max_requests=5)
    allowed, current = await limiter.check_and_record("key1")
    assert allowed is True
    assert current == 1


async def test_rate_limiter_check_and_record_blocks_over_limit(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"count": 10})
    limiter = PgRateLimiter(db_url="postgres://x", max_requests=5)
    allowed, current = await limiter.check_and_record("key1")
    assert allowed is False
    assert current == 10


async def test_rate_limiter_check_and_record_allows_exactly_at_limit(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"count": 5})
    limiter = PgRateLimiter(db_url="postgres://x", max_requests=5)
    allowed, current = await limiter.check_and_record("key1")
    assert allowed is True
    assert current == 5


async def test_rate_limiter_check_and_record_deletes_expired_windows(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"count": 1})
    limiter = PgRateLimiter(db_url="postgres://x")
    await limiter.check_and_record("key1")
    delete_calls = [
        c
        for c in conn.calls
        if c.method == "execute" and "DELETE FROM security_rate_limits" in c.query
    ]
    assert len(delete_calls) == 1


async def test_purge_publishes_the_violation_evidence_volume(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    """`security_violations` was the issue's named unbounded-evidence table:
    the purge publishes its stored level, size and oldest retained record, so
    a bounded mechanism nobody drives is visible in the level instead of
    invisible in a zero delete count (#325)."""
    from datetime import datetime as dt

    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import (
        retention_oldest_record_timestamp,
        retention_table_bytes,
        retention_table_rows,
    )

    retention_health._LAST_PROBE.clear()
    old = dt(2026, 8, 1, tzinfo=UTC)
    # The purge's RETURNING fetch, then the probe's to_regclass, sample row
    # (one retained violation at `old`), and size row.
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 1, "oldest": old})
    conn.queue_fetchrow({"b": 8192})
    tracker = PgStrikeTracker(db_url="postgres://x")
    assert await tracker.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC)) == 0

    def _series(metric: Any) -> list[float]:
        return [
            float(s["value"])
            for s in metric.collect()
            if s.get("labels", {}) == {"table": "security_violations", "backend": "postgres"}
        ]

    assert _series(retention_table_rows) == [1.0]
    assert _series(retention_table_bytes) == [8192.0]
    assert _series(retention_oldest_record_timestamp) == [pytest.approx(old.timestamp())]

    # Throttled per store: a second purge inside the interval probes nothing.
    probe_calls_before = len([c for c in conn.calls if c.method == "fetchrow"])
    conn.queue_fetch([])
    await tracker.purge_expired(before=dt(2026, 8, 3, tzinfo=UTC))
    assert len([c for c in conn.calls if c.method == "fetchrow"]) == probe_calls_before


async def test_the_two_security_stores_probe_independently(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    """The throttle ledger is per store: `PgStrikeTracker` and `PgRateLimiter`
    must not share a probe key, or a sweep loop driving both back-to-back
    starves whichever purges second — one of the two security tables'
    series would never publish, forever (#325).

    Ran against the shared-key regression: the limiter's purge below issued
    no probe queries at all and `security_rate_limits` published nothing,
    because the tracker's purge had just stamped the only key.
    """
    from datetime import datetime as dt

    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import retention_table_rows

    retention_health._LAST_PROBE.clear()
    old = dt(2026, 8, 1, tzinfo=UTC)
    # Tracker purge: RETURNING fetch, then its probe's to_regclass, sample
    # and size rows.
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 1, "oldest": old})
    conn.queue_fetchrow({"b": 8192})
    tracker = PgStrikeTracker(db_url="postgres://x")
    await tracker.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC))

    # Rate limiter purge, back-to-back in the same interval: its own probe
    # must still run (to_regclass, sample, size) — a shared key would
    # throttle it into publishing nothing.
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 2, "oldest": old})
    conn.queue_fetchrow({"b": 4096})
    limiter = PgRateLimiter(db_url="postgres://x")
    await limiter.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC))

    def _rows(table: str) -> list[float]:
        return [
            float(s["value"])
            for s in retention_table_rows.collect()
            if s.get("labels", {}) == {"table": table, "backend": "postgres"}
        ]

    assert _rows("security_violations") == [1.0]
    assert _rows("security_rate_limits") == [2.0]


async def test_the_limiter_purge_leaves_the_trackers_probe_slot_free(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    """Same contract, limiter-first ordering: the limiter's purge publishes
    under its own key, so the tracker's probe gate is untouched and a sweep
    loop that purges rate limits before strike violations still publishes
    `security_violations` every interval (#325).

    Ran against the miskeyed publication: the limiter's `min_interval_s=0`
    publish re-stamped `security:postgres`, the tracker's gate below saw a
    fresh probe and skipped sampling, so `security_violations` never
    published for as long as each sweep kept that ordering.
    """
    from datetime import datetime as dt

    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import retention_table_rows

    retention_health._LAST_PROBE.clear()
    old = dt(2026, 8, 1, tzinfo=UTC)
    # Rate limiter purge first: RETURNING fetch, then its probe's to_regclass,
    # sample and size rows.
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 2, "oldest": old})
    conn.queue_fetchrow({"b": 4096})
    limiter = PgRateLimiter(db_url="postgres://x")
    await limiter.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC))

    # Tracker purge, back-to-back in the same interval: its own gate must
    # still be due — a shared key would throttle it into publishing nothing.
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 1, "oldest": old})
    conn.queue_fetchrow({"b": 8192})
    tracker = PgStrikeTracker(db_url="postgres://x")
    await tracker.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC))

    def _rows(table: str) -> list[float]:
        return [
            float(s["value"])
            for s in retention_table_rows.collect()
            if s.get("labels", {}) == {"table": table, "backend": "postgres"}
        ]

    assert _rows("security_rate_limits") == [2.0]
    assert _rows("security_violations") == [1.0]


async def test_tracker_purge_rejects_a_nonpositive_limit(
    patch_asyncpg: FakePool,
) -> None:
    """The bounded batch is bounded: a nonpositive limit is a broken sweep
    loop, refused before any pool I/O."""
    from datetime import datetime as dt

    tracker = PgStrikeTracker(db_url="postgres://x")
    with pytest.raises(ValueError, match="limit must be positive"):
        await tracker.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC), limit=0)


async def test_limiter_purge_rejects_a_nonpositive_limit(
    patch_asyncpg: FakePool,
) -> None:
    """Same bounded-batch contract for the throttle ledger's purge."""
    from datetime import datetime as dt

    limiter = PgRateLimiter(db_url="postgres://x")
    with pytest.raises(ValueError, match="limit must be positive"):
        await limiter.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC), limit=0)


async def test_tracker_purge_legal_hold_compiles_the_held_scoped_query(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    """A legal hold scopes the DELETE in SQL — `user_id <> ALL($2::text[])`
    with the batch limit moved to $3 — so a held principal's violation
    evidence is never in the deleted set, whatever rows qualify by age
    (#325)."""
    from datetime import datetime as dt

    from maistro.observability import metrics as retention_health

    retention_health._LAST_PROBE.clear()
    # The purge's RETURNING fetch, then its probe's to_regclass/sample/size.
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 0, "oldest": None})
    conn.queue_fetchrow({"b": 0})
    before = dt(2026, 8, 2, tzinfo=UTC)
    tracker = PgStrikeTracker(db_url="postgres://x")
    await tracker.purge_expired(before=before, limit=250, legal_hold_user_ids=("held",))

    purges = [
        c
        for c in conn.calls
        if c.method == "fetch" and "DELETE FROM security_violations" in c.query
    ]
    assert len(purges) == 1
    assert "user_id <> ALL($2::text[])" in purges[0].query
    assert "LIMIT $3" in purges[0].query
    assert purges[0].args == (before.astimezone(UTC), ["held"], 250)


async def test_a_second_limiter_purge_inside_the_probe_interval_probes_nothing(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    """The throttle ledger's stored-volume probe is amortized like every
    other store's: two purges inside one interval sample the table once
    (#325)."""
    from datetime import datetime as dt

    from maistro.observability import metrics as retention_health

    retention_health._LAST_PROBE.clear()
    conn.queue_fetch([])
    conn.queue_fetchrow({"ok": True})
    conn.queue_fetchrow({"n": 0, "oldest": None})
    conn.queue_fetchrow({"b": 0})
    limiter = PgRateLimiter(db_url="postgres://x")
    await limiter.purge_expired(before=dt(2026, 8, 2, tzinfo=UTC))
    probes_after_first = len([c for c in conn.calls if c.method == "fetchrow"])
    assert probes_after_first >= 1

    # Inside the interval: the purge still runs, the probe does not.
    conn.queue_fetch([])
    await limiter.purge_expired(before=dt(2026, 8, 3, tzinfo=UTC))
    assert len([c for c in conn.calls if c.method == "fetchrow"]) == probes_after_first


async def test_pool_sizing_kwargs_and_keyword_only_contracts(
    monkeypatch: pytest.MonkeyPatch, fake_pool: FakePool
) -> None:
    pool_calls: list[dict[str, Any]] = []
    fake_asyncpg = types.ModuleType("asyncpg")

    async def create_pool(url: Any, **kwargs: Any) -> FakePool:
        pool_calls.append({"url": url, **kwargs})
        return fake_pool

    fake_asyncpg.create_pool = create_pool  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "asyncpg", fake_asyncpg)

    monkeypatch.delenv("MAISTRO_DB_STATEMENT_CACHE_SIZE", raising=False)
    tracker = PgStrikeTracker(db_url="postgres://strike")
    limiter = PgRateLimiter(db_url="postgres://limit")
    await tracker._get_pool()
    await limiter._get_pool()
    # The strike tracker names its prepared-statement cache size explicitly
    # (MAISTRO_DB_STATEMENT_CACHE_SIZE, default 100 — the driver's own
    # default), the same knob the shared persistence pool reads.
    assert pool_calls == [
        {"url": "postgres://strike", "min_size": 1, "max_size": 5, "statement_cache_size": 100},
        {"url": "postgres://limit", "min_size": 1, "max_size": 5},
    ]

    # An operator's override reaches the tracker's pool.
    monkeypatch.setenv("MAISTRO_DB_STATEMENT_CACHE_SIZE", "0")
    await PgStrikeTracker(db_url="postgres://strike-override")._get_pool()
    assert pool_calls[-1] == {
        "url": "postgres://strike-override",
        "min_size": 1,
        "max_size": 5,
        "statement_cache_size": 0,
    }

    # Keyword-only contracts on record_violation and both purge_expired methods
    with pytest.raises(TypeError):
        await tracker.record_violation("u1", ("f",))  # type: ignore[misc]
    with pytest.raises(TypeError):
        await tracker.purge_expired(datetime.now(UTC))  # type: ignore[misc]
    with pytest.raises(TypeError):
        await limiter.purge_expired(datetime.now(UTC))  # type: ignore[misc]


async def test_escalation_boundaries_fourth_strike_zero_strike_and_lockout_future(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    tracker = PgStrikeTracker(db_url="postgres://x")

    # 4th strike (>= 3) must still disable (kills >= 3 -> == 3 and == 2 -> >= 2)
    conn.queue_fetchrow(strike_row(strike_count=4))
    conn.queue_fetchrow(strike_row(strike_count=4, scrutiny_level="disabled", disabled=True))
    await tracker.record_violation(user_id="u1", flags=("f",))
    execs = [c for c in conn.calls if c.method == "execute"]
    assert any("disabled=TRUE" in c.query for c in execs)
    assert not any("scrutiny_level='locked'" in c.query for c in execs)

    # 2nd strike sets locked_until in the FUTURE (+ LOCKOUT_DURATION, not -)
    conn.calls.clear()
    before_call = datetime.now(UTC)
    conn.queue_fetchrow(strike_row(strike_count=2))
    conn.queue_fetchrow(strike_row(strike_count=2, scrutiny_level="locked"))
    await tracker.record_violation(user_id="u1", flags=("f",))
    lock_calls = [c for c in conn.calls if c.method == "execute" and "locked_until=$2" in c.query]
    assert len(lock_calls) == 1
    locked_until = lock_calls[0].args[1]
    assert locked_until >= before_call + LOCKOUT_DURATION - timedelta(seconds=5)

    # 0 strike_count does NOT run elevated UPDATE (kills == 1 -> <= 1)
    conn.calls.clear()
    conn.queue_fetchrow(strike_row(strike_count=0))
    conn.queue_fetchrow(strike_row(strike_count=0, scrutiny_level="normal"))
    await tracker.record_violation(user_id="u1", flags=("f",))
    assert not any(
        "scrutiny_level='elevated'" in c.query for c in conn.calls if c.method == "execute"
    )


async def test_read_preserves_violation_fields_and_appeal_log_truncates_at_100(
    patch_asyncpg: FakePool,
    conn: FakeConnection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ts = datetime(2026, 8, 1, tzinfo=UTC)
    conn.queue_fetchrow(strike_row(last_appeal="my appeal"))
    conn.queue_fetch(
        [
            {"timestamp": ts, "flags": ["f1", "f2"], "boundary": "user_input", "detail": "d1"},
            {"timestamp": ts, "flags": None, "boundary": "tool_result", "detail": None},
        ]
    )
    tracker = PgStrikeTracker(db_url="postgres://x")
    rec = await tracker.get("u1")
    assert rec is not None
    assert rec.last_appeal == "my appeal"
    assert rec.violations[0].flags == ("f1", "f2")
    assert rec.violations[0].detail == "d1"
    assert rec.violations[1].flags == ()
    assert rec.violations[1].detail == ""

    # Appeal logging truncates at exact 100 chars (kills [:101] and [:99])
    long_appeal = ("a" * 99) + "B" + "C" + ("d" * 20)
    conn.queue_fetchrow({"user_id": "u1"})
    with caplog.at_level("INFO", logger="maistro.strikes"):
        assert await tracker.submit_appeal("u1", long_appeal) is True
    appeal_logs = [r for r in caplog.records if "Appeal submitted" in r.msg]
    assert appeal_logs[-1].args == ("u1", long_appeal[:100])

    # remove_strikes logs when record present, and skips log when _read returns None
    caplog.clear()
    conn.queue_fetchrow({"user_id": "u1"})
    conn.queue_fetchrow(strike_row(strike_count=1, scrutiny_level="elevated"))
    with caplog.at_level("INFO", logger="maistro.strikes"):
        assert await tracker.remove_strikes("u1", count=1) is not None
    assert any("Strikes removed" in r.msg for r in caplog.records)

    caplog.clear()
    conn.queue_fetchrow({"user_id": "u1"})
    conn.queue_fetchrow(None)
    with caplog.at_level("INFO", logger="maistro.strikes"):
        assert await tracker.remove_strikes("u1", count=1) is None
    assert not any("Strikes removed" in r.msg for r in caplog.records)


async def test_purge_limit_boundaries_and_rate_limiter_window_math(
    patch_asyncpg: FakePool, conn: FakeConnection
) -> None:
    tracker = PgStrikeTracker(db_url="postgres://x")
    limiter = PgRateLimiter(db_url="postgres://x", window_seconds=120)
    before = datetime(2026, 8, 2, tzinfo=UTC)

    # Negative limit rejected (kills <= 0 -> == 0); limit=1 accepted (kills <= 0 -> <= 1)
    with pytest.raises(ValueError, match="limit must be positive"):
        await tracker.purge_expired(before=before, limit=-5)
    with pytest.raises(ValueError, match="limit must be positive"):
        await limiter.purge_expired(before=before, limit=-5)

    # Default limit == 1000 and limit == 1 both forwarded in SQL params
    for store, table in ((tracker, "security_violations"), (limiter, "security_rate_limits")):
        conn.calls.clear()
        conn.queue_fetch([])
        await store.purge_expired(before=before)
        del_call = next(c for c in conn.calls if c.method == "fetch" and table in c.query)
        assert del_call.args[-1] == 1000

        conn.calls.clear()
        conn.queue_fetch([])
        await store.purge_expired(before=before, limit=1)
        del_call = next(c for c in conn.calls if c.method == "fetch" and table in c.query)
        assert del_call.args[-1] == 1

    # check_and_record window_start has second=0, microsecond=0 and window_floor = start - window_s
    conn.calls.clear()
    conn.queue_fetchrow({"count": 1})
    await limiter.check_and_record("k1")
    del_call = next(
        c
        for c in conn.calls
        if c.method == "execute" and "DELETE FROM security_rate_limits" in c.query
    )
    ins_call = next(
        c
        for c in conn.calls
        if c.method == "fetchrow" and "INSERT INTO security_rate_limits" in c.query
    )
    window_floor: datetime = del_call.args[0]
    window_start: datetime = ins_call.args[1]
    assert window_start.second == 0
    assert window_start.microsecond == 0
    assert window_start - window_floor == timedelta(seconds=120)

    assert (
        inspect.signature(PgStrikeTracker.record_violation).parameters["user_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
