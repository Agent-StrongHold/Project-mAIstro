"""Behavioral unit tests for protocol-driven hive-conductor persistence & shared rate limiting.

Covers:
- SqliteConductorBackend laptop/mini-PC parity (real SQLite State file)
- PostgresConductorBackend normalized table routing, explicit SQL projections,
  atomic ON CONFLICT DO NOTHING inserts, atomic username-claim transactions,
  and zero stale process-local cache across two backend instances (2 pods)
- 60-second throttled session last_activity_at writes in routes/auth.py
- Shared RateLimiterBackend wired into hive-conductor auth routes
- Foundation multi-pod PostgreSQL startup wiring & /health ack reporting
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from models.schemas import HiveAccount
from routes import auth as auth_routes
from routes.health import _persistence_status
from services import conductor_persistence as cp_mod
from services import dag_run_store as dag_run_store_mod
from services import foundation as foundation_mod
from services import interaction_invitations, profile_store, registration_policy, settings_store
from services import node_metrics_store as node_metrics_store_mod
from services.conductor_persistence import (
    ConductorStateBackend,
    PostgresConductorBackend,
    SqliteConductorBackend,
    resolve_conductor_database_url,
    session_token_hash,
)
from services.model_store import JsonStore, ModelStore
from services.username_registry import UsernameRegistry, UsernameTakenError

from maistro.security.auth_throttle import AuthThrottle
from maistro.security.rate_limiter import InMemoryRateLimiter, PostgresRateLimiter


class _FakePgTransaction:
    def __init__(self, db: _FakePgDatabase) -> None:
        self._db = db
        self._snapshot: dict[str, Any] = {}

    async def __aenter__(self) -> _FakePgTransaction:
        self._snapshot = copy.deepcopy(self._db.tables)
        return self

    async def __aexit__(self, exc_type: Any, _exc: Any, _tb: Any) -> None:
        if exc_type is not None:
            self._db.tables = self._snapshot


class _FakePgDatabase:
    """In-memory PostgreSQL relational double enforcing normalized table schemas & uniqueness."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[Any, dict[str, Any]]] = {
            "conductor_users": {},
            "conductor_sessions": {},
            "conductor_profiles": {},
            "conductor_settings": {},
            "conductor_registration_policy": {},
            "conductor_kv_records": {},
            "conductor_rate_limit_windows": {},
        }
        self.sql_log: list[str] = []


