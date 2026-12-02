import pytest

from maistro.container import create_container
from maistro.goals import GoalRevisionDraft
from maistro.goals.pg_store import PgGoalStore
from maistro.goals.reconciliation import (
    DISCOVERY_CORRELATION,
    GOAL_RECONCILIATION_AGENT,
    WakeFact,
    WakeReason,
)
from maistro.goals.reconciliation.enrollment import EnrollingGoalStore
from maistro.goals.reconciliation.model import Goal, GoalStatus as ControlGoalStatus
from maistro.goals.reconciliation.store import (
    GoalReconciliationError,
)
from maistro.goals.store import InMemoryGoalStore as CanonicalInMemoryGoalStore
from maistro.runs.consumption import CONSUMABLE_SOURCES
from maistro.runs.goal_context import goal_context_of
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, GOAL_RECONCILIATION_SOURCE
from maistro.runs.store import InMemoryRunStore
from maistro.types.config import AgentConfig
from maistro.workspaces.store import InMemoryWorkspaceStore


WORKSPACE = "ws-events"
PROJECT = "prj-events"
AGENT = "goal-agent"


async def _container(database_url: str = "sqlite://") -> tuple[Container, str]:
    kwargs: dict[str, Any] = {"router_api_key": "test-key", "workspace_id": WORKSPACE}
    if database_url is not None:
        kwargs["database_url"] = database_url
    container = await create_container(AgentConfig(**kwargs))  # type: ignore[arg-type]
    try:
        # #805 enrollment composes the wrapper over the store the backend
        # selected; the durable PostgreSQL store sits underneath it.
        assert isinstance(container.goal_store, EnrollingGoalStore)
        assert isinstance(container.goal_store.canonical_store, PgGoalStore)
        # Since the #804 activation round the Container serves the canonical
        # Goal store wrapped in the discovery bridge, which deliberately does
        # not re-expose the store it wraps (an accessor would be a way to
        # commit around the seam). The selection contract this test exists for
        # is therefore proven the way a deployment would notice it: the Goal
        # committed through the Container is readable from PostgreSQL itself,
        # through a store built directly on the pool — never in memory, never
        # on the SQLite tier.
        from maistro.goals.reconciliation import CanonicalGoalChangeBridge
        assert isinstance(container.goal_store, CanonicalGoalChangeBridge)
        goal = await container.goal_store.create_goal(
            workspace_id="ws-events",
            project_id="prj-events",
        )
        read = await container.goal_store.get_goal(goal.goal_id)
        assert read is not None and read.current_revision == 1

        # The bridge's authority is the pool's durable store: a second reader
        # on the same pool sees the committed Goal and its first revision.
        pooled = PgGoalStore(pg_pool)
        assert await pooled.get_goal(goal.goal_id) == read
        revisions = await pooled.list_goal_revisions(goal.goal_id)
        assert [r.revision for r in revisions] == [1]

        # Since the #804 activation round the Container serves the canonical
        # Goal store wrapped in the discovery bridge, which deliberately does
        # not re-expose the store it wraps (an accessor would be a way to
        # commit around the seam). The selection contract this test exists for
        # is therefore proven the way a deployment would notice it: the Goal
        # committed through the Container is readable from PostgreSQL itself,
        # through a store built directly on the pool — never in memory, never
        # on the SQLite tier.
        goal = await container.goal_store.create_goal(
            workspace_id="ws-events",
            project_id="prj-events",
        )
        read = await container.goal_store.get_goal(goal.goal_id)
        assert read is not None and read.current_revision == 1

        # The bridge's authority is the pool's durable store: a second reader
        # on the same pool sees the committed Goal and its first revision.
        pooled = PgGoalStore(pg_pool)
        assert await pooled.get_goal(goal.goal_id) == read
        revisions = await pooled.list_goal_revisions(goal.goal_id)
        assert [r.revision for r in revisions] == [1]

        return container, PROJECT
    finally:
        await container.aclose()


class TestTheOtherTwoBackendsAreUnchanged:
    """#2509, end to end on real PostgreSQL."""

    async def test_the_composed_container_reconciles_a_goal_into_a_canonical_run(self) -> None:
        container, project_id = await _container()
        try:
            # Committed through the activated seam (#804): the commit itself
            # enrolls the control row and records the durable wake — no test
            # writes control-plane facts.
            goal = await container.goal_store.create_goal(
                workspace_id=WORKSPACE,
                project_id=project_id,
                agent_id=AGENT,
                draft=GoalRevisionDraft(desired_state="Publish the milestone release notes", author=AGENT),
                goal_id="g-scenario",
            )
            assert await container.goal_reconciliation_store.get_goal("g-scenario") is not None

            reconciler = GoalReconciler(
                container.goal_reconciliation_store,
                container.goal_reconciliation_policy,
                holder="test-holder",
                admitter=container.goal_reconciliation_admitter,
            )
            outcomes = await reconciler.sweep()
            decided = [outcome for outcome in outcomes if outcome.decided]
            assert len(decided) == 1 and decided[0].goal_id == "g-scenario"
            assert decided[0].admissions, "the enrolled Goal admitted its pursuit work"
        finally:
            await container.aclose()