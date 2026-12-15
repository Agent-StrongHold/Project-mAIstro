"""Stacked dependent-Run decisions in Attention (#2885).

Exercises the real Attention projection (`services.attention.list_attention`),
the real HTTP routes (`/v1/workspaces/{ws}/attention`,
`/v1/workspaces/{ws}/attention/stacks/{root}/decide`), the real durable #2828
decision stream (`SqliteDecisionStreamStore` via `FleetComms`), the real
canonical `EventStore` / `CanonicalEventPublisher`, and the real Workspace
Agent turn (`services.chat_completion.complete_chat`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models.schemas import ChatCompletionRequest
from routes import attention as attention_routes
from services import chat_completion, dag_agents, stacked_run_decisions
from services import engine as engine_service
from services.attention import list_attention
from services.stacked_run_decisions import (
    EVENT_RUN_DECISION_APPROVED,
    EVENT_RUN_DECISION_CASCADE_DENIED,
    EVENT_RUN_DECISION_DENIED,
    STACKED_RUN_SOURCE_KIND,
    get_decision_comms,
    reset_decision_comms_cache,
    set_decision_db_path_override,
    stream_kind_for_workspace,
)
from services.workspace_authority import create_workspace

from maistro.events.envelope import InMemoryEventStore
from maistro.events.publisher import CanonicalEventPublisher
from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_APPROVAL
from maistro.identity import Principal
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _stacked_record(
    run_id: str,
    *,
    workspace_id: str,
    parent_run_id: str | None = None,
    project_id: str = "project-evolve",
    paused: bool = True,
    deadline: datetime | None = None,
) -> DurableRunRecord:
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name=f"evolve-{run_id}",
        nodes=[Node(node_id="gate", node_type="human.ask_question")],
    )
    run = Run(
        run_id=run_id,
        workspace_id=workspace_id,
        project_id=project_id,
        parent_run_id=parent_run_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    transitions = (
        (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED)
        if paused
        else (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.COMPLETED)
    )
    for status in transitions:
        run = transition_run(run, status)
    node_run = NodeRun(run_id=run_id, node_id="gate", ordinal=1)
    for status in transitions:
        node_run = transition_node_run(node_run, status)
    pauses = (
        {
            "gate": {
                "kind": "hitl",
                "metadata": {
                    "paused_reason": PAUSE_AWAITING_HUMAN_APPROVAL,
                    "question": f"Approve generation {run_id}?",
                },
                "resume_at": deadline.isoformat() if deadline else None,
            }
        }
        if paused
        else {}
    )
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=("gate",) if paused else (),
        blackboard_snapshot={},
        metadata={"initial_inputs": {}, "hitl_answers": {}, "pauses": pauses},
    )
    return DurableRunRecord(run=run, graph_state=state, node_runs=(node_run,), version=1)


async def _workspace(owner: str, name: str) -> str:
    workspace = await create_workspace(
        creator_user_id=owner,
        name=name,
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    return workspace.id


def _make_client(
    *, user_id: str = "admin", permissions: frozenset[str] = frozenset({"dags.write"})
) -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def _inject_principal(request, call_next):
        request.state.user_id = user_id
        request.state.principal = Principal(
            user_id=user_id,
            username=user_id,
            roles=frozenset({"owner"}),
            permissions=permissions,
            elevated_permissions=permissions,
        )
        return await call_next(request)

    app.include_router(attention_routes.router, prefix="/v1/workspaces")
    return TestClient(app)


@pytest.fixture
def stacked_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Wire a real InMemoryDurableRunStore, canonical EventStore, and SQLite #2828 stream."""
    run_store = InMemoryDurableRunStore()
    event_store = InMemoryEventStore()
    publisher = CanonicalEventPublisher(event_store)
    db_path = tmp_path / "decision_stream.db"

    set_decision_db_path_override(db_path)
    monkeypatch.setattr(dag_agents, "get_run_store", lambda: run_store)

    container = SimpleNamespace(
        run_store=None,
        graph_run_store=run_store,
        canonical_event_publisher=publisher,
    )
    fake_engine = SimpleNamespace(
        run_reader=None,
        _agent_port=SimpleNamespace(container=container),
    )
    monkeypatch.setattr(engine_service, "get_engine", lambda: fake_engine)

    yield SimpleNamespace(
        run_store=run_store,
        event_store=event_store,
        publisher=publisher,
        db_path=db_path,
        container=container,
    )

    set_decision_db_path_override(None)


