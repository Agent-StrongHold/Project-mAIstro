"""Slice 4 of epic #27: endogenous task proposals as ordinary authorized work.

What these tests pin (acceptance criteria of the slice):

1. A proposal IS a canonical Goal / backlog item an auditor can trace (the
   revision chain names the extension as author; the item carries the
   proposal source and tag); no Turing-private work list exists — a
   structural scan of the package source backs the claim.
2. A proposal executes only through the canonical spine: proposing admits no
   Run, the ordinary reconciler picks it up like any other Goal, and
   refusing the proposal (the canonical ``cancelled`` transition) refuses
   the work end to end — a reconciler pass over a refused proposal decides
   nothing and admits nothing. A refused *creation* (no authority) writes
   nothing.
3. Wake mechanics are the canonical Goal wakes: the wake that makes a
   proposal due is the ``WakeFact`` the canonical bridge records on commit,
   left undispatched for the ordinary loop; over a raw seam the proposal
   wakes nothing at all. Nothing here sleeps, schedules, or runs anything.
4. Two-Workspace isolation: one Workspace's proposals neither count against
   nor consume another Workspace's bound, backlog capacity, or claim leases.
5. Bounded cardinality: runaway drives stop at the per-Workspace bound with
   nothing written past it, human work is never counted against the bound,
   and the bound is a projection of canonical state (refusing one proposal
   frees capacity; a fresh seam over the same store sees the same count).
   The bound is one envelope shared by both proposal paths, each side of the
   count taken under the identity that store authorizes — the Goal seam for
   the Workspace principal, the backlog surface for the agent actor — and a
   scan that cannot complete refuses admission instead of undercounting.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from maistro.agents.self_edit import base_envelope
from maistro.backlog.agent_surface import AgentBacklogSurface, AgentSurfaceError
from maistro.backlog.model import BacklogItemStatus
from maistro.backlog.store import InMemoryBacklogStore
from maistro.events.envelope import InMemoryEventStore
from maistro.events.publisher import CanonicalEventPublisher
from maistro.goals import GoalNotVisible, GoalRevisionDraft, GoalStatus, ScopedGoalStore
from maistro.goals.reconciliation import (
    GOAL_CHANGED_EVENT_TYPE,
    GoalReconciler,
    PolicyDecision,
    WakeReason,
    goal_changed_event_id,
)
from maistro.goals.reconciliation import GoalStatus as ControlStatus
from maistro.goals.reconciliation.discovery import CanonicalGoalChangeBridge
from maistro.goals.reconciliation.store import InMemoryGoalStore as ControlStore
from maistro.goals.store import InMemoryGoalStore
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore
from maistro_turing import initiative
from maistro_turing.goal_persistence import REVISION_AUTHOR, active_goals, goal_revisions
from maistro_turing.initiative import (
    MAX_OPEN_PROPOSALS_PER_WORKSPACE,
    PROPOSAL_SOURCE,
    PROPOSAL_TAG,
    ProposalBudgetExhausted,
    count_open_goal_proposals,
    ensure_endogenous_initiative_enabled,
    open_backlog_proposals,
    open_goal_proposals,
    propose_backlog_item,
    propose_goal,
    refuse_goal_proposal,
)
from maistro_turing.self_edit import TuringCapability, install_turing_self_edit

PRINCIPAL_A = "principal-a"
PRINCIPAL_B = "principal-b"
ROOT_AGENT = "agent-root-1"
WORKSPACE_A = "ws-alpha"
WORKSPACE_B = "ws-beta"
PROJECT_A = "prj-alpha"
PROJECT_B = "prj-beta"
WS_ITEM_A = "ws-items-alpha"
WS_ITEM_B = "ws-items-beta"


# ---------------------------------------------------------------- fixtures --


async def _two_workspaces() -> InMemoryWorkspaceStore:
    workspaces = InMemoryWorkspaceStore()
    await workspaces.create(creator_user_id=PRINCIPAL_A, name="Alpha", workspace_id=WORKSPACE_A)
    await workspaces.create(creator_user_id=PRINCIPAL_B, name="Beta", workspace_id=WORKSPACE_B)
    # Proposing a Goal is an ADMINISTER decision at the seam; the creator
    # holds it. A is additionally a *viewer* of B so reads succeed there
    # while writes must still refuse — that is the cross-workspace posture.
    await workspaces.set_membership(WORKSPACE_B, user_id=PRINCIPAL_A, role=WorkspaceRole.MEMBER)
    return workspaces


def _seam(
    workspaces: InMemoryWorkspaceStore, store: InMemoryGoalStore | None = None
) -> ScopedGoalStore:
    return ScopedGoalStore(store or InMemoryGoalStore(), workspaces)


def _bridged_seam(
    workspaces: InMemoryWorkspaceStore, control: ControlStore, events: InMemoryEventStore
) -> ScopedGoalStore:
    """The composition root's stack: seam over the canonical change bridge."""
    bridge = CanonicalGoalChangeBridge(
        InMemoryGoalStore(), control, CanonicalEventPublisher(events)
    )
    return ScopedGoalStore(bridge, workspaces)


