"""End-to-end Canvas package proof for canonical generation execution (#735)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import count
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from canvas_testing.job_store_contract import InMemoryJobStore
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import model as run_model
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.store import InMemoryRunStore, RunIntegrityError
from maistro_canvas.canvas.canonical_execution import (
    CanvasCanonicalExecution,
    canonical_run_id,
    correlate_run,
)
from maistro_canvas.canvas.composition import build_canvas_router, build_canvas_runtime
from maistro_canvas.canvas.executor import CanvasExecutor
from maistro_canvas.canvas.runner import LEASE_EXPIRED_MESSAGE, CanvasJobRunner
from maistro_canvas.protocols import ImageData
from maistro_canvas.types import (
    CanvasRecord,
    GenerationJobRecord,
    JobAction,
    JobStatus,
    LayerRecord,
)

pytestmark = pytest.mark.asyncio

_TEST_ACTOR = "user-1"


class _CanvasStore:
    #: The one org this deployment's rows belong to (#857).
    ORG = "org-1"

    def __init__(self) -> None:
        self.canvas = CanvasRecord(
            id="canvas-1", name="Canvas", width=64, height=64, org_id=self.ORG
        )
        self.layer = LayerRecord(
            id="layer-1",
            canvas_id=self.canvas.id,
            name="Background",
            layer_type="background",
        )
        self.jobs: dict[str, GenerationJobRecord] = {}
        self.fail_create = False
        self.reaped: list[GenerationJobRecord] = []

    async def get_canvas(self, canvas_id: str, *, org_id: str) -> CanvasRecord | None:
        if org_id != self.ORG:
            return None
        return self.canvas if canvas_id == self.canvas.id else None

    async def get_layer(self, layer_id: str, *, org_id: str) -> LayerRecord | None:
        if org_id != self.ORG:
            return None
        return self.layer if layer_id == self.layer.id else None

    async def active_job_for_layer(
        self, layer_id: str, *, org_id: str
    ) -> GenerationJobRecord | None:
        return next(
            (
                job
                for job in self.jobs.values()
                if job.layer_id == layer_id and job.status in {JobStatus.PENDING, JobStatus.RUNNING}
            ),
            None,
        )

    async def create_job(self, job: GenerationJobRecord, *, org_id: str) -> GenerationJobRecord:
        if self.fail_create:
            raise RuntimeError("receipt store unavailable")
        self.jobs[job.id] = job
        return job

    async def get_job(self, job_id: str, *, org_id: str) -> GenerationJobRecord | None:
        return self.jobs.get(job_id)

    async def update_job(
        self,
        job: GenerationJobRecord,
        *,
        org_id: str,
        expected_leased_by: str | None = None,
        expected_attempts: int | None = None,
        expected_status: str | None = None,
    ) -> GenerationJobRecord:
        current = self.jobs.get(job.id)
        if current is not None and current is not job:
            fences = {
                "leased_by": expected_leased_by,
                "attempts": expected_attempts,
                "status": expected_status,
            }
            for field, expected in fences.items():
                if expected is not None and getattr(current, field) != expected:
                    from maistro_canvas.types import JobLeaseLostError

                    raise JobLeaseLostError(
                        f"job {job.id!r} fenced write refused: {field}={expected!r}"
                    )
        self.jobs[job.id] = job
        return job

    async def renew_lease(
        self,
        job_id: str,
        worker_id: str,
        lease_seconds: int,
        *,
        expected_attempts: int | None = None,
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.leased_by != worker_id or job.status != JobStatus.RUNNING:
            return False
        if expected_attempts is not None and job.attempts != expected_attempts:
            return False
        job.lease_expires_at = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        return True

    async def claim_next_pending(
        self,
        worker_id: str,
        lease_seconds: int,
    ) -> GenerationJobRecord | None:
        job = next((item for item in self.jobs.values() if item.status == JobStatus.PENDING), None)
        if job is None:
            return None
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.leased_by = worker_id
        job.lease_expires_at = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        return job

    async def reap_expired_leases(self) -> list[GenerationJobRecord]:
        return list(self.reaped)


class _RecoveryCanvasStore(InMemoryJobStore):
    """Production-like detached/CAS job rows plus the executor's scoped reads."""

    async def get_canvas(self, canvas_id: str, *, org_id: str) -> CanvasRecord | None:
        canvas = self._canvases.get(canvas_id)
        return replace(canvas) if canvas is not None and canvas.org_id == org_id else None

    async def get_layer(self, layer_id: str, *, org_id: str) -> LayerRecord | None:
        layer = self._layers.get(layer_id)
        if layer is None or await self.get_canvas(layer.canvas_id, org_id=org_id) is None:
            return None
        return replace(layer)


