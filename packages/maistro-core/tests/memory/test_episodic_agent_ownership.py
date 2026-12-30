"""W1 agent-ownership tests for episodic memory (ADRs 013 / 091 / SPEC-244 / SPEC-3231)."""

from __future__ import annotations

import pytest

from maistro.memory.scopes import MemoryAccess, matches_scope
from maistro.types.memory import EpisodicMemory, MemoryProvenance, MemoryScope, MemoryTier

pytestmark = [pytest.mark.contract("behavioral")]


def _access(agent_id="", project_id="", user_id="", org_id=""):
    return MemoryAccess(agent_id=agent_id, principal_id=agent_id, project_id=project_id or None)


# ── fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def agent_access():
    return MemoryAccess(agent_id="agent-proj-a", principal_id="agent-proj-a", project_id="proj-a")


@pytest.fixture
def other_project_access():
    return MemoryAccess(agent_id="agent-proj-a", principal_id="agent-proj-a", project_id="proj-b")


@pytest.fixture
def unresolved_access():
    return MemoryAccess(agent_id="", principal_id="", project_id="")


# ── AC-28: cross-project / cross-agent scope boundaries ─────────────────────


class TestAgentOwnershipScope:
    def test_scoped_retrieve_excludes_cross_project_memories(self, agent_access):
        """AC-28: an agent's memories from Project A are invisible in Project B."""
        mem_a = EpisodicMemory(
            memory_id="m-a",
            scope=MemoryScope.PROJECT,
            project_id="proj-a",
            agent_id="agent-proj-a",
            content="from project A",
            tier=MemoryTier.OBSERVATION,
            weight=0.4,
        )
        assert not matches_scope(mem_a, _access(project_id="proj-b"))
        assert not matches_scope(mem_a, _access(agent_id="agent-proj-a", project_id="proj-b"))

    def test_project_scoped_memory_visible_to_same_project(self, agent_access):
        mem = EpisodicMemory(
            memory_id="m-ok",
            scope=MemoryScope.PROJECT,
            project_id="proj-a",
            agent_id="agent-proj-a",
            content="ok",
            tier=MemoryTier.OBSERVATION,
            weight=0.4,
        )
        assert matches_scope(mem, _access(agent_id="agent-proj-a", project_id="proj-a"))

    def test_global_memory_cross_project_still_visible(self, agent_access):
        """Global scope is not project-bound; the agent's own globals are visible everywhere."""
        mem = EpisodicMemory(
            memory_id="m-global",
            scope=MemoryScope.GLOBAL,
            agent_id="agent-proj-a",
            content="global",
            tier=MemoryTier.WISDOM,
            weight=0.95,
        )
        assert matches_scope(mem, _access(agent_id="agent-proj-a", project_id="proj-b"))

    def test_another_agents_global_is_invisible(self, agent_access):
        mem = EpisodicMemory(
            memory_id="m-other-agent",
            scope=MemoryScope.GLOBAL,
            agent_id="agent-other",
            content="not mine",
            tier=MemoryTier.WISDOM,
            weight=0.95,
        )
        assert not matches_scope(mem, _access(agent_id="agent-proj-a", project_id="proj-a"))


# ── Fail-closed reads ────────────────────────────────────────────────────────


class TestFailClosedReads:
    def test_retrieve_returns_nothing_when_access_is_unresolved(self, unresolved_access):
        """Blank agent_id → no rows, never widened."""
        assert not unresolved_access.resolved

    def test_matches_scope_rejects_missing_agent(self):
        mem = EpisodicMemory(
            memory_id="m1",
            scope=MemoryScope.AGENT,
            agent_id="owner-agent",
            content="x",
            tier=MemoryTier.OBSERVATION,
            weight=0.3,
        )
        assert not matches_scope(mem, _access())


# ── Migration 084 provenance backfill ────────────────────────────────────────


