"""Coverage for maistro.persistence.sqlite_sessions.SqliteSessionStore against a real
in-memory sqlite3 DB (via aiosqlite)."""

from __future__ import annotations

import inspect
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import aiosqlite
import pytest

import maistro.persistence.sqlite_sessions as sqlite_sessions_mod
from maistro.persistence.sqlite_sessions import SqliteSessionStore


@pytest.fixture
async def store() -> AsyncIterator[SqliteSessionStore]:
    conn = await aiosqlite.connect(":memory:")
    s = SqliteSessionStore(conn)
    await s.ensure_schema()
    yield s
    await conn.close()


@pytest.mark.asyncio
async def test_append_and_get_history_preserves_order(store: SqliteSessionStore) -> None:
    await store.append_messages(
        "s1",
        [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
    )
    history = await store.get_history("s1")
    assert history == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]


@pytest.mark.asyncio
async def test_append_messages_drops_non_user_assistant_roles(
    store: SqliteSessionStore,
) -> None:
    await store.append_messages(
        "s1",
        [
            {"role": "system", "content": "ignored"},
            {"role": "user", "content": "kept"},
        ],
    )
    history = await store.get_history("s1")
    assert history == [{"role": "user", "content": "kept"}]


@pytest.mark.asyncio
async def test_get_history_respects_max_messages_limit(store: SqliteSessionStore) -> None:
    await store.append_messages(
        "s1",
        [{"role": "user", "content": str(i)} for i in range(5)],
    )
    history = await store.get_history("s1", max_messages=2)
    assert [m["content"] for m in history] == ["3", "4"]


@pytest.mark.asyncio
async def test_get_history_prunes_expired_messages_via_ttl(
    store: SqliteSessionStore,
) -> None:
    await store.append_messages("s1", [{"role": "user", "content": "old"}])
    history = await store.get_history("s1", ttl_seconds=-1)
    assert history == []


@pytest.mark.asyncio
async def test_get_history_empty_session_returns_empty_list(
    store: SqliteSessionStore,
) -> None:
    assert await store.get_history("missing") == []


@pytest.mark.asyncio
async def test_transcript_returns_full_retained_body(
    store: SqliteSessionStore,
) -> None:
    await store.append_messages(
        "s1",
        [
            {"role": "user", "content": "target"},
            *({"role": "assistant", "content": f"filler {i}"} for i in range(20)),
        ],
    )

    transcript = await store.transcript("s1")

    assert [m["content"] for m in transcript] == [
        "target",
        *(f"filler {i}" for i in range(20)),
    ]


@pytest.mark.asyncio
async def test_transcript_prunes_expired_messages_via_ttl(
    store: SqliteSessionStore,
) -> None:
    await store.append_messages("s1", [{"role": "user", "content": "old"}])
    assert await store.transcript("s1", ttl_seconds=-1) == []


@pytest.mark.asyncio
async def test_delete_session_removes_all_messages(store: SqliteSessionStore) -> None:
    await store.append_messages("s1", [{"role": "user", "content": "hi"}])
    await store.delete_session("s1")
    assert await store.get_history("s1") == []


@pytest.mark.asyncio
async def test_sessions_are_independent_by_session_id(store: SqliteSessionStore) -> None:
    await store.append_messages("s1", [{"role": "user", "content": "a"}])
    await store.append_messages("s2", [{"role": "user", "content": "b"}])
    assert await store.get_history("s1") == [{"role": "user", "content": "a"}]
    assert await store.get_history("s2") == [{"role": "user", "content": "b"}]