class _ImageClient:
    async def generate(self, **_kwargs: object) -> list[ImageData]:
        return [ImageData(width=64, height=64, url="image://generated")]

    async def refine(self, **_kwargs: object) -> ImageData:
        return ImageData(width=64, height=64, url="image://refined")


class _CountingImageClient(_ImageClient):
    def __init__(self) -> None:
        self.generate_calls = 0

    async def generate(self, **kwargs: object) -> list[ImageData]:
        self.generate_calls += 1
        return await super().generate(**kwargs)


class _FailThenSucceedImageClient(_ImageClient):
    def __init__(self) -> None:
        self.generate_calls = 0

    async def generate(self, **kwargs: object) -> list[ImageData]:
        self.generate_calls += 1
        if self.generate_calls == 1:
            raise RuntimeError("503 provider body contains credential=secret")
        return await super().generate(**kwargs)


class _Registry:
    def is_registered(self, model_id: str) -> bool:
        return model_id == "draft-model"

    def get_default_draft(self) -> str:
        return "draft-model"


class _Warden:
    async def scan_prompt(self, _prompt: str) -> str:
        return "ALLOW"


class _CanonicalStub:
    def __init__(self) -> None:
        self.cancelled: list[str] = []
        self.failed: list[tuple[str, str]] = []

    async def admit(self, **_kwargs: object) -> str:
        return "run-stub"

    async def cancel(self, run_id: str) -> None:
        self.cancelled.append(run_id)

    async def fail(self, run_id: str, error: str) -> None:
        self.failed.append((run_id, error))

    async def execute_stage(
        self,
        _run_id: str,
        _stage: str,
        operation: Any,
    ) -> Any:
        return await operation()


class _FailingRunnerExecutor:
    canonical_enabled = True

    def __init__(self, *, with_terminal_hook: bool = True) -> None:
        self.with_terminal_hook = with_terminal_hook
        self.failures: list[str] = []

    async def _execute_claimed(self, _job: GenerationJobRecord) -> None:
        raise RuntimeError("provider 503")

    async def fail_job_execution(self, _job: GenerationJobRecord, exc: Exception) -> str:
        if not self.with_terminal_hook:
            raise AssertionError("terminal hook should not be called")
        self.failures.append(str(exc))
        return "Generation failed: provider service temporarily unavailable."


