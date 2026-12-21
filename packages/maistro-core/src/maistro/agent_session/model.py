"""The persistent agent's durable state (`maistro.agent_session`).

The AgentSession is the resident intelligence of a workspace (see
``docs/architecture/persistent-agent.md``): not a graph, not part of the graph
runtime — the thing that lives *above* graphs and turns conversation into
goals, goals into runs, and run outcomes into the next decision. This module
holds the three records that survive the agent's process lifetime:

- **AgentSession** — one per user per workspace. It owns loop state (what the
  agent is currently working toward) and its config, so a restart resumes the
  same resident rather than a stranger.
- **AgentAction** — the audit trail of everything the agent did on the user's
  behalf. Append-only on purpose: an audit trail the agent can rewrite is not
  an audit trail. The UI's "what has the agent been doing" view reads it.
- **AgentRunLedgerEntry** — one entry per graph iteration: baseline version,
  candidate version, evaluation, verdict. A promoted graph version is itself
  a ledger entry, so a user can always diff and roll back.

Deliberate boundaries:

- **Identity, not authority.** Every record hangs off the canonical ``User``
  (``users/model.py``) and a Workspace; the session carries no roles or
  grants of its own. The agent acts *as* the user through the same operations
  the UI calls — this model only records what happened. The agent is never a
  superuser, and nothing here is a parallel privileged API.
- **CLOSED is terminal, and only ``set_status`` reaches it.** A closed
  session keeps its rows — actions and ledger entries stay attributable —
  but no mutation accepts it again. Every store mutator except
  ``set_status`` refuses a CLOSED session, and ``set_status`` refuses to
  move out of it: the session's history is fixed, not deleted.
- **PAUSED is a loop state, not a read-only state.** The loop is suspended
  while paused, but the record is still the resident's own — focus may be
  adjusted so a resumed session picks up where it should. Only CLOSED
  freezes the record.
"""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class AgentSessionStatus(enum.StrEnum):
    """The session lifecycle. ``CLOSED`` is terminal and reachable only
    through the store's ``set_status``."""

    ACTIVE = "active"
    PAUSED = "paused"
    CLOSED = "closed"


class ActionOutcome(enum.StrEnum):
    """How an agent action ended. ``AWAITING_CONFIRMATION`` covers the
    confirmation-policy gate: a consequential action the agent asked the user
    about and has not yet been answered on."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_CONFIRMATION = "awaiting_confirmation"


class LedgerVerdict(enum.StrEnum):
    """What an iteration decided. ``ESCALATED`` is the plateau/timeout answer:
    neither version won on the goal's own criteria, so the choice goes to the
    user — the agent never self-applies a consequential change."""

    PROMOTED = "promoted"
    DISCARDED = "discarded"
    ESCALATED = "escalated"


class AgentSession(BaseModel):
    """The durable persistent-agent instance, one per user per workspace.

    ``session_id`` is the stable key every Action and ledger entry hangs off
    of; it never changes for the life of the session."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default_factory=_new_id)
    #: The canonical User this agent acts as. Attribution, scoping, and the
    #: ``list_sessions_by_user`` lookup all name this — the agent never has
    #: rights the user does not.
    user_id: str
    workspace_id: str
    status: AgentSessionStatus = AgentSessionStatus.ACTIVE
    #: What the loop is currently working toward (current goal, pending
    #: decision, next step). A mapping; schema belongs to the loop, and a new
    #: focus shape is a code change, not a migration — the whole record rides
    #: in the payload column.
    focus: dict[str, Any] = Field(default_factory=dict)
    #: Explicit, operator-chosen agent configuration (model choice, loop
    #: cadence, confirmation thresholds). A mapping; schema belongs to the
    #: consumer. NOT learned behavior — decision preferences live in
    #: ``maistro.decisions`` heads keyed on the User.
    config: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @field_validator("user_id", "workspace_id")
    @classmethod
    def _owner_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("user_id and workspace_id must not be blank")
        return value

    @property
    def is_active(self) -> bool:
        return self.status is AgentSessionStatus.ACTIVE

    @property
    def is_closed(self) -> bool:
        return self.status is AgentSessionStatus.CLOSED