def _item_roles(roles: dict[str, str]):
    """An authorize callable backed by a static role table over item workspaces."""

    async def authorize(actor: str, workspace_id: str, action: str):
        if workspace_id not in (WS_ITEM_A, WS_ITEM_B):
            return None
        return roles.get((actor, workspace_id))  # type: ignore[return-value]

    return authorize


def _item_surface(
    roles: dict[str, str], store: InMemoryBacklogStore | None = None
) -> AgentBacklogSurface:
    return AgentBacklogSurface(store or InMemoryBacklogStore(), _item_roles(roles))


def _install(capabilities: frozenset[TuringCapability] | None = None) -> object:
    base = base_envelope(
        editable_prompt_sections=frozenset({"style"}),
        authorized_binding_ids=frozenset({"binding-1"}),
        memory_retrieval_strategies=frozenset({"recent"}),
    )
    return install_turing_self_edit(
        base,
        capabilities=capabilities
        if capabilities is not None
        else frozenset({TuringCapability.ENDOGENOUS_INITIATIVE, TuringCapability.REFLECTION}),
        graph_editor=_GraphEditorDouble(),
        gate=_GateDouble(),
        max_graph_ops=base.max_graph_ops,
    )


class _GraphEditorDouble:
    def expand_operation_bound(self, bound: int) -> None: ...


class _GateDouble:
    def configure(self, envelope: object) -> object:
        return self


class _RecordingPolicy:
    """The #805 decision half, reduced to "decide nothing, record the facts"."""

    def __init__(self) -> None:
        self.seen: list[Any] = []

    async def decide(self, facts: Any) -> PolicyDecision:
        self.seen.append(facts)
        return PolicyDecision(blocked_reason="test policy decides nothing")


async def _propose(goals: ScopedGoalStore, n: int, *, max_open: int | None = None) -> list[Any]:
    made = []
    for i in range(n):
        made.append(
            await propose_goal(
                goals,
                principal_id=PRINCIPAL_A,
                agent_id=ROOT_AGENT,
                workspace_id=WORKSPACE_A,
                project_id=PROJECT_A,
                desired_state=f"proposal {i}",
                **({"max_open": max_open} if max_open is not None else {}),
            )
        )
    return made


# --------------------------------------------------------------------------
# 1. A proposal is canonical, traceable work; there is no private list
# --------------------------------------------------------------------------


async def test_proposal_is_a_canonical_goal_of_the_root_agent_traceable_by_an_auditor() -> None:
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)

    goal = await propose_goal(
        goals,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="Write a reflection on this week's runs",
        success_conditions=("reflection stored",),
        stop_conditions=("warden blocks",),
    )

    # It is a Goal like any other: readable through the seam, parented on the
    # Project, accountable to the root Agent, revision 1 of an append-only
    # chain whose author is the extension — the audit trail an operator reads.
    read = await goals.get_goal(goal.goal_id, principal_id=PRINCIPAL_A)
    assert read is not None and read.goal_id == goal.goal_id
    assert (read.workspace_id, read.project_id, read.agent_id) == (
        WORKSPACE_A,
        PROJECT_A,
        ROOT_AGENT,
    )
    assert read.status == GoalStatus.ACTIVE and read.current_revision == 1
    chain = await goal_revisions(goals, principal_id=PRINCIPAL_A, goal_id=goal.goal_id)
    assert [r.author for r in chain] == [REVISION_AUTHOR]
    assert chain[0].desired_state == "Write a reflection on this week's runs"
    assert chain[0].success_conditions == ("reflection stored",)
    # Slice 1's projections see it too: it is not a separate kind of thing.
    assert [
        g.goal_id
        for g in await active_goals(
            goals, principal_id=PRINCIPAL_A, agent_id=ROOT_AGENT, workspace_id=WORKSPACE_A
        )
    ] == [goal.goal_id]
    assert [
        g.goal_id
        for g in await open_goal_proposals(
            goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A
        )
    ] == [goal.goal_id]


