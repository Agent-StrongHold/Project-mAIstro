"""Durable User records over the deployment's SQLite database.

Same convention as `goals/sqlite_store.py`: an injected ``aiosqlite``
connection, plain typed columns for everything that filters or orders, a JSON
payload column the model round-trips through, and an ``ensure_schema()`` under
the shared ``serialized_schema_upgrade`` discipline. The PostgreSQL table comes
from Alembic migration ``082_users_and_session_owners``; this store owns the SQLite DDL, and
``tests/users/test_user_schema_parity.py`` holds the two descriptions of the
same table to one dialect-neutral spec so they cannot drift.

One table, ``canonical_users``: identity, the case-folded uniqueness key, the
lifecycle state, and the payload. Uniqueness is the database's (a UNIQUE
constraint on ``username_key``; an ``IntegrityError`` is translated to
``UsernameTaken`` by inspecting the failed statement's columns) and lifecycle
is the guarded ``UPDATE ... WHERE status = 'active'`` — so the concurrency
story is the row, not only the operation lock's turn order.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from maistro.runs.evidence_json import json_of, model_of_json
from maistro.security.passwords import equal_cost_verify, hash_password, needs_rehash
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade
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
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS canonical_users (
    id TEXT PRIMARY KEY,
    username_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_canonical_users_status ON canonical_users (status);
"""


def _integrity_error() -> type[Exception]:
    """sqlite3's constraint error, resolved where the SQLite path runs."""
    import sqlite3

    err: type[Exception] = sqlite3.IntegrityError
    return err


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SqliteUserStore(UserStore):
    """The durable twin over one ``aiosqlite`` connection.

    One connection, one operation lock: read-guard-write stays one operation
    for ordinary callers. Uniqueness and lifecycle are *also* expressed in the
    DDL and the guarded statements, so a refusal is the row's state and not
    only the lock's turn order.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        """Create the User table if the database does not have it yet."""
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            await self._conn.commit()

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
        async with self._lock:
            try:
                await self._conn.execute(
                    """INSERT INTO canonical_users (id, username_key, status, created_at, payload)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        user.id,
                        user.username_key,
                        str(user.status),
                        user.created_at.isoformat(),
                        json_of(user),
                    ),
                )
            except _integrity_error() as exc:
                # A refused insert leaves the driver's implicit write
                # transaction open. Roll back before raising so the next
                # writer on this connection can start its own transaction.
                await self._conn.rollback()
                message = str(exc)
                if "username_key" in message:
                    raise UsernameTaken(user.username_key) from exc
                if "id" in message:
                    raise UserError(f"user id {user.id!r} already exists") from exc
                raise
            await self._conn.commit()
        return user

    async def get(self, user_id: str) -> User | None:
        async with self._lock:
            return await self._load(user_id)

    async def _load(self, user_id: str) -> User | None:
        """Read one User. The caller holds ``_lock``."""
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_users WHERE id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        return None if row is None else model_of_json(User, row[0])

    async def get_by_username(self, username: str) -> User | None:
        from maistro.users.model import normalize_username

        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT payload FROM canonical_users WHERE username_key = ?",
                (normalize_username(username),),
            )
            row = await cursor.fetchone()
        return None if row is None else model_of_json(User, row[0])

    async def list_users(self, *, limit: int = 100, offset: int = 0) -> list[User]:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM canonical_users
                   ORDER BY created_at, id LIMIT ? OFFSET ?""",
                (limit, offset),
            )
            rows = await cursor.fetchall()
        return [model_of_json(User, r[0]) for r in rows]

    async def authenticate(self, username: str, password: str) -> User:
        user = await self.get_by_username(username)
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
        async with self._lock:
            user = await self._load(user_id)
            if user is None:
                raise UserNotFound(user_id)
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
            await self._conn.execute(
                """UPDATE canonical_users SET status = ?, payload = ? WHERE id = ?""",
                (str(status), json_of(updated), user.id),
            )
            await self._conn.commit()
        return updated

    async def delete(self, user_id: str) -> None:
        async with self._lock:
            cursor = await self._conn.execute(
                "DELETE FROM canonical_users WHERE id = ?", (user_id,)
            )
            await self._conn.commit()
            if cursor.rowcount == 0:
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

        The read and the write share the lock, so a password change and a
        settings change cannot each rewrite a snapshot taken before the other
        landed.
        """
        updated: User | None = None
        async with self._lock:
            current = await self._load(user_id)
            if current is not None and current.is_active:
                updated = mutate(current).model_copy(update={"updated_at": _utcnow()})
                cursor = await self._conn.execute(
                    """UPDATE canonical_users
                       SET status = ?, payload = ?
                       WHERE id = ? AND status = 'active'""",
                    (str(updated.status), json_of(updated), updated.id),
                )
                await self._conn.commit()
                if cursor.rowcount == 0:
                    updated = None
        if updated is not None:
            return updated
        # Re-read outside the lock: ``get`` takes the same non-reentrant lock.
        await self._require_active(user_id)
        raise UserNotFound(user_id)


__all__ = ["SqliteUserStore"]
