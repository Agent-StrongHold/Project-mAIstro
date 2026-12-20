"""Tests for Slice 2G backend: Workshop Event Bus, CI trunk incidents, quota pacing,
mandatory approval-effect Attention projection, worktree salvage, and Library governance status.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from routes.backlog import (
    BacklogCreate,
    BacklogUpdate,
    create_backlog_item,
    update_backlog_item,
)
from routes.workshop_stream import (
    EmitWorkshopEventBody,
    PutAutoActionsBody,
    get_workshop_auto_actions,
    get_workshop_library_status,
    post_workshop_event,
    put_workshop_auto_actions,
    subscribe_workspace_runs,
)
from services import backlog as backlog_svc
from services import dag_agents
from services import engine as engine_service
from services.attention import list_attention
from services.workshop_events import (
    ModelPackStatus,
    QuotaTelemetryInput,
    WorkshopAutoAction,
    default_workshop_event_bus,
    reset_workshop_events_for_tests,
    serialize_local_ci_checks,
    set_workspace_library_sources,
    set_workspace_quota_telemetry,
)
from services.workshop_stream import ALLOWED_STREAM_EVENT_TYPES
from services.workspace_authority import canonical_store_for_tests, create_workspace, set_member

from maistro.builders.local_ci import CheckResult, LocalCiReport
from maistro.builders.worktree_resume import WORKTREE_RESUME_EVIDENCE_KEY
from maistro.governance.promotion import (
    ActivationReceipt,
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionContract,
    PromotionLedger,
    PromotionScope,
)
from maistro.governance.shadow import ShadowRecorder
from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_APPROVAL
from maistro.identity import Principal
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import AttemptStatus, GraphSnapshot, NodeRun, Run, RunStatus
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.store import InMemoryRunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) in sys.path:
    sys.path.remove(str(_BACKEND))
sys.path.insert(0, str(_BACKEND))


class _MockRequest:
    def __init__(self, user_id: str) -> None:
        self.state = SimpleNamespace(principal=Principal(user_id=user_id, username=user_id))

    async def is_disconnected(self) -> bool:
        return False


@pytest.fixture(autouse=True)
def _reset_workshop_events() -> Any:
    reset_workshop_events_for_tests()
    yield
    reset_workshop_events_for_tests()


async def _create_ws(owner: str, name: str) -> str:
    ws = await create_workspace(
        creator_user_id=owner,
        name=name,
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    return str(ws.id)


def _wire_canonical_store(
    monkeypatch: pytest.MonkeyPatch,
    store: InMemoryRunStore,
) -> None:
    ws_store = canonical_store_for_tests()
    reader = ScopedRunReader(store, ws_store, ws_store.project_store)
    stub_engine = SimpleNamespace(run_store=store, run_reader=reader)
    monkeypatch.setattr(engine_service, "get_engine", lambda: stub_engine)


def _parse_sse_frames(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.split("\n\n"):
        lines = [line for line in block.splitlines() if line and not line.startswith(":")]
        if not lines:
            continue
        event_name = ""
        data_line = ""
        for line in lines:
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_line = line.split(":", 1)[1].strip()
        if event_name and data_line:
            frames.append((event_name, json.loads(data_line)))
    return frames


@pytest.mark.ac("SPEC-121626-52fd/AC-16")
@pytest.mark.asyncio
async def test_auto_actions_auth_404_nonmember_403_viewer_and_hold_vs_spawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("owner-ev", "Event Bus WS")
    await set_member(ws_id, user_id="viewer-ev", role="viewer", principal_id="owner-ev")
    await set_member(ws_id, user_id="editor-ev", role="editor", principal_id="owner-ev")

    ws_store = canonical_store_for_tests()
    store = InMemoryRunStore(project_store=ws_store.project_store)
    _wire_canonical_store(monkeypatch, store)

    # Non-member receives 404 across all workshop routes (no existence oracle).
    with pytest.raises(HTTPException) as exc_get:
        await get_workshop_auto_actions(ws_id, _MockRequest("outsider"))  # type: ignore[arg-type]
    assert exc_get.value.status_code == 404

    with pytest.raises(HTTPException) as exc_put:
        await put_workshop_auto_actions(
            ws_id,
            PutAutoActionsBody(auto_actions=[]),
            _MockRequest("outsider"),  # type: ignore[arg-type]
        )
    assert exc_put.value.status_code == 404

    with pytest.raises(HTTPException) as exc_evt:
        await post_workshop_event(
            ws_id,
            EmitWorkshopEventBody(trigger="backlog_status_changed"),
            _MockRequest("outsider"),  # type: ignore[arg-type]
        )
    assert exc_evt.value.status_code == 404

    with pytest.raises(HTTPException) as exc_lib:
        await get_workshop_library_status(ws_id, _MockRequest("outsider"))  # type: ignore[arg-type]
    assert exc_lib.value.status_code == 404

    # Viewer can read auto-actions (default empty / opt-in OFF), but receives 403 on write.
    initial = await get_workshop_auto_actions(ws_id, _MockRequest("viewer-ev"))  # type: ignore[arg-type]
    assert initial["auto_actions"] == []

    rule = WorkshopAutoAction(
        rule_id="eng-in-progress-spawn",
        trigger="backlog_status_changed",
        enabled=True,
        target_column="in_progress",
        action="spawn_builders_dag",
        dag_template="builders-verify-and-revise",
        pack_id="engineering",
    )

    with pytest.raises(HTTPException) as exc_viewer_put:
        await put_workshop_auto_actions(
            ws_id,
            PutAutoActionsBody(auto_actions=[rule]),
            _MockRequest("viewer-ev"),  # type: ignore[arg-type]
        )
    assert exc_viewer_put.value.status_code == 403

    with pytest.raises(HTTPException) as exc_viewer_evt:
        await post_workshop_event(
            ws_id,
            EmitWorkshopEventBody(trigger="backlog_status_changed", target_column="in_progress"),
            _MockRequest("viewer-ev"),  # type: ignore[arg-type]
        )
    assert exc_viewer_evt.value.status_code == 403

    # Editor enables the opt-in auto-action rule.
    saved = await put_workshop_auto_actions(
        ws_id,
        PutAutoActionsBody(auto_actions=[rule]),
        _MockRequest("editor-ev"),  # type: ignore[arg-type]
    )
    assert len(saved["auto_actions"]) == 1

    # 1. Dependency + external PR overlap hold -> explicitly held, NO Run spawned.
    held = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            item_id="item-42",
            source_column="todo",
            target_column="in_progress",
            issue_number=42,
            declared_dependencies=[10, 11],
            closed_issue_numbers=[10],
            declared_surfaces=["packages/maistro-core/src/maistro/builders/verifier.py"],
            open_prs=[{"number": 99, "title": "Touches #42", "files": []}],
        ),
        _MockRequest("editor-ev"),  # type: ignore[arg-type]
    )
    assert held["action_taken"] == "held"
    assert held["run_id"] is None
    hold_kinds = {h["kind"] for h in held["holds"]}
    assert "dependency_blocked" in hold_kinds
    assert "external_pr_overlap" in hold_kinds

    # 2. Sentinel APPROVAL_REQUIRED_EFFECTS cannot be bypassed even when autonomous!
    gated = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            item_id="item-42",
            source_column="todo",
            target_column="in_progress",
            issue_number=42,
            autonomy_mode="autonomous",
            effect_class="protected_merge",
        ),
        _MockRequest("editor-ev"),  # type: ignore[arg-type]
    )
    assert gated["action_taken"] == "approval_required"
    assert gated["run_id"] is None
    assert gated["gate_event"]["event"] == "gate.queued"
    assert gated["gate_event"]["effect_class"] == "protected_merge"

    # 3. Clean transition (no holds, no unapproved mandatory effect) -> admits canonical Run.
    spawned = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            item_id="item-42",
            source_column="todo",
            target_column="in_progress",
            issue_number=42,
            declared_dependencies=[10],
            closed_issue_numbers=[10],
            declared_surfaces=["packages/maistro-core/src/maistro/builders/retro.py"],
        ),
        _MockRequest("editor-ev"),  # type: ignore[arg-type]
    )
    assert spawned["action_taken"] == "spawn_builders_dag"
    assert spawned["holds"] == []
    assert spawned["run_id"] is not None
    canonical_run = await store.get_run(spawned["run_id"])
    assert canonical_run is not None
    assert canonical_run.workspace_id == ws_id
    assert canonical_run.status is RunStatus.QUEUED

    # 4. Surface overlap against the now-active Run triggers surface_overlap hold.
    overlap = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            item_id="item-43",
            source_column="todo",
            target_column="in_progress",
            issue_number=43,
            declared_surfaces=["packages/maistro-core/src/maistro/builders/retro.py"],
        ),
        _MockRequest("editor-ev"),  # type: ignore[arg-type]
    )
    assert overlap["action_taken"] == "held"
    assert overlap["run_id"] is None
    assert any(h["kind"] == "surface_overlap" for h in overlap["holds"])


@pytest.mark.asyncio
async def test_backlog_patch_and_pause_wire_event_bus_and_worktree_salvaged_stream(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    ws_id = await _create_ws("board-owner", "Backlog Bus WS")
    ws_store = canonical_store_for_tests()
    root = await ws_store.project_store.root_for_workspace(ws_id)
    store = InMemoryRunStore(project_store=ws_store.project_store)
    _wire_canonical_store(monkeypatch, store)

    default_workshop_event_bus.set_auto_actions(
        ws_id,
        [
            WorkshopAutoAction(
                rule_id="spawn-on-in-progress",
                trigger="backlog_status_changed",
                enabled=True,
                target_column="in_progress",
                action="spawn_builders_dag",
            ),
            WorkshopAutoAction(
                rule_id="salvage-on-pause",
                trigger="run_paused",
                enabled=True,
                action="salvage_worktree",
            ),
        ],
    )

    created = await create_backlog_item(
        BacklogCreate(title="Ship Workshop Phase 2", workspace_id=ws_id, status="todo"),
        _MockRequest("board-owner"),  # type: ignore[arg-type]
    )
    # PATCH status todo -> in_progress triggers canonical Run spawn via Event Bus.
    updated = await update_backlog_item(
        created["id"],
        BacklogUpdate(expected_version=created["version"], changes={"status": "in_progress"}),
        _MockRequest("board-owner"),  # type: ignore[arg-type]
    )
    assert updated["status"] == "in_progress"
    receipts = default_workshop_event_bus.list_receipts(ws_id)
    assert any(r.action_taken == "spawn_builders_dag" and r.run_id for r in receipts)

    # Also test real git worktree salvage via Event Bus seam + canonical Attempt evidence.
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "user.email", "test@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test"], check=True)
    tracked = repo_dir / "app.py"
    tracked.write_text("print('v1')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "app.py"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "init"], check=True)
    tracked.write_text("print('v2')\n", encoding="utf-8")
    (repo_dir / "notes.txt").write_text("salvage me\n", encoding="utf-8")

    salvage_receipt = await default_workshop_event_bus.emit(
        ws_id,
        trigger="run_paused",
        actor="board-owner",
        item_id=created["id"],
        branch="feat/salvage-demo",
        worktree_path=repo_dir,
        salvage_artifact_dir=tmp_path / "salvage-artifacts",
    )
    assert salvage_receipt.action_taken == "salvage_worktree"
    assert salvage_receipt.salvage_artifact is not None
    assert "app.py" in salvage_receipt.salvage_artifact["files_salvaged"]
    assert "notes.txt" in salvage_receipt.salvage_artifact["files_salvaged"]

    # Attach WORKTREE_RESUME_EVIDENCE_KEY to a canonical Attempt as well.
    graph = Graph(
        workspace_id=ws_id,
        project_id=root.project_id,
        name="Resumed Builders Run",
        nodes=[Node(node_id="implement", node_type="builders.pipeline_stage", name="Implement")],
    )
    run = await store.create_run(graph, actor_principal_id="board-owner")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    nr = await store.create_node_run(run.run_id, node_id="implement")
    att = await store.create_attempt(nr.node_run_id)
    await store.transition_attempt(att.attempt_id, AttemptStatus.RUNNING)
    await store.transition_attempt(
        att.attempt_id,
        AttemptStatus.COMPLETED,
        result={
            "metadata": {
                WORKTREE_RESUME_EVIDENCE_KEY: {
                    "branch": "feat/resumed",
                    "source": "local_branch",
                    "tree_digest_after": "sha256:resumed",
                    "patch_applied": True,
                    "conflicts": [],
                    "untracked_restored": ["notes.txt"],
                }
            }
        },
    )

    # Pause via backlog service flag endpoint also runs cleanly.
    paused = await backlog_svc.set_operator_flag(
        "board-owner",
        created["id"],
        expected_version=updated["version"],
        flag="paused",
        value=True,
        reason="operator pause",
    )
    assert paused.paused is True

    response = await subscribe_workspace_runs(ws_id, _MockRequest("board-owner"), once=True)  # type: ignore[arg-type]
    chunks: list[str] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    frames = _parse_sse_frames("".join(chunks))
    wt_frames = [data for ev, data in frames if ev == "worktree.salvaged"]
    assert len(wt_frames) >= 2
    assert any(f["payload"]["branch"] == "feat/salvage-demo" for f in wt_frames)
    assert any(f["payload"]["branch"] == "feat/resumed" for f in wt_frames)


@pytest.mark.asyncio
async def test_ci_trunk_incident_grouping_and_cve_in_unit_test_non_trigger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("triage-owner", "CI Triage WS")
    ws_store = canonical_store_for_tests()
    root = await ws_store.project_store.root_for_workspace(ws_id)
    store = InMemoryRunStore(project_store=ws_store.project_store)
    _wire_canonical_store(monkeypatch, store)

    def _graph(name: str) -> Graph:
        return Graph(
            workspace_id=ws_id,
            project_id=root.project_id,
            name=name,
            nodes=[Node(node_id="ci", node_type="builders.pipeline_stage", name="CI")],
        )

    # 1. Single run quoting CVE in a pytest unit test failure MUST NOT trigger trunk incident!
    r_cve_test = await store.create_run(_graph("UnitTestCVE"), actor_principal_id="triage-owner")
    await store.transition_run(r_cve_test.run_id, RunStatus.QUEUED)
    await store.transition_run(r_cve_test.run_id, RunStatus.RUNNING)
    await store.transition_run(
        r_cve_test.run_id,
        RunStatus.FAILED,
        error="CI LOG [pytest]\nFAILED tests/security/test_advisory_parser.py::test_cve_regex - AssertionError: expected CVE-2026-99999",
    )

    now = datetime.now(UTC)
    attn_before = await list_attention("triage-owner", ws_id, now=now)
    assert attn_before is not None
    trunk_before = [i for i in attn_before["items"] if i["source_kind"] == "ci_trunk_incident"]
    assert trunk_before == []

    # 2. Two distinct runs sharing the same failing test signature -> ONE grouped Trunk Incident.
    for idx in (1, 2):
        run = await store.create_run(_graph(f"SharedFail-{idx}"), actor_principal_id="triage-owner")
        await store.transition_run(run.run_id, RunStatus.QUEUED)
        await store.transition_run(run.run_id, RunStatus.RUNNING)
        await store.transition_run(
            run.run_id,
            RunStatus.FAILED,
            error="CI LOG [pytest]\nFAILED tests/core/test_trunk_smoke.py::test_boot",
        )

    # 3. Verified pip-audit advisory on a single run -> triggers Trunk Incident immediately.
    r_audit = await store.create_run(_graph("AuditAdvisory"), actor_principal_id="triage-owner")
    await store.transition_run(r_audit.run_id, RunStatus.QUEUED)
    await store.transition_run(r_audit.run_id, RunStatus.RUNNING)
    await store.transition_run(
        r_audit.run_id,
        RunStatus.FAILED,
        error="CI LOG [pip-audit]\nFound GHSA-abcd-1234-ef56 in requests",
    )

    attn_after = await list_attention("triage-owner", ws_id, now=now)
    assert attn_after is not None
    trunk_items = [i for i in attn_after["items"] if i["source_kind"] == "ci_trunk_incident"]
    sigs = {i["evidence"]["signature"]: i for i in trunk_items}
    assert "test:tests/core/test_trunk_smoke.py::test_boot" in sigs
    shared_card = sigs["test:tests/core/test_trunk_smoke.py::test_boot"]
    assert shared_card["attention_class"] == "severity"
    assert len(shared_card["evidence"]["affected_run_ids"]) == 2
    assert shared_card["evidence"]["actions"] == ["pause_affected", "resume_when_green"]

    assert "pip-audit:GHSA-abcd-1234-ef56" in sigs
    # CVE inside unit test STILL does not create a pip-audit incident!
    assert not any("CVE-2026-99999" in sig for sig in sigs)

    # Verify SSE stream emits ci.trunk_incident carrying the 4 trust fields.
    response = await subscribe_workspace_runs(ws_id, _MockRequest("triage-owner"), once=True)  # type: ignore[arg-type]
    chunks: list[str] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    frames = _parse_sse_frames("".join(chunks))
    ci_events = [data for ev, data in frames if ev == "ci.trunk_incident"]
    assert len(ci_events) == 2
    for ev in ci_events:
        for field in ("actor", "tier", "wait_age", "origin"):
            assert field in ev
        assert ev["payload"]["actions"] == ["pause_affected", "resume_when_green"]


@pytest.mark.asyncio
async def test_quota_pace_unknown_vs_active_and_mandatory_effect_attention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("pace-owner", "Quota & Effects WS")
    now = datetime(2026, 12, 16, 14, 0, tzinfo=UTC)

    # Wire durable run store with one paused mandatory APPROVAL_REQUIRED_EFFECT.
    durable_store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_run_store", lambda: durable_store)

    graph = Graph(
        workspace_id=ws_id,
        project_id="proj-eff",
        name="Effect Gate Graph",
        nodes=[Node(node_id="policy_step", node_type="human.ask_question")],
    )
    run = Run(
        run_id="run-mandatory-1",
        workspace_id=ws_id,
        project_id="proj-eff",
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    for st in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        run = transition_run(run, st)
    nr = NodeRun(run_id=run.run_id, node_id="policy_step", ordinal=1)
    for st in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        nr = transition_node_run(nr, st)
    state = GraphExecutionState(
        run_id=run.run_id,
        active_node_ids=("policy_step",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "policy_step": {
                    "kind": "hitl",
                    "metadata": {
                        "paused_reason": PAUSE_AWAITING_HUMAN_APPROVAL,
                        "effect_class": "policy_change",
                        "autonomy_mode": "autonomous",
                        "question": "Approve Sentinel policy update?",
                    },
                }
            },
        },
    )
    await durable_store.create(
        DurableRunRecord(run=run, graph_state=state, node_runs=(nr,), version=1)
    )

    # 1. Attention projects mandatory_effect_approval as blocking with canonical answer_href.
    attn = await list_attention("pace-owner", ws_id, now=now)
    assert attn is not None
    eff_items = [i for i in attn["items"] if i["source_kind"] == "mandatory_effect_approval"]
    assert len(eff_items) == 1
    assert eff_items[0]["attention_class"] == "blocking"
    assert eff_items[0]["evidence"]["effect_class"] == "policy_change"
    assert eff_items[0]["evidence"]["actor"] == "gate"
    assert eff_items[0]["answer_href"] == "/v1/hitl/run-mandatory-1/policy_step/answer"

    # 2. Absent quota telemetry -> explicit UNKNOWN (NEVER 0%!).
    response_unknown = await subscribe_workspace_runs(ws_id, _MockRequest("pace-owner"), once=True)  # type: ignore[arg-type]
    chunks: list[str] = []
    async for chunk in response_unknown.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    frames_u = _parse_sse_frames("".join(chunks))
    pace_u = [data for ev, data in frames_u if ev == "quota.pace"]
    assert len(pace_u) == 1
    assert pace_u[0]["payload"]["status"] == "unknown"
    assert pace_u[0]["payload"]["used"] is None
    assert pace_u[0]["payload"]["eligible_for_dispatch"] is False

    # Mandatory effect gate also appears in SSE gate.queued with effect_class metadata.
    gate_events = [data for ev, data in frames_u if ev == "gate.queued"]
    assert any(
        g["payload"]["source_kind"] == "mandatory_effect_approval"
        and g["payload"]["effect_class"] == "policy_change"
        for g in gate_events
    )

    # 3. Registered live quota telemetry -> hot burn + clamped shadow price + advisory_only=True.
    set_workspace_quota_telemetry(
        ws_id,
        [
            QuotaTelemetryInput(
                provider="gateway-primary",
                window="hourly",
                cap=1000.0,
                used=800.0,
                window_start=datetime.now(UTC) - timedelta(minutes=30),
                window_end=datetime.now(UTC) + timedelta(minutes=30),
                paygo_anchor=0.01,
            ),
            QuotaTelemetryInput(
                provider="gateway-stale",
                window="hourly",
                stale=True,
            ),
        ],
    )
    response_live = await subscribe_workspace_runs(ws_id, _MockRequest("pace-owner"), once=True)  # type: ignore[arg-type]
    chunks2: list[str] = []
    async for chunk in response_live.body_iterator:
        chunks2.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    frames_l = _parse_sse_frames("".join(chunks2))
    pace_by_provider = {
        data["payload"]["provider"]: data["payload"] for ev, data in frames_l if ev == "quota.pace"
    }
    assert pace_by_provider["gateway-primary"]["status"] == "hot"
    assert pace_by_provider["gateway-primary"]["advisory_only"] is True
    assert pace_by_provider["gateway-primary"]["shadow_price"] is not None
    assert pace_by_provider["gateway-stale"]["status"] == "unknown"
    assert pace_by_provider["gateway-stale"]["used"] is None
    assert {ev for ev, _ in frames_l}.issubset(ALLOWED_STREAM_EVENT_TYPES)


@pytest.mark.asyncio
async def test_library_governance_status_endpoint() -> None:
    ws_id = await _create_ws("lib-owner", "Library Governance WS")

    # Configure ShadowRecorder (including a swallowed candidate error).
    recorder = ShadowRecorder()
    for i in range(10):
        recorder.observe(
            "pack_refinery.route",
            input_data={"i": i},
            live_fn=lambda: "pack-a",
            candidate_fn=lambda: "pack-a",
        )
    recorder.observe(
        "pack_refinery.experimental",
        input_data={"i": 99},
        live_fn=lambda: "pack-a",
        candidate_fn=lambda: (_ for _ in ()).throw(RuntimeError("candidate exploded")),
    )

    # Configure PromotionContract & PromotionLedger with pre-declared activation_criteria.
    protected = dict.fromkeys(PromotionScope, ())
    ledger = PromotionLedger()
    contract = PromotionContract(protected_refs=protected, ledger=ledger)
    evidence = EvaluationEvidence(
        evaluation_run_ids=("eval-run-1",),
        evaluator_versions={"bench": "1.0.0"},
    )
    approval = PromotionApproval(approver="reviewer-human", reason="Passed eval suite")

    rec_pending = contract.promote(
        CandidateChange(
            scope=PromotionScope.TEMPLATE,
            subject="builders-pack-pending",
            base_version=0,
            base_content_hash="sha256:base0",
            proposed_content_hash="sha256:prop1",
            changed_refs=("templates/builders.yaml",),
            author="evolve",
            evidence=evidence,
            activation_criteria=("canary_pass", "zero_regressions"),
        ),
        approval,
        current_version=0,
        current_content_hash="sha256:base0",
    )
    rec_unproven = contract.promote(
        CandidateChange(
            scope=PromotionScope.TEMPLATE,
            subject="builders-pack-unproven",
            base_version=0,
            base_content_hash="sha256:base0",
            proposed_content_hash="sha256:prop2",
            changed_refs=("templates/builders-u.yaml",),
            author="evolve",
            evidence=evidence,
            activation_criteria=("canary_pass", "zero_regressions"),
        ),
        approval,
        current_version=0,
        current_content_hash="sha256:base0",
    )
    ledger.record_activation_receipt(
        rec_unproven.record_id,
        ActivationReceipt(
            criterion="canary_pass",
            outcome="pass",
            evidence="canary green",
            recorded_at=datetime.now(UTC),
            recorded_by="ops-verifier",
        ),
    )
    rec_verified = contract.promote(
        CandidateChange(
            scope=PromotionScope.TEMPLATE,
            subject="builders-pack-verified",
            base_version=0,
            base_content_hash="sha256:base0",
            proposed_content_hash="sha256:prop3",
            changed_refs=("templates/builders-v.yaml",),
            author="evolve",
            evidence=evidence,
            activation_criteria=("canary_pass",),
        ),
        approval,
        current_version=0,
        current_content_hash="sha256:base0",
    )
    ledger.record_activation_receipt(
        rec_verified.record_id,
        ActivationReceipt(
            criterion="canary_pass",
            outcome="pass",
            evidence="full activation proof",
            recorded_at=datetime.now(UTC),
            recorded_by="ops-verifier",
        ),
    )

    set_workspace_library_sources(
        ws_id,
        model_packs=[
            ModelPackStatus(
                pack_id="builders-verified-v2", name="Builders Verified v2", trust_tier="verified"
            ),
            ModelPackStatus(
                pack_id="scout-inferred-v1", name="Scout Inferred v1", trust_tier="inferred"
            ),
        ],
        shadow_recorder=recorder,
        promotion_ledger=ledger,
    )

    status = await get_workshop_library_status(ws_id, _MockRequest("lib-owner"))  # type: ignore[arg-type]
    assert status["workspace_id"] == ws_id
    packs = {p["pack_id"]: p for p in status["model_packs"]}
    assert packs["builders-verified-v2"]["trust_tier"] == "verified"
    assert packs["scout-inferred-v1"]["trust_tier"] == "inferred"

    shadows = {s["point"]: s for s in status["shadow_agreement"]}
    assert shadows["pack_refinery.route"]["agreement_pct"] == 100.0
    assert shadows["pack_refinery.route"]["ready_for_cutover"] is True
    assert shadows["pack_refinery.experimental"]["candidate_errors"] == 1
    assert shadows["pack_refinery.experimental"]["ready_for_cutover"] is False

    promos = {p["subject"]: p for p in status["promotions"]}
    assert promos["builders-pack-pending"]["activation_status"] == "criteria-pending"
    assert promos["builders-pack-unproven"]["activation_status"] == "activated-unproven"
    assert promos["builders-pack-verified"]["activation_status"] == "verified"
    assert rec_pending.record_id == promos["builders-pack-pending"]["record_id"]


@pytest.mark.asyncio
async def test_event_bus_edge_cases_wake_salvage_hook_duplicate_rule_and_empty_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("edge-owner", "Edge Cases WS")

    # Empty library status returns clean empty lists without error.
    empty_lib = await get_workshop_library_status(ws_id, _MockRequest("edge-owner"))  # type: ignore[arg-type]
    assert empty_lib["model_packs"] == []
    assert empty_lib["shadow_agreement"] == []
    assert empty_lib["promotions"] == []

    # Duplicate rule_id fails closed with HTTP 422.
    dup = WorkshopAutoAction(
        rule_id="dup-rule",
        trigger="gate_resolved",
        enabled=True,
        action="wake_workspace_agent",
    )
    with pytest.raises(HTTPException) as exc_dup:
        await put_workshop_auto_actions(
            ws_id,
            PutAutoActionsBody(auto_actions=[dup, dup]),
            _MockRequest("edge-owner"),  # type: ignore[arg-type]
        )
    assert exc_dup.value.status_code == 422

    # Register wake_workspace_agent, salvage_worktree (HTTP hook), and spawn rules.
    await put_workshop_auto_actions(
        ws_id,
        PutAutoActionsBody(
            auto_actions=[
                WorkshopAutoAction(
                    rule_id="wake-on-gate",
                    trigger="gate_resolved",
                    enabled=True,
                    action="wake_workspace_agent",
                ),
                WorkshopAutoAction(
                    rule_id="salvage-on-pause",
                    trigger="run_paused",
                    enabled=True,
                    source_column="in_progress",
                    action="salvage_worktree",
                ),
                WorkshopAutoAction(
                    rule_id="spawn-no-spine",
                    trigger="backlog_status_changed",
                    enabled=True,
                    target_column="in_progress",
                    action="spawn_builders_dag",
                ),
            ]
        ),
        _MockRequest("edge-owner"),  # type: ignore[arg-type]
    )

    # Non-matching source_column -> action_taken == "none".
    unmatched = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(trigger="run_paused", source_column="todo"),
        _MockRequest("edge-owner"),  # type: ignore[arg-type]
    )
    assert unmatched["action_taken"] == "none"

    # Matching gate_resolved -> wake_workspace_agent.
    woke = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(trigger="gate_resolved", item_id="item-wake"),
        _MockRequest("edge-owner"),  # type: ignore[arg-type]
    )
    assert woke["action_taken"] == "wake_workspace_agent"
    assert woke["wake_agent"] is True

    # Matching run_paused over HTTP (no filesystem path) -> records safe salvage hook intent.
    salvaged_http = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="run_paused",
            source_column="in_progress",
            run_id="run-pause-1",
            branch="feat/paused",
        ),
        _MockRequest("edge-owner"),  # type: ignore[arg-type]
    )
    assert salvaged_http["action_taken"] == "salvage_worktree"
    assert salvaged_http["salvage_artifact"]["source"] == "salvage_hook_recorded"

    # Spawn when canonical RunStore is unavailable -> reports canonical_spine_unavailable honestly.
    monkeypatch.setattr(
        engine_service,
        "get_engine",
        lambda: (_ for _ in ()).throw(RuntimeError("no engine")),
    )
    no_spine = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            item_id="abc-no-digits",
            target_column="in_progress",
        ),
        _MockRequest("edge-owner"),  # type: ignore[arg-type]
    )
    assert no_spine["action_taken"] == "canonical_spine_unavailable"
    assert no_spine["run_id"] is None

    # Expired/invalid DelegationGrant is rejected fail-closed by WorkshopEventBus.
    denied_grant = await default_workshop_event_bus.emit(
        ws_id,
        trigger="gate_resolved",
        actor="edge-owner",
        delegation_grant={
            "grant_id": "",
            "run_id": "run-1",
            "attempt_id": "att-1",
            "worker_identity": "w-1",
            "allowed_tools": [],
            "scope": "",
            "max_cost": -1.0,
            "max_runtime_s": 0,
            "lease": {
                "lease_id": "l-1",
                "holder_id": "w-1",
                "issued_at": "2020-01-01T00:00:00+00:00",
                "expires_at": "2020-01-01T00:01:00+00:00",
                "fencing_token": 1,
            },
        },
    )
    assert denied_grant.action_taken == "grant_denied"
    assert denied_grant.gate_event is not None

    # serialize_local_ci_checks normalizes both CheckResult/LocalCiReport and dict rows.
    report = LocalCiReport(
        profile="default",
        results=(
            CheckResult(
                name="ruff",
                status="pass",
                duration_s=0.42,
                returncode=0,
                message="ok",
            ),
            CheckResult(
                name="pg-check",
                status="blocked",
                duration_s=0.0,
                returncode=None,
                message="Postgres unavailable",
            ),
        ),
    )
    serialized = serialize_local_ci_checks(report)
    assert len(serialized) == 2
    assert serialized[1]["status"] == "blocked"
    dict_rows = serialize_local_ci_checks([{"name": "lint", "status": "pass", "duration_s": 0.1}])
    assert dict_rows[0]["name"] == "lint"
