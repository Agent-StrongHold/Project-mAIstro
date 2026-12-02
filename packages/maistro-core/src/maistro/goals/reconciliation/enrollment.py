"""Production enrollment of canonical Goals into the reconciliation control plane (#805).

The reconciliation loop can only decide Goals that have a durable control row
(``maistro.goals.reconciliation.store``): ``due_goals``/``non_terminal_goals``
enumerate that plane, and a wake for an unknown Goal is refused loudly. Before
this module the only writers of control rows were tests — a Goal committed
through the #1823 interview boundary or through the canonical service never
entered the reconciliation decision path, so the persistent Workspace Agent
could not enumerate or decide it. This is the one production writer, composed
once by ``create_container`` so *every* creation route lands the same control
row and therefore the same reconciliation decision path:

- :func:`enroll_goal` mirrors one committed canonical Goal into the control
  store. Idempotent by adoption: an existing control row is never rewritten —
  its posture (sleep state, wakes, claims, admissions) is control-plane truth
  an enrollment must not clobber — and an enrollment that loses the create
  race against a concurrent twin adopts the winner's row.

- :class:`EnrollingGoalStore` is a transparent :class:`~maistro.goals.store.GoalStore`
  over the canonical store that enrolls after every successful ``create_goal``.
  Authorization is unchanged: the wrapper adds no principal and grants no
  capability — :class:`~maistro.goals.authorization.ScopedGoalStore` and the
  Workspace authorizer still decide who may create, and the control row
  carries the canonical Goal's own Workspace/Project/Agent lineage, never a
  caller-supplied identity.

The known crash window — canonical commit durable, enrollment write lost —
is a durable failover/discovery mechanic #806 owns; :func:`enroll_goal` is
idempotent, so any later repair converges on the same row instead of a
second one.
"""

from __future__ import annotations

from datetime import datetime

from maistro.goals.model import (
    TERMINAL_GOAL_STATUSES,
    GoalRevision,
    GoalRevisionDraft,
    GoalStatus,
    GoalTransitionRecord,
)
from maistro.goals.model import Goal as CanonicalGoal
from maistro.goals.reconciliation.model import Goal
from maistro.goals.reconciliation.model import GoalStatus as ControlGoalStatus
from maistro.goals.reconciliation.store import GoalReconciliationError, GoalReconciliationStore
from maistro.goals.store import GoalStore

__all__ = ["EnrollingGoalStore", "enroll_goal"]


async def enroll_goal(reconciliation: GoalReconciliationStore, goal: CanonicalGoal) -> Goal:
    """Mirror one committed canonical Goal into the reconciliation control plane.

    Returns the control row, creating it when absent. Adoption, not
    overwrite: a row that already exists — created by an earlier enrollment,
    a twin process, or a repair — is returned untouched, so posture the
    control plane has already derived (sleeps, wakes, claims, admissions,
    cancellations) survives every replay.
    """
    existing = await reconciliation.get_goal(goal.goal_id)
    if existing is not None:
        return await _fence_adopted(existing, goal, reconciliation)
    row = Goal(
        goal_id=goal.goal_id,
        workspace_id=goal.workspace_id,
        project_id=goal.project_id,
        owning_agent_id=goal.agent_id,
        revision=goal.current_revision,
        status=_control_status(goal),
    )
    try:
        return await reconciliation.create_goal(row)
    except GoalReconciliationError:
        # Lost the create race against a concurrent enrollment of the same
        # Goal (the duplicate-refusal both backends raise). Adopt the winner's
        # row; if the re-read also misses, the refusal was about something
        # else — surface it rather than swallow it.
        existing = await reconciliation.get_goal(goal.goal_id)
        if existing is None:
            raise
        return await _fence_adopted(existing, goal, reconciliation)


def _control_status(goal: CanonicalGoal) -> ControlGoalStatus:
    """Posture a fresh control row must start in so it never outlives its
    canonical Goal: a terminal canonical Goal enrols terminal, fencing the
    reconciler even when the row is written after the fact."""
    if goal.status == GoalStatus.SATISFIED:
        return ControlGoalStatus.SETTLED
    if goal.status in TERMINAL_GOAL_STATUSES:
        return ControlGoalStatus.WITHDRAWN
    return ControlGoalStatus.READY


