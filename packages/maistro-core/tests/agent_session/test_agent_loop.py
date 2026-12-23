"""The persistent agent's conversation loop, over the real seams (#3221).

Slice 2 of the persistent agent (``docs/architecture/persistent-agent.md``
§7 step 2): the loop skeleton — interpret → apply as the user → audit, and
monitor → focus → wake. Every test here drives the shipped seams rather
than doubles of them: ``ScopedGoalStore`` over the reference
``InMemoryGoalStore`` behind a real ``InMemoryWorkspaceStore`` authorization
decision, the real ``TaskQueue`` (receipts, owner-scoped listing, acceptance
policy), the owned ``InMemorySessionStore`` conversation history, a real
``GoalReconciler`` over the reference reconciliation store (so wake facts
land durably and can be asserted where they live), and the real
``InMemoryRunStore`` + ``ScopedRunReader`` for run evidence.

The one stand-in is the interpreter. The LLM adapter is a later slice; the
``ConversationInterpreter`` protocol exists precisely so this suite can be
honest about what is not under test: interpretation itself.

Two disambiguations this file is careful about, because both names collide
in the tree: ``InMemoryGoalStore`` here always means the canonical goals
store (``maistro.goals.store``); the reconciliation store of the same name
is imported as ``InMemoryReconciliationStore``. And ``GoalStatus`` is
always the canonical goals lifecycle (``maistro.goals``), never the
reconciliation model's.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.agent_session import (
    ActionOutcome,
    AgentSessionError,
    AgentSessionStatus,
    ConversationTurn,
    GoalCreation,
    GoalRetirement,
    GoalRevisionChange,
    InMemoryAgentSessionStore,
    Interpretation,
    InvalidTransition,
    SessionNotFound,
    TaskCreationChange,
)
from maistro.agent_session.loop import AgentLoop, LoopContext
from maistro.goals import GoalRevisionDraft, GoalStatus, ScopedGoalStore
from maistro.goals.reconciliation import (
    Goal as ReconciliationGoal,
)
from maistro.goals.reconciliation import (
    GoalReconciler,
    PolicyDecision,
    WakeReason,
)
from maistro.goals.reconciliation import (
    InMemoryGoalStore as InMemoryReconciliationStore,
)
from maistro.goals.store import InMemoryGoalStore
from maistro.graph import Graph, Node
from maistro.runs.model import RunStatus
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.store import InMemoryRunStore
from maistro.sessions.store import InMemorySessionStore
from maistro.tasks.models import TaskCreate, TaskStatus
from maistro.tasks.queue import TaskQueue
from maistro.workspaces import InMemoryWorkspaceStore

_USER = "user-1"
_WORKSPACE = "ws-loop"
_PROJECT = "prj-loop"
_SESSION = "sess-loop"
_AGENT = "agent-7"


class ScriptedInterpreter:
    """The LLM adapter's stand-in: returns scripted interpretations in
    order and records what it was asked. ``max_in_flight`` counts how many
    ``interpret`` calls were ever simultaneously inside — the per-session
    serialization tests read that counter, so a broken lock shows up as a
    number, not a flake."""

    def __init__(self, plans: list[Interpretation] | None = None) -> None:
        self._plans = list(plans or [])
        self.seen: list[tuple[ConversationTurn, LoopContext]] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def interpret(self, turn: ConversationTurn, context: LoopContext) -> Interpretation:
        self.seen.append((turn, context))
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            # One yield: if two turns of one session were unserialized, the
            # second would enter here while the first sleeps, and the
            # counter would record it.
            await asyncio.sleep(0)
        finally:
            self.in_flight -= 1
        if not self._plans:
            return Interpretation()
        return self._plans.pop(0)


class _DenyTasks:
    """A wired acceptance policy refusing every (user, agent) pair. The
    disposition under test is the loop's — that a ``TaskPolicyDenied``
    becomes an audited FAILED action — not the policy's judgment."""

    def check_task_creation(self, user_id: str, agent_name: str) -> bool:
        return False

    def check_budget(
        self,
        user_id: str,
        priority_tier: str,
        token_budget: float | None = None,
        cost_budget: float | None = None,
        wall_clock_seconds: float | None = None,
    ) -> bool:
        return True


