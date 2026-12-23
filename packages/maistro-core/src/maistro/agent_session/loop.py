"""The persistent agent's conversation loop (slice 2, #3221 / epic #3220).

``docs/architecture/persistent-agent.md`` §1 draws the loop as
``conversation → interpret → goals/tasks → runs → monitor → decide``. This
module is the skeleton of that loop's two user-facing duties:

- **handle_turn** — one conversation turn in, desired changes out, applied
  *as the user*: goals created/revised/retired, todo tasks submitted, every
  step audited as an :class:`AgentAction`.
- **observe** — the monitor duty: read task and Run outcomes, keep the
  session focus current, and hand new evidence to the Goal reconciler as
  *wake facts* — never as goal transitions.

Three rules the module exists to enforce, because each one is a line the
architecture draws on purpose:

1. **Conversation is an input channel, never authority.** The interpreter
   proposes (:class:`Interpretation`); the loop applies the proposals
   through the same authorized seams the Workshop UI calls
   (:class:`~maistro.goals.authorization.ScopedGoalStore`,
   :class:`~maistro.tasks.queue.TaskQueue`), carrying the user's
   ``principal_id`` on every call. Attribution is the loop's job, not the
   interpreter's — a draft's ``author`` is rewritten to the user before it
   reaches the store, so an interpreter that claimed authorship would
   launder nothing.
2. **Run outcomes never move goal state** (``goals/store.py:107``'s hard
   rule). ``observe`` records what it saw and wakes the reconciler; only a
   principal's explicit decision (the retirement interpretation item) calls
   ``transition_goal``.
3. **CAS discipline with one retry.** A revision or retirement whose
   compare-and-set lost a race is retried exactly once against a freshly
   read pointer; a second conflict is recorded as a FAILED action rather
   than stomped over, because by then the goal has moved twice under the
   turn and the user should hear about it, not have the loop guess.

The LLM adapter arrives in a later slice; the :class:`ConversationInterpreter`
protocol here is what keeps this loop testable without one.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from maistro.agent_session.model import (
    ActionOutcome,
    AgentSession,
    AgentSessionError,
    AgentSessionStatus,
    InvalidTransition,
    SessionNotFound,
)
from maistro.agent_session.store import AgentSessionStore
from maistro.goals import GoalRevisionConflict
from maistro.goals.authorization import ScopedGoalStore
from maistro.goals.model import Goal, GoalRevisionDraft, GoalStatus
from maistro.goals.reconciliation.model import WakeReason
from maistro.goals.reconciliation.reconciler import GoalReconciler
from maistro.runs.model import RunStatus
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.store import RunStore
from maistro.sessions.store import InMemorySessionStore
from maistro.tasks.models import TaskCreate, TaskStatus
from maistro.tasks.queue import TaskQueue

__all__ = [
    "AgentLoop",
    "ChangeResult",
    "ConversationInterpreter",
    "ConversationTurn",
    "GoalCreation",
    "GoalRetirement",
    "GoalRevisionChange",
    "Interpretation",
    "LoopContext",
    "MonitorOutcome",
    "RunObservation",
    "TaskCreationChange",
    "TaskObservation",
    "TurnOutcome",
]

#: Task statuses that are an *outcome* rather than churn. Non-terminal
#: progress is recorded in the focus document but is not wake-worthy
#: evidence: the reconciler decides on outcomes, and waking it for every
#: queued→coding flutter would turn evidence into noise.
_TASK_TERMINAL = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})
#: Run statuses that end a Run's life. ``TIMED_OUT`` is terminal for Runs
#: but has no task-receipt spelling, so the two sets are spelled separately.
_RUN_TERMINAL = frozenset(
    {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT}
)


# ---------------------------------------------------------------------------
# The turn, the context, and what the interpreter says about them
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConversationTurn:
    """One user message handed to the resident agent.

    ``turn_id`` is the caller's stable identity for this utterance: the
    conversation store deduplicates appends on it, and the task idempotency
    key is derived from it, so a retried delivery of the same turn is the
    same turn — not a second one.
    """

    session_id: str
    user_id: str
    workspace_id: str
    turn_id: str
    message: str


@dataclass(frozen=True)
class LoopContext:
    """Everything the interpreter may read to interpret one turn.

    The focus document (the loop's own state, read fresh for this turn),
    the recent conversation history, and the session's active Goals. This
    is a *view*: the interpreter cannot reach the stores from here, which
    is what keeps "conversation is an input channel, never authority" a
    property of the loop rather than a promise of the adapter.
    """

    focus: dict[str, Any]
    recent_history: list[dict[str, str]]
    active_goals: list[Goal]


@dataclass(frozen=True)
class GoalCreation:
    """A Goal the interpreter wants created, attributed to the user once
    the loop applies it. ``reasons`` are the interpreter's own words for
    why — they ride into the audit action, not the Goal."""

    project_id: str
    agent_id: str
    draft: GoalRevisionDraft
    parent_goal_id: str | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class GoalRevisionChange:
    """A revision the interpreter wants appended to an existing Goal.

    ``expected_revision`` is the pointer the interpreter derived its plan
    from; the loop attempts that CAS first and re-reads the pointer only
    if a race beat it (see the module docstring's CAS rule).
    """

    goal_id: str
    draft: GoalRevisionDraft
    expected_revision: int
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class GoalRetirement:
    """A Goal the user (per the interpreter) no longer wants pursued.

    Retirement is a principal's decision, which is why it is the one loop
    change that reaches ``transition_goal`` — applied as the user, with the
    user recorded as the deciding actor.
    """

    goal_id: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskCreationChange:
    """A todo task the interpreter wants submitted. ``goal_id`` is the
    linkage the audit reason and the task's program context carry, so the
    plan stays traceable from task back to goal."""

    description: str
    goal_id: str | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Interpretation:
    """What the interpreter made of one turn: the desired changes, nothing
    more. A plain data structure on purpose — no store handles, no
    callbacks, no authority. The loop decides what is applied and how."""

    goal_creations: tuple[GoalCreation, ...] = ()
    goal_revisions: tuple[GoalRevisionChange, ...] = ()
    goal_retirements: tuple[GoalRetirement, ...] = ()
    task_creations: tuple[TaskCreationChange, ...] = ()


@runtime_checkable
class ConversationInterpreter(Protocol):
    """Turn + context in, desired changes out.

    The LLM adapter (a later slice) is one implementation. The protocol is
    the loop's boundary: whatever interprets conversation, it cannot touch
    the stores, and whatever it proposes, the loop applies as the user.
    """

    async def interpret(self, turn: ConversationTurn, context: LoopContext) -> Interpretation: ...


# ---------------------------------------------------------------------------
# What a turn did
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChangeResult:
    """One desired change, applied or failed, with its audit action id.

    ``action_id`` always names a real :class:`AgentAction` row: successes
    and failures alike are audited, so "what has the agent been doing"
    never has a gap where an error used to be.
    """

    kind: str
    action_id: str
    goal_id: str | None = None
    task_id: str | None = None
    outcome: ActionOutcome = ActionOutcome.SUCCEEDED
    error: str | None = None


@dataclass(frozen=True)
class TurnOutcome:
    """What one conversation turn did: the attempted changes, their audit
    action ids, and the errors. Failures are included, not swallowed — a
    turn that half-worked is reported as the half that worked plus the
    half that didn't."""

    turn_id: str
    results: tuple[ChangeResult, ...] = ()

    @property
    def applied(self) -> tuple[ChangeResult, ...]:
        """The changes that landed."""
        return tuple(result for result in self.results if result.error is None)

    @property
    def errors(self) -> tuple[str, ...]:
        """One message per failed change, in application order."""
        return tuple(result.error for result in self.results if result.error is not None)


# ---------------------------------------------------------------------------
# What observation saw
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TaskObservation:
    """One owned task receipt as the monitor saw it. ``goal_id`` is the
    linkage the loop itself stamped at submit time (task receipts have no
    goal column; program context is the honest place for the plan link)."""

    task_id: str
    status: str
    goal_id: str | None = None


@dataclass(frozen=True)
class RunObservation:
    """One canonical Run as the monitor saw it. Runs carry their own goal
    binding (``Run.goal_id``, pinned at admission), so run evidence needs
    no inferred linkage."""

    run_id: str
    status: str
    goal_id: str | None = None


@dataclass(frozen=True)
class MonitorOutcome:
    """One observation pass: what was seen, what was new, what was woken.

    ``wake_errors`` records reconciler refusals (a wake against a goal the
    reconciliation store has never heard of, for instance); one bad wake
    must not cost the observation the rest of its evidence.
    """

    session_id: str
    tasks: tuple[TaskObservation, ...] = ()
    runs: tuple[RunObservation, ...] = ()
    woken_goals: tuple[str, ...] = ()
    wake_errors: tuple[str, ...] = ()
    pending_decisions: tuple[dict[str, Any], ...] = ()
    action_id: str = ""


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------


def _user_attribution(user_id: str) -> str:
    """The string every attributed record names when the loop acts: the
    user, never the agent. Goal revisions, transitions and audit rows all
    carry it, so history reads "on whose behalf", not "which model"."""
    return f"user:{user_id}"


def _attributed_draft(draft: GoalRevisionDraft, user_id: str) -> GoalRevisionDraft:
    """Rewrite a draft's author to the user's attribution before it reaches
    the store. The interpreter proposes wording; attribution is the loop's
    to fix — otherwise an adapter that authored as itself would launder
    provenance through the Goal chain."""
    return draft.model_copy(update={"author": _user_attribution(user_id)})


def _task_idempotency_key(turn: ConversationTurn, index: int) -> str:
    """A task's admission key, derived from the turn and the change's
    position in it.

    Stable for a replay of the same turn (same ``turn_id``) and bounded
    whatever the caller's ids look like: the queue refuses keys over 200
    characters, and a turn_id is caller text, so the derivation is hashed
    rather than concatenated. The index keeps two tasks from one turn from
    sharing a key — they are two admissions, not one.
    """
    derivation = f"{turn.session_id}\x1f{turn.turn_id}\x1f{index}".encode()
    return f"agent-loop:{hashlib.sha256(derivation).hexdigest()}"


class AgentLoop:
    """The persistent agent's conversation loop: interpret, apply as the
    user, audit; observe, focus, wake — never transition from evidence.

    One instance serves many sessions; a per-session :class:`asyncio.Lock`
    serializes ``handle_turn`` and ``observe`` for the same session because
    the focus document is replaced whole (the store's contract), and two
    writers racing a whole-document replace would each drop the other's
    keys. Different sessions run concurrently.
    """

    def __init__(
        self,
        *,
        sessions: AgentSessionStore,
        goals: ScopedGoalStore,
        tasks: TaskQueue,
        interpreter: ConversationInterpreter,
        conversation: InMemorySessionStore | None = None,
        run_reader: ScopedRunReader | None = None,
        run_store: RunStore | None = None,
        reconciler: GoalReconciler | None = None,
    ) -> None:
        self._sessions = sessions
        self._goals = goals
        self._tasks = tasks
        self._interpreter = interpreter
        self._conversation = conversation
        self._run_reader = run_reader
        self._run_store = run_store
        self._reconciler = reconciler
        self._locks: dict[str, asyncio.Lock] = {}
        # Guarding only lock *creation* (never held across session work):
        # without it, two coroutines could interleave get→create→set on the
        # table and each mint their own lock for one session.
        self._locks_guard = asyncio.Lock()

    # -- the conversation duty ---------------------------------------------

    async def handle_turn(self, turn: ConversationTurn) -> TurnOutcome:
        """Interpret one user turn and apply what it asked for, as the user.

        Order matters and is the audit story: the turn is recorded (at most
        once per ``turn_id``), read back as context, interpreted, applied
        change by change with one audit action each, and the focus document
        is replaced whole at the end. Any single change that fails is
        recorded FAILED and the turn carries on — a turn is a batch of the
        user's requests, and one refusal must not cost them the rest.
        """
        async with await self._lock_for(turn.session_id):
            session = await self._require_active(turn.session_id, "handle_turn")
            self._require_owner(session, user_id=turn.user_id, workspace_id=turn.workspace_id)
            await self._record_turn(turn)
            interpretation = await self._interpreter.interpret(
                turn, await self._context_for(session, turn)
            )
            results: list[ChangeResult] = []
            for creation in interpretation.goal_creations:
                results.append(await self._apply_goal_creation(turn, creation))
            for revision in interpretation.goal_revisions:
                results.append(await self._apply_goal_revision(turn, revision))
            for retirement in interpretation.goal_retirements:
                results.append(await self._apply_goal_retirement(turn, retirement))
            for index, task_creation in enumerate(interpretation.task_creations):
                results.append(await self._apply_task_creation(turn, task_creation, index))
            await self._focus_after_turn(session, turn, results)
            return TurnOutcome(turn_id=turn.turn_id, results=tuple(results))

    # -- the monitor duty ---------------------------------------------------

    async def observe(
        self,
        *,
        session_id: str,
        user_id: str,
        workspace_id: str,
        limit: int = 50,
    ) -> MonitorOutcome:
        """Read task and Run outcomes, update the focus, wake the reconciler.

        Evidence is read through the owned paths only (``list_tasks`` is
        fail-closed on the exact owner; run reads go through the scoped
        reader or the receipt lookup). New terminal evidence for a goal
        becomes a wake fact for the reconciler — never a goal transition
        (``goals/store.py:107``): a Run outcome has no path to goal state,
        and the monitor is not going to build one. The focus document's
        ``last_observed`` snapshot is what makes evidence *new*: anything
        still matching it was already reported.
        """
        async with await self._lock_for(session_id):
            session = await self._require_active(session_id, "observe")
            self._require_owner(session, user_id=user_id, workspace_id=workspace_id)
            task_views, run_views = await self._observe_evidence(
                session_id, user_id, workspace_id, limit
            )
            woken, wake_errors = await self._wake_new_evidence(session, task_views, run_views)
            focus = await self._focus_after_observation(session, task_views, run_views)
            action = await self._sessions.record_action(
                session_id=session_id,
                user_id=user_id,
                kind="monitor.observe",
                outcome=ActionOutcome.SUCCEEDED,
                reason={"session_id": session_id, "woken_goals": list(woken)},
                detail={
                    "tasks": {view.task_id: view.status for view in task_views},
                    "runs": {view.run_id: view.status for view in run_views},
                    "wake_errors": list(wake_errors),
                },
            )
            pending = focus.get("pending_decisions")
            return MonitorOutcome(
                session_id=session_id,
                tasks=tuple(task_views),
                runs=tuple(run_views),
                woken_goals=tuple(woken),
                wake_errors=tuple(wake_errors),
                pending_decisions=tuple(pending) if isinstance(pending, list) else (),
                action_id=action.action_id,
            )

    # -- turn plumbing ------------------------------------------------------

    async def _lock_for(self, session_id: str) -> asyncio.Lock:
        """The session's serialization lock, minted on first use.

        The table is bounded by the session count (one resident per user
        per workspace), not by traffic: locks are per-session identity, and
        they are never removed — a removed lock would hand the next arrival
        a fresh one while a waiter still queues on the old, which is the
        interleaving this lock exists to prevent.
        """
        async with self._locks_guard:
            lock = self._locks.get(session_id)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[session_id] = lock
            return lock

    async def _require_active(self, session_id: str, operation: str) -> AgentSession:
        """The session must exist and be ACTIVE for the loop to act on it.

        PAUSED refuses the same as CLOSED: pausing suspends the *loop*, and
        a loop that kept interpreting or monitoring while suspended would
        make pause a label rather than a state. (Focus stays writable while
        paused — that is the store's channel for a resumed session to pick
        up in the right place; this refusal is the loop's channel for
        staying stopped.) The typed refusal is :class:`InvalidTransition`,
        the session family's "not in a state this operation allows".
        """
        session = await self._sessions.get_session(session_id)
        if session is None:
            raise SessionNotFound(session_id)
        if session.status is not AgentSessionStatus.ACTIVE:
            raise InvalidTransition(session_id, session.status, operation)
        return session

    def _require_owner(self, session: AgentSession, *, user_id: str, workspace_id: str) -> None:
        """The acting pair must be the pair the session belongs to.

        One resident serves one user in one workspace; a turn naming any
        other pair would be the agent acting for someone else through this
        user's session — the cross-user confusion the session model exists
        to prevent. The store enforces this on audit rows (and the
        conversation store on history); the loop enforces it *first*, so
        the refusal happens before anything is applied rather than after
        half of it.
        """
        if session.user_id != user_id or session.workspace_id != workspace_id:
            raise AgentSessionError(
                f"session {session.session_id!r} belongs to user {session.user_id!r} "
                f"in workspace {session.workspace_id!r}, not user {user_id!r} "
                f"in workspace {workspace_id!r}"
            )

    async def _record_turn(self, turn: ConversationTurn) -> None:
        """Append the user's message to the conversation history, at most
        once per ``turn_id`` (the store deduplicates; a retried turn
        delivery does not double the history). Ownership binds to the
        ``(user_id, workspace_id)`` pair the session already verified."""
        if self._conversation is None:
            return
        await self._conversation.append_messages(
            turn.session_id,
            [{"role": "user", "content": turn.message}],
            turn.turn_id,
            owner_id=turn.user_id,
            workspace_id=turn.workspace_id,
        )

    async def _context_for(self, session: AgentSession, turn: ConversationTurn) -> LoopContext:
        """The interpreter's view: fresh focus, recent history, active goals.

        History comes back through the owned read (a foreign pair reads an
        empty history, not someone else's), and goals are the active ones
        the principal can see — the interpreter interprets a live plan, not
        the whole archive.
        """
        recent: list[dict[str, str]] = []
        if self._conversation is not None:
            recent = await self._conversation.get_history(
                turn.session_id,
                owner_id=turn.user_id,
                workspace_id=turn.workspace_id,
            )
        goals = await self._goals.list_goals(turn.workspace_id, principal_id=turn.user_id)
        active = [goal for goal in goals if goal.status == GoalStatus.ACTIVE]
        return LoopContext(
            focus=dict(session.focus),
            recent_history=recent,
            active_goals=active,
        )

    async def _focus_after_turn(
        self, session: AgentSession, turn: ConversationTurn, results: list[ChangeResult]
    ) -> None:
        """Replace the focus document whole, with this turn's summary in it.

        The session is re-read first: focus is whole-document replaced, so
        merging onto the copy we started the turn with would silently drop
        any keys written while the turn ran. ``last_turn`` is the focus
        schema's slice-2 entry — what the loop last did and how it went —
        and ``pending_decisions`` (written by later slices) passes through
        untouched because the merge starts from the live document.
        """
        fresh = await self._sessions.get_session(session.session_id)
        if fresh is None:
            raise SessionNotFound(session.session_id)
        focus = dict(fresh.focus)
        focus["last_turn"] = {
            "turn_id": turn.turn_id,
            "applied": [
                {"kind": result.kind, "goal_id": result.goal_id, "task_id": result.task_id}
                for result in results
                if result.error is None
            ],
            "errors": [result.error for result in results if result.error is not None],
        }
        await self._sessions.update_focus(session.session_id, focus)

    # -- applying one change, as the user ----------------------------------

    async def _apply_goal_creation(
        self, turn: ConversationTurn, change: GoalCreation
    ) -> ChangeResult:
        """Create a Goal at revision 1, attributed to the user."""
        draft = _attributed_draft(change.draft, turn.user_id)
        try:
            goal = await self._goals.create_goal(
                principal_id=turn.user_id,
                workspace_id=turn.workspace_id,
                project_id=change.project_id,
                agent_id=change.agent_id,
                draft=draft,
                parent_goal_id=change.parent_goal_id,
            )
        except Exception as exc:
            return await self._record_failure(turn, "goal.create", exc, reasons=change.reasons)
        return await self._record_success(
            turn,
            "goal.create",
            goal_id=goal.goal_id,
            reasons=change.reasons,
            detail={
                "goal_id": goal.goal_id,
                "revision": goal.current_revision,
                "parent_goal_id": goal.parent_goal_id,
                "author": draft.author,
            },
        )

    async def _apply_goal_revision(
        self, turn: ConversationTurn, change: GoalRevisionChange
    ) -> ChangeResult:
        """Append a revision, CAS on the pointer, exactly one retry.

        The interpreter's ``expected_revision`` is attempted first — it is
        the premise the plan was derived from, and a mismatch means the
        goal moved since interpretation. On conflict the pointer is re-read
        and the append retried exactly once; a second conflict means the
        goal moved *twice* during this turn, and the honest answer is a
        FAILED action the user can read, not a loop that keeps racing.
        """
        draft = _attributed_draft(change.draft, turn.user_id)
        retried = False
        try:
            try:
                goal = await self._goals.append_revision(
                    change.goal_id,
                    draft,
                    principal_id=turn.user_id,
                    expected_revision=change.expected_revision,
                )
            except GoalRevisionConflict:
                fresh = await self._goals.get_goal(change.goal_id, principal_id=turn.user_id)
                if fresh is None:
                    raise GoalRevisionConflict(
                        change.goal_id, change.expected_revision, 0
                    ) from None
                retried = True
                goal = await self._goals.append_revision(
                    change.goal_id,
                    draft,
                    principal_id=turn.user_id,
                    expected_revision=fresh.current_revision,
                )
        except Exception as exc:
            return await self._record_failure(
                turn, "goal.revise", exc, goal_id=change.goal_id, reasons=change.reasons
            )
        return await self._record_success(
            turn,
            "goal.revise",
            goal_id=change.goal_id,
            reasons=change.reasons,
            detail={
                "goal_id": change.goal_id,
                "revision": goal.current_revision,
                "retried": retried,
                "author": draft.author,
            },
        )

    async def _apply_goal_retirement(
        self, turn: ConversationTurn, change: GoalRetirement
    ) -> ChangeResult:
        """Retire a Goal: the user's explicit decision, applied as the user.

        The interpreter has no expected pointer for a retirement (it names
        the goal, not the revision), so the pointer is read fresh and the
        transition retried once on conflict — the same CAS rule revisions
        follow, reached from the other direction. The recorded actor is the
        user's attribution: a retirement is a principal's decision, and the
        transition history must name the principal who made it.
        """
        try:
            goal = await self._transition_to_cancelled(turn, change.goal_id)
            goal = await self._retry_once_if_conflicted(turn, change.goal_id, goal)
        except Exception as exc:
            return await self._record_failure(
                turn, "goal.retire", exc, goal_id=change.goal_id, reasons=change.reasons
            )
        return await self._record_success(
            turn,
            "goal.retire",
            goal_id=change.goal_id,
            reasons=change.reasons,
            detail={
                "goal_id": change.goal_id,
                "status": goal.status,
                "revision": goal.current_revision,
                "actor": _user_attribution(turn.user_id),
            },
        )

    async def _transition_to_cancelled(self, turn: ConversationTurn, goal_id: str) -> Goal:
        fresh = await self._goals.get_goal(goal_id, principal_id=turn.user_id)
        if fresh is None:
            # A missing goal answers as a conflict-shaped failure: there is
            # nothing to retire, and the audit row should say why.
            raise GoalRevisionConflict(goal_id, 0, 0) from None
        return await self._goals.transition_goal(
            goal_id,
            GoalStatus.CANCELLED,
            principal_id=turn.user_id,
            expected_revision=fresh.current_revision,
            actor=_user_attribution(turn.user_id),
        )

    async def _retry_once_if_conflicted(
        self, turn: ConversationTurn, goal_id: str, goal: Goal
    ) -> Goal:
        if goal.status == GoalStatus.CANCELLED:
            return goal
        fresh = await self._goals.get_goal(goal_id, principal_id=turn.user_id)
        if fresh is None:
            raise GoalRevisionConflict(goal_id, 0, 0) from None
        return await self._goals.transition_goal(
            goal_id,
            GoalStatus.CANCELLED,
            principal_id=turn.user_id,
            expected_revision=fresh.current_revision,
            actor=_user_attribution(turn.user_id),
        )

    async def _apply_task_creation(
        self, turn: ConversationTurn, change: TaskCreationChange, index: int
    ) -> ChangeResult:
        """Submit one todo task as the user, with a turn-derived key.

        The key makes a replay of the same turn reconcile to the same
        admission instead of minting a second task; a policy refusal
        (:class:`~maistro.security.task_policy.TaskPolicyDenied` included)
        is audited FAILED — the user asked for work the deployment's policy
        refused, and an audit row is how they find out.
        """
        key = _task_idempotency_key(turn, index)
        request = TaskCreate(
            description=change.description,
            program_context={"goal_id": change.goal_id} if change.goal_id is not None else None,
        )
        try:
            receipt = await self._tasks.submit(
                request,
                user_id=turn.user_id,
                workspace_id=turn.workspace_id,
                idempotency_key=key,
            )
        except Exception as exc:
            return await self._record_failure(
                turn,
                "task.create",
                exc,
                goal_id=change.goal_id,
                reasons=change.reasons,
                detail={"idempotency_key": key, "goal_id": change.goal_id},
            )
        return await self._record_success(
            turn,
            "task.create",
            goal_id=change.goal_id,
            task_id=receipt.task_id,
            reasons=change.reasons,
            detail={
                "task_id": receipt.task_id,
                "idempotency_key": key,
                "goal_id": change.goal_id,
            },
        )

    async def _record_success(
        self,
        turn: ConversationTurn,
        kind: str,
        *,
        goal_id: str | None,
        reasons: tuple[str, ...],
        detail: dict[str, Any],
        task_id: str | None = None,
    ) -> ChangeResult:
        action = await self._sessions.record_action(
            session_id=turn.session_id,
            user_id=turn.user_id,
            kind=kind,
            outcome=ActionOutcome.SUCCEEDED,
            reason={
                "turn_id": turn.turn_id,
                "goal_id": goal_id,
                "reasons": list(reasons),
            },
            detail=detail,
        )
        return ChangeResult(
            kind=kind,
            action_id=action.action_id,
            goal_id=goal_id,
            task_id=task_id,
            outcome=ActionOutcome.SUCCEEDED,
        )

    async def _record_failure(
        self,
        turn: ConversationTurn,
        kind: str,
        exc: Exception,
        *,
        goal_id: str | None = None,
        reasons: tuple[str, ...] = (),
        detail: dict[str, Any] | None = None,
    ) -> ChangeResult:
        """Audit one failed change and hand back its result row.

        ``Exception`` is caught broadly on purpose: a turn is a batch of
        the user's requests, and the failure disposition is the same for
        every refusal family — record it, name it, keep going. Cancellation
        is not an ``Exception``, so a cancelled turn still unwinds promptly.
        """
        error = f"{type(exc).__name__}: {exc}"
        merged = {"error": error, **(detail or {})}
        action = await self._sessions.record_action(
            session_id=turn.session_id,
            user_id=turn.user_id,
            kind=kind,
            outcome=ActionOutcome.FAILED,
            reason={
                "turn_id": turn.turn_id,
                "goal_id": goal_id,
                "reasons": list(reasons),
            },
            detail=merged,
        )
        return ChangeResult(
            kind=kind,
            action_id=action.action_id,
            goal_id=goal_id,
            outcome=ActionOutcome.FAILED,
            error=error,
        )

    # -- observation plumbing ----------------------------------------------

    async def _observe_evidence(
        self, session_id: str, user_id: str, workspace_id: str, limit: int
    ) -> tuple[list[TaskObservation], list[RunObservation]]:
        """Read the owned evidence: task receipts first, Runs second.

        ``list_tasks`` is fail-closed on the exact owner, so the monitor
        can only ever see the user's own receipts — the same answer the UI
        would give them. Runs arrive two ways: the receipt lookup
        (``find_run_by_task_receipt``, tying each owned task to the Run its
        admission minted) and, when the scoped reader is wired, the
        workspace's recent Runs — goal-linked work the loop did not submit
        itself is still evidence for the goals it serves.
        """
        items, _cursor = self._tasks.list_tasks(limit=limit, user_id=user_id)
        task_views: list[TaskObservation] = []
        run_views: list[RunObservation] = []
        seen_runs: dict[str, None] = {}
        for task in items:
            linkage = task.program_context or {}
            goal_id = linkage.get("goal_id")
            task_views.append(
                TaskObservation(
                    task_id=task.task_id,
                    status=str(task.status),
                    goal_id=goal_id if isinstance(goal_id, str) else None,
                )
            )
            if self._run_store is not None:
                run = await self._run_store.find_run_by_task_receipt(task.task_id)
                if run is not None:
                    seen_runs.setdefault(run.run_id)
                    run_views.append(
                        RunObservation(
                            run_id=run.run_id,
                            status=str(run.status),
                            goal_id=run.goal_id,
                        )
                    )
        if self._run_reader is not None:
            for run in await self._run_reader.list_recent_runs(
                workspace_id, principal_id=user_id, limit=limit
            ):
                if run.run_id in seen_runs:
                    continue
                seen_runs.setdefault(run.run_id)
                run_views.append(
                    RunObservation(
                        run_id=run.run_id,
                        status=str(run.status),
                        goal_id=run.goal_id,
                    )
                )
        return task_views, run_views

    async def _wake_new_evidence(
        self,
        session: AgentSession,
        task_views: list[TaskObservation],
        run_views: list[RunObservation],
    ) -> tuple[list[str], list[str]]:
        """Wake the reconciler for goals with new terminal evidence.

        "New" is measured against the focus snapshot the previous pass
        wrote: evidence still matching it was already reported, and
        re-waking on it would be a polling loop wearing an event mask.
        Wake failures are collected, not raised: one goal the
        reconciliation store refuses must not cost the pass its other
        wakes.
        """
        if self._reconciler is None:
            return [], []
        last_tasks, last_runs = _last_status_maps(session.focus)
        reasons = _new_terminal_reasons(task_views, run_views, last_tasks, last_runs)

        woken: list[str] = []
        wake_errors: list[str] = []
        for goal_id, reason in reasons.items():
            correlation_id = f"agent-loop:{session.session_id}:{goal_id}"
            try:
                await self._reconciler.wake(goal_id, reason=reason, correlation_id=correlation_id)
            except Exception as exc:
                wake_errors.append(f"{goal_id}: {type(exc).__name__}: {exc}")
            else:
                woken.append(goal_id)
        return woken, wake_errors

    async def _focus_after_observation(
        self,
        session: AgentSession,
        task_views: list[TaskObservation],
        run_views: list[RunObservation],
    ) -> dict[str, Any]:
        """Replace the focus whole, carrying the new ``last_observed``.

        The snapshot maps every observed receipt and Run to the status
        seen *this* pass — including non-terminal ones, so the next pass
        can tell "still queued" from "newly completed". The timestamp is
        UTC ISO-8601: the focus document is read by UI and loop alike, and
        a naive datetime string would be ambiguous about which day it
        names.
        """
        fresh = await self._sessions.get_session(session.session_id)
        if fresh is None:
            raise SessionNotFound(session.session_id)
        focus = dict(fresh.focus)
        focus["last_observed"] = {
            "at": datetime.now(UTC).isoformat(),
            "tasks": {view.task_id: view.status for view in task_views},
            "runs": {view.run_id: view.status for view in run_views},
        }
        await self._sessions.update_focus(session.session_id, focus)
        return focus


def _last_status_maps(focus: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The previous pass's ``tasks``/``runs`` status maps, or empty maps.

    The focus document is loop-owned but not loop-private: later slices
    and the UI can write it, so the reader treats every absent or
    wrong-shaped entry as "not seen before" rather than trusting a cast —
    a wrong type would otherwise turn every observation into new evidence.
    """
    last = focus.get("last_observed")
    snapshot: dict[str, Any] = last if isinstance(last, dict) else {}
    tasks = snapshot.get("tasks")
    runs = snapshot.get("runs")
    return (
        tasks if isinstance(tasks, dict) else {},
        runs if isinstance(runs, dict) else {},
    )


def _new_terminal_reasons(
    task_views: list[TaskObservation],
    run_views: list[RunObservation],
    last_tasks: dict[str, Any],
    last_runs: dict[str, Any],
) -> dict[str, WakeReason]:
    """Goal ids with new terminal evidence, and the wake reason each earns.

    Terminal Run evidence wakes with ``RUN_TERMINAL`` — the reason the
    reconciliation seam defines for exactly this fact — and outranks task
    evidence for the same goal; terminal task evidence with no Run behind
    it wakes with ``EVIDENCE_UPDATED``, because a task outcome is
    evidence of progress, not the canonical execution record the reason
    names. Each goal is woken at most once per pass, and the correlation
    id is stable, so a re-observation of the same evidence collapses to
    the same wake fact instead of piling duplicates onto the pending set.
    """
    reasons: dict[str, WakeReason] = {}
    for task_view in task_views:
        if task_view.goal_id is None or task_view.status not in _TASK_TERMINAL:
            continue
        if last_tasks.get(task_view.task_id) != task_view.status:
            reasons.setdefault(task_view.goal_id, WakeReason.EVIDENCE_UPDATED)
    for run_view in run_views:
        if run_view.goal_id is None or run_view.status not in _RUN_TERMINAL:
            continue
        if last_runs.get(run_view.run_id) != run_view.status:
            reasons[run_view.goal_id] = WakeReason.RUN_TERMINAL
    return reasons
