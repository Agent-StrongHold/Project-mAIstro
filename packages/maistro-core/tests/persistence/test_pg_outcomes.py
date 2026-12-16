"""Coverage for maistro.persistence.pg_outcomes.PgOutcomeStore (was 0%).

Uses the same FakePool/FakeConnection asyncpg test double as
test_pg_learnings.py, recording exact SQL + params and returning canned rows.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.memory.exposure import MemoryExposureMode
from maistro.persistence.pg_outcomes import (
    _OUTCOME_SELECT,
    PgOutcomeStore,
    _load_tool_calls,
    _row_to_outcome,
)
from maistro.types.memory import Outcome


class FakeRecord(dict):
    """Mimics asyncpg.Record: supports both ``row["x"]`` and ``row.get("x")``."""


class Call:
    def __init__(self, method: str, query: str, args: tuple[Any, ...]) -> None:
        self.method = method
        self.query = query
        self.args = args


class FakeConnection:
    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._fetch_results: list[list[FakeRecord]] = []
        self._fetchrow_results: list[FakeRecord | None] = []

    def queue_fetch(self, rows: list[dict[str, Any]]) -> None:
        self._fetch_results.append([FakeRecord(r) for r in rows])

    def queue_fetchrow(self, row: dict[str, Any] | None) -> None:
        self._fetchrow_results.append(FakeRecord(row) if row is not None else None)

    async def fetch(self, query: str, *args: Any) -> list[FakeRecord]:
        self.calls.append(Call("fetch", query, args))
        return self._fetch_results.pop(0) if self._fetch_results else []

    async def fetchrow(self, query: str, *args: Any) -> FakeRecord | None:
        self.calls.append(Call("fetchrow", query, args))
        return self._fetchrow_results.pop(0) if self._fetchrow_results else None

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
def store(conn: FakeConnection) -> PgOutcomeStore:
    return PgOutcomeStore(FakePool(conn), exposure_mode=MemoryExposureMode.AGENT_MANAGED)


#: A fixed recording time, so the insert tuple is assertable.
RECORDED_AT = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)


def make_outcome(**overrides: Any) -> Outcome:
    defaults: dict[str, Any] = {
        "request_id": "req-1",
        "task_type": "coding",
        "model_used": "claude-opus",
        "provider": "anthropic",
        "tool_calls": [{"name": "bash"}],
        "success": True,
        "error_type": "",
        "response_time_ms": 1200,
        "org_id": "org-1",
        "team_id": "team-a",
        "project_id": "proj-a",
        "dag_id": "dag-a",
        "dag_run_id": "run-a",
        "node_id": "node-a",
        "thumb": "down",
        "thumb_comment": "wrong file",
        "eval_judge_score": 42.5,
        "user_id": "u1",
        "agent_id": "scribe",
        "input_tokens": 100,
        "output_tokens": 50,
        "charged_microchips": 10,
        "pricing_version": "v1",
        # Pinned rather than left to `now()`: `record` writes this column now,
        # so the insert tuple below asserts on it, and a default would make the
        # assertion a moving target. It used to be omitted from the INSERT
        # entirely, letting the column's server default decide when an outcome
        # happened while the in-memory and SQLite twins honoured the caller —
        # so every time-windowed read answered a different question here (#696).
        "created_at": RECORDED_AT,
    }
    defaults.update(overrides)
    return Outcome(**defaults)


# --------------------------------------------------------------------------
# record()
# --------------------------------------------------------------------------


async def test_record_inserts_with_all_fields_and_returns_id(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"id": 55})

    new_id = await store.record(make_outcome())

    assert new_id == 55
    call = conn.calls[0]
    assert call.method == "fetchrow"
    assert "INSERT INTO outcomes" in call.query
    assert "RETURNING id" in call.query
    # This tuple used to pin `"[{'name': 'bash'}]"` -- the Python repr, with
    # single quotes, which PostgreSQL rejects as JSONB. The test asserted the
    # defect rather than catching it, because a FakeConnection accepts any
    # string. `json.dumps` is what the column actually takes.
    #
    # `org_id` was missing from the INSERT entirely, and is NOT NULL in
    # migration 001 with no DDL default, so every insert was a
    # NotNullViolation -- and a default would only have traded that for a row
    # that silently lost the org scope `ix_outcomes_org_task` keys on (#122).
    assert call.args == (
        "req-1",
        "coding",
        "claude-opus",
        "anthropic",
        '[{"name": "bash"}]',
        True,
        "",
        1200,
        # org_id, which the insert used to omit while every read path filtered
        # on it — see #122.
        "org-1",
        "team-a",
        "u1",
        "scribe",
        100,
        50,
        10,
        "v1",
        # Scope and feedback, none of which had a column before migration 006.
        # `project_id` being dropped meant one project's failure narrative
        # could be injected into another's prompt; `thumb` being dropped meant
        # a thumbs-down became an ordinary successful row that the learning
        # loop could never see again.
        "proj-a",
        "dag-a",
        "run-a",
        "node-a",
        "down",
        "wrong file",
        42.5,
        RECORDED_AT,
        # The canonical producer, NULL because this outcome was recorded with
        # no execution in scope. Beside the DAG identity above rather than
        # instead of it: `dag_run_id` names a real hive-conductor object the
        # Conductor UI reads (#709).
        None,
        None,
        None,
        # `None`, because `make_outcome` leaves the count unset: a writer that
        # did not count binds NULL rather than a measured zero (#717).
        None,
        # The session, NULL because this outcome was recorded outside one. It
        # is bound here rather than into `request_id`, which is what
        # `agents/base.py` used to do (#748).
        None,
    )


async def test_record_defaults_missing_agent_id_to_empty_string(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetchrow({"id": 1})

    await store.record(make_outcome(agent_id=None))

    call = conn.calls[0]
    # Positional index derived from the query's own column list rather than
    # hardcoded: this assertion silently pointed at user_id once the insert
    # gained org_id (#122), which is the failure mode of asserting on argument
    # tuples at all.
    columns = call.query.split("(", 1)[1].split(")", 1)[0]
    position = [c.strip() for c in columns.split(",")].index("agent_id")

    assert call.args[position] == ""


async def test_record_returns_zero_when_no_row(store: PgOutcomeStore, conn: FakeConnection) -> None:
    conn.queue_fetchrow(None)

    new_id = await store.record(make_outcome())

    assert new_id == 0


# --------------------------------------------------------------------------
# get_task_completion_rate()
# --------------------------------------------------------------------------


async def test_get_task_completion_rate_filters_by_task_type_when_given(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {"success": True, "model_used": "claude"},
            {"success": False, "model_used": "claude"},
            {"success": True, "model_used": "gpt"},
        ]
    )

    result = await store.get_task_completion_rate(task_type="coding", days=3)

    call = conn.calls[0]
    assert "AND task_type = $2" in call.query
    assert call.args[0] is not None  # cutoff datetime
    assert call.args[1] == "coding"

    assert result["total"] == 3
    assert result["succeeded"] == 2
    assert result["failed"] == 1
    assert result["rate"] == pytest.approx(2 / 3)
    assert result["task_type"] == "coding"
    assert result["days"] == 3
    assert result["by_model"]["claude"] == {"total": 2, "succeeded": 1, "rate": 0.5}
    assert result["by_model"]["gpt"] == {"total": 1, "succeeded": 1, "rate": 1.0}


async def test_get_task_completion_rate_omits_filter_when_task_type_absent(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    result = await store.get_task_completion_rate()

    call = conn.calls[0]
    assert "task_type" not in call.query
    assert len(call.args) == 1
    assert result["task_type"] == "all"
    assert result["total"] == 0
    assert result["rate"] == 0.0
    assert result["by_model"] == {}


async def test_get_task_completion_rate_zero_total_rate_is_zero(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    result = await store.get_task_completion_rate(days=1)

    assert result["rate"] == 0.0
    assert result["failed"] == 0


# --------------------------------------------------------------------------
# get_usage_breakdown()
# --------------------------------------------------------------------------


async def test_get_usage_breakdown_uses_allowed_group_by_column(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {
                "grp": "team-a",
                "input_tokens": 100,
                "output_tokens": 50,
                "total_tokens": 150,
                "total_microchips": 10,
                "request_count": 2,
                "success_count": 1,
                "avg_response_ms": 500.5,
            }
        ]
    )

    results = await store.get_usage_breakdown(group_by="team_id", days=7)

    call = conn.calls[0]
    assert "team_id AS grp" in call.query
    assert "GROUP BY team_id" in call.query
    assert "WHERE created_at >= $1" in call.query
    assert len(call.args) == 1

    assert results == [
        {
            "group": "team-a",
            "input_tokens": 100,
            "output_tokens": 50,
            "total_tokens": 150,
            "total_microchips": 10,
            "request_count": 2,
            "success_count": 1,
            "avg_response_ms": 500.5,
        }
    ]


async def test_get_usage_breakdown_falls_back_to_user_id_for_disallowed_column(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    await store.get_usage_breakdown(group_by="DROP TABLE outcomes; --")

    call = conn.calls[0]
    assert "user_id AS grp" in call.query
    assert "GROUP BY user_id" in call.query
    assert "DROP TABLE" not in call.query


async def test_get_usage_breakdown_no_days_filter_when_days_zero(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    await store.get_usage_breakdown(group_by="model_used", days=0)

    call = conn.calls[0]
    assert "WHERE" not in call.query
    assert call.args == ()


async def test_get_usage_breakdown_handles_null_group_and_avg(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {
                "grp": None,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "total_microchips": 0,
                "request_count": 0,
                "success_count": 0,
                "avg_response_ms": None,
            }
        ]
    )

    [result] = await store.get_usage_breakdown(group_by="provider")

    assert result["group"] == "(unknown)"
    assert result["avg_response_ms"] == 0.0


# --------------------------------------------------------------------------
# get_daily_timeseries()
# --------------------------------------------------------------------------


async def test_get_daily_timeseries_with_group_by(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {
                "day": "2026-06-01",
                "grp": "agent-x",
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
                "total_microchips": 1,
                "request_count": 1,
            }
        ]
    )

    results = await store.get_daily_timeseries(group_by="agent_id", days=5)

    call = conn.calls[0]
    assert "agent_id AS grp" in call.query
    assert "GROUP BY day, agent_id" in call.query
    assert results[0]["date"] == "2026-06-01"
    assert results[0]["group"] == "agent-x"


async def test_get_daily_timeseries_without_group_by(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch(
        [
            {
                "day": "2026-06-01",
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
                "total_microchips": 1,
                "request_count": 1,
            }
        ]
    )

    results = await store.get_daily_timeseries()

    call = conn.calls[0]
    assert "GROUP BY day" in call.query
    assert "grp" not in call.query
    assert results[0]["group"] is None


async def test_get_daily_timeseries_ignores_disallowed_group_by(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    await store.get_daily_timeseries(group_by="not_a_real_column")

    call = conn.calls[0]
    assert "GROUP BY day" in call.query
    assert "not_a_real_column" not in call.query


# --------------------------------------------------------------------------
# get_experience_context()
# --------------------------------------------------------------------------


async def test_get_experience_context_returns_empty_string_when_no_failures(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    result = await store.get_experience_context("coding")

    assert result == ""


async def test_get_experience_context_formats_failure_lines(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    """Two queries now, and the shared formatter renders both (#122).

    The old assertion pinned a bespoke `"Recent failures:"` heading that
    `InMemoryOutcomeStore` never produced -- the two implementations of one
    protocol rendered different prompts from the same rows. This store now
    delegates to the same `_format_failure_lines` / `_format_thumb_lines`,
    so the headings come from one place.
    """
    conn.queue_fetch(
        [
            {"id": 2, "success": False, "error_type": "rate_limit", "model_used": "gpt"},
            {"id": 1, "success": False, "error_type": "timeout", "model_used": "claude"},
        ]
    )
    conn.queue_fetch([])  # the thumbs-down leg

    result = await store.get_experience_context("coding", tool_name="bash", limit=2)

    call = conn.calls[0]
    assert call.query.strip().startswith(_OUTCOME_SELECT)
    assert "SELECT *" not in call.query
    assert "success = false" in call.query
    assert call.args[0] == "coding"
    # `tool_name` is a JSONB containment predicate, not a string match, so a
    # tool named `bash` cannot match a call to `bash_login`.
    assert "tool_calls @>" in call.query
    assert '[{"name": "bash"}]' in call.args
    assert call.args[-1] == 2, "limit is the last placeholder"

    # Rendered oldest-first among the most recent `limit`, which is what the
    # in-memory store's `[-limit:]` slice produces. The rows arrive DESC and
    # are reversed, so `timeout` (id 1) precedes `rate_limit` (id 2).
    assert result == (
        "## Recent Failure Patterns\n- timeout (model: claude)\n- rate_limit (model: gpt)"
    )


async def test_get_experience_context_surfaces_thumbs_down(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    """The half of the contract that had no column until migration 006.

    `InMemoryOutcomeStore` surfaces hard failures *and* thumbs-down, so a
    thumbs-down accepted by the feedback service reaches the next run's
    prompt. Without a `thumb` column this store could not do that at all.
    """
    conn.queue_fetch([])  # no hard failures
    conn.queue_fetch(
        [
            {
                "id": 9,
                "success": True,
                "thumb": "down",
                "thumb_comment": "wrong file",
                "node_id": "n7",
                "task_type": "coding",
            }
        ]
    )

    result = await store.get_experience_context("coding")

    assert "thumb = 'down'" in conn.calls[1].query
    assert result == "## User Thumbs-Down Patterns\n- node=n7 task=coding — wrong file"


# --------------------------------------------------------------------------
# list_outcomes()
# --------------------------------------------------------------------------


async def test_list_outcomes_filters_by_task_type_and_appends_limit_placeholder(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    await store.list_outcomes(task_type="coding", days=3, limit=10)

    call = conn.calls[0]
    assert "AND task_type = $2" in call.query
    assert "LIMIT $3" in call.query
    assert call.args[1] == "coding"
    assert call.args[2] == 10


async def test_list_outcomes_without_task_type_uses_limit_placeholder_2(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    await store.list_outcomes(days=3, limit=10)

    call = conn.calls[0]
    where_clause = call.query.split("WHERE", 1)[1]
    assert "task_type" not in where_clause
    assert "SELECT *" not in call.query
    assert "LIMIT $2" in call.query
    assert call.args[1] == 10


async def test_list_outcomes_maps_rows_to_outcome_dataclasses(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    created = datetime(2026, 6, 1, tzinfo=UTC)
    conn.queue_fetch(
        [
            {
                "id": 3,
                "request_id": "req-3",
                "task_type": "coding",
                "model_used": "claude",
                "success": False,
                "error_type": "timeout",
                "response_time_ms": 999,
                "team_id": "team-a",
                "user_id": "u3",
                "agent_id": "",
                "input_tokens": 20,
                "output_tokens": 30,
                "charged_microchips": 5,
                "pricing_version": "v2",
                "created_at": created,
            }
        ]
    )

    [outcome] = await store.list_outcomes()

    assert outcome.id == 3
    assert outcome.request_id == "req-3"
    assert outcome.task_type == "coding"
    assert outcome.model_used == "claude"
    assert outcome.success is False
    assert outcome.error_type == "timeout"
    assert outcome.response_time_ms == 999
    assert outcome.team_id == "team-a"
    assert outcome.user_id == "u3"
    assert outcome.agent_id is None  # "" coerced to None
    assert outcome.input_tokens == 20
    assert outcome.output_tokens == 30
    assert outcome.charged_microchips == 5
    assert outcome.pricing_version == "v2"
    assert outcome.created_at == created


# ---------------------------------------------------------------------------
# Scope (#844): the org/project predicates render from the one shared rule
# (`outcome_scope`) that the SQLite twin now renders too, so the two durable
# backends cannot disagree about what a scope means.
# ---------------------------------------------------------------------------


async def test_list_outcomes_binds_the_org_scope_predicate(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    conn.queue_fetch([])

    await store.list_outcomes(org_id="org-a")

    call = conn.calls[0]
    assert "AND org_id = $2" in call.query
    assert call.args[1] == "org-a"
    assert "LIMIT $3" in call.query


async def test_get_usage_breakdown_days_zero_opens_the_where_with_the_scope(
    store: PgOutcomeStore, conn: FakeConnection
) -> None:
    """`days <= 0` means "all time", not "all orgs": with no cutoff to extend,
    the scope predicate has to open the WHERE clause."""
    conn.queue_fetch([])

    await store.get_usage_breakdown(days=0, org_id="org-a")

    call = conn.calls[0]
    assert "WHERE org_id = $1" in call.query
    assert "AND" not in call.query.split("WHERE", 1)[1]
    assert call.args == ("org-a",)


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
    store: PgOutcomeStore, read: str, scope_kwargs: dict[str, None]
) -> None:
    """`None` is a scope that failed to resolve, not one deliberately left
    unscoped. It used to fall through `if value:` and read globally — the
    widening every fail-closed check exists to stop — so it raises now."""
    method = getattr(store, read)
    args = ("chat",) if read == "get_experience_context" else ()
    with pytest.raises(ValueError, match="ambiguous"):
        await method(*args, **scope_kwargs)


async def test_pg_outcomes_mutation_contracts(store: PgOutcomeStore, conn: FakeConnection) -> None:
    # L68/L172/L213/L274/L331/L401/L402/L423 keyword-only params & exact defaults
    assert (
        inspect.signature(PgOutcomeStore.record).parameters["actor"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(PgOutcomeStore.list_thumbs).parameters["dag_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(PgOutcomeStore.get_task_completion_rate).parameters["days"].default == 7
    )
    assert inspect.signature(PgOutcomeStore.get_usage_breakdown).parameters["days"].default == 7
    assert inspect.signature(PgOutcomeStore.get_daily_timeseries).parameters["days"].default == 7
    assert inspect.signature(PgOutcomeStore.get_experience_context).parameters["limit"].default == 5
    assert inspect.signature(PgOutcomeStore.list_outcomes).parameters["days"].default == 7
    assert inspect.signature(PgOutcomeStore.list_outcomes).parameters["limit"].default == 50

    now = datetime.now(UTC)

    # L177/L203 get_task_completion_rate cutoff is now - 7d AND failed = total - succeeded (2 - 1 = 1 != 2 ^ 1 = 3)
    conn.queue_fetch(
        [
            {"model_used": "m1", "success": True},
            {"model_used": "m1", "success": False},
        ]
    )
    rate = await store.get_task_completion_rate()
    assert rate["failed"] == 1
    cutoff_rate = conn.calls[-1].args[0]
    assert abs((now - timedelta(days=7) - cutoff_rate).total_seconds()) < 10

    # L233/L234/L249 get_usage_breakdown: days=1 uses cutoff (kills >1 & Sub->Add);
    # days=-1 uses all-time branch (kills !=0); days=0 with BOTH org+project has exactly 1 WHERE (kills replace(..., 2))
    conn.queue_fetch([])
    await store.get_usage_breakdown(days=1)
    assert "WHERE created_at >= $1" in conn.calls[-1].query
    assert abs((now - timedelta(days=1) - conn.calls[-1].args[0]).total_seconds()) < 10

    conn.queue_fetch([])
    await store.get_usage_breakdown(days=-1, org_id="o1", project_id="p1")
    q_neg = conn.calls[-1].query
    assert q_neg.count(" WHERE ") == 1 and "AND project_id = $2" in q_neg

    # L281 get_daily_timeseries cutoff is now - 7d
    conn.queue_fetch([])
    await store.get_daily_timeseries()
    assert abs((now - timedelta(days=7) - conn.calls[-1].args[0]).total_seconds()) < 10

    # L357 get_experience_context cutoff is exactly now - 7d (kills 8, 6, +)
    conn.queue_fetch([])
    conn.queue_fetch([])
    await store.get_experience_context("chat")
    assert abs((now - timedelta(days=7) - conn.calls[-1].args[1]).total_seconds()) < 10

    # L407 list_outcomes cutoff is now - 7d
    conn.queue_fetch([])
    await store.list_outcomes()
    assert abs((now - timedelta(days=7) - conn.calls[-1].args[0]).total_seconds()) < 10

    # L439/L442 list_thumbs cutoff is now - days AND dag_id filter applied iff truthy
    conn.queue_fetch([])
    await store.list_thumbs(days=7, dag_id="")
    assert "dag_id =" not in conn.calls[-1].query
    assert abs((now - timedelta(days=7) - conn.calls[-1].args[0]).total_seconds()) < 10

    conn.queue_fetch([])
    await store.list_thumbs(days=7, dag_id="dag-1")
    assert "dag_id =" in conn.calls[-1].query

    # L470/477/482/483/484/492/493/494 _row_to_outcome exact 0 defaults and non-empty string preservation
    o_min = _row_to_outcome(FakeRecord({"id": 1, "success": True}))
    assert o_min.response_time_ms == 0
    assert o_min.input_tokens == 0
    assert o_min.output_tokens == 0
    assert o_min.charged_microchips == 0
    assert (o_min.session_id, o_min.run_id, o_min.node_run_id, o_min.attempt_id) == ("", "", "", "")

    o_full = _row_to_outcome(
        FakeRecord(
            {
                "id": 2,
                "success": True,
                "session_id": "s1",
                "run_id": "r1",
                "node_run_id": "nr1",
                "attempt_id": "a1",
            }
        )
    )
    assert (o_full.session_id, o_full.run_id, o_full.node_run_id, o_full.attempt_id) == (
        "s1",
        "r1",
        "nr1",
        "a1",
    )

    # L509-L518 _load_tool_calls: None, list, str, bytes, bytearray, invalid JSON (ValueError),
    # non-list JSON, and non-text object
    assert _load_tool_calls(None) == []
    assert _load_tool_calls([{"name": "a"}, "skip"]) == [{"name": "a"}]
    assert _load_tool_calls('[{"name": "s"}, 1]') == [{"name": "s"}]
    assert _load_tool_calls(b'[{"name": "b"}]') == [{"name": "b"}]
    assert _load_tool_calls(bytearray(b'[{"name": "ba"}]')) == [{"name": "ba"}]
    assert _load_tool_calls("{invalid") == []
    assert _load_tool_calls('{"not": "list"}') == []
    assert _load_tool_calls(12345) == []
