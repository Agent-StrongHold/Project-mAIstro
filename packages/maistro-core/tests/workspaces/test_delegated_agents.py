"""Stable delegated agent IDs and authority records on every backend (#3372)."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from maistro.events.envelope import InMemoryEventStore, SqliteEventStore
from maistro.events.pg_envelope import PgEventStore
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.store import InMemoryRunStore
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.testing.postgres import postgres_dsn, temp_postgres_database
from maistro.workspaces.agent_delegation import (
    REVOKE_EVENT_TYPE,
    TASK_SERVICE_PRINCIPAL_ID,
    AgentAuthorityRefused,
    PgWorkshopAgentGrantStore,
    wire_workshop_agent_grant_store,
    workspace_agent_principal_id,
)
from maistro.workspaces.agent_delegation import agents as agents_module
from maistro.workspaces.agent_delegation.agents import (
    CREATED_EVENT,
    DEFAULT_LIMITS,
    RETIRED_EVENT,
    UPDATED_EVENT,
    DelegatedAgents,
)
from maistro.workspaces.agent_delegation.identity import (
    AgentId,
    AgentKind,
    AgentNotFound,
    AgentRevisionConflict,
    Budget,
    DelegatedAgent,
    DelegationLimits,
    is_agent_id,
)
from maistro.workspaces.agent_delegation.identity_rows import (
    DELEGATED_AGENTS_SCHEMA,
    PostgresAgentRows,
)
from maistro.workspaces.agent_delegation.model import LEGACY_RETIRED_BY
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")


def _uid(prefix: str = "user") -> str:
    return f"{prefix}:{uuid4().hex[:10]}"


def _in(hours: float) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


def _limits(**changes: Any) -> DelegationLimits:
    base: dict[str, Any] = {
        "permissions": frozenset({"run", "files.write"}),
        "resources": frozenset({"repo/a"}),
        "tools": frozenset({"git"}),
        "memory_read": frozenset({"project"}),
        "may_delegate": True,
        "budget": Budget(amount_minor=500, currency="USD"),
    }
    return DelegationLimits(**{**base, **changes})


class World:
    def __init__(self, kind: str, workspaces: Any, projects: Any, events: Any, wire: Any):
        self.kind = kind
        self.workspaces = workspaces
        self.projects = projects
        self.events = events
        self.wire = wire
        self.user = _uid()
        self.ws = ""
        self.grants: Any = None
        self.peer: DelegatedAgents

    async def start(self) -> World:
        self.ws = (await self.workspaces.create(creator_user_id=self.user, name="W")).workspace_id
        self.grants = await self.wire(0)
        self.peer = self.grants.agents if self.kind == "memory" else (await self.wire(1)).agents
        return self

    @property
    def agents(self) -> DelegatedAgents:
        return self.grants.agents

    async def parent(self, **changes: Any) -> DelegatedAgent:
        agent = await self.agents.ensure_persistent(self.user, self.ws)
        return await self.agents.update(
            self.user, agent.agent_id, _limits(**changes), expected_revision=agent.revision
        )

    async def child(self, parent: DelegatedAgent, **changes: Any) -> DelegatedAgent:
        return await self.agents.create_task(
            self.user, parent_agent_id=parent.agent_id, task_id="t-1", limits=_limits(**changes)
        )

    async def resolve(self, agent_id: str, **changes: str) -> DelegatedAgent:
        args = {"user_id": self.user, "workspace_id": self.ws, "permission": "run", **changes}
        return await self.agents.resolve(agent_id, **args)

    async def audit(self) -> list[Any]:
        return list(await self.events.list_stream(f"scope:delegated-agents:{self.user}"))


def _dsn() -> str:
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty")
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")
    return dsn


BACKENDS = ("memory", "sqlite", "postgres")


@pytest.fixture(params=BACKENDS)
async def world(request: Any, tmp_path: Any) -> Any:
    if request.param == "memory":
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        events = InMemoryEventStore()

        async def wire(_: int) -> Any:
            return await wire_workshop_agent_grant_store(
                None, workspace_store=workspaces, event_store=events
            )

        yield await World("memory", workspaces, projects, events, wire).start()
        return

    if request.param == "sqlite":
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        conns = [await aiosqlite.connect(tmp_path / "a.db") for _ in range(2)]
        try:
            stores = []
            for conn in conns:
                sp = SqliteProjectScopeStore(conn)
                sw = SqliteWorkspaceStore(conn, project_store=sp)
                se = SqliteEventStore(conn)
                for store in (sp, sw, se):
                    await store.ensure_schema()
                stores.append((sw, sp, se))

            async def wire_sqlite(i: int) -> Any:
                return await wire_workshop_agent_grant_store(
                    conns[i], workspace_store=stores[i][0], event_store=stores[i][2]
                )

            yield await World("sqlite", *stores[0], wire_sqlite).start()
        finally:
            for conn in conns:
                await conn.close()
        return

    dsn = _dsn()
    import asyncpg

    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    pools = [await asyncpg.create_pool(dsn, min_size=1, max_size=4) for _ in range(2)]
    try:
        scopes = [PgProjectScopeStore(p) for p in pools]
        spaces = [PgWorkspaceStore(p, project_store=s) for p, s in zip(pools, scopes, strict=True)]
        logs = [PgEventStore(p) for p in pools]
        await logs[0].ensure_schema()

        async def wire_pg(i: int) -> Any:
            return await wire_workshop_agent_grant_store(
                None, pg_pool=pools[i], workspace_store=spaces[i], event_store=logs[i]
            )

        yield await World("postgres", spaces[0], scopes[0], logs[0], wire_pg).start()
    finally:
        for pool in pools:
            await pool.close()


# --- identifiers ------------------------------------------------------------


@pytest.mark.parametrize("part", ["alice", "a:b", "a/b_3A", "auth0|x y", "100%", "zoë", "_"])
@pytest.mark.parametrize("scoped", [True, False])
def test_ids_round_trip(part: str, scoped: bool) -> None:
    minted = AgentId.mint(part, part if scoped else None, AgentKind.PERSISTENT)
    text = str(minted)
    assert text.count(":") == 4 and "/" not in text and "%" not in text
    assert is_agent_id(text)
    assert AgentId.parse(text) == minted


def test_shifted_separators_give_different_ids() -> None:
    uid = uuid4().hex
    left = AgentId("a:b", "c", AgentKind.TASK, uid)
    right = AgentId("a", "b:c", AgentKind.TASK, uid)
    assert str(left) != str(right)


_U = "0" * 31 + "a"


@pytest.mark.parametrize(
    "bad",
    [
        "workspace-agent:w",
        "maistro-agent:u:w:task",
        f"maistro-agent::w:task:{_U}",
        f"maistro-agent:u::task:{_U}",
        f"maistro-agent:u:w:admin:{_U}",
        f"maistro-agent:u:w:task:{_U.upper()}",
        f"maistro-agent:_75:w:task:{_U}",
        f"maistro-agent:_FF:w:task:{_U}",
        f"maistro-agent:_00:w:task:{_U}",
        f"maistro-agent: u:w:task:{_U}",
        f"maistro-agent:{'u' * 300}:w:task:{_U}",
    ],
)
def test_malformed_ids_are_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        AgentId.parse(bad)


def test_record_must_agree_with_its_id() -> None:
    agent_id = str(AgentId.mint("u", "w", AgentKind.PERSISTENT))
    good = {"agent_id": agent_id, "user_id": "u", "workspace_id": "w", "kind": "persistent"}
    assert DelegatedAgent(**good, parent_agent_id="root")
    for change in (
        {"parent_agent_id": "root", "user_id": "v"},
        {},
        {"parent_agent_id": "root", "task_id": "t"},
    ):
        with pytest.raises(ValueError):
            DelegatedAgent(**{**good, **change})


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"permissions": {"run", "send"}}, "permissions"),
        ({"resources": {"repo/b"}}, "resources"),
        ({"tools": {"curl"}}, "tools"),
        ({"memory_read": {"all"}}, "memory_read"),
        ({"memory_write": {"project"}}, "memory_write"),
        ({"approvals": frozenset()}, "approvals"),
        ({"budget": Budget(amount_minor=501, currency="USD")}, "budget"),
        ({"budget": Budget(amount_minor=1, currency="EUR")}, "budget"),
        ({"expires_at": None}, "expires_at"),
        ({"expires_at": _in(3)}, "expires_at"),
    ],
)
def test_each_limit_is_bounded_by_the_parent(change: dict[str, Any], field: str) -> None:
    parent = _limits(approvals=frozenset({"files.write"}), expires_at=_in(2))
    assert parent.excess_over(parent) == []
    child = DelegationLimits(**{**parent.model_dump(), **change})
    assert child.excess_over(parent) == [field]


def test_spending_nothing_fits_any_parent() -> None:
    parent = DelegationLimits(approvals=frozenset({"send"}))
    assert DelegationLimits().excess_over(parent) == []
    zero = DelegationLimits(budget=Budget(amount_minor=0, currency="USD"))
    assert zero.excess_over(parent) == []
    assert _limits(may_delegate=False).excess_over(DelegationLimits()).count("budget") == 1


# --- conformance ------------------------------------------------------------


async def test_one_persistent_agent_per_scope_across_races_and_reopen(world: World) -> None:
    racers = [world.agents, world.peer] * 4
    made = await asyncio.gather(*(r.ensure_persistent(world.user, world.ws) for r in racers))
    assert len({a.agent_id for a in made}) == 1
    agent = made[0]
    parsed = AgentId.parse(agent.agent_id)
    assert (parsed.user_id, parsed.workspace_id) == (world.user, world.ws)
    assert agent.limits == DEFAULT_LIMITS

    root = await world.peer.ensure_persistent(world.user)
    assert root.agent_id == agent.parent_agent_id
    assert root.workspace_id is None and root.limits == DelegationLimits()
    assert await world.peer.ensure_persistent(world.user, world.ws) == agent
    assert [a.agent_id for a in await world.peer.list(world.user)] == [
        root.agent_id,
        agent.agent_id,
    ]
    assert [e.type for e in await world.audit()] == [CREATED_EVENT, CREATED_EVENT]


async def test_updates_keep_the_id_and_are_audited(world: World) -> None:
    agent = await world.agents.ensure_persistent(world.user, world.ws)
    limits = _limits(expires_at=_in(5), approvals=frozenset({"files.write"}))
    changed = await world.agents.update(world.user, agent.agent_id, limits, expected_revision=1)
    assert (changed.agent_id, changed.revision) == (agent.agent_id, 2)
    assert await world.peer.get(world.user, agent.agent_id) == changed
    with pytest.raises(AgentRevisionConflict):
        await world.peer.update(world.user, agent.agent_id, limits, expected_revision=1)
    with pytest.raises(ValueError, match="future"):
        await world.agents.update(
            world.user, agent.agent_id, _limits(expires_at=_in(-1)), expected_revision=2
        )
    last = (await world.audit())[-1]
    assert last.type == UPDATED_EVENT and last.payload["revision"] == 2
    assert last.payload["limits"]["permissions"] == ["files.write", "run"]
    workspace_events = await world.events.list_stream(f"workspace:{world.ws}")
    assert not [e for e in workspace_events if e.type.startswith("delegated_agent")]


async def test_only_the_owner_reaches_a_record(world: World) -> None:
    agent = await world.agents.ensure_persistent(world.user, world.ws)
    other = _uid()
    await world.workspaces.set_membership(world.ws, user_id=other, role=WorkspaceRole.OWNER)
    unknown = str(AgentId.mint(other, world.ws, AgentKind.PERSISTENT))
    for target in (agent.agent_id, unknown, "bad\x00id"):
        with pytest.raises(AgentNotFound):
            await world.agents.get(other, target)
        with pytest.raises(AgentNotFound):
            await world.agents.update(other, target, _limits(), expected_revision=1)
    assert await world.agents.list(other) == []
    with pytest.raises(ValueError, match="no such delegated agent"):
        await world.grants.grant(
            workspace_id=world.ws, agent_principal_id=agent.agent_id, principal_id=other
        )

    # A demoted owner keeps read access but cannot change authority.
    await world.workspaces.set_membership(world.ws, user_id=world.user, role=WorkspaceRole.MEMBER)
    assert await world.agents.get(world.user, agent.agent_id) == agent
    with pytest.raises(WorkspaceAuthorizationDenied):
        await world.agents.update(world.user, agent.agent_id, _limits(), expected_revision=1)
    with pytest.raises(WorkspaceAuthorizationDenied):
        await world.agents.ensure_persistent(world.user, world.ws)

    await world.workspaces.remove_membership(world.ws, user_id=world.user)
    with pytest.raises(AgentNotFound):
        await world.agents.get(world.user, agent.agent_id)
    assert [a.workspace_id for a in await world.agents.list(world.user)] == [None]


async def test_deleted_workspace_takes_its_agents(world: World) -> None:
    parent = await world.parent()
    await world.child(parent)
    await world.workspaces.delete(world.ws, principal_id=world.user)
    remaining = await world.agents.list(world.user)
    assert [a.agent_id for a in remaining] == [parent.parent_agent_id]


async def test_task_agents_stay_within_their_parent(world: World) -> None:
    plain = await world.agents.ensure_persistent(world.user, world.ws)
    with pytest.raises(ValueError, match="may not delegate"):
        await world.child(plain)
    with pytest.raises(ValueError, match="inside a Workspace"):
        await world.child(await world.agents.ensure_persistent(world.user))
    parent = await world.parent()
    with pytest.raises(ValueError, match="tools"):
        await world.child(parent, tools=frozenset({"curl"}))

    child = await world.child(parent)
    assert (child.task_id, child.parent_agent_id) == ("t-1", parent.agent_id)
    with pytest.raises(ValueError, match="resources"):
        await world.agents.update(
            world.user, child.agent_id, _limits(resources=frozenset({"*"})), expected_revision=1
        )
    for narrower in (_limits(tools=frozenset()), _limits(may_delegate=False)):
        with pytest.raises(ValueError, match="narrow or retire"):
            await world.agents.update(
                world.user, parent.agent_id, narrower, expected_revision=parent.revision
            )
    await world.agents.update(
        world.user, child.agent_id, _limits(tools=frozenset()), expected_revision=1
    )
    await world.agents.update(
        world.user, parent.agent_id, _limits(tools=frozenset()), expected_revision=parent.revision
    )


async def test_retiring_a_task_agent_ends_its_descendants(world: World) -> None:
    parent = await world.parent()
    child = await world.child(parent)
    grandchild = await world.child(child)
    sibling = await world.child(parent)
    with pytest.raises(ValueError, match="only task agents"):
        await world.agents.retire(world.user, parent.agent_id, expected_revision=parent.revision)

    done = await world.agents.retire(world.user, child.agent_id, expected_revision=1)
    assert done.agent_id == child.agent_id and done.retired_at is not None
    with pytest.raises(ValueError, match="retired"):
        await world.agents.retire(world.user, grandchild.agent_id, expected_revision=2)
    with pytest.raises(ValueError, match="retired"):
        await world.child(done)
    with pytest.raises(ValueError, match="retired"):
        await world.grants.grant(
            workspace_id=world.ws, agent_principal_id=child.agent_id, principal_id=world.user
        )
    active = {a.agent_id for a in await world.peer.list(world.user)}
    assert active == {parent.parent_agent_id, parent.agent_id, sibling.agent_id}
    assert len(await world.peer.list(world.user, include_retired=True)) == 5
    assert [e.type for e in await world.audit()].count(RETIRED_EVENT) == 2
    await world.agents.retire(world.user, sibling.agent_id, expected_revision=1)
    await world.agents.update(
        world.user, parent.agent_id, DelegationLimits(), expected_revision=parent.revision
    )


async def test_resolution_trusts_only_the_live_record(world: World) -> None:
    parent = await world.parent(approvals=frozenset({"files.write"}))
    child = await world.child(parent, approvals=frozenset({"files.write"}))
    assert (await world.resolve(child.agent_id)).agent_id == child.agent_id
    parsed = AgentId.parse(child.agent_id)
    forged = str(AgentId(world.user, world.ws, AgentKind.PERSISTENT, parsed.uid))
    stranger = _uid()
    transplanted = str(AgentId(stranger, world.ws, AgentKind.TASK, parsed.uid))
    for target, change in (
        (forged, {}),
        (transplanted, {"user_id": stranger}),
        (child.agent_id, {"user_id": stranger}),
        (child.agent_id, {"workspace_id": "elsewhere"}),
        (child.agent_id, {"permission": "send"}),
        (child.agent_id, {"permission": "files.write"}),
    ):
        with pytest.raises(AgentAuthorityRefused):
            await world.resolve(target, **change)


async def test_resolution_rechecks_ancestors(world: World, monkeypatch: Any) -> None:
    parent = await world.parent(expires_at=_in(2))
    child = await world.child(parent, expires_at=_in(1), may_delegate=False)
    rows = world.agents._rows
    async with rows.write(world.user, world.ws) as tx:
        await tx.replace(parent.model_copy(update={"limits": _limits(may_delegate=False)}))
    with pytest.raises(AgentAuthorityRefused):
        await world.resolve(child.agent_id)

    class Later(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Any:
            return _in(3)

    monkeypatch.setattr(agents_module, "datetime", Later)
    with pytest.raises(AgentAuthorityRefused):
        await world.resolve(child.agent_id)


@pytest.mark.ac("ADR-121426-c8e1/AC-8")
async def test_admission_requires_the_live_record(world: World) -> None:
    agent = await world.agents.ensure_persistent(world.user, world.ws)
    root = await world.projects.root_for_workspace(world.ws)
    await world.grants.grant(
        workspace_id=world.ws, agent_principal_id=agent.agent_id, principal_id=world.user
    )
    boundary = RunStoreBoundary(
        InMemoryRunStore(project_store=world.projects),
        world.workspaces,
        world.projects,
        grant_store=world.grants,
    )

    async def admit() -> Any:
        return await boundary.resolve_workshop_agent_authorization(
            workspace_id=world.ws, project_id=root.project_id, agent_principal_id=agent.agent_id
        )

    grant, _ = await admit()
    assert grant.agent_principal_id == agent.agent_id
    await world.peer.update(world.user, agent.agent_id, DelegationLimits(), expected_revision=1)
    with pytest.raises(AgentAuthorityRefused, match="not live"):
        await admit()


async def test_grants_refuse_foreign_or_malformed_ids(world: World) -> None:
    root = await world.agents.ensure_persistent(world.user)
    for bad, match in ((root.agent_id, "own Workspace"), ("Maistro-Agent:x", "agent ID")):
        with pytest.raises(ValueError, match=match):
            await world.grants.grant(
                workspace_id=world.ws, agent_principal_id=bad, principal_id=world.user
            )
    with pytest.raises(ValueError, match="task-service"):
        await world.agents.ensure_persistent(TASK_SERVICE_PRINCIPAL_ID)


@pytest.mark.parametrize("world", BACKENDS[1:], indirect=True)
async def test_rewiring_retires_legacy_grants(world: World) -> None:
    legacy = workspace_agent_principal_id(world.ws)
    old = await world.grants.grant(
        workspace_id=world.ws, agent_principal_id=legacy, principal_id=world.user
    )
    agent = await world.agents.ensure_persistent(world.user, world.ws)
    kept = await world.grants.grant(
        workspace_id=world.ws, agent_principal_id=agent.agent_id, principal_id=world.user
    )
    again = await world.wire(1)
    await world.wire(1)
    live = await again.list(world.ws, principal_id=world.user)
    assert [g.grant_id for g in live] == [kept.grant_id]
    retired = await again.get_by_id(old.grant_id, workspace_id=world.ws, principal_id=world.user)
    assert retired.revoked_by == LEGACY_RETIRED_BY
    stream = await world.events.list_stream(f"workspace:{world.ws}")
    assert [e.type for e in stream].count(REVOKE_EVENT_TYPE) == 1


async def test_records_work_without_an_event_store() -> None:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    store = await wire_workshop_agent_grant_store(None, workspace_store=workspaces)
    root = await store.agents.ensure_persistent("solo")
    changed = await store.agents.update("solo", root.agent_id, _limits(), expected_revision=1)
    assert changed.limits == _limits()


async def test_postgres_table_without_a_spine_gains_its_foreign_key() -> None:
    dsn = _dsn()
    import asyncpg

    async with temp_postgres_database(dsn, name_hint="maistro_agents") as bare:
        pool = await asyncpg.create_pool(bare)
        try:
            store = PgWorkshopAgentGrantStore(pool, workspace_store=InMemoryWorkspaceStore())
            await store.ensure_schema()
            await store.agents.ensure_persistent("kept")
            await pool.execute(
                "INSERT INTO delegated_agents VALUES ('x','u','gone','persistent','t',1,'{}')"
            )
            await pool.execute("CREATE TABLE canonical_workspaces (workspace_id TEXT PRIMARY KEY)")
            await store.ensure_schema()
            await pool.execute(DELEGATED_AGENTS_SCHEMA)
            rows = PostgresAgentRows(pool, None)
            assert await rows.owned("u") == []
            assert len(await rows.owned("kept")) == 1
        finally:
            await pool.close()


async def test_agent_deleted_mid_write_is_not_found(world: World, monkeypatch: Any) -> None:
    parent = await world.parent()
    child = await world.child(parent)
    # The Workspace disappears between the first read and the write.
    real_get = world.agents.get

    async def then_delete(user_id: str, agent_id: str) -> DelegatedAgent:
        found = await real_get(user_id, agent_id)
        await world.workspaces.delete(world.ws, principal_id=world.user)
        return found

    monkeypatch.setattr(world.agents, "get", then_delete)
    with pytest.raises(AgentNotFound):
        await world.agents.retire(world.user, child.agent_id, expected_revision=1)
