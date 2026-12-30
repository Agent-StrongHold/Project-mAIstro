"""The canonical User model (`maistro.users`).

A User is the human principal every per-person fact in the product hangs off
of: Workspace memberships, chat sessions, decision preferences, user-model
memories, Goals they author, Runs they admit. Until this module existed each
of those carried an opaque ``user_id: str`` that nothing owned — a foreign key
with no referenced table. This is that table's model.

Deliberate boundaries:

- **Identity, not authentication mechanism.** The User record names a person
  and their lifecycle. *How* they prove it (password, OIDC, invite) is a
  concern of the auth layer; this model carries only the password hash the
  local-auth path needs, and never serializes it (``public()`` strips it).
- **A disabled User is revoked, not deleted.** ``status`` is the one switch
  every authorized seam reads; ``deleted`` keeps the row so the audit trail,
  the authored Goals and the memberships stay attributable. Nothing is
  cascaded away on deactivation — the point of ``disabled`` is that
  reactivation does not resurrect a stranger.
- **Settings, not learned preferences.** ``settings`` holds the things a
  person explicitly chooses — theme, default Workspace, notification
  defaults — as one document read with the user on every request. The
  *learned* decision preferences (per-``DecisionFamily`` Linear-TS heads
  trained from corrections, ``maistro.decisions``) are a different thing with
  their own lifecycle — a versioned posterior plus an append-only feedback
  log, refit on a cadence — and live in ``decision_preference_heads`` keyed on
  this record's ``id``. Conflating the two would put a trained model's
  concurrency and refit rules on a settings document, or hide a person's
  explicit choices inside a posterior. ``settings`` is the former only.
- ``username`` is unique case-insensitively (``normalize_username``): two
  accounts differing only in case would otherwise be indistinguishable at
  the login door, which is an account-takeover shape, not a convenience.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


def normalize_username(username: str) -> str:
    """The canonical form a username is stored and compared under.

    Case-folded and whitespace-stripped. Stored alongside the display form
    the user typed so ``alice`` and ``Alice`` are one account while the UI
    still shows what was entered.
    """
    return username.strip().casefold()


class UserStatus(enum.StrEnum):
    """The account lifecycle. Only ``ACTIVE`` may authenticate or act."""

    ACTIVE = "active"
    DISABLED = "disabled"
    DELETED = "deleted"


class User(BaseModel):
    """One human principal. ``id`` is the stable key every other record's
    ``user_id`` names; it never changes for the life of the account."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=_new_id)
    username: str
    #: Case-folded key the uniqueness constraint is on. Derived by the
    #: validator, never trusted from the caller.
    username_key: str = ""
    display_name: str = ""
    email: str | None = None
    #: Platform role. ``admin`` is the break-glass account; ordinary users are
    #: ``member``. Workspace-level authority lives on WorkspaceMembership,
    #: not here.
    role: str = "member"
    #: Explicit permission grants, stored as data rather than inferred from a
    #: hardcoded superuser rule. Workspace-scoped authority still lives on
    #: WorkspaceMembership; these are the platform-level actions the User may
    #: request when elevating for a task.
    permissions: list[str] = Field(default_factory=list)
    status: UserStatus = UserStatus.ACTIVE
    #: Explicit, person-chosen settings (UI theme, default Workspace, notification
    #: defaults). A mapping; schema belongs to the consumer. NOT the learned
    #: decision preferences — those are versioned TS heads in
    #: ``decision_preference_heads`` keyed on this record's ``id``.
    settings: dict[str, Any] = Field(default_factory=dict)
    #: Argon2 hash for the local password door. Never serialized by
    #: ``public()``; only the store's credential methods read it.
    password_hash: str | None = Field(default=None, repr=False)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    #: Set when the account left ``active``; ``None`` while active.
    deactivated_at: datetime | None = None

    @field_validator("username")
    @classmethod
    def _username_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("username must not be blank")
        return value

    @model_validator(mode="before")
    @classmethod
    def _derive_username_key(cls, data: Any) -> Any:
        # Always derived from the ``username`` being set; a caller-supplied
        # value is overwritten so the uniqueness key cannot be forged to
        # collide with — or dodge — another account. ``mode="before"`` on the
        # whole mapping is the one place both fields are visible together
        # before pydantic freezes the instance.
        if isinstance(data, dict):
            username = data.get("username")
            if isinstance(username, str):
                data["username_key"] = normalize_username(username)
        return data

    @field_validator("role")
    @classmethod
    def _role_known(cls, value: str) -> str:
        if value not in ("member", "admin"):
            raise ValueError(f"role must be 'member' or 'admin', got {value!r}")
        return value

    @property
    def is_active(self) -> bool:
        return self.status is UserStatus.ACTIVE

    def public(self) -> dict[str, Any]:
        """The user as a client may see them: every field except the hash.

        ``mode="json"`` so datetimes are ISO strings; the password hash is
        dropped rather than nulled so no client ever learns the field exists.
        """
        data = self.model_dump(mode="json")
        data.pop("password_hash", None)
        return data


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class UserError(Exception):
    """Base for every User store refusal."""


class UserNotFound(UserError, KeyError):
    """No User with that id — or it is not visible to this store call."""


class UsernameTaken(UserError, ValueError):
    """The normalized username already belongs to an account."""

    def __init__(self, username_key: str) -> None:
        super().__init__(f"username {username_key!r} is already taken")
        self.username_key = username_key


class UserDisabled(UserError):
    """The account exists but is not ``active``; it may not authenticate."""

    def __init__(self, user_id: str, status: UserStatus) -> None:
        super().__init__(f"user {user_id} is {status}")
        self.user_id = user_id
        self.status = status


class InvalidCredentials(UserError):
    """The presented credential does not match. Carries no detail on purpose:
    the login door answers unknown-user and wrong-password identically."""


__all__ = [
    "InvalidCredentials",
    "User",
    "UserDisabled",
    "UserError",
    "UserNotFound",
    "UserStatus",
    "UsernameTaken",
    "normalize_username",
]