async def test_backlog_proposal_is_an_ordinary_item_that_competes_for_selection() -> None:
    store = InMemoryBacklogStore()
    surface = _item_surface(
        {(ROOT_AGENT, WS_ITEM_A): "editor", ("human:owner", WS_ITEM_A): "owner"}, store
    )

    item = await propose_backlog_item(
        surface,
        actor=ROOT_AGENT,
        workspace_id=WS_ITEM_A,
        title="Curiosity: emergence in distributed networks",
        details="research notes",
        tags=("curiosity",),
        goal_id="goal-7",
        goal_revision=1,
    )

    assert item.status == BacklogItemStatus.OPEN
    assert item.created_by == ROOT_AGENT
    assert item.source == PROPOSAL_SOURCE
    assert item.tags == (PROPOSAL_TAG, "curiosity")
    assert (item.goal_id, item.goal_revision) == ("goal-7", 1)
    assert [
        i.item_id
        for i in await open_backlog_proposals(surface, actor=ROOT_AGENT, workspace_id=WS_ITEM_A)
    ] == [item.item_id]

    # It is selected and claimed like any other item, under ordinary leases.
    picked = await surface.select(actor=ROOT_AGENT, workspace_id=WS_ITEM_A)
    assert picked is not None and picked.item.item_id == item.item_id
    claim = await surface.claim(item.item_id, actor=ROOT_AGENT)
    await surface.release(item.item_id, actor=ROOT_AGENT, claim_id=claim.claim_id)

    # An operator's item is not a proposal and is not counted as one.
    await surface.create_item(actor="human:owner", workspace_id=WS_ITEM_A, title="Human work")
    assert len(await open_backlog_proposals(surface, actor=ROOT_AGENT, workspace_id=WS_ITEM_A)) == 1


def _package_source() -> str:
    package = Path(__file__).resolve().parents[1] / "src" / "maistro_turing"
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(package.rglob("*.py")))


def _initiative_source() -> str:
    package = Path(__file__).resolve().parents[1] / "src" / "maistro_turing"
    return (package / "initiative.py").read_text(encoding="utf-8")


def test_no_private_work_list_or_scheduler_is_introduced() -> None:
    """A structural scan of the *code* (AST), so prose cannot hide a queue."""
    tree = ast.parse(_initiative_source())

    # It composes exactly the canonical seams and slice 1's persistence, and
    # imports no execution machinery: execution happens only as
    # Goal -> Graph -> Run -> NodeRun -> Attempt, never from here.
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert any(m.startswith("maistro.goals") for m in imported)
    assert "maistro.backlog.agent_surface" in imported
    assert any(m.startswith("maistro_turing.goal_persistence") for m in imported)
    for module in imported:
        assert not module.startswith(("maistro.runs", "maistro.graph", "asyncio")), module

    # The only class is the refusal exception; nothing has state.
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    assert [c.name for c in classes] == ["ProposalBudgetExhausted"]
    assert [ast.unparse(b) for b in classes[0].bases] == ["RuntimeError"]
    functions = [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    assert all(
        arg.arg != "self" for fn in functions for arg in fn.args.args + fn.args.kwonlyargs
    ), "a bound method would mean a stateful object"
    assert not any(isinstance(n, (ast.Global, ast.Nonlocal)) for n in ast.walk(tree))

    # No module-level mutable container could hold work between calls (the
    # ``__all__`` export list is the one dunder exempt: it names, it holds).
    for node in tree.body:
        if isinstance(node, ast.Assign) and all(
            isinstance(t, ast.Name) and t.id.startswith("__") and t.id.endswith("__")
            for t in node.targets
        ):
            continue
        if isinstance(node, ast.Assign) and isinstance(node.value, (ast.List, ast.Dict, ast.Set)):
            raise AssertionError(f"module-level mutable container at line {node.lineno}")
        if isinstance(node, ast.AnnAssign) and isinstance(
            node.value, (ast.List, ast.Dict, ast.Set)
        ):
            raise AssertionError(f"module-level mutable container at line {node.lineno}")
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            raise AssertionError(f"module-level call could build a container at line {node.lineno}")

    # Nothing sleeps, schedules, retries, spawns, or admits: no second
    # scheduler and no latency-bearing decision hidden inside execution
    # (ADR-081426-fb9f §3).
    called = {
        n.func.id if isinstance(n.func, ast.Name) else n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    for forbidden in (
        "sleep",
        "Timer",
        "call_later",
        "call_at",
        "create_task",
        "ensure_future",
        "gather",
        "wait_for",
        "deque",
        "admit",
        "reconcile",
        "wake",
        "record_wake",
    ):
        assert forbidden not in called, forbidden
    # No attribute is ever set on anything: the surface writes no object state.
    assert not any(
        isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, ast.Store)
        for n in ast.walk(tree)
    )

    # No other module in the package grew a scheduler/queue/registry of work.
    package_tree = ast.parse(_package_source())
    names = {n.name for n in ast.walk(package_tree) if isinstance(n, ast.ClassDef)}
    assert not [
        n for n in names if re.search(r"Scheduler|WorkQueue|WorkList|ProposalQueue|TaskRegistry", n)
    ]


# --------------------------------------------------------------------------
# 2. Execution only through the spine; refusal refuses end to end
# --------------------------------------------------------------------------


async def test_proposal_admits_no_work_and_the_ordinary_reconciler_picks_it_up() -> None:
    workspaces = await _two_workspaces()
    control = ControlStore()
    goals = _bridged_seam(workspaces, control, InMemoryEventStore())

    goal = await propose_goal(
        goals,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="do the thing",
    )

    # The proposal committed a Goal and enrolled it; it admitted no Run.
    assert await control.get_goal(goal.goal_id) is not None
    assert await control.pending_admissions(goal.goal_id) == []

    # Execution is the ordinary reconciler's, over the ordinary facts.
    policy = _RecordingPolicy()
    reconciler = GoalReconciler(control, policy, holder="reconciler-alpha")
    outcome = await reconciler.reconcile(goal.goal_id)
    assert outcome.claimed is True and outcome.error is None
    assert len(policy.seen) == 1
    assert policy.seen[0].goal.goal_id == goal.goal_id


async def test_refusing_a_proposal_refuses_the_work_end_to_end() -> None:
    workspaces = await _two_workspaces()
    control = ControlStore()
    goals = _bridged_seam(workspaces, control, InMemoryEventStore())
    goal = await propose_goal(
        goals,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="something a drive wants",
    )
    policy = _RecordingPolicy()
    reconciler = GoalReconciler(control, policy, holder="reconciler-alpha")
    assert (await reconciler.reconcile(goal.goal_id)).claimed is True

    refused = await refuse_goal_proposal(
        goals, principal_id=PRINCIPAL_A, goal_id=goal.goal_id, expected_revision=1
    )
    assert refused.status == GoalStatus.CANCELLED

    # End to end: the control row is withdrawn, the Goal is no longer open
    # work, and a reconciler pass over it decides nothing and admits nothing.
    assert (await control.get_goal(goal.goal_id)).status == ControlStatus.WITHDRAWN  # type: ignore[union-attr]
    assert (
        await open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A) == []
    )
    assert (
        await active_goals(
            goals, principal_id=PRINCIPAL_A, agent_id=ROOT_AGENT, workspace_id=WORKSPACE_A
        )
        == []
    )
    after = await reconciler.reconcile(goal.goal_id)
    assert after.claimed is False and after.decided is False and after.admissions == []
    assert len(policy.seen) == 1  # unchanged: no decision was asked of the policy
    assert await control.pending_admissions(goal.goal_id) == []


