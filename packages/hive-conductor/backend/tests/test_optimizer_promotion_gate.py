"""Optimizer auto-promotion is gated on completed independent validation (#2501).

`POST /v1/optimizer/{dag_id}/run?validate=true&apply_auto=true` used to mean
apply-then-validate: ``run_optimizer`` promoted every AUTO_APPLY candidate the
moment it was proposed, and only afterwards did the route run the baseline and
filter the proposal list. A worse, failed or never-evaluated candidate could
therefore become the active template version, and a baseline that raised was
scored as a synthetic ``0.0``.

These tests pin the ordered operations that replace it:

  1. propose        — candidates are *staged*; nothing is applied;
  2. evaluate       — the incumbent is measured as typed evidence (a failure is
                      "unavailable", never ``0.0``) and each staged candidate is
                      measured against it;
  3. approve        — the canonical promotion contract (#116) gates on the
                      evidence: Run ids, evaluator version, staleness, approver;
  4. promote        — only an approved candidate reaches ``commit_candidate``.

Every route test drives the real ASGI app through ``admin_client``; the store
tests drive the service seams. The DAG executor and evaluator are faked at
their module seams with realistic shapes (canonical Run ids, judge Run ids,
Invocation ids, usage) so lineage assertions are about plumbing, not luck.
"""

from __future__ import annotations

import ast
import asyncio
import copy
import pathlib
import sys
from typing import Any

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_EVALUATOR_VERSION = "benchmark-eval/1"


def _wipe(store: Any) -> None:
    for key in list(store.keys()):
        store.pop(key)


@pytest.fixture(autouse=True)
def _isolated():
    """Fresh proposal/audit/verdict stores, a fresh template store, no locks."""
    import stores
    from services import edit_lock
    from services.feedback_service import InMemoryOutcomeStore, get_outcome_store, set_outcome_store
    from services.node_metrics_store import NodeMetricsStore
    from services.node_metrics_store import get_store as _get_metrics_store
    from services.node_metrics_store import set_store as _set_metrics_store
    from services.optimizer_candidates import set_template_store

    from maistro.graph.templates import InMemoryGraphTemplateStore
    from maistro.memory.exposure import MemoryExposureMode

    for store in (stores.audit_log, stores.eval_verdicts, stores.optimizer_proposals):
        _wipe(store)
    edit_lock.clear()
    prev_fb = get_outcome_store()
    set_outcome_store(InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED))
    prev_metrics = _get_metrics_store()
    _set_metrics_store(NodeMetricsStore())
    template_store = InMemoryGraphTemplateStore()
    set_template_store(template_store)
    yield template_store
    set_template_store(None)
    for store in (stores.audit_log, stores.eval_verdicts, stores.optimizer_proposals):
        _wipe(store)
    edit_lock.clear()
    set_outcome_store(prev_fb)
    _set_metrics_store(prev_metrics)


def _seed_retry_signal(dag_id: str, node_id: str) -> None:
    """2 of 10 runs failed → error_score 0.6 → the retry_count_tune proposal.

    The one AUTO_APPLY kind that carries a concrete value, so the only one that
    can stage a committable candidate."""
    from services.node_metrics_store import NodeObservation, get_store

    store = get_store()
    for i in range(10):
        store.append(
            NodeObservation(
                run_id=f"r-{i}",
                node_id=node_id,
                node_kind="worker",
                project_id="p",
                dag_id=dag_id,
                phase="FAILED" if i < 2 else "COMPLETED",
                latency_ms=None,
            )
        )


def _seed_dag(dag_id: str) -> dict[str, Any]:
    """A realistic editable DAG record, the shape routes/dags.py persists."""
    import stores

    snapshot = {
        "id": dag_id,
        "name": f"DAG {dag_id}",
        "description": "promotion-gate fixture",
        "entry_node": "n1",
        "max_cycles": 5,
        "run_scout": False,
        "status": "draft",
        "created_at": "2026-11-01T00:00:00+00:00",
        "updated_at": "2026-11-01T00:00:00+00:00",
        "nodes": [
            {"id": "n1", "role": "worker", "name": "Worker", "model": "m-a", "prompt": "p"},
            {"id": "n2", "role": "reviewer", "name": "Review", "model": "m-b", "prompt": "q"},
        ],
        "edges": [{"id": "e1", "from_node": "n1", "to_node": "n2"}],
    }
    stores.dags[dag_id] = snapshot
    return snapshot


def _without_retry_budget(dag_data: dict[str, Any]) -> dict[str, Any]:
    """The snapshot with every node's retry budget removed."""
    clone = copy.deepcopy(dag_data)
    for node in clone.get("nodes", []):
        config = node.get("config")
        if config is not None:
            config.pop("max_retries", None)
            if not config:
                node.pop("config")
    return clone


def _classify(dag_data: dict[str, Any], source: dict[str, Any] | None) -> str:
    """Which measurement an executed snapshot is: the incumbent itself, the
    staged candidate (the incumbent plus a retry budget, nothing else), or a
    hill-climb variant (a model swap or a param sweep)."""
    if source is None:
        has_budget = any(
            "max_retries" in (n.get("config") or {}) for n in dag_data.get("nodes", [])
        )
        return "candidate" if has_budget else "baseline"
    if dag_data == source:
        return "baseline"
    if _without_retry_budget(dag_data) == _without_retry_budget(source):
        return "candidate"
    return "other"


class _EvaluatorHarness:
    """Deterministic executor + evaluator fakes with full canonical lineage.

    Records every measurement so tests can assert on paid work: how many times
    the incumbent ran, how many times the candidate was judged. The kind of
    each measurement travels on the execution *result* (not a call index), so
    the count stays right under concurrent (interleaved) evaluation.
    """

    def __init__(
        self,
        *,
        baseline_total: float | None = 10,
        candidate_total: float | None = 10,
        baseline_error: str = "",
        candidate_error: str = "",
        other_error: str = "",
        baseline_raises: BaseException | None = None,
        candidate_raises: BaseException | None = None,
        drop_lineage: bool = False,
        yield_control: bool = False,
        source: dict[str, Any] | None = None,
    ) -> None:
        self.baseline_total = baseline_total
        self.candidate_total = candidate_total
        self.baseline_error = baseline_error
        self.candidate_error = candidate_error
        self.other_error = other_error
        self.baseline_raises = baseline_raises
        self.candidate_raises = candidate_raises
        self.drop_lineage = drop_lineage
        self.yield_control = yield_control
        self.source = source
        self.measurements: list[str] = []

    def _score_error(self, kind: str) -> str:
        """The governed refusal a measurement of `kind` returns, if any."""
        if kind == "candidate":
            return self.candidate_error
        if kind == "other":
            # Hill-climb parameter variants carry a config key the source
            # lacks, so `_classify` files them as `other`; their governed
            # refusals are asserted separately from the candidate's.
            return self.other_error
        return self.baseline_error

    def install(self, monkeypatch: pytest.MonkeyPatch) -> _EvaluatorHarness:
        import services.benchmark_eval as benchmark_eval
        import services.graph_runner as graph_runner

        async def fake_execute(dag_data: Any, **_kwargs: Any) -> dict[str, Any]:
            if self.yield_control:
                # Let a concurrent request reach the same in-flight evaluation.
                await asyncio.sleep(0)
            kind = _classify(dag_data, self.source)
            self.measurements.append(kind)
            raises = self.candidate_raises if kind == "candidate" else self.baseline_raises
            if raises is not None:
                raise raises
            return {
                "status": "completed",
                "run_id": f"run-{len(self.measurements)}",
                "workspace_id": "ws",
                "project_id": "proj",
                "node_results": {},
                # Test-only markers: which variant this result is the output
                # of, and its ordinal among executions.
                "_variant_kind": kind,
                "_variant_index": len(self.measurements),
            }

        async def fake_score(result: Any, _task: Any) -> dict[str, Any]:
            kind = str(result.get("_variant_kind") or "other")
            index = int(result.get("_variant_index") or 0)
            error = self._score_error(kind)
            if error:
                # The exact refusal shape benchmark_eval returns for a missing
                # Binding, a billing refusal, or any other governed-egress
                # refusal: a typed error with a synthetic ``total: 0``.
                return {"error": error, "error_kind": "authorization", "total": 0, "pass": False}
            if kind == "candidate":
                total = self.candidate_total
            elif kind == "baseline":
                total = self.baseline_total
            else:
                total = 10
            if total is None:
                return {}
            score: dict[str, Any] = {
                "total": total,
                "pass": total >= 35,
                "invocation_id": f"inv-{index}",
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "cost_usd": 0.0001},
                "evaluator_version": _EVALUATOR_VERSION,
            }
            if not self.drop_lineage or kind != "candidate":
                score["evaluation_run_id"] = f"eval-run-{index}"
            return score

        monkeypatch.setattr(graph_runner, "execute_dag", fake_execute)
        monkeypatch.setattr(benchmark_eval, "evaluate_dag_run", fake_score)
        return self

    def count(self, kind: str) -> int:
        return sum(1 for measured in self.measurements if measured == kind)

    @property
    def candidate_evaluations(self) -> int:
        return self.count("candidate")

    @property
    def baseline_evaluations(self) -> int:
        return self.count("baseline")


