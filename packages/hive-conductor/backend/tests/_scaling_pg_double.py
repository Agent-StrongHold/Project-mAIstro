"""In-process PostgreSQL double shared by the multi-pod auth and persistence tests.

Extends the relational + LISTEN/NOTIFY hub in ``test_multipod_concurrency`` with
the three statements the session hot path adds (the session/user join, the
conditional activity touch, and expired-session pruning), and provides one
context manager that binds the process stores to a ``PostgresConductorBackend``
over that hub for the duration of a test.
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import stores
from main import app
from models.schemas import HiveAccount
from routes import auth as auth_routes
from services.conductor_persistence import PostgresConductorBackend, session_token_hash
from services.session_principal_cache import get_session_principal_cache

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from test_multipod_concurrency import (  # noqa: E402
    _FakePgClusterHub,
    _FakePgConnection,
    _FakePgListenerConn,
)

_SESSION_JOIN_SQL = (
    "SELECT s.payload AS session_payload, u.payload AS user_payload "
    "FROM conductor_sessions s JOIN conductor_users u ON u.id = s.user_id "
    "WHERE s.token_hash = $1"
)
_PRUNE_SESSIONS_SQL = "DELETE FROM conductor_sessions WHERE expires_at <= $1"


class ScalingPgConnection(_FakePgConnection):
    """The multipod fake connection plus the session hot-path statements."""

    def __init__(self, hub: _FakePgClusterHub, pool: ScalingPgPool) -> None:
        super().__init__(hub)
        self._pool = pool

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self._pool.raise_if_failing(sql)
        stripped = " ".join(sql.split())
        if stripped == _SESSION_JOIN_SQL:
            with self._hub.lock:
                self._hub.sql_log.append(sql)
                session = self._hub.tables["conductor_sessions"].get(args[0])
                if session is None:
                    return None
                user = self._hub.tables["conductor_users"].get(session["user_id"])
                if user is None:
                    return None
                return {
                    "session_payload": copy.deepcopy(session["payload"]),
                    "user_payload": copy.deepcopy(user["payload"]),
                }
        if stripped.startswith("UPDATE conductor_sessions SET last_activity_at = $2"):
            token_hash, activity_epoch, activity_iso, expires_at, cutoff = args
            with self._hub.lock:
                self._hub.sql_log.append(sql)
                row = self._hub.tables["conductor_sessions"].get(token_hash)
                if row is None or not row["last_activity_at"] < float(cutoff):
                    return None
                row["last_activity_at"] = float(activity_epoch)
                row["expires_at"] = float(expires_at)
                if isinstance(row["payload"], dict):
                    row["payload"]["last_activity_at"] = activity_iso
                return {"token_hash": token_hash}
        return await super().fetchrow(sql, *args)

    async def execute(self, sql: str, *args: Any) -> str:
        self._pool.raise_if_failing(sql)
        stripped = " ".join(sql.split())
        if stripped == _PRUNE_SESSIONS_SQL:
            cutoff = float(args[0])
            with self._hub.lock:
                self._hub.sql_log.append(sql)
                sessions = self._hub.tables["conductor_sessions"]
                expired = [key for key, row in sessions.items() if row["expires_at"] <= cutoff]
                for key in expired:
                    del sessions[key]
            return f"DELETE {len(expired)}"
        return await super().execute(sql, *args)


class ScalingPgPool:
    """Pool over a shared hub; one hub with two pools models two pods."""

    def __init__(self, hub: _FakePgClusterHub | None = None) -> None:
        self.hub = hub or _FakePgClusterHub()
        #: Statements containing this text fail as a lost connection would.
        self.failing_statement: str | None = None

    def raise_if_failing(self, sql: str) -> None:
        if self.failing_statement is not None and self.failing_statement in sql:
            raise ConnectionError("connection to PostgreSQL was lost")

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[ScalingPgConnection]:
        yield ScalingPgConnection(self.hub, self)


def listener_connect_fn(hub: _FakePgClusterHub) -> Any:
    """A ``connect_fn`` handing out dedicated LISTEN connections on ``hub``."""

    async def _connect(_dsn: str) -> _FakePgListenerConn:
        return _FakePgListenerConn(hub)

    return _connect


def make_account(
    user_id: str,
    username: str,
    *,
    role: str = "user",
    permissions: list[str] | None = None,
    is_active: bool = True,
    password_hash: str = "argon2id-test-hash",
) -> HiveAccount:
    return HiveAccount(
        id=user_id,
        username=username,
        password_hash=password_hash,
        role=role,  # type: ignore[arg-type]
        is_active=is_active,
        permissions=permissions or [],
        created_at=datetime.now(UTC),
    )


def session_document(
    account: HiveAccount,
    *,
    created_at: datetime | None = None,
    last_activity_at: datetime | None = None,
    **extra: Any,
) -> dict[str, Any]:
    created = created_at or auth_routes._session_now()
    return {
        "user_id": account.id,
        "username": account.username,
        "role": account.role,
        "permissions": list(account.permissions),
        "elevated_grants": {},
        "elevated_grant_expires": {},
        "elevated_grant_meta": {},
        "created_at": created.isoformat(),
        "last_activity_at": (last_activity_at or created).isoformat(),
        **extra,
    }


@dataclass
class PgConductor:
    """A ``PostgresConductorBackend`` bound to the process stores for one test."""

    hub: _FakePgClusterHub
    pool: ScalingPgPool
    backend: PostgresConductorBackend
    adapter: Any

    async def add_account(self, account: HiveAccount) -> HiveAccount:
        await self.backend.put_raw("users", account.id, account.model_dump_json())
        return account

    async def add_session(self, session_id: str, document: dict[str, Any]) -> str:
        await self.backend.put_raw("sessions", session_id, json.dumps(document))
        return session_id

    async def login(self, account: HiveAccount, session_id: str, **extra: Any) -> str:
        """Store ``account`` and a live session for it; return the session id."""
        await self.add_account(account)
        return await self.add_session(session_id, session_document(account, **extra))

    def session_reads(self) -> int:
        """How many times the session/user join has run against the database."""
        return sum(1 for sql in self.hub.sql_log if "JOIN conductor_users" in sql)

    def session_row(self, session_id: str) -> dict[str, Any] | None:
        return self.hub.tables["conductor_sessions"].get(session_token_hash(session_id))

    def client(self, session_id: str | None = None) -> httpx.AsyncClient:
        """An HTTP client driving the real ASGI app on the test's event loop."""
        cookies = {"hive_session": session_id} if session_id else None
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            cookies=cookies,
        )


@asynccontextmanager
async def pg_conductor() -> AsyncIterator[PgConductor]:
    """Bind every process store to a PostgreSQL double, then put it all back.

    ``configure_persistence`` only swaps each store's backend reference; the
    in-memory rows the rest of the suite shares are left untouched and become
    visible again once the previous backends are restored.
    """
    hub = _FakePgClusterHub()
    pool = ScalingPgPool(hub)
    backend = PostgresConductorBackend(pool=pool)
    await backend.initialize()
    adapter = backend.as_sync_store(loop=asyncio.get_running_loop())

    all_stores = [*stores._all_model_stores, *stores._all_json_stores]
    previous_bindings = [(store, store._persisted) for store in all_stores]
    previous_persisted = stores._persisted
    previous_descriptor = stores._backend_descriptor
    cache = get_session_principal_cache()
    cache.flush()
    stores.configure_persistence(adapter)
    try:
        yield PgConductor(hub=hub, pool=pool, backend=backend, adapter=adapter)
    finally:
        stores.configure_persistence(previous_persisted, previous_descriptor)
        for store, persisted in previous_bindings:
            store._persisted = persisted
        cache.flush()