async def test_production_router_factory_admits_and_runs_canonical_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mounted production factory cannot bypass the canonical adapter."""
    monkeypatch.setenv("CANVAS_API_TOKEN", "canvas-test-token")
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    store = _CanvasStore()
    store.ORG = "default"
    store.canvas.org_id = store.ORG
    router = build_canvas_router(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        run_store=runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
        compositor=object(),  # type: ignore[arg-type]
        poll_interval=0.001,
    )
    app = FastAPI()
    app.include_router(router, prefix="/api/canvas")

    with TestClient(
        app,
        raise_server_exceptions=True,
        headers={"Authorization": "Bearer canvas-test-token"},
    ) as client:
        response = client.post(
            "/api/canvas/canvas-1/layers/layer-1/generate",
            json={"prompt": "a safe landscape"},
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        for _ in range(500):
            job = await store.get_job(job_id, org_id=_CanvasStore.ORG)
            if job is not None and job.status == JobStatus.DONE:
                break
            await asyncio.sleep(0.001)
        assert job is not None
        assert job.status == JobStatus.DONE

    job = await store.get_job(job_id, org_id=_CanvasStore.ORG)
    assert job is not None
    run_id = canonical_run_id(job.params)
    assert run_id is not None
    admitted = await runs.get_run(run_id)
    assert admitted is not None
    assert admitted.actor_principal_id == "default"

    assert job is not None
    assert job.status == JobStatus.DONE
    assert job.result_paths == ["image://generated"]
    node_runs = await runs.list_node_runs(run_id)
    assert len(node_runs) == 1
    attempts = await runs.list_attempts(node_runs[0].node_run_id)
    assert len(attempts) == 1
    assert attempts[0].status is AttemptStatus.COMPLETED


async def test_generation_request_and_runner_are_visible_on_canonical_spine() -> None:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    store = _CanvasStore()
    runtime = build_canvas_runtime(
        store=store,
        image_client=_ImageClient(),
        model_registry=_Registry(),
        warden=_Warden(),
        run_store=runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    executor = runtime.executor

    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="a safe landscape",
        actor_principal_id="user-1",
    )
    run_id = canonical_run_id(job.params)
    assert run_id is not None
    admitted = await runs.get_run(run_id)
    assert admitted is not None
    assert admitted.status is RunStatus.QUEUED
    assert admitted.actor_principal_id == "user-1"

    runner = runtime.runner
    assert await runner.tick_once() is True

    receipt = await store.get_job(job.id, org_id=_CanvasStore.ORG)
    assert receipt is not None
    assert receipt.status == JobStatus.DONE
    assert receipt.result_paths == ["image://generated"]
    assert receipt.attempts == 1

    node_runs = await runs.list_node_runs(run_id)
    assert len(node_runs) == 1
    assert node_runs[0].node_id == f"canvas:{job.id}:generate"
    assert node_runs[0].status is RunStatus.COMPLETED
    attempts = await runs.list_attempts(node_runs[0].node_run_id)
    assert [attempt.status for attempt in attempts] == [AttemptStatus.COMPLETED]
    completed = await runs.get_run(run_id)
    assert completed is not None
    assert completed.status is RunStatus.COMPLETED


async def test_cancel_adopts_a_late_completed_canonical_run_instead_of_relabeling() -> None:
    """A lagging receipt must follow a Run that completed underneath it (#735).

    ``cancel`` on the canonical adapter is a durable no-op once the Run is
    terminal, so a receipt still reading RUNNING while the worker completed
    the Run cannot be relabelled CANCELLED: the receipt adopts the Run's
    terminal state through the same projection reconciliation uses.
    """
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,
    )
    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )

    # Real execution: the runner drives the canonical Run to COMPLETED and
    # the receipt to DONE.
    runner = CanvasJobRunner(store=store, executor=executor)
    assert await runner.tick_once() is True
    done = await store.get_job(job.id, org_id=_CanvasStore.ORG)
    assert done is not None
    assert done.status == JobStatus.DONE

    # The lag window: the worker completed the canonical Run but the receipt
    # write has not landed (crash or race). The receipt still reads RUNNING
    # while its bound Run is already COMPLETED.
    lagging = replace(done, status=JobStatus.RUNNING, completed_at=None)
    store.jobs[job.id] = lagging

    cancelled = await executor.cancel_job(job.id, org_id=_CanvasStore.ORG)

    assert cancelled.status == JobStatus.DONE
    assert cancelled.result_paths == ["image://generated"]
    assert cancelled.completed_at is not None
    assert cancelled.error_message is None
    completed = await runs.get_run(canonical_run_id(job.params))
    assert completed is not None
    assert completed.status is RunStatus.COMPLETED


async def test_cancel_adopts_a_late_failed_canonical_run_instead_of_relabeling() -> None:
    """A lagging receipt must follow a Run that failed underneath it (#735).

    The same lag window with the canonical Run already FAILED: the receipt
    adopts the canonical failure (and its error), not a fabricated CANCELLED.
    """
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,
    )
    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )

    # The worker's provider failed terminally: the canonical Run is FAILED
    # while the receipt write has not landed (the lag window).
    await executor.fail_job_execution(job, RuntimeError("provider 503 body"))
    failed_run = await runs.get_run(canonical_run_id(job.params))
    assert failed_run is not None
    assert failed_run.status is RunStatus.FAILED

    cancelled = await executor.cancel_job(job.id, org_id=_CanvasStore.ORG)

    assert cancelled.status == JobStatus.FAILED
    assert cancelled.error_message == failed_run.error
    assert cancelled.completed_at is not None
    # The failure projection must not have relabelled the receipt CANCELLED
    # over the canonical failure it was bound to.
    assert cancelled.status != JobStatus.CANCELLED


async def test_cancel_adopts_a_failure_that_committed_mid_cancel_instead_of_relabeling() -> None:
    """#2820's opposite interleaving: the reaper's canonical failure commits
    while a user cancel is already in flight — after ``cancel_job``'s
    up-front projection found a still-live Run, before its own receipt
    write. The committed FAILED Run is the winner; the receipt must adopt
    it through the projection rather than relabelling itself CANCELLED over
    it. Only the interleaving is doubled here: the injected reconciliation
    and the cancel are the adapter's real ``fail``/``cancel`` writers.
    """
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,
    )
    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )
    run_id = canonical_run_id(job.params)
    assert run_id is not None

    # The reaper's terminal failure lands exactly inside cancel_job's
    # window: its up-front projection has already read a still-live Run and
    # answered None; the canonical Run terminalizes FAILED before the
    # cancel call (and the receipt write) that follows it.
    original_cancel = canonical.cancel

    async def reaper_failure_wins_mid_cancel(target_run_id: str) -> RunStatus:
        await canonical.fail(target_run_id, LEASE_EXPIRED_MESSAGE)
        return await original_cancel(target_run_id)

    canonical.cancel = reaper_failure_wins_mid_cancel  # type: ignore[method-assign]

    cancelled = await executor.cancel_job(job.id, org_id=_CanvasStore.ORG)

    assert cancelled.status is JobStatus.FAILED, "the receipt must follow the committed winner"
    assert cancelled.error_message == LEASE_EXPIRED_MESSAGE
    assert cancelled.completed_at is not None
    final_run = await runs.get_run(run_id)
    assert final_run is not None
    assert final_run.status is RunStatus.FAILED
    assert final_run.error == LEASE_EXPIRED_MESSAGE


async def test_cancel_job_without_run_correlation_still_cancels() -> None:
    """The compatibility path keeps its own receipt-driven disposition (#735).

    A non-terminal job with no canonical Run correlation has no canonical
    truth to adopt: cancel_job still cancels, and the adapter's projection
    answers None for that receipt so the receipt-driven path stands.
    """
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )

    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="a safe landscape",
        actor_principal_id=_TEST_ACTOR,
    )
    assert canonical_run_id(job.params) is None

    cancelled = await executor.cancel_job(job.id, org_id=_CanvasStore.ORG)

    assert cancelled.status == JobStatus.CANCELLED
    assert cancelled.completed_at is not None
    # The adapter's answer for the same receipt: nothing to adopt.
    assert await canonical.project_receipt(job, store) is None


async def test_cancel_job_on_a_live_running_run_cancels_normally() -> None:
    """A still-RUNNING Run receives the cancel and the receipt follows it (#735).

    The normal path: the terminal projection refuses a live Run, cancel()
    terminalizes it durably, and the receipt keeps its own CANCELLED
    disposition -- not a fabricated terminal adoption, and no error.
    """
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,
    )
    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )
    run_id = canonical_run_id(job.params)
    assert run_id is not None

    # The worker is mid-flight: the Run is RUNNING, nothing terminal yet.
    await runs.transition_run(run_id, RunStatus.RUNNING)

    cancelled = await executor.cancel_job(job.id, org_id=_CanvasStore.ORG)

    assert cancelled.status == JobStatus.CANCELLED
    assert cancelled.completed_at is not None
    assert cancelled.error_message is None
    run = await runs.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.CANCELLED


async def test_provider_retry_keeps_both_sanitised_attempts_inspectable() -> None:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_FailThenSucceedImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,
    )

    job = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )
    job.max_attempts = 2

    runner = CanvasJobRunner(store=store, executor=executor)
    assert await runner.tick_once() is True
    assert job.status == JobStatus.PENDING

    assert await runner.tick_once() is True
    assert job.status == JobStatus.DONE
    assert job.result_paths == ["image://generated"]

    run_id = canonical_run_id(job.params)
    assert run_id is not None
    node_runs = await runs.list_node_runs(run_id)
    assert len(node_runs) == 1
    attempts = await runs.list_attempts(node_runs[0].node_run_id)
    assert [attempt.status for attempt in attempts] == [
        AttemptStatus.FAILED,
        AttemptStatus.COMPLETED,
    ]
    assert attempts[0].error == "Generation failed: provider service temporarily unavailable."
    assert "credential=secret" not in (attempts[0].error or "")


async def test_receipt_persistence_failure_leaves_run_for_durable_reconciliation() -> None:
    store = _CanvasStore()
    store.fail_create = True
    canonical = _CanonicalStub()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,  # type: ignore[arg-type]
    )

    with pytest.raises(RuntimeError, match="receipt store unavailable"):
        await executor.start_job(
            org_id=_CanvasStore.ORG,
            canvas_id="canvas-1",
            layer_id="layer-1",
            action=JobAction.GENERATE,
            prompt="safe",
            actor_principal_id=_TEST_ACTOR,
        )

    # Receipt persistence failure is indistinguishable from process death to
    # the admission protocol; cancelling here would strand the canonical fact.
    assert canonical.cancelled == []


async def test_restart_reconciles_admission_gap_and_idempotent_retry_reuses_run() -> None:
    """A death between the two stores is repaired without a second Run."""
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    canonical = CanvasCanonicalExecution(
        runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    store = _CanvasStore()
    store.fail_create = True
    executor = CanvasExecutor(
        store=store,
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,
    )

    with pytest.raises(RuntimeError, match="receipt store unavailable"):
        await executor.start_job(
            org_id=_CanvasStore.ORG,
            canvas_id="canvas-1",
            layer_id="layer-1",
            action=JobAction.GENERATE,
            prompt="safe",
            idempotency_key="generation-1",
            actor_principal_id=_TEST_ACTOR,
        )
    queued = await runs.list_by_status(RunStatus.QUEUED, limit=10)
    assert len(queued) == 1
    run_id = queued[0].run_id

    # A restarted process has no in-memory admission map. The runner scans the
    # durable canonical source and recreates the receipt before claiming it.
    store.fail_create = False
    runner = CanvasJobRunner(store=store, executor=executor)
    assert await runner.tick_once() is True
    repaired = list(store.jobs.values())
    assert len(repaired) == 1
    assert canonical_run_id(repaired[0].params) == run_id
    assert repaired[0].status == JobStatus.DONE

    # Retrying the same logical operation returns its durable receipt and does
    # not admit a second canonical identity.
    retried = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="generation-1",
        actor_principal_id=_TEST_ACTOR,
    )
    assert retried.id == repaired[0].id
    all_runs = [
        run
        for status in RunStatus
        for run in await runs.list_by_status(status, limit=10)
        if run.provenance.get("admission_source") == "canvas_generation"
    ]
    assert [run.run_id for run in all_runs] == [run_id]


async def test_claimed_job_rejects_missing_or_unbound_canonical_correlation() -> None:
    store = _CanvasStore()
    canonical = _CanonicalStub()
    configured = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,  # type: ignore[arg-type]
    )
    missing = GenerationJobRecord(
        id="job-missing-run",
        layer_id="layer-1",
        canvas_id="canvas-1",
        model_id="draft-model",
        org_id=_CanvasStore.ORG,
    )
    with pytest.raises(RuntimeError, match="no Run correlation"):
        await configured._execute_claimed(missing)
    scopeless = GenerationJobRecord(
        id="job-no-scope",
        layer_id="layer-1",
        canvas_id="canvas-1",
        model_id="draft-model",
    )
    with pytest.raises(RuntimeError, match="no org scope"):
        await configured._execute_claimed(scopeless)
    with pytest.raises(RuntimeError, match="no Run correlation"):
        await configured._execute_stage(missing, "generate", lambda: _async_value([]))

    unbound = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )
    correlated = GenerationJobRecord(
        id="job-unbound",
        layer_id="layer-1",
        canvas_id="canvas-1",
        model_id="draft-model",
        org_id=_CanvasStore.ORG,
    )
    correlate_run(correlated.params, "run-orphan")
    with pytest.raises(RuntimeError, match="no adapter is bound"):
        await unbound._execute_claimed(correlated)
    with pytest.raises(RuntimeError, match="no adapter is bound"):
        await unbound._execute_stage(correlated, "generate", lambda: _async_value([]))
    with pytest.raises(RuntimeError, match="no adapter is bound"):
        await unbound.fail_job_execution(correlated, RuntimeError("503"))
    store.jobs[correlated.id] = correlated
    with pytest.raises(RuntimeError, match="no adapter is bound"):
        await unbound.cancel_job(correlated.id, org_id=_CanvasStore.ORG)


async def test_runner_refuses_real_executor_without_canonical_binding_before_claim() -> None:
    store = _CanvasStore()
    job = GenerationJobRecord(
        id="job-no-binding",
        layer_id="layer-1",
        canvas_id="canvas-1",
        model_id="draft-model",
    )
    store.jobs[job.id] = job
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )
    runner = CanvasJobRunner(store=store, executor=executor)

    with pytest.raises(RuntimeError, match="requires canonical execution binding"):
        await runner.tick_once()

    assert job.attempts == 0
    assert job.status == JobStatus.PENDING


async def test_runner_requeues_then_terminalizes_at_retry_budget() -> None:
    store = _CanvasStore()
    job = GenerationJobRecord(
        id="job-retry-budget",
        layer_id="layer-1",
        canvas_id="canvas-1",
        model_id="draft-model",
        max_attempts=2,
    )
    store.jobs[job.id] = job
    executor = _FailingRunnerExecutor()
    runner = CanvasJobRunner(store=store, executor=executor)  # type: ignore[arg-type]

    assert await runner.tick_once() is True
    assert job.status == JobStatus.PENDING
    assert job.attempts == 1
    assert job.leased_by is None
    assert job.lease_expires_at is None

    assert await runner.tick_once() is True
    assert job.status == JobStatus.FAILED
    assert job.attempts == 2
    assert job.error_message == "Generation failed: provider service temporarily unavailable."
    assert job.completed_at is not None
    assert job.leased_by is None
    assert job.lease_expires_at is None
    assert executor.failures == ["provider 503"]


async def test_simulated_pre_stage_worker_losses_respect_the_retry_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated lost claims cannot dispatch past the budget or strand the Run.

    This is hermetic coroutine interruption and lease-expiry simulation, not
    OS process-kill or PostgreSQL durability proof. The production composition
    supplies the real executor, canonical adapter and runner. The shared
    job-store contract fake preserves detached reads, claim limits and CAS.
    """
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    store = _RecoveryCanvasStore()
    canvas = await store.create_canvas(name="Recovery", width=64, height=64, org_id="org-1")
    layer = await store.add_layer(canvas.id, org_id="org-1")
    image_client = _CountingImageClient()
    runtime = build_canvas_runtime(
        store=store,  # type: ignore[arg-type]
        image_client=image_client,  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        run_store=runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
    )
    job = await runtime.executor.start_job(
        org_id="org-1",
        canvas_id=canvas.id,
        layer_id=layer.id,
        action=JobAction.GENERATE,
        prompt="safe",
        actor_principal_id=_TEST_ACTOR,
    )
    run_id = canonical_run_id(job.params)
    assert run_id is not None
    claim = store.claim_next_pending

    async def lose_worker_after_claim(
        worker_id: str, lease_seconds: int
    ) -> GenerationJobRecord | None:
        claimed = await claim(worker_id, lease_seconds)
        assert claimed is not None
        # The claim has persisted, but execution has not begun. Interrupt the
        # runner here without fabricating a canonical cancellation or failure.
        raise asyncio.CancelledError

    with monkeypatch.context() as interrupted:
        interrupted.setattr(store, "claim_next_pending", lose_worker_after_claim)
        for attempt in range(1, job.max_attempts + 1):
            # Each tick must reconcile the previous lost claim before claiming
            # again. No explicit recovery call bypasses the runner's ordering.
            with pytest.raises(asyncio.CancelledError):
                await runtime.runner.tick_once()
            receipt = await store.get_job(job.id, org_id="org-1")
            assert receipt is not None
            assert receipt.status == JobStatus.RUNNING
            assert receipt.attempts == attempt
            assert receipt.leased_by is not None
            assert canonical_run_id(receipt.params) == run_id
            queued = await runs.get_run(run_id)
            assert queued is not None and queued.status is RunStatus.QUEUED
            assert await runs.list_node_runs(run_id) == []
            assert image_client.generate_calls == 0
            # Persist the expired lease on a detached row, as a test clock
            # advancing past the lost worker's lease would make it appear.
            receipt.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await store.update_job(
                receipt,
                org_id="org-1",
                expected_status=JobStatus.RUNNING,
                expected_attempts=attempt,
            )

    assert await runtime.runner.tick_once() is False
    exhausted = await store.get_job(job.id, org_id="org-1")
    assert exhausted is not None
    assert exhausted.attempts == job.max_attempts
    assert exhausted.status == JobStatus.RUNNING
    assert exhausted.leased_by is None
    assert exhausted.lease_expires_at is not None
    assert image_client.generate_calls == 0

    # Exercise the real reaper path, including canonical failure and the
    # fenced receipt write, rather than calling its terminal hook directly.
    reaped = await runtime.runner.reap_once()
    assert [candidate.id for candidate in reaped] == [job.id]
    failed = await runs.get_run(run_id)
    assert failed is not None and failed.status is RunStatus.FAILED
    assert failed.error == LEASE_EXPIRED_MESSAGE
    terminal = await store.get_job(job.id, org_id="org-1")
    assert terminal is not None and terminal.status == JobStatus.FAILED
    assert terminal.attempts == job.max_attempts
    assert terminal.error_message == LEASE_EXPIRED_MESSAGE
    assert terminal.completed_at is not None
    assert terminal.leased_by is None and terminal.lease_expires_at is None
    assert await runs.list_node_runs(run_id) == []
    assert await runtime.runner.reap_once() == []
    assert await runtime.runner.tick_once() is False
    assert image_client.generate_calls == 0

    # Positive control: the same unpatched composition can still dispatch a
    # fresh job. Zero calls above cannot be explained by a disconnected fake.
    fresh = await runtime.executor.start_job(
        org_id="org-1",
        canvas_id=canvas.id,
        layer_id=layer.id,
        action=JobAction.GENERATE,
        prompt="safe",
        actor_principal_id=_TEST_ACTOR,
    )
    assert await runtime.runner.tick_once() is True
    completed = await store.get_job(fresh.id, org_id="org-1")
    assert completed is not None and completed.status == JobStatus.DONE
    assert canonical_run_id(fresh.params) != run_id
    assert image_client.generate_calls == 1


async def test_runner_idle_and_reap_terminal_failure_paths() -> None:
    store = _CanvasStore()
    executor = _FailingRunnerExecutor()
    runner = CanvasJobRunner(store=store, executor=executor)  # type: ignore[arg-type]

    assert await runner.tick_once() is False

    # reap_expired_leases leaves an exhausted candidate ``running`` — the
    # store never terminalizes it directly (Codex #1527 finding 1); only
    # reap_once does, and only after canonical reconciliation runs.
    exhausted = GenerationJobRecord(
        id="job-reaped",
        layer_id="layer-1",
        canvas_id="canvas-1",
        status=JobStatus.RUNNING,
        model_id="draft-model",
        attempts=3,
        max_attempts=3,
    )
    store.reaped = [exhausted]
    assert await runner.reap_once() == [exhausted]
    assert exhausted.status == JobStatus.FAILED
    assert exhausted.error_message == "Generation failed: provider service temporarily unavailable."
    assert executor.failures == [LEASE_EXPIRED_MESSAGE]


async def test_whitespace_idempotency_key_starts_a_new_operation_each_time() -> None:
    """A blank idempotency key is no operation identity, not the empty one."""
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )

    first = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="   ",
        actor_principal_id=_TEST_ACTOR,
    )
    assert "canvas_operation_id" not in first.params

    # Retire the first receipt so the layer accepts a second request; a blank
    # key must not have made the two admissions the same operation.
    first.status = JobStatus.DONE
    second = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="   ",
        actor_principal_id=_TEST_ACTOR,
    )

    assert second.id != first.id
    assert "canvas_operation_id" not in second.params


async def test_retry_of_active_operation_returns_the_active_receipt() -> None:
    """An in-flight operation's retry rejoins its durable receipt."""
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )

    first = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="generation-1",
        actor_principal_id=_TEST_ACTOR,
    )
    retried = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="generation-1",
        actor_principal_id=_TEST_ACTOR,
    )

    assert retried.id == first.id
    assert len(store.jobs) == 1


