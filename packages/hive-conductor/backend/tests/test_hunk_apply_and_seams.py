"""Backend integration tests for Builders ↔ Workshop alignment Seams 2, 4, and 5.

Covers:
- Seam 2: `/v1/workspaces/{workspace_id}/workshop/library-status` live projection of
  ModelPackRegistry trust tiers, PackDiffProposals from retros + ShadowRecorder,
  and PromotionLedger activation_status (never auto-promoting without PromotionApproval).
- Seam 4: `POST /v1/dag-runs/{run_id}/hunks/apply` scoped authorization (404 outside
  Workspace, 403 viewer), explicit confirmation guard (409), fail-closed worktree_root
  containment (403 on arbitrary path), header traversal rejection (400), enum
  normalization (`accepted`/`rejected`/`edited`), and real `git apply` execution.
- Seam 5: Persisted `builders_named_ops` Attempt evidence projected onto Workshop SSE
  `attempt.op` frames with strict allowlisting and secret/prompt scrubbing.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from routes.dag_runs import (
    ApplyHunksRequest,
    HunkSpecBody,
    apply_run_hunks,
    clear_registered_run_worktrees_for_tests,
    register_run_worktree,
)
from routes.workshop_stream import get_workshop_library_status, subscribe_workspace_runs
from services import engine as engine_service
from services.dag_run_store import get_dag_run_store
from services.workshop_events import (
    ModelPackStatus,
    reset_workshop_events_for_tests,
    set_workspace_library_sources,
)
from services.workspace_authority import canonical_store_for_tests, create_workspace, set_member

from maistro.builders.hunk_apply import split_unified_diff
from maistro.builders.named_ops import (
    NamedOp,
    TurnOpJournal,
    journal_attempt_evidence,
)
from maistro.builders.packs import (
    ModelPackManifest,
    ModelPackRegistry,
    PackActivationError,
    PackTrust,
    activate_pack_candidate,
    compile_pack,
)
from maistro.builders.retro import AttemptRetro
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
from maistro.identity import Principal
from maistro.runs.model import AttemptStatus, RunStatus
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


@pytest.fixture(autouse=True)
def _reset_seams_state() -> Any:
    reset_workshop_events_for_tests()
    clear_registered_run_worktrees_for_tests()
    yield
    reset_workshop_events_for_tests()
    clear_registered_run_worktrees_for_tests()


def _init_git_repo_with_two_hunks(repo_dir: Path) -> tuple[Path, str, list[Any]]:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "seams@example.test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Seams Tester"], cwd=repo_dir, check=True)

    original = "\n".join([f"line {i}" for i in range(1, 26)]) + "\n"
    target = repo_dir / "sample.txt"
    target.write_text(original, encoding="utf-8")
    subprocess.run(["git", "add", "sample.txt"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repo_dir, check=True)

    modified = (
        "\n".join(
            [
                "line 1 MODIFIED" if i == 1 else ("line 25 MODIFIED" if i == 25 else f"line {i}")
                for i in range(1, 26)
            ]
        )
        + "\n"
    )
    target.write_text(modified, encoding="utf-8")
    diff_out = subprocess.run(
        ["git", "diff", "sample.txt"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    # Reset working tree back to clean base so apply_selected_hunks applies cleanly.
    subprocess.run(["git", "checkout", "--", "sample.txt"], cwd=repo_dir, check=True)

    marker = diff_out.index("@@")
    file_header = diff_out[:marker]
    hunks = split_unified_diff(diff_out)
    assert len(hunks) == 2
    return repo_dir, file_header, hunks


# ── Seam 2: Library Status projects ModelPackRegistry + PackDiffProposals + Shadow + Ledger ──


@pytest.mark.asyncio
async def test_library_status_projects_registry_proposals_shadow_and_activation_without_autopromote() -> (
    None
):
    ws = await create_workspace(
        creator_user_id="owner-s2",
        name="Seam 2 Library",
        persona_template_id="engineering",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )

    verified_profile = compile_pack(
        ModelPackManifest(
            id="pack-verified-eng",
            trust=PackTrust.VERIFIED,
            sections={"system": "sys.md"},
        ),
        files={"sys.md": "Verified engineering prompt"},
    )
    inferred_profile = compile_pack(
        ModelPackManifest(
            id="pack-inferred-local",
            trust=PackTrust.INFERRED,
            sections={"system": "sys.md"},
        ),
        files={"sys.md": "Inferred prompt"},
    )
    registry = ModelPackRegistry()
    # Unapproved activation MUST fail (never auto-promotes).
    with pytest.raises(PackActivationError):
        activate_pack_candidate(
            registry,
            pack_id=inferred_profile.pack_id,
            base_hash="sha256:0",
            proposed_hash="sha256:1",
            approval=None,
            profile=inferred_profile,
        )
    # Explicitly approved activation succeeds and lands in registry.
    activate_pack_candidate(
        registry,
        pack_id=verified_profile.pack_id,
        base_hash="sha256:0",
        proposed_hash="sha256:v1",
        approval=PromotionApproval(approver="human:owner-s2", reason="Eval passed"),
        profile=verified_profile,
    )

    # Separate PromotionLedger with activation criteria & receipt proof.
    ledger = PromotionLedger()
    contract = PromotionContract(
        protected_refs={scope: frozenset() for scope in PromotionScope},
        ledger=ledger,
    )
    rec = contract.promote(
        CandidateChange(
            scope=PromotionScope.ROUTING_CONFIG,
            subject="pack-verified-eng",
            base_version=0,
            base_content_hash="sha256:0",
            proposed_content_hash="sha256:v1",
            changed_refs=("packs/pack-verified-eng/",),
            author="human:author",
            evidence=EvaluationEvidence(
                evaluation_run_ids=("run-eval-s2",),
                evaluator_versions={"builders": "1.0"},
            ),
            activation_criteria=("canary-green",),
        ),
        PromotionApproval(approver="human:reviewer", reason="Approved"),
        current_version=0,
        current_content_hash="sha256:0",
    )
    ledger.record_activation_receipt(
        rec.record_id,
        ActivationReceipt(
            criterion="canary-green",
            outcome="pass",
            evidence="100% pass",
            recorded_at=datetime.now(UTC),
            recorded_by="ops-verifier",
        ),
    )

    now = datetime.now(UTC)
    shadow = ShadowRecorder()
    shadow.record("pack.router", input_data={"x": 1}, live="m1", candidate="m1", now=now)
    shadow.record("pack.router", input_data={"x": 2}, live="m1", candidate="m2", now=now)

    retros = [
        AttemptRetro(
            run_id="run-s2",
            attempt_id="att-s2",
            outcome="failed",
            source="agent",
            what_didnt=("Patch hunk apply mismatch on indentation",),
        )
    ]

    set_workspace_library_sources(
        ws.id,
        model_packs=[
            ModelPackStatus(
                pack_id="pack-inferred-local",
                name="Inferred Local Pack",
                trust_tier="inferred",
                source="catalog",
            )
        ],
        pack_registry=registry,
        attempt_retros=retros,
        permission_denies=1,
        shadow_recorder=shadow,
        promotion_ledger=ledger,
    )

    resp = await get_workshop_library_status(ws.id, _MockRequest("owner-s2"))  # type: ignore[arg-type]
    by_id = {p["pack_id"]: p for p in resp["model_packs"]}
    assert by_id["pack-verified-eng"]["trust_tier"] == "verified"
    assert by_id["pack-inferred-local"]["trust_tier"] == "inferred"

    assert len(resp["shadow_agreement"]) == 1
    assert resp["shadow_agreement"][0]["agreement_pct"] == 50.0
    assert resp["shadow_agreement"][0]["ready_for_cutover"] is False

    proposals = resp["pack_proposals"]
    assert len(proposals) >= 3
    assert all(p["requires_approval"] is True for p in proposals)
    assert any("edit-format.md" in p["diff"] for p in proposals)
    assert any("decision-adapter.md" in p["diff"] for p in proposals)
    assert any("tool-permissions.md" in p["diff"] for p in proposals)

    # Active registry was NEVER mutated by harvesting proposals.
    assert registry.get("pack-inferred-local") is None
    assert [p["activation_status"] for p in resp["promotions"]] == ["verified"]


# ── Seam 4: POST /v1/dag-runs/{run_id}/hunks/apply ──


@pytest.mark.asyncio
async def test_apply_run_hunks_enforces_scope_role_confirmation_path_and_applies_selected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = await create_workspace(
        creator_user_id="owner-s4",
        name="Seam 4 Hunks",
        persona_template_id="engineering",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    await set_member(ws.id, user_id="viewer-s4", role="viewer")

    ws_store = canonical_store_for_tests()
    root_project = await ws_store.project_store.root_for_workspace(ws.id)
    run_store = InMemoryRunStore(project_store=ws_store.project_store)
    reader = ScopedRunReader(run_store, ws_store, ws_store.project_store)
    fake_engine = SimpleNamespace(run_store=run_store, run_reader=reader)
    monkeypatch.setattr(engine_service, "get_engine", lambda: fake_engine)

    graph = Graph(
        workspace_id=ws.id,
        project_id=root_project.project_id,
        name="builders-hunk-test",
        nodes=[Node(node_id="implement", node_type="builders.pipeline_stage", name="Implement")],
    )
    run = await run_store.create_run(graph, actor_principal_id="owner-s4")
    await get_dag_run_store().start_run(
        run_id=run.run_id,
        canonical_run_id=run.run_id,
        workspace_id=ws.id,
        dag_id="builders-hunk-test",
    )

    repo_dir, file_header, hunks = _init_git_repo_with_two_hunks(tmp_path / "authorized-worktree")
    outside_repo, _, _ = _init_git_repo_with_two_hunks(tmp_path / "outside-repo")
    register_run_worktree(run.run_id, repo_dir)

    body_specs = [HunkSpecBody(index=h.index, text=h.text) for h in hunks]

    # 1) Outsider gets non-disclosing 404.
    with pytest.raises(HTTPException) as exc_outsider:
        await apply_run_hunks(
            run.run_id,
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            _MockRequest("outsider-s4"),  # type: ignore[arg-type]
        )
    assert exc_outsider.value.status_code == 404

    # 2) Viewer gets 403.
    with pytest.raises(HTTPException) as exc_viewer:
        await apply_run_hunks(
            run.run_id,
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            _MockRequest("viewer-s4"),  # type: ignore[arg-type]
        )
    assert exc_viewer.value.status_code == 403

    # 3) Unconfirmed request rejected with 409; file stays untouched.
    with pytest.raises(HTTPException) as exc_unconfirmed:
        await apply_run_hunks(
            run.run_id,
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted", 1: "rejected"},
                confirmed=False,
            ),
            _MockRequest("owner-s4"),  # type: ignore[arg-type]
        )
    assert exc_unconfirmed.value.status_code == 409
    assert "MODIFIED" not in (repo_dir / "sample.txt").read_text(encoding="utf-8")

    # 4) Arbitrary user-supplied worktree_root outside authorized run worktree is refused (403).
    with pytest.raises(HTTPException) as exc_escape:
        await apply_run_hunks(
            run.run_id,
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
                worktree_root=str(outside_repo),
            ),
            _MockRequest("owner-s4"),  # type: ignore[arg-type]
        )
    assert exc_escape.value.status_code == 403

    # 5) Traversal in file_header is rejected with 400.
    with pytest.raises(HTTPException) as exc_traversal:
        await apply_run_hunks(
            run.run_id,
            ApplyHunksRequest(
                file_header="--- a/../escape.txt\n+++ b/../escape.txt\n",
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            _MockRequest("owner-s4"),  # type: ignore[arg-type]
        )
    assert exc_traversal.value.status_code == 400

    # 6) Confirmed request with accepted hunk 0 and rejected hunk 1 applies ONLY hunk 0!
    result = await apply_run_hunks(
        run.run_id,
        ApplyHunksRequest(
            file_header=file_header,
            hunks=body_specs,
            decisions={0: "accepted", 1: "rejected"},
            confirmed=True,
            worktree_root=str(repo_dir),
        ),
        _MockRequest("owner-s4"),  # type: ignore[arg-type]
    )
    assert result["applied"] is True
    assert result["applied_indices"] == [0]
    assert result["rejected_indices"] == [1]
    assert result["decisions"] == {"0": "accept", "1": "reject"}

    updated_text = (repo_dir / "sample.txt").read_text(encoding="utf-8")
    assert "line 1 MODIFIED" in updated_text
    assert "line 25 MODIFIED" not in updated_text
    assert "line 25" in updated_text


# ── Seam 5: builders_named_ops Attempt evidence -> Workshop SSE attempt.op ──


@pytest.mark.asyncio
async def test_named_ops_attempt_evidence_streams_as_scrubbed_attempt_op_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = await create_workspace(
        creator_user_id="owner-s5",
        name="Seam 5 Stream",
        persona_template_id="engineering",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    ws_store = canonical_store_for_tests()
    root_project = await ws_store.project_store.root_for_workspace(ws.id)
    run_store = InMemoryRunStore(project_store=ws_store.project_store)
    reader = ScopedRunReader(run_store, ws_store, ws_store.project_store)
    fake_engine = SimpleNamespace(run_store=run_store, run_reader=reader)
    monkeypatch.setattr(engine_service, "get_engine", lambda: fake_engine)

    graph = Graph(
        workspace_id=ws.id,
        project_id=root_project.project_id,
        name="builders-named-ops-stream",
        nodes=[Node(node_id="implement", node_type="builders.pipeline_stage", name="Implement")],
    )
    run = await run_store.create_run(graph, actor_principal_id="owner-s5")
    await run_store.transition_run(run.run_id, RunStatus.QUEUED)
    await run_store.transition_run(run.run_id, RunStatus.RUNNING)
    nr = await run_store.create_node_run(run.run_id, node_id="implement")
    await run_store.transition_node_run(nr.node_run_id, RunStatus.QUEUED)
    await run_store.transition_node_run(nr.node_run_id, RunStatus.RUNNING)
    attempt = await run_store.create_attempt(nr.node_run_id, runtime_id="local")
    await run_store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)

    journal = TurnOpJournal(attempt_id=attempt.attempt_id)
    journal.record(NamedOp.TURN_START, pack_id="builders-v1", trust="verified")
    journal.record(
        NamedOp.TOOL_INTENT_LOG,
        tool="read_file",
        args_digest="deadbeef01234567",
        prompt="SECRET PROMPT SHOULD BE DROPPED",
        token="sk-" + "1234567890" + "abcdef123456",
    )
    journal.record(
        NamedOp.TOOL_EXECUTE,
        tool="read_file",
        ok=True,
        error_code="Bearer tok_secret_value_123456",
    )

    await run_store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.COMPLETED,
        result={"metadata": journal_attempt_evidence(journal)},
    )
    await get_dag_run_store().start_run(
        run_id=run.run_id,
        canonical_run_id=run.run_id,
        workspace_id=ws.id,
        dag_id="builders-named-ops-stream",
    )

    response = await subscribe_workspace_runs(
        ws.id,
        _MockRequest("owner-s5"),  # type: ignore[arg-type]
        once=True,
    )
    chunks: list[str] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))
    raw_sse = "".join(chunks)

    # Parse all SSE envelopes emitted.
    envelopes: list[dict[str, Any]] = []
    for block in raw_sse.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                envelopes.append(json.loads(line[6:]))

    named_op_events = [
        env
        for env in envelopes
        if env["event_type"] == "attempt.op" and env["origin"] == "builders.named_ops"
    ]
    assert [e["payload"]["op"] for e in named_op_events] == [
        "turn.start",
        "tool.intent.log",
        "tool.execute",
    ]
    assert [e["payload"]["step"] for e in named_op_events] == [1, 2, 3]
    assert all(e["attempt_id"] == attempt.attempt_id for e in named_op_events)
    assert named_op_events[1]["payload"]["tool"] == "read_file"
    assert named_op_events[1]["payload"]["args_digest"] == "deadbeef01234567"

    # Strict scrubbing: no forbidden keys or secret tokens anywhere in wire payload.
    assert "SECRET PROMPT SHOULD BE DROPPED" not in raw_sse
    assert "sk-1234567890abcdef123456" not in raw_sse
    assert "tok_secret_value_123456" not in raw_sse
    assert "[REDACTED]" in named_op_events[2]["payload"]["error_code"]
