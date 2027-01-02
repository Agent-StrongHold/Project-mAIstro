"""Fence service composition — mint revisions, derive gate evidence, settle.

The durable stores take a fence decision with its revisions already minted
(:func:`stores.redirect_record`) and its gate evidence already derived. This
module is the composition layer that does that work through the revisions'
canonical owners before requesting the durable write, so no caller can
redirect to a revision nobody minted or accept on gate evidence nobody
scored:

- **Goal lineage** moves through the :class:`GoalRevisionRedirector` port.
  Canonical Goal persistence (#458) implements the port; the in-memory
  implementation here is a boot/test stand-in that keeps the fence from
  owning Goal identity storage.
- **Rubric revisions** are minted by the caller's ``RubricStore``
  (:mod:`maistro.projects.rubric_store`) through the structural
  :class:`RubricReviser` protocol — a redirect-rubric rebinds scoring to the
  *same* Goal revision, and a redirect-goal re-binds the Rubric onto the new
  Goal revision, both as new immutable revisions.
- **CreativeBrief versions** are projected counters on the Run's binding
  until #774's durable brief surface lands; a redirect bumps the version and
  never touches Goal or Rubric identity.
- **Accept evidence** is derived from the Run's persisted eval records via
  :func:`maistro.runs.eval.eval_summary` — never from caller-asserted UI
  state. A failing gate therefore cannot be accepted without the recorded
  rationale the decision model demands, and accept still grants no
  Capability.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from maistro.runs.eval import eval_summary
from maistro.runs.fence import (
    FenceError,
    FenceRedirectTarget,
    brief_version_at_least,
)

from .hitl import HitlAuthorization, require_hitl_authorization
from .stores import fence_binding, require_answerable_fence
from .types import DurableRunRecord


class GoalRevisionRedirector(Protocol):
    """The Goal-lineage port a redirect-goal mints through (#458 seam).

    Implementations may be synchronous (the boot/test stand-in below) or
    asynchronous; the plan awaits either through :func:`mint_goal_revision`.
    The canonical implementation is
    :class:`~maistro.graph.durable_runs.goal_lineage.GoalStoreLineage` over
    ``maistro.goals.GoalStore``.
    """

    def mint_revision(
        self,
        goal_id: str,
        *,
        prior_revision: int,
        workspace_id: str,
        project_id: str,
    ) -> int:
        """Mint and publish the next live revision of ``goal_id``."""
        ...


class InMemoryGoalRevisionRedirector:
    """Boot/test Goal-lineage stand-in.

    Deliberately minimal: it answers exactly the redirect question — what is
    the next live revision of this Goal in this Project — and never becomes a
    Goal store. Production wires
    :class:`~maistro.graph.durable_runs.goal_lineage.GoalStoreLineage` over the
    canonical ``maistro.goals.GoalStore`` instead; this stand-in is for boots
    and tests that have no Goal store in scope.
    """

    def __init__(self) -> None:
        self._goals: dict[tuple[str, int], tuple[str, str]] = {}

    def register_goal(
        self, goal_id: str, *, revision: int, workspace_id: str, project_id: str
    ) -> None:
        """Publish one live Goal revision (test/boot helper)."""
        if revision < 1:
            raise ValueError("goal revisions start at 1")
        self._goals[(goal_id, revision)] = (workspace_id, project_id)

    def mint_revision(
        self,
        goal_id: str,
        *,
        prior_revision: int,
        workspace_id: str,
        project_id: str,
    ) -> int:
        if self._goals.get((goal_id, prior_revision)) != (workspace_id, project_id):
            raise FenceError(
                f"goal {goal_id!r} revision {prior_revision} is not live in "
                f"workspace={workspace_id!r} project={project_id!r}; a redirect-goal "
                "mints from a live revision"
            )
        next_revision = prior_revision + 1
        self._goals[(goal_id, next_revision)] = (workspace_id, project_id)
        return next_revision


async def mint_goal_revision(
    goals: GoalRevisionRedirector,
    goal_id: str,
    *,
    prior_revision: int,
    workspace_id: str,
    project_id: str,
) -> int:
    """Mint through a redirect port that may be sync (the boot stand-in) or
    async (the canonical ``GoalStoreLineage`` over ``maistro.goals``)."""
    minted: Any = goals.mint_revision(
        goal_id,
        prior_revision=prior_revision,
        workspace_id=workspace_id,
        project_id=project_id,
    )
    if inspect.isawaitable(minted):
        minted = await minted
    return int(minted)


@runtime_checkable
class RubricReviser(Protocol):
    """The subset of ``RubricStore`` a fence redirect needs."""

    async def get(self, rubric_id: str) -> Any | None:
        """Latest revision of a Rubric, or ``None``."""
        ...

    async def get_revision(self, rubric_id: str, revision: int) -> Any | None:
        """One exact revision, or ``None``. Historical revisions stay readable."""
        ...

    async def update_dimensions(
        self,
        rubric_id: str,
        *,
        dimensions: list[Any],
        goal_revision: int | None = None,
    ) -> Any:
        """Mint the next immutable revision, bound to ``goal_revision``."""
        ...


@dataclass(frozen=True)
class _RedirectPlan:
    new_goal_revision: int | None
    new_rubric_revision: int | None
    new_brief_version: int | None


async def _plan_redirect(
    record: DurableRunRecord,
    *,
    target: FenceRedirectTarget,
    binding: dict[str, Any],
    goals: GoalRevisionRedirector | None,
    rubrics: RubricReviser | None,
    dimensions: list[Any] | None,
) -> _RedirectPlan:
    """Mint the revisions one redirect target implies — and only those."""
    if target is FenceRedirectTarget.GOAL:
        if goals is None:
            raise FenceError("redirect-goal requires a GoalRevisionRedirector")
        if rubrics is None:
            raise FenceError("redirect-goal re-binds the Rubric and requires a RubricReviser")
        new_goal = await mint_goal_revision(
            goals,
            str(binding["goal_id"]),
            prior_revision=int(binding["goal_revision"]),
            workspace_id=record.run.workspace_id,
            project_id=record.run.project_id,
        )
        current = await rubrics.get(str(binding["rubric_id"]))
        if current is None:
            raise FenceError(f"no rubric {binding['rubric_id']!r} to re-bind")
        revised = await rubrics.update_dimensions(
            str(binding["rubric_id"]),
            dimensions=list(dimensions) if dimensions is not None else list(current.dimensions),
            goal_revision=new_goal,
        )
        return _RedirectPlan(
            new_goal_revision=new_goal,
            new_rubric_revision=int(revised.revision),
            new_brief_version=brief_version_at_least(int(binding.get("brief_version", 1))),
        )
    if target is FenceRedirectTarget.RUBRIC:
        if rubrics is None:
            raise FenceError("redirect-rubric requires a RubricReviser")
        current = await rubrics.get(str(binding["rubric_id"]))
        if current is None:
            raise FenceError(f"no rubric {binding['rubric_id']!r} to revise")
        revised = await rubrics.update_dimensions(
            str(binding["rubric_id"]),
            dimensions=list(dimensions) if dimensions is not None else list(current.dimensions),
            # Pin to THIS Run's Goal revision. Scoring changed, not the outcome;
            # inheriting the Rubric's latest binding could pick up a newer Goal
            # revision minted by another Run's redirect on a shared Rubric.
            goal_revision=int(binding["goal_revision"]),
        )
        return _RedirectPlan(
            new_goal_revision=None,
            new_rubric_revision=int(revised.revision),
            new_brief_version=None,
        )
    # BRIEF: creative guidance only — Goal and Rubric identity untouched.
    return _RedirectPlan(
        new_goal_revision=None,
        new_rubric_revision=None,
        new_brief_version=brief_version_at_least(int(binding.get("brief_version", 1))),
    )


async def redirect_fence(
    store: Any,
    run_id: str,
    node_id: str,
    *,
    target: FenceRedirectTarget | str,
    authorization: HitlAuthorization,
    goals: GoalRevisionRedirector | None = None,
    rubrics: RubricReviser | None = None,
    dimensions: list[Any] | None = None,
    at: datetime | None = None,
    workspace_id: str | None = None,
) -> DurableRunRecord:
    """Mint the target's revisions through their owners, then redirect the fence.

    The durable store still validates everything (:func:`stores.redirect_record`):
    exactly the target's revisions moved, the waiting NodeRun is resolved toward
    the new eligibility, and no prior revision is rewritten.
    """
    target_kind = target if isinstance(target, FenceRedirectTarget) else FenceRedirectTarget(target)
    record = await store.get(run_id)
    if record is None:
        raise KeyError(f"no such run: {run_id!r}")
    # Authorize and validate the fence BEFORE minting anything. _plan_redirect
    # publishes live Goal/Rubric revisions through their canonical owners, so
    # a denied caller, an elapsed deadline, or a node that is not a waiting
    # HITL fence must be refused first — a redirect that later fails at the
    # durable write must not have already moved canonical state. The durable
    # write re-checks both under its own lock (the authoritative pass, with
    # one-use evidence consumed there, not here); this is the pre-mint gate.
    require_hitl_authorization(authorization)
    if not await authorization.permits(record.run.workspace_id, consume_evidence=False):
        raise KeyError(f"run {run_id!r} is outside the authorized Workspace")
    require_answerable_fence(record, node_id, at=at)
    binding = fence_binding(record)
    plan = await _plan_redirect(
        record,
        target=target_kind,
        binding=binding,
        goals=goals,
        rubrics=rubrics,
        dimensions=dimensions,
    )
    settled: DurableRunRecord = await store.redirect_hitl(
        run_id,
        node_id,
        target=target_kind.value,
        authorization=authorization,
        at=at,
        workspace_id=workspace_id,
        new_goal_revision=plan.new_goal_revision,
        new_rubric_revision=plan.new_rubric_revision,
        new_brief_version=plan.new_brief_version,
    )
    return settled


async def park_fence(
    store: Any,
    run_id: str,
    node_id: str,
    *,
    authorization: HitlAuthorization,
    note: str = "",
    at: datetime | None = None,
    workspace_id: str | None = None,
) -> DurableRunRecord:
    """Record a park — the hold verb — through the canonical store.

    Park mints no revisions and derives no gate evidence, so unlike
    :func:`redirect_fence` and :func:`accept_fence` there is nothing to
    compose: this is the shared entry callers use so all three fence verbs
    go through one surface. Everything that makes park safe is the durable
    write's own rule — the waiting NodeRun evidence, the loop binding, and
    the #737 deadline (which park neither extends nor defuses). The Run
    stays waiting on the same NodeRun; resuming it remains a later decision
    on the same Run, never a new explore.
    """
    parked: DurableRunRecord = await store.park_hitl(
        run_id,
        node_id,
        authorization=authorization,
        note=note,
        at=at,
        workspace_id=workspace_id,
    )
    return parked


async def accept_fence(
    store: Any,
    run_id: str,
    node_id: str,
    *,
    authorization: HitlAuthorization,
    rubrics: RubricReviser,
    run_store: Any,
    rationale: str = "",
    at: datetime | None = None,
    workspace_id: str | None = None,
) -> DurableRunRecord:
    """Derive the Rubric gate from persisted eval evidence, then accept.

    ``gate_passed`` and ``failing_dimensions`` come from the Run's own eval
    records at the binding's exact Rubric revision. A caller — including a UI
    — cannot assert a passing gate the records do not show, and a failing
    gate cannot pass the decision model without a recorded rationale.
    """
    record = await store.get(run_id)
    if record is None:
        raise KeyError(f"no such run: {run_id!r}")
    binding = fence_binding(record)
    rubric_id = str(binding["rubric_id"])
    rubric_revision = int(binding["rubric_revision"])
    # Derive the dimension set from the bound snapshot, not the latest
    # revision: a Rubric revised since the Run was bound must neither hide a
    # failing dimension (accept-without-rationale hole) nor block on
    # dimensions the Run was never scored against.
    bound = await rubrics.get_revision(rubric_id, rubric_revision)
    if bound is None:
        raise FenceError(
            f"no rubric revision {rubric_revision!r} of {rubric_id!r} to cite on accept"
        )
    summary = await eval_summary(
        run_store,
        run_id,
        rubric_id=rubric_id,
        rubric_revision=rubric_revision,
        dimension_ids=[dimension.id for dimension in bound.dimensions],
    )
    # A dimension with no passing record — failed OR unscored — did not pass.
    # "Complete and green" is the only thing that accepts without a cited
    # override, so a UI cannot assert a passing gate the records never showed.
    not_passed = tuple(sorted(set(summary.failed_dimensions) | set(summary.missing_dimensions)))
    settled: DurableRunRecord = await store.accept_hitl(
        run_id,
        node_id,
        gate_passed=summary.passed,
        failing_dimensions=not_passed,
        authorization=authorization,
        rationale=rationale,
        at=at,
        workspace_id=workspace_id,
    )
    return settled


__all__ = [
    "GoalRevisionRedirector",
    "InMemoryGoalRevisionRedirector",
    "RubricReviser",
    "accept_fence",
    "park_fence",
    "redirect_fence",
]