async def test_retry_of_active_operation_with_changed_inputs_is_rejected() -> None:
    """A same-key retry of a still-active operation rejects changed inputs.

    A terminal retry with a changed payload is already rejected via the
    receipt-fingerprint comparison; this is the same check applied before
    the early return for a still-pending/running operation, so whether a
    mismatch is caught does not depend on how fast the first attempt
    finishes.
    """
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )

    await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="generation-mismatch",
        actor_principal_id=_TEST_ACTOR,
    )

    with pytest.raises(RunIntegrityError, match="retried with different inputs"):
        await executor.start_job(
            org_id=_CanvasStore.ORG,
            canvas_id="canvas-1",
            layer_id="layer-1",
            action=JobAction.GENERATE,
            prompt="a completely different prompt",
            idempotency_key="generation-mismatch",
            actor_principal_id=_TEST_ACTOR,
        )


class _AdmitOnceCanonicalStub:
    """Raises if `admit` is called a second time.

    Proves a durable receipt is resolved *before* a replacement Run would be
    admitted, rather than admission being retried and only then checked.
    """

    def __init__(self) -> None:
        self.admit_calls = 0

    async def admit(self, **_kwargs: object) -> str:
        self.admit_calls += 1
        if self.admit_calls > 1:
            raise AssertionError("admit() must not be called again once the receipt exists")
        return "run-once"