class _FakePgConnection:
    def __init__(self, db: _FakePgDatabase) -> None:
        self._db = db

    def transaction(self) -> _FakePgTransaction:
        return _FakePgTransaction(self._db)

    def _exec_insert(self, stripped: str, args: tuple[Any, ...]) -> str:
        if stripped.startswith("INSERT INTO conductor_users"):
            uid, username, payload_str, created_at = args
            for other_id, other_row in self._db.tables["conductor_users"].items():
                if other_id != uid and other_row["username"].lower() == str(username).lower():
                    raise RuntimeError("duplicate key value violates unique constraint")
            self._db.tables["conductor_users"][uid] = {
                "id": uid,
                "username": str(username),
                "payload": json.loads(payload_str),
                "created_at": created_at,
            }
            return "INSERT 0 1"
        if stripped.startswith("INSERT INTO conductor_sessions"):
            token_hash, user_id, payload_str, last_act, expires_at = args
            self._db.tables["conductor_sessions"][token_hash] = {
                "token_hash": token_hash,
                "user_id": user_id,
                "payload": json.loads(payload_str),
                "last_activity_at": float(last_act),
                "expires_at": float(expires_at),
            }
            return "INSERT 0 1"
        if stripped.startswith("INSERT INTO conductor_profiles"):
            self._db.tables["conductor_profiles"][args[0]] = {
                "user_id": args[0],
                "payload": json.loads(args[1]),
            }
            return "INSERT 0 1"
        if stripped.startswith("INSERT INTO conductor_settings"):
            self._db.tables["conductor_settings"][args[0]] = {
                "key": args[0],
                "payload": json.loads(args[1]),
            }
            return "INSERT 0 1"
        if stripped.startswith("INSERT INTO conductor_registration_policy"):
            # Simulate PostgreSQL JSONB reordering keys (short keys before long keys)
            # to verify canonical serialization survives JSONB read-back.
            parsed = json.loads(args[1])
            reordered = dict(sorted(parsed.items(), key=lambda kv: (len(kv[0]), kv[0])))
            self._db.tables["conductor_registration_policy"][args[0]] = {
                "key": args[0],
                "payload": json.dumps(reordered),
            }
            return "INSERT 0 1"
        if stripped.startswith("INSERT INTO conductor_kv_records"):
            self._db.tables["conductor_kv_records"][(args[0], args[1])] = {
                "namespace": args[0],
                "record_key": args[1],
                "payload": json.loads(args[2]),
            }
            return "INSERT 0 1"
        raise AssertionError(f"Unhandled insert SQL: {stripped}")

    def _prune_by_expiry(self, table_name: str, cutoff: float) -> str:
        expired = [k for k, v in self._db.tables[table_name].items() if v["expires_at"] <= cutoff]
        for k in expired:
            del self._db.tables[table_name][k]
        return f"DELETE {len(expired)}"

    def _exec_delete(self, stripped: str, args: tuple[Any, ...]) -> str:
        simple_deletes = {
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
        if stripped in simple_deletes:
            table_name, key_fn = simple_deletes[stripped]
            self._db.tables[table_name].pop(key_fn(args), None)
            return "DELETE 1"
        if stripped.startswith("DELETE FROM conductor_sessions WHERE expires_at <= $1"):
            return self._prune_by_expiry("conductor_sessions", float(args[0]))
        if stripped.startswith("DELETE FROM conductor_rate_limit_windows WHERE expires_at <= $1"):
            return self._prune_by_expiry("conductor_rate_limit_windows", float(args[0]))
        if stripped.startswith("DELETE FROM conductor_rate_limit_windows WHERE bucket_key = $1"):
            matched = [
                k for k in self._db.tables["conductor_rate_limit_windows"] if k[0] == args[0]
            ]
            for k in matched:
                del self._db.tables["conductor_rate_limit_windows"][k]
            return f"DELETE {len(matched)}"
        if stripped == "DELETE FROM conductor_rate_limit_windows":
            n = len(self._db.tables["conductor_rate_limit_windows"])
            self._db.tables["conductor_rate_limit_windows"].clear()
            return f"DELETE {n}"
        raise AssertionError(f"Unhandled delete SQL: {stripped}")

    async def execute(self, sql: str, *args: Any) -> str:
        self._db.sql_log.append(sql)
        stripped = " ".join(sql.split())
        if stripped.startswith(
            ("CREATE TABLE IF NOT EXISTS", "CREATE UNIQUE INDEX", "CREATE INDEX")
        ):
            return "OK"
        if stripped.startswith("INSERT INTO"):
            return self._exec_insert(stripped, args)
        if stripped.startswith("DELETE FROM"):
            return self._exec_delete(stripped, args)
        raise AssertionError(f"Unhandled execute SQL: {stripped}")

    def _insert_if_absent(self, stripped: str, args: tuple[Any, ...]) -> dict[str, Any] | None:
        if stripped.startswith("INSERT INTO conductor_users"):
            uid, username, payload_str, created_at = args
            if uid in self._db.tables["conductor_users"] or any(
                r["username"].lower() == str(username).lower()
                for r in self._db.tables["conductor_users"].values()
            ):
                return None
            self._db.tables["conductor_users"][uid] = {
                "id": uid,
                "username": str(username),
                "payload": json.loads(payload_str),
                "created_at": created_at,
            }
            return {"id": uid}
        if stripped.startswith("INSERT INTO conductor_sessions"):
            token_hash, user_id, payload_str, last_act, expires_at = args
            if token_hash in self._db.tables["conductor_sessions"]:
                return None
            self._db.tables["conductor_sessions"][token_hash] = {
                "token_hash": token_hash,
                "user_id": user_id,
                "payload": json.loads(payload_str),
                "last_activity_at": float(last_act),
                "expires_at": float(expires_at),
            }
            return {"token_hash": token_hash}
        if stripped.startswith("INSERT INTO conductor_kv_records"):
            pk = (args[0], args[1])
            if pk in self._db.tables["conductor_kv_records"]:
                return None
            self._db.tables["conductor_kv_records"][pk] = {
                "namespace": args[0],
                "record_key": args[1],
                "payload": json.loads(args[2]),
            }
            return {"record_key": args[1]}
        single_key_tables = {
            "INSERT INTO conductor_profiles": ("conductor_profiles", "user_id"),
            "INSERT INTO conductor_settings": ("conductor_settings", "key"),
            "INSERT INTO conductor_registration_policy": ("conductor_registration_policy", "key"),
        }
        for prefix, (table_name, key_col) in single_key_tables.items():
            if stripped.startswith(prefix):
                if args[0] in self._db.tables[table_name]:
                    return None
                self._db.tables[table_name][args[0]] = {
                    key_col: args[0],
                    "payload": json.loads(args[1]),
                }
                return {key_col: args[0]}
        raise AssertionError(f"Unhandled insert-if-absent SQL: {stripped}")

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self._db.sql_log.append(sql)
        stripped = " ".join(sql.split())
        if "ON CONFLICT" in stripped and "DO NOTHING RETURNING" in stripped:
            return self._insert_if_absent(stripped, args)
        if stripped == "SELECT id FROM conductor_users WHERE LOWER(username) = LOWER($1)":
            target = str(args[0]).lower()
            for row in self._db.tables["conductor_users"].values():
                if row["username"].lower() == target:
                    return {"id": row["id"]}
            return None
        selects = {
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
            row = self._db.tables[table_name].get(key_fn(args))
            return {"payload": row["payload"]} if row else None
        raise AssertionError(f"Unhandled fetchrow SQL: {stripped}")

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self._db.sql_log.append(sql)
        stripped = " ".join(sql.split())
        if stripped.startswith("INSERT INTO conductor_rate_limit_windows"):
            bucket_key, window_start, expires_at = str(args[0]), float(args[1]), float(args[2])
            k = (bucket_key, window_start)
            existing = self._db.tables["conductor_rate_limit_windows"].get(k)
            if existing is not None:
                existing["count"] += 1
                existing["expires_at"] = max(existing["expires_at"], expires_at)
                return existing["count"]
            self._db.tables["conductor_rate_limit_windows"][k] = {
                "count": 1,
                "expires_at": expires_at,
            }
            return 1
        if stripped == "SELECT 1 FROM conductor_users WHERE id = $1":
            return 1 if args[0] in self._db.tables["conductor_users"] else None
        if stripped == "SELECT 1 FROM conductor_sessions WHERE token_hash = $1":
            return 1 if args[0] in self._db.tables["conductor_sessions"] else None
        if stripped == "SELECT 1 FROM conductor_profiles WHERE user_id = $1":
            return 1 if args[0] in self._db.tables["conductor_profiles"] else None
        if stripped == "SELECT 1 FROM conductor_settings WHERE key = $1":
            return 1 if args[0] in self._db.tables["conductor_settings"] else None
        if stripped == "SELECT 1 FROM conductor_registration_policy WHERE key = $1":
            return 1 if args[0] in self._db.tables["conductor_registration_policy"] else None
        if (
            stripped
            == "SELECT 1 FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2"
        ):
            return 1 if (args[0], args[1]) in self._db.tables["conductor_kv_records"] else None

        raise AssertionError(f"Unhandled fetchval SQL: {stripped}")

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self._db.sql_log.append(sql)
        stripped = " ".join(sql.split())
        if stripped == "SELECT id AS k, payload FROM conductor_users":
            return [
                {"k": k, "payload": v["payload"]}
                for k, v in self._db.tables["conductor_users"].items()
            ]
        if stripped == "SELECT token_hash AS k, payload FROM conductor_sessions":
            return [
                {"k": k, "payload": v["payload"]}
                for k, v in self._db.tables["conductor_sessions"].items()
            ]
        if stripped == "SELECT user_id AS k, payload FROM conductor_profiles":
            return [
                {"k": k, "payload": v["payload"]}
                for k, v in self._db.tables["conductor_profiles"].items()
            ]
        if stripped == "SELECT key AS k, payload FROM conductor_settings":
            return [
                {"k": k, "payload": v["payload"]}
                for k, v in self._db.tables["conductor_settings"].items()
            ]
        if stripped == "SELECT key AS k, payload FROM conductor_registration_policy":
            return [
                {"k": k, "payload": v["payload"]}
                for k, v in self._db.tables["conductor_registration_policy"].items()
            ]
        if (
            stripped
            == "SELECT record_key AS k, payload FROM conductor_kv_records WHERE namespace = $1"
        ):
            ns = args[0]
            return [
                {"k": rk, "payload": v["payload"]}
                for (row_ns, rk), v in self._db.tables["conductor_kv_records"].items()
                if row_ns == ns
            ]
        raise AssertionError(f"Unhandled fetch SQL: {stripped}")


class _FakeAcquire:
    def __init__(self, db: _FakePgDatabase) -> None:
        self._db = db

    async def __aenter__(self) -> _FakePgConnection:
        return _FakePgConnection(self._db)

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _FakePgPool:
    def __init__(self, db: _FakePgDatabase | None = None) -> None:
        self.db = db or _FakePgDatabase()

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.db)


async def test_sqlite_conductor_backend_parity_and_atomic_claims(tmp_path: Path) -> None:
    backend = SqliteConductorBackend(db_path=str(tmp_path / "conductor.db"))
    assert isinstance(backend, ConductorStateBackend)
    assert backend.backend_kind == "sqlite"
    assert backend.bypass_local_cache is False

    await backend.initialize()
    try:
        await backend.put_raw("user_profiles", "alice", json.dumps({"theme": "ink"}))
        assert await backend.contains("user_profiles", "alice") is True
        raw = await backend.get_raw("user_profiles", "alice")
        assert raw is not None and json.loads(raw) == {"theme": "ink"}

        assert await backend.put_raw_if_absent("registration_invitations", "inv:1", "{}") is True
        assert await backend.put_raw_if_absent("registration_invitations", "inv:1", "{}") is False

        await backend.delete("user_profiles", "alice")
        assert await backend.contains("user_profiles", "alice") is False
    finally:
        await backend.aclose()


async def test_postgres_conductor_backend_normalized_routing_and_atomic_on_conflict() -> None:
    db = _FakePgDatabase()
    pool = _FakePgPool(db)
    backend = PostgresConductorBackend(pool=pool)
    assert isinstance(backend, ConductorStateBackend)
    assert backend.backend_kind == "postgres"
    assert backend.bypass_local_cache is True

    await backend.initialize()

    # 1. Normalized table routing for every high-churn family + kv fallback.
    user_doc = json.dumps(
        {"id": "u-1", "username": "Alice", "created_at": "2030-01-01T00:00:00+00:00"}
    )
    await backend.put_raw("users", "u-1", user_doc)
    assert "u-1" in db.tables["conductor_users"]

    sess_doc = json.dumps(
        {
            "user_id": "u-1",
            "created_at": "2030-01-01T00:00:00+00:00",
            "last_activity_at": "2030-01-01T00:05:00+00:00",
        }
    )
    await backend.put_raw("sessions", "raw-cookie-token", sess_doc)
    expected_hash = session_token_hash("raw-cookie-token")
    assert "raw-cookie-token" not in db.tables["conductor_sessions"]
    assert expected_hash in db.tables["conductor_sessions"]
    assert (
        json.loads(await backend.get_raw("sessions", "raw-cookie-token") or "{}")["user_id"]
        == "u-1"
    )

    await backend.put_raw("user_profiles", "u-1", json.dumps({"prefs": {"density": "compact"}}))
    assert "u-1" in db.tables["conductor_profiles"]

    await backend.put_raw("conductor_settings", "current", json.dumps({"revision": 1}))
    assert "current" in db.tables["conductor_settings"]

    policy_doc = json.dumps(
        {
            "mode": "open",
            "schema_version": 1,
            "updated_at": "2030-01-01T00:00:00+00:00",
            "updated_by": "admin:a",
        },
        sort_keys=True,
    )
    await backend.put_raw("registration_policy", "current", policy_doc)
    # Must survive PostgreSQL JSONB key reordering for registration_policy._write_record read-back.
    assert await backend.get_raw("registration_policy", "current") == policy_doc

    # 2. Atomic ON CONFLICT DO NOTHING for invitation redemption / KV namespaces.
    assert (
        await backend.put_raw_if_absent("registration_invitations", "used:abc", '{"by": "a"}')
        is True
    )
    assert (
        await backend.put_raw_if_absent("registration_invitations", "used:abc", '{"by": "b"}')
        is False
    )
    assert ("registration_invitations", "used:abc") in db.tables["conductor_kv_records"]
    assert any(
        "ON CONFLICT (namespace, record_key) DO NOTHING RETURNING record_key" in sql
        for sql in db.sql_log
    )

    # 3. Zero SELECT * anywhere in executed SQL.
    assert all("SELECT *" not in sql.upper() for sql in db.sql_log)


def test_postgres_backend_zero_stale_cache_across_two_pods_and_atomic_username_claims() -> None:
    db = _FakePgDatabase()
    pod_a_backend = PostgresConductorBackend(pool=_FakePgPool(db))
    pod_b_backend = PostgresConductorBackend(pool=_FakePgPool(db))
    pod_a_sync = pod_a_backend.as_sync_store()
    pod_b_sync = pod_b_backend.as_sync_store()

    # Two independent pod store instances sharing one Postgres database.
    pod_a_users = ModelStore(
        "users", HiveAccount, persisted=pod_a_sync, unique_fields=("username",)
    )
    pod_b_users = ModelStore(
        "users", HiveAccount, persisted=pod_b_sync, unique_fields=("username",)
    )
    pod_a_claims = JsonStore("username_claims", persisted=pod_a_sync)
    pod_b_claims = JsonStore("username_claims", persisted=pod_b_sync)
    pod_a_sessions = JsonStore("sessions", persisted=pod_a_sync)
    pod_b_sessions = JsonStore("sessions", persisted=pod_b_sync)

    pod_a_users.initialize()
    pod_b_users.initialize()
    pod_a_sessions.initialize()
    pod_b_sessions.initialize()

    reg_a = UsernameRegistry(pod_a_users, pod_a_claims)
    reg_b = UsernameRegistry(pod_b_users, pod_b_claims)

    alice = HiveAccount(
        id="u-alice",
        username="Alice",
        password_hash="h",
        role="user",
        is_active=True,
        permissions=[],
        created_at=datetime.now(UTC),
    )
    reg_a.create_users([alice])

    # Pod B immediately sees Alice with zero stale local cache!
    resolved_b = reg_b.resolve("alice")
    assert resolved_b is not None and resolved_b.id == "u-alice"

    # Pod B cannot claim the same username case-insensitively (#1248).
    rival = HiveAccount(
        id="u-alice-2",
        username="ALICE",
        password_hash="h2",
        role="user",
        is_active=True,
        permissions=[],
        created_at=datetime.now(UTC),
    )
    with pytest.raises(UsernameTakenError):
        reg_b.create_users([rival])
    assert pod_a_users.get("u-alice-2") is None

    # Session written on Pod A is immediately visible on Pod B and revoked across both.
    pod_a_sessions["sess-1"] = {
        "user_id": "u-alice",
        "created_at": "2030-01-01T00:00:00+00:00",
        "last_activity_at": "2030-01-01T00:00:00+00:00",
    }
    assert pod_b_sessions.get("sess-1")["user_id"] == "u-alice"
    pod_b_sessions.pop("sess-1")
    assert pod_a_sessions.get("sess-1") is None

    # Settings store bypasses process-local _cache when backed by Postgres.
    prev_settings_store = settings_store._store
    try:
        settings_store.configure(settings_store.PersistedSettingsRecordStore(pod_a_sync))
        saved_a = settings_store.save(
            settings_store.current().model_copy(update={"default_model": "model-a"})
        )
        assert saved_a.revision == 1
        # Simulate Pod B writing revision 2 directly to Postgres.
        pod_b_record = saved_a.model_copy(
            update={
                "revision": 2,
                "values": saved_a.values.model_copy(update={"default_model": "model-b"}),
            }
        )
        pod_b_sync.put_raw(
            settings_store.STORE_NAME, settings_store.RECORD_KEY, pod_b_record.model_dump_json()
        )
        # Pod A's settings_store.record() reads fresh revision 2 instead of stale _cache.
        assert settings_store.record().revision == 2
        assert settings_store.current().default_model == "model-b"
    finally:
        settings_store.reset(store=prev_settings_store)


def test_throttled_session_activity_writes_skip_within_60s_and_persist_at_60s(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert auth_routes._SESSION_ACTIVITY_WRITE_INTERVAL_S == 60.0

    current = [datetime(2030, 1, 1, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(auth_routes, "_session_now", lambda: current[0])

    session_id = "throttle-activity-session"
    stores.sessions[session_id] = {
        "user_id": "user",
        "username": "testuser",
        "role": "user",
        "permissions": [],
        "elevated_grants": {},
        "created_at": current[0].isoformat(),
        "last_activity_at": current[0].isoformat(),
    }

    writes: list[str] = []
    real_setitem = stores.sessions.__class__.__setitem__

    def _counting_setitem(self: Any, key: str, value: Any) -> None:
        if self is stores.sessions and key == session_id:
            writes.append(str(value.get("last_activity_at")))
        real_setitem(self, key, value)

    monkeypatch.setattr(stores.sessions.__class__, "__setitem__", _counting_setitem)

    try:
        # Activity at +5s, +30s, +59s (< 60s interval) -> ZERO writes!
        for delta_s in (5, 30, 59):
            current[0] = datetime(2030, 1, 1, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=delta_s)
            resolved = auth_routes._resolve_session(session_id, refresh_activity=True)
            assert resolved is not None
        assert writes == []

        # Activity at +60s (>= 60s interval) -> exactly 1 write!
        current[0] = datetime(2030, 1, 1, 12, 1, 0, tzinfo=UTC)
        resolved = auth_routes._resolve_session(session_id, refresh_activity=True)
        assert resolved is not None
        assert resolved["last_activity_at"] == current[0].isoformat()
        assert len(writes) == 1

        # Another burst 10s later -> still 1 total write!
        current[0] = datetime(2030, 1, 1, 12, 1, 10, tzinfo=UTC)
        assert auth_routes._resolve_session(session_id, refresh_activity=True) is not None
        assert len(writes) == 1
    finally:
        stores.sessions.pop(session_id, None)


def test_shared_rate_limiter_enforces_login_limit_across_independent_throttles() -> None:
    shared_backend = InMemoryRateLimiter()
    prev_limiter = auth_routes.get_auth_rate_limiter()
    prev_login_throttle = auth_routes._LOGIN_THROTTLE
    auth_routes.configure_auth_rate_limiter(shared_backend)
    client = TestClient(app)

    try:
        statuses: list[int] = []
        # Reset the in-process AuthThrottle before EVERY attempt (simulating a
        # round-robin load balancer spreading attempts across fresh pods). Only
        # the shared RateLimiterBackend can enforce the per-account limit (5).
        for _ in range(7):
            auth_routes._LOGIN_THROTTLE = AuthThrottle()
            resp = client.post(
                "/v1/auth/login",
                json={"username": "testuser", "password": "wrong-password"},
            )
            statuses.append(resp.status_code)

        assert statuses[:5] == [401, 401, 401, 401, 401]
        assert 429 in statuses[5:]
    finally:
        auth_routes.configure_auth_rate_limiter(prev_limiter)
        auth_routes._LOGIN_THROTTLE = prev_login_throttle


@contextmanager
def _preserved_conductor_process_state() -> Iterator[None]:
    """Put back every piece of process state a real ``Foundation.start`` rebinds.

    Starting the Foundation against PostgreSQL rebinds every store in
    ``stores`` to a backend that keeps no local cache, which empties each
    store's in-memory rows, and replaces the record stores and the run and
    metrics projections. The rest of the suite shares those module-level
    stores (the session-scoped logged-in clients live in ``stores.sessions``),
    so all of it is restored, not only the rows this test reads.
    """
    all_stores = [*stores._all_model_stores, *stores._all_json_stores]
    # The container object is kept as well as its rows: the audit store's is an
    # indexed mapping, not a dict, and must be refilled rather than replaced.
    store_state = [
        (store, store._data, dict(store._data), store._persisted) for store in all_stores
    ]
    prev_persisted = stores._persisted
    prev_descriptor = stores._backend_descriptor
    prev_limiter = auth_routes.get_auth_rate_limiter()
    prev_settings = settings_store._store
    prev_profiles = profile_store._store
    prev_reg = registration_policy._store
    prev_invitations = interaction_invitations._store
    prev_dag_runs = dag_run_store_mod._global_store
    prev_metrics = node_metrics_store_mod.get_store()
    try:
        yield
    finally:
        stores.configure_persistence(prev_persisted, prev_descriptor)
        for store, container, rows, persisted in store_state:
            store._persisted = persisted
            container.clear()
            container.update(rows)
            store._data = container
        settings_store.reset(store=prev_settings)
        profile_store.reset(store=prev_profiles)
        registration_policy.reset(store=prev_reg)
        interaction_invitations.reset(store=prev_invitations)
        dag_run_store_mod._global_store = prev_dag_runs
        node_metrics_store_mod.set_store(prev_metrics)
        auth_routes.configure_auth_rate_limiter(prev_limiter)


async def test_foundation_postgres_startup_and_health_ack_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    authed_client: TestClient,
) -> None:

    db = _FakePgDatabase()
    fake_pool = _FakePgPool(db)

    async def _fake_get_pool(_url: str) -> _FakePgPool:
        return fake_pool

    async def _fake_release_pool(_pool: Any) -> bool:
        return True

    monkeypatch.setattr(cp_mod, "get_pool", _fake_get_pool)
    monkeypatch.setattr(cp_mod, "release_pool", _fake_release_pool)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/maistro")

    assert resolve_conductor_database_url() == "postgresql://user:pass@localhost:5432/maistro"

    rows_before = {
        store._store_name: dict(store._data)
        for store in (*stores._all_model_stores, *stores._all_json_stores)
    }
    assert rows_before["sessions"], "the logged-in suite client must hold a session"

    with _preserved_conductor_process_state():
        fnd = foundation_mod.Foundation()
        try:
            settings = SimpleNamespace(
                conductor_data_dir=str(tmp_path),
                conductor_vault_path="",
                conductor_identity_path="",
                conductor_state_db="",
                conductor_admin_public_key="",
                conductor_user_public_key="",
            )
            await fnd.start(settings)  # type: ignore[arg-type]
            assert fnd.state_available is True
            assert isinstance(fnd.state_backend, PostgresConductorBackend)
            assert isinstance(fnd.rate_limiter, PostgresRateLimiter)
            assert auth_routes.get_auth_rate_limiter() is fnd.rate_limiter

            status = _persistence_status()
            assert status["ack"] == "postgres-commit"
            assert status["families"]["model_json_stores"] == "durable-ack"
            assert status["families"]["settings"] == "durable-ack"
            assert status["families"]["profiles"] == "durable-ack"
            assert status["families"]["registration_policy"] == "durable-ack"
        finally:
            await fnd.stop()
            assert auth_routes.get_auth_rate_limiter() is None

    # The suite shares these module-level stores: every row another test put
    # there is back, and the session the suite's client logged in with still
    # resolves.
    rows_after = {
        store._store_name: dict(store._data)
        for store in (*stores._all_model_stores, *stores._all_json_stores)
    }
    assert rows_after == rows_before
    assert authed_client.get("/v1/auth/whoami").status_code == 200
