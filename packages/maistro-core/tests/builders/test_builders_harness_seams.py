"""Behavioral tests for Builders harness alignment seams (Seams 1, 2, 3, and 5).

Covers:
- Seam 1: ReadOnlyVerificationGate <-> lane_permissions.intersect_permissions
- Seam 2: retro_telemetry_counts + ShadowRecorder <-> packs/refinery & registry
- Seam 3: worktree_resume <-> sandbox (GitWorktreeWorkspace & LocalWorktreeSandbox)
- Seam 5: named_ops <-> graph_executor / interactive Attempt evidence coexistence
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maistro.builders.errors import WorkspaceTeardownError
from maistro.builders.interactive import CanonicalInteractiveTurnExecutor
from maistro.builders.named_ops import (
    BUILDERS_NAMED_OPS_METADATA_KEY,
    NamedOp,
    TurnOpJournal,
    named_ops_from_metadata,
)
from maistro.builders.packs import (
    ModelPackManifest,
    ModelPackRegistry,
    PackActivationError,
    PackTrust,
    activate_pack_candidate,
    build_pack_telemetry_batch,
    compile_pack,
    harvest_pack_proposals_from_retros,
)
from maistro.builders.retro import ATTEMPT_RETRO_EVIDENCE_KEY, AttemptRetro
from maistro.builders.sandbox import GitWorktreeWorkspace, LocalWorktreeSandbox
from maistro.builders.verifier import (
    MUTATING_TOOLS,
    READ_ONLY_TOOLS,
    ReadOnlyVerificationGate,
    VerificationPermissionError,
    read_only_permission_table,
)
from maistro.governance.promotion import PromotionApproval
from maistro.governance.shadow import ShadowAgreementStats, ShadowRecorder
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    InMemoryGraphContinuationStore,
)
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.store import InMemoryRunStore
from maistro.security._types import PermissionTable


def _init_git_repo(repo_dir: Path) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "seams@example.test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Seams Tester"], cwd=repo_dir, check=True)
    (repo_dir / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=repo_dir, check=True)
    return repo_dir


# ── Seam 1: ReadOnlyVerificationGate <-> lane_permissions.intersect_permissions ──


def test_read_only_permission_table_rejects_mutating_tools_and_denies_all_mutators() -> None:
    roles = frozenset({"verifier", "reviewer"})
    table = read_only_permission_table(roles)
    for ro_tool in READ_ONLY_TOOLS:
        assert table[ro_tool] == roles
    for mut_tool in MUTATING_TOOLS:
        assert table[mut_tool] == frozenset()

    with pytest.raises(VerificationPermissionError, match="write_file"):
        read_only_permission_table(roles, allowed_tools=frozenset({"read_file", "write_file"}))


def test_verification_gate_from_permission_table_never_widens_parent_deny_or_allows_mutators() -> (
    None
):
    parent: PermissionTable = {
        # Parent explicitly denies read_file (empty role set) and restricts list_dir to admin only.
        "read_file": frozenset(),
        "list_dir": frozenset({"admin"}),
        # Parent grants verifier grep, find_files, AND dangerous mutating tools + custom mutator.
        "grep": frozenset({"verifier", "builder"}),
        "find_files": frozenset({"verifier"}),
        "write_file": frozenset({"verifier", "builder"}),
        "run_shell": frozenset({"verifier"}),
        "git_push": frozenset({"verifier"}),
        "custom_deploy_tool": frozenset({"verifier"}),
    }

    gate = ReadOnlyVerificationGate.from_permission_table(
        parent,
        actor_roles=frozenset({"verifier"}),
    )

    # Parent-allowed read-only tools matching actor_roles survive.
    assert gate.effective_tools == frozenset({"grep", "find_files"})
    assert gate.is_allowed("grep") is True
    assert gate.is_allowed("find_files") is True

    # Parent denies (explicit empty set, missing key, or disjoint role) can NEVER be widened.
    assert gate.is_allowed("read_file") is False
    assert gate.is_allowed("list_dir") is False
    assert gate.is_allowed("run_readonly_check") is False
    with pytest.raises(VerificationPermissionError):
        gate.authorize_tool("read_file")

    # Mutating tools and non-allowlisted tools are NEVER permitted even when parent allows them.
    for denied in ("write_file", "run_shell", "git_push", "custom_deploy_tool"):
        assert gate.is_allowed(denied) is False
        with pytest.raises(VerificationPermissionError):
            gate.authorize_tool(denied)

    # The underlying intersected PermissionTable itself records empty role sets for every denied tool.
    effective_table = gate.permission_table
    assert effective_table is not None
    assert effective_table["read_file"] == frozenset()
    assert effective_table["write_file"] == frozenset()
    assert effective_table["run_shell"] == frozenset()
    assert effective_table["custom_deploy_tool"] == frozenset()
    assert effective_table["grep"] == frozenset({"verifier"})

    # Effect & checkpoint recording remain unconditionally refused.
    with pytest.raises(VerificationPermissionError):
        gate.record_effect()
    with pytest.raises(VerificationPermissionError):
        gate.record_checkpoint()


# ── Seam 2: retro_telemetry_counts + ShadowRecorder <-> packs/refinery & registry ──


def test_build_pack_telemetry_batch_and_harvest_proposals_from_retros_and_shadow() -> None:
    now = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)
    retros = [
        AttemptRetro(
            run_id="run-1",
            attempt_id="att-1",
            outcome="failed",
            source="agent",
            what_didnt=(
                "Patch hunk apply failed because whitespace indent differed",
                "JSON decode error parsing MAISTRO_RESULT output",
            ),
            created_at="2026-12-16T18:00:05+00:00",
        ),
        # Older duplicate (run_id, attempt_id) must be deduplicated cleanly in favor of newest.
        AttemptRetro(
            run_id="run-1",
            attempt_id="att-1",
            outcome="failed",
            source="agent",
            what_didnt=("Patch hunk apply failed because whitespace indent differed",),
            created_at="2026-12-16T18:00:01+00:00",
        ),
        AttemptRetro(
            run_id="run-1",
            attempt_id="att-2",
            outcome="timed_out",
            source="mined",
            what_didnt=("Execution exceeded timeout budget",),
            created_at="2026-12-16T18:00:10+00:00",
        ),
    ]

    recorder = ShadowRecorder()
    # 2 agreements, 1 disagreement, 1 candidate error -> 2 shadow anomalies (not double counted).
    recorder.record("pack.route", input_data={"k": 1}, live="a", candidate="a", now=now)
    recorder.record("pack.route", input_data={"k": 2}, live="a", candidate="a", now=now)
    recorder.record("pack.route", input_data={"k": 3}, live="a", candidate="b", now=now)
    recorder.record(
        "pack.route",
        input_data={"k": 4},
        live="a",
        candidate_fn=lambda: (_ for _ in ()).throw(RuntimeError("candidate boom")),
        now=now,
    )
    stats = recorder.agreement_stats("pack.route", now=now)
    assert stats.total == 4
    assert stats.agree == 2
    assert stats.candidate_errors == 1

    synthetic_err_only = ShadowAgreementStats(
        point="pack.synthetic",
        total=3,
        agree=3,
        rate=1.0,
        candidate_errors=2,
        ready_for_cutover=False,
    )

    batch = build_pack_telemetry_batch(
        retros,
        permission_denies=2,
        compaction_events=3,
        shadow_stats=[stats, synthetic_err_only],
    )
    assert batch.permission_denies == 2
    assert batch.compaction_events == 3
    assert batch.human_edits_after_agent == 1
    # decode_signals (1) + timeout_signals (2: outcome + what_didnt) + shadow anomalies (2 + 2) = 7
    assert batch.routing_anomalies == 7

    proposals = harvest_pack_proposals_from_retros(
        retros,
        pack_id="builders-claude",
        permission_denies=2,
        compaction_events=3,
        shadow_stats=[stats],
    )
    assert len(proposals) == 4
    diffs = "\n".join(p.diff for p in proposals)
    assert "tool-permissions.md" in diffs
    assert "edit-format.md" in diffs
    assert "budget.md" in diffs
    assert "decision-adapter.md" in diffs


def test_model_pack_registry_requires_approval_and_exposes_active_and_ledger() -> None:
    manifest = ModelPackManifest(
        id="builders-verified-pack",
        trust=PackTrust.VERIFIED,
        sections={"system": "system.md"},
    )
    profile = compile_pack(manifest, files={"system.md": "Use strict named ops."})
    registry = ModelPackRegistry()

    with pytest.raises(PackActivationError, match="approval required"):
        activate_pack_candidate(
            registry,
            pack_id=profile.pack_id,
            base_hash="sha256:base",
            proposed_hash="sha256:next",
            approval=None,
            profile=profile,
        )
    assert registry.list_active() == ()
    assert registry.promotion_ledger.records() == ()

    approval = PromotionApproval(approver="human:blake", reason="Verified on Builders eval")
    activated = activate_pack_candidate(
        registry,
        pack_id=profile.pack_id,
        base_hash="sha256:base",
        proposed_hash="sha256:next",
        approval=approval,
        profile=profile,
    )
    assert activated.pack_id == "builders-verified-pack"
    assert [p.pack_id for p in registry.list_active()] == ["builders-verified-pack"]
    assert len(registry.promotion_ledger.records()) == 1


# ── Seam 3: worktree_resume <-> sandbox (GitWorktreeWorkspace & LocalWorktreeSandbox) ──


def test_git_worktree_workspace_salvages_on_error_and_resumes_dirty_edits(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    salvage_dir = tmp_path / "salvage"

    ws = GitWorktreeWorkspace(repo, salvage_dir=salvage_dir, salvage_on_error=True)
    with pytest.raises(RuntimeError, match="simulated crash"), ws:
        branch_name = ws.branch
        worktree_path = ws.path
        (worktree_path / "app.py").write_text("value = 42\n", encoding="utf-8")
        (worktree_path / "notes.txt").write_text("untracked work\n", encoding="utf-8")
        raise RuntimeError("simulated crash")

    assert branch_name is not None
    assert not worktree_path.exists()
    assert ws.last_salvage is not None
    assert set(ws.last_salvage.files_salvaged) == {"app.py", "notes.txt"}

    resumed_path = tmp_path / "resumed-ws"
    with GitWorktreeWorkspace.resume_from_salvage(
        repo,
        branch=branch_name,
        salvage=ws.last_salvage,
        default_base="main",
        allow_fetch=False,
        worktree_path=resumed_path,
    ) as resumed:
        assert resumed.last_resume is not None
        assert resumed.last_resume.patch_applied is True
        assert resumed.last_resume.conflicts == ()
        assert (resumed.path / "app.py").read_text(encoding="utf-8") == "value = 42\n"
        assert (resumed.path / "notes.txt").read_text(encoding="utf-8") == "untracked work\n"
    assert not resumed_path.exists()


def test_a_failed_salvage_keeps_the_worktree_and_says_where_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo")

    def _disk_full(*_args: object, **_kwargs: object) -> None:
        raise OSError("artifact storage is full")

    monkeypatch.setattr("maistro.builders.sandbox.salvage_worktree", _disk_full)
    ws = GitWorktreeWorkspace(repo, salvage_dir=tmp_path / "salvage", salvage_on_error=True)
    with pytest.raises(WorkspaceTeardownError, match="kept at") as raised, ws:
        worktree_path = ws.path
        (worktree_path / "app.py").write_text("value = 42\n", encoding="utf-8")
        (worktree_path / "notes.txt").write_text("untracked work\n", encoding="utf-8")
        raise RuntimeError("simulated crash")

    # The only copy of the uncommitted work is still there, intact, and named.
    assert str(worktree_path) in str(raised.value)
    assert (worktree_path / "app.py").read_text(encoding="utf-8") == "value = 42\n"
    assert (worktree_path / "notes.txt").read_text(encoding="utf-8") == "untracked work\n"
    assert ws.last_salvage is None
    listed = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert worktree_path.name in listed


def test_a_failed_salvage_on_a_clean_exit_also_keeps_the_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    monkeypatch.setattr(
        "maistro.builders.sandbox.salvage_worktree",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("symlink rejected")),
    )
    ws = GitWorktreeWorkspace(repo, salvage_dir=tmp_path / "salvage", salvage_always=True)
    with pytest.raises(WorkspaceTeardownError, match="kept at"), ws:
        worktree_path = ws.path
        (worktree_path / "draft.txt").write_text("wip\n", encoding="utf-8")
    assert (worktree_path / "draft.txt").read_text(encoding="utf-8") == "wip\n"


def test_a_successful_salvage_still_removes_the_worktree(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    ws = GitWorktreeWorkspace(repo, salvage_dir=tmp_path / "salvage", salvage_always=True)
    with ws:
        worktree_path = ws.path
        (worktree_path / "draft.txt").write_text("wip\n", encoding="utf-8")
    assert ws.last_salvage is not None
    assert not worktree_path.exists()


def test_local_worktree_sandbox_opt_in_salvage_and_default_unchanged(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")

    # Default behavior: salvage_dir=None leaves last_salvage None.
    default_sb = LocalWorktreeSandbox(repo)
    with default_sb:
        default_sb.write_file("app.py", "value = 2\n")
    assert default_sb.last_salvage is None

    # Opt-in salvage_always=True captures dirty edits on normal pause/teardown.
    salvage_dir = tmp_path / "local-salvage"
    sb = LocalWorktreeSandbox(repo, salvage_dir=salvage_dir, salvage_always=True)
    with sb:
        sb.write_file("app.py", "value = 99\n")
        sb.write_file("draft.txt", "wip draft\n")
        branch = sb.branch
    assert branch is not None
    assert sb.last_salvage is not None
    assert set(sb.last_salvage.files_salvaged) == {"app.py", "draft.txt"}

    with LocalWorktreeSandbox.resume_from_salvage(
        repo,
        branch=branch,
        salvage=sb.last_salvage,
        default_base="main",
        allow_fetch=False,
        worktree_path=tmp_path / "resumed-local",
    ) as resumed_sb:
        assert resumed_sb.read_file("app.py") == "value = 99\n"
        assert resumed_sb.read_file("draft.txt") == "wip draft\n"
        assert resumed_sb.last_resume is not None
        assert resumed_sb.last_resume.patch_applied is True


# ── Seam 5: named_ops <-> graph_executor / interactive Attempt evidence ──


class _JournalAndRetroRunner:
    """Fake TurnRunner that populates op_journal and returns structured output or error."""

    def __init__(self, result: dict[str, Any]) -> None:
        self._result = result
        self.op_journal = TurnOpJournal(attempt_id="unbound")

    def bind_canonical_attempt(self, attempt_id: str) -> None:
        self.op_journal = TurnOpJournal(attempt_id=attempt_id)

    async def execute_turn(self, *, messages: list[dict[str, Any]]) -> dict[str, Any]:
        del messages
        self.op_journal.record(NamedOp.TURN_START)
        self.op_journal.record(NamedOp.TOOL_INTENT_LOG, tool="read_file", args_digest="abc123")
        self.op_journal.record(NamedOp.TOOL_EXECUTE, tool="read_file", ok=True)
        self.op_journal.record(NamedOp.TURN_END, stop_reason=self._result.get("stop_reason"))
        return dict(self._result)


@pytest.mark.asyncio
async def test_interactive_turn_persists_both_named_ops_and_retro_on_success_and_failure() -> None:
    project_store = InMemoryProjectScopeStore()
    workspace_id = "ws-seams-5"
    project = await project_store.create_root(workspace_id)
    run_store = InMemoryRunStore(project_store=project_store)
    durable_store = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    executor = CanonicalInteractiveTurnExecutor(
        run_store=run_store,
        durable_store=durable_store,
        workspace_id=workspace_id,
        project_id=project.project_id,
    )

    # 1) Success path: BOTH named_ops AND agent retro coexist on canonical Attempt metadata.
    success_runner = _JournalAndRetroRunner(
        {
            "stop_reason": "end_turn",
            "content": (
                "Done.\n\n"
                "### What I tried\n- Read target module\n"
                "### What worked\n- Clean test run\n"
                "### What didn't\n- None\n"
                "### What might work next\n- Ship PR\n"
            ),
        }
    )
    ok_turn = await executor.execute(
        session_id="sess-ok",
        repo="acme/app",
        prompt="Fix bug",
        messages=[{"role": "user", "content": "Fix bug"}],
        runner=success_runner,
    )
    assert ok_turn.status is RunStatus.COMPLETED
    assert ok_turn.retro is not None

    node_runs = await run_store.list_node_runs(ok_turn.run_id)
    attempts = await run_store.list_attempts(node_runs[0].node_run_id)
    ok_res = attempts[0].result
    meta = ok_res["metadata"] if isinstance(ok_res, dict) else ok_res.metadata
    assert BUILDERS_NAMED_OPS_METADATA_KEY in meta
    assert ATTEMPT_RETRO_EVIDENCE_KEY in meta
    ops = named_ops_from_metadata(meta)
    assert [op["op"] for op in ops] == [
        "turn.start",
        "tool.intent.log",
        "tool.execute",
        "turn.end",
    ]
    assert meta[ATTEMPT_RETRO_EVIDENCE_KEY]["source"] == "agent"

    # 2) Failure path: BOTH named_ops AND mined retro survive on failed Attempt metadata.
    fail_runner = _JournalAndRetroRunner({"stop_reason": "error", "error": "sandbox tool crashed"})
    fail_turn = await executor.execute(
        session_id="sess-fail",
        repo="acme/app",
        prompt="Broken turn",
        messages=[{"role": "user", "content": "Broken turn"}],
        runner=fail_runner,
    )
    assert fail_turn.status is RunStatus.FAILED
    fail_node_runs = await run_store.list_node_runs(fail_turn.run_id)
    fail_attempts = await run_store.list_attempts(fail_node_runs[0].node_run_id)
    fail_res = fail_attempts[0].result
    fail_meta = fail_res["metadata"] if isinstance(fail_res, dict) else fail_res.metadata
    assert BUILDERS_NAMED_OPS_METADATA_KEY in fail_meta
    assert ATTEMPT_RETRO_EVIDENCE_KEY in fail_meta
    assert len(named_ops_from_metadata(fail_meta)) == 4
    assert fail_meta[ATTEMPT_RETRO_EVIDENCE_KEY]["source"] == "mined"
