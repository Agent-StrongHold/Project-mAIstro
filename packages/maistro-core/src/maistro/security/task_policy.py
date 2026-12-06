"""Task acceptance policy -- gate for task creation with budget enforcement.

Evaluates: (user, agent, "task_create") -> allow/deny
Budget rules: (user, budget_tier, "budget") -> allow/deny

#2315: the enforcement point is task *admission* (``TaskQueue.submit``), not
chat -- a task is a queued unit of work with its own budget tiers, so its
acceptance policy sits where that work is accepted. ``check_task_creation``
runs on every admission; ``check_budget`` activates when a caller declares
token/cost/wall-clock budget facts (``TaskCreate`` carries none today -- the
deadline work owns giving tasks a real one).

A denial reaches production through configuration, not through a caller
holding the object: ``TASK_POLICY_DENIED_PAIRS`` names ``user:agent`` pairs,
``parse_denied_pair`` is the single syntax (validated at the Settings
boundary), and ``apply_configured_denials`` installs them on the instance the
Container hands the queue. Without that path the gate could only ever answer
"allow", which is the hole #2315 is about.
"""

from __future__ import annotations

import logging
import math
from typing import Protocol, runtime_checkable

logger = logging.getLogger("maistro.security.task_policy")


class TaskPolicyDenied(Exception):
    """Admission refused by the task acceptance policy.

    Raised by the wired enforcement point before any receipt or Run is minted,
    so a denied task never enters the queue and leaves no execution identity
    to clean up.
    """

    def __init__(self, user_id: str, agent_name: str) -> None:
        self.user_id = user_id
        self.agent_name = agent_name
        super().__init__(f"Task acceptance denied by policy: user={user_id!r} agent={agent_name!r}")


@runtime_checkable
class TaskAcceptancePolicy(Protocol):
    def check_task_creation(
        self,
        user_id: str,
        agent_name: str,
    ) -> bool: ...

    def check_budget(
        self,
        user_id: str,
        priority_tier: str,
        token_budget: float | None = None,
        cost_budget: float | None = None,
        wall_clock_seconds: float | None = None,
    ) -> bool: ...


DENIED_PAIR_ENTRY_DOC = 'user:agent, e.g. TASK_POLICY_DENIED_PAIRS=["ops:artificer"]'


def parse_denied_pair(entry: str) -> tuple[str, str] | None:
    """Parse one configured denial entry into ``(user_id, agent_name)``.

    The wire format is deliberately only ``user:agent``. Splitting at the first
    colon keeps every later colon as part of the agent name -- an agent id is
    not required to be colon-free, and a mis-split would deny a different
    target than the operator wrote. Returns None for anything that does not
    name both halves, so the caller can refuse the configuration instead of
    installing a denial that matches nothing (a silently ignored entry is a
    control that reads as enabled and is not).
    """
    entry = entry.strip()
    if not entry or entry.startswith(":") or entry.endswith(":"):
        return None
    user_id, separator, agent_name = entry.partition(":")
    if not separator or not user_id.strip() or not agent_name.strip():
        return None
    return user_id.strip(), agent_name.strip()


class InMemoryTaskAcceptancePolicy:
    """In-memory task acceptance policy with configurable limits."""

    def __init__(self) -> None:
        self._denied_agents: set[tuple[str, str]] = set()
        self._base_budget: dict[str, dict[str, float]] = {
            "P0": {"max_cost": 10.0, "max_seconds": 300},
            "P1": {"max_cost": 5.0, "max_seconds": 600},
            "P2": {"max_cost": 20.0, "max_seconds": 3600},
            "P3": {"max_cost": 10.0, "max_seconds": 1800},
            "P4": {"max_cost": 50.0, "max_seconds": 7200},
            "P5": {"max_cost": 100.0, "max_seconds": 14400},
        }
        self._base_tokens_per_tier: dict[str, float] = {
            "P0": 200_000,
            "P1": 150_000,
            "P2": 100_000,
            "P3": 75_000,
            "P4": 50_000,
            "P5": 25_000,
        }

    def _calculate_token_budget(self, priority_tier: str) -> float:
        base_tokens = self._base_tokens_per_tier.get(priority_tier, 100_000)
        priority = int(priority_tier[1:])
        return base_tokens / math.log2(priority + 2)

    def deny_agent(self, user_id: str, agent_name: str) -> None:
        self._denied_agents.add((user_id, agent_name))

    def set_budget_limit(
        self,
        tier: str,
        max_tokens: float | None = None,
        max_cost: float | None = None,
        max_seconds: float | None = None,
    ) -> None:
        if max_tokens is not None:
            self._base_tokens_per_tier[tier] = max_tokens
        if max_cost is not None:
            self._base_budget[tier]["max_cost"] = max_cost
        if max_seconds is not None:
            self._base_budget[tier]["max_seconds"] = max_seconds

    def check_task_creation(
        self,
        user_id: str,
        agent_name: str,
    ) -> bool:
        if (user_id, agent_name) in self._denied_agents:
            logger.warning(
                "Task creation DENIED: user=%s agent=%s",
                user_id,
                agent_name,
            )
            return False
        return True

    def check_budget(
        self,
        user_id: str,
        priority_tier: str,
        token_budget: float | None = None,
        cost_budget: float | None = None,
        wall_clock_seconds: float | None = None,
    ) -> bool:
        if priority_tier not in self._base_budget:
            logger.warning(
                "Budget DENIED: user=%s unknown tier=%s",
                user_id,
                priority_tier,
            )
            return False
        limits = self._base_budget[priority_tier]

        if token_budget is not None:
            max_tokens = self._calculate_token_budget(priority_tier)
            if token_budget > max_tokens:
                logger.warning(
                    "Budget check failed: user=%s tier=%s (token budget exceeded)",
                    user_id,
                    priority_tier,
                )
                return False

        if cost_budget is not None and cost_budget > limits.get("max_cost", float("inf")):
            logger.warning(
                "Budget check failed: user=%s tier=%s (cost budget exceeded)",
                user_id,
                priority_tier,
            )
            return False

        max_seconds = limits.get("max_seconds", float("inf"))
        if wall_clock_seconds is not None and wall_clock_seconds > max_seconds:
            logger.warning(
                "Budget check failed: user=%s tier=%s (time budget exceeded)",
                user_id,
                priority_tier,
            )
            return False

        return True


def apply_configured_denials(
    policy: InMemoryTaskAcceptancePolicy,
    entries: list[str] | tuple[str, ...],
) -> int:
    """Install every configured ``user:agent`` denial on ``policy``.

    Called once, from the Container's composition seam, so a deployment denies
    work by configuration (``TASK_POLICY_DENIED_PAIRS``) the same way it
    selects an auth backend -- not by reaching into a process. Invalid entries
    are raised rather than skipped: the Settings boundary already rejects them,
    so arriving here with one means the gate was bypassed, and a denial list
    that quietly drops an entry is worse than one that refuses to start.
    """
    installed = 0
    for entry in entries:
        pair = parse_denied_pair(entry)
        if pair is None:
            msg = f"Invalid task-policy denial entry; expected {DENIED_PAIR_ENTRY_DOC}"
            raise ValueError(msg)
        policy.deny_agent(pair[0], pair[1])
        installed += 1
    return installed
