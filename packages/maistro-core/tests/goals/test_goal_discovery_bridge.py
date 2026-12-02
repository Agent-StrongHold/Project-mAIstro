"""The #804 activation seam: canonical Goal commits reach the control loop.

`CanonicalGoalChangeBridge` (``discovery.py``) is the composition that makes
the epic's first acceptance criterion reachable in production: a canonical
Goal committed through *any* creator — no chat session, no test-only control
row — is enrolled into the reconciliation control plane, woken through the
declarative `GOAL_WAKE_PATTERNS` table, and published as a canonical
``goal.changed`` Event. These tests pin the seam against both control-store
twins and the real persist-first publisher, so the durable facts a restart
reconstructs from are exactly the facts the bridge wrote.

Terminal transitions are projections of the Goal authority's own explicit
decisions (never Run-outcome inferences): cancel/failed/superseded withdraw
the control row, satisfied settles it — the completion path
``production.py`` names the Goal authority (#804) as owning.
"""

from __future__ import annotations

from typing import Any

import pytest

from maistro.events.envelope import InMemoryEventStore
from maistro.events.publisher import CanonicalEventPublisher
from maistro.goals.model import (
    GoalRevisionDraft,
    GoalStatus,
    GoalTransitionError,
)
from maistro.goals.reconciliation import (
    GOAL_CHANGED_EVENT_TYPE,
    GOAL_WAKE_PATTERNS,
    CanonicalGoalChangeBridge,
    InMemoryGoalStore,
    SqliteGoalStore,
    WakeReason,
    goal_changed_event_id,
    wake_reason_for_event,
)
from maistro.goals.reconciliation import (
    Goal as ControlGoal,
)
from maistro.goals.reconciliation import (
    GoalStatus as ControlStatus,
)
from maistro.goals.reconciliation.store import GoalReconciliationError
from maistro.goals.store import InMemoryGoalStore as CanonicalGoalStore


def draft(desired_state: str = "Ship the milestone release notes") -> GoalRevisionDraft:
    return GoalRevisionDraft(desired_state=desired_state, author="goal-agent")


@pytest.fixture(params=["memory", "sqlite"])
async def control(request: Any):
    """Both control-store twins must carry the same activation semantics."""
    if request.param == "memory":
        yield InMemoryGoalStore()
        return
    import aiosqlite

    conn = await aiosqlite.connect(":memory:")
    try:
        sqlite_store = SqliteGoalStore(conn)
        await sqlite_store.ensure_schema()
        yield sqlite_store
    finally:
        await conn.close()


@pytest.fixture
def goals() -> CanonicalGoalStore:
    return CanonicalGoalStore()


@pytest.fixture
def events() -> tuple[CanonicalEventPublisher, InMemoryEventStore]:
    """The real persist-first publisher over its in-memory EventStore."""
    store = InMemoryEventStore()
    return CanonicalEventPublisher(store), store


@pytest.fixture
def bridge(
    goals: CanonicalGoalStore,
    control: Any,
    events: tuple[CanonicalEventPublisher, InMemoryEventStore],
) -> CanonicalGoalChangeBridge:
    publisher, _ = events
    return CanonicalGoalChangeBridge(goals, control, publisher)


# ---------------------------------------------------------------------------
# AC — a committed canonical Goal is enrolled, woken, and published
# ---------------------------------------------------------------------------


