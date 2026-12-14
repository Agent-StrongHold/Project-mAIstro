"""Capture Builders evidence through the canonical BuilderPipeline."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from maistro.builders.graph import PipelineNode, RunContext
from maistro.builders.graph_executor import DispatchResult
from maistro.builders.pipeline import BuilderPipeline
from maistro.graph.durable_runs import CanonicalDurableRunStore, InMemoryGraphContinuationStore
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.store import InMemoryRunStore


class CaptureDispatcher:
    """Deterministic provider at the real pipeline dispatcher seam."""

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.calls: list[dict[str, str]] = []

    def supports(self, agent_name: str, node_name: str) -> bool:
        return True

    async def run(
        self, *, run_id: str, node_name: str, agent_name: str, prompt: str, context: RunContext
    ) -> DispatchResult:
        self.calls.append({"run_id": run_id, "node_name": node_name, "prompt": prompt})
        if self.mode == "failure":
            return DispatchResult(ok=False, error="tests failed")
        if self.mode == "revision" and node_name == "review":
            reviews = sum(call["node_name"] == "review" for call in self.calls)
            return DispatchResult(
                ok=True, output="VIOLATION: missing tests" if reviews == 1 else "APPROVED"
            )
        return DispatchResult(
            ok=True, output="spec ready" if node_name == "spec" else "implemented"
        )


async def _capture_pipeline(mode: str) -> dict[str, Any]:
    projects = InMemoryProjectScopeStore()
    workspace_id = "builders-parity"
    project = await projects.create_root(workspace_id)
    store = InMemoryRunStore(project_store=projects)
    durable = CanonicalDurableRunStore(store, InMemoryGraphContinuationStore())
    dispatcher = CaptureDispatcher(mode)
    if mode == "failure":
        nodes = [PipelineNode(name="implement", agent_name="mason", prompt_template="implement")]
    elif mode == "handoff":
        nodes = [
            PipelineNode(name="spec", agent_name="frank", prompt_template="analyze"),
            PipelineNode(
                name="implement",
                agent_name="mason",
                prompt_template="Use {spec}",
                depends_on=("spec",),
            ),
        ]
    else:
        nodes = [
            PipelineNode(name="implement", agent_name="mason", prompt_template="implement"),
            PipelineNode(
                name="review",
                agent_name="auditor",
                prompt_template="review",
                depends_on=("implement",),
                gate=lambda context: "approved" in str(context.get("review", "")).lower(),
                revise_target="implement",
                max_revisions=2,
            ),
        ]
    pipeline = BuilderPipeline(
        dispatcher,
        nodes=nodes,
        run_store=store,
        durable_store=durable,
        workspace_id=workspace_id,
        project_id=project.project_id,
        actor_principal_id="builders-parity-owner",
    )
    receipt = await pipeline.execute(issue_number=42, title="Parity", repo="acme/widget")
    assert receipt.canonical_run_id
    run = await store.get_run(receipt.canonical_run_id)
    assert run is not None
    nodes_out = []
    for node in await store.list_node_runs(run.run_id):
        attempts = await store.list_attempts(node.node_run_id)
        nodes_out.append(
            {
                "node_run_id": node.node_run_id,
                "run_id": node.run_id,
                "node_id": node.node_id,
                "status": node.status.value,
                "result": node.result,
                "error": node.error,
                "attempts": [
                    {
                        "attempt_id": attempt.attempt_id,
                        "node_run_id": attempt.node_run_id,
                        "status": attempt.status.value,
                        "result": attempt.result.model_dump(mode="json", exclude={"latency_ms"})
                        if attempt.result
                        else None,
                    }
                    for attempt in attempts
                ],
            }
        )
    return {
        "run_id": run.run_id,
        "run_status": run.status.value,
        "receipt_run_id": receipt.canonical_run_id,
        "receipt_status": receipt.status,
        "revisions": dict(receipt.revisions),
        "calls": dispatcher.calls,
        "node_runs": nodes_out,
    }


async def capture_builders() -> dict[str, dict[str, Any]]:
    handoff = await _capture_pipeline("handoff")
    failure = await _capture_pipeline("failure")
    revision = await _capture_pipeline("revision")
    return {
        "stage_output_handoff_has_canonical_evidence": handoff,
        "failed_stage_terminalizes_with_evidence": failure,
        "failed_stage_keeps_logical_run_identity": failure,
        "revision_revisits_stage_in_same_run": revision,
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
