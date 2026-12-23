"""Graph Proposals: the persistent Agent's optimization history as data.

The one durable thing the graph domain lacked. ``maistro.graph.editing`` is
the single mutation boundary — ``apply_direct`` / ``apply_evolve`` /
``apply_hill_climb`` mint a ``GraphVersion`` and return a ``GraphEditOutcome``
carrying ``score_before`` / ``score_after`` — and it already refuses an edit
with ``MissingEvidence``. But the *record* of what the persistent Agent
proposed, on what evidence, under whose authority, against which revision,
and with what outcome, existed only in the retiring hive app's
``optimizer_proposals`` JSON blob. A proposal that is not data cannot be
audited, cannot be replayed, cannot be superseded, and cannot answer "why is
this graph the way it is?"

A :class:`Proposal` is what the Agent *offers* to the boundary. It is not a
``GraphVersion`` (that is what the editor mints on commit) and not a
``GraphCandidate`` (that is transient). It sits before both and is the only
thing in the domain that *decides* whether to call the editor:

    proposed ──approved──▶ applied(version N+1)     the editor was called
       │
       ├──rejected                              the evidence did not carry
       └──superseded                            a later proposal replaced it

Three rules, each the data-side mirror of a rule the editor already enforces:

- **A proposal targets a base version and is compare-and-set on it.** The
  editor refuses a stale version; a proposal that names a base the graph has
  already moved past can only be superseded, never applied — so the record
  cannot claim to have produced a version it did not.
- **Evidence is required before approval, not before proposal.** An Agent may
  record that it *wants* a change before it has measured it (that is the
  point of a proposal), but ``approve`` refuses an empty evidence record with
  the same ``MissingEvidence`` the editor would raise — the data layer does
  not let a proposal reach the boundary that the boundary would refuse.
- **Approval and application are separate facts, by different actors.** The
  Agent proposes; an approval names who approved (a human, or the Agent under
  the independent-evidence fence the editor already requires against
  self-approval); ``apply`` is the editor's call and records the version it
  minted. Nothing here calls the editor — the proposal is *resolved* by a
  caller that did.
"""

from __future__ import annotations

import asyncio
import enum
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from maistro.graph.editing import GraphEditMode, GraphEditScope


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


class ProposalStatus(enum.StrEnum):
    """Where a proposal is in its life. ``APPLIED`` is terminal and names the
    version it produced; ``REJECTED`` and ``SUPERSEDED`` are terminal without
    one. ``PROPOSED`` and ``APPROVED`` are the two states a proposal can be
    acted on."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    APPLIED = "applied"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


_TERMINAL = frozenset({ProposalStatus.APPLIED, ProposalStatus.REJECTED, ProposalStatus.SUPERSEDED})


class ProposalError(Exception):
    """Base for every proposal-store refusal."""


class ProposalNotFound(ProposalError, KeyError):
    """No proposal with that id, or not visible to this caller."""


class InvalidProposalTransition(ProposalError, ValueError):
    """A lifecycle move the state machine does not allow."""


class ProposalEvidenceMissing(ProposalError):
    """Approval attempted on a proposal whose evidence would not satisfy the
    editor's ``MissingEvidence`` refusal. Raised here so a hollow proposal
    never reaches the boundary."""


class ProposalBaseStale(ProposalError):
    """The graph has moved past the base version this proposal targets."""


class ProposalNotOwned(ProposalError):
    """A mutation named a proposal another principal proposed."""


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


class ProposalEvidence(BaseModel):
    """Why the Agent believes the mutation is an improvement.

    Free-form in shape (the objective, the eval judge and the benchmark each
    contribute what they measure) but not free-form in *presence*: a proposal
    may be recorded with no evidence, but it may not be approved with none.
    ``is_empty`` is the single definition of "none" so the store and any
    future approval surface cannot disagree.
    """

    model_config = ConfigDict(extra="allow")

    objective_score: float | None = None
    """The editor's objective, if measured: ``score_after`` for the candidate."""

    baseline_score: float | None = None
    """The incumbent's objective at the base version: ``score_before``."""

    eval_verdict: str | None = None
    """The eval-judge's verdict for the candidate (e.g. ``accepted``)."""

    benchmark_id: str | None = None
    benchmark_delta: float | None = None

    notes: str = ""

    @property
    def is_empty(self) -> bool:
        measured = (
            self.objective_score,
            self.baseline_score,
            self.eval_verdict,
            self.benchmark_id,
            self.benchmark_delta,
        )
        extras = {
            k: v for k, v in self.model_dump().items() if k not in ProposalEvidence.model_fields
        }
        return (
            all(v is None for v in measured)
            and not self.notes.strip()
            and not any(v is not None for v in extras.values())
        )


