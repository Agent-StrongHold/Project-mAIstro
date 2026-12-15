"""Undo v0: revoke a granted-but-unexecuted approval; honest activity log."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from services.activity_log import LOGGED_LABEL, build_activity, revoke_href

from maistro.capabilities.approval_store import (
    ApprovalStatus,
    DurableApproval,
    InMemoryApprovalStore,
    approval_request_digest,
)
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.events.envelope import EventEnvelope, InMemoryEventStore
from maistro.graph.durable_runs import InMemoryDurableRunStore


def _load_sibling(name: str):
    """Reuse the durable-approval pause seeding without a second copy of it."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        f"_activity_{name}", Path(__file__).with_name(f"{name}.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_seed_approval_pause = _load_sibling("test_hitl_durable_approval")._seed_approval_pause


@pytest.fixture
def bound(monkeypatch: pytest.MonkeyPatch, admin_client):
    from services import dag_agents
    from services.engine import get_engine

    graph_store = InMemoryDurableRunStore()
    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    monkeypatch.setattr(dag_agents, "get_canonical_run_store", lambda: graph_store)
    effects = SimpleNamespace(approval_store=approvals, event_store=events)
    port = SimpleNamespace(container=SimpleNamespace(capability_effects=effects))
    monkeypatch.setattr(get_engine(), "_agent_port", port)
    return SimpleNamespace(
        client=admin_client, graph_store=graph_store, approvals=approvals, events=events
    )


async def _approved(bound, run_id: str, request_id: str) -> tuple[str, str]:
    workspace_id, project_id, _ = await _seed_approval_pause(
        bound.graph_store, bound.approvals, run_id=run_id, request_id=request_id
    )
    response = bound.client.post(
        f"/v1/hitl/{run_id}/effect/answer",
        json={"approved": True, "expected_approval_request_id": request_id},
    )
    assert response.status_code == 200, response.text
    return workspace_id, project_id


# --- revoke door -------------------------------------------------------------