class _NoPlan:
    """A :class:`ReconciliationPolicy` that plans nothing: the mechanics
    under test are the wake facts the loop records, never the decisions a
    policy would make of them."""

    async def decide(self, facts: Any) -> PolicyDecision:
        return PolicyDecision()


class _FocusCountingSessions(InMemoryAgentSessionStore):
    """The real in-memory store, counting concurrent whole-document focus
    writers. The per-session lock must keep that count at one: two racing
    whole-document replaces each drop the other's keys."""

    def __init__(self) -> None:
        super().__init__()
        self.focus_in_flight = 0
        self.max_focus_in_flight = 0

    async def update_focus(self, session_id: str, focus: dict[str, Any]) -> Any:
        self.focus_in_flight += 1
        self.max_focus_in_flight = max(self.max_focus_in_flight, self.focus_in_flight)
        try:
            await asyncio.sleep(0)
            return await super().update_focus(session_id, focus)
        finally:
            self.focus_in_flight -= 1


@pytest.fixture
async def world() -> Any:
    """The real seam set, wired the way the server would wire it: the
    workspace's creator is the principal the session acts as (an OWNER
    membership, so the scoped goal seam's ADMINISTER/VIEW decisions all
    pass for them and refuse for anyone else)."""
    workspace_store = InMemoryWorkspaceStore()
    await workspace_store.create(creator_user_id=_USER, name="Loop", workspace_id=_WORKSPACE)
    goals = ScopedGoalStore(InMemoryGoalStore(), workspace_store)
    sessions = InMemoryAgentSessionStore()
    await sessions.create_session(user_id=_USER, workspace_id=_WORKSPACE, session_id=_SESSION)
    conversation = InMemorySessionStore()
    queue = TaskQueue()
    yield SimpleNamespace(
        workspace_store=workspace_store,
        goals=goals,
        sessions=sessions,
        conversation=conversation,
        queue=queue,
    )


def _turn(
    turn_id: str,
    message: str = "do the thing",
    *,
    user_id: str = _USER,
    workspace_id: str = _WORKSPACE,
    session_id: str = _SESSION,
) -> ConversationTurn:
    return ConversationTurn(
        session_id=session_id,
        user_id=user_id,
        workspace_id=workspace_id,
        turn_id=turn_id,
        message=message,
    )


def _draft(
    desired: str = "the README reflects the new layout", author: str = "the-interpreter"
) -> GoalRevisionDraft:
    return GoalRevisionDraft(
        desired_state=desired,
        success_conditions=("review approved",),
        stop_conditions=("two consecutive failed verifications",),
        author=author,
    )


def _loop(world: Any, interpreter: ScriptedInterpreter, **overrides: Any) -> AgentLoop:
    kwargs: dict[str, Any] = {
        "sessions": world.sessions,
        "goals": world.goals,
        "tasks": world.queue,
        "interpreter": interpreter,
        "conversation": world.conversation,
    }
    kwargs.update(overrides)
    return AgentLoop(**kwargs)


async def _seed_goal(world: Any, goal_id: str) -> Any:
    """A canonical goal the user owns, created through the scoped seam the
    way the loop itself creates goals (so its revision-1 author already
    carries the loop's user attribution)."""
    return await world.goals.create_goal(
        principal_id=_USER,
        workspace_id=_WORKSPACE,
        project_id=_PROJECT,
        agent_id=_AGENT,
        draft=_draft(author=f"user:{_USER}"),
        goal_id=goal_id,
    )


async def _actions(world: Any, kind: str) -> list[Any]:
    return [action for action in await world.sessions.list_actions(_SESSION) if action.kind == kind]


# ---------------------------------------------------------------------------
# The ACTIVE gate
# ---------------------------------------------------------------------------


