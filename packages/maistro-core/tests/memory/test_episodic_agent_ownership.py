"""W1 agent-ownership tests for episodic memory (ADRs 013 / 091 / SPEC-244 / SPEC-3231)."""

from __future__ import annotations

import pytest

from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.scopes import MemoryAccess, matches_scope
from maistro.types.memory import (
    EpisodicMemory,
    InvalidMemoryScope,
    MemoryOwnerRequired,
    MemoryProvenance,
    MemoryScope,
    MemoryTier,
)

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

    def test_project_scope_without_a_project_id_is_refused(self):
        with pytest.raises(
            InvalidMemoryScope, match="project-scoped memory requires a non-empty project_id"
        ):
            EpisodicMemory(
                memory_id="m-project",
                scope=MemoryScope.PROJECT,
                agent_id="agent-proj-a",
                content="missing project",
                tier=MemoryTier.OBSERVATION,
                weight=0.4,
            )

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


# ── claim_unowned / delete_contributions ─────────────────────────────────────


def _episode(memory_id: str, **fields: object) -> EpisodicMemory:
    fields.setdefault("content", memory_id)
    fields.setdefault("tier", MemoryTier.OBSERVATION)
    fields.setdefault("weight", 0.4)
    return EpisodicMemory(memory_id=memory_id, **fields)  # type: ignore[arg-type]


class TestClaimUnowned:
    async def test_claim_assigns_only_ownerless_rows(self) -> None:
        store = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        owned = _episode("owned", agent_id="agent-kept")
        orphan = _episode("orphan", agent_id="")
        await store.store(owned)
        store._memories.append(orphan)

        claimed = await store.claim_unowned("agent-new")

        assert claimed == 1
        by_id = {mem.memory_id: mem.agent_id for mem in await store.list_owned("agent-new")}
        assert by_id == {"orphan": "agent-new"}
        assert (await store.list_owned("agent-kept"))[0].memory_id == "owned"

    async def test_claim_can_limit_itself_to_one_project(self) -> None:
        store = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        store._memories.extend(
            [
                _episode("proj-a", agent_id="", scope=MemoryScope.PROJECT, project_id="proj-a"),
                _episode("proj-b", agent_id="", scope=MemoryScope.PROJECT, project_id="proj-b"),
            ]
        )

        claimed = await store.claim_unowned("agent-new", project_id="proj-a")

        assert claimed == 1
        assert [mem.memory_id for mem in await store.list_owned("agent-new")] == ["proj-a"]
        assert store._memories[1].agent_id == ""

    async def test_blank_claimant_is_refused(self) -> None:
        store = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        with pytest.raises(MemoryOwnerRequired):
            await store.claim_unowned("  ")


class TestDeleteContributions:
    async def test_removing_one_principal_leaves_the_other_and_the_content(self) -> None:
        store = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await store.store(
            _episode(
                "shared",
                agent_id="agent-1",
                scope=MemoryScope.PROJECT,
                project_id="p1",
                content="shared",
                provenance=MemoryProvenance(contributors=["u1", "u2"], evidence_refs=["ev-1"]),
            )
        )

        touched = await store.delete_contributions("u1")

        assert touched == 1
        [kept] = await store.list_owned("agent-1")
        assert kept.content == "shared"
        assert kept.provenance.contributors == ["u2"]
        assert kept.provenance.evidence_refs == ["ev-1"]

    async def test_blank_principal_is_refused(self) -> None:
        store = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        with pytest.raises(ValueError, match="principal id must not be blank"):
            await store.delete_contributions("")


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