class TestCommittedChangeReachesTheControlPlane:
    async def test_create_enrolls_wakes_and_publishes(
        self,
        bridge: CanonicalGoalChangeBridge,
        control: Any,
        events: Any,
        goals: CanonicalGoalStore,
    ) -> None:
        _publisher, store = events
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )

        # Enrollment: the derived control row the sweep claims and a restart
        # reconstructs from — never a second Goal authority.
        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.workspace_id == "ws-1"
        assert row.project_id == "pj-1"
        assert row.owning_agent_id == "agent-1"
        assert row.status is ControlStatus.READY

        # Wake: recorded through the declarative table, keyed by the event id.
        reason, unblocks = GOAL_WAKE_PATTERNS[GOAL_CHANGED_EVENT_TYPE]
        wakes = await control.pending_wakes(goal.goal_id)
        assert len(wakes) == 1
        assert wakes[0].reason is reason
        assert wakes[0].unblocks is unblocks
        expected_id = goal_changed_event_id(goal.goal_id, "created", goal.created_at.isoformat())
        assert wakes[0].correlation_id == expected_id

        # The enrolled Goal is due now: the persistent Agent's sweep finds it
        # without any chat session having existed.
        due = await control.due_goals(wakes[0].created_at, limit=10)
        assert [g.goal_id for g in due] == [goal.goal_id]

        # Event: the canonical fact, persisted first, deterministically identified.
        envelope = await store.get(expected_id)
        assert envelope is not None
        assert envelope.type == GOAL_CHANGED_EVENT_TYPE
        assert envelope.workspace_id == "ws-1"
        assert envelope.correlation_id == goal.goal_id
        assert envelope.payload["goal_id"] == goal.goal_id
        assert envelope.payload["change"] == "created"
        assert envelope.payload["revision"] == 1

        # The canonical authority is unchanged by enrollment.
        canonical = await goals.get_goal(goal.goal_id)
        assert canonical is not None
        assert canonical.current_revision == 1

    async def test_wake_reason_comes_from_the_declarative_table(
        self, bridge: CanonicalGoalChangeBridge
    ) -> None:
        """The bridge produces the first in-tree events for the one type the
        #806 table maps for Goals — it must not invent a second vocabulary."""
        assert GOAL_CHANGED_EVENT_TYPE in GOAL_WAKE_PATTERNS
        assert wake_reason_for_event(GOAL_CHANGED_EVENT_TYPE) is WakeReason.GOAL_REVISION

    async def test_replayed_delivery_collapses_onto_the_same_facts(
        self, bridge: CanonicalGoalChangeBridge, control: Any, events: Any
    ) -> None:
        """At-least-once producers (a caller retrying a committed change, a
        twin driver) converge: deterministic event identity means the
        publisher's idempotent append and the wake's correlation dedupe see
        the same fact twice, not two facts."""
        from dataclasses import replace

        publisher, store = events
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        event_id = goal_changed_event_id(goal.goal_id, "created", goal.created_at.isoformat())
        envelope = await store.get(event_id)
        assert envelope is not None

        # A twin producer rebuilds the same logical fact (fresh envelope,
        # same deterministic identity) and re-emits it.
        result = await publisher.emit(replace(envelope, sequence=None))
        assert result.event_id == event_id
        # Still exactly one wake and one stored event for this change.
        assert len(await control.pending_wakes(goal.goal_id)) == 1
        assert await store.get(event_id) is envelope

    async def test_reads_delegate_to_the_authority(
        self, bridge: CanonicalGoalChangeBridge, goals: CanonicalGoalStore
    ) -> None:
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        assert await bridge.get_goal(goal.goal_id) == goal
        assert await bridge.list_goals("ws-1") == [goal]
        assert len(await bridge.list_goal_revisions(goal.goal_id)) == 1
        assert await bridge.list_goal_transitions(goal.goal_id) == []

    async def test_a_failed_post_commit_step_is_loud_and_the_commit_stands(
        self, goals: CanonicalGoalStore, control: Any
    ) -> None:
        """Persist-first failure semantics: an event-plane outage after the
        canonical commit raises to the caller, yet the committed Goal and its
        enrollment survive — the caller's retry re-adopts the same Goal and
        every idempotent downstream step converges (the #1823 protocol shape)."""

        class BrokenSink:
            async def emit(self, event: Any) -> Any:
                raise RuntimeError("event plane down")

        broken_bridge = CanonicalGoalChangeBridge(goals, control, BrokenSink())
        with pytest.raises(RuntimeError, match="event plane down"):
            await broken_bridge.create_goal(
                workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
            )

        committed = await goals.list_goals("ws-1")
        assert len(committed) == 1
        assert await control.get_goal(committed[0].goal_id) is not None
        assert len(await control.pending_wakes(committed[0].goal_id)) == 1

        # The retry runs the #1823 intake shape — get-then-create — so it
        # re-adopts the committed Goal instead of duplicating it, and no
        # second wake or Goal appears.
        recovered_store = InMemoryEventStore()
        working_bridge = CanonicalGoalChangeBridge(
            goals, control, CanonicalEventPublisher(recovered_store)
        )
        adopted = await working_bridge.get_goal(committed[0].goal_id)
        assert adopted is not None and adopted.goal_id == committed[0].goal_id
        assert len(await goals.list_goals("ws-1")) == 1
        assert len(await control.pending_wakes(adopted.goal_id)) == 1

        # The next committed change converges the missing evidence: its own
        # event is published, and the loop woke exactly once for it.
        revised = await working_bridge.append_revision(
            adopted.goal_id, draft("Updated desired state"), expected_revision=1
        )
        revision_event = goal_changed_event_id(
            revised.goal_id, "revision", str(revised.current_revision)
        )
        assert await recovered_store.get(revision_event) is not None