class TestHandleTurnGate:
    async def test_a_closed_session_refuses_the_turn(self, world: Any) -> None:
        await world.sessions.set_status(_SESSION, AgentSessionStatus.CLOSED)
        loop = _loop(world, ScriptedInterpreter())
        with pytest.raises(InvalidTransition):
            await loop.handle_turn(_turn("t-1"))
        assert await world.sessions.list_actions(_SESSION) == []
        assert (
            await world.conversation.get_history(_SESSION, owner_id=_USER, workspace_id=_WORKSPACE)
            == []
        )

    async def test_a_paused_session_refuses_the_turn(self, world: Any) -> None:
        await world.sessions.set_status(_SESSION, AgentSessionStatus.PAUSED)
        loop = _loop(world, ScriptedInterpreter())
        with pytest.raises(InvalidTransition):
            await loop.handle_turn(_turn("t-1"))
        assert await world.sessions.list_actions(_SESSION) == []

    async def test_a_missing_session_is_session_not_found(self, world: Any) -> None:
        loop = _loop(world, ScriptedInterpreter())
        with pytest.raises(SessionNotFound):
            await loop.handle_turn(_turn("t-1", session_id="no-such-session"))

    async def test_a_foreign_pair_cannot_act_through_the_session(self, world: Any) -> None:
        loop = _loop(world, ScriptedInterpreter())
        with pytest.raises(AgentSessionError):
            await loop.handle_turn(_turn("t-1", user_id="user-2"))
        with pytest.raises(AgentSessionError):
            await loop.handle_turn(_turn("t-1", workspace_id="ws-other"))
        assert await world.sessions.list_actions(_SESSION) == []


# ---------------------------------------------------------------------------
# Turn recording and the interpreter's context
# ---------------------------------------------------------------------------


class TestTurnRecording:
    async def test_the_turn_is_appended_at_most_once(self, world: Any) -> None:
        interpreter = ScriptedInterpreter([Interpretation(), Interpretation()])
        loop = _loop(world, interpreter)
        turn = _turn("t-1", "first ask")
        await loop.handle_turn(turn)
        await loop.handle_turn(turn)  # a retried delivery of the same identity
        history = await world.conversation.get_history(
            _SESSION, owner_id=_USER, workspace_id=_WORKSPACE
        )
        assert history == [{"role": "user", "content": "first ask"}]
        # Ownership is the pair the session verified: a foreign reader sees
        # an empty history, not someone else's.
        assert (
            await world.conversation.get_history(
                _SESSION, owner_id="user-2", workspace_id=_WORKSPACE
            )
            == []
        )

    async def test_the_interpreter_sees_focus_history_and_active_goals(self, world: Any) -> None:
        await world.sessions.update_focus(
            _SESSION, {"seeded": "key", "pending_decisions": [{"question": "ship it?"}]}
        )
        await _seed_goal(world, "g-live")
        retired = await _seed_goal(world, "g-done")
        await world.goals.transition_goal(
            retired.goal_id,
            GoalStatus.CANCELLED,
            principal_id=_USER,
            expected_revision=1,
            actor=f"user:{_USER}",
        )
        interpreter = ScriptedInterpreter([Interpretation()])
        loop = _loop(world, interpreter)
        await loop.handle_turn(_turn("t-ctx", "hello"))
        _seen_turn, context = interpreter.seen[0]
        assert context.focus["seeded"] == "key"
        assert context.recent_history[-1] == {"role": "user", "content": "hello"}
        assert [goal.goal_id for goal in context.active_goals] == ["g-live"]


# ---------------------------------------------------------------------------
# Goal changes, applied as the user
# ---------------------------------------------------------------------------


