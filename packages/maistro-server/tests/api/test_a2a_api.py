"""Inbound A2A admission stays closed until cross-installation delegation (#3337)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from maistro.runs.wiring import wire_execution_spine
from maistro_server.api import a2a
from maistro_server.main import app


def _client() -> TestClient:
    return TestClient(app)


async def test_inbound_a2a_create_is_unavailable() -> None:
    (
        scope_store,
        run_store,
        _admitter,
        _templates,
        _schedules,
        _continuations,
    ) = await wire_execution_spine(None, workspace_id="a2a-workspace")
    a2a.configure_a2a_admission(
        run_store,
        scope_store,
        workspace_id="a2a-workspace",
    )
    client = _client()
    try:
        payload = {
            "agent_id": "researcher",
            "messages": [{"role": "user", "content": "research X"}],
            "idempotency_key": "agent.delegate_remote:a2a-effect",
        }
        refused = client.post("/a2a/tasks/create", json=payload)
        assert refused.status_code == 503
        assert "cross-installation delegation is unavailable" in refused.json()["error"]["message"]
        assert await run_store.find_run_by_effect(payload["idempotency_key"]) is None
    finally:
        a2a.configure_a2a_admission(None, None)


def test_unconfigured_admission_is_a_503_never_a_false_admission() -> None:
    a2a.configure_a2a_admission(None, None)
    client = _client()
    try:
        refused = client.post(
            "/a2a/tasks/create",
            json={
                "agent_id": "researcher",
                "messages": [{"role": "user", "content": "research X"}],
                "idempotency_key": "agent.delegate_remote:unconfigured",
            },
        )
        assert refused.status_code == 503

        receipt = client.get("/a2a/tasks/by-idempotency-key/agent.delegate_remote:unconfigured")
        assert receipt.status_code == 503
    finally:
        a2a.configure_a2a_admission(None, None)
