"""A submission names its Workspace, and only a member may name it (#158).

Hive task Runs were all admitted into the deployment's default Workspace, so
two users in two workspaces produced Runs that were indistinguishable by scope.
The Workspace now travels with the submission. These tests hold the route half
of that: the parameter reaches the engine, a non-member is refused in the same
403 shape `routes/agents.py` uses for its own workspace-scoped writes, and a
submission that names no Workspace still succeeds with the default named
explicitly rather than inferred.
"""

from __future__ import annotations

from typing import Any

import pytest
import stores


@pytest.fixture(autouse=True)
def _clear_state():
    to_clear = (stores.workspaces, stores.work_item_drafts, stores.program_contexts, stores.agents)
    for store in to_clear:
        for key in list(store.keys()):
            store.pop(key, None)
    yield
    for store in to_clear:
        for key in list(store.keys()):
            store.pop(key, None)


class _FakeTaskRecord:
    id = "task-1"
    # The canonical execution identity the underlying TaskRecord exposes
    # (#41): a mission response that drops it is the regression this suite
    # guards against.
    run_id = "run-canonical-1"
    name = "n"
    description = "d"
    mission_status = "pending"
    progress = 0.0
    current_step = ""
    started_at = None
    completed_at = None

    def __init__(self) -> None:
        from datetime import UTC, datetime

        self.created_at = datetime.now(UTC)


class _CapturingEngine:
    """Stands in for EngineService, recording what the route asked for."""

    is_configured = True

    def __init__(self) -> None:
        self._backend = object()
        self.calls: list[dict[str, Any]] = []

    async def submit_task(self, *args: Any, **kwargs: Any) -> _FakeTaskRecord:
        self.calls.append(kwargs)
        return _FakeTaskRecord()


def _create_workspace(client, persona_template_id: str = "pm_fleet") -> str:
    r = client.post(
        "/v1/workspaces",
        json={"persona_template_id": persona_template_id, "name": "Test WS"},
    )
    assert r.status_code == 201
    return r.json()["id"]


# --- missions (POST /v1/tasks) -------------------------------------------


def test_a_members_submission_carries_its_workspace(admin_client, monkeypatch) -> None:
    import routes.missions as missions_routes

    engine = _CapturingEngine()
    monkeypatch.setattr(missions_routes, "get_engine", lambda: engine)
    ws_id = _create_workspace(admin_client)

    r = admin_client.post(f"/v1/tasks?workspace_id={ws_id}", json={"name": "Ship it"})

    assert r.status_code == 200
    assert engine.calls[0]["workspace_id"] == ws_id


def test_a_non_members_submission_is_refused_with_403(authed_client, admin_client) -> None:
    ws_id = _create_workspace(admin_client)

    r = authed_client.post(f"/v1/tasks?workspace_id={ws_id}", json={"name": "Ship it"})

    assert r.status_code == 403
    assert r.json()["detail"] == "only a workspace member can submit work to it"


def test_an_unknown_workspace_is_refused_rather_than_falling_back(admin_client) -> None:
    # Not 404: the caller is not a member of a workspace that does not exist,
    # and answering "no such workspace" would let anyone probe which ids are
    # real -- the same reason routes/agents.py answers 403 here.
    r = admin_client.post("/v1/tasks?workspace_id=nope", json={"name": "Ship it"})

    assert r.status_code == 403


def test_an_unscoped_submission_names_the_default_explicitly(admin_client, monkeypatch) -> None:
    import routes.missions as missions_routes

    engine = _CapturingEngine()
    monkeypatch.setattr(missions_routes, "get_engine", lambda: engine)

    r = admin_client.post("/v1/tasks", json={"name": "Ship it"})

    assert r.status_code == 200
    # Present and None, not absent: the route states "no Workspace named" and
    # lets the engine's default answer it, rather than omitting the argument
    # and leaving the answer to whatever the call chain happens to default to.
    assert engine.calls[0]["workspace_id"] is None