class TestGoalChanges:
    async def test_goal_creation_is_applied_as_the_user(self, world: Any) -> None:
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    goal_creations=(
                        GoalCreation(
                            project_id=_PROJECT,
                            agent_id=_AGENT,
                            draft=_draft(author="the-interpreter"),
                            reasons=("the user asked for it",),
                        ),
                    )
                )
            ]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-create"))

        assert outcome.errors == ()
        (result,) = outcome.applied
        assert result.kind == "goal.create"
        assert result.error is None
        goal = await world.goals.get_goal(result.goal_id, principal_id=_USER)
        assert goal is not None
        assert goal.status == GoalStatus.ACTIVE
        assert goal.current_revision == 1
        revisions = await world.goals.list_goal_revisions(goal.goal_id, principal_id=_USER)
        # Attribution is the loop's to fix: whatever the interpreter's draft
        # claimed, the revision the user owns names the user.
        assert [revision.author for revision in revisions] == [f"user:{_USER}"]
        assert revisions[0].desired_state == "the README reflects the new layout"
        assert revisions[0].success_conditions == ("review approved",)
        (action,) = await _actions(world, "goal.create")
        assert action.outcome == ActionOutcome.SUCCEEDED
        assert action.reason["turn_id"] == "t-create"
        assert action.reason["goal_id"] == goal.goal_id
        assert action.reason["reasons"] == ["the user asked for it"]

    async def test_goal_revision_cas_retries_exactly_once(self, world: Any) -> None:
        goal = await _seed_goal(world, "g-rev")
        # Someone appends a revision after the interpreter formed its plan:
        # the pointer moves to 2 while the interpretation still says 1.
        await world.goals.append_revision(
            goal.goal_id,
            _draft("interim state", author=f"user:{_USER}"),
            principal_id=_USER,
            expected_revision=1,
        )
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    goal_revisions=(
                        GoalRevisionChange(
                            goal_id=goal.goal_id,
                            draft=_draft("the state we actually want"),
                            expected_revision=1,  # the stale pointer
                            reasons=("the user refined the goal",),
                        ),
                    )
                )
            ]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-revise"))

        (result,) = outcome.applied
        assert result.kind == "goal.revise"
        refreshed = await world.goals.get_goal(goal.goal_id, principal_id=_USER)
        assert refreshed is not None
        assert refreshed.current_revision == 3
        chain = await world.goals.list_goal_revisions(goal.goal_id, principal_id=_USER)
        assert [revision.revision for revision in chain] == [1, 2, 3]
        assert chain[-1].desired_state == "the state we actually want"
        assert chain[-1].author == f"user:{_USER}"
        (action,) = await _actions(world, "goal.revise")
        assert action.outcome == ActionOutcome.SUCCEEDED
        assert action.reason["turn_id"] == "t-revise"
        assert action.reason["goal_id"] == goal.goal_id
        assert action.detail["retried"] is True
        assert action.detail["revision"] == 3

    async def test_goal_revision_failure_is_audited_not_swallowed(self, world: Any) -> None:
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    goal_revisions=(
                        GoalRevisionChange(
                            goal_id="ghost-goal",
                            draft=_draft(),
                            expected_revision=1,
                        ),
                    )
                )
            ]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-ghost"))
        assert "GoalNotVisible" in outcome.errors[0]
        (failed,) = outcome.results
        assert failed.kind == "goal.revise"
        assert failed.outcome == ActionOutcome.FAILED
        assert "GoalNotVisible" in (failed.error or "")
        (action,) = await _actions(world, "goal.revise")
        assert action.outcome == ActionOutcome.FAILED
        assert "GoalNotVisible" in action.detail["error"]
        assert action.reason["turn_id"] == "t-ghost"

    async def test_goal_retirement_is_a_recorded_user_decision(self, world: Any) -> None:
        goal = await _seed_goal(world, "g-retire")
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    goal_retirements=(
                        GoalRetirement(goal_id=goal.goal_id, reasons=("user cancelled it",)),
                    )
                )
            ]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-retire"))

        (result,) = outcome.applied
        assert result.kind == "goal.retire"
        retired = await world.goals.get_goal(goal.goal_id, principal_id=_USER)
        assert retired is not None
        assert retired.status == GoalStatus.CANCELLED
        transitions = await world.goals.list_goal_transitions(goal.goal_id, principal_id=_USER)
        assert [transition.actor for transition in transitions] == [f"user:{_USER}"]
        assert transitions[0].from_status == GoalStatus.ACTIVE
        (action,) = await _actions(world, "goal.retire")
        assert action.outcome == ActionOutcome.SUCCEEDED
        assert action.reason["turn_id"] == "t-retire"
        assert action.reason["goal_id"] == goal.goal_id


# ---------------------------------------------------------------------------
# Task changes
# ---------------------------------------------------------------------------