async def test_refusal_through_the_turing_surface_only_touches_its_own_proposals() -> None:
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    human_goal = await goals.create_goal(
        principal_id=PRINCIPAL_A,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        agent_id=ROOT_AGENT,
        draft=GoalRevisionDraft(desired_state="operator work", author="human"),
    )
    with pytest.raises(ValueError, match="is not a proposal of"):
        await refuse_goal_proposal(
            goals, principal_id=PRINCIPAL_A, goal_id=human_goal.goal_id, expected_revision=1
        )
    kept = await goals.get_goal(human_goal.goal_id, principal_id=PRINCIPAL_A)
    assert kept is not None and kept.status == GoalStatus.ACTIVE


async def test_a_refused_creation_writes_nothing() -> None:
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    store = goals.goal_store

    # A principal with no authority in the Workspace is refused by the seam,
    # and the refusal is total: no Goal, no revision, nothing to reconcile.
    with pytest.raises(GoalNotVisible):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_B,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="intrusive",
        )
    assert await store.list_goals(WORKSPACE_A) == []
    assert (
        await open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A) == []
    )

    # Same posture on the backlog path: an actor without write access files
    # nothing, and a stranger's workspace answers with the same refusal.
    item_store = InMemoryBacklogStore()
    surface = _item_surface(
        {("viewer", WS_ITEM_A): "viewer", (ROOT_AGENT, WS_ITEM_A): "editor"}, item_store
    )
    with pytest.raises(AgentSurfaceError, match="may not write"):
        await propose_backlog_item(surface, actor="viewer", workspace_id=WS_ITEM_A, title="nope")
    with pytest.raises(AgentSurfaceError, match="may not read"):
        await propose_backlog_item(surface, actor=ROOT_AGENT, workspace_id=WS_ITEM_B, title="nope")
    assert await item_store.list_items(WS_ITEM_A) == []
    assert await item_store.list_items(WS_ITEM_B) == []


# --------------------------------------------------------------------------
# 3. Wakes are the canonical Goal wakes; nothing here decides under latency
# --------------------------------------------------------------------------


