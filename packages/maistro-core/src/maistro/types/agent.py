"""Agent types: identity, tasks, execution modes, results."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal


class ExecutionMode(StrEnum):
    """How much effort to put into a request."""

    BEST_EFFORT = "best_effort"
    PERSISTENT = "persistent"
    SUPERVISED = "supervised"


@dataclass(frozen=True)
class AgentIdentity:
    """Everything that defines an agent. Loaded from agent.yaml."""

    name: str
    version: str = "1.0.0"
    description: str = ""
    soul_prompt_name: str = ""
    model: str = "auto"
    model_fallbacks: tuple[str, ...] = ()
    model_constraints: dict[str, Any] = field(default_factory=dict)
    tools: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()
    trust_tier: str = "t4"
    priority_tier: Literal["P0", "P1", "P2", "P3", "P4", "P5"] = "P2"
    max_tool_rounds: int = 3
    delegation_mode: str = "none"
    sub_agents: tuple[str, ...] = ()
    reasoning_strategy: str = "direct"
    memory_config: dict[str, Any] = field(default_factory=dict)
    phases: tuple[dict[str, Any], ...] = ()

    # Wallet economy (#2889 slice 2): the subagent's own money principal and
    # the fingerprint of its Lightning key derivation position (ADR-021 path;
    # the key material itself is the Lightning node's, #2888). The two axes
    # of one grant travel together — `maistro.agents.wallet_spawn.
    # scope_agent_coin_ledger` refuses a half grant at roster build.
    wallet_principal_id: str = ""
    lightning_key_fingerprint: str = ""

    provenance: str = "user"
    ai_reviewed: bool = False
    ai_review_clean: bool = False
    admin_reviewed: bool = False
    admin_reviewed_by: str = ""
    user_reviewed: bool = False
    active: bool = True


@dataclass(frozen=True)
class AgentTask:
    """A2A-shaped task for inter-agent delegation."""

    id: str
    from_agent: str
    to_agent: str
    messages: tuple[dict[str, str], ...] = ()
    execution_mode: ExecutionMode = ExecutionMode.BEST_EFFORT
    token_budget: float | None = None
    status: str = "submitted"
    result: str | None = None
    trace_id: str = ""


@dataclass
class ReasoningResult:
    """What an agent's reasoning strategy decided to do."""

    response: str | None = None
    tool_calls: list[Any] = field(default_factory=list)
    delegate_to: str | None = None
    delegate_message: str | None = None
    request_input: str | None = None
    done: bool = True
    reasoning_trace: str = ""
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    #: A sum over the provider calls of one turn, not one call's usage.
    input_tokens: int = 0
    output_tokens: int = 0
    #: How many of those calls reported a `usage` object. `None` when the
    #: strategy did not count. Without it `input_tokens = 0` means "free" and
    #: "nobody reported" at once, which is the conflation ADR-083026-a91e ruled
    #: out for metrics and ADR-083026-aba1 rules out here (#717).
    usage_reported_calls: int | None = None


@dataclass
class AgentResponse:
    """The response from Agent.handle()."""

    content: str = ""
    trace_id: str = ""
    model_used: str = ""
    agent_name: str = ""
    intent_task_type: str = ""
    tool_calls_made: int = 0
    learnings_extracted: int = 0
    blocked: bool = False
    block_reason: str = ""
    # A run that failed rather than answered. `handle()` converts provider
    # outages into a normal-looking AgentResponse instead of raising, which
    # keeps cleanup ordered — but without a machine-readable marker, callers
    # that branch on success cannot tell the two apart. The A2A broker is
    # exactly such a caller: it maps "no exception" to TaskStatus.COMPLETED, so
    # a failed delegation reported success.
    failed: bool = False
    error: str = ""
    #: The agents that delegated to reach this answer, outermost first (#225).
    #:
    #: `BaseAgent._delegate` returns the *delegate's* response wholesale, so
    #: `agent_name` names whoever finally answered and the agent that was asked
    #: disappears — including from the Attempt, which #223 taught to record the
    #: handling agent. An in-agent delegation is deliberately not a NodeRun
    #: (ADR-082426-6201), so this is where the chain lives instead.
    #:
    #: Empty for the overwhelming majority of turns, which delegate to nobody.
    delegation_chain: tuple[str, ...] = ()

    @classmethod
    def blocked_response(cls, reason: str) -> AgentResponse:
        """Create a blocked response."""
        return cls(blocked=True, block_reason=reason)

    @classmethod
    def error_response(
        cls, message: str, *, agent_name: str = "", error: str = ""
    ) -> AgentResponse:
        """Create a failed response carrying a machine-readable marker."""
        return cls(content=message, agent_name=agent_name, failed=True, error=error or message)