async def test_stack_renders_as_one_attention_decision_in_dependency_order(stacked_env) -> None:
    ws = await _workspace("admin", "Stacked Order")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    body = await list_attention("admin", ws, now=_NOW)
    assert body is not None

    stacked_items = [i for i in body["items"] if i["source_kind"] == STACKED_RUN_SOURCE_KIND]
    hitl_items = [i for i in body["items"] if i["source_kind"] == "hitl_node_run"]
    assert len(stacked_items) == 1
    assert hitl_items == []

    item = stacked_items[0]
    assert item["source_id"] == "run-1"
    nodes = item["evidence"]["nodes"]
    assert [n["run_id"] for n in nodes] == ["run-1", "run-2", "run-3"]
    assert [n["depth"] for n in nodes] == [0, 1, 2]
    assert [n["order"] for n in nodes] == [1, 2, 3]
    assert [n["parent_run_id"] for n in nodes] == [None, "run-1", "run-2"]
    assert [n["can_approve"] for n in nodes] == [True, False, False]
    assert nodes[1]["blocked_by_run_id"] == "run-1"
    assert nodes[2]["blocked_by_run_id"] == "run-1"


async def test_approve_all_approves_entire_stack_and_emits_correlated_events(stacked_env) -> None:
    ws = await _workspace("admin", "Approve All")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    resp = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_all", "reason": "All three generations look good"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["overall_status"] == "approved"
    assert payload["affected_run_ids"] == ["run-1", "run-2", "run-3"]
    assert payload["already_decided"] is False

    events = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    assert [(e.type, e.run_id, e.correlation_id) for e in events] == [
        (EVENT_RUN_DECISION_APPROVED, "run-1", "run-1"),
        (EVENT_RUN_DECISION_APPROVED, "run-2", "run-1"),
        (EVENT_RUN_DECISION_APPROVED, "run-3", "run-1"),
    ]

    # Idempotent repeat: first decision wins, zero new events written.
    repeat = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_all"},
    )
    assert repeat.status_code == 200
    assert repeat.json()["already_decided"] is True
    assert len(await stacked_env.event_store.list_stream(f"workspace:{ws}")) == 3


async def test_approve_prefix_approves_1_and_2_and_leaves_3_pending(stacked_env) -> None:
    ws = await _workspace("admin", "Approve Prefix")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    # Skipping run-2 via explicit runIds is server-refused.
    bad_prefix = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_prefix", "runIds": ["run-1", "run-3"]},
    )
    assert bad_prefix.status_code == 409
    assert "run-2" in bad_prefix.json()["detail"]

    # Approving prefix (1, 2) approves 1 & 2 and leaves 3 pending (and now approvable).
    resp = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_prefix", "targetRunId": "run-2"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["overall_status"] == "partially_approved"
    assert data["affected_run_ids"] == ["run-1", "run-2"]

    nodes = {n["run_id"]: n for n in data["stack"]["nodes"]}
    assert nodes["run-1"]["decision_status"] == "approved"
    assert nodes["run-2"]["decision_status"] == "approved"
    assert nodes["run-3"]["decision_status"] == "pending"
    assert nodes["run-3"]["can_approve"] is True


