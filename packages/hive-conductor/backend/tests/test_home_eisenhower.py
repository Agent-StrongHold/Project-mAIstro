"""Personal Eisenhower priorities on Workspace Home (#2807) — AC1..AC4 verification.

Exercises the real FastAPI routes, canonical Workspace/Project authority,
durable HITL Run store, Backlog service, Goal inspection, Attention projection,
and SQLite-backed PersistedStore restart path:

- AC1: typed projection contract over real canonical sources, live auth recheck
  before aggregation/ranking/summarizing/counts, visible Project attribution,
  unknown vs low urgency/importance distinction.
- AC2: per-principal overrides (item vs preference scope, default item),
  reason + revision provenance, reset, stale/answered 409 refresh, dismiss !=
  learn preference, snooze != answer, no automatic delegation/deadline mutation
  on quadrant move, canonical HITL answer removes item from both projections.
- AC3: Pin to Home references the same resource (no copy), revocation clears
  access (404), source outage reports `unavailable` + `synced_at` (not zero),
  distinct `empty` vs `no_authorized_projects` vs `degraded` states.
- AC4: two Projects, two users, shared object, conflicting preferences,
  restart persistence, deadline crossing with controlled clock, severity
  escalation through snooze, restricted Project exclusion, headless HTTP parity.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from services import (
    attention as attention_service,
)
from services import (
    backlog as backlog_service,
)
from services import (
    dag_agents,
    goal_inspection,
    home_eisenhower,
    home_layouts,
    home_projections,
    project_authority,
)
from services.model_store import JsonStore

from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HUMAN_ANSWER,
    PAUSE_AWAITING_HUMAN_APPROVAL,
)
from maistro.projects.scope import ProjectNotFound, ProjectScopeDenied
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.state import PersistedStore, State
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_T0 = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean_eisenhower_state():
    for store in (
        home_eisenhower.preferences_store,
        home_layouts.layout_store,
        home_projections.dismissal_store,
        attention_service.dismissal_store,
    ):
        for key in list(store.keys()):
            store.pop(key, None)
    home_eisenhower._last_synced.clear()
    yield
    for store in (
        home_eisenhower.preferences_store,
        home_layouts.layout_store,
        home_projections.dismissal_store,
        attention_service.dismissal_store,
    ):
        for key in list(store.keys()):
            store.pop(key, None)
    home_eisenhower._last_synced.clear()


@pytest.fixture
def run_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDurableRunStore:
    store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_run_store", lambda: store)
    monkeypatch.setattr(dag_agents, "get_canonical_run_store", lambda: store)
    return store


def _create_workspace(admin_client: TestClient, name: str = "Eisenhower WS") -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _add_member(admin_client: TestClient, ws: str, user_id: str, role: str = "editor") -> None:
    r = admin_client.post(f"/v1/workspaces/{ws}/members", json={"user_id": user_id, "role": role})
    assert r.status_code == 200, r.text


def _remove_member(admin_client: TestClient, ws: str, user_id: str) -> None:
    r = admin_client.delete(f"/v1/workspaces/{ws}/members/{user_id}")
    assert r.status_code == 200, r.text


def _dags_user_client(username: str = "eisenhower_dags_user") -> TestClient:
    """Create a non-admin Workspace member elevated ONLY for ``dags.write`` (no workspaces.write)."""
    stores.users[username] = stores.users["user"].model_copy(
        update={"id": username, "username": username, "permissions": ["dags.write"]}
    )
    client = TestClient(app)
    login = client.post("/v1/auth/login", json={"username": username, "password": "testpass"})
    assert login.status_code == 200, login.text
    elev = client.post(
        "/v1/auth/elevate",
        json={"password": "testpass", "permissions": ["dags.write"], "task_id": f"{username}-t"},
    )
    assert elev.status_code == 200, elev.text
    return client


def _create_child_project(admin_client: TestClient, ws: str, name: str) -> dict[str, Any]:
    root_r = admin_client.get(f"/v1/workspaces/{ws}/projects/root")
    assert root_r.status_code == 200, root_r.text
    root_id = root_r.json()["project_id"]
    r = admin_client.post(
        f"/v1/workspaces/{ws}/projects",
        json={"parent_project_id": root_id, "name": name},
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def _paused_record(
    run_id: str,
    *,
    workspace_id: str,
    project_id: str,
    paused_reason: str = PAUSE_AWAITING_HUMAN_APPROVAL,
    deadline: datetime | None = None,
    goal_id: str | None = None,
) -> DurableRunRecord:
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name=f"dag-{run_id}",
        nodes=[Node(node_id="gate", node_type="human.ask_question")],
    )
    run = Run(
        run_id=run_id,
        workspace_id=workspace_id,
        project_id=project_id,
        goal_id=goal_id,
        goal_revision=1 if goal_id is not None else None,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    for status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        run = transition_run(run, status)
    node_run = NodeRun(run_id=run_id, node_id="gate", ordinal=1)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        node_run = transition_node_run(node_run, status)
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=("gate",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "gate": {
                    "kind": "hitl",
                    "metadata": {"paused_reason": paused_reason, "question": f"Approve {run_id}?"},
                    "resume_at": deadline.isoformat() if deadline else None,
                }
            },
        },
    )
    return DurableRunRecord(run=run, graph_state=state, node_runs=(node_run,), version=1)


# ---------------------------------------------------------------------------
# AC1 + AC3 + AC4: Fail-closed auth & membership revocation
# ---------------------------------------------------------------------------


def test_fail_closed_authorization_and_revocation_clears_projection(
    admin_client: TestClient, authed_client: TestClient, run_store: InMemoryDurableRunStore
) -> None:
    ws = _create_workspace(admin_client, "Auth WS")
    anon = TestClient(app)

    assert anon.get(f"/v1/workspaces/{ws}/home/priorities").status_code == 401
    assert (
        anon.post(
            f"/v1/workspaces/{ws}/home/priorities/override",
            json={"itemId": "x", "quadrant": "defer"},
        ).status_code
        == 401
    )
    assert anon.delete(f"/v1/workspaces/{ws}/home/priorities/override?itemId=x").status_code == 401
    assert (
        anon.post(f"/v1/workspaces/{ws}/home/priorities/snooze", json={"itemId": "x"}).status_code
        == 401
    )
    assert anon.delete(f"/v1/workspaces/{ws}/home/priorities/snooze?itemId=x").status_code == 401
    assert (
        anon.put(
            f"/v1/workspaces/{ws}/home/priorities/preferences", json={"widgetHidden": True}
        ).status_code
        == 401
    )

    # Non-member looks identical to missing workspace (404, no existence oracle).
    assert authed_client.get(f"/v1/workspaces/{ws}/home/priorities").status_code == 404
    assert authed_client.get("/v1/workspaces/ws-ghost/home/priorities").status_code == 404

    # Add member WITHOUT dags.write -> cannot read canonical Attention/HITL evidence (P1).
    _add_member(admin_client, ws, "user", "editor")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]
    asyncio.run(run_store.create(_paused_record("run-auth", workspace_id=ws, project_id=root_id)))
    unscoped = authed_client.get(f"/v1/workspaces/{ws}/home/priorities")
    assert unscoped.status_code == 200, unscoped.text
    unscoped_body = unscoped.json()
    assert unscoped_body["counts"]["total"] == 0
    att_src = next(s for s in unscoped_body["sources"] if s["source"] == "attention")
    assert att_src["status"] == "unavailable"
    assert "dags.write" in (att_src.get("reason") or "")

    # Member WITH dags.write (and NO workspaces.write) sees the canonical Attention item
    # AND can create + DELETE personal override and snooze preferences without workspaces.write.
    dags_user = _dags_user_client("eisenhower_auth_user")
    try:
        _add_member(admin_client, ws, "eisenhower_auth_user", "editor")
        ok = dags_user.get(f"/v1/workspaces/{ws}/home/priorities")
        assert ok.status_code == 200, ok.text
        assert ok.json()["counts"]["total"] == 1
        item_id = ok.json()["items"][0]["item_id"]
        assert (
            dags_user.post(
                f"/v1/workspaces/{ws}/home/priorities/override",
                json={"itemId": item_id, "quadrant": "defer", "scope": "item"},
            ).status_code
            == 200
        )
        del_ov = dags_user.delete(
            f"/v1/workspaces/{ws}/home/priorities/override", params={"itemId": item_id}
        )
        assert del_ov.status_code == 200 and del_ov.json()["cleared"] is True
        assert (
            dags_user.post(
                f"/v1/workspaces/{ws}/home/priorities/snooze",
                json={"itemId": item_id, "durationMinutes": 60},
            ).status_code
            == 200
        )
        del_sn = dags_user.delete(
            f"/v1/workspaces/{ws}/home/priorities/snooze", params={"itemId": item_id}
        )
        assert del_sn.status_code == 200 and del_sn.json()["cleared"] is True
    finally:
        stores.users.pop("eisenhower_auth_user", None)

    # Revoke membership -> immediate 404 on every endpoint (no stale preview/counts).
    _remove_member(admin_client, ws, "user")
    assert authed_client.get(f"/v1/workspaces/{ws}/home/priorities").status_code == 404
    assert (
        authed_client.post(
            f"/v1/workspaces/{ws}/home/priorities/override",
            json={"itemId": "hitl_node_run:run-auth/gate", "quadrant": "defer"},
        ).status_code
        == 404
    )
    assert (
        authed_client.put(
            f"/v1/workspaces/{ws}/home/priorities/preferences", json={"widgetHidden": True}
        ).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# AC1 + AC2 + AC4: Two Projects, two users, shared object, conflicting prefs
# ---------------------------------------------------------------------------


def test_two_projects_two_users_shared_object_conflicting_preferences(
    admin_client: TestClient, run_store: InMemoryDurableRunStore
) -> None:
    ws = _create_workspace(admin_client, "Two Projects WS")
    dags_client = _dags_user_client("eisenhower_two_user")
    _add_member(admin_client, ws, "eisenhower_two_user", "editor")
    try:
        _run_two_projects_two_users(admin_client, dags_client, ws, run_store)
    finally:
        stores.users.pop("eisenhower_two_user", None)


def _run_two_projects_two_users(
    admin_client: TestClient,
    authed_client: TestClient,
    ws: str,
    run_store: InMemoryDurableRunStore,
) -> None:
    proj_a = _create_child_project(admin_client, ws, "Project Alpha")
    proj_b = _create_child_project(admin_client, ws, "Project Beta")

    asyncio.run(
        run_store.create(
            _paused_record(
                "run-alpha",
                workspace_id=ws,
                project_id=proj_a["project_id"],
                paused_reason=PAUSE_AWAITING_HUMAN_APPROVAL,
            )
        )
    )
    asyncio.run(
        run_store.create(
            _paused_record(
                "run-beta",
                workspace_id=ws,
                project_id=proj_b["project_id"],
                paused_reason=PAUSE_AWAITING_HUMAN_ANSWER,
            )
        )
    )

    admin_before = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    user_before = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert {i["project_ref"]["project_name"] for i in admin_before["items"]} == {
        "Project Alpha",
        "Project Beta",
    }
    shared_item = next(
        i for i in admin_before["items"] if i["item_id"] == "hitl_node_run:run-alpha/gate"
    )
    shared_item_user = next(
        i for i in user_before["items"] if i["item_id"] == "hitl_node_run:run-alpha/gate"
    )
    # Canonical facts match identically between users.
    assert shared_item["source_revision"] == shared_item_user["source_revision"]
    assert shared_item["priority_class"] == shared_item_user["priority_class"]

    # Conflicting personal preferences: admin -> decide_now (item), user -> defer (preference).
    r_admin = admin_client.post(
        f"/v1/workspaces/{ws}/home/priorities/override",
        json={
            "itemId": shared_item["item_id"],
            "quadrant": "decide_now",
            "scope": "item",
            "reason": "I am reviewing Alpha first",
            "expectedRevision": shared_item["source_revision"],
        },
    )
    assert r_admin.status_code == 200, r_admin.text

    r_user = authed_client.post(
        f"/v1/workspaces/{ws}/home/priorities/override",
        json={
            "itemId": shared_item["item_id"],
            "quadrant": "defer",
            "scope": "preference",
            "reason": "Batching Alpha HITL later",
            "expectedRevision": shared_item["source_revision"],
        },
    )
    assert r_user.status_code == 200, r_user.text

    admin_after = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    user_after = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()

    a_item = next(i for i in admin_after["items"] if i["item_id"] == shared_item["item_id"])
    u_item = next(i for i in user_after["items"] if i["item_id"] == shared_item["item_id"])
    assert a_item["quadrant"] == "decide_now"
    assert a_item["override_provenance"]["scope"] == "item"
    assert a_item["override_provenance"]["reason"] == "I am reviewing Alpha first"
    assert a_item["override_provenance"]["recorded_revision"] == shared_item["source_revision"]

    assert u_item["quadrant"] == "defer"
    assert u_item["override_provenance"]["scope"] == "preference"
    assert u_item["override_provenance"]["rule_key"] == f"hitl_node_run:{proj_a['project_id']}"
    # Underlying facts remain identical despite conflicting personal priorities.
    assert a_item["priority_class"] == u_item["priority_class"]
    assert a_item["source_revision"] == u_item["source_revision"]

    # Project scope filter shows only that Project; unknown Project returns 404.
    only_alpha = authed_client.get(
        f"/v1/workspaces/{ws}/home/priorities?project_id={proj_a['project_id']}"
    ).json()
    assert [i["project_ref"]["project_id"] for i in only_alpha["items"]] == [proj_a["project_id"]]
    assert (
        authed_client.get(
            f"/v1/workspaces/{ws}/home/priorities?project_id=proj-does-not-exist"
        ).status_code
        == 404
    )

    # Reset restores admin's computed quadrant without touching user's preference.
    reset_r = admin_client.delete(
        f"/v1/workspaces/{ws}/home/priorities/override?itemId={shared_item['item_id']}"
    )
    assert reset_r.status_code == 200 and reset_r.json()["cleared"] is True
    admin_reset = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    a_reset_item = next(i for i in admin_reset["items"] if i["item_id"] == shared_item["item_id"])
    assert a_reset_item["override_provenance"] is None
    assert a_reset_item["quadrant"] == a_reset_item["computed_quadrant"]
    user_still = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    u_still_item = next(i for i in user_still["items"] if i["item_id"] == shared_item["item_id"])
    assert u_still_item["quadrant"] == "defer"


# ---------------------------------------------------------------------------
# Ordering & Authority: Critical Attention above fold even when overridden/hidden
# ---------------------------------------------------------------------------


def test_critical_attention_stays_above_matrix_after_override_and_when_hidden(
    admin_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Critical Band WS")
    authed_client = _dags_user_client("eisenhower_crit_user")
    _add_member(admin_client, ws, "eisenhower_crit_user", "editor")
    try:
        _run_critical_attention_test(admin_client, authed_client, ws, run_store, monkeypatch)
    finally:
        stores.users.pop("eisenhower_crit_user", None)


def _run_critical_attention_test(
    admin_client: TestClient,
    authed_client: TestClient,
    ws: str,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]

    # Seed one severity message + one near-deadline HITL + one low-priority backlog item.
    monkeypatch.setattr(
        attention_service,
        "_message_rows_provider",
        lambda: [
            {
                "id": "msg-sev-1",
                "from_agent": "warden",
                "subject": "Credential expired",
                "priority": "critical",
                "read": False,
            }
        ],
    )
    asyncio.run(
        run_store.create(
            _paused_record(
                "run-urgent",
                workspace_id=ws,
                project_id=root_id,
                deadline=datetime.now(UTC) + timedelta(hours=2),
            )
        )
    )
    authed_client.post(
        "/v1/backlog",
        json={"title": "Low priority cleanup", "workspace_id": ws, "priority": 5, "risk": "low"},
    )

    first = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    # #1049 ordering: severity before time_sensitive before proactive.
    classes = [i["priority_class"] for i in first["items"]]
    assert classes[0] == "severity"
    assert classes[1] == "time_sensitive"
    assert classes[-1] == "proactive"

    # Override the severity item to `defer` and hide the Eisenhower matrix widget.
    sev_item = first["items"][0]
    assert (
        authed_client.post(
            f"/v1/workspaces/{ws}/home/priorities/override",
            json={"itemId": sev_item["item_id"], "quadrant": "defer", "scope": "item"},
        ).status_code
        == 200
    )
    pref_r = authed_client.put(
        f"/v1/workspaces/{ws}/home/priorities/preferences",
        json={"widgetHidden": True, "viewMode": "list"},
    )
    assert pref_r.status_code == 200

    after = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert after["preferences"]["widget_hidden"] is True
    assert after["preferences"]["view_mode"] == "list"
    critical_ids = [i["item_id"] for i in after["critical_items"]]
    assert sev_item["item_id"] in critical_ids
    assert "hitl_node_run:run-urgent/gate" in critical_ids


# ---------------------------------------------------------------------------
# AC4: Deadline crossing with controlled clock + unknown vs low distinction
# ---------------------------------------------------------------------------


def test_deadline_crossing_with_controlled_clock_promotes_to_decide_now(
    admin_client: TestClient, run_store: InMemoryDurableRunStore
) -> None:
    ws = _create_workspace(admin_client, "Clock WS")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]

    deadline = _T0 + timedelta(hours=30)
    asyncio.run(
        run_store.create(
            _paused_record(
                "run-deadline",
                workspace_id=ws,
                project_id=root_id,
                paused_reason=PAUSE_AWAITING_HUMAN_APPROVAL,
                deadline=deadline,
            )
        )
    )
    asyncio.run(
        run_store.create(
            _paused_record(
                "run-unknown",
                workspace_id=ws,
                project_id=root_id,
                paused_reason=PAUSE_AWAITING_HUMAN_ANSWER,
                deadline=None,
            )
        )
    )

    early = asyncio.run(
        home_eisenhower.list_eisenhower_priorities("admin", ws, now=_T0, can_read_attention=True)
    )
    early_dl = next(i for i in early.items if i.source_id == "run-deadline/gate")
    early_unk = next(i for i in early.items if i.source_id == "run-unknown/gate")

    assert early_dl.urgency.level == "low"
    assert early_dl.importance.level == "high"
    assert early_dl.computed_quadrant == "schedule"
    assert early_dl.critical_escalation is False

    # Unknown is strictly distinguished from low.
    assert early_unk.urgency.level == "unknown"
    assert early_unk.importance.level == "unknown"

    # Advance controlled clock across the 24h deadline horizon (now 20h before deadline).
    crossed = asyncio.run(
        home_eisenhower.list_eisenhower_priorities(
            "admin", ws, now=_T0 + timedelta(hours=10), can_read_attention=True
        )
    )
    crossed_dl = next(i for i in crossed.items if i.source_id == "run-deadline/gate")
    assert crossed_dl.priority_class == "time_sensitive"
    assert crossed_dl.urgency.level == "high"
    assert crossed_dl.computed_quadrant == "decide_now"
    assert crossed_dl.critical_escalation is True


# ---------------------------------------------------------------------------
# AC4: Restart persistence against real SQLite PersistedStore
# ---------------------------------------------------------------------------


def test_personal_overrides_survive_restart_with_persisted_store(
    admin_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    ws = _create_workspace(admin_client, "Restart WS")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]
    asyncio.run(
        run_store.create(_paused_record("run-persist", workspace_id=ws, project_id=root_id))
    )

    db_path = tmp_path / "eisenhower-prefs.db"
    first_state = State(db_path=str(db_path))
    first_backend = PersistedStore(first_state)
    first_backend.initialize()
    first_store = JsonStore(home_eisenhower.PREFERENCES_STORE, first_backend)
    first_store.initialize()
    monkeypatch.setattr(home_eisenhower, "_store", lambda: first_store)

    asyncio.run(
        home_eisenhower.record_priority_override(
            "admin",
            ws,
            item_id="hitl_node_run:run-persist/gate",
            quadrant="defer",
            scope="item",
            reason="Survives restart",
            now=_T0,
            can_read_attention=True,
        )
    )
    asyncio.run(home_eisenhower.save_ui_preferences("admin", ws, view_mode="list"))
    first_state.flush()
    first_state.close()

    # Reopen brand-new SQLite store instance (simulating process restart).
    second_state = State(db_path=str(db_path))
    second_backend = PersistedStore(second_state)
    second_backend.initialize()
    second_store = JsonStore(home_eisenhower.PREFERENCES_STORE, second_backend)
    second_store.initialize()
    monkeypatch.setattr(home_eisenhower, "_store", lambda: second_store)
    try:
        reloaded = asyncio.run(
            home_eisenhower.list_eisenhower_priorities(
                "admin", ws, now=_T0, can_read_attention=True
            )
        )
        item = next(i for i in reloaded.items if i.source_id == "run-persist/gate")
        assert item.quadrant == "defer"
        assert item.override_provenance is not None
        assert item.override_provenance.reason == "Survives restart"
        assert reloaded.preferences.view_mode == "list"
    finally:
        second_state.close()


# ---------------------------------------------------------------------------
# AC2 + AC4: Stale revision 409 + canonical answer removes from BOTH surfaces
# ---------------------------------------------------------------------------


def test_stale_revision_and_concurrent_canonical_answer_removes_from_both_projections(
    admin_client: TestClient, run_store: InMemoryDurableRunStore
) -> None:
    ws = _create_workspace(admin_client, "Concurrent Answer WS")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]
    asyncio.run(run_store.create(_paused_record("run-settle", workspace_id=ws, project_id=root_id)))

    before = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    item = next(i for i in before["items"] if i["source_id"] == "run-settle/gate")
    assert item["answer_href"] == "/v1/hitl/run-settle/gate/answer"

    # Stale revision fails closed with 409 carrying current_revision.
    stale = admin_client.post(
        f"/v1/workspaces/{ws}/home/priorities/override",
        json={
            "itemId": item["item_id"],
            "quadrant": "defer",
            "expectedRevision": "stale-rev-0",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_revision"
    assert stale.json()["detail"]["current_revision"] == item["source_revision"]

    # Answer ONCE through the canonical HITL door.
    ans = admin_client.post(item["answer_href"], json={"verdict": "approved"})
    assert ans.status_code == 200, ans.text

    # Removed from BOTH Attention and Home Eisenhower on canonical refresh!
    att_after = admin_client.get(f"/v1/workspaces/{ws}/attention").json()
    home_after = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert all(i["source_id"] != "run-settle/gate" for i in att_after["items"])
    assert all(i["source_id"] != "run-settle/gate" for i in home_after["items"])

    # Attempting to override or snooze the already-answered item refuses 409.
    gone = admin_client.post(
        f"/v1/workspaces/{ws}/home/priorities/override",
        json={"itemId": item["item_id"], "quadrant": "defer"},
    )
    assert gone.status_code == 409
    assert gone.json()["detail"]["code"] == "item_gone_or_answered"


# ---------------------------------------------------------------------------
# AC2 + AC4: Snooze != answer, and severity/deadline escalation breaks snooze
# ---------------------------------------------------------------------------


def test_snooze_is_not_answer_and_severity_escalates_through_snooze(
    admin_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Snooze Escalation WS")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]

    deadline = _T0 + timedelta(hours=30)
    asyncio.run(
        run_store.create(
            _paused_record("run-snooze", workspace_id=ws, project_id=root_id, deadline=deadline)
        )
    )
    msg_row: dict[str, Any] = {
        "id": "msg-escalate",
        "from_agent": "monitor",
        "subject": "Disk pressure",
        "priority": "warning",
        "read": False,
    }
    monkeypatch.setattr(attention_service, "_message_rows_provider", lambda: [msg_row])

    # Snooze both while they are queued.
    asyncio.run(
        home_eisenhower.record_priority_snooze(
            "admin",
            ws,
            item_id="hitl_node_run:run-snooze/gate",
            duration_minutes=2000,
            now=_T0,
            can_read_attention=True,
        )
    )
    asyncio.run(
        home_eisenhower.record_priority_snooze(
            "admin",
            ws,
            item_id="agent_message:msg-escalate",
            duration_minutes=2000,
            now=_T0,
            can_read_attention=True,
        )
    )

    hidden = asyncio.run(
        home_eisenhower.list_eisenhower_priorities("admin", ws, now=_T0, can_read_attention=True)
    )
    assert hidden.counts.snoozed == 2
    assert hidden.items == []

    # Snooze != answer: canonical Attention still holds the unanswered HITL pause!
    att = asyncio.run(attention_service.list_attention("admin", ws, now=_T0))
    assert att is not None
    assert any(i["source_id"] == "run-snooze/gate" for i in att["items"])

    # Escalate message to critical (severity) AND advance clock into HITL 24h window.
    msg_row["priority"] = "critical"
    escalated = asyncio.run(
        home_eisenhower.list_eisenhower_priorities(
            "admin", ws, now=_T0 + timedelta(hours=10), can_read_attention=True
        )
    )
    by_id = {i.item_id: i for i in escalated.items}
    assert "agent_message:msg-escalate" in by_id
    assert by_id["agent_message:msg-escalate"].escalation_broke_snooze is True
    assert by_id["agent_message:msg-escalate"].critical_escalation is True

    assert "hitl_node_run:run-snooze/gate" in by_id
    assert by_id["hitl_node_run:run-snooze/gate"].escalation_broke_snooze is True
    assert by_id["hitl_node_run:run-snooze/gate"].critical_escalation is True

    # Unsnooze route works cleanly.
    clear_r = admin_client.delete(
        f"/v1/workspaces/{ws}/home/priorities/snooze?itemId=agent_message:msg-escalate"
    )
    assert clear_r.status_code == 200 and clear_r.json()["cleared"] is True


# ---------------------------------------------------------------------------
# AC2: Dismiss suggestion != learn preference; move never mutates canonical item
# ---------------------------------------------------------------------------


def test_dismiss_suggestion_does_not_learn_preference_and_move_does_not_mutate_source(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "No Side Effects WS")
    _add_member(admin_client, ws, "user", "editor")

    created = authed_client.post(
        "/v1/backlog",
        json={
            "title": "Blocked migration",
            "workspace_id": ws,
            "status": "blocked",
            "blocked_reason": "waiting on schema review",
            "priority": 1,
        },
    ).json()
    item_id = f"backlog_item:{created['id']}"

    # Moving to `delegate` never mutates backlog status, priority, version, or owner.
    move_r = authed_client.post(
        f"/v1/workspaces/{ws}/home/priorities/override",
        json={"itemId": item_id, "quadrant": "delegate", "scope": "item", "reason": "Check owner"},
    )
    assert move_r.status_code == 200, move_r.text
    canonical = stores.backlog_items[created["id"]]
    assert canonical.status == "blocked"
    assert canonical.priority == 1
    assert canonical.version == created["version"]

    # Dismissing an adaptive suggestion never writes a priority preference rule.
    dismiss_r = authed_client.post(
        f"/v1/workspaces/{ws}/home/adaptive/dismiss",
        json={"itemType": "backlog_item", "itemId": created["id"]},
    )
    assert dismiss_r.status_code == 200
    prefs = home_eisenhower._load_prefs("user", ws)
    assert prefs["preference_rules"] == {}


# ---------------------------------------------------------------------------
# AC3: Pin to Home references same canonical resource (never copies); viewer perms
# ---------------------------------------------------------------------------


def test_pin_to_home_references_same_canonical_resource_and_viewer_cannot_pin(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Pin Reference WS")
    _add_member(admin_client, ws, "user", "viewer")

    created = admin_client.post(
        "/v1/backlog",
        json={"title": "Canonical pin target", "workspace_id": ws, "priority": 2},
    ).json()
    backlog_count_before = len(stores.backlog_items)

    # Viewer sees viewer_can_pin=False and no pin_to_home action, but CAN read/override personal priorities.
    viewer_view = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert viewer_view["viewer_can_pin"] is False
    viewer_item = next(i for i in viewer_view["items"] if i["resource_id"] == created["id"])
    assert "pin_to_home" not in viewer_item["permitted_actions"]

    # Writer pins through canonical Home composition runtime: reference only, zero copy.
    pin_r = admin_client.post(
        f"/v1/workspaces/{ws}/home/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": created["id"],
            "pinned": True,
            "reason": "Pinned from Eisenhower matrix",
        },
    )
    assert pin_r.status_code == 200, pin_r.text
    pinned_regions = [
        r
        for r in pin_r.json()["regions"]
        if r["resource_type"] == "backlog_item" and r["resource_id"] == created["id"]
    ]
    assert len(pinned_regions) == 1
    assert pinned_regions[0]["pinned"] is True
    assert len(stores.backlog_items) == backlog_count_before


# ---------------------------------------------------------------------------
# AC3: Source outage ("Unavailable · last synced …") & distinct empty states
# ---------------------------------------------------------------------------


def test_source_outage_reports_unavailable_with_last_synced_and_distinct_empty_states(
    admin_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Outage States WS")

    # 1. Healthy + empty -> "empty" ("Nothing needs you"), records synced_at.
    healthy = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert healthy["state"] == "empty"
    backlog_healthy = next(s for s in healthy["sources"] if s["source"] == "backlog")
    assert backlog_healthy["status"] == "ok"
    assert backlog_healthy["synced_at"] is not None

    # 1b. Canonical Attention truncation -> "degraded" with status="partial" (NEVER claims "empty"!).
    async def _truncated_att(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"items": [], "summary": {"truncated": True, "hitl_unavailable": False}}

    monkeypatch.setattr(attention_service, "list_attention", _truncated_att)
    truncated_view = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert truncated_view["state"] == "degraded"
    att_partial = next(s for s in truncated_view["sources"] if s["source"] == "attention")
    assert att_partial["status"] == "partial"
    assert "truncated" in (att_partial["reason"] or "").lower()
    backlog_last_ok = next(s for s in truncated_view["sources"] if s["source"] == "backlog")

    # 2. Inject backlog outage -> "degraded" with status="unavailable" + previous synced_at (not zero!).
    async def _boom(*_a: Any, **_k: Any) -> list[Any]:
        raise RuntimeError("backlog db down")

    monkeypatch.setattr(backlog_service, "list_items", _boom)
    degraded = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert degraded["state"] == "degraded"
    backlog_down = next(s for s in degraded["sources"] if s["source"] == "backlog")
    assert backlog_down["status"] == "unavailable"
    assert backlog_down["synced_at"] == backlog_last_ok["synced_at"]
    assert "RuntimeError" in (backlog_down["reason"] or "")

    # 3. No authorized projects -> distinct "no_authorized_projects" state.
    async def _no_root(*_a: Any, **_k: Any) -> Any:
        raise ProjectNotFound("none")

    monkeypatch.setattr(project_authority, "root_project", _no_root)
    no_proj = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert no_proj["state"] == "no_authorized_projects"
    assert no_proj["authorized_projects"] == []


# ---------------------------------------------------------------------------
# AC1 + AC4: Goal outcomes, downstream dependencies, and restricted Project exclusion
# ---------------------------------------------------------------------------


def test_goal_outcomes_dependencies_and_restricted_project_exclusion(
    admin_client: TestClient,
    authed_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Goals & Scope WS")
    _add_member(admin_client, ws, "user", "editor")
    proj_pub = _create_child_project(admin_client, ws, "Public Project")
    proj_secret = _create_child_project(admin_client, ws, "Secret Project")

    # Seed canonical goal views across both projects.
    async def _goal_views(*_a: Any, **_k: Any) -> list[dict[str, Any]]:
        return [
            {
                "goal_id": "goal-pub",
                "workspace_id": ws,
                "project_id": proj_pub["project_id"],
                "desired_state": "Ship Fall Market",
                "execution_disposition": "active",
                "run_count": 2,
                "runs": [{"status": "completed"}, {"status": "running"}],
            },
            {
                "goal_id": "goal-secret",
                "workspace_id": ws,
                "project_id": proj_secret["project_id"],
                "desired_state": "Confidential launch",
                "execution_disposition": "blocked",
                "run_count": 1,
                "runs": [{"status": "failed"}],
            },
        ]

    monkeypatch.setattr(goal_inspection, "list_goal_views", _goal_views)

    # Create a Backlog item linked to goal-pub + a downstream dependent item.
    parent_b = admin_client.post(
        "/v1/backlog",
        json={
            "title": "Tag market inventory",
            "workspace_id": ws,
            "priority": 3,
            "goal_id": "goal-pub",
        },
    ).json()
    admin_client.post(
        "/v1/backlog",
        json={
            "title": "Open checkout",
            "workspace_id": ws,
            "priority": 3,
            "dependencies": [parent_b["id"]],
        },
    )

    # Restrict `user` from seeing `proj_secret` in the canonical Project store.
    store = asyncio.run(project_authority.canonical_project_store())
    orig_get = store.get
    orig_children = store.list_children

    async def _scoped_get(project_id: str, *, principal_id: str | None = None) -> Any:
        if principal_id == "user" and project_id == proj_secret["project_id"]:
            raise ProjectScopeDenied(project_id)
        return await orig_get(project_id, principal_id=principal_id)

    async def _scoped_children(project_id: str, *, principal_id: str | None = None) -> list[Any]:
        rows = await orig_children(project_id, principal_id=principal_id)
        if principal_id == "user":
            return [p for p in rows if p.project_id != proj_secret["project_id"]]
        return rows

    monkeypatch.setattr(store, "get", _scoped_get)
    monkeypatch.setattr(store, "list_children", _scoped_children)

    user_view = authed_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    # Secret Project item & Goal outcome are completely excluded from items, outcomes, and counts.
    assert all(
        i["project_ref"]["project_id"] != proj_secret["project_id"] for i in user_view["items"]
    )
    assert all(
        g["project_ref"]["project_id"] != proj_secret["project_id"]
        for g in user_view["goal_outcomes"]
    )
    assert all(
        p["project_id"] != proj_secret["project_id"] for p in user_view["authorized_projects"]
    )

    # Public Goal outcome grouped accurately.
    pub_outcome = next(g for g in user_view["goal_outcomes"] if g["goal_id"] == "goal-pub")
    assert pub_outcome["settled_count"] == 1
    assert pub_outcome["active_count"] == 1
    assert pub_outcome["project_ref"]["project_name"] == "Public Project"

    # Linked Backlog item has verified Goal importance & downstream dependency urgency.
    b_item = next(i for i in user_view["items"] if i["resource_id"] == parent_b["id"])
    assert b_item["urgency"]["level"] == "high"
    assert any(ref["kind"] == "dependency" for ref in b_item["urgency"]["evidence_refs"])
    assert b_item["importance"]["level"] == "high"
    assert any(ref["kind"] == "goal" for ref in b_item["importance"]["evidence_refs"])
    assert b_item["computed_quadrant"] == "decide_now"

    # Adaptive suggestions resolve their canonical Project (child Project failed Run,
    # Backlog item, and Goal) before Project filtering, and exclude restricted Projects!
    asyncio.run(
        run_store.create(
            _paused_record("run-child-fail", workspace_id=ws, project_id=proj_pub["project_id"])
        )
    )
    asyncio.run(
        run_store.create(
            _paused_record("run-secret-fail", workspace_id=ws, project_id=proj_secret["project_id"])
        )
    )

    async def _adaptive_candidates(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {
            "candidates": [
                {
                    "key": "run:run-child-fail",
                    "item_type": "run",
                    "resource_id": "run-child-fail",
                    "title": "Failed child run",
                    "explain": "run failed",
                    "href": "/dag-runs?run=run-child-fail",
                },
                {
                    "key": "run:run-secret-fail",
                    "item_type": "run",
                    "resource_id": "run-secret-fail",
                    "title": "Failed secret run",
                    "explain": "run failed",
                    "href": "/dag-runs?run=run-secret-fail",
                },
                {
                    "key": f"backlog_item:{parent_b['id']}",
                    "item_type": "backlog_item",
                    "resource_id": parent_b["id"],
                    "title": "Parent task",
                    "explain": "priority 1",
                    "href": f"/backlog?item={parent_b['id']}",
                },
                {
                    "key": "goal:goal-pub",
                    "item_type": "goal",
                    "resource_id": "goal-pub",
                    "title": "Ship release",
                    "explain": "active goal",
                    "href": "/goals?goal=goal-pub",
                },
            ]
        }

    monkeypatch.setattr(home_projections, "adaptive_items", _adaptive_candidates)
    scoped_pub = authed_client.get(
        f"/v1/workspaces/{ws}/home/priorities?project_id={proj_pub['project_id']}"
    ).json()
    sug_keys = {s["key"] for s in scoped_pub["agent_suggestions"]}
    assert "run:run-child-fail" in sug_keys
    assert f"backlog_item:{parent_b['id']}" in sug_keys
    assert "goal:goal-pub" in sug_keys
    assert "run:run-secret-fail" not in sug_keys
    assert all(
        s["project_ref"]["project_id"] == proj_pub["project_id"]
        for s in scoped_pub["agent_suggestions"]
    )


def test_http_snooze_stale_conflict_overdue_deadline_and_multi_source_degradation(
    admin_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Covers HTTP snooze route + 409 stale check, overdue HITL deadline,
    optimizer/failed-run/goal-blocked items, and multi-source outage reporting."""
    ws = _create_workspace(admin_client, "Degenerate Paths WS")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]

    # Overdue HITL pause (deadline in the past).
    asyncio.run(
        run_store.create(
            _paused_record(
                "run-overdue",
                workspace_id=ws,
                project_id=root_id,
                deadline=datetime.now(UTC) - timedelta(hours=1),
            )
        )
    )
    first = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    overdue = next(i for i in first["items"] if i["source_id"] == "run-overdue/gate")
    assert overdue["urgency"]["level"] == "high"
    assert "passed" in overdue["urgency"]["summary"]

    # HTTP POST snooze with stale revision -> 409; with live revision -> 200.
    stale_snooze = admin_client.post(
        f"/v1/workspaces/{ws}/home/priorities/snooze",
        json={"itemId": overdue["item_id"], "expectedRevision": "bad-rev"},
    )
    assert stale_snooze.status_code == 409
    assert stale_snooze.json()["detail"]["code"] == "stale_revision"

    ok_snooze = admin_client.post(
        f"/v1/workspaces/{ws}/home/priorities/snooze",
        json={
            "itemId": overdue["item_id"],
            "reason": "Checking logs",
            "durationMinutes": 60,
            "expectedRevision": overdue["source_revision"],
        },
    )
    assert ok_snooze.status_code == 200, ok_snooze.text
    assert ok_snooze.json()["ok"] is True

    # Multi-source degradation: goals, attention, and suggestions raise simultaneously -> still 200 degraded.
    async def _fail_goals(*_a: Any, **_k: Any) -> list[Any]:
        raise RuntimeError("goals offline")

    async def _fail_attention(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("attention offline")

    async def _fail_suggestions(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("suggestions offline")

    monkeypatch.setattr(goal_inspection, "list_goal_views", _fail_goals)
    monkeypatch.setattr(attention_service, "list_attention", _fail_attention)
    monkeypatch.setattr(home_projections, "adaptive_items", _fail_suggestions)

    degraded = admin_client.get(f"/v1/workspaces/{ws}/home/priorities").json()
    assert degraded["state"] == "degraded"
    by_src = {s["source"]: s for s in degraded["sources"]}
    assert by_src["goals"]["status"] == "unavailable"
    assert by_src["attention"]["status"] == "unavailable"
    assert by_src["suggestions"]["status"] == "unavailable"


def test_route_not_visible_404_attention_goal_evidence_and_scoring_branches(
    admin_client: TestClient,
    run_store: InMemoryDurableRunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Covers WorkspaceNotVisible 404 handling across Home priority mutation routes,
    goal_id propagation on HITL Attention items, and deterministic Eisenhower scoring branches."""
    ws = _create_workspace(admin_client, "Branch Coverage WS")
    root_id = admin_client.get(f"/v1/workspaces/{ws}/projects/root").json()["project_id"]

    # HITL run carrying a canonical goal_id surfaces goal_id in Attention evidence (#2807).
    asyncio.run(
        run_store.create(
            _paused_record(
                "run-with-goal",
                workspace_id=ws,
                project_id=root_id,
                goal_id="goal-hitl-evidence",
            )
        )
    )
    att = admin_client.get(f"/v1/workspaces/{ws}/attention").json()
    hitl_entry = next(i for i in att["items"] if i["source_id"] == "run-with-goal/gate")
    assert hitl_entry["evidence"]["goal_id"] == "goal-hitl-evidence"

    # A legacy/unscoped Run without project_id omits project_id from Attention evidence.
    unscoped_item = attention_service._human_item(
        SimpleNamespace(
            run_id="r-unscoped",
            run=SimpleNamespace(workspace_id=ws, project_id=None, goal_id=None),
            graph_state=GraphExecutionState(run_id="r-unscoped"),
        ),
        SimpleNamespace(
            run_id="r-unscoped", node_id="gate", paused_at="2026-12-15T10:00:00Z", payload={}
        ),
        now=_T0,
        horizon=timedelta(hours=24),
    )
    assert "project_id" not in unscoped_item.evidence
    assert "goal_id" not in unscoped_item.evidence

    # Pure deterministic scoring, normalization, href, revision, and action helpers.
    assert home_eisenhower._compute_quadrant("low", "low", "severity") == "decide_now"
    assert home_eisenhower._compute_quadrant("high", "high", "queued") == "decide_now"
    assert home_eisenhower._compute_quadrant("low", "high", "queued") == "schedule"
    assert home_eisenhower._compute_quadrant("high", "low", "queued") == "delegate"
    assert home_eisenhower._compute_quadrant("low", "low", "queued") == "defer"

    assert home_eisenhower._normalize_priority_class("severity") == "severity"
    assert home_eisenhower._normalize_priority_class("unknown-class") == "queued"
    assert home_eisenhower._normalize_interruption("blocking", "queued") == "blocking"
    assert home_eisenhower._normalize_interruption("unknown-tier", "queued") == "queued"

    assert home_eisenhower._attention_resource("failed_run", "r1") == ("run", "r1")
    assert home_eisenhower._attention_resource("stacked_run_decision", "s1") == ("run", "s1")
    assert home_eisenhower._attention_resource("hitl_node_run", "r1/n1") == (
        "attention_item",
        "r1/n1",
    )

    assert home_eisenhower._attention_href({"source_kind": "failed_run", "source_id": "r1"}) == (
        "/dag-runs?run=r1"
    )
    assert (
        home_eisenhower._attention_href({"source_kind": "hitl_node_run", "source_id": "r1/gate"})
        == "/dag-runs?run=r1"
    )
    assert home_eisenhower._attention_href({"source_kind": "other", "source_id": "x"}) == (
        "/attention"
    )

    assert home_eisenhower._attention_revision(
        {
            "source_kind": "stacked_run_decision",
            "source_id": "s1",
            "attention_class": "blocking",
            "evidence": {"overall_status": "waiting", "pending_count": 2},
        }
    ).startswith("stack:s1:")
    assert home_eisenhower._attention_revision(
        {
            "source_kind": "failed_run",
            "source_id": "r1",
            "attention_class": "severity",
            "evidence": {"finished_at": "2026-12-15T10:00:00Z"},
        }
    ).startswith("run:r1:")
    assert (
        home_eisenhower._attention_revision(
            {"source_kind": "other", "source_id": "o1", "attention_class": "queued"}
        )
        == "other:o1:queued"
    )

    goals_by_id = {"g1": {"desired_state": "Ship v1.0"}}
    assert home_eisenhower._goal_importance({}, goals_by_id) is None
    assert home_eisenhower._goal_importance({"goal_id": "g1"}, goals_by_id) is not None
    assert (
        home_eisenhower._assess_attention_importance(
            {
                "source_kind": "hitl_node_run",
                "source_id": "r1/n1",
                "attention_class": "queued",
                "evidence": {"goal_id": "g1"},
            },
            goals_by_id,
        ).level
        == "high"
    )
    assert (
        home_eisenhower._assess_attention_importance(
            {
                "source_kind": "stacked_run_decision",
                "source_id": "s1",
                "attention_class": "blocking",
                "evidence": {"nodes": ["a", "b"]},
            },
            {},
        ).level
        == "high"
    )
    assert (
        home_eisenhower._assess_attention_importance(
            {
                "source_kind": "optimizer_proposal",
                "source_id": "p1",
                "attention_class": "proactive",
                "evidence": {},
            },
            {},
        ).level
        == "low"
    )
    assert (
        home_eisenhower._assess_attention_importance(
            {
                "source_kind": "custom_kind",
                "source_id": "c1",
                "attention_class": "queued",
                "evidence": {},
            },
            {},
        ).level
        == "unknown"
    )

    assert "Assigned reviewer: bob" in home_eisenhower._attention_who_can_act(
        {"source_kind": "hitl_node_run", "evidence": {"recipient": {"reviewer_id": "bob"}}}
    )
    assert "dags.write" in home_eisenhower._attention_who_can_act(
        {"source_kind": "hitl_node_run", "evidence": {}}
    )
    assert home_eisenhower._attention_who_can_act({"source_kind": "other", "evidence": {}}) == (
        "Authorized Workspace member"
    )

    assert "expires at" in home_eisenhower._attention_consequence(
        {"source_kind": "hitl_node_run", "evidence": {"deadline": "2026-12-16T00:00:00Z"}}
    )
    assert "remains paused at this node" in home_eisenhower._attention_consequence(
        {"source_kind": "hitl_node_run", "evidence": {}}
    )
    assert "dependent Run decision" in home_eisenhower._attention_consequence(
        {"source_kind": "stacked_run_decision", "evidence": {"pending_count": 3}}
    )
    assert "failed state" in home_eisenhower._attention_consequence(
        {"source_kind": "failed_run", "evidence": {}}
    )
    assert "not an approval" in home_eisenhower._attention_consequence(
        {"source_kind": "optimizer_proposal", "evidence": {}}
    )
    assert "Unknown" in home_eisenhower._attention_consequence(
        {"source_kind": "other", "evidence": {}}
    )

    assert "delegate" in home_eisenhower._attention_permitted_actions(
        {"source_kind": "hitl_node_run", "answer_href": None, "evidence": {}},
        can_pin=False,
    )
    hitl_actions = home_eisenhower._attention_permitted_actions(
        {
            "source_kind": "hitl_node_run",
            "source_id": "r1/gate",
            "answer_href": "/dag-runs?run=r1",
            "evidence": {"paused_reason": PAUSE_AWAITING_HUMAN_ANSWER},
        },
        can_pin=True,
    )
    assert "answer" in hitl_actions
    assert "pin_to_home" not in hitl_actions  # attention_item is unsupported by _WIDGET_READERS
    assert "pin_to_home" in home_eisenhower._attention_permitted_actions(
        {"source_kind": "failed_run", "source_id": "run-1", "evidence": {}},
        can_pin=True,
    )
    assert "pin_to_home" not in home_eisenhower._attention_permitted_actions(
        {"source_kind": "optimizer_proposal", "source_id": "opt-1", "evidence": {}},
        can_pin=True,
    )
    assert "dismiss_suggestion" in home_eisenhower._attention_permitted_actions(
        {"source_kind": "optimizer_proposal", "evidence": {}}, can_pin=False
    )
    assert "approve" in home_eisenhower._attention_permitted_actions(
        {"source_kind": "stacked_run_decision", "evidence": {"can_approve_all": True}},
        can_pin=False,
    )
    assert "approve" not in home_eisenhower._attention_permitted_actions(
        {"source_kind": "stacked_run_decision", "evidence": {"can_approve_all": False}},
        can_pin=False,
    )
    assert "dismiss_suggestion" in home_eisenhower._attention_permitted_actions(
        {"source_kind": "discovery_item", "evidence": {}}, can_pin=False
    )
    assert "delegate" in home_eisenhower._attention_permitted_actions(
        {"source_kind": "other", "evidence": {}}, can_pin=False
    )

    # _check_unlisted_project covers authority unavailable, cross-workspace, and missing-root fallbacks.
    other_ws = _create_workspace(admin_client, "Other WS")
    other_root = admin_client.get(f"/v1/workspaces/{other_ws}/projects/root").json()["project_id"]
    assert (
        asyncio.run(home_eisenhower._check_unlisted_project("admin", ws, other_root, {}, None))
        is None
    )
    assert (
        asyncio.run(
            home_eisenhower._check_unlisted_project("admin", ws, "nonexistent-proj", {}, None)
        )
        is None
    )

    # All 5 Home priority mutation routes translate WorkspaceNotVisible into HTTP 404.
    async def _not_visible(*_a: Any, **_k: Any) -> Any:
        raise home_projections.WorkspaceNotVisible(ws)

    monkeypatch.setattr(home_eisenhower, "record_priority_override", _not_visible)
    monkeypatch.setattr(home_eisenhower, "reset_priority_override", _not_visible)
    monkeypatch.setattr(home_eisenhower, "record_priority_snooze", _not_visible)
    monkeypatch.setattr(home_eisenhower, "clear_priority_snooze", _not_visible)
    monkeypatch.setattr(home_eisenhower, "save_ui_preferences", _not_visible)

    assert (
        admin_client.post(
            f"/v1/workspaces/{ws}/home/priorities/override",
            json={"itemId": "x", "quadrant": "schedule", "scope": "item"},
        ).status_code
        == 404
    )
    assert (
        admin_client.delete(
            f"/v1/workspaces/{ws}/home/priorities/override",
            params={"itemId": "x"},
        ).status_code
        == 404
    )
    assert (
        admin_client.post(
            f"/v1/workspaces/{ws}/home/priorities/snooze",
            json={"itemId": "x"},
        ).status_code
        == 404
    )
    assert (
        admin_client.delete(
            f"/v1/workspaces/{ws}/home/priorities/snooze",
            params={"itemId": "x"},
        ).status_code
        == 404
    )
    assert (
        admin_client.put(
            f"/v1/workspaces/{ws}/home/priorities/preferences",
            json={"widgetHidden": True, "viewMode": "list"},
        ).status_code
        == 404
    )
