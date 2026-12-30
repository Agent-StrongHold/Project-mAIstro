"""Tests for memory types, tiers, and access-context filtering (W1 §4.2).

The W1 ownership model replaces ADR-013's OR-composed scope hierarchy with
`MemoryAccess` (owner AND scope, fail-closed). These tests cover the same
type-level concerns as the original ADR-013 file plus the new ownership types.
"""

from __future__ import annotations

from maistro.memory.scopes import MemoryAccess, matches_scope
from maistro.memory.types import (
    WEIGHT_BOUNDS,
    EpisodicMemory,
    Learning,
    MemoryScope,
    MemoryScopeRef,
    MemoryTier,
    Outcome,
)


class TestWeightBounds:
    def test_regret_floor_is_0_6(self) -> None:
        lo, hi = WEIGHT_BOUNDS[MemoryTier.REGRET]
        assert lo == 0.6
        assert hi == 1.0

    def test_wisdom_floor_is_0_9(self) -> None:
        lo, hi = WEIGHT_BOUNDS[MemoryTier.WISDOM]
        assert lo == 0.9
        assert hi == 1.0

    def test_observation_ceiling_is_0_5(self) -> None:
        lo, hi = WEIGHT_BOUNDS[MemoryTier.OBSERVATION]
        assert lo == 0.1
        assert hi == 0.5

    def test_all_tiers_have_bounds(self) -> None:
        for tier in MemoryTier:
            assert tier in WEIGHT_BOUNDS


class TestMemoryAccessConstruction:
    def test_default_is_unresolved(self) -> None:
        access = MemoryAccess(agent_id="", principal_id="")
        assert not access.resolved

    def test_agent_and_principal_stored(self) -> None:
        access = MemoryAccess(agent_id="agent-a", principal_id="user-a")
        assert access.agent_id == "agent-a"
        assert access.principal_id == "user-a"

    def test_project_id_stored(self) -> None:
        access = MemoryAccess(agent_id="agent-a", principal_id="user-a", project_id="proj-1")
        assert access.project_id == "proj-1"

    def test_empty_project_id_normalises_to_none(self) -> None:
        access = MemoryAccess(agent_id="agent-a", principal_id="user-a", project_id="")
        assert access.project_id is None

    def test_resolved_when_both_agent_and_principal_are_non_blank(self) -> None:
        access = MemoryAccess(agent_id="agent-a", principal_id="user-a")
        assert access.resolved


def _global(agent_id: str, project_id: str | None = None) -> EpisodicMemory:
    return EpisodicMemory(
        memory_id="m-global",
        scope=MemoryScopeRef(type=MemoryScope.GLOBAL),
        agent_id=agent_id,
        content="x",
        tier=MemoryTier.OBSERVATION,
        weight=0.3,
    )


def _project(agent_id: str, project_id: str) -> EpisodicMemory:
    return EpisodicMemory(
        memory_id=f"m-proj-{project_id}",
        scope=MemoryScopeRef(type=MemoryScope.PROJECT, project_id=project_id),
        agent_id=agent_id,
        content="x",
        tier=MemoryTier.OBSERVATION,
        weight=0.3,
    )


class TestMatchesScope:
    def test_another_agents_global_is_invisible(self) -> None:
        mem = _global(agent_id="agent-b")
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a")
        assert not matches_scope(mem, access)

    def test_own_global_is_visible(self) -> None:
        mem = _global(agent_id="agent-a")
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a")
        assert matches_scope(mem, access)

    def test_cross_project_memory_is_invisible(self) -> None:
        mem = _project(agent_id="agent-a", project_id="proj-a")
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-b")
        assert not matches_scope(mem, access)

    def test_same_project_memory_is_visible(self) -> None:
        mem = _project(agent_id="agent-a", project_id="proj-a")
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-a")
        assert matches_scope(mem, access)

    def test_global_memory_cross_project_still_visible(self) -> None:
        """Global scope is not project-bound; the owning agent's globals are
        visible in every project context."""
        mem = _global(agent_id="agent-a")
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a", project_id="proj-b")
        assert matches_scope(mem, access)

    def test_unresolved_access_matches_nothing(self) -> None:
        mem = _global(agent_id="agent-a")
        access = MemoryAccess(agent_id="", principal_id="")
        assert not matches_scope(mem, access)

    def test_missing_access_matches_nothing(self) -> None:
        mem = _global(agent_id="agent-a")
        assert not matches_scope(mem, None)

    def test_project_scoped_row_without_project_id_is_invisible(self) -> None:
        """Without a project id in the access context, project-scoped rows are
        never returned (AC-53 read-side sibling rule)."""
        mem = _project(agent_id="agent-a", project_id="proj-a")
        access = MemoryAccess(agent_id="agent-a", principal_id="agent-a")  # no project_id
        assert not matches_scope(mem, access)


class TestLearningDataclass:
    def test_default_scope_is_agent(self) -> None:
        lr = Learning(learning="do X")
        assert lr.scope == MemoryScope.AGENT

    def test_default_hit_count(self) -> None:
        lr = Learning()
        assert lr.hit_count == 0

    def test_trigger_keys_default_empty(self) -> None:
        lr = Learning()
        assert lr.trigger_keys == []


class TestOutcomeDataclass:
    def test_default_success_true(self) -> None:
        o = Outcome()
        assert o.success is True

    def test_created_at_set(self) -> None:
        o = Outcome()
        assert o.created_at is not None
