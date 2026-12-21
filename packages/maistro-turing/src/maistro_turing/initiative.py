"""Endogenous task proposals as ordinary authorized work (#27, slice 4).

A Turing producer that wants to act — a drive, a curiosity, a reflection that
concludes "something should be done" — does not get a private queue. The only
thing it can do with that impulse is ask the canonical authority for work:
record a canonical Goal through the authorized ``maistro.goals.ScopedGoalStore``
(:func:`propose_goal`), or file a backlog item through the #102
:class:`~maistro.backlog.agent_surface.AgentBacklogSurface`
(:func:`propose_backlog_item`). Both are attributed to the actor's canonical
identity (the Workspace principal decides, the root Agent is accountable) and
both are readable by an auditor exactly like any other Goal or item: the
current revision names :data:`~maistro_turing.goal_persistence.REVISION_AUTHOR`
as its author, the item carries :data:`PROPOSAL_SOURCE` and
:data:`PROPOSAL_TAG`.

What this module deliberately does not do:

* **no execution** — a proposal is a request, never a Run. It enters the
  #804/#806 reconciliation loop like any other Goal: the canonical
  ``CanonicalGoalChangeBridge`` that sits under the seam in a composed
  deployment enrolls and wakes the loop as a side effect of the *canonical*
  commit, and the ordinary reconciler decides. There is no
  ``propose_and_run``, no admission, no ``NodeRun``/``Attempt`` here, and no
  import of the Run system: execution happens only as
  ``Goal -> Graph -> Run -> NodeRun -> Attempt``.
* **no wake of its own** — nothing sleeps, schedules, retries or times. The
  wake that makes a proposal due is the canonical ``WakeFact`` the bridge
  records (``WakeReason.GOAL_REVISION``, unblocking), consumed asynchronously
  by the loop. Nothing here inserts a latency-bearing decision inside a
  scheduled Run (ADR-081426-fb9f §3): a Run executes its immutable snapshot
  whether or not Turing exists, and a proposal only ever affects *future*
  work.
* **no refusal vocabulary of its own** — a proposal the authority refuses is
  refused by the canonical seam (``GoalNotVisible``, ``AgentSurfaceError``)
  and nothing is written; a proposal an operator withdraws is withdrawn
  through the canonical terminal transition (:func:`refuse_goal_proposal`).

The one thing that *is* Turing's is the bound: endogenous drives are not
throttled by the operator, so :data:`MAX_OPEN_PROPOSALS_PER_WORKSPACE` caps
how many open proposals one Workspace may hold from this extension. The
count is a projection of canonical state (active Goals whose current revision
this extension authored; open items carrying the proposal source), never a
counter the extension keeps, so it cannot drift from the record and a restart
resets nothing. At the bound, :class:`ProposalBudgetExhausted` is raised
before any write: runaway drives cannot exhaust a Workspace's work surface,
and human-created Goals and items are never counted against it.

Identity discipline (#858) and state-write discipline (#859) follow slice 1:
every call names its principal and refuses on blank identity, the surface is
stateless, and it writes nothing but the canonical proposal itself.
"""

from __future__ import annotations

from collections.abc import Iterable

from maistro.backlog.agent_surface import AgentBacklogSurface
from maistro.backlog.model import BacklogItem
from maistro.goals import (
    TERMINAL_GOAL_STATUSES,
    Goal,
    GoalRevisionDraft,
    GoalStatus,
    ScopedGoalStore,
)
from maistro_turing.goal_persistence import (
    REVISION_AUTHOR,
    _require_seam,
    _require_text,
    close_goal,
    goal_revisions,
    read_goal,
)
from maistro_turing.self_edit import TuringCapability, TuringSelfEditInstall

#: ``BacklogItem.source`` of a proposal: the extension authored the request,
#: the way ``human`` marks an operator's item. The accountable ``created_by``
#: stays the actor's canonical identity.
PROPOSAL_SOURCE = "turing"

#: Tag every backlog proposal carries, so an auditor can select the
#: extension's requests without knowing the source vocabulary.
PROPOSAL_TAG = "turing-proposal"

#: Upper bound on open proposals (unanswered Goals plus open items) one
#: Workspace may hold from this extension. Deliberately a constant: raising it
#: is an operator's envelope decision (slice 5), not a producer default.
MAX_OPEN_PROPOSALS_PER_WORKSPACE = 32

#: Bound on raw Goal pages one count scan reads, so a Workspace with many
#: human Goals cannot make the bound check an unbounded read.
MAX_SCAN_PAGES = 100


class ProposalBudgetExhausted(RuntimeError):
    """The Workspace already holds the bound of open proposals from this extension.

    Raised *before* any write, so the refusal leaves the record untouched.
    """