async def test_deny_cascades_downward_only_and_writes_canonical_correlated_events(
    stacked_env,
) -> None:
    ws = await _workspace("admin", "Deny Cascade")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-2b", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-4", workspace_id=ws, parent_run_id="run-3")
    )

    client = _make_client()
    # Approve ancestor run-1 first.
    ok_root = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_node", "targetRunId": "run-1"},
    )
    assert ok_root.status_code == 200

    # Deny run-2 -> run-3 and run-4 auto-denied; run-1 stays approved; sibling run-2b stays pending.
    deny_resp = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={
            "action": "deny",
            "targetRunId": "run-2",
            "reason": "Unsafe prompt mutation in gen 2",
        },
    )
    assert deny_resp.status_code == 200, deny_resp.text
    body = deny_resp.json()
    assert body["affected_run_ids"] == ["run-2", "run-3", "run-4"]
    assert body["cascade_denied_run_ids"] == ["run-3", "run-4"]

    nodes = {n["run_id"]: n for n in body["stack"]["nodes"]}
    assert nodes["run-1"]["decision_status"] == "approved"
    assert nodes["run-2b"]["decision_status"] == "pending"
    assert nodes["run-2b"]["can_approve"] is True
    assert nodes["run-2"]["decision_status"] == "denied"
    assert nodes["run-2"]["cascade_from_run_id"] is None
    assert nodes["run-3"]["decision_status"] == "denied"
    assert nodes["run-3"]["cascade_from_run_id"] == "run-2"
    assert nodes["run-4"]["decision_status"] == "denied"
    assert nodes["run-4"]["cascade_from_run_id"] == "run-2"

    # Exact canonical EventEnvelope correlation in the canonical EventStore.
    events = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    denial_events = [
        e
        for e in events
        if e.type in {EVENT_RUN_DECISION_DENIED, EVENT_RUN_DECISION_CASCADE_DENIED}
    ]
    assert len(denial_events) == 3
    direct = denial_events[0]
    assert direct.type == EVENT_RUN_DECISION_DENIED
    assert direct.run_id == "run-2"
    assert direct.workspace_id == ws
    assert direct.project_id == "project-evolve"
    assert direct.correlation_id == "run-1"
    assert direct.payload["reason"] == "Unsafe prompt mutation in gen 2"

    for desc_ev, expected_run in zip(denial_events[1:], ("run-3", "run-4"), strict=True):
        assert desc_ev.type == EVENT_RUN_DECISION_CASCADE_DENIED
        assert desc_ev.run_id == expected_run
        assert desc_ev.causation_id == direct.event_id
        assert desc_ev.correlation_id == "run-1"
        assert desc_ev.payload["cascade_from_run_id"] == "run-2"

    # First decision wins: cannot overwrite approved run-1 with deny, nor denied run-3 with approve.
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "deny", "targetRunId": "run-1", "reason": "late"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_node", "targetRunId": "run-3"},
        ).status_code
        == 409
    )


async def test_undecided_parent_cannot_be_approved_server_refused(stacked_env) -> None:
    ws = await _workspace("admin", "Undecided Parent")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    r2 = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_node", "targetRunId": "run-2"},
    )
    assert r2.status_code == 409
    assert "run-1" in r2.json()["detail"]

    r3 = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_node", "targetRunId": "run-3"},
    )
    assert r3.status_code == 409

    # Approve run-1 -> run-2 becomes approvable, but run-3 is STILL refused until run-2 is decided.
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_node", "targetRunId": "run-1"},
        ).status_code
        == 200
    )
    r3_still_blocked = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_node", "targetRunId": "run-3"},
    )
    assert r3_still_blocked.status_code == 409
    assert "run-2" in r3_still_blocked.json()["detail"]


async def test_rejection_reaches_workspace_agent_as_correction_on_next_turn(stacked_env) -> None:
    ws = await _workspace("admin", "Correction Delivery")
    ws_other = await _workspace("admin", "Other Workspace")
    rec1 = _stacked_record("run-1", workspace_id=ws)
    rec2 = _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    rec3 = _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    await stacked_env.run_store.create(rec1)
    await stacked_env.run_store.create(rec2)
    await stacked_env.run_store.create(rec3)

    client = _make_client()
    reason = "Do not alter billing retry window"
    deny_resp = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": reason},
    )
    assert deny_resp.status_code == 200

    # Verify #2828's own FleetComms.corrective_result produces the exact correction text.
    comms = get_decision_comms()
    expected_correction = comms.corrective_result(
        stream_kind_for_workspace(ws), "run-2", rec2.run.graph.content_hash
    )
    assert expected_correction is not None
    assert reason in expected_correction
    assert "retry differently" in expected_correction

    # Run a real Workspace Agent chat turn and prove the model receives the #2828 correction.
    seen_prompts: list[str] = []

    class _CapturingLLM:
        async def complete(self, req: ChatCompletionRequest) -> dict[str, Any]:
            system_msgs = [m["content"] for m in req.messages if m.get("role") == "system"]
            seen_prompts.append("\n".join(system_msgs))
            return {"choices": [{"message": {"role": "assistant", "content": "Understood."}}]}

    req_ws = ChatCompletionRequest(
        messages=[{"role": "user", "content": "What should we evolve next?"}],
        workspace_id=ws,
    )
    await chat_completion.run_chat_completion(req_ws, user_id="admin", _llm=_CapturingLLM())
    assert len(seen_prompts) == 1
    assert expected_correction in seen_prompts[0]
    assert reason in seen_prompts[0]

    # Another Workspace must NOT see this Workspace's rejection correction.
    req_other = ChatCompletionRequest(
        messages=[{"role": "user", "content": "Status?"}],
        workspace_id=ws_other,
    )
    await chat_completion.run_chat_completion(req_other, user_id="admin", _llm=_CapturingLLM())
    assert len(seen_prompts) == 2
    assert reason not in seen_prompts[1]


