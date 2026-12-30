"""Turing cognitive persistence on the canonical Goal model (#27, slice 1).

Turing's persistent cognitive state is not a Turing-owned store: the active
goals a Turing-extended root Agent pursues *are* canonical ``maistro.goals``
Goals — parented on a Project, revisioned append-only, compare-and-set
mutated, lifecycle moved only through the authorized
:class:`~maistro.goals.ScopedGoalStore.transition_goal`. This module composes
those canonical boundaries; it defines no Goal model, no store, no
reconciler, no scheduler, and no second root-Agent identity (ADR-081426-fb9f;
initiative #451 rule 5). Deleting this module removes a projection surface,
not a substrate: ``maistro.goals`` keeps working untouched.

Verified temporal self-context (the second half of the slice): what Turing's
cognition sees of its own past is *reconstructed* from provenance-carrying
canonical records — Goal revisions and their recorded transitions, plus
episodic memory that names its producing Run per ADR-090226-9c3f. There is no
self-declared summary on this surface: a candidate context is accepted only
when re-deriving it from the canonical records reproduces it exactly
(:func:`verify_temporal_self_context`); anything else — forged entries,
dropped provenance, stale records — is refused with
:class:`UnverifiableSelfContextError`.

The surface is deliberately stateless: every function takes the deployment's
canonical seam and names the principal and agent it acts for, so there is no
object that could quietly hold an identity, a cache, or a store of its own.
Identity discipline (#858) is per call and fail-closed: a blank principal or
agent id refuses at the seam, and no default or fallback exists.

State-write discipline (#859): this surface writes no self-model state. The
mood/facet/chat seams of ``backend.state`` are untouched — the only writes
here are canonical Goal writes through the authorized seam, and episodic
writes keep traversing the memory bridge's validated seam.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar

from maistro.goals import (
    TERMINAL_GOAL_STATUSES,
    Goal,
    GoalNotVisible,
    GoalRevision,
    GoalRevisionDraft,
    GoalStatus,
    GoalTransitionRecord,
    ScopedGoalStore,
)
from maistro.projects.scope import ProjectNotFound
from maistro_turing.self_edit import TuringCapability, TuringSelfEditInstall

#: The author recorded on revisions this surface appends: the Turing
#: *extension* authored the desired state, while the Goal's accountable
#: ``agent_id`` stays the root Agent's — an extension writing through the
#: agent's delegated authority, never a second agent identity.
REVISION_AUTHOR = "turing"

#: Derivation bounds. A projection that claims "the" temporal self-context
#: must say how much of the record it looked at; these are the defaults, and
#: verification re-derives with at least the candidate's counts so an honest
#: larger derivation is not judged against a smaller default window.
GOAL_LIMIT = 50
EPISODE_LIMIT = 50

#: Upper bound on how much of one Workspace's Project tree one episodic
#: derivation walks. The tree *is* the Workspace's episodic scope; an
#: unbounded walk would make a derivation pay for the whole tree. The same
#: bounded-BFS discipline the working-graph seam applies (#776).
MAX_WORKSPACE_PROJECTS = 32


class UnverifiableSelfContextError(ValueError):
    """A temporal self-context the canonical records do not reproduce.

    One refusal for every way a summary can fail to be a reconstruction:
    entries the records never held (forged or foreign-scope), records the
    summary omitted, entries that diverged from the record, and episodes
    without producing-Run provenance (ADR-090226-9c3f). ``reasons`` names
    each one.
    """

    def __init__(self, reasons: list[str]) -> None:
        self.reasons = tuple(reasons)
        super().__init__(
            "temporal self-context is not reconstructible from canonical records: "
            + "; ".join(self.reasons)
        )


@dataclass(frozen=True)
class GoalContextEntry:
    """One Goal as the record holds it now: identity, scope, accountable
    Agent, lifecycle state, and the current revision's desired state.

    Every field is read back from the canonical stores — nothing here is
    self-reported, so re-derivation either reproduces it or the summary is
    not a reconstruction.
    """

    goal_id: str
    workspace_id: str
    project_id: str
    agent_id: str
    status: str
    revision: int
    desired_state: str
    author: str
    revision_recorded_at: datetime
    goal_created_at: datetime


@dataclass(frozen=True)
class GoalTransitionEntry:
    """One recorded, attributed lifecycle mutation, as the record holds it."""

    goal_id: str
    kind: str
    actor: str
    revision: int
    at: datetime
    from_status: str | None
    to_status: str | None


@dataclass(frozen=True)
class EpisodeContextEntry:
    """One episodic memory that names its producing Run (ADR-090226-9c3f).

    An episode that cannot name the execution that stored it never becomes
    an entry: ``run_id`` is non-blank by construction, which is what makes
    the entry checkable instead of merely quotable.
    """

    memory_id: str
    run_id: str
    node_run_id: str
    attempt_id: str
    tier: str
    content: str
    created_at: datetime


@dataclass(frozen=True)
class TemporalSelfContext:
    """Turing's self-context across time, as reconstructed from records.

    ``derived_at`` stamps when the derivation ran and is deliberately not
    part of verification: a context is the records it was derived from, not
    the moment of deriving. Entries arrive in each store's own deterministic
    order (Goals newest-created first, revision/transition chains oldest
    first, episodes weight-desc with ``memory_id`` as tie-breaker).
    """

    workspace_id: str
    derived_at: datetime
    goals: tuple[GoalContextEntry, ...]
    transitions: tuple[GoalTransitionEntry, ...]
    episodes: tuple[EpisodeContextEntry, ...]
    # Derivation windows actually used, so verification can reproduce the
    # same reads instead of inferring bounds from filtered entry counts.
    goal_limit: int = GOAL_LIMIT
    episode_limit: int = EPISODE_LIMIT


#: The entry shapes a context carries; ``_diff`` is generic over them so each
#: entry kind is described by its own helper without casts.
_ContextEntryT = TypeVar(
    "_ContextEntryT",
    GoalContextEntry,
    GoalTransitionEntry,
    EpisodeContextEntry,
)


def _require_text(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")


def _require_seam(goals: object) -> None:
    if not isinstance(goals, ScopedGoalStore):
        raise TypeError(
            "Turing cognitive persistence composes the canonical "
            "maistro.goals.ScopedGoalStore; a lookalike store would be a "
            "second Goal authority"
        )


def ensure_cognitive_persistence_enabled(install: TuringSelfEditInstall) -> None:
    """Refuse unless a landed ``self_edit`` install declares the capability.

    Cognitive persistence is one of the capabilities installation enables;
    composing the Goal-attached surface without it would let persistence
    exist off the operator's declared envelope. The install itself is never
    stored anywhere: it owns the GraphEditor/SelfEditGate expansion, this
    surface owns Goal attachment — same root Agent, no second authority on
    either side.
    """
    if TuringCapability.COGNITIVE_PERSISTENCE not in install.capabilities:
        raise ValueError(
            "cognitive persistence composes only onto an install that "
            "declares the COGNITIVE_PERSISTENCE capability"
        )


# ----------------------------------------------------------- goal writes ----


async def hold_goal(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    agent_id: str,
    workspace_id: str,
    project_id: str,
    desired_state: str,
    success_conditions: tuple[str, ...] = (),
    stop_conditions: tuple[str, ...] = (),
) -> Goal:
    """Record a persistent active goal as a canonical Goal, revision 1.

    The write goes through the authorized seam (Workspace ADMINISTER is
    decided there), the Goal is parented on the Project, and the accountable
    Agent is the extended root Agent's identity. Nothing is cached here:
    durability belongs to the store the deployment wired.
    """
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    _require_text(agent_id, "agent_id")
    _require_text(workspace_id, "workspace_id")
    _require_text(project_id, "project_id")
    _require_text(desired_state, "desired_state")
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


async def revise_goal(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    goal_id: str,
    desired_state: str,
    expected_revision: int,
    success_conditions: tuple[str, ...] = (),
    stop_conditions: tuple[str, ...] = (),
) -> Goal:
    """Append the next desired-state revision under the compare-and-set."""
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    _require_text(desired_state, "desired_state")
    return await goals.append_revision(
        goal_id,
        GoalRevisionDraft(
            desired_state=desired_state,
            success_conditions=tuple(success_conditions),
            stop_conditions=tuple(stop_conditions),
            author=REVISION_AUTHOR,
        ),
        principal_id=principal_id,
        expected_revision=expected_revision,
    )


async def close_goal(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    goal_id: str,
    to_status: str,
    expected_revision: int,
) -> Goal:
    """Move the Goal to a terminal state through the authorized transition.

    Only terminal targets are accepted here: opening or reopening is not a
    thing this surface does, and every legal move is still decided by the
    canonical transition rules with the acting principal as the recorded
    actor.
    """
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    if to_status not in TERMINAL_GOAL_STATUSES:
        raise ValueError(f"close_goal moves a Goal to a terminal state, not {to_status!r}")
    return await goals.transition_goal(
        goal_id,
        to_status,
        principal_id=principal_id,
        expected_revision=expected_revision,
        actor=principal_id,
    )


# ------------------------------------------------------------ goal reads ----

MAX_FILTER_PAGES = 100


async def active_goals(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    agent_id: str,
    workspace_id: str,
    limit: int = 100,
    offset: int = 0,
) -> list[Goal]:
    """The extended root Agent's still-active Goals in one Workspace.

    A projection of canonical state — the seam's Workspace VIEW decision,
    filtered to this Agent's Goals in the ``active`` lifecycle state — never
    a private list that could fork from the store.
    """
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    _require_text(agent_id, "agent_id")
    _require_text(workspace_id, "workspace_id")
    if limit <= 0 or offset < 0:
        raise ValueError("limit must be positive and offset non-negative")
    # Filtering must precede pagination: other Agents' and terminal Goals in
    # the newest window would otherwise hide this Agent's earlier active work.
    # The seam's VIEW decision paginates raw Workspace state, so page through
    # it from the first raw page until the requested page of matching Goals is
    # collected; ``offset`` skips *matching* Goals, so sequential pages
    # continue where the previous page ended. The scan is bounded
    # (MAX_FILTER_PAGES raw pages): a Workspace beyond the bound yields a
    # truncated page rather than an unbounded read.
    page_size = max(limit, 100)
    matched: list[Goal] = []
    seam_offset = 0
    for _ in range(MAX_FILTER_PAGES):
        page = await goals.list_goals(
            workspace_id, principal_id=principal_id, limit=page_size, offset=seam_offset
        )
        matched.extend(
            goal for goal in page if goal.agent_id == agent_id and goal.status == GoalStatus.ACTIVE
        )
        if len(matched) >= limit + offset or len(page) < page_size:
            break
        seam_offset += page_size
    return matched[offset : offset + limit]


async def read_goal(goals: ScopedGoalStore, *, principal_id: str, goal_id: str) -> Goal:
    """One Goal through the seam's VIEW decision."""
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    return await goals.get_goal(goal_id, principal_id=principal_id)


