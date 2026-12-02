"""Production enrollment of canonical Goals into the reconciliation plane (#805).

The control plane can only decide Goals it holds rows for, and until this
seam existed the only writers of those rows were tests — production Goal
commits (#1823 interview boundary, canonical service) never entered the
reconciliation decision path. This suite pins the one production writer:
``enroll_goal``'s adopt-not-overwrite idempotence (including the lost create
race and the re-raise when the refusal was real), ``EnrollingGoalStore``'s
transparent delegation and lineage-carried enrollment, the authorized
``ScopedGoalStore`` route landing control rows (the shape production's
``goal_reader`` resolves), and the composed Container enrolling over both
backends so a committed Goal is decidable on the very next tick with no
manual control-row write anywhere.
"""

from __future__ import annotations

from typing import Any

import pytest

from maistro.container import create_container
from maistro.goals.authorization import ScopedGoalStore
from maistro.goals.model import GoalRevisionDraft, GoalStatus
from maistro.goals.reconciliation import Goal, GoalReconciler, WakeReason
from maistro.goals.reconciliation.enrollment import EnrollingGoalStore, enroll_goal
from maistro.goals.reconciliation.model import GoalStatus as ControlGoalStatus
from maistro.goals.reconciliation.store import (
    GoalReconciliationError,
)
from maistro.goals.reconciliation.store import (
    InMemoryGoalStore as ControlInMemoryGoalStore,
)
from maistro.goals.store import InMemoryGoalStore as CanonicalInMemoryGoalStore
from maistro.types.config import AgentConfig
from maistro.workspaces.store import InMemoryWorkspaceStore

WORKSPACE = "ws-enrollment"
PROJECT = "proj-enrollment"
AGENT = "enrollment-agent"

DRAFT = GoalRevisionDraft(desired_state="Ship the enrollment milestone", author=AGENT)


class _RaceLostStore:
    """A control store whose ``create_goal`` always refuses as a duplicate.

    Scripts the lost enrollment race: another process committed the row
    between our read and our insert. ``reveal_after_refusal`` decides whether
    the re-read finds the winner's row (adopt) or still misses (a real
    refusal that must surface).
    """

    def __init__(self, *, reveal_after_refusal: bool) -> None:
        self._row: Goal | None = None
        self._reveal = reveal_after_refusal

    async def get_goal(self, goal_id: str) -> Goal | None:
        return self._row

    async def create_goal(self, goal: Goal) -> Goal:
        if self._reveal:
            self._row = Goal(
                goal_id=goal.goal_id,
                workspace_id=goal.workspace_id,
                project_id=goal.project_id,
                owning_agent_id="twin-process-agent",
            )
        raise GoalReconciliationError(f"Goal {goal.goal_id!r} already exists")


async def _canonical_goal(
    goals: CanonicalInMemoryGoalStore, *, goal_id: str = "g-enroll", **overrides: Any
) -> Any:
    return await goals.create_goal(
        workspace_id=WORKSPACE,
        project_id=PROJECT,
        agent_id=AGENT,
        draft=DRAFT,
        goal_id=goal_id,
        **overrides,
    )


# --- enroll_goal: adopt, never overwrite -------------------------------------


async def test_enrollment_mirrors_the_canonical_lineage() -> None:
    control = ControlInMemoryGoalStore()
    goals = CanonicalInMemoryGoalStore()
    goal = await _canonical_goal(goals)

    row = await enroll_goal(control, goal)

    assert row.goal_id == goal.goal_id
    assert row.workspace_id == WORKSPACE
    assert row.project_id == PROJECT
    assert row.owning_agent_id == AGENT, (
        "the control row carries the canonical Goal's accountable Agent — "
        "lineage is mirrored, never caller-supplied"
    )
    assert row.revision == goal.current_revision
    assert await control.get_goal(goal.goal_id) is row


async def test_enrollment_is_idempotent_and_preserves_control_posture() -> None:
    control = ControlInMemoryGoalStore()
    goals = CanonicalInMemoryGoalStore()
    goal = await _canonical_goal(goals)

    # The control plane already derived posture for this Goal: a durable wake
    # arrived and a claim was taken. A replayed enrollment must not clobber it.
    first = await enroll_goal(control, goal)
    await control.record_wake(
        goal.goal_id, reason=WakeReason.GOAL_REVISION, correlation_id="evt-1", unblocks=True
    )
    claim = await control.claim(goal.goal_id, holder="other-reconciler")
    assert claim is not None

    again = await enroll_goal(control, goal)

    assert again.status == first.status, "posture is the control plane's, not the enrollment's"
    view = await control.reconciliation_view(goal.goal_id)
    assert view is not None and view["pending_wakes"] == 1
    assert await control.claim(goal.goal_id, holder="enroller") is None, (
        "the twin's live claim still fences a challenger after the replay"
    )


