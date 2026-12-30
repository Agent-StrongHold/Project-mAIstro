"""PostgreSQL persistence for the canonical User.

The durable twin of `sqlite_store.py` and of `InMemoryUserStore`, run against
the same conformance suite. For a managed deployment the table comes from
Alembic migration ``082_users_and_session_owners``; ``ensure_user_schema`` mirrors that DDL for
tests and single-command dev runs the way ``ensure_goal_schema`` mirrors
migration 063 — a database that never ran the chain still gets the real
durable table, never a substitute schema nobody migrates. The two DDL sources
are held to one catalogue by
``packages/maistro-core/tests/users/test_user_pg_schema_agreement.py``.

Layout follows the other canonical stores: the columns every read filters or
constrains on are real columns (``id``, ``username_key``, ``status``,
``created_at``), and the whole record rides in ``payload JSONB`` so a new
User field is a model change, not a migration.

Two rules are enforced by the database rather than by a check-then-write:

- **Username uniqueness** is a UNIQUE constraint on ``username_key``. A lost
  insert-after-check race surfaces as ``UniqueViolationError`` and is
  translated to :class:`UsernameTaken` by matching the constraint name, so a
  violation on any *other* constraint keeps its own identity.
- **Lifecycle is a guard on the UPDATE**: every mutation except
  ``set_status`` is ``... WHERE id = $1 AND status = 'active'``. A zero
  rowcount re-reads the row once — gone is :class:`UserNotFound`, still
  present is :class:`UserDisabled` — the same refusal a sequential call gets.

The password hash lives in ``payload`` like every other field. It is never
selected into a client response: :meth:`PgUserStore` returns ``User`` models
and callers serialize through ``User.public()``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from maistro.runs.evidence_json import json_of, model_of
from maistro.security.passwords import equal_cost_verify, hash_password, needs_rehash
from maistro.users.model import (
    InvalidCredentials,
    User,
    UserDisabled,
    UserError,
    UsernameTaken,
    UserNotFound,
    UserStatus,
)
from maistro.users.store import UserStore

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

#: The table the PostgreSQL User store answers through. Migration 082 owns its
#: DDL for managed deployments; ``_PG_SCHEMA`` below mirrors it.
USERS_PG_TABLES: Final = ("canonical_users",)

#: Matched against ``UniqueViolationError.constraint_name`` so the
#: insert-after-check race is translated into the domain error it means.
USERNAME_CONSTRAINT = "canonical_users_username_key_key"
USERS_PK_CONSTRAINT = "canonical_users_pkey"

#: The User table's DDL, mirroring ``alembic/versions/082_users_and_session_owners.py``
#: statement for statement (same discipline as goals/pg_store.py).
_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS canonical_users (
    id TEXT PRIMARY KEY,
    username_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_canonical_users_status ON canonical_users (status);
"""

#: Advisory-lock namespace for ``ensure_user_schema``. Distinct from the Goal
#: and event stores' keys: any two processes running it must agree, and no
#: unrelated lock in this database should pick it.
_SCHEMA_LOCK_KEY = 0x7573_6572  # "user"


async def ensure_user_schema(pool: asyncpg.Pool) -> None:
    """Create the User table when the database does not have it.

    Idempotent and safe to call concurrently: ``CREATE TABLE IF NOT EXISTS``
    is not serialised, so two workers that both see the table as absent can
    both run the DDL and one loses with a ``pg_type`` unique violation. A
    transaction-scoped advisory lock serialises them and is released when the
    transaction ends, including by crash.
    """
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_KEY
        )  # pi-lens-ignore: python-sql-injection -- static SQL; key bound as $1
        await conn.execute(
            _PG_SCHEMA
        )  # pi-lens-ignore: python-sql-injection -- static schema constant; no interpolation


def _unique_violation() -> type[Exception]:
    """The asyncpg uniqueness error, imported where the PostgreSQL path runs.

    The module imports ``asyncpg`` only for typing, so the exception class is
    resolved lazily: SQLite and in-memory deployments never pay for it.
    """
    from asyncpg.exceptions import UniqueViolationError

    violation: type[Exception] = UniqueViolationError
    return violation


def _utcnow() -> datetime:
    return datetime.now(UTC)