def ensure_endogenous_initiative_enabled(install: TuringSelfEditInstall) -> None:
    """Refuse unless a landed ``self_edit`` install declares the capability.

    Endogenous initiative is one of the capabilities installation enables;
    proposing work without it would let initiative exist outside the
    operator's declared envelope (ADR-081426-fb9f activation gate).
    """
    if TuringCapability.ENDOGENOUS_INITIATIVE not in install.capabilities:
        raise ValueError(
            "endogenous initiative composes only onto an install that "
            "declares the ENDOGENOUS_INITIATIVE capability"
        )


async def _current_revision_author(
    goals: ScopedGoalStore, *, principal_id: str, goal: Goal
) -> str | None:
    """Author of the Goal's *current* revision, or ``None`` if the chain is broken.

    Read from the append-only revision chain, which is what an auditor reads;
    nothing on this surface marks a Goal by any other means.
    """
    for revision in await goal_revisions(goals, principal_id=principal_id, goal_id=goal.goal_id):
        if revision.revision == goal.current_revision:
            return revision.author
    return None


async def open_goal_proposals(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    workspace_id: str,
    limit: int = MAX_OPEN_PROPOSALS_PER_WORKSPACE,
) -> list[Goal]:
    """The Workspace's active Goals whose current revision this extension authored.

    A projection of canonical state read through the seam's VIEW decision —
    newest-created first, bounded to ``limit`` matches — never a private list
    that could fork from the store. Goals of every Agent in the Workspace
    count: the bound protects the Workspace's work surface, not one Agent's.
    """
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    _require_text(workspace_id, "workspace_id")
    if limit <= 0:
        raise ValueError("limit must be positive")
    page_size = max(limit, 100)
    matched: list[Goal] = []
    seam_offset = 0
    for _ in range(MAX_SCAN_PAGES):
        page = await goals.list_goals(
            workspace_id, principal_id=principal_id, limit=page_size, offset=seam_offset
        )
        for goal in page:
            if goal.status in TERMINAL_GOAL_STATUSES:
                continue
            if (
                await _current_revision_author(goals, principal_id=principal_id, goal=goal)
                != REVISION_AUTHOR
            ):
                continue
            matched.append(goal)
            if len(matched) >= limit:
                return matched
        if len(page) < page_size:
            break
        seam_offset += page_size
    return matched


async def count_open_goal_proposals(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    workspace_id: str,
    ceiling: int = MAX_OPEN_PROPOSALS_PER_WORKSPACE,
) -> int:
    """Number of open Goal proposals in the Workspace, stopping at ``ceiling``.

    Stops scanning once ``ceiling`` matches are found: a caller asking "is the
    bound reached" never pays for a Workspace larger than the bound.
    """
    found = await open_goal_proposals(
        goals, principal_id=principal_id, workspace_id=workspace_id, limit=ceiling
    )
    return len(found)


async def propose_goal(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    agent_id: str,
    workspace_id: str,
    project_id: str,
    desired_state: str,
    success_conditions: Iterable[str] = (),
    stop_conditions: Iterable[str] = (),
    max_open: int = MAX_OPEN_PROPOSALS_PER_WORKSPACE,
) -> Goal:
    """Ask the canonical authority for work: record a proposal as a Goal.

    The write goes through the authorized seam exactly as slice 1's
    :func:`~maistro_turing.goal_persistence.hold_goal` does — Workspace
    ADMINISTER is decided there, the Goal is parented on the Project, the
    accountable Agent is the extended root Agent and the revision author is
    the extension — so the proposal is a Goal like any other: revisioned,
    CAS-mutated, lifecycle moved only by authorized transitions, and picked
    up by reconciliation like any other Goal. Refusal by the seam propagates
    unchanged and writes nothing.

    Before the write, the Workspace's open-proposal count is checked against
    ``max_open``; at the bound :class:`ProposalBudgetExhausted` is raised and
    nothing is written. The count is taken for the Workspace as a whole.
    """
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    _require_text(agent_id, "agent_id")
    _require_text(workspace_id, "workspace_id")
    _require_text(project_id, "project_id")
    _require_text(desired_state, "desired_state")
    if max_open <= 0:
        raise ValueError("max_open must be positive")
    open_now = await count_open_goal_proposals(
        goals, principal_id=principal_id, workspace_id=workspace_id, ceiling=max_open
    )
    if open_now >= max_open:
        raise ProposalBudgetExhausted(
            f"workspace {workspace_id!r} already holds {open_now} open goal proposals "
            f"from {REVISION_AUTHOR!r} (bound {max_open}); nothing was written"
        )
    return await goals.create_goal(
        principal_id=principal_id,
        workspace_id=workspace_id,
        project_id=project_id,
        agent_id=agent_id,
        draft=GoalRevisionDraft(
            desired_state=desired_state,
            success_conditions=tuple(success_conditions),
            stop_conditions=tuple(stop_conditions),
            author=REVISION_AUTHOR,
        ),
    )