def test_the_mission_response_exposes_its_canonical_run_id(admin_client, monkeypatch) -> None:
    """#41: admission yields a canonical run_id, and the /v1/tasks receipt
    must carry it back — the UI's run links and the operator's run queries
    both key off this field, so dropping it severs the mission-to-Run spine."""
    import routes.missions as missions_routes

    engine = _CapturingEngine()
    monkeypatch.setattr(missions_routes, "get_engine", lambda: engine)

    r = admin_client.post("/v1/tasks", json={"name": "Ship it"})

    assert r.status_code == 200
    assert r.json()["run_id"] == "run-canonical-1"


def test_mission_creation_is_audited_to_the_authenticated_principal(
    admin_client, monkeypatch
) -> None:
    """#41 provenance: the audit trail names the human who submitted the
    work, not a literal "system" — workspace scoping and later forensic
    queries both depend on the actor being the authenticated principal."""
    import routes.missions as missions_routes
    import stores

    engine = _CapturingEngine()
    monkeypatch.setattr(missions_routes, "get_engine", lambda: engine)
    before = set(stores.audit_log.keys())

    r = admin_client.post("/v1/tasks", json={"name": "Ship it"})

    assert r.status_code == 200
    new_keys = stores.audit_log.keys() - before
    creates = [
        stores.audit_log[k] for k in new_keys if stores.audit_log[k]["action"] == "mission_create"
    ]
    assert len(creates) == 1
    assert creates[0]["actor"] == "admin"
    assert creates[0]["target"] == "task-1"


def test_mission_creation_on_the_in_memory_fallback_is_audited_to_the_principal(
    admin_client, monkeypatch
) -> None:
    """#41 provenance holds on the engine-less fallback path too: when no
    engine is configured the route still mints a mission into the in-memory
    stores, and that receipt's audit entry must name the authenticated
    principal — falling back to a literal "system" actor here would leave the
    unconfigured tier's missions unattributable, exactly what the engine-path
    test above forbids."""
    import routes.missions as missions_routes
    import stores

    class _UnconfiguredEngine:
        is_configured = False
        _backend = None

    monkeypatch.setattr(missions_routes, "get_engine", lambda: _UnconfiguredEngine())
    before = set(stores.audit_log.keys())

    r = admin_client.post("/v1/tasks", json={"name": "Ship it"})

    assert r.status_code == 200
    mission = r.json()
    assert mission["id"]
    assert mission["status"] == "pending"
    new_keys = stores.audit_log.keys() - before
    creates = [
        stores.audit_log[k] for k in new_keys if stores.audit_log[k]["action"] == "mission_create"
    ]
    assert len(creates) == 1
    assert creates[0]["actor"] == "admin"
    assert creates[0]["target"] == mission["id"]


# --- work items (POST /v1/work-items/{id}/confirm) ------------------------


def _ready_draft(client, ws_id: str) -> str:
    r = client.post(
        f"/v1/work-items/suggest?workspace_id={ws_id}",
        json={"work_type": "epic", "reason": "test"},
    )
    assert r.status_code == 200
    draft_id = r.json()["draft"]["id"]
    client.post(
        f"/v1/work-items/{draft_id}/clarify",
        json={
            "answers": {
                "summary": "Do the thing",
                "description": "Because reasons",
                "parent_key": "X-1",
            }
        },
    )
    return draft_id


def test_a_draft_cannot_be_suggested_without_a_workspace(admin_client) -> None:
    """The one #158 behaviour #129 changed, and deliberately.

    An unscoped draft used to be legal, and its confirmation submitted with
    `workspace_id=None`. There is no roster to resolve its agent against, so
    what it produced was a Run naming an agent from a global fleet the
    deployment-wide POC flag synthesised. With that flag gone the draft has
    to name a workspace up front. `/v1/tasks` is untouched -- an unscoped
    *task* submission is still legal and still names the default explicitly.
    """
    r = admin_client.post("/v1/work-items/suggest", json={"work_type": "epic", "reason": "test"})

    assert r.status_code == 404


# --- the backend that cannot honour a Workspace ---------------------------


