"""Decision routing HTTP contract tests."""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.contract("behavioral")]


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
    assert set(get_resp.json()) == {"theta", "version", "feedback_count", "promoted_revision"}
    reset_resp = authed_client.post("/v1/profile/decision-preferences/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json().get("ok") is True
    after = authed_client.get("/v1/profile/decision-preferences").json()
    assert (after["version"], after["feedback_count"]) == (0, 0)


def _feedback(option_id: str = "model-a", **overrides) -> dict:
    return {"session_id": "sess-1", "option_id": option_id, **overrides}


def test_feedback_moves_the_callers_head_and_reset_clears_only_theirs(
    admin_client, authed_client
) -> None:
    workspace_id = _create_workspace(admin_client, name="Feedback WS")
    admin_client.post("/v1/profile/decision-preferences/reset")
    authed_client.post("/v1/profile/decision-preferences/reset")
    url = f"/v1/workspaces/{workspace_id}/decision/feedback"

    first = admin_client.post(url, json=_feedback(kind="override", features=[1.0, 0.5]))
    assert first.status_code == 200, first.text
    assert first.json() == {"ok": True, "head_version": 1}
    second = admin_client.post(url, json=_feedback("model-b", kind="not_this", reward=-1.0))
    assert second.json() == {"ok": True, "head_version": 2}

    learned = admin_client.get("/v1/profile/decision-preferences").json()
    assert (learned["version"], learned["feedback_count"]) == (2, 2)
    assert any(weight != 0.0 for weight in learned["theta"])

    # Someone outside the Workspace cannot write feedback into it, and has
    # learned nothing from the member's feedback.
    outsider = authed_client.post(url, json=_feedback())
    assert outsider.status_code == 403, outsider.text
    other = authed_client.get("/v1/profile/decision-preferences").json()
    assert (other["version"], other["feedback_count"]) == (0, 0)

    # The outsider's reset leaves the member's head alone; the member's own clears it.
    assert authed_client.post("/v1/profile/decision-preferences/reset").status_code == 200
    kept = admin_client.get("/v1/profile/decision-preferences").json()
    assert (kept["version"], kept["feedback_count"]) == (2, 2)
    assert admin_client.post("/v1/profile/decision-preferences/reset").status_code == 200
    cleared = admin_client.get("/v1/profile/decision-preferences").json()
    assert (cleared["version"], cleared["feedback_count"]) == (0, 0)
    assert all(weight == 0.0 for weight in cleared["theta"])


@pytest.mark.contract("boundary")
@pytest.mark.parametrize(
    "body",
    [
        {"option_id": "model-a"},  # session_id missing
        _feedback(option_id=""),
        _feedback(session_id=""),
        _feedback(kind="approve"),
        _feedback(propensity=1.5),
        _feedback(propensity=-0.1),
        _feedback(reward="high"),
        _feedback(features=["a"]),
        _feedback(family="no-such-family"),
    ],
)
def test_feedback_body_is_validated_before_anything_is_recorded(admin_client, body) -> None:
    workspace_id = _create_workspace(admin_client, name="Validation WS")
    admin_client.post("/v1/profile/decision-preferences/reset")
    resp = admin_client.post(f"/v1/workspaces/{workspace_id}/decision/feedback", json=body)
    assert resp.status_code == 422, resp.text
    recorded = admin_client.get("/v1/profile/decision-preferences").json()
    assert (recorded["version"], recorded["feedback_count"]) == (0, 0)


@pytest.mark.contract("boundary")
@pytest.mark.parametrize("family", ["coordinator_tier", "delegation_model", "noul"])
def test_feedback_accepts_every_declared_family(admin_client, family: str) -> None:
    workspace_id = _create_workspace(admin_client, name=f"Family WS {family}")
    resp = admin_client.post(
        f"/v1/workspaces/{workspace_id}/decision/feedback", json=_feedback(family=family)
    )
    assert resp.status_code == 200, resp.text


def test_a_permitted_caller_outside_the_workspace_gets_not_found(admin_client) -> None:
    # The permission check passes for an admin; membership is what refuses here,
    # and it answers 404 so the Workspace's existence is not disclosed.
    staging = admin_client.get("/v1/workspaces/ws-no-such-thing/decision/staging")
    assert staging.status_code == 404, staging.text
    feedback = admin_client.post(
        "/v1/workspaces/ws-no-such-thing/decision/feedback", json=_feedback()
    )
    assert feedback.status_code == 404, feedback.text


async def test_staging_scores_the_candidates_it_is_given() -> None:
    from services.decision_routing import staging_snapshot

    snapshot = await staging_snapshot(
        user_id="staging-user",
        workspace_id="ws-candidates",
        session_id="staging:ws-candidates",
        priority="P0",
        candidates=[
            {"model_id": "small-a", "tier": "small", "quality": 0.7},
            {"model_id": "large-b", "litellm_id": "vendor/large-b", "tier": "large"},
        ],
    )
    assert snapshot["model_id"] == "large-b"
    assert 0.5 < snapshot["propensity"] < 1.0
    # P0 takes no exploration draw, and an unlearned head is neutral.
    assert snapshot["preference_multiplier"] == 1.0
    assert snapshot["shadow_mode"] is True