async def refuse_goal_proposal(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    goal_id: str,
    expected_revision: int,
) -> Goal:
    """Withdraw a proposal through the canonical terminal transition.

    Refusal is the authority's ``cancelled`` transition, recorded against the
    acting principal, exactly as any Goal is cancelled; afterwards the Goal is
    terminal, immutable, and no longer open work. Only this extension's own
    proposals can be refused through this surface: a Goal whose current
    revision someone else authored is refused *to the caller* with
    :class:`ValueError`, because the Turing surface is not a back door for
    cancelling other people's work.
    """
    _require_seam(goals)
    _require_text(principal_id, "goal_id")
    _require_text(principal_id, "principal_id")
    goal = await read_goal(goals, principal_id=principal_id, goal_id=goal_id)
    author = await _current_revision_author(goals, principal_id=principal_id, goal=goal)
    if author != REVISION_AUTHOR:
        raise ValueError(
            f"goal {goal_id!r} is not a proposal of {REVISION_AUTHOR!r} "
            f"(current revision authored by {author!r}); refuse it through its own authority"
        )
    return await close_goal(
        goals,
        principal_id=principal_id,
        goal_id=goal_id,
        to_status=GoalStatus.CANCELLED,
        expected_revision=expected_revision,
    )


# -------------------------------------------------------- backlog path ------


def _require_surface(surface: object) -> None:
    if not isinstance(surface, AgentBacklogSurface):
        raise TypeError(
            "endogenous initiative files backlog items through the canonical "
            "maistro.backlog.agent_surface.AgentBacklogSurface; a lookalike "
            "surface would be a second work authority"
        )


async def open_backlog_proposals(
    surface: AgentBacklogSurface,
    *,
    actor: str,
    workspace_id: str,
    limit: int = MAX_OPEN_PROPOSALS_PER_WORKSPACE,
) -> list[BacklogItem]:
    """The Workspace's open backlog items this extension filed.

    Read through the surface's authorized ``list`` (the actor needs read
    access to the Workspace) and filtered to the proposal source; terminal
    items are already excluded by the surface.
    """
    _require_surface(surface)
    _require_text(actor, "actor")
    _require_text(workspace_id, "workspace_id")
    if limit <= 0:
        raise ValueError("limit must be positive")
    items = await surface.list_items(actor=actor, workspace_id=workspace_id)
    return [item for item in items if item.source == PROPOSAL_SOURCE][:limit]


async def propose_backlog_item(
    surface: AgentBacklogSurface,
    *,
    actor: str,
    workspace_id: str,
    title: str,
    details: str = "",
    tags: Iterable[str] = (),
    goal_id: str | None = None,
    goal_revision: int | None = None,
    max_open: int = MAX_OPEN_PROPOSALS_PER_WORKSPACE,
) -> BacklogItem:
    """File a proposal as a backlog item through the authorized surface.

    The item is created through :meth:`AgentBacklogSurface.create_item`
    (write access to the Workspace is decided there; refusal propagates as
    :class:`~maistro.backlog.agent_surface.AgentSurfaceError` and nothing is
    written), attributed to the actor, sourced and tagged as a proposal, and
    optionally linked read-only to the canonical Goal it serves. It then
    competes for selection like any other item: ``select``/``claim`` are the
    ordinary path, with the ordinary lease rules.

    Before the write, the Workspace's open-proposal count is checked against
    ``max_open``; at the bound :class:`ProposalBudgetExhausted` is raised and
    nothing is written.
    """
    _require_surface(surface)
    _require_text(actor, "actor")
    _require_text(workspace_id, "workspace_id")
    _require_text(title, "title")
    if max_open <= 0:
        raise ValueError("max_open must be positive")
    open_now = await open_backlog_proposals(
        surface, actor=actor, workspace_id=workspace_id, limit=max_open
    )
    if len(open_now) >= max_open:
        raise ProposalBudgetExhausted(
            f"workspace {workspace_id!r} already holds {len(open_now)} open backlog "
            f"proposals from {PROPOSAL_SOURCE!r} (bound {max_open}); nothing was written"
        )
    return await surface.create_item(
        actor=actor,
        workspace_id=workspace_id,
        title=title,
        details=details,
        tags=(PROPOSAL_TAG, *tags),
        goal_id=goal_id,
        goal_revision=goal_revision,
        source=PROPOSAL_SOURCE,
    )


__all__ = [
    "MAX_OPEN_PROPOSALS_PER_WORKSPACE",
    "MAX_SCAN_PAGES",
    "PROPOSAL_SOURCE",
    "PROPOSAL_TAG",
    "ProposalBudgetExhausted",
    "count_open_goal_proposals",
    "ensure_endogenous_initiative_enabled",
    "open_backlog_proposals",
    "open_goal_proposals",
    "propose_backlog_item",
    "propose_goal",
    "refuse_goal_proposal",
]