async def test_correction_lookup_failure_degrades_to_no_section(stacked_env, monkeypatch) -> None:
    """A broken corrections lookup must never break the Agent turn (#2885).

    The corrections section is a resilience boundary: if reading #2828's
    durable decision stream raises, the Workspace Agent's next turn proceeds
    WITHOUT the section rather than failing the chat. Proven through the real
    chat flow after a real denial, with the lookup forced to raise.
    """
    ws = await _workspace("admin", "Corrections Degrade")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )

    client = _make_client()
    deny_resp = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Broken stream probe"},
    )
    assert deny_resp.status_code == 200

    # Without the fault the same turn WOULD carry the section (see the sibling
    # test); force the lookup to raise to exercise the except path.
    def _raise(workspace_id: str) -> list[dict[str, str]]:
        raise RuntimeError("decision stream unavailable")

    monkeypatch.setattr(stacked_run_decisions, "workspace_agent_corrections", _raise)

    seen_prompts: list[str] = []

    class _CapturingLLM:
        async def complete(self, req: ChatCompletionRequest) -> dict[str, Any]:
            system_msgs = [m["content"] for m in req.messages if m.get("role") == "system"]
            seen_prompts.append("\n".join(system_msgs))
            return {"choices": [{"message": {"role": "assistant", "content": "Proceeding."}}]}

    req = ChatCompletionRequest(
        messages=[{"role": "user", "content": "What next?"}],
        workspace_id=ws,
    )
    await chat_completion.run_chat_completion(req, user_id="admin", _llm=_CapturingLLM())
    assert len(seen_prompts) == 1
    assert "Decision-stream corrections" not in seen_prompts[0]
    assert "Broken stream probe" not in seen_prompts[0]


async def test_decision_history_is_durable_and_survives_restart(stacked_env) -> None:
    ws = await _workspace("admin", "Durable History")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_node", "targetRunId": "run-1"},
        ).status_code
        == 200
    )
    deny = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Regressed accuracy"},
    )
    assert deny.status_code == 200
    pre_restart_ids = {n["run_id"]: n["decision_id"] for n in deny.json()["stack"]["nodes"]}

    # Simulate process restart: drop every cached in-process FleetComms / SQLite handle.
    reset_decision_comms_cache()

    resumed_attention = client.get(f"/v1/workspaces/{ws}/attention")
    assert resumed_attention.status_code == 200
    items = [
        i for i in resumed_attention.json()["items"] if i["source_kind"] == STACKED_RUN_SOURCE_KIND
    ]
    assert len(items) == 1
    ev = items[0]["evidence"]
    assert ev["overall_status"] == "denied"

    resumed_stack = client.get(f"/v1/workspaces/{ws}/attention/stacks/run-1")
    assert resumed_stack.status_code == 200
    stack_data = resumed_stack.json()
    resumed_nodes = {n["run_id"]: n for n in stack_data["nodes"]}
    assert resumed_nodes["run-1"]["decision_status"] == "approved"
    assert resumed_nodes["run-2"]["decision_status"] == "denied"
    assert resumed_nodes["run-3"]["decision_status"] == "denied"
    assert resumed_nodes["run-3"]["cascade_from_run_id"] == "run-2"
    assert {rid: n["decision_id"] for rid, n in resumed_nodes.items()} == pre_restart_ids
    assert len(stack_data["decision_history"]) == 3
    assert any("Regressed accuracy" in c["corrective_result"] for c in stack_data["corrections"])


async def test_deny_refuses_when_canonical_event_publisher_unavailable(stacked_env) -> None:
    ws = await _workspace("admin", "No Event Spine")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    stacked_env.container.canonical_event_publisher = None

    client = _make_client()
    resp = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-1", "reason": "No spine"},
    )
    assert resp.status_code == 503