async def goal_revisions(
    goals: ScopedGoalStore, *, principal_id: str, goal_id: str
) -> list[GoalRevision]:
    """The append-only revision chain through the seam."""
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    return list(await goals.list_goal_revisions(goal_id, principal_id=principal_id))


async def goal_transitions(
    goals: ScopedGoalStore, *, principal_id: str, goal_id: str
) -> list[GoalTransitionRecord]:
    """The recorded mutation history through the seam."""
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    return list(await goals.list_goal_transitions(goal_id, principal_id=principal_id))


# ------------------------------------------------ temporal self-context -----


def provenance_carried(context: TemporalSelfContext) -> bool:
    """Whether every episode entry names its producing Run.

    True by construction for anything :func:`temporal_self_context` derived;
    the predicate exists so verification and consumers can check the
    invariant on a candidate instead of trusting that it holds.
    """
    return all(entry.run_id for entry in context.episodes)


async def _workspace_project_ids(projects: object, workspace_id: str) -> list[str]:
    """The Workspace's Root Project id, then descendants, breadth-first.

    Bounded by ``MAX_WORKSPACE_PROJECTS``. A Project outside the tree cannot
    appear: children are only listed from ids already in the tree. A Workspace
    with no Root Project (an unknown or purged Workspace id) owns no durable
    episodic scope, so the honest projection is empty rather than principal-
    wide — which is exactly the partition the caller needs (see
    :func:`_episode_entries`).
    """
    root_for_workspace = getattr(projects, "root_for_workspace", None)
    list_children = getattr(projects, "list_children", None)
    if root_for_workspace is None or list_children is None:
        raise TypeError(
            "projects must be a canonical ProjectScopeStore: episodic reads "
            "are partitioned by the requested Workspace's Project tree, so "
            "the tree resolver is required"
        )
    try:
        root = await root_for_workspace(workspace_id)
    except ProjectNotFound:
        return []
    ids = [root.project_id]
    frontier = [root.project_id]
    while frontier and len(ids) < MAX_WORKSPACE_PROJECTS:
        current = frontier.pop(0)
        for child in await list_children(current):
            if len(ids) >= MAX_WORKSPACE_PROJECTS:
                break
            ids.append(child.project_id)
            frontier.append(child.project_id)
    return ids