async def test_terminal_retry_with_a_durable_receipt_skips_a_replacement_admission() -> None:
    """A durable receipt is checked before a replacement Run is admitted.

    If the original Run were missed by a bounded or evicted lookup, calling
    `admit()` again on a retry would create a brand-new Run correlated to
    nothing while the returned receipt still names the original -- an
    orphan. Resolving the deterministic receipt first means `admit()` is
    never called a second time at all once it exists.
    """
    store = _CanvasStore()
    canonical = _AdmitOnceCanonicalStub()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        canonical_execution=canonical,  # type: ignore[arg-type]
    )

    first = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="generation-durable",
        actor_principal_id=_TEST_ACTOR,
    )
    assert canonical.admit_calls == 1
    # Terminal, as a completed generation's receipt would be -- and no longer
    # "active", so the retry reaches admission instead of the in-flight check.
    first.status = JobStatus.DONE

    retried = await executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        prompt="safe",
        idempotency_key="generation-durable",
        actor_principal_id=_TEST_ACTOR,
    )

    assert retried.id == first.id
    assert canonical.admit_calls == 1
    assert len(store.jobs) == 1


async def test_reconcile_admissions_without_canonical_binding_is_empty() -> None:
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )

    assert await executor.reconcile_admissions() == []


async def _async_value(value: list[str]) -> list[str]:
    return value