async def test_workspace_isolation_refuses_foreign_member(stacked_env) -> None:
    ws_owner = await _workspace("admin", "Owner WS")
    ws_other = await _workspace("other-user", "Other WS")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws_owner))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws_owner, parent_run_id="run-1")
    )

    foreign_client = _make_client(user_id="other-user")
    assert (
        foreign_client.get(f"/v1/workspaces/{ws_owner}/attention/stacks/run-1").status_code == 404
    )
    assert (
        foreign_client.post(
            f"/v1/workspaces/{ws_owner}/attention/stacks/run-1/decide",
            json={"action": "approve_all"},
        ).status_code
        == 404
    )
    other_att = foreign_client.get(f"/v1/workspaces/{ws_other}/attention")
    assert other_att.status_code == 200
    assert [
        i for i in other_att.json()["items"] if i["source_kind"] == STACKED_RUN_SOURCE_KIND
    ] == []


async def test_route_validation_and_error_boundaries(stacked_env) -> None:
    ws = await _workspace("admin", "Route Boundaries")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    # Missing dags.write permission -> 403 on both GET and POST.
    unprivileged = _make_client(user_id="admin", permissions=frozenset())
    assert unprivileged.get(f"/v1/workspaces/{ws}/attention/stacks/run-1").status_code == 403
    assert (
        unprivileged.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_all"},
        ).status_code
        == 403
    )

    client = _make_client()
    # Unknown stack -> 404.
    assert client.get(f"/v1/workspaces/{ws}/attention/stacks/missing-root").status_code == 404
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/missing-root/decide",
            json={"action": "approve_all"},
        ).status_code
        == 404
    )

    # Missing targetRunId for actions that require one -> 400.
    for action in ("approve_node", "approve_prefix", "deny"):
        bad = client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": action},
        )
        assert bad.status_code == 400

    # Valid explicit prefix via runIds approves [run-1, run-2] and leaves run-3 pending.
    ok_prefix = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_prefix", "runIds": ["run-1", "run-2"]},
    )
    assert ok_prefix.status_code == 200
    assert ok_prefix.json()["affected_run_ids"] == ["run-1", "run-2"]

    # Deny run-3, then verify approve_all and approve_prefix through denied run-3 return 409.
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "deny", "targetRunId": "run-3", "reason": "Stop at gen 3"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_all"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_prefix", "targetRunId": "run-3"},
        ).status_code
        == 409
    )


