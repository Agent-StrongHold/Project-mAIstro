"""Decision routing HTTP contract tests."""

from __future__ import annotations


def test_decision_staging_requires_workspace_member(authed_client) -> None:
    workspace_id = "test-workspace"
    resp = authed_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")
    assert resp.status_code == 200
    body = resp.json()
    assert "model_id" in body
    assert "reason" in body
    assert "propensity" in body


def test_profile_decision_preferences_round_trip(authed_client) -> None:
    get_resp = authed_client.get("/v1/profile/decision-preferences")
    assert get_resp.status_code == 200
    reset_resp = authed_client.post("/v1/profile/decision-preferences/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json().get("ok") is True
