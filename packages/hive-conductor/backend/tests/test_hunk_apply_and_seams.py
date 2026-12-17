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
from routes import dag_runs as dag_runs_routes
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
from services.workspace_authority import (
    canonical_store_for_tests,
    create_workspace,
    remove_member,
    set_member,
)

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


async def _seam4_workspace(owner: str, name: str) -> Any:
    return await create_workspace(
        creator_user_id=owner,
        name=name,
        persona_template_id="engineering",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )


async def _seam4_canonical_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    owner: str,
    name: str,
) -> SimpleNamespace:
    """A canonical Run with a projection row and a registered two-hunk worktree."""
    ws = await _seam4_workspace(owner, name)
    ws_store = canonical_store_for_tests()
    root_project = await ws_store.project_store.root_for_workspace(ws.id)
    run_store = InMemoryRunStore(project_store=ws_store.project_store)
    reader = ScopedRunReader(run_store, ws_store, ws_store.project_store)
    fake_engine = SimpleNamespace(run_store=run_store, run_reader=reader)
    monkeypatch.setattr(engine_service, "get_engine", lambda: fake_engine)

    graph = Graph(
        workspace_id=ws.id,
        project_id=root_project.project_id,
        name=name,
        nodes=[Node(node_id="implement", node_type="builders.pipeline_stage", name="Implement")],
    )
    run = await run_store.create_run(graph, actor_principal_id=owner)
    await get_dag_run_store().start_run(
        run_id=run.run_id,
        canonical_run_id=run.run_id,
        workspace_id=ws.id,
        dag_id=name,
    )
    repo_dir, file_header, hunks = _init_git_repo_with_two_hunks(tmp_path / "authorized-worktree")
    register_run_worktree(run.run_id, repo_dir)
    return SimpleNamespace(
        ws=ws,
        run_id=run.run_id,
        repo=repo_dir,
        file_header=file_header,
        specs=[HunkSpecBody(index=h.index, text=h.text) for h in hunks],
    )


