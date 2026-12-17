"""Two-pod concurrency integration tests for hive-conductor multi-pod scaling.

Two test layers live in this module:

1. Always-run in-process two-pod behavioral tests using a shared relational +
   LISTEN/NOTIFY fake PostgreSQL hub backing two independent instances of
   ``PostgresConductorBackend``, ``ModelStore``/``JsonStore`` (with
   ``bypass_local_cache=True``), ``PostgresRateLimiter``, and
   ``PostgresListenNotifyFanout``.
2. Live PostgreSQL two-pod integration tests that automatically run whenever
   PostgreSQL is reachable via ``MAISTRO_TEST_PG_DSN``, ``DATABASE_URL``, or
   the local compose default ``postgresql://maistro:maistro@127.0.0.1:5433/maistro``,
   exercising real ``asyncpg`` pools, migrated ``069`` tables, atomic
   ``ON CONFLICT`` constraints, and real ``LISTEN``/``NOTIFY`` across two pods
   (skipping cleanly with a clear reason if PostgreSQL is unreachable).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import asyncpg
import pytest
from models.schemas import HiveAccount
from routes.events_stream import format_sse_event
from services.conductor_persistence import PostgresConductorBackend, session_token_hash
from services.event_fanout import PostgresListenNotifyFanout, UserInvalidationEvent
from services.model_store import JsonStore, ModelStore
from services.profile_store import PersistedProfileRecordStore, ProfileRecord
from services.username_registry import UsernameRegistry, UsernameTakenError

from maistro.security.rate_limiter import PostgresRateLimiter

pytestmark = [pytest.mark.contract("behavioral")]

# Capture DATABASE_URL at import time because backend/tests/conftest.py's
# autouse `_no_inherited_database` fixture strips DATABASE_URL per test.
_INITIAL_DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
_DEFAULT_LOCAL_PG_DSN = "postgresql://maistro:maistro@127.0.0.1:5433/maistro"
_MIGRATION_069_TABLES = frozenset(
    {
        "conductor_users",
        "conductor_sessions",
        "conductor_profiles",
        "conductor_kv_records",
        "conductor_rate_limit_windows",
    }
)


# ---------------------------------------------------------------------------
# Shared In-Process Two-Pod PostgreSQL + LISTEN/NOTIFY Hub (Layer A)
# ---------------------------------------------------------------------------


class _FakePgTransaction:
    def __init__(self, hub: _FakePgClusterHub) -> None:
        self._hub = hub
        self._snapshot: dict[str, Any] = {}

    async def __aenter__(self) -> _FakePgTransaction:
        with self._hub.lock:
            self._snapshot = copy.deepcopy(self._hub.tables)
        return self

    async def __aexit__(self, exc_type: Any, _exc: Any, _tb: Any) -> None:
        if exc_type is not None:
            with self._hub.lock:
                self._hub.tables = self._snapshot


class _FakePgClusterHub:
    """Thread-safe shared fake PostgreSQL cluster + LISTEN/NOTIFY broker."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.tables: dict[str, dict[Any, dict[str, Any]]] = {
            "conductor_users": {},
            "conductor_sessions": {},
            "conductor_profiles": {},
            "conductor_settings": {},
            "conductor_registration_policy": {},
            "conductor_kv_records": {},
            "conductor_rate_limit_windows": {},
        }
        self.channel_listeners: dict[str, list[tuple[_FakePgListenerConn, Any]]] = {}
        self.sql_log: list[str] = []

    def register_listener(self, channel: str, conn: _FakePgListenerConn, callback: Any) -> None:
        with self.lock:
            self.channel_listeners.setdefault(channel, []).append((conn, callback))

    def unregister_listener(self, channel: str, conn: _FakePgListenerConn, callback: Any) -> None:
        with self.lock:
            entries = self.channel_listeners.get(channel, [])
            self.channel_listeners[channel] = [pair for pair in entries if pair != (conn, callback)]

    def broadcast_notify(self, channel: str, payload: str) -> None:
        with self.lock:
            targets = list(self.channel_listeners.get(channel, ()))
        for conn, cb in targets:
            if not conn.closed:
                cb(conn, 4242, channel, payload)


class _FakePgListenerConn:
    """Dedicated fake asyncpg LISTEN connection attached to a shared hub."""

    def __init__(self, hub: _FakePgClusterHub) -> None:
        self._hub = hub
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.closed = False
        self._termination_listeners: list[Any] = []

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed.append((sql, args))
        if sql.strip().lower().startswith("select pg_notify") and len(args) == 2:
            self._hub.broadcast_notify(str(args[0]), str(args[1]))
            return "SELECT 1"
        return "OK"

    async def add_listener(self, channel: str, callback: Any) -> None:
        self._hub.register_listener(channel, self, callback)

    async def remove_listener(self, channel: str, callback: Any) -> None:
        self._hub.unregister_listener(channel, self, callback)

    def add_termination_listener(self, callback: Any) -> None:
        self._termination_listeners.append(callback)

    async def close(self) -> None:
        self.closed = True


