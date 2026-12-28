"""POST /tasks honors explicit Workspace scope across the HTTP boundary (#234)."""

from __future__ import annotations

import aiosqlite
import pytest
from _identity_test_support import install_user_store
from httpx import ASGITransport, AsyncClient

from maistro.config.settings import get_settings
from maistro.observability.middleware import REQUEST_ID_HEADER
from maistro.runs.model import RunStatus
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.runs.wiring import wire_execution_spine
from maistro.tasks import queue as queue_module
from maistro.tasks.http_contract import (
    DELEGATION_HEADER,
    WORKSPACE_ID_HEADER,
    WORKSPACE_SCOPE_SIGNATURE_HEADER,
    sign_delegation_context,
    sign_workspace_scope,
)
from maistro.tasks.queue import configure_task_queue
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api.runs import configure_run_boundary, configure_run_store
from maistro_server.main import app

TASK_WORKSPACE = "/tmp/maistro-workspace/test"  # nosec B108 -- API contract fixture
SCOPE_KEY = "test-only-workspace-scope-key"
DELEGATION_KEY = "test-only-task-delegation-key"


@pytest.fixture
async def durable_spine(tmp_path, monkeypatch):
    """Wire /tasks to the SQLite canonical stores used by durable deployments."""
    previous = queue_module._queue
    queue_module._queue = None
    monkeypatch.setenv("WORKSPACE_SCOPE_KEY", SCOPE_KEY)
    conn = await aiosqlite.connect(tmp_path / "spine.db")
    (
        scope_store,
        run_store,
        admitter,
        _templates,
        _schedules,
        _continuations,
    ) = await wire_execution_spine(conn, workspace_id="default")
    # Route visibility is Workspace membership (#1152, owner decision
    # 2026-09-23): alice and bob are members; carol is nobody.
    workspaces = InMemoryWorkspaceStore(project_store=scope_store)
    await workspaces.create(creator_user_id="dev", name="default", workspace_id="default")
    for member in ("alice", "bob"):
        await workspaces.set_membership("default", user_id=member, role=WorkspaceRole.MEMBER)
    configure_task_queue(admitter=admitter)
    configure_run_store(run_store)
    configure_run_boundary(RunStoreBoundary(run_store, workspaces, scope_store))
    try:
        yield scope_store, run_store
    finally:
        configure_run_store(None)
        configure_run_boundary(None)
        queue_module._queue = previous
        await conn.close()


@pytest.fixture
async def client():
    """Exercise the real ASGI route on the same loop as the durable SQLite spine."""
    install_user_store(app)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as test_client:
        yield test_client


def _scope_headers(workspace_id: str) -> dict[str, str]:
    return {
        WORKSPACE_ID_HEADER: workspace_id,
        WORKSPACE_SCOPE_SIGNATURE_HEADER: sign_workspace_scope(workspace_id, SCOPE_KEY),
    }


def _delegation_headers(user_id: str) -> dict[str, str]:
    return {
        "Authorization": "Bearer service-secret",
        DELEGATION_HEADER: sign_delegation_context(
            service_principal="conductor",
            originating_principal=user_id,
            key=DELEGATION_KEY,
        ),
    }