@pytest.mark.asyncio
async def test_sqlite_sessions_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L61/L62 default max_messages=20, ttl_seconds=86400
    sig = inspect.signature(SqliteSessionStore.__init__)
    assert sig.parameters["max_messages"].default == 20
    assert sig.parameters["ttl_seconds"].default == 86400

    # L79 ensure_schema migrates legacy session_turns table missing provenance columns
    conn = await aiosqlite.connect(":memory:")
    try:
        await conn.execute(
            "CREATE TABLE session_turns (session_id TEXT, turn_id TEXT, timestamp REAL)"
        )
        await conn.commit()
        store = SqliteSessionStore(conn)
        await store.ensure_schema()
        cur = await conn.execute("PRAGMA table_info(session_turns)")
        cols = {row[1] for row in await cur.fetchall()}
        assert {"run_id", "node_run_id", "attempt_id"}.issubset(cols)

        # L134 transcript returns exact role AND content (kills r[1] and r[-1])
        await store.append_messages(
            "s-mut",
            [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "world"}],
        )
        assert await store.transcript("s-mut") == [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "world"},
        ]

        # L169/L181 seq increments by exactly 1 (0, 1, then 2 on next append -> kills next_seq += 2 and if not row)
        await store.append_messages("s-mut", [{"role": "user", "content": "third"}])
        cur_seq = await conn.execute(
            "SELECT seq FROM sessions WHERE session_id = 's-mut' ORDER BY seq"
        )
        assert [r[0] for r in await cur_seq.fetchall()] == [0, 1, 2]

        # L155/L160 turn_id deduplication: first appends, duplicate is skipped, new turn_id appends
        await store.append_messages("s-turn", [{"role": "user", "content": "t1"}], turn_id="turn-1")
        await store.append_messages(
            "s-turn", [{"role": "user", "content": "t1-dup"}], turn_id="turn-1"
        )
        await store.append_messages("s-turn", [{"role": "user", "content": "t2"}], turn_id="turn-2")
        assert await store.transcript("s-turn") == [
            {"role": "user", "content": "t1"},
            {"role": "user", "content": "t2"},
        ]

        # L193 rollback on exception inside transaction (leaves connection clean, not stuck in transaction)
        await conn.execute(
            "CREATE TRIGGER fail_bad_role BEFORE INSERT ON sessions "
            "WHEN NEW.content = '__boom__' BEGIN SELECT RAISE(ABORT, 'boom'); END;"
        )
        await conn.commit()
        with pytest.raises(aiosqlite.IntegrityError):
            await store.append_messages("s-err", [{"role": "user", "content": "__boom__"}])
        assert conn.in_transaction is False

        # L218 produced_runs returns run_id strings (kills row[1]). Sessions are
        # owned: a raw-SQL insert needs its binding row, and the read is scoped
        # to the caller's (owner, workspace) pair.
        await conn.execute(
            "INSERT INTO session_owners (session_id, owner_id, workspace_id, bound_at) "
            "VALUES ('s-runs', '', '', 100.0)"
        )
        await conn.execute(
            "INSERT INTO session_turns (session_id, turn_id, timestamp, run_id) "
            "VALUES ('s-runs', 't-a', 100.0, 'run-alpha')"
        )
        await conn.commit()
        assert await store.produced_runs("s-runs", owner_id="", workspace_id="") == ["run-alpha"]

        # L254/L269 purge_expired cutoff = time.time() - ttl (kills /, //, %) and exact rowcount (0, 1, and -1 -> 0)
        now = time.time()
        await conn.execute("DELETE FROM sessions")
        await conn.execute(
            "INSERT INTO sessions (session_id, seq, role, content, timestamp) VALUES "
            "('s-age', 0, 'user', 'expired', ?), ('s-age', 1, 'user', 'fresh', ?)",
            (now - 20.0, now - 2.0),
        )
        # The owned read needs the binding row for the anonymous pair.
        await conn.execute(
            "INSERT OR IGNORE INTO session_owners (session_id, owner_id, workspace_id, bound_at) "
            "VALUES ('s-age', '', '', ?)",
            (now,),
        )
        await conn.commit()
        assert await store.purge_expired(ttl_seconds=10) == 1
        assert await store.purge_expired(ttl_seconds=10) == 0
        assert [m["content"] for m in await store.transcript("s-age")] == ["fresh"]

        # Fake cursor with rowcount = -1 must return 0 (kills L269 or / != 0 / > -1 / < 0 / <= 0)
        class _FakeNegConn:
            async def execute(self, *_a: object, **_kw: object) -> object:
                return SimpleNamespace(rowcount=-1)

            async def commit(self) -> None:
                pass

        neg_store = SqliteSessionStore(_FakeNegConn())  # type: ignore[arg-type]
        monkeypatch.setattr(sqlite_sessions_mod, "retention_health_probe_due", lambda _k: False)
        assert await neg_store.purge_expired(ttl_seconds=10) == 0

        # L281/L284/L286/L288 _publish_table_health respects probe_due, collects non-None samples for both tables, passes min_interval_s=0.0
        published: list[tuple[tuple[object, ...], dict[str, Any]]] = []
        monkeypatch.setattr(
            sqlite_sessions_mod,
            "publish_retention_table_health",
            lambda *a, **kw: published.append((a, kw)),
        )
        monkeypatch.setattr(sqlite_sessions_mod, "retention_health_probe_due", lambda _k: False)
        await store._publish_table_health()
        assert published == []

        seen_tables: list[str] = []

        async def _fake_sample(_conn: object, table: str, *_a: object, **_kw: object) -> object:
            seen_tables.append(table)
            return {"table": table} if table == "sessions" else None

        monkeypatch.setattr(sqlite_sessions_mod, "retention_health_probe_due", lambda _k: True)
        monkeypatch.setattr(sqlite_sessions_mod, "sqlite_table_sample", _fake_sample)
        await store._publish_table_health()
        assert seen_tables == ["sessions", "session_turns"]
        assert len(published) == 1
        assert published[0][0][2] == [{"table": "sessions"}]
        assert published[0][1].get("min_interval_s") == 0.0
    finally:
        await conn.close()