class _FakePgConnection:
    """Pooled fake asyncpg connection supporting CRUD, atomic claims, RL, and pg_notify."""

    def __init__(self, hub: _FakePgClusterHub) -> None:
        self._hub = hub

    def transaction(self) -> _FakePgTransaction:
        return _FakePgTransaction(self._hub)

    def _exec_insert(self, stripped: str, args: tuple[Any, ...]) -> str:
        with self._hub.lock:
            if stripped.startswith("INSERT INTO conductor_users"):
                uid, username, payload_str, created_at = args
                for other_id, other_row in self._hub.tables["conductor_users"].items():
                    if other_id != uid and other_row["username"].lower() == str(username).lower():
                        raise RuntimeError("duplicate key value violates unique constraint")
                self._hub.tables["conductor_users"][uid] = {
                    "id": uid,
                    "username": str(username),
                    "payload": json.loads(payload_str),
                    "created_at": created_at,
                }
                return "INSERT 0 1"
            if stripped.startswith("INSERT INTO conductor_sessions"):
                token_hash, user_id, payload_str, last_act, expires_at = args
                self._hub.tables["conductor_sessions"][token_hash] = {
                    "token_hash": token_hash,
                    "user_id": user_id,
                    "payload": json.loads(payload_str),
                    "last_activity_at": float(last_act),
                    "expires_at": float(expires_at),
                }
                return "INSERT 0 1"
            if stripped.startswith("INSERT INTO conductor_profiles"):
                self._hub.tables["conductor_profiles"][args[0]] = {
                    "user_id": args[0],
                    "payload": json.loads(args[1]),
                }
                return "INSERT 0 1"
            if stripped.startswith("INSERT INTO conductor_settings"):
                self._hub.tables["conductor_settings"][args[0]] = {
                    "key": args[0],
                    "payload": json.loads(args[1]),
                }
                return "INSERT 0 1"
            if stripped.startswith("INSERT INTO conductor_registration_policy"):
                self._hub.tables["conductor_registration_policy"][args[0]] = {
                    "key": args[0],
                    "payload": json.loads(args[1]),
                }
                return "INSERT 0 1"
            if stripped.startswith("INSERT INTO conductor_kv_records"):
                self._hub.tables["conductor_kv_records"][(args[0], args[1])] = {
                    "namespace": args[0],
                    "record_key": args[1],
                    "payload": json.loads(args[2]),
                }
                return "INSERT 0 1"
        raise AssertionError(f"Unhandled insert SQL: {stripped}")

    def _exec_delete(self, stripped: str, args: tuple[Any, ...]) -> str:
        simple_deletes: dict[str, tuple[str, Callable[[tuple[Any, ...]], Any]]] = {
            "DELETE FROM conductor_users WHERE id = $1": ("conductor_users", lambda a: a[0]),
            "DELETE FROM conductor_sessions WHERE token_hash = $1": (
                "conductor_sessions",
                lambda a: a[0],
            ),
            "DELETE FROM conductor_profiles WHERE user_id = $1": (
                "conductor_profiles",
                lambda a: a[0],
            ),
            "DELETE FROM conductor_settings WHERE key = $1": (
                "conductor_settings",
                lambda a: a[0],
            ),
            "DELETE FROM conductor_registration_policy WHERE key = $1": (
                "conductor_registration_policy",
                lambda a: a[0],
            ),
            "DELETE FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2": (
                "conductor_kv_records",
                lambda a: (a[0], a[1]),
            ),
        }
        with self._hub.lock:
            if stripped in simple_deletes:
                table_name, key_fn = simple_deletes[stripped]
                self._hub.tables[table_name].pop(key_fn(args), None)
                return "DELETE 1"
            if stripped.startswith(
                "DELETE FROM conductor_rate_limit_windows WHERE expires_at <= $1"
            ):
                cutoff = float(args[0])
                expired = [
                    k
                    for k, v in self._hub.tables["conductor_rate_limit_windows"].items()
                    if v["expires_at"] <= cutoff
                ]
                for k in expired:
                    del self._hub.tables["conductor_rate_limit_windows"][k]
                return f"DELETE {len(expired)}"
            if stripped.startswith(
                "DELETE FROM conductor_rate_limit_windows WHERE bucket_key = $1"
            ):
                matched = [
                    k for k in self._hub.tables["conductor_rate_limit_windows"] if k[0] == args[0]
                ]
                for k in matched:
                    del self._hub.tables["conductor_rate_limit_windows"][k]
                return f"DELETE {len(matched)}"
            if stripped == "DELETE FROM conductor_rate_limit_windows":
                count = len(self._hub.tables["conductor_rate_limit_windows"])
                self._hub.tables["conductor_rate_limit_windows"].clear()
                return f"DELETE {count}"
        raise AssertionError(f"Unhandled delete SQL: {stripped}")

    async def execute(self, sql: str, *args: Any) -> str:
        with self._hub.lock:
            self._hub.sql_log.append(sql)
        stripped = " ".join(sql.split())
        if stripped.startswith(
            ("CREATE TABLE IF NOT EXISTS", "CREATE UNIQUE INDEX", "CREATE INDEX")
        ):
            return "OK"
        if stripped.lower().startswith("select pg_notify") and len(args) == 2:
            self._hub.broadcast_notify(str(args[0]), str(args[1]))
            return "SELECT 1"
        if stripped.startswith("INSERT INTO"):
            return self._exec_insert(stripped, args)
        if stripped.startswith("DELETE FROM"):
            return self._exec_delete(stripped, args)
        raise AssertionError(f"Unhandled execute SQL: {stripped}")

    def _insert_if_absent(self, stripped: str, args: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._hub.lock:
            if stripped.startswith("INSERT INTO conductor_users"):
                uid, username, payload_str, created_at = args
                if uid in self._hub.tables["conductor_users"] or any(
                    r["username"].lower() == str(username).lower()
                    for r in self._hub.tables["conductor_users"].values()
                ):
                    return None
                self._hub.tables["conductor_users"][uid] = {
                    "id": uid,
                    "username": str(username),
                    "payload": json.loads(payload_str),
                    "created_at": created_at,
                }
                return {"id": uid}
            if stripped.startswith("INSERT INTO conductor_sessions"):
                token_hash, user_id, payload_str, last_act, expires_at = args
                if token_hash in self._hub.tables["conductor_sessions"]:
                    return None
                self._hub.tables["conductor_sessions"][token_hash] = {
                    "token_hash": token_hash,
                    "user_id": user_id,
                    "payload": json.loads(payload_str),
                    "last_activity_at": float(last_act),
                    "expires_at": float(expires_at),
                }
                return {"token_hash": token_hash}
            if stripped.startswith("INSERT INTO conductor_kv_records"):
                pk = (args[0], args[1])
                if pk in self._hub.tables["conductor_kv_records"]:
                    return None
                self._hub.tables["conductor_kv_records"][pk] = {
                    "namespace": args[0],
                    "record_key": args[1],
                    "payload": json.loads(args[2]),
                }
                return {"record_key": args[1]}
            single_key_tables = {
                "INSERT INTO conductor_profiles": ("conductor_profiles", "user_id"),
                "INSERT INTO conductor_settings": ("conductor_settings", "key"),
                "INSERT INTO conductor_registration_policy": (
                    "conductor_registration_policy",
                    "key",
                ),
            }
            for prefix, (table_name, key_col) in single_key_tables.items():
                if stripped.startswith(prefix):
                    if args[0] in self._hub.tables[table_name]:
                        return None
                    self._hub.tables[table_name][args[0]] = {
                        key_col: args[0],
                        "payload": json.loads(args[1]),
                    }
                    return {key_col: args[0]}
        raise AssertionError(f"Unhandled insert-if-absent SQL: {stripped}")

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        with self._hub.lock:
            self._hub.sql_log.append(sql)
        stripped = " ".join(sql.split())
        if "ON CONFLICT" in stripped and "DO NOTHING RETURNING" in stripped:
            return self._insert_if_absent(stripped, args)
        with self._hub.lock:
            if stripped == "SELECT id FROM conductor_users WHERE LOWER(username) = LOWER($1)":
                target = str(args[0]).lower()
                for row in self._hub.tables["conductor_users"].values():
                    if row["username"].lower() == target:
                        return {"id": row["id"]}
                return None
            selects: dict[str, tuple[str, Callable[[tuple[Any, ...]], Any]]] = {
                "SELECT payload FROM conductor_users WHERE id = $1": (
                    "conductor_users",
                    lambda a: a[0],
                ),
                "SELECT payload FROM conductor_sessions WHERE token_hash = $1": (
                    "conductor_sessions",
                    lambda a: a[0],
                ),
                "SELECT payload FROM conductor_profiles WHERE user_id = $1": (
                    "conductor_profiles",
                    lambda a: a[0],
                ),
                "SELECT payload FROM conductor_settings WHERE key = $1": (
                    "conductor_settings",
                    lambda a: a[0],
                ),
                "SELECT payload FROM conductor_registration_policy WHERE key = $1": (
                    "conductor_registration_policy",
                    lambda a: a[0],
                ),
                "SELECT payload FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2": (
                    "conductor_kv_records",
                    lambda a: (a[0], a[1]),
                ),
            }
            if stripped in selects:
                table_name, key_fn = selects[stripped]
                row = self._hub.tables[table_name].get(key_fn(args))
                return {"payload": copy.deepcopy(row["payload"])} if row else None
        raise AssertionError(f"Unhandled fetchrow SQL: {stripped}")

    async def fetchval(self, sql: str, *args: Any) -> Any:
        with self._hub.lock:
            self._hub.sql_log.append(sql)
        stripped = " ".join(sql.split())
        with self._hub.lock:
            if stripped.startswith("INSERT INTO conductor_rate_limit_windows"):
                bucket_key, window_start, expires_at = (
                    str(args[0]),
                    float(args[1]),
                    float(args[2]),
                )
                pk = (bucket_key, window_start)
                existing = self._hub.tables["conductor_rate_limit_windows"].get(pk)
                if existing is not None:
                    existing["count"] += 1
                    existing["expires_at"] = max(existing["expires_at"], expires_at)
                    return existing["count"]
                self._hub.tables["conductor_rate_limit_windows"][pk] = {
                    "count": 1,
                    "expires_at": expires_at,
                }
                return 1
            exists_queries: dict[str, tuple[str, Callable[[tuple[Any, ...]], Any]]] = {
                "SELECT 1 FROM conductor_users WHERE id = $1": ("conductor_users", lambda a: a[0]),
                "SELECT 1 FROM conductor_sessions WHERE token_hash = $1": (
                    "conductor_sessions",
                    lambda a: a[0],
                ),
                "SELECT 1 FROM conductor_profiles WHERE user_id = $1": (
                    "conductor_profiles",
                    lambda a: a[0],
                ),
                "SELECT 1 FROM conductor_settings WHERE key = $1": (
                    "conductor_settings",
                    lambda a: a[0],
                ),
                "SELECT 1 FROM conductor_registration_policy WHERE key = $1": (
                    "conductor_registration_policy",
                    lambda a: a[0],
                ),
                "SELECT 1 FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2": (
                    "conductor_kv_records",
                    lambda a: (a[0], a[1]),
                ),
            }
            if stripped in exists_queries:
                table_name, key_fn = exists_queries[stripped]
                return 1 if key_fn(args) in self._hub.tables[table_name] else None
        raise AssertionError(f"Unhandled fetchval SQL: {stripped}")

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        with self._hub.lock:
            self._hub.sql_log.append(sql)
        stripped = " ".join(sql.split())
        with self._hub.lock:
            simple_fetches = {
                "SELECT id AS k, payload FROM conductor_users": "conductor_users",
                "SELECT token_hash AS k, payload FROM conductor_sessions": "conductor_sessions",
                "SELECT user_id AS k, payload FROM conductor_profiles": "conductor_profiles",
                "SELECT key AS k, payload FROM conductor_settings": "conductor_settings",
                "SELECT key AS k, payload FROM conductor_registration_policy": (
                    "conductor_registration_policy"
                ),
            }
            if stripped in simple_fetches:
                table_name = simple_fetches[stripped]
                return [
                    {"k": k, "payload": copy.deepcopy(v["payload"])}
                    for k, v in self._hub.tables[table_name].items()
                ]
            if (
                stripped
                == "SELECT record_key AS k, payload FROM conductor_kv_records WHERE namespace = $1"
            ):
                ns = args[0]
                return [
                    {"k": rk, "payload": copy.deepcopy(v["payload"])}
                    for (row_ns, rk), v in self._hub.tables["conductor_kv_records"].items()
                    if row_ns == ns
                ]
        raise AssertionError(f"Unhandled fetch SQL: {stripped}")


class _FakePgPool:
    def __init__(self, hub: _FakePgClusterHub) -> None:
        self._hub = hub

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[_FakePgConnection]:
        yield _FakePgConnection(self._hub)


def _make_user(user_id: str, username: str) -> HiveAccount:
    return HiveAccount(
        id=user_id,
        username=username,
        password_hash="argon2id-test-hash",
        role="user",
        is_active=True,
        permissions=[],
        created_at=datetime.now(UTC),
    )


def _make_session_doc(user_id: str, username: str) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    return {
        "user_id": user_id,
        "username": username,
        "role": "user",
        "permissions": [],
        "elevated_grants": {},
        "created_at": now,
        "last_activity_at": now,
    }


# ---------------------------------------------------------------------------
# Layer A: Always-Run Two-Pod Behavioral Integration Tests
# ---------------------------------------------------------------------------


class TestTwoPodInProcessConcurrency:
    @pytest.mark.asyncio
    async def test_pod_a_creates_user_and_session_visible_immediately_on_pod_b(self) -> None:
        hub = _FakePgClusterHub()
        loop = asyncio.get_running_loop()

        pod_a = PostgresConductorBackend(pool=_FakePgPool(hub))
        pod_b = PostgresConductorBackend(pool=_FakePgPool(hub))
        await pod_a.initialize()
        await pod_b.initialize()

        sync_a = pod_a.as_sync_store(loop=loop)
        sync_b = pod_b.as_sync_store(loop=loop)
        assert sync_a.bypass_local_cache is True
        assert sync_b.bypass_local_cache is True

        users_a = ModelStore("users", HiveAccount, persisted=sync_a, unique_fields=("username",))
        users_b = ModelStore("users", HiveAccount, persisted=sync_b, unique_fields=("username",))
        claims_a = JsonStore("username_claims", persisted=sync_a)
        claims_b = JsonStore("username_claims", persisted=sync_b)
        sessions_a = JsonStore("sessions", persisted=sync_a)
        sessions_b = JsonStore("sessions", persisted=sync_b)

        await asyncio.to_thread(users_a.initialize)
        await asyncio.to_thread(users_b.initialize)
        await asyncio.to_thread(sessions_a.initialize)
        await asyncio.to_thread(sessions_b.initialize)

        reg_a = UsernameRegistry(users_a, claims_a)
        reg_b = UsernameRegistry(users_b, claims_b)

        alice = _make_user("u-mp-alice", "MpAlice")
        await asyncio.to_thread(reg_a.create_users, [alice])

        # Pod B immediately resolves Alice with zero local cache warm-up.
        resolved_b = await asyncio.to_thread(reg_b.resolve, "mpalice")
        assert resolved_b is not None
        assert resolved_b.id == "u-mp-alice"
        assert users_a._data == {}
        assert users_b._data == {}

        # Session created on Pod A is hashed in DB and visible immediately on Pod B.
        raw_token = "cookie-token-mp-001"
        session_doc = _make_session_doc("u-mp-alice", "MpAlice")
        await asyncio.to_thread(sessions_a.__setitem__, raw_token, session_doc)

        assert raw_token not in hub.tables["conductor_sessions"]
        assert session_token_hash(raw_token) in hub.tables["conductor_sessions"]
        loaded_b = await asyncio.to_thread(sessions_b.get, raw_token)
        assert loaded_b is not None
        assert loaded_b["user_id"] == "u-mp-alice"
        assert sessions_a._data == {}
        assert sessions_b._data == {}

        # Logout / revocation on Pod B immediately invalidates Pod A's view.
        await asyncio.to_thread(sessions_b.pop, raw_token)
        assert await asyncio.to_thread(sessions_a.get, raw_token) is None

    @pytest.mark.asyncio
    async def test_concurrent_username_claim_and_put_if_absent_across_two_pods(self) -> None:
        hub = _FakePgClusterHub()
        loop = asyncio.get_running_loop()

        pod_a = PostgresConductorBackend(pool=_FakePgPool(hub))
        pod_b = PostgresConductorBackend(pool=_FakePgPool(hub))
        await pod_a.initialize()
        await pod_b.initialize()

        sync_a = pod_a.as_sync_store(loop=loop)
        sync_b = pod_b.as_sync_store(loop=loop)

        users_a = ModelStore("users", HiveAccount, persisted=sync_a, unique_fields=("username",))
        users_b = ModelStore("users", HiveAccount, persisted=sync_b, unique_fields=("username",))
        claims_a = JsonStore("username_claims", persisted=sync_a)
        claims_b = JsonStore("username_claims", persisted=sync_b)
        invites_a = JsonStore("registration_invitations", persisted=sync_a)
        invites_b = JsonStore("registration_invitations", persisted=sync_b)

        reg_a = UsernameRegistry(users_a, claims_a)
        reg_b = UsernameRegistry(users_b, claims_b)

        # 1. Race atomic username claims across Pod A and Pod B (case-insensitive).
        rivals = [
            (reg_a, _make_user("u-race-a1", "ContestedName")),
            (reg_b, _make_user("u-race-b1", "contestedname")),
            (reg_a, _make_user("u-race-a2", "CONTESTEDNAME")),
            (reg_b, _make_user("u-race-b2", "Contestedname")),
        ]

        def _try_register(reg: UsernameRegistry, user: HiveAccount) -> str | None:
            try:
                reg.create_users([user])
                return user.id
            except UsernameTakenError:
                return None

        outcomes = await asyncio.gather(
            *(asyncio.to_thread(_try_register, reg, usr) for reg, usr in rivals)
        )
        winners = [uid for uid in outcomes if uid is not None]
        assert len(winners) == 1
        winner_id = winners[0]
        assert len(hub.tables["conductor_users"]) == 1

        resolved_a = await asyncio.to_thread(reg_a.resolve, "contestedname")
        resolved_b = await asyncio.to_thread(reg_b.resolve, "CONTESTEDNAME")
        assert resolved_a is not None and resolved_a.id == winner_id
        assert resolved_b is not None and resolved_b.id == winner_id

        # 2. Race JsonStore.put_if_absent across Pod A and Pod B for one-time token.
        invite_results = await asyncio.gather(
            *(
                asyncio.to_thread(
                    (invites_a if idx % 2 == 0 else invites_b).put_if_absent,
                    "inv:single-use-1",
                    {"redeemed_by": f"pod-{idx % 2}-worker-{idx}"},
                )
                for idx in range(8)
            )
        )
        assert sum(1 for won in invite_results if won) == 1
        val_a = await asyncio.to_thread(invites_a.get, "inv:single-use-1")
        val_b = await asyncio.to_thread(invites_b.get, "inv:single-use-1")
        assert val_a is not None and val_a == val_b

    @pytest.mark.asyncio
    async def test_pod_a_profile_mutation_delivers_sse_on_pod_b_strictly_to_owner(self) -> None:
        hub = _FakePgClusterHub()
        loop = asyncio.get_running_loop()

        pool_a = _FakePgPool(hub)
        pool_b = _FakePgPool(hub)
        pod_a = PostgresConductorBackend(pool=pool_a)
        pod_b = PostgresConductorBackend(pool=pool_b)
        await pod_a.initialize()
        await pod_b.initialize()

        profile_a = PersistedProfileRecordStore(pod_a.as_sync_store(loop=loop))
        profile_b = PersistedProfileRecordStore(pod_b.as_sync_store(loop=loop))

        async def _connect(_dsn: str) -> _FakePgListenerConn:
            return _FakePgListenerConn(hub)

        fanout_a = PostgresListenNotifyFanout(
            database_url="postgresql://maistro:maistro@127.0.0.1:5433/maistro",
            pool=pool_a,
            channel="hive_mp_fake_events",
            connect_fn=_connect,
        )
        fanout_b = PostgresListenNotifyFanout(
            database_url="postgresql://maistro:maistro@127.0.0.1:5433/maistro",
            pool=pool_b,
            channel="hive_mp_fake_events",
            connect_fn=_connect,
        )
        await fanout_a.start()
        await fanout_b.start()
        try:
            async with (
                fanout_b.subscribe("user-alice") as q_alice_b,
                fanout_b.subscribe("user-bob") as q_bob_b,
            ):
                # Pod A persists Alice's updated profile and notifies over Postgres.
                record = ProfileRecord(
                    user_id="user-alice",
                    revision=3,
                    preferences={"density": "compact", "theme": "ink"},
                )
                await asyncio.to_thread(profile_a.write, "user-alice", record.model_dump_json())
                await fanout_a.publish(
                    UserInvalidationEvent(
                        event_type="profile.updated",
                        user_id="user-alice",
                        version="3",
                        detail={"op": "put"},
                    )
                )

                # Pod B's SSE subscriber for Alice receives the event immediately.
                ev = await asyncio.wait_for(q_alice_b.get(), timeout=1.0)
                assert ev.event_type == "profile.updated"
                assert ev.user_id == "user-alice"
                assert ev.version == "3"
                assert ev.detail == {"op": "put"}
                sse_frame = format_sse_event(ev)
                assert sse_frame.startswith("event: profile.updated\ndata: ")

                # Pod B reads the durable profile directly from Postgres (zero stale cache).
                raw_b = await asyncio.to_thread(profile_b.read, "user-alice")
                assert raw_b is not None
                loaded_b = ProfileRecord.model_validate_json(raw_b)
                assert loaded_b.revision == 3
                assert loaded_b.preferences == {"density": "compact", "theme": "ink"}

                # Pod B's subscriber for Bob MUST NOT receive Alice's event.
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(q_bob_b.get(), timeout=0.15)
        finally:
            await fanout_a.stop()
            await fanout_b.stop()

    @pytest.mark.asyncio
    async def test_two_pods_share_postgres_rate_limit_budget_and_trip_at_exact_limit(
        self,
    ) -> None:
        hub = _FakePgClusterHub()
        now = [1_750_000_005.0]
        limiter_a = PostgresRateLimiter(_FakePgPool(hub), clock=lambda: now[0])
        limiter_b = PostgresRateLimiter(_FakePgPool(hub), clock=lambda: now[0])

        limit = 5
        shared_key = "ip:198.51.100.77:login"

        # 8 combined requests split evenly across Pod A and Pod B -> exact 5 allowed, 3 denied.
        decisions = await asyncio.gather(
            *(
                (limiter_a if idx % 2 == 0 else limiter_b).check_and_increment(
                    shared_key,
                    limit=limit,
                    window_seconds=60.0,
                )
                for idx in range(8)
            )
        )
        allowed = [d for d in decisions if d.allowed]
        denied = [d for d in decisions if not d.allowed]
        assert len(allowed) == limit
        assert len(denied) == 3
        assert all(d.remaining == 0 and d.retry_after_seconds > 0.0 for d in denied)

        # Unrelated key on Pod B is unaffected by the exhausted bucket.
        other = await limiter_b.check_and_increment(
            "ip:198.51.100.88:login", limit=limit, window_seconds=60.0
        )
        assert other.allowed is True
        assert other.remaining == limit - 1

        # Advancing into the next window restores the shared budget across both pods.
        now[0] += 60.0
        next_win = await limiter_a.check_and_increment(shared_key, limit=limit, window_seconds=60.0)
        assert next_win.allowed is True
        assert next_win.remaining == limit - 1


# ---------------------------------------------------------------------------
# Layer B: Live PostgreSQL Two-Pod Integration Tests (auto-skip if unreachable)
# ---------------------------------------------------------------------------


def _candidate_pg_dsns() -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in (
        os.getenv("MAISTRO_TEST_PG_DSN", "").strip(),
        os.getenv("DATABASE_URL", "").strip(),
        _INITIAL_DATABASE_URL,
        _DEFAULT_LOCAL_PG_DSN,
    ):
        if raw and raw not in seen:
            seen.add(raw)
            ordered.append(raw)
    return ordered


async def _resolve_live_pg_dsn() -> str:
    errors: list[str] = []
    for dsn in _candidate_pg_dsns():
        try:
            conn = await asyncpg.connect(dsn, timeout=2.0)
        except Exception as exc:
            target = dsn.split("@")[-1]
            errors.append(f"{target}: {type(exc).__name__}")
            continue
        try:
            rows = await conn.fetch(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = ANY($1::text[])",
                list(_MIGRATION_069_TABLES),
            )
            found = {str(r["table_name"]) for r in rows}
            missing = sorted(_MIGRATION_069_TABLES - found)
            if missing:
                target = dsn.split("@")[-1]
                errors.append(f"{target}: migration 069 tables missing ({', '.join(missing)})")
                continue
            return dsn
        finally:
            await conn.close()
    pytest.skip(
        "Live PostgreSQL with migration 069 tables unavailable ("
        + "; ".join(errors or ["no candidate DSN"])
        + "). Set MAISTRO_TEST_PG_DSN or run `alembic upgrade head` against local Postgres."
    )


class TestTwoPodLivePostgresIntegration:
    @pytest.mark.asyncio
    async def test_live_postgres_two_pod_state_claims_listen_notify_and_rate_limit(self) -> None:
        dsn = await _resolve_live_pg_dsn()
        run_id = uuid.uuid4().hex[:10]
        channel = f"hive_mp_test_{run_id}"
        loop = asyncio.get_running_loop()

        # Two completely independent asyncpg pools simulating two stateless pods.
        pool_a = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
        pool_b = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
        pod_a = PostgresConductorBackend(pool=pool_a)
        pod_b = PostgresConductorBackend(pool=pool_b)
        fanout_a = PostgresListenNotifyFanout(database_url=dsn, pool=pool_a, channel=channel)
        fanout_b = PostgresListenNotifyFanout(database_url=dsn, pool=pool_b, channel=channel)

        user_id_alice = f"mp-{run_id}-alice"
        username_alice = f"MpLiveAlice_{run_id}"
        session_token = f"mp-live-cookie-{run_id}"
        race_username = f"MpLiveRace_{run_id}"
        race_ids = [f"mp-{run_id}-race-{i}" for i in range(4)]
        invite_key = f"inv:mp-{run_id}"
        rl_key = f"mp:{run_id}:shared-rl"

        await fanout_a.start()
        await fanout_b.start()
        try:
            sync_a = pod_a.as_sync_store(loop=loop)
            sync_b = pod_b.as_sync_store(loop=loop)

            users_a = ModelStore(
                "users", HiveAccount, persisted=sync_a, unique_fields=("username",)
            )
            users_b = ModelStore(
                "users", HiveAccount, persisted=sync_b, unique_fields=("username",)
            )
            claims_a = JsonStore("username_claims", persisted=sync_a)
            claims_b = JsonStore("username_claims", persisted=sync_b)
            sessions_a = JsonStore("sessions", persisted=sync_a)
            sessions_b = JsonStore("sessions", persisted=sync_b)
            invites_a = JsonStore("registration_invitations", persisted=sync_a)
            invites_b = JsonStore("registration_invitations", persisted=sync_b)
            profile_a = PersistedProfileRecordStore(sync_a)
            profile_b = PersistedProfileRecordStore(sync_b)

            reg_a = UsernameRegistry(users_a, claims_a)
            reg_b = UsernameRegistry(users_b, claims_b)

            # 1. Cross-pod user + hashed session creation and revocation.
            alice = _make_user(user_id_alice, username_alice)
            await asyncio.to_thread(reg_a.create_users, [alice])
            resolved_b = await asyncio.to_thread(reg_b.resolve, username_alice.lower())
            assert resolved_b is not None
            assert resolved_b.id == user_id_alice
            assert users_a._data == {}
            assert users_b._data == {}

            await asyncio.to_thread(
                sessions_a.__setitem__,
                session_token,
                _make_session_doc(user_id_alice, username_alice),
            )
            sess_b = await asyncio.to_thread(sessions_b.get, session_token)
            assert sess_b is not None and sess_b["user_id"] == user_id_alice

            # Verify raw token is never persisted plaintext in PostgreSQL.
            async with pool_b.acquire() as conn:
                raw_row = await conn.fetchrow(
                    "SELECT token_hash FROM conductor_sessions WHERE token_hash = $1",
                    session_token,
                )
                hashed_row = await conn.fetchrow(
                    "SELECT token_hash FROM conductor_sessions WHERE token_hash = $1",
                    session_token_hash(session_token),
                )
            assert raw_row is None
            assert hashed_row is not None

            await asyncio.to_thread(sessions_b.pop, session_token)
            assert await asyncio.to_thread(sessions_a.get, session_token) is None

            # 2. Concurrent atomic username claim & put_if_absent across real PG connections.
            variants = [
                (reg_a, _make_user(race_ids[0], race_username)),
                (reg_b, _make_user(race_ids[1], race_username.lower())),
                (reg_a, _make_user(race_ids[2], race_username.upper())),
                (reg_b, _make_user(race_ids[3], race_username.swapcase())),
            ]

            def _attempt_claim(reg: UsernameRegistry, usr: HiveAccount) -> str | None:
                try:
                    reg.create_users([usr])
                    return usr.id
                except UsernameTakenError:
                    return None

            claim_results = await asyncio.gather(
                *(asyncio.to_thread(_attempt_claim, r, u) for r, u in variants)
            )
            winners = [uid for uid in claim_results if uid is not None]
            assert len(winners) == 1
            assert (await asyncio.to_thread(reg_b.resolve, race_username.lower())).id == winners[0]

            inv_results = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        (invites_a if i % 2 == 0 else invites_b).put_if_absent,
                        invite_key,
                        {"winner": f"pod-{i % 2}-{i}"},
                    )
                    for i in range(6)
                )
            )
            assert sum(1 for won in inv_results if won) == 1
            assert await asyncio.to_thread(invites_a.get, invite_key) == await asyncio.to_thread(
                invites_b.get, invite_key
            )

            # 3. Real PostgreSQL LISTEN/NOTIFY cross-pod SSE invalidation + user isolation.
            bob_id = f"mp-{run_id}-bob"
            async with (
                fanout_b.subscribe(user_id_alice) as q_alice,
                fanout_b.subscribe(bob_id) as q_bob,
            ):
                prof = ProfileRecord(
                    user_id=user_id_alice,
                    revision=7,
                    preferences={"workspace_default_landing": "home"},
                )
                await asyncio.to_thread(profile_a.write, user_id_alice, prof.model_dump_json())
                await fanout_a.publish(
                    UserInvalidationEvent(
                        event_type="profile.updated",
                        user_id=user_id_alice,
                        version="7",
                        detail={"op": "put"},
                    )
                )

                delivered = await asyncio.wait_for(q_alice.get(), timeout=3.0)
                assert delivered.event_type == "profile.updated"
                assert delivered.user_id == user_id_alice
                assert delivered.version == "7"
                assert delivered.detail == {"op": "put"}

                raw_prof_b = await asyncio.to_thread(profile_b.read, user_id_alice)
                assert raw_prof_b is not None
                assert ProfileRecord.model_validate_json(raw_prof_b).revision == 7

                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(q_bob.get(), timeout=0.25)

            # 4. Real PostgreSQL shared PostgresRateLimiter across two pods.
            limiter_a = PostgresRateLimiter(pool_a)
            limiter_b = PostgresRateLimiter(pool_b)
            rl_limit = 4
            rl_decisions = await asyncio.gather(
                *(
                    (limiter_a if i % 2 == 0 else limiter_b).check_and_increment(
                        rl_key,
                        limit=rl_limit,
                        window_seconds=60.0,
                    )
                    for i in range(7)
                )
            )
            assert sum(1 for d in rl_decisions if d.allowed) == rl_limit
            assert sum(1 for d in rl_decisions if not d.allowed) == 3
        finally:
            await fanout_a.stop()
            await fanout_b.stop()
            # Clean up every row created by this test run across all 069 tables.
            async with pool_a.acquire() as conn:
                await conn.execute(
                    "DELETE FROM conductor_users WHERE id = ANY($1::text[])",
                    [user_id_alice, *race_ids],
                )
                await conn.execute(
                    "DELETE FROM conductor_sessions WHERE token_hash = $1",
                    session_token_hash(session_token),
                )
                await conn.execute(
                    "DELETE FROM conductor_profiles WHERE user_id = $1",
                    user_id_alice,
                )
                await conn.execute(
                    "DELETE FROM conductor_kv_records "
                    "WHERE (namespace = 'username_claims' AND record_key = ANY($1::text[])) "
                    "   OR (namespace = 'registration_invitations' AND record_key = $2)",
                    [
                        f"username:{username_alice.lower()}",
                        f"username:{race_username.lower()}",
                    ],
                    invite_key,
                )
                await conn.execute(
                    "DELETE FROM conductor_rate_limit_windows WHERE bucket_key = $1",
                    rl_key,
                )
            await pool_a.close()
            await pool_b.close()