def _workspace(client: Any) -> str:
    response = client.post(
        "/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": "Promotion Gate"}
    )
    assert response.status_code == 201
    return response.json()["id"]


def _real_dag(client: Any, name: str) -> dict[str, Any]:
    response = client.post("/v1/dags", json={"name": name, "description": "promotion gate"})
    assert response.status_code == 201
    return response.json()


def _run(client: Any, dag_id: str, workspace_id: str, *, validate: bool = True) -> Any:
    query = (
        f"apply_auto=true&validate={'true' if validate else 'false'}&workspace_id={workspace_id}"
    )
    return client.post(f"/v1/optimizer/{dag_id}/run?{query}")


def _retry_proposal(body: dict[str, Any]) -> dict[str, Any]:
    proposals = [p for p in body["proposals"] if p.get("kind") == "retry_count_tune"]
    assert len(proposals) == 1, body["proposals"]
    return proposals[0]


def _promotion_audit(dag_id: str) -> list[dict[str, Any]]:
    """Every audit entry a promotion leaves behind, for one DAG."""
    import stores

    return [
        e
        for e in stores.audit_log.values()
        if e.get("target") == dag_id
        and e.get("action")
        in {
            "template_promotion_attempt",
            "template_promotion_committed",
            "optimizer_apply",
        }
    ]


def _descriptor_hash(dag_id: str) -> str:
    import stores
    from services.optimizer_candidates import snapshot_hash

    return snapshot_hash(stores.dags[dag_id])


async def _versions(dag_id: str) -> list[int]:
    from services.optimizer_candidates import template_store

    return await template_store().versions(dag_id)


# --- AC: a worse or failed candidate never becomes the active version ----------


