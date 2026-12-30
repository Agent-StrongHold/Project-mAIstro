"""The PersistentAgent store contract, run identically against every backend.

Same discipline as the User and agent-session store suites: one parametrized
fixture runs the in-memory reference, the SQLite twin, and the PostgreSQL
twin through the same cases, so "the durable stores behave like the
reference" is a comparison, not a docstring assertion. Running the reference
in here is what makes the cases mean anything: a rule only the durable twins
are tested against is a rule the reference can silently break.

Every backend carries a real canonical ``UserStore`` — the identity door
validates owners against it, exactly the way the spec (§3.1) and the wiring
do — so the unknown-user and disabled-user refusals are exercised through
the real user-store paths, not a stubbed door.

The cases are grouped by the invariants this store exists to enforce
(spec §3.1/§3.3, W1 #3231):

- **identity is durable, not derived** — ``ensure_personal_agent`` is
  idempotent (the "restarting the server never creates a new identity"
  operation), concurrent ``ensure`` callers produce one winner and one
  agent_id, reads never create, and the record round-trips whole through a
  freshly opened durable store.
- **exactly one authoritative owner, validated at the door** — a second
  personal agent for a user is refused with
  :class:`PersonalAgentAlreadyExists` (the durable twins' unique-violation
  translation is matched by constraint name, so a PK collision stays a
  distinct error), a bogus owner id is refused, a non-active owner is
  refused, and a ``team`` owner fails closed with
  :class:`TeamOwnerUnavailable`.
- **identity fields are immutable** — a full lifecycle walk (pause, resume,
  hibernate, wake, disable) moves only ``status``/``updated_at``;
  ``agent_id``/``org_id``/``owner``/``created_at`` stand.
- **the lifecycle is the §12.5 v1 subset** — legal transitions only,
  same-status is a no-op, ``DISABLED`` is terminal, and every refusal is
  the typed :class:`InvalidAgentTransition` carrying the refused move.
"""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from maistro.agents.persistent import (
    AgentNotFound,
    AgentOwner,
    InMemoryPersistentAgentStore,
    InvalidAgentTransition,
    OwnerUserDisabled,
    OwnerUserNotFound,
    PersistentAgent,
    PersistentAgentError,
    PersistentAgentStatus,
    PersistentAgentStore,
    PersonalAgentAlreadyExists,
    TeamOwnerUnavailable,
)
from maistro.testing.postgres import postgres_dsn
from maistro.users import InMemoryUserStore, User, UserStatus, UserStore


class _MemoryBackend:
    """The reference. One user store and one agent store for the leg's
    lifetime — restarts are not a memory concept, so the idempotence cases
    here prove the contract, and the durable legs prove the persistence."""

    durable = False

    def __init__(self) -> None:
        self._users = InMemoryUserStore()
        self._store = InMemoryPersistentAgentStore(self._users)

    async def store(self) -> PersistentAgentStore:
        return self._store

    async def user(self, user_id: str) -> User:
        existing = await self._users.get(user_id)
        if existing is not None:
            return existing
        return await self._users.create(username=f"owner-{user_id}", user_id=user_id)

    async def users(self) -> UserStore:
        return self._users

    async def close(self) -> None:
        return None


class _SqliteBackend:
    """A file on disk; each ``store()`` reopens the database from scratch
    (new connection, new store instance, same file), so round-trip legs prove
    durability and not just dictionary behavior — and the user the agent is
    validated against is real and durable too, on the same file."""

    durable = True

    def __init__(self, tmp_path) -> None:
        self._path = tmp_path / "persistent_agents.db"
        self._connections: list = []

    async def _connect(self):
        import aiosqlite

        conn = await aiosqlite.connect(self._path)
        self._connections.append(conn)
        return conn

    async def store(self) -> PersistentAgentStore:
        from maistro.agents.persistent.sqlite_store import SqlitePersistentAgentStore
        from maistro.users.sqlite_store import SqliteUserStore

        conn = await self._connect()
        users = SqliteUserStore(conn)
        await users.ensure_schema()
        store = SqlitePersistentAgentStore(conn, users)
        await store.ensure_schema()
        return store

    async def user(self, user_id: str) -> User:
        from maistro.users.sqlite_store import SqliteUserStore

        conn = await self._connect()
        users = SqliteUserStore(conn)
        await users.ensure_schema()
        existing = await users.get(user_id)
        if existing is not None:
            return existing
        return await users.create(username=f"owner-{user_id}", user_id=user_id)

    async def users(self) -> UserStore:
        from maistro.users.sqlite_store import SqliteUserStore

        conn = await self._connect()
        users = SqliteUserStore(conn)
        await users.ensure_schema()
        return users

    async def close(self) -> None:
        for conn in self._connections:
            await conn.close()