class PgUserStore(UserStore):
    """The PostgreSQL User store. One pool; uniqueness and lifecycle are
    enforced by the database, not by a check-then-write."""

    async def ensure_schema(self) -> None:
        """Create the User table if the database does not have it."""
        await ensure_user_schema(self._pool)

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create(
        self,
        *,
        username: str,
        password: str | None = None,
        display_name: str = "",
        email: str | None = None,
        role: str = "member",
        permissions: list[str] | None = None,
        settings: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> User:
        user = User(
            id=user_id or User.model_fields["id"].get_default(call_default_factory=True),
            username=username,
            display_name=display_name,
            email=email,
            role=role,
            permissions=list(permissions or []),
            settings=dict(settings or {}),
            password_hash=hash_password(password) if password is not None else None,
        )
        async with self._pool.acquire() as conn:
            try:
                await conn.execute(  # pi-lens-ignore: python-sql-injection -- static INSERT; every value is bound
                    """INSERT INTO canonical_users (id, username_key, status, created_at, payload)
                       VALUES ($1, $2, $3, $4, $5::text::jsonb)""",
                    user.id,
                    user.username_key,
                    str(user.status),
                    user.created_at,
                    json_of(user),
                )
            except _unique_violation() as exc:
                constraint = str(getattr(exc, "constraint_name", "") or "")
                if constraint == USERNAME_CONSTRAINT:
                    raise UsernameTaken(user.username_key) from exc
                if constraint == USERS_PK_CONSTRAINT:
                    raise UserError(f"user id {user.id!r} already exists") from exc
                raise
        return user

    async def get(self, user_id: str) -> User | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow("SELECT payload FROM canonical_users WHERE id = $1", user_id)
        return None if row is None else model_of(User, row["payload"])

    async def get_by_username(self, username: str) -> User | None:
        from maistro.users.model import normalize_username

        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT payload FROM canonical_users WHERE username_key = $1",
                normalize_username(username),
            )
        return None if row is None else model_of(User, row["payload"])

    async def list_users(self, *, limit: int = 100, offset: int = 0) -> list[User]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM canonical_users
                   ORDER BY created_at, id LIMIT $1 OFFSET $2""",
                limit,
                offset,
            )
        return [model_of(User, r["payload"]) for r in rows]

    async def authenticate(self, username: str, password: str) -> User:
        user = await self.get_by_username(username)
        # Equal cost: verify against the real hash or the decoy, never skip.
        if not equal_cost_verify(password, user.password_hash if user else None):
            raise InvalidCredentials("invalid credentials")
        if user is None:  # pragma: no cover - decoy path returns False above
            raise InvalidCredentials("invalid credentials")
        if not user.is_active:
            raise UserDisabled(user.id, user.status)
        if needs_rehash(user.password_hash or ""):
            verified = user.password_hash
            return await self._update_active(
                user.id,
                lambda current: current.model_copy(
                    update={
                        "password_hash": hash_password(password)
                        if current.password_hash == verified
                        else current.password_hash
                    }
                ),
            )
        return user

    async def set_password(self, user_id: str, password: str) -> User:
        await self._require_active(user_id)
        hashed = hash_password(password)
        return await self._update_active(
            user_id, lambda current: current.model_copy(update={"password_hash": hashed})
        )

    async def update_settings(self, user_id: str, settings: dict[str, Any]) -> User:
        await self._require_active(user_id)
        replacement = dict(settings)
        return await self._update_active(
            user_id, lambda current: current.model_copy(update={"settings": replacement})
        )

    async def update_profile(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
    ) -> User:
        await self._require_active(user_id)
        changes: dict[str, Any] = {}
        if display_name is not None:
            changes["display_name"] = display_name
        if email is not None:
            changes["email"] = email
        return await self._update_active(
            user_id, lambda current: current.model_copy(update=changes)
        )

    async def set_status(self, user_id: str, status: UserStatus) -> User:
        # The one unguarded write: set_status is how a non-active User comes back.
        # Re-read under the row lock so this write cannot restore a credential
        # or settings document that changed after the earlier read.
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM canonical_users WHERE id = $1 FOR UPDATE",
                user_id,
            )
            if row is None:
                raise UserNotFound(user_id)
            user = model_of(User, row["payload"])
            if user.status is status:
                return user
            now = _utcnow()
            updated = user.model_copy(
                update={
                    "status": status,
                    "deactivated_at": None if status is UserStatus.ACTIVE else now,
                    "updated_at": now,
                }
            )
            await conn.execute(  # pi-lens-ignore: python-sql-injection -- static UPDATE; every value is bound
                """UPDATE canonical_users
                   SET status = $2, payload = $3::text::jsonb
                   WHERE id = $1""",
                user.id,
                str(status),
                json_of(updated),
            )
        return updated

    async def delete(self, user_id: str) -> None:
        async with self._pool.acquire() as conn:
            rowcount = await conn.execute(
                "DELETE FROM canonical_users WHERE id = $1", user_id
            )  # pi-lens-ignore: python-sql-injection -- id bound as $1
        if rowcount.split()[-1] == "0":
            raise UserNotFound(user_id)

    # -- internals ---------------------------------------------------------

    async def _require(self, user_id: str) -> User:
        user = await self.get(user_id)
        if user is None:
            raise UserNotFound(user_id)
        return user

    async def _require_active(self, user_id: str) -> User:
        user = await self._require(user_id)
        if not user.is_active:
            raise UserDisabled(user.id, user.status)
        return user

    async def _update_active(self, user_id: str, mutate: Callable[[User], User]) -> User:
        """Apply ``mutate`` to the User as it is stored now.

        ``FOR UPDATE`` holds the row for the read and the write, so a password
        change and a settings change cannot each rewrite a snapshot taken
        before the other landed. ``WHERE status = 'active'`` still refuses a
        User that left ``active`` before this transaction took the lock.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM canonical_users WHERE id = $1 FOR UPDATE",
                user_id,
            )
            if row is None:
                raise UserNotFound(user_id)
            current = model_of(User, row["payload"])
            if not current.is_active:
                raise UserDisabled(current.id, current.status)
            updated = mutate(current).model_copy(update={"updated_at": _utcnow()})
            rowcount = await conn.execute(  # pi-lens-ignore: python-sql-injection -- static UPDATE; every value is bound
                """UPDATE canonical_users
                   SET status = $2, payload = $3::text::jsonb
                   WHERE id = $1 AND status = 'active'""",
                updated.id,
                str(updated.status),
                json_of(updated),
            )
            if rowcount.split()[-1] == "0":
                raise UserNotFound(user_id)
            return updated


__all__ = [
    "USERNAME_CONSTRAINT",
    "USERS_PG_TABLES",
    "USERS_PK_CONSTRAINT",
    "PgUserStore",
    "ensure_user_schema",
]