async def test_a_lost_create_race_adopts_the_twin_row() -> None:
    goals = CanonicalInMemoryGoalStore()
    goal = await _canonical_goal(goals)
    control = _RaceLostStore(reveal_after_refusal=True)  # type: ignore[arg-type]

    row = await enroll_goal(control, goal)  # type: ignore[arg-type]

    assert row.owning_agent_id == "twin-process-agent", (
        "the enrollment that lost the race adopts the winner's row instead of "
        "minting a second one or failing the commit"
    )


async def test_a_real_duplicate_refusal_surfaces() -> None:
    goals = CanonicalInMemoryGoalStore()
    goal = await _canonical_goal(goals)
    control = _RaceLostStore(reveal_after_refusal=False)  # type: ignore[arg-type]

    with pytest.raises(GoalReconciliationError):
        await enroll_goal(control, goal)  # type: ignore[arg-type]


# --- terminal canonical Goals fence the control row --------------------------


async def test_a_terminal_transition_withdraws_the_enrolled_row() -> None:
    """A Goal cancelled after enrollment must not stay decidable: the next
    sweep reads only the control row, so a stale READY row admits a pursuit
    Run for work the canonical Goal can no longer license."""
    inner = CanonicalInMemoryGoalStore()
    control = ControlInMemoryGoalStore()
    store = EnrollingGoalStore(inner, control)

    goal = await store.create_goal(
        workspace_id=WORKSPACE, project_id=PROJECT, agent_id=AGENT, draft=DRAFT
    )
    assert (await control.get_goal(goal.goal_id)).status == ControlGoalStatus.READY

    await store.transition_goal(
        goal.goal_id, GoalStatus.CANCELLED, expected_revision=1, actor=AGENT
    )

    row = await control.get_goal(goal.goal_id)
    assert row.status == ControlGoalStatus.WITHDRAWN, (
        "the terminal canonical transition propagates into the reconciliation "
        "plane, fencing the reconciler's next pass"
    )
    assert "cancelled" in (row.cancelled_reason or "")


async def test_an_already_terminal_goal_enrolls_terminal() -> None:
    """Enrollment of a canonical Goal that went terminal before its control
    row was written (the crash window) must not mint a decidable READY row."""
    goals = CanonicalInMemoryGoalStore()
    goal = await _canonical_goal(goals)
    await goals.transition_goal(
        goal.goal_id, GoalStatus.CANCELLED, expected_revision=1, actor=AGENT
    )
    control = ControlInMemoryGoalStore()

    row = await enroll_goal(control, await goals.get_goal(goal.goal_id))

    assert row.status == ControlGoalStatus.WITHDRAWN
    assert await control.non_terminal_goals() == []


async def test_enrollment_fences_a_stale_adopted_row_over_a_terminal_goal() -> None:
    """Adoption never rewrites derived posture — except when the canonical
    fact it mirrors is terminal and the row is still decidable."""
    goals = CanonicalInMemoryGoalStore()
    goal = await _canonical_goal(goals)
    control = ControlInMemoryGoalStore()
    await enroll_goal(control, goal)
    await goals.transition_goal(
        goal.goal_id, GoalStatus.CANCELLED, expected_revision=1, actor=AGENT
    )

    row = await enroll_goal(control, await goals.get_goal(goal.goal_id))  # replayed/repair

    assert row.status == ControlGoalStatus.WITHDRAWN


# --- EnrollingGoalStore: transparent delegation ------------------------------