class _PostgresBackend:
    """A real pool; every ``store()`` is a fresh object over one database,
    with the agent door validating owners through a real PgUserStore."""

    durable = True

    def __init__(self, pool) -> None:
        self._pool = pool

    async def store(self) -> PersistentAgentStore:
        from maistro.agents.persistent.pg_store import (
            PgPersistentAgentStore,
            ensure_persistent_agent_schema,
        )
        from maistro.users.pg_store import PgUserStore, ensure_user_schema

        await ensure_user_schema(self._pool)
        await ensure_persistent_agent_schema(self._pool)
        return PgPersistentAgentStore(self._pool, PgUserStore(self._pool))

    async def user(self, user_id: str) -> User:
        from maistro.users.pg_store import PgUserStore

        users = PgUserStore(self._pool)
        existing = await users.get(user_id)
        if existing is not None:
            return existing
        return await users.create(username=f"owner-{user_id}", user_id=user_id)

    async def users(self) -> UserStore:
        from maistro.users.pg_store import PgUserStore

        return PgUserStore(self._pool)

    async def close(self) -> None:
        return None


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def backend(request, tmp_path):
    if request.param == "memory":
        yield _MemoryBackend()
        return
    if request.param == "sqlite":
        made = _SqliteBackend(tmp_path)
        yield made
        await made.close()
        return
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL persistent-agent leg cannot run and must not be "
                "silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a PostgreSQL database")
    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        yield _PostgresBackend(pool)
    finally:
        await pool.close()


async def _user(backend) -> User:
    """A fresh active user, through the leg's real user store."""
    return await backend.user(f"u-{uuid4().hex[:12]}")


async def _agent(backend, **kwargs) -> PersistentAgent:
    """A fresh personal agent for a fresh user."""
    store = await backend.store()
    user = await _user(backend)
    defaults: dict = {"owner_user_id": user.id, "org_id": f"org-{uuid4().hex[:8]}"}
    defaults.update(kwargs)
    return await store.ensure_personal_agent(**defaults)


# ---------------------------------------------------------------------------
# Create / read
# ---------------------------------------------------------------------------


async def test_create_starts_active_and_round_trips_through_a_fresh_store(backend) -> None:
    """A new agent is always ACTIVE — no caller-supplied status, because an
    identity that began paused or disabled never lived as an identity — and
    the whole record survives the store boundary (identity, owner,
    configuration pointer and timestamps)."""
    store = await backend.store()
    user = await _user(backend)
    agent = await store.create(
        owner=AgentOwner(type="user", id=user.id),
        org_id="org-1",
        configuration_ref="sha256:abc123",
    )
    assert isinstance(store, PersistentAgentStore)
    assert agent.status is PersistentAgentStatus.ACTIVE
    assert agent.is_active
    assert agent.owner == AgentOwner(type="user", id=user.id)
    assert agent.configuration_ref == "sha256:abc123"
    assert agent.updated_at >= agent.created_at

    reopened = await backend.store()
    fetched = await reopened.get(agent.agent_id)
    assert fetched == agent
    assert fetched is not None
    assert await reopened.get(f"missing-{uuid4().hex}") is None


async def test_reads_never_create(backend) -> None:
    """``get``, ``get_personal_agent``, ``exists`` and ``list_for_owner`` are
    reads: an identity that does not exist must not silently come into being
    because someone asked about it — the exact opposite failure of
    "restarting never creates a new identity"."""
    store = await backend.store()
    ghost_user, ghost_agent = f"u-{uuid4().hex[:10]}", f"a-{uuid4().hex[:10]}"
    assert await store.get(ghost_agent) is None
    assert await store.get_personal_agent(ghost_user) is None
    assert await store.exists(ghost_agent) is False
    assert await store.list_for_owner(ghost_user) == []
    # The reads left nothing behind for any other door to find.
    assert await store.get_personal_agent(ghost_user) is None
    assert await store.exists(ghost_agent) is False


