"""Coverage for maistro.persistence.sqlite_outcomes.SqliteOutcomeStore against a real
in-memory sqlite3 DB (via aiosqlite)."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import aiosqlite
import pytest

from maistro.memory.exposure import MemoryExposureMode
from maistro.persistence.sqlite_outcomes import (
    _ADDED_COLUMNS,
    SqliteOutcomeStore,
    _load_tool_calls,
    _row_to_outcome,
    _utc_text,
)
from maistro.types.memory import Outcome


@pytest.fixture
async def store() -> AsyncIterator[SqliteOutcomeStore]:
    conn = await aiosqlite.connect(":memory:")
    s = SqliteOutcomeStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await s.ensure_schema()
    yield s
    await conn.close()


def make_outcome(**kwargs: object) -> Outcome:
    defaults: dict[str, object] = {
        "request_id": "r1",
        "task_type": "chat",
        "model_used": "gpt-4",
        "provider": "openai",
        "success": True,
        "user_id": "u1",
        "input_tokens": 10,
        "output_tokens": 5,
        "charged_microchips": 1,
    }
    defaults.update(kwargs)
    return Outcome(**defaults)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_record_returns_positive_id(store: SqliteOutcomeStore) -> None:
    oid = await store.record(make_outcome())
    assert oid == 1


@pytest.mark.asyncio
async def test_record_and_list_outcomes_roundtrip(store: SqliteOutcomeStore) -> None:
    await store.record(
        make_outcome(request_id="r1", tool_calls=[{"name": "bash", "arguments": {"x": 1}}])
    )
    outcomes = await store.list_outcomes()
    assert len(outcomes) == 1
    assert outcomes[0].request_id == "r1"
    assert outcomes[0].success is True
    assert outcomes[0].agent_id is None
    assert outcomes[0].tool_calls == [{"name": "bash", "arguments": {"x": 1}}]


@pytest.mark.asyncio
async def test_list_outcomes_filters_by_task_type(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(task_type="chat"))
    await store.record(make_outcome(task_type="code"))
    outcomes = await store.list_outcomes(task_type="code")
    assert len(outcomes) == 1
    assert outcomes[0].task_type == "code"


@pytest.mark.asyncio
async def test_list_outcomes_respects_limit(store: SqliteOutcomeStore) -> None:
    for i in range(5):
        await store.record(make_outcome(request_id=str(i)))
    outcomes = await store.list_outcomes(limit=2)
    assert len(outcomes) == 2


@pytest.mark.asyncio
async def test_get_task_completion_rate_computes_totals_and_by_model(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(make_outcome(task_type="chat", model_used="gpt-4", success=True))
    await store.record(make_outcome(task_type="chat", model_used="gpt-4", success=False))
    await store.record(make_outcome(task_type="chat", model_used="claude", success=True))
    result = await store.get_task_completion_rate(task_type="chat")
    assert result["total"] == 3
    assert result["succeeded"] == 2
    assert result["failed"] == 1
    assert result["rate"] == pytest.approx(2 / 3)
    assert result["by_model"]["gpt-4"] == {"total": 2, "succeeded": 1, "rate": 0.5}
    assert result["by_model"]["claude"] == {"total": 1, "succeeded": 1, "rate": 1.0}
    assert result["task_type"] == "chat"


@pytest.mark.asyncio
async def test_get_task_completion_rate_no_rows_returns_zero_rate(
    store: SqliteOutcomeStore,
) -> None:
    result = await store.get_task_completion_rate(task_type="missing")
    assert result == {
        "total": 0,
        "succeeded": 0,
        "failed": 0,
        "rate": 0.0,
        "by_model": {},
        "days": 7,
        "task_type": "missing",
    }


@pytest.mark.asyncio
async def test_get_task_completion_rate_no_task_type_filter_labels_all(
    store: SqliteOutcomeStore,
) -> None:
    result = await store.get_task_completion_rate()
    assert result["task_type"] == "all"


@pytest.mark.asyncio
async def test_get_usage_breakdown_groups_by_user_id(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(user_id="u1", input_tokens=10, output_tokens=5))
    await store.record(make_outcome(user_id="u1", input_tokens=20, output_tokens=0))
    await store.record(make_outcome(user_id="u2", input_tokens=1, output_tokens=1))
    rows = await store.get_usage_breakdown(group_by="user_id")
    by_group = {r["group"]: r for r in rows}
    assert by_group["u1"]["total_tokens"] == 35
    assert by_group["u1"]["request_count"] == 2
    assert by_group["u2"]["total_tokens"] == 2


@pytest.mark.asyncio
async def test_get_usage_breakdown_invalid_group_by_falls_back_to_user_id(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(make_outcome(user_id="u1"))
    rows = await store.get_usage_breakdown(group_by="not_a_real_column")
    assert rows[0]["group"] == "u1"


@pytest.mark.asyncio
async def test_get_usage_breakdown_empty_group_defaults_to_unknown(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(make_outcome(user_id=""))
    rows = await store.get_usage_breakdown(group_by="user_id")
    assert rows[0]["group"] == "(unknown)"


@pytest.mark.asyncio
async def test_get_usage_breakdown_days_zero_skips_date_filter(
    store: SqliteOutcomeStore,
) -> None:
    old = make_outcome(user_id="u1", created_at=datetime.now(UTC) - timedelta(days=999))
    await store.record(old)
    rows = await store.get_usage_breakdown(group_by="user_id", days=0)
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_get_daily_timeseries_with_group(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(user_id="u1", input_tokens=10, output_tokens=5))
    rows = await store.get_daily_timeseries(group_by="user_id")
    assert len(rows) == 1
    assert rows[0]["group"] == "u1"
    assert rows[0]["total_tokens"] == 15


@pytest.mark.asyncio
async def test_get_daily_timeseries_invalid_group_omits_grouping(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(make_outcome(user_id="u1"))
    rows = await store.get_daily_timeseries(group_by="not_a_real_column")
    assert rows[0]["group"] is None


@pytest.mark.asyncio
async def test_get_daily_timeseries_empty_group_by_omits_grouping(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(make_outcome(user_id="u1"))
    rows = await store.get_daily_timeseries()
    assert rows[0]["group"] is None


@pytest.mark.asyncio
async def test_get_experience_context_no_failures_returns_empty_string(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(make_outcome(task_type="chat", success=True))
    ctx = await store.get_experience_context("chat")
    assert ctx == ""


@pytest.mark.asyncio
async def test_get_experience_context_formats_recent_failures(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(
        make_outcome(task_type="chat", success=False, error_type="timeout", model_used="gpt-4")
    )
    ctx = await store.get_experience_context("chat")
    assert ctx == "## Recent Failure Patterns\n- timeout (model: gpt-4)"


@pytest.mark.asyncio
async def test_get_experience_context_respects_limit(store: SqliteOutcomeStore) -> None:
    for i in range(3):
        await store.record(make_outcome(task_type="chat", success=False, error_type=f"err{i}"))
    ctx = await store.get_experience_context("chat", limit=2)
    assert ctx.count("\n") == 2


@pytest.mark.asyncio
async def test_get_experience_context_filters_tool_calls_and_feedback(
    store: SqliteOutcomeStore,
) -> None:
    await store.record(
        make_outcome(
            task_type="chat",
            success=False,
            error_type="bash-failure",
            tool_calls=[{"name": "bash"}],
            node_id="node-1",
        )
    )
    await store.record(
        make_outcome(
            task_type="chat",
            success=True,
            thumb="down",
            thumb_comment="wrong output",
            tool_calls=[{"name": "bash"}],
            node_id="node-1",
        )
    )
    await store.record(
        make_outcome(
            task_type="chat",
            success=False,
            error_type="python-failure",
            tool_calls=[{"name": "python"}],
        )
    )

    ctx = await store.get_experience_context("chat", tool_name="bash")

    assert "bash-failure" in ctx
    assert "wrong output" in ctx
    assert "python-failure" not in ctx


# ---------------------------------------------------------------------------
# Scope (#844): every read took org_id/project_id and bound them into nothing,
# so a SQLite-backed deployment answered a scoped read with every tenant's
# rows while the PostgreSQL twin answered with one tenant's.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_outcomes_scopes_by_org(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(org_id="org-a", error_type="from-a"))
    await store.record(make_outcome(org_id="org-b", error_type="from-b"))

    found = await store.list_outcomes(org_id="org-a")

    assert [o.error_type for o in found] == ["from-a"]


@pytest.mark.asyncio
async def test_get_task_completion_rate_scopes_by_org(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(org_id="org-a", success=False))
    await store.record(make_outcome(org_id="org-a", success=True))
    await store.record(make_outcome(org_id="org-b", success=False, model_used="other"))

    scoped = await store.get_task_completion_rate(org_id="org-a")
    unscoped = await store.get_task_completion_rate()

    assert scoped["total"] == 2
    assert "other" not in scoped["by_model"]
    assert unscoped["total"] == 3, "no org named still means all of them"


@pytest.mark.asyncio
async def test_get_usage_breakdown_scopes_by_org(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(org_id="org-a", user_id="ua", input_tokens=10))
    await store.record(make_outcome(org_id="org-b", user_id="ub", input_tokens=99))

    rows = await store.get_usage_breakdown(group_by="user_id", org_id="org-a")

    assert [r["group"] for r in rows] == ["ua"]


@pytest.mark.asyncio
async def test_get_usage_breakdown_scopes_by_org_when_days_zero_opens_the_where(
    store: SqliteOutcomeStore,
) -> None:
    """`days <= 0` means "all time", not "all orgs" — the scope predicate has
    to open the WHERE clause when there is no cutoff to extend."""
    await store.record(make_outcome(org_id="org-a", user_id="ua"))
    await store.record(make_outcome(org_id="org-b", user_id="ub"))

    rows = await store.get_usage_breakdown(group_by="user_id", org_id="org-a", days=0)

    assert [r["group"] for r in rows] == ["ua"]


@pytest.mark.asyncio
async def test_get_daily_timeseries_scopes_by_org(store: SqliteOutcomeStore) -> None:
    await store.record(make_outcome(org_id="org-a", user_id="ua", input_tokens=10))
    await store.record(make_outcome(org_id="org-b", user_id="ub", input_tokens=99))

    rows = await store.get_daily_timeseries(group_by="user_id", org_id="org-a")

    assert [r["group"] for r in rows] == ["ua"]
    assert rows[0]["total_tokens"] == 15


@pytest.mark.asyncio
async def test_get_experience_context_scopes_by_org_and_project(
    store: SqliteOutcomeStore,
) -> None:
    """The sharp end of the defect: this text is injected verbatim into an
    agent's system prompt, so an unscoped read presented one tenant's failure
    as another's experience."""
    await store.record(
        make_outcome(
            task_type="chat", success=False, error_type="from-a-p1", org_id="org-a", project_id="p1"
        )
    )
    await store.record(
        make_outcome(
            task_type="chat", success=False, error_type="from-a-p2", org_id="org-a", project_id="p2"
        )
    )
    await store.record(
        make_outcome(
            task_type="chat", success=False, error_type="from-b-p1", org_id="org-b", project_id="p1"
        )
    )

    org_and_project = await store.get_experience_context("chat", org_id="org-a", project_id="p1")
    org_only = await store.get_experience_context("chat", org_id="org-a")

    assert "from-a-p1" in org_and_project
    assert "from-a-p2" not in org_and_project
    assert "from-b-p1" not in org_and_project
    # Both axes compose with AND: org-a alone sees both its projects.
    assert "from-a-p2" in org_only
    assert "from-b-p1" not in org_only


