"""Decision routing HTTP contract tests."""

from __future__ import annotations


def _create_workspace(admin_client, name: str = "Decision WS") -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_decision_staging_requires_workspace_member(admin_client, authed_client) -> None:
    workspace_id = _create_workspace(admin_client)

    # A member of the Workspace sees what the agent has staged.
    resp = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "model_id" in body
    assert "reason" in body
    assert "propensity" in body

    # Someone outside it is refused, for a real Workspace and a made-up one alike.
    outsider = authed_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")
    assert outsider.status_code == 403, outsider.text
    unknown = authed_client.get("/v1/workspaces/ws-no-such-thing/decision/staging")
    assert unknown.status_code == 403, unknown.text


def test_profile_decision_preferences_round_trip(authed_client) -> None:
    get_resp = authed_client.get("/v1/profile/decision-preferences")
    assert get_resp.status_code == 200
    reset_resp = authed_client.post("/v1/profile/decision-preferences/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json().get("ok") is True