class TestTaskChanges:
    async def test_task_creation_carries_a_turn_derived_idempotency_key(self, world: Any) -> None:
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    task_creations=(TaskCreationChange(description="write the README"),)
                ),
                Interpretation(
                    task_creations=(TaskCreationChange(description="write the README"),)
                ),
            ]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-task"))
        (result,) = outcome.applied
        assert result.kind == "task.create"
        receipt = world.queue.get(result.task_id, user_id=_USER)
        assert receipt is not None
        assert receipt.user_id == _USER
        assert receipt.idempotency_key is not None
        assert receipt.idempotency_key.startswith("agent-loop:")
        # A replay of the same turn re-derives the same admission identity:
        # the key is a function of (session, turn, index), not of time.
        replay = await loop.handle_turn(_turn("t-task"))
        replay_receipt = world.queue.get(replay.applied[0].task_id, user_id=_USER)
        assert replay_receipt is not None
        assert replay_receipt.idempotency_key == receipt.idempotency_key
        # And the replayed turn did not double the history.
        history = await world.conversation.get_history(
            _SESSION, owner_id=_USER, workspace_id=_WORKSPACE
        )
        assert [message["content"] for message in history] == ["do the thing"]

    async def test_task_creation_links_the_goal(self, world: Any) -> None:
        goal = await _seed_goal(world, "g-task")
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    task_creations=(
                        TaskCreationChange(
                            description="write it", goal_id=goal.goal_id, reasons=("the plan",)
                        ),
                    )
                )
            ]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-linked"))
        receipt = world.queue.get(outcome.applied[0].task_id, user_id=_USER)
        assert receipt is not None
        assert receipt.program_context == {"goal_id": goal.goal_id}
        (action,) = await _actions(world, "task.create")
        assert action.reason["goal_id"] == goal.goal_id
        assert action.reason["reasons"] == ["the plan"]

    async def test_policy_denied_task_is_audited_failed_and_the_rest_survives(
        self, world: Any
    ) -> None:
        denied_queue = TaskQueue(acceptance_policy=_DenyTasks())
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    goal_creations=(
                        GoalCreation(project_id=_PROJECT, agent_id=_AGENT, draft=_draft()),
                    ),
                    task_creations=(TaskCreationChange(description="denied work"),),
                )
            ]
        )
        loop = AgentLoop(
            sessions=world.sessions,
            goals=world.goals,
            tasks=denied_queue,
            interpreter=interpreter,
            conversation=world.conversation,
        )
        outcome = await loop.handle_turn(_turn("t-denied"))

        # One refusal did not cost the user the rest of their turn.
        assert [result.kind for result in outcome.applied] == ["goal.create"]
        (failed,) = [result for result in outcome.results if result.error is not None]
        assert failed.kind == "task.create"
        assert "TaskPolicyDenied" in (failed.error or "")
        (failed_action,) = await _actions(world, "task.create")
        assert failed_action.outcome == ActionOutcome.FAILED
        assert "TaskPolicyDenied" in failed_action.detail["error"]
        # The denial left nothing behind to reconcile.
        items, _cursor = denied_queue.list_tasks(user_id=_USER)
        assert items == []


# ---------------------------------------------------------------------------
# The focus document
# ---------------------------------------------------------------------------


class TestFocusDocument:
    async def test_the_focus_is_replaced_whole_with_the_turn_summary(self, world: Any) -> None:
        await world.sessions.update_focus(
            _SESSION, {"seeded": "key", "pending_decisions": [{"question": "ship it?"}]}
        )
        loop = _loop(world, ScriptedInterpreter([Interpretation()]))
        outcome = await loop.handle_turn(_turn("t-focus"))
        assert outcome.errors == ()
        session = await world.sessions.get_session(_SESSION)
        assert session is not None
        # Whole-document replace that starts from the live document: keys
        # the loop did not write survive, and the loop's entry is added.
        assert session.focus["seeded"] == "key"
        assert session.focus["pending_decisions"] == [{"question": "ship it?"}]
        assert session.focus["last_turn"]["turn_id"] == "t-focus"
        assert session.focus["last_turn"]["applied"] == []
        assert session.focus["last_turn"]["errors"] == []

    async def test_the_turn_summary_names_what_applied(self, world: Any) -> None:
        interpreter = ScriptedInterpreter(
            [Interpretation(task_creations=(TaskCreationChange(description="focus evidence"),))]
        )
        loop = _loop(world, interpreter)
        outcome = await loop.handle_turn(_turn("t-summary"))
        session = await world.sessions.get_session(_SESSION)
        assert session is not None
        applied = session.focus["last_turn"]["applied"]
        assert applied == [
            {
                "kind": "task.create",
                "goal_id": None,
                "task_id": outcome.applied[0].task_id,
            }
        ]
        assert session.focus["last_turn"]["errors"] == []


