"""Tests for lock-free Run evidence bundle export (`maistro.runs.lineage`)."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest

from maistro.builders.retro import ATTEMPT_RETRO_EVIDENCE_KEY, AttemptRetro
from maistro.builders.verifier import (
    VERIFICATION_REPORT_EVIDENCE_KEY,
    VerificationReport,
    VerificationVerdict,
)
from maistro.graph.definitions import Graph, Node
from maistro.graph.nodes.base import NodeResult
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.lineage import (
    UNKNOWN_COST,
    export_run_evidence_bundle,
)
from maistro.runs.model import (
    AcceptedNodeOutcome,
    AttemptResult,
    AttemptStatus,
    EvalMethod,
    RunEvalScore,
    RunStatus,
)
from maistro.runs.store import InMemoryRunStore, RunNotFound


class _ReadOnlyStoreProxy:
    """Wraps a RunStore and fails loudly if any write/lock method is invoked."""

    def __init__(self, inner: InMemoryRunStore) -> None:
        self._inner = inner

    async def get_run(self, run_id: str) -> Any:
        return await self._inner.get_run(run_id)

    async def list_node_runs(self, run_id: str) -> Any:
        return await self._inner.list_node_runs(run_id)

    async def list_attempts(self, node_run_id: str) -> Any:
        return await self._inner.list_attempts(node_run_id)

    async def list_eval_scores(self, run_id: str) -> Any:
        return await self._inner.list_eval_scores(run_id)

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"Lock-free evidence export must not call write/store method {name!r}")


async def _make_store_and_graph(
    workspace_id: str = "ws-evidence",
) -> tuple[InMemoryRunStore, Graph]:
    project_store = InMemoryProjectScopeStore()
    project = await project_store.create_root(workspace_id)
    store = InMemoryRunStore(project_store=project_store)
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name="Evidence Graph",
        nodes=[
            Node(node_id="implement", node_type="builders.pipeline_stage", name="Implement"),
            Node(node_id="verify", node_type="builders.pipeline_stage", name="Verify"),
        ],
    )
    return store, graph


@pytest.mark.ac("SPEC-121626-52fd/AC-7")
@pytest.mark.asyncio
async def test_export_run_evidence_bundle_complete_with_verdict_retro_cost_and_eval() -> None:
    store, graph = await _make_store_and_graph()
    run = await store.create_run(graph, actor_principal_id="user-1")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)

    nr_impl = await store.create_node_run(run.run_id, node_id="implement")
    att_impl = await store.create_attempt(nr_impl.node_run_id, runtime_id="python")
    retro = AttemptRetro(
        run_id=run.run_id,
        attempt_id=att_impl.attempt_id,
        outcome="completed",
        source="agent",
        what_tried=("Implemented feature",),
        what_worked=("Tests passed",),
    )
    await store.transition_attempt(att_impl.attempt_id, AttemptStatus.RUNNING)
    att_impl_done = await store.transition_attempt(
        att_impl.attempt_id,
        AttemptStatus.COMPLETED,
        result=NodeResult(
            success=True,
            output={"ok": True},
            tokens_used=500,
            metadata={ATTEMPT_RETRO_EVIDENCE_KEY: retro.to_evidence_dict()},
        ),
        metrics={
            "cost_usd": 0.0125,
            "input_tokens": 300,
            "output_tokens": 200,
            "model": "gpt-test",
        },
    )

    nr_verify = await store.create_node_run(run.run_id, node_id="verify")
    att_verify = await store.create_attempt(nr_verify.node_run_id, runtime_id="python")
    report = VerificationReport(
        verdict=VerificationVerdict.MERGE_READY,
        findings=(),
        acceptance=("AC-7",),
        derived_acs=("AC-7",),
        ac_issues=(),
        tree_digest_before="sha256:111",
        tree_digest_after="sha256:111",
        tampered=False,
        summary="Clean verification",
    )
    await store.transition_attempt(att_verify.attempt_id, AttemptStatus.RUNNING)
    att_verify_done = await store.transition_attempt(
        att_verify.attempt_id,
        AttemptStatus.COMPLETED,
        result={
            "success": True,
            "tokens_used": 150,
            "metadata": {
                VERIFICATION_REPORT_EVIDENCE_KEY: report.to_dict(),
                "cost_usd": 0.0025,
                "input_tokens": 100,
                "output_tokens": 50,
            },
        },
    )

    for nr, done_att in ((nr_impl, att_impl_done), (nr_verify, att_verify_done)):
        await store.transition_node_run(nr.node_run_id, RunStatus.QUEUED)
        await store.transition_node_run(nr.node_run_id, RunStatus.RUNNING)
        await store.transition_node_run(
            nr.node_run_id,
            RunStatus.COMPLETED,
            result=done_att.result,
            accepted_outcome=AcceptedNodeOutcome(
                node_run_id=nr.node_run_id,
                attempt_result=AttemptResult.from_attempt(done_att),
            ),
        )
    await store.transition_run(run.run_id, RunStatus.COMPLETED)

    eval_score = RunEvalScore(
        run_id=run.run_id,
        node_run_id=nr_verify.node_run_id,
        attempt_id=att_verify.attempt_id,
        goal_id="goal-1",
        goal_revision=1,
        rubric_id="rubric-1",
        rubric_revision=2,
        dimension_id="c-1",
        raw_score=0.95,
        passed=True,
        method=EvalMethod.DETERMINISTIC,
    )
    await store.record_eval_score(eval_score)

    # Read-only proxy guarantees export never invokes any write or lock mutation.
    bundle = await export_run_evidence_bundle(_ReadOnlyStoreProxy(store), run.run_id)  # type: ignore[arg-type]

    assert bundle.run_id == run.run_id
    assert bundle.workspace_id == "ws-evidence"
    assert bundle.complete is True
    assert bundle.missing == ()
    assert bundle.node_run_count == 2
    assert bundle.attempt_count == 2
    assert bundle.total_cost_usd == pytest.approx(0.015)
    assert bundle.cost_records[0].total_tokens == 500
    assert bundle.cost_records[0].model == "gpt-test"
    assert bundle.cost_records[1].total_tokens == 150
    assert len(bundle.verification_reports) == 1
    assert bundle.verification_reports[0]["verdict"] == "MERGE-READY"
    assert len(bundle.attempt_retros) == 1
    assert bundle.attempt_retros[0]["source"] == "agent"
    assert len(bundle.eval_scores) == 1
    assert len(bundle.rubric_bindings) == 1
    assert "$0.015000" in bundle.summary_md
    assert "MERGE-READY" in bundle.summary_md
    assert "Attempt Retrospectives" in bundle.summary_md

    # Must be cleanly JSON-serializable.
    serialized = json.dumps(bundle.as_dict())
    parsed = json.loads(serialized)
    assert parsed["total_cost_usd"] == pytest.approx(0.015)


@pytest.mark.asyncio
async def test_export_never_coerces_missing_or_boolean_cost_to_zero() -> None:
    store, graph = await _make_store_and_graph()
    run = await store.create_run(graph, actor_principal_id="user-1")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)

    # First attempt has known cost; second has missing cost & bool garbage + active lease.
    nr1 = await store.create_node_run(run.run_id, node_id="implement")
    att1 = await store.create_attempt(nr1.node_run_id)
    await store.transition_attempt(att1.attempt_id, AttemptStatus.RUNNING)
    await store.transition_attempt(
        att1.attempt_id,
        AttemptStatus.COMPLETED,
        result={"ok": True},
        metrics={"cost_usd": 0.05},
    )

    nr2 = await store.create_node_run(run.run_id, node_id="verify")
    att2 = await store.create_attempt(
        nr2.node_run_id,
        lease_holder="worker-1",
        lease_ttl=timedelta(minutes=5),
    )
    assert att2.execution_lease is not None
    await store.transition_attempt(
        att2.attempt_id,
        AttemptStatus.RUNNING,
        metrics={"cost_usd": True, "input_tokens": False},
        fencing_token=att2.execution_lease.fencing_token,
    )

    bundle = await export_run_evidence_bundle(store, run.run_id)
    assert bundle.cost_records[0].cost_usd == pytest.approx(0.05)
    assert bundle.cost_records[1].cost_usd == UNKNOWN_COST
    assert bundle.cost_records[1].input_tokens == UNKNOWN_COST
    # Partial missing cost keeps total explicit UNKNOWN, never 0.0 or partial sum.
    assert bundle.total_cost_usd == UNKNOWN_COST
    assert "`UNKNOWN`" in bundle.summary_md
    assert bundle.node_runs[1]["attempts"][0]["lease_issued_at"] is not None
    assert bundle.node_runs[1]["attempts"][0]["lease_expires_at"] is not None


@pytest.mark.asyncio
async def test_export_reports_incomplete_lineage_and_unknown_run() -> None:
    store, graph = await _make_store_and_graph()
    with pytest.raises(RunNotFound):
        await export_run_evidence_bundle(store, "does-not-exist")

    # Queued run with 0 node_runs is pre-execution complete, with UNKNOWN total cost.
    queued = await store.create_run(graph, actor_principal_id="user-1")
    await store.transition_run(queued.run_id, RunStatus.QUEUED)
    queued_bundle = await export_run_evidence_bundle(store, queued.run_id)
    assert queued_bundle.complete is True
    assert queued_bundle.total_cost_usd == UNKNOWN_COST

    # Running run with 0 node_runs flags missing node_runs.
    await store.transition_run(queued.run_id, RunStatus.RUNNING)
    empty_bundle = await export_run_evidence_bundle(store, queued.run_id)
    assert empty_bundle.complete is False
    assert "node_runs" in empty_bundle.missing

    # NodeRun without attempts flags missing node_run_attempts.
    nr_empty = await store.create_node_run(queued.run_id, node_id="implement")
    gap_bundle = await export_run_evidence_bundle(store, queued.run_id)
    assert gap_bundle.complete is False
    assert f"node_run_attempts:{nr_empty.node_run_id}" in gap_bundle.missing
    assert "incomplete" in gap_bundle.summary_md
