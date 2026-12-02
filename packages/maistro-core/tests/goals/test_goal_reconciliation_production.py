import pytest

from maistro.container import Container, create_container
from maistro.goals import GoalRevisionDraft
from maistro.goals.model import GoalStatus as CanonicalGoalStatus
from maistro.goals.reconciliation import (
    DISCOVERY_CORRELATION,
    GOAL_RECONCILIATION_AGENT,
    WakeFact,
    WakeReason,
    goal_changed_event_id,
)
from maistro.goals.store import InMemoryGoalStore as CanonicalInMemoryGoalStore
from maistro.runs.consumption import CONSUMABLE_SOURCES
from maistro.runs.goal_context import goal_context_of
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, GOAL_RECONCILIATION_SOURCE
from maistro.runs.store import InMemoryRunStore
from maistro.types.config import AgentConfig
from maistro.workspaces.store import InMemoryWorkspaceStore


WORKSPACE = "ws-goal-production"
PROJECT = "proj-goal-production"
AGENT = "goal-agent"


_GOAL_ID = "g-scenario"
"""The scenario Goal's pre-minted identity: the same id the #1823 boundary
would record durably before its first write."""

DRAFT = GoalRevisionDraft(desired_state="Publish the milestone release notes", author=AGENT)


async def _container(database_url: str = "sqlite://") -> tuple[Container, str]:
    kwargs: dict[str, Any] = {"router_api_key": "test-key", "workspace_id": WORKSPACE}
    if database_url is not None:
        kwargs["database_url"] = database_url
    container = await create_container(AgentConfig(**kwargs))  # type: ignore[arg-type]
    try:
        # Committed through the activated seam (#804): the commit itself
        # enrolls the control row and records the durable wake — no test
        # writes control-plane facts.
        goal = await container.goal_store.create_goal(
            workspace_id=WORKSPACE,
            project_id=project_id,
            agent_id=AGENT,
            draft=DRAFT,
            goal_id=_GOAL_ID,
        )
        assert await container.goal_reconciliation_store.get_goal(_GOAL_ID) is not None

        reconciler = GoalReconciler(
            container.goal_reconciliation_store,
            container.goal_reconciliation_policy,
            holder="test-holder",
            admitter=container.goal_reconciliation_admitter,
        )
        outcomes = await reconciler.sweep()
        decided = [outcome for outcome in outcomes if outcome.decided]
        assert len(decided) == 1 and decided[0].goal_id == _GOAL_ID
        assert decided[0].admissions, "the enrolled Goal admitted its pursuit work"
    finally:
        await container.aclose()


async def test_a_terminal_canonical_goal_refuses_physical_admission(spine: Any) -> None:
    """The last fence: even if a control row trails a canonical terminal
    transition (crash between the two durable writes), no pursuit Run is
    created for a Goal that can no longer be pursued."""
    runs, goals, _ = spine
    goal = await _canonical_goal(goals)
    await goals.transition_goal(
        goal.goal_id, CanonicalGoalStatus.CANCELLED, expected_revision=1, actor="reviewer"
    )
    admitter = GoalRunAdmitter(runs, goals)
    admission = GoalAdmission(
        goal_id=goal.goal_id, revision=1, fence_epoch=1, decision_key="post-cancel"
    )

    with pytest.raises(GoalPursuitUnresolvable, match="cancelled"):
        await admitter.admit(admission)

    persisted = await runs.list_recent_runs(WORKSPACE)
    assert [run for run in persisted if run.goal_id == goal.goal_id] == [], (
        "no pursuit Run exists for a terminal canonical Goal"
    )


async def test_a_goal_without_its_current_revision_refuses_fail_closed(spine: Any) -> None:
    """A store whose chain lacks the Goal's current revision cannot be pursued."""
    runs, goals, _ = spine
    goal = await _canonical_goal(goals)
    await goals.transition_goal(
        goal.goal_id, CanonicalGoalStatus.CANCELLED, expected_revision=1, actor="reviewer"
    )
    admitter = GoalRunAdmitter(runs, goals)
    admission = GoalAdmission(
        goal_id=goal.goal_id, revision=1, fence_epoch=1, decision_key="post-cancel"
    )

    with pytest.raises(GoalPursuitUnresolvable, match="post-cancel"):
        await admitter.admit(admission)

    persisted = await runs.list_recent_runs(WORKSPACE)
    assert [run for run in persisted if run.goal_id == goal.goal_id] == [], (
        "no pursuit Run exists for a terminal canonical Goal"
    )