# ---------------------------------------------------------------------------
# Per-session serialization
# ---------------------------------------------------------------------------


class TestPerSessionSerialization:
    async def test_two_concurrent_turns_do_not_interleave(self, world: Any) -> None:
        sessions = _FocusCountingSessions()
        await sessions.create_session(user_id=_USER, workspace_id=_WORKSPACE, session_id=_SESSION)
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    goal_creations=(
                        GoalCreation(project_id=_PROJECT, agent_id=_AGENT, draft=_draft()),
                    )
                ),
                Interpretation(
                    task_creations=(TaskCreationChange(description="second turn work"),)
                ),
            ]
        )
        loop = AgentLoop(
            sessions=sessions,
            goals=world.goals,
            tasks=world.queue,
            interpreter=interpreter,
            conversation=world.conversation,
        )
        first, second = await asyncio.gather(
            loop.handle_turn(_turn("t-a")),
            loop.handle_turn(_turn("t-b")),
        )
        assert first.turn_id == "t-a"
        assert second.turn_id == "t-b"
        assert interpreter.max_in_flight == 1, "interpret calls must not overlap for one session"
        assert sessions.max_focus_in_flight == 1, "focus writes must not overlap for one session"
        assert len(first.applied) == 1
        assert len(second.applied) == 1
        session = await sessions.get_session(_SESSION)
        assert session is not None
        assert session.focus["last_turn"]["turn_id"] in {"t-a", "t-b"}


# ---------------------------------------------------------------------------
# The monitor duty
# ---------------------------------------------------------------------------


def _reconciler() -> tuple[InMemoryReconciliationStore, GoalReconciler]:
    store = InMemoryReconciliationStore()
    return store, GoalReconciler(store, _NoPlan(), holder="agent-loop-test")


async def _recon_goal(store: InMemoryReconciliationStore, goal_id: str) -> None:
    """The reconciliation-side control record for one canonical goal: the
    wake fact must land against a goal the reconciler's store knows."""
    await store.ensure_schema()
    await store.create_goal(
        ReconciliationGoal(goal_id=goal_id, workspace_id=_WORKSPACE, project_id=_PROJECT)
    )