# ---------------------------------------------------------------------------
# AC — a committed revision wakes the loop onto the new desired state
# ---------------------------------------------------------------------------


class TestRevisionIsAReplanWake:
    async def test_revision_adds_exactly_one_new_wake_and_event(
        self, bridge: CanonicalGoalChangeBridge, control: Any, events: Any
    ) -> None:
        _, store = events
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        updated = await bridge.append_revision(
            goal.goal_id, draft("Ship it faster"), expected_revision=1
        )

        wakes = await control.pending_wakes(goal.goal_id)
        assert len(wakes) == 2
        revision_event = goal_changed_event_id(
            goal.goal_id, "revision", str(updated.current_revision)
        )
        assert wakes[-1].correlation_id == revision_event
        assert wakes[-1].unblocks is True

        envelope = await store.get(revision_event)
        assert envelope is not None
        assert envelope.payload["change"] == "revision"
        assert envelope.payload["revision"] == 2

        # The control row's revision is trailing posture bookkeeping by
        # design: the admitter re-reads the canonical authority, so a stale
        # control row can never bind a Run to an old desired state.
        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.revision == 1

    async def test_enrollment_adopts_a_twins_row(
        self, goals: CanonicalGoalStore, control: Any, events: Any
    ) -> None:
        """Two writers enrolling the same committed Goal converge on one
        control row: the loser adopts, nothing is clobbered."""
        publisher, _ = events
        # The canonical Goal exists (a pre-activation commit), and another
        # process already enrolled its control row.
        canonical = await goals.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        twin_row = ControlGoal(
            goal_id=canonical.goal_id,
            workspace_id="ws-1",
            project_id="pj-1",
            owning_agent_id="agent-1",
        )
        await control.create_goal(twin_row)

        bridge = CanonicalGoalChangeBridge(goals, control, publisher)
        updated = await bridge.append_revision(
            canonical.goal_id, draft("Ship it faster"), expected_revision=1
        )
        assert updated.current_revision == 2
        row = await control.get_goal(canonical.goal_id)
        assert row is not None
        assert row.goal_id == twin_row.goal_id
        # The revision's wake landed on the adopted row.
        revision_event = goal_changed_event_id(
            canonical.goal_id, "revision", str(updated.current_revision)
        )
        assert any(
            w.correlation_id == revision_event
            for w in await control.pending_wakes(canonical.goal_id)
        )


# ---------------------------------------------------------------------------
# AC — the authority's terminal decisions fence the control plane
# ---------------------------------------------------------------------------