async def test_stacked_deadline_preservation_and_scoped_run_reader(
    stacked_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = await _workspace("admin", "Urgent Stack")
    near_deadline = _NOW + timedelta(hours=2)
    later_deadline = _NOW + timedelta(hours=6)
    rec1 = _stacked_record("run-1", workspace_id=ws, deadline=later_deadline)
    rec2 = _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1", deadline=near_deadline)
    await stacked_env.run_store.create(rec1)
    await stacked_env.run_store.create(rec2)

    class _FakeRunReader:
        async def list_recent_runs(
            self, workspace_id: str, *, principal_id: str, limit: int = 100
        ) -> list[Run]:
            assert workspace_id == ws
            assert principal_id == "admin"
            return [rec1.run, rec2.run]

    fake_engine = SimpleNamespace(
        run_reader=_FakeRunReader(),
        _agent_port=SimpleNamespace(container=stacked_env.container),
    )
    monkeypatch.setattr(engine_service, "get_engine", lambda: fake_engine)

    body = await list_attention("admin", ws, now=_NOW)
    assert body is not None
    stacked = [i for i in body["items"] if i["source_kind"] == STACKED_RUN_SOURCE_KIND]
    assert len(stacked) == 1
    assert stacked[0]["attention_class"] == "time_sensitive"
    assert body["summary"]["rising"] == ["run-1"]


class _FailOnceEventStore:
    """Canonical EventStore injecting ONE transient append outage (ADR-081226-7248).

    The first append whose envelope satisfies ``fail_when`` raises a real
    OSError (what a SQLite/Postgres event store raises under a transient
    outage); every other append — before and after — passes through to the
    inner store untouched. Targeting by envelope keeps the injected failure on
    the exact emission under test regardless of how many idempotent
    reconciliation appends precede it.
    """

    def __init__(
        self,
        inner: InMemoryEventStore,
        *,
        fail_when: Callable[[Any], bool],
    ) -> None:
        self._inner = inner
        self._fail_when = fail_when
        self._failed = False

    async def append(self, event):  # type: ignore[no-untyped-def]
        if not self._failed and self._fail_when(event):
            self._failed = True
            raise OSError("injected canonical event-store outage")
        return await self._inner.append(event)

    async def append_with_disposition(self, event):  # type: ignore[no-untyped-def]
        if not self._failed and self._fail_when(event):
            self._failed = True
            raise OSError("injected canonical event-store outage")
        return await self._inner.append_with_disposition(event)

    async def get(self, event_id: str):  # type: ignore[no-untyped-def]
        return await self._inner.get(event_id)

    async def stream_watermark(self, stream_id: str):  # type: ignore[no-untyped-def]
        return await self._inner.stream_watermark(stream_id)

    async def list_stream(self, stream_id: str, *, after_sequence: int = 0, limit: int = 100):  # type: ignore[no-untyped-def]
        return await self._inner.list_stream(stream_id, after_sequence=after_sequence, limit=limit)


class _ConcurrentEmitProbeStore:
    """Wraps an EventStore; yields to the loop before each append and counts overlap."""

    def __init__(self, inner: InMemoryEventStore, phases: list[str]) -> None:
        self._inner = inner
        self._phases = phases
        self.in_flight = 0
        self.max_concurrent = 0

    async def append(self, event):  # type: ignore[no-untyped-def]
        self.in_flight += 1
        self.max_concurrent = max(self.max_concurrent, self.in_flight)
        try:
            self._phases.append(f"emit:{event.run_id}")
            # A second unlocked action's emission could overlap exactly here.
            await asyncio.sleep(0)
            return await self._inner.append(event)
        finally:
            self.in_flight -= 1

    async def append_with_disposition(self, event):  # type: ignore[no-untyped-def]
        return await self.append(event)

    async def get(self, event_id: str):  # type: ignore[no-untyped-def]
        return await self._inner.get(event_id)

    async def stream_watermark(self, stream_id: str):  # type: ignore[no-untyped-def]
        return await self._inner.stream_watermark(stream_id)

    async def list_stream(self, stream_id: str, *, after_sequence: int = 0, limit: int = 100):  # type: ignore[no-untyped-def]
        return await self._inner.list_stream(stream_id, after_sequence=after_sequence, limit=limit)


async def test_transient_event_store_outage_heals_on_retry_with_exact_causation(
    stacked_env,
) -> None:
    """AC2: a committed denial under a transient event-store outage is never
    permanently event-less. The #2828 stream is the outbox; retrying the same
    deny reconciles the missing canonical event idempotently with exact
    decision_id / causation_id correlation (ADR-081226-7248)."""
    ws = await _workspace("admin", "Outage Heal")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_node", "targetRunId": "run-1"},
        ).status_code
        == 200
    )

    # Inject the outage on the FIRST deny append: the direct denied event.
    fail_store = _FailOnceEventStore(
        stacked_env.event_store, fail_when=lambda event: event.run_id == "run-2"
    )
    stacked_env.container.canonical_event_publisher = CanonicalEventPublisher(fail_store)

    outage = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Outage"},
    )
    assert outage.status_code == 503, outage.text
    assert "canonical event spine" in outage.json()["detail"]

    # The decision itself is durable (the decision stream is the outbox), but
    # its canonical event is missing and the descendant cascade never ran.
    after_outage = client.get(f"/v1/workspaces/{ws}/attention/stacks/run-1")
    nodes = {n["run_id"]: n for n in after_outage.json()["nodes"]}
    assert nodes["run-2"]["decision_status"] == "denied"
    assert nodes["run-3"]["decision_status"] == "pending"
    durable_decision_id = nodes["run-2"]["decision_id"]
    events_after_outage = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    assert [
        e.type
        for e in events_after_outage
        if e.type in {EVENT_RUN_DECISION_DENIED, EVENT_RUN_DECISION_CASCADE_DENIED}
    ] == []

    # Restore the spine and retry the SAME deny: the echo reconciles the
    # missing direct event, then the fresh cascade runs with exact causation.
    stacked_env.container.canonical_event_publisher = stacked_env.publisher
    retried = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Outage"},
    )
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["already_decided"] is False
    assert body["affected_run_ids"] == ["run-3"]
    assert body["cascade_denied_run_ids"] == ["run-3"]

    events = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    denial_events = [
        e
        for e in events
        if e.type in {EVENT_RUN_DECISION_DENIED, EVENT_RUN_DECISION_CASCADE_DENIED}
    ]
    assert [(e.type, e.run_id) for e in denial_events] == [
        (EVENT_RUN_DECISION_DENIED, "run-2"),
        (EVENT_RUN_DECISION_CASCADE_DENIED, "run-3"),
    ]
    direct, cascade = denial_events
    assert direct.payload["decision_id"] == durable_decision_id
    assert direct.payload["reason"] == "Outage"
    assert cascade.causation_id == direct.event_id
    assert cascade.payload["cascade_from_run_id"] == "run-2"
    assert (
        cascade.payload["decision_id"]
        == {n["run_id"]: n["decision_id"] for n in body["stack"]["nodes"]}["run-3"]
    )

    # A third call reconciles again and writes NOTHING new (idempotent outbox).
    again = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Outage"},
    )
    assert again.status_code == 200
    assert again.json()["already_decided"] is True
    assert len(await stacked_env.event_store.list_stream(f"workspace:{ws}")) == len(events)