async def _episode_entries(
    episodic: object | None,
    *,
    principal_id: str,
    agent_id: str,
    workspace_id: str,
    limit: int,
    projects: object,
) -> list[EpisodeContextEntry]:
    """Workspace-partitioned, provenance-carrying episodic entries.

    The read is answered for the owning Agent and the acting principal —
    there is no ambient visibility — and partitioned by the requested
    Workspace: one bounded read per Project in the Workspace's canonical
    Project tree, so a principal who belongs to two Workspaces never sees
    the other Workspace's history. An episode that cannot attribute itself
    to a Project in *this* Workspace's tree stays out, as does one that
    cannot name the execution that stored it (ADR-090226-9c3f). Without a
    composed episodic store there are no episode entries; the context
    degrades to the Goal records rather than inventing memories.
    """
    if episodic is None:
        return []
    if not hasattr(episodic, "list_by_scope"):
        raise TypeError(
            "episodic must be a canonical maistro EpisodicStore "
            "(scope-filtered reads are required; there is no ambient visibility)"
        )
    project_ids = await _workspace_project_ids(projects, workspace_id)
    # Elements are the store's own typed records (EpisodicMemory); the store
    # itself is an object-typed seam, so the page reads as Any here.
    memories: list[Any] = []
    seen: set[str] = set()
    from maistro.memory.scopes import MemoryAccess

    for project_id in project_ids:
        page = await episodic.list_by_scope(
            access=MemoryAccess(
                agent_id=agent_id,
                principal_id=principal_id,
                project_id=project_id,
            ),
            limit=limit,
        )
        for memory in page:
            if not memory.run_id:
                continue
            if memory.memory_id in seen:
                continue
            seen.add(memory.memory_id)
            memories.append(memory)
            if len(memories) >= limit:
                break
        if len(memories) >= limit:
            break
    return [
        EpisodeContextEntry(
            memory_id=memory.memory_id,
            run_id=memory.run_id,
            node_run_id=memory.node_run_id,
            attempt_id=memory.attempt_id,
            tier=memory.tier.value,
            content=memory.content,
            created_at=memory.created_at,
        )
        for memory in memories
    ]