async def _fence_adopted(
    existing: Goal, goal: CanonicalGoal, reconciliation: GoalReconciliationStore
) -> Goal:
    """Fence an adopted row when the canonical Goal it mirrors is terminal.

    Adoption still never rewrites derived posture, but a non-terminal row
    over a terminal canonical Goal is exactly the crash window that lets the
    reconciler admit work for a Goal that can no longer be pursued, so the
    canonical fact wins and the row is withdrawn loudly.
    """
    if goal.status in TERMINAL_GOAL_STATUSES and existing.status not in ControlGoalStatus.terminal():
        return await reconciliation.cancel_goal(
            goal.goal_id, reason=f"canonical goal {goal.status}"
        )
    return existing


class EnrollingGoalStore:
    """A transparent :class:`~maistro.goals.store.GoalStore` that enrolls
    every canonical Goal it commits into the reconciliation control plane.

    Composition, not inheritance: this is the store ``create_container`` wires
    as ``goal_store``, so the #1823 interview boundary (through
    ``ScopedGoalStore``), the canonical service, and any direct writer all
    cross the same enrollment seam without knowing it exists.
    """

    def __init__(self, goals: GoalStore, reconciliation: GoalReconciliationStore) -> None:
        self._goals = goals
        self._reconciliation = reconciliation

    @property
    def canonical_store(self) -> GoalStore:
        """The wrapped canonical store — the ontology owner underneath the
        enrollment seam. Composition tests assert the deployment's durable
        backend sits here, behind the wrapper."""
        return self._goals

    async def create_goal(
        self,
        *,
        workspace_id: str,
        project_id: str,
        agent_id: str,
        draft: GoalRevisionDraft,
        parent_goal_id: str | None = None,
        goal_id: str | None = None,
        created_at: datetime | None = None,
    ) -> CanonicalGoal:
        goal = await self._goals.create_goal(
            workspace_id=workspace_id,
            project_id=project_id,
            agent_id=agent_id,
            draft=draft,
            parent_goal_id=parent_goal_id,
            goal_id=goal_id,
            created_at=created_at,
        )
        await enroll_goal(self._reconciliation, goal)
        return goal

    async def list_goals(
        self, workspace_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[CanonicalGoal]:
        return await self._goals.list_goals(workspace_id, limit=limit, offset=offset)

    async def get_goal(self, goal_id: str) -> CanonicalGoal | None:
        return await self._goals.get_goal(goal_id)

    async def append_revision(
        self,
        goal_id: str,
        draft: GoalRevisionDraft,
        *,
        expected_revision: int,
        created_at: datetime | None = None,
    ) -> CanonicalGoal:
        return await self._goals.append_revision(
            goal_id, draft, expected_revision=expected_revision, created_at=created_at
        )

    async def transition_goal(
        self,
        goal_id: str,
        to_status: str,
        *,
        expected_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> CanonicalGoal:
        goal = await self._goals.transition_goal(
            goal_id, to_status, expected_revision=expected_revision, actor=actor, at=at
        )
        # A terminal canonical Goal must fence the reconciliation plane in the
        # same commit sequence, or the next sweep decides a stale READY row
        # and admits a pursuit Run for work that can no longer happen.
        if goal.status in TERMINAL_GOAL_STATUSES:
            row = await self._reconciliation.get_goal(goal.goal_id)
            if row is not None and row.status not in ControlGoalStatus.terminal():
                await self._reconciliation.cancel_goal(
                    goal.goal_id, reason=f"canonical goal {goal.status}"
                )
        return goal

    async def reassign_agent(
        self,
        goal_id: str,
        agent_id: str,
        *,
        expected_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> CanonicalGoal:
        return await self._goals.reassign_agent(
            goal_id, agent_id, expected_revision=expected_revision, actor=actor, at=at
        )

    async def list_goal_revisions(self, goal_id: str) -> list[GoalRevision]:
        return await self._goals.list_goal_revisions(goal_id)

    async def list_goal_transitions(self, goal_id: str) -> list[GoalTransitionRecord]:
        return await self._goals.list_goal_transitions(goal_id)