async def test_approve_event_outage_heals_on_retry(stacked_env) -> None:
    """The approve path has the same outbox duty as deny (ADR-081226-7248): an
    approve_all whose mid-stack append fails commits the earlier approvals and
    must reconcile them on retry while finishing the remaining targets."""
    ws = await _workspace("admin", "Approve Outage")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    # run-1's approval emits fine; run-2's (the mid-stack) append fails.
    fail_store = _FailOnceEventStore(
        stacked_env.event_store, fail_when=lambda event: event.run_id == "run-2"
    )
    stacked_env.container.canonical_event_publisher = CanonicalEventPublisher(fail_store)

    outage = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_all", "reason": "Approve outage"},
    )
    assert outage.status_code == 503, outage.text

    after = client.get(f"/v1/workspaces/{ws}/attention/stacks/run-1")
    nodes = {n["run_id"]: n for n in after.json()["nodes"]}
    assert nodes["run-1"]["decision_status"] == "approved"
    assert nodes["run-2"]["decision_status"] == "approved"
    assert nodes["run-3"]["decision_status"] == "pending"
    decision_ids = {rid: nodes[rid]["decision_id"] for rid in ("run-1", "run-2")}
    pre_events = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    assert [e.run_id for e in pre_events if e.type == EVENT_RUN_DECISION_APPROVED] == ["run-1"]

    stacked_env.container.canonical_event_publisher = stacked_env.publisher
    retried = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "approve_all"},
    )
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["already_decided"] is False
    assert body["affected_run_ids"] == ["run-3"]

    healed = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    approvals = [e for e in healed if e.type == EVENT_RUN_DECISION_APPROVED]
    assert [e.run_id for e in approvals] == ["run-1", "run-2", "run-3"]
    assert all(e.correlation_id == "run-1" for e in approvals)
    assert approvals[0].payload["decision_id"] == decision_ids["run-1"]
    assert approvals[1].payload["decision_id"] == decision_ids["run-2"]
    # Exactly one event per decision: the healed run-2 append was not duplicated.
    assert len(healed) == len(pre_events) + 2


async def test_cascade_event_outage_heals_causation_after_restart(stacked_env) -> None:
    """AC2/AC5: when the CASCADE append fails after the direct denial landed,
    the decision history survives restart and the retry heals the missing
    cascade event with causation pointing at the direct event written by the
    PREVIOUS process — causation is derived from the durable decision record,
    never from in-memory emission state."""
    ws = await _workspace("admin", "Cascade Outage")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    client = _make_client()
    assert (
        client.post(
            f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
            json={"action": "approve_node", "targetRunId": "run-1"},
        ).status_code
        == 200
    )

    # The direct denied append succeeds; the first cascade append fails.
    fail_store = _FailOnceEventStore(
        stacked_env.event_store,
        fail_when=lambda event: event.type == EVENT_RUN_DECISION_CASCADE_DENIED,
    )
    stacked_env.container.canonical_event_publisher = CanonicalEventPublisher(fail_store)
    outage = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Cascade outage"},
    )
    assert outage.status_code == 503, outage.text

    pre_restart = client.get(f"/v1/workspaces/{ws}/attention/stacks/run-1")
    nodes = {n["run_id"]: n for n in pre_restart.json()["nodes"]}
    assert nodes["run-2"]["decision_status"] == "denied"
    assert nodes["run-3"]["decision_status"] == "denied"
    decision_ids = {rid: nodes[rid]["decision_id"] for rid in ("run-2", "run-3")}
    pre_events = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    assert [
        (e.type, e.run_id)
        for e in pre_events
        if e.type in {EVENT_RUN_DECISION_DENIED, EVENT_RUN_DECISION_CASCADE_DENIED}
    ] == [(EVENT_RUN_DECISION_DENIED, "run-2")]

    # Simulate process restart: reopen the durable SQLite decision stream.
    reset_decision_comms_cache()
    stacked_env.container.canonical_event_publisher = stacked_env.publisher

    retried = client.post(
        f"/v1/workspaces/{ws}/attention/stacks/run-1/decide",
        json={"action": "deny", "targetRunId": "run-2", "reason": "Cascade outage"},
    )
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["already_decided"] is True
    assert body["affected_run_ids"] == []

    healed = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    denial_events = [
        e
        for e in healed
        if e.type in {EVENT_RUN_DECISION_DENIED, EVENT_RUN_DECISION_CASCADE_DENIED}
    ]
    assert [(e.type, e.run_id) for e in denial_events] == [
        (EVENT_RUN_DECISION_DENIED, "run-2"),
        (EVENT_RUN_DECISION_CASCADE_DENIED, "run-3"),
    ]
    direct, cascade = denial_events
    assert direct.payload["decision_id"] == decision_ids["run-2"]
    assert cascade.payload["decision_id"] == decision_ids["run-3"]
    # Exact causation across the restart boundary: the healed cascade event
    # links to the direct event written by the previous process.
    assert cascade.causation_id == direct.event_id
    assert cascade.payload["cascade_from_run_id"] == "run-2"
    # Reconciliation wrote exactly one new event: no duplicates.
    assert len(healed) == len(pre_events) + 1


