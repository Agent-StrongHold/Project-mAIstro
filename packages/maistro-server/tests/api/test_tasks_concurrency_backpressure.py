"""POST /tasks answers a full active-root-Run ceiling with 429, not 500 (#860 F9).

``RunConcurrencyExceeded`` is governed admission backpressure (#1182): the
ceiling is full, nothing about the request is wrong, and the identical request
becomes admissible once a slot frees.

The contract proven here, on the exact wiring production uses (router through
the process queue singleton onto a real Run spine, no runner started so
admitted Runs stay QUEUED and hold their slots):

- submissions within the baseline ceiling answer 202;
- a submission exceeding the per-principal ceiling answers **429** with a
  ``Retry-After`` header;
- a different principal is not punished for another principal's full ceiling;
- a later submission succeeds once a slot frees (backpressure is not latched).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from _identity_test_support import install_user_store
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.config.settings import Settings, get_settings
from maistro.runs.concurrency import RunConcurrencyLimits
from maistro.runs.model import RunStatus
from maistro.runs.wiring import wire_execution_spine
from maistro.tasks import queue as queue_module
from maistro.tasks.idempotency import InMemoryTaskIdempotencyStore
from maistro.tasks.queue import TaskQueue, configure_task_queue
from maistro_server.api.tasks import router as tasks_router

WORKSPACE = "/tmp/maistro-workspace/test"  # nosec B108 — API contract, gated by the route


@pytest.fixture
async def wired() -> AsyncIterator[tuple[TaskQueue, Any, FastAPI]]:
    """Real execution spine + real task router with a tight ceiling."""
    previous = queue_module._queue
    queue_module._queue = None
    (
        _scope_store,
        run_store,
        admitter,
        _templates,
        _schedules,
        _continuations,
    ) = await wire_execution_spine(None, workspace_id="test-workspace")
    run_store._concurrency_limits = RunConcurrencyLimits(per_principal=2, per_workspace=8)
    queue = configure_task_queue(
        admitter=admitter, idempotency_store=InMemoryTaskIdempotencyStore()
    )
    app = FastAPI()
    install_user_store(app)
    app.include_router(tasks_router)
    app.dependency_overrides[get_settings] = lambda: Settings(
        api_keys=["alice:alice-secret", "bob:bob-secret"]
    )
    try:
        yield queue, run_store, app
    finally:
        queue_module._queue = previous


def _submit(client: TestClient, description: str, token: str = "alice-secret") -> Any:
    return client.post(
        "/tasks",
        json={"description": description, "workspace": WORKSPACE},
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.anyio
async def test_full_ceiling_answers_429_with_retry_after(
    wired: tuple[TaskQueue, Any, FastAPI],
) -> None:
    queue, run_store, app = wired
    with TestClient(app) as client:
        first = _submit(client, "ceiling filler 1")
        assert first.status_code == 202, first.text
        second = _submit(client, "ceiling filler 2")
        assert second.status_code == 202, second.text

        refused = _submit(client, "one over the principal ceiling")
        assert refused.status_code == 429, refused.text
        assert "Retry-After" in refused.headers
        assert "active runs" in refused.json()["detail"].lower()

        other = _submit(client, "other principal", token="bob-secret")
        assert other.status_code == 202, other.text

        victim = next(
            r
            for r in run_store._runs.values()
            if r.status == RunStatus.QUEUED and r.actor_principal_id is not None
        )
        await run_store.transition_run(victim.run_id, RunStatus.CANCELLED)
        retried = _submit(client, "admissible again after a slot freed")
        assert retried.status_code == 202, retried.text
        assert queue is not None
