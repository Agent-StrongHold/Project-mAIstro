from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from main import app

# Model-reaching turns are admitted as canonical chat Runs (#1037).
pytestmark = pytest.mark.usefixtures("chat_run_spine")

client = TestClient(app)


def _login(username: str = "testuser", password: str = "testpass") -> TestClient:
    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"login failed: {r.text}"
    return c


@pytest.mark.ac("SPEC-176/AC-1")
def test_health() -> None:
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert "uptime_seconds" in data
    assert data["identity"]["status"] in {
        "operational",
        "disabled",
        "misconfigured",
        "unavailable",
    }
    assert "identity_required" in data


@pytest.mark.ac("SPEC-176/AC-1")
def test_health_ready() -> None:
    r = client.get("/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is True
    assert "checks" in body
    assert "identity" in body["checks"]


def test_health_reports_degraded_when_no_llm_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F3: no LLM gateway → `degraded: true`, but still a 200 "ok".

    /health is the liveness probe compose and the image healthcheck hit, so
    degradation must be reported, never turned into an outage.
    """
    monkeypatch.delenv("LITELLM_API_BASE", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_URL", raising=False)

    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["degraded"] is True
    assert data["llm_configured"] is False


def test_health_not_degraded_when_all_dependencies_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITELLM_API_BASE", "http://gateway.example")

    with (
        patch(
            "routes.health._memory_decay_state",
            return_value={"enabled": True, "state": "running"},
        ),
        patch("routes.health._log_redaction_active", return_value=True),
        # #290: the scheduler and its timezone database joined the `degraded`
        # fold; this test runs without the app lifespan (TestClient), so the
        # scheduler probe would truthfully read not-running. Both are stubbed
        # healthy so the assertion stays about the dependencies it names.
        patch(
            "routes.health._scheduler_state",
            return_value={"running": True, "error": None},
        ),
        patch(
            "routes.health._timezone_database_state",
            return_value={"status": "available", "source": "tzdata-wheel:2026.3", "error": None},
        ),
    ):
        data = client.get("/health").json()

    assert data["llm_configured"] is True
    assert data["memory_decay_enabled"] is True
    assert data["log_redaction_active"] is True
    assert data["degraded"] is False


def test_health_ready_reports_llm_check_without_flipping_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The LLM check is visible in `checks`, but readiness stays keyed on the API."""
    monkeypatch.delenv("LITELLM_API_BASE", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_URL", raising=False)

    body = client.get("/health/ready").json()
    assert body["checks"]["llm"] is False
    assert body["ready"] is True


def test_health_survives_identity_probe_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A probe implementation failure is degraded liveness, not a 500: /health
    stays 200 "ok" and reports the stable health_probe_failed status with
    identity_required=True, so the UI cannot offer a guaranteed-to-fail
    identity action while the probe itself is broken."""
    import services.identity_health as identity_health_module

    def _broken_probe() -> dict:
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(identity_health_module, "identity_health", _broken_probe)

    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["identity"] == {
        "status": "misconfigured",
        "reason": "health_probe_failed",
    }
    assert data["identity_required"] is True


def test_health_ready_marks_identity_false_when_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing identity check must not flip readiness: it is reported as a
    false `checks["identity"]` while the API stays in rotation on its own
    keys (api + workspace authority)."""
    import services.identity_health as identity_health_module

    def _broken_probe() -> dict:
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(identity_health_module, "identity_health", _broken_probe)

    r = client.get("/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["checks"]["identity"] is False


def test_unauthenticated_api_returns_401() -> None:
    r = client.get("/v1/tasks")
    assert r.status_code == 401


def test_login_success() -> None:
    c = _login()
    r = c.get("/v1/tasks")
    assert r.status_code == 200


def test_login_failure() -> None:
    c = TestClient(app)
    r = c.post("/v1/auth/login", json={"username": "testuser", "password": "wrong"})
    assert r.status_code == 401


def test_register_success() -> None:
    c = TestClient(app)
    r = c.post(
        "/v1/auth/register",
        json={
            "username": "newpmuser",
            "password": "securepass1",
            "confirm_password": "securepass1",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["user"]["username"] == "newpmuser"
    assert data["user"]["role"] == "user"
    who = c.get("/v1/auth/whoami")
    assert who.json()["authenticated"] is True


def test_register_duplicate_username() -> None:
    c = TestClient(app)
    r = c.post(
        "/v1/auth/register",
        json={
            "username": "testuser",
            "password": "otherpass1",
            "confirm_password": "otherpass1",
        },
    )
    assert r.status_code == 409


def test_register_password_mismatch() -> None:
    c = TestClient(app)
    r = c.post(
        "/v1/auth/register",
        json={
            "username": "mismatchuser",
            "password": "securepass1",
            "confirm_password": "different1",
        },
    )
    assert r.status_code == 422


def test_whoami_authenticated() -> None:
    c = _login()
    r = c.get("/v1/auth/whoami")
    assert r.status_code == 200
    data = r.json()
    assert data["authenticated"] is True
    assert data["user"]["username"] == "testuser"
    assert data["user"]["role"] == "user"


def test_whoami_unauthenticated() -> None:
    r = client.get("/v1/auth/whoami")
    assert r.status_code == 200
    assert r.json()["authenticated"] is False


def test_admin_blocked_from_chat() -> None:
    c = _login("testadmin", "adminpass")
    r = c.post(
        "/v1/chat/complete",
        json={"messages": [{"role": "user", "content": "ping"}]},
    )
    assert r.status_code == 403
    assert "daily user" in r.json()["detail"].lower() or "admin" in r.json()["detail"].lower()


def test_user_can_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat door never fabricates an answer (#1084 gap 2).

    Without gateway configuration the endpoint fails closed -- retryable
    503, zero model effects. It used to return a success-shaped stub answer
    for an already-admitted turn, which the #1084 admission contract
    prohibits. The governed 200 path is pinned by
    test_chat_complete_with_mock_llm_port and the admission suite.
    """
    from config import Settings
    from services import chat_completion as chat_completion_service

    for name in ("LITELLM_API_BASE", "LITELLM_PROXY_URL", "LITELLM_API_KEY", "LITELLM_PROXY_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        chat_completion_service,
        "get_settings",
        lambda: Settings(litellm_api_base=None, litellm_api_key=None),
    )
    c = _login()
    r = c.post(
        "/v1/chat/complete",
        json={"messages": [{"role": "user", "content": "ping"}]},
    )
    assert r.status_code == 503
    assert r.headers.get("retry-after") == "5"


def test_list_missions() -> None:
    c = _login()
    r = c.get("/v1/tasks")
    assert r.status_code == 200
    missions = r.json()
    assert isinstance(missions, list)
    assert len(missions) >= 1
    assert missions[0]["id"]


def test_install_plan_endpoint_retired() -> None:
    """POST /v1/install/plan was retired in favor of POST /v1/install/session
    (the canonical 'kind=maistro_install_session' shape). Regression-pin
    so nothing reintroduces it without an explicit decision. The path is
    gone entirely, so the answer is 404 — or 405 when frontend/dist exists
    and main.py's SPA GET catch-all makes the path method-mismatched."""
    c = _login()
    r = c.post(
        "/v1/install/plan",
        json={"schema_version": "1", "features": ["core_lib"]},
    )
    assert r.status_code in (404, 405)


def test_install_session_get_and_post() -> None:
    c = _login()
    r = c.get("/v1/install/session")
    if r.status_code == 503:
        pytest.skip("maistro-bootstrap not adjacent (non-monorepo layout)")
    assert r.status_code == 200
    tmpl = r.json()
    assert tmpl.get("kind") == "maistro_install_session_template"
    assert "defaults" in tmpl

    r2 = c.post("/v1/install/session", json={"features": ["server"], "llm_gateway": "direct"})
    assert r2.status_code == 200
    sess = r2.json()
    assert sess.get("kind") == "maistro_install_session"
    assert sess["answers"]["llm_gateway"] == "direct"
    assert "server" in sess["answers"]["features"]


def test_install_session_unknown_key_is_422_naming_the_key() -> None:
    """#810: an unknown install-answer key (e.g. a misspelled security field)
    must be rejected with a 422 that names the key — never a silent default
    (or an opaque 500)."""
    c = _login()
    r = c.post(
        "/v1/install/session",
        json={"schema_version": "1", "sandbox_profle": "developer"},
    )
    if r.status_code == 503:
        pytest.skip("maistro-bootstrap not adjacent (non-monorepo layout)")
    assert r.status_code == 422
    assert "sandbox_profle" in r.json()["detail"]
    # And the same payload without the typo is accepted — the typo is the error.
    r2 = c.post(
        "/v1/install/session",
        json={"schema_version": "1", "sandbox_profile": "developer"},
    )
    assert r2.status_code == 200
    assert r2.json()["answers"]["sandbox_profile"] == "developer"


def test_chat_complete_without_gateway_config_has_no_choices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The success-shaped stub answer is gone (#1084 gap 2).

    An unconfigured model door answers 503 with no `choices` at all -- never
    an assistant message fabricated by the old StubLLMPort fallback.
    """
    from config import Settings
    from services import chat_completion as chat_completion_service

    for name in ("LITELLM_API_BASE", "LITELLM_PROXY_URL", "LITELLM_API_KEY", "LITELLM_PROXY_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        chat_completion_service,
        "get_settings",
        lambda: Settings(litellm_api_base=None, litellm_api_key=None),
    )
    c = _login()
    r = c.post(
        "/v1/chat/complete",
        json={"messages": [{"role": "user", "content": "ping"}], "model": "gpt-4"},
    )
    assert r.status_code == 503
    body = r.json()
    assert "choices" not in body


def test_chat_complete_with_mock_llm_port() -> None:
    c = _login()
    expected_messages = [{"role": "user", "content": "Hello from mock"}]
    mock_response = {"choices": [{"message": {"role": "assistant", "content": "mock response"}}]}

    mock_llm = MagicMock()
    mock_llm.complete = AsyncMock(return_value=mock_response)

    with patch("services.chat_completion.build_llm_port", return_value=mock_llm):
        r = c.post(
            "/v1/chat/complete",
            json={"messages": expected_messages},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["choices"][0]["message"]["content"] == "mock response"
    mock_llm.complete.assert_called_once()
    sent = mock_llm.complete.call_args.args[0]
    # M0 containment adds safe system context at the public chat boundary while
    # preserving caller messages and avoiding the agent/tool prompt path.
    assert sent.messages[0]["role"] == "system"
    assert "conversational-only" in sent.messages[0]["content"]
    assert sent.messages[1:] == expected_messages
    # And containment's other half, asserted here because this is the test that
    # holds the request object: no tool surface travels with a chat completion.
    assert sent.tools is None


def test_mission_create_dispatches_task() -> None:
    from datetime import UTC, datetime

    c = _login()
    task_id = "abc123def456"
    fake_rec = MagicMock()
    fake_rec.id = task_id
    # The canonical execution identity the receipt must carry back (#41);
    # set explicitly because MagicMock auto-attributes are not valid strings.
    fake_rec.run_id = "run-abc123"
    fake_rec.user_id = "user"
    fake_rec.name = "Write hello world"
    fake_rec.description = "Write hello world"
    fake_rec.mission_status = "pending"
    fake_rec.progress = 0.0
    fake_rec.current_step = ""
    fake_rec.created_at = datetime.now(UTC)
    fake_rec.started_at = None
    fake_rec.completed_at = None

    mock_engine = MagicMock()
    mock_engine.is_configured = False
    mock_engine._backend = MagicMock()
    mock_engine.submit_task = AsyncMock(return_value=fake_rec)

    with patch("services.engine._singleton", mock_engine):
        r = c.post(
            "/v1/tasks",
            json={
                "name": "Write hello world",
                "description": "Write hello world",
                "user_id": "bob",
                "assigned_agents": ["ghost"],
            },
        )

    assert r.status_code == 200
    body = r.json()
    assert body["id"] == task_id
    assert body["run_id"] == "run-abc123"
    assert body["assigned_agents"] == []
    assert body["user_id"] == "user"
    assert body["status"] == "pending"
    # workspace_id=None is the explicit "this deployment's default Workspace"
    # (#158) -- the route passes it rather than omitting it, so the default is
    # named at every submission instead of being inferred downstream.
    mock_engine.submit_task.assert_called_once_with(
        "Write hello world", "Write hello world", user_id="user", workspace_id=None
    )


def test_mission_detail_does_not_show_an_agent_the_run_does_not_have() -> None:
    """A stored name is not a Run's agent. List, detail, steps, status, and create must not report it."""
    from datetime import UTC, datetime

    import stores
    from models.schemas import Mission, MissionStep

    c = _login()
    mid = "lie-agent-mission"
    t = datetime.now(UTC)
    stores.missions[mid] = Mission(
        id=mid,
        user_id="user",
        name="Unassigned work",
        description="No Run recorded an agent",
        status="running",
        priority="medium",
        created_at=t,
        updated_at=t,
        assigned_agents=["agent-1"],
    )
    stores.mission_steps[mid] = [
        MissionStep(
            id="lie-step",
            mission_id=mid,
            name="Pretend assign",
            description="No executor",
            status="running",
            order=0,
            agent_id="agent-1",
        )
    ]
    mock_engine = MagicMock()
    mock_engine.is_configured = False
    mock_engine._backend = None
    created_id: str | None = None
    try:
        with (
            patch("services.engine._singleton", mock_engine),
            patch("routes.missions.log_audit") as audit,
        ):
            listed = c.get("/v1/tasks")
            assert listed.status_code == 200
            row = next(item for item in listed.json() if item["id"] == mid)
            assert row["assigned_agents"] == []
            assert row["user_id"] == "user"
            # The store still holds the planted name. The lie is the response.
            assert stores.missions[mid].assigned_agents == ["agent-1"]

            detail = c.get(f"/v1/tasks/{mid}")
            assert detail.status_code == 200
            assert detail.json()["assigned_agents"] == []

            steps = c.get(f"/v1/tasks/{mid}/steps")
            assert steps.status_code == 200
            assert steps.json()[0]["agent_id"] is None
            assert stores.mission_steps[mid][0].agent_id == "agent-1"

            patched = c.patch(f"/v1/tasks/{mid}/status", json={"status": "paused"})
            assert patched.status_code == 200
            assert patched.json()["assigned_agents"] == []
            audit.assert_called_once_with(
                "mission_status", "user", target=mid, detail={"status": "paused"}
            )

            created = c.post(
                "/v1/tasks",
                json={
                    "name": "Ghost assign",
                    "description": "client named an agent",
                    "assigned_agents": ["ghost"],
                    "user_id": "another-user",
                },
            )
            assert created.status_code == 200
            body = created.json()
            created_id = body["id"]
            assert body["assigned_agents"] == []
            assert stores.missions[created_id].assigned_agents == []
            assert body["user_id"] == stores.missions[created_id].user_id == "user"
            audit.assert_called_with(
                "mission_create", "user", target=created_id, detail={"name": "Ghost assign"}
            )
    finally:
        stores.missions.pop(mid, None)
        stores.mission_steps.pop(mid, None)
        if created_id is not None:
            stores.missions.pop(created_id, None)
            stores.mission_steps.pop(created_id, None)


@pytest.mark.parametrize("engine_backed", [False, True])
def test_mission_agent_sanitization_keeps_other_users_records_private(engine_backed: bool) -> None:
    """Response cleanup must not bypass either engine or fallback-store ownership."""
    from datetime import UTC, datetime

    import stores
    from models.schemas import Mission, MissionStep

    c = _login()
    mid = "another-users-agent-mission"
    now = datetime.now(UTC)
    mission = Mission(
        id=mid,
        user_id="another-user",
        name="Private mission",
        description="Not this caller's work",
        status="running",
        priority="medium",
        created_at=now,
        updated_at=now,
        assigned_agents=["private-agent"],
    )
    step = MissionStep(
        id="private-step",
        mission_id=mid,
        name="Private step",
        description="Private step output",
        status="running",
        order=0,
        agent_id="private-agent",
    )
    stores.missions[mid] = mission
    stores.mission_steps[mid] = [step]
    engine = MagicMock()
    engine.is_configured = engine_backed
    engine._backend = object() if engine_backed else None
    engine.list_tasks.return_value = []
    engine.get_task.return_value = None
    try:
        with (
            patch("services.engine._singleton", engine),
            patch("routes.missions.log_audit") as audit,
        ):
            listed = c.get("/v1/tasks")
            assert listed.status_code == 200
            assert mid not in {row["id"] for row in listed.json()}
            assert c.get(f"/v1/tasks/{mid}").status_code == 404
            assert c.get(f"/v1/tasks/{mid}/steps").status_code == 404
            assert c.patch(f"/v1/tasks/{mid}/status", json={"status": "paused"}).status_code == 404
            assert stores.missions[mid] == mission
            assert stores.mission_steps[mid] == [step]
            audit.assert_not_called()
            if engine_backed:
                engine.list_tasks.assert_called_once_with(user_id="user")
                assert engine.get_task.call_count == 3
                engine.get_task.assert_called_with(mid, user_id="user")
    finally:
        stores.missions.pop(mid, None)
        stores.mission_steps.pop(mid, None)


def test_mission_status_maps_correctly() -> None:
    from adapters.task_backend import _STATUS_MAP

    assert _STATUS_MAP["queued"] == "pending"
    assert _STATUS_MAP["planning"] == "running"
    assert _STATUS_MAP["coding"] == "running"
    assert _STATUS_MAP["reviewing"] == "running"
    assert _STATUS_MAP["testing"] == "running"
    assert _STATUS_MAP["completed"] == "completed"
    assert _STATUS_MAP["failed"] == "failed"
    assert _STATUS_MAP["cancelled"] == "failed"


def test_websocket_streams_task_events() -> None:
    c = _login()

    async def _fake_iter(task_id: str, *, user_id: str | None = None):
        yield {"id": task_id, "status": "running", "progress": 0.5, "current_step": "planning"}
        yield {"id": task_id, "status": "completed", "progress": 1.0, "current_step": "done"}

    mock_engine = MagicMock()
    mock_engine.iter_task_events = _fake_iter

    with (
        patch("services.engine._singleton", mock_engine),
        c.websocket_connect("/v1/ws/tasks/test-task-1") as ws,
    ):
        msg1 = ws.receive_json()
        assert msg1["status"] == "running"
        msg2 = ws.receive_json()
        assert msg2["status"] == "completed"


def test_elevate_flow() -> None:
    c = _login()
    r = c.post(
        "/v1/auth/elevate", json={"password": "testpass", "permissions": [], "task_id": "t-1"}
    )
    assert r.status_code == 200
    data = r.json()
    assert data["task_id"] == "t-1"
    assert "elevated_permissions" in data


def test_elevate_wrong_password() -> None:
    c = _login()
    r = c.post("/v1/auth/elevate", json={"password": "wrong", "permissions": [], "task_id": "t-1"})
    assert r.status_code == 401


def test_logout() -> None:
    c = _login()
    r = c.post("/v1/auth/logout")
    assert r.status_code == 200
    r2 = c.get("/v1/tasks")
    assert r2.status_code == 401


def test_elevation_only_activates_granted_permissions() -> None:
    from datetime import UTC, datetime

    import stores

    from maistro.security.passwords import hash_password

    now_ts = datetime.now(UTC)
    pw = hash_password("frankpass")
    stores.users["frank"] = stores.users._model_class(
        id="frank",
        username="frank",
        password_hash=pw,
        role="user",
        is_active=True,
        permissions=["config.write"],
        created_at=now_ts,
    )
    try:
        c = _login("frank", "frankpass")

        r = c.put("/v1/settings", json={"temperature": 0.5})
        assert r.status_code == 403, "should be blocked without elevation"

        c.post(
            "/v1/auth/elevate",
            json={
                "password": "frankpass",
                "permissions": ["config.write"],
                "task_id": "frank-task-1",
            },
        )
        r2 = c.put("/v1/settings", json={"temperature": 0.5})
        assert r2.status_code == 200, "should work after elevation for granted perm"

        r3 = c.delete("/v1/settings")
        assert r3.status_code == 403, (
            "should still be blocked for ungranted perm even with elevation"
        )
    finally:
        stores.users.pop("frank", None)


def test_elevate_rejects_unassigned_permissions() -> None:
    from datetime import UTC, datetime

    import stores

    from maistro.security.passwords import hash_password

    now_ts = datetime.now(UTC)
    pw = hash_password("frankpass")
    stores.users["frank"] = stores.users._model_class(
        id="frank",
        username="frank",
        password_hash=pw,
        role="user",
        is_active=True,
        permissions=["config.write"],
        created_at=now_ts,
    )
    try:
        c = _login("frank", "frankpass")
        r = c.post(
            "/v1/auth/elevate",
            json={
                "password": "frankpass",
                "permissions": ["config.delete", "agents.delete"],
                "task_id": "t-bad",
            },
        )
        assert r.status_code == 403, "should reject when none of the requested perms are assigned"
    finally:
        stores.users.pop("frank", None)


def test_elevation_revoked_on_task_completion() -> None:
    from datetime import UTC, datetime

    import stores

    from maistro.security.passwords import hash_password

    now_ts = datetime.now(UTC)
    pw = hash_password("frankpass")
    stores.users["frank"] = stores.users._model_class(
        id="frank",
        username="frank",
        password_hash=pw,
        role="user",
        is_active=True,
        permissions=["config.write"],
        created_at=now_ts,
    )
    task_id: str | None = None
    try:
        c = _login("frank", "frankpass")

        # Create a task owned by frank (#1239: elevation binds to an owned task).
        created = c.post("/v1/tasks", json={"name": "Frank task", "description": "scoped"})
        assert created.status_code == 200, created.text
        task_id = created.json()["id"]

        elev = c.post(
            "/v1/auth/elevate",
            json={"password": "frankpass", "permissions": ["config.write"], "task_id": task_id},
        )
        assert elev.status_code == 200, elev.text
        # Missing task_id fails closed; matching task_id succeeds.
        assert c.put("/v1/settings", json={"temperature": 0.5}).status_code == 403
        r = c.put(
            "/v1/settings",
            json={"temperature": 0.5},
            headers={"X-Task-Id": task_id},
        )
        assert r.status_code == 200, "should work with elevated perm for owned task"

        c.patch(f"/v1/tasks/{task_id}/status", json={"status": "completed"})
        r2 = c.put(
            "/v1/settings",
            json={"temperature": 0.5},
            headers={"X-Task-Id": task_id},
        )
        assert r2.status_code == 403, "perm should die with the task"
    finally:
        if task_id is not None:
            stores.missions.pop(task_id, None)
        stores.users.pop("frank", None)
