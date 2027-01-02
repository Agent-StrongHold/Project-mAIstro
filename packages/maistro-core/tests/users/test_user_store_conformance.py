"""The User store contract, run identically against every backend.

Same discipline as the Goal store suite: one parametrized fixture runs the
in-memory reference, the SQLite twin, and the PostgreSQL twin through the
same cases, so "the durable stores behave like the reference" is a
comparison, not a docstring assertion. Running the reference in here is what
makes the cases mean anything: a rule only the durable twins are tested
against is a rule the reference can silently break.

The cases are grouped by the two rules the store exists to enforce:

- **username uniqueness is case-insensitive and atomic** — ``alice`` and
  ``Alice`` are one account, and two concurrent creates leave one winner.
- **authentication is equal-cost and lifecycle-aware** — unknown-user and
  wrong-password raise the same ``InvalidCredentials``; a correct credential
  on a disabled account raises ``UserDisabled``; every mutation except
  ``set_status`` refuses a non-active User.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any
from uuid import uuid4

import pytest

from maistro.testing.postgres import postgres_dsn
from maistro.users import (
    InMemoryUserStore,
    InvalidCredentials,
    User,
    UserDisabled,
    UserError,
    UsernameTaken,
    UserNotFound,
    UserStatus,
    UserStore,
)


class _MemoryBackend:
    """The reference. One store object for the whole leg."""

    durable = False

    def __init__(self) -> None:
        self._store = InMemoryUserStore()

    async def store(self) -> UserStore:
        return self._store

    async def close(self) -> None:
        return None


class _SqliteBackend:
    """A file on disk; each ``store()`` reopens the database from scratch, so
    round-trip legs prove durability and not just dictionary behavior."""

    durable = True

    def __init__(self, tmp_path) -> None:
        self._path = tmp_path / "users.db"
        self._connections: list = []

    async def store(self) -> UserStore:
        import aiosqlite

        from maistro.users.sqlite_store import SqliteUserStore

        conn = await aiosqlite.connect(self._path)
        self._connections.append(conn)
        store = SqliteUserStore(conn)
        await store.ensure_schema()
        return store

    async def close(self) -> None:
        for conn in self._connections:
            await conn.close()


class _PostgresBackend:
    """A migrated database; every ``store()`` is a fresh object on one pool."""

    durable = True

    def __init__(self, pool) -> None:
        self._pool = pool

    async def store(self) -> UserStore:
        from maistro.users.pg_store import PgUserStore, ensure_user_schema

        await ensure_user_schema(self._pool)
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
                "the PostgreSQL User-store leg cannot run and must not be silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")
    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        yield _PostgresBackend(pool)
    finally:
        await pool.close()


async def _user(backend, **kwargs: Any) -> User:
    store = await backend.store()
    defaults: dict[str, Any] = {"username": f"u-{uuid4().hex[:10]}", "password": "pw"}
    defaults.update(kwargs)
    return await store.create(**defaults)


# ---------------------------------------------------------------------------
# Create / read
# ---------------------------------------------------------------------------


async def test_create_hashes_the_password_and_never_returns_it_publicly(backend) -> None:
    user = await _user(backend, password="hunter2")
    assert user.password_hash is not None
    assert "hunter2" not in user.password_hash
    assert user.is_active
    assert user.status is UserStatus.ACTIVE
    # public() drops the hash entirely rather than nulling it: no client learns
    # the field exists.
    assert "password_hash" not in user.public()
    # The model never serializes the hash through repr either.
    assert "hunter2" not in repr(user)


async def test_get_and_get_by_username_round_trip_through_a_fresh_store(backend) -> None:
    user = await _user(backend, username=f"Round-{uuid4().hex[:6]}", display_name="Round Trip")
    reopened = await backend.store()
    by_id = await reopened.get(user.id)
    by_name = await reopened.get_by_username(user.username)
    assert by_id == user
    assert by_name == user


async def test_get_by_username_is_case_insensitive_and_trims(backend) -> None:
    user = await _user(backend, username=f"Mixed-{uuid4().hex[:6]}")
    store = await backend.store()
    assert (await store.get_by_username(user.username.upper())) == user
    assert (await store.get_by_username(f"  {user.username.lower()}  ")) == user
    assert await store.get_by_username(f"nobody-{uuid4().hex}") is None


async def test_username_key_is_derived_not_trusted(backend) -> None:
    """A caller cannot forge ``username_key`` to dodge or collide with another
    account: the model overwrites whatever it was handed."""
    name = f"Forged-{uuid4().hex[:6]}"
    user = User(username=name, username_key="something-else")
    assert user.username_key == name.casefold()
    store = await backend.store()
    created = await store.create(username=name, password="pw")
    assert created.username_key == name.casefold()


async def test_missing_user_is_none_or_not_found(backend) -> None:
    store = await backend.store()
    assert await store.get(f"missing-{uuid4().hex}") is None
    with pytest.raises(UserNotFound):
        await store.delete(f"missing-{uuid4().hex}")
    with pytest.raises(UserNotFound):
        await store.set_password(f"missing-{uuid4().hex}", "x")


async def test_list_users_is_created_order_with_id_tiebreak(backend) -> None:
    store = await backend.store()
    # Backend may be reused across cases in a leg; isolate by a name prefix.
    prefix = f"ord-{uuid4().hex[:4]}-"
    made = [await store.create(username=f"{prefix}{i}", password="pw") for i in range(3)]
    listed = await store.list_users()
    ours = [u for u in listed if u.username.startswith(prefix)]
    assert [u.id for u in ours] == [u.id for u in made]
    assert await store.list_users(limit=0) == []


# ---------------------------------------------------------------------------
# Username uniqueness
# ---------------------------------------------------------------------------


async def test_duplicate_username_is_refused_regardless_of_case(backend) -> None:
    name = f"Taken-{uuid4().hex[:6]}"
    await _user(backend, username=name)
    store = await backend.store()
    with pytest.raises(UsernameTaken):
        await store.create(username=name, password="pw")
    with pytest.raises(UsernameTaken):
        await store.create(username=name.upper(), password="pw")
    with pytest.raises(UsernameTaken):
        await store.create(username=f"  {name.lower()} ", password="pw")


async def test_duplicate_user_id_is_refused(backend) -> None:
    uid = f"id-{uuid4().hex}"
    await _user(backend, user_id=uid)
    store = await backend.store()
    with pytest.raises(UserError):
        await store.create(username=f"other-{uuid4().hex[:6]}", password="pw", user_id=uid)


async def test_concurrent_create_for_one_username_leaves_exactly_one_winner(backend) -> None:
    """The atomicity leg. The durable twins enforce uniqueness with a database
    constraint; the reference enforces it under its lock. Both must leave one
    account, and the losers must raise ``UsernameTaken`` rather than overwrite
    or corrupt the winner."""
    name = f"race-{uuid4().hex[:6]}"
    store = await backend.store()

    async def attempt() -> str:
        try:
            await store.create(username=name, password=f"pw-{uuid4().hex[:4]}")
            return "won"
        except UsernameTaken:
            return "taken"

    results = await asyncio.gather(*(attempt() for _ in range(8)))
    assert results.count("won") == 1, results
    assert results.count("taken") == 7, results
    assert await store.get_by_username(name) is not None


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


async def test_authenticate_returns_the_user_on_the_right_password(backend) -> None:
    user = await _user(backend, password="correct horse")
    store = await backend.store()
    assert await store.authenticate(user.username, "correct horse") == user


async def test_wrong_password_and_unknown_user_raise_the_same_error(backend) -> None:
    """Equal-cost is not just timing — it is the same exception with the same
    message, so a login door built on this store cannot leak which half
    failed."""
    user = await _user(backend, password="right")
    store = await backend.store()
    with pytest.raises(InvalidCredentials) as wrong:
        await store.authenticate(user.username, "wrong")
    with pytest.raises(InvalidCredentials) as unknown:
        await store.authenticate(f"ghost-{uuid4().hex[:6]}", "right")
    assert str(wrong.value) == str(unknown.value)


async def test_authenticate_is_case_insensitive_like_get_by_username(backend) -> None:
    user = await _user(backend, username=f"Login-{uuid4().hex[:6]}", password="pw")
    store = await backend.store()
    assert await store.authenticate(user.username.lower(), "pw") == user


async def test_credential_less_account_cannot_authenticate(backend) -> None:
    """An invited or OIDC-only user has no local password. Any password is
    wrong, and the answer is the ordinary ``InvalidCredentials``."""
    user = await _user(backend, password=None)
    store = await backend.store()
    with pytest.raises(InvalidCredentials):
        await store.authenticate(user.username, "")
    with pytest.raises(InvalidCredentials):
        await store.authenticate(user.username, "anything")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


async def test_disabled_user_is_still_readable_but_cannot_authenticate(backend) -> None:
    """Disabling revokes without deleting: reads still answer (attributions
    survive) and the holder of the right password is told *why* they are out,
    which an attacker never is."""
    user = await _user(backend, password="pw")
    store = await backend.store()
    disabled = await store.set_status(user.id, UserStatus.DISABLED)
    assert disabled.status is UserStatus.DISABLED
    assert disabled.deactivated_at is not None
    assert not disabled.is_active

    reopened = await backend.store()
    assert (await reopened.get(user.id)) == disabled
    with pytest.raises(UserDisabled):
        await reopened.authenticate(user.username, "pw")


async def test_every_mutation_except_set_status_refuses_a_non_active_user(backend) -> None:
    user = await _user(backend, password="pw")
    store = await backend.store()
    await store.set_status(user.id, UserStatus.DISABLED)
    for call in (
        lambda: store.set_password(user.id, "new"),
        lambda: store.update_settings(user.id, {"theme": "dark"}),
        lambda: store.update_profile(user.id, display_name="x"),
    ):
        with pytest.raises(UserDisabled):
            await call()


async def test_reactivation_restores_access_and_clears_deactivated_at(backend) -> None:
    user = await _user(backend, password="pw")
    store = await backend.store()
    await store.set_status(user.id, UserStatus.DISABLED)
    reactivated = await store.set_status(user.id, UserStatus.ACTIVE)
    assert reactivated.is_active
    assert reactivated.deactivated_at is None
    assert await store.authenticate(user.username, "pw") == reactivated


async def test_set_status_to_the_same_status_is_a_noop(backend) -> None:
    user = await _user(backend)
    store = await backend.store()
    assert await store.set_status(user.id, UserStatus.ACTIVE) == user
    assert await store.set_status(user.id, UserStatus.ACTIVE) == user


async def test_delete_removes_the_row_and_frees_the_username(backend) -> None:
    user = await _user(backend)
    store = await backend.store()
    await store.delete(user.id)
    reopened = await backend.store()
    assert await reopened.get(user.id) is None
    assert await reopened.get_by_username(user.username) is None
    # The name is free again: a new account may take it.
    reborn = await reopened.create(username=user.username, password="pw")
    assert reborn.id != user.id


# ---------------------------------------------------------------------------
# Profile and settings
# ---------------------------------------------------------------------------


async def test_update_settings_replaces_whole_and_round_trips(backend) -> None:
    user = await _user(backend, settings={"theme": "dark", "density": "compact"})
    store = await backend.store()
    updated = await store.update_settings(user.id, {"theme": "light"})
    assert updated.settings == {"theme": "light"}
    reopened = await backend.store()
    assert (await reopened.get(user.id)).settings == {"theme": "light"}


async def test_update_profile_only_touches_named_fields(backend) -> None:
    user = await _user(backend, display_name="Before", email="before@example.com")
    store = await backend.store()
    updated = await store.update_profile(user.id, display_name="After")
    assert updated.display_name == "After"
    assert updated.email == "before@example.com"


async def test_set_password_changes_the_credential(backend) -> None:
    user = await _user(backend, password="old")
    store = await backend.store()
    await store.set_password(user.id, "new")
    reopened = await backend.store()
    with pytest.raises(InvalidCredentials):
        await reopened.authenticate(user.username, "old")
    assert await reopened.authenticate(user.username, "new") is not None


async def test_overlapping_password_and_settings_writes_both_stick(backend) -> None:
    """A password change and a settings change that overlap must both survive.

    Each mutation used to rewrite the whole previously read User. The later
    write then restored the other field's old value even though both calls
    reported success.
    """
    user = await _user(backend, password="old", settings={"theme": "light"})
    first = await backend.store()
    second = await backend.store()

    if backend.durable and hasattr(first, "get"):
        started = asyncio.Event()
        release = asyncio.Event()
        original_get = first.get

        async def gated_get(user_id: str):
            found = await original_get(user_id)
            if not started.is_set():
                started.set()
                await release.wait()
            return found

        first.get = gated_get  # type: ignore[method-assign]
        pending = asyncio.create_task(first.set_password(user.id, "new"))
        await asyncio.wait_for(started.wait(), timeout=2)
        await second.update_settings(user.id, {"theme": "dark"})
        release.set()
        await asyncio.wait_for(pending, timeout=2)
    else:
        # Hold the reference store's write lock so both mutations read the
        # same User before either one writes. That is the interleaving that
        # used to drop one of the two changes.
        await first._lock.acquire()
        pending = [
            asyncio.create_task(first.set_password(user.id, "new")),
            asyncio.create_task(second.update_settings(user.id, {"theme": "dark"})),
        ]
        await asyncio.sleep(0)
        first._lock.release()
        await asyncio.wait_for(asyncio.gather(*pending), timeout=2)

    stored = await second.get(user.id)
    assert stored is not None
    assert stored.settings == {"theme": "dark"}
    assert await second.authenticate(user.username, "new") is not None


async def test_sqlite_refused_write_does_not_deadlock_the_store(tmp_path) -> None:
    """A write that loses the active-status race must raise, not hang.

    The refusal re-read used to run while the store still held its
    non-reentrant lock, so the next caller blocked forever.
    """
    import aiosqlite

    from maistro.users.sqlite_store import SqliteUserStore

    first_conn = await aiosqlite.connect(tmp_path / "users-lock.db")
    second_conn = await aiosqlite.connect(tmp_path / "users-lock.db")
    first = SqliteUserStore(first_conn)
    second = SqliteUserStore(second_conn)
    await first.ensure_schema()
    await second.ensure_schema()
    try:
        user = await first.create(username=f"lock-{uuid4().hex[:8]}", password="pw")
        started = asyncio.Event()
        release = asyncio.Event()
        original_get = first.get

        async def gated_get(user_id: str):
            found = await original_get(user_id)
            if not started.is_set():
                started.set()
                await release.wait()
            return found

        first.get = gated_get  # type: ignore[method-assign]
        pending = asyncio.create_task(first.set_password(user.id, "new"))
        await asyncio.wait_for(started.wait(), timeout=2)
        await second.set_status(user.id, UserStatus.DISABLED)
        release.set()
        with pytest.raises(UserDisabled):
            await asyncio.wait_for(pending, timeout=1)
        assert await asyncio.wait_for(first.get(user.id), timeout=1) is not None
    finally:
        await first_conn.close()
        await second_conn.close()


async def test_sqlite_rejected_insert_rolls_back_the_shared_connection(tmp_path) -> None:
    """A duplicate username must not leave the shared SQLite connection inside
    a transaction. The next writer on that connection has to be able to start
    its own."""
    import aiosqlite

    from maistro.persistence.sqlite_sessions import SqliteSessionStore
    from maistro.users.sqlite_store import SqliteUserStore

    conn = await aiosqlite.connect(tmp_path / "users-txn.db")
    users = SqliteUserStore(conn)
    sessions = SqliteSessionStore(conn)
    await users.ensure_schema()
    await sessions.ensure_schema()
    try:
        name = f"dup-{uuid4().hex[:8]}"
        await users.create(username=name, password="pw")
        with pytest.raises(UsernameTaken):
            await users.create(username=name, password="pw")
        await sessions.append_messages(
            "sess-shared", [{"role": "user", "content": "hello"}], "turn-1"
        )
        assert await sessions.get_history("sess-shared") == [{"role": "user", "content": "hello"}]
    finally:
        await conn.close()


async def test_role_defaults_to_member_and_rejects_unknown(backend) -> None:
    user = await _user(backend)
    assert user.role == "member"
    assert (await _user(backend, role="admin")).role == "admin"
    with pytest.raises(ValueError):
        User(username="x", role="superuser")
    with pytest.raises(ValueError, match="username must not be blank"):
        User(username="   ")
    with pytest.raises(ValueError):
        User.model_validate({"username": 1, "role": "member"})
    existing = User(username="kept", role="member")
    assert User.model_validate(existing).username == "kept"
    assert User._derive_username_key(existing) is existing


async def test_legacy_password_is_rehashed_on_login(backend) -> None:
    user = await _user(backend, password="testpass")
    store = await backend.store()
    legacy = "$2b$12$hmpbR.C6bkLEJ4d9PYzoqOthlZNKk.WOSjXnLxHpC0Y3S6sgdYfPq"
    raw = await store.get(user.id)
    assert raw is not None
    # The store hashes on write, so plant the legacy hash through the same
    # password door the login path rehashes.
    await store.set_password(user.id, "testpass")
    planted = await store.get(user.id)
    assert planted is not None
    planted_hash = planted.password_hash
    # Replace the stored hash with a bcrypt legacy value the verifier accepts.
    if hasattr(store, "_conn"):
        payload = planted.model_copy(update={"password_hash": legacy})
        from maistro.users.sqlite_store import json_of

        await store._conn.execute(
            "UPDATE canonical_users SET payload = ? WHERE id = ?",
            (json_of(payload), user.id),
        )
        await store._conn.commit()
    elif hasattr(store, "_pool"):
        payload = planted.model_copy(update={"password_hash": legacy})
        from maistro.users.pg_store import json_of as pg_json

        async with store._pool.acquire() as conn:
            await conn.execute(
                "UPDATE canonical_users SET payload = $1::jsonb WHERE id = $2",
                pg_json(payload),
                user.id,
            )
    else:
        store._users[user.id] = planted.model_copy(update={"password_hash": legacy})
    logged_in = await store.authenticate(user.username, "testpass")
    assert logged_in.password_hash != legacy
    assert planted_hash != logged_in.password_hash


async def test_profile_update_can_change_one_field(backend) -> None:
    user = await _user(backend, display_name="Ada", email="ada@example.test")
    store = await backend.store()
    named = await store.update_profile(user.id, display_name="Ada L")
    assert named.display_name == "Ada L"
    assert named.email == "ada@example.test"
    mailed = await store.update_profile(user.id, email="ada.l@example.test")
    assert mailed.display_name == "Ada L"
    assert mailed.email == "ada.l@example.test"
    unchanged = await store.set_status(user.id, mailed.status)
    assert unchanged.status is mailed.status
    with pytest.raises(UserNotFound):
        await store.set_status(f"missing-{uuid4().hex}", UserStatus.DISABLED)


async def test_permissions_are_data_and_round_trip(backend) -> None:
    user = await _user(backend, permissions=["graphs.write", "proposals.approve"])
    assert user.permissions == ["graphs.write", "proposals.approve"]
    reopened = await backend.store()
    assert (await reopened.get(user.id)).permissions == ["graphs.write", "proposals.approve"]
    assert (await _user(backend)).permissions == []
