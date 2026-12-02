"""Canonical Goal changes → reconciliation control plane + canonical Events (#804).

`maistro.goals` (#1572) is the Goal ontology authority; `maistro.goals.
reconciliation` (#806) is the durable control loop over Goal identity; the
decide-half (`production.py`, #805) answers what a reconciliation decision
means. What none of them owns — and what this module is — is the *activation
composition* the epic (#804) tracks: the seam that makes a committed
canonical Goal change, from any creator (chat intake #1823, the canonical
service seam, a future product path — "including Goals created outside
chat", #805), reach the three durable facts the persistent Workspace Agent
runs on:

1. **Enrollment** — a reconciliation control row for the Goal, so the bounded
   sweep can claim and decide it and a restart reconstructs from durable
   facts. The row is derived control metadata (`GoalReconciliationStore`),
   never a second Goal store: the canonical Goal stays the authority, and the
   control row's trailing fields (revision, owning agent) are posture
   bookkeeping the admitter deliberately re-reads from the canonical store.
2. **A durable wake** — recorded through the store's own deduplicated
   `record_wake`, keyed by the deterministic canonical event id, so a
   sleeping Goal is due again exactly once per committed change and replayed
   delivery collapses onto the wake it already produced. The reason/unblocks
   pair comes from `GOAL_WAKE_PATTERNS` — the declarative table is the one
   way a change joins the control loop; this bridge produces the first
   in-tree events for the `goal.changed` type that table maps.
3. **A canonical Event** — ``goal.changed``, persisted first through the
   canonical event plane (#61), the durable inspectable fact that the Goal's
   world changed. Event identity is deterministic per logical change (the
   `recovery-*` pattern), so an at-least-once producer — a caller retrying
   after a crash, a twin driver racing the same commit — collapses onto the
   envelope the store already holds.

Composition, not policy: the bridge decides nothing. It never settles,
admits, claims (beyond projecting the Goal authority's own terminal
decisions, below), executes, or broadens authorization — it wraps the raw
`GoalStore` *below* `ScopedGoalStore`, so every mutation still passes the
canonical Workspace authorization decision first (#1150), and reads stay
pure delegates. Canonical terminal transitions are projected into control
postures because they are the Goal authority's explicit, attributed
decisions, not Run-outcome inferences: ``cancelled``/``failed``/``superseded``
withdraw the control row (fencing admission across restarts, exactly
`cancel_goal`'s contract) and ``satisfied`` settles it — the
evidence-backed completion path `production.py` names the Goal authority
(#804) as owning. A Run outcome still has no path to any of this.

Failure semantics are persist-first and loud: every step runs after the
canonical commit and raises on failure, so a caller sees "the change did
not complete" and retries — the retry re-adopts the committed Goal (the
#1823 intake protocol is built for exactly this), and every downstream step
is idempotent (enrollment adopts, the wake dedupes by correlation, the
Event dedupes by event id). The residual crash window — canonical commit
reached, no post-commit step did — is the same class the canonical
publisher documents for its own compatibility delivery; it is repaired by
the caller's retry or the Goal's next committed change, never by a second
process-local queue.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from typing import Any, Protocol

from maistro.events.envelope import EventEnvelope
from maistro.goals.model import (
    Goal,
    GoalRevision,
    GoalRevisionDraft,
    GoalStatus,
    GoalTransitionRecord,
)
from maistro.goals.reconciliation.model import Goal as ControlGoal
from maistro.goals.reconciliation.model import GoalStatus as ControlGoalStatus
from maistro.goals.reconciliation.store import (
    GoalReconciliationError,
    GoalReconciliationStore,
)
from maistro.goals.reconciliation.wiring import GOAL_WAKE_PATTERNS
from maistro.goals.store import GoalStore

__all__ = [
    "GOAL_CHANGED_EVENT_TYPE",
    "CanonicalEventSink",
    "CanonicalGoalChangeBridge",
    "goal_changed_event_id",
]

#: The canonical event type a committed Goal change publishes. It is the one
#: entry of ``GOAL_WAKE_PATTERNS`` this bridge produces events for; the
#: declarative table (not this module) stays the only way a type joins the
#: control loop.
GOAL_CHANGED_EVENT_TYPE = "goal.changed"

#: Payload/`source` identity of the bridge's events, so inspection can name
#: the producer without importing this module.
GOAL_EVENT_SOURCE = "maistro.goals"


class CanonicalEventSink(Protocol):
    """Structural seam the composition root satisfies with the canonical
    publisher (#61): persist-first emission of one canonical envelope."""

    async def emit(self, event: EventEnvelope) -> Any: ...


def goal_changed_event_id(goal_id: str, change: str, stamp: str) -> str:
    """One stable canonical identity for one logical Goal change.

    Keyed the way recovery events are (`runs.recovery_events`): the logical
    fact, not the delivery attempt, so replay cannot allocate a second
    Workspace sequence or re-wake the loop for a change it already consumed.
    """
    identity = "\x1f".join((GOAL_CHANGED_EVENT_TYPE, goal_id, change, stamp))
    return f"goal-{sha256(identity.encode('utf-8')).hexdigest()}"


def _stamp(moment: datetime) -> str:
    """The store-stamped instant of one committed change, replay-stable."""
    return moment.isoformat()


class CanonicalGoalChangeBridge:
    """The activation wrapper over the canonical `GoalStore`.

    Wired by ``create_container`` below `ScopedGoalStore`, so the authorized
    seam — and therefore every product creator — flows through it. Hand-built
    Containers keep the raw store: without the bridge the control plane stays
    dormant and nothing decides (the same activation-by-composition contract
    `goal_reconciliation_policy` already has).

    The wrapped canonical authority is deliberately **not** re-exposed: the
    bridge is a composition seam, not a second authority, so reads and CAS
    writes delegate unchanged while every mutation carries its control-plane
    consequences. An accessor to the raw store would be an invitation to
    bypass the seam — a caller committing a Goal around the bridge enrolls
    nothing, wakes nothing and publishes no ``goal.changed`` Event, which is
    exactly the dormancy this module exists to end. Callers that need the
    authority hold it from the composition root (as `GoalRunAdmitter` does,
    on purpose); wiring is proven by the durable facts a committed change
    leaves behind, not by unwrapping the seam.
    """

    def __init__(
        self,
        goals: GoalStore,
        control: GoalReconciliationStore,
        events: CanonicalEventSink,
    ) -> None:
        self._goals = goals
        self._control = control
        self._events = events

    # -- composed mutations: canonical commit → enroll → wake → publish ----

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
    ) -> Goal:
        """Create the canonical Goal, then make it reconcilable and inspectable."""
        goal = await self._goals.create_goal(
            workspace_id=workspace_id,
            project_id=project_id,
            agent_id=agent_id,
            draft=draft,
            parent_goal_id=parent_goal_id,
            goal_id=goal_id,
            created_at=created_at,
        )
        event_id = goal_changed_event_id(goal.goal_id, "created", _stamp(goal.created_at))
        await self._enroll(goal)
        await self._wake(goal.goal_id, event_id)
        await self._publish(goal, "created", event_id)
        return goal

    async def append_revision(
        self,
        goal_id: str,
        draft: GoalRevisionDraft,
        *,
        expected_revision: int,
        created_at: datetime | None = None,
    ) -> Goal:
        """Append the revision, then wake the loop onto the new desired state.

        The wake is what makes a revision a *replan* rather than a silently
        missed change: the sleeping pursuit Goal becomes due again and the
        policy's replan branch keys its admission on this event's id, so one
        committed revision is exactly one new admission — while the Runs
        already admitted keep the revision they were bound to.
        """
        goal = await self._goals.append_revision(
            goal_id, draft, expected_revision=expected_revision, created_at=created_at
        )
        event_id = goal_changed_event_id(goal.goal_id, "revision", str(goal.current_revision))
        await self._enroll(goal)
        await self._wake(goal.goal_id, event_id)
        await self._publish(goal, "revision", event_id)
        return goal

    async def transition_goal(
        self,
        goal_id: str,
        to_status: str,
        *,
        expected_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> Goal:
        """Record the authority's terminal decision in the control plane.

        ``cancelled``/``failed``/``superseded`` withdraw the control row —
        admission stays fenced across restarts, the posture
        `GoalReconciliationStore.cancel_goal` exists for. ``satisfied``
        settles it: the Goal authority's evidence-backed completion statement,
        projected through the same unfenced shape because — exactly like a
        cancellation — it is an external authoritative fact, not a
        reconciler decision. The policy still never settles a Goal from a Run
        outcome; nothing here gives it a path to.
        """
        goal = await self._goals.transition_goal(
            goal_id, to_status, expected_revision=expected_revision, actor=actor, at=at
        )
        event_id = goal_changed_event_id(
            goal.goal_id, "transition", f"{to_status}:{_stamp(goal.updated_at)}"
        )
        row = await self._control.get_goal(goal.goal_id)
        if row is None:
            # A terminal decision for a Goal the control plane never
            # enrolled (created before this composition, or through a
            # hand-built Container). Enroll it first so the projection has a
            # row to land on and the terminal fact is inspectable.
            await self._enroll(goal)
            row = await self._control.get_goal(goal.goal_id)
        assert row is not None
        if row.status in ControlGoalStatus.terminal():
            return goal
        if to_status == GoalStatus.SATISFIED:
            await self._control.settle_goal(goal.goal_id)
        else:
            await self._control.cancel_goal(goal.goal_id, f"canonical goal {to_status} by {actor}")
        await self._publish(goal, "transition", event_id)
        return goal

    async def reassign_agent(
        self,
        goal_id: str,
        agent_id: str,
        *,
        expected_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> Goal:
        """Record the accountability change, then wake the loop.

        The control row's `owning_agent_id` deliberately trails: the admitter
        reads the accountable agent from the canonical Goal at fulfilment
        time, so a stale control row can never dispatch pursuit to the agent
        a revision has since replaced. The wake is what matters — the new
        owner's reconciliation pass runs on the next due sweep.
        """
        goal = await self._goals.reassign_agent(
            goal_id, agent_id, expected_revision=expected_revision, actor=actor, at=at
        )
        event_id = goal_changed_event_id(
            goal.goal_id, "reassign", f"{agent_id}:{_stamp(goal.updated_at)}"
        )
        await self._enroll(goal)
        await self._wake(goal.goal_id, event_id)
        await self._publish(goal, "reassign", event_id)
        return goal

    # -- pure delegates: reads (and the revision/transition history) --------

    async def list_goals(
        self, workspace_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[Goal]:
        return await self._goals.list_goals(workspace_id, limit=limit, offset=offset)

    async def get_goal(self, goal_id: str) -> Goal | None:
        return await self._goals.get_goal(goal_id)

    async def list_goal_revisions(self, goal_id: str) -> list[GoalRevision]:
        return await self._goals.list_goal_revisions(goal_id)

    async def list_goal_transitions(self, goal_id: str) -> list[GoalTransitionRecord]:
        return await self._goals.list_goal_transitions(goal_id)

    # -- internals -----------------------------------------------------------

    async def _enroll(self, goal: Goal) -> None:
        """Ensure the committed canonical Goal has its reconciliation control row."""
        existing = await self._control.get_goal(goal.goal_id)
        if existing is not None:
            return
        row = ControlGoal(
            goal_id=goal.goal_id,
            workspace_id=goal.workspace_id,
            project_id=goal.project_id,
            owning_agent_id=goal.agent_id,
            revision=goal.current_revision,
        )
        try:
            await self._control.create_goal(row)
        except GoalReconciliationError:
            # A twin writer (a follower in the #1823 takeover race, a second
            # process) enrolled the same committed Goal first. A row under
            # this canonical id is this Goal's control row by construction —
            # adopt it; a conflict without the row is a genuine store failure
            # and re-raises so the caller's retry repairs it.
            adopted = await self._control.get_goal(goal.goal_id)
            if adopted is None:
                raise

    async def _wake(self, goal_id: str, correlation_id: str) -> None:
        """Record the durable wake for one committed change, if it wakes.

        ``None`` back means the wake fact already exists — a replayed change
        (at-least-once producer) — which is the dedupe doing its job.
        """
        reason, unblocks = GOAL_WAKE_PATTERNS[GOAL_CHANGED_EVENT_TYPE]
        await self._control.record_wake(
            goal_id,
            reason=reason,
            correlation_id=correlation_id,
            unblocks=unblocks,
        )

    async def _publish(self, goal: Goal, change: str, event_id: str) -> None:
        """Persist the canonical `goal.changed` fact for one committed change."""
        await self._events.emit(
            EventEnvelope(
                type=GOAL_CHANGED_EVENT_TYPE,
                event_id=event_id,
                workspace_id=goal.workspace_id,
                project_id=goal.project_id,
                correlation_id=goal.goal_id,
                source=GOAL_EVENT_SOURCE,
                provenance={"legacy_event_category": "system"},
                payload={
                    "goal_id": goal.goal_id,
                    "workspace_id": goal.workspace_id,
                    "project_id": goal.project_id,
                    "agent_id": goal.agent_id,
                    "revision": goal.current_revision,
                    "status": goal.status,
                    "change": change,
                    "parent_goal_id": goal.parent_goal_id,
                },
            )
        )