def test_worse_candidate_is_not_promoted_through_the_route(
    admin_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """validate=true&apply_auto=true against a seeded failure-signal candidate
    whose independent score is WORSE than the incumbent: the active version is
    unchanged, nothing is accepted/applied, no promotion audit exists, and
    auto_applied does not count it."""
    dag = _real_dag(admin_client, "Gate: worse candidate")
    _seed_retry_signal(dag["id"], dag["nodes"][1]["id"])
    workspace_id = _workspace(admin_client)
    _EvaluatorHarness(baseline_total=10, candidate_total=5, source=dag).install(monkeypatch)
    hash_before = _descriptor_hash(dag["id"])

    response = _run(admin_client, dag["id"], workspace_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["auto_applied"] == 0
    assert not any(p.get("applied") for p in body["proposals"])
    assert not any(p.get("decision") == "accepted" for p in body["proposals"])
    retry = _retry_proposal(body)
    assert retry["apply_outcome"] == "not_improving"
    assert retry["applied"] is False
    assert retry["decision"] == "pending"
    # The comparison is on the record: the candidate was measured, and lost.
    assert retry["variant_b_score"] == 5
    assert retry["baseline_score"] == 10
    # Active version unchanged: no version exists, the descriptor is intact.
    assert asyncio.run(_versions(dag["id"])) == []
    assert _descriptor_hash(dag["id"]) == hash_before
    assert _promotion_audit(dag["id"]) == []
    # The persisted row agrees with the response.
    import stores

    assert stores.optimizer_proposals[retry["id"]]["apply_outcome"] == "not_improving"


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param("execution_raise", id="baseline-exception"),
        pytest.param("timeout", id="timeout"),
        pytest.param("binding_refused", id="missing-binding"),
        pytest.param("billing_refused", id="billing-refusal"),
    ],
)
def test_unavailable_baseline_is_typed_never_zero_and_blocks_promotion(
    admin_client: Any, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """A baseline that raises, times out, or is refused by the governed egress
    is UNAVAILABLE evidence — not score 0.0 — and no candidate is judged or
    promoted against it."""
    dag = _real_dag(admin_client, f"Gate: {failure}")
    _seed_retry_signal(dag["id"], dag["nodes"][1]["id"])
    workspace_id = _workspace(admin_client)
    raises: BaseException | None = None
    error = ""
    if failure == "execution_raise":
        raises = RuntimeError("canonical Run ended failed")
    elif failure == "timeout":
        raises = TimeoutError()
    elif failure == "binding_refused":
        error = "no capability Binding resolves model m-a"
    elif failure == "billing_refused":
        error = "InvocationDenied: billing quota exhausted"
    harness = _EvaluatorHarness(baseline_raises=raises, baseline_error=error, source=dag).install(
        monkeypatch
    )
    hash_before = _descriptor_hash(dag["id"])

    response = _run(admin_client, dag["id"], workspace_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["auto_applied"] == 0
    # Typed unavailable evidence, not a synthetic zero.
    assert body["baseline_score"] is None
    assert body["baseline_status"] == "unavailable"
    assert body["baseline_detail"]
    assert body["validated"] is False
    retry = _retry_proposal(body)
    assert retry["applied"] is False
    assert retry["apply_outcome"] == "unevaluated"
    assert "variant_b_score" not in retry
    # The candidate was never judged — no paid evaluation against a fake zero.
    assert harness.candidate_evaluations == 0
    assert asyncio.run(_versions(dag["id"])) == []
    assert _descriptor_hash(dag["id"]) == hash_before
    assert _promotion_audit(dag["id"]) == []


def test_missing_evaluator_is_unavailable_not_a_zero_score(
    admin_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An evaluator that returns nothing usable is unavailable evidence."""
    dag = _real_dag(admin_client, "Gate: missing evaluator")
    _seed_retry_signal(dag["id"], dag["nodes"][1]["id"])
    workspace_id = _workspace(admin_client)
    harness = _EvaluatorHarness(baseline_total=None, source=dag).install(monkeypatch)

    response = _run(admin_client, dag["id"], workspace_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["baseline_score"] is None
    assert body["baseline_status"] == "unavailable"
    assert body["auto_applied"] == 0
    assert harness.candidate_evaluations == 0
    assert asyncio.run(_versions(dag["id"])) == []


def test_validate_false_cannot_skip_policy_required_evaluation(
    admin_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """apply_auto=true&validate=false does not silently skip the evaluation a
    promotion requires: nothing is executed, nothing is promoted, and the
    staged candidate says exactly why."""
    dag = _real_dag(admin_client, "Gate: validate=false")
    _seed_retry_signal(dag["id"], dag["nodes"][1]["id"])
    workspace_id = _workspace(admin_client)
    harness = _EvaluatorHarness(baseline_total=0, candidate_total=100, source=dag).install(
        monkeypatch
    )
    hash_before = _descriptor_hash(dag["id"])

    response = _run(admin_client, dag["id"], workspace_id, validate=False)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["auto_applied"] == 0
    retry = _retry_proposal(body)
    assert retry["applied"] is False
    assert retry["apply_outcome"] == "unevaluated"
    assert "validation" in retry["apply_detail"]
    assert harness.measurements == []
    assert asyncio.run(_versions(dag["id"])) == []
    assert _descriptor_hash(dag["id"]) == hash_before
    assert _promotion_audit(dag["id"]) == []


# --- AC: an independently better candidate is promoted once, with lineage ------


def test_improving_candidate_is_promoted_once_with_full_lineage(
    admin_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Independent validation improves on the incumbent and the policy passes:
    the exact candidate version is promoted exactly once, the Run / evaluator
    Invocation / cost lineage is recorded on the proposal and in audit, and the
    prior version stays addressable."""
    import services.optimizer as opt
    import stores
    from services.optimizer_candidates import template_store

    dag = _real_dag(admin_client, "Gate: improving candidate")
    dag_id = dag["id"]
    _seed_retry_signal(dag_id, dag["nodes"][1]["id"])
    workspace_id = _workspace(admin_client)
    _EvaluatorHarness(baseline_total=10, candidate_total=12, source=dag).install(monkeypatch)
    hash_before = _descriptor_hash(dag_id)

    response = _run(admin_client, dag_id, workspace_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["auto_applied"] == 1
    retry = _retry_proposal(body)
    assert retry["applied"] is True
    assert retry["apply_outcome"] == "applied"
    assert retry["decision"] == "accepted"
    assert retry["resulting_version"] == 1
    assert retry["source_dag_hash"] == hash_before

    # Exactly one version, active, and the descriptor is its projection.
    assert asyncio.run(_versions(dag_id)) == [1]
    assert asyncio.run(template_store().lifecycle_of(dag_id, 1)) == "active"
    assert stores.dags[dag_id]["nodes"][1]["config"]["max_retries"] == 3
    audit = _promotion_audit(dag_id)
    assert [e["action"] for e in audit] == [
        "template_promotion_attempt",
        "template_promotion_committed",
        "optimizer_apply",
    ]

    # Lineage: the evidence that justified the promotion is on the record.
    validation = retry["validation"]
    assert validation["status"] == "improved"
    assert validation["baseline"]["evaluation_run_id"] == "eval-run-1"
    assert validation["baseline"]["run_id"] == "run-1"
    assert validation["candidate"]["evaluation_run_id"] == "eval-run-2"
    assert validation["candidate"]["run_id"] == "run-2"
    assert validation["candidate"]["invocation_id"] == "inv-2"
    assert validation["candidate"]["usage"]["cost_usd"] == 0.0001
    assert validation["evaluator_version"] == _EVALUATOR_VERSION
    apply_entry = next(e for e in audit if e["action"] == "optimizer_apply")
    assert apply_entry["detail"]["resulting_version"] == 1
    assert apply_entry["detail"]["policy_id"] == "optimizer-auto-promotion/strict-improvement"
    assert "eval-run-1" in apply_entry["detail"]["evidence"]["evaluation_run_ids"]
    assert "eval-run-2" in apply_entry["detail"]["evidence"]["evaluation_run_ids"]
    assert apply_entry["detail"]["evidence"]["evaluator_version"] == _EVALUATOR_VERSION

    # The canonical promotion contract recorded it, traceable by version.
    trace = asyncio.run(_trace(dag_id, 1))
    assert trace is not None
    assert trace.record.approval.policy_id == "optimizer-auto-promotion/strict-improvement"
    assert trace.record.prior_content_hash == hash_before
    assert set(trace.record.evidence.evaluation_run_ids) >= {"eval-run-1", "eval-run-2"}

    # A second, different improvement promotes v2; v1 stays addressable and
    # byte-identical (history does not change).
    v1 = asyncio.run(template_store().get(dag_id, version=1))
    assert v1 is not None
    _seed_retry_signal(dag_id, dag["nodes"][1]["id"])
    monkeypatch.setattr(
        opt,
        "_propose_for_snapshot",
        lambda snap: [
            {
                "class": opt.CLASS_AUTO_APPLY,
                "kind": opt.KIND_RETRY_COUNT,
                "field_path": f"nodes[{snap.target_node_id}].config.max_retries",
                "to_value": 5,
                "rationale": "a larger retry budget",
            }
        ],
    )
    # The incumbent is now the promoted content; the second candidate adds a
    # larger retry budget on top of it.
    harness = _EvaluatorHarness(
        baseline_total=10, candidate_total=14, source=dict(stores.dags[dag_id])
    )
    harness.install(monkeypatch)
    second = _run(admin_client, dag_id, workspace_id)
    assert second.status_code == 200, second.text
    assert second.json()["auto_applied"] == 1
    assert asyncio.run(_versions(dag_id)) == [1, 2]
    v1_after = asyncio.run(template_store().get(dag_id, version=1))
    assert v1_after is not None and v1_after.content_hash == v1.content_hash
    assert stores.dags[dag_id]["nodes"][1]["config"]["max_retries"] == 5
    second_audit = _promotion_audit(dag_id)
    assert [e["action"] for e in second_audit].count("template_promotion_committed") == 2


async def _trace(dag_id: str, version: int):
    from services.optimizer_candidates import promotion_contract

    from maistro.governance.promotion import PromotionScope

    return promotion_contract().ledger.trace(PromotionScope.TEMPLATE, dag_id, version)


# --- AC: concurrent calls with the same source version -------------------------


def test_concurrent_runs_share_one_paid_evaluation_and_yield_one_winner(
    admin_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two optimizer runs over the same source version promote ONE winning
    version; the loser is explicit (`stale`, naming the competing version),
    the candidate is judged once, and exactly one promotion is audited."""
    import stores
    from services.optimizer_candidates import template_store

    dag = _real_dag(admin_client, "Gate: concurrent")
    dag_id = dag["id"]
    _seed_retry_signal(dag_id, dag["nodes"][1]["id"])
    workspace_id = _workspace(admin_client)
    harness = _EvaluatorHarness(
        baseline_total=10, candidate_total=12, yield_control=True, source=dag
    ).install(monkeypatch)

    async def _both() -> list[dict[str, Any]]:
        import httpx
        from main import app

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            login = await client.post(
                "/v1/auth/login", json={"username": "testadmin", "password": "adminpass"}
            )
            assert login.status_code == 200, login.text
            responses = await asyncio.gather(
                *[
                    client.post(
                        f"/v1/optimizer/{dag_id}/run?apply_auto=true&workspace_id={workspace_id}"
                    )
                    for _ in range(2)
                ]
            )
            assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
            return [r.json() for r in responses]

    bodies = asyncio.run(_both())

    retries = [_retry_proposal(b) for b in bodies]
    applied = [p for p in retries if p["applied"]]
    assert len(applied) == 1, retries
    assert applied[0]["resulting_version"] == 1
    loser = next(p for p in retries if not p["applied"])
    assert loser["apply_outcome"] == "stale"
    assert loser["decision"] == "pending"
    assert loser["competing_version"] == 1
    # One winning promotion: one version, one committed audit entry.
    assert asyncio.run(_versions(dag_id)) == [1]
    assert asyncio.run(template_store().lifecycle_of(dag_id, 1)) == "active"
    assert [e["action"] for e in _promotion_audit(dag_id)].count(
        "template_promotion_committed"
    ) == 1
    # The idempotent candidate was judged once, not once per caller.
    assert harness.candidate_evaluations == 1
    assert harness.baseline_evaluations == 1
    # The persisted rows agree with both responses.
    for p in retries:
        stored = stores.optimizer_proposals[p["id"]]
        assert stored["apply_outcome"] == p["apply_outcome"]
        assert stored["applied"] is p["applied"]
    assert sum(b["auto_applied"] for b in bodies) == 1


# --- AC: the order is evaluation BEFORE promotion ------------------------------


def test_route_orders_evaluation_before_promotion_in_source() -> None:
    """The route's phase calls appear in the order propose → evaluate → promote.
    Swapping evaluation and apply re-introduces the #2501 defect, so the order
    is pinned on the source, not only on behaviour."""
    route = _BACKEND / "routes" / "optimizer.py"
    tree = ast.parse(route.read_text())
    handler = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "trigger_optimizer"
    )
    # ``ast.walk`` is breadth-first; source order is what the test pins.
    calls = [
        node.func.id
        for node in sorted(
            ast.walk(handler), key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0))
        )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert "run_optimizer" in calls
    assert "evaluate_staged_proposals" in calls
    assert "promote_evaluated" in calls
    assert (
        calls.index("run_optimizer")
        < calls.index("evaluate_staged_proposals")
        < calls.index("promote_evaluated")
    )
    # And the route never commits a candidate itself.
    assert "commit_candidate" not in calls
    assert "_apply_auto_proposal" not in calls


def test_route_never_scores_a_failed_baseline_as_zero() -> None:
    """The literal `baseline = 0.0` fallback is gone from the route source."""
    route = (_BACKEND / "routes" / "optimizer.py").read_text()
    assert "baseline = 0.0" not in route
    assert (
        "except Exception:" not in route.split("def trigger_optimizer")[1].split("@router.get")[0]
    )


# --- store seams: staging, evidence quality, and refusals ---------------------


async def test_run_optimizer_alone_stages_but_never_promotes() -> None:
    """Phase 1 only: `run_optimizer(apply_auto=True)` stages a concrete
    candidate and reports it `staged` — no version, no descriptor change, no
    promotion audit. Promotion belongs to phases 3 and 4."""
    from services.optimizer import run_optimizer

    snapshot = _seed_dag("d-stage")
    _seed_retry_signal("d-stage", "n1")
    out = await run_optimizer("d-stage", apply_auto=True, actor="optimizer-bot", workspace_id="ws")
    retry = _retry_proposal(out)
    assert out["auto_applied"] == 0
    assert retry["applied"] is False
    assert retry["apply_outcome"] == "staged"
    assert retry["decision"] == "pending"
    assert retry["staged_candidate_hash"]
    assert retry["staged_candidate_hash"] != retry["source_dag_hash"]
    import stores

    assert stores.dags["d-stage"] == snapshot
    assert await _versions("d-stage") == []
    assert _promotion_audit("d-stage") == []


@pytest.mark.parametrize(
    ("harness_kwargs", "fragment"),
    [
        pytest.param({"drop_lineage": True}, "lineage", id="no-evaluation-run-id"),
        pytest.param(
            {"candidate_error": "InvocationDenied: billing"}, "refused", id="candidate-refused"
        ),
        pytest.param(
            {"candidate_raises": RuntimeError("variant failed")}, "failed", id="candidate-failed"
        ),
    ],
)
async def test_candidate_without_completed_evaluation_is_unevaluated(
    monkeypatch: pytest.MonkeyPatch, harness_kwargs: dict[str, Any], fragment: str
) -> None:
    """A candidate whose evaluation did not complete — no judge Run id, a
    governed-egress refusal, a failed variant run — is `unevaluated`, never
    promoted, whatever its score would have been."""
    import services.optimizer as opt

    dag_id = "d-unevaluated"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=99, **harness_kwargs).install(monkeypatch)
    scope = _scope()
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=scope
        )
    )
    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    retry = _retry_proposal(out)
    assert out["auto_applied"] == 0
    assert retry["apply_outcome"] == "unevaluated"
    assert fragment in retry["apply_detail"]
    assert await _versions(dag_id) == []
    assert _promotion_audit(dag_id) == []


async def test_self_approval_by_the_authoring_path_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The optimizer authored the candidate; it cannot also be the authority
    that approves it. A run whose only approver is `optimizer` is refused by
    the canonical contract's self-approval fence."""
    import services.optimizer as opt

    dag_id = "d-self"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="optimizer", workspace_id="ws")
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="optimizer", workspace_id="ws", evaluation_ran=True
    )
    retry = _retry_proposal(out)
    assert out["auto_applied"] == 0
    assert retry["applied"] is False
    assert retry["apply_outcome"] == "failed"
    assert "self-approval" in retry["apply_detail"]
    assert await _versions(dag_id) == []


async def test_rejection_during_evaluation_blocks_auto_promotion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A proposal a human rejected while its evaluation was running is never
    promoted (#2501 review): `promote_evaluated` re-reads the stored decision,
    the commit fence refuses under the promotion lock, and `_record_auto_apply`
    cannot overwrite the rejection with `accepted`."""
    import services.optimizer as opt
    import stores

    dag_id = "d-rejected-mid-flight"
    snapshot = _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    await opt.record_decision(
        _retry_proposal(out)["id"], "rejected", actor="bob", workspace_id="ws"
    )
    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    retry = _retry_proposal(out)
    assert out["auto_applied"] == 0
    assert retry["applied"] is False
    assert retry["apply_outcome"] == "unevaluated"
    assert "rejected by bob" in retry["apply_detail"]
    stored = stores.optimizer_proposals[retry["id"]]
    assert stored["decision"] == "rejected"
    assert stored["decided_by"] == "bob"
    assert stores.dags[dag_id] == snapshot
    assert await _versions(dag_id) == []
    assert _promotion_audit(dag_id) == []


async def test_promotion_failure_leaves_incumbent_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The policy approved and the evidence was complete, but the promotion
    itself failed (the committed-audit sink was down): the incumbent is
    byte-identical, nothing is active, and the outcome is `failed`."""
    import routes.audit as audit_routes
    import services.optimizer as opt

    dag_id = "d-promote-fails"
    snapshot = _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    real_log_audit = audit_routes.log_audit

    def _failing_audit(action: str, *args: Any, **kw: Any) -> None:
        if action == "template_promotion_committed":
            raise RuntimeError("audit sink down")
        real_log_audit(action, *args, **kw)

    monkeypatch.setattr(audit_routes, "log_audit", _failing_audit)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    retry = _retry_proposal(out)
    assert out["auto_applied"] == 0
    assert retry["apply_outcome"] == "failed"
    assert retry["applied"] is False
    import stores

    assert stores.dags[dag_id] == snapshot
    assert await _versions(dag_id) == [1]  # registered, compensated back to candidate
    from services.optimizer_candidates import template_store

    assert await template_store().lifecycle_of(dag_id, 1) == "candidate"
    # The contract ledger holds no record for a version that never activated.
    assert await _trace(dag_id, 1) is None


async def test_evaluation_and_apply_records_survive_a_restart_over_sqlite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    """Evaluation evidence and the final apply outcome reach the durable
    backend (#2501 review): ``JsonStore`` persists exclusively on
    ``__setitem__``, so annotation that only mutated the cached row left a
    restart reading the proposal back as pending, unapplied, and without the
    lineage its promotion stood on."""
    import services.optimizer as opt
    import stores

    from maistro.state import PersistedStore, State

    state = State(db_path=str(tmp_path / "conductor-state.db"))
    persisted = PersistedStore(state)
    persisted.initialize()
    stores.configure_persistence(persisted)
    try:
        dag_id = "d-durable-annotations"
        _seed_dag(dag_id)
        _seed_retry_signal(dag_id, "n1")
        _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
        out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
        out.update(
            await opt.evaluate_staged_proposals(
                dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
            )
        )
        out["auto_applied"] = await opt.promote_evaluated(
            dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
        )
        retry = _retry_proposal(out)
        assert out["auto_applied"] == 1
        assert retry["applied"] is True
        assert retry["decision"] == "accepted"

        # The restart: drop the process-local dicts and reload what a fresh
        # boot would read from SQLite.
        for store in (stores.optimizer_proposals, stores.dags):
            store._data = {}
            store.initialize()

        row = stores.optimizer_proposals[retry["id"]]
        assert row["decision"] == "accepted"
        assert row["applied"] is True
        assert row["apply_outcome"] == "applied"
        assert row["resulting_version"] == retry["resulting_version"]
        # The evidence the contract approval stood on survives too.
        assert row["validation"]["status"] == "improved"
        assert row["validation"]["candidate_hash"] == retry["validation"]["candidate_hash"]
        assert row["baseline_score"] == retry["baseline_score"]
        assert row["validated"] is True
    finally:
        stores.configure_persistence(None)
        state.close()


def _scope():
    from services.dag_execution_scope import DagExecutionScope

    return DagExecutionScope(workspace_id="ws", project_id="proj", user_id="alice")


def _dag(dag_id: str) -> dict[str, Any]:
    import stores

    return stores.dags[dag_id]


def test_evaluator_reports_its_version() -> None:
    """The evaluator version the evidence fence requires is the evaluator's
    own, not a constant the gate invents."""
    import services.benchmark_eval as benchmark_eval

    assert benchmark_eval.BENCHMARK_EVAL_VERSION == _EVALUATOR_VERSION
    source = pathlib.Path(benchmark_eval.__file__).read_text()
    # Stamped on the success payload, beside the Run and Invocation lineage.
    assert 'score["evaluator_version"] = BENCHMARK_EVAL_VERSION' in source


# --- refusal shapes the promotion gate maps (CI repair round, #2501) ----------
#
# The diff-coverage floor failed the first merge-queue evaluation of this branch
# on exactly the branches below: an already-classified AUTO_APPLY row and a
# PROPOSE row in a measured pass, the snapshot-drift / no-op / version-skew
# refusals inside the staged-candidate evaluation, the promotion-side mirrors of
# those refusals in `optimizer_candidates`, and the typed-unavailable arcs of
# the validation gate. Each test here drives one of those branches through the
# same seams the route uses.


def _seed_latency_signal(dag_id: str, node_id: str) -> None:
    """p95 latency far above the threshold, every run completed: the one signal
    whose AUTO_APPLY kind (`edge_weight_tune`) has no applicable mutation, so
    staging classifies it `unsupported` instead of staging a candidate."""
    from services.node_metrics_store import NodeObservation, get_store

    store = get_store()
    for i in range(10):
        store.append(
            NodeObservation(
                run_id=f"rl-{i}",
                node_id=node_id,
                node_kind="worker",
                project_id="p",
                dag_id=dag_id,
                phase="COMPLETED",
                latency_ms=6_000,
            )
        )


def _seed_topology_verdict(
    dag_id: str, node_id: str = "n1", to_value: str = "Answer in numbered steps."
) -> None:
    """One eval-judge verdict carrying a topology proposal: the PROPOSE-only
    signal. `score` 50 keeps the eval contribution positive so the snapshot
    ranks above the priority floor."""
    import stores

    stores.eval_verdicts[f"verdict-{dag_id}"] = {
        "dag_id": dag_id,
        "scored_at": "2026-11-20T00:00:00+00:00",
        "score": 50,
        "evaluator_version": _EVALUATOR_VERSION,
        "topology_proposal": {
            "kind": "rewrite_prompt",
            "target_node_id": node_id,
            "to_value": to_value,
            "expected_improvement": "clearer instructions",
        },
    }


def _validation(
    candidate_hash: str,
    *,
    baseline_version: str = _EVALUATOR_VERSION,
    candidate_version: str = _EVALUATOR_VERSION,
) -> dict[str, Any]:
    """A completed-evaluation record with full lineage, as `_annotate` writes it."""
    return {
        "status": "improved",
        "baseline_score": 10.0,
        "variant_b_score": 20.0,
        "improvement": 10.0,
        "evaluator_version": candidate_version,
        "baseline": {
            "run_id": "run-b",
            "evaluation_run_id": "eval-b",
            "invocation_id": "inv-b",
            "evaluator_version": baseline_version,
            "usage": None,
        },
        "candidate": {
            "run_id": "run-c",
            "evaluation_run_id": "eval-c",
            "invocation_id": "inv-c",
            "evaluator_version": candidate_version,
            "usage": None,
        },
        "candidate_hash": candidate_hash,
    }


def _candidate_over(snapshot: dict[str, Any], **config: Any) -> dict[str, Any]:
    """The incumbent plus one node-config change — a buildable candidate shape."""
    candidate = copy.deepcopy(snapshot)
    node = candidate["nodes"][0]
    node.setdefault("config", {}).update(config)
    return candidate


def _staged_payload(
    dag_id: str, source_hash: str, *, proposal_id: str, **extra: Any
) -> dict[str, Any]:
    """The proposal fields `promote_evaluated_candidate` reads off a staged row."""
    payload: dict[str, Any] = {
        "id": proposal_id,
        "dag_id": dag_id,
        "target_node_id": "n1",
        "class": "auto_apply",
        "kind": "retry_count_tune",
        "field_path": "nodes[n1].config.max_retries",
        "rationale": "staged by the test",
        "source_dag_hash": source_hash,
        "workspace_id": "ws",
        "to_value": 3,
    }
    payload.update(extra)
    return payload


async def test_classified_auto_apply_is_reported_without_a_variant_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An AUTO_APPLY row already classified at staging (`edge_weight_tune` has
    no applicable mutation) costs no variant run: the measured pass stamps the
    classification as its verdict and moves on."""
    import services.optimizer as opt

    dag_id = "d-classified"
    _seed_dag(dag_id)
    _seed_latency_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    assert [p["kind"] for p in out["proposals"]] == ["edge_weight_tune"]
    payload = out["proposals"][0]
    assert payload["apply_outcome"] == "unsupported"

    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert out["validated"] is True  # the incumbent itself measured fine
    assert out["proposals_tested"] == 0  # a classified row needs no measurement
    assert payload["validation"]["status"] == "unsupported"
    assert "no applicable mutation" in payload["validation"]["reason"]
    assert payload["apply_outcome"] == "unsupported"

    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert out["auto_applied"] == 0
    assert await _versions(dag_id) == []


async def test_propose_only_kind_is_measured_advisory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PROPOSE row in a measured pass gets the real comparison as advisory
    evidence on the row — measured, annotated, and never promotable."""
    import services.optimizer as opt

    dag_id = "d-propose"
    snapshot = _seed_dag(dag_id)
    _seed_topology_verdict(dag_id)
    _EvaluatorHarness(baseline_total=10, candidate_total=5, source=snapshot).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    assert [p["class"] for p in out["proposals"]] == ["propose"]
    payload = out["proposals"][0]
    assert payload["apply_outcome"] is None  # never staged, never promotable

    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert out["proposals_tested"] == 1
    assert payload["validated"] is False
    assert payload["variant_b_score"] == 10.0  # measured, and not an improvement
    assert payload["validation"]["status"] == "not_improving"
    assert await _versions(dag_id) == []


async def test_propose_only_measurement_failure_is_typed_unevaluated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PROPOSE variant whose measurement is refused stays `unevaluated` on
    the row — advisory evidence of absence, never a fabricated score."""
    import services.optimizer as opt

    dag_id = "d-propose-refused"
    snapshot = _seed_dag(dag_id)
    _seed_topology_verdict(dag_id)
    _EvaluatorHarness(
        baseline_total=10,
        other_error="InvocationDenied: billing",
        source=snapshot,
    ).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    payload = out["proposals"][0]

    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert out["proposals_tested"] == 1
    assert payload["validated"] is False
    assert "variant_b_score" not in payload  # nothing was measured
    assert payload["validation"]["status"] == "unevaluated"
    assert "unmeasured" in payload["validation"]["reason"]
    assert "refused" in payload["validation"]["reason"]


async def test_hill_climb_unavailable_variants_are_reported_not_scored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With every variant measurement refused, the hill-climb reports typed
    absences — no model entry, no param entry, and never a synthetic score."""
    import services.optimizer as opt

    dag_id = "d-hill-unavailable"
    snapshot = _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    harness = _EvaluatorHarness(
        baseline_total=10,
        candidate_error="InvocationDenied: billing",
        other_error="InvocationDenied: billing",
        source=snapshot,
    ).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert retry["validation"]["status"] == "unevaluated"  # the staged candidate too
    # The sweep still ran — every model and parameter variant was measured —
    # but none of it is scoreable evidence, so the summary reports an empty
    # hill-climb rather than fabricated winners.
    assert harness.count("other") > 0
    assert harness.count("candidate") > 0
    assert out["hill_climb"] == []
    assert await _versions(dag_id) == []


async def test_staged_snapshot_drift_is_refused_before_measurement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A staged row whose recorded candidate hash no longer matches the rebuilt
    snapshot is refused without spending a measurement: what is validated must
    be what a promotion would commit."""
    import services.optimizer as opt

    dag_id = "d-stage-drift"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    harness = _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    retry["staged_candidate_hash"] = "tampered"

    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert harness.candidate_evaluations == 0  # refused before any variant run
    assert retry["validation"]["status"] == "failed"
    assert "rebuilt candidate differs" in retry["validation"]["reason"]

    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert out["auto_applied"] == 0
    assert retry["apply_outcome"] == "failed"
    assert await _versions(dag_id) == []


async def test_noop_candidate_is_reported_not_promoted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A staged candidate whose mutation leaves the incumbent byte-identical
    (the retry budget is already 3) is a reported `no_op`, never a promotion
    of the same content under a new version."""
    import services.optimizer as opt

    dag_id = "d-noop"
    snapshot = _seed_dag(dag_id)
    snapshot["nodes"][0]["config"] = {"max_retries": 3}
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    assert retry["staged_candidate_hash"] == retry["source_dag_hash"]

    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert retry["validation"]["status"] == "no_op"
    assert "identical to the incumbent" in retry["validation"]["reason"]

    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert out["auto_applied"] == 0
    assert retry["apply_outcome"] == "no_op"
    assert await _versions(dag_id) == []


def _skew_candidate_measurement(
    monkeypatch: pytest.MonkeyPatch, dag_id: str, measured: Any
) -> None:
    """Serve `measured` for every snapshot that is not the live incumbent, and
    let the real (harness) measurement stand for the incumbent itself."""
    import services.validation_gate as validation_gate
    import stores
    from services.optimizer_candidates import snapshot_hash

    real = validation_gate.score_variant

    async def skewed(dag_data: Any, *, scope: Any) -> Any:
        if snapshot_hash(dag_data) == snapshot_hash(stores.dags[dag_id]):
            return await real(dag_data, scope=scope)
        return measured

    monkeypatch.setattr(validation_gate, "score_variant", skewed)


async def test_evaluator_version_skew_between_incumbent_and_candidate_is_unevaluated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A candidate judged by a different evaluator version than the incumbent
    is not comparable evidence: the verdict is `unevaluated` and nothing is
    promoted on it."""
    import services.optimizer as opt
    from services.validation_gate import ScoredRun

    dag_id = "d-skew"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=99).install(monkeypatch)
    _skew_candidate_measurement(
        monkeypatch,
        dag_id,
        ScoredRun(
            status="available",
            score=99.0,
            run_id="run-skew",
            evaluation_run_id="eval-skew",
            invocation_id="inv-skew",
            evaluator_version="benchmark-eval/2",
        ),
    )
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert retry["validation"]["status"] == "unevaluated"
    assert "different evaluator versions" in retry["validation"]["reason"]
    assert "benchmark-eval/1" in retry["validation"]["reason"]
    assert "benchmark-eval/2" in retry["validation"]["reason"]

    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert out["auto_applied"] == 0
    assert await _versions(dag_id) == []


async def test_available_measurement_without_a_score_is_unevaluated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A measurement that completed but carries no number is `unevaluated`,
    not a zero and not an improvement — the narrow guard behind the typed
    evidence contract."""
    import services.optimizer as opt
    from services.validation_gate import ScoredRun

    dag_id = "d-scoreless"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    _skew_candidate_measurement(
        monkeypatch,
        dag_id,
        ScoredRun(
            status="available",
            score=None,
            run_id="run-scoreless",
            evaluation_run_id="eval-scoreless",
            evaluator_version=_EVALUATOR_VERSION,
        ),
    )
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert retry["validation"]["status"] == "unevaluated"
    assert retry["validation"]["reason"] == "candidate measurement carried no score"
    assert await _versions(dag_id) == []


async def test_annotations_for_rows_missing_from_the_store_persist_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Annotating a proposal whose row has already left the store (a restart
    between staging and evaluation) still reports the verdict in the response
    and persists nothing — no resurrection, no phantom row."""
    import services.optimizer as opt
    import stores

    dag_id = "d-ghost-row"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    _wipe(stores.optimizer_proposals)
    assert not stores.optimizer_proposals

    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert out["proposals_tested"] == 1
    assert retry["validation"]["status"] == "improved"  # reported in the response
    assert not stores.optimizer_proposals  # and nowhere else
    assert await _versions(dag_id) == []


async def test_promotion_refuses_candidate_drifted_after_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A staged row whose mutation changed after its validation completed is
    refused at promotion: the approval was for the validated snapshot, not for
    whatever the row now rebuilds to."""
    import services.optimizer as opt

    dag_id = "d-promote-drift"
    _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20).install(monkeypatch)
    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(out)
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    assert retry["validation"]["status"] == "improved"
    retry["to_value"] = 9  # the mutation changed under the completed validation

    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert out["auto_applied"] == 0
    assert retry["apply_outcome"] == "failed"
    assert "candidate content drifted" in retry["apply_detail"]
    assert await _versions(dag_id) == []


async def test_commit_refuses_a_proposal_rejected_under_the_promotion_lock() -> None:
    """The commit's decision fence re-reads the stored row under the promotion
    lock: a rejection recorded while evaluation ran is honored even by a caller
    that never saw it."""
    import stores
    from services.optimizer_candidates import commit_candidate, snapshot_hash

    dag_id = "d-commit-rejected"
    snapshot = _seed_dag(dag_id)
    candidate = _candidate_over(snapshot, max_retries=3)
    stores.optimizer_proposals["p-rejected"] = {
        "decision": "rejected",
        "decided_by": "carol",
    }
    record = await commit_candidate(
        dag_id,
        candidate,
        actor="alice",
        proposal_id="p-rejected",
        source_hash=snapshot_hash(snapshot),
    )
    assert record["outcome"] == "unevaluated"
    assert "rejected by carol" in record["detail"]
    assert await _versions(dag_id) == []
    assert not [
        e for e in _promotion_audit(dag_id) if e["action"] != "optimizer_apply"
    ]  # the fence audited the refusal, and promoted nothing


async def test_commit_refuses_an_approval_whose_version_is_no_longer_next() -> None:
    """An approval that already minted a version binds the commit to that
    number; when the registration moved past it, the commit refuses as stale
    instead of writing a version the approval is not about."""
    from services.optimizer_candidates import commit_candidate, snapshot_hash

    dag_id = "d-commit-version"
    snapshot = _seed_dag(dag_id)
    candidate = _candidate_over(snapshot, max_retries=3)
    record = await commit_candidate(
        dag_id,
        candidate,
        actor="alice",
        proposal_id="p-stale-approval",
        source_hash=snapshot_hash(snapshot),
        version=2,  # the store's next version is 1
    )
    assert record["outcome"] == "stale"
    assert "no longer the next version" in record["detail"]
    assert await _versions(dag_id) == []


async def test_promotion_contract_seam_roundtrip() -> None:
    """The explicit contract seam (tests, engine bridge) replaces the lazily
    built default and resets back to it."""
    from services.optimizer_candidates import (
        PROTECTED_REFS,
        promotion_contract,
        set_promotion_contract,
    )

    from maistro.governance.promotion import PromotionContract, PromotionLedger

    custom = PromotionContract(PROTECTED_REFS, PromotionLedger())
    set_promotion_contract(custom)
    try:
        assert promotion_contract() is custom
    finally:
        set_promotion_contract(None)
    assert promotion_contract() is not custom  # the lazily built default is back


async def test_human_edit_past_promoted_content_promotes_as_unversioned_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a human edits the editable surface past the promoted content, the
    next candidate's base is unversioned content (0), but the version minted is
    still one past the ledger head — history never repeats a number."""
    import services.optimizer as opt
    import stores

    dag_id = "d-edited-base"
    snapshot = _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20, source=snapshot).install(monkeypatch)

    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert out["auto_applied"] == 1
    assert await _trace(dag_id, 1) is not None

    # The human edit: the retry budget the promotion just committed is gone
    # from the editable surface, so the descriptor no longer holds the content
    # version 1 was recorded with.
    stores.dags[dag_id]["nodes"][0].pop("config", None)
    _EvaluatorHarness(baseline_total=10, candidate_total=20, source=dict(_dag(dag_id))).install(
        monkeypatch
    )
    second = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    retry = _retry_proposal(second)
    assert retry["source_dag_hash"] != retry["staged_candidate_hash"]
    second.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), second["proposals"], scope=_scope()
        )
    )
    second["auto_applied"] = await opt.promote_evaluated(
        dag_id, second["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    assert second["auto_applied"] == 1
    assert retry["resulting_version"] == 2  # one past the ledger head
    assert await _versions(dag_id) == [1, 2]
    assert await _trace(dag_id, 2) is not None


async def test_promotion_refuses_cross_version_evaluator_evidence() -> None:
    """Evidence whose baseline and candidate were judged by different evaluator
    versions is incomplete at the promotion contract, whatever the scores say."""
    from services.optimizer_candidates import promote_evaluated_candidate, snapshot_hash

    dag_id = "d-promote-skew"
    snapshot = _seed_dag(dag_id)
    candidate = _candidate_over(snapshot, max_retries=3)
    payload = _staged_payload(dag_id, snapshot_hash(snapshot), proposal_id="p-skew")
    validation = _validation(
        snapshot_hash(candidate),
        baseline_version="benchmark-eval/1",
        candidate_version="benchmark-eval/2",
    )
    record = await promote_evaluated_candidate(
        dag_id,
        candidate,
        proposal=payload,
        actor="alice",
        validation=validation,
    )
    assert record["outcome"] == "unevaluated"
    assert "different evaluator versions" in record["detail"]
    assert await _versions(dag_id) == []


async def test_promotion_reports_an_unreadable_template_store() -> None:
    """A template store that cannot answer whether a version is active stops
    the promotion as a reported failure — the incumbent is untouched."""
    from services.optimizer_candidates import (
        promote_evaluated_candidate,
        set_template_store,
        snapshot_hash,
    )

    class _Unreadable:
        """A store that lists a version but cannot say whether it is active —
        the shape of a half-open connection to the template backend."""

        async def versions(self, _dag_id: str) -> list[int]:
            return [1]

        async def lifecycle_of(self, _dag_id: str, _version: int) -> str:
            raise RuntimeError("connection refused")

    dag_id = "d-store-unreadable"
    snapshot = _seed_dag(dag_id)
    candidate = _candidate_over(snapshot, max_retries=3)
    payload = _staged_payload(dag_id, snapshot_hash(snapshot), proposal_id="p-unreadable")
    set_template_store(_Unreadable())
    try:
        record = await promote_evaluated_candidate(
            dag_id,
            candidate,
            proposal=payload,
            actor="alice",
            validation=_validation(snapshot_hash(candidate)),
        )
    finally:
        set_template_store(None)
    assert record["outcome"] == "failed"
    assert "template store unreadable" in record["detail"]
    assert await _versions(dag_id) == []


async def test_promotion_reports_an_approval_that_cannot_be_stated() -> None:
    """An auto-promotion with no deciding authority cannot state its approval;
    the contract records a failed attempt, not an anonymous promotion."""
    from services.optimizer_candidates import promote_evaluated_candidate, snapshot_hash

    dag_id = "d-no-approver"
    snapshot = _seed_dag(dag_id)
    candidate = _candidate_over(snapshot, max_retries=3)
    payload = _staged_payload(dag_id, snapshot_hash(snapshot), proposal_id="p-no-approver")
    record = await promote_evaluated_candidate(
        dag_id,
        candidate,
        proposal=payload,
        actor="",  # no deciding authority
        validation=_validation(snapshot_hash(candidate)),
    )
    assert record["outcome"] == "failed"
    assert "approval could not be stated" in record["detail"]
    assert await _versions(dag_id) == []


async def test_losing_promotion_still_names_the_competing_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the commit loses the race after the approval minted a version, the
    losing pass still learns which version won the base — the CAS evidence the
    issue's concurrency criterion asks for."""
    import services.optimizer_candidates as optimizer_candidates
    from services.optimizer_candidates import promote_evaluated_candidate, snapshot_hash

    dag_id = "d-competing"
    snapshot = _seed_dag(dag_id)
    _seed_retry_signal(dag_id, "n1")
    _EvaluatorHarness(baseline_total=10, candidate_total=20, source=snapshot).install(monkeypatch)
    out = await optimizer_first_promotion(dag_id)
    assert out["auto_applied"] == 1
    assert await _versions(dag_id) == [1]

    second = _staged_payload(
        dag_id,
        snapshot_hash(_dag(dag_id)),
        proposal_id="p-second",
        to_value=5,
    )
    candidate = _candidate_over(_dag(dag_id), max_retries=5)
    validation = _validation(snapshot_hash(candidate))

    async def losing_commit(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        # A concurrent pass won the registration race; the refusal carries no
        # competing version of its own.
        return {
            "outcome": "stale",
            "detail": "a concurrent promotion registered version 2 first",
            "candidate_hash": snapshot_hash(candidate),
            "resulting_version": None,
        }

    monkeypatch.setattr(optimizer_candidates, "commit_candidate", losing_commit)
    record = await promote_evaluated_candidate(
        dag_id,
        candidate,
        proposal=second,
        actor="alice",
        validation=validation,
    )
    assert record["outcome"] == "stale"
    assert record["competing_version"] == 1
    assert await _versions(dag_id) == [1]  # the loser promoted nothing
    assert await _trace(dag_id, 2) is None  # and recorded no ledger entry


async def optimizer_first_promotion(dag_id: str) -> dict[str, Any]:
    """Stage, evaluate and promote one improving candidate (the shared prologue
    of the two-promotion tests)."""
    import services.optimizer as opt

    out = await opt.run_optimizer(dag_id, apply_auto=True, actor="alice", workspace_id="ws")
    out.update(
        await opt.evaluate_staged_proposals(
            dag_id, dict(_dag(dag_id)), out["proposals"], scope=_scope()
        )
    )
    out["auto_applied"] = await opt.promote_evaluated(
        dag_id, out["proposals"], actor="alice", workspace_id="ws", evaluation_ran=True
    )
    return out


@pytest.mark.parametrize(
    ("slug", "expected_outcome", "fragment"),
    [
        pytest.param(
            "incomplete-evidence",
            "unevaluated",
            "evidence incomplete",
            id="evidence-without-run-ids",
        ),
        pytest.param(
            "moved-base",
            "stale",
            "DAG changed while the candidate was being approved",
            id="descriptor-moved-before-approval",
        ),
        pytest.param(
            "unchanged-content",
            "no_op",
            "equals the current content",
            id="candidate-redeclares-the-incumbent",
        ),
        pytest.param(
            "protected-constituent",
            "unsupported",
            "own evaluator/security constitution",
            id="candidate-edits-a-protected-ref",
        ),
    ],
)
async def test_promotion_gate_refusals_map_to_truthful_outcomes(
    slug: str,
    expected_outcome: str,
    fragment: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each canonical fence refusal lands as its truthful non-applied outcome
    on the apply record — `unevaluated`, `stale`, `no_op`, `unsupported` — with
    the incumbent untouched and nothing appended to the ledger."""
    import stores
    from services.optimizer_candidates import (
        promote_evaluated_candidate,
        set_promotion_contract,
        snapshot_hash,
    )

    from maistro.governance.promotion import PromotionContract, PromotionLedger, PromotionScope

    dag_id = f"d-fence-{slug}"
    snapshot = _seed_dag(dag_id)
    if slug == "unchanged-content":
        candidate = copy.deepcopy(snapshot)  # re-declares the incumbent
    else:
        candidate = _candidate_over(snapshot, max_retries=3)
    payload = _staged_payload(dag_id, snapshot_hash(snapshot), proposal_id=f"p-{slug}")
    if slug == "protected-constituent":
        payload["field_path"] = "nodes/n1/prompt"  # a ref a protected prefix covers
        protected = {scope: frozenset({"nodes/"}) for scope in PromotionScope}
        set_promotion_contract(PromotionContract(protected, PromotionLedger()))
    elif slug == "moved-base":
        stores.dags[dag_id]["name"] = "Moved while the approval was pending"
    try:
        if slug == "incomplete-evidence":
            # Versions agree, but no evaluation Run is cited.
            validation = {
                "status": "improved",
                "baseline_score": 10.0,
                "variant_b_score": 20.0,
                "baseline": {"evaluator_version": _EVALUATOR_VERSION},
                "candidate": {"evaluator_version": _EVALUATOR_VERSION},
                "candidate_hash": snapshot_hash(candidate),
            }
        else:
            validation = _validation(snapshot_hash(candidate))
        record = await promote_evaluated_candidate(
            dag_id,
            candidate,
            proposal=payload,
            actor="alice",
            validation=validation,
        )
    finally:
        set_promotion_contract(None)
    assert record["outcome"] == expected_outcome
    assert fragment in record["detail"]
    assert await _versions(dag_id) == []


async def test_a_late_inflight_callback_never_evicts_a_newer_measurement() -> None:
    """`_shared`'s cleanup callback removes only its own entry: when a newer
    measurement already took the slot, the late callback leaves it alone, and
    the newer entry is still cleaned up by its own callback."""
    from services.validation_gate import ScoredRun, _inflight, _shared

    key = ("ws", "proj", "alice", "late-callback-key")

    async def first_measure() -> ScoredRun:
        await asyncio.sleep(0)
        return ScoredRun(status="available", score=1.0)

    async def second_measure() -> ScoredRun:
        return ScoredRun(status="available", score=2.0)

    first = asyncio.ensure_future(_shared(key, first_measure))
    await asyncio.sleep(0)  # the measurement task is registered under the key
    newer: Any = object()  # stands in for a newer measurement owning the slot
    _inflight[key] = newer
    await first
    assert _inflight.get(key) is newer  # the late callback did NOT evict it
    del _inflight[key]  # the stand-in has no lifecycle of its own

    second = asyncio.ensure_future(_shared(key, second_measure))
    assert (await second).score == 2.0
    await asyncio.sleep(0)  # let the second entry's own callback run
    assert key not in _inflight  # it cleans up after itself


async def test_an_incomplete_execution_is_unavailable_with_its_run_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A snapshot whose execution returns without completing is typed
    unavailable evidence carrying the Run it did start — not a zero."""
    import services.graph_runner as graph_runner
    from services.validation_gate import score_variant

    async def incomplete(dag_data: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "status": "failed",
            "run_id": "run-partial",
            "workspace_id": "ws",
            "project_id": "proj",
            "node_results": {},
        }

    monkeypatch.setattr(graph_runner, "execute_dag", incomplete)
    measured = await score_variant({"nodes": []}, scope=_scope())
    assert measured.available is False
    assert measured.run_id == "run-partial"
    assert "did not complete" in measured.reason


async def test_an_evaluator_answer_that_is_not_a_score_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An evaluator that answers with something other than a score record is
    typed unavailable, and the executed Run is still named."""
    import services.benchmark_eval as benchmark_eval
    import services.graph_runner as graph_runner
    from services.validation_gate import score_variant

    async def executed(dag_data: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "status": "completed",
            "run_id": "run-judged",
            "workspace_id": "ws",
            "project_id": "proj",
            "node_results": {},
        }

    async def not_a_score(result: Any, task: Any) -> Any:
        return "looks great"

    monkeypatch.setattr(graph_runner, "execute_dag", executed)
    monkeypatch.setattr(benchmark_eval, "evaluate_dag_run", not_a_score)
    measured = await score_variant({"nodes": []}, scope=_scope())
    assert measured.available is False
    assert measured.run_id == "run-judged"
    assert "evaluator returned no score" in measured.reason