async def test_revoke_granted_unexecuted_approval(bound) -> None:
    workspace_id, project_id = await _approved(bound, "undo-ok", "apr-undo-ok")

    response = bound.client.post(revoke_href("apr-undo-ok"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["newly_revoked"] is True and body["undo"] == "ok"
    stored = await bound.approvals.get("apr-undo-ok")
    assert stored is not None and stored.revoked_at is not None and stored.revoked_by

    # The effect's claim now sees the withdrawal and refuses to release it.
    claimed = await bound.approvals.consume("apr-undo-ok")
    assert claimed.revoked_at is not None and claimed.consumed_at is None

    stream = await bound.events.list_stream(f"workspace:{workspace_id}")
    revoked_events = [e for e in stream if e.type == "capability.invocation.approval_revoked"]
    assert len(revoked_events) == 1
    assert revoked_events[0].project_id == project_id

    again = bound.client.post(revoke_href("apr-undo-ok"))
    assert again.status_code == 200
    assert again.json()["newly_revoked"] is False
    stream = await bound.events.list_stream(f"workspace:{workspace_id}")
    assert sum(e.type == "capability.invocation.approval_revoked" for e in stream) == 1


async def test_revoke_after_effect_claimed_is_refused_as_logged(bound) -> None:
    await _approved(bound, "undo-late", "apr-undo-late")
    await bound.approvals.consume("apr-undo-late")

    response = bound.client.post(revoke_href("apr-undo-late"))
    assert response.status_code == 409
    assert response.json()["detail"]["undo"] == "logged"
    stored = await bound.approvals.get("apr-undo-late")
    assert stored is not None and stored.revoked_at is None


async def test_revoke_pending_approval_is_409(bound) -> None:
    await _seed_approval_pause(
        bound.graph_store, bound.approvals, run_id="undo-pending", request_id="apr-undo-pending"
    )
    response = bound.client.post(revoke_href("apr-undo-pending"))
    assert response.status_code == 409
    assert (await bound.approvals.get("apr-undo-pending")).revoked_at is None


def test_revoke_unknown_approval_is_404(bound) -> None:
    assert bound.client.post(revoke_href("apr-missing")).status_code == 404


# --- activity route ------------------------------------------------------------


async def _ask(bound, workspace_id: str, project_id: str, request_id: str) -> None:
    await bound.events.append(
        EventEnvelope(
            type="capability.invocation.approval_required",
            workspace_id=workspace_id,
            project_id=project_id,
            run_id="r",
            source="maistro.capabilities",
            payload={"request_id": request_id, "capability": "external_write", "rule": "review"},
        )
    )


async def test_activity_route_offers_revoke_then_reports_the_revocation(bound) -> None:
    workspace_id, project_id = await _approved(bound, "undo-feed", "apr-undo-feed")
    await _ask(bound, workspace_id, project_id, "apr-undo-feed")

    body = bound.client.get(f"/v1/workspaces/{workspace_id}/activity").json()
    assert body["compensators"] == "none"
    decision = next(e for e in body["entries"] if e["id"] == "approval:apr-undo-feed")
    assert decision["actor"]["kind"] == "human"
    assert decision["undo"]["available"] is True
    assert decision["undo"]["action"]["href"] == revoke_href("apr-undo-feed")
    ask = next(e for e in body["entries"] if e["type"].endswith("approval_required"))
    assert ask["actor"]["kind"] == "gate"
    assert ask["undo"]["label"] == LOGGED_LABEL
    assert all(isinstance(e["age_seconds"], int) for e in body["entries"])

    assert bound.client.post(revoke_href("apr-undo-feed")).status_code == 200
    body = bound.client.get(f"/v1/workspaces/{workspace_id}/activity").json()
    decision = next(e for e in body["entries"] if e["id"] == "approval:apr-undo-feed")
    assert decision["undo"]["available"] is False
    assert decision["undo"]["label"].startswith("Revoked by ")
    revoked = [e for e in body["entries"] if e["type"].endswith("approval_revoked")]
    assert len(revoked) == 1 and revoked[0]["actor"]["kind"] == "human"


def test_activity_route_unknown_workspace_is_404(bound) -> None:
    assert bound.client.get("/v1/workspaces/ws-nope/activity").status_code == 404


# --- pure projection -----------------------------------------------------------

_NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _approval(request_id: str, *, project_id: str = "p1") -> DurableApproval:
    return DurableApproval(
        request=ApprovalRequest(
            request_id=request_id,
            action="invoke:external_write",
            params={},
            tier="policy",
            requester="nr-1",
        ),
        workspace_id="ws",
        project_id=project_id,
        run_id="run-1",
        node_run_id="nr-1",
        attempt_id="a-1",
        binding_id="b-1",
        effect_key=f"k-{request_id}",
        request_digest=approval_request_digest({}),
    )


def _settled(request_id: str, **update) -> DurableApproval:
    base = _approval(request_id).model_copy(
        update={
            "status": ApprovalStatus.APPROVED,
            "actor": "alice",
            "resolved_at": _NOW - timedelta(minutes=5),
        }
    )
    return DurableApproval.model_validate({**base.model_dump(), **update})


def _event(event_type: str, *, project_id: str = "p1", **payload) -> EventEnvelope:
    return EventEnvelope(
        type=event_type,
        workspace_id="ws",
        project_id=project_id,
        timestamp=(_NOW - timedelta(hours=1)).timestamp(),
        payload=payload,
    )


def test_projection_undo_is_real_only_for_unclaimed_approvals() -> None:
    events = [
        _event("capability.invocation.approval_required", request_id=rid, capability="x")
        for rid in ("open", "ran", "withdrawn", "denied", "waiting")
    ]
    approvals = {
        "open": _settled("open"),
        "ran": _settled("ran", consumed_at=_NOW - timedelta(minutes=1)),
        "withdrawn": _settled(
            "withdrawn", revoked_at=_NOW - timedelta(minutes=2), revoked_by="bob"
        ),
        "denied": _settled("denied", status=ApprovalStatus.DENIED),
        "waiting": _approval("waiting"),
    }
    entries = build_activity(events, approvals, visible_project_ids={"p1"}, now=_NOW)
    by_id = {e["id"]: e for e in entries}

    assert by_id["approval:open"]["undo"]["available"] is True
    assert by_id["approval:open"]["undo"]["token"] == "ok"
    assert by_id["approval:ran"]["undo"] == {
        "available": False,
        "token": "logged",
        "label": LOGGED_LABEL,
        "action": None,
    }
    assert by_id["approval:ran"]["executed"] is True
    assert by_id["approval:withdrawn"]["undo"]["label"] == "Revoked by bob before it ran"
    assert by_id["approval:denied"]["undo"]["token"] == "logged"
    assert "approval:waiting" not in by_id  # still pending: no decision to show
    assert by_id["approval:open"]["age_seconds"] == 300
    # Newest first.
    assert [e["at"] for e in entries] == sorted((e["at"] for e in entries), reverse=True)
    # No entry ever claims a partial compensation: nothing can produce one.
    assert all(e["undo"]["token"] != "partial" for e in entries)


def test_projection_actor_kinds_come_from_the_fixed_table() -> None:
    entries = build_activity(
        [
            _event("capability.invocation.policy_decision", decision="deny", rule="no-prod"),
            _event("capability.invocation.completed", capability="x"),
            _event("run.decision.approved"),
            _event("something.new"),
        ],
        {},
        visible_project_ids={"p1"},
        now=_NOW,
    )
    kinds = {e["type"]: e["actor"] for e in entries}
    assert kinds["capability.invocation.policy_decision"] == {"kind": "gate", "name": "no-prod"}
    assert kinds["capability.invocation.completed"]["kind"] == "agent"
    assert kinds["run.decision.approved"] == {"kind": "human", "name": "Actor not recorded"}
    assert kinds["something.new"]["kind"] == "system"
    assert all(e["undo"]["label"] == LOGGED_LABEL for e in entries)


def test_projection_drops_events_outside_visible_projects() -> None:
    entries = build_activity(
        [
            _event("capability.invocation.approval_required", project_id="secret", request_id="s"),
            _event("capability.invocation.completed", project_id=""),
        ],
        {"s": _settled("s")},
        visible_project_ids={"p1"},
        now=_NOW,
    )
    assert entries == []
