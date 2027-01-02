"""Canonical Goal lineage for the fence — ``maistro.goals`` as the one authority.

A redirect-goal decision mints a new Goal revision through a
:class:`~maistro.graph.durable_runs.fence.GoalRevisionRedirector`. Until the
canonical Goal store landed that port was answered only by boot/test
stand-ins, so "a redirect-goal mints a new Goal revision" was never proven
against a revision catalog anyone could look up.

:class:`GoalStoreLineage` is the production adapter: it implements the
fence's redirect port over the real ``maistro.goals.GoalStore``
(:meth:`GoalStore.append_revision`, compare-and-set on the Run's bound
revision) and, from the *same* store, answers the synchronous
:class:`~maistro.projects.rubric_store.GoalRevisionCatalog` liveness seam the
Rubric store checks through. The store is the authority —
:meth:`GoalStore.list_goal_revisions` is the catalog a reviewer reads; the
snapshot index kept here is a read-through view of chain entries the store
already returned, never a second Goal store, and nothing is indexed that the
store did not answer with.

Scope rules (slice #2959 / epic #789 M7-A5): the adapter mints no identity
scheme of its own — the Goal id is unchanged, the new revision is the
store's next pointer — and it refuses to mint from a revision that is not the
Goal's live one, so a stale Run cannot drag a Goal backwards.
"""

from __future__ import annotations

from maistro.goals.model import Goal, GoalRevisionConflict, GoalRevisionDraft
from maistro.goals.store import GoalStore
from maistro.projects.rubric_store import GoalRevisionSnapshot
from maistro.runs.fence import FenceError

__all__ = ["GoalStoreLineage"]


class GoalStoreLineage:
    """``maistro.goals.GoalStore`` as the fence's Goal-lineage port.

    Serves both sync seams from one canonical chain:

    - ``mint_revision`` (async; :class:`GoalRevisionRedirector`) appends the
      configured ``draft`` through :meth:`GoalStore.append_revision` and
      returns the store's new pointer;
    - ``resolve`` (:class:`~maistro.projects.rubric_store.GoalRevisionCatalog`)
      answers liveness from the chain the store has already returned.

    Call :meth:`adopt` for every Goal the loop will bind *before* the Rubric
    store creates against it, so revision 1 is indexed from the store rather
    than asserted by the caller.
    """

    def __init__(self, goals: GoalStore, *, draft: GoalRevisionDraft) -> None:
        self._goals = goals
        self._draft = draft
        self._live: dict[tuple[str, int], GoalRevisionSnapshot] = {}

    async def adopt(self, *goal_ids: str) -> None:
        """Index each Goal's canonical revision chain from the store."""
        for goal_id in goal_ids:
            goal = await self._goals.get_goal(goal_id)
            if goal is None:
                raise FenceError(f"no goal {goal_id!r} to adopt")
            await self._reindex(goal)

    def resolve(self, goal_id: str, goal_revision: int) -> GoalRevisionSnapshot | None:
        """The snapshot if that exact Goal revision is live, else ``None``."""
        return self._live.get((goal_id, goal_revision))

    async def mint_revision(
        self,
        goal_id: str,
        *,
        prior_revision: int,
        workspace_id: str,
        project_id: str,
    ) -> int:
        """Append and publish the next live revision of ``goal_id``.

        Refused, minting nothing, when the Run's bound revision is not live in
        the Run's scope or is no longer the Goal's current pointer.
        """
        goal = await self._goals.get_goal(goal_id)
        if goal is None:
            raise FenceError(
                f"goal {goal_id!r} does not exist; a redirect-goal mints from a live revision"
            )
        # Pick up revisions other Runs may have minted since adoption, so the
        # Rubric store's liveness check below sees the chain as it is now.
        await self._reindex(goal)
        live = self._live.get((goal_id, prior_revision))
        if live is None or live.workspace_id != workspace_id or live.project_id != project_id:
            raise FenceError(
                f"goal {goal_id!r} revision {prior_revision} is not live in "
                f"workspace={workspace_id!r} project={project_id!r}; a redirect-goal "
                "mints from a live revision"
            )
        if goal.current_revision != prior_revision:
            raise FenceError(
                f"goal {goal_id!r} sits at revision {goal.current_revision}; a redirect-goal "
                f"mints from the live revision, not {prior_revision}"
            )
        try:
            updated = await self._goals.append_revision(
                goal_id, self._draft, expected_revision=prior_revision
            )
        except GoalRevisionConflict as exc:
            raise FenceError(
                f"goal {goal_id!r} moved to revision {exc.current_revision} while the fence "
                f"was deciding against revision {exc.expected_revision}; nothing was minted"
            ) from exc
        self._index(updated, updated.current_revision)
        return updated.current_revision

    async def _reindex(self, goal: Goal) -> None:
        for revision in await self._goals.list_goal_revisions(goal.goal_id):
            self._index(goal, revision.revision)

    def _index(self, goal: Goal, revision: int) -> None:
        self._live[(goal.goal_id, revision)] = GoalRevisionSnapshot(
            goal_id=goal.goal_id,
            goal_revision=revision,
            workspace_id=goal.workspace_id,
            project_id=goal.project_id,
        )