@pytest.mark.asyncio
async def test_list_thumbs_scopes_by_org(store: SqliteOutcomeStore) -> None:
    await store.record(
        make_outcome(org_id="org-a", thumb="down", thumb_comment="from-a", dag_id="d1")
    )
    await store.record(
        make_outcome(org_id="org-b", thumb="down", thumb_comment="from-b", dag_id="d1")
    )

    found = await store.list_thumbs(dag_id="d1", org_id="org-a")

    assert [o.thumb_comment for o in found] == ["from-a"]


@pytest.mark.asyncio
async def test_the_scope_predicate_is_in_the_query_not_a_post_filter(
    store: SqliteOutcomeStore,
) -> None:
    """A post-filter after a global fetch would spend the LIMIT on other
    tenants' rows: the one org-a row is older than five org-b rows, so
    fetch-then-filter would return nothing and the scoped query returns it."""
    for i in range(5):
        await store.record(make_outcome(org_id="org-b", error_type=f"newer-b-{i}"))
    await store.record(make_outcome(org_id="org-a", error_type="older-a"))

    found = await store.list_outcomes(org_id="org-a", limit=1)

    assert [o.error_type for o in found] == ["older-a"]


@pytest.mark.asyncio
async def test_a_scope_no_row_matches_returns_no_rows_not_every_row(
    store: SqliteOutcomeStore,
) -> None:
    """No implicit `default` scope: a scope that matches nothing returns
    nothing, rather than falling back to unfiltered visibility."""
    await store.record(make_outcome(org_id="org-a"))

    assert await store.list_outcomes(org_id="org-nobody") == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("read", "scope_kwargs"),
    [
        ("get_task_completion_rate", {"org_id": None}),
        ("get_usage_breakdown", {"org_id": None}),
        ("get_daily_timeseries", {"org_id": None}),
        ("get_experience_context", {"org_id": None}),
        ("get_experience_context", {"project_id": None}),
        ("list_outcomes", {"org_id": None}),
        ("list_thumbs", {"org_id": None}),
    ],
)
async def test_an_ambiguous_scope_fails_closed(
    store: SqliteOutcomeStore, read: str, scope_kwargs: dict[str, None]
) -> None:
    """`None` is a scope that failed to resolve, not one deliberately left
    unscoped — treating it as `''` would widen visibility exactly when scope
    resolution failed, so the store raises instead of guessing."""
    method = getattr(store, read)
    args = ("chat",) if read == "get_experience_context" else ()
    with pytest.raises(ValueError, match="ambiguous"):
        await method(*args, **scope_kwargs)