async def test_the_http_backend_names_the_workspace_without_a_scope_key(monkeypatch) -> None:
    """Membership on maistro-server is the proof; Hive no longer signs the id."""
    import adapters.task_backend as backend_mod

    from maistro.tasks.http_contract import WORKSPACE_ID_HEADER
    from maistro.tasks.models import TaskCreate

    seen: dict[str, str] = {}

    class _Response:
        status_code = 202

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "task": {
                    "task_id": "t-1",
                    "status": "queued",
                    "description": "d",
                    "workspace": "/tmp/maistro-workspace",  # nosec B108
                    "tier": 2,
                    "created_at": "2026-01-01T00:00:00Z",
                }
            }

    class _Client:
        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def post(self, url: str, **kwargs: Any) -> _Response:
            seen.update(kwargs["headers"])
            return _Response()

    monkeypatch.setattr(backend_mod, "shared_client", lambda **kw: _Client())
    backend = backend_mod.MaistroServerTaskBackend(base_url="http://tasks.invalid", api_key=None)
    record = await backend.submit(
        TaskCreate(description="d"), user_id="u", workspace_id="w-alpha"
    )
    assert record.id == "t-1"
    assert seen[WORKSPACE_ID_HEADER] == "w-alpha"


async def test_the_http_backend_still_accepts_an_unscoped_submission(monkeypatch) -> None:
    """And the refusal must not have cost the default path anything."""
    import adapters.task_backend as backend_mod

    from maistro.tasks.models import TaskCreate

    posted: dict[str, Any] = {}

    class _Response:
        status_code = 202

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "task": {
                    "task_id": "t-1",
                    "status": "queued",
                    "description": "d",
                    # nosec B108 — the API contract's workspace mount root, not a
                    # temp file this test creates.
                    "workspace": "/tmp/maistro-workspace",  # nosec B108
                    "tier": 2,
                    "created_at": "2026-01-01T00:00:00Z",
                }
            }

    class _Client:
        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def post(self, url: str, **kwargs: Any) -> _Response:
            posted["url"] = url
            return _Response()

    monkeypatch.setattr(backend_mod, "shared_client", lambda **kw: _Client())
    backend = backend_mod.MaistroServerTaskBackend(
        base_url="http://tasks.invalid", api_key=None, delegation_key="test-delegation"
    )

    rec = await backend.submit(TaskCreate(description="d"), user_id="u")

    assert rec.id == "t-1"
    assert posted["url"].endswith("/tasks")


# --- request correlation (#1063) -------------------------------------------


class _FakeResponse:
    status_code = 202

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {
            "task": {
                "task_id": "t-1",
                "status": "queued",
                "description": "d",
                "workspace": "/tmp/maistro-workspace",  # nosec B108
                "tier": 2,
                "created_at": "2026-01-01T00:00:00Z",
            }
        }


class _CapturingClient:
    def __init__(self, sink: dict[str, Any]) -> None:
        self._sink = sink

    async def __aenter__(self) -> _CapturingClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self._sink["headers"] = kwargs.get("headers", {})
        return _FakeResponse()


async def test_the_http_backend_forwards_the_bound_request_id(monkeypatch) -> None:
    """Correlation metadata only, never authorization/scope (#1063): the id
    RequestIDMiddleware already bound reaches maistro-server's own
    RequestIDMiddleware unsigned, the same way it reaches this process's logs."""
    import adapters.task_backend as backend_mod

    from maistro.observability.correlation import bind_execution_context
    from maistro.tasks.models import TaskCreate

    sink: dict[str, Any] = {}
    monkeypatch.setattr(backend_mod, "shared_client", lambda **kw: _CapturingClient(sink))
    backend = backend_mod.MaistroServerTaskBackend(
        base_url="http://tasks.invalid", api_key=None, delegation_key="test-delegation"
    )

    with bind_execution_context(request_id="req-abc123"):
        await backend.submit(TaskCreate(description="d"), user_id="u")

    assert sink["headers"]["X-Request-ID"] == "req-abc123"