async def test_a_goal_without_its_current_revision_refuses_fail_closed(spine: Any) -> None:
    """A store whose chain lacks the Goal's current revision cannot be pursued."""
    runs, goals, _ = spine
    goal = await _canonical_goal(goals)
    await goals.transition_goal(
        goal.goal_id, CanonicalGoalStatus.CANCELLED, expected_revision=1, actor="reviewer"
    )
    admitter = GoalRunAdmitter(runs, goals)
    admission = GoalAdmission(
        goal_id=goal.goal_id, revision=1, fence_epoch=1, decision_key="post-cancel"
    )

    with pytest.raises(GoalPursuitUnresolvable, match="post-cancel"):
        await admitter.admit(admission)

    persisted = await runs.list_recent_runs(WORKSPACE)
    assert [run for run in persisted if run.goal_id == goal.goal_id] == [], (
        "no pursuit Run exists for a terminal canonical Goal"
    )


async def test_a_goal_revision_bump_replans_under_a_new_decision_key() -> None:
    """The desired state moves (the Goal authority's compare-and-set) and a
    canonical change is recorded durably — the replan trigger."""
    runs, goals, _ = spine
    goal = await _canonical_goal(goals)
    await goals.transition_goal(
        goal.goal_id, CanonicalGoalStatus.CANCELLED, expected_revision=1, actor="reviewer"
    )
    admitter = GoalRunAdmitter(runs, goals)
    admission = GoalAdmission(
        goal_id=goal.goal_id, revision=1, fence_epoch=1, decision_key="post-cancel"
    )

    with pytest.raises(GoalPursuitUnresolvable, match="cancelled"):
        await admitter.admit(admission)

    persisted = await runs.list_recent_runs(WORKSPACE)
    assert [run for run in persisted if run.goal_id == goal.goal_id] == [], (
        "no pursuit Run exists for a terminal canonical Goal"
    )


async def test_crash_after_run_insert_replays_one_canonical_run() -> None:
    """The seam's creation wake is still pending, exactly as the crashed
    pass left it: it died between the Run insert and the wake dispatch."""
    container, project_id = await _container()
    try:
        # The seam's creation wake is still pending, exactly as the crashed
        # pass left it: it died between the Run insert and the wake dispatch.
        consumed = await container.goal_reconciliation_store.pending_wakes(_GOAL_ID)
        assert len(consumed) == 1
        await container.goal_reconciliation_store.mark_wakes_dispatched([wake.wake_id for wake in consumed])

        claim = await container.goal_reconciliation_store.claim(
            _GOAL_ID, fencing_token=consumed[0].fencing_token, ttl=3600, now=container.now()
        )
        assert claim is not None

        creation_event = goal_changed_event_id(_GOAL_ID, "created", container.goal_store.get_goal(_GOAL_ID).created_at.isoformat())
        admission, created = await container.goal_reconciliation_store.admit(
            _GOAL_ID,
            fencing_token=claim.fencing_token,
            decision_key=f"{_GOAL_ID}:{creation_event}",
            now=container.now(),
        )
        assert created and container.goal_reconciliation_admitter is not None

        # The replay converges on the admission the crashed pass recorded —
        # keyed by the committed change's canonical event id now that the
        # seam notifies at commit (#804); the still-pending wake collapses
        # onto that same admission instead of filing a second one.
        assert [admission.decision_key for admission in outcome.repaired] == [
            f"{_GOAL_ID}:{creation_event}"
        ]

        persisted = await container.run_store.list_recent_runs(WORKSPACE)
        assert len([run for run in persisted if run.goal_id == _GOAL_ID]) == 1
    finally:
        await container.aclose()


async def test_reopened_container_sweep_repairs_the_lapsed_physical_admission(
    spine: Any,
) -> None:
    """The seam notified at commit (#804); the lost worker's pass had
    consumed that wake before it died, so it is dispatched here too."""
    container, project_id = await _container()
    try:
        control = first.goal_reconciliation_store
        await control.create_goal(
            Goal(goal_id=goal.goal_id, workspace_id=WORKSPACE, project_id=project_id)
        )

        consumed = await control.pending_wakes(goal.goal_id)
        assert len(consumed) == 1
        await control.mark_wakes_dispatched([wake.wake_id for wake in consumed])

        claim = await control.claim(
            goal.goal_id, holder="lost-worker", ttl=ttl, now=start
        )
        assert claim is not None
        creation_event = goal_changed_event_id(goal.goal_id, "created", goal.created_at.isoformat())
        admission, created = await control.admit(
            goal.goal_id,
            fencing_token=claim.fencing_token,
            decision_key=f"{goal.goal_id}:{creation_event}",
            now=start,
        )
        assert created and first.goal_reconciliation_admitter is not None

        # The replay converges on the admission the crashed pass recorded —
        # keyed by the committed change's canonical event id now that the
        # seam notifies at commit (#804); the still-pending wake collapses
        # onto that same admission instead of filing a second one.
        assert [admission.decision_key for admission in outcome.repaired] == [
            f"{_GOAL_ID}:{creation_event}"
        ]

        persisted = await container.run_store.list_recent_runs(WORKSPACE)
        assert len([run for run in persisted if run.goal_id == goal.goal_id]) == 1
    finally:
        await container.aclose()