"""Protocol-driven persistence backends for hive-conductor (SQLite + PostgreSQL).

Preserves 100% laptop / mini-PC parity via ``SqliteConductorBackend`` when
``DATABASE_URL`` is unset or ``sqlite:``, and routes multi-pod deployments
(``DATABASE_URL=postgresql://...``) onto normalized PostgreSQL tables with:

- Zero stale process-local dict caches (``bypass_local_cache = True``).
- Explicit column projections (never ``SELECT *``).
- Atomic ``INSERT ... ON CONFLICT DO NOTHING RETURNING ...`` for username
  claims, invitation redemptions, and first-run setup markers (#1248).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from datetime import UTC, datetime
from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from maistro.persistence import get_pool, release_pool
from maistro.state import PersistedStore, State

logger = logging.getLogger("hive.conductor_persistence")

T = TypeVar("T", bound=BaseModel)

_SESSION_ABSOLUTE_TTL_S = 60 * 60 * 24 * 7
_SESSION_IDLE_TIMEOUT_S = 60 * 30
# Non-session setup markers stored in the `sessions` namespace must never be
# reaped by expired-session cleanup.
_NON_EXPIRING_EPOCH_S = 4_102_444_800.0  # 2100-01-01T00:00:00Z

_PROFILE_STORES = frozenset({"user_profiles", "profiles"})
_SETTINGS_STORES = frozenset({"conductor_settings", "settings"})
_POLICY_STORES = frozenset({"registration_policy"})

_BOOTSTRAP_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS conductor_users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    (
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_conductor_users_username_lower "
        "ON conductor_users (LOWER(username))"
    ),
    """
    CREATE TABLE IF NOT EXISTS conductor_sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        payload JSONB NOT NULL,
        last_activity_at DOUBLE PRECISION NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    ("CREATE INDEX IF NOT EXISTS idx_conductor_sessions_user_id ON conductor_sessions (user_id)"),
    (
        "CREATE INDEX IF NOT EXISTS idx_conductor_sessions_expires_at "
        "ON conductor_sessions (expires_at)"
    ),
    """
    CREATE TABLE IF NOT EXISTS conductor_profiles (
        user_id TEXT PRIMARY KEY,
        payload JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conductor_settings (
        key TEXT PRIMARY KEY,
        payload JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conductor_registration_policy (
        key TEXT PRIMARY KEY,
        payload JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conductor_kv_records (
        namespace TEXT NOT NULL,
        record_key TEXT NOT NULL,
        payload JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (namespace, record_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conductor_rate_limit_windows (
        bucket_key TEXT NOT NULL,
        window_start DOUBLE PRECISION NOT NULL,
        count INTEGER NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (bucket_key, window_start)
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_conductor_rate_limit_windows_expires_at "
        "ON conductor_rate_limit_windows (expires_at)"
    ),
)


class _ConflictRollback(Exception):
    """Internal control-flow exception to roll back an atomic claim transaction."""


def is_postgres_url(url: str | None) -> bool:
    """Return True when ``url`` targets PostgreSQL."""
    if not url:
        return False
    lowered = url.strip().lower()
    return lowered.startswith(("postgresql://", "postgres://"))


def resolve_conductor_database_url() -> str | None:
    """Return the configured PostgreSQL DSN for hive-conductor, or ``None`` for SQLite."""
    for env_name in ("CONDUCTOR_DATABASE_URL", "DATABASE_URL"):
        candidate = os.getenv(env_name, "").strip()
        if is_postgres_url(candidate):
            return candidate
    return None


def resolve_redis_url() -> str | None:
    """Return the optional ``REDIS_URL`` when configured, else ``None``."""
    raw = os.getenv("REDIS_URL", "").strip()
    return raw or None


class StoredSessionTokenHash(str):
    """A ``conductor_sessions.token_hash`` value read back from the table.

    Only a row listing in this module produces one. It lets code that walks the
    stored sessions (purge, revoke-by-task) address a row by the key the listing
    returned, without the row key being re-hashed. Nothing that arrives from
    outside the process is ever of this type: a session key from a request is a
    plain ``str`` and is always hashed, whatever it looks like.
    """

    __slots__ = ()


def session_token_hash(session_key: str) -> str:
    """SHA-256 row key for a session key stored in ``conductor_sessions``.

    Every plain string is hashed. The one value used as it stands is a
    :class:`StoredSessionTokenHash`, which only a listing of the table yields.
    """
    # SECURITY-REVIEW: Session cookies are hashed before storage so a database
    # snapshot cannot be replayed directly as live browser session cookies. The
    # pass-through is decided by where the value came from, never by its shape.
    if isinstance(session_key, StoredSessionTokenHash):
        return str(session_key)
    digest = hashlib.sha256(session_key.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _payload_to_json_str(value: Any) -> str:
    """Normalize a JSONB column value (dict/list/str) into canonical JSON text."""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return value
        return json.dumps(parsed, sort_keys=True)
    return json.dumps(value, sort_keys=True)


def _parse_iso_epoch(raw: object) -> float | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _extract_session_columns(json_str: str) -> tuple[str, float, float]:
    """Derive ``(user_id, last_activity_at, expires_at)`` for ``conductor_sessions``."""
    try:
        payload = json.loads(json_str)
    except (TypeError, json.JSONDecodeError):
        return "", 0.0, _NON_EXPIRING_EPOCH_S
    if not isinstance(payload, dict):
        return "", 0.0, _NON_EXPIRING_EPOCH_S

    user_id = payload.get("user_id")
    created_ts = _parse_iso_epoch(payload.get("created_at"))
    if not isinstance(user_id, str) or not user_id or created_ts is None:
        return "", 0.0, _NON_EXPIRING_EPOCH_S

    last_activity_ts = _parse_iso_epoch(payload.get("last_activity_at"))
    if last_activity_ts is None:
        last_activity_ts = created_ts
    expires_at = min(
        created_ts + _SESSION_ABSOLUTE_TTL_S,
        last_activity_ts + _SESSION_IDLE_TIMEOUT_S,
    )
    return user_id, last_activity_ts, expires_at


def _extract_user_columns(key: str, json_str: str) -> tuple[str, datetime | None]:
    """Derive ``(username, created_at)`` for ``conductor_users``."""
    try:
        payload = json.loads(json_str)
    except (TypeError, json.JSONDecodeError):
        return key, None
    if not isinstance(payload, dict):
        return key, None
    username = str(payload.get("username") or key)
    created_raw = payload.get("created_at")
    created_at: datetime | None = None
    if isinstance(created_raw, str) and created_raw:
        try:
            parsed = datetime.fromisoformat(created_raw)
            created_at = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
        except ValueError:
            created_at = None
    return username, created_at


@runtime_checkable
class ConductorStateBackend(Protocol):
    """Protocol for hive-conductor durable state across SQLite and PostgreSQL."""

    @property
    def backend_kind(self) -> str:
        """Identifier for the active storage tier (``sqlite`` or ``postgres``)."""
        ...

    @property
    def bypass_local_cache(self) -> bool:
        """True when readers must bypass process-local dict caches (multi-pod)."""
        ...

    async def initialize(self) -> None: ...

    async def aclose(self) -> None: ...

    async def get_raw(self, store_name: str, key: str) -> str | None: ...

    async def put_raw(self, store_name: str, key: str, json_str: str) -> None: ...

    async def put_raw_if_absent(self, store_name: str, key: str, json_str: str) -> bool: ...

    async def delete(self, store_name: str, key: str) -> None: ...

    async def contains(self, store_name: str, key: str) -> bool: ...

    async def list_all_raw(self, store_name: str) -> list[tuple[str, str]]: ...

    async def put_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str, str]],
    ) -> bool: ...

    async def delete_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str]],
    ) -> bool: ...

    def as_sync_store(self, *, loop: asyncio.AbstractEventLoop | None = None) -> Any: ...


class SqliteConductorBackend:
    """Single-node SQLite backend wrapping ``maistro.state.State`` / ``PersistedStore``."""

    def __init__(
        self,
        *,
        db_path: str | None = None,
        state: State | None = None,
        persisted: PersistedStore | None = None,
    ) -> None:
        if persisted is not None:
            self._state = state or persisted._state
            self._persisted = persisted
            self._owns_state = False
        else:
            if state is None:
                if not db_path:
                    raise ValueError("db_path, state, or persisted is required")
                state = State(db_path=db_path)
                self._owns_state = True
            else:
                self._owns_state = False
            self._state = state
            self._persisted = PersistedStore(self._state)

    @property
    def backend_kind(self) -> str:
        return "sqlite"

    @property
    def bypass_local_cache(self) -> bool:
        return False

    @property
    def state(self) -> State:
        return self._state

    @property
    def persisted(self) -> PersistedStore:
        return self._persisted

    async def initialize(self) -> None:
        await asyncio.to_thread(self._persisted.initialize)

    async def aclose(self) -> None:
        if self._owns_state:
            await asyncio.to_thread(self._state.close)

    async def get_raw(self, store_name: str, key: str) -> str | None:
        return await asyncio.to_thread(self._persisted.get_raw, store_name, key)

    async def put_raw(self, store_name: str, key: str, json_str: str) -> None:
        await asyncio.to_thread(self._persisted.put_raw, store_name, key, json_str)

    async def put_raw_if_absent(self, store_name: str, key: str, json_str: str) -> bool:
        return await asyncio.to_thread(self._persisted.put_raw_if_absent, store_name, key, json_str)

    async def delete(self, store_name: str, key: str) -> None:
        await asyncio.to_thread(self._persisted.delete, store_name, key)

    async def contains(self, store_name: str, key: str) -> bool:
        return await asyncio.to_thread(self._persisted.contains, store_name, key)

    async def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
        return await asyncio.to_thread(self._persisted.list_all_raw, store_name)

    async def put_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str, str]],
    ) -> bool:
        return await asyncio.to_thread(self._persisted.put_raw_with_unique_claims, claims, records)

    async def delete_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str]],
    ) -> bool:
        return await asyncio.to_thread(
            self._persisted.delete_raw_with_unique_claims, claims, records
        )

    def as_sync_store(self, *, loop: asyncio.AbstractEventLoop | None = None) -> PersistedStore:
        del loop
        return self._persisted


class PostgresConductorBackend:
    """Multi-pod PostgreSQL backend over normalized ``conductor_*`` tables."""

    def __init__(
        self,
        *,
        pool: Any | None = None,
        database_url: str | None = None,
        owns_pool: bool = False,
    ) -> None:
        if pool is None and not database_url:
            raise ValueError("pool or database_url is required for PostgresConductorBackend")
        self._pool = pool
        self._database_url = database_url
        self._owns_pool = owns_pool

    @property
    def backend_kind(self) -> str:
        return "postgres"

    @property
    def bypass_local_cache(self) -> bool:
        return True

    @property
    def pool(self) -> Any:
        if self._pool is None:
            raise RuntimeError("PostgresConductorBackend is not initialized")
        return self._pool

    async def initialize(self) -> None:
        if self._pool is None:
            assert self._database_url is not None
            self._pool = await get_pool(self._database_url)
            self._owns_pool = True
        async with self._pool.acquire() as conn:
            for statement in _BOOTSTRAP_DDL:
                await conn.execute(statement)

    async def aclose(self) -> None:
        if self._pool is not None and self._owns_pool:
            pool = self._pool
            self._pool = None
            self._owns_pool = False
            await release_pool(pool)

    async def get_raw(self, store_name: str, key: str) -> str | None:
        async with self.pool.acquire() as conn:
            return await self._get_raw_conn(conn, store_name, key)

    async def _get_raw_conn(self, conn: Any, store_name: str, key: str) -> str | None:
        if store_name == "users":
            row = await conn.fetchrow("SELECT payload FROM conductor_users WHERE id = $1", key)
        elif store_name == "sessions":
            row = await conn.fetchrow(
                "SELECT payload FROM conductor_sessions WHERE token_hash = $1",
                session_token_hash(key),
            )
        elif store_name in _PROFILE_STORES:
            row = await conn.fetchrow(
                "SELECT payload FROM conductor_profiles WHERE user_id = $1", key
            )
        elif store_name in _SETTINGS_STORES:
            row = await conn.fetchrow("SELECT payload FROM conductor_settings WHERE key = $1", key)
        elif store_name in _POLICY_STORES:
            row = await conn.fetchrow(
                "SELECT payload FROM conductor_registration_policy WHERE key = $1", key
            )
        else:
            row = await conn.fetchrow(
                "SELECT payload FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2",
                store_name,
                key,
            )
        if row is None:
            return None
        return _payload_to_json_str(row["payload"])

    async def put_raw(self, store_name: str, key: str, json_str: str) -> None:
        async with self.pool.acquire() as conn:
            await self._put_raw_conn(conn, store_name, key, json_str)

    async def _put_raw_conn(self, conn: Any, store_name: str, key: str, json_str: str) -> None:
        if store_name == "users":
            username, created_at = _extract_user_columns(key, json_str)
            await conn.execute(
                "INSERT INTO conductor_users (id, username, payload, created_at, updated_at) "
                "VALUES ($1, $2, $3::text::jsonb, COALESCE($4, now()), now()) "
                "ON CONFLICT (id) DO UPDATE "
                "SET username = EXCLUDED.username, payload = EXCLUDED.payload, updated_at = now()",
                key,
                username,
                json_str,
                created_at,
            )
        elif store_name == "sessions":
            user_id, last_activity_at, expires_at = _extract_session_columns(json_str)
            await conn.execute(
                "INSERT INTO conductor_sessions "
                "(token_hash, user_id, payload, last_activity_at, expires_at, updated_at) "
                "VALUES ($1, $2, $3::text::jsonb, $4, $5, now()) "
                "ON CONFLICT (token_hash) DO UPDATE "
                "SET user_id = EXCLUDED.user_id, payload = EXCLUDED.payload, "
                "last_activity_at = EXCLUDED.last_activity_at, "
                "expires_at = EXCLUDED.expires_at, updated_at = now()",
                session_token_hash(key),
                user_id,
                json_str,
                last_activity_at,
                expires_at,
            )
        elif store_name in _PROFILE_STORES:
            await conn.execute(
                "INSERT INTO conductor_profiles (user_id, payload, updated_at) "
                "VALUES ($1, $2::text::jsonb, now()) "
                "ON CONFLICT (user_id) DO UPDATE "
                "SET payload = EXCLUDED.payload, updated_at = now()",
                key,
                json_str,
            )
        elif store_name in _SETTINGS_STORES:
            await conn.execute(
                "INSERT INTO conductor_settings (key, payload, updated_at) "
                "VALUES ($1, $2::text::jsonb, now()) "
                "ON CONFLICT (key) DO UPDATE "
                "SET payload = EXCLUDED.payload, updated_at = now()",
                key,
                json_str,
            )
        elif store_name in _POLICY_STORES:
            await conn.execute(
                "INSERT INTO conductor_registration_policy (key, payload, updated_at) "
                "VALUES ($1, $2::text::jsonb, now()) "
                "ON CONFLICT (key) DO UPDATE "
                "SET payload = EXCLUDED.payload, updated_at = now()",
                key,
                json_str,
            )
        else:
            await conn.execute(
                "INSERT INTO conductor_kv_records (namespace, record_key, payload, updated_at) "
                "VALUES ($1, $2, $3::text::jsonb, now()) "
                "ON CONFLICT (namespace, record_key) DO UPDATE "
                "SET payload = EXCLUDED.payload, updated_at = now()",
                store_name,
                key,
                json_str,
            )

    async def put_raw_if_absent(self, store_name: str, key: str, json_str: str) -> bool:
        async with self.pool.acquire() as conn:
            return await self._put_raw_if_absent_conn(conn, store_name, key, json_str)

    async def _put_raw_if_absent_conn(
        self, conn: Any, store_name: str, key: str, json_str: str
    ) -> bool:
        if store_name == "users":
            username, created_at = _extract_user_columns(key, json_str)
            row = await conn.fetchrow(
                "INSERT INTO conductor_users (id, username, payload, created_at, updated_at) "
                "VALUES ($1, $2, $3::text::jsonb, COALESCE($4, now()), now()) "
                "ON CONFLICT DO NOTHING RETURNING id",
                key,
                username,
                json_str,
                created_at,
            )
        elif store_name == "sessions":
            user_id, last_activity_at, expires_at = _extract_session_columns(json_str)
            row = await conn.fetchrow(
                "INSERT INTO conductor_sessions "
                "(token_hash, user_id, payload, last_activity_at, expires_at, updated_at) "
                "VALUES ($1, $2, $3::text::jsonb, $4, $5, now()) "
                "ON CONFLICT (token_hash) DO NOTHING RETURNING token_hash",
                session_token_hash(key),
                user_id,
                json_str,
                last_activity_at,
                expires_at,
            )
        elif store_name in _PROFILE_STORES:
            row = await conn.fetchrow(
                "INSERT INTO conductor_profiles (user_id, payload, updated_at) "
                "VALUES ($1, $2::text::jsonb, now()) "
                "ON CONFLICT (user_id) DO NOTHING RETURNING user_id",
                key,
                json_str,
            )
        elif store_name in _SETTINGS_STORES:
            row = await conn.fetchrow(
                "INSERT INTO conductor_settings (key, payload, updated_at) "
                "VALUES ($1, $2::text::jsonb, now()) "
                "ON CONFLICT (key) DO NOTHING RETURNING key",
                key,
                json_str,
            )
        elif store_name in _POLICY_STORES:
            row = await conn.fetchrow(
                "INSERT INTO conductor_registration_policy (key, payload, updated_at) "
                "VALUES ($1, $2::text::jsonb, now()) "
                "ON CONFLICT (key) DO NOTHING RETURNING key",
                key,
                json_str,
            )
        else:
            row = await conn.fetchrow(
                "INSERT INTO conductor_kv_records (namespace, record_key, payload, updated_at) "
                "VALUES ($1, $2, $3::text::jsonb, now()) "
                "ON CONFLICT (namespace, record_key) DO NOTHING RETURNING record_key",
                store_name,
                key,
                json_str,
            )
        return row is not None

    async def delete(self, store_name: str, key: str) -> None:
        async with self.pool.acquire() as conn:
            await self._delete_conn(conn, store_name, key)

    async def _delete_conn(self, conn: Any, store_name: str, key: str) -> None:
        if store_name == "users":
            await conn.execute("DELETE FROM conductor_users WHERE id = $1", key)
        elif store_name == "sessions":
            await conn.execute(
                "DELETE FROM conductor_sessions WHERE token_hash = $1",
                session_token_hash(key),
            )
        elif store_name in _PROFILE_STORES:
            await conn.execute("DELETE FROM conductor_profiles WHERE user_id = $1", key)
        elif store_name in _SETTINGS_STORES:
            await conn.execute("DELETE FROM conductor_settings WHERE key = $1", key)
        elif store_name in _POLICY_STORES:
            await conn.execute("DELETE FROM conductor_registration_policy WHERE key = $1", key)
        else:
            await conn.execute(
                "DELETE FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2",
                store_name,
                key,
            )

    async def contains(self, store_name: str, key: str) -> bool:
        async with self.pool.acquire() as conn:
            if store_name == "users":
                val = await conn.fetchval("SELECT 1 FROM conductor_users WHERE id = $1", key)
            elif store_name == "sessions":
                val = await conn.fetchval(
                    "SELECT 1 FROM conductor_sessions WHERE token_hash = $1",
                    session_token_hash(key),
                )
            elif store_name in _PROFILE_STORES:
                val = await conn.fetchval(
                    "SELECT 1 FROM conductor_profiles WHERE user_id = $1", key
                )
            elif store_name in _SETTINGS_STORES:
                val = await conn.fetchval("SELECT 1 FROM conductor_settings WHERE key = $1", key)
            elif store_name in _POLICY_STORES:
                val = await conn.fetchval(
                    "SELECT 1 FROM conductor_registration_policy WHERE key = $1", key
                )
            else:
                val = await conn.fetchval(
                    "SELECT 1 FROM conductor_kv_records WHERE namespace = $1 AND record_key = $2",
                    store_name,
                    key,
                )
        return val is not None

    async def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
        async with self.pool.acquire() as conn:
            if store_name == "users":
                rows = await conn.fetch("SELECT id AS k, payload FROM conductor_users")
            elif store_name == "sessions":
                rows = await conn.fetch("SELECT token_hash AS k, payload FROM conductor_sessions")
            elif store_name in _PROFILE_STORES:
                rows = await conn.fetch("SELECT user_id AS k, payload FROM conductor_profiles")
            elif store_name in _SETTINGS_STORES:
                rows = await conn.fetch("SELECT key AS k, payload FROM conductor_settings")
            elif store_name in _POLICY_STORES:
                rows = await conn.fetch(
                    "SELECT key AS k, payload FROM conductor_registration_policy"
                )
            else:
                rows = await conn.fetch(
                    "SELECT record_key AS k, payload FROM conductor_kv_records "
                    "WHERE namespace = $1",
                    store_name,
                )
        key_type: type[str] = StoredSessionTokenHash if store_name == "sessions" else str
        return [(key_type(row["k"]), _payload_to_json_str(row["payload"])) for row in rows]

    async def put_model_unique(
        self,
        store_name: str,
        key: str,
        model: BaseModel,
        unique_fields: tuple[str, ...],
    ) -> bool:
        data = model.model_dump_json()
        async with self.pool.acquire() as conn:
            try:
                async with conn.transaction():
                    if store_name == "users" and "username" in unique_fields:
                        username = str(model.username)
                        existing = await conn.fetchrow(
                            "SELECT id FROM conductor_users WHERE LOWER(username) = LOWER($1)",
                            username,
                        )
                        if existing is not None and str(existing["id"]) != key:
                            raise _ConflictRollback
                    await self._put_raw_conn(conn, store_name, key, data)
            except _ConflictRollback:
                return False
        return True

    async def put_model_if_unique(
        self,
        store_name: str,
        key: str,
        model: BaseModel,
        field_name: str,
    ) -> bool:
        data = model.model_dump_json()
        if store_name == "users" and field_name == "username":
            return await self.put_raw_if_absent(store_name, key, data)
        return await self.put_raw_if_absent(store_name, key, data)

    async def put_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str, str]],
    ) -> bool:
        """Atomically insert claims and records in one PostgreSQL transaction."""
        if not claims or not records:
            raise ValueError("an atomic claim transaction needs claims and records")
        async with self.pool.acquire() as conn:
            try:
                async with conn.transaction():
                    for store_name, key, value in claims:
                        inserted = await self._put_raw_if_absent_conn(conn, store_name, key, value)
                        if not inserted:
                            raise _ConflictRollback
                    for store_name, key, value in records:
                        inserted = await self._put_raw_if_absent_conn(conn, store_name, key, value)
                        if not inserted:
                            raise _ConflictRollback
            except _ConflictRollback:
                return False
        return True

    async def delete_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str]],
    ) -> bool:
        """Atomically delete matching username claims and their account rows."""
        if not claims or not records:
            raise ValueError("an atomic claim rollback needs claims and records")
        async with self.pool.acquire() as conn:
            try:
                async with conn.transaction():
                    for store_name, key, expected_user_id in claims:
                        raw = await self._get_raw_conn(conn, store_name, key)
                        if raw is None:
                            raise _ConflictRollback
                        try:
                            claim = json.loads(raw)
                        except (TypeError, json.JSONDecodeError):
                            raise _ConflictRollback from None
                        if not isinstance(claim, dict) or claim.get("user_id") != expected_user_id:
                            raise _ConflictRollback
                    for store_name, key, _ in claims:
                        await self._delete_conn(conn, store_name, key)
                    for store_name, key in records:
                        await self._delete_conn(conn, store_name, key)
            except _ConflictRollback:
                return False
        return True

    async def prune_expired_sessions(self, now_epoch: float | None = None) -> int:
        """Delete expired session rows from ``conductor_sessions``."""
        cutoff = datetime.now(UTC).timestamp() if now_epoch is None else now_epoch
        async with self.pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM conductor_sessions WHERE expires_at <= $1", cutoff
            )
        if isinstance(result, str) and result.startswith("DELETE "):
            try:
                return int(result.split()[1])
            except (IndexError, ValueError):
                return 0
        return 0

    @staticmethod
    def _jsonb_payload(raw: object) -> dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                return {}
            return parsed if isinstance(parsed, dict) else {}
        return {}

    async def get_session_with_user(
        self, session_key: str
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Load session and user payloads in one joined query (auth hot path)."""
        if not session_key:
            return None
        token_hash = session_token_hash(session_key)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT s.payload AS session_payload, u.payload AS user_payload "
                "FROM conductor_sessions s "
                "JOIN conductor_users u ON u.id = s.user_id "
                "WHERE s.token_hash = $1",
                token_hash,
            )
        if row is None:
            return None
        session_payload = self._jsonb_payload(row["session_payload"])
        user_payload = self._jsonb_payload(row["user_payload"])
        if not session_payload or not user_payload:
            return None
        return session_payload, user_payload

    async def touch_session_activity(
        self,
        session_key: str,
        *,
        activity_epoch: float,
        activity_iso: str,
        expires_at: float,
        previous_activity_cutoff_epoch: float,
    ) -> bool:
        """Conditionally slide ``last_activity_at`` without a read-modify-write round trip."""
        if not session_key:
            return False
        token_hash = session_token_hash(session_key)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE conductor_sessions "
                "SET last_activity_at = $2, "
                "payload = jsonb_set(payload, '{last_activity_at}', to_jsonb($3::text), true), "
                "expires_at = $4, updated_at = now() "
                "WHERE token_hash = $1 AND last_activity_at < $5 "
                "RETURNING token_hash",
                token_hash,
                activity_epoch,
                activity_iso,
                expires_at,
                previous_activity_cutoff_epoch,
            )
        return row is not None

    async def delete_session(self, session_key: str) -> None:
        """Remove one session row by opaque cookie value."""
        if not session_key:
            return
        await self.delete("sessions", session_key)

    def as_sync_store(
        self, *, loop: asyncio.AbstractEventLoop | None = None
    ) -> _SyncPostgresPersistedAdapter:
        """Return a synchronous ``PersistedStore``-compatible facade for sync callers."""
        return _SyncPostgresPersistedAdapter(self, loop=loop)


class _SyncPostgresPersistedAdapter:
    """Sync facade over ``PostgresConductorBackend`` for ``ModelStore`` / ``JsonStore``."""

    def __init__(
        self,
        backend: PostgresConductorBackend,
        *,
        loop: asyncio.AbstractEventLoop | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._backend = backend
        self._loop = loop
        self._timeout = timeout

    @property
    def backend_kind(self) -> str:
        return "postgres"

    @property
    def bypass_local_cache(self) -> bool:
        return True

    def _run(self, coro: Any) -> Any:
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                coro.close()
                raise RuntimeError(
                    "Sync PostgresConductorBackend adapter called on the running event loop; "
                    "offload with asyncio.to_thread or await PostgresConductorBackend directly"
                )
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=self._timeout)
        if loop is not None and not loop.is_closed():
            return loop.run_until_complete(coro)
        return asyncio.run(coro)

    def initialize(self) -> None:
        self._run(self._backend.initialize())

    def put(self, store_name: str, key: str, model: BaseModel) -> None:
        self._run(self._backend.put_raw(store_name, key, model.model_dump_json()))

    def put_model_unique(
        self,
        store_name: str,
        key: str,
        model: BaseModel,
        unique_fields: tuple[str, ...],
    ) -> bool:
        return bool(
            self._run(self._backend.put_model_unique(store_name, key, model, unique_fields))
        )

    def put_model_if_unique(
        self,
        store_name: str,
        key: str,
        model: BaseModel,
        field_name: str,
    ) -> bool:
        return bool(
            self._run(self._backend.put_model_if_unique(store_name, key, model, field_name))
        )

    def get(self, store_name: str, key: str, model_class: type[T]) -> T | None:
        raw = self._run(self._backend.get_raw(store_name, key))
        if raw is None:
            return None
        return model_class.model_validate_json(raw)

    def delete(self, store_name: str, key: str) -> None:
        self._run(self._backend.delete(store_name, key))

    def contains(self, store_name: str, key: str) -> bool:
        return bool(self._run(self._backend.contains(store_name, key)))

    def list_all(self, store_name: str, model_class: type[T]) -> list[T]:
        rows = self._run(self._backend.list_all_raw(store_name))
        return [model_class.model_validate_json(raw) for _, raw in rows]

    def put_raw(self, store_name: str, key: str, json_str: str) -> None:
        self._run(self._backend.put_raw(store_name, key, json_str))

    def put_raw_if_absent(self, store_name: str, key: str, json_str: str) -> bool:
        return bool(self._run(self._backend.put_raw_if_absent(store_name, key, json_str)))

    def put_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str, str]],
    ) -> bool:
        return bool(self._run(self._backend.put_raw_with_unique_claims(claims, records)))

    def delete_raw_with_unique_claims(
        self,
        claims: list[tuple[str, str, str]],
        records: list[tuple[str, str]],
    ) -> bool:
        return bool(self._run(self._backend.delete_raw_with_unique_claims(claims, records)))

    def get_raw(self, store_name: str, key: str) -> str | None:
        raw = self._run(self._backend.get_raw(store_name, key))
        return str(raw) if raw is not None else None

    def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
        return list(self._run(self._backend.list_all_raw(store_name)))


__all__ = [
    "ConductorStateBackend",
    "PostgresConductorBackend",
    "SqliteConductorBackend",
    "StoredSessionTokenHash",
    "is_postgres_url",
    "resolve_conductor_database_url",
    "resolve_redis_url",
    "session_token_hash",
]
