"""Identity invariants of the PersistentAgent foundation (W1 #3231).

The conformance suite (``test_persistent_agent_store_conformance.py``)
holds the three backends to one contract; these cases pin the invariants
that need their own shape:

- **restart idempotence over a real SQLite file** — the store is closed
  entirely (connection and all), then a brand-new store instance is opened
  over the same file and ``ensure_personal_agent`` returns the *same*
  agent_id: restarting the server never creates a new identity (§3.3,
  AC-25's record-level core).
- **the schema is team-compatible without a second architecture** (AC-56) —
  a ``team``-owned record round-trips whole through the same payload path
  every backend uses, while every store door refuses to create it. The
  post-v1 team agent needs a store, not a schema change.
- **the model refuses to be its own loophole** — blank identity fields and
  whitespace-only configuration refs never reach a store.
- **wiring selects a real backend** — and warns, in so many words, when it
  is about to hand back the one backend that loses identities on restart.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from pydantic import ValidationError

from maistro.agents.persistent import (
    STATUS_TRANSITIONS,
    AgentOwner,
    InMemoryPersistentAgentStore,
    PersistentAgent,
    PersistentAgentStatus,
    TeamOwnerUnavailable,
    is_legal_transition,
)
from maistro.agents.persistent.wiring import wire_persistent_agent_store
from maistro.runs.evidence_json import json_of, model_of_json
from maistro.users import InMemoryUserStore


async def test_restart_over_the_same_sqlite_file_returns_the_same_agent_id(tmp_path) -> None:
    """The §3.3 rule, at full strength: the first store (and its
    connection) is closed completely — the process-restart analogue — then
    a brand-new store instance over the same file names the same user and
    gets the same agent_id back, not a new identity."""
    import aiosqlite

    from maistro.agents.persistent.sqlite_store import SqlitePersistentAgentStore
    from maistro.users.sqlite_store import SqliteUserStore

    path = tmp_path / "restart.db"
    user_id = f"u-{uuid4().hex[:12]}"

    conn_one = await aiosqlite.connect(path)
    users_one = SqliteUserStore(conn_one)
    await users_one.ensure_schema()
    store_one = SqlitePersistentAgentStore(conn_one, users_one)
    await store_one.ensure_schema()
    await users_one.create(username=f"owner-{user_id}", user_id=user_id)
    first = await store_one.ensure_personal_agent(user_id, org_id="org-1")
    await conn_one.close()  # the "process" is gone

    conn_two = await aiosqlite.connect(path)
    users_two = SqliteUserStore(conn_two)
    await users_two.ensure_schema()
    store_two = SqlitePersistentAgentStore(conn_two, users_two)
    await store_two.ensure_schema()
    second = await store_two.ensure_personal_agent(user_id, org_id="org-1")
    try:
        assert second.agent_id == first.agent_id
        assert second == first
        assert len(await store_two.list_for_owner(user_id)) == 1
    finally:
        await conn_two.close()


def test_model_round_trips_a_team_owner_through_the_payload_path() -> None:
    """AC-56: the schema supports team owners without a second
    architecture. The record serializes and deserializes whole through the
    exact payload path the SQLite and PostgreSQL twins persist through —
    so a post-v1 team row is representable today, while the store doors
    refuse to create it (the conformance suite's team-owner case)."""
    agent = PersistentAgent(
        org_id="org-1",
        owner=AgentOwner(type="team", id="t-42"),
        configuration_ref="sha256:team-config",
    )
    round_tripped = model_of_json(PersistentAgent, json_of(agent))
    assert round_tripped == agent
    assert round_tripped.owner.type == "team"
    assert round_tripped.owner.id == "t-42"


async def test_team_owner_is_refused_by_the_reference_door_too() -> None:
    """The in-memory reference fails closed on a team owner exactly like
    the durable twins — one contract, three backends, one refusal."""
    users = InMemoryUserStore()
    store = InMemoryPersistentAgentStore(users)
    with pytest.raises(TeamOwnerUnavailable):
        await store.create(owner=AgentOwner(type="team", id="t-1"), org_id="org-1")


def test_blank_identity_fields_are_refused_by_the_model() -> None:
    """The store doors validate the owner against the canonical User; the
    model refuses the shapes no door should ever be asked to persist — a
    blank agent id, org, or owner id is an identity record that owns
    nothing in particular."""
    owner = AgentOwner(type="user", id="u-1")
    with pytest.raises(ValidationError):
        PersistentAgent(agent_id="  ", org_id="org-1", owner=owner)
    with pytest.raises(ValidationError):
        PersistentAgent(org_id="", owner=owner)
    with pytest.raises(ValidationError):
        PersistentAgent(org_id="org-1", owner=AgentOwner(type="user", id=" "))
    with pytest.raises(ValidationError):
        PersistentAgent(org_id="org-1", owner=owner, configuration_ref="   ")


def test_the_transition_table_is_the_v1_contract() -> None:
    """The §12.5 v1 subset, pinned: pause and hibernate are each one
    transition from ACTIVE and return through ACTIVE; every live state can
    disable; nothing leaves DISABLED; same-status is not a transition."""
    assert STATUS_TRANSITIONS[PersistentAgentStatus.DISABLED] == frozenset()
    for status in (
        PersistentAgentStatus.ACTIVE,
        PersistentAgentStatus.PAUSED,
        PersistentAgentStatus.HIBERNATING,
    ):
        assert PersistentAgentStatus.DISABLED in STATUS_TRANSITIONS[status]
    assert is_legal_transition(PersistentAgentStatus.ACTIVE, PersistentAgentStatus.PAUSED)
    assert is_legal_transition(PersistentAgentStatus.ACTIVE, PersistentAgentStatus.HIBERNATING)
    assert is_legal_transition(PersistentAgentStatus.PAUSED, PersistentAgentStatus.ACTIVE)
    assert is_legal_transition(PersistentAgentStatus.HIBERNATING, PersistentAgentStatus.ACTIVE)
    assert not is_legal_transition(PersistentAgentStatus.PAUSED, PersistentAgentStatus.HIBERNATING)
    assert not is_legal_transition(PersistentAgentStatus.HIBERNATING, PersistentAgentStatus.PAUSED)
    assert not is_legal_transition(PersistentAgentStatus.DISABLED, PersistentAgentStatus.ACTIVE)


async def test_wiring_warns_when_identities_would_be_lost_on_restart(caplog) -> None:
    """No database means the in-memory reference — and the warning says the
    one thing that matters: a restart would create new identities, the
    outcome §3.3 forbids."""
    users = InMemoryUserStore()
    with caplog.at_level("WARNING", logger="maistro.agents.persistent.wiring"):
        store = await wire_persistent_agent_store(users, None)
    assert isinstance(store, InMemoryPersistentAgentStore)
    assert "identities" in caplog.text


async def test_wiring_selects_the_sqlite_backend_over_a_real_connection(tmp_path) -> None:
    import aiosqlite

    from maistro.agents.persistent.sqlite_store import SqlitePersistentAgentStore
    from maistro.users.sqlite_store import SqliteUserStore

    conn = await aiosqlite.connect(tmp_path / "wired.db")
    users = SqliteUserStore(conn)
    await users.ensure_schema()
    try:
        store = await wire_persistent_agent_store(users, conn)
        assert isinstance(store, SqlitePersistentAgentStore)
    finally:
        await conn.close()


async def test_wiring_selects_the_postgres_backend_over_a_real_pool() -> None:
    import pytest

    from maistro.testing.postgres import postgres_dsn

    dsn = postgres_dsn()
    if not dsn:
        pytest.skip("set MAISTRO_TEST_PG_DSN to a PostgreSQL database")
    asyncpg = pytest.importorskip("asyncpg")
    from maistro.agents.persistent.pg_store import PgPersistentAgentStore
    from maistro.users.pg_store import PgUserStore

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    try:
        store = await wire_persistent_agent_store(PgUserStore(pool), None, pg_pool=pool)
        assert isinstance(store, PgPersistentAgentStore)
    finally:
        await pool.close()


async def test_ensure_personal_agent_races_concurrently_in_memory() -> None:
    """The reference's one-winner story under gather: every concurrent
    ``ensure`` names the same identity, one row exists. (The durable twins
    run the same case in the conformance suite through their unique
    index.)"""
    users = InMemoryUserStore()
    user = await users.create(username=f"racer-{uuid4().hex[:8]}")
    store = InMemoryPersistentAgentStore(users)
    results = await asyncio.gather(
        *(store.ensure_personal_agent(user.id, org_id="org-1") for _ in range(8))
    )
    assert {a.agent_id for a in results} == {results[0].agent_id}
    assert len(await store.list_for_owner(user.id)) == 1