# ---------------------------------------------------------------------------
# The proposal
# ---------------------------------------------------------------------------


class Proposal(BaseModel):
    """One offer to the editing boundary: a candidate definition, the evidence
    for it, the authority it rests on, and the revision it targets."""

    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(default_factory=_new_id)
    graph_id: str
    workspace_id: str
    project_id: str
    #: The revision the candidate was built against. Compare-and-set anchor:
    #: a proposal whose base the graph has moved past cannot be applied.
    base_version: int = Field(ge=1)
    base_content_hash: str
    #: The candidate as proposed. A full ``Graph`` JSON document so the
    #: editor can materialize exactly what was evaluated (the same discipline
    #: ``GraphVersion.definition_json`` uses).
    candidate_json: str
    candidate_content_hash: str
    mode: GraphEditMode
    scope: GraphEditScope = GraphEditScope.WORKSPACE
    goal_id: str | None = None
    #: The persistent Agent proposing, under delegated authority (#2882).
    proposed_by: str
    #: The host's reference for the delegation grant the proposal rests on
    #: (``maistro.security.sentinel.delegation``). Empty only for an operator
    #: proposal with no delegation — an Agent proposal must name its grant.
    grant_ref: str = ""
    evidence: ProposalEvidence = Field(default_factory=ProposalEvidence)
    rationale: str = ""
    status: ProposalStatus = ProposalStatus.PROPOSED
    #: Resolution facts, set by the transitions that earn them.
    approved_by: str | None = None
    approved_at: datetime | None = None
    applied_version: int | None = None
    resolved_at: datetime | None = None
    resolution_note: str = ""
    superseded_by: str | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @field_validator("graph_id", "workspace_id", "project_id", "proposed_by")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL

    @property
    def is_open(self) -> bool:
        """May still be acted on: proposed (approve/reject) or approved (apply)."""
        return self.status in (ProposalStatus.PROPOSED, ProposalStatus.APPROVED)

    def may_transition_to(self, target: ProposalStatus) -> bool:
        allowed = {
            ProposalStatus.PROPOSED: {
                ProposalStatus.APPROVED,
                ProposalStatus.REJECTED,
                ProposalStatus.SUPERSEDED,
            },
            ProposalStatus.APPROVED: {
                ProposalStatus.APPLIED,
                ProposalStatus.REJECTED,
                ProposalStatus.SUPERSEDED,
            },
            ProposalStatus.APPLIED: set(),
            ProposalStatus.REJECTED: set(),
            ProposalStatus.SUPERSEDED: set(),
        }
        return target in allowed[self.status]

    def with_status(self, target: ProposalStatus, **changes: Any) -> Proposal:
        """A copy in ``target`` with ``changes`` applied, or the typed refusal.

        The single transition function so the reference store and the durable
        twins cannot grow divergent opinions about which moves are legal.
        """
        if not self.may_transition_to(target):
            raise InvalidProposalTransition(
                f"proposal {self.proposal_id} is {self.status} and cannot become {target}"
            )
        updates: dict[str, Any] = {"status": target, "updated_at": _now(), **changes}
        if target in _TERMINAL:
            updates.setdefault("resolved_at", _now())
        return self.model_copy(update=updates)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