class AgentAction(BaseModel):
    """One thing the agent did on the user's behalf, and why.

    Append-only: stores expose no update or delete for this record. ``kind``
    names the capability exercised (``goal.create``, ``settings.update``,
    ``graph.author``) — the same operations the Workshop UI calls, never a
    privileged parallel. ``reason`` records which goal/task prompted it;
    ``detail`` records what happened, including the confirmation question
    when the outcome was ``AWAITING_CONFIRMATION``."""

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(default_factory=_new_id)
    session_id: str
    user_id: str
    #: The capability name, e.g. ``goal.create``. A blank kind would make the
    #: audit view a list of anonymous events, which is the one thing an audit
    #: trail must not be.
    kind: str
    #: Why: which goal, task, or user request prompted the action.
    reason: dict[str, Any] = Field(default_factory=dict)
    outcome: ActionOutcome
    #: What happened: ids touched, error detail, the confirmation question.
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_now)

    @field_validator("kind")
    @classmethod
    def _kind_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("kind must not be blank")
        return value


class AgentRunLedgerEntry(BaseModel):
    """One graph iteration, ledgered.

    A promoted graph version is a ledger entry, not a mutation: the baseline
    and candidate are content-hash graph versions, so a user can always diff
    the two and roll back to the baseline. A *first* authoring has no
    incumbent to diff against, so its baseline is the exact empty string —
    the genesis spelling the authoring path (slice 3) and the proposal
    pipeline's ``base_content_hash=""`` share: the chain rule "entry N's
    candidate is entry N+1's baseline" starts at nothing. Whitespace is
    still refused on both fields: only the empty string means "no
    incumbent", and a hash that is merely blank is a bug, not a genesis.
    ``evaluation`` holds the evidence the verdict was drawn from on the
    goal's own success criteria — not a global benchmark — so the ledger
    reads as the argument, not just the conclusion."""

    model_config = ConfigDict(extra="forbid")

    entry_id: str = Field(default_factory=_new_id)
    session_id: str
    #: The goal the iteration served, when the loop had one.
    goal_id: str | None = None
    baseline_graph_hash: str
    candidate_graph_hash: str
    evaluation: dict[str, Any] = Field(default_factory=dict)
    verdict: LedgerVerdict
    created_at: datetime = Field(default_factory=_now)

    @field_validator("candidate_graph_hash")
    @classmethod
    def _hash_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("graph hashes must not be blank")
        return value

    @field_validator("baseline_graph_hash")
    @classmethod
    def _baseline_is_hash_or_genesis(cls, value: str) -> str:
        # The empty string is the first-authoring baseline (see the class
        # docstring); anything else must be a real hash. Whitespace-only is
        # refused in both readings — it is neither a genesis nor a hash.
        if value and not value.strip():
            raise ValueError("baseline_graph_hash must be a hash or empty for genesis")
        return value


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class AgentSessionError(Exception):
    """Base for every agent-session store refusal."""


class SessionNotFound(AgentSessionError, KeyError):
    """No AgentSession with that id — or it is not visible to this store
    call."""


class InvalidTransition(AgentSessionError, ValueError):
    """The requested status move (or mutation on a terminal session) is not
    one the lifecycle allows. ``CLOSED`` is terminal: nothing moves out of
    it, and no mutator except ``set_status`` accepts a CLOSED session."""

    def __init__(self, session_id: str, current: str, requested: str) -> None:
        super().__init__(f"session {session_id} cannot move from {current!r} to {requested!r}")
        self.session_id = session_id
        self.current = current
        self.requested = requested


__all__ = [
    "ActionOutcome",
    "AgentAction",
    "AgentRunLedgerEntry",
    "AgentSession",
    "AgentSessionError",
    "AgentSessionStatus",
    "InvalidTransition",
    "LedgerVerdict",
    "SessionNotFound",
]
