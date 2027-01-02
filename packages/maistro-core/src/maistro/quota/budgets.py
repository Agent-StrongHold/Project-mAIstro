"""User-managed budgets over the canonical Invocation reservation authority.

Settings live here. Enforcement stays on the quota door: every applicable
budget is reserved atomically before a provider call, and an exhausted budget
names itself. A user budget constrains only what it covers. Skipping setup
leaves the quota table empty, so model spend stays unlimited.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from maistro.capabilities.binding import Binding
from maistro.capabilities.invocation import Invocation
from maistro.quota.invocation_quota import (
    QuotaBudget,
    QuotaEstimate,
    QuotaUnit,
    require_amount,
    require_identifier,
)
from maistro.runs.goal_context import goal_context_of
from maistro.types.security import AuditEntry
from maistro.workspaces.agent_delegation.identity import AGENT_ID_PREFIX

_OPEN_PERIOD_END = (1 << 62) - 1


class BudgetUnit(StrEnum):
    MONEY = "money"
    TOKENS = "tokens"
    REQUESTS = "requests"


class BudgetScope(StrEnum):
    WORKSPACE = "workspace"
    NODE = "node"
    GRAPH = "graph"
    RUN = "run"
    GOAL = "goal"


_UNIT_TO_QUOTA: dict[BudgetUnit, QuotaUnit] = {
    BudgetUnit.MONEY: "micro_usd",
    BudgetUnit.TOKENS: "tokens",
    BudgetUnit.REQUESTS: "requests",
}


class BudgetLimitRaiseDenied(PermissionError):
    """The Agent tried to raise a limit only the user may raise."""


class BudgetNotFound(KeyError):
    """No live budget exists for that id."""


@dataclass(frozen=True)
class UserBudget:
    budget_id: str
    workspace_id: str
    unit: BudgetUnit
    limit: int
    scope: BudgetScope = BudgetScope.WORKSPACE
    scope_id: str | None = None
    period: str | None = None
    timezone: str = "UTC"
    parent_budget_id: str | None = None
    created_by: str = ""
    deleted: bool = False

    def __post_init__(self) -> None:
        require_identifier(self.budget_id, "budget_id")
        require_identifier(self.workspace_id, "workspace_id")
        require_amount(self.limit, "limit")
        if self.unit not in BudgetUnit:
            raise ValueError("unknown budget unit")
        if self.scope not in BudgetScope:
            raise ValueError("unknown budget scope")
        if self.scope is BudgetScope.WORKSPACE:
            if self.scope_id is not None:
                raise ValueError("a workspace budget has no scope_id")
        elif not self.scope_id:
            raise ValueError("a scoped budget needs a scope_id")
        if self.period is not None and self.period not in {"day", "week", "month"}:
            raise ValueError("period must be day, week, or month")
        _timezone(self.timezone)
        if self.parent_budget_id is not None:
            require_identifier(self.parent_budget_id, "parent_budget_id")


@dataclass(frozen=True)
class BudgetUsage:
    budget_id: str
    spent: int
    held: int
    limit: int

    @property
    def available(self) -> int:
        return self.limit - self.spent - self.held


class BudgetStore(Protocol):
    async def put(self, budget: UserBudget) -> None: ...

    async def get(self, budget_id: str) -> UserBudget | None: ...

    async def list_workspace(self, workspace_id: str) -> list[UserBudget]: ...

    async def list_all(self) -> list[UserBudget]: ...

    async def set_price(self, workspace_id: str, model: str, micro_usd_per_token: int) -> None: ...

    async def get_price(self, workspace_id: str, model: str) -> int | None: ...


class InMemoryBudgetStore:
    def __init__(self) -> None:
        self._rows: dict[str, UserBudget] = {}
        self._prices: dict[tuple[str, str], int] = {}

    async def put(self, budget: UserBudget) -> None:
        self._rows[budget.budget_id] = budget

    async def get(self, budget_id: str) -> UserBudget | None:
        return self._rows.get(budget_id)

    async def list_workspace(self, workspace_id: str) -> list[UserBudget]:
        return [
            row
            for row in self._rows.values()
            if row.workspace_id == workspace_id and not row.deleted
        ]

    async def list_all(self) -> list[UserBudget]:
        return [row for row in self._rows.values() if not row.deleted]

    async def set_price(self, workspace_id: str, model: str, micro_usd_per_token: int) -> None:
        require_identifier(workspace_id, "workspace_id")
        require_identifier(model, "model")
        require_amount(micro_usd_per_token, "micro_usd_per_token")
        self._prices[(workspace_id, model)] = micro_usd_per_token

    async def get_price(self, workspace_id: str, model: str) -> int | None:
        return self._prices.get((workspace_id, model))


_SQLITE_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS user_budgets (
        budget_id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        definition TEXT NOT NULL,
        deleted INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS user_model_prices (
        workspace_id TEXT NOT NULL,
        model TEXT NOT NULL,
        micro_usd_per_token INTEGER NOT NULL,
        PRIMARY KEY (workspace_id, model)
    )""",
)


