"""Graph authoring through the proposal pipeline — the persistent agent's Author duty.

Slice 3 of the persistent agent (``docs/architecture/persistent-agent.md``
§7 build step 3): these tests hold :class:`GraphAuthoringService` to the
fail-closed promises its module docstring makes, using the same in-memory
reference stores the graph and agent-session conformance suites use, plus a
deterministic fake planner — the GraphPlanner Protocol's whole point.

The cases:

- the happy path is a *complete audit trail*: plan → proposal → promotion →
  durable run, with every step's AgentAction, the ledger entry, the
  GoalContext-conventional run provenance, and the template lifecycle all
  agreeing on one content hash;
- an invalid planner graph is refused with a FAILED action and *nothing
  registered* — no proposal, no template, no run;
- an active graph is never edited in place: a byte-identical candidate is
  refused, a changed one becomes the next *version* only;
- a hollow proposal cannot be promoted (the store's evidence fence), and an
  unapplied proposal cannot be launched (no side door past the pipeline);
- a HITL pause produces exactly one ``AWAITING_CONFIRMATION`` action, and the
  record itself is untouched — the answer flow is ``submit_hitl_answer``'s,
  not this service's.

Ordering discipline mirrors the agent-session conformance suite: 5 ms sleeps
between appends, so µs-resolution ``created_at`` values strictly increase and
newest-first / chain-order assertions are deterministic.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from pydantic import BaseModel

from maistro.agent_session import (
    ActionOutcome,
    AgentSession,
    AgentSessionStatus,
    InMemoryAgentSessionStore,
    LedgerVerdict,
)
from maistro.agent_session.authoring import (
    AUTHOR_ACTION_KIND,
    AUTHORED_GRAPH_HASH_KEY,
    HITL_ACTION_KIND,
    PROMOTE_ACTION_KIND,
    PROPOSAL_ID_KEY,
    RUN_ACTION_KIND,
    SESSION_ID_KEY,
    AuthoringRequest,
    GraphAuthoringService,
    GraphPlan,
    InPlaceEditRefused,
    NotInSessionWorkspace,
    ProposalRefused,
    SessionNotLive,
)
from maistro.governance.promotion import PromotionApproval
from maistro.graph.definitions import Edge, GraphTemplate, Node
from maistro.graph.durable_runs.stores import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes import BaseNode, NodeContext, register_node
from maistro.graph.proposals import (
    InMemoryProposalStore,
    ProposalEvidence,
    ProposalEvidenceMissing,
    ProposalStatus,
)
from maistro.graph.templates import InMemoryGraphTemplateStore
from maistro.runs.goal_context import goal_context_of
from maistro.runs.model import RunStatus

# ---------------------------------------------------------------------------
# Registered node kinds, mirroring tests/graph/test_dag_validator.py: the
# DAG validator checks kinds against the live registry and per-edge schema
# compatibility, so the fake planner's plans must speak real node kinds.
# ---------------------------------------------------------------------------


class _AIn(BaseModel):
    pass


class _AOut(BaseModel):
    a_result: str


class _ANode(BaseNode[_AIn, _AOut]):
    kind: ClassVar[str] = "test.authoring_a"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _AIn
    output_schema: ClassVar[type[BaseModel]] = _AOut

    async def _execute(self, inputs: _AIn, ctx: NodeContext) -> _AOut:
        return _AOut(a_result="ok")


class _BIn(BaseModel):
    a_result: str


class _BOut(BaseModel):
    b_result: str


class _BNode(BaseNode[_BIn, _BOut]):
    kind: ClassVar[str] = "test.authoring_b"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _BIn
    output_schema: ClassVar[type[BaseModel]] = _BOut

    async def _execute(self, inputs: _BIn, ctx: NodeContext) -> _BOut:
        return _BOut(b_result="ok")


for _cls in (_ANode, _BNode):
    with contextlib.suppress(ValueError):
        register_node(_cls)


def _node(node_id: str, kind: str = "test.authoring_a") -> Node:
    return Node(node_id=node_id, node_type=kind, name=node_id)


def _plan_a_to_b() -> GraphPlan:
    """Two nodes, one edge: the minimal plan the validator accepts."""
    return GraphPlan(
        nodes=(_node("a"), _node("b", "test.authoring_b")),
        edges=(Edge(from_node="a", to_node="b"),),
    )


@dataclass
class _ScriptedPlanner:
    """Deterministic GraphPlanner: returns the plan it was handed.

    Records the requests it saw so tests can assert the planner was asked
    (or, for refused sessions, never asked).
    """

    plan: GraphPlan
    calls: list[AuthoringRequest] = field(default_factory=list)

    async def plan_graph(self, request: AuthoringRequest) -> GraphPlan:
        self.calls.append(request)
        return self.plan


@dataclass
class _RecordingAudit:
    """TemplatePromotionAudit that remembers every event it was asked to record."""

    events: list[tuple[str, str, int]] = field(default_factory=list)

    async def record(self, event: str, template_id: str, version: int) -> None:
        self.events.append((event, template_id, version))


class _AuthoringDurableStore(InMemoryDurableRunStore):
    """The reference store, completed to the full DurableRunStore protocol.

    ``InMemoryDurableRunStore`` predates the protocol's timed-continuation
    scan (``list_due``, #1098) and never grew it — the same gap every
    executor test tolerates by subclassing this store. The authoring path
    exercises create/get only, and every record it admits carries
    ``resume_at=None``, so an empty due scan is the *true* answer here, not
    a stub: completing the surface keeps the service wired to the canonical
    ``DurableRunStore`` protocol rather than to a narrower private slice.
    """

    async def list_due(
        self,
        *,
        now: datetime,
        limit: int = 100,
        after: tuple[str, str] | None = None,
    ) -> list[DurableRunRecord]:
        return []


@dataclass
class _Harness:
    """One wired service over the in-memory reference stores, plus a live session."""

    service: GraphAuthoringService
    sessions: InMemoryAgentSessionStore
    proposals: InMemoryProposalStore
    templates: InMemoryGraphTemplateStore
    durable: _AuthoringDurableStore
    audit: _RecordingAudit
    session: AgentSession


@pytest.fixture
async def harness() -> _Harness:
    sessions = InMemoryAgentSessionStore()
    proposals = InMemoryProposalStore()
    templates = InMemoryGraphTemplateStore()
    durable = _AuthoringDurableStore()
    audit = _RecordingAudit()
    service = GraphAuthoringService(
        sessions=sessions,
        proposals=proposals,
        templates=templates,
        durable_runs=durable,
        promotion_audit=audit,
    )
    session = await sessions.create_session(user_id="user-1", workspace_id="ws-1")
    return _Harness(
        service=service,
        sessions=sessions,
        proposals=proposals,
        templates=templates,
        durable=durable,
        audit=audit,
        session=session,
    )


def _request() -> AuthoringRequest:
    return AuthoringRequest(
        goal_id="goal-1",
        desired_state="triage the inbox daily",
        success_conditions=("inbox empty", "no unread escalation"),
    )


def _evidence() -> ProposalEvidence:
    return ProposalEvidence(notes="authored against the goal's success conditions")


def _approval() -> PromotionApproval:
    return PromotionApproval(approver="user-1", reason="goal needs automation")


async def _author(harness: _Harness, plan: GraphPlan, **overrides):
    defaults = {"name": "inbox-triage", "project_id": "prj-1", "evidence": _evidence()}
    defaults.update(overrides)
    return await harness.service.author_graph(
        harness.session,
        _request(),
        _ScriptedPlanner(plan=plan),
        **defaults,
    )


async def _full_flow(harness: _Harness):
    """Drive plan → proposal → promotion → run, the happy path in three steps.

    The 5 ms sleeps between steps are the conformance suite's ordering
    discipline: µs-resolution ``created_at`` values must strictly increase
    for newest-first audit assertions to be deterministic.
    """
    authored = await _author(harness, _plan_a_to_b())
    await asyncio.sleep(0.005)
    promoted = await harness.service.promote_graph(
        harness.session, authored.proposal.proposal_id, approval=_approval()
    )
    await asyncio.sleep(0.005)
    launched = await harness.service.launch_run(
        harness.session,
        authored.proposal.proposal_id,
        desired_state="triage the inbox daily",
        success_conditions=("inbox empty", "no unread escalation"),
    )
    return authored, promoted, launched


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------


async def test_happy_path_is_a_complete_audit_trail(harness: _Harness) -> None:
    authored, promoted, launched = await _full_flow(harness)
    proposal = authored.proposal

    # Author: a validated graph plus an open proposal in the shared pipeline.
    assert proposal.status is ProposalStatus.PROPOSED
    assert proposal.proposed_by == "user-1"
    assert proposal.goal_id == "goal-1"
    assert proposal.base_version == 1 and proposal.base_content_hash == ""
    assert proposal.candidate_content_hash == authored.graph.content_hash
    assert authored.graph.metadata["entry_node"] == "a"
    assert await harness.proposals.get(proposal.proposal_id) is not None

    # Promote: approved-with-evidence, audited, applied, and active.
    assert promoted.proposal.status is ProposalStatus.APPLIED
    assert promoted.proposal.applied_version == 2
    assert promoted.template.lifecycle == "active"
    # The promoted version is the candidate's snapshot: the same content,
    # through the template family's own hash (which excludes lineage where
    # the Graph snapshot keeps a null one — different function, same fields).
    assert (
        promoted.template.content_hash
        == GraphTemplate.from_graph(
            authored.graph, template_id=proposal.graph_id, version=2
        ).content_hash
    )
    assert promoted.template.nodes == authored.graph.nodes
    assert promoted.template.metadata == authored.graph.metadata
    assert harness.audit.events == [
        ("template_promotion_attempt", proposal.graph_id, 2),
        ("template_promotion_committed", proposal.graph_id, 2),
    ]
    assert await harness.templates.versions(proposal.graph_id) == [2]

    # Launch: a queued durable run attributed to the session user.
    run = launched.record.run
    assert run.status is RunStatus.QUEUED
    assert run.actor_principal_id == "user-1"
    assert run.workspace_id == "ws-1" and run.project_id == "prj-1"
    assert (run.goal_id, run.goal_revision) == ("goal-1", 1)

    # GoalContext conventions: the run projects as goal-driven evidence.
    context = goal_context_of(run.provenance)
    assert context is not None
    assert context.goal_id == "goal-1"
    assert context.goal_revision == "1"
    assert context.desired_state == "triage the inbox daily"
    assert context.success_condition == "inbox empty; no unread escalation"
    assert run.provenance[PROPOSAL_ID_KEY] == proposal.proposal_id
    assert run.provenance[SESSION_ID_KEY] == harness.session.session_id
    assert run.provenance[AUTHORED_GRAPH_HASH_KEY] == authored.graph.content_hash

    # The run executes the exact promoted version, through fresh identities.
    instantiated = run.graph.materialize()
    assert instantiated.source_template is not None
    assert instantiated.source_template.template_id == proposal.graph_id
    assert instantiated.source_template.template_version == 2
    assert instantiated.source_template.template_hash == promoted.template.content_hash
    fetched = await harness.durable.get(run.run_id)
    assert fetched is not None and fetched.run_id == run.run_id

    # The ledger entry: first authoring means an empty baseline.
    ledger = await harness.sessions.list_ledger(harness.session.session_id)
    assert len(ledger) == 1
    assert ledger[0].baseline_graph_hash == ""
    assert ledger[0].candidate_graph_hash == authored.graph.content_hash
    assert ledger[0].verdict is LedgerVerdict.PROMOTED
    assert ledger[0].goal_id == "goal-1"

    # The audit trail reads newest-first as one argument.
    actions = await harness.sessions.list_actions(harness.session.session_id)
    assert [a.kind for a in actions] == [
        RUN_ACTION_KIND,
        PROMOTE_ACTION_KIND,
        AUTHOR_ACTION_KIND,
    ]
    for action in actions:
        assert action.outcome is ActionOutcome.SUCCEEDED
        assert action.user_id == "user-1"
        assert action.reason == {
            "goal_id": "goal-1",
            "proposal_id": proposal.proposal_id,
            "graph_hash": authored.graph.content_hash,
        }


async def test_relaunch_of_same_candidate_does_not_add_a_ledger_iteration(
    harness: _Harness,
) -> None:
    """Re-running the same promoted version is run evidence, not a new iteration."""
    _, _, first = await _full_flow(harness)
    second = await harness.service.launch_run(
        harness.session, first.record.run.provenance[PROPOSAL_ID_KEY]
    )
    assert second.record.run.run_id != first.record.run.run_id
    ledger = await harness.sessions.list_ledger(harness.session.session_id)
    assert len(ledger) == 1
    assert second.ledger.entry_id == ledger[0].entry_id


# ---------------------------------------------------------------------------
# Invalid planner output: refused, audited, nothing registered
# ---------------------------------------------------------------------------


async def test_plan_with_dangling_edge_is_refused_and_nothing_is_registered(
    harness: _Harness,
) -> None:
    plan = GraphPlan(
        nodes=(_node("a"),),
        edges=(Edge(from_node="a", to_node="ghost"),),
    )
    with pytest.raises(Exception, match="constructible Graph"):
        await _author(harness, plan)

    actions = await harness.sessions.list_actions(harness.session.session_id)
    assert len(actions) == 1
    assert actions[0].kind == AUTHOR_ACTION_KIND
    assert actions[0].outcome is ActionOutcome.FAILED
    assert actions[0].reason["goal_id"] == "goal-1"
    assert actions[0].reason["proposal_id"] == ""

    assert await harness.proposals.list_open("ws-1") == []
    assert await harness.templates.list_for_workspace("ws-1") == []
    assert await harness.durable.list_by_status(RunStatus.QUEUED) == []
    assert await harness.durable.list_by_status(RunStatus.CREATED) == []


async def test_plan_with_unknown_node_kind_is_refused_by_the_validator(
    harness: _Harness,
) -> None:
    plan = GraphPlan(
        nodes=(_node("a"), _node("b", "test.not_registered")),
        edges=(Edge(from_node="a", to_node="b"),),
    )
    with pytest.raises(Exception, match="failed DAG validation"):
        await _author(harness, plan)

    actions = await harness.sessions.list_actions(harness.session.session_id)
    assert actions[0].outcome is ActionOutcome.FAILED
    assert any(f["code"] == "unknown_kind" for f in actions[0].detail["findings"])
    assert await harness.proposals.list_open("ws-1") == []
    assert await harness.templates.list_for_workspace("ws-1") == []


# ---------------------------------------------------------------------------
# Never edit an active graph in place
# ---------------------------------------------------------------------------


async def test_active_graph_is_never_mutated_in_place(harness: _Harness) -> None:
    # One plan, authored twice: the same node *and edge* identities both
    # times, because content identity includes them — the same bar the
    # editor's NoOpEdit holds.
    plan = _plan_a_to_b()
    authored = await _author(harness, plan)
    await asyncio.sleep(0.005)
    promoted = await harness.service.promote_graph(
        harness.session, authored.proposal.proposal_id, approval=_approval()
    )
    await asyncio.sleep(0.005)
    await harness.service.launch_run(harness.session, authored.proposal.proposal_id)
    line_id = authored.proposal.graph_id
    head_hash = promoted.template.content_hash

    # The byte-identical plan is an in-place rewrite wearing a version's clothes.
    with pytest.raises(InPlaceEditRefused):
        await _author(harness, plan, template_id=line_id)
    # The refused authoring registered nothing new: exactly one proposal
    # for the line, the one the pipeline rode (and updated in place
    # through approve/apply — the store's own lifecycle, not a second record).
    listed = await harness.proposals.list_for_graph(line_id, workspace_id="ws-1")
    assert [p.proposal_id for p in listed] == [authored.proposal.proposal_id]
    assert await harness.templates.versions(line_id) == [2]

    # A changed plan becomes the next version — the live head untouched.
    changed = GraphPlan(
        nodes=(_node("a"), _node("b", "test.authoring_b"), _node("c")),
        edges=(Edge(from_node="a", to_node="b"), Edge(from_node="b", to_node="c")),
    )
    second = await _author(harness, changed, template_id=line_id)
    assert second.proposal.base_version == 2
    # The base hash is the incumbent's *graph-space* hash: the same space
    # the ledger chain and the audit reasons speak, so the chain holds.
    assert second.proposal.base_content_hash == authored.graph.content_hash
    assert await harness.templates.versions(line_id) == [2]
    head_v2 = await harness.templates.get(line_id, version=2)
    assert head_v2 is not None and head_v2.content_hash == head_hash

    # Promoting the second proposal mints v3; v2 stays addressable and
    # unchanged — the diff-and-roll-back door.
    await asyncio.sleep(0.005)
    promoted_second = await harness.service.promote_graph(
        harness.session, second.proposal.proposal_id, approval=_approval()
    )
    assert promoted_second.proposal.applied_version == 3
    assert await harness.templates.versions(line_id) == [2, 3]
    v2_after = await harness.templates.get(line_id, version=2)
    assert v2_after is not None and v2_after.content_hash == head_hash

    # The ledger chain follows: entry N's candidate is entry N+1's baseline
    # — in the graph-hash space the proposal, ledger, and audit reasons share.
    await asyncio.sleep(0.005)
    await harness.service.launch_run(harness.session, second.proposal.proposal_id)
    ledger = await harness.sessions.list_ledger(harness.session.session_id)
    assert len(ledger) == 2
    assert ledger[0].baseline_graph_hash == ""
    assert ledger[0].candidate_graph_hash == authored.graph.content_hash
    assert ledger[1].baseline_graph_hash == authored.graph.content_hash
    assert ledger[1].candidate_graph_hash == second.proposal.candidate_content_hash


# ---------------------------------------------------------------------------
# Evidence fence and pipeline gates
# ---------------------------------------------------------------------------


async def test_hollow_proposal_cannot_be_promoted(harness: _Harness) -> None:
    authored = await _author(harness, _plan_a_to_b(), evidence=None)
    await asyncio.sleep(0.005)
    with pytest.raises(ProposalEvidenceMissing):
        await harness.service.promote_graph(
            harness.session, authored.proposal.proposal_id, approval=_approval()
        )

    # Refused with a FAILED action, and the world did not move.
    actions = await harness.sessions.list_actions(harness.session.session_id)
    assert actions[0].kind == PROMOTE_ACTION_KIND
    assert actions[0].outcome is ActionOutcome.FAILED
    still_proposed = await harness.proposals.get(authored.proposal.proposal_id)
    assert still_proposed is not None
    assert still_proposed.status is ProposalStatus.PROPOSED
    assert await harness.templates.versions(authored.proposal.graph_id) == []


async def test_unapplied_proposal_cannot_be_launched(harness: _Harness) -> None:
    authored = await _author(harness, _plan_a_to_b())
    with pytest.raises(ProposalRefused, match="not applied"):
        await harness.service.launch_run(harness.session, authored.proposal.proposal_id)
    assert await harness.durable.list_by_status(RunStatus.QUEUED) == []


async def test_foreign_workspace_proposal_is_refused(harness: _Harness) -> None:
    stranger = await harness.sessions.create_session(user_id="user-2", workspace_id="ws-2")
    authored = await _author(harness, _plan_a_to_b())
    with pytest.raises(NotInSessionWorkspace, match="workspace"):
        await harness.service.promote_graph(
            stranger, authored.proposal.proposal_id, approval=_approval()
        )


async def test_a_closed_session_cannot_author(harness: _Harness) -> None:
    await harness.sessions.set_status(harness.session.session_id, AgentSessionStatus.CLOSED)
    planner = _ScriptedPlanner(plan=_plan_a_to_b())
    with pytest.raises(SessionNotLive):
        await harness.service.author_graph(
            harness.session, _request(), planner, name="x", project_id="prj-1"
        )
    assert planner.calls == []


# ---------------------------------------------------------------------------
# HITL: awaiting confirmation, once
# ---------------------------------------------------------------------------


async def test_hitl_pause_records_one_awaiting_confirmation_action(
    harness: _Harness,
) -> None:
    _, _, launched = await _full_flow(harness)
    run_id = launched.record.run_id

    # Before the pause, the monitor answers "not waiting" with None.
    assert await harness.service.note_awaiting_confirmation(harness.session, run_id) is None

    # The durable run reaches a HITL pause — simulated through the store the
    # same way the runtime would write it, with a pause entry on the frontier.
    record = await harness.durable.get(run_id)
    assert record is not None
    entry_node = record.run.graph.materialize().metadata["entry_node"]
    resume_at = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    paused = DurableRunRecord(
        run=record.run.model_copy(update={"status": RunStatus.PAUSED}),
        graph_state=GraphExecutionState(
            run_id=run_id,
            active_node_ids=(entry_node,),
            metadata={
                "pauses": {entry_node: {"kind": "hitl", "resume_at": resume_at}},
            },
        ),
        version=record.version + 1,
    )
    await harness.durable.update(paused)

    action = await harness.service.note_awaiting_confirmation(harness.session, run_id)
    assert action is not None
    assert action.kind == HITL_ACTION_KIND
    assert action.outcome is ActionOutcome.AWAITING_CONFIRMATION
    assert action.reason == {
        "goal_id": "goal-1",
        "proposal_id": launched.record.run.provenance[PROPOSAL_ID_KEY],
        "graph_hash": launched.record.run.provenance[AUTHORED_GRAPH_HASH_KEY],
    }
    assert action.detail["run_id"] == run_id
    assert action.detail["node_id"] == entry_node
    assert action.detail["resume_at"] == resume_at

    # Idempotent: the second note returns the recorded action, not a duplicate.
    again = await harness.service.note_awaiting_confirmation(harness.session, run_id)
    assert again is not None and again.action_id == action.action_id

    # The monitor never touches the run: the answer flow belongs to
    # submit_hitl_answer, which these tests deliberately do not rebuild.
    still = await harness.durable.get(run_id)
    assert still is not None
    assert still.status is RunStatus.PAUSED
