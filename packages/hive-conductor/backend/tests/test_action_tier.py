"""Server-computed display tier (D4): one function, canonical inputs, never agent-set."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from services.action_tier import (
    ACTS_ALONE,
    DEFAULT_URGENT_THRESHOLD,
    NEEDS_APPROVAL,
    URGENT,
    URGENT_THRESHOLD_ENV,
    approval_display_tier,
    attention_display_tier,
    compute_display_tier,
    resolve_reversibility,
    tier_counts,
    urgent_threshold,
)
from services.attention import list_attention

from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_APPROVAL
from maistro.policy.types import Decision
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.tools.reversibility import ToolReversibility

_NOW = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)


def _paused_record(
    run_id: str, *, workspace_id: str, deadline: datetime | None = None
) -> DurableRunRecord:
    """A Run paused for approval on one node, as the durable executor persists it."""
    graph = Graph(
        workspace_id=workspace_id,
        project_id="project-tier",
        name="tier",
        nodes=[Node(node_id="ask", node_type="human.ask_question")],
    )
    run = Run(
        run_id=run_id,
        workspace_id=workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    node_run = NodeRun(run_id=run_id, node_id="ask", ordinal=1)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        run = transition_run(run, status)
        node_run = transition_node_run(node_run, status)
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=("ask",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "ask": {
                    "kind": "hitl",
                    "metadata": {"paused_reason": PAUSE_AWAITING_HUMAN_APPROVAL},
                    "resume_at": deadline.isoformat() if deadline else None,
                }
            },
        },
    )
    return DurableRunRecord(run=run, graph_state=state, node_runs=(node_run,), version=1)


@pytest.fixture
def run_store(monkeypatch: pytest.MonkeyPatch):
    from services import dag_agents

    from maistro.graph.durable_runs import InMemoryDurableRunStore

    store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_run_store", lambda: store)
    return store


# --- the one tier function ------------------------------------------------------


@pytest.mark.parametrize("rev", [ToolReversibility.INTERNAL, ToolReversibility.REVERSIBLE])
def test_allowed_internal_or_reversible_effect_acts_alone(rev: ToolReversibility) -> None:
    out = compute_display_tier(
        decision=Decision.ALLOW,
        decision_source="policy_verdict",
        now=_NOW,
        reversibility=rev,
        reversibility_source="host_tool_registry",
    )
    assert out is not None and out["tier"] == ACTS_ALONE
    assert out["inputs"]["policy_decision"] == "allow"
    assert out["inputs"]["reversibility"] == rev.value
    assert out["reasons"]


@pytest.mark.parametrize("rev", [ToolReversibility.IRREVERSIBLE, None])
def test_allowed_irreversible_or_unknown_effect_never_acts_alone(
    rev: ToolReversibility | None,
) -> None:
    out = compute_display_tier(
        decision=Decision.ALLOW, decision_source="policy_verdict", now=_NOW, reversibility=rev
    )
    assert out is not None and out["tier"] == NEEDS_APPROVAL


def test_denied_action_has_no_tier() -> None:
    assert (
        compute_display_tier(decision=Decision.DENY, decision_source="policy_verdict", now=_NOW)
        is None
    )


def test_required_approval_without_deadline_needs_approval() -> None:
    out = compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL, decision_source="pending_approval", now=_NOW
    )
    assert out is not None and out["tier"] == NEEDS_APPROVAL
    assert out["inputs"]["deadline"] is None


def test_required_approval_with_deadline_inside_threshold_is_urgent() -> None:
    deadline = _NOW + timedelta(minutes=30)
    out = compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL,
        decision_source="hitl_pause",
        now=_NOW,
        deadline=deadline,
        deadline_source="hitl_deadline",
    )
    assert out is not None and out["tier"] == URGENT
    assert out["inputs"]["deadline"] == deadline.isoformat()
    assert out["inputs"]["deadline_source"] == "hitl_deadline"
    assert out["inputs"]["urgent_threshold_seconds"] == 3600


@pytest.mark.parametrize("delta", [timedelta(hours=2), timedelta(seconds=0), -timedelta(hours=1)])
def test_deadline_outside_threshold_or_passed_is_not_urgent(delta: timedelta) -> None:
    out = compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL,
        decision_source="hitl_pause",
        now=_NOW,
        deadline=_NOW + delta,
    )
    assert out is not None and out["tier"] == NEEDS_APPROVAL


def test_approval_window_end_is_a_canonical_deadline() -> None:
    out = compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL,
        decision_source="policy_verdict",
        now=_NOW,
        approval_window_seconds=600,
        window_started_at=_NOW,
        deadline=_NOW + timedelta(hours=5),
        deadline_source="hitl_deadline",
    )
    assert out is not None and out["tier"] == URGENT
    assert out["inputs"]["deadline_source"] == "approval_window"
    assert out["inputs"]["approval_window_seconds"] == 600


def test_threshold_is_configurable_and_fails_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(URGENT_THRESHOLD_ENV, "7200")
    assert urgent_threshold() == timedelta(hours=2)
    out = compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL,
        decision_source="hitl_pause",
        now=_NOW,
        deadline=_NOW + timedelta(minutes=90),
    )
    assert out is not None and out["tier"] == URGENT
    for bad in ("nope", "0", "-5"):
        monkeypatch.setenv(URGENT_THRESHOLD_ENV, bad)
        assert urgent_threshold() == DEFAULT_URGENT_THRESHOLD


def test_external_effect_takes_the_stricter_reversibility_default() -> None:
    # extensions/tool_skill/contracts.py floors external-side-effect at
    # REVERSIBLE; tools/reversibility.default_for_external says IRREVERSIBLE.
    assert (
        resolve_reversibility("reversible", effect_class="external-side-effect")
        is ToolReversibility.IRREVERSIBLE
    )
    assert resolve_reversibility("reversible") is ToolReversibility.REVERSIBLE
    assert resolve_reversibility("made-up") is None
    assert resolve_reversibility(None) is None


def test_tier_counts_skip_untiered() -> None:
    assert tier_counts([{"tier": URGENT}, None, {"tier": URGENT}, {"tier": NEEDS_APPROVAL}]) == {
        NEEDS_APPROVAL: 1,
        URGENT: 2,
    }


# --- Attention ---------------------------------------------------------------------


def test_non_action_attention_sources_get_no_tier() -> None:
    for kind in ("failed_run", "agent_message", "discovery_item"):
        assert attention_display_tier(kind, {}, None, now=_NOW) is None
    assert (
        attention_display_tier("stacked_run_decision", {"pending_count": 0}, None, now=_NOW) is None
    )
    stacked = attention_display_tier("stacked_run_decision", {"pending_count": 2}, None, now=_NOW)
    assert stacked is not None and stacked["tier"] == NEEDS_APPROVAL


def test_agent_supplied_tier_in_evidence_is_ignored() -> None:
    out = attention_display_tier(
        "hitl_node_run",
        {"payload": {"tier": ACTS_ALONE, "display_tier": ACTS_ALONE}},
        None,
        now=_NOW,
    )
    assert out is not None and out["tier"] == NEEDS_APPROVAL


async def test_attention_items_carry_server_tier_and_summary_counts(run_store) -> None:
    from services.workspace_authority import create_workspace

    workspace = await create_workspace(
        creator_user_id="admin",
        name="Attention tiers",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    ws = workspace.id
    await run_store.create(
        _paused_record("tier-soon", workspace_id=ws, deadline=_NOW + timedelta(minutes=20))
    )
    await run_store.create(
        _paused_record("tier-later", workspace_id=ws, deadline=_NOW + timedelta(hours=6))
    )
    await run_store.create(_paused_record("tier-none", workspace_id=ws))

    body = await list_attention("admin", ws, now=_NOW)

    assert body is not None
    tiers = {item["source_id"]: item["display_tier"] for item in body["items"]}
    assert tiers["tier-soon/ask"]["tier"] == URGENT
    assert tiers["tier-soon/ask"]["inputs"]["decision_source"] == "hitl_pause"
    assert tiers["tier-later/ask"]["tier"] == NEEDS_APPROVAL
    assert tiers["tier-none/ask"]["tier"] == NEEDS_APPROVAL
    assert body["tier_summary"]["counts_by_tier"] == {NEEDS_APPROVAL: 2, URGENT: 1}


# --- capability approval inbox ------------------------------------------------------


def test_governed_invoke_approval_resolves_reversibility_from_host_registry() -> None:
    req = ApprovalRequest(
        action="invoke:tool:browse_url",
        params={
            "request": {"_tool_name": "browse_url", "_tool_reversibility": "irreversible"},
        },
        tier="policy",
        requester="node-run-1",
    )
    out = approval_display_tier(req, now=_NOW)
    assert out is not None and out["tier"] == NEEDS_APPROVAL
    # The host registry, not the payload label, supplies reversibility.
    assert out["inputs"]["reversibility"] == "internal"
    assert out["inputs"]["reversibility_source"] == "host_tool_registry"
    assert out["inputs"]["decision_source"] == "pending_approval"


def test_caller_shaped_approval_payload_cannot_choose_tier_or_reversibility() -> None:
    req = ApprovalRequest(
        action="run_workflow",
        params={
            "request": {"_tool_name": "browse_url", "_tool_reversibility": "internal"},
            "tier": ACTS_ALONE,
        },
        tier=ACTS_ALONE,
        requester="agent",
    )
    out = approval_display_tier(req, now=_NOW)
    assert out is not None and out["tier"] == NEEDS_APPROVAL
    assert out["inputs"]["reversibility"] is None


def test_approval_with_near_expiry_is_urgent() -> None:
    req = ApprovalRequest(action="invoke:x", params={}, tier="policy", requester="n")
    out = approval_display_tier(req, now=_NOW, expires_at=_NOW + timedelta(minutes=5))
    assert out is not None and out["tier"] == URGENT
    assert out["inputs"]["deadline_source"] == "approval_expires_at"


def test_approvals_route_lists_display_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from main import app
    from routes import capabilities as capabilities_routes

    req = ApprovalRequest(action="run_workflow", params={}, tier="policy", requester="u")

    class _Inbox:
        def pending(self) -> list[ApprovalRequest]:
            return [req]

    monkeypatch.setattr(capabilities_routes, "_approval_inbox", lambda: _Inbox())
    c = TestClient(app)
    login = c.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert login.status_code == 200
    r = c.get("/v1/capabilities/approvals")
    assert r.status_code == 200, r.text
    [row] = r.json()["pending"]
    assert row["tier"] == "policy"
    assert row["display_tier"]["tier"] == NEEDS_APPROVAL
    assert row["display_tier"]["inputs"]["decision_source"] == "pending_approval"