class TestTerminalProjection:
    async def test_cancel_withdraws_and_fences_admission(
        self, bridge: CanonicalGoalChangeBridge, control: Any, events: Any
    ) -> None:
        _, store = events
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        moved = await bridge.transition_goal(
            goal.goal_id, GoalStatus.CANCELLED, expected_revision=1, actor="owner"
        )
        assert moved.status == GoalStatus.CANCELLED

        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.status is ControlStatus.WITHDRAWN
        assert "cancelled" in (row.cancelled_reason or "")
        # Fenced: the reconciler can no longer claim the withdrawn Goal.
        assert await control.claim(goal.goal_id, holder="any") is None
        # The terminal fact is inspectable as a canonical Event.
        transition_event = goal_changed_event_id(
            goal.goal_id, "transition", f"{GoalStatus.CANCELLED}:{moved.updated_at.isoformat()}"
        )
        envelope = await store.get(transition_event)
        assert envelope is not None
        assert envelope.payload["change"] == "transition"
        assert envelope.payload["status"] == GoalStatus.CANCELLED

    async def test_satisfied_settles_without_a_reconciler_decision(
        self, bridge: CanonicalGoalChangeBridge, control: Any
    ) -> None:
        """``satisfied`` is the Goal authority's evidence-backed completion
        statement: the bridge projects it, the policy still never settles."""
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        await bridge.transition_goal(
            goal.goal_id, GoalStatus.SATISFIED, expected_revision=1, actor="owner"
        )
        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.status is ControlStatus.SETTLED
        assert await control.claim(goal.goal_id, holder="any") is None
        # No wake was recorded for a terminal projection: there is nothing
        # left to decide.
        assert len(await control.pending_wakes(goal.goal_id)) == 1

    async def test_terminal_projection_enrolls_a_pre_activation_goal(
        self, goals: CanonicalGoalStore, control: Any, events: Any
    ) -> None:
        """A Goal committed before this composition still lands its terminal
        decision: the projection enrolls, then withdraws."""
        publisher, _ = events
        canonical = await goals.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        bridge = CanonicalGoalChangeBridge(goals, control, publisher)
        moved = await bridge.transition_goal(
            canonical.goal_id, GoalStatus.FAILED, expected_revision=1, actor="owner"
        )
        assert moved.status == GoalStatus.FAILED
        row = await control.get_goal(canonical.goal_id)
        assert row is not None
        assert row.status is ControlStatus.WITHDRAWN

    async def test_a_terminal_control_row_is_never_re_projected(
        self, bridge: CanonicalGoalChangeBridge, control: Any, events: Any
    ) -> None:
        """An already-terminal control row absorbs a later canonical decision.

        The loop (or an operator fence) can withdraw a control row while the
        canonical Goal is still active. When the Goal authority then records
        its own terminal decision the commit stands — the bridge is no
        authority over Goals — but the projection is a no-op: the row keeps
        the posture it already holds and no second ``goal.changed``
        transition Event is minted for a change the loop already consumed.
        That is the replay-idempotence the store contract names, and it is
        what makes an at-least-once caller safe here.
        """
        _, store = events
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        await control.cancel_goal(goal.goal_id, "stale fence withdrew the row")

        moved = await bridge.transition_goal(
            goal.goal_id, GoalStatus.SATISFIED, expected_revision=1, actor="owner"
        )
        assert moved.status == GoalStatus.SATISFIED

        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.status is ControlStatus.WITHDRAWN
        transition_event = goal_changed_event_id(
            goal.goal_id, "transition", f"{GoalStatus.SATISFIED}:{moved.updated_at.isoformat()}"
        )
        assert await store.get(transition_event) is None

    async def test_illegal_transition_never_touches_the_control_plane(
        self, bridge: CanonicalGoalChangeBridge, control: Any
    ) -> None:
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        with pytest.raises(GoalTransitionError):
            # Terminal states are final: the canonical store refuses, and the
            # bridge adds nothing — no enrollment change, no wake, no event.
            await bridge.transition_goal(
                goal.goal_id, GoalStatus.ACTIVE, expected_revision=1, actor="owner"
            )
        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.status is ControlStatus.READY


# ---------------------------------------------------------------------------
# AC — reassignment wakes the loop; ownership trails to the authority
# ---------------------------------------------------------------------------


class TestReassignment:
    async def test_reassign_wakes_and_leaves_ownership_to_the_authority(
        self, bridge: CanonicalGoalChangeBridge, control: Any, events: Any
    ) -> None:
        _, store = events
        goal = await bridge.create_goal(
            workspace_id="ws-1", project_id="pj-1", agent_id="agent-1", draft=draft()
        )
        moved = await bridge.reassign_agent(
            goal.goal_id, "agent-2", expected_revision=1, actor="owner"
        )
        assert moved.agent_id == "agent-2"

        wakes = await control.pending_wakes(goal.goal_id)
        assert len(wakes) == 2
        reassign_event = goal_changed_event_id(
            goal.goal_id, "reassign", f"agent-2:{moved.updated_at.isoformat()}"
        )
        assert wakes[-1].correlation_id == reassign_event
        envelope = await store.get(reassign_event)
        assert envelope is not None
        assert envelope.payload["change"] == "reassign"
        assert envelope.payload["agent_id"] == "agent-2"

        # Control ownership deliberately trails: the admitter reads the
        # canonical agent at fulfilment time, so a stale row can never
        # dispatch pursuit to the agent a revision has since replaced.
        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.owning_agent_id == "agent-1"


# ---------------------------------------------------------------------------
# AC — the control store carries the authority-driven settle
# ---------------------------------------------------------------------------


