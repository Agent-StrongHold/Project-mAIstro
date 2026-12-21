"""Agent Spec envelopes — typed spawn/result contracts (ADR-004)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, StrictInt


class Lane(StrEnum):
    LIVE = "live-chat"
    BACKGROUND = "background-task"


class AgentRole(StrEnum):
    PLANNER = "planner"
    CODER = "coder"
    REVIEWER = "reviewer"
    SCOUT = "scout"
    ARCHITECT = "architect"
    EXTRACTOR = "extractor"
    VALIDATOR = "validator"
    INTENT_ROUTER = "intent_router"
    ARTIFACT = "artifact"
    CONVERSATION = "conversation"


class ErrorType(StrEnum):
    # Recoverable
    TIMEOUT = "timeout"
    PARSE_FAILURE = "parse_failure"
    MODEL_ERROR = "model_error"
    LOW_SCORE = "low_score"
    # Non-recoverable
    SAFETY_VIOLATION = "safety_violation"
    TOOL_VIOLATION = "tool_violation"
    DEPENDENCY_FAILED = "dependency_failed"


RECOVERABLE_ERRORS: frozenset[ErrorType] = frozenset(
    {
        ErrorType.TIMEOUT,
        ErrorType.PARSE_FAILURE,
        ErrorType.MODEL_ERROR,
        ErrorType.LOW_SCORE,
    }
)

_PROMPT_NAME_MAP: dict[AgentRole, str] = {
    AgentRole.PLANNER: "planner.decompose",
    AgentRole.CODER: "coder.generate",
    AgentRole.REVIEWER: "reviewer.score",
    AgentRole.SCOUT: "scout.analyze",
    AgentRole.ARCHITECT: "architect.design",
    AgentRole.EXTRACTOR: "extractor.transform",
    AgentRole.VALIDATOR: "validator.check",
}


class SpawnWalletAllocation(BaseModel):
    """The wire shape of one wallet grant riding a spawn request (#2889 slice 2).

    The grant contract itself is `maistro.types.wallet.WalletAllocation` — the
    frozen money vocabulary the ledger and the conformance suite pin. This
    mirror keeps the spec envelope free of first-party imports on purpose:
    `AgentSpec` sits on the promotion path's import closure, and a module-level
    import of the wallet vocabulary here would drag `maistro.types.wallet`
    onto that closure, which the promotion-surface gate forbids a candidate
    from authorizing for itself. The spawn seam (`maistro.agents.wallet_spawn`)
    converts the mirror into the canonical type at the money boundary, where
    the allocation invariants are enforced anyway.
    """

    parent_principal_id: str
    child_principal_id: str
    # A strict integer, not Pydantic's coercing `int`: `true`, `1.0`, `1e3` and
    # `"500"` would otherwise be laundered into a valid grant of microchips
    # before `require_positive_microchips` — which rejects exactly those
    # types (`type(value) is not int`) — ever sees them. The mirror cannot
    # import that guard, so it pins the same wire contract declaratively here.
    amount_microchips: StrictInt
    cap_ref: str


class AgentSpec(BaseModel):
    """What the conductor sends to a spawned agent."""

    # Identity
    agent_id: str = Field(default_factory=lambda: f"agent-{uuid.uuid4().hex[:8]}")
    role: AgentRole
    parent_agent_id: str | None = None
    tenant_id: str = "default"

    # Task
    task_id: str
    subtask_id: str
    description: str
    attempt: int = 1

    # Context
    context: dict[str, str] = Field(default_factory=dict)
    upstream_outputs: dict[str, str] = Field(default_factory=dict)

    # Model config
    tier: int = 2
    model_override: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None

    # Prompt
    prompt_name: str | None = None
    prompt_label: str = "production"
    prompt_variables: dict[str, str] = Field(default_factory=dict)

    # Recipe-driven
    recipe_name: str | None = None
    result_type: str | None = None

    # Wallet economy (#2889 slice 2): the money axis of one unified grant.
    # The spawner allocates it against its wired CoinLedger *before* any model
    # call — the spawned agent pays from its own principal, and a replayed
    # spawn is the same grant (the child principal id is the grant's
    # idempotency identity). A spec that demands its own balance without a
    # wired ledger is refused: running on the parent's account is exactly
    # what the wallet economy ends. The type is the wire mirror
    # `SpawnWalletAllocation`, not the ledger's `WalletAllocation`, so this
    # envelope drags no money-vocabulary module onto the promotion closure.
    wallet_allocation: SpawnWalletAllocation | None = None

    # Security: #847 removed the unused `tools_allowed`/`write_scopes` fields.
    # They looked like enforcement but had no production reader; the effective
    # capability envelope is the host-owned intersection at the governed
    # Invocation boundary (AgentIdentity.tools -> base.py allowlist ->
    # Sentinel), never a spec-side declaration.

    # Scheduling
    lane: Lane = Lane.BACKGROUND

    # Tracing
    langfuse_trace_id: str | None = None
    langfuse_parent_span_id: str | None = None

    def with_defaults(self) -> AgentSpec:
        """Fill role-derived defaults without overwriting explicit values."""
        if self.prompt_name is None:
            self.prompt_name = _PROMPT_NAME_MAP.get(self.role)
        return self


class AgentOutput(BaseModel):
    """What a spawned agent returns to the conductor."""

    # Identity (echoed from spec)
    agent_id: str
    role: AgentRole
    task_id: str
    subtask_id: str
    attempt: int = 1

    # Result
    success: bool = True
    output: str = ""
    output_parsed: dict[str, Any] | None = None

    # Error handling
    error: str | None = None
    error_type: ErrorType | None = None
    recoverable: bool = True
    escalation_reason: str | None = None

    # Metadata
    variant_used: str | None = None
    model_used: str | None = None
    tier_used: int | None = None
    tokens_used: dict[str, int] = Field(default_factory=dict)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    duration_ms: float = 0.0
    langfuse_span_id: str | None = None

    def mark_complete(self) -> None:
        self.completed_at = datetime.now(UTC)
        self.duration_ms = (self.completed_at - self.started_at).total_seconds() * 1000

    def mark_error(
        self,
        error: str,
        error_type: ErrorType,
        *,
        escalation_reason: str | None = None,
    ) -> None:
        self.success = False
        self.error = error
        self.error_type = error_type
        self.recoverable = error_type in RECOVERABLE_ERRORS
        self.escalation_reason = escalation_reason
        self.mark_complete()
