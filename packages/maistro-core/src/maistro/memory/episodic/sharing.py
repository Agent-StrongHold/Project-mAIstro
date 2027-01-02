"""Cross-scope memory sharing under owner consent (ADR-080 part C / SPEC-242)."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Literal, Protocol

from maistro.memory.types import EpisodicMemory, MemoryScope
from maistro.types.memory import SCOPE_RANK, MemoryScopeRef

ConsentStatus = Literal["pending", "approved", "rejected"]


def _scope_type(memory: EpisodicMemory) -> MemoryScope:
    """The record's scope *type*, read through the ownership shape (W1 #3231).

    ``EpisodicMemory.scope`` is normalized to a :class:`MemoryScopeRef` by
    ``__post_init__`` but is *declared* as a union for legacy callers, so every
    read here goes through the ref's ``type`` rather than trusting the
    annotation. A record that somehow carries neither is not in any ranked
    scope; the caller's comparison answers ``False`` for it, fail closed.
    """
    scope = memory.scope
    if isinstance(scope, MemoryScopeRef):
        return scope.type
    if isinstance(scope, MemoryScope):
        return scope
    return MemoryScope(str(scope))


class Principal(Protocol):
    """The identity of a memory reader, for scope/agent-boundary checks."""

    scope: MemoryScope
    agent_id: str | None
    user_id: str | None


@dataclass(frozen=True)
class ConsentTask:
    """A pending request to widen a memory's scope, awaiting owner/admin approval."""

    memory_id: str
    summary: str
    current_scope: MemoryScope
    target_scope: MemoryScope
    owner: str
    status: ConsentStatus = "pending"


class ScopeNarrowingError(ValueError):
    """Raised when a widen is proposed to a scope no broader than the current one."""


def _is_own_memory(reader: Principal, memory: EpisodicMemory) -> bool:
    """Whether the reader is the exact owner of this memory at its own scope."""
    scope = _scope_type(memory)
    if scope != reader.scope:
        return False
    if scope in (MemoryScope.AGENT, MemoryScope.GLOBAL, MemoryScope.SYSTEM, MemoryScope.PROJECT):
        return bool(memory.agent_id) and memory.agent_id == reader.agent_id
    if scope == MemoryScope.USER:
        return memory.user_id == reader.user_id
    return True


def can_read(reader: Principal, memory: EpisodicMemory) -> bool:
    """Own-scope reads always pass; wider/cross-agent reads require explicit sharing."""
    if _is_own_memory(reader, memory):
        return True
    memory_scope = _scope_type(memory)
    if memory_scope not in SCOPE_RANK:
        # An ownership scope (global / project / system) is not on ADR-080's
        # widening ladder; cross-scope sharing of it is the §6.5 explicit,
        # scoped, audited path, never this rank comparison.
        return False
    return memory.shared and SCOPE_RANK[reader.scope] <= SCOPE_RANK[memory_scope]


def propose_widen(memory: EpisodicMemory, target_scope: MemoryScope) -> ConsentTask:
    """Build a pending ConsentTask widening memory.scope to target_scope (must be broader)."""
    current_scope = _scope_type(memory)
    if current_scope not in SCOPE_RANK or target_scope not in SCOPE_RANK:
        raise ScopeNarrowingError(
            f"scope widening is defined only on ADR-080's ladder; "
            f"current {current_scope!r}, target {target_scope!r}"
        )
    if SCOPE_RANK[target_scope] <= SCOPE_RANK[current_scope]:
        raise ScopeNarrowingError(
            f"target scope {target_scope} is not broader than current scope {current_scope}"
        )
    owner = memory.user_id or memory.agent_id or ""
    return ConsentTask(
        memory_id=memory.memory_id,
        summary=memory.content,
        current_scope=current_scope,
        target_scope=target_scope,
        owner=owner,
    )


def resolve_consent(task: ConsentTask, decision: Literal["approve", "reject"]) -> ConsentTask:
    """Move a pending ConsentTask to approved or rejected."""
    new_status: ConsentStatus = "approved" if decision == "approve" else "rejected"
    return dataclasses.replace(task, status=new_status)


def apply_widen(memory: EpisodicMemory, task: ConsentTask) -> EpisodicMemory:
    """Widen memory.scope and mark it shared, only if task is approved; otherwise a no-op."""
    if task.status != "approved":
        return memory
    if task.target_scope is MemoryScope.PROJECT:
        project_id = memory.project_id or None
        widened_scope: MemoryScopeRef | MemoryScope = MemoryScopeRef(
            type=MemoryScope.PROJECT, project_id=project_id
        )
    elif task.target_scope in (MemoryScope.GLOBAL, MemoryScope.SYSTEM):
        widened_scope = MemoryScopeRef(type=task.target_scope)
    else:
        widened_scope = task.target_scope
    return dataclasses.replace(memory, scope=widened_scope, shared=True)
