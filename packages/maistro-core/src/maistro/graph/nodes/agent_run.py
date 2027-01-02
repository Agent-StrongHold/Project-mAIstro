"""`agent.run` — execute one named roster agent as ordinary Run work.

In-installation handoff admits a child Run whose only node is this kind.
The regular admitted-Run consumer executes it; the child is not a projection
of an in-memory A2A task.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from maistro.security._types import AuthContext

from . import register_node
from .base import BaseNode, KindCategory, NodeContext, ReplaySemantics


class AgentRunIn(BaseModel):
    """The task handed to one roster agent."""

    task: str = Field(default="", description="Work the target agent should perform")
    to_agent: str = Field(default="", description="Roster agent that executes the task")
    from_agent: str = Field(default="", description="Agent that handed the work off")
    timeout_seconds: int = Field(default=86_400, description="Deadline for this handoff child")


class AgentRunOut(BaseModel):
    """The target agent's answer."""

    status: str = "completed"
    result: str | None = None
    error: str | None = None
    agent_name: str = ""


class AgentRunFailed(RuntimeError):
    """The target agent failed, was blocked, or could not be invoked."""


@register_node
class AgentRunNode(BaseNode[AgentRunIn, AgentRunOut]):
    """Run one named agent against the handed-off task."""

    kind: ClassVar[str] = "agent.run"
    kind_category: ClassVar[KindCategory] = "sync.llm"
    input_schema: ClassVar[type[BaseModel]] = AgentRunIn
    output_schema: ClassVar[type[BaseModel]] = AgentRunOut
    cost_hint: ClassVar[float] = 1.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.EFFECT_KEY
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Agent: run"
    description: ClassVar[str] = "Execute one roster agent as a canonical child Run."
    optional_authorities: ClassVar[Mapping[str, str]] = {"agents": "agents"}

    def __init__(self, *, agents: Mapping[str, Any] | None = None) -> None:
        self._agents = agents if agents is not None else {}

    async def _execute(self, inputs: AgentRunIn, ctx: NodeContext) -> AgentRunOut:
        target = inputs.to_agent.strip()
        handle = self._target_handle(target)
        if inputs.timeout_seconds <= 0:
            raise TimeoutError("in-installation handoff deadline elapsed")
        response = await asyncio.wait_for(
            handle(
                [{"role": "user", "content": inputs.task}],
                self._caller_auth(ctx),
                run_id=ctx.run_id,
                session_id=ctx.run_id,
            ),
            timeout=inputs.timeout_seconds,
        )
        return self._outcome_from_response(target, response)

    def _target_handle(self, target: str) -> Any:
        if not target:
            raise AgentRunFailed("handoff child has no target agent")
        agent = self._agents.get(target)
        if agent is None:
            raise AgentRunFailed(
                f"handoff target agent {target!r} is not on this installation's roster"
            )
        handle = getattr(agent, "handle", None)
        if not callable(handle):
            raise AgentRunFailed(f"handoff target agent {target!r} cannot execute work")
        return handle

    @staticmethod
    def _caller_auth(ctx: NodeContext) -> AuthContext:
        """The admitted Run's caller, never the anonymous fallback.

        ``Agent.handle`` replaces ``None`` with ``ANONYMOUS_AUTH``, which has
        no roles and an empty user id. Sentinel then denies every tool, and
        user-scoped attribution is lost, even when the parent caller was
        authorized. The Run already recorded that caller as ``user_id``.
        """
        user_id = (ctx.user_id or "").strip()
        if not user_id:
            raise AgentRunFailed("handoff child has no caller identity")
        return AuthContext(
            user_id=user_id,
            username=user_id,
            roles=frozenset({"user"}),
            project_id=ctx.project_id or "",
            auth_method="run",
        )

    @staticmethod
    def _outcome_from_response(target: str, response: Any) -> AgentRunOut:
        failed = bool(getattr(response, "failed", False) or getattr(response, "blocked", False))
        content = str(getattr(response, "content", "") or "")
        error = str(getattr(response, "error", "") or getattr(response, "block_reason", "") or "")
        if failed:
            raise AgentRunFailed(error or "target agent failed")
        return AgentRunOut(status="completed", result=content, agent_name=target)