async def test_delegated_users_keep_distinct_task_and_run_ownership(
    durable_spine, client: AsyncClient, monkeypatch
) -> None:
    """The shared service credential cannot collapse Alice and Bob."""
    _scope_store, run_store = durable_spine
    monkeypatch.setenv("API_KEYS", '["conductor:service-secret"]')
    monkeypatch.setenv("TASK_DELEGATION_KEY", DELEGATION_KEY)
    # The durable-spine wiring reads settings (#1182 concurrency limits),
    # which freezes the pre-test snapshot; drop it so the request sees the
    # service credential this test just pinned.
    get_settings.cache_clear()

    alice = await client.post(
        "/tasks",
        headers=_delegation_headers("alice"),
        json={
            "description": "Alice task",
            "workspace": TASK_WORKSPACE,
            "user_id": "mallory",
        },
    )
    bob = await client.post(
        "/tasks",
        headers=_delegation_headers("bob"),
        json={"description": "Bob task", "workspace": TASK_WORKSPACE},
    )

    assert alice.status_code == 202
    assert bob.status_code == 202
    alice_body = alice.json()
    bob_body = bob.json()
    assert alice_body["task"]["user_id"] == "alice"
    assert bob_body["task"]["user_id"] == "bob"
    assert alice_body["task"]["service_principal_id"] == "conductor"
    assert bob_body["task"]["service_principal_id"] == "conductor"

    alice_run = await run_store.get_run(alice_body["run_id"])
    bob_run = await run_store.get_run(bob_body["run_id"])
    assert alice_run is not None and bob_run is not None
    assert alice_run.actor_principal_id == "alice"
    assert bob_run.actor_principal_id == "bob"
    assert alice_run.provenance["service_principal_id"] == "conductor"
    assert bob_run.provenance["service_principal_id"] == "conductor"
    assert alice_run.provenance["delegation_id"] == alice_body["task"]["delegation_id"]
    assert bob_run.provenance["delegation_id"] == bob_body["task"]["delegation_id"]

    own = await client.get(f"/tasks/{alice_body['task_id']}", headers=_delegation_headers("alice"))
    cross = await client.get(f"/tasks/{alice_body['task_id']}", headers=_delegation_headers("bob"))
    assert own.status_code == 200
    assert cross.status_code == 404

    own_run = await client.get(
        f"/runs/{alice_body['run_id']}", headers=_delegation_headers("alice")
    )
    # Owner decision 2026-09-23 (#1152): Run visibility is Workspace
    # membership. Bob is a member of the same Workspace, so he reads Alice's
    # Run even though she initiated it; the initiating principal is
    # provenance, not a gate. Carol is not a member and is refused exactly
    # like a missing id.
    member_run = await client.get(
        f"/runs/{alice_body['run_id']}", headers=_delegation_headers("bob")
    )
    outsider_run = await client.get(
        f"/runs/{alice_body['run_id']}", headers=_delegation_headers("carol")
    )
    assert own_run.status_code == 200
    assert own_run.json()["provenance"]["service_principal_id"] == "conductor"
    assert member_run.status_code == 200
    assert member_run.json()["run_id"] == alice_body["run_id"]
    assert outsider_run.status_code == 404
    missing_run = await client.get("/runs/no-such-run", headers=_delegation_headers("carol"))
    assert missing_run.status_code == 404
    # Word-for-word the same refusal (modulo the per-request id): an outsider
    # learns nothing about existence.
    assert missing_run.json()["error"]["message"] == outsider_run.json()["error"]["message"]
    assert missing_run.json()["error"]["type"] == outsider_run.json()["error"]["type"]
    cross_cancel = await client.delete(
        f"/tasks/{alice_body['task_id']}", headers=_delegation_headers("bob")
    )
    assert cross_cancel.status_code == 404


async def test_cancel_stays_with_the_initiator_or_an_administrator(
    durable_spine, client: AsyncClient, monkeypatch
) -> None:
    """View-level Workspace membership admits reads, never lifecycle mutation.

    Bob reads Alice's Run as an ordinary member, yet cancelling it would let a
    peer terminate work they did not start, so it is refused with the same 404
    the read seam answers. The initiating principal suffices without any
    elevated role, and a Workspace administrator (who never initiated) also
    suffices.
    """
    _scope_store, run_store = durable_spine
    monkeypatch.setenv("API_KEYS", '["conductor:service-secret"]')
    monkeypatch.setenv("TASK_DELEGATION_KEY", DELEGATION_KEY)
    get_settings.cache_clear()

    alice = await client.post(
        "/tasks",
        headers=_delegation_headers("alice"),
        json={"description": "Alice task", "workspace": TASK_WORKSPACE},
    )
    member_run = await client.post(
        "/tasks",
        headers=_delegation_headers("bob"),
        json={"description": "Bob task", "workspace": TASK_WORKSPACE},
    )
    assert alice.status_code == 202 and member_run.status_code == 202
    alice_run_id = alice.json()["run_id"]
    bob_run_id = member_run.json()["run_id"]

    peer_cancel = await client.post(
        f"/runs/{alice_run_id}/cancel", headers=_delegation_headers("bob")
    )
    assert peer_cancel.status_code == 404
    persisted = await run_store.get_run(alice_run_id)
    assert persisted is not None and persisted.status is not RunStatus.CANCELLED

    initiator_cancel = await client.post(
        f"/runs/{alice_run_id}/cancel", headers=_delegation_headers("alice")
    )
    assert initiator_cancel.status_code == 200
    assert initiator_cancel.json()["status"] == "cancelled"

    # The Workspace's creator ("dev") is its owner: an administrator who did
    # not initiate Bob's Run may still cancel it.
    admin_cancel = await client.post(
        f"/runs/{bob_run_id}/cancel", headers=_delegation_headers("dev")
    )
    assert admin_cancel.status_code == 200
    assert admin_cancel.json()["status"] == "cancelled"


