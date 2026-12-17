"""Tests for Slice 1C: evidence route, unified Workshop SSE stream, and Attention projections."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from routes.dag_runs import get_run_evidence
from routes.workshop_stream import subscribe_workspace_runs
from services import engine as engine_service
from services.attention import list_attention
from services.dag_run_store import get_dag_run_store
from services.stacked_run_decisions import STACKED_RUN_SOURCE_KIND
from services.workshop_stream import ALLOWED_STREAM_EVENT_TYPES, _attention_stream_events
from services.workspace_authority import canonical_store_for_tests, create_workspace

from maistro.builders.retro import ATTEMPT_RETRO_EVIDENCE_KEY, AttemptRetro
from maistro.builders.verifier import (
    VERIFICATION_REPORT_EVIDENCE_KEY,
    VerificationReport,
    VerificationVerdict,
)
from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.runs.lineage import UNKNOWN_COST
from maistro.runs.model import (
    AcceptedNodeOutcome,
    AttemptResult,
    AttemptStatus,
    RunStatus,
)
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.store import InMemoryRunStore

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) in sys.path:
    sys.path.remove(str(_BACKEND))
sys.path.insert(0, str(_BACKEND))


class _MockRequest:
    def __init__(self, user_id: str) -> None:
        self.state = SimpleNamespace(principal=Principal(user_id=user_id, username=user_id))

    async def is_disconnected(self) -> bool:
        return False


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


@pytest.mark.asyncio
async def test_evidence_endpoint_workspace_scoping_and_unavailable_spine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_owner = await _create_ws("member-a", "Evidence WS A")
    await _create_ws("outsider-b", "Evidence WS B")

    ws_store = canonical_store_for_tests()
    root = await ws_store.project_store.root_for_workspace(ws_owner)
    store = InMemoryRunStore(project_store=ws_store.project_store)
    graph = Graph(
        workspace_id=ws_owner,
        project_id=root.project_id,
        name="Builders Evidence Run",
        nodes=[Node(node_id="verify", node_type="builders.pipeline_stage", name="Verify")],
    )
    run = await store.create_run(graph, actor_principal_id="member-a")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    nr = await store.create_node_run(run.run_id, node_id="verify")
    att = await store.create_attempt(nr.node_run_id)
    report = VerificationReport(
        verdict=VerificationVerdict.MERGE_READY,
        findings=(),
        acceptance=("AC-8",),
        derived_acs=("AC-8",),
        ac_issues=(),
        tree_digest_before="sha256:abc",
        tree_digest_after="sha256:abc",
        tampered=False,
    )
    await store.transition_attempt(att.attempt_id, AttemptStatus.RUNNING)
    att_done = await store.transition_attempt(
        att.attempt_id,
        AttemptStatus.COMPLETED,
        result={"metadata": {VERIFICATION_REPORT_EVIDENCE_KEY: report.to_dict()}},
    )
    await store.transition_node_run(nr.node_run_id, RunStatus.QUEUED)
    await store.transition_node_run(nr.node_run_id, RunStatus.RUNNING)
    await store.transition_node_run(
        nr.node_run_id,
        RunStatus.COMPLETED,
        result=att_done.result,
        accepted_outcome=AcceptedNodeOutcome(
            node_run_id=nr.node_run_id,
            attempt_result=AttemptResult.from_attempt(att_done),
        ),
    )
    await store.transition_run(run.run_id, RunStatus.COMPLETED)

    _wire_canonical_store(monkeypatch, store)

    # Member receives full evidence bundle with explicit UNKNOWN cost (never 0.0).
    body = await get_run_evidence(run.run_id, _MockRequest("member-a"))  # type: ignore[arg-type]
    assert body["run_id"] == run.run_id
    assert body["workspace_id"] == ws_owner
    assert body["complete"] is True
    assert body["total_cost_usd"] == UNKNOWN_COST
    assert body["verification_reports"][0]["verdict"] == "MERGE-READY"

    # Non-member receives 404 (indistinguishable from nonexistent run).
    with pytest.raises(HTTPException) as exc_nonmember:
        await get_run_evidence(run.run_id, _MockRequest("outsider-b"))  # type: ignore[arg-type]
    assert exc_nonmember.value.status_code == 404

    with pytest.raises(HTTPException) as exc_missing:
        await get_run_evidence("no-such-run", _MockRequest("member-a"))  # type: ignore[arg-type]
    assert exc_missing.value.status_code == 404

    # Unavailable canonical RunStore returns 503 for an otherwise visible projection row.
    proj = get_dag_run_store()
    await proj.start_run(run_id="proj-503", workspace_id=ws_owner, dag_id="builders")
    unavailable_engine = SimpleNamespace(run_store=None, run_reader=None)
    monkeypatch.setattr(engine_service, "get_engine", lambda: unavailable_engine)
    with pytest.raises(HTTPException) as exc_503:
        await get_run_evidence("proj-503", _MockRequest("member-a"))  # type: ignore[arg-type]
    assert exc_503.value.status_code == 503


@pytest.mark.asyncio
async def test_evidence_endpoint_answers_503_when_engine_is_not_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("member-unstarted", "Evidence WS Unstarted")
    await get_dag_run_store().start_run(
        run_id="proj-engine-not-started", workspace_id=ws_id, dag_id="builders"
    )
    # No published engine at all: `get_engine()` raises instead of returning a
    # degraded service, and the visible row must still not be answered 404/500.
    monkeypatch.setattr(engine_service, "_singleton", None)

    with pytest.raises(HTTPException) as exc_unstarted:
        await get_run_evidence(
            "proj-engine-not-started",
            _MockRequest("member-unstarted"),  # type: ignore[arg-type]
        )
    assert exc_unstarted.value.status_code == 503
    assert exc_unstarted.value.detail == "canonical execution spine unavailable"


@pytest.mark.asyncio
async def test_evidence_endpoint_hides_missing_and_foreign_workspace_canonical_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_mine = await _create_ws("member-link", "Evidence WS Mine")
    ws_foreign = await _create_ws("foreign-owner", "Evidence WS Foreign")

    ws_store = canonical_store_for_tests()
    foreign_root = await ws_store.project_store.root_for_workspace(ws_foreign)
    store = InMemoryRunStore(project_store=ws_store.project_store)
    foreign_run = await store.create_run(
        Graph(
            workspace_id=ws_foreign,
            project_id=foreign_root.project_id,
            name="Foreign Evidence Run",
            nodes=[Node(node_id="verify", node_type="builders.pipeline_stage", name="Verify")],
        ),
        actor_principal_id="foreign-owner",
    )
    _wire_canonical_store(monkeypatch, store)
    proj = get_dag_run_store()

    # A visible projection row whose canonical Run the RunStore does not hold.
    await proj.start_run(
        run_id="proj-canonical-gone",
        canonical_run_id="canonical-run-that-does-not-exist",
        workspace_id=ws_mine,
        dag_id="builders",
    )
    with pytest.raises(HTTPException) as exc_gone:
        await get_run_evidence("proj-canonical-gone", _MockRequest("member-link"))  # type: ignore[arg-type]
    assert exc_gone.value.status_code == 404
    assert exc_gone.value.detail == "run not found"

    # A row in the caller's Workspace that names another Workspace's Run must
    # not export that Run's evidence: the bundle's Workspace is not the row's.
    await proj.start_run(
        run_id="proj-foreign-link",
        canonical_run_id=foreign_run.run_id,
        workspace_id=ws_mine,
        dag_id="builders",
    )
    with pytest.raises(HTTPException) as exc_foreign:
        await get_run_evidence("proj-foreign-link", _MockRequest("member-link"))  # type: ignore[arg-type]
    assert exc_foreign.value.status_code == 404
    assert exc_foreign.value.detail == "run not found"

    # The foreign Run's own member still reads it, so the 404 above is scoping.
    body = await get_run_evidence(foreign_run.run_id, _MockRequest("foreign-owner"))  # type: ignore[arg-type]
    assert body["run_id"] == foreign_run.run_id
    assert body["workspace_id"] == ws_foreign


@pytest.mark.ac("SPEC-121626-52fd/AC-8")
@pytest.mark.contract("boundary")
@pytest.mark.asyncio
async def test_workspace_stream_auth_404_sse_payload_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("stream-member", "Stream WS")

    # Non-member and nonexistent workspace both receive 404 (no existence oracle).
    with pytest.raises(HTTPException) as exc_outsider:
        await subscribe_workspace_runs(ws_id, _MockRequest("stream-outsider"), once=True)  # type: ignore[arg-type]
    assert exc_outsider.value.status_code == 404

    with pytest.raises(HTTPException) as exc_missing:
        await subscribe_workspace_runs(
            "ws-does-not-exist", _MockRequest("stream-member"), once=True
        )  # type: ignore[arg-type]
    assert exc_missing.value.status_code == 404

    # Wire a canonical Run containing retro, verification verdict, and sensitive data in events.
    ws_store = canonical_store_for_tests()
    root = await ws_store.project_store.root_for_workspace(ws_id)
    store = InMemoryRunStore(project_store=ws_store.project_store)
    graph = Graph(
        workspace_id=ws_id,
        project_id=root.project_id,
        name="Streamed Builders Run",
        nodes=[Node(node_id="verify", node_type="builders.pipeline_stage", name="Verify")],
    )
    run = await store.create_run(graph, actor_principal_id="stream-member")
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    nr = await store.create_node_run(run.run_id, node_id="verify")
    att = await store.create_attempt(nr.node_run_id)
    retro = AttemptRetro(
        run_id=run.run_id,
        attempt_id=att.attempt_id,
        outcome="needs_repair",
        source="agent",
        what_didnt=("Leak test Bearer supersecrettoken123456",),
    )
    report = VerificationReport(
        verdict=VerificationVerdict.NEEDS_REPAIR,
        findings=("Fix lint sk-secretapikey987654321",),
        acceptance=(),
        derived_acs=("AC-8",),
        ac_issues=(),
        tree_digest_before="sha256:1",
        tree_digest_after="sha256:1",
        tampered=False,
    )
    await store.transition_attempt(att.attempt_id, AttemptStatus.RUNNING)
    await store.transition_attempt(
        att.attempt_id,
        AttemptStatus.COMPLETED,
        result={
            "metadata": {
                ATTEMPT_RETRO_EVIDENCE_KEY: retro.to_evidence_dict(),
                VERIFICATION_REPORT_EVIDENCE_KEY: report.to_dict(),
                "raw_prompt": "SUPER SECRET RAW PROMPT DO NOT STREAM",
                "api_key": "sk-shouldneverappear1234567890",
            }
        },
    )
    _wire_canonical_store(monkeypatch, store)

    # Also add a projection row with sensitive fields in an event to test allowlist filtering.
    proj = get_dag_run_store()
    await proj.start_run(
        run_id=run.run_id,
        canonical_run_id=run.run_id,
        workspace_id=ws_id,
        dag_id="builders-dag",
    )
    await proj.append_event(
        run.run_id,
        event_type="pm_node_started",
        role="verifier",
        capability="verify",
        payload={
            "node_id": "verify",
            "prompt": "TOP SECRET PROMPT MUST NOT LEAK",
            "authorization": "Bearer topsecret999999999",
        },
    )

    response = await subscribe_workspace_runs(ws_id, _MockRequest("stream-member"), once=True)  # type: ignore[arg-type]
    assert response.media_type == "text/event-stream"

    chunks: list[str] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    raw_sse = "".join(chunks)
    frames = _parse_sse_frames(raw_sse)

    event_types = [ev_type for ev_type, _ in frames]
    assert event_types[0] == "snapshot"
    assert "attempt.started" in event_types
    assert "attempt.retro" in event_types
    assert "verification.verdict" in event_types
    assert set(event_types).issubset(ALLOWED_STREAM_EVENT_TYPES)

    # Every event carries the 4 required Workshop trust fields.
    for ev_type, data in frames:
        assert data["event_type"] == ev_type
        assert data["workspace_id"] == ws_id
        for field in ("actor", "tier", "wait_age", "origin"):
            assert field in data

    # Raw prompts and secret tokens must NEVER appear anywhere in streamed SSE.
    assert "TOP SECRET PROMPT" not in raw_sse
    assert "SUPER SECRET RAW PROMPT" not in raw_sse
    assert "supersecrettoken123456" not in raw_sse
    assert "sk-secretapikey987654321" not in raw_sse
    assert "sk-shouldneverappear1234567890" not in raw_sse
    assert "[REDACTED]" in raw_sse


@pytest.mark.asyncio
async def test_attention_projects_repair_exhausted_and_stale_or_missing_heartbeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("att-builder-user", "Builders Attention WS")
    now = datetime.now(UTC) + timedelta(minutes=10)

    ws_store = canonical_store_for_tests()
    root = await ws_store.project_store.root_for_workspace(ws_id)
    store = InMemoryRunStore(project_store=ws_store.project_store)

    def _graph(name: str) -> Graph:
        return Graph(
            workspace_id=ws_id,
            project_id=root.project_id,
            name=name,
            nodes=[Node(node_id="worker", node_type="builders.pipeline_stage", name="Worker")],
        )

    # 1. Repair-budget exhausted run -> blocking class with structured recovery actions.
    r_exhaust = await store.create_run(_graph("Exhausted"), actor_principal_id="att-builder-user")
    await store.transition_run(r_exhaust.run_id, RunStatus.QUEUED)
    await store.transition_run(r_exhaust.run_id, RunStatus.RUNNING)
    await store.transition_run(
        r_exhaust.run_id,
        RunStatus.FAILED,
        error="Gate failed (awaiting_human_review): Repair budget exhausted after 3 iterations",
    )

    # 2. Stale lease heartbeat (> threshold, not expired yet) -> blocking.
    r_stale = await store.create_run(_graph("Stale"), actor_principal_id="att-builder-user")
    await store.transition_run(r_stale.run_id, RunStatus.QUEUED)
    await store.transition_run(r_stale.run_id, RunStatus.RUNNING)
    nr_stale = await store.create_node_run(r_stale.run_id, node_id="worker")
    att_stale = await store.create_attempt(
        nr_stale.node_run_id,
        lease_holder="w-stale",
        lease_ttl=timedelta(minutes=20),
    )
    assert att_stale.execution_lease is not None
    await store.renew_lease(
        att_stale.attempt_id,
        fencing_token=att_stale.execution_lease.fencing_token,
        ttl=timedelta(minutes=15),
        at=now - timedelta(minutes=10),
    )
    att_stale_after = await store.get_attempt(att_stale.attempt_id)
    assert att_stale_after is not None and att_stale_after.execution_lease is not None
    await store.transition_attempt(
        att_stale.attempt_id,
        AttemptStatus.RUNNING,
        metrics={"last_heartbeat_at": (now - timedelta(minutes=10)).isoformat()},
        fencing_token=att_stale_after.execution_lease.fencing_token,
    )

    # 3. Running Attempt with NO lease telemetry -> severity (never treated as healthy!).
    r_missing = await store.create_run(
        _graph("MissingLease"), actor_principal_id="att-builder-user"
    )
    await store.transition_run(r_missing.run_id, RunStatus.QUEUED)
    await store.transition_run(r_missing.run_id, RunStatus.RUNNING)
    nr_missing = await store.create_node_run(r_missing.run_id, node_id="worker")
    att_missing = await store.create_attempt(nr_missing.node_run_id)
    await store.transition_attempt(att_missing.attempt_id, AttemptStatus.RUNNING)

    # 4. Exited-unreconciled Run (Run is RUNNING, Attempt is FAILED) -> severity.
    r_exited = await store.create_run(_graph("Exited"), actor_principal_id="att-builder-user")
    await store.transition_run(r_exited.run_id, RunStatus.QUEUED)
    await store.transition_run(r_exited.run_id, RunStatus.RUNNING)
    nr_exited = await store.create_node_run(r_exited.run_id, node_id="worker")
    att_exited = await store.create_attempt(nr_exited.node_run_id)
    await store.transition_attempt(att_exited.attempt_id, AttemptStatus.RUNNING)
    await store.transition_attempt(att_exited.attempt_id, AttemptStatus.FAILED, error="boom")

    # 5. Healthy running Run with fresh heartbeat & live lease -> NO Attention alert!
    r_healthy = await store.create_run(_graph("Healthy"), actor_principal_id="att-builder-user")
    await store.transition_run(r_healthy.run_id, RunStatus.QUEUED)
    await store.transition_run(r_healthy.run_id, RunStatus.RUNNING)
    nr_healthy = await store.create_node_run(r_healthy.run_id, node_id="worker")
    att_healthy = await store.create_attempt(
        nr_healthy.node_run_id,
        lease_holder="w-ok",
        lease_ttl=timedelta(minutes=20),
    )
    assert att_healthy.execution_lease is not None
    await store.renew_lease(
        att_healthy.attempt_id,
        fencing_token=att_healthy.execution_lease.fencing_token,
        ttl=timedelta(minutes=5),
        at=now - timedelta(seconds=30),
    )
    att_healthy_after = await store.get_attempt(att_healthy.attempt_id)
    assert att_healthy_after is not None and att_healthy_after.execution_lease is not None
    await store.transition_attempt(
        att_healthy.attempt_id,
        AttemptStatus.RUNNING,
        metrics={"last_heartbeat_at": (now - timedelta(seconds=30)).isoformat()},
        fencing_token=att_healthy_after.execution_lease.fencing_token,
    )

    # 6. Long-running healthy worker: leased well over the threshold ago and still
    #    renewing. Renewal moves only the expiry, so the lease's issue time is the
    #    Attempt's age, not its heartbeat's -> NO Attention alert.
    r_long = await store.create_run(_graph("LongRunning"), actor_principal_id="att-builder-user")
    await store.transition_run(r_long.run_id, RunStatus.QUEUED)
    await store.transition_run(r_long.run_id, RunStatus.RUNNING)
    nr_long = await store.create_node_run(r_long.run_id, node_id="worker")
    att_long = await store.create_attempt(
        nr_long.node_run_id,
        lease_holder="w-long",
        lease_ttl=timedelta(minutes=20),
    )
    assert att_long.execution_lease is not None
    assert now - att_long.execution_lease.issued_at > timedelta(minutes=5)
    await store.renew_lease(
        att_long.attempt_id,
        fencing_token=att_long.execution_lease.fencing_token,
        ttl=timedelta(minutes=5),
        at=now - timedelta(seconds=30),
    )
    att_long_after = await store.get_attempt(att_long.attempt_id)
    assert att_long_after is not None and att_long_after.execution_lease is not None
    await store.transition_attempt(
        att_long.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=att_long_after.execution_lease.fencing_token,
    )

    _wire_canonical_store(monkeypatch, store)

    body = await list_attention(
        "att-builder-user",
        ws_id,
        now=now,
        stale_heartbeat_threshold=timedelta(minutes=5),
    )
    assert body is not None
    by_id = {item["source_id"]: item for item in body["items"]}

    assert by_id[r_exhaust.run_id]["source_kind"] == "builders_repair_exhausted"
    assert by_id[r_exhaust.run_id]["attention_class"] == "blocking"
    assert by_id[r_exhaust.run_id]["evidence"]["actions"] == [
        "grant_plus_one_cycle",
        "take_over",
        "cancel",
    ]

    assert by_id[r_stale.run_id]["source_kind"] == "stale_worker_heartbeat"
    assert by_id[r_stale.run_id]["attention_class"] == "blocking"
    assert by_id[r_stale.run_id]["evidence"]["telemetry_state"] == "stale"

    assert by_id[r_missing.run_id]["source_kind"] == "stale_worker_heartbeat"
    assert by_id[r_missing.run_id]["attention_class"] == "severity"
    assert by_id[r_missing.run_id]["evidence"]["telemetry_state"] == "missing"

    assert by_id[r_exited.run_id]["source_kind"] == "stale_worker_heartbeat"
    assert by_id[r_exited.run_id]["attention_class"] == "severity"
    assert by_id[r_exited.run_id]["evidence"]["telemetry_state"] == "exited_unreconciled"

    assert r_healthy.run_id not in by_id
    assert r_long.run_id not in by_id


@pytest.mark.ac("SPEC-121626-52fd/AC-9")
@pytest.mark.asyncio
async def test_stream_emits_gate_queued_gate_resolved_run_stale_and_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = await _create_ws("stream-full-user", "Full Stream WS")
    ws_store = canonical_store_for_tests()
    root = await ws_store.project_store.root_for_workspace(ws_id)
    store = InMemoryRunStore(project_store=ws_store.project_store)

    graph = Graph(
        workspace_id=ws_id,
        project_id=root.project_id,
        name="Full Stream Graph",
        nodes=[Node(node_id="worker", node_type="builders.pipeline_stage", name="Worker")],
    )

    # Active run with live lease -> emits attempt.heartbeat + attempt.op + gate.resolved.
    r_live = await store.create_run(graph, actor_principal_id="stream-full-user")
    await store.transition_run(r_live.run_id, RunStatus.QUEUED)
    await store.transition_run(r_live.run_id, RunStatus.RUNNING)
    nr_live = await store.create_node_run(r_live.run_id, node_id="worker")
    att_live = await store.create_attempt(
        nr_live.node_run_id,
        lease_holder="w-live",
        lease_ttl=timedelta(minutes=5),
    )
    assert att_live.execution_lease is not None
    await store.transition_attempt(
        att_live.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=att_live.execution_lease.fencing_token,
    )

    # Repair-exhausted run -> emits gate.queued.
    r_gate = await store.create_run(graph, actor_principal_id="stream-full-user")
    await store.transition_run(r_gate.run_id, RunStatus.QUEUED)
    await store.transition_run(r_gate.run_id, RunStatus.RUNNING)
    await store.transition_run(
        r_gate.run_id,
        RunStatus.FAILED,
        error="Gate failed (awaiting_human_review): Repair budget exhausted after 3 iterations",
    )

    # Missing-lease running run -> emits run.stale.
    r_stale = await store.create_run(graph, actor_principal_id="stream-full-user")
    await store.transition_run(r_stale.run_id, RunStatus.QUEUED)
    await store.transition_run(r_stale.run_id, RunStatus.RUNNING)
    nr_stale = await store.create_node_run(r_stale.run_id, node_id="worker")
    att_stale = await store.create_attempt(nr_stale.node_run_id)
    await store.transition_attempt(att_stale.attempt_id, AttemptStatus.RUNNING)

    _wire_canonical_store(monkeypatch, store)

    proj = get_dag_run_store()
    await proj.start_run(
        run_id=r_live.run_id,
        canonical_run_id=r_live.run_id,
        workspace_id=ws_id,
        dag_id="builders-dag",
    )
    await proj.append_event(
        r_live.run_id,
        event_type="pm_node_started",
        role="coder",
        capability="implement",
        payload={"node_id": "worker"},
    )
    await proj.append_event(
        r_live.run_id,
        event_type="gate.resolved",
        role="human",
        capability="hitl",
        payload={"source_id": r_live.run_id, "resolution": "approved"},
    )

    response = await subscribe_workspace_runs(ws_id, _MockRequest("stream-full-user"), once=True)  # type: ignore[arg-type]
    chunks: list[str] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    frames = _parse_sse_frames("".join(chunks))
    types = {ev_type for ev_type, _ in frames}

    assert "snapshot" in types
    assert "attempt.started" in types
    assert "attempt.heartbeat" in types
    assert "attempt.op" in types
    assert "gate.queued" in types
    assert "gate.resolved" in types
    assert "run.stale" in types
    assert types.issubset(ALLOWED_STREAM_EVENT_TYPES)


@pytest.mark.ac("SPEC-121626-52fd/AC-8")
@pytest.mark.asyncio
async def test_stream_resends_the_snapshot_when_runs_change_while_connected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services import workshop_stream

    def _snapshot(*runs: tuple[str, str]) -> dict[str, Any]:
        return {
            "runs": [
                {"run_id": run_id, "status": status, "node_states": {}, "cost_usd": UNKNOWN_COST}
                for run_id, status in runs
            ],
            "attention_summary": {},
            "pending_gates_count": 0,
            "stale_runs_count": 0,
        }

    polls = [
        _snapshot(("run-1", "running")),
        _snapshot(("run-1", "running")),  # nothing changed: no second snapshot
        _snapshot(("run-1", "completed")),  # an existing run finished
        _snapshot(("run-1", "completed"), ("run-2", "running")),  # admitted after subscribing
    ]
    remaining = iter(polls)

    async def _collect(
        user_id: str, workspace_id: str, *, now: datetime | None = None
    ) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
        return next(remaining), []

    checks = 0

    async def _is_disconnected() -> bool:
        nonlocal checks
        checks += 1
        return checks > len(polls)

    monkeypatch.setattr(workshop_stream, "collect_workspace_stream_batch", _collect)
    chunks = [
        chunk
        async for chunk in workshop_stream.stream_workspace_events(
            user_id="stream-live-user",
            workspace_id="ws-live",
            is_disconnected=_is_disconnected,
            poll_interval_s=0,
        )
    ]
    snapshots = [
        data for ev_type, data in _parse_sse_frames("".join(chunks)) if ev_type == "snapshot"
    ]

    assert [
        [(r["run_id"], r["status"]) for r in snap["payload"]["runs"]] for snap in snapshots
    ] == [
        [("run-1", "running")],
        [("run-1", "completed")],
        [("run-1", "completed"), ("run-2", "running")],
    ]
    assert [snap["seq"] for snap in snapshots] == [1, 2, 3]


def test_a_pending_stacked_run_decision_reaches_the_stream_as_a_gate() -> None:
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    stack = {
        "source_kind": STACKED_RUN_SOURCE_KIND,
        "source_id": "run-9/stack",
        "attention_class": "queued",
        "reason": "Decide whether the dependent Runs go ahead",
        "evidence": {"run_id": "run-9", "nodes": [{"node_id": "a"}, {"node_id": "b"}]},
    }
    emitted, pending_gates, stale_runs = _attention_stream_events({"items": [stack]}, now=now)
    assert pending_gates == 1
    assert stale_runs == 0
    assert [(key.split(":")[0], event["payload"]["source_kind"]) for key, event in emitted] == [
        ("gate.queued", "stacked_run_decision")
    ]
    assert emitted[0][1]["run_id"] == "run-9"