async def test_list_for_owner_scopes_to_the_owner(backend) -> None:
    """The owner's agents and nobody else's. Exactly one row can exist per
    user in v1 (§3.1); the list answers that shape — one row, or empty for
    an unknown user, never another principal's."""
    store = await backend.store()
    alice, bob = f"alice-{uuid4().hex[:6]}", f"bob-{uuid4().hex[:6]}"
    await backend.user(alice)
    await backend.user(bob)
    agent = await store.ensure_personal_agent(alice, org_id="org-1")

    listed = await store.list_for_owner(alice)
    assert [a.agent_id for a in listed] == [agent.agent_id]
    assert all(a.owner.id == alice for a in listed)
    assert await store.list_for_owner(bob) == []
    assert await store.list_for_owner(alice, limit=0) == []
    assert await store.list_for_owner(alice, offset=1) == []


# ---------------------------------------------------------------------------
# The identity door: one owner, validated
# ---------------------------------------------------------------------------


async def test_exactly_one_personal_agent_per_user(backend) -> None:
    """The §3.1 invariant: a second ``create`` for a user who already has
    their agent is refused with the named error, and the first agent
    stands."""
    store = await backend.store()
    user = await _user(backend)
    first = await store.create(owner=AgentOwner(type="user", id=user.id), org_id="org-1")
    with pytest.raises(PersonalAgentAlreadyExists) as refused:
        await store.create(owner=AgentOwner(type="user", id=user.id), org_id="org-2")
    assert refused.value.owner_user_id == user.id
    assert (await store.get_personal_agent(user.id)) == first
    assert len(await store.list_for_owner(user.id)) == 1


async def test_duplicate_agent_id_is_a_distinct_refusal(backend) -> None:
    """A PK collision is not the personal-agent invariant firing: the
    unique-violation translation is matched by constraint identity, so the
    two refusals keep different names and a collision on any other
    constraint would keep its own."""
    store = await backend.store()
    agent_id = f"a-{uuid4().hex}"
    user_one, user_two = await _user(backend), await _user(backend)
    await store.create(
        owner=AgentOwner(type="user", id=user_one.id), org_id="org-1", agent_id=agent_id
    )
    with pytest.raises(PersistentAgentError) as refused:
        await store.create(
            owner=AgentOwner(type="user", id=user_two.id), org_id="org-1", agent_id=agent_id
        )
    # The PK refusal is the store's base error — not the owner invariant.
    assert not isinstance(refused.value, PersonalAgentAlreadyExists)


async def test_team_owner_fails_closed(backend) -> None:
    """A ``team`` owner is representable in the model (the schema is
    team-compatible, §3.1/§13) but no v1 door accepts it: there is no Team
    store to validate the owner, so the store fails closed with the named
    error rather than fakes an agent nobody validated. No row is born."""
    store = await backend.store()
    with pytest.raises(TeamOwnerUnavailable) as refused:
        await store.create(owner=AgentOwner(type="team", id="t-1"), org_id="org-1")
    assert refused.value.team_id == "t-1"
    # The refused door left no row for a read to find.
    assert await store.list_for_owner("t-1") == []
    assert await store.get(f"a-{uuid4().hex[:10]}") is None


async def test_unknown_owner_user_fails_closed(backend) -> None:
    """An agent for a principal who does not exist is not created on a
    guess (AC-56: bogus owner id → validation refusal)."""
    store = await backend.store()
    bogus = f"u-{uuid4().hex[:12]}"
    with pytest.raises(OwnerUserNotFound) as refused:
        await store.create(owner=AgentOwner(type="user", id=bogus), org_id="org-1")
    assert refused.value.user_id == bogus
    with pytest.raises(OwnerUserNotFound):
        await store.ensure_personal_agent(bogus, org_id="org-1")


async def test_non_active_owner_user_fails_closed(backend) -> None:
    """A disabled or deleted principal creates no new durable authority —
    the door re-reads the canonical user and refuses by name, carrying the
    status it found."""
    store = await backend.store()
    user = await _user(backend)
    users = await backend.users()
    for status in (UserStatus.DISABLED, UserStatus.DELETED):
        await users.set_status(user.id, status)
        with pytest.raises(OwnerUserDisabled) as refused:
            await store.create(owner=AgentOwner(type="user", id=user.id), org_id="org-1")
        assert refused.value.user_id == user.id
        assert refused.value.status == status
        with pytest.raises(OwnerUserDisabled):
            await store.ensure_personal_agent(user.id, org_id="org-1")
        await users.set_status(user.id, UserStatus.ACTIVE)
    # No row was born by any refused door.
    assert await store.get_personal_agent(user.id) is None


# ---------------------------------------------------------------------------
# ensure_personal_agent: idempotence and the race
# ---------------------------------------------------------------------------