async def temporal_self_context(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    agent_id: str,
    workspace_id: str,
    episodic: object | None = None,
    projects: object | None = None,
    goal_limit: int = GOAL_LIMIT,
    episode_limit: int = EPISODE_LIMIT,
) -> TemporalSelfContext:
    """Reconstruct the Workspace's temporal self-context from records.

    Derivation, not recollection: Goal entries come from the seam's
    authorized reads of this Agent's Goals and their current revision,
    transition entries from the recorded mutation history, episode entries
    from scope-filtered episodic reads partitioned by this Workspace's
    canonical Project tree, each carrying producing-Run provenance. A context
    derived here can be handed to cognition and, when it matters,
    re-verified against the same records.
    """
    _require_seam(goals)
    _require_text(principal_id, "principal_id")
    _require_text(agent_id, "agent_id")
    _require_text(workspace_id, "workspace_id")
    found = await goals.list_goals(workspace_id, principal_id=principal_id, limit=goal_limit)
    goal_entries: list[GoalContextEntry] = []
    transition_entries: list[GoalTransitionEntry] = []
    for goal in (g for g in found if g.agent_id == agent_id):
        revisions = await goal_revisions(goals, principal_id=principal_id, goal_id=goal.goal_id)
        current = next((r for r in revisions if r.revision == goal.current_revision), None)
        if current is None:
            raise UnverifiableSelfContextError(
                [
                    f"goal {goal.goal_id}: current revision "
                    f"{goal.current_revision} is not in the revision chain"
                ]
            )
        goal_entries.append(
            GoalContextEntry(
                goal_id=goal.goal_id,
                workspace_id=goal.workspace_id,
                project_id=goal.project_id,
                agent_id=goal.agent_id,
                status=goal.status,
                revision=current.revision,
                desired_state=current.desired_state,
                author=current.author,
                revision_recorded_at=current.created_at,
                goal_created_at=goal.created_at,
            )
        )
        for record in await goal_transitions(
            goals, principal_id=principal_id, goal_id=goal.goal_id
        ):
            transition_entries.append(
                GoalTransitionEntry(
                    goal_id=record.goal_id,
                    kind=record.kind.value,
                    actor=record.actor,
                    revision=record.revision,
                    at=record.at,
                    from_status=record.from_status,
                    to_status=record.to_status,
                )
            )
    return TemporalSelfContext(
        workspace_id=workspace_id,
        derived_at=datetime.now(UTC),
        goals=tuple(goal_entries),
        transitions=tuple(transition_entries),
        episodes=tuple(
            await _episode_entries(
                episodic,
                principal_id=principal_id,
                agent_id=agent_id,
                workspace_id=workspace_id,
                limit=episode_limit,
                projects=projects,
            )
        ),
        goal_limit=goal_limit,
        episode_limit=episode_limit,
    )


