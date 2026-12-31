"""A2A delegation modes and the in-installation capability registry.

In-installation handoff admits an ordinary child Run (#3337). This module no
longer keeps an in-memory task queue or a competing TaskStatus lifecycle.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

logger = logging.getLogger("maistro.a2a.delegate")


class DelegationMode(StrEnum):
    """Delegation mode."""

    NONE = "none"
    ALLOW_ALL = "allow_all"
    ALLOW_LIST = "allow_list"


@dataclass
class A2ATask:
    """One local delegation hop, used as a broker request envelope.

    ``status`` is a receipt string for the hop result. Canonical execution
    identity remains the child Run.
    """

    id: str
    from_agent: str
    to_agent: str
    task: str
    status: str
    created_at: datetime
    assigned_at: datetime | None
    completed_at: datetime | None
    result: str | None
    error: str | None
    delegation_mode: DelegationMode
    metadata: dict[str, Any] = field(default_factory=dict)


class A2ADelegator:
    """Capability registry for which agents may hand work to which others."""

    def __init__(self) -> None:
        self._agent_capabilities: dict[str, list[str]] = {}

    def set_completion_handler(self, handler: Callable[[A2ATask], Any] | None) -> None:
        """Keep the former receipt-wakeup seam; child Runs now own completion."""
        del handler

    def register_agent_capability(self, agent_name: str, can_delegate_to: list[str]) -> None:
        """Register agent's delegation capabilities."""
        self._agent_capabilities[agent_name] = can_delegate_to
        logger.info(
            "Registered delegation capability: %s can delegate to %s", agent_name, can_delegate_to
        )

    def resolve_target(
        self,
        from_agent: str,
        task: str,
        to_agent: str | None,
        delegation_mode: DelegationMode,
    ) -> str:
        """Resolve and validate the target without admitting transport work."""
        return self._validated_target(from_agent, task, to_agent, delegation_mode)

    def _validated_target(
        self,
        from_agent: str,
        task: str,
        to_agent: str | None,
        delegation_mode: DelegationMode,
    ) -> str:
        if delegation_mode == DelegationMode.NONE and to_agent:
            raise ValueError("Cannot specify to_agent with delegation_mode=NONE")
        capabilities = self._agent_capabilities.get(from_agent, [])
        if not capabilities:
            raise ValueError(f"Agent {from_agent} has no delegation capabilities")
        if to_agent and to_agent not in capabilities:
            raise ValueError(
                f"Agent {from_agent} cannot delegate to {to_agent}. Allowed: {capabilities}"
            )
        return to_agent or self._select_best_agent(from_agent, task, delegation_mode)

    def _select_best_agent(self, from_agent: str, task: str, mode: DelegationMode) -> str:
        capabilities = self._agent_capabilities.get(from_agent, [])
        if not capabilities:
            return from_agent
        if mode == DelegationMode.ALLOW_ALL:
            return capabilities[0] if capabilities else from_agent
        if mode == DelegationMode.ALLOW_LIST:
            return self._select_from_priority(capabilities)
        return capabilities[0] if capabilities else from_agent

    def _select_from_priority(self, agents: list[str]) -> str:
        priority_order = ["P0", "P1", "P2", "P3", "P4", "P5"]
        for tier in priority_order:
            for agent in agents:
                if agent in self._agent_capabilities and self._agent_capabilities[agent] == [tier]:
                    return agent
        return agents[0] if agents else ""
