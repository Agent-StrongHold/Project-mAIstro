"""The User store: one protocol, one conformance suite, three backends.

As with Goals: the in-memory store is the reference — the definition of the
contract — and the SQLite and PostgreSQL stores are its durable twins over the
deployment's existing database. All three run the same conformance suite
(``tests/users/test_user_store_conformance.py``), so "the durable stores
behave like the reference" is a comparison, not a docstring assertion.

The store owns **identity and the local credential**. Two rules shape every
method:

- **Username uniqueness is case-insensitive** and enforced under the backend's
  own atomicity (a unique constraint on the durable twins, a check under the
  lock here). Two concurrent ``create`` calls for the same name leave exactly
  one winner.
- **Authentication is equal-cost.** :meth:`UserStore.authenticate` verifies
  against a decoy hash when the username is unknown, so an unknown user and a
  wrong password take the same time — a login door that answers faster for
  names that do not exist is an account-enumeration oracle
  (``maistro.security.passwords.equal_cost_verify``).

A ``disabled``/``deleted`` User is still returned by reads (the row and its
attributions survive) but :meth:`authenticate` refuses it, and every mutation
except :meth:`set_status` refuses it too — reactivation is the only way back.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from maistro.security.passwords import equal_cost_verify, hash_password, needs_rehash
from maistro.users.model import (
    InvalidCredentials,
    User,
    UserDisabled,
    UserError,
    UsernameTaken,
    UserNotFound,
    UserStatus,
    normalize_username,
)


@runtime_checkable
class UserStore(Protocol):
    """Durable home of canonical Users (`maistro.users`, identity owner)."""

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
        """Create an active User. ``password`` is hashed before it is stored;
        ``None`` leaves the account credential-less (an OIDC-only or invited
        user). ``user_id`` lets a crash-surviving caller name the identity up
        front, the same way ``create_goal`` does.

        Raises :class:`UsernameTaken` when the normalized name is already an
        account, and never reveals whether the existing account is active.
        """
        ...

    async def get(self, user_id: str) -> User | None:
        """The User with this id in any status, or ``None``."""
        ...

    async def get_by_username(self, username: str) -> User | None:
        """The User owning this username (case-insensitive), or ``None``."""
        ...

    async def list_users(self, *, limit: int = 100, offset: int = 0) -> list[User]:
        """Users, oldest-created first with id as the tie-breaker."""
        ...

    async def authenticate(self, username: str, password: str) -> User:
        """Verify the credential and return the User.

        Equal-cost for unknown-user and wrong-password. Raises
        :class:`InvalidCredentials` for either — the same exception with the
        same message — and :class:`UserDisabled` when the credential is right
        but the account is not ``active``: a person holding the correct
        password is told *why* they are out, an attacker is not told the
        account exists.
        """
        ...

    async def set_password(self, user_id: str, password: str) -> User:
        """Replace the credential. Refuses a non-active User."""
        ...

    async def update_settings(self, user_id: str, settings: dict[str, Any]) -> User:
        """Replace the settings document whole. Refuses a non-active User."""
        ...

    async def update_profile(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        email: str | None = None,
    ) -> User:
        """Edit display fields; ``None`` leaves a field unchanged."""
        ...

    async def set_status(self, user_id: str, status: UserStatus) -> User:
        """Move the lifecycle. The one mutation a non-active User accepts, so
        ``disabled`` is reversible and ``deleted`` stays terminal."""
        ...

    async def delete(self, user_id: str) -> None:
        """Remove the row entirely. Destructive and rarely right: prefer
        ``set_status(DELETED)`` so attributions survive. Raises
        :class:`UserNotFound` for a missing id."""
        ...


class InMemoryUserStore:
    """Reference User store: the contract the durable twins are held to."""

    def __init__(self) -> None:
        self._users: dict[str, User] = {}
        self._by_username: dict[str, str] = {}
        self._lock = asyncio.Lock()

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
            if user.username_key in self._by_username:
                raise UsernameTaken(user.username_key)
            if user.id in self._users:
                raise UserError(f"user id {user.id!r} already exists")
            self._users[user.id] = user
            self._by_username[user.username_key] = user.id
        return user

    async def get(self, user_id: str) -> User | None:
        return self._users.get(user_id)

    async def get_by_username(self, username: str) -> User | None:
        uid = self._by_username.get(normalize_username(username))
        return None if uid is None else self._users.get(uid)

    async def list_users(self, *, limit: int = 100, offset: int = 0) -> list[User]:
        ordered = sorted(self._users.values(), key=lambda u: (u.created_at, u.id))
        return ordered[offset : offset + limit]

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
        hashed = hash_password(password)
        return await self._update_active(
            user_id, lambda current: current.model_copy(update={"password_hash": hashed})
        )

    async def update_settings(self, user_id: str, settings: dict[str, Any]) -> User:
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
            user = self._require(user_id)
            if user.status is status:
                return user
            now = datetime.now(UTC)
            updated = user.model_copy(
                update={
                    "status": status,
                    "deactivated_at": None if status is UserStatus.ACTIVE else now,
                    "updated_at": now,
                }
            )
            self._users[user.id] = updated
            return updated

    async def delete(self, user_id: str) -> None:
        async with self._lock:
            user = self._users.pop(user_id, None)
            if user is None:
                raise UserNotFound(user_id)
            self._by_username.pop(user.username_key, None)

    # -- internals ---------------------------------------------------------

    def _require(self, user_id: str) -> User:
        user = self._users.get(user_id)
        if user is None:
            raise UserNotFound(user_id)
        return user

    def _require_active(self, user_id: str) -> User:
        user = self._require(user_id)
        if not user.is_active:
            raise UserDisabled(user.id, user.status)
        return user

    async def _update_active(self, user_id: str, mutate: Callable[[User], User]) -> User:
        """Apply ``mutate`` to the User as it is stored now.

        The read and the write share the lock, so two overlapping mutations
        cannot each rewrite a snapshot taken before the other landed.
        """
        async with self._lock:
            current = self._require_active(user_id)
            updated = mutate(current)
            self._users[user_id] = updated
            return updated


__all__ = [
    "InMemoryUserStore",
    "InvalidCredentials",
    "UserDisabled",
    "UserError",
    "UserNotFound",
    "UserStore",
    "UsernameTaken",
]