@runtime_checkable
class ProposalStore(Protocol):
    """Durable home of Graph Proposals. One protocol, one conformance suite,
    three backends — the same discipline as Goals, Users and Sessions."""

    async def propose(
        self,
        *,
        graph_id: str,
        workspace_id: str,
        project_id: str,
        base_version: int,
        base_content_hash: str,
        candidate_json: str,
        candidate_content_hash: str,
        mode: GraphEditMode,
        proposed_by: str,
        scope: GraphEditScope = GraphEditScope.WORKSPACE,
        goal_id: str | None = None,
        grant_ref: str = "",
        evidence: ProposalEvidence | None = None,
        rationale: str = "",
        proposal_id: str | None = None,
    ) -> Proposal:
        """Record a new ``proposed`` Proposal. A caller that must survive a
        crash names the identity up front (``proposal_id``), the way
        ``create_goal`` does."""
        ...

    async def get(self, proposal_id: str) -> Proposal | None: ...

    async def list_for_graph(
        self, graph_id: str, *, workspace_id: str, limit: int = 100, offset: int = 0
    ) -> list[Proposal]:
        """Proposals for one graph, newest first. A caller from another
        Workspace sees nothing (the Workspace is part of the key, not a
        filter applied after the read)."""
        ...

    async def list_open(self, workspace_id: str) -> list[Proposal]:
        """Every proposal still awaiting a decision (``proposed`` or
        ``approved``) in a Workspace — the attention surface's input."""
        ...

    async def approve(self, proposal_id: str, *, approved_by: str, note: str = "") -> Proposal:
        """``proposed → approved``. Refuses an empty evidence record
        (``ProposalEvidenceMissing``) so a hollow proposal never reaches the
        editor, and refuses a proposal that is not ``proposed``."""
        ...

    async def reject(self, proposal_id: str, *, rejected_by: str, note: str = "") -> Proposal:
        """``proposed|approved → rejected``. Terminal."""
        ...

    async def mark_applied(
        self, proposal_id: str, *, applied_version: int, current_base_version: int
    ) -> Proposal:
        """``approved → applied`` with the version the editor minted.

        The caller passes the graph's *current* version so the store can
        enforce the compare-and-set the editor enforces: if the graph has
        moved past ``base_version`` the proposal is ``ProposalBaseStale`` and
        must be superseded instead — the record may not claim a version it
        did not produce. Only the caller that actually called the editor
        invokes this; nothing here calls the editor."""
        ...

    async def supersede(self, proposal_id: str, *, by_proposal_id: str) -> Proposal:
        """``proposed|approved → superseded``, naming the replacement."""
        ...