class TestSettleGoalStoreContract:
    """`settle_goal` is the unfenced twin of `cancel_goal` (#804): an external
    authoritative completion, not a reconciler decision."""

    async def test_settle_marks_settled_and_drops_the_claim(self, control: Any) -> None:
        await control.create_goal(
            ControlGoal(goal_id="g-1", workspace_id="ws-1", project_id="pj-1")
        )
        claim = await control.claim("g-1", holder="reconciler")
        assert claim is not None
        settled = await control.settle_goal("g-1")
        assert settled.status is ControlStatus.SETTLED
        assert await control.claim("g-1", holder="reconciler") is None

    async def test_settle_is_idempotent_on_terminal_rows(self, control: Any) -> None:
        await control.create_goal(
            ControlGoal(goal_id="g-1", workspace_id="ws-1", project_id="pj-1")
        )
        first = await control.settle_goal("g-1")
        second = await control.settle_goal("g-1")
        assert first.status is ControlStatus.SETTLED
        assert second.status is ControlStatus.SETTLED

    async def test_settle_refuses_unknown_goals(self, control: Any) -> None:
        with pytest.raises(GoalReconciliationError):
            await control.settle_goal("nope")

    async def test_cancel_then_settle_stays_withdrawn(self, control: Any) -> None:
        """Canonical finality means a cancelled Goal cannot be resurrected as
        satisfied; the store projection keeps terminal rows terminal."""
        await control.create_goal(
            ControlGoal(goal_id="g-1", workspace_id="ws-1", project_id="pj-1")
        )
        await control.cancel_goal("g-1", "done differently")
        row = await control.settle_goal("g-1")
        assert row.status is ControlStatus.WITHDRAWN


# ---------------------------------------------------------------------------
# AC — enrollment survives the twin-writer race the seam is built for
# ---------------------------------------------------------------------------


class _ConflictingControlStore:
    """A control twin whose enrollment loses a twin-writer race.

    ``create_goal`` raises the conflict the store contract names. With
    ``row_landed`` the racing writer's row is there to adopt; without it the
    conflict is a genuine store failure the bridge must not swallow. Every
    other member delegates unchanged, so the seam around the conflict is the
    real one rather than a fake.
    """

    def __init__(self, inner: Any, *, row_landed: bool) -> None:
        self._inner = inner
        self._row_landed = row_landed
        self.conflicts = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def create_goal(self, goal: ControlGoal) -> ControlGoal:
        self.conflicts += 1
        if self._row_landed:
            await self._inner.create_goal(goal)
        raise GoalReconciliationError(f"goal {goal.goal_id!r} is already enrolled")


class TestEnrollmentSurvivesATwinWriterRace:
    """`_enroll` adopts the row a racing writer landed instead of failing a
    change the canonical store already committed — and refuses to swallow a
    conflict that left no row to adopt."""

    async def test_a_conflicting_enrollment_adopts_the_row_and_completes(
        self, goals: CanonicalGoalStore, control: Any, events: Any
    ) -> None:
        publisher, store = events
        racing = _ConflictingControlStore(control, row_landed=True)
        bridge = CanonicalGoalChangeBridge(goals, racing, publisher)

        goal = await bridge.create_goal(
            workspace_id="ws-1",
            project_id="pj-1",
            agent_id="agent-1",
            draft=draft(),
            goal_id="g-race",
        )
        assert racing.conflicts == 1

        row = await control.get_goal(goal.goal_id)
        assert row is not None
        assert row.owning_agent_id == "agent-1"
        # The rest of the seam still ran: the wake and the canonical Event are
        # the durable facts a restart reconstructs from, so an adopted
        # enrollment must not cost the Goal its discovery.
        wakes = await control.pending_wakes(goal.goal_id)
        assert [wake.correlation_id for wake in wakes] == [
            goal_changed_event_id(goal.goal_id, "created", goal.created_at.isoformat())
        ]
        assert await store.get(wakes[0].correlation_id) is not None

    async def test_a_conflict_with_no_row_is_loud_and_leaves_the_commit(
        self, goals: CanonicalGoalStore, control: Any, events: Any
    ) -> None:
        publisher, _ = events
        racing = _ConflictingControlStore(control, row_landed=False)
        bridge = CanonicalGoalChangeBridge(goals, racing, publisher)

        # Matched on the conflict itself: a swallowed adoption surfaces later
        # as an "unknown Goal" failure from the wake write, which would let a
        # bridge that hides the real store failure still look loud.
        with pytest.raises(GoalReconciliationError, match="already enrolled"):
            await bridge.create_goal(
                workspace_id="ws-1",
                project_id="pj-1",
                agent_id="agent-1",
                draft=draft(),
                goal_id="g-lost",
            )
        # Persist-first and loud: the canonical commit stands — the caller's
        # retry re-adopts it — and no half-written control state survives.
        assert await goals.get_goal("g-lost") is not None
        assert await control.get_goal("g-lost") is None
