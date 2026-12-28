"""Coverage for maistro.persistence.pg_sessions.PgSessionStore."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

import maistro.persistence.pg_sessions as pg_sessions_mod
from maistro.persistence.pg_sessions import PgSessionStore


class FakeRecord(dict):
    """Mimics asyncpg.Record: supports both ``row["x"]`` and ``row.get("x")``."""


class Call:
    def __init__(self, method: str, query: str, args: tuple[Any, ...]) -> None:
        self.method = method
        self.query = query
        self.args = args


class _TransactionCtx:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> None:
        self._conn.transaction_entries += 1

    async def __aexit__(self, *exc: Any) -> None:
        self._conn.transaction_exits += 1


class FakeConnection:
    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._fetch_results: list[list[FakeRecord]] = []
        self._fetchrow_results: list[FakeRecord | None] = []
        self._fetchval_results: list[Any] = []
        self.transaction_entries = 0
        self.transaction_exits = 0

    def queue_fetch(self, rows: list[dict[str, Any]]) -> None:
        self._fetch_results.append([FakeRecord(r) for r in rows])

    def queue_fetchrow(self, row: dict[str, Any] | None) -> None:
        self._fetchrow_results.append(FakeRecord(row) if row is not None else None)

    def queue_fetchval(self, value: Any) -> None:
        self._fetchval_results.append(value)

    def transaction(self) -> _TransactionCtx:
        return _TransactionCtx(self)

    async def fetch(self, query: str, *args: Any) -> list[FakeRecord]:
        self.calls.append(Call("fetch", query, args))
        return self._fetch_results.pop(0) if self._fetch_results else []

    async def fetchrow(self, query: str, *args: Any) -> FakeRecord | None:
        self.calls.append(Call("fetchrow", query, args))
        return self._fetchrow_results.pop(0) if self._fetchrow_results else None

    async def fetchval(self, query: str, *args: Any) -> Any:
        self.calls.append(Call("fetchval", query, args))
        return self._fetchval_results.pop(0) if self._fetchval_results else None

    async def execute(self, query: str, *args: Any) -> str:
        self.calls.append(Call("execute", query, args))
        return "OK"


class FakePool:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn

    def acquire(self) -> _AcquireCtx:
        return _AcquireCtx(self._conn)


class _AcquireCtx:
    def __init__(self, conn: FakeConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> FakeConnection:
        return self._conn

    async def __aexit__(self, *exc: Any) -> None:
        return None


@pytest.fixture
def conn() -> FakeConnection:
    return FakeConnection()


@pytest.fixture
def store(conn: FakeConnection) -> PgSessionStore:
    return PgSessionStore(FakePool(conn))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_get_history_uses_defaults_and_reverses_desc_rows(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {"role": "assistant", "content": "second"},
            {"role": "user", "content": "first"},
        ]
    )
    history = await store.get_history("s1")
    assert history == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "second"},
    ]
    call = conn.calls[0]
    assert call.method == "fetch"
    assert call.args[0] == "s1"
    # ($1 session, $2 cutoff, $3 owner, $4 workspace, $5 limit) — the owned
    # read binds the caller's pair before the limit.
    assert call.args[2] == ""
    assert call.args[4] == 20


@pytest.mark.asyncio
async def test_get_history_overrides_max_messages_and_ttl(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])
    await store.get_history("s1", max_messages=5, ttl_seconds=60)
    call = conn.calls[0]
    assert call.args[4] == 5


@pytest.mark.asyncio
async def test_get_history_empty_returns_empty_list(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])
    assert await store.get_history("s1") == []


@pytest.mark.asyncio
async def test_transcript_orders_ascending_without_limit(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "second"},
        ]
    )
    transcript = await store.transcript("s1")
    assert transcript == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "second"},
    ]
    call = conn.calls[0]
    assert call.method == "fetch"
    assert call.args[0] == "s1"
    assert "LIMIT" not in call.query.upper()


@pytest.mark.asyncio
async def test_transcript_ttl_override_moves_cutoff_not_a_limit(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])
    conn.queue_fetch([])
    await store.transcript("s1")
    await store.transcript("s1", ttl_seconds=60)
    default_cutoff = conn.calls[0].args[1]
    override_cutoff = conn.calls[1].args[1]
    assert override_cutoff == pytest.approx(time.time() - 60, abs=5)
    assert override_cutoff > default_cutoff


def _purged_table(query: str) -> str:
    """The table a `DELETE FROM <table> WHERE ...` names."""
    return query.split("DELETE FROM ", 1)[1].split()[0]


@pytest.mark.asyncio
async def test_append_messages_locks_and_inserts_one_atomic_batch(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    # The owner binding is re-read inside _bind_owner before the sequence
    # read, so the anonymous-owner row is the first fetchrow the fake sees.
    conn.queue_fetchrow({"owner_id": "", "workspace_id": ""})
    conn.queue_fetchrow({"next_seq": 3})
    await store.append_messages(
        "s1",
        [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
    )

    assert conn.transaction_entries == 1
    assert conn.transaction_exits == 1
    lock_calls = [c for c in conn.calls if "pg_advisory_xact_lock" in c.query]
    insert_calls = [
        c
        for c in conn.calls
        if c.method == "execute" and "INSERT" in c.query and "session_owners" not in c.query
    ]
    purge_calls = [c for c in conn.calls if c.method == "execute" and "DELETE" in c.query]
    assert len(lock_calls) == 1
    assert lock_calls[0].args == ("s1",)
    # Two DELETEs, not one: the retention sweep expires a turn's marker with
    # the messages it admitted, or a purged turn could never be appended again
    # (SPEC-083026-5fab AC-5).
    assert [_purged_table(c.query) for c in purge_calls] == ["sessions", "session_turns"]
    assert len(insert_calls) == 2
    assert insert_calls[0].args == ("s1", 3, "user", "hi")
    assert insert_calls[1].args == ("s1", 4, "assistant", "hello")
    assert conn.calls.index(lock_calls[0]) < next(
        index for index, call in enumerate(conn.calls) if call.method == "fetchrow"
    )


@pytest.mark.asyncio
async def test_append_messages_drops_non_user_assistant_roles_without_consuming_seq(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"owner_id": "", "workspace_id": ""})
    conn.queue_fetchrow({"next_seq": 0})
    await store.append_messages(
        "s1",
        [
            {"role": "system", "content": "ignored"},
            {"role": "user", "content": "kept"},
        ],
    )
    insert_calls = [
        c
        for c in conn.calls
        if c.method == "execute" and "INSERT" in c.query and "session_owners" not in c.query
    ]
    purge_calls = [c for c in conn.calls if c.method == "execute" and "DELETE" in c.query]
    assert [_purged_table(c.query) for c in purge_calls] == ["sessions", "session_turns"]
    assert len(insert_calls) == 1
    assert insert_calls[0].args == ("s1", 0, "user", "kept")


@pytest.mark.asyncio
async def test_append_messages_defaults_missing_role_and_content_to_empty(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"owner_id": "", "workspace_id": ""})
    conn.queue_fetchrow({"next_seq": 0})
    await store.append_messages("s1", [{}])
    insert_calls = [
        c
        for c in conn.calls
        if c.method == "execute" and "INSERT" in c.query and "session_owners" not in c.query
    ]
    purge_calls = [c for c in conn.calls if c.method == "execute" and "DELETE" in c.query]
    assert [_purged_table(c.query) for c in purge_calls] == ["sessions", "session_turns"]
    assert insert_calls == []


@pytest.mark.asyncio
async def test_append_messages_no_existing_rows_starts_seq_at_default(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"owner_id": "", "workspace_id": ""})
    conn.queue_fetchrow(None)
    await store.append_messages("s1", [{"role": "user", "content": "hi"}])
    insert_calls = [
        c
        for c in conn.calls
        if c.method == "execute" and "INSERT" in c.query and "session_owners" not in c.query
    ]
    purge_calls = [c for c in conn.calls if c.method == "execute" and "DELETE" in c.query]
    assert [_purged_table(c.query) for c in purge_calls] == ["sessions", "session_turns"]
    assert insert_calls[0].args == ("s1", 0, "user", "hi")


@pytest.mark.asyncio
async def test_delete_session_uses_the_same_session_lock(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    # The owner-binding probe is a fetchval inside the delete transaction; a
    # foreign (or absent) binding makes the delete a no-op.
    conn.queue_fetchval(1)
    await store.delete_session("s1")
    assert conn.transaction_entries == 1
    assert conn.transaction_exits == 1
    assert "pg_advisory_xact_lock" in conn.calls[0].query
    delete_call = next(
        c for c in conn.calls if "DELETE FROM sessions WHERE session_id = $1" in c.query
    )
    assert delete_call.args == ("s1",)


@pytest.mark.asyncio
async def test_purge_expired_deletes_both_tables_in_one_transaction(
    store: PgSessionStore, conn: FakeConnection
) -> None:
    """Codex, #327. The sweep issues two DELETEs, and the state between them is
    the one a marker must never be left in: messages gone, marker committed,
    the next retry of that turn silently suppressed. Outside a transaction they
    are two implicit ones, so a failure between them commits exactly that."""
    await store.purge_expired(0)

    purge_calls = [c for c in conn.calls if c.method == "execute" and "DELETE" in c.query]
    assert [_purged_table(c.query) for c in purge_calls] == ["sessions", "session_turns"]
    assert conn.transaction_entries == 1
    assert conn.transaction_exits == 1


@pytest.mark.asyncio
async def test_pg_sessions_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L57 exact default ttl_seconds == 86400
    c_def = FakeConnection()
    s_def = PgSessionStore(FakePool(c_def))  # type: ignore[arg-type]
    assert s_def._ttl_seconds == 86400

    # L73/L191/L207/L215 exact cutoff = time.time() - ttl (patch module-local time!)
    monkeypatch.setattr(pg_sessions_mod, "time", SimpleNamespace(time=lambda: 1000.0))
    c = FakeConnection()
    st = PgSessionStore(FakePool(c), ttl_seconds=10)  # type: ignore[arg-type]

    # get_history cutoff == 990.0
    await st.get_history("s1")
    fetch_call = next(x for x in c.calls if x.method == "fetch")
    assert fetch_call.args[1] == 990.0

    # append_messages inline purge cutoff == 990.0
    c.calls.clear()
    c.queue_fetchrow({"owner_id": "", "workspace_id": ""})
    c.queue_fetchrow({"next_seq": 0})
    await st.append_messages("s1", [{"role": "user", "content": "hi"}])
    del_calls = [x for x in c.calls if x.method == "execute" and "DELETE" in x.query]
    assert all(x.args[0] == 990.0 for x in del_calls)

    # purge_expired(None) uses self._ttl_seconds=10 -> cutoff == 990.0; explicit ttl=20 -> 980.0
    # L219/L221 status parsing: "DELETE 12" -> 12, unparseable "DELETE bad" -> 0
    class _StatusConn(FakeConnection):
        def __init__(self, status: str) -> None:
            super().__init__()
            self._status = status

        async def execute(self, query: str, *args: Any) -> str:
            self.calls.append(Call("execute", query, args))
            return self._status

    c_num = _StatusConn("DELETE 12")
    st_num = PgSessionStore(FakePool(c_num), ttl_seconds=10)  # type: ignore[arg-type]
    assert await st_num.purge_expired() == 12
    assert all(
        x.args[0] == 990.0 for x in c_num.calls if x.method == "execute" and "DELETE" in x.query
    )

    c_num.calls.clear()
    assert await st_num.purge_expired(20) == 12
    assert all(
        x.args[0] == 980.0 for x in c_num.calls if x.method == "execute" and "DELETE" in x.query
    )

    c_bad = _StatusConn("DELETE bad")
    st_bad = PgSessionStore(FakePool(c_bad), ttl_seconds=10)  # type: ignore[arg-type]
    assert await st_bad.purge_expired(5) == 0

    # L231/L236/L246 _publish_table_health: skipped when probe not due; probes both tables + min_interval_s==0.0 when due
    published: list[tuple[str, str, list[Any], float]] = []
    sampled_tables: list[str] = []

    async def _fake_sample(_fetchrow: Any, table: str, _col: str, **_kw: Any) -> str:
        sampled_tables.append(table)
        return f"sample:{table}"

    def _fake_publish(key: str, backend: str, samples: list[Any], *, min_interval_s: float) -> None:
        published.append((key, backend, list(samples), min_interval_s))

    monkeypatch.setattr(pg_sessions_mod, "postgres_table_sample", _fake_sample)
    monkeypatch.setattr(pg_sessions_mod, "publish_retention_table_health", _fake_publish)

    monkeypatch.setattr(pg_sessions_mod, "retention_health_probe_due", lambda _k: False)
    await st._publish_table_health()
    assert published == [] and sampled_tables == []

    monkeypatch.setattr(pg_sessions_mod, "retention_health_probe_due", lambda _k: True)
    await st._publish_table_health()
    assert sampled_tables == ["sessions", "session_turns"]
    assert published == [
        ("sessions:postgres", "postgres", ["sample:sessions", "sample:session_turns"], 0.0)
    ]
