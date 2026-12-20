"""#2315 — the task acceptance policy denial surfaces as HTTP 403 on /tasks.

The queue raises :class:`TaskPolicyDenied` before any claim, receipt or Run
exists; the API translates that into 403 with no task id to return.
"""

from __future__ import annotations

from typing import Any

import pytest
from _identity_test_support import install_user_store
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.config.settings import Settings, get_settings
from maistro.security.task_policy import InMemoryTaskAcceptancePolicy
from maistro.tasks.models import TaskResponse
from maistro.tasks.queue import TaskQueue, get_task_queue
from maistro_server.api.tasks import router as tasks_router


@pytest.fixture()
def client() -> TestClient:
    policy = InMemoryTaskAcceptancePolicy()
    # With auth disabled the effective owner is the ``dev`` sentinel — the
    # same precedence the receipt records.
    policy.deny_agent("dev", "deploy-agent")
    queue = TaskQueue(acceptance_policy=policy)
    app = FastAPI()
    install_user_store(app)
    app.include_router(tasks_router)
    app.dependency_overrides[get_settings] = lambda: Settings(require_auth=False)
    app.dependency_overrides[get_task_queue] = lambda: queue
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_denied_pair_answers_403_without_admitting(client: TestClient) -> None:
    response = client.post(
        "/tasks",
        json={"description": "ship it", "agent_id": "deploy-agent"},
    )
    assert response.status_code == 403
    body: dict[str, Any] = response.json()
    assert "deploy-agent" in body["detail"]


def test_other_pairs_still_admit_202(client: TestClient) -> None:
    response = client.post(
        "/tasks",
        json={"description": "fine", "agent_id": "build-agent"},
    )
    assert response.status_code == 202
    assert TaskResponse.model_validate(response.json()["task"]).status.value == "queued"
