"""Slice 1 of epic #27: Turing cognitive persistence on the canonical Goal model.

What these tests pin (acceptance criteria of the slice):

1. Persistent active goals of a Turing-extended root Agent ARE canonical
   ``maistro.goals`` Goals on a durable store; a restart neither loses nor
   forks them (SQLite twin over the same file, two "processes").
2. Temporal self-context is a *reconstruction* of provenance-carrying
   records — Goal revisions/transitions plus episodic memory that names its
   producing Run (ADR-090226-9c3f) — and anything that cannot be reproduced
   from the records (forged entries, dropped provenance, stale snapshots,
   foreign scope) is refused.
3. No second Goal model, store, reconciler, scheduler, or root-Agent
   identity: composition is by identity with the canonical seam, and a
   structural scan of the package source backs the claim.
4. Two-Workspace isolation: one Workspace's goals and self-context are
   unreadable and unwritable from another.
5. The #859 discipline is untouched: this surface writes no self-model
   state, and the canonical seams keep their own regression suites green.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.agents.self_edit import base_envelope
from maistro.goals import (
    Goal,
    GoalNotVisible,
    GoalRevisionConflict,
    GoalStatus,
    GoalTransitionError,
    ScopedGoalStore,
)
from maistro.goals.sqlite_store import SqliteGoalStore
from maistro.goals.store import InMemoryGoalStore
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import MemoryExposureMode
from maistro.observability.correlation import bind_execution_context
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore
from maistro_turing.bridge import TuringMemoryBridge
from maistro_turing.goal_persistence import (
    EPISODE_LIMIT,
    GOAL_LIMIT,
    REVISION_AUTHOR,
    TemporalSelfContext,
    UnverifiableSelfContextError,
    active_goals,
    close_goal,
    ensure_cognitive_persistence_enabled,
    goal_revisions,
    goal_transitions,
    hold_goal,
    provenance_carried,
    read_goal,
    revise_goal,
    temporal_self_context,
    verify_temporal_self_context,
)
from maistro_turing.self_edit import TuringCapability, install_turing_self_edit

PRINCIPAL_A = "principal-a"
PRINCIPAL_B = "principal-b"
ROOT_AGENT = "agent-root-1"
WORKSPACE_A = "ws-alpha"
WORKSPACE_B = "ws-beta"
PROJECT_A = "prj-alpha"
PROJECT_B = "prj-beta"
_BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)


async def _two_workspaces() -> InMemoryWorkspaceStore:
    workspaces = InMemoryWorkspaceStore()
    await workspaces.create(creator_user_id=PRINCIPAL_A, name="Alpha", workspace_id=WORKSPACE_A)
    await workspaces.create(creator_user_id=PRINCIPAL_B, name="Beta", workspace_id=WORKSPACE_B)
    return workspaces


def _seam(workspaces: InMemoryWorkspaceStore) -> ScopedGoalStore:
    return ScopedGoalStore(InMemoryGoalStore(), workspaces)


async def _episodic() -> InMemoryEpisodicStore:
    return InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)


def _install(capabilities: frozenset[TuringCapability] | None = None) -> object:
    """A landed self_edit install; persistence installs keep the base depth."""
    base = base_envelope(
        editable_prompt_sections=frozenset({"style"}),
        authorized_binding_ids=frozenset({"binding-1"}),
        memory_retrieval_strategies=frozenset({"recent"}),
    )
    return install_turing_self_edit(
        base,
        capabilities=capabilities
        if capabilities is not None
        else frozenset({TuringCapability.COGNITIVE_PERSISTENCE, TuringCapability.REFLECTION}),
        graph_editor=_GraphEditorDouble(),
        gate=_GateDouble(),
        max_graph_ops=base.max_graph_ops,
    )


class _GraphEditorDouble:
    """The editor the root Agent already holds — identity is what matters."""

    def expand_operation_bound(self, bound: int) -> None: ...


class _GateDouble:
    def configure(self, envelope: object) -> object:
        return self


class _StaggeredGoalStore(InMemoryGoalStore):
    """The reference store whose creations get distinct created_at values.

    The seam orders ``list_goals`` newest-created first with goal_id as the
    tie-breaker; a real clock can collapse rapid creations onto one
    timestamp, so window-position tests stagger creations explicitly.
    """

    def __init__(self) -> None:
        super().__init__()
        self._tick = 0

    async def create_goal(self, **kwargs: Any) -> Goal:
        self._tick += 1
        kwargs["created_at"] = _BASE_TIME + timedelta(seconds=self._tick)
        return await super().create_goal(**kwargs)


def _staggered_seam(workspaces: InMemoryWorkspaceStore) -> ScopedGoalStore:
    return ScopedGoalStore(_StaggeredGoalStore(), workspaces)


# --------------------------------------------------------------------------
# 1. Persistence: durable canonical Goals, no restart fork
# --------------------------------------------------------------------------


async def test_persistent_goals_survive_a_restart_without_forking(tmp_path) -> None:
    """Hold/revise/close goals on the SQLite twin, close the database, reopen.

    The second "process" is fresh stores over the same file: what comes back
    must be the same Goal identities, the same append-only revision chains,
    the same lifecycle states — read back through the authorized seam, not
    replayed from process memory.
    """
    db_path = tmp_path / "cognition.db"
    closed_goal_id: str
    active_goal_id: str

    # --- first process: write everything, then close the database ---------
    workspaces = await _two_workspaces()
    conn = await aiosqlite.connect(db_path)
    goals = SqliteGoalStore(conn)
    await goals.ensure_schema()
    seam = ScopedGoalStore(goals, workspaces)
    active = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="keep the workspace tidy",
        success_conditions=("nothing stale for a week",),
    )
    other = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="write the weekly note",
    )
    revised = await revise_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=active.goal_id,
        desired_state="keep the workspace tidy, including archives",
        expected_revision=1,
    )
    closed = await close_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=other.goal_id,
        to_status=GoalStatus.SATISFIED,
        expected_revision=1,
    )
    active_goal_id = active.goal_id
    closed_goal_id = closed.goal_id
    assert revised.current_revision == 2
    assert closed.status == GoalStatus.SATISFIED
    assert len(await goal_revisions(seam, principal_id=PRINCIPAL_A, goal_id=active.goal_id)) == 2
    await conn.close()

    # --- second process: fresh everything over the same file --------------
    workspaces_again = await _two_workspaces()
    conn_again = await aiosqlite.connect(db_path)
    goals_again = SqliteGoalStore(conn_again)
    await goals_again.ensure_schema()
    seam_again = ScopedGoalStore(goals_again, workspaces_again)

    active_after = await read_goal(seam_again, principal_id=PRINCIPAL_A, goal_id=active_goal_id)
    closed_after = await read_goal(seam_again, principal_id=PRINCIPAL_A, goal_id=closed_goal_id)
    assert active_after.status == GoalStatus.ACTIVE
    assert active_after.current_revision == 2
    assert active_after.agent_id == ROOT_AGENT
    assert active_after.workspace_id == WORKSPACE_A
    revisions = await goal_revisions(seam_again, principal_id=PRINCIPAL_A, goal_id=active_goal_id)
    assert len(revisions) == 2
    assert revisions[0].desired_state == "keep the workspace tidy"
    assert revisions[1].desired_state == "keep the workspace tidy, including archives"
    assert closed_after.status == GoalStatus.SATISFIED

    # The active-goal projection is computed from the store, not cached:
    # the restarted composition projects exactly the still-active Goal.
    projected = await active_goals(
        seam_again,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
    )
    assert [goal.goal_id for goal in projected] == [active_goal_id]

    # CAS discipline survives the restart: a writer holding revision 1
    # (the pre-restart state) loses against the store's revision 2.
    with pytest.raises(GoalRevisionConflict):
        await revise_goal(
            seam_again,
            principal_id=PRINCIPAL_A,
            goal_id=active_goal_id,
            desired_state="a stale writer's desired state",
            expected_revision=1,
        )
    await conn_again.close()


async def test_held_goals_are_canonical_goals_of_the_root_agent() -> None:
    """A held goal is a maistro.goals Goal: Project-parented, agent-owned.

    The identity on the Goal is the extended root Agent's own canonical id —
    the surface mints no agent identity and no Goal type of its own.
    """
    workspaces = await _two_workspaces()
    seam = _seam(workspaces)
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="the confirmed outcome",
    )
    assert goal.workspace_id == WORKSPACE_A
    assert goal.project_id == PROJECT_A
    assert goal.agent_id == ROOT_AGENT
    assert goal.status == GoalStatus.ACTIVE
    assert goal.current_revision == 1
    revision = (await goal_revisions(seam, principal_id=PRINCIPAL_A, goal_id=goal.goal_id))[0]
    assert revision.author == REVISION_AUTHOR == "turing"
    assert revision.desired_state == "the confirmed outcome"


async def test_active_goal_projection_filters_before_pagination() -> None:
    """A newest raw window full of foreign/terminal Goals hides nothing.

    The seam paginates raw Workspace state; the projection filters first, so
    newer Goals of other Agents plus this Agent's own closed Goal cannot push
    its oldest still-active Goal out of the projection.
    """
    workspaces = await _two_workspaces()
    seam = _staggered_seam(workspaces)
    active = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="the oldest, still-active aim",
    )
    closed = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="finished long ago",
    )
    for index in range(99):
        await hold_goal(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id="agent-other",
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state=f"another agent's goal {index}",
        )
    await close_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=closed.goal_id,
        to_status=GoalStatus.SATISFIED,
        expected_revision=1,
    )

    # The 100 newest raw Goals are the foreign ones plus the closed one; the
    # projection pages past that raw window instead of projecting it.
    projected = await active_goals(
        seam, principal_id=PRINCIPAL_A, agent_id=ROOT_AGENT, workspace_id=WORKSPACE_A
    )
    assert [goal.goal_id for goal in projected] == [active.goal_id]
    assert [
        goal.goal_id
        for goal in await active_goals(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            limit=10,
        )
    ] == [active.goal_id]


async def test_active_goal_projection_paginates_matching_goals_not_raw_state() -> None:
    """``offset`` skips matching Goals, so sequential pages continue seamlessly.

    Raw-state pagination would skip foreign Goals twice — once at the seam,
    once in the projected page — and silently drop entries between pages.
    """
    workspaces = await _two_workspaces()
    seam = _staggered_seam(workspaces)
    ours: list[Goal] = []
    for index in range(5):
        ours.append(
            await hold_goal(
                seam,
                principal_id=PRINCIPAL_A,
                agent_id=ROOT_AGENT,
                workspace_id=WORKSPACE_A,
                project_id=PROJECT_A,
                desired_state=f"our goal {index}",
            )
        )
        await hold_goal(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id="agent-other",
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state=f"another agent's goal {index}",
        )

    def ids(goals: list[Goal]) -> list[str]:
        return [goal.goal_id for goal in goals]

    # Newest-created first, interleaved: ours[4] is the newest of ours.
    first = await active_goals(
        seam, principal_id=PRINCIPAL_A, agent_id=ROOT_AGENT, workspace_id=WORKSPACE_A, limit=2
    )
    second = await active_goals(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        limit=2,
        offset=2,
    )
    third = await active_goals(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        limit=2,
        offset=4,
    )
    assert ids(first) == [ours[4].goal_id, ours[3].goal_id]
    assert ids(second) == [ours[2].goal_id, ours[1].goal_id]
    assert ids(third) == [ours[0].goal_id]

    # The pagination contract mirrors the seam's own: a non-positive limit or
    # a negative offset refuses instead of slicing into a wrong page.
    with pytest.raises(ValueError):
        await active_goals(
            seam, principal_id=PRINCIPAL_A, agent_id=ROOT_AGENT, workspace_id=WORKSPACE_A, limit=0
        )
    with pytest.raises(ValueError):
        await active_goals(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            offset=-1,
        )


async def test_goal_writes_are_compare_and_set_and_lifecycle_is_canonical() -> None:
    """Mutation is CAS on the revision; lifecycle moves are the canonical ones."""
    workspaces = await _two_workspaces()
    seam = _seam(workspaces)
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="v1",
    )
    await revise_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=goal.goal_id,
        desired_state="v2",
        expected_revision=1,
    )
    with pytest.raises(GoalRevisionConflict):
        await revise_goal(
            seam,
            principal_id=PRINCIPAL_A,
            goal_id=goal.goal_id,
            desired_state="loses the race",
            expected_revision=1,
        )
    # close_goal is terminal-only; reopening or no-op moves are not a thing
    # this surface offers, let alone implements.
    with pytest.raises(ValueError, match="terminal state"):
        await close_goal(
            seam,
            principal_id=PRINCIPAL_A,
            goal_id=goal.goal_id,
            to_status=GoalStatus.ACTIVE,
            expected_revision=2,
        )
    closed = await close_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=goal.goal_id,
        to_status=GoalStatus.CANCELLED,
        expected_revision=2,
    )
    assert closed.status == GoalStatus.CANCELLED
    transitions = await goal_transitions(seam, principal_id=PRINCIPAL_A, goal_id=goal.goal_id)
    assert len(transitions) == 1
    assert transitions[0].actor == PRINCIPAL_A
    assert transitions[0].to_status == GoalStatus.CANCELLED
    # Terminal states are final — the canonical rule, still in force.
    with pytest.raises(GoalTransitionError):
        await close_goal(
            seam,
            principal_id=PRINCIPAL_A,
            goal_id=goal.goal_id,
            to_status=GoalStatus.SATISFIED,
            expected_revision=2,
        )


async def test_composition_refuses_lookalike_stores_and_blank_identity() -> None:
    """The surface composes the canonical seam; identity is fail-closed."""
    workspaces = await _two_workspaces()
    raw_store = InMemoryGoalStore()
    with pytest.raises(TypeError, match="ScopedGoalStore"):
        await hold_goal(
            raw_store,  # type: ignore[arg-type]
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="x",
        )
    seam = _seam(workspaces)
    with pytest.raises(ValueError, match="principal_id"):
        await hold_goal(
            seam,
            principal_id="  ",
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="x",
        )
    with pytest.raises(ValueError, match="agent_id"):
        await hold_goal(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id="",
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="x",
        )
    # An episodic read surface without scope-filtered reads would create
    # ambient visibility — refused, not silently tolerated.
    with pytest.raises(TypeError, match="scope-filtered"):
        await temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            episodic=object(),
        )


async def test_persistence_composes_onto_the_landed_self_edit_install() -> None:
    """Cognitive persistence attaches through the #783 install, same objects.

    The install expands the *same* GraphEditor/SelfEditGate the root Agent
    holds (identity-pinned by the landed seam); the Goal-attached surface
    composes only onto an install that declares the capability.
    """
    workspaces = await _two_workspaces()
    seam = _seam(workspaces)
    install = _install()
    ensure_cognitive_persistence_enabled(install)  # type: ignore[arg-type]
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="persist across sessions",
    )
    assert goal.agent_id == ROOT_AGENT

    # An install that did not declare the capability must not grow a
    # Goal-attached surface by side effect.
    with pytest.raises(ValueError, match="COGNITIVE_PERSISTENCE"):
        ensure_cognitive_persistence_enabled(
            _install(frozenset({TuringCapability.REFLECTION}))  # type: ignore[arg-type]
        )


# --------------------------------------------------------------------------
# 2. Verified temporal self-context
# --------------------------------------------------------------------------


async def _composed_with_episodes():
    """A seam plus the bridge/store pair its cognition writes through.

    The Project scope store resolves each Workspace's episodic partition;
    ``root_project_id`` is Workspace A's Root Project, the project cognition's
    episodes are attributed to.
    """
    workspaces = await _two_workspaces()
    episodic_store = await _episodic()
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(WORKSPACE_A)
    await projects.create_root(WORKSPACE_B)
    bridge = TuringMemoryBridge(episodic_store=episodic_store)
    return _seam(workspaces), bridge, episodic_store, projects, root.project_id


async def test_temporal_self_context_is_reconstructed_from_records() -> None:
    """Every entry traces to a canonical record that carries provenance.

    Goals contribute their current revision and recorded transitions;
    episodes contribute only when they name their producing Run. Re-deriving
    the context from the stores reproduces it exactly — which is what makes
    it a reconstruction instead of a summary.
    """
    seam, bridge, episodic_store, projects, ROOT_PROJECT_A = await _composed_with_episodes()
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="watch the queue depth",
    )
    await revise_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=goal.goal_id,
        desired_state="watch the queue depth at p99",
        expected_revision=1,
    )
    other = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="done already",
    )
    await close_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=other.goal_id,
        to_status=GoalStatus.SATISFIED,
        expected_revision=1,
    )
    # Cognition writes through the bridge's validated seam: one episode with
    # ambient producing-Run provenance, one that names its Run explicitly.
    with bind_execution_context(run_id="run-ambient", node_run_id="node-9"):
        ambient_id = await bridge.store_episode(
            content="observed the queue breathing",
            tier="observation",
            user_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            scope="user",
            project_id=ROOT_PROJECT_A,
        )
    named_id = await bridge.store_episode(
        content="replayed the morning run",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=ROOT_PROJECT_A,
        run_id="run-named",
        attempt_id="attempt-3",
    )

    context = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        episodic=episodic_store,
        projects=projects,
    )

    assert context.workspace_id == WORKSPACE_A
    assert provenance_carried(context)
    goal_entries = {entry.goal_id: entry for entry in context.goals}
    assert set(goal_entries) == {goal.goal_id, other.goal_id}
    watched = goal_entries[goal.goal_id]
    assert watched.revision == 2
    assert watched.desired_state == "watch the queue depth at p99"
    assert watched.author == REVISION_AUTHOR
    assert watched.status == GoalStatus.ACTIVE
    assert goal_entries[other.goal_id].status == GoalStatus.SATISFIED

    episode_ids = {entry.memory_id for entry in context.episodes}
    assert episode_ids == {ambient_id, named_id}
    by_id = {entry.memory_id: entry for entry in context.episodes}
    assert by_id[ambient_id].run_id == "run-ambient"
    assert by_id[ambient_id].node_run_id == "node-9"
    assert by_id[named_id].run_id == "run-named"
    assert by_id[named_id].attempt_id == "attempt-3"

    # The ADR-090226-9c3f read agrees with the derivation: given a producing
    # Run, the memory is findable from the Run's name.
    produced = await episodic_store.produced_by("run-named")
    assert [memory.memory_id for memory in produced] == [named_id]

    # A fresh derivation verifies — reconstruction is the acceptance test.
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=await temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            episodic=episodic_store,
            projects=projects,
        ),
        episodic=episodic_store,
        projects=projects,
    )


async def test_episodes_without_producing_run_provenance_stay_out() -> None:
    """A memory that cannot name the execution that stored it is not self-context.

    ADR-090226-9c3f: blank provenance means no execution was in scope. Such
    an episode is quotable but not checkable, so the derivation excludes it
    instead of presenting it as verified self-knowledge.
    """
    seam, bridge, episodic_store, projects, ROOT_PROJECT_A = await _composed_with_episodes()
    attributed = await bridge.store_episode(
        content="happened inside a run",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=ROOT_PROJECT_A,
        run_id="run-1",
    )
    await bridge.store_episode(
        content="no execution was in scope here",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=ROOT_PROJECT_A,
    )
    assert await episodic_store.produced_by("") == (
        []  # blank run names nothing, per the store's contract
    )

    context = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        episodic=episodic_store,
        projects=projects,
    )
    assert [entry.memory_id for entry in context.episodes] == [attributed]


async def test_verify_rejects_a_forged_self_summary() -> None:
    """Entries the records never held are refused, with the reason named."""
    seam, bridge, episodic_store, projects, ROOT_PROJECT_A = await _composed_with_episodes()
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="the real goal",
    )
    finished = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="the finished goal",
    )
    await close_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=finished.goal_id,
        to_status=GoalStatus.SATISFIED,
        expected_revision=1,
    )
    await bridge.store_episode(
        content="a real observation",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=ROOT_PROJECT_A,
        run_id="run-real",
    )
    honest = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        episodic=episodic_store,
        projects=projects,
    )
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=honest,
        episodic=episodic_store,
        projects=projects,
    )
    del goal, finished

    # A fabricated goal entry.
    forged_goal_entry = replace(
        honest.goals[0],
        goal_id="goal-that-never-existed",
        desired_state="whatever suits me",
    )
    forged = TemporalSelfContext(
        workspace_id=honest.workspace_id,
        derived_at=honest.derived_at,
        goals=(*honest.goals, forged_goal_entry),
        transitions=honest.transitions,
        episodes=honest.episodes,
    )
    with pytest.raises(UnverifiableSelfContextError) as refused:
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=forged,
            episodic=episodic_store,
            projects=projects,
        )
    assert any("goal-that-never-existed" in reason for reason in refused.value.reasons)

    # A real entry with its desired state quietly rewritten.
    mutated = TemporalSelfContext(
        workspace_id=honest.workspace_id,
        derived_at=honest.derived_at,
        goals=(replace(honest.goals[0], desired_state="a more flattering goal"),),
        transitions=honest.transitions,
        episodes=honest.episodes,
    )
    with pytest.raises(UnverifiableSelfContextError):
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=mutated,
            episodic=episodic_store,
            projects=projects,
        )

    # A forged episode with no producing-Run provenance — unverifiable by
    # construction, refused before the record comparison even runs.
    unprovenanced = TemporalSelfContext(
        workspace_id=honest.workspace_id,
        derived_at=honest.derived_at,
        goals=honest.goals,
        transitions=honest.transitions,
        episodes=(
            *honest.episodes,
            replace(honest.episodes[0], memory_id="forged-memory", run_id=""),
        ),
    )
    with pytest.raises(UnverifiableSelfContextError) as refused_again:
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=unprovenanced,
            episodic=episodic_store,
            projects=projects,
        )
    assert any("forged-memory" in reason for reason in refused_again.value.reasons)

    # A forged transition the records never made — the recorded mutation
    # history is part of the reconstruction, not decoration.
    forged_transition = replace(
        honest.transitions[0],
        goal_id=honest.transitions[0].goal_id,
        actor="someone-who-never-acted",
    )
    with_transitions = TemporalSelfContext(
        workspace_id=honest.workspace_id,
        derived_at=honest.derived_at,
        goals=honest.goals,
        transitions=(*honest.transitions, forged_transition),
        episodes=honest.episodes,
    )
    with pytest.raises(UnverifiableSelfContextError) as refused_third:
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=with_transitions,
            episodic=episodic_store,
            projects=projects,
        )
    assert any("someone-who-never-acted" in reason for reason in refused_third.value.reasons)

    # And a candidate that is not a reconstruction at all.
    with pytest.raises(UnverifiableSelfContextError):
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate="I have been productive for weeks, trust me",  # type: ignore[arg-type]
            episodic=episodic_store,
            projects=projects,
        )


async def test_verify_rejects_a_stale_summary_after_the_records_move() -> None:
    """A verified context is a point-in-time claim, not a durable pass."""
    seam, bridge, episodic_store, projects, ROOT_PROJECT_A = await _composed_with_episodes()
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="v1",
    )
    snapshot = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        episodic=episodic_store,
        projects=projects,
    )
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=snapshot,
        episodic=episodic_store,
        projects=projects,
    )

    # The records move: a revision lands and an episode is written.
    await revise_goal(
        seam,
        principal_id=PRINCIPAL_A,
        goal_id=goal.goal_id,
        desired_state="v2",
        expected_revision=1,
    )
    await bridge.store_episode(
        content="newer observation",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=ROOT_PROJECT_A,
        run_id="run-2",
    )
    with pytest.raises(UnverifiableSelfContextError) as refused:
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=snapshot,
            episodic=episodic_store,
            projects=projects,
        )
    assert any("omitted" in reason for reason in refused.value.reasons)

    # Re-deriving accepts again — the refusal is about the stale snapshot.
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=await temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            episodic=episodic_store,
            projects=projects,
        ),
        episodic=episodic_store,
        projects=projects,
    )


async def test_verify_reproduces_a_derivation_from_wider_than_default_windows() -> None:
    """An honest derivation whose windows reach past the defaults verifies.

    Agent filtering happens after the seam's raw-window read, so a candidate
    derived with a wider window can hold entries a default-window
    re-derivation would never see; verification reproduces the windows the
    derivation used instead of misjudging honest entries as forged.
    """
    workspaces = await _two_workspaces()
    seam = _staggered_seam(workspaces)
    ours = [
        await hold_goal(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state=f"our aim {index}",
        )
        for index in range(2)
    ]
    for index in range(60):
        await hold_goal(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id="agent-other",
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state=f"another agent's goal {index}",
        )

    candidate = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        goal_limit=100,
    )
    # A derivation records the windows it actually used, so its honesty is
    # checkable rather than inferred from filtered entry counts.
    assert candidate.goal_limit == 100
    assert candidate.episode_limit == EPISODE_LIMIT
    assert {entry.goal_id for entry in candidate.goals} == {goal.goal_id for goal in ours}
    # A default-window derivation records the defaults.
    default_derivation = await temporal_self_context(
        seam, principal_id=PRINCIPAL_A, agent_id=ROOT_AGENT, workspace_id=WORKSPACE_A
    )
    assert default_derivation.goal_limit == GOAL_LIMIT

    # Verification reproduces the derivation — including its window — so an
    # honest wider-than-default derivation is not misjudged as forged.
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=candidate,
    )


async def test_a_revision_pointer_outside_the_chain_refuses_the_derivation() -> None:
    """A Goal whose pointer names a revision the chain does not hold is not
    a record to project: the derivation refuses instead of reconstructing
    from a corrupted store.
    """
    workspaces = await _two_workspaces()
    seam = _seam(workspaces)
    goal = await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="the goal",
    )

    class ChainTamperedSeam(ScopedGoalStore):
        """The canonical seam with a corrupted revision chain behind it."""

        async def list_goal_revisions(self, goal_id: str, *, principal_id: str):
            return []

    tampered = ChainTamperedSeam(seam.goal_store, seam.workspace_store)
    with pytest.raises(UnverifiableSelfContextError, match="not in the revision chain"):
        await temporal_self_context(
            tampered,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
        )
    del goal


async def test_self_context_degrades_to_goal_records_without_a_memory_store() -> None:
    """Degenerate path: no episodic authority, no invented memories.

    The platform stays correct with Turing absent or half-composed: without
    an episodic store the context carries only the Goal records, and
    verification still works against exactly those.
    """
    workspaces = await _two_workspaces()
    seam = _seam(workspaces)
    await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="the goal",
    )
    context = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
    )
    assert context.episodes == ()
    assert len(context.goals) == 1
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=context,
    )


# --------------------------------------------------------------------------
# 4. Two-Workspace isolation
# --------------------------------------------------------------------------


async def test_workspaces_cannot_read_or_write_each_others_goals() -> None:
    """Cross-Workspace reads and writes refuse with the one canonical answer."""
    workspaces = await _two_workspaces()
    seam_a = _seam(workspaces)
    goal_a = await hold_goal(
        seam_a,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="alpha's goal",
    )

    # Beta cannot read it, cannot learn its revisions or transitions...
    with pytest.raises(GoalNotVisible):
        await read_goal(seam_a, principal_id=PRINCIPAL_B, goal_id=goal_a.goal_id)
    with pytest.raises(GoalNotVisible):
        await goal_revisions(seam_a, principal_id=PRINCIPAL_B, goal_id=goal_a.goal_id)
    with pytest.raises(GoalNotVisible):
        await goal_transitions(seam_a, principal_id=PRINCIPAL_B, goal_id=goal_a.goal_id)
    # ...and cannot move or revise it either.
    with pytest.raises(GoalNotVisible):
        await close_goal(
            seam_a,
            principal_id=PRINCIPAL_B,
            goal_id=goal_a.goal_id,
            to_status=GoalStatus.SATISFIED,
            expected_revision=1,
        )
    with pytest.raises(GoalNotVisible):
        await revise_goal(
            seam_a,
            principal_id=PRINCIPAL_B,
            goal_id=goal_a.goal_id,
            desired_state="beta's edit",
            expected_revision=1,
        )
    # Beta's projection of its own workspace never contains Alpha's goal.
    assert (
        await active_goals(
            seam_a,
            principal_id=PRINCIPAL_B,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_B,
        )
        == []
    )
    assert (
        await active_goals(
            seam_a,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
        )
        != []
    )


async def test_self_context_of_one_workspace_is_invisible_to_another() -> None:
    """Neither goals nor provenance-carrying episodes cross the boundary.

    The decisive case is one principal in *two* Workspaces on one episodic
    store: a user-scope read alone would leak, so the derivation partitions
    episodes by the requested Workspace's canonical Project tree and only a
    Workspace-attributed episode reaches its own context.
    """
    workspaces = await _two_workspaces()
    seam = _seam(workspaces)
    episodic_store = await _episodic()
    projects = InMemoryProjectScopeStore()
    root_a = await projects.create_root(WORKSPACE_A)
    root_b = await projects.create_root(WORKSPACE_B)
    # The reviewer's case, exactly: one principal belongs to both Workspaces.
    await workspaces.set_membership(
        WORKSPACE_B,
        user_id=PRINCIPAL_A,
        role=WorkspaceRole.MEMBER,
        principal_id=PRINCIPAL_B,
    )
    bridge = TuringMemoryBridge(episodic_store=episodic_store)
    await hold_goal(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="alpha's goal",
    )
    await bridge.store_episode(
        content="alpha's private observation",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=root_a.project_id,
        run_id="run-alpha",
    )
    await bridge.store_episode(
        content="beta's private observation",
        tier="observation",
        user_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        scope="user",
        project_id=root_b.project_id,
        run_id="run-beta",
    )

    context_a = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        episodic=episodic_store,
        projects=projects,
    )
    context_b = await temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_B,
        episodic=episodic_store,
        projects=projects,
    )
    assert len(context_a.goals) == 1
    assert context_b.goals == ()
    assert [entry.run_id for entry in context_a.episodes] == ["run-alpha"]
    assert [entry.run_id for entry in context_b.episodes] == ["run-beta"]

    # An unknown Workspace is refused by the Goal seam's authorization before
    # any episodic read runs — no principal-wide fallback read exists.
    with pytest.raises(GoalNotVisible):
        await temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id="ws-unknown",
            episodic=episodic_store,
            projects=projects,
        )

    # An episodic store composed without the Project scope resolver is
    # refused: the Workspace partition cannot be expressed, so no read runs.
    with pytest.raises(TypeError, match="ProjectScopeStore"):
        await temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            episodic=episodic_store,
        )

    # Verifying Alpha's context re-derives through the same Workspace
    # partition and reproduces it exactly — reconstruction is the acceptance
    # test even when the principal spans two Workspaces.
    await verify_temporal_self_context(
        seam,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        candidate=context_a,
        episodic=episodic_store,
        projects=projects,
    )

    # Beta's episode, forged into Alpha's context, is refused: no record in
    # Alpha's partition reproduces it.
    leaked = TemporalSelfContext(
        workspace_id=context_a.workspace_id,
        derived_at=context_a.derived_at,
        goals=context_a.goals,
        transitions=context_a.transitions,
        episodes=(
            *context_a.episodes,
            replace(context_a.episodes[0], memory_id="beta-leak", run_id="run-beta"),
        ),
    )
    with pytest.raises(UnverifiableSelfContextError) as refused:
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=leaked,
            episodic=episodic_store,
            projects=projects,
        )
    assert any("beta-leak" in reason for reason in refused.value.reasons)

    # And an empty summary of a foreign Workspace is equally unverifiable:
    # the claimed scope itself is what the other Workspace cannot read.
    with pytest.raises(UnverifiableSelfContextError):
        await verify_temporal_self_context(
            seam,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            candidate=TemporalSelfContext(
                workspace_id=WORKSPACE_A,
                derived_at=context_a.derived_at,
                goals=(),
                transitions=(),
                episodes=(),
            ),
            episodic=episodic_store,
            projects=projects,
        )


# --------------------------------------------------------------------------
# 3 + 5. Structural evidence: no second runtime; #859 seam untouched
# --------------------------------------------------------------------------


_SRC = Path(__file__).resolve().parents[1] / "src" / "maistro_turing"


def _source_files() -> list[Path]:
    return sorted(_SRC.rglob("*.py"))


def test_no_second_goal_model_or_runtime_is_introduced() -> None:
    """Structural scan: maistro_turing defines no Goal authority of its own.

    The canonical substrate stays the only one: no Goal-store class, no
    reconciler class, no store construction, no store wiring, no scheduler
    class in the package source. If a second runtime ever appears, this test
    names the file and line instead of trusting the docstring.
    """
    forbidden = [
        (re.compile(r"class\s+\w*GoalStore\b"), "a Goal-store class definition"),
        (
            re.compile(r"class\s+\w*(Reconciler|Scheduler)\b"),
            "a reconciler/scheduler class definition",
        ),
        (re.compile(r"\bInMemoryGoalStore\s*\("), "a Goal store construction"),
        (re.compile(r"\bSqliteGoalStore\s*\("), "a Goal store construction"),
        (re.compile(r"\bPgGoalStore\s*\("), "a Goal store construction"),
        (re.compile(r"\bwire_goal_store\s*\("), "a Goal store wiring call"),
        (re.compile(r"\bGoalReconciler\s*\("), "a reconciler construction"),
        (
            re.compile(r"maistro\.goals\.reconciliation\.model"),
            "a second Goal control model import",
        ),
    ]
    offenders: list[str] = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        for pattern, what in forbidden:
            for lineno, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    offenders.append(f"{path}:{lineno}: {what}: {line.strip()}")
    assert offenders == [], "\n".join(offenders)


def test_goal_persistence_writes_no_self_model_state() -> None:
    """The #859 seam stays single: no self-model writes from this surface.

    Mood/facet/scope writes belong to the backend's validated mutation seam;
    the persistence surface reads records and writes canonical Goals, so any
    self-model mutation call here would be a second write path.
    """
    text = (_SRC / "goal_persistence.py").read_text(encoding="utf-8")
    for call in ("set_mood", "set_facet", "save_scope", "load_scope"):
        assert call not in text, f"goal_persistence.py must not call {call}"
    # And the module holds no state container of its own to write into.
    assert "class TuringState" not in text
    assert "WorkspaceSelfModelState" not in text


def test_persistence_module_imports_only_the_canonical_goal_seam() -> None:
    """The module's Goal vocabulary comes from maistro.goals — nothing else."""
    text = (_SRC / "goal_persistence.py").read_text(encoding="utf-8")
    imports = re.findall(r"^from\s+(maistro[\w.]*)\s+import", text, re.MULTILINE)
    assert "maistro.goals" in imports
    assert not any(
        name.startswith("maistro.goals.reconciliation")
        for name in imports
        if name != "maistro.goals"
    )