class InMemoryProposalStore:
    """Reference Proposal store: the definition of the contract the durable
    twins are held to by ``tests/graph/test_proposal_store_conformance.py``."""

    def __init__(self) -> None:
        self._proposals: dict[str, Proposal] = {}
        self._lock = asyncio.Lock()

    async def propose(
        self,
        *,
        graph_id: str,
        workspace_id: str,
        project_id: str,
        base_version: int,
        base_content_hash: str,
        candidate_json: str,
        candidate_content_hash: str,
        mode: GraphEditMode,
        proposed_by: str,
        scope: GraphEditScope = GraphEditScope.WORKSPACE,
        goal_id: str | None = None,
        grant_ref: str = "",
        evidence: ProposalEvidence | None = None,
        rationale: str = "",
        proposal_id: str | None = None,
    ) -> Proposal:
        proposal = Proposal(
            proposal_id=proposal_id or _new_id(),
            graph_id=graph_id,
            workspace_id=workspace_id,
            project_id=project_id,
            base_version=base_version,
            base_content_hash=base_content_hash,
            candidate_json=candidate_json,
            candidate_content_hash=candidate_content_hash,
            mode=mode,
            scope=scope,
            goal_id=goal_id,
            proposed_by=proposed_by,
            grant_ref=grant_ref,
            evidence=evidence or ProposalEvidence(),
            rationale=rationale,
        )
        async with self._lock:
            if proposal.proposal_id in self._proposals:
                raise ProposalError(f"proposal {proposal.proposal_id!r} already exists")
            self._proposals[proposal.proposal_id] = proposal
        return proposal

    async def get(self, proposal_id: str) -> Proposal | None:
        return self._proposals.get(proposal_id)

    async def list_for_graph(
        self, graph_id: str, *, workspace_id: str, limit: int = 100, offset: int = 0
    ) -> list[Proposal]:
        if limit < 0 or offset < 0:
            raise ValueError("limit and offset must be non-negative")
        matching = [
            p
            for p in self._proposals.values()
            if p.graph_id == graph_id and p.workspace_id == workspace_id
        ]
        matching.sort(key=lambda p: (p.created_at, p.proposal_id), reverse=True)
        return matching[offset : offset + limit]

    async def list_open(self, workspace_id: str) -> list[Proposal]:
        open_ = [
            p for p in self._proposals.values() if p.workspace_id == workspace_id and p.is_open
        ]
        open_.sort(key=lambda p: (p.created_at, p.proposal_id))
        return open_

    async def approve(self, proposal_id: str, *, approved_by: str, note: str = "") -> Proposal:
        async with self._lock:
            current = self._require(proposal_id)
            # The data-side mirror of the editor's MissingEvidence: a proposal
            # may be recorded hollow, but it may not be approved hollow.
            if current.evidence.is_empty:
                raise ProposalEvidenceMissing(
                    f"proposal {proposal_id} has no evidence; the editor would refuse it "
                    "(MissingEvidence), so approval refuses it first"
                )
            updated = current.with_status(
                ProposalStatus.APPROVED,
                approved_by=approved_by,
                approved_at=_now(),
                resolution_note=note,
            )
            self._proposals[proposal_id] = updated
            return updated

    async def reject(self, proposal_id: str, *, rejected_by: str, note: str = "") -> Proposal:
        async with self._lock:
            current = self._require(proposal_id)
            updated = current.with_status(
                ProposalStatus.REJECTED, resolution_note=f"{rejected_by}: {note}".strip(": ")
            )
            self._proposals[proposal_id] = updated
            return updated

    async def mark_applied(
        self, proposal_id: str, *, applied_version: int, current_base_version: int
    ) -> Proposal:
        async with self._lock:
            current = self._require(proposal_id)
            # Compare-and-set on the base: the editor refuses a stale version,
            # so a proposal naming a base the graph has moved past cannot have
            # produced a version and must be superseded, not applied.
            if current_base_version != current.base_version:
                raise ProposalBaseStale(
                    f"proposal {proposal_id} targets base version {current.base_version} but the "
                    f"graph is at {current_base_version}; supersede it instead"
                )
            if applied_version != current.base_version + 1:
                raise ProposalError(
                    f"applied_version {applied_version} is not base+1 "
                    f"({current.base_version + 1}); "
                    "the editor mints exactly the next version"
                )
            updated = current.with_status(
                ProposalStatus.APPLIED,
                applied_version=applied_version,
                resolution_note=f"applied as version {applied_version}",
            )
            self._proposals[proposal_id] = updated
            return updated

    async def supersede(self, proposal_id: str, *, by_proposal_id: str) -> Proposal:
        async with self._lock:
            current = self._require(proposal_id)
            if by_proposal_id == proposal_id:
                raise ProposalError("a proposal cannot supersede itself")
            updated = current.with_status(ProposalStatus.SUPERSEDED, superseded_by=by_proposal_id)
            self._proposals[proposal_id] = updated
            return updated

    def _require(self, proposal_id: str) -> Proposal:
        proposal = self._proposals.get(proposal_id)
        if proposal is None:
            raise ProposalNotFound(proposal_id)
        return proposal


__all__ = [
    "InMemoryProposalStore",
    "InvalidProposalTransition",
    "Proposal",
    "ProposalBaseStale",
    "ProposalError",
    "ProposalEvidence",
    "ProposalEvidenceMissing",
    "ProposalNotFound",
    "ProposalStatus",
    "ProposalStore",
]