async def test_the_http_backend_omits_the_header_with_no_request_in_scope(monkeypatch) -> None:
    """No fabricated id: a caller outside any bound execution (a background
    job that has not minted its own correlation root) sends nothing rather
    than inventing a value maistro-server would treat as a real client id."""
    import adapters.task_backend as backend_mod

    from maistro.tasks.models import TaskCreate

    sink: dict[str, Any] = {}
    monkeypatch.setattr(backend_mod, "shared_client", lambda **kw: _CapturingClient(sink))
    backend = backend_mod.MaistroServerTaskBackend(
        base_url="http://tasks.invalid", api_key=None, delegation_key="test-delegation"
    )

    await backend.submit(TaskCreate(description="d"), user_id="u")

    assert "X-Request-ID" not in sink["headers"]


# --- review findings ------------------------------------------------------


def test_confirm_preserves_the_scope_where_the_draft_was_suggested(admin_client) -> None:
    """Confirmation preserves the draft scope without reviving PM execution."""
    ws_id = _create_workspace(admin_client)
    draft_id = _ready_draft(admin_client, ws_id)

    r = admin_client.post(f"/v1/work-items/{draft_id}/confirm")

    assert r.status_code == 200
    assert r.json()["draft"]["project_id"] == ws_id
    assert r.json()["task_id"] is None
    assert "retired" in r.json()["execution_note"].lower()


def test_confirm_refuses_a_workspace_the_draft_was_not_suggested_under(admin_client) -> None:
    first = _create_workspace(admin_client)
    second = _create_workspace(admin_client)
    draft_id = _ready_draft(admin_client, first)

    r = admin_client.post(f"/v1/work-items/{draft_id}/confirm?workspace_id={second}")

    assert r.status_code == 409


def test_confirm_refuses_a_non_member_before_the_pm_gate(
    authed_client, admin_client, monkeypatch
) -> None:
    """403, not the 404 the capability gate would have answered first."""
    ws_id = _create_workspace(admin_client)

    r = authed_client.post(f"/v1/work-items/does-not-matter/confirm?workspace_id={ws_id}")

    assert r.status_code == 403


async def test_the_http_backend_does_not_send_a_delegation_envelope(monkeypatch) -> None:
    """Users authenticate to maistro-server; Hive no longer signs an envelope."""
    import adapters.task_backend as backend_mod

    from maistro.tasks.http_contract import DELEGATION_HEADER

    monkeypatch.delenv("MAISTRO_DELEGATION_KEY", raising=False)
    backend = backend_mod.MaistroServerTaskBackend(
        base_url="http://tasks.invalid", api_key="k", delegation_key=None
    )

    headers = backend._headers(user_id="alice")
    assert DELEGATION_HEADER not in headers
    assert headers["Authorization"] == "Bearer k"


def test_the_http_backend_refuses_an_empty_service_principal(monkeypatch) -> None:
    """The service claim is half of every delegation; it cannot be blank."""
    import adapters.task_backend as backend_mod

    monkeypatch.setattr(backend_mod, "MAISTRO_SERVICE_PRINCIPAL", "conductor", raising=False)
    monkeypatch.setenv("MAISTRO_SERVICE_PRINCIPAL", "   ")

    with pytest.raises(ValueError, match="MAISTRO_SERVICE_PRINCIPAL"):
        backend_mod.MaistroServerTaskBackend(
            base_url="http://tasks.invalid", api_key="k", service_principal="  "
        )


async def test_the_local_backend_refuses_a_cancel_of_someone_elses_task() -> None:
    """The local backend scopes cancel exactly like the HTTP one does."""
    from adapters.task_backend import LocalTaskBackend

    from maistro.tasks.models import TaskCreate

    backend = LocalTaskBackend(executor=lambda task: None)
    record = await backend.submit(TaskCreate(description="d"), user_id="alice")

    assert await backend.cancel(record.id, user_id="bob") is False
    assert await backend.cancel(record.id, user_id="alice") is True


async def test_the_local_backend_yields_no_events_for_a_foreign_task() -> None:
    from adapters.task_backend import LocalTaskBackend

    from maistro.tasks.models import TaskCreate

    backend = LocalTaskBackend(executor=lambda task: None)
    await backend.submit(TaskCreate(description="d"), user_id="alice")

    events = [event async for event in backend.iter_events("missing-task", user_id="alice")]

    assert events == []
