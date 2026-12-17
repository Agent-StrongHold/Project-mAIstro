"""Behaviour of the per-pod session principal cache.

Covers the bounded TTL cache itself (lookup, expiry, replacement, capacity
eviction, per-session and per-user eviction, flush), its environment-derived
limits, and the two signals that empty it from outside: user-scoped
invalidation events and a LISTEN reconnect.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from services import event_fanout
from services import session_principal_cache as cache_mod
from services.event_fanout import (
    InProcessFanout,
    PostgresListenNotifyFanout,
    UserInvalidationEvent,
)
from services.session_principal_cache import (
    CachedPrincipal,
    SessionPrincipalCache,
    get_session_principal_cache,
    wire_session_principal_cache,
)


class _Clock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(cache_mod.time, "monotonic", fake)
    # A cache's limits come from the environment when it is built; these tests
    # are about the defaults, whatever the machine running them has set.
    monkeypatch.delenv("CONDUCTOR_SESSION_CACHE_TTL_S", raising=False)
    monkeypatch.delenv("CONDUCTOR_SESSION_CACHE_MAX_ENTRIES", raising=False)
    return fake


@pytest.fixture
def shared_cache():
    """The process-wide cache, emptied before and after the test."""
    cache = get_session_principal_cache()
    cache.flush()
    yield cache
    cache.flush()


def _put(cache: SessionPrincipalCache, session_id: str, user_id: str, **principal: Any) -> None:
    cache.put(
        session_id,
        principal={"id": user_id, **principal},
        session={"user_id": user_id, "created_at": "2030-01-01T00:00:00+00:00"},
        user_payload={"id": user_id, "username": f"name-{user_id}"},
        user_active=True,
        user_id=user_id,
    )


# ---------------------------------------------------------------------------
# Lookup and expiry
# ---------------------------------------------------------------------------


def test_stored_entry_is_returned_with_its_principal_session_and_user(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    _put(cache, "sess-a", "user-a", role="user")

    entry = cache.get("sess-a")

    assert entry is not None
    assert entry.principal == {"id": "user-a", "role": "user"}
    assert entry.session["user_id"] == "user-a"
    assert entry.user_payload == {"id": "user-a", "username": "name-user-a"}
    assert entry.user_active is True


def test_unknown_and_empty_session_ids_miss(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    _put(cache, "sess-a", "user-a")

    assert cache.get("sess-other") is None
    assert cache.get("") is None


def test_empty_session_id_is_never_stored(clock: _Clock) -> None:
    cache = SessionPrincipalCache()

    _put(cache, "", "user-a")

    assert cache.get("") is None
    # Nothing was indexed for the user either: evicting them is a no-op and a
    # later real session for the same user is unaffected by the refused put.
    _put(cache, "sess-a", "user-a")
    assert cache.get("sess-a") is not None


def test_entry_expires_after_the_ttl_and_is_dropped(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")

    clock.advance(8.0)
    assert cache.get("sess-a") is not None  # exactly at the TTL is still live

    clock.advance(0.5)
    assert cache.get("sess-a") is None
    # The expired entry was removed, not merely hidden: winding the clock back
    # cannot bring it back.
    clock.advance(-8.5)
    assert cache.get("sess-a") is None


def test_a_hit_does_not_extend_an_entrys_lifetime(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")

    clock.advance(5.0)
    assert cache.get("sess-a") is not None
    clock.advance(5.0)

    # Ten seconds after it was stored, a lookup five seconds ago bought nothing.
    assert cache.get("sess-a") is None


def _refresh(
    cache: SessionPrincipalCache,
    session_id: str,
    user_id: str,
    served: CachedPrincipal | None,
    **principal: Any,
) -> None:
    """Write back an entry that was served from the cache, not read from the database."""
    assert served is not None
    cache.put(
        session_id,
        principal={"id": user_id, **principal},
        session={"user_id": user_id, "created_at": "2030-01-01T00:00:00+00:00"},
        user_payload={"id": user_id, "username": f"name-{user_id}"},
        user_active=True,
        user_id=user_id,
        served=served,
    )


def test_refreshing_a_served_entry_updates_it_without_making_it_younger(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a", role="user")

    clock.advance(5.0)
    _refresh(cache, "sess-a", "user-a", cache.get("sess-a"), role="admin")
    entry = cache.get("sess-a")
    assert entry is not None
    assert entry.principal["role"] == "admin"

    # Ten seconds after the database read that produced it, the entry is gone
    # even though it was written back five seconds ago.
    clock.advance(5.0)
    assert cache.get("sess-a") is None


def test_an_entry_refreshed_on_every_request_still_expires_on_time(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")

    for _ in range(8):
        clock.advance(1.0)
        served = cache.get("sess-a")
        assert served is not None
        _refresh(cache, "sess-a", "user-a", served)

    clock.advance(1.0)
    assert cache.get("sess-a") is None


def test_refreshing_an_entry_that_was_evicted_stores_nothing(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")
    served = cache.get("sess-a")
    cache.evict_user("user-a")

    _refresh(cache, "sess-a", "user-a", served)

    assert cache.get("sess-a") is None


def test_refreshing_an_entry_that_has_expired_stores_nothing(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")
    served = cache.get("sess-a")
    clock.advance(9.0)

    _refresh(cache, "sess-a", "user-a", served)

    clock.advance(-9.0)
    assert cache.get("sess-a") is None


def test_a_write_back_cannot_replace_a_newer_database_read(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a", role="admin")
    served = cache.get("sess-a")
    # While that request is still running the account is demoted, the cache is
    # told, and another request reads the new state from the database.
    cache.evict_user("user-a")
    _put(cache, "sess-a", "user-a", role="user")

    _refresh(cache, "sess-a", "user-a", served, role="admin")

    entry = cache.get("sess-a")
    assert entry is not None
    assert entry.principal["role"] == "user"


def test_a_write_back_cannot_replace_an_entry_that_expired_and_was_read_again(
    clock: _Clock,
) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a", role="admin")
    served = cache.get("sess-a")
    clock.advance(9.0)
    # No eviction at all: the entry simply aged out and a newer read replaced it.
    _put(cache, "sess-a", "user-a", role="user")

    _refresh(cache, "sess-a", "user-a", served, role="admin")

    entry = cache.get("sess-a")
    assert entry is not None
    assert entry.principal["role"] == "user"
    assert entry.cached_at == clock.now


def test_a_write_back_to_the_same_read_may_be_followed_by_another(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a", role="user")
    served = cache.get("sess-a")

    # Two requests served the same entry both write back: neither is refused.
    _refresh(cache, "sess-a", "user-a", served, role="user", seen=1)
    _refresh(cache, "sess-a", "user-a", served, role="user", seen=2)

    entry = cache.get("sess-a")
    assert entry is not None
    assert entry.principal["seen"] == 2


@pytest.mark.parametrize(
    "eviction",
    [
        lambda cache: cache.evict_session("sess-a"),
        lambda cache: cache.evict_user("user-a"),
        lambda cache: cache.flush(),
    ],
    ids=["session", "user", "flush"],
)
def test_an_eviction_during_a_request_stops_that_request_storing_what_it_read(
    clock: _Clock, eviction: Any
) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    stamp = cache.begin_read()
    # The request reads the account from the database ... and meanwhile the
    # account is demoted and this pod is told. Nothing was cached to evict.
    eviction(cache)

    cache.put(
        "sess-a",
        principal={"id": "user-a", "role": "admin"},
        session={"user_id": "user-a"},
        user_payload={"id": "user-a"},
        user_active=True,
        user_id="user-a",
        stamp=stamp,
    )

    assert cache.get("sess-a") is None


def test_an_eviction_for_someone_else_also_discards_a_write_in_flight(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    stamp = cache.begin_read()
    # Evictions are not tracked per user, so any one makes a request that was
    # in flight skip caching: the next request just reads the database again.
    cache.evict_user("someone-else")

    cache.put(
        "sess-a",
        principal={"id": "user-a"},
        session={"user_id": "user-a"},
        user_payload={"id": "user-a"},
        user_active=True,
        user_id="user-a",
        stamp=stamp,
    )

    assert cache.get("sess-a") is None


def test_a_write_with_a_current_stamp_is_stored_and_ages_from_the_start_of_the_read(
    clock: _Clock,
) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    stamp = cache.begin_read()
    clock.advance(5.0)  # a slow database read

    cache.put(
        "sess-a",
        principal={"id": "user-a"},
        session={"user_id": "user-a"},
        user_payload={"id": "user-a"},
        user_active=True,
        user_id="user-a",
        stamp=stamp,
    )

    clock.advance(3.0)
    assert cache.get("sess-a") is not None
    clock.advance(0.5)
    # Eight and a half seconds after the read began, not after it ended.
    assert cache.get("sess-a") is None


def test_a_new_database_read_starts_the_entrys_age_again(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")
    clock.advance(5.0)

    _put(cache, "sess-a", "user-a")

    clock.advance(5.0)
    assert cache.get("sess-a") is not None
    clock.advance(4.0)
    assert cache.get("sess-a") is None


def test_a_ttl_of_zero_turns_the_cache_off(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-before", "user-a")

    cache.configure_ttl(0.0)
    _put(cache, "sess-after", "user-a")

    # Nothing was kept back for later: with the cache on again, neither is
    # there. (Asking while it is off would throw the entries away and prove
    # nothing about what ``put`` stored.)
    cache.configure_ttl(8.0)
    assert cache.get("sess-before") is None
    assert cache.get("sess-after") is None


def test_turning_the_cache_off_forgets_what_it_held(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(8.0)
    _put(cache, "sess-a", "user-a")

    cache.configure_ttl(0.0)
    cache.configure_ttl(8.0)

    assert cache.get("sess-a") is None


def test_configured_ttl_is_capped_at_sixty_seconds(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    cache.configure_ttl(3_600.0)
    _put(cache, "sess-a", "user-a")

    clock.advance(60.0)
    assert cache.get("sess-a") is not None
    clock.advance(1.0)
    assert cache.get("sess-a") is None


def test_putting_a_session_again_replaces_its_entry(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    _put(cache, "sess-a", "user-a", role="user")

    _put(cache, "sess-a", "user-a", role="admin")

    entry = cache.get("sess-a")
    assert entry is not None
    assert entry.principal["role"] == "admin"


def test_stored_user_payload_is_a_copy_of_the_callers_dict(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    payload = {"id": "user-a", "role": "user"}
    cache.put(
        "sess-a",
        principal={"id": "user-a"},
        session={"user_id": "user-a"},
        user_payload=payload,
        user_active=True,
        user_id="user-a",
    )

    payload["role"] = "admin"

    entry = cache.get("sess-a")
    assert entry is not None
    assert entry.user_payload["role"] == "user"


# ---------------------------------------------------------------------------
# Environment-derived limits
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "live_at", "gone_at"),
    [
        ("3", 3.0, 3.5),
        ("not-a-number", 8.0, 8.5),
        ("600", 60.0, 60.5),
    ],
    ids=["configured", "unparseable-falls-back-to-default", "capped-at-sixty"],
)
def test_ttl_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
    clock: _Clock,
    raw: str,
    live_at: float,
    gone_at: float,
) -> None:
    monkeypatch.setenv("CONDUCTOR_SESSION_CACHE_TTL_S", raw)
    cache = SessionPrincipalCache()
    _put(cache, "sess-a", "user-a")

    clock.advance(live_at)
    assert cache.get("sess-a") is not None
    clock.advance(gone_at - live_at)
    assert cache.get("sess-a") is None


@pytest.mark.parametrize(
    ("raw", "capacity"),
    [("100", 100), ("not-a-number", 4096), ("1", 64)],
    ids=["configured", "unparseable-falls-back-to-default", "floor-of-sixty-four"],
)
def test_capacity_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock, raw: str, capacity: int
) -> None:
    monkeypatch.setenv("CONDUCTOR_SESSION_CACHE_MAX_ENTRIES", raw)
    cache = SessionPrincipalCache()

    for index in range(capacity):
        _put(cache, f"sess-{index}", f"user-{index}")
    assert cache.get("sess-0") is not None  # full, nothing evicted yet

    _put(cache, "sess-overflow", "user-overflow")

    held = sum(cache.get(f"sess-{index}") is not None for index in range(capacity))
    assert held == capacity - 1
    assert cache.get("sess-overflow") is not None


# ---------------------------------------------------------------------------
# Capacity eviction
# ---------------------------------------------------------------------------


def test_at_capacity_the_least_recently_used_session_is_evicted(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    monkeypatch.setenv("CONDUCTOR_SESSION_CACHE_MAX_ENTRIES", "64")
    cache = SessionPrincipalCache()
    for index in range(64):
        _put(cache, f"sess-{index}", f"user-{index}")

    # Reading the oldest entry makes it the most recently used one.
    assert cache.get("sess-0") is not None
    _put(cache, "sess-new", "user-new")

    assert cache.get("sess-0") is not None
    assert cache.get("sess-1") is None
    assert cache.get("sess-new") is not None


def test_user_eviction_after_one_of_their_sessions_was_pushed_out_for_capacity(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    monkeypatch.setenv("CONDUCTOR_SESSION_CACHE_MAX_ENTRIES", "64")
    cache = SessionPrincipalCache()
    _put(cache, "sess-first", "user-shared")
    for index in range(63):
        _put(cache, f"sess-{index}", f"user-{index}")
    _put(cache, "sess-second", "user-shared")  # pushes out sess-first

    assert cache.get("sess-first") is None
    assert cache.get("sess-second") is not None

    cache.evict_user("user-shared")

    assert cache.get("sess-second") is None
    # Every other user's session is untouched by that user's eviction.
    assert all(cache.get(f"sess-{index}") is not None for index in range(63))


# ---------------------------------------------------------------------------
# Targeted eviction and flush
# ---------------------------------------------------------------------------


def test_evicting_a_session_leaves_the_users_other_sessions(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    _put(cache, "sess-laptop", "user-a")
    _put(cache, "sess-phone", "user-a")

    cache.evict_session("sess-laptop")
    cache.evict_session("")  # nothing to do, and nothing else disturbed

    assert cache.get("sess-laptop") is None
    assert cache.get("sess-phone") is not None


def test_evicting_a_user_drops_every_session_of_theirs_and_no_one_elses(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    _put(cache, "sess-laptop", "user-a")
    _put(cache, "sess-phone", "user-a")
    _put(cache, "sess-b", "user-b")

    cache.evict_user("user-a")
    cache.evict_user("")
    cache.evict_user("user-nobody")

    assert cache.get("sess-laptop") is None
    assert cache.get("sess-phone") is None
    assert cache.get("sess-b") is not None


def test_flush_empties_the_cache_for_every_user(clock: _Clock) -> None:
    cache = SessionPrincipalCache()
    _put(cache, "sess-a", "user-a")
    _put(cache, "sess-b", "user-b")

    cache.flush()

    assert cache.get("sess-a") is None
    assert cache.get("sess-b") is None
    # A flushed user index must not resurrect anything on a later put.
    _put(cache, "sess-a2", "user-a")
    cache.evict_user("user-a")
    assert cache.get("sess-a2") is None


# ---------------------------------------------------------------------------
# Invalidation events
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", ["session.invalidated", "permissions.changed"])
def test_invalidation_event_evicts_only_the_named_users_sessions(
    shared_cache: SessionPrincipalCache, event_type: str
) -> None:
    _put(shared_cache, "sess-a1", "user-a")
    _put(shared_cache, "sess-a2", "user-a")
    _put(shared_cache, "sess-b", "user-b")

    InProcessFanout().publish_nowait(
        UserInvalidationEvent(event_type=event_type, user_id="user-a")  # type: ignore[arg-type]
    )

    assert shared_cache.get("sess-a1") is None
    assert shared_cache.get("sess-a2") is None
    assert shared_cache.get("sess-b") is not None


def test_profile_update_event_keeps_cached_principals(
    shared_cache: SessionPrincipalCache,
) -> None:
    _put(shared_cache, "sess-a", "user-a")

    InProcessFanout().publish_nowait(
        UserInvalidationEvent(event_type="profile.updated", user_id="user-a")
    )

    assert shared_cache.get("sess-a") is not None


async def test_invalidation_published_on_one_pod_evicts_on_another(
    shared_cache: SessionPrincipalCache,
) -> None:
    """A revocation announced over the shared channel reaches a pod that only listens."""

    class _ListenConn:
        def __init__(self, bus: list[Any]) -> None:
            self._bus = bus

        async def add_listener(self, channel: str, callback: Any) -> None:
            self._bus.append((self, channel, callback))

        async def remove_listener(self, channel: str, callback: Any) -> None:
            self._bus.remove((self, channel, callback))

        async def execute(self, sql: str, *args: Any) -> str:
            if sql.startswith("SELECT pg_notify"):
                for conn, channel, callback in list(self._bus):
                    if channel == args[0]:
                        callback(conn, 1, channel, args[1])
            return "OK"

        async def close(self) -> None:
            return None

    bus: list[Any] = []

    async def _connect(_dsn: str) -> _ListenConn:
        return _ListenConn(bus)

    publishing_pod = PostgresListenNotifyFanout(connect_fn=_connect, channel="hive_cache_events")
    listening_pod = PostgresListenNotifyFanout(connect_fn=_connect, channel="hive_cache_events")
    await publishing_pod.start()
    await listening_pod.start()
    try:
        _put(shared_cache, "sess-a", "user-a")
        _put(shared_cache, "sess-b", "user-b")

        await publishing_pod.publish(
            UserInvalidationEvent(event_type="session.invalidated", user_id="user-a")
        )

        assert shared_cache.get("sess-a") is None
        assert shared_cache.get("sess-b") is not None
    finally:
        await publishing_pod.stop()
        await listening_pod.stop()


# ---------------------------------------------------------------------------
# LISTEN reconnect
# ---------------------------------------------------------------------------


@pytest.fixture
def _isolated_reconnect_observers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wiring registers a process-wide observer; keep it out of other tests."""
    monkeypatch.setattr(event_fanout, "_listen_reconnect_observers", [])