async def test_ensure_personal_agent_is_idempotent(backend) -> None:
    """The "restarting the server never creates a new identity" operation
    (§3.3): naming the user and org again returns the row that already
    exists — same agent_id — even when the later caller passes different
    create-path inputs, because identity is immutable and the first caller's
    value stands. One row, not one per call."""
    store = await backend.store()
    user = await _user(backend)
    first = await store.ensure_personal_agent(
        user.id, org_id="org-1", configuration_ref="sha256:first"
    )
    again = await store.ensure_personal_agent(
        user.id, org_id="org-2", configuration_ref="sha256:second"
    )
    assert again.agent_id == first.agent_id
    assert again.org_id == "org-1"  # immutable: the create path ran once
    assert again.configuration_ref == "sha256:first"
    reopened = await backend.store()
    third = await reopened.ensure_personal_agent(user.id, org_id="org-3")
    assert third.agent_id == first.agent_id
    assert third.org_id == "org-1"
    assert len(await reopened.list_for_owner(user.id)) == 1


async def test_concurrent_ensure_yields_one_agent_id(backend) -> None:
    """The race guard: the unique index (the durable twins' partial index;
    the reference's lock) makes concurrent ``ensure`` callers produce one
    winner — every caller returns the same agent, and exactly one row
    exists. A restart storm cannot mint identities per racer."""
    store = await backend.store()
    user = await _user(backend)
    org_id = f"org-{uuid4().hex[:8]}"
    results = await asyncio.gather(
        *(store.ensure_personal_agent(user.id, org_id=org_id) for _ in range(8))
    )
    assert {a.agent_id for a in results} == {results[0].agent_id}
    assert len(await store.list_for_owner(user.id)) == 1


# ---------------------------------------------------------------------------
# Lifecycle: the §12.5 v1 subset
# ---------------------------------------------------------------------------


async def test_pause_and_resume_preserve_the_record(backend) -> None:
    """Pause and resume are reversible and preserve durable agent progress
    (§12.5): the record is the same agent, only ``status``/``updated_at``
    move, and a paused-then-resumed agent round-trips through a freshly
    opened store."""
    agent = await _agent(backend)
    store = await backend.store()
    paused = await store.set_status(agent.agent_id, PersistentAgentStatus.PAUSED)
    assert paused.status is PersistentAgentStatus.PAUSED
    assert not paused.is_active
    resumed = await store.set_status(agent.agent_id, PersistentAgentStatus.ACTIVE)
    assert resumed.status is PersistentAgentStatus.ACTIVE
    assert resumed.updated_at >= resumed.created_at
    reopened = await backend.store()
    fetched = await reopened.get(agent.agent_id)
    assert fetched is not None
    assert fetched.status is PersistentAgentStatus.ACTIVE


async def test_hibernate_and_wake_preserve_the_record(backend) -> None:
    """Hibernation drops to minimal resources and wakes on an authorized
    event (§12.6) — identity intact, one transition each way (AC-36's
    record-level core)."""
    agent = await _agent(backend)
    store = await backend.store()
    hibernating = await store.set_status(agent.agent_id, PersistentAgentStatus.HIBERNATING)
    assert hibernating.status is PersistentAgentStatus.HIBERNATING
    assert hibernating.is_live
    woken = await store.set_status(agent.agent_id, PersistentAgentStatus.ACTIVE)
    assert woken.status is PersistentAgentStatus.ACTIVE
    reopened = await backend.store()
    fetched = await reopened.get(agent.agent_id)
    assert fetched is not None
    assert fetched.status is PersistentAgentStatus.ACTIVE


async def test_same_status_is_a_noop(backend) -> None:
    """Idempotent control-plane pokes: asking for the state the record
    already has returns the record unchanged rather than inventing a
    transition (and without moving ``updated_at``)."""
    agent = await _agent(backend)
    store = await backend.store()
    assert await store.set_status(agent.agent_id, PersistentAgentStatus.ACTIVE) == agent
    paused = await store.set_status(agent.agent_id, PersistentAgentStatus.PAUSED)
    assert await store.set_status(agent.agent_id, PersistentAgentStatus.PAUSED) == paused