class _StallThenSucceedImageClient(_ImageClient):
    """First generate stalls past the execution deadline; the retry succeeds."""

    def __init__(self) -> None:
        self.generate_calls = 0

    async def generate(self, **kwargs: object) -> list[ImageData]:
        self.generate_calls += 1
        if self.generate_calls == 1:
            await asyncio.Event().wait()
        return await super().generate(**kwargs)


@pytest.mark.parametrize("id_marker", ["401", "403", "429", "503", "402"])
async def test_execution_deadline_is_a_retryable_timeout_not_a_user_cancellation(
    monkeypatch: pytest.MonkeyPatch, id_marker: str
) -> None:
    """Codex #1560: a stalled provider call hitting ``max_execution_seconds``
    must be recorded canonically as a timed-out Attempt the NodeRun can retry,
    never as a requested cancellation that terminalizes the Run and breaks
    every remaining retry."""
    sequence = count()

    def controlled_uuid() -> UUID:
        # #1762: random Attempt IDs containing 401/403 were misclassified as
        # permanent auth faults. Keep IDs unique, but reproduce the marker.
        return UUID(f"16e5402cfaec{id_marker}0ba717ef5{next(sequence):08x}")

    monkeypatch.setattr(run_model, "uuid", SimpleNamespace(uuid4=controlled_uuid))
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    store = _CanvasStore()
    runtime = build_canvas_runtime(
        store=store,  # type: ignore[arg-type]
        image_client=_StallThenSucceedImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        run_store=runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
        # Exercise the real runtime deadline without changing its existing budget.
        max_execution_seconds=2.0,
    )
    job = await runtime.executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )
    job.max_attempts = 2
    runner = runtime.runner
    assert isinstance(runner, CanvasJobRunner)

    assert await asyncio.wait_for(runner.tick_once(), timeout=10) is True
    assert job.attempts == 1
    assert job.max_attempts == 2
    run_id = canonical_run_id(job.params)
    assert run_id is not None
    first_nodes = await runs.list_node_runs(run_id)
    first_attempts = await runs.list_attempts(first_nodes[0].node_run_id)
    assert [attempt.status for attempt in first_attempts] == [AttemptStatus.TIMED_OUT]
    assert job.status == JobStatus.PENDING
    assert job.error_message is None
    parked = await runs.get_run(run_id)
    assert parked is not None
    assert parked.status is not RunStatus.CANCELLED

    assert await asyncio.wait_for(runner.tick_once(), timeout=5) is True
    assert job.status == JobStatus.DONE
    assert job.result_paths == ["image://generated"]
    node_runs = await runs.list_node_runs(run_id)
    attempts = await runs.list_attempts(node_runs[0].node_run_id)
    assert [attempt.status for attempt in attempts] == [
        AttemptStatus.TIMED_OUT,
        AttemptStatus.COMPLETED,
    ]
    completed = await runs.get_run(run_id)
    assert completed is not None and completed.status is RunStatus.COMPLETED