async def test_the_wrapper_enrolls_what_it_commits_and_delegates_the_rest() -> None:
    inner = CanonicalInMemoryGoalStore()
    control = ControlInMemoryGoalStore()
    store = EnrollingGoalStore(inner, control)

    goal = await store.create_goal(
        workspace_id=WORKSPACE, project_id=PROJECT, agent_id=AGENT, draft=DRAFT
    )
    assert await control.get_goal(goal.goal_id) is not None, (
        "a Goal committed through the wrapper is decidable on the next tick"
    )

    # Every other protocol method passes through untouched.
    moved = await store.reassign_agent(
        goal.goal_id, "other-agent", expected_revision=1, actor=AGENT
    )
    assert moved.agent_id == "other-agent"
    revision = await store.append_revision(
        goal.goal_id,
        GoalRevisionDraft(desired_state="Ship the follow-up", author="other-agent"),
        expected_revision=1,
    )
    assert revision.current_revision == 2
    assert await store.get_goal(goal.goal_id) == await inner.get_goal(goal.goal_id)
    assert await store.list_goals(WORKSPACE) == await inner.list_goals(WORKSPACE)
    assert len(await store.list_goal_revisions(goal.goal_id)) == 2
    transitions = await store.list_goal_transitions(goal.goal_id)
    assert len(transitions) == 1, "the recorded agent reassignment history"
    # A Subgoal is a Goal: enrollment applies to delegated lineage too.
    subgoal = await store.create_goal(
        workspace_id=WORKSPACE,
        project_id=PROJECT,
        agent_id=AGENT,
        draft=DRAFT,
        parent_goal_id=goal.goal_id,
    )
    assert await control.get_goal(subgoal.goal_id) is not None


async def test_the_authorized_seam_enrolls_production_style() -> None:
    """The shape production resolves: `ScopedGoalStore` over the wrapped store.

    The #1823 commit boundary resolves `get_engine().goal_reader` — a
    `ScopedGoalStore` over the Container's `goal_store`. Composition makes
    that store the enrolling wrapper, so the authorized creation route lands
    the control row without knowing the control plane exists.
    """
    inner = CanonicalInMemoryGoalStore()
    control = ControlInMemoryGoalStore()
    workspaces = InMemoryWorkspaceStore()
    await workspaces.create(creator_user_id="interviewer", name="Alpha", workspace_id=WORKSPACE)
    seam = ScopedGoalStore(EnrollingGoalStore(inner, control), workspaces)

    goal = await seam.create_goal(
        principal_id="interviewer",
        workspace_id=WORKSPACE,
        project_id=PROJECT,
        agent_id=AGENT,
        draft=DRAFT,
    )
    assert await control.get_goal(goal.goal_id) is not None


async def test_enrollment_failure_leaves_the_canonical_commit_loud() -> None:
    inner = CanonicalInMemoryGoalStore()
    control = _RaceLostStore(reveal_after_refusal=False)  # type: ignore[arg-type]
    store = EnrollingGoalStore(inner, control)

    with pytest.raises(GoalReconciliationError):
        await store.create_goal(
            workspace_id=WORKSPACE, project_id=PROJECT, agent_id=AGENT, draft=DRAFT
        )
    # The canonical write already landed: truth is durable, the enrollment
    # refusal is loud (and #806 owns the durable discovery repair).
    assert await inner.list_goals(WORKSPACE) != []


# --- composed Container: both backends, next tick decidable ------------------


@pytest.mark.parametrize("database_url", [None, "sqlite://"], ids=["memory", "sqlite"])
async def test_a_committed_goal_is_reconciled_without_a_manual_control_row(
    database_url: str | None,
) -> None:
    kwargs: dict[str, Any] = {"router_api_key": "test-key", "workspace_id": WORKSPACE}
    if database_url is not None:
        kwargs["database_url"] = database_url
    container = await create_container(AgentConfig(**kwargs))  # type: ignore[arg-type]
    try:
        control = container.goal_reconciliation_store
        root = await container.project_scope_store.create_root(WORKSPACE)

        # The control plane starts empty: no manual enrollment exists. The
        # canonical commit alone must make the Goal decidable.
        assert await control.non_terminal_goals() == []

        goal = await container.goal_store.create_goal(
            workspace_id=WORKSPACE,
            project_id=root.project_id,
            agent_id=AGENT,
            draft=DRAFT,
        )

        row = await control.get_goal(goal.goal_id)
        assert row is not None and row.owning_agent_id == AGENT

        reconciler = GoalReconciler(
            control,
            container.goal_reconciliation_policy,
            holder="test-holder",
            admitter=container.goal_reconciliation_admitter,
        )
        outcomes = await reconciler.sweep()
        decided = [outcome for outcome in outcomes if outcome.decided]
        assert len(decided) == 1 and decided[0].goal_id == goal.goal_id
        assert decided[0].admissions, "the enrolled Goal admitted its pursuit work"
    finally:
        await container.aclose()