def _describe_goal(entry: GoalContextEntry) -> str:
    """The audit-facing one-line meaning of a Goal entry."""
    return (
        f"goal {entry.goal_id} ({entry.workspace_id}/{entry.project_id}, agent "
        f"{entry.agent_id}, status {entry.status}, rev {entry.revision} by "
        f"{entry.author}, desired {entry.desired_state!r}, revision recorded "
        f"{entry.revision_recorded_at.isoformat()}, goal created "
        f"{entry.goal_created_at.isoformat()})"
    )


def _describe_transition(entry: GoalTransitionEntry) -> str:
    """The audit-facing one-line meaning of a recorded transition."""
    return (
        f"transition of goal {entry.goal_id} ({entry.kind} at "
        f"{entry.at.isoformat()} by {entry.actor} at rev {entry.revision}, "
        f"{entry.from_status} -> {entry.to_status})"
    )


def _describe_episode(entry: EpisodeContextEntry) -> str:
    """The audit-facing one-line meaning of an episode entry."""
    return (
        f"episode {entry.memory_id} (produced by run {entry.run_id}, node "
        f"{entry.node_run_id}, attempt {entry.attempt_id}, tier {entry.tier}, "
        f"at {entry.created_at.isoformat()}: {entry.content!r})"
    )


async def verify_temporal_self_context(
    goals: ScopedGoalStore,
    *,
    principal_id: str,
    agent_id: str,
    candidate: TemporalSelfContext,
    episodic: object | None = None,
    projects: object | None = None,
) -> None:
    """Accept the candidate only when the records reproduce it exactly.

    Re-derives the context for the candidate's claimed Workspace through
    the authorized seam — with derivation windows at least as wide as the
    candidate's counts, so verification judges content, not window size —
    and refuses any divergence: entries the records never held, records the
    candidate omitted, entries that changed, and episodes without
    producing-Run provenance. A verified context is a point-in-time claim:
    after the records move, re-derive instead of re-verifying.
    """
    if not isinstance(candidate, TemporalSelfContext):
        raise UnverifiableSelfContextError(
            ["the candidate is not a TemporalSelfContext reconstruction"]
        )
    reasons: list[str] = []
    if not provenance_carried(candidate):
        reasons.extend(
            f"episode {entry.memory_id}: no producing-Run provenance (ADR-090226-9c3f)"
            for entry in candidate.episodes
            if not entry.run_id
        )
    try:
        current = await temporal_self_context(
            goals,
            principal_id=principal_id,
            agent_id=agent_id,
            workspace_id=candidate.workspace_id,
            episodic=episodic,
            projects=projects,
            # Reproduce the candidate's derivation windows: filtering
            # (agent match, provenance) happens after limiting, so entry
            # counts understate the windows the records were read with.
            goal_limit=max(GOAL_LIMIT, candidate.goal_limit, len(candidate.goals)),
            episode_limit=max(EPISODE_LIMIT, candidate.episode_limit, len(candidate.episodes)),
        )
    except GoalNotVisible:
        raise UnverifiableSelfContextError(
            [
                "every claimed entry is unverifiable: the claimed Workspace "
                "is not readable through the authorized Goal seam"
            ]
        ) from None
    reasons.extend(
        _diff(
            candidate.goals,
            current.goals,
            describe=_describe_goal,
            forged="no canonical Goal record reproduces this entry",
            omitted="canonical Goal record omitted from the summary",
        )
    )
    reasons.extend(
        _diff(
            candidate.transitions,
            current.transitions,
            describe=_describe_transition,
            forged="no recorded transition reproduces this entry",
            omitted="recorded transition omitted from the summary",
        )
    )
    reasons.extend(
        _diff(
            candidate.episodes,
            current.episodes,
            describe=_describe_episode,
            forged="no provenance-carrying episodic record reproduces this entry",
            omitted="provenance-carrying episodic record omitted from the summary",
        )
    )
    if reasons:
        reasons.append(
            f"candidate derived at {candidate.derived_at.isoformat()}, fresh "
            f"derivation ran at {current.derived_at.isoformat()}"
        )
        raise UnverifiableSelfContextError(reasons)


