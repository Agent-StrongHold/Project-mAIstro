"""Ownership branches the happy-path memory suites do not take."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from maistro.container import Container
from maistro.memory.episodic.sharing import _scope_type, apply_widen, can_read, propose_widen
from maistro.memory.scopes import MemoryAccess
from maistro.memory.user_model.promotion import PromotionRefusedError, promote_evidence
from maistro.memory.user_model.store import InMemoryUserModelStore
from maistro.memory.working.indexed import WorkspaceWorkingMemoryProjection, _scope_key
from maistro.persistence.episodic_rows import _provenance, _row_provenance, _scope, from_row
from maistro.security.sentinel.audit import InMemoryAuditLog
from maistro.types.memory import (
    EpisodicMemory,
    MemoryProvenance,
    MemoryScope,
    MemoryScopeRef,
    MemoryTier,
)

pytestmark = [pytest.mark.contract("behavioral")]


def _memory(**fields: Any) -> EpisodicMemory:
    fields.setdefault("memory_id", "m1")
    fields.setdefault("content", "learned something")
    fields.setdefault("tier", MemoryTier.OBSERVATION)
    fields.setdefault("weight", 0.3)
    fields.setdefault("agent_id", "agent-1")
    fields.setdefault("user_id", "u1")
    return EpisodicMemory(**fields)


def test_scope_readers_accept_a_legacy_enum_and_an_unknown_spelling() -> None:
    memory = _memory()
    memory.scope = MemoryScope.USER
    assert _scope_type(memory) is MemoryScope.USER
    memory.scope = "team"
    assert _scope_type(memory) is MemoryScope.TEAM
    memory.scope = MemoryScope.AGENT
    assert _scope_type(memory) is MemoryScope.AGENT
    assert _scope_key(MemoryScope.GLOBAL) == str(MemoryScope.GLOBAL)
    assert _scope_key(MemoryScopeRef(type=MemoryScope.PROJECT, project_id="p1")) == "project:p1"
    assert _scope_key("custom") == "custom"


def test_a_user_scoped_reader_sees_only_their_own_record() -> None:
    memory = _memory(user_id="u1")
    memory.scope = MemoryScope.USER
    reader = SimpleNamespace(scope=MemoryScope.USER, agent_id=None, user_id="u1")
    other = SimpleNamespace(scope=MemoryScope.USER, agent_id=None, user_id="u2")
    assert can_read(reader, memory) is True
    assert can_read(other, memory) is False

    memory.scope = MemoryScopeRef(type=MemoryScope.GLOBAL)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            "maistro.memory.episodic.sharing._scope_type",
            lambda _memory: "not-ranked",
        )
        assert can_read(reader, memory) is False


def test_widen_to_project_or_a_legacy_scope_keeps_the_target_shape() -> None:
    memory = _memory(scope=MemoryScope.PROJECT, project_id="proj-1")
    project_task = propose_widen(memory, MemoryScope.GLOBAL)
    approved = project_task.__class__(
        memory_id=project_task.memory_id,
        summary=project_task.summary,
        current_scope=project_task.current_scope,
        target_scope=MemoryScope.PROJECT,
        owner=project_task.owner,
        status="approved",
    )
    widened = apply_widen(memory, approved)
    assert widened.scope == MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-1")
    assert widened.shared is True

    legacy = approved.__class__(
        memory_id=approved.memory_id,
        summary=approved.summary,
        current_scope=approved.current_scope,
        target_scope=MemoryScope.USER,
        owner=approved.owner,
        status="approved",
    )
    kept = apply_widen(memory, legacy)
    assert kept.shared is True
    assert kept.scope == MemoryScopeRef(type=MemoryScope.PROJECT, project_id="proj-1")


@pytest.mark.asyncio
async def test_promotion_refuses_a_scope_that_is_not_an_ownership_scope() -> None:
    memory = _memory()
    memory.scope = "not-a-scope"
    with pytest.raises(PromotionRefusedError, match="not a promotable ownership scope"):
        await promote_evidence(
            memory,
            acting_user_id="u1",
            store=InMemoryUserModelStore(),
            audit_log=InMemoryAuditLog(),
        )


@pytest.mark.asyncio
async def test_legacy_recall_kwargs_build_an_access_context() -> None:
    projection = WorkspaceWorkingMemoryProjection(workspace_id="ws-a")
    await projection.hydrate([_memory(content="postgres secrets")])
    hits = await projection.recall("postgres", agent_id="agent-1", user_id="u1")
    assert [hit.memory.memory_id for hit in hits] == ["m1"]
    assert WorkspaceWorkingMemoryProjection._access_from_kwargs(
        None, {"user_id": "u1", "project_id": "p1"}
    ) == MemoryAccess(agent_id="", principal_id="u1", project_id="p1")


@pytest.mark.asyncio
async def test_chat_hydration_names_no_agent_without_a_caller_or_store() -> None:
    owner = SimpleNamespace(
        persistent_agent_store=None,
        _chat_actor_principal=Container._chat_actor_principal,
    )
    assert await Container._chat_memory_agent_id(owner, None) == ""
    assert await Container._chat_memory_agent_id(owner, SimpleNamespace(user_id="u1")) == ""

    class _Store:
        async def get_personal_agent(self, principal: str) -> Any:
            if principal == "missing":
                return None
            return SimpleNamespace(agent_id="agent-9")

    owner.persistent_agent_store = _Store()
    assert await Container._chat_memory_agent_id(owner, SimpleNamespace(user_id="missing")) == ""
    assert await Container._chat_memory_agent_id(owner, SimpleNamespace(username="u1")) == "agent-9"


def test_row_provenance_covers_legacy_blank_and_corrupt_shapes() -> None:
    assert _provenance(None) is None
    assert _provenance("") is None
    assert _provenance("[1]") == MemoryProvenance()
    assert _provenance('{"contributors": ["u1"]}') == MemoryProvenance(contributors=["u1"])

    class _Row(dict):
        def get(self, key: str, default: Any = None) -> Any:
            return dict.get(self, key, default)

    legacy = _Row(user_id="u1", provenance=None)
    assert _row_provenance(legacy).contributors == ["u1"]
    assert _row_provenance(_Row(provenance=None)).contributors == []
    assert _row_provenance(object()).contributors == []
    assert _scope(_Row(scope="")) is MemoryScope.GLOBAL

    row = {
        "memory_id": "m1",
        "tier": "observation",
        "content": "note",
        "weight": 0.3,
        "org_id": "",
        "team_id": "",
        "agent_id": None,
        "user_id": "u1",
        "scope": "",
        "project_id": "",
        "source": "",
        "context": "{}",
        "reinforcement_count": 0,
        "contradiction_count": 0,
        "created_at": "2026-12-30T00:00:00+00:00",
        "last_accessed_at": "2026-12-30T00:00:00+00:00",
        "deleted": 0,
        "decay_rate": 0.01,
        "shared": 0,
        "flagged_for_review": 0,
        "run_id": None,
        "node_run_id": None,
        "attempt_id": None,
        "provenance": None,
    }
    record = from_row(row)
    assert record.scope.type is MemoryScope.GLOBAL
    assert record.provenance.contributors == ["u1"]
