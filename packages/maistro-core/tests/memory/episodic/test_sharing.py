"""Tests for cross-scope sharing under owner consent (SPEC-242 / ADR-080 part C).

Under the ownership model a stored memory is global, project, or system, and
the owning agent is the reader who may see it without a share. Legacy scope
names on construction re-key to global unless a project id is present.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass
from typing import Any, cast

import pytest

from maistro.memory.episodic.sharing import (
    ConsentTask,
    ScopeNarrowingError,
    apply_widen,
    can_read,
    propose_widen,
    resolve_consent,
)
from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryScopeRef, MemoryTier


@dataclass
class _Reader:
    scope: MemoryScope
    agent_id: str | None = None
    user_id: str | None = None


def _mem(
    scope: MemoryScope = MemoryScope.GLOBAL,
    agent_id: str | None = "agent-1",
    user_id: str | None = None,
    shared: bool = False,
    project_id: str = "",
) -> EpisodicMemory:
    return EpisodicMemory(
        memory_id="m1",
        tier=MemoryTier.OBSERVATION,
        weight=0.3,
        content="learned something",
        scope=scope,
        agent_id=agent_id or "",
        user_id=user_id,
        shared=shared,
        project_id=project_id,
    )


def _project_mem(**kwargs: Any) -> EpisodicMemory:
    kwargs.setdefault("scope", MemoryScope.PROJECT)
    kwargs.setdefault("project_id", "proj-1")
    return _mem(**kwargs)


def test_can_read_own_exact_scope() -> None:
    mem = _mem(agent_id="agent-1")
    reader = _Reader(scope=MemoryScope.GLOBAL, agent_id="agent-1")

    assert can_read(reader, mem) is True


def test_can_read_wider_scope_only_when_shared() -> None:
    mem = _mem(agent_id="agent-1", shared=False)
    reader = _Reader(scope=MemoryScope.GLOBAL, agent_id="agent-2")

    assert can_read(reader, mem) is False

    shared_mem = _mem(agent_id="agent-1", shared=True)
    assert can_read(reader, shared_mem) is True


def test_can_read_cross_agent_denied_even_at_same_scope_unless_shared() -> None:
    mem = _mem(agent_id="agent-1", shared=False)
    other_agent_reader = _Reader(scope=MemoryScope.GLOBAL, agent_id="agent-2")

    assert can_read(other_agent_reader, mem) is False

    shared_mem = _mem(agent_id="agent-1", shared=True)
    assert can_read(other_agent_reader, shared_mem) is True


def test_authorized_same_user_agent_reads_user_scope_memory_without_sharing() -> None:
    """The owning agent reads its own global memory without a share marker."""
    mem = _mem(agent_id="workspace-agent:w1", user_id="user-1", shared=False)
    workspace_agent = _Reader(
        scope=MemoryScope.GLOBAL, agent_id="workspace-agent:w1", user_id="user-1"
    )

    assert can_read(workspace_agent, mem) is True
    assert mem.shared is False


def test_user_scope_memory_denied_to_other_user_agent_unless_shared() -> None:
    """A different agent is a different owner: denied until explicitly shared."""
    mem = _mem(agent_id="workspace-agent:w1", user_id="user-1", shared=False)
    other_users_agent = _Reader(
        scope=MemoryScope.GLOBAL, agent_id="workspace-agent:w2", user_id="user-2"
    )

    assert can_read(other_users_agent, mem) is False

    shared_mem = _mem(agent_id="workspace-agent:w1", user_id="user-1", shared=True)
    assert can_read(other_users_agent, shared_mem) is True


def test_same_user_other_agent_memory_still_requires_sharing() -> None:
    """Authorization to act for a user is not authorization to read another agent's memory."""
    mem = _mem(agent_id="agent-1", user_id="user-1", shared=False)
    workspace_agent = _Reader(
        scope=MemoryScope.GLOBAL, agent_id="workspace-agent:w1", user_id="user-1"
    )

    assert can_read(workspace_agent, mem) is False

    shared_mem = _mem(agent_id="agent-1", user_id="user-1", shared=True)
    assert can_read(workspace_agent, shared_mem) is True


def test_propose_widen_rejects_narrowing() -> None:
    mem = _mem(user_id="owner-1")

    with pytest.raises(ScopeNarrowingError):
        propose_widen(mem, MemoryScope.PROJECT)


