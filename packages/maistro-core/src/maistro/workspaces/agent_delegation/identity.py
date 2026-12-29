"""Stable delegated agent IDs and the authority record attached to each (#3372).

An ID reads ``maistro-agent:{user}:{workspace}:{type}:{uuid}``. Unsafe bytes in
a part are escaped as ``_XX``, so a separator inside a user or Workspace id
cannot shift the fields and the ID survives one URL path segment unchanged. An empty
Workspace part names the user's persistent agent above all Workspaces.

The ID carries identity only. What the agent may do lives in the
:class:`DelegatedAgent` record, and the text of an ID grants nothing.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_serializer, model_validator

AGENT_ID_PREFIX = "maistro-agent:"
RUN_PERMISSION = "run"
_MAX_PART = 256


class AgentKind(StrEnum):
    PERSISTENT = "persistent"
    TASK = "task"


_SAFE = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-.")


def _encode(part: str) -> str:
    return "".join(chr(b) if b in _SAFE else f"_{b:02X}" for b in part.encode())


def _decode(part: str) -> str:
    raw = re.sub(rb"_([0-9A-F]{2})", lambda m: bytes.fromhex(m[1].decode()), part.encode())
    return raw.decode()


def _require_part(part: str, name: str) -> None:
    if not part.strip() or part != part.strip() or len(part) > _MAX_PART or "\x00" in part:
        raise ValueError(f"agent ID {name} must be a non-blank id of at most {_MAX_PART} chars")


@dataclass(frozen=True)
class AgentId:
    """The parsed parts of one delegated agent ID."""

    user_id: str
    workspace_id: str | None
    kind: AgentKind
    uid: str

    def __post_init__(self) -> None:
        _require_part(self.user_id, "user")
        if self.workspace_id is not None:
            _require_part(self.workspace_id, "workspace")
        elif self.kind is not AgentKind.PERSISTENT:
            raise ValueError("only a persistent agent can exist outside a Workspace")
        if uuid.UUID(self.uid).hex != self.uid:
            raise ValueError("agent ID uuid must be 32 lowercase hex characters")

    @classmethod
    def mint(cls, user_id: str, workspace_id: str | None, kind: AgentKind) -> AgentId:
        return cls(user_id, workspace_id, kind, uuid.uuid4().hex)

    @classmethod
    def parse(cls, value: str) -> AgentId:
        """Parse a canonical ID; any other spelling is refused."""
        parts = value.split(":") if value.startswith(AGENT_ID_PREFIX) else []
        if len(parts) != 5:
            raise ValueError("not a delegated agent ID")
        _, user, workspace, kind, uid = parts
        parsed = cls(_decode(user), _decode(workspace) or None, AgentKind(kind), uid)
        if str(parsed) != value:
            raise ValueError("delegated agent ID is not in canonical form")
        return parsed

    def __str__(self) -> str:
        workspace = _encode(self.workspace_id or "")
        return f"{AGENT_ID_PREFIX}{_encode(self.user_id)}:{workspace}:{self.kind.value}:{self.uid}"


def is_agent_id(value: str) -> bool:
    """Whether ``value`` claims the reserved namespace, valid or not."""
    return value.strip().lower().startswith(AGENT_ID_PREFIX)


_Name = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
_Names = Annotated[frozenset[_Name], Field(max_length=128)]


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    amount_minor: int = Field(ge=0, le=10**15)
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    def covers(self, other: Budget) -> bool:
        return other.currency == self.currency and other.amount_minor <= self.amount_minor


class DelegationLimits(BaseModel):
    """Everything about a delegated agent that may change without changing its ID.

    An empty set allows nothing, ``budget`` of ``None`` allows no spending, and
    ``expires_at`` of ``None`` sets no fixed end.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    permissions: _Names = frozenset()
    resources: _Names = frozenset()
    tools: _Names = frozenset()
    memory_read: _Names = frozenset()
    memory_write: _Names = frozenset()
    #: Actions that need the user's approval even though they are permitted.
    approvals: _Names = frozenset()
    budget: Budget | None = None
    may_delegate: bool = False
    expires_at: AwareDatetime | None = None

    @field_serializer(
        "permissions", "resources", "tools", "memory_read", "memory_write", "approvals"
    )
    def _sorted(self, names: frozenset[str]) -> list[str]:
        return sorted(names)

    def expired(self, now: datetime) -> bool:
        return self.expires_at is not None and now >= self.expires_at

    def excess_over(self, parent: DelegationLimits) -> list[str]:
        """Name each way these limits reach beyond ``parent``."""
        mine, theirs = self._grants(), parent._grants()
        excess = [name for name, held in mine.items() if not held <= theirs[name]]
        if not (parent.approvals & self.permissions) <= self.approvals:
            excess.append("approvals")
        if self._overspends(parent):
            excess.append("budget")
        if parent.expires_at is not None and (
            self.expires_at is None or self.expires_at > parent.expires_at
        ):
            excess.append("expires_at")
        return excess

    def _grants(self) -> dict[str, frozenset[str]]:
        return {
            "permissions": self.permissions,
            "resources": self.resources,
            "tools": self.tools,
            "memory_read": self.memory_read,
            "memory_write": self.memory_write,
        }

    def _overspends(self, parent: DelegationLimits) -> bool:
        if self.budget is None or self.budget.amount_minor == 0:
            return False
        return parent.budget is None or not parent.budget.covers(self.budget)


class DelegatedAgent(BaseModel):
    """One delegated agent: its fixed identity and its current limits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str
    user_id: str
    workspace_id: str | None
    kind: AgentKind
    parent_agent_id: str | None = None
    task_id: _Name | None = None
    limits: DelegationLimits = DelegationLimits()
    revision: int = Field(default=1, ge=1)
    created_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    retired_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _consistent(self) -> DelegatedAgent:
        parsed = AgentId.parse(self.agent_id)
        if (parsed.user_id, parsed.workspace_id, parsed.kind) != (
            self.user_id,
            self.workspace_id,
            self.kind,
        ):
            raise ValueError("agent ID does not match the record")
        if (self.workspace_id is None) != (self.parent_agent_id is None):
            raise ValueError("every agent inside a Workspace has a parent, and only those")
        if (self.kind is AgentKind.TASK) != (self.task_id is not None):
            raise ValueError("a task agent, and only a task agent, names a task")
        return self


class AgentNotFound(LookupError):
    """No such agent for this caller; foreign and unknown agents look alike."""


class AgentRevisionConflict(Exception):
    """The record changed since the caller read it."""


__all__ = [
    "AGENT_ID_PREFIX",
    "RUN_PERMISSION",
    "AgentId",
    "AgentKind",
    "AgentNotFound",
    "AgentRevisionConflict",
    "Budget",
    "DelegatedAgent",
    "DelegationLimits",
    "is_agent_id",
]