async def test_the_wake_behind_a_proposal_is_the_canonical_bridges() -> None:
    workspaces = await _two_workspaces()
    control = ControlStore()
    events = InMemoryEventStore()
    goals = _bridged_seam(workspaces, control, events)

    goal = await propose_goal(
        goals,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="wake me through the loop",
    )

    # Exactly the wake the canonical bridge records for a committed Goal
    # creation: the declarative GOAL_WAKE_PATTERNS entry, keyed by the
    # canonical event id. Recorded — not dispatched: consumption is the
    # ordinary loop's asynchronous step, never inline with the proposal.
    wakes = await control.pending_wakes(goal.goal_id)
    assert len(wakes) == 1
    (wake,) = wakes
    assert wake.reason is WakeReason.GOAL_REVISION
    assert wake.unblocks is True
    assert wake.correlation_id == goal_changed_event_id(
        goal.goal_id, "created", goal.created_at.isoformat()
    )
    assert wake.dispatched_at is None
    published = await events.get(wake.correlation_id)
    assert published is not None and published.type == GOAL_CHANGED_EVENT_TYPE


async def test_over_a_raw_seam_the_proposal_wakes_nothing_itself() -> None:
    workspaces = await _two_workspaces()
    control = ControlStore()
    goals = _seam(workspaces)  # no bridge composed: control plane dormant

    goal = await propose_goal(
        goals,
        principal_id=PRINCIPAL_A,
        agent_id=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        desired_state="raw",
    )
    # The extension has no control-plane handle at all: it neither enrolled
    # nor woke the Goal. Waking is the composed deployment's canonical act.
    assert await control.get_goal(goal.goal_id) is None
    assert await control.pending_wakes() == []
    assert goal.status == GoalStatus.ACTIVE


# --------------------------------------------------------------------------
# 4. Cross-Workspace isolation
# --------------------------------------------------------------------------


async def test_one_workspaces_proposals_cannot_consume_another_workspaces_budget_or_leases() -> (
    None
):
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    bound = 2

    # Alpha is at its bound of proposals.
    goals = _seam(workspaces)
    await _propose(goals, bound, max_open=bound)
    with pytest.raises(ProposalBudgetExhausted):
        await _propose(goals, 1, max_open=bound)

    # Alpha's principal is only a member of Beta: it has no authority to add
    # to Beta's work surface. Refused by the seam, nothing written.
    with pytest.raises(GoalNotVisible):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_B,
            project_id=PROJECT_B,
            desired_state="alpha reaching into beta",
        )
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_B, workspace_id=WORKSPACE_B)
        == 0
    )

    # Alpha's full bound does not touch Beta's: Beta's own principal proposes
    # freely, up to Beta's own bound, and no further.
    for i in range(bound):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_B,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_B,
            project_id=PROJECT_B,
            desired_state=f"beta {i}",
            max_open=bound,
        )
    with pytest.raises(ProposalBudgetExhausted):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_B,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_B,
            project_id=PROJECT_B,
            desired_state="beta overflow",
            max_open=bound,
        )

    # Alpha's principal can read Beta's proposal count (membership) but can
    # neither add to Beta's work surface nor withdraw Beta's proposals. With
    # Beta full, the budget pre-check — a read — refuses before the write is
    # even attempted; either way nothing is written.
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_B)
        == bound
    )
    beta_goal = (
        await open_goal_proposals(goals, principal_id=PRINCIPAL_B, workspace_id=WORKSPACE_B)
    )[0]
    with pytest.raises(ProposalBudgetExhausted):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_B,
            project_id=PROJECT_B,
            desired_state="alpha reaching into beta",
            max_open=bound,
        )
    with pytest.raises(GoalNotVisible):
        await refuse_goal_proposal(
            goals, principal_id=PRINCIPAL_A, goal_id=beta_goal.goal_id, expected_revision=1
        )
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_B, workspace_id=WORKSPACE_B)
        == bound
    )
    assert (
        await goals.get_goal(beta_goal.goal_id, principal_id=PRINCIPAL_B)
    ).status == GoalStatus.ACTIVE  # type: ignore[union-attr]
    # A principal with no relationship to Alpha cannot even see its count.
    with pytest.raises(GoalNotVisible):
        await open_goal_proposals(goals, principal_id=PRINCIPAL_B, workspace_id=WORKSPACE_A)