def _diff(
    candidate_entries: Sequence[_ContextEntryT],
    current_entries: Sequence[_ContextEntryT],
    *,
    describe: Callable[[_ContextEntryT], str],
    forged: str,
    omitted: str,
) -> list[str]:
    """Multiset difference between a candidate and a fresh derivation.

    An extra entry (in the candidate, not the records) is forged or foreign;
    a missing entry (in the records, not the candidate) is an omission.
    Multiset, not set: repeated identical entries are differences too.
    """
    extra = Counter(candidate_entries) - Counter(current_entries)
    missing = Counter(current_entries) - Counter(candidate_entries)
    reasons = [f"{describe(entry)}: {forged}" for entry in extra.elements()]
    reasons.extend(f"{describe(entry)}: {omitted}" for entry in missing.elements())
    return reasons


__all__ = [
    "EPISODE_LIMIT",
    "GOAL_LIMIT",
    "REVISION_AUTHOR",
    "EpisodeContextEntry",
    "GoalContextEntry",
    "GoalTransitionEntry",
    "TemporalSelfContext",
    "UnverifiableSelfContextError",
    "active_goals",
    "close_goal",
    "ensure_cognitive_persistence_enabled",
    "goal_revisions",
    "goal_transitions",
    "hold_goal",
    "provenance_carried",
    "read_goal",
    "revise_goal",
    "temporal_self_context",
    "verify_temporal_self_context",
]