@pytest.mark.asyncio
async def test_the_scoped_read_walks_the_scope_index(store: SqliteOutcomeStore) -> None:
    """The composite backing the scoped pattern in production, mirroring
    PostgreSQL's `ix_outcomes_scope_task_time` from migration 010: without it
    every scoped read degrades to a full scan of the outcomes table."""
    cursor = await store._conn.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM outcomes "
        "WHERE org_id = ? AND project_id = ? AND task_type = ? AND created_at >= ?",
        ("org-a", "p1", "chat", "2000-01-01"),
    )
    plan = " ".join(str(row[3]) for row in await cursor.fetchall())

    assert "SCAN" not in plan
    assert "idx_outcomes_scope_task_time" in plan


@pytest.mark.asyncio
async def test_a_legacy_database_gains_the_scope_index(store: SqliteOutcomeStore) -> None:
    """`ensure_schema` runs `CREATE INDEX IF NOT EXISTS`, so the index arrives
    on an existing file rather than only on fresh ones."""
    cursor = await store._conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'outcomes'"
    )
    indexes = [row[0] for row in await cursor.fetchall()]
    assert "idx_outcomes_scope_task_time" in indexes


@pytest.mark.asyncio
async def test_sqlite_outcomes_mutation_contracts() -> None:
    """Exact contracts for signatures, legacy schema upgrade, usage/timeseries math, windows, and decoders."""
    kw = inspect.Parameter.KEYWORD_ONLY
    assert inspect.signature(SqliteOutcomeStore.record).parameters["actor"].kind is kw
    assert inspect.signature(SqliteOutcomeStore.get_usage_breakdown).parameters["days"].default == 7
    assert (
        inspect.signature(SqliteOutcomeStore.get_daily_timeseries).parameters["days"].default == 7
    )
    assert (
        inspect.signature(SqliteOutcomeStore.get_experience_context).parameters["limit"].default
        == 5
    )
    sig_list = inspect.signature(SqliteOutcomeStore.list_outcomes)
    assert sig_list.parameters["days"].default == 7
    assert sig_list.parameters["limit"].default == 50
    assert inspect.signature(SqliteOutcomeStore.list_thumbs).parameters["dag_id"].kind is kw

    # L130: legacy outcomes table without _ADDED_COLUMNS gets upgraded
    conn = await aiosqlite.connect(":memory:")
    try:
        await conn.execute(
            """CREATE TABLE outcomes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id TEXT NOT NULL DEFAULT '',
                task_type TEXT NOT NULL DEFAULT '',
                model_used TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT '',
                tool_calls TEXT NOT NULL DEFAULT '',
                success INTEGER NOT NULL DEFAULT 1,
                error_type TEXT NOT NULL DEFAULT '',
                response_time_ms INTEGER NOT NULL DEFAULT 0,
                team_id TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL DEFAULT '',
                agent_id TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                charged_microchips INTEGER NOT NULL DEFAULT 0,
                pricing_version TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )"""
        )
        await conn.commit()
        s = SqliteOutcomeStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await s.ensure_schema()

        cur = await conn.execute("PRAGMA table_info(outcomes)")
        cols = {row[1] for row in await cur.fetchall()}
        for col, _ddl in _ADDED_COLUMNS:
            assert col in cols

        now = datetime.now(UTC)

        # L223, L265, L577: session_id persistence + total - succeeded (2 - 1 == 1, vs 2 ^ 1 == 3)
        await s.record(
            make_outcome(
                user_id="u-main",
                session_id="sess-42",
                input_tokens=11,
                output_tokens=23,
                charged_microchips=47,
                response_time_ms=89,
                success=True,
                org_id="org-x",
                project_id="proj-x",
                created_at=now - timedelta(hours=2),
            )
        )
        await s.record(
            make_outcome(
                user_id="u-zero-rt",
                session_id="",
                input_tokens=5,
                output_tokens=7,
                charged_microchips=13,
                response_time_ms=0,
                success=False,
                org_id="org-x",
                project_id="proj-x",
                created_at=now - timedelta(days=2),
            )
        )

        # Verify session_id round-trip (kills L223 and L577)
        listed = await s.list_outcomes(org_id="org-x", project_id="proj-x")
        by_user = {o.user_id: o for o in listed}
        assert by_user["u-main"].session_id == "sess-42"
        assert by_user["u-zero-rt"].session_id == ""

        # L265: 2 total, 1 succeeded -> failed == 1 (kills 2 ^ 1 == 3)
        rate = await s.get_task_completion_rate(org_id="org-x", project_id="proj-x")
        assert rate["total"] == 2
        assert rate["succeeded"] == 1
        assert rate["failed"] == 1

        # L293 (days > 0 vs > 1, < 0, != 0), L309 (replace count=1), L321-327 exact breakdown columns
        bd_1d = await s.get_usage_breakdown(
            group_by="user_id", days=1, org_id="org-x", project_id="proj-x"
        )
        assert len(bd_1d) == 1
        row_main = bd_1d[0]
        assert row_main["group"] == "u-main"
        assert row_main["input_tokens"] == 11
        assert row_main["output_tokens"] == 23
        assert row_main["total_tokens"] == 34
        assert row_main["total_microchips"] == 47
        assert row_main["request_count"] == 1
        assert row_main["success_count"] == 1
        assert row_main["avg_response_ms"] == 89.0

        bd_all = await s.get_usage_breakdown(
            group_by="user_id", days=0, org_id="org-x", project_id="proj-x"
        )
        assert len(bd_all) == 2
        bd_by_u = {r["group"]: r for r in bd_all}
        assert bd_by_u["u-zero-rt"]["avg_response_ms"] == 0.0
        assert bd_by_u["u-zero-rt"]["request_count"] == 1
        assert bd_by_u["u-zero-rt"]["success_count"] == 0

        bd_neg = await s.get_usage_breakdown(
            group_by="user_id", days=-1, org_id="org-x", project_id="proj-x"
        )
        assert len(bd_neg) == 2

        # L377-395: daily timeseries both grouped and ungrouped with distinct column values
        ts_grouped = await s.get_daily_timeseries(
            group_by="user_id", days=1, org_id="org-x", project_id="proj-x"
        )
        assert len(ts_grouped) == 1
        g0 = ts_grouped[0]
        assert g0["date"] == (now - timedelta(hours=2)).date().isoformat()
        assert g0["group"] == "u-main"
        assert g0["input_tokens"] == 11
        assert g0["output_tokens"] == 23
        assert g0["total_tokens"] == 34
        assert g0["total_microchips"] == 47
        assert g0["request_count"] == 1

        ts_plain = await s.get_daily_timeseries(
            group_by="", days=1, org_id="org-x", project_id="proj-x"
        )
        assert len(ts_plain) == 1
        p0 = ts_plain[0]
        assert p0["date"] == (now - timedelta(hours=2)).date().isoformat()
        assert p0["group"] is None
        assert p0["input_tokens"] == 11
        assert p0["output_tokens"] == 23
        assert p0["total_tokens"] == 34
        assert p0["total_microchips"] == 47
        assert p0["request_count"] == 1

        # L417 (exact 7-day window) & L457 (if lines: blank separator only when failures also exist)
        await s.record(
            make_outcome(
                task_type="win7",
                success=False,
                error_type="in_window_err",
                created_at=now - timedelta(days=6, hours=12),
            )
        )
        await s.record(
            make_outcome(
                task_type="win7",
                success=False,
                error_type="too_old_err",
                created_at=now - timedelta(days=7, hours=12),
            )
        )
        ctx_win = await s.get_experience_context("win7")
        assert "in_window_err" in ctx_win
        assert "too_old_err" not in ctx_win

        await s.record(
            make_outcome(
                task_type="thumb_only",
                success=True,
                thumb="down",
                thumb_comment="bad tone",
                created_at=now - timedelta(hours=1),
            )
        )
        ctx_thumb_only = await s.get_experience_context("thumb_only")
        assert not ctx_thumb_only.startswith("\n")
        assert "bad tone" in ctx_thumb_only

        await s.record(
            make_outcome(
                task_type="win7",
                success=True,
                thumb="down",
                thumb_comment="also bad",
                created_at=now - timedelta(hours=1),
            )
        )
        ctx_both = await s.get_experience_context("win7")
        assert "\n\n" in ctx_both

        # L505: list_thumbs(dag_id=...) filters to dag_id + legacy '' vs unfiltered
        await s.record(make_outcome(thumb="up", dag_id="dag-1", created_at=now))
        await s.record(make_outcome(thumb="up", dag_id="dag-2", created_at=now))
        await s.record(make_outcome(thumb="up", dag_id="", created_at=now))
        t_dag1 = await s.list_thumbs(dag_id="dag-1")
        assert {o.dag_id for o in t_dag1} == {"dag-1", ""}
        t_all = await s.list_thumbs(dag_id="")
        assert {"dag-1", "dag-2", ""} <= {o.dag_id for o in t_all}
    finally:
        await conn.close()

    # L227: cursor.lastrowid None -> returns 0 (not 1 / -1)
    class _FakeCursor:
        lastrowid = None

    class _FakeConn:
        async def execute(self, *_a: Any, **_kw: Any) -> _FakeCursor:
            return _FakeCursor()

        async def commit(self) -> None:
            return None

    fake_store = SqliteOutcomeStore(
        _FakeConn(),  # type: ignore[arg-type]
        exposure_mode=MemoryExposureMode.AGENT_MANAGED,
    )
    assert await fake_store.record(make_outcome()) == 0

    # L525: _utc_text handles both naive (treated as UTC) and aware non-UTC datetimes
    assert _utc_text(datetime(2026, 1, 1, 12, 0)) == "2026-01-01T12:00:00+00:00"
    assert (
        _utc_text(datetime(2026, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=2))))
        == "2026-01-01T10:00:00+00:00"
    )

    # L540, L542, L544: _load_tool_calls legacy bytes repr + UnicodeDecodeError + ValueError + SyntaxError
    assert _load_tool_calls(b"[{'name': 'bash'}]") == [{"name": "bash"}]
    assert _load_tool_calls(b"\xff\xfe") == []
    assert _load_tool_calls("not_a_literal") == []
    assert _load_tool_calls("[{'bad':") == []

    # L584, L589, L590, L591: _row_to_outcome numeric defaults == 0
    minimal = _row_to_outcome({"id": 9, "success": 1, "created_at": "2026-01-01T00:00:00+00:00"})
    assert minimal.response_time_ms == 0
    assert minimal.input_tokens == 0
    assert minimal.output_tokens == 0
    assert minimal.charged_microchips == 0