async def test_a_forged_originating_principal_is_rejected(
    durable_spine, client: AsyncClient, monkeypatch
) -> None:
    del durable_spine
    monkeypatch.setenv("API_KEYS", '["conductor:service-secret"]')
    monkeypatch.setenv("TASK_DELEGATION_KEY", DELEGATION_KEY)
    get_settings.cache_clear()
    forged = sign_delegation_context(
        service_principal="other-service",
        originating_principal="alice",
        key=DELEGATION_KEY,
    )

    response = await client.post(
        "/tasks",
        headers={"Authorization": "Bearer service-secret", DELEGATION_HEADER: forged},
        json={"description": "must not admit", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 403


def test_delegation_without_an_authenticated_principal_is_refused() -> None:
    """A delegation envelope is only ever evidence *about* a service caller;
    with no authenticated caller there is nothing for it to match, so the
    shared resolver refuses rather than trusting the envelope alone."""
    from fastapi import HTTPException

    from maistro_server.api.delegation import resolve_delegated_identity

    with pytest.raises(HTTPException) as excinfo:
        resolve_delegated_identity(None, "any-envelope-at-all")

    assert excinfo.value.status_code == 403


def test_an_unverifiable_delegation_envelope_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A garbage, expired or wrong-key envelope fails closed at the shared
    resolver: 403, not a fall-through to the service credential's identity."""
    from fastapi import HTTPException

    from maistro_server.api.delegation import resolve_delegated_identity
    from maistro_server.api.principal import Principal

    monkeypatch.setenv("TASK_DELEGATION_KEY", DELEGATION_KEY)
    principal = Principal(user_id="conductor", roles=frozenset({"user"}))

    for envelope in (
        "not-an-envelope",
        "eworthy.unsigned",
        sign_delegation_context(
            service_principal="conductor",
            originating_principal="alice",
            key="a-different-key",
        ),
        sign_delegation_context(
            service_principal="conductor",
            originating_principal="alice",
            key=DELEGATION_KEY,
            now=1_000_000,
        ),
    ):
        with pytest.raises(HTTPException) as excinfo:
            resolve_delegated_identity(principal, envelope)
        assert excinfo.value.status_code == 403


async def test_named_workspace_run_resolves_under_that_workspaces_root_project(
    durable_spine, client: AsyncClient
) -> None:
    scope_store, run_store = durable_spine

    response = await client.post(
        "/tasks",
        headers=_scope_headers("workspace-a"),
        json={"description": "ship it", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 202
    run = await run_store.get_run(response.json()["run_id"])
    root = await scope_store.root_for_workspace("workspace-a")
    assert run is not None
    assert run.workspace_id == "workspace-a"
    assert run.project_id == root.project_id


async def test_two_workspace_headers_produce_runs_in_distinct_projects(
    durable_spine, client: AsyncClient
) -> None:
    scope_store, run_store = durable_spine

    first = await client.post(
        "/tasks",
        headers=_scope_headers("workspace-a"),
        json={"description": "first", "workspace": TASK_WORKSPACE},
    )
    second = await client.post(
        "/tasks",
        headers=_scope_headers("workspace-b"),
        json={"description": "second", "workspace": TASK_WORKSPACE},
    )

    assert first.status_code == 202
    assert second.status_code == 202
    first_run = await run_store.get_run(first.json()["run_id"])
    second_run = await run_store.get_run(second.json()["run_id"])
    first_root = await scope_store.root_for_workspace("workspace-a")
    second_root = await scope_store.root_for_workspace("workspace-b")
    assert first_run is not None
    assert second_run is not None
    assert first_run.project_id == first_root.project_id
    assert second_run.project_id == second_root.project_id
    assert first_run.project_id != second_run.project_id


async def test_authenticated_client_cannot_assert_workspace_without_hive_proof(
    durable_spine, client: AsyncClient
) -> None:
    del durable_spine

    response = await client.post(
        "/tasks",
        headers={WORKSPACE_ID_HEADER: "workspace-a"},
        json={"description": "must not admit", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == "Workspace scope assertion is not authorized"
    assert queue_module._queue is not None
    items, _ = queue_module._queue.list_tasks(limit=10)
    assert items == []


async def test_workspace_signature_is_bound_to_the_named_workspace(
    durable_spine, client: AsyncClient
) -> None:
    del durable_spine

    response = await client.post(
        "/tasks",
        headers={
            WORKSPACE_ID_HEADER: "workspace-b",
            WORKSPACE_SCOPE_SIGNATURE_HEADER: sign_workspace_scope("workspace-a", SCOPE_KEY),
        },
        json={"description": "must not admit", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 403
    assert queue_module._queue is not None
    items, _ = queue_module._queue.list_tasks(limit=10)
    assert items == []


async def test_unscoped_submission_keeps_configured_default_workspace(
    durable_spine, client: AsyncClient
) -> None:
    scope_store, run_store = durable_spine

    response = await client.post(
        "/tasks",
        json={"description": "default", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 202
    run = await run_store.get_run(response.json()["run_id"])
    root = await scope_store.root_for_workspace("default")
    assert run is not None
    assert run.workspace_id == "default"
    assert run.project_id == root.project_id


async def test_blank_workspace_header_is_rejected_before_admission(
    durable_spine, client: AsyncClient
) -> None:
    del durable_spine

    response = await client.post(
        "/tasks",
        headers={WORKSPACE_ID_HEADER: " "},
        json={"description": "ship it", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 422
    assert response.json()["error"]["message"] == "Workspace id must be a non-empty string"


async def test_request_id_cannot_assert_workspace_scope(durable_spine, client: AsyncClient) -> None:
    """X-Request-ID is correlation metadata only (#1063), never a scope selector.

    A caller sends a request id equal to a real Workspace id it has no signed
    proof of membership for. Admission must fall through to the configured
    default Workspace exactly as an unscoped request would -- the correlation
    header is not consulted anywhere on the authorization path. The id still
    round-trips onto the Run so the two systems' logs remain correlatable;
    only its power to select scope is what must be absent.
    """
    scope_store, run_store = durable_spine

    response = await client.post(
        "/tasks",
        headers={REQUEST_ID_HEADER: "workspace-a"},
        json={"description": "must not scope via request id", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 202
    run = await run_store.get_run(response.json()["run_id"])
    default_root = await scope_store.root_for_workspace("default")
    assert run is not None
    assert run.workspace_id == "default"
    assert run.project_id == default_root.project_id
    assert run.provenance.get("request_id") == "workspace-a"


async def test_request_id_cannot_impersonate_the_workspace_scope_signature(
    durable_spine, client: AsyncClient
) -> None:
    """A request id shaped like a valid signature still proves nothing.

    The Workspace is asserted, so the request reaches the scope check; the
    only thing that could authorize it is the exact HMAC for "workspace-a",
    and that HMAC is present -- in X-Request-ID. The check reads only the
    dedicated signed header, never the correlation header, so the assertion
    is refused and nothing is admitted.
    """
    del durable_spine

    response = await client.post(
        "/tasks",
        headers={
            WORKSPACE_ID_HEADER: "workspace-a",
            REQUEST_ID_HEADER: sign_workspace_scope("workspace-a", SCOPE_KEY),
        },
        json={"description": "must not scope via request id", "workspace": TASK_WORKSPACE},
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == "Workspace scope assertion is not authorized"
    assert queue_module._queue is not None
    items, _ = queue_module._queue.list_tasks(limit=10)
    assert items == []