class SqliteBudgetStore:
    def __init__(self, path: str | Path) -> None:
        if str(path) == ":memory:" or not str(path).strip():
            raise ValueError("user budgets require an explicit shared SQLite file")
        self._path = str(path)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=30)

    async def ensure_schema(self) -> None:
        conn = self._connect()
        try:
            for sql in _SQLITE_SCHEMA:
                conn.execute(sql)
            conn.commit()
        finally:
            conn.close()

    async def put(self, budget: UserBudget) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO user_budgets (budget_id, workspace_id, definition, deleted)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(budget_id) DO UPDATE SET
                     workspace_id = excluded.workspace_id,
                     definition = excluded.definition,
                     deleted = excluded.deleted""",
                (
                    budget.budget_id,
                    budget.workspace_id,
                    json.dumps(_budget_payload(budget), sort_keys=True),
                    1 if budget.deleted else 0,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    async def get(self, budget_id: str) -> UserBudget | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT definition FROM user_budgets WHERE budget_id = ?",
                (budget_id,),
            ).fetchone()
        finally:
            conn.close()
        return None if row is None else _budget_from_payload(json.loads(row[0]))

    async def list_workspace(self, workspace_id: str) -> list[UserBudget]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT definition FROM user_budgets WHERE workspace_id = ? AND deleted = 0",
                (workspace_id,),
            ).fetchall()
        finally:
            conn.close()
        return [_budget_from_payload(json.loads(row[0])) for row in rows]

    async def list_all(self) -> list[UserBudget]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT definition FROM user_budgets WHERE deleted = 0").fetchall()
        finally:
            conn.close()
        return [_budget_from_payload(json.loads(row[0])) for row in rows]

    async def set_price(self, workspace_id: str, model: str, micro_usd_per_token: int) -> None:
        require_identifier(workspace_id, "workspace_id")
        require_identifier(model, "model")
        require_amount(micro_usd_per_token, "micro_usd_per_token")
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO user_model_prices (workspace_id, model, micro_usd_per_token)
                   VALUES (?, ?, ?)
                   ON CONFLICT(workspace_id, model) DO UPDATE SET
                     micro_usd_per_token = excluded.micro_usd_per_token""",
                (workspace_id, model, micro_usd_per_token),
            )
            conn.commit()
        finally:
            conn.close()

    async def get_price(self, workspace_id: str, model: str) -> int | None:
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT micro_usd_per_token FROM user_model_prices
                   WHERE workspace_id = ? AND model = ?""",
                (workspace_id, model),
            ).fetchone()
        finally:
            conn.close()
        return None if row is None else int(row[0])


class PgBudgetStore:
    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_budgets (
                    budget_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    definition JSONB NOT NULL,
                    deleted BOOLEAN NOT NULL DEFAULT FALSE
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_model_prices (
                    workspace_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    micro_usd_per_token BIGINT NOT NULL,
                    PRIMARY KEY (workspace_id, model)
                )
                """
            )

    async def put(self, budget: UserBudget) -> None:
        payload = json.dumps(_budget_payload(budget), sort_keys=True)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """INSERT INTO user_budgets (budget_id, workspace_id, definition, deleted)
                   VALUES ($1, $2, $3::text::jsonb, $4)
                   ON CONFLICT (budget_id) DO UPDATE SET
                     workspace_id = EXCLUDED.workspace_id,
                     definition = EXCLUDED.definition,
                     deleted = EXCLUDED.deleted""",
                budget.budget_id,
                budget.workspace_id,
                payload,
                budget.deleted,
            )

    async def get(self, budget_id: str) -> UserBudget | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT definition::text FROM user_budgets WHERE budget_id=$1",
                budget_id,
            )
        if row is None:
            return None
        return _budget_from_payload(json.loads(row[0]))

    async def list_workspace(self, workspace_id: str) -> list[UserBudget]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT definition::text FROM user_budgets WHERE workspace_id=$1 AND deleted=FALSE",
                workspace_id,
            )
        return [_budget_from_payload(json.loads(row[0])) for row in rows]

    async def list_all(self) -> list[UserBudget]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("SELECT definition::text FROM user_budgets WHERE deleted=FALSE")
        return [_budget_from_payload(json.loads(row[0])) for row in rows]

    async def set_price(self, workspace_id: str, model: str, micro_usd_per_token: int) -> None:
        require_identifier(workspace_id, "workspace_id")
        require_identifier(model, "model")
        require_amount(micro_usd_per_token, "micro_usd_per_token")
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """INSERT INTO user_model_prices (workspace_id, model, micro_usd_per_token)
                   VALUES ($1, $2, $3)
                   ON CONFLICT (workspace_id, model) DO UPDATE SET
                     micro_usd_per_token = EXCLUDED.micro_usd_per_token""",
                workspace_id,
                model,
                micro_usd_per_token,
            )

    async def get_price(self, workspace_id: str, model: str) -> int | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT micro_usd_per_token FROM user_model_prices
                   WHERE workspace_id=$1 AND model=$2""",
                workspace_id,
                model,
            )
        return None if row is None else int(row["micro_usd_per_token"])


class BudgetService:
    """Create, read, change and remove user budgets, then publish them to quota."""

    def __init__(
        self,
        store: BudgetStore,
        quota: Any | None,
        *,
        audit_log: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        run_store: Any | None = None,
    ) -> None:
        self._store = store
        self._quota = quota
        self._audit = audit_log
        self._clock = clock or (lambda: datetime.now(UTC))
        self._runs = run_store
        self._publish_lock = asyncio.Lock()

    async def create(
        self,
        *,
        workspace_id: str,
        actor_id: str,
        unit: BudgetUnit | str,
        limit: int,
        scope: BudgetScope | str = BudgetScope.WORKSPACE,
        scope_id: str | None = None,
        period: str | None = None,
        timezone: str = "UTC",
        parent_budget_id: str | None = None,
    ) -> UserBudget:
        if parent_budget_id is not None:
            parent = await self.get(parent_budget_id)
            if parent.workspace_id != workspace_id:
                raise ValueError("parent budget belongs to another Workspace")
        budget = UserBudget(
            budget_id=uuid.uuid4().hex,
            workspace_id=workspace_id,
            unit=BudgetUnit(unit),
            limit=limit,
            scope=BudgetScope(scope),
            scope_id=scope_id,
            period=period,
            timezone=timezone,
            parent_budget_id=parent_budget_id,
            created_by=actor_id,
        )
        async with self._publish_lock:
            await self._store.put(budget)
            await self._publish(budget)
        await self._audit_change("budget.create", actor_id, budget)
        return budget

    async def get(self, budget_id: str) -> UserBudget:
        budget = await self._store.get(budget_id)
        if budget is None or budget.deleted:
            raise BudgetNotFound(budget_id)
        return budget

    async def list_workspace(self, workspace_id: str) -> list[UserBudget]:
        return await self._store.list_workspace(workspace_id)

    async def update(
        self,
        budget_id: str,
        *,
        actor_id: str,
        limit: int | None = None,
        period: str | None = None,
        timezone: str | None = None,
    ) -> UserBudget:
        current = await self.get(budget_id)
        new_limit = current.limit if limit is None else limit
        if actor_id.startswith(AGENT_ID_PREFIX) and new_limit > current.limit:
            raise BudgetLimitRaiseDenied("the Agent cannot raise its own limit")
        updated = replace(
            current,
            limit=new_limit,
            period=current.period if period is None else period,
            timezone=current.timezone if timezone is None else timezone,
        )
        previous_id = self._quota_id(current)
        async with self._publish_lock:
            await self._store.put(updated)
            await self._publish(updated)
            if previous_id != self._quota_id(updated):
                await self._retire(current, previous_id)
        await self._audit_change("budget.update", actor_id, updated)
        return updated

    async def delete(self, budget_id: str, *, actor_id: str) -> None:
        current = await self.get(budget_id)
        deleted = replace(current, deleted=True)
        async with self._publish_lock:
            await self._store.put(deleted)
            await self._publish(deleted)
        await self._audit_change("budget.delete", actor_id, deleted)

    async def usage(self, budget_id: str) -> BudgetUsage:
        budget = await self.get(budget_id)
        quota_id = self._quota_id(budget)
        if self._quota is None:
            return BudgetUsage(budget_id, 0, 0, budget.limit)
        try:
            balance = await self._quota.balance(quota_id)
        except KeyError:
            await self._publish(budget)
            balance = await self._quota.balance(quota_id)
        return BudgetUsage(budget_id, balance.spent, balance.held, budget.limit)

    async def set_price(
        self, workspace_id: str, model: str, micro_usd_per_token: int, *, actor_id: str
    ) -> None:
        await self._store.set_price(workspace_id, model, micro_usd_per_token)
        if self._audit is not None:
            await self._audit.log(
                AuditEntry(
                    boundary="budget",
                    user_id=actor_id,
                    action="budget.price",
                    detail=f"{workspace_id}:{model}",
                )
            )

    async def sync_periods(self) -> None:
        async with self._publish_lock:
            for budget in await self._store.list_all():
                fresh = await self._store.get(budget.budget_id)
                if fresh is None or fresh.deleted:
                    continue
                await self._publish(fresh)

    async def enrich_estimate(
        self, invocation: Invocation, binding: Binding, estimate: QuotaEstimate
    ) -> QuotaEstimate:
        request = _request_mapping(invocation.request)
        # max_tokens bounds output only. An unknown full-request ceiling stays
        # unknown unless the estimator already supplied one.
        tokens = estimate.tokens
        micro_usd = await self._money_bound(binding, request, estimate.micro_usd, tokens)
        graph_id, goal_id, lineage = await self._run_scopes(invocation, estimate)
        return replace(
            estimate,
            tokens=tokens,
            micro_usd=micro_usd,
            run_id=estimate.run_id or invocation.run_id,
            node_run_id=estimate.node_run_id or invocation.node_run_id,
            graph_id=graph_id,
            goal_id=goal_id,
            run_lineage=lineage or estimate.run_lineage,
        )

    async def _money_bound(
        self,
        binding: Binding,
        request: dict[str, Any],
        micro_usd: int | None,
        tokens: int | None,
    ) -> int | None:
        if micro_usd is not None or tokens is None:
            return micro_usd
        model = request.get("model")
        if not isinstance(model, str) or not model.strip() or not binding.workspace_id:
            return None
        price = await self._store.get_price(binding.workspace_id, model)
        if price is None:
            return None
        bound = tokens * price
        require_amount(bound, "micro_usd")
        return bound

    async def _run_scopes(
        self, invocation: Invocation, estimate: QuotaEstimate
    ) -> tuple[str | None, str | None, tuple[str, ...]]:
        graph_id = estimate.graph_id
        goal_id = estimate.goal_id
        lineage = estimate.run_lineage
        runs = self._runs
        if runs is None:
            return graph_id, goal_id, lineage
        run = await runs.get_run(invocation.run_id)
        if run is None:
            return graph_id, goal_id, lineage
        graph_id = graph_id or getattr(getattr(run, "graph", None), "graph_id", None)
        bound_goal = getattr(run, "goal_id", None)
        if isinstance(bound_goal, str) and bound_goal.strip():
            goal_id = bound_goal
        elif goal_id is None:
            context = goal_context_of(getattr(run, "provenance", None))
            if context is not None:
                goal_id = context.goal_id
        if not lineage:
            lineage = await self._ancestor_run_ids(run, runs)
        return graph_id, goal_id, lineage

    async def _ancestor_run_ids(self, run: Any, runs: Any) -> tuple[str, ...]:
        found: list[str] = []
        seen = {run.run_id}
        parent_id = getattr(run, "parent_run_id", None)
        while (
            isinstance(parent_id, str) and parent_id and parent_id not in seen and len(found) < 32
        ):
            found.append(parent_id)
            seen.add(parent_id)
            parent = await runs.get_run(parent_id)
            if parent is None:
                break
            parent_id = getattr(parent, "parent_run_id", None)
        return tuple(found)

    async def _publish(self, budget: UserBudget) -> None:
        if self._quota is None:
            return
        compiled = await self._compile(budget)
        upsert = getattr(self._quota, "upsert_budget", None)
        if upsert is None:
            await self._quota.register_budget(compiled)
            return
        await upsert(compiled)

    async def _retire(self, budget: UserBudget, quota_id: str) -> None:
        if self._quota is None:
            return
        compiled = replace(await self._compile(budget), budget_id=quota_id, active=False)
        upsert = getattr(self._quota, "upsert_budget", None)
        if upsert is None:
            return
        await upsert(compiled)

    async def _compile(self, budget: UserBudget) -> QuotaBudget:
        start, end = period_window(budget.period, budget.timezone, self._clock())
        scopes = _scope_fields(budget)
        parent = await self._parent_quota_id(budget.parent_budget_id)
        return QuotaBudget(
            budget_id=self._quota_id(budget),
            unit=_UNIT_TO_QUOTA[BudgetUnit(budget.unit)],
            limit=budget.limit,
            period_start=start,
            period_end=end,
            coverage_ref=f"user-budget:{budget.budget_id}",
            opening_spend=0,
            workspace_id=budget.workspace_id,
            user_managed=True,
            parent_budget_id=parent,
            active=not budget.deleted,
            run_id=scopes.get("run_id"),
            node_run_id=scopes.get("node_run_id"),
            graph_id=scopes.get("graph_id"),
            goal_id=scopes.get("goal_id"),
        )

    async def _parent_quota_id(self, parent_budget_id: str | None) -> str | None:
        if parent_budget_id is None:
            return None
        parent = await self._store.get(parent_budget_id)
        if parent is None or parent.deleted:
            return parent_budget_id
        return self._quota_id(parent)

    def _quota_id(self, budget: UserBudget) -> str:
        if budget.period is None:
            return budget.budget_id
        start, _end = period_window(budget.period, budget.timezone, self._clock())
        return f"{budget.budget_id}:{start}"

    async def _audit_change(self, action: str, actor_id: str, budget: UserBudget) -> None:
        if self._audit is None:
            return
        await self._audit.log(
            AuditEntry(
                boundary="budget",
                user_id=actor_id,
                action=action,
                detail=budget.budget_id,
                payload=json.dumps(
                    {"workspace_id": budget.workspace_id, "limit": budget.limit},
                    sort_keys=True,
                ),
            )
        )


class BudgetAwareQuota:
    """Renew recurring windows, then reserve on the wrapped quota door."""

    def __init__(self, inner: Any, service: BudgetService) -> None:
        self._inner = inner
        self._service = service

    async def reserve(self, invocation: Invocation, binding: Binding) -> None:
        await self._service.sync_periods()
        await self._inner.reserve(invocation, binding)

    async def observe(self, invocation: Invocation) -> None:
        await self._inner.observe(invocation)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def bind_budget_enforcement(context: Any, service: BudgetService) -> Any:
    """Point the composed Invocation service at the budget-aware quota door."""

    quota = context.quota
    if quota is None:
        return context
    original = quota._estimate

    async def estimate(invocation: Invocation, binding: Binding) -> QuotaEstimate:
        base = await original(invocation, binding)
        return await service.enrich_estimate(invocation, binding, base)

    quota._estimate = estimate
    wrapped = BudgetAwareQuota(quota, service)
    inner = getattr(context.invocations, "_invocations", None)
    if inner is not None:
        inner._quota = wrapped
    # Keep the concrete quota on the context so existing composition checks
    # still see the SQLite/PostgreSQL door. Invocations reserve through the
    # wrapper, which renews recurring windows first.
    return context


async def wire_budget_store(
    *,
    pg_pool: Any,
    db_pool: Any,
    database_url: str,
) -> BudgetStore:
    if pg_pool is not None:
        store = PgBudgetStore(pg_pool)
        await store.ensure_schema()
        return store
    if db_pool is not None:
        sqlite_path = database_url.removeprefix("sqlite:///").removeprefix("sqlite://")
        if sqlite_path and sqlite_path != ":memory:":
            sqlite_store = SqliteBudgetStore(sqlite_path)
            await sqlite_store.ensure_schema()
            return sqlite_store
    return InMemoryBudgetStore()


def period_window(period: str | None, timezone: str, now: datetime) -> tuple[int, int]:
    if period is None:
        return 0, _OPEN_PERIOD_END
    zone = _timezone(timezone)
    local = now.astimezone(zone)
    if period == "day":
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif period == "week":
        start = local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=local.weekday()
        )
        end = start + timedelta(days=7)
    elif period == "month":
        start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1)
        else:
            end = start.replace(month=start.month + 1)
    else:
        raise ValueError("period must be day, week, or month")
    return int(start.timestamp()), int(end.timestamp())


def _timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone {name}") from exc


def _scope_fields(budget: UserBudget) -> dict[str, str]:
    if budget.scope is BudgetScope.NODE:
        return {"node_run_id": budget.scope_id or ""}
    if budget.scope is BudgetScope.GRAPH:
        return {"graph_id": budget.scope_id or ""}
    if budget.scope is BudgetScope.RUN:
        return {"run_id": budget.scope_id or ""}
    if budget.scope is BudgetScope.GOAL:
        return {"goal_id": budget.scope_id or ""}
    return {}


def _request_mapping(request: Any) -> dict[str, Any]:
    if isinstance(request, dict):
        return request
    dump = getattr(request, "model_dump", None)
    if callable(dump):
        payload = dump()
        if isinstance(payload, dict):
            return payload
    return {}


def _budget_payload(budget: UserBudget) -> dict[str, Any]:
    payload = asdict(budget)
    payload["unit"] = str(budget.unit)
    payload["scope"] = str(budget.scope)
    return payload


def _budget_from_payload(payload: dict[str, Any]) -> UserBudget:
    return UserBudget(
        budget_id=payload["budget_id"],
        workspace_id=payload["workspace_id"],
        unit=BudgetUnit(payload["unit"]),
        limit=int(payload["limit"]),
        scope=BudgetScope(payload.get("scope", "workspace")),
        scope_id=payload.get("scope_id"),
        period=payload.get("period"),
        timezone=payload.get("timezone", "UTC"),
        parent_budget_id=payload.get("parent_budget_id"),
        created_by=payload.get("created_by", ""),
        deleted=bool(payload.get("deleted", False)),
    )