async def test_concurrent_stack_decisions_serialize_on_one_stack_lock(
    stacked_env, monkeypatch
) -> None:
    """Two concurrent decisions on ONE stack are serialized per (workspace, root):
    both actions run concurrently at entry, but once one holds the stack lock
    the other cannot interleave validation, emission, or outcome rebuilds."""
    ws = await _workspace("admin", "Serialized")
    await stacked_env.run_store.create(_stacked_record("run-1", workspace_id=ws))
    await stacked_env.run_store.create(
        _stacked_record("run-2", workspace_id=ws, parent_run_id="run-1")
    )
    await stacked_env.run_store.create(
        _stacked_record("run-3", workspace_id=ws, parent_run_id="run-2")
    )

    phases: list[str] = []
    probe_store = _ConcurrentEmitProbeStore(stacked_env.event_store, phases)
    stacked_env.container.canonical_event_publisher = CanonicalEventPublisher(probe_store)

    real_list = stacked_run_decisions.list_workspace_runs

    async def _spy_list(user_id: str, workspace_id: str):
        phases.append("list")
        await asyncio.sleep(0)
        return await real_list(user_id, workspace_id)

    monkeypatch.setattr(stacked_run_decisions, "list_workspace_runs", _spy_list)

    approve_task = asyncio.create_task(
        stacked_run_decisions.decide_stacked_runs(
            user_id="admin",
            workspace_id=ws,
            root_run_id="run-1",
            action="approve_prefix",
            actor_id="approver",
            target_run_id="run-2",
        )
    )
    deny_task = asyncio.create_task(
        stacked_run_decisions.decide_stacked_runs(
            user_id="admin",
            workspace_id=ws,
            root_run_id="run-1",
            action="deny",
            actor_id="denier",
            target_run_id="run-3",
        )
    )
    approved, denied = await asyncio.gather(approve_task, deny_task)

    kinds = [phase.split(":")[0] for phase in phases]
    assert kinds.count("list") == 2, phases
    first_emit = kinds.index("emit")
    second_list = kinds.index("list", kinds.index("list") + 1)
    # The second action listed only AFTER the first action's emissions began:
    # it was blocked on the stack lock, not free to interleave validation.
    assert second_list > first_emit, phases
    assert probe_store.max_concurrent == 1

    # Approver settled first (serialized): prefix approved, then the deny ran.
    assert approved.affected_run_ids == ("run-1", "run-2")
    assert denied.affected_run_ids == ("run-3",)
    assert [n.decision_status for n in denied.stack.nodes] == [
        "approved",
        "approved",
        "denied",
    ]
    events = await stacked_env.event_store.list_stream(f"workspace:{ws}")
    assert [(e.type, e.run_id) for e in events] == [
        (EVENT_RUN_DECISION_APPROVED, "run-1"),
        (EVENT_RUN_DECISION_APPROVED, "run-2"),
        (EVENT_RUN_DECISION_DENIED, "run-3"),
    ]
    assert len({e.event_id for e in events}) == len(events)
