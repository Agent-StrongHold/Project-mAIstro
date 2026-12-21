"""Coverage for maistro.persistence.sqlite_audit.SqliteAuditLog against a real
in-memory sqlite3 DB (via aiosqlite)."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import aiosqlite
import pytest

import maistro.persistence.sqlite_audit as sqlite_audit_mod
from maistro.persistence.audit_pages import AUDIT_PAGE_INDEXES
from maistro.persistence.sqlite_audit import SqliteAuditLog, _build_filter_clause
from maistro.security._types import AuditEntry as SentinelAuditEntry
from maistro.security._types import Violation as SentinelViolation
from maistro.security.sentinel.integrity import DecisionSignature
from maistro.security.sentinel.signing import SIGNING_KEY_ENV, AuditSigner
from maistro.types.security import AuditEntry


@pytest.fixture
async def log() -> AsyncIterator[SqliteAuditLog]:
    conn = await aiosqlite.connect(":memory:")
    a = SqliteAuditLog(conn)
    await a.ensure_schema()
    yield a
    await conn.close()


@pytest.mark.asyncio
async def test_log_and_get_entries_roundtrip(log: SqliteAuditLog) -> None:
    entry = AuditEntry(
        boundary="tool_call",
        user_id="u1",
        org_id="org-a",
        agent_id="a1",
        tool_name="bash",
        verdict="allowed",
        detail="ok",
        trace_id="t1",
        request_id="r1",
    )
    await log.log(entry)
    entries = await log.get_entries(user_id="u1", org_id="org-a")
    assert len(entries) == 1
    e = entries[0]
    assert e.boundary == "tool_call"
    assert e.user_id == "u1"
    assert e.org_id == "org-a"
    assert e.agent_id == "a1"
    assert e.tool_name == "bash"
    assert e.verdict == "allowed"
    assert e.detail == "ok"
    assert e.trace_id == "t1"
    assert e.request_id == "r1"
    assert e.proof_type == "Ed25519Signature2020"
    assert log.verify(e)


@pytest.mark.asyncio
async def test_sentinel_entry_is_signed_and_durable(log: SqliteAuditLog) -> None:
    await log.log(SentinelAuditEntry(boundary="pre_call", user_id="u1", tool_name="bash"))

    [entry] = await log.get_entries(user_id="u1")
    assert entry.signature
    assert log.verify(entry)


@pytest.mark.asyncio
async def test_deny_with_violations_verifies_after_durable_roundtrip(
    log: SqliteAuditLog,
) -> None:
    """Deny decisions are the records tamper evidence exists for.

    The durable stores never serialize the violations tuple, so the proof must
    verify against the persisted columns alone — a signature computed over
    in-memory-only fields would leave every deny unverifiable after restart.
    """
    await log.log(
        SentinelAuditEntry(
            boundary="tool_call",
            user_id="u1",
            tool_name="bash",
            verdict="denied",
            violations=(
                SentinelViolation(
                    boundary="tool_call", rule="dangerous-command", severity="high", detail="d"
                ),
            ),
        )
    )

    [entry] = await log.get_entries(user_id="u1")
    assert entry.verdict == "denied"
    assert entry.signature
    assert log.verify(entry)

    forged = replace(entry, detail="forged after retention")
    assert not log.verify(forged)


@pytest.mark.asyncio
async def test_entry_with_unpersisted_metadata_verifies_after_roundtrip(
    log: SqliteAuditLog,
) -> None:
    """Correlation metadata must not break the durable proof.

    The user-model promotion auditor (#1047) logs action/project_id/run_id/
    workspace_id onto the same wired store that Sentinel decisions use, but
    the shipped durable stores serialize none of those columns. Signing them
    attached proofs no stored row could reproduce: legitimate records failed
    verify() after a restart. The proof must cover exactly the persisted
    decision bytes, so the signed row verifies even though the metadata is
    gone, while tampering a persisted column still fails.
    """
    await log.log(
        AuditEntry(
            boundary="user_model",
            user_id="u1",
            org_id="o1",
            action="promote",
            project_id="p1",
            run_id="r-123",
            workspace_id="w1",
            detail="d",
        )
    )

    [entry] = await log.get_entries(user_id="u1", org_id="o1")
    assert entry.signature
    assert entry.action == "promote"  # retained for the stronger decision envelope
    assert entry.project_id == entry.run_id == entry.workspace_id == ""
    assert log.verify(entry)

    forged = replace(entry, verdict="denied")
    assert not log.verify(forged)


@pytest.mark.asyncio
async def test_ephemeral_signing_key_warns_on_a_durable_store(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The ADR-073 restart contract needs a configured key: without one this
    durable store writes proofs no later process can verify, so it must say
    so at wire time instead of failing silently on the first post-restart
    ``verify()``."""
    conn = await aiosqlite.connect(":memory:")
    try:
        with caplog.at_level(logging.WARNING, logger="maistro.persistence.audit"):
            SqliteAuditLog(conn)
        messages = " ".join(record.getMessage() for record in caplog.records)
        assert SIGNING_KEY_ENV in messages
        assert "verify" in messages
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_supplied_signing_key_does_not_warn_on_a_durable_store(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A deployment that configured its key chose durability; no warning."""
    conn = await aiosqlite.connect(":memory:")
    try:
        with caplog.at_level(logging.WARNING, logger="maistro.persistence.audit"):
            SqliteAuditLog(conn, signer=AuditSigner(bytes(32)))
        assert not [r for r in caplog.records if r.name == "maistro.persistence.audit"]
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_ensure_schema_upgrades_legacy_table_with_scope_index() -> None:
    conn = await aiosqlite.connect(":memory:")
    try:
        await conn.execute(
            """CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                boundary TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL DEFAULT '',
                team_id TEXT NOT NULL DEFAULT '',
                agent_id TEXT NOT NULL DEFAULT '',
                tool_name TEXT,
                verdict TEXT NOT NULL DEFAULT 'allowed',
                detail TEXT NOT NULL DEFAULT '',
                trace_id TEXT NOT NULL DEFAULT '',
                request_id TEXT NOT NULL DEFAULT ''
            )"""
        )
        await conn.commit()

        await SqliteAuditLog(conn).ensure_schema()

        cursor = await conn.execute("PRAGMA table_info(audit_log)")
        assert "org_id" in {row[1] for row in await cursor.fetchall()}
        cursor = await conn.execute("PRAGMA index_list(audit_log)")
        indexes = {row[1] for row in await cursor.fetchall()}
        assert "ix_audit_log_scope" in indexes
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_log_tool_name_none_stored_as_empty(log: SqliteAuditLog) -> None:
    await log.log(AuditEntry(boundary="b", user_id="u", agent_id="a", tool_name=None))
    entries = await log.get_entries(user_id="u")
    assert entries[0].tool_name == ""


@pytest.mark.asyncio
async def test_get_entries_defaults_to_system_scope(log: SqliteAuditLog) -> None:
    await log.log(AuditEntry(boundary="tenant-a", user_id="u1", org_id="org-a"))
    await log.log(AuditEntry(boundary="system-1", user_id="u1"))
    await log.log(AuditEntry(boundary="system-2", user_id="u2"))

    entries = await log.get_entries()

    assert [entry.boundary for entry in entries] == ["system-2", "system-1"]
    assert all(entry.org_id == "" for entry in entries)


@pytest.mark.asyncio
async def test_get_entries_both_filters_combined_with_and(log: SqliteAuditLog) -> None:
    await log.log(AuditEntry(boundary="b1", user_id="u1", agent_id="a1"))
    await log.log(AuditEntry(boundary="b2", user_id="u1", agent_id="a2"))
    entries = await log.get_entries(user_id="u1", agent_id="a1", org_id="")
    assert len(entries) == 1
    assert entries[0].boundary == "b1"


@pytest.mark.asyncio
async def test_get_entries_org_scope_cannot_cross_tenants(log: SqliteAuditLog) -> None:
    await log.log(AuditEntry(boundary="a", user_id="u", org_id="org-a"))
    await log.log(AuditEntry(boundary="b", user_id="u", org_id="org-b"))
    await log.log(AuditEntry(boundary="system", user_id="u"))

    entries = await log.get_entries(user_id="u", org_id="org-a")

    assert [entry.boundary for entry in entries] == ["a"]
    assert all(entry.org_id == "org-a" for entry in entries)


@pytest.mark.asyncio
async def test_get_entries_org_scope_composes_with_user_and_agent(
    log: SqliteAuditLog,
) -> None:
    await log.log(AuditEntry(boundary="match", user_id="u", agent_id="a", org_id="org-a"))
    await log.log(AuditEntry(boundary="other-agent", user_id="u", agent_id="b", org_id="org-a"))
    await log.log(AuditEntry(boundary="other-org", user_id="u", agent_id="a", org_id="org-b"))

    entries = await log.get_entries(user_id="u", agent_id="a", org_id="org-a")

    assert [entry.boundary for entry in entries] == ["match"]


@pytest.mark.asyncio
async def test_get_entries_rejects_none_org_scope(log: SqliteAuditLog) -> None:
    with pytest.raises(ValueError, match="pass '' for an unscoped read"):
        await log.get_entries(org_id=None)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_get_entries_respects_limit(log: SqliteAuditLog) -> None:
    for i in range(5):
        await log.log(AuditEntry(boundary=f"b{i}", user_id="u1", agent_id="a1"))
    entries = await log.get_entries(user_id="u1", limit=2)
    assert len(entries) == 2


@pytest.mark.asyncio
async def test_get_entries_ordered_newest_first(log: SqliteAuditLog) -> None:
    await log.log(AuditEntry(boundary="first", user_id="u1", agent_id="a1"))
    await log.log(AuditEntry(boundary="second", user_id="u1", agent_id="a1"))
    entries = await log.get_entries(user_id="u1")
    assert entries[0].boundary == "second"
    assert entries[1].boundary == "first"


@pytest.mark.asyncio
async def test_get_entries_invalid_filter_column_raises(
    log: SqliteAuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    import maistro.persistence.sqlite_audit as sqlite_audit_module

    monkeypatch.setattr(sqlite_audit_module, "_ALLOWED_FILTER_COLUMNS", frozenset({"agent_id"}))
    with pytest.raises(ValueError, match="Invalid filter column: 'user_id'"):
        await log.get_entries(user_id="u1")


@pytest.mark.asyncio
async def test_get_entries_rejects_unknown_keyword(log: SqliteAuditLog) -> None:
    with pytest.raises(TypeError, match="unexpected keyword argument 'status'"):
        await log.get_entries(status="denied")  # type: ignore[call-arg]


@pytest.mark.asyncio
async def test_get_page_preserves_signed_decision_evidence(log: SqliteAuditLog) -> None:
    """Pagination is a production read path (Hive's audit_bridge): a signed
    row must come back through ``get_page`` with its verification contract
    intact, not silently downgraded to an unsigned-looking entry (#69)."""
    from maistro.security.sentinel.integrity import (
        DecisionSigner,
        IntegrityStatus,
        inspect_decision,
    )

    signer = DecisionSigner()
    entry = AuditEntry(
        boundary="policy.decision",
        user_id="owner-1",
        org_id="org-a",
        action="deploy",
        verdict="denied",
        policy_snapshot='{"permission_table":{"deploy":["admin"]}}',
        payload='{"authorized":false}',
        inputs_hash="3f7868f23fd7ecf0",
        violations=(SentinelViolation(boundary="policy.decision", rule="budget"),),
    )
    signed = replace(entry, integrity=signer.sign(entry))
    await log.log(signed)

    page = await log.get_page(org_id="org-a")
    (row_id, stored) = page.records[0]
    assert isinstance(row_id, int)
    assert stored.integrity == signed.integrity
    assert stored.inputs_hash == "3f7868f23fd7ecf0"
    assert stored.policy_snapshot == signed.policy_snapshot
    assert stored.payload == signed.payload
    assert stored.violations and stored.violations[0].rule == "budget"
    assert stored.signature and log.verify(stored)
    assert inspect_decision(stored, trusted_keys=signer.keyring) is IntegrityStatus.VERIFIED


@pytest.mark.asyncio
async def test_get_page_carries_decision_columns_from_durable_rows(
    log: SqliteAuditLog,
) -> None:
    """A row written by the store maps back through the shared page mapper with
    the same evidence ``get_entries`` reconstructs."""
    entry = AuditEntry(
        boundary="policy.decision",
        user_id="u1",
        org_id="org-a",
        action="deploy",
        inputs_hash="deadbeef",
        integrity=DecisionSignature(
            key_id="sentinel-abc",
            algorithm="Ed25519",
            signature="sig",
            public_key="pub",
        ),
    )
    await log.log(entry)

    page = await log.get_page(org_id="org-a")
    stored = page.records[0][1]
    assert stored.inputs_hash == "deadbeef"
    assert stored.integrity is not None
    assert stored.integrity.key_id == "sentinel-abc"


@pytest.mark.asyncio
async def test_purge_expired_respects_boundary_and_legal_hold(log: SqliteAuditLog) -> None:
    old = datetime.now(UTC) - timedelta(days=2)
    await log._conn.executemany(
        "INSERT INTO audit_log (timestamp, user_id, agent_id) VALUES (?, ?, ?)",
        [(old.isoformat(), "held", "a"), (old.isoformat(), "free", "a")],
    )
    await log._conn.commit()

    removed = await log.purge_expired(
        before=datetime.now(UTC) - timedelta(days=1),
        legal_hold_user_ids=("held",),
    )

    assert removed == 1
    cursor = await log._conn.execute("SELECT user_id FROM audit_log")
    assert [row[0] for row in await cursor.fetchall()] == ["held"]


@pytest.mark.asyncio
async def test_a_non_utc_entry_timestamp_is_stored_as_a_utc_instant(
    log: SqliteAuditLog,
) -> None:
    """purge_expired orders the TEXT timestamp column lexically against a
    UTC cutoff, so an entry logged with a non-UTC offset must be normalized
    at write time: ``09:00-05:00`` is 14:00 UTC and must survive a 13:00 UTC
    cutoff instead of sorting before it as literal text and getting purged
    five hours early. The stored string keeps the same instant, so the
    round-tripped record and its signature verification are untouched — the
    timestamp is canonical metadata the proof never covers."""
    logged_at = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone(timedelta(hours=-5)))
    await log.log(AuditEntry(boundary="tool_call", user_id="u", timestamp=logged_at))

    cursor = await log._conn.execute("SELECT timestamp FROM audit_log")
    (stored,) = await cursor.fetchone()  # type: ignore[misc]
    assert stored == "2026-01-01T14:00:00+00:00"

    [entry] = await log.get_entries(user_id="u")
    assert entry.timestamp == logged_at
    assert log.verify(entry)

    # The retention scan sees the true instant: 13:00 UTC is before the
    # record, 15:00 UTC is after it.
    assert await log.purge_expired(before=datetime(2026, 1, 1, 13, tzinfo=UTC)) == 0
    assert await log.purge_expired(before=datetime(2026, 1, 1, 15, tzinfo=UTC)) == 1


@pytest.mark.asyncio
async def test_a_purge_publishes_the_audit_tables_stored_volume(
    log: SqliteAuditLog,
) -> None:
    """The audit horizon is the importing product's policy (the #325 owner
    decision); the engine's contribution is making the table's actual level
    observable. A purge publishes rows and the oldest retained record, and a
    drained table's oldest-record series disappears rather than going stale."""
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import (
        retention_oldest_record_timestamp,
        retention_table_rows,
    )

    def _series(metric: Any) -> list[float]:
        return [
            float(s["value"])
            for s in metric.collect()
            if s.get("labels", {}) == {"table": "audit_log", "backend": "sqlite"}
        ]

    retention_health._LAST_PROBE.clear()
    old = datetime.now(UTC) - timedelta(days=2)
    keep = datetime.now(UTC) - timedelta(minutes=1)
    await log._conn.executemany(
        "INSERT INTO audit_log (timestamp, user_id, agent_id) VALUES (?, ?, ?)",
        [(old.isoformat(), "u", "a"), (keep.isoformat(), "u", "a")],
    )
    await log._conn.commit()

    assert await log.purge_expired(before=datetime.now(UTC) - timedelta(days=1)) == 1

    assert _series(retention_table_rows) == [1.0]  # the held-back row remains
    assert len(_series(retention_oldest_record_timestamp)) == 1
    assert _series(retention_oldest_record_timestamp)[0] == pytest.approx(keep.timestamp())

    # Draining the log removes the oldest-record series instead of leaving
    # the last value standing in for history that no longer exists.
    retention_health._LAST_PROBE.clear()
    await log.purge_expired(before=datetime.now(UTC) + timedelta(days=1))
    assert _series(retention_table_rows) == [0.0]
    assert _series(retention_oldest_record_timestamp) == []


@pytest.mark.asyncio
async def test_purge_rejects_a_nonpositive_limit(log: SqliteAuditLog) -> None:
    """The bounded batch is bounded: a nonpositive limit is a broken sweep
    loop, refused before touching the table."""
    await log._conn.execute(
        "INSERT INTO audit_log (timestamp, user_id, agent_id) VALUES (?, ?, ?)",
        (datetime.now(UTC).isoformat(), "u", "a"),
    )
    await log._conn.commit()
    with pytest.raises(ValueError, match="limit must be positive"):
        await log.purge_expired(before=datetime.now(UTC) + timedelta(days=1), limit=0)

    cursor = await log._conn.execute("SELECT COUNT(*) FROM audit_log")
    assert (await cursor.fetchone())[0] == 1


@pytest.mark.asyncio
async def test_a_failed_purge_commits_nothing_and_leaves_the_store_usable(
    log: SqliteAuditLog,
) -> None:
    """A purge that blows up mid-transaction must raise, leave every row in
    place, and roll back — the connection is not left inside the aborted
    BEGIN IMMEDIATE, so the next statement on the store works. This is the
    no-partial-delete half of the #325 purge contract."""

    class FailingDeleteConnection:
        """Delegates everything except the purge DELETE, which fails."""

        def __init__(self, inner: aiosqlite.Connection) -> None:
            self._inner = inner

        async def execute(self, sql: str, *args: Any) -> Any:
            if "DELETE FROM audit_log" in sql:
                raise RuntimeError("disk I/O error")
            return await self._inner.execute(sql, *args)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    old = datetime.now(UTC) - timedelta(days=2)
    await log._conn.executemany(
        "INSERT INTO audit_log (timestamp, user_id, agent_id) VALUES (?, ?, ?)",
        [(old.isoformat(), "u1", "a"), (old.isoformat(), "u2", "a")],
    )
    await log._conn.commit()

    failing = SqliteAuditLog(FailingDeleteConnection(log._conn))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="disk I/O error"):
        await failing.purge_expired(before=datetime.now(UTC))

    # Nothing was deleted, and the rolled-back connection still serves
    # queries and accepts a later write.
    cursor = await log._conn.execute("SELECT COUNT(*) FROM audit_log")
    assert (await cursor.fetchone())[0] == 2
    await log.log(AuditEntry(boundary="tool_call", user_id="after", detail="ok"))


@pytest.mark.asyncio
async def test_a_second_purge_inside_the_probe_interval_costs_no_probe(
    log: SqliteAuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored-volume probe is the amortized cost of the sweep: two
    purges inside one probe interval sample the table once (#325)."""
    import maistro.persistence.sqlite_audit as sqlite_audit_module
    from maistro.observability import metrics as retention_health

    retention_health._LAST_PROBE.clear()
    samples: list[str] = []
    real_sample = sqlite_audit_module.sqlite_table_sample

    async def counting_sample(conn: Any, table: str, *args: Any, **kwargs: Any) -> Any:
        samples.append(table)
        return await real_sample(conn, table, *args, **kwargs)

    monkeypatch.setattr(sqlite_audit_module, "sqlite_table_sample", counting_sample)

    await log.log(AuditEntry(boundary="tool_call", user_id="u", detail="ok"))
    assert await log.purge_expired(before=datetime.now(UTC) + timedelta(days=1)) == 1
    assert samples == ["audit_log"]

    # Inside the interval: the purge still runs, the probe does not.
    await log.log(AuditEntry(boundary="tool_call", user_id="u", detail="ok"))
    assert await log.purge_expired(before=datetime.now(UTC) + timedelta(days=1)) == 1
    assert samples == ["audit_log"]


@pytest.mark.asyncio
async def test_concurrent_writers_queue_behind_the_write_lock(
    log: SqliteAuditLog,
) -> None:
    """Overlapping log() and purge_expired() calls serialize, not fail.

    log() and purge_expired() share one aiosqlite connection, so a purge's
    `BEGIN IMMEDIATE` landing inside another writer's open transaction raises
    "cannot start a transaction within a transaction" instead of waiting. The
    write lock makes the second caller queue behind the first (#325 review).
    """
    old = datetime.now(UTC) - timedelta(days=2)
    await log._conn.executemany(
        "INSERT INTO audit_log (timestamp, user_id, agent_id) VALUES (?, ?, ?)",
        [(old.isoformat(), "u", "a") for _ in range(3)],
    )
    await log._conn.commit()

    entry = AuditEntry(boundary="tool_call", user_id="u", detail="ok")
    await asyncio.gather(
        log.log(entry),
        log.purge_expired(before=datetime.now(UTC) - timedelta(days=1)),
        log.purge_expired(before=datetime.now(UTC) - timedelta(days=1), limit=1),
    )

    cursor = await log._conn.execute("SELECT COUNT(*) FROM audit_log")
    assert (await cursor.fetchone())[0] == 1  # the new entry alone survives


@pytest.mark.asyncio
async def test_sqlite_audit_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact contracts for signatures, filter clauses, legacy schema upgrades, paging, purge limits, and health."""
    kw = inspect.Parameter.KEYWORD_ONLY
    assert inspect.signature(SqliteAuditLog.__init__).parameters["signer"].kind is kw
    sig_page = inspect.signature(SqliteAuditLog.get_page)
    assert sig_page.parameters["org_id"].kind is kw
    assert sig_page.parameters["limit"].default == 50
    sig_purge = inspect.signature(SqliteAuditLog.purge_expired)
    assert sig_purge.parameters["before"].kind is kw
    assert sig_purge.parameters["limit"].default == 1_000
    sig_entries = inspect.signature(SqliteAuditLog.get_entries)
    assert sig_entries.parameters["user_id"].kind is kw
    assert sig_entries.parameters["limit"].default == 100

    # L70: exact org_id empty-string inclusion vs user_id/agent_id empty-string exclusion, and None exclusion
    clause, vals = _build_filter_clause(user_id="", agent_id="", org_id="org-1")
    assert clause == "org_id = ?"
    assert vals == ["org-1"]
    clause_none, vals_none = _build_filter_clause(
        user_id=None,
        agent_id=None,
        org_id=None,  # type: ignore[arg-type]
    )
    assert clause_none == ""
    assert vals_none == []

    # L122 & L136: legacy table without proof columns gets ALTERed and all AUDIT_PAGE_INDEXES are created
    conn = await aiosqlite.connect(":memory:")
    try:
        await conn.execute(
            """CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                boundary TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL DEFAULT '',
                org_id TEXT NOT NULL DEFAULT '',
                team_id TEXT NOT NULL DEFAULT '',
                agent_id TEXT NOT NULL DEFAULT '',
                tool_name TEXT,
                verdict TEXT NOT NULL DEFAULT 'allowed',
                detail TEXT NOT NULL DEFAULT '',
                trace_id TEXT NOT NULL DEFAULT '',
                request_id TEXT NOT NULL DEFAULT ''
            )"""
        )
        await conn.commit()
        audit = SqliteAuditLog(conn)
        await audit.ensure_schema()

        cur = await conn.execute("PRAGMA table_info(audit_log)")
        cols = {row[1] for row in await cur.fetchall()}
        assert {"signature", "signing_key_id", "proof_type"} <= cols

        idx_cur = await conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        indexes = {row[0] for row in await idx_cur.fetchall()}
        assert set(AUDIT_PAGE_INDEXES.keys()) <= indexes

        # L160 & L297: get_page uses column[0] and get_entries preserves non-empty team_id
        await audit.log(
            AuditEntry(
                boundary="tool_call",
                user_id="u1",
                org_id="org-a",
                team_id="team-alpha",
                agent_id="a1",
                verdict="allowed",
                detail="ok",
            )
        )
        page = await audit.get_page(org_id="org-a")
        assert len(page.records) == 1
        assert page.records[0][1].boundary == "tool_call"

        entries = await audit.get_entries(org_id="org-a")
        assert len(entries) == 1
        assert entries[0].team_id == "team-alpha"

        # L214: negative limit must raise ValueError (kills <= -> ==)
        with pytest.raises(ValueError, match="limit must be positive"):
            await audit.purge_expired(before=datetime.now(UTC), limit=-1)

        # L251: _publish_table_health passes min_interval_s == 0.0
        captured: list[float] = []
        monkeypatch.setattr(sqlite_audit_mod, "retention_health_probe_due", lambda _k: True)

        async def _fake_sample(*_a: Any, **_kw: Any) -> object:
            return object()

        monkeypatch.setattr(sqlite_audit_mod, "sqlite_table_sample", _fake_sample)
        monkeypatch.setattr(
            sqlite_audit_mod,
            "publish_retention_table_health",
            lambda _k, _b, _s, *, min_interval_s: captured.append(min_interval_s),
        )
        await audit._publish_table_health()
        assert captured == [0.0]
    finally:
        await conn.close()

    # L233: cursor.rowcount == -1 clamps to 0 (kills max(rowcount, -1))
    class _FakeCursor:
        rowcount = -1

    class _FakeConn:
        async def execute(self, *_a: Any, **_kw: Any) -> _FakeCursor:
            return _FakeCursor()

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    fake_audit = SqliteAuditLog(_FakeConn())  # type: ignore[arg-type]
    monkeypatch.setattr(sqlite_audit_mod, "retention_health_probe_due", lambda _k: False)
    assert await fake_audit.purge_expired(before=datetime.now(UTC), limit=10) == 0
