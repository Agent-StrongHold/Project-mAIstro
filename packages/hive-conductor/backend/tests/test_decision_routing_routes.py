"""Decision routing HTTP contract tests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest
from routes import decision_routing as decision_routes
from routes import settings as settings_routes

pytestmark = [pytest.mark.contract("behavioral")]


def _catalog_response(status: int, payload: object) -> httpx.Response:
    request = httpx.Request("GET", "http://gateway.invalid/v1/models")
    return httpx.Response(status, content=json.dumps(payload).encode(), request=request)


def _serve_gateway(
    monkeypatch: pytest.MonkeyPatch, respond: Callable[[], httpx.Response]
) -> list[str]:
    """Point model discovery at a fake gateway; returns the URLs it was asked for."""
    asked: list[str] = []

    def fake_get(url: str, *args: object, **kwargs: object) -> httpx.Response:
        asked.append(url)
        return respond()

    monkeypatch.setenv("LITELLM_API_BASE", "http://gateway.invalid/v1")
    monkeypatch.setenv("LITELLM_API_KEY", "unused-by-the-stub")
    monkeypatch.delenv("LITELLM_PROXY_URL", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_KEY", raising=False)
    monkeypatch.setattr(settings_routes.httpx, "get", fake_get)
    return asked


def _serve_catalog(monkeypatch: pytest.MonkeyPatch, *model_ids: str) -> list[str]:
    return _serve_gateway(
        monkeypatch,
        lambda: _catalog_response(200, {"data": [{"id": model_id} for model_id in model_ids]}),
    )


def _create_workspace(admin_client, name: str = "Decision WS") -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_decision_staging_requires_workspace_member(
    admin_client, authed_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client)
    asked = _serve_catalog(monkeypatch, "gw-alpha", "gw-beta")

    # A member of the Workspace sees what the agent has staged.
    resp = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is True
    assert "model_id" in body
    assert "reason" in body
    assert "propensity" in body
    asked_for_a_member = len(asked)

    # Someone outside it is refused, for a real Workspace and a made-up one alike,
    # before the gateway is ever asked anything on their behalf.
    outsider = authed_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")
    assert outsider.status_code == 403, outsider.text
    unknown = authed_client.get("/v1/workspaces/ws-no-such-thing/decision/staging")
    assert unknown.status_code == 403, unknown.text
    assert len(asked) == asked_for_a_member


@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
def test_staging_only_names_a_model_the_gateway_serves(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client, name="Catalog WS")
    asked = _serve_catalog(monkeypatch, "gw-only-model")

    body = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging").json()

    # The one model the gateway serves is the one that is staged: not a made-up id.
    assert body["available"] is True
    assert body["model_id"] == "gw-only-model"
    assert asked == ["http://gateway.invalid/v1/models"]


@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
def test_staging_picks_among_the_gateways_models(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import decision_routing as decision_service

    workspace_id = _create_workspace(admin_client, name="Choice WS")
    _serve_catalog(monkeypatch, "gw-alpha", "gw-beta", "gw-gamma")
    coordinator = decision_service._coordinator
    score = coordinator.on_context_change
    scored: list[list[str]] = []

    async def recording_score(ctx, candidates):
        scored.append([candidate.model_id for candidate in candidates])
        return await score(ctx, candidates)

    monkeypatch.setattr(coordinator, "on_context_change", recording_score)

    body = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging").json()

    # Every model the gateway serves reaches the scorer, not only the first.
    # Gateway candidates are neutral, so the first wins the tie and the staged
    # id alone cannot tell a truncated candidate list from the full catalog.
    assert scored == [["gw-alpha", "gw-beta", "gw-gamma"]]
    assert body["available"] is True
    assert body["model_id"] in {"gw-alpha", "gw-beta", "gw-gamma"}
    assert 0.0 < body["propensity"] <= 1.0


@pytest.mark.parametrize(
    ("respond", "kind"),
    [
        (lambda: _catalog_response(200, {"data": []}), "empty"),
        (lambda: _catalog_response(401, {"error": "nope"}), "auth"),
        (lambda: _catalog_response(502, {"error": "bad gateway"}), "server"),
        (lambda: _catalog_response(200, {"models": ["not-a-catalog"]}), "malformed"),
    ],
)
@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
def test_staging_is_unavailable_when_the_gateway_gives_no_catalog(
    admin_client, monkeypatch: pytest.MonkeyPatch, respond, kind: str
) -> None:
    workspace_id = _create_workspace(admin_client, name=f"No Catalog WS {kind}")
    _serve_gateway(monkeypatch, respond)

    resp = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")

    # An answer, not an error page, and never a model name.
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is False
    assert body["unavailable_reason"] == kind
    assert body["message"]
    assert "model_id" not in body
    # The message is the discovery taxonomy's sanitized one: no gateway URL.
    assert "gateway.invalid" not in resp.text


@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
def test_staging_is_unavailable_when_the_gateway_is_unreachable(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client, name="Down WS")

    def unreachable() -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    _serve_gateway(monkeypatch, unreachable)

    body = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging").json()

    assert body["available"] is False
    assert body["unavailable_reason"] == "connectivity"
    assert "model_id" not in body


@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
def test_staging_does_not_stage_the_stored_default_when_no_gateway_is_configured(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client, name="Unconfigured WS")
    monkeypatch.delenv("LITELLM_API_BASE", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_URL", raising=False)

    body = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging").json()

    # Discovery substitutes the stored default model here and says it is not a
    # gateway answer; staging must not present that substitute as a staged choice.
    assert body["available"] is False
    assert body["unavailable_reason"] == "not_configured"
    assert "model_id" not in body
    # Shown under "staged model unavailable", so it says plainly what happens
    # rather than discovery's picker sentence about the only known-good model.
    assert body["message"] == (
        "No LLM gateway is configured, so the agent uses the default model saved in Settings."
    )


def test_staging_discovers_the_gateway_catalog_off_the_event_loop(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client, name="Off Loop WS")
    on_loop: list[bool] = []

    def discover() -> tuple[list[str], dict]:
        # Discovery is a blocking HTTP call: on the event loop it would stall every
        # other request while the gateway answers.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            on_loop.append(False)
        else:
            on_loop.append(True)
        return ["gw-alpha"], {"discovered": True, "source": "gateway", "error": None}

    monkeypatch.setattr(decision_routes, "_discover_gateway_models", discover)

    body = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging").json()

    assert body["available"] is True
    assert on_loop == [False]


@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
def test_staging_is_unavailable_when_discovery_itself_raises(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client, name="Raising WS")

    def explode() -> tuple[list[str], dict]:
        raise RuntimeError("secret gateway detail")

    monkeypatch.setattr(decision_routes, "_discover_gateway_models", explode)

    resp = admin_client.get(f"/v1/workspaces/{workspace_id}/decision/staging")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["available"] is False
    assert body["unavailable_reason"] == "unexpected"
    assert "model_id" not in body
    assert "secret gateway detail" not in resp.text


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
        # A not_this rejects the option; a reward that counts for it is a contradiction.
        _feedback(kind="not_this", reward=0.0),
        _feedback(kind="not_this", reward=1.0),
    ],
)
@pytest.mark.ac("SPEC-121626-d7f3/AC-5")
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


@pytest.mark.ac("SPEC-121626-d7f3/AC-5")
def test_a_not_this_sent_without_a_reward_counts_against_the_rejected_model(
    admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = _create_workspace(admin_client, name="Not This WS")
    _serve_catalog(monkeypatch, "m-a", "m-b")
    staging = f"/v1/workspaces/{workspace_id}/decision/staging"
    feedback = f"/v1/workspaces/{workspace_id}/decision/feedback"
    admin_client.post("/v1/profile/decision-preferences/reset")
    assert admin_client.get(staging).json()["model_id"] == "m-a"

    # Rejecting the model that is not staged must not make it the staged one.
    rejected = admin_client.post(feedback, json=_feedback("m-b", kind="not_this"))
    assert rejected.status_code == 200, rejected.text
    assert admin_client.get(staging).json()["model_id"] == "m-a"

    # Rejecting the staged model moves staging off it.
    admin_client.post("/v1/profile/decision-preferences/reset")
    admin_client.post(feedback, json=_feedback("m-a", kind="not_this"))
    after = admin_client.get(staging).json()
    assert (after["model_id"], after["reason"]) == ("m-b", "learned_preference")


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
    assert snapshot["available"] is True
    assert snapshot["model_id"] == "large-b"
    # The reason is the chosen model's own reported tier, not the first listed one's.
    assert snapshot["reason"] == "tier_large"
    # The scorer selects by argmax, so the chosen option's propensity is 1.0.
    assert snapshot["propensity"] == 1.0
    # P0 takes no exploration draw, and an unlearned head is neutral.
    assert snapshot["preference_multiplier"] == 1.0
    assert snapshot["shadow_mode"] is True


@pytest.mark.parametrize("candidates", [None, []])
@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
async def test_staging_with_no_candidates_is_unavailable_not_a_made_up_model(
    candidates: list[dict] | None,
) -> None:
    from services.decision_routing import staging_snapshot

    snapshot = await staging_snapshot(
        user_id="staging-user",
        workspace_id="ws-no-candidates",
        session_id="staging:ws-no-candidates",
        candidates=candidates,
    )

    assert snapshot == {
        "available": False,
        "unavailable_reason": "no_candidates",
        "message": "No gateway models are available to stage.",
    }


_TWIN_MODELS = [{"model_id": "m-a"}, {"model_id": "m-b"}]


async def _stage(user_id: str, **kwargs) -> dict:
    from services.decision_routing import staging_snapshot

    return await staging_snapshot(
        user_id=user_id,
        workspace_id="ws-pin",
        session_id=f"staging:{user_id}",
        candidates=_TWIN_MODELS,
        **kwargs,
    )


async def test_a_pin_changes_the_next_staging_decision_and_reset_undoes_it() -> None:
    from services.decision_routing import record_feedback, reset_preferences

    user = "pin-user"
    other = "pin-bystander"
    await reset_preferences(user)
    # Gateway models carry no tier or quality, so the scorer cannot tell them apart
    # and stages the first; only what the user has taught can change that.
    unaided = await _stage(user)
    assert unaided["model_id"] == "m-a"

    pinned = await record_feedback(
        user_id=user,
        workspace_id="ws-pin",
        session_id="sess-pin",
        option_id="m-b",
        kind="pin",
        reward=1.0,
        propensity=1.0,
    )
    assert pinned == {"ok": True, "head_version": 1}

    after = await _stage(user)
    assert after["model_id"] == "m-b"
    assert after["reason"] == "learned_preference"
    # The same pin teaches the same user at any priority, and is not exploration noise at P0.
    assert after["preference_multiplier"] > 1.0
    assert (await _stage(user, priority="P0"))["model_id"] == "m-b"
    # Someone who pinned nothing is staged exactly as before.
    assert (await _stage(other))["model_id"] == "m-a"

    await reset_preferences(user)
    assert (await _stage(user))["model_id"] == "m-a"


@pytest.mark.parametrize("pinned", ["m-a", "m-b"])
async def test_the_pinned_model_wins_whichever_it_is_and_wherever_it_is_listed(
    pinned: str,
) -> None:
    from services.decision_routing import record_feedback, staging_snapshot

    # Listed last, so the scorer's tie-break favours the other model and only the
    # pin can put this one first. A feedback vector that is not the pinned
    # model's own raises or lowers it by accident of its hash.
    other = "m-b" if pinned == "m-a" else "m-a"
    user = f"pin-order-{pinned}"
    candidates = [{"model_id": other}, {"model_id": pinned}]

    async def _staged() -> str:
        snapshot = await staging_snapshot(
            user_id=user,
            workspace_id="ws-pin",
            session_id=f"staging:{user}",
            candidates=candidates,
        )
        return snapshot["model_id"]

    assert await _staged() == other
    await record_feedback(
        user_id=user,
        workspace_id="ws-pin",
        session_id="sess-pin",
        option_id=pinned,
        kind="pin",
        reward=1.0,
        propensity=1.0,
    )
    assert await _staged() == pinned


@pytest.mark.ac("SPEC-121626-d7f3/AC-4")
async def test_staging_does_not_explain_a_choice_by_a_tier_nobody_reported() -> None:
    from services.decision_routing import staging_snapshot

    # Gateway discovery reports ids only, so every candidate is scored at the
    # default tier; naming that tier as the reason would invent it.
    snapshot = await staging_snapshot(
        user_id="tierless-user",
        workspace_id="ws-tierless",
        session_id="staging:ws-tierless",
        candidates=[
            {"model_id": model_id}
            for model_id in ("bge-m3", "gpt-4o", "text-embedding-3-small", "whisper-1")
        ],
    )

    assert snapshot["available"] is True
    assert snapshot["reason"] == "no_tier_metadata"


@pytest.mark.ac("SPEC-121626-d7f3/AC-5")
async def test_feedback_on_another_family_does_not_move_the_staged_coordinator() -> None:
    from services.decision_routing import inspect_preferences, record_feedback, reset_preferences

    user = "family-user"
    await reset_preferences(user)
    assert (await _stage(user))["model_id"] == "m-a"

    async def pin(family: str) -> dict:
        return await record_feedback(
            user_id=user,
            workspace_id="ws-pin",
            session_id="sess-family",
            option_id="m-b",
            kind="pin",
            reward=1.0,
            propensity=1.0,
            family=family,
        )

    # Kept for the nightly refit, but a delegation-model pin leaves the
    # coordinator head, and so the staged coordinator, alone.
    assert await pin("delegation_model") == {"ok": True, "head_version": 0}
    summary = await inspect_preferences(user)
    assert (summary["version"], summary["feedback_count"]) == (0, 1)
    assert (await _stage(user))["model_id"] == "m-a"

    # The coordinator family's own pin still moves it.
    assert await pin("coordinator_tier") == {"ok": True, "head_version": 1}
    assert (await _stage(user))["model_id"] == "m-b"


@pytest.mark.parametrize(
    ("catalog", "pinned"),
    [
        (("claude-3-5-haiku", "claude-3-5-sonnet"), "claude-3-5-sonnet"),
        (("claude-3-5-haiku", "gemini-1.5-pro"), "gemini-1.5-pro"),
    ],
    # How the two ids' codes compare at 8 coordinates, the head width this
    # service used before: one coordinate apart, and the same code.
    ids=["one-coordinate-apart-at-8", "same-code-at-8"],
)
async def test_repeated_pins_keep_the_pinned_gateway_model_staged(
    catalog: tuple[str, str], pinned: str
) -> None:
    from services.decision_routing import record_feedback, reset_preferences, staging_snapshot

    user = f"repeat-pin-{pinned}"
    await reset_preferences(user)
    for pins in range(1, 61):
        await record_feedback(
            user_id=user,
            workspace_id="ws-pin",
            session_id="sess-repeat",
            option_id=pinned,
            kind="pin",
            reward=1.0,
            propensity=1.0,
        )
        snapshot = await staging_snapshot(
            user_id=user,
            workspace_id="ws-pin",
            session_id=f"staging:{user}",
            candidates=[{"model_id": model_id} for model_id in catalog],
        )
        assert snapshot["model_id"] == pinned, pins
