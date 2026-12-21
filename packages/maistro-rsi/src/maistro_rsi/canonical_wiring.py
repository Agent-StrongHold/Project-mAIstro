"""Production wiring for RSI's canonical adapters (#50, epic #552).

``canonical_provenance`` and ``work_source`` are the consumption seams, but a
seam only reachable through test injection is built-but-never-wired: before
this module every RSI console entry point (``maistro-rsi``,
``maistro-rsi-autorun``, ``maistro-rsi-campaign``) ran cycles under RSI-private
identities and consumed no work source at all. The ``maistro-rsi-autorun`` CLI
adopts it through ``--workspace`` (its cycles then claim and settle generic
backlog work under canonical identity); the other entry points and in-process
drivers adopt it through the same factory, and it composes nothing new:

* **Execution identity** comes from the canonical spine stores selected the way
  ``maistro.runs.wiring`` selects them — durable SQLite when the operator
  names a state database, in-memory otherwise — so an RSI Run is filed in the
  Workspace's real Root Project by the real RunStore, never in an RSI ledger.
* **Work source** is the generic :class:`BacklogStore` behind the authorized
  :class:`AgentBacklogSurface`. The interim root ``BACKLOG.md`` enters through
  ``maistro.backlog.cutover.import_document`` — the #102 cutover's own import
  seam — so the Markdown authority and the later DB authority are consumed
  through the *same* store and surface; RSI never parses the file itself.
* **Authorization** is the embedder's decision the surface requires, answered
  from Workspace membership (``can_use`` reads, ``can_contribute`` claims and
  writes) — the existing Workspace owners' rule, fail-closed for a stranger.
  The factory grants nothing: a Workspace is only bootstrapped with the actor
  as its owner when it does not exist yet, which is the creator-is-owner rule
  the Workspace store already applies and the same priming the spine does for
  its default Workspace.

Nothing here schedules, executes, retries, or owns a Goal: the canonical
``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine and the persistent
Workspace Agent (#804) are untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from maistro.backlog.agent_surface import AgentBacklogSurface, Authorize, Role
from maistro.backlog.cutover import import_document
from maistro.backlog.prereq_gate import InMemoryPrereqGate, PrereqGateStore
from maistro.backlog.prerequisites import PrerequisiteCoordinator
from maistro.backlog.store import BacklogStore, InMemoryBacklogStore
from maistro.projects.scope_store import InMemoryProjectScopeStore, ProjectScopeStore
from maistro.runs.store import InMemoryRunStore, RunStore
from maistro.workspaces.backlog_history import BacklogHistoryStore, InMemoryBacklogHistoryStore
from maistro.workspaces.store import InMemoryWorkspaceStore, WorkspaceStore
from maistro_rsi.canonical_provenance import RsiCycleProvenance
from maistro_rsi.work_source import RsiWorkSource

logger = structlog.get_logger()

__all__ = [
    "CanonicalRsiAdapters",
    "CanonicalWiringError",
    "membership_authorizer",
    "wire_canonical_rsi",
]


class CanonicalWiringError(RuntimeError):
    """The canonical adapters could not be wired for the requested scope."""


@dataclass(frozen=True)
class CanonicalRsiAdapters:
    """The wired adapters plus the stores they were built on.

    ``run_store``, ``backlog_store`` and ``workspaces`` are exposed so a caller
    (and a test) can read the canonical trail — Runs, claims, memberships —
    back from the same stores the adapters wrote to, instead of trusting the
    adapters' own account.
    """

    provenance: RsiCycleProvenance
    work_source: RsiWorkSource
    run_store: RunStore
    backlog_store: BacklogStore
    #: The dedupe coordinator over the same work source: discovered shared
    #: prerequisites become one claimable item with wakes over shared
    #: evidence (#3104). Exposed for the same read-back-from-the-stores
    #: reason as ``backlog_store``.
    prerequisites: PrerequisiteCoordinator
    workspaces: WorkspaceStore
    connections: tuple[Any, ...] = ()

    async def aclose(self) -> None:
        """Close every connection the wiring opened (a no-op in memory)."""
        for conn in self.connections:
            await conn.close()


def membership_authorizer(workspaces: WorkspaceStore) -> Authorize:
    """The embedder's ``authorize`` decision for RSI: Workspace membership.

    Maps the membership the Workspace store already holds onto the surface's
    roles: an owner may do everything, a contributor may claim and write,
    a plain member may only read, and a stranger gets ``None`` so the surface
    answers with not-found semantics. This adds no authorization path — it is
    the one Workspace rule (``WorkspaceMembership.can_use`` /
    ``can_contribute`` / ``can_administer``) read for one actor.
    """

    async def authorize(actor: str, workspace_id: str, action: str) -> Role | None:
        if not actor.strip():
            return None
        membership = await workspaces.get_membership(workspace_id, user_id=actor)
        if membership is None:
            return None
        if membership.can_administer:
            return "owner"
        if membership.can_contribute:
            return "editor"
        # Any member may read: ``can_use`` is True for every membership, so the
        # member role maps to the surface's read-only role.
        return "viewer"

    return authorize


async def _open(path: Path) -> Any:
    import aiosqlite

    return await aiosqlite.connect(str(path))


async def wire_canonical_rsi(
    *,
    workspace_id: str,
    actor: str,
    state_db: Path | str | None = None,
    backlog_md: Path | str | None = None,
) -> CanonicalRsiAdapters:
    """Wire canonical provenance and the generic work source for one scope.

    ``workspace_id`` is the Workspace the campaign's Runs are filed in and
    whose backlog it draws work from; its Root Project is created or returned
    by the Project scope store (the spine's own eager-Root rule). ``actor``
    is the principal the campaign is attributable to and the membership its
    authorization is read from. ``state_db`` selects the durable SQLite
    stores (Projects, Runs, Workspaces, BacklogItems, history) on one file;
    ``None`` wires the in-memory references, loudly, for a smoke run.

    ``backlog_md`` imports the interim root ``BACKLOG.md`` through the #102
    cutover's import seam into ``workspace_id`` before the first selection, so
    a pre-cutover campaign and a post-cutover one read the same rows through
    the same surface. Importing never flips authority.
    """
    if not workspace_id.strip():
        raise CanonicalWiringError("workspace_id must be a non-empty string")
    if not actor.strip():
        raise CanonicalWiringError("actor must be a non-empty string")
    workspace_id = workspace_id.strip()
    actor = actor.strip()

    connections: list[Any] = []
    if state_db is not None:
        path = Path(state_db)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Four connections, as the container opens them: the spine's shared
        # one, and the backlog, history, and prerequisite-gate stores' own,
        # because each holds a ``BEGIN IMMEDIATE`` across a read-then-write
        # that a sibling's commit on a shared connection would land inside
        # (#327, #1199).
        # Register cleanup as each connection opens: any failure before the
        # adapters are returned must close what was opened, or a retried
        # initialization in a long-lived process leaks connections.
        spine_conn = await _open(path)
        connections.append(spine_conn)
        backlog_conn = await _open(path)
        connections.append(backlog_conn)
        history_conn = await _open(path)
        connections.append(history_conn)
        prereq_conn = await _open(path)
        connections.append(prereq_conn)

    try:
        if state_db is not None:
            from maistro.backlog.prereq_gate_sqlite import SqlitePrereqGate
            from maistro.backlog.sqlite_store import SqliteBacklogStore
            from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
            from maistro.runs.sqlite_store import SqliteRunStore
            from maistro.workspaces.backlog_history.sqlite_store import (
                SqliteBacklogHistoryStore,
            )
            from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

            # The durable stores are concrete until the adapters read through
            # them: schema creation is a durable-store concern the cross-backend
            # Protocol types deliberately do not carry, so the calls stay on the
            # SQLite instances -- exactly as ``maistro.runs.wiring``'s spine
            # selector and the workspace/backlog/history wirings do -- and only
            # the wired result is handed to the cross-backend-typed adapters.
            sqlite_projects = SqliteProjectScopeStore(spine_conn)
            await sqlite_projects.ensure_schema()
            sqlite_runs = SqliteRunStore(spine_conn, project_store=sqlite_projects)
            await sqlite_runs.ensure_schema()
            sqlite_workspaces = SqliteWorkspaceStore(spine_conn, project_store=sqlite_projects)
            await sqlite_workspaces.ensure_schema()
            sqlite_backlog = SqliteBacklogStore(backlog_conn)
            await sqlite_backlog.ensure_schema()
            sqlite_prereq_gate = SqlitePrereqGate(prereq_conn)
            await sqlite_prereq_gate.ensure_schema()
            sqlite_history = SqliteBacklogHistoryStore(history_conn)
            await sqlite_history.ensure_schema()

            projects: ProjectScopeStore = sqlite_projects
            runs: RunStore = sqlite_runs
            workspaces: WorkspaceStore = sqlite_workspaces
            backlog: BacklogStore = sqlite_backlog
            prereq_gate: PrereqGateStore = sqlite_prereq_gate
            history: BacklogHistoryStore = sqlite_history
        else:
            await logger.awarning(
                "rsi_canonical_wiring_ephemeral",
                detail="no state_db: canonical Runs and backlog claims are in-process and lost on exit",
            )
            projects = InMemoryProjectScopeStore()
            runs = InMemoryRunStore(project_store=projects)
            workspaces = InMemoryWorkspaceStore(project_store=projects)
            backlog = InMemoryBacklogStore()
            prereq_gate = InMemoryPrereqGate()
            history = InMemoryBacklogHistoryStore()

        if await workspaces.get(workspace_id) is None:
            # Bootstrap, not a grant: the Workspace store's creator-is-owner rule
            # is what gives the actor its membership, and its ``create`` provisions
            # the Root Project in the same step (the bound Project store refuses a
            # Root for a Workspace it cannot see). A Workspace that already exists
            # is never touched here.
            await workspaces.create(
                creator_user_id=actor,
                name=workspace_id,
                workspace_id=workspace_id,
            )
        # Idempotent: returns the Root the Workspace's creation already made.
        root = await projects.create_root(workspace_id)

        if backlog_md is not None:
            text = Path(backlog_md).read_text(encoding="utf-8")
            await import_document(backlog, text, workspace_id=workspace_id)

        surface = AgentBacklogSurface(backlog, membership_authorizer(workspaces))
        provenance = RsiCycleProvenance(runs, workspace_id=workspace_id, project_id=root.project_id)
        prerequisites = PrerequisiteCoordinator(backlog, prereq_gate)
        work_source = RsiWorkSource(
            surface,
            history=history,
            backlog_store=backlog,
            prerequisites=prerequisites,
            project_id=root.project_id,
        )
        return CanonicalRsiAdapters(
            provenance=provenance,
            work_source=work_source,
            run_store=runs,
            backlog_store=backlog,
            prerequisites=prerequisites,
            workspaces=workspaces,
            connections=tuple(connections),
        )
    except BaseException:
        # Unsuccessful initialization: close what was opened and let the error
        # (including cancellation) propagate. Ownership of the connections
        # transfers to the adapter only on success.
        for conn in connections:
            await conn.close()
        raise