async def test_execution_deadline_at_the_retry_ceiling_fails_both_sides_consistently() -> None:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("workspace-1")
    runs = InMemoryRunStore(project_store=projects)
    store = _CanvasStore()
    runtime = build_canvas_runtime(
        store=store,  # type: ignore[arg-type]
        image_client=_StallThenSucceedImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        run_store=runs,
        workspace_id="workspace-1",
        project_id=root.project_id,
        max_execution_seconds=0.3,
    )
    job = await runtime.executor.start_job(
        org_id=_CanvasStore.ORG,
        canvas_id="canvas-1",
        layer_id="layer-1",
        action=JobAction.GENERATE,
        actor_principal_id=_TEST_ACTOR,
    )
    job.max_attempts = 1

    assert await asyncio.wait_for(runtime.runner.tick_once(), timeout=5) is True  # type: ignore[attr-defined]

    assert job.status == JobStatus.FAILED
    assert job.error_message == "Generation failed: provider request timed out."
    run_id = canonical_run_id(job.params)
    assert run_id is not None
    failed = await runs.get_run(run_id)
    assert failed is not None and failed.status is RunStatus.FAILED


async def test_compatibility_path_bounds_a_stalled_stage_with_the_execution_timeout() -> None:
    store = _CanvasStore()
    executor = CanvasExecutor(
        store=store,  # type: ignore[arg-type]
        image_client=_StallThenSucceedImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
        execution_timeout_s=0.2,
    )
    job = GenerationJobRecord(
        id="job-compat",
        layer_id="layer-1",
        canvas_id="canvas-1",
        action=JobAction.GENERATE,
        model_id="draft-model",
        prompt="a safe landscape",
        org_id=_CanvasStore.ORG,
    )

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(executor._execute_claimed(job), timeout=5)
    assert await executor.fail_job_execution(job, TimeoutError("x")) == (
        "Generation failed: provider request timed out."
    )


