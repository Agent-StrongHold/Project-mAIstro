"""Capture v1 Builders scenarios from the actual orchestrator and runtime."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from maistro.builders.contracts import ArtifactRef, RunRequest, RunResult, RunStatus, WorkerName
from maistro.builders.orchestrator import BuildersOrchestrator
from maistro.builders.runtime import BuildersRuntime


def _orchestrator(stage: str, worker: WorkerName) -> BuildersOrchestrator:
    orchestrator = BuildersOrchestrator()
    orchestrator.create_run(
        run_id="builders-run-1",
        repo="acme/widget",
        issue_number=42,
        branch="feat/widget",
        workspace_ref="workspace-1",
        initial_stage=stage,
        initial_worker=worker,
    )
    return orchestrator


def _event(run: Any) -> dict[str, Any]:
    return run.events[-1].model_dump(mode="json", exclude={"timestamp"})


async def capture_builders() -> dict[str, dict[str, Any]]:
    """Execute the four migration scenarios and return the real product projections."""
    handoff = _orchestrator("issue_analyzed", WorkerName.FRANK)
    runtime = BuildersRuntime()
    artifact = ArtifactRef(
        artifact_id="artifact-spec-1",
        type="acceptance_spec",
        path="runs/builders-run-1/acceptance.json",
        producer="frank",
        content_type="application/vnd.maistro.acceptance+json",
        version="7",
        metadata={"schema": "acceptance-v2", "reviewed": True},
    )

    async def analyze(request: RunRequest) -> RunResult:
        return RunResult(
            run_id=request.run_id,
            worker=request.worker,
            stage=request.stage,
            status=RunStatus.PASSED,
            summary="analysis complete",
            artifacts=[artifact],
        )

    runtime.register(WorkerName.FRANK, "issue_analyzed", analyze)
    result = await runtime.execute(handoff.build_request("builders-run-1"))
    handoff.apply_result(result, next_stage="acceptance_defined")
    handoff.advance_stage("builders-run-1", "tests_written", next_worker=WorkerName.MASON)
    handoff_next = handoff.build_request("builders-run-1")

    failure = _orchestrator("implementation_started", WorkerName.MASON)
    failure_runtime = BuildersRuntime()

    async def implement(request: RunRequest) -> RunResult:
        return RunResult(
            run_id=request.run_id,
            worker=request.worker,
            stage=request.stage,
            status=RunStatus.FAILED,
            summary="tests failed",
        )

    failure_runtime.register(WorkerName.MASON, "implementation_started", implement)
    failed = failure.apply_result(
        await failure_runtime.execute(failure.build_request("builders-run-1"))
    )

    retry = _orchestrator("implementation_started", WorkerName.MASON)
    retry_runtime = BuildersRuntime()

    async def transient_failure(request: RunRequest) -> RunResult:
        return RunResult(
            run_id=request.run_id,
            worker=request.worker,
            stage=request.stage,
            status=RunStatus.FAILED,
            summary="transient provider failure",
        )

    retry_runtime.register(WorkerName.MASON, "implementation_started", transient_failure)
    before = retry.build_request("builders-run-1")
    retry_result = await retry_runtime.execute(before)
    assert retry_result.status is RunStatus.FAILED
    retried = retry.schedule_retry("builders-run-1", reason=retry_result.summary)
    after = retry.build_request("builders-run-1")

    revision = _orchestrator("implementation_ready", WorkerName.AUDITOR)
    revised = revision.advance_stage(
        "builders-run-1", "implementation_started", next_worker=WorkerName.MASON
    )
    return {
        "artifact_handoff_preserves_identity": {
            "run_id": handoff_next.run_id,
            "next": handoff_next.model_dump(mode="json"),
        },
        "failed_stage_terminalizes": {
            "run_id": failed.run_id,
            "status": failed.status.value,
            "current_stage": failed.current_stage,
            "final_event": _event(failed),
        },
        "retry_keeps_logical_run": {
            "run_id": retried.run_id,
            "current_stage": retried.current_stage,
            "current_worker": retried.current_worker.value,
            "retries": dict(retried.retries),
            "final_event": _event(retried),
            "request_before": before.model_dump(mode="json"),
            "request_after": after.model_dump(mode="json"),
        },
        "revision_returns_to_implementation_same_run": {
            "run_id": revised.run_id,
            "status": revised.status.value,
            "current_stage": revised.current_stage,
            "current_worker": revised.current_worker.value,
            "final_event": _event(revised),
        },
    }


def main() -> None:
    payload = {
        "capture_command": "python -m tests.cross_product_parity.capture_builders",
        "scenarios": asyncio.run(capture_builders()),
    }
    path = Path(__file__).resolve().parents[1] / "golden_baselines/observations/v2/builders.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n")


if __name__ == "__main__":
    main()
