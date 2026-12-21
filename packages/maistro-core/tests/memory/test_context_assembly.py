"""Tests for ContextAssemblyPolicy (SPEC-244 / ADR-091)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import aiosqlite
import pytest

from maistro.agents.context_builder import ContextBuilder
from maistro.memory import context_assembly as ca_mod
from maistro.memory.context_assembly import (
    _LAYER1_LIMIT,
    _LAYER4_SNIPPET_CHARS,
    _WORKING_REBUILD_MIN_INTERVAL_S,
    ALWAYS_INCLUDE_WEIGHT,
    DefaultContextAssemblyPolicy,
    _pack,
    _render_graph_context,
)
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.outcomes import InMemoryOutcomeStore
from maistro.memory.scopes import MemoryAccess
from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryTier, Outcome
from maistro.memory.working.manager import WorkingMemoryManager
from maistro.persistence.sqlite_episodic import SqliteEpisodicStore
from maistro.projects.store import InMemoryProjectStore
from maistro.protocols.memory import EpisodicStore
from maistro.types.agent import AgentIdentity
from maistro.types.memory import MemoryScopeRef


def _mem(
    tier: MemoryTier, weight: float, memory_id: str = "m1", project_id: str = "p1"
) -> EpisodicMemory:
    """An agent-owned memory in the owner's **project** scope (W1 #3231).

    A legacy ``AGENT`` scope plus a non-empty ``project_id`` re-keys by the
    migration-084 rule to ``MemoryScopeRef(PROJECT, project_id)`` — see
    ``EpisodicMemory.__post_init__``. So this is a project-scoped record by
    construction; ``_global_mem`` is the owner's agent-wide memory.
    """
    return EpisodicMemory(
        memory_id=memory_id,
        tier=tier,
        weight=weight,
        content="some content",
        org_id="org-1",
        team_id="team-1",
        agent_id="agent-1",
        scope=MemoryScope.AGENT,
        project_id=project_id,
    )


def _global_mem(
    tier: MemoryTier, weight: float, memory_id: str = "g1", agent_id: str = "agent-1"
) -> EpisodicMemory:
    """An agent-owned memory in the owner's **global** scope (W1 #3231).

    Under the ownership model the owner's global memory is what follows the
    agent across projects — the pre-W1 "agent-wide" recall — and it is
    visible both with and without a project context.
    """
    return EpisodicMemory(
        memory_id=memory_id,
        tier=tier,
        weight=weight,
        content="some content",
        org_id="org-1",
        team_id="team-1",
        agent_id=agent_id,
        scope=MemoryScope.GLOBAL,
    )


@pytest.fixture
def policy() -> DefaultContextAssemblyPolicy:
    return DefaultContextAssemblyPolicy(
        episodic_store=InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
        outcome_store=InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
        project_store=InMemoryProjectStore(),
    )


class TestLayer0:
    async def test_returns_profile_markdown(self, policy: DefaultContextAssemblyPolicy) -> None:
        project = await policy.project_store.create(
            owner_user_id="u1", name="Proj", profile_markdown="Build a rocket."
        )
        text = await policy.layer0(project.id)
        assert text == "Build a rocket."

    async def test_unknown_project_returns_empty(
        self, policy: DefaultContextAssemblyPolicy
    ) -> None:
        text = await policy.layer0("does-not-exist")
        assert text == ""


class TestLayer1:
    async def test_includes_wisdom_unconditionally(
        self, policy: DefaultContextAssemblyPolicy
    ) -> None:
        await policy.episodic_store.store(_mem(MemoryTier.WISDOM, 0.95))
        text = await policy.layer1(
            run_id="r1", agent_id="agent-1", session_id="s1", project_id="p1"
        )
        assert "some content" in text

    async def test_excludes_low_weight_observation(
        self, policy: DefaultContextAssemblyPolicy
    ) -> None:
        await policy.episodic_store.store(_mem(MemoryTier.OBSERVATION, 0.2))
        text = await policy.layer1(
            run_id="r1", agent_id="agent-1", session_id="s1", project_id="p1"
        )
        assert text == ""

    async def test_includes_mid_weight_opinion(self, policy: DefaultContextAssemblyPolicy) -> None:
        await policy.episodic_store.store(_mem(MemoryTier.OPINION, 0.5))
        text = await policy.layer1(
            run_id="r1", agent_id="agent-1", session_id="s1", project_id="p1"
        )
        assert "some content" in text


@pytest.fixture(params=["memory", "sqlite", "memory-hot", "sqlite-hot"])
async def two_project_policy(
    request: pytest.FixtureRequest,
) -> AsyncIterator[DefaultContextAssemblyPolicy]:
    """One agent id with an AGENT-scope memory in each of Projects A and B.

    Exercise both stores directly and through the real working projection,
    hydrated from the same authoritative store, without mocked retrieval.
    """
    conn: aiosqlite.Connection | None = None
    store: EpisodicStore
    if request.param.startswith("sqlite"):
        conn = await aiosqlite.connect(":memory:")
        sqlite_store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await sqlite_store.ensure_schema()
        store = sqlite_store
    else:
        store = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    for project, text in (("A", "alpha widget secret"), ("B", "beta widget plan")):
        memory = _mem(MemoryTier.OPINION, 0.5, memory_id=f"m-{project}", project_id=project)
        memory.content = text
        await store.store(memory)
    try:
        yield DefaultContextAssemblyPolicy(
            episodic_store=store,
            outcome_store=InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            project_store=InMemoryProjectStore(),
            working_memory=(
                WorkingMemoryManager(workspace_id="ws-1", episodic_store=store)
                if request.param.endswith("-hot")
                else None
            ),
        )
    finally:
        if conn is not None:
            await conn.close()


class TestLayer1IsProjectScoped:
    """An agent id reused across Projects must not recall the other Project's memory (#1047).

    W1 #3231 re-keys what "agent-wide" means. Under the ownership model a
    memory is either the owner's **global** memory (follows the agent across
    projects) or **project**-scoped (visible only inside that project). The
    fixtures here are project-scoped, so a blank project context reads none
    of them — that is fail-closed, not a regression: the pre-W1 "blank project
    sees every project" widening is exactly the §4.6 defect. The agent's
    global memory is what a blank project still recalls (``_global_mem``).
    """

    @pytest.mark.parametrize("query", ["", "widget"])
    async def test_assemble_recalls_only_the_current_projects_memory(
        self, two_project_policy: DefaultContextAssemblyPolicy, query: str
    ) -> None:
        text = await two_project_policy.assemble(
            project_id="B",
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=10_000,
            query=query,
        )
        assert "beta widget plan" in text
        assert "alpha widget secret" not in text

    @pytest.mark.parametrize("query", ["", "widget"])
    async def test_blank_project_reads_only_the_owners_global_memory(
        self, two_project_policy: DefaultContextAssemblyPolicy, query: str
    ) -> None:
        # Project rows are unreachable without a project context (§4.2), so
        # neither project's memory leaks into a blank-project read …
        text = await two_project_policy.layer1(
            run_id="r1", agent_id="agent-1", session_id="s1", query=query
        )
        assert "alpha widget secret" not in text
        assert "beta widget plan" not in text
        # … while the owner's global memory is visible there and in either
        # project — the one memory that follows the agent everywhere. Its
        # content names the query term so the ranked (query) path finds it.
        global_memory = _global_mem(MemoryTier.OPINION, 0.5, memory_id="g-agent")
        global_memory.content = "agent widget memory"
        await two_project_policy.episodic_store.store(global_memory)
        for project in ("", "A", "B"):
            text = await two_project_policy.layer1(
                run_id="r1", agent_id="agent-1", session_id="s1", query=query, project_id=project
            )
            assert "agent widget memory" in text, project
            assert ("alpha widget secret" in text) == (project == "A")
            assert ("beta widget plan" in text) == (project == "B")

    @pytest.mark.parametrize("query", ["", "widget"])
    async def test_memory_is_never_guessed_into_a_project_it_was_not_recorded_for(
        self, policy: DefaultContextAssemblyPolicy, query: str
    ) -> None:
        # Under the ownership model there is no "unattributed" scope: a
        # memory is the owner's global memory or it is recorded for exactly
        # one project (§4.1). A blank project id re-keys to GLOBAL — visible
        # from every project, which is correct and not a promotion; a memory
        # recorded for project A is invisible from project B. What can never
        # happen is a memory being *placed* in a project it was not recorded
        # for, so the row's scope ref is the same before and after a read.
        global_memory = _mem(MemoryTier.OPINION, 0.5, memory_id="m-none", project_id="")
        global_memory.content = "widget global"
        await policy.episodic_store.store(global_memory)
        project_a = _mem(MemoryTier.OPINION, 0.5, memory_id="m-A", project_id="A")
        project_a.content = "widget alpha"
        await policy.episodic_store.store(project_a)
        seen = await policy.episodic_store.list_by_scope(
            access=MemoryAccess(agent_id="agent-1", principal_id="agent-1", project_id="B")
        )
        assert [m.memory_id for m in seen] == ["m-none"]
        assert isinstance(seen[0].scope, MemoryScopeRef)
        assert seen[0].scope.type == MemoryScope.GLOBAL
        # From project B: the owner's global memory is reachable, project A's
        # never is — on the ranked (query) path and the weight-ordered one.
        text = await policy.layer1(
            run_id="r1", agent_id="agent-1", session_id="s1", query=query, project_id="B"
        )
        assert "widget global" in text
        assert "widget alpha" not in text

    @pytest.mark.parametrize("query", ["", "widget"])
    async def test_owners_global_memory_is_visible_in_every_project(
        self, two_project_policy: DefaultContextAssemblyPolicy, query: str
    ) -> None:
        # The owner's global memory is the agent-wide recall: visible with a
        # project context and without one, never *promoted* into a project
        # (it stays global), never hidden by the project filter.
        memory = _global_mem(MemoryTier.WISDOM, 0.95, memory_id="g-wisdom")
        memory.content = "agent-wide widget secret"
        await two_project_policy.episodic_store.store(memory)
        for project in ("", "A", "B"):
            text = await two_project_policy.layer1(
                run_id="r1", agent_id="agent-1", session_id="s1", query=query, project_id=project
            )
            assert "agent-wide widget secret" in text, project
        listed = await two_project_policy.episodic_store.list_by_scope(
            access=MemoryAccess(agent_id="agent-1", principal_id="agent-1", project_id="B")
        )
        assert isinstance(listed[0].scope, MemoryScopeRef)
        assert listed[0].scope.type == MemoryScope.GLOBAL

    @pytest.mark.parametrize("project_id", [" ", " B ", "missing"])
    @pytest.mark.parametrize("query", ["", "widget"])
    async def test_nonempty_project_is_an_exact_filter(
        self, two_project_policy: DefaultContextAssemblyPolicy, project_id: str, query: str
    ) -> None:
        # In particular, whitespace must never normalize to an unscoped read —
        # and a project id that is not exactly "B" sees none of B's rows.
        text = await two_project_policy.layer1("r1", "agent-1", "s1", query, project_id=project_id)
        assert "alpha widget secret" not in text
        assert "beta widget plan" not in text

    @pytest.mark.parametrize("query", ["", "widget"])
    async def test_project_filter_does_not_replace_agent_filter(
        self, two_project_policy: DefaultContextAssemblyPolicy, query: str
    ) -> None:
        text = await two_project_policy.layer1("r1", "another-agent", "s1", query, project_id="B")
        assert text == ""

    async def test_context_builder_preserves_layer1_project_scope(
        self, two_project_policy: DefaultContextAssemblyPolicy
    ) -> None:
        # Lowercase fixtures intentionally isolate Layer 1 from graph entities.
        # This pins prompt plumbing, not the separate Layer 4 visibility policy.
        class EmptyPrompts:
            async def get(self, name: str) -> str:
                return ""

        messages, _ = await ContextBuilder().build(
            [{"role": "user", "content": "widget"}],
            AgentIdentity(name="agent-1", model="m", soul_prompt_name="none"),
            prompt_manager=EmptyPrompts(),
            context_assembly_policy=two_project_policy,
            agent_id="agent-1",
            org_id="org-1",
            project_id="B",
        )
        assert messages[0]["role"] == "system"
        content = str(messages[0]["content"])
        assert "<maistro:memory>" in content
        assert "beta widget plan" in content
        assert "alpha widget secret" not in content
        if two_project_policy.working_memory is not None:
            assert (
                two_project_policy.working_memory.projection(agent_id="agent-1").stats.records == 2
            )


class TestLayer2:
    async def test_returns_empty_placeholder(self, policy: DefaultContextAssemblyPolicy) -> None:
        text = await policy.layer2(session_id="s1", budget_tokens=1000)
        assert text == ""


class TestLayer3:
    async def test_excludes_non_wisdom_episodic(self, policy: DefaultContextAssemblyPolicy) -> None:
        await policy.episodic_store.store(_mem(MemoryTier.LESSON, 0.8))
        text = await policy.layer3(project_id="p1", agent_id="agent-1")
        assert "some content" not in text

    async def test_includes_wisdom_episodic(self, policy: DefaultContextAssemblyPolicy) -> None:
        await policy.episodic_store.store(_mem(MemoryTier.WISDOM, 0.95))
        text = await policy.layer3(project_id="p1", agent_id="agent-1")
        assert "some content" in text

    async def test_no_owner_reads_no_wisdom(self, policy: DefaultContextAssemblyPolicy) -> None:
        # The wisdom set is the access context's own (§4.3): with no agent to
        # own it there is no context, and an absent context reads nothing.
        await policy.episodic_store.store(_mem(MemoryTier.WISDOM, 0.95))
        assert await policy.layer3(project_id="p1") == ""
        assert await policy.layer3(project_id="p1", agent_id="another-agent") == ""


class TestLayer4:
    async def test_returns_empty_placeholder(self, policy: DefaultContextAssemblyPolicy) -> None:
        text = await policy.layer4(project_id="p1")
        assert text == ""


class TestAssemble:
    async def test_missing_org_does_not_inject_global_outcome_context(
        self, policy: DefaultContextAssemblyPolicy
    ) -> None:
        await policy.outcome_store.record(
            Outcome(
                task_type="",
                success=False,
                error_type="secret-org-a",
                org_id="org-a",
                project_id="p1",
            )
        )

        text = await policy.assemble(
            project_id="p1",
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=10_000,
        )

        assert "secret-org-a" not in text

    async def test_concatenates_layers_in_order(self, policy: DefaultContextAssemblyPolicy) -> None:
        project = await policy.project_store.create(
            owner_user_id="u1", name="Proj", profile_markdown="CONSTRAINTS"
        )
        await policy.episodic_store.store(_mem(MemoryTier.WISDOM, 0.95, project_id=project.id))
        text = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=10_000,
        )
        assert text.index("CONSTRAINTS") < text.index("some content")

    async def test_layer0_never_truncated_even_under_tight_budget(
        self, policy: DefaultContextAssemblyPolicy
    ) -> None:
        project = await policy.project_store.create(
            owner_user_id="u1", name="Proj", profile_markdown="CONSTRAINTS" * 50
        )
        text = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=1,
        )
        assert "CONSTRAINTS" * 50 in text


class AdaptiveContextAssemblyPolicy(DefaultContextAssemblyPolicy):
    """A policy that adapts the context budget based on query length."""

    async def assemble(
        self,
        project_id: str,
        run_id: str,
        agent_id: str,
        session_id: str,
        budget_tokens: int,
        query: str = "",
        org_id: str = "",
    ) -> str:
        # Adaptive logic: increase the budget for longer queries (a proxy for a
        # more complex task) and decrease it for very short ones. This is the
        # seam epic #901's "adaptive top-k/context budgeting" leaf would tune;
        # here it exists only to prove the budget actually reaches the
        # production inclusion decision.
        query_len = len(query)
        if query_len > 100:
            adaptive_budget = int(budget_tokens * 1.5)
        elif query_len < 10:
            adaptive_budget = int(budget_tokens * 0.5)
        else:
            adaptive_budget = budget_tokens
        # Ensure the budget is at least 1 to avoid errors.
        adaptive_budget = max(1, adaptive_budget)
        return await super().assemble(
            project_id=project_id,
            run_id=run_id,
            agent_id=agent_id,
            session_id=session_id,
            budget_tokens=adaptive_budget,
            query=query,
            org_id=org_id,
        )


class TestAdaptiveContextBudgeting:
    """Exploratory spike for epic #901's adaptive top-k/context budgeting.

    The assertions pin real ADR-091 behavior, not the scaffold policy: a
    memory below `ALWAYS_INCLUDE_WEIGHT` (0.6) is packed only while it fits
    whole, so a budget change is observable as an inclusion flip.
    """

    @staticmethod
    def _adaptive_policy() -> AdaptiveContextAssemblyPolicy:
        return AdaptiveContextAssemblyPolicy(
            episodic_store=InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            outcome_store=InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            project_store=InMemoryProjectStore(),
        )

    async def test_adaptive_budget_affects_inclusion_of_budget_dependent_memory(
        self,
    ) -> None:
        # "widget widget" estimates to 3 tokens and sits in the budget band
        # (weight 0.5 < ALWAYS_INCLUDE_WEIGHT), so it is included only while
        # it fits whole. Base budget 5: the short query's 0.5x factor leaves
        # 2 tokens (memory dropped); the long query's 1.5x leaves 7 (kept).
        # The query words overlap the content so the ranker keeps the memory
        # in the pool either way; only the budget decides.
        policy = self._adaptive_policy()
        project = await policy.project_store.create(
            owner_user_id="u1", name="Proj", profile_markdown=""
        )
        memory = _mem(MemoryTier.OPINION, 0.5, memory_id="m-budget", project_id=project.id)
        memory.content = "widget widget"
        await policy.episodic_store.store(memory)

        text_short = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=5,
            query="widget",
        )
        text_long = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=5,
            query="widget " + "x" * 100,
        )
        assert "widget widget" not in text_short
        assert "widget widget" in text_long

    async def test_short_query_reduction_is_what_drops_the_memory(
        self,
    ) -> None:
        # Control for the flip above: the default policy at the same base
        # budget keeps the memory for the very same short query, so the
        # exclusion is the adaptive 0.5x factor, not the base budget.
        policy = DefaultContextAssemblyPolicy(
            episodic_store=InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            outcome_store=InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            project_store=InMemoryProjectStore(),
        )
        project = await policy.project_store.create(
            owner_user_id="u1", name="Proj", profile_markdown=""
        )
        memory = _mem(MemoryTier.OPINION, 0.5, memory_id="m-budget", project_id=project.id)
        memory.content = "widget widget"
        await policy.episodic_store.store(memory)

        text = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=5,
            query="widget",
        )
        assert "widget widget" in text

    async def test_budget_gate_includes_a_memory_only_while_it_fits_whole(
        self,
    ) -> None:
        # The gate any adaptive budgeting policy would tune, on the production
        # policy: a budget-band memory is dropped the moment it no longer
        # fits, while an always-include memory (weight >= 0.6) survives a
        # budget that drops it.
        policy = DefaultContextAssemblyPolicy(
            episodic_store=InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            outcome_store=InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            project_store=InMemoryProjectStore(),
        )
        project = await policy.project_store.create(
            owner_user_id="u1", name="Proj", profile_markdown=""
        )
        budgeted = _mem(MemoryTier.OPINION, 0.5, memory_id="m-budget", project_id=project.id)
        budgeted.content = "widget widget"
        await policy.episodic_store.store(budgeted)

        tight = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=2,
        )
        assert tight == ""
        loose = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=3,
        )
        assert loose == "widget widget"

        wisdom = _mem(MemoryTier.WISDOM, 0.95, memory_id="m-wisdom", project_id=project.id)
        wisdom.content = "wisdom lore"
        await policy.episodic_store.store(wisdom)
        with_wisdom = await policy.assemble(
            project_id=project.id,
            run_id="r1",
            agent_id="agent-1",
            session_id="s1",
            budget_tokens=2,
        )
        assert "wisdom lore" in with_wisdom
        assert "widget widget" not in with_wisdom


class TestContextAssemblyMutationContracts:
    def test_pack_and_render_graph_context_boundaries(self) -> None:

        # Constants exact values
        assert ALWAYS_INCLUDE_WEIGHT == 0.6
        assert _LAYER1_LIMIT == 50
        assert _LAYER4_SNIPPET_CHARS == 160
        assert _WORKING_REBUILD_MIN_INTERVAL_S == 60.0

        # _pack: exact ALWAYS_INCLUDE_WEIGHT boundary (0.6 included even with budget=0)
        # + higher weight (0.75) also included (kills GtE_Eq, GtE_Gt, GtE_Is, ALWAYS_INCLUDE_WEIGHT=1.6)
        m_exact = _mem(MemoryTier.OPINION, 0.6, memory_id="m-ex")
        m_exact.content = "abcd" * 5
        m_above = _mem(MemoryTier.OPINION, 0.75, memory_id="m-ab")
        m_above.content = "efgh" * 5
        text, spent = _pack([m_exact, m_above], budget_tokens=0)
        assert m_exact.content in text
        assert m_above.content in text
        assert spent == 10

        # _pack: spent + cost vs spent | cost (3 + 3 = 6 > 5, whereas 3 | 3 = 3 <= 5) -> kills L87 Add_BitOr
        m1 = _mem(MemoryTier.OPINION, 0.4, memory_id="m-b1")
        m1.content = "x" * 12  # 3 tokens
        m2 = _mem(MemoryTier.OPINION, 0.4, memory_id="m-b2")
        m2.content = "y" * 12  # 3 tokens
        text2, spent2 = _pack([m1, m2], budget_tokens=5)
        assert text2 == m1.content
        assert spent2 == 3

        # _render_graph_context: empty -> ""
        assert _render_graph_context([]) == ""

        # Entity with label vs fallback name; with relations vs empty relations;
        # snippet len == 160 (NOT truncated) vs len == 161 (truncated + "...");
        # run_id present vs empty ("unattributed")
        exact_160 = "a" * 160
        over_161 = "b" * 161
        short_mem = SimpleNamespace(
            content="  hi\nthere  ",
            run_id="run-42",
            tier=MemoryTier.WISDOM,
            weight=0.95,
        )
        exact_mem = SimpleNamespace(
            content=exact_160,
            run_id="",
            tier=MemoryTier.OPINION,
            weight=0.5,
        )
        over_mem = SimpleNamespace(
            content=over_161,
            run_id="run-99",
            tier=MemoryTier.OBSERVATION,
            weight=0.4,
        )
        entry_with_rel = SimpleNamespace(
            entity=SimpleNamespace(label="Alpha", name="alpha_name", mention_count=3),
            relations=[SimpleNamespace(target="Beta", weight=2.0)],
            memories=[short_mem, exact_mem, over_mem],
        )
        entry_no_rel = SimpleNamespace(
            entity=SimpleNamespace(label="", name="fallback_name", mention_count=1),
            relations=[],
            memories=[],
        )
        rendered = _render_graph_context([entry_with_rel, entry_no_rel])  # type: ignore[list-item]
        lines = rendered.splitlines()
        assert lines[0] == "entity: Alpha (3 memories)"
        assert lines[1] == "  associated with: Beta (2)"
        assert "  mentioned in: hi there [wisdom w=0.95, run run-42]" in lines
        assert f"  mentioned in: {exact_160} [opinion w=0.50, unattributed]" in lines
        assert f"  mentioned in: {'b' * 160}... [observation w=0.40, run run-99]" in lines
        assert "entity: fallback_name (1 memories)" in lines
        assert sum(1 for ln in lines if "associated with:" in ln) == 1

    class _FakeProjection:
        def __init__(self, *, fail_recall: bool = False, fail_entity: bool = False) -> None:
            self.fail_recall = fail_recall
            self.fail_entity = fail_entity
            self.seen_project_ids: list[str | None] = []
            self.entities: list[object] = []

        async def recall(self, *_a: object, **_kw: object) -> list[object]:
            if self.fail_recall:
                raise RuntimeError("recall-boom")
            return []

        async def entity_context(self, *, project_id: str | None = None) -> list[object]:
            self.seen_project_ids.append(project_id)
            if self.fail_entity:
                raise RuntimeError("entity-boom")
            return self.entities

    class _FakeWM:
        workspace_id = "ws-test"

        def __init__(
            self,
            *,
            hydrated: bool = True,
            reason: str | None = None,
            fail_rebuild: bool = False,
            proj: object = None,
        ) -> None:
            self.hydrated = hydrated
            self._reason = reason
            self.fail_rebuild = fail_rebuild
            self._proj = proj
            self.rebuild_count = 0

        async def ensure_hydrated(self, *, access: object = None) -> bool:
            return self.hydrated

        def degraded_reason(
            self, workspace_id: str | None = None, *, agent_id: str = ""
        ) -> str | None:
            return self._reason

        def projection(self, workspace_id: str | None = None, *, agent_id: str) -> object:
            return self._proj

        async def rebuild(self, *, access: object = None) -> None:
            self.rebuild_count += 1
            if self.fail_rebuild:
                raise RuntimeError("rebuild-boom")

    async def test_kwonly_signatures_working_memory_degradation_and_rebuild_throttle(
        self,
        policy: DefaultContextAssemblyPolicy,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Kill L129 (*, -> /,) on __init__
        with pytest.raises(TypeError):
            DefaultContextAssemblyPolicy(  # type: ignore[misc]
                policy.episodic_store,
                policy.outcome_store,
                policy.project_store,
            )
        # Kill L228 (*, -> /,) on _hot_recall
        with pytest.raises(TypeError):
            await policy._hot_recall("q", "a", "p", 0.3, 10)  # type: ignore[misc]

        # Track rebuild calls and control monotonic clock
        clock = [100.0]
        monkeypatch.setattr("maistro.memory.context_assembly.time.monotonic", lambda: clock[0])

        # 1. ensure_hydrated() == False with reason=None AND reason="disk full" (kills L246, L250, L366, L370)
        wm_unhydrated_none = self._FakeWM(hydrated=False, reason=None, proj=self._FakeProjection())
        p_uh = DefaultContextAssemblyPolicy(
            episodic_store=policy.episodic_store,
            outcome_store=policy.outcome_store,
            project_store=policy.project_store,
            working_memory=wm_unhydrated_none,  # type: ignore[arg-type]
        )
        caplog.clear()
        with caplog.at_level("WARNING"):
            assert (
                await p_uh._hot_recall(
                    "q",
                    access=MemoryAccess(agent_id="a", principal_id="a", project_id="p"),
                    min_weight=0.3,
                    limit=10,
                )
                is None
            )
            assert await p_uh.layer4("p", agent_id="a") == ""
        assert caplog.text.count("no recorded reason") == 2

        wm_unhydrated_msg = self._FakeWM(
            hydrated=False, reason="pg-down", proj=self._FakeProjection()
        )
        p_uh.working_memory = wm_unhydrated_msg  # type: ignore[assignment]
        caplog.clear()
        with caplog.at_level("WARNING"):
            assert (
                await p_uh._hot_recall(
                    "q",
                    access=MemoryAccess(agent_id="a", principal_id="a", project_id="p"),
                    min_weight=0.3,
                    limit=10,
                )
                is None
            )
            assert await p_uh.layer4("p", agent_id="a") == ""
        assert caplog.text.count("pg-down") == 2

        # An unresolved access never reaches the manager: no owner, no hot
        # path, no graph — the durable fallback answers instead.
        p_unres = DefaultContextAssemblyPolicy(
            episodic_store=policy.episodic_store,
            outcome_store=policy.outcome_store,
            project_store=policy.project_store,
            working_memory=self._FakeWM(hydrated=True, proj=self._FakeProjection()),  # type: ignore[arg-type]
        )
        assert await p_unres._hot_recall("q", access=None, min_weight=0.3, limit=10) is None
        assert await p_unres.layer4("p") == ""

        # 2. _rebuild_after_failure asserts working_memory is not None (kills L285)
        with pytest.raises(AssertionError):
            await policy._rebuild_after_failure(
                MemoryAccess(agent_id="a", principal_id="a", project_id="p")
            )

        # 3. recall failure -> degrades to None + triggers rebuild; throttled for <60s; runs at ==60s
        #    (kills L262, L287-289, L295, L300, _WORKING_REBUILD_MIN_INTERVAL_S=59/61)
        proj_fail = self._FakeProjection(fail_recall=True, fail_entity=True)
        wm_fail = self._FakeWM(hydrated=True, reason=None, fail_rebuild=True, proj=proj_fail)
        p_fail = DefaultContextAssemblyPolicy(
            episodic_store=policy.episodic_store,
            outcome_store=policy.outcome_store,
            project_store=policy.project_store,
            working_memory=wm_fail,  # type: ignore[arg-type]
        )
        caplog.clear()
        with caplog.at_level("ERROR"):
            res = await p_fail._hot_recall(
                "query",
                access=MemoryAccess(agent_id="a", principal_id="a", project_id="p"),
                min_weight=0.3,
                limit=10,
            )
        assert res is None
        assert wm_fail.rebuild_count == 1
        assert "no recorded reason" in caplog.text

        # At t=159.5 (59.5s elapsed < 60.0s): throttled! (kills 59.0 and < -> >/>=/==/!=)
        clock[0] = 159.5
        await p_fail._hot_recall(
            "query",
            access=MemoryAccess(agent_id="a", principal_id="a", project_id="p"),
            min_weight=0.3,
            limit=10,
        )
        assert wm_fail.rebuild_count == 1

        # At t=160.0 (exact 60.0s elapsed, NOT < 60.0s): rebuilds again! (kills 61.0 and < -> <=)
        clock[0] = 160.0
        wm_fail._reason = "corrupt-index"
        caplog.clear()
        with caplog.at_level("ERROR"):
            assert await p_fail.layer4("proj-1", agent_id="a") == ""
        assert wm_fail.rebuild_count == 2
        assert "corrupt-index" in caplog.text

        # Non-empty vs empty project_id forwarding in layer4 (kills L375 project_id or None -> and None)
        proj_ok = self._FakeProjection()
        proj_ok.entities = [
            SimpleNamespace(
                entity=SimpleNamespace(label="G", name="g", mention_count=1),
                relations=[],
                memories=[],
            )
        ]
        wm_ok = self._FakeWM(hydrated=True, proj=proj_ok)
        p_ok = DefaultContextAssemblyPolicy(
            episodic_store=policy.episodic_store,
            outcome_store=policy.outcome_store,
            project_store=policy.project_store,
            working_memory=wm_ok,  # type: ignore[arg-type]
        )
        assert await p_ok.layer4("proj-xyz", agent_id="a") == "entity: G (1 memories)"
        assert await p_ok.layer4("", agent_id="a") == "entity: G (1 memories)"
        assert proj_ok.seen_project_ids == ["proj-xyz", None]

    async def test_layer3_org_union_sorting_budget_and_assemble_budget_math(
        self,
        policy: DefaultContextAssemblyPolicy,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Spy on episodic_store.list_by_scope and outcome_store to verify exact defaults n=20 and _LAYER1_LIMIT=50
        seen_limits: list[int] = []
        orig_list = policy.episodic_store.list_by_scope

        async def spy_list(*args: object, **kwargs: object) -> list[EpisodicMemory]:
            if "limit" in kwargs and isinstance(kwargs["limit"], int):
                seen_limits.append(kwargs["limit"])
            return await orig_list(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(policy.episodic_store, "list_by_scope", spy_list)

        await policy.layer1(run_id="r1", agent_id="agent-1", session_id="s1", project_id="p1")
        assert seen_limits[-1] == 50

        # Layer 3: descending weight sort (-memory.weight) + default n=20
        m_low = _mem(MemoryTier.WISDOM, 0.91, memory_id="m-low", project_id="p3")
        m_low.content = "low-wisdom"
        m_high = _mem(MemoryTier.WISDOM, 0.99, memory_id="m-high", project_id="p3")
        m_high.content = "high-wisdom"
        await policy.episodic_store.store(m_low)
        await policy.episodic_store.store(m_high)

        # Call layer3 with org_id="" -> exactly 1 list_by_scope call (kills L323 if not org_id)
        seen_limits.clear()
        out_no_org = await policy.layer3("p3", org_id="", agent_id="agent-1")
        assert seen_limits == [20]
        assert "high-wisdom" in out_no_org

        # Call layer3 with org_id="org-1" -> STILL exactly 1 list_by_scope call: the pre-W1
        # org-axis union (a second read merged in) is retired with the axis under the
        # ownership model (W1 #3231) — an org cannot widen an episodic read. The
        # experience text is the only thing org_id still gates. Sort is by weight.
        seen_limits.clear()
        out_with_org = await policy.layer3("p3", org_id="org-1", agent_id="agent-1")
        assert seen_limits == [20]
        assert out_with_org.index("high-wisdom") < out_with_org.index("low-wisdom")

        # Layer 3 experience budget checks: empty experience + bounded/unbounded/exact/over budget
        # (kills L340 AddNot, AndWithOr, Is_IsNot, OrWithAnd, all LtE_* ops; L342 AddNot, IsNot_Is)
        exp_text = "e" * 16  # 4 tokens
        monkeypatch.setattr(
            policy.outcome_store,
            "get_experience_context",
            lambda **_kw: _async_val(exp_text),
        )
        # Unbounded (budget_tokens=None): included
        assert exp_text in await policy.layer3(
            "p3", budget_tokens=None, org_id="org-1", agent_id="agent-1"
        )
        # Exact fit (budget_tokens=4): included; also remaining becomes 0 (not crashing on remaining -= ...)
        assert exp_text in await policy.layer3(
            "p3", budget_tokens=4, org_id="org-1", agent_id="agent-1"
        )
        # Strictly larger budget (budget_tokens=5): included (kills LtE_Eq / LtE_Is)
        assert exp_text in await policy.layer3(
            "p3", budget_tokens=5, org_id="org-1", agent_id="agent-1"
        )
        # Too small (budget_tokens=3): excluded (kills LtE_Gt / LtE_GtE / LtE_IsNot / LtE_NotEq)
        assert exp_text not in await policy.layer3(
            "p3", budget_tokens=3, org_id="org-1", agent_id="agent-1"
        )
        # Empty experience with budget_tokens=10: must NOT append empty string (kills L340 AddNot / AndWithOr)
        monkeypatch.setattr(
            policy.outcome_store,
            "get_experience_context",
            lambda **_kw: _async_val(""),
        )
        empty_exp_out = await policy.layer3(
            "p3", budget_tokens=10, org_id="org-1", agent_id="agent-1"
        )
        assert not empty_exp_out.startswith("\n")

        # Assemble exact budget subtraction across layers 0 -> 1 -> 2 -> 3
        # Choose values where EVERY binary op (+, &, |, ^, <<, *, **, >>) differs from `-`:
        # Layer 0: budget=10, cost=3 -> remaining=7 (10+3=13, 10&3=2, 10|3=11, 10^3=9, 10<<3=80, 10*3=30, 10**3=1000, 10>>3=1)
        # Layer 1: remaining=7, cost=2 -> remaining=5 (7+2=9, 7&2=2, 7|2=7, 7^2=5... wait 7^2==5! Use cost=3 -> 7-3=4: 7+3=10, 7&3=3, 7|3=7, 7^3=4... 7^3==4 too! Use 6-3=3: 6&3=2, 6|3=7, 6^3=5, 6<<3=48, 6*3=18, 6**3=216, 6>>3=0!)
        # Let's use:
        #   budget=10, layer0_cost=4 -> 10-4=6 (10+4=14, 10&4=0, 10|4=14, 10^4=14, 10<<4=160, 10*4=40, 10**4=10000, 10>>4=0)
        #   layer1_cost=3 -> 6-3=3 (6+3=9, 6&3=2, 6|3=7, 6^3=5, 6<<3=48, 6*3=18, 6**3=216, 6>>3=0)
        #   layer2_cost=2 -> 3-2=1 (3+2=5, 3&2=2, 3|2=3, 3^2=1... wait 3^2==1! Use layer2_cost=1 on remaining=4: 4-1=3: 4+1=5, 4&1=0, 4|1=5, 4^1=5, 4<<1=8, 4*1=4, 4**1=4, 4>>1=2!!)
        #   So: budget=10, L0=3 -> 7? No, 10-4=6, L1=2 -> 4 (6+2=8, 6&2=2, 6|2=6, 6^2=4 -> NO!),
        #   Let's pick (a, b) where a-b != a^b (needs borrow in binary, i.e., (~a & b) != 0!):
        #   - L0: budget=10 (1010), cost=4 (0100) -> 10-4=6 (ALL ops: 14, 0, 14, 14, 160, 40, 10000, 0 != 6)
        #   - L1: rem=6 (0110), cost=1 (0001) -> 6-1=5 (ALL ops: 7, 0, 7, 7, 12, 6, 6, 3 != 5)
        #   - L2: rem=5 (0101), cost=2 (0010) -> 5-2=3 (ALL ops: 7, 0, 7, 7, 20, 10, 25, 1 != 3)
        seen_budgets: list[tuple[str, int | None]] = []

        async def fake_l0(_pid: str) -> str:
            return "a" * 16  # 4 tokens

        async def fake_l1(
            _rid: str,
            _aid: str,
            _sid: str,
            _q: str = "",
            budget_tokens: int | None = None,
            *,
            project_id: str = "",
        ) -> str:
            seen_budgets.append(("l1", budget_tokens))
            return "b" * 4  # 1 token

        async def fake_l2(_sid: str, budget_tokens: int) -> str:
            seen_budgets.append(("l2", budget_tokens))
            return "c" * 8  # 2 tokens

        async def fake_l3(
            _pid: str,
            n: int = 20,
            budget_tokens: int | None = None,
            org_id: str = "",
            *,
            agent_id: str = "",
            **_kw: object,
        ) -> str:
            seen_budgets.append(("l3", budget_tokens))
            return "d" * 4

        monkeypatch.setattr(policy, "layer0", fake_l0)
        monkeypatch.setattr(policy, "layer1", fake_l1)
        monkeypatch.setattr(policy, "layer2", fake_l2)
        monkeypatch.setattr(policy, "layer3", fake_l3)
        monkeypatch.setattr(policy, "layer4", lambda _pid, **_kw: _async_val(""))

        await policy.assemble("p", "r", "a", "s", budget_tokens=10)
        assert seen_budgets == [("l1", 6), ("l2", 5), ("l3", 3)]

        # Also test clamping to exact 0 (not 1 or -1) when each layer overspends budget (kills L403, L408, L411 max(..., 0->1/-1))
        seen_budgets.clear()
        await policy.assemble("p", "r", "a", "s", budget_tokens=1)
        assert seen_budgets == [("l1", 0), ("l2", 0), ("l3", 0)]

    @pytest.mark.asyncio
    async def test_working_rebuild_throttle_after_interval_and_layer3_weight_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # L289: now - self._working_rebuild_at < _WORKING_REBUILD_MIN_INTERVAL_S
        # Choose rebuild_at=100.0 and now=200.5 so 200.5 - 100.0 == 100.5 >= 60.0 (rebuilds),
        # while 200.5 % 100.0 == 0.5 < 60.0 (mutant skips) and 100.5 != 60.0 (mutant skips).
        rebuilds: list[int] = []

        class _FakeWM:
            workspace_id = "ws-1"

            async def rebuild(self, *, access: object = None) -> None:
                rebuilds.append(1)

            def degraded_reason(
                self, workspace_id: str | None = None, *, agent_id: str = ""
            ) -> str:
                return ""

        policy = DefaultContextAssemblyPolicy(
            episodic_store=InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            outcome_store=InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            project_store=InMemoryProjectStore(),
            working_memory=_FakeWM(),  # type: ignore[arg-type]
        )
        policy._working_rebuild_at = 100.0
        monkeypatch.setattr(ca_mod.time, "monotonic", lambda: 200.5)
        await policy._rebuild_after_failure(
            MemoryAccess(agent_id="agent-1", principal_id="agent-1", project_id="p")
        )
        assert len(rebuilds) == 1

        # L334: (-memory.weight, memory.memory_id) vs (not memory.weight, memory.memory_id).
        # Give lower-weight memory lexicographically smaller id so `not memory.weight` (both False)
        # puts it first, while `-memory.weight` puts the higher-weight memory first.
        m_low = EpisodicMemory(
            memory_id="a_low",
            content="low weight wisdom",
            weight=0.91,
            org_id="org-sort",
            team_id="team-1",
            agent_id="agent-1",
            scope=MemoryScope.AGENT,
            tier=MemoryTier.WISDOM,
            project_id="p-sort",
        )
        m_high = EpisodicMemory(
            memory_id="z_high",
            content="high weight wisdom",
            weight=0.99,
            org_id="org-sort",
            team_id="team-1",
            agent_id="agent-1",
            scope=MemoryScope.AGENT,
            tier=MemoryTier.WISDOM,
            project_id="p-sort",
        )
        await policy.episodic_store.store(m_low)
        await policy.episodic_store.store(m_high)
        out = await policy.layer3("p-sort", org_id="org-sort", agent_id="agent-1")
        assert out.index("high weight wisdom") < out.index("low weight wisdom")


async def _async_val(value: str) -> str:
    return value