class TestObserve:
    async def test_observe_updates_focus_wakes_and_never_transitions(self, world: Any) -> None:
        recon_store, reconciler = _reconciler()
        await _recon_goal(recon_store, "g-obs")
        canonical = await _seed_goal(world, "g-obs")

        # The user's task, submitted through the loop with goal linkage.
        interpreter = ScriptedInterpreter(
            [
                Interpretation(
                    task_creations=(TaskCreationChange(description="linked work", goal_id="g-obs"),)
                )
            ]
        )
        loop = _loop(world, interpreter, reconciler=reconciler)
        turn_outcome = await loop.handle_turn(_turn("t-obs"))
        task_id = turn_outcome.applied[0].task_id
        # The task completes while nobody is watching — through the receipt's
        # own state machine, not around it.
        await world.queue.update_status(task_id, TaskStatus.PLANNING)
        await world.queue.update_status(task_id, TaskStatus.CODING)
        await world.queue.update_status(task_id, TaskStatus.COMPLETED)

        monitor = await loop.observe(session_id=_SESSION, user_id=_USER, workspace_id=_WORKSPACE)
        assert [view.task_id for view in monitor.tasks] == [task_id]
        assert monitor.tasks[0].status == "completed"
        assert monitor.tasks[0].goal_id == "g-obs"
        assert monitor.woken_goals == ("g-obs",)

        session = await world.sessions.get_session(_SESSION)
        assert session is not None
        assert session.focus["last_observed"]["tasks"] == {task_id: "completed"}

        # The hard rule (goals/store.py:107): run/task evidence has no path
        # to goal state. The canonical goal never moved, and its transition
        # history is still empty.
        still = await world.goals.get_goal(canonical.goal_id, principal_id=_USER)
        assert still is not None
        assert still.status == GoalStatus.ACTIVE
        assert await world.goals.list_goal_transitions(canonical.goal_id, principal_id=_USER) == []

        # The wake is a durable fact — one, with the task-evidence reason.
        wakes = await recon_store.pending_wakes("g-obs")
        assert len(wakes) == 1
        assert wakes[0].reason is WakeReason.EVIDENCE_UPDATED

        (action,) = await _actions(world, "monitor.observe")
        assert action.outcome == ActionOutcome.SUCCEEDED
        assert action.reason["woken_goals"] == ["g-obs"]
        assert action.detail["tasks"] == {task_id: "completed"}

        # A second pass over unchanged evidence wakes nothing new.
        second = await loop.observe(session_id=_SESSION, user_id=_USER, workspace_id=_WORKSPACE)
        assert second.woken_goals == ()
        assert len(await recon_store.pending_wakes("g-obs")) == 1

    async def test_terminal_run_evidence_wakes_with_the_run_reason(self, world: Any) -> None:
        # Real Run machinery: the workspace store's own project store holds
        # the project, so the scoped reader's Workspace/Project decisions
        # answer with real rows.
        projects = world.workspace_store.project_store
        root = await projects.root_for_workspace(_WORKSPACE)
        project = await projects.create(
            workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="loop-runs"
        )
        run_store = InMemoryRunStore(project_store=projects)
        run_reader = ScopedRunReader(run_store, world.workspace_store, projects)

        recon_store, reconciler = _reconciler()
        await _recon_goal(recon_store, "g-run")
        canonical = await _seed_goal(world, "g-run")

        # The user's task, and the Run its admission minted, admitted
        # against the goal and pinned to its receipt in provenance.
        receipt = await world.queue.submit(
            TaskCreate(description="run work"), user_id=_USER, workspace_id=_WORKSPACE
        )
        graph = Graph(
            workspace_id=_WORKSPACE,
            project_id=project.project_id,
            name="loop",
            nodes=[Node(node_id="n-1", node_type="agent")],
        )
        run = await run_store.create_run(
            graph,
            actor_principal_id=_USER,
            goal_id="g-run",
            goal_revision=1,
            provenance={"task_id": receipt.task_id},
            initial_status=RunStatus.QUEUED,
        )
        # The Run terminalizes through its own lifecycle, not around it.
        await run_store.transition_run(run.run_id, RunStatus.RUNNING)
        await run_store.transition_run(run.run_id, RunStatus.COMPLETED)

        loop = _loop(
            world,
            ScriptedInterpreter(),
            run_store=run_store,
            run_reader=run_reader,
            reconciler=reconciler,
        )
        monitor = await loop.observe(session_id=_SESSION, user_id=_USER, workspace_id=_WORKSPACE)

        # The Run is visible through both the receipt lookup and the scoped
        # recent list, and is counted once.
        assert [view.run_id for view in monitor.runs] == [run.run_id]
        assert monitor.runs[0].status == "completed"
        assert monitor.runs[0].goal_id == "g-run"
        assert monitor.woken_goals == ("g-run",)
        wakes = await recon_store.pending_wakes("g-run")
        assert len(wakes) == 1
        assert wakes[0].reason is WakeReason.RUN_TERMINAL
        # Run outcomes never move goal state, here as everywhere.
        still = await world.goals.get_goal(canonical.goal_id, principal_id=_USER)
        assert still is not None
        assert still.status == GoalStatus.ACTIVE
        session = await world.sessions.get_session(_SESSION)
        assert session is not None
        assert session.focus["last_observed"]["runs"] == {run.run_id: "completed"}

    async def test_observe_refuses_an_inactive_session(self, world: Any) -> None:
        loop = _loop(world, ScriptedInterpreter())
        await world.sessions.set_status(_SESSION, AgentSessionStatus.PAUSED)
        with pytest.raises(InvalidTransition):
            await loop.observe(session_id=_SESSION, user_id=_USER, workspace_id=_WORKSPACE)
        assert await _actions(world, "monitor.observe") == []
