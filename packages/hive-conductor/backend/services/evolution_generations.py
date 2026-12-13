"""Stacked dependent Evolution generations and their cascading approval (#2870).

Evolution generations are dependent canonical Runs: run 2 depends on run 1,
run 3 depends on run 2. The dependency is the canonical ``parent_run_id`` edge
each admitted generation carries, so the stack is derived from canonical state
alone -- never from a second ledger. The stack surfaces to the human as one
decision in Attention / Needs-you (#2828), decided against the shared decision
stream: one record per ``(kind, subject=run_id, revision=cycle)`` ask, the
first decision wins, a rejection reason is retrievable as the correction the
Agent's next turn consumes, and every decision writes an audit event.

Approval semantics (the #2870 decision table):

- **Approve all** approves every undecided generation whose ancestors are all
  approved -- the whole stack, and the Agent continues.
- **Approve 1, 2** approves a prefix; run 3 stays pending until its parent is
  decided.
- **Deny 2** auto-denies run 3 and every undecided descendant; the rejection
  reason rides on each auto-denied record as the correction. Denial cascades
  downward only: denying run 2 leaves run 1 approved.
- A node is approvable only if every ancestor is approved.

Nothing here admits a Run, terminalizes one, or grants a permission: the
stream records and reports decisions; canonical admission and the executor
are untouched.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from maistro.runs.model import Run
from services.decision_stream_registry import DecisionStreamRegistry, get_decision_registry

#: The decision-stream kind every generation approval ask is recorded under.
#: One record per ``(kind, subject=run_id, revision=cycle_number)``; the lane
#: carries the deciding principal for attribution.
GENERATION_DECISION_KIND = "evolution.generation"

#: Decision outcomes a generation node can report.
DECISION_APPROVED = "approved"
DECISION_REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class GenerationNode:
    """One generation Run in the stack, with its derived decision state.

    ``decision`` is ``None`` while the ask is undecided; ``approved`` or
    ``rejected`` once the stream has a record for the node's
    ``(run_id, revision)`` ask. ``approvable`` is the #2870 rule "a node is
    approvable only if every ancestor is approved", evaluated against the
    derived state; ``pending`` marks an undecided node for Attention.
    """

    run_id: str
    parent_run_id: str | None
    cycle_number: int | None
    status: str
    decision: str | None
    approvable: bool
    pending: bool
    depth: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "parent_run_id": self.parent_run_id,
            "cycle_number": self.cycle_number,
            "status": self.status,
            "decision": self.decision,
            "approvable": self.approvable,
            "pending": self.pending,
            "depth": self.depth,
        }


def _generation_revision(run: Run, depth: int) -> str:
    """The artifact revision the decision is bound to: the generation number.

    The cycle number is admitted provenance (``run_canonical_evolution_cycle``
    persists it verbatim), so the revision is stable across processes; a Run
    without one falls back to its chain position, which is still exactly the
    generation it is.
    """
    cycle = run.provenance.get("cycle_number") if isinstance(run.provenance, dict) else None
    try:
        return str(int(cycle))
    except (TypeError, ValueError):
        return str(depth + 1)


class GenerationStack:
    """The stacked dependent generations and the cascading approval over them.

    ``run_reader`` is the canonical read seam (``RunStore.get_run``); the
    stack is derived by walking ``parent_run_id`` edges from the newest
    generation Run, so there is no second ledger to drift. ``registry`` is
    the shared decision stream (#2828); the global registry is the default so
    every surface deciding in-process sees the same records.
    """

    def __init__(
        self,
        *,
        run_reader: Callable[[str], Awaitable[Run | None]],
        registry: DecisionStreamRegistry | None = None,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._run_reader = run_reader
        self._registry = registry if registry is not None else get_decision_registry()
        self._clock = clock or (lambda: datetime.now(UTC).isoformat())

    async def _load_chain(self, newest_run_id: str | None) -> list[Run]:
        """Walk ``parent_run_id`` edges newest → oldest; return oldest → newest."""
        chain: list[Run] = []
        run_id = newest_run_id
        seen: set[str] = set()
        while run_id and run_id not in seen:
            seen.add(run_id)
            run = await self._run_reader(run_id)
            if run is None:
                # A missing ancestor (never expected: parents are admitted
                # before children in the same store) ends the walk honestly
                # at the reachable chain.
                break
            chain.append(run)
            run_id = run.parent_run_id
        chain.reverse()
        return chain

    async def nodes(self, *, newest_run_id: str | None) -> list[GenerationNode]:
        """The stack, oldest generation first, with derived decision state."""
        chain = await self._load_chain(newest_run_id)
        nodes: list[GenerationNode] = []
        for depth, run in enumerate(chain):
            revision = _generation_revision(run, depth)
            record = self._registry.get_decision(GENERATION_DECISION_KIND, run.run_id, revision)
            decision = record.outcome if record is not None else None
            ancestors_approved = all(node.decision == DECISION_APPROVED for node in nodes[:depth])
            nodes.append(
                GenerationNode(
                    run_id=run.run_id,
                    parent_run_id=run.parent_run_id,
                    cycle_number=run.provenance.get("cycle_number")
                    if isinstance(run.provenance, dict)
                    else None,
                    status=run.status.value,
                    decision=decision,
                    # A node is approvable only if every ancestor is approved;
                    # an undecided first generation has no ancestors to clear.
                    approvable=decision is None and ancestors_approved,
                    pending=decision is None,
                    depth=depth,
                )
            )
        return nodes

    async def decide(
        self,
        newest_run_id: str | None,
        run_id: str,
        *,
        approved: bool,
        decider: str,
        reason: str = "",
    ) -> list[GenerationNode]:
        """Record one cascading decision for a generation in the stack.

        An approval requires every ancestor approved (the #2870 approvability
        rule) and records exactly the target ask. A denial auto-denies every
        undecided descendant -- each as its own decision record carrying the
        rejection reason as the Agent's correction -- and leaves every
        ancestor unchanged. An already-decided ask refuses: the first
        decision wins.
        """
        chain = await self._load_chain(newest_run_id)
        target_index = next(
            (index for index, run in enumerate(chain) if run.run_id == run_id), None
        )
        if target_index is None:
            raise KeyError(f"unknown generation run {run_id!r} in the Evolution stack")
        target = chain[target_index]
        revision = _generation_revision(target, target_index)
        if self._registry.get_decision(GENERATION_DECISION_KIND, run_id, revision) is not None:
            raise ValueError(f"generation {run_id!r} was already decided; the first decision wins")

        if approved:
            unapproved_ancestors: list[str] = []
            for ancestor_index, ancestor in enumerate(chain[:target_index]):
                ancestor_record = self._registry.get_decision(
                    GENERATION_DECISION_KIND,
                    ancestor.run_id,
                    _generation_revision(ancestor, ancestor_index),
                )
                if ancestor_record is None or ancestor_record.outcome != DECISION_APPROVED:
                    unapproved_ancestors.append(ancestor.run_id)
            if unapproved_ancestors:
                raise ValueError(
                    f"generation {run_id!r} is not approvable: every ancestor must be "
                    f"approved first (undecided or unapproved: {unapproved_ancestors})"
                )
            self._registry.record_decision(
                lane=str(decider),
                kind=GENERATION_DECISION_KIND,
                subject=run_id,
                revision=revision,
                outcome=DECISION_APPROVED,
                reason=reason or f"approved by {decider}",
                at=self._clock(),
            )
        else:
            self._registry.record_decision(
                lane=str(decider),
                kind=GENERATION_DECISION_KIND,
                subject=run_id,
                revision=revision,
                outcome=DECISION_REJECTED,
                reason=reason or f"rejected by {decider}",
                at=self._clock(),
            )
            # Denial cascades downward only: every undecided descendant is
            # auto-denied with the rejection reason as its correction, and
            # every ancestor is untouched.
            correction = f"auto-denied: ancestor generation {run_id!r} was denied"
            if reason:
                correction += f"; correction: {reason}"
            for descendant_index in range(target_index + 1, len(chain)):
                descendant = chain[descendant_index]
                descendant_revision = _generation_revision(descendant, descendant_index)
                if (
                    self._registry.get_decision(
                        GENERATION_DECISION_KIND, descendant.run_id, descendant_revision
                    )
                    is not None
                ):
                    continue
                self._registry.record_decision(
                    lane=str(decider),
                    kind=GENERATION_DECISION_KIND,
                    subject=descendant.run_id,
                    revision=descendant_revision,
                    outcome=DECISION_REJECTED,
                    reason=correction,
                    at=self._clock(),
                )
        return await self.nodes(newest_run_id=newest_run_id)

    async def approve_all(
        self, newest_run_id: str | None, *, decider: str, reason: str = ""
    ) -> list[GenerationNode]:
        """Approve every undecided generation whose ancestors are all approved.

        The whole decided-open prefix is approved in one action and the Agent
        continues; a node behind a denial stays out (its ancestors are not
        approved, so the cascade already removed it from the approvable set).
        Each approval re-derives the stack, so approvability is always read
        from the state the previous approval just wrote -- never a stale
        snapshot.
        """
        while True:
            nodes = await self.nodes(newest_run_id=newest_run_id)
            target = next((node for node in nodes if node.pending and node.approvable), None)
            if target is None:
                break
            await self.decide(
                newest_run_id,
                target.run_id,
                approved=True,
                decider=decider,
                reason=reason,
            )
        return await self.nodes(newest_run_id=newest_run_id)

    def correction_for(self, run_id: str, *, revision: str) -> str | None:
        """The rejection reason for one generation -- the Agent's correction."""
        return self._registry.get_rejection_reason(GENERATION_DECISION_KIND, run_id, revision)

    async def correction_summary(self, newest_run_id: str | None) -> str | None:
        """The most recent rejection reason in the stack, oldest first."""
        chain = await self._load_chain(newest_run_id)
        for depth, run in enumerate(chain):
            reason = self.correction_for(run.run_id, revision=_generation_revision(run, depth))
            if reason is not None:
                return reason
        return None