@pytest.mark.asyncio
async def test_apply_run_hunks_refuses_malformed_header_root_and_decisions_without_touching_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seam = await _seam4_canonical_run(
        tmp_path, monkeypatch, owner="owner-s4-refuse", name="builders-hunk-refusals"
    )
    owner = _MockRequest("owner-s4-refuse")
    before = (seam.repo / "sample.txt").read_text(encoding="utf-8")

    # A NUL byte inside a patch header line is refused before git ever sees it.
    with pytest.raises(HTTPException) as exc_nul:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header="--- a/sample.txt\x00\n+++ b/sample.txt\n",
                hunks=seam.specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_nul.value.status_code == 400
    assert exc_nul.value.detail == "invalid patch header"

    # A blank worktree_root is a malformed request, not "use the default root".
    with pytest.raises(HTTPException) as exc_blank_root:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header=seam.file_header,
                hunks=seam.specs,
                decisions={0: "accepted"},
                confirmed=True,
                worktree_root="   ",
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_blank_root.value.status_code == 400
    assert exc_blank_root.value.detail == "worktree_root must be non-empty"

    # A decision for a hunk the request never carried is refused by index.
    with pytest.raises(HTTPException) as exc_unknown:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header=seam.file_header,
                hunks=seam.specs,
                decisions={0: "accepted", 7: "accepted"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_unknown.value.status_code == 400
    assert exc_unknown.value.detail == "decision references unknown hunk index 7"

    # Rejecting every hunk leaves nothing to apply.
    with pytest.raises(HTTPException) as exc_none_accepted:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header=seam.file_header,
                hunks=seam.specs,
                decisions={0: "rejected", 1: "reject"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_none_accepted.value.status_code == 400
    assert exc_none_accepted.value.detail == "no accepted hunks selected"

    assert (seam.repo / "sample.txt").read_text(encoding="utf-8") == before


@pytest.mark.asyncio
async def test_apply_run_hunks_defaults_to_registered_worktree_and_creates_file_from_dev_null(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seam = await _seam4_canonical_run(
        tmp_path, monkeypatch, owner="owner-s4-new", name="builders-hunk-new-file"
    )

    # No worktree_root in the request: the server-registered root is the target,
    # and `/dev/null` (the "no such file" side of a new-file patch) is not a path.
    result = await apply_run_hunks(
        seam.run_id,
        ApplyHunksRequest(
            file_header=(
                "diff --git a/notes.txt b/notes.txt\n"
                "new file mode 100644\n"
                "--- /dev/null\n"
                "+++ b/notes.txt\n"
            ),
            hunks=[HunkSpecBody(index=0, text="@@ -0,0 +1,2 @@\n+first note\n+second note")],
            decisions={0: "edited"},
            confirmed=True,
        ),
        _MockRequest("owner-s4-new"),  # type: ignore[arg-type]
    )

    assert result == {
        "run_id": seam.run_id,
        "applied": True,
        "applied_indices": [0],
        "rejected_indices": [],
        "edited_indices": [0],
        "decisions": {"0": "edit"},
    }
    assert (seam.repo / "notes.txt").read_text(encoding="utf-8") == "first note\nsecond note\n"
    assert "MODIFIED" not in (seam.repo / "sample.txt").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_apply_run_hunks_maps_blank_patch_to_400_and_drifted_worktree_to_409(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seam = await _seam4_canonical_run(
        tmp_path, monkeypatch, owner="owner-s4-drift", name="builders-hunk-drift"
    )
    owner = _MockRequest("owner-s4-drift")

    # An accepted hunk whose patch text is only whitespace selects nothing.
    with pytest.raises(HTTPException) as exc_blank:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header=" ",
                hunks=[HunkSpecBody(index=0, text=" ")],
                decisions={0: "accepted"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_blank.value.status_code == 400
    assert exc_blank.value.detail == "no hunks selected"

    # The worktree moved on after the diff was captured: `git apply --check`
    # refuses, the caller is told it is a conflict, and nothing is written.
    target = seam.repo / "sample.txt"
    drifted = target.read_text(encoding="utf-8").replace("line 1\n", "line 1 DRIFTED\n", 1)
    target.write_text(drifted, encoding="utf-8")
    with pytest.raises(HTTPException) as exc_drift:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header=seam.file_header,
                hunks=seam.specs,
                decisions={0: "accepted", 1: "accepted"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_drift.value.status_code == 409
    assert "sample.txt" in str(exc_drift.value.detail)
    assert target.read_text(encoding="utf-8") == drifted


@pytest.mark.asyncio
async def test_apply_run_hunks_uses_worktree_named_by_run_event_when_engine_is_not_started(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = await _seam4_workspace("owner-s4-event", "Seam 4 Event Worktree")
    repo_dir, file_header, hunks = _init_git_repo_with_two_hunks(tmp_path / "event-worktree")
    outside_repo, _, _ = _init_git_repo_with_two_hunks(tmp_path / "outside-repo")

    # A projection-only row: no canonical Run, no registered binding. The only
    # server-side record of where the Run worked is its own event payload.
    dag_store = get_dag_run_store()
    await dag_store.start_run(
        run_id="row-s4-event-worktree",
        workspace_id=ws.id,
        dag_id="builders-hunk-event",
    )
    await dag_store.append_event(
        "row-s4-event-worktree",
        event_type="pm_node_completed",
        role="builders",
        capability="implement",
        payload={"worktree_root": str(repo_dir)},
    )
    # The engine never started: `get_engine()` raises and contributes no roots.
    monkeypatch.setattr(engine_service, "_singleton", None)
    body_specs = [HunkSpecBody(index=h.index, text=h.text) for h in hunks]

    # A root the Run's events never named stays refused.
    with pytest.raises(HTTPException) as exc_escape:
        await apply_run_hunks(
            "row-s4-event-worktree",
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={1: "accept"},
                confirmed=True,
                worktree_root=str(outside_repo),
            ),
            _MockRequest("owner-s4-event"),  # type: ignore[arg-type]
        )
    assert exc_escape.value.status_code == 403

    result = await apply_run_hunks(
        "row-s4-event-worktree",
        ApplyHunksRequest(
            file_header=file_header,
            hunks=body_specs,
            decisions={1: "accept"},
            confirmed=True,
        ),
        _MockRequest("owner-s4-event"),  # type: ignore[arg-type]
    )
    assert result["applied_indices"] == [1]
    applied_text = (repo_dir / "sample.txt").read_text(encoding="utf-8")
    assert "line 25 MODIFIED" in applied_text
    assert "line 1 MODIFIED" not in applied_text
    assert "MODIFIED" not in (outside_repo / "sample.txt").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_apply_run_hunks_answers_409_when_no_worktree_is_authorized_for_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = await _seam4_workspace("owner-s4-none", "Seam 4 No Worktree")
    repo_dir, file_header, hunks = _init_git_repo_with_two_hunks(tmp_path / "unbound-repo")
    body_specs = [HunkSpecBody(index=h.index, text=h.text) for h in hunks]
    owner = _MockRequest("owner-s4-none")
    dag_store = get_dag_run_store()

    # 1) The engine is up but holds no canonical RunStore to ask.
    await dag_store.start_run(
        run_id="row-s4-no-run-store", workspace_id=ws.id, dag_id="builders-hunk-none"
    )
    monkeypatch.setattr(
        engine_service, "get_engine", lambda: SimpleNamespace(run_store=None, run_reader=None)
    )
    with pytest.raises(HTTPException) as exc_no_store:
        await apply_run_hunks(
            "row-s4-no-run-store",
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_no_store.value.status_code == 409
    assert exc_no_store.value.detail == "no authorized worktree attached to this run"

    # 2) The row points at a canonical Run the RunStore does not hold.
    ws_store = canonical_store_for_tests()
    run_store = InMemoryRunStore(project_store=ws_store.project_store)
    reader = ScopedRunReader(run_store, ws_store, ws_store.project_store)
    monkeypatch.setattr(
        engine_service,
        "get_engine",
        lambda: SimpleNamespace(run_store=run_store, run_reader=reader),
    )
    await dag_store.start_run(
        run_id="row-s4-missing-canonical",
        canonical_run_id="canonical-run-that-does-not-exist",
        workspace_id=ws.id,
        dag_id="builders-hunk-none",
    )
    with pytest.raises(HTTPException) as exc_missing:
        await apply_run_hunks(
            "row-s4-missing-canonical",
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_missing.value.status_code == 409
    assert exc_missing.value.detail == "no authorized worktree attached to this run"

    # Naming a real git checkout does not authorize it.
    with pytest.raises(HTTPException) as exc_named:
        await apply_run_hunks(
            "row-s4-missing-canonical",
            ApplyHunksRequest(
                file_header=file_header,
                hunks=body_specs,
                decisions={0: "accepted"},
                confirmed=True,
                worktree_root=str(repo_dir),
            ),
            owner,  # type: ignore[arg-type]
        )
    assert exc_named.value.status_code == 403
    assert "MODIFIED" not in (repo_dir / "sample.txt").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_apply_run_hunks_answers_404_when_membership_is_revoked_after_the_visibility_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seam = await _seam4_canonical_run(
        tmp_path, monkeypatch, owner="owner-s4-revoke", name="builders-hunk-revoked"
    )
    await set_member(seam.ws.id, user_id="editor-s4-revoke", role="editor")

    real_visible_run_detail = dag_runs_routes.visible_run_detail

    async def _visible_then_revoked(user_id: str, run_id: str) -> dict[str, Any] | None:
        detail = await real_visible_run_detail(user_id, run_id)
        await remove_member(seam.ws.id, user_id=user_id)
        return detail

    monkeypatch.setattr(dag_runs_routes, "visible_run_detail", _visible_then_revoked)

    with pytest.raises(HTTPException) as exc_revoked:
        await apply_run_hunks(
            seam.run_id,
            ApplyHunksRequest(
                file_header=seam.file_header,
                hunks=seam.specs,
                decisions={0: "accepted"},
                confirmed=True,
            ),
            _MockRequest("editor-s4-revoke"),  # type: ignore[arg-type]
        )
    assert exc_revoked.value.status_code == 404
    assert exc_revoked.value.detail == "run not found"
    assert "MODIFIED" not in (seam.repo / "sample.txt").read_text(encoding="utf-8")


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