async def test_a_stage_after_the_job_deadline_passed_is_not_started() -> None:
    from maistro_canvas.canvas.executor import _JOB_DEADLINE

    executor = CanvasExecutor(
        store=_CanvasStore(),  # type: ignore[arg-type]
        image_client=_ImageClient(),  # type: ignore[arg-type]
        model_registry=_Registry(),
        warden=_Warden(),
    )
    job = GenerationJobRecord(id="job-late", layer_id="layer-1", canvas_id="canvas-1")
    started: list[str] = []

    async def operation() -> list[str]:
        started.append("provider")
        return []

    token = _JOB_DEADLINE.set(asyncio.get_running_loop().time() * 0)  # long past
    try:
        with pytest.raises(TimeoutError, match="exhausted its execution time limit"):
            await executor._execute_stage(job, "generate", operation)
    finally:
        _JOB_DEADLINE.reset(token)
    assert started == []


async def test_executor_rejects_a_non_positive_execution_timeout() -> None:
    with pytest.raises(ValueError, match="execution_timeout_s must be positive"):
        CanvasExecutor(
            store=_CanvasStore(),  # type: ignore[arg-type]
            image_client=_ImageClient(),  # type: ignore[arg-type]
            model_registry=_Registry(),
            warden=_Warden(),
            execution_timeout_s=0,
        )
