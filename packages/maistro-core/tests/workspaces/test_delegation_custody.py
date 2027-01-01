"""Server-held delegation keys, renewal and durable opt-out (#3373)."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from maistro.events.envelope import InMemoryEventStore, SqliteEventStore
from maistro.events.pg_envelope import PgEventStore
from maistro.graph.definitions import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.store import InMemoryRunStore
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces.agent_delegation import wire_workshop_agent_grant_store
from maistro.workspaces.agent_delegation.custody import (
    CHAIN_TTL_SECONDS,
    CustodyError,
    DelegationCustody,
    load_deployment_key,
    wire_delegation_custody,
)
from maistro.workspaces.agent_delegation.custody_rows import ChainRow, KeyRow, MemoryCustodyRows
from maistro.workspaces.agent_delegation.model import AgentAuthorityRefused
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")


def _uid(prefix: str = "user") -> str:
    return f"{prefix}:{uuid4().hex[:10]}"


def _dsn() -> str:
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty")
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")
    return dsn


class World:
    def __init__(self, kind: str, workspaces: Any, projects: Any, events: Any, wire: Any):
        self.kind = kind
        self.workspaces = workspaces
        self.projects = projects
        self.events = events
        self.wire = wire
        self.user = _uid()
        self.ws = ""
        self.project = ""
        self.key = Fernet.generate_key()
        self.grants: Any = None
        self.custody: DelegationCustody

    async def start(self) -> World:
        created = await self.workspaces.create(creator_user_id=self.user, name="W")
        self.ws = created.workspace_id
        self.project = (await self.projects.root_for_workspace(self.ws)).project_id
        self.grants = await self.wire(0)
        self.custody = await self.wire_custody(0, self.key)
        return self

    async def wire_custody(self, index: int, key: bytes) -> DelegationCustody:
        raise NotImplementedError

    def graph(self) -> Graph:
        return Graph(
            workspace_id=self.ws,
            project_id=self.project,
            name="delegated-work",
            nodes=[Node(node_id="step-1", node_type="agent")],
        )

    def boundary(self, runs: Any) -> RunStoreBoundary:
        return RunStoreBoundary(
            runs,
            self.workspaces,
            self.projects,
            grant_store=self.grants,
            trusted_user_roots=self.custody,
            delegation_custody=self.custody,
        )

    async def grant(self) -> Any:
        agent = await self.grants.agents.ensure_persistent(self.user, self.ws)
        return await self.grants.grant(
            workspace_id=self.ws, agent_principal_id=agent.agent_id, principal_id=self.user
        )


async def _memory_world() -> Any:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    events = InMemoryEventStore()
    rows = MemoryCustodyRows()

    async def wire(_: int) -> Any:
        return await wire_workshop_agent_grant_store(
            None, workspace_store=workspaces, event_store=events
        )

    started = World("memory", workspaces, projects, events, wire)

    async def custody(_index: int, key: bytes) -> DelegationCustody:
        wired = await wire_delegation_custody(
            None,
            grant_store=started.grants,
            workspace_store=workspaces,
            event_store=events,
            deployment_key=key,
        )
        assert wired is not None
        wired._rows = rows
        await wired.ensure_schema()
        return wired

    started.wire_custody = custody  # type: ignore[method-assign]
    yield await started.start()


async def _sqlite_world(tmp_path: Any) -> Any:
    import aiosqlite

    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

    conns = [await aiosqlite.connect(tmp_path / "custody.db") for _ in range(2)]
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

        started = World("sqlite", *stores[0], wire_sqlite)

        async def custody_sqlite(index: int, key: bytes) -> DelegationCustody:
            grants = started.grants if index == 0 else await wire_sqlite(index)
            wired = await wire_delegation_custody(
                conns[index],
                grant_store=grants,
                workspace_store=stores[index][0],
                event_store=stores[index][2],
                deployment_key=key,
            )
            assert wired is not None
            return wired

        started.wire_custody = custody_sqlite  # type: ignore[method-assign]
        yield await started.start()
    finally:
        for conn in conns:
            await conn.close()


async def _postgres_world() -> Any:
    dsn = _dsn()
    import asyncpg

    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.workspaces.agent_delegation.custody_rows import CUSTODY_SCHEMA
    from maistro.workspaces.pg_store import PgWorkspaceStore

    pools = [await asyncpg.create_pool(dsn, min_size=1, max_size=4) for _ in range(2)]
    try:
        scopes = [PgProjectScopeStore(p) for p in pools]
        spaces = [PgWorkspaceStore(p, project_store=s) for p, s in zip(pools, scopes, strict=True)]
        logs = [PgEventStore(p) for p in pools]
        await logs[0].ensure_schema()
        await pools[0].execute(CUSTODY_SCHEMA)
        for table in ("delegation_chains", "delegation_keys", "delegation_opt_outs"):
            await pools[0].execute(f"DELETE FROM {table}")

        async def wire_pg(i: int) -> Any:
            return await wire_workshop_agent_grant_store(
                None, pg_pool=pools[i], workspace_store=spaces[i], event_store=logs[i]
            )

        started = World("postgres", spaces[0], scopes[0], logs[0], wire_pg)

        async def custody_pg(index: int, key: bytes) -> DelegationCustody:
            grants = started.grants if index == 0 else await wire_pg(index)
            wired = await wire_delegation_custody(
                None,
                pg_pool=pools[index],
                grant_store=grants,
                workspace_store=spaces[index],
                event_store=logs[index],
                deployment_key=key,
            )
            assert wired is not None
            return wired

        started.wire_custody = custody_pg  # type: ignore[method-assign]
        yield await started.start()
    finally:
        for pool in pools:
            await pool.close()


@pytest.fixture(params=("memory", "sqlite", "postgres"))
async def world(request: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY", raising=False)
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY_FILE", raising=False)
    monkeypatch.delenv("MAISTRO_DELEGATION_SEED_DERIVATION", raising=False)
    factory = {
        "memory": lambda: _memory_world(),
        "sqlite": lambda: _sqlite_world(tmp_path),
        "postgres": lambda: _postgres_world(),
    }[request.param]
    async for item in factory():
        yield item


def test_missing_key_material_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY", raising=False)
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY_FILE", raising=False)
    assert load_deployment_key() is None


def test_bad_key_material_is_an_operator_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_DELEGATION_KEY", "not-a-fernet-key")
    with pytest.raises(CustodyError, match="Fernet"):
        load_deployment_key()


def test_seed_derivation_stays_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_DELEGATION_SEED_DERIVATION", "1")
    with pytest.raises(CustodyError, match="seed derivation"):
        load_deployment_key()


async def test_wrong_deployment_key_refuses(world: World) -> None:
    await world.custody.ensure_user_key(world.user)
    with pytest.raises(CustodyError, match="cannot decrypt"):
        await world.wire_custody(0, Fernet.generate_key())


async def test_private_keys_stay_out_of_storage_and_views(world: World) -> None:
    view = await world.custody.ensure_user_key(world.user)
    private = await world.custody._private("user", world.user)
    stored = await world.custody._rows.any_ciphertext()
    assert stored is not None
    assert private.hex() not in stored
    assert private not in stored.encode()
    rendered = json.dumps(view.__dict__)
    assert private.hex() not in rendered
    assert "encrypted" not in rendered


async def test_keys_and_chains_survive_a_second_connection(world: World) -> None:
    grant = await world.grant()
    chain = await world.custody.issue_chain(grant)
    if world.kind == "memory":
        pytest.skip("memory custody is process-local")
    peer = await world.wire_custody(1, world.key)
    await peer.reload_trusted_roots(world.user)
    assert bytes.fromhex(chain[0].iss) in peer.trusted_root_keys(world.user)
    again = await peer.current_chain(grant.grant_id)
    assert again is not None and again[0].signature == chain[0].signature


async def test_concurrent_renewal_keeps_one_chain(world: World) -> None:
    grant = await world.grant()
    first = await world.custody.issue_chain(grant)
    from maistro.workspaces.agent_delegation.capability import ROOT_CAPABILITIES

    assert first[0].cap == ROOT_CAPABILITIES
    row = await world.custody._rows.chain(grant.grant_id)
    assert row is not None
    async with world.custody._rows.write(f"chain:{grant.grant_id}"):
        await world.custody._rows.replace_chain(
            type(row)(
                row.grant_id, row.generation, row.expires_at - CHAIN_TTL_SECONDS, row.payload
            ),
            expected=row.generation,
        )
    renewed = await asyncio.gather(
        world.custody.renew_chain(grant),
        world.custody.renew_chain(grant),
    )
    assert renewed[0][0].signature == renewed[1][0].signature
    assert renewed[0][0].exp > first[0].exp - CHAIN_TTL_SECONDS
    current = await world.custody.current_chain(grant.grant_id)
    assert current is not None and current[0].signature == renewed[0][0].signature


async def test_revocation_stops_renewal(world: World) -> None:
    grant = await world.grant()
    await world.custody.issue_chain(grant)
    await world.grants.revoke(
        workspace_id=world.ws,
        agent_principal_id=grant.agent_principal_id,
        principal_id=world.user,
    )
    with pytest.raises(CustodyError, match="revoked"):
        await world.custody.renew_chain(grant)


async def test_rotation_keeps_the_old_key_for_one_lifetime(world: World) -> None:
    old = await world.custody.ensure_user_key(world.user)
    rotated = await world.custody.rotate_user_key(world.user)
    assert rotated.public_key != old.public_key
    await world.custody.reload_trusted_roots(world.user)
    trusted = world.custody.trusted_root_keys(world.user)
    assert bytes.fromhex(old.public_key) in trusted
    assert bytes.fromhex(rotated.public_key) in trusted
    rows = await world.custody._rows.keys("user", world.user)
    retiring = next(row for row in rows if row.public_key == old.public_key)
    async with world.custody._rows.write(f"user:{world.user}"):
        await world.custody._rows.retire_key(
            retiring.key_id, status="retiring", retire_after="2000-01-01T00:00:00+00:00"
        )
    await world.custody.reload_trusted_roots(world.user)
    assert bytes.fromhex(old.public_key) not in world.custody.trusted_root_keys(world.user)


async def test_default_on_honors_a_durable_opt_out(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAISTRO_AGENT_ACCESS_DEFAULT_ON", "1")
    await world.custody.reconcile_user(world.user)
    agent = await world.grants.agents.ensure_persistent(world.user, world.ws)
    assert await world.grants.get_active(world.ws, agent.agent_id) is not None
    await world.custody.set_access(world.user, world.ws, enabled=False)
    assert await world.grants.get_active(world.ws, agent.agent_id) is None
    if world.kind != "memory":
        world.custody = await world.wire_custody(1, world.key)
        world.grants = world.custody._grants
    await world.custody.reconcile_user(world.user)
    assert await world.custody.opted_out(world.user, world.ws)
    agent = await world.grants.agents.ensure_persistent(world.user, world.ws)
    assert await world.grants.get_active(world.ws, agent.agent_id) is None


@pytest.mark.ac("ADR-121426-c8e1/AC-9")
async def test_configured_custody_admits_and_resumes_after_expiry(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    assert run.provenance["workshop_agent_grant_id"] == grant.grant_id
    later = time.time() + CHAIN_TTL_SECONDS + 30
    monkeypatch.setattr(time, "time", lambda: later)
    resumed = await boundary.require_run_resumption(run.run_id)
    assert resumed.run_id == run.run_id
    current = await world.custody.current_chain(grant.grant_id)
    assert current is not None and current[0].exp > later


async def test_admission_without_custody_still_refuses(world: World) -> None:
    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = RunStoreBoundary(
        runs,
        world.workspaces,
        world.projects,
        grant_store=world.grants,
        trusted_user_roots=None,
    )
    with pytest.raises(AgentAuthorityRefused, match="trusted user-root"):
        await boundary.create_run(
            world.graph(),
            delegated_agent_principal_id=grant.agent_principal_id,
            user_requested=True,
        )


async def test_audit_covers_issue_renew_rotate_and_opt_out(world: World) -> None:
    grant = await world.grant()
    await world.custody.issue_chain(grant)
    row = await world.custody._rows.chain(grant.grant_id)
    assert row is not None
    async with world.custody._rows.write(f"chain:{grant.grant_id}"):
        await world.custody._rows.replace_chain(
            type(row)(row.grant_id, row.generation, 1, row.payload),
            expected=row.generation,
        )
    await world.custody.renew_chain(grant)
    await world.custody.rotate_user_key(world.user)
    await world.custody.set_access(world.user, world.ws, enabled=False)
    stream = await world.events.list_stream(f"scope:delegation-custody:{world.user}")
    kinds = {event.type for event in stream}
    assert {
        "delegation_key.issued",
        "delegation_chain.issued",
        "delegation_chain.renewed",
        "delegation_key.rotated",
        "delegation_access.opted_out",
    } <= kinds
    blob = json.dumps([event.payload for event in stream])
    private = await world.custody._private("user", world.user)
    assert private.hex() not in blob
    chain_events = [
        event
        for event in stream
        if event.type in {"delegation_chain.issued", "delegation_chain.renewed"}
    ]
    assert chain_events
    for event in chain_events:
        assert event.payload["workspace_id"] == world.ws
        assert event.payload["agent_principal_id"] == grant.agent_principal_id
        assert event.payload["granted_by"] == world.user
        assert event.actor_id == world.user


def test_key_file_and_conflicting_sources(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    key = Fernet.generate_key().decode()
    path = tmp_path / "delegation.key"
    path.write_text(key, encoding="utf-8")
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY", raising=False)
    monkeypatch.setenv("MAISTRO_DELEGATION_KEY_FILE", str(path))
    assert load_deployment_key() == key.encode()
    monkeypatch.setenv("MAISTRO_DELEGATION_KEY", key)
    with pytest.raises(CustodyError, match="only one"):
        load_deployment_key()
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY", raising=False)
    monkeypatch.setenv("MAISTRO_DELEGATION_KEY_FILE", str(tmp_path / "missing.key"))
    with pytest.raises(CustodyError, match="could not be read"):
        load_deployment_key()


async def test_wire_reports_a_bad_deployment_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_DELEGATION_KEY", "not-a-fernet-key")
    with pytest.raises(CustodyError, match="Fernet"):
        await wire_delegation_custody(
            None, grant_store=None, workspace_store=InMemoryWorkspaceStore()
        )


async def test_memory_rows_refuse_conflicting_writes() -> None:
    rows = MemoryCustodyRows()
    assert await rows.any_ciphertext() is None
    key = KeyRow("k1", "user", "u", "pub", "cipher", "current", "t", None)
    assert await rows.insert_key(key)
    assert not await rows.insert_key(
        KeyRow("k2", "user", "u", "pub", "cipher", "current", "t", None)
    )
    assert not await rows.insert_key(
        KeyRow("k1", "user", "other", "pub", "cipher", "retired", "t", None)
    )
    await rows.retire_key("missing", status="retired", retire_after=None)
    chain = ChainRow("g", 1, 10, "[]")
    assert await rows.replace_chain(chain, expected=None)
    assert not await rows.replace_chain(chain, expected=None)
    assert not await rows.replace_chain(ChainRow("g", 2, 11, "[]"), expected=9)
    await rows.set_opt_out("u", "w", "now")
    assert await rows.opted_out("u", "w")
    await rows.set_opt_out("u", "w", None)
    assert not await rows.opted_out("u", "w")


async def test_access_can_be_turned_back_on(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    await world.custody.reconcile_user(world.user)
    assert await world.custody.current_chain("missing") is None
    assert await world.custody.current_chain_record("missing") is None
    listed = await world.custody.public_keys(world.user)
    assert listed and listed[0].public_key
    await world.custody.set_access(world.user, world.ws, enabled=False)
    with pytest.raises(CustodyError, match="turned off"):
        grant = await world.grant()
        await world.custody.renew_chain(grant)
    monkeypatch.setenv("MAISTRO_AGENT_ACCESS_DEFAULT_ON", "1")
    await world.custody.set_access(world.user, world.ws, enabled=True)
    agent = await world.grants.agents.ensure_persistent(world.user, world.ws)
    assert await world.grants.get_active(world.ws, agent.agent_id) is not None
    stale = await world.grants.get_active(world.ws, agent.agent_id)
    assert stale is not None
    revoked = stale.model_copy(update={"revoked_at": stale.granted_at})
    with pytest.raises(CustodyError, match="revoked"):
        await world.custody.renew_chain(revoked)


async def test_reconcile_skips_a_workspace_the_user_does_not_own(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAISTRO_AGENT_ACCESS_DEFAULT_ON", "1")
    other = _uid("owner")
    workspace = await world.workspaces.create(creator_user_id=other, name="Other")
    await world.workspaces.set_membership(
        workspace.workspace_id,
        user_id=world.user,
        role=WorkspaceRole.MEMBER,
        principal_id=other,
    )
    await world.custody.reconcile_user(world.user)
    assert await world.grants.agents.list(world.user) == [] or all(
        agent.workspace_id != workspace.workspace_id
        for agent in await world.grants.agents.list(world.user)
    )


async def test_resume_refuses_when_renewal_cannot_cover_the_run(world: World) -> None:
    import time

    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    later = time.time() + CHAIN_TTL_SECONDS + 30
    monkeypatch_time = pytest.MonkeyPatch()
    monkeypatch_time.setattr(time, "time", lambda: later)
    try:
        await world.grants.revoke(
            workspace_id=world.ws,
            agent_principal_id=grant.agent_principal_id,
            principal_id=world.user,
        )
        with pytest.raises(AgentAuthorityRefused):
            await boundary.require_run_resumption(run.run_id)
    finally:
        monkeypatch_time.undo()


async def test_custody_works_without_an_event_store(world: World) -> None:
    quiet = await wire_delegation_custody(
        None,
        grant_store=world.grants,
        workspace_store=world.workspaces,
        deployment_key=world.key,
    )
    assert quiet is not None
    if world.kind == "memory":
        quiet._rows = world.custody._rows
    view = await quiet.ensure_user_key(world.user)
    assert view.public_key
    with pytest.raises(CustodyError, match="missing"):
        await quiet._private("agent", "absent")


async def test_default_on_reuses_an_existing_grant(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAISTRO_AGENT_ACCESS_DEFAULT_ON", "1")
    grant = await world.grant()
    await world.custody.set_access(world.user, world.ws, enabled=False)
    await world.custody._ensure_workspace_access(world.user, world.ws)
    assert await world.custody.opted_out(world.user, world.ws)
    await world.custody.set_access(world.user, world.ws, enabled=True)
    again = await world.grants.get_active(world.ws, grant.agent_principal_id)
    assert again is not None


async def test_renewal_replaces_a_chain_older_than_twelve_hours(world: World) -> None:
    import time

    grant = await world.grant()
    await world.custody.issue_chain(grant)
    row = await world.custody._rows.chain(grant.grant_id)
    assert row is not None
    aged = row.expires_at - (CHAIN_TTL_SECONDS - 60)
    async with world.custody._rows.write(f"chain:{grant.grant_id}"):
        await world.custody._rows.replace_chain(
            type(row)(row.grant_id, row.generation, aged, row.payload),
            expected=row.generation,
        )
    renewed = await world.custody.renew_chain(grant)
    assert renewed[0].exp > time.time() + 60


async def test_a_lost_renewal_race_reads_the_winner(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    grant = await world.grant()
    await world.custody.issue_chain(grant)

    async def lose(*_args: Any, **_kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(world.custody._rows, "replace_chain", lose)
    row = await world.custody._rows.chain(grant.grant_id)
    assert row is not None
    async with world.custody._rows.write(f"chain:{grant.grant_id}"):
        monkeypatch.undo()
        await world.custody._rows.replace_chain(
            type(row)(row.grant_id, row.generation, 1, row.payload),
            expected=row.generation,
        )
        monkeypatch.setattr(world.custody._rows, "replace_chain", lose)
    kept = await world.custody.renew_chain(grant)
    assert kept[0].grant_id == grant.grant_id


async def test_rotation_creates_a_key_when_none_exists(world: World) -> None:
    rotated = await world.custody.rotate_user_key(world.user)
    assert rotated.status == "current"


async def test_default_on_recovers_when_the_grant_already_exists(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro.workspaces.agent_delegation.model import WorkshopAgentAlreadyDelegated

    grant = await world.grant()
    calls = {"n": 0}
    real = world.grants.get_active

    async def missing_once(workspace_id: str, agent_principal_id: str) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return await real(workspace_id, agent_principal_id)

    monkeypatch.setattr(world.grants, "get_active", missing_once)
    await world.custody._ensure_workspace_access(world.user, world.ws)
    assert await real(world.ws, grant.agent_principal_id) is not None

    async def always_missing(workspace_id: str, agent_principal_id: str) -> None:
        del workspace_id, agent_principal_id
        return None

    async def refused(**_kwargs: Any) -> None:
        raise WorkshopAgentAlreadyDelegated("already")

    monkeypatch.setattr(world.grants, "get_active", always_missing)
    monkeypatch.setattr(world.grants, "grant", refused)
    await world.custody._ensure_workspace_access(world.user, world.ws)


async def test_a_renewal_that_stores_nothing_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    grant = await world.grant()
    await world.custody.issue_chain(grant)
    row = await world.custody._rows.chain(grant.grant_id)
    assert row is not None
    async with world.custody._rows.write(f"chain:{grant.grant_id}"):
        await world.custody._rows.replace_chain(
            type(row)(row.grant_id, row.generation, 1, row.payload),
            expected=row.generation,
        )

    async def lose(*_args: Any, **_kwargs: Any) -> bool:
        return False

    async def gone(_grant_id: str) -> None:
        return None

    if world.kind == "postgres":
        from maistro.workspaces.agent_delegation.custody_rows import _PgCustody

        monkeypatch.setattr(_PgCustody, "replace_chain", lose)
    else:
        monkeypatch.setattr(world.custody._rows, "replace_chain", lose)
    monkeypatch.setattr(world.custody, "current_chain", gone)
    with pytest.raises(CustodyError, match="did not produce"):
        await world.custody.renew_chain(grant)


async def test_a_key_insert_that_stores_nothing_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(*_args: Any, **_kwargs: Any) -> bool:
        return False

    target: Any = world.custody._rows
    if world.kind == "postgres":
        from maistro.workspaces.agent_delegation.custody_rows import _PgCustody

        target = _PgCustody
    monkeypatch.setattr(target, "insert_key", refuse)
    with pytest.raises(CustodyError, match="could not be stored"):
        await world.custody.ensure_user_key(_uid("fresh"))
    monkeypatch.undo()
    existing = await world.custody.ensure_user_key(world.user)
    monkeypatch.setattr(target, "insert_key", refuse)
    raced = await world.custody._insert_key("user", world.user, world.custody._rows)
    assert raced.public_key == existing.public_key


async def test_duplicate_key_inserts_are_rejected(world: World) -> None:
    if world.kind == "memory":
        pytest.skip("memory rows are covered directly")
    view = await world.custody.ensure_user_key(world.user)
    rows = await world.custody._rows.keys("user", world.user)
    current = next(row for row in rows if row.public_key == view.public_key)
    duplicate = type(current)(
        "dup-" + current.key_id,
        current.subject_kind,
        current.subject_id,
        current.public_key,
        current.encrypted_private,
        "current",
        current.created_at,
        None,
    )
    async with world.custody._rows.write(f"user:{world.user}"):
        assert not await world.custody._rows.insert_key(duplicate)


async def test_expired_resume_refuses_when_renewal_raises(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    later = time.time() + CHAIN_TTL_SECONDS + 30
    monkeypatch.setattr(time, "time", lambda: later)

    async def boom(_grant: Any) -> None:
        raise CustodyError("renewal stopped")

    monkeypatch.setattr(world.custody, "renew_chain", boom)
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)


async def test_opt_out_revokes_task_grants_and_blocks_a_later_grant(world: World) -> None:
    from maistro.workspaces.agent_delegation.agents import DEFAULT_LIMITS
    from maistro.workspaces.agent_delegation.identity import DelegationLimits

    parent = await world.grants.agents.ensure_persistent(world.user, world.ws)
    parent = await world.grants.agents.update(
        world.user,
        parent.agent_id,
        DelegationLimits(permissions=("run",), may_delegate=True),
        expected_revision=parent.revision,
    )
    task = await world.grants.agents.create_task(
        world.user, parent_id=parent.agent_id, task_id="t-opt", limits=DEFAULT_LIMITS
    )
    persistent = await world.grant()
    task_grant = await world.grants.grant(
        workspace_id=world.ws, agent_principal_id=task.agent_id, principal_id=world.user
    )
    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=task_grant.agent_principal_id,
        user_requested=True,
    )

    await world.custody.set_access(world.user, world.ws, enabled=False)
    assert await world.grants.get_active(world.ws, persistent.agent_principal_id) is None
    assert await world.grants.get_active(world.ws, task.agent_id) is None
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)

    restored = await world.grants.grant(
        workspace_id=world.ws, agent_principal_id=task.agent_id, principal_id=world.user
    )
    assert restored.active
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            world.graph(),
            delegated_agent_principal_id=task.agent_id,
            user_requested=True,
        )


async def test_postgres_custody_writes_finish_on_a_single_connection() -> None:
    dsn = _dsn()
    import asyncpg

    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.workspaces.agent_delegation.custody_rows import CUSTODY_SCHEMA
    from maistro.workspaces.pg_store import PgWorkspaceStore

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=1)
    try:
        projects = PgProjectScopeStore(pool)
        workspaces = PgWorkspaceStore(pool, project_store=projects)
        events = PgEventStore(pool)
        await events.ensure_schema()
        await pool.execute(CUSTODY_SCHEMA)
        for table in ("delegation_chains", "delegation_keys", "delegation_opt_outs"):
            await pool.execute(f"DELETE FROM {table}")
        user = _uid()
        workspace = await workspaces.create(creator_user_id=user, name="W")
        grants = await wire_workshop_agent_grant_store(
            None, pg_pool=pool, workspace_store=workspaces, event_store=events
        )
        custody = await wire_delegation_custody(
            None,
            pg_pool=pool,
            grant_store=grants,
            workspace_store=workspaces,
            event_store=events,
            deployment_key=Fernet.generate_key(),
        )
        assert custody is not None
        await asyncio.wait_for(custody.ensure_user_key(user), timeout=10)
        rotated = await asyncio.wait_for(custody.rotate_user_key(user), timeout=10)
        assert rotated.public_key
        agent = await grants.agents.ensure_persistent(user, workspace.workspace_id)
        grant = await grants.grant(
            workspace_id=workspace.workspace_id,
            agent_principal_id=agent.agent_id,
            principal_id=user,
        )
        chain = await asyncio.wait_for(custody.issue_chain(grant), timeout=10)
        assert chain
    finally:
        await pool.close()


async def test_wire_without_key_material_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY", raising=False)
    monkeypatch.delenv("MAISTRO_DELEGATION_KEY_FILE", raising=False)
    assert (
        await wire_delegation_custody(
            None, grant_store=None, workspace_store=InMemoryWorkspaceStore()
        )
        is None
    )


async def test_expired_resume_refuses_a_chain_that_cannot_be_verified(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    later = time.time() + CHAIN_TTL_SECONDS + 30
    monkeypatch.setattr(time, "time", lambda: later)

    async def broken(_grant_id: str) -> None:
        return None

    monkeypatch.setattr(world.custody, "current_chain_record", broken)
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)


async def test_admission_and_refusal_are_audited_with_stable_ids(world: World) -> None:
    from maistro.workspaces.agent_delegation import ADMITTED_EVENT_TYPE, REFUSED_EVENT_TYPE
    from maistro.workspaces.agent_delegation.model import TASK_SERVICE_PRINCIPAL_ID

    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            world.graph(),
            delegated_agent_principal_id="maistro-agent:missing",
            user_requested=True,
        )
    manual = await boundary.create_run(world.graph(), actor_principal_id=world.user)
    assert manual.actor_principal_id == world.user
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            world.graph(),
            delegated_agent_principal_id=TASK_SERVICE_PRINCIPAL_ID,
            user_requested=True,
        )

    events = await world.events.list_stream(f"workspace:{world.ws}")
    admitted = [event for event in events if event.type == ADMITTED_EVENT_TYPE]
    refused = [event for event in events if event.type == REFUSED_EVENT_TYPE]
    assert len(admitted) == 1
    assert admitted[0].run_id == run.run_id
    assert admitted[0].payload["agent_principal_id"] == grant.agent_principal_id
    assert admitted[0].payload["granted_by"] == world.user
    assert {event.payload["agent_principal_id"] for event in refused} >= {
        "maistro-agent:missing",
        TASK_SERVICE_PRINCIPAL_ID,
    }
    assert all(event.workspace_id == world.ws for event in refused)
    assert all(event.payload["project_id"] == world.project for event in refused)
    assert len(await runs.list_recent_runs(world.ws)) == 2

    await world.grants.revoke(
        workspace_id=world.ws,
        agent_principal_id=grant.agent_principal_id,
        principal_id=world.user,
    )
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)
    events = await world.events.list_stream(f"workspace:{world.ws}")
    resume_refusals = [
        event for event in events if event.type == REFUSED_EVENT_TYPE and event.run_id == run.run_id
    ]
    assert resume_refusals
    assert resume_refusals[0].payload["agent_principal_id"] == grant.agent_principal_id
    assert resume_refusals[0].payload["granted_by"] == world.user


async def test_revocation_blocks_resume_and_a_later_grant_does_not_revive_it(
    world: World,
) -> None:
    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    run = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    await world.grants.revoke(
        workspace_id=world.ws,
        agent_principal_id=grant.agent_principal_id,
        principal_id=world.user,
    )
    readable = await runs.get_run(run.run_id)
    assert readable is not None and readable.actor_principal_id == grant.agent_principal_id
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)
    replacement = await world.grant()
    assert replacement.grant_id != grant.grant_id
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)
    fresh = await boundary.create_run(
        world.graph(),
        delegated_agent_principal_id=replacement.agent_principal_id,
        user_requested=True,
    )
    assert fresh.provenance["workshop_agent_grant_id"] == replacement.grant_id


async def test_losing_administer_refuses_the_next_admission(world: World) -> None:
    other = _uid("owner")
    await world.workspaces.set_membership(
        world.ws, user_id=other, role=WorkspaceRole.OWNER, principal_id=world.user
    )
    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    boundary = world.boundary(runs)
    await world.workspaces.set_membership(
        world.ws, user_id=world.user, role=WorkspaceRole.MEMBER, principal_id=other
    )
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            world.graph(),
            delegated_agent_principal_id=grant.agent_principal_id,
            user_requested=True,
        )
    assert await runs.list_recent_runs(world.ws) == []


async def test_admission_proof_is_spent_once_under_server_held_keys(world: World) -> None:
    from maistro.runs.model import RunStatus
    from maistro.workspaces.agent_delegation.capability import ACTION_ADMIT_RUN, admission_digest

    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    grant = await world.grant()
    await world.custody.issue_chain(grant)
    boundary = world.boundary(runs)
    graph = world.graph()
    proof = await world.custody.admit_proof(
        grant,
        action=ACTION_ADMIT_RUN,
        project_id=graph.project_id,
        request_digest=admission_digest(graph, initial_status=RunStatus.CREATED),
    )
    first = await boundary.create_run(
        graph,
        delegated_agent_principal_id=grant.agent_principal_id,
        capability_proof=proof,
        user_requested=True,
    )
    assert first.actor_principal_id == grant.agent_principal_id
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            graph,
            delegated_agent_principal_id=grant.agent_principal_id,
            capability_proof=proof,
            user_requested=True,
        )


class _FlakyGrantStore:
    def __init__(self, inner: Any, *, lookup_fails: bool = False, audit_fails: bool = False):
        self._inner = inner
        self._lookup_fails = lookup_fails
        self._audit_fails = audit_fails

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def get_active_for_agent(self, agent_principal_id: str) -> Any:
        if self._lookup_fails:
            raise RuntimeError("grant lookup failed")
        return await self._inner.get_active_for_agent(agent_principal_id)

    async def record_refusal(self, **kwargs: Any) -> Any:
        if self._audit_fails:
            raise RuntimeError("refusal audit failed")
        return await self._inner.record_refusal(**kwargs)


async def test_refusal_stays_closed_when_lookup_or_audit_fails(world: World) -> None:
    runs = InMemoryRunStore(project_store=world.projects, workspace_store=world.workspaces)
    lookup = RunStoreBoundary(
        runs,
        world.workspaces,
        world.projects,
        grant_store=_FlakyGrantStore(world.grants, lookup_fails=True),
        trusted_user_roots=world.custody,
        delegation_custody=world.custody,
    )
    await lookup._record_refusal(
        workspace_id=world.ws,
        project_id=world.project,
        agent_principal_id="maistro-agent:missing",
        reason="no agent authority",
    )
    audit = RunStoreBoundary(
        runs,
        world.workspaces,
        world.projects,
        grant_store=_FlakyGrantStore(world.grants, audit_fails=True),
        trusted_user_roots=world.custody,
        delegation_custody=world.custody,
    )
    await audit._record_refusal(
        workspace_id=world.ws,
        project_id=world.project,
        agent_principal_id="maistro-agent:missing",
        reason="no agent authority",
    )
    refused = [
        event
        for event in await world.events.list_stream(f"workspace:{world.ws}")
        if event.type == "workshop_agent.admission_refused"
    ]
    assert refused
    assert refused[-1].payload["granted_by"] == ""