async def test_backlog_proposals_and_leases_are_workspace_scoped() -> None:
    store = InMemoryBacklogStore()
    roles = {
        ("agent:a", WS_ITEM_A): "editor",
        ("agent:a", WS_ITEM_B): "viewer",  # reads Beta, may not write it
        ("agent:b", WS_ITEM_B): "editor",
    }
    surface = _item_surface(roles, store)
    bound = 1

    a_item = await propose_backlog_item(
        surface, actor="agent:a", workspace_id=WS_ITEM_A, title="alpha proposal", max_open=bound
    )
    b_item = await propose_backlog_item(
        surface, actor="agent:b", workspace_id=WS_ITEM_B, title="beta proposal", max_open=bound
    )
    # Each Workspace's bound is its own.
    with pytest.raises(ProposalBudgetExhausted):
        await propose_backlog_item(
            surface, actor="agent:a", workspace_id=WS_ITEM_A, title="alpha overflow", max_open=bound
        )
    # Alpha cannot file into Beta (member, not editor), and Beta has no
    # relationship to Alpha at all — refused at the budget pre-check's read;
    # neither writes anything.
    with pytest.raises(AgentSurfaceError, match="may not write"):
        await propose_backlog_item(surface, actor="agent:a", workspace_id=WS_ITEM_B, title="x")
    with pytest.raises(AgentSurfaceError, match="may not read"):
        await propose_backlog_item(surface, actor="agent:b", workspace_id=WS_ITEM_A, title="x")
    assert (
        len(await store.list_items(WS_ITEM_A)) == 1 and len(await store.list_items(WS_ITEM_B)) == 1
    )
    # Leases are the ordinary ones and stop at the Workspace edge.
    b_claim = await surface.claim(b_item.item_id, actor="agent:b")
    with pytest.raises(AgentSurfaceError, match="may not claim"):
        await surface.claim(a_item.item_id, actor="agent:b")
    with pytest.raises(AgentSurfaceError, match="may not write"):
        await surface.write(
            b_item.item_id, actor="agent:a", expected_version=1, title="riding the lease"
        )
    assert (await store.active_claim(b_item.item_id)).claim_id == b_claim.claim_id


# --------------------------------------------------------------------------
# 5. Bounded cardinality
# --------------------------------------------------------------------------


async def test_runaway_drives_cannot_exhaust_the_work_surface() -> None:
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    store = goals.goal_store
    bound = 3

    made, refused = [], 0
    for i in range(50):
        try:
            made.append(
                await propose_goal(
                    goals,
                    principal_id=PRINCIPAL_A,
                    agent_id=ROOT_AGENT,
                    workspace_id=WORKSPACE_A,
                    project_id=PROJECT_A,
                    desired_state=f"drive {i}",
                    max_open=bound,
                )
            )
        except ProposalBudgetExhausted as exc:
            refused += 1
            assert "nothing was written" in str(exc)
    assert (len(made), refused) == (bound, 47)
    # The Workspace's Goal surface holds exactly the bound of proposals and
    # nothing from the refused attempts.
    assert len(await store.list_goals(WORKSPACE_A)) == bound
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A)
        == bound
    )

    # Human work is never counted against the bound and still lands at it.
    human = await goals.create_goal(
        principal_id=PRINCIPAL_A,
        workspace_id=WORKSPACE_A,
        project_id=PROJECT_A,
        agent_id=ROOT_AGENT,
        draft=GoalRevisionDraft(desired_state="operator work", author="human"),
    )
    assert human.status == GoalStatus.ACTIVE
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A)
        == bound
    )
    with pytest.raises(ProposalBudgetExhausted):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="still bounded",
            max_open=bound,
        )


async def test_runaway_backlog_proposals_are_bounded_and_human_items_still_land() -> None:
    store = InMemoryBacklogStore()
    surface = _item_surface(
        {(ROOT_AGENT, WS_ITEM_A): "editor", ("human:owner", WS_ITEM_A): "owner"}, store
    )
    bound = 2
    made = 0
    for i in range(20):
        try:
            await propose_backlog_item(
                surface,
                actor=ROOT_AGENT,
                workspace_id=WS_ITEM_A,
                title=f"drive {i}",
                max_open=bound,
            )
            made += 1
        except ProposalBudgetExhausted:
            pass
    assert made == bound
    assert len(await store.list_items(WS_ITEM_A)) == bound
    human = await surface.create_item(
        actor="human:owner", workspace_id=WS_ITEM_A, title="operator work"
    )
    assert human.source == "human"
    assert (
        len(await open_backlog_proposals(surface, actor=ROOT_AGENT, workspace_id=WS_ITEM_A))
        == bound
    )
    with pytest.raises(ProposalBudgetExhausted):
        await propose_backlog_item(
            surface, actor=ROOT_AGENT, workspace_id=WS_ITEM_A, title="x", max_open=bound
        )


