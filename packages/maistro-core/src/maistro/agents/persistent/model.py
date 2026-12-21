"""The PersistentAgent identity model (`maistro.agents.persistent`).

A PersistentAgent is the durable intelligence identity the persistent-agent
specification names (``docs/architecture/persistent-agent.md`` §3.1): the
thing that survives model changes, server restarts and hibernation while
sessions, workers and execution leases come and go around it. This module
holds the record and its lifecycle rules — the shape every store backend
persists and every conformance leg is held to.

Deliberate boundaries:

- **Identity, not compute.** The agent is durable *state* (§12.6): an
  inactive agent consumes minimal resources and resumes on an authorized
  event. Nothing here owns a process, a worker pool, or a loop — those are
  ``maistro.agents`` runtime concerns, and the worker never becomes a state
  owner.
- **Exactly one authoritative owner, validated at the door.** ``owner`` is
  an :class:`AgentOwner` — ``{type: "user" | "team", id}`` — and the *store*
  validates a ``user`` owner against the canonical ``User``
  (``maistro.users``) before a row is born. A ``team`` owner is
  representable here (the schema is team-compatible per §3.1) but v1 has no
  Team store, so every store *door* refuses it with
  :class:`TeamOwnerUnavailable` — fail closed, never faked.
- **Identity fields are immutable.** ``agent_id``, ``org_id`` and ``owner``
  never change for the life of the record; the store surface exposes no
  path that writes them, and ``set_status`` is the only mutation there is.
  ``configuration_ref`` is deliberately not identity: changing models must
  not reset accumulated intelligence (§3.3), and the configuration pointer
  is exactly the thing a later slice swaps while this record stands.
- **The lifecycle is a v1 subset of §12.5.** The control plane
  distinguishes active, paused, draining, suspended, degraded, hibernating
  and disabled; a v1 store can honor four of them —
  :class:`PersistentAgentStatus`. The remaining states arrive with the
  capabilities that own them (draining with reconciliation drain, suspended
  with the admin action, degraded with the health system), not as rows a
  store cannot yet refuse to misinterpret.
- **Not the conductor's crypto identity.** ``maistro.identity`` (ADR-021)
  holds the conductor's principal, seeds and capability tokens — a
  different concept with a similar name. This record is the ownership and
  lifecycle anchor the spec's identity table defines.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class AgentOwner(BaseModel):
    """The one authoritative owner of a PersistentAgent (§3.1).

    ``type`` is ``"user"`` or ``"team"``: PersonalAgent and TeamAgent are
    owner-type specializations of one architecture, not two models. v1 has
    only user owners — the store refuses a team owner with
    :class:`TeamOwnerUnavailable` — but the record and the schema carry
    both, so team functionality (§13) needs no second architecture.
    """

    model_config = ConfigDict(extra="forbid")

    #: ``"user"`` names the canonical ``User`` (``maistro.users``); ``"team"``
    #: names a team that v1 cannot yet validate, so no store door accepts it.
    type: Literal["user", "team"]
    #: The owning principal's id. Blank is refused: an agent owned by nobody
    #: in particular is the one shape an identity record must not have.
    id: str

    @field_validator("id")
    @classmethod
    def _id_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("owner id must not be blank")
        return value


class PersistentAgentStatus(enum.StrEnum):
    """The v1 lifecycle subset of the §12.5 control-plane states.

    ``DISABLED`` is terminal: the record and its history stay readable and
    attributable, but nothing moves out of disabled — re-enabling an agent
    whose delegated authority and reconciliations were never audited back
    to life is a decision v1 does not make. The full §12.5 set (draining,
    suspended, degraded) lands with the capabilities that own them.
    """

    ACTIVE = "active"
    PAUSED = "paused"
    HIBERNATING = "hibernating"
    DISABLED = "disabled"


#: The legal moves of the v1 lifecycle. ``set_status` refuses anything not
#: named here (same-status is a no-op, not a transition), and nothing leaves
#: ``DISABLED``. Pause stops autonomous activity while the record stays
#: live; hibernation drops to minimal resources and wakes on an authorized
#: event (§12.6) — so both are reachable from ACTIVE, both return to ACTIVE,
#: and they do not convert into each other directly: waking restores
#: activity, pausing suspends it, and an agent that is already suspended or
#: already minimal is moved to the other by passing through ACTIVE, keeping
#: each control-plane intent one unambiguous transition away.
STATUS_TRANSITIONS: Final[dict[PersistentAgentStatus, frozenset[PersistentAgentStatus]]] = {
    PersistentAgentStatus.ACTIVE: frozenset(
        {
            PersistentAgentStatus.PAUSED,
            PersistentAgentStatus.HIBERNATING,
            PersistentAgentStatus.DISABLED,
        }
    ),
    PersistentAgentStatus.PAUSED: frozenset(
        {PersistentAgentStatus.ACTIVE, PersistentAgentStatus.DISABLED}
    ),
    PersistentAgentStatus.HIBERNATING: frozenset(
        {PersistentAgentStatus.ACTIVE, PersistentAgentStatus.DISABLED}
    ),
    PersistentAgentStatus.DISABLED: frozenset(),
}


def is_legal_transition(current: PersistentAgentStatus, target: PersistentAgentStatus) -> bool:
    """Whether ``set_status`` may move a record from ``current`` to
    ``target``. Same-status is not a move — the stores treat it as an
    idempotent no-op — and no move leaves ``DISABLED``."""
    return target in STATUS_TRANSITIONS[current]


class PersistentAgent(BaseModel):
    """The durable intelligence identity (§3.1).

    ``{agent_id, org_id, owner, configuration_ref, status, created_at,
    updated_at}`` — the spec's shape. ``agent_id`` is the stable key every
    future record (ProjectAgent manifestations, agent-owned memory,
    execution leases) hangs off of; it never changes for the life of the
    agent.
    """

    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(default_factory=_new_id)
    #: The authorizing scope the agent lives in. Opaque to this store: v1
    #: has no org authority to validate against, so it is an immutable
    # identity field — named once at creation, never rewritten.
    org_id: str
    #: The one authoritative owner. Immutable.
    owner: AgentOwner
    #: Pointer to the agent's configuration document (a content hash or URI
    # named by the configuration owner — not dereferenced here). Empty
    # means "no configuration bound yet", the same genesis spelling the
    # authoring ledger uses for "no incumbent". Deliberately NOT identity:
    # a model change swaps this while the record — and the accumulated
    # intelligence behind it — stands (§3.3).
    configuration_ref: str = ""
    status: PersistentAgentStatus = PersistentAgentStatus.ACTIVE
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @field_validator("agent_id", "org_id")
    @classmethod
    def _identity_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("agent_id and org_id must not be blank")
        return value

    @field_validator("configuration_ref")
    @classmethod
    def _ref_is_a_ref_or_unbound(cls, value: str) -> str:
        # The empty string is "unbound" (see the field comment);
        # whitespace-only is neither a ref nor unbound — it is a bug.
        if value and not value.strip():
            raise ValueError("configuration_ref must be a reference or empty when unbound")
        return value

    @property
    def is_active(self) -> bool:
        return self.status is PersistentAgentStatus.ACTIVE

    @property
    def is_live(self) -> bool:
        """Not disabled — the record may still transition (§12.5)."""
        return self.status is not PersistentAgentStatus.DISABLED


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class PersistentAgentError(Exception):
    """Base for every persistent-agent store refusal."""


class AgentNotFound(PersistentAgentError, KeyError):
    """No PersistentAgent with that id — or it is not visible to this store
    call."""


class InvalidAgentTransition(PersistentAgentError, ValueError):
    """The requested status move is not one the v1 lifecycle allows
    (:data:`STATUS_TRANSITIONS`). ``DISABLED`` is terminal: nothing moves
    out of it. The refusal names the move it refused, so a caller that
    hits it learns the lifecycle, not just that something failed."""

    def __init__(self, agent_id: str, current: str, requested: str) -> None:
        super().__init__(f"agent {agent_id!r} cannot move from {current!r} to {requested!r}")
        self.agent_id = agent_id
        self.current = current
        self.requested = requested


class TeamOwnerUnavailable(PersistentAgentError):
    """A ``team`` owner was presented to a v1 store door. The schema is
    team-compatible (§3.1, §13), but no Team store exists yet, so the owner
    cannot be validated — and an owner that was never validated is an owner
    the record must not claim. Fail closed rather than fake a team."""

    def __init__(self, team_id: str) -> None:
        super().__init__(
            f"team owner {team_id!r} cannot be validated in v1: team agents are post-v1 "
            "(spec §13); create a user-owned agent instead"
        )
        self.team_id = team_id


class OwnerUserNotFound(PersistentAgentError, KeyError):
    """The owning ``user`` id names no canonical ``User`` — an agent for a
    principal who does not exist is not created on a guess."""

    def __init__(self, user_id: str) -> None:
        super().__init__(f"owner user {user_id!r} does not exist")
        self.user_id = user_id


class OwnerUserDisabled(PersistentAgentError):
    """The owning canonical ``User`` exists but is not ``active``. A
    disabled or deleted principal creates no new durable authority."""

    def __init__(self, user_id: str, status: str) -> None:
        super().__init__(f"owner user {user_id!r} is {status}")
        self.user_id = user_id
        self.status = status


class PersonalAgentAlreadyExists(PersistentAgentError, ValueError):
    """A personal PersistentAgent already exists for this user — the
    exactly-one invariant (§3.1) is the store's to keep, not the caller's
    to remember."""

    def __init__(self, owner_user_id: str) -> None:
        super().__init__(f"personal agent for user {owner_user_id!r} already exists")
        self.owner_user_id = owner_user_id


__all__ = [
    "STATUS_TRANSITIONS",
    "AgentNotFound",
    "AgentOwner",
    "InvalidAgentTransition",
    "OwnerUserDisabled",
    "OwnerUserNotFound",
    "PersistentAgent",
    "PersistentAgentError",
    "PersistentAgentStatus",
    "PersonalAgentAlreadyExists",
    "TeamOwnerUnavailable",
    "is_legal_transition",
]