class _TerminatingConn:
    """A LISTEN connection whose loss the test can announce."""

    def __init__(self) -> None:
        self.termination_listeners: list[Any] = []

    async def add_listener(self, channel: str, callback: Any) -> None:
        return None

    async def remove_listener(self, channel: str, callback: Any) -> None:
        return None

    def add_termination_listener(self, callback: Any) -> None:
        self.termination_listeners.append(callback)

    async def execute(self, sql: str, *args: Any) -> str:
        return "OK"

    async def close(self) -> None:
        return None


@pytest.mark.usefixtures("_isolated_reconnect_observers")
async def test_listen_reconnect_flushes_the_cache_once_wired(
    shared_cache: SessionPrincipalCache,
) -> None:
    """Invalidations sent while the LISTEN connection was down were never seen."""

    connections: list[_TerminatingConn] = []

    async def _connect(_dsn: str) -> _TerminatingConn:
        conn = _TerminatingConn()
        connections.append(conn)
        return conn

    wire_session_principal_cache()
    fanout = PostgresListenNotifyFanout(connect_fn=_connect, reconnect_delay_seconds=0.05)
    await fanout.start()
    try:
        _put(shared_cache, "sess-a", "user-a")
        _put(shared_cache, "sess-b", "user-b")

        first = connections[0]
        for callback in first.termination_listeners:
            callback(first)
        for _ in range(100):
            if len(connections) == 2:
                break
            await asyncio.sleep(0.02)

        assert len(connections) == 2, "the fanout should have opened a replacement connection"
        assert shared_cache.get("sess-a") is None
        assert shared_cache.get("sess-b") is None
    finally:
        await fanout.stop()