async def test_the_bound_is_a_projection_of_canonical_state_not_a_counter() -> None:
    workspaces = await _two_workspaces()
    store = InMemoryGoalStore()
    goals = _seam(workspaces, store)
    await _propose(goals, MAX_OPEN_PROPOSALS_PER_WORKSPACE)
    with pytest.raises(ProposalBudgetExhausted):
        await _propose(goals, 1)

    # Refusing one proposal frees capacity — the bound follows the record.
    first = (await open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A))[
        0
    ]
    await refuse_goal_proposal(
        goals, principal_id=PRINCIPAL_A, goal_id=first.goal_id, expected_revision=1
    )
    await _propose(goals, 1)
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A)
        == MAX_OPEN_PROPOSALS_PER_WORKSPACE
    )

    # A "restart" — a fresh seam over the same durable store, nothing of the
    # extension carried over — sees the same count and the same bound.
    restarted = _seam(workspaces, store)
    assert (
        await count_open_goal_proposals(
            restarted, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A
        )
        == MAX_OPEN_PROPOSALS_PER_WORKSPACE
    )
    with pytest.raises(ProposalBudgetExhausted):
        await propose_goal(
            restarted,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="after restart",
        )


# --------------------------------------------------------------------------
# 5b. One budget across both proposal paths
# --------------------------------------------------------------------------


def _ws_surface(store: InMemoryBacklogStore) -> AgentBacklogSurface:
    """An item surface over WORKSPACE_A, authorized for the agent actor."""

    async def authorize(actor: str, workspace_id: str, action: str):
        if workspace_id == WORKSPACE_A:
            return {(ROOT_AGENT, WORKSPACE_A): "editor"}.get((actor, workspace_id))
        return None

    return AgentBacklogSurface(store, authorize)


async def test_the_bound_is_shared_across_both_proposal_paths() -> None:
    """The Workspace holds one proposal budget across both canonical paths.

    ``MAX_OPEN_PROPOSALS_PER_WORKSPACE`` bounds open Goals *plus* open items
    from the extension: a Workspace that has spent the bound through one
    proposal path cannot take a second budget through the other. Each side of
    the count runs under the identity that store authorizes — the Goal seam
    for the Workspace principal, the backlog surface for the agent actor —
    and both are filtered to the same Workspace.
    """
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    store = InMemoryBacklogStore()
    surface = _ws_surface(store)
    bound = 2

    # The bound spent through the Goal path closes the item path: the item
    # proposal counts the Workspace's open Goal proposals and refuses before
    # any write.
    await _propose(goals, bound)
    with pytest.raises(ProposalBudgetExhausted):
        await propose_backlog_item(
            surface,
            actor=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            title="second budget",
            goals=goals,
            principal_id=PRINCIPAL_A,
            max_open=bound,
        )
    assert len(await store.list_items(WORKSPACE_A)) == 0

    # The mirror direction: a fresh Goal surface, the bound spent on items
    # refuses a Goal proposal that counts them.
    item_store = InMemoryBacklogStore()
    for i in range(bound):
        await propose_backlog_item(
            _ws_surface(item_store), actor=ROOT_AGENT, workspace_id=WORKSPACE_A, title=f"item {i}"
        )
    goals_fresh = _seam(workspaces, InMemoryGoalStore())
    with pytest.raises(ProposalBudgetExhausted):
        await propose_goal(
            goals_fresh,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="second budget",
            backlog_surface=_ws_surface(item_store),
            max_open=bound,
        )
    assert await goals_fresh.goal_store.list_goals(WORKSPACE_A) == []

    # The shared envelope follows the record: refusing one Goal proposal frees
    # capacity on the item path, and the freed capacity is spent exactly once.
    first = (await open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A))[
        0
    ]
    await refuse_goal_proposal(
        goals, principal_id=PRINCIPAL_A, goal_id=first.goal_id, expected_revision=1
    )
    await propose_backlog_item(
        surface,
        actor=ROOT_AGENT,
        workspace_id=WORKSPACE_A,
        title="capacity freed by the refused Goal",
        goals=goals,
        principal_id=PRINCIPAL_A,
        max_open=bound,
    )
    assert len(await store.list_items(WORKSPACE_A)) == 1
    with pytest.raises(ProposalBudgetExhausted):
        await propose_backlog_item(
            surface,
            actor=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            title="one more than the shared bound allows",
            goals=goals,
            principal_id=PRINCIPAL_A,
            max_open=bound,
        )
    assert len(await store.list_items(WORKSPACE_A)) == 1

    # Counting Goal proposals requires the principal the seam decides for:
    # the check would otherwise run under an identity the seam refuses.
    with pytest.raises(ValueError, match="principal_id"):
        await propose_backlog_item(
            surface,
            actor=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            title="no principal to count Goals for",
            goals=goals,
            max_open=bound,
        )


# --------------------------------------------------------------------------
# Composition discipline
# --------------------------------------------------------------------------


async def test_initiative_composes_only_onto_an_install_that_declares_it() -> None:
    with pytest.raises(ValueError, match="ENDOGENOUS_INITIATIVE"):
        ensure_endogenous_initiative_enabled(_install(frozenset({TuringCapability.REFLECTION})))  # type: ignore[arg-type]
    ensure_endogenous_initiative_enabled(_install())  # type: ignore[arg-type]