async def test_illegal_transitions_are_refused(backend) -> None:
    """The transition table is enforced, not decorative: paused and
    hibernating are distinct control-plane intents (§12.5) and do not
    convert into each other directly — each is one unambiguous transition
    away from ACTIVE. The refusal is typed and names the move it refused."""
    agent = await _agent(backend)
    store = await backend.store()
    paused = await store.set_status(agent.agent_id, PersistentAgentStatus.PAUSED)
    with pytest.raises(InvalidAgentTransition) as from_paused:
        await store.set_status(agent.agent_id, PersistentAgentStatus.HIBERNATING)
    assert from_paused.value.current == PersistentAgentStatus.PAUSED
    assert from_paused.value.requested is PersistentAgentStatus.HIBERNATING
    assert isinstance(from_paused.value, PersistentAgentError)

    woken = await store.set_status(agent.agent_id, PersistentAgentStatus.ACTIVE)
    hibernating = await store.set_status(agent.agent_id, PersistentAgentStatus.HIBERNATING)
    assert woken.agent_id == paused.agent_id == hibernating.agent_id
    with pytest.raises(InvalidAgentTransition):
        await store.set_status(agent.agent_id, PersistentAgentStatus.PAUSED)
    # The record is untouched by every refused move.
    fetched = await store.get(agent.agent_id)
    assert fetched is not None
    assert fetched.status is PersistentAgentStatus.HIBERNATING


async def test_disabled_is_reachable_and_terminal(backend) -> None:
    """Every live state can be disabled — the kill switch is never more
    than one transition away — and nothing leaves ``DISABLED``: the record
    and its history stay readable, but the lifecycle is fixed."""
    for source in (
        PersistentAgentStatus.ACTIVE,
        PersistentAgentStatus.PAUSED,
        PersistentAgentStatus.HIBERNATING,
    ):
        agent = await _agent(backend)
        store = await backend.store()
        if source is not PersistentAgentStatus.ACTIVE:
            await store.set_status(agent.agent_id, source)
        disabled = await store.set_status(agent.agent_id, PersistentAgentStatus.DISABLED)
        assert disabled.status is PersistentAgentStatus.DISABLED
        assert not disabled.is_live
        for target in (
            PersistentAgentStatus.ACTIVE,
            PersistentAgentStatus.PAUSED,
            PersistentAgentStatus.HIBERNATING,
        ):
            with pytest.raises(InvalidAgentTransition) as refused:
                await store.set_status(agent.agent_id, target)
            assert refused.value.current == PersistentAgentStatus.DISABLED
            assert refused.value.requested is target
        # Terminal, not deleted: the row and its history stay attributable.
        fetched = await store.get(agent.agent_id)
        assert fetched == disabled


# ---------------------------------------------------------------------------
# Identity immutability
# ---------------------------------------------------------------------------


async def test_identity_survives_the_full_lifecycle(backend) -> None:
    """The identity invariants in one walk (AC-25's record-level core):
    agent_id, org_id, owner and created_at never move through pause,
    resume, hibernation, wake and disable — on the instance returned, in
    the store, and across a freshly opened durable store. Only ``status``
    and ``updated_at`` ever change."""
    agent = await _agent(backend, configuration_ref="sha256:config")
    store = await backend.store()
    walk = (
        PersistentAgentStatus.PAUSED,
        PersistentAgentStatus.ACTIVE,
        PersistentAgentStatus.HIBERNATING,
        PersistentAgentStatus.ACTIVE,
        PersistentAgentStatus.PAUSED,
        PersistentAgentStatus.DISABLED,
    )
    for status in walk:
        current = await store.set_status(agent.agent_id, status)
        assert current.agent_id == agent.agent_id
        assert current.org_id == agent.org_id
        assert current.owner == agent.owner
        assert current.created_at == agent.created_at
        assert current.configuration_ref == agent.configuration_ref
        assert current.status is status
    reopened = await backend.store()
    final = await reopened.get(agent.agent_id)
    assert final is not None
    assert final.agent_id == agent.agent_id
    assert final.org_id == agent.org_id
    assert final.owner == agent.owner
    assert final.created_at == agent.created_at
    assert final.status is PersistentAgentStatus.DISABLED


async def test_set_status_for_a_missing_agent_is_a_typed_not_found(backend) -> None:
    store = await backend.store()
    with pytest.raises(AgentNotFound):
        await store.set_status(f"a-{uuid4().hex}", PersistentAgentStatus.PAUSED)


async def test_exists_answers_without_creating(backend) -> None:
    agent = await _agent(backend)
    store = await backend.store()
    assert await store.exists(agent.agent_id) is True
    reopened = await backend.store()
    assert await reopened.exists(agent.agent_id) is True
    assert await reopened.exists(f"a-{uuid4().hex}") is False
