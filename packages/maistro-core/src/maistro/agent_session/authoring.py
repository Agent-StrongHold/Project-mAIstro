"""The persistent agent's Author duty: goals into graphs, through the doors that already exist.

Slice 3 of the persistent agent (``docs/architecture/persistent-agent.md``
§1 duty 3, §7 build step 3): when a goal needs automation, the agent designs a
graph intended to accomplish it. Graphs are *data* — a new idea is a new
version, never a mutation of a live definition — so this service is a driver
over machinery that already owns every decision:

- the planner's output becomes a :class:`~maistro.graph.definitions.Graph`,
  re-validated through construction and then through the same DAG validator
  that guards user-authored DAGs;
- the authored graph is submitted through the :class:`ProposalStore`
  pipeline — the same pipeline user-authored graphs ride. There is no side
  door: nothing here mints a version, activates a template, or admits a Run
  without a proposal that was proposed, approved with evidence, and applied;
- activation rides :func:`maistro.graph.templates.promote_audited` — the only
  sanctioned path from candidate to active — under a caller-supplied
  :class:`~maistro.governance.promotion.PromotionApproval` (the policy gate;
  this module never invents one);
- execution hands one canonical
  :class:`~maistro.graph.durable_runs.types.DurableRunRecord` to the existing
  durable runtime and stops. This module owns no scheduler, no executor, and
  no second Run system: physical work stays ``Goal -> Graph -> Run ->
  NodeRun -> Attempt``.

Every step is audited as an :class:`~maistro.agent_session.model.AgentAction`
(kind ``graph.author`` / ``graph.promote`` / ``graph.run``) attributed to the
session's user — the agent acts *as* the user and never holds rights of its
own. When a launched run reaches a HITL pause, the service records one
``AWAITING_CONFIRMATION`` action (the confirmation-policy gate made durable);
the *answer* flow already exists as ``submit_hitl_answer`` and is not rebuilt
here.

**Genesis version convention.** The proposal store's compare-and-set mints
exactly ``base_version + 1`` and requires ``base_version >= 1``, so the
version-1 slot of an agent-authored template line is reserved as the empty
base: never registered, never active. A first authoring therefore records
``base_version=1, base_content_hash=""`` — the same empty-baseline spelling
the run ledger uses for first authoring — and lands its content at template
version 2. An iteration proposes against the live head instead, mints the
next version, and the ledger chain follows (entry N's candidate is entry
N+1's baseline) with no special case anywhere in the promote path.

No LLM lives in this slice. :class:`GraphPlanner` is the seam where a model
plugs in later; the pipeline, fences, and audit trail are the deliverable.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from pydantic import ValidationError

from maistro.agent_session.model import (
    ActionOutcome,
    AgentAction,
    AgentRunLedgerEntry,
    AgentSession,
    AgentSessionStatus,
    LedgerVerdict,
    SessionNotFound,
)
from maistro.agent_session.store import AgentSessionStore
from maistro.governance.promotion import PromotionApproval
from maistro.graph.dag_validator import ValidationFinding, validate_dag
from maistro.graph.definitions import Edge, Graph, GraphTemplate, Node
from maistro.graph.durable_runs.hitl import HitlSettlementError, hitl_pause
from maistro.graph.durable_runs.protocol import DurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.editing import (
    GraphEditMode,
    GraphEditScope,
    ImplicitAuthorizationExpansion,
)
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.proposals import (
    Proposal,
    ProposalEvidence,
    ProposalEvidenceMissing,
    ProposalStatus,
    ProposalStore,
)
from maistro.graph.templates import (
    GraphTemplateStore,
    TemplatePromotionAudit,
    promote_audited,
    require_template,
)
from maistro.runs.goal_context import (
    DESIRED_STATE_KEY,
    GOAL_ID_KEY,
    GOAL_REVISION_KEY,
    SUCCESS_CONDITION_KEY,
)
from maistro.runs.model import GraphSnapshot, Run, RunStatus

# ---------------------------------------------------------------------------
# Action kinds and run-provenance keys
# ---------------------------------------------------------------------------

#: The audit-trail kinds this duty writes. They name the capability the agent
#: exercised, in the ``<domain>.<verb>`` shape ``AgentAction.kind`` documents.
AUTHOR_ACTION_KIND = "graph.author"
PROMOTE_ACTION_KIND = "graph.promote"
RUN_ACTION_KIND = "graph.run"
HITL_ACTION_KIND = "graph.hitl"

#: Run provenance keys beyond the GoalContext set. They follow the
#: ``runs.goal_context`` leaf discipline — a producer and a reader that cannot
#: import each other agree on the strings — so a monitor (or the Workshop
#: audit view) can attribute a run to the proposal and session that minted it
#: without importing this module.
PROPOSAL_ID_KEY = "proposal_id"
SESSION_ID_KEY = "session_id"
AUTHORED_GRAPH_HASH_KEY = "authored_graph_hash"

#: The version slot a first authoring proposes against. Never registered:
#: it is the empty base the genesis proposal's CAS anchors on (see the module
#: docstring), the same "" baseline the run ledger records for first authoring.
GENESIS_BASE_VERSION = 1


# ---------------------------------------------------------------------------
# The planner seam
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthoringRequest:
    """The goal an authored graph is intended to accomplish.

    ``goal_revision`` is pinned because both GoalContext conventions and the
    Run model are fail-closed without it: a Run binding is paired
    (``goal_id`` + ``goal_revision``, #1572) and ``goal_context_of`` refuses
    to project provenance that names a goal without its revision. The default
    is the goal's first revision; a caller whose goal has moved on passes the
    revision the plan was actually made against.
    """

    goal_id: str
    desired_state: str
    success_conditions: tuple[str, ...] = ()
    goal_revision: int = 1

    def __post_init__(self) -> None:
        if not self.goal_id.strip():
            raise ValueError("AuthoringRequest.goal_id must not be blank")
        if not self.desired_state.strip():
            raise ValueError("AuthoringRequest.desired_state must not be blank")
        if self.goal_revision < 1:
            raise ValueError("AuthoringRequest.goal_revision must be at least 1")


@dataclass(frozen=True)
class GraphPlan:
    """A planner's answer: bare topology with no identity of its own.

    The service owns identity (graph id, workspace, project, entry frontier)
    so a planner cannot smuggle scope into a workspace it was not asked
    about — the same reason the binding fence checks ``binding_ids`` at the
    service boundary rather than trusting the plan.
    """

    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()


@runtime_checkable
class GraphPlanner(Protocol):
    """Produce a graph plan for a goal. The seam an LLM plugs into later.

    Deliberately async and deliberately dumb in this slice: no store access,
    no execution, no LLM — so the authoring pipeline is testable end to end
    with a deterministic fake, and swapping in a model later changes the
    planner, never the pipeline.
    """

    async def plan_graph(self, request: AuthoringRequest) -> GraphPlan: ...


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


class AuthoringError(ValueError):
    """Base for every authoring refusal: fail closed, name the reason."""


class SessionNotLive(AuthoringError):
    """The session cannot author: PAUSED suspends the loop, CLOSED ends it.

    The slice-1 stores keep a PAUSED session's record mutable (focus may be
    adjusted so a resumed resident picks up where it should) — that is the
    *record* staying warm. This service *is* the loop, so it suspends with
    the session: no authoring, promotion, launch, or HITL note while not
    ACTIVE. CLOSED additionally refuses at the store on every audit append.
    """

    def __init__(self, session_id: str, status: AgentSessionStatus) -> None:
        super().__init__(f"session {session_id!r} is {status.value!r}, not active")
        self.session_id = session_id
        self.status = status


class PlanInvalid(AuthoringError):
    """The planner produced a graph the existing validator refuses.

    Carries the validator's findings so the caller (and the FAILED audit
    action) can show *what* was wrong, not only that something was.
    """

    def __init__(self, message: str, findings: Sequence[ValidationFinding] = ()) -> None:
        super().__init__(message)
        self.findings = list(findings)


class InPlaceEditRefused(AuthoringError):
    """A candidate that would rewrite live content instead of minting a version.

    Graphs are data: an active graph is never edited in place, and a "new
    version" byte-identical to the incumbent is not a version — it is the
    in-place mutation wearing a version's clothes. Nothing is registered
    when this fires.
    """


class ProposalRefused(AuthoringError):
    """A proposal the promote/launch path refuses to act on.

    One typed family for the proposal-side gates (unknown, not open, stale
    base, not applied, no goal, tampered candidate) so callers catch the
    seam, not each guard; the message names the exact refusal.
    """


class NotInSessionWorkspace(AuthoringError):
    """The named object lives outside the session's workspace.

    The agent never escapes the acting user's scoping: a proposal or run from
    another workspace is invisible to this session's loop, fail-closed.
    """


class RunUnknown(AuthoringError):
    """No durable run with that id."""


class TemplateLineUnknown(AuthoringError):
    """Authoring named a template line that has no versions."""


# ---------------------------------------------------------------------------
# Step outcomes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthoringOutcome:
    """What the author step produced: a validated graph and an open proposal."""

    graph: Graph
    proposal: Proposal
    action: AgentAction


@dataclass(frozen=True)
class PromotionOutcome:
    """What the promote step produced: an applied proposal and an active version."""

    proposal: Proposal
    template: GraphTemplate
    action: AgentAction


@dataclass(frozen=True)
class LaunchOutcome:
    """What the launch step produced: a queued durable run and its ledger entry."""

    record: DurableRunRecord
    ledger: AgentRunLedgerEntry
    action: AgentAction


# ---------------------------------------------------------------------------
# The service
# ---------------------------------------------------------------------------


def _new_line_id() -> str:
    return uuid.uuid4().hex


def _action_reason(goal_id: str, proposal_id: str, graph_hash: str) -> dict[str, Any]:
    """The one reason shape every authoring action carries.

    ``{goal_id, proposal_id, graph_hash}`` answers the audit question — why
    did the agent do this (which goal), through what decision record (which
    proposal), on which definition (which content hash) — for every step of
    the pipeline, so the trail reads as one argument rather than three
    unrelated events.
    """
    return {"goal_id": goal_id, "proposal_id": proposal_id, "graph_hash": graph_hash}


def _entry_node_of(plan: GraphPlan) -> Node:
    """The plan's unique source node: the entry the executor starts from.

    A plan with no nodes does nothing; a plan with zero or several source
    nodes has an ambiguous entry frontier, and the DAG shape the validator
    (and the Phase-1 executor) expects names exactly one entry. Both are
    planner bugs, refused here before anything is built.
    """
    if not plan.nodes:
        raise PlanInvalid("the plan has no nodes; an authored graph must do something")
    incoming = {edge.to_node for edge in plan.edges}
    sources = [node for node in plan.nodes if node.node_id not in incoming]
    if len(sources) != 1:
        raise PlanInvalid(
            "the plan must have exactly one entry node (a node with no incoming "
            f"edges); found {len(sources)}"
        )
    return sources[0]


def _check_bindings(nodes: Sequence[Node], authorized: frozenset[str]) -> None:
    """The authorization fence the graph editor enforces, restated here.

    Authoring never passes through ``GraphEditor`` (there is no incumbent to
    edit — a first graph is filed, an iteration is proposed), so the fence
    that keeps self-edit from widening authorization must be stated at this
    boundary too: a plan whose nodes reference capability bindings outside
    the caller-supplied set is refused with the same typed error the editor
    raises, so one vocabulary covers every path a definition can take.
    """
    for node in nodes:
        outside = [binding for binding in node.binding_ids if binding not in authorized]
        if outside:
            raise ImplicitAuthorizationExpansion(
                f"node {node.node_id!r} references capability bindings outside the "
                f"authorized set: {', '.join(sorted(outside))}. Authoring does not "
                "expand authorization; widen the authorized set explicitly at the "
                "authorization surface instead."
            )


def _dag_projection(graph: Graph) -> dict[str, Any]:
    """Project a canonical Graph into the DAG shape ``validate_dag`` reads.

    The validator speaks the DAGFile vocabulary (``id``/``kind``/``inputs``/
    ``config``); the canonical Graph speaks ``node_id``/``node_type``/
    ``parameters``. This is the translation — nothing more — so authored
    graphs are held to the same structural and per-edge schema rules as
    user-authored DAGs, including cycle, reachability, and unknown-kind
    checks against the live node registry.
    """
    return {
        "nodes": [
            {
                "id": node.node_id,
                "kind": node.node_type,
                "inputs": dict(node.inputs),
                "config": dict(node.parameters),
            }
            for node in graph.nodes
        ],
        "edges": [
            {"from_node": edge.from_node, "to_node": edge.to_node, "condition": edge.condition}
            for edge in graph.edges
        ],
        "entry_node": str(graph.metadata.get("entry_node", "")),
    }


def _findings_payload(findings: Sequence[ValidationFinding]) -> list[dict[str, Any]]:
    """Findings as JSON-safe dicts for the audit trail's detail.

    ``ValidationFinding`` is a dataclass; an audit row's ``detail`` must
    survive the durable stores' JSON round-trip, so a refusal records its
    findings as plain fields rather than as objects only this process can
    read back.
    """
    return [
        {
            "code": finding.code,
            "severity": finding.severity,
            "message": finding.message,
            "node_id": finding.node_id,
        }
        for finding in findings
    ]


def _graph_hash_of(template: GraphTemplate) -> str:
    """The graph-space content hash of a template version's definition.

    ``Graph.content_hash`` and ``GraphTemplate.content_hash`` are different
    functions over the same fields — the Graph's snapshot keeps its (null)
    lineage field, the template's reusable content drops ``saved_from`` — so
    a cross-space comparison is unequal even for identical content. The
    proposal pipeline, the ledger chain, and every audit reason speak
    graph-hash (the candidate's own vocabulary, and what
    ``from_graph`` records in ``saved_from.object_hash``), so a template
    head must be translated into that space before it can serve as a
    proposal base or an in-place-mutation comparison. The excluded
    identity fields (graph id, workspace, project) never enter either hash,
    so the placeholder project id below is inert.
    """
    return Graph(
        workspace_id=template.workspace_id,
        project_id="template-line",
        name=template.name,
        description=template.description,
        nodes=[node.model_copy(deep=True) for node in template.nodes],
        edges=[edge.model_copy(deep=True) for edge in template.edges],
        metadata=dict(template.metadata),
    ).content_hash


def _paused_hitl_pause(record: DurableRunRecord) -> tuple[str, dict[str, object]] | None:
    """The (node, pause) the run is waiting on, or ``None`` when no active
    node pauses on a human.

    A machine-paused run — no active node carries a durable HITL pause —
    is not waiting on the user, and neither is one whose pause entries are
    settled or malformed: the monitor answers a question, it does not
    invent waiting.
    """
    for node_id in record.graph_state.active_node_ids:
        try:
            pause = hitl_pause(record, node_id)
        except HitlSettlementError:
            continue
        return node_id, pause
    return None


class GraphAuthoringService:
    """Drive one goal's graph from plan to durable run, audited at every step.

    M1 product-local projection: Graph

    This service authors proposals *for* the canonical ``Graph`` (ontology
    owner: ``maistro.graph``) through the proposal pipeline; it does not own
    ``Graph``. A graph becomes durable only when a proposal is promoted
    through the template lifecycle, which is exactly what this service
    drives.

    Holds only the stores it drives — no state of its own, so a restart
    resumes from what the stores already say (the proposal, the template
    lifecycle, the run record), which is the whole point of riding them.
    """

    def __init__(
        self,
        *,
        sessions: AgentSessionStore,
        proposals: ProposalStore,
        templates: GraphTemplateStore,
        durable_runs: DurableRunStore,
        promotion_audit: TemplatePromotionAudit,
    ) -> None:
        self._sessions = sessions
        self._proposals = proposals
        self._templates = templates
        self._durable_runs = durable_runs
        self._promotion_audit = promotion_audit

    # -- step 1: plan -> validate -> propose --------------------------------

    async def author_graph(
        self,
        session: AgentSession,
        request: AuthoringRequest,
        planner: GraphPlanner,
        *,
        name: str,
        project_id: str,
        template_id: str | None = None,
        evidence: ProposalEvidence | None = None,
        rationale: str = "",
        grant_ref: str = "",
        authorized_binding_ids: frozenset[str] = frozenset(),
    ) -> AuthoringOutcome:
        """Plan a graph for a goal and submit it as an open proposal.

        Nothing is activated and nothing is executed here: the author duty's
        product is a *record* — a validated candidate plus a proposal in the
        same pipeline user-authored graphs ride. The caller supplies the
        proposal's evidence (the goal-grounded rationale for why this shape
        should work); it may be empty at proposal time but the store's
        approval fence will refuse a hollow proposal later, which is the
        evidence fence respected rather than routed around.

        ``template_id`` targets an existing version line (iteration: propose
        against its head); omitted, a fresh line is minted and the proposal
        anchors on the genesis base. ``grant_ref`` is honored verbatim and
        never fabricated — the delegation registry this slice does not have
        is the one that should fill it.
        """
        current = await self._require_live(session)
        plan = await planner.plan_graph(request)
        graph = await self._graph_from_plan(
            current, request, plan, name=name, project_id=project_id
        )
        await self._validated_graph(current, request, graph, authorized_binding_ids)
        line_id, base_version, base_content_hash = await self._proposal_base(
            current, request, graph, template_id
        )

        proposal = await self._proposals.propose(
            graph_id=line_id,
            workspace_id=current.workspace_id,
            project_id=project_id,
            base_version=base_version,
            base_content_hash=base_content_hash,
            candidate_json=graph.model_dump_json(),
            candidate_content_hash=graph.content_hash,
            mode=GraphEditMode.DIRECT,
            proposed_by=current.user_id,
            scope=GraphEditScope.WORKSPACE,
            goal_id=request.goal_id,
            grant_ref=grant_ref,
            evidence=evidence,
            rationale=rationale or f"authored for goal {request.goal_id}",
        )
        action = await self._record(
            current,
            AUTHOR_ACTION_KIND,
            ActionOutcome.SUCCEEDED,
            reason=_action_reason(request.goal_id, proposal.proposal_id, graph.content_hash),
            detail={
                "template_id": line_id,
                "base_version": base_version,
                "node_count": len(graph.nodes),
                "edge_count": len(graph.edges),
            },
        )
        return AuthoringOutcome(graph=graph, proposal=proposal, action=action)

    # -- step 2: approve -> candidate -> promote -> applied ------------------

    async def promote_graph(
        self,
        session: AgentSession,
        proposal_id: str,
        *,
        approval: PromotionApproval,
        authorized_binding_ids: frozenset[str] = frozenset(),
    ) -> PromotionOutcome:
        """Promote an authored proposal: approve it, then activate the candidate.

        The same ordering every governed promotion uses — approve (the
        evidence fence refuses a hollow proposal *before* anything moves),
        register the candidate version (lifecycle ``candidate``; the field
        default is ``active`` and must never be what storing means), walk
        ``promote_audited``'s attempt → promoting → committed → active
        sequence, and only then mark the proposal applied with the version
        that landed. The approval is a required caller-supplied policy
        decision; this module never invents one, and the agent never
        approves its own hollow evidence — the store refuses that first.
        """
        current = await self._require_live(session)
        proposal = await self._require_proposal_in_workspace(current, proposal_id)
        candidate = await self._promotion_candidate(
            current, proposal_id, proposal, authorized_binding_ids
        )

        line_id = proposal.graph_id
        known = await self._templates.versions(line_id)
        head = await self._templates.get(line_id, version=max(known)) if known else None
        current_version = head.version if head else GENESIS_BASE_VERSION
        next_version = current_version + 1
        await self._refuse_superseded_base(current, proposal_id, proposal, line_id, current_version)
        proposal = await self._approve_if_proposed(current, proposal_id, proposal, approval)

        # from_graph snapshots the candidate (lineage recorded in
        # ``saved_from``); the explicit ``candidate`` lifecycle is the ADR's
        # rule that storing is never activating — promote_audited is.
        template = GraphTemplate.from_graph(
            candidate, template_id=line_id, version=next_version
        ).model_copy(update={"lifecycle": "candidate"})
        await self._templates.put(template)
        await promote_audited(
            self._templates,
            line_id,
            next_version,
            audit=self._promotion_audit,
            approval=approval,
        )
        applied = await self._proposals.mark_applied(
            proposal_id,
            applied_version=next_version,
            current_base_version=current_version,
        )
        promoted = await self._templates.get(line_id, version=next_version)
        if promoted is None:  # pragma: no cover - the store just stored it
            raise ProposalRefused(
                f"GraphTemplate {line_id!r} version {next_version} vanished during promotion"
            )
        action = await self._record(
            current,
            PROMOTE_ACTION_KIND,
            ActionOutcome.SUCCEEDED,
            reason=_action_reason(
                proposal.goal_id or "", proposal_id, proposal.candidate_content_hash
            ),
            detail={
                "template_id": line_id,
                "version": next_version,
                "approved_by": approval.approver,
            },
        )
        return PromotionOutcome(proposal=applied, template=promoted, action=action)

    # -- step 3: activate resolution -> durable run -> ledger ----------------

    async def launch_run(
        self,
        session: AgentSession,
        proposal_id: str,
        *,
        goal_revision: int = 1,
        desired_state: str | None = None,
        success_conditions: Sequence[str] = (),
    ) -> LaunchOutcome:
        """Create the durable run for an applied proposal, and ledger it.

        Fail-closed twice on purpose: only an ``APPLIED`` proposal may launch
        (the pipeline was ridden — an approved-but-unapplied proposal has no
        activated version to execute), and the run resolves the *exact*
        version the proposal minted through ``require_template``, the same
        execution door schedules use, which refuses anything not active. The
        run is admitted ``QUEUED`` — the existing durable runtime owns
        everything after admission; this module never executes.

        The ledger entry lands here (``when it executes``): baseline is the
        proposal's base content hash — ``""`` exactly on first authoring —
        candidate is the authored content, verdict ``PROMOTED`` because a
        promoted graph version *is* a ledger entry. Re-running the same
        promoted version creates another run but not another iteration: the
        ledger is the version chain, not the run log.
        """
        if goal_revision < 1:
            raise AuthoringError("goal_revision must be at least 1")
        current = await self._require_live(session)
        proposal = await self._require_proposal_in_workspace(current, proposal_id)
        if proposal.status is not ProposalStatus.APPLIED or proposal.applied_version is None:
            raise ProposalRefused(
                f"proposal {proposal_id!r} is {proposal.status.value!r}, not applied; "
                "promote it before launching a run"
            )
        if not proposal.goal_id:
            raise ProposalRefused(
                f"proposal {proposal_id!r} names no goal; the persistent agent's "
                "authoring flow is goal-driven"
            )
        template = await require_template(
            self._templates, proposal.graph_id, version=proposal.applied_version
        )
        graph = template.instantiate(project_id=proposal.project_id)

        provenance: dict[str, Any] = {
            GOAL_ID_KEY: proposal.goal_id,
            GOAL_REVISION_KEY: str(goal_revision),
            PROPOSAL_ID_KEY: proposal_id,
            SESSION_ID_KEY: current.session_id,
            AUTHORED_GRAPH_HASH_KEY: proposal.candidate_content_hash,
        }
        if desired_state is not None:
            provenance[DESIRED_STATE_KEY] = desired_state
        if success_conditions:
            provenance[SUCCESS_CONDITION_KEY] = "; ".join(success_conditions)

        run = Run(
            workspace_id=proposal.workspace_id,
            project_id=proposal.project_id,
            graph=GraphSnapshot.from_graph(graph),
            status=RunStatus.QUEUED,
            actor_principal_id=current.user_id,
            provenance=provenance,
            goal_id=proposal.goal_id,
            goal_revision=goal_revision,
        )
        record = DurableRunRecord(
            run=run,
            graph_state=GraphExecutionState(run_id=run.run_id),
        )
        created = await self._durable_runs.create(record)

        ledger = None
        for entry in await self._sessions.list_ledger(current.session_id, limit=100):
            if entry.candidate_graph_hash == proposal.candidate_content_hash:
                ledger = entry
                break
        if ledger is None:
            ledger = await self._sessions.record_ledger_entry(
                session_id=current.session_id,
                baseline_graph_hash=proposal.base_content_hash,
                candidate_graph_hash=proposal.candidate_content_hash,
                verdict=LedgerVerdict.PROMOTED,
                goal_id=proposal.goal_id,
                evaluation={
                    PROPOSAL_ID_KEY: proposal_id,
                    "run_id": run.run_id,
                    "template_id": proposal.graph_id,
                    "template_version": proposal.applied_version,
                },
            )
        action = await self._record(
            current,
            RUN_ACTION_KIND,
            ActionOutcome.SUCCEEDED,
            reason=_action_reason(proposal.goal_id, proposal_id, proposal.candidate_content_hash),
            detail={
                "run_id": run.run_id,
                "template_id": proposal.graph_id,
                "template_version": proposal.applied_version,
                "ledger_entry_id": ledger.entry_id,
            },
        )
        return LaunchOutcome(record=created, ledger=ledger, action=action)

    # -- HITL: the confirmation gate made durable -----------------------------

    async def note_awaiting_confirmation(
        self, session: AgentSession, run_id: str
    ) -> AgentAction | None:
        """Record that a run is waiting on the user, once.

        The monitor half of the confirmation policy: when a durable run the
        session launched reaches a human pause, the audit trail gains one
        ``AWAITING_CONFIRMATION`` action naming the run, node, and deadline —
        the UI's "the agent is waiting on you" fact. The *answer* half is not
        here and is not rebuilt: ``submit_hitl_answer`` already owns it.

        Returns ``None`` when the run is not paused on a human (running,
        terminal, or machine-paused) — the monitor answers a question, it
        does not invent waiting. Idempotent per run: the second call returns
        the action already recorded rather than duplicating it, because an
        audit trail that grows by re-reading is a lie.
        """
        current = await self._require_live(session)
        record = await self._durable_runs.get(run_id)
        if record is None:
            raise RunUnknown(f"no durable run {run_id!r}")
        if record.run.workspace_id != current.workspace_id:
            raise NotInSessionWorkspace(
                f"run {run_id!r} belongs to workspace {record.run.workspace_id!r}, "
                f"not the session's {current.workspace_id!r}"
            )
        if record.status is not RunStatus.PAUSED:
            return None
        paused = _paused_hitl_pause(record)
        if paused is None:
            return None
        paused_node, pause = paused

        existing = await self._awaiting_action(current.session_id, run_id)
        if existing is not None:
            return existing

        return await self._record(
            current,
            HITL_ACTION_KIND,
            ActionOutcome.AWAITING_CONFIRMATION,
            reason=_action_reason(
                record.run.goal_id or "",
                str(record.run.provenance.get(PROPOSAL_ID_KEY, "")),
                str(
                    record.run.provenance.get(
                        AUTHORED_GRAPH_HASH_KEY, record.run.graph.content_hash
                    )
                ),
            ),
            detail={
                "run_id": run_id,
                "node_id": paused_node,
                "resume_at": pause.get("resume_at"),
            },
        )

    # -- internals -----------------------------------------------------------

    async def _require_live(self, session: AgentSession) -> AgentSession:
        """Re-fetch the session and refuse unless the loop may act.

        The passed object can be stale; the store's word is the durable one.
        PAUSED suspends the loop and CLOSED ends it, so neither may author,
        promote, launch, or monitor — the record stays warm (slice 1), the
        loop does not.
        """
        current = await self._sessions.get_session(session.session_id)
        if current is None:
            raise SessionNotFound(session.session_id)
        if current.status is not AgentSessionStatus.ACTIVE:
            raise SessionNotLive(session.session_id, current.status)
        return current

    async def _require_proposal_in_workspace(
        self, session: AgentSession, proposal_id: str
    ) -> Proposal:
        proposal = await self._proposals.get(proposal_id)
        if proposal is None:
            raise ProposalRefused(f"no proposal {proposal_id!r}")
        if proposal.workspace_id != session.workspace_id:
            raise NotInSessionWorkspace(
                f"proposal {proposal_id!r} belongs to workspace "
                f"{proposal.workspace_id!r}, not the session's "
                f"{session.workspace_id!r}"
            )
        return proposal

    async def _record(
        self,
        session: AgentSession,
        kind: str,
        outcome: ActionOutcome,
        *,
        reason: dict[str, Any],
        detail: dict[str, Any],
    ) -> AgentAction:
        """Append one audit row attributed to the session's user.

        The store refuses a closed session and a user that does not own the
        session, so attribution is enforced where it is durable, not here.
        """
        return await self._sessions.record_action(
            session_id=session.session_id,
            user_id=session.user_id,
            kind=kind,
            outcome=outcome,
            reason=reason,
            detail=detail,
        )

    async def _graph_from_plan(
        self,
        current: AgentSession,
        request: AuthoringRequest,
        plan: GraphPlan,
        *,
        name: str,
        project_id: str,
    ) -> Graph:
        """Construct the candidate :class:`Graph` from the planner's output.

        A plan that is not a constructible Graph is a failed author action,
        not an exception the caller must translate: the audit trail records
        the refusal with the plan's findings before the error propagates.
        """
        try:
            entry = _entry_node_of(plan)
            return Graph(
                workspace_id=current.workspace_id,
                project_id=project_id,
                name=name,
                nodes=[node.model_copy(deep=True) for node in plan.nodes],
                edges=[edge.model_copy(deep=True) for edge in plan.edges],
                metadata={"entry_node": entry.node_id},
            )
        except (PlanInvalid, ValidationError) as exc:
            findings = getattr(exc, "findings", [])
            await self._record(
                current,
                AUTHOR_ACTION_KIND,
                ActionOutcome.FAILED,
                reason=_action_reason(request.goal_id, "", ""),
                detail={"refusal": str(exc), "findings": _findings_payload(findings)},
            )
            if isinstance(exc, ValidationError):
                raise PlanInvalid(f"the plan is not a constructible Graph: {exc}") from exc
            raise

    async def _validated_graph(
        self,
        current: AgentSession,
        request: AuthoringRequest,
        graph: Graph,
        authorized_binding_ids: frozenset[str],
    ) -> None:
        """Refuse a graph whose bindings or DAG shape are not authorable.

        The refusal is recorded as a failed author action with the
        validator's findings before the error propagates.
        """
        try:
            _check_bindings(graph.nodes, authorized_binding_ids)
            report = validate_dag(_dag_projection(graph))
            if not report.is_valid:
                raise PlanInvalid("the planner's graph failed DAG validation", report.findings)
        except PlanInvalid as exc:
            await self._record(
                current,
                AUTHOR_ACTION_KIND,
                ActionOutcome.FAILED,
                reason=_action_reason(request.goal_id, "", graph.content_hash),
                detail={"refusal": str(exc), "findings": _findings_payload(exc.findings)},
            )
            raise

    async def _proposal_base(
        self,
        current: AgentSession,
        request: AuthoringRequest,
        graph: Graph,
        template_id: str | None,
    ) -> tuple[str, int, str]:
        """Resolve ``(line_id, base_version, base_content_hash)`` for a proposal.

        ``template_id`` targets an existing version line (iteration: anchor
        on its head, which must exist); omitted, a fresh line is minted. The
        genesis convention: with no head, the base is the reserved empty
        version-1 slot, which the ledger spells as ``baseline_graph_hash=""``.
        """
        line_id = template_id or _new_line_id()
        known: list[int] = []
        if template_id is not None:
            known = await self._templates.versions(template_id)
            if not known:
                raise TemplateLineUnknown(
                    f"no GraphTemplate line {template_id!r} is registered; author a "
                    "first version without template_id"
                )
        head = await self._templates.get(line_id, version=max(known)) if known else None
        base_version = head.version if head else GENESIS_BASE_VERSION
        base_content_hash = _graph_hash_of(head) if head else ""
        await self._refuse_identical_head(current, request, graph, line_id, head, base_content_hash)
        return line_id, base_version, base_content_hash

    async def _refuse_identical_head(
        self,
        current: AgentSession,
        request: AuthoringRequest,
        graph: Graph,
        line_id: str,
        head: GraphTemplate | None,
        base_content_hash: str,
    ) -> None:
        """Refuse a candidate byte-identical to the line's live head.

        A new version must be new content, never an in-place rewrite; the
        refusal is recorded as a failed author action.
        """
        if head is None or graph.content_hash != base_content_hash:
            return
        await self._record(
            current,
            AUTHOR_ACTION_KIND,
            ActionOutcome.FAILED,
            reason=_action_reason(request.goal_id, "", graph.content_hash),
            detail={
                "refusal": "candidate is identical to the live head; a new "
                "version must be new content, never an in-place rewrite",
            },
        )
        raise InPlaceEditRefused(
            f"the plan is byte-identical to the active version of template "
            f"{line_id!r}; author a changed version or keep the incumbent"
        )

    async def _promotion_candidate(
        self,
        current: AgentSession,
        proposal_id: str,
        proposal: Proposal,
        authorized_binding_ids: frozenset[str],
    ) -> Graph:
        """The evaluated candidate the promotion must apply, or a refusal.

        A proposal no longer open, a candidate that does not parse as a
        :class:`Graph`, one whose content hash does not match the recorded
        hash, or a binding outside the authorized set each refuse before
        anything moves.
        """
        if not proposal.is_open:
            raise ProposalRefused(
                f"proposal {proposal_id!r} is {proposal.status.value!r} and can no "
                "longer be acted on"
            )
        try:
            candidate = Graph.model_validate_json(proposal.candidate_json)
        except ValidationError as exc:
            raise ProposalRefused(
                f"proposal {proposal_id!r} candidate_json does not parse as a Graph: {exc}"
            ) from exc
        if candidate.content_hash != proposal.candidate_content_hash:
            raise ProposalRefused(
                f"proposal {proposal_id!r} candidate content hash "
                f"{candidate.content_hash!r} does not match the recorded "
                f"{proposal.candidate_content_hash!r}; the applied candidate must "
                "be the evaluated candidate"
            )
        _check_bindings(candidate.nodes, authorized_binding_ids)
        return candidate

    async def _refuse_superseded_base(
        self,
        current: AgentSession,
        proposal_id: str,
        proposal: Proposal,
        line_id: str,
        current_version: int,
    ) -> None:
        """Refuse a promotion whose base version has been superseded.

        The template line moving past the proposal's base means the
        proposal describes a history that no longer ends here; the failure
        is recorded as a promote action before the refusal propagates.
        """
        if proposal.base_version == current_version:
            return
        await self._record(
            current,
            PROMOTE_ACTION_KIND,
            ActionOutcome.FAILED,
            reason=_action_reason(
                proposal.goal_id or "", proposal_id, proposal.candidate_content_hash
            ),
            detail={
                "refusal": "the template line has moved past the proposal's base",
                "base_version": proposal.base_version,
                "current_version": current_version,
            },
        )
        raise ProposalRefused(
            f"proposal {proposal_id!r} targets base version "
            f"{proposal.base_version} but template {line_id!r} is at "
            f"{current_version}; supersede the proposal instead"
        )

    async def _approve_if_proposed(
        self,
        current: AgentSession,
        proposal_id: str,
        proposal: Proposal,
        approval: PromotionApproval,
    ) -> Proposal:
        """Approve a still-PROPOSED proposal, or pass an already-reviewed one.

        The approval is a required caller-supplied policy decision; the
        evidence fence refuses a hollow proposal *before* anything moves,
        and that refusal is recorded as a failed promote action.
        """
        if proposal.status is not ProposalStatus.PROPOSED:
            return proposal
        try:
            return await self._proposals.approve(
                proposal_id,
                approved_by=approval.approver,
                note=approval.reason,
            )
        except ProposalEvidenceMissing as exc:
            await self._record(
                current,
                PROMOTE_ACTION_KIND,
                ActionOutcome.FAILED,
                reason=_action_reason(
                    proposal.goal_id or "", proposal_id, proposal.candidate_content_hash
                ),
                detail={"refusal": str(exc)},
            )
            raise

    async def _awaiting_action(self, session_id: str, run_id: str) -> AgentAction | None:
        """The already-recorded AWAITING_CONFIRMATION action for this run.

        Idempotent per run: a second monitor pass returns the action the
        first one recorded rather than letting the audit trail grow by
        re-reading — an audit trail that grows by re-reading is a lie.
        """
        for action in await self._sessions.list_actions(session_id, limit=100):
            if (
                action.kind == HITL_ACTION_KIND
                and action.outcome is ActionOutcome.AWAITING_CONFIRMATION
                and action.detail.get("run_id") == run_id
            ):
                return action
        return None


__all__ = [
    "AUTHORED_GRAPH_HASH_KEY",
    "AUTHOR_ACTION_KIND",
    "GENESIS_BASE_VERSION",
    "HITL_ACTION_KIND",
    "PROMOTE_ACTION_KIND",
    "PROPOSAL_ID_KEY",
    "RUN_ACTION_KIND",
    "SESSION_ID_KEY",
    "AuthoringError",
    "AuthoringOutcome",
    "AuthoringRequest",
    "GraphAuthoringService",
    "GraphPlan",
    "GraphPlanner",
    "InPlaceEditRefused",
    "LaunchOutcome",
    "NotInSessionWorkspace",
    "PlanInvalid",
    "PromotionOutcome",
    "ProposalRefused",
    "RunUnknown",
    "SessionNotLive",
    "TemplateLineUnknown",
]