async def test_composition_refuses_lookalike_seams_and_blank_identity() -> None:
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)

    class _LookalikeGoalStore:
        async def create_goal(self, **kwargs: Any) -> None:
            raise AssertionError("a lookalike seam must never be reached")

    class _LookalikeSurface:
        async def create_item(self, **kwargs: Any) -> None:
            raise AssertionError("a lookalike surface must never be reached")

    with pytest.raises(TypeError, match="second Goal authority"):
        await propose_goal(
            _LookalikeGoalStore(),  # type: ignore[arg-type]
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="x",
        )
    with pytest.raises(TypeError, match="second work authority"):
        await propose_backlog_item(
            _LookalikeSurface(),  # type: ignore[arg-type]
            actor=ROOT_AGENT,
            workspace_id=WS_ITEM_A,
            title="x",
        )
    with pytest.raises(ValueError, match="principal_id"):
        await propose_goal(
            goals,
            principal_id="  ",
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="x",
        )
    with pytest.raises(ValueError, match="actor"):
        await propose_backlog_item(
            _item_surface({(ROOT_AGENT, WS_ITEM_A): "editor"}),
            actor="",
            workspace_id=WS_ITEM_A,
            title="x",
        )
    with pytest.raises(ValueError, match="max_open"):
        await propose_goal(
            goals,
            principal_id=PRINCIPAL_A,
            agent_id=ROOT_AGENT,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            desired_state="x",
            max_open=0,
        )
    with pytest.raises(ValueError, match="limit must be positive"):
        await open_goal_proposals(
            goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A, limit=0
        )
    assert await goals.goal_store.list_goals(WORKSPACE_A) == []


class _NeverShortPagesSeam(ScopedGoalStore):
    """The real seam, with ``list_goals`` never reporting a short page early.

    It asks the inner store for one extra record and trims to the requested
    page size, so pagination never signals exhaustion while records remain —
    the shape a Workspace far larger than the scan bound presents.
    """

    async def list_goals(self, workspace_id, *, principal_id=None, limit=None, offset=0):
        page = await super().list_goals(
            workspace_id, principal_id=principal_id, limit=(limit or 0) + 1, offset=offset
        )
        return page[:limit]


async def test_scan_exhaustion_refuses_admission_instead_of_undercounting() -> None:
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    # Extension proposals first, then enough human Goals that the
    # newest-first scan's pages are all full and all human: the proposals
    # sit past the scan horizon, exactly the reviewer's scenario.
    for _ in range(3):
        await _propose(goals, 1)
    for i in range(5):
        await goals.create_goal(
            principal_id=PRINCIPAL_A,
            workspace_id=WORKSPACE_A,
            project_id=PROJECT_A,
            agent_id=ROOT_AGENT,
            draft=GoalRevisionDraft(desired_state=f"human work {i}", author="human"),
        )
    wrapped = _NeverShortPagesSeam(goals.goal_store, workspaces)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(initiative, "MAX_SCAN_PAGES", 2)
        mp.setattr(initiative, "MIN_SCAN_PAGE_SIZE", 2)
        with pytest.raises(ProposalBudgetExhausted, match="cannot be established"):
            await count_open_goal_proposals(
                wrapped, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A, ceiling=2
            )
        with pytest.raises(ProposalBudgetExhausted, match="cannot be established"):
            await propose_goal(
                wrapped,
                principal_id=PRINCIPAL_A,
                agent_id=ROOT_AGENT,
                workspace_id=WORKSPACE_A,
                project_id=PROJECT_A,
                desired_state="past the scan horizon",
                max_open=2,
            )
    # Nothing was written by the refused attempt, and an untruncated scan of
    # the real store still sees the three proposals.
    assert len(await goals.goal_store.list_goals(WORKSPACE_A)) == 8
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A)
        == 3
    )


async def test_refuse_refuses_a_blank_goal_id_before_touching_the_record() -> None:
    """Identity discipline (#858): the surface validates every identity it acts on.

    ``refuse_goal_proposal`` validated ``principal_id`` twice — the second
    time under the ``goal_id`` label — so a blank ``goal_id`` slipped past the
    surface into the store. The surface refuses it itself, before any read.
    """
    workspaces = await _two_workspaces()
    goals = _seam(workspaces)
    await _propose(goals, 1)
    with pytest.raises(ValueError, match="goal_id"):
        await refuse_goal_proposal(
            goals, principal_id=PRINCIPAL_A, goal_id="   ", expected_revision=1
        )
    # The refused call touched nothing: the proposal is still open.
    assert (
        await count_open_goal_proposals(goals, principal_id=PRINCIPAL_A, workspace_id=WORKSPACE_A)
        == 1
    )