def test_propose_widen_to_broader_scope_builds_pending_task() -> None:
    mem = _project_mem(agent_id="agent-1")

    task = propose_widen(mem, MemoryScope.GLOBAL)

    assert task.status == "pending"
    assert task.current_scope == MemoryScope.PROJECT
    assert task.target_scope == MemoryScope.GLOBAL


def test_approved_consent_widens_scope_and_marks_shared() -> None:
    mem = _project_mem(agent_id="agent-1")
    task = propose_widen(mem, MemoryScope.GLOBAL)

    approved = resolve_consent(task, "approve")
    widened = apply_widen(mem, approved)

    assert widened.scope == MemoryScopeRef(type=MemoryScope.GLOBAL)
    assert widened.shared is True


def test_rejected_consent_leaves_memory_unchanged() -> None:
    mem = _project_mem(agent_id="agent-1")
    task = propose_widen(mem, MemoryScope.GLOBAL)

    rejected = resolve_consent(task, "reject")
    unchanged = apply_widen(mem, rejected)

    assert unchanged.scope == MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-1")
    assert unchanged.shared is False


def test_apply_widen_is_noop_on_pending_task() -> None:
    mem = _project_mem(agent_id="agent-1")
    task = propose_widen(mem, MemoryScope.GLOBAL)

    unchanged = apply_widen(mem, task)

    assert unchanged.scope == MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-1")


def test_consent_task_is_frozen_and_owner_fallback_order() -> None:
    task_user = propose_widen(_project_mem(agent_id=None, user_id="u1"), MemoryScope.GLOBAL)
    assert task_user.owner == "u1"
    with pytest.raises(FrozenInstanceError):
        cast(Any, task_user).status = "approved"

    task_both = propose_widen(_project_mem(agent_id="a1", user_id="u1"), MemoryScope.GLOBAL)
    assert task_both.owner == "u1"

    task_agent = propose_widen(_project_mem(agent_id="a1", user_id=None), MemoryScope.GLOBAL)
    assert task_agent.owner == "a1"

    task_none = propose_widen(_project_mem(agent_id=None, user_id=None), MemoryScope.GLOBAL)
    assert task_none.owner == ""


def test_propose_widen_rejects_equal_scope() -> None:
    mem = _mem(user_id="owner-1")
    with pytest.raises(ScopeNarrowingError):
        propose_widen(mem, MemoryScope.GLOBAL)


def test_can_read_exact_boundaries_non_interned_ids_and_team_scope() -> None:
    assert (
        can_read(
            _Reader(scope=MemoryScope.GLOBAL, agent_id="agent-1"),
            _mem(agent_id="agent-2", shared=False),
        )
        is False
    )
    assert (
        can_read(
            _Reader(scope=MemoryScope.GLOBAL, agent_id="".join(["agent-", "1"])),
            _mem(agent_id="".join(["agent", "-1"]), shared=False),
        )
        is True
    )

    fresh_agent: Any = "".join(["glo", "bal"])
    assert (
        can_read(
            _Reader(scope=fresh_agent, agent_id="a1"),
            _mem(agent_id="a2", shared=False),
        )
        is False
    )
    assert (
        can_read(
            _Reader(scope=fresh_agent, agent_id="a1"),
            _mem(agent_id="a1", shared=False),
        )
        is True
    )


def test_resolve_consent_and_apply_widen_fail_closed_and_value_equality() -> None:
    mem = _project_mem(agent_id="agent-1")
    task = propose_widen(mem, MemoryScope.GLOBAL)

    approved = resolve_consent(task, cast(Any, "".join(["app", "rove"])))
    assert approved.status == "approved"

    rejected_unknown = resolve_consent(task, cast(Any, "a"))
    assert rejected_unknown.status == "rejected"

    fresh_approved = ConsentTask(
        memory_id=task.memory_id,
        summary=task.summary,
        current_scope=task.current_scope,
        target_scope=task.target_scope,
        owner=task.owner,
        status=cast(Any, "".join(["app", "roved"])),
    )
    widened = apply_widen(mem, fresh_approved)
    assert widened.scope == MemoryScopeRef(type=MemoryScope.GLOBAL)
    assert widened.shared is True

    bogus_status = ConsentTask(
        memory_id=task.memory_id,
        summary=task.summary,
        current_scope=task.current_scope,
        target_scope=task.target_scope,
        owner=task.owner,
        status=cast(Any, "aaa"),
    )
    unchanged = apply_widen(mem, bogus_status)
    assert unchanged.scope == MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-1")
    assert unchanged.shared is False