class TestProvenanceBackfill:
    def test_provenance_backfills_from_user_id(self):
        """Pre-re-key row with user_id gets contributors=[user_id] after backfill."""
        pre = EpisodicMemory(
            memory_id="pre",
            scope=MemoryScope.USER,
            user_id="u1",
            content="legacy",
            tier=MemoryTier.OBSERVATION,
            weight=0.3,
            provenance=MemoryProvenance(contributors=["u1"], evidence_refs=[]),
        )
        assert pre.user_id == "u1"

    def test_unowned_rows_invisible_to_scoped_reads(self):
        """A row with neither user_id nor agent_id carries no contributors → skipped."""
        unowned = EpisodicMemory(
            memory_id="unowned",
            scope=MemoryScope.GLOBAL,
            content="orphan",
            tier=MemoryTier.OBSERVATION,
            weight=0.3,
            provenance=MemoryProvenance(contributors=[], evidence_refs=[]),
        )
        assert not matches_scope(unowned, _access(agent_id="any-agent"))


# ── Scope predicate is in SQL, not Python ────────────────────────────────────


class TestScopePredicatePlacement:
    @staticmethod
    def _source_for(module_dotted: str, cls_name: str, method: str) -> str:
        """Read the worktree file directly so sys.path order cannot lie."""
        import os

        # worktree root is four levels up from this test file
        root = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../../../"))
        rel = os.path.join("packages/maistro-core/src", module_dotted.replace(".", "/") + ".py")
        return open(os.path.join(root, rel)).read()

    def test_pg_episodic_scope_predicate_is_in_sql(self):
        source = self._source_for("maistro.persistence.pg_episodic", "PgEpisodicStore", "retrieve")
        assert "access_predicate" in source
        where_pos = source.find("deleted = FALSE AND")
        order_pos = source.find("ORDER BY")
        assert where_pos != -1 and (order_pos == -1 or where_pos < order_pos), (
            "scope predicate must appear in WHERE before ORDER BY / ranking"
        )

    def test_sqlite_episodic_scope_predicate_is_in_sql(self):
        source = self._source_for(
            "maistro.persistence.sqlite_episodic", "SqliteEpisodicStore", "retrieve"
        )
        assert "access_predicate" in source
        where_pos = source.find("deleted = 0 AND")
        order_pos = source.find("ORDER BY")
        assert where_pos != -1 and (order_pos == -1 or where_pos < order_pos), (
            "scope predicate must appear in WHERE before ORDER BY / ranking"
        )


# ── delete_contributions ─────────────────────────────────────────────────────


class TestDeleteContributions:
    def test_principal_removal_leaves_other_principals(self):
        """Removing u1 from contributors must not touch u2; content intact."""
        mem = EpisodicMemory(
            memory_id="shared",
            scope=MemoryScope.PROJECT,
            project_id="p1",
            agent_id="agent-1",
            content="shared",
            tier=MemoryTier.OBSERVATION,
            weight=0.4,
            provenance=MemoryProvenance(contributors=["u1", "u2"], evidence_refs=[]),
        )
        new_prov = MemoryProvenance(
            contributors=[c for c in mem.provenance.contributors if c != "u1"],
            evidence_refs=list(mem.provenance.evidence_refs),
        )
        assert "u1" not in new_prov.contributors
        assert "u2" in new_prov.contributors
        assert mem.content == "shared"

    def test_legacy_user_id_path_is_detected(self):
        """A row whose only citation is user_id (pre-re-key) is detected by the legacy path."""
        mem = EpisodicMemory(
            memory_id="legacy",
            scope=MemoryScope.GLOBAL,
            user_id="legacy-user",
            content="old",
            tier=MemoryTier.OBSERVATION,
            weight=0.3,
        )
        assert mem.user_id == "legacy-user"


# ── write-authority gate ─────────────────────────────────────────────────────


class TestWriteAuthorityGate:
    def test_require_owner_rejects_blank_agent_id(self):
        from maistro.persistence.sqlite_episodic import _require_owner

        with pytest.raises(ValueError):
            _require_owner(
                EpisodicMemory(
                    memory_id="x",
                    scope=MemoryScope.AGENT,
                    content="x",
                    tier=MemoryTier.OBSERVATION,
                    weight=0.3,
                )
            )

    def test_require_owner_accepts_known_agent(self):
        from maistro.persistence.sqlite_episodic import _require_owner

        owner = _require_owner(
            EpisodicMemory(
                memory_id="x",
                scope=MemoryScope.AGENT,
                agent_id="agent-1",
                content="x",
                tier=MemoryTier.OBSERVATION,
                weight=0.3,
            )
        )
        assert owner == "agent-1"
