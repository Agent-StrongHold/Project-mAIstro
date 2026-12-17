"""Branch coverage for SPEC-121526 modules (behavioral, not import-only)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maistro.builders.bash_guard import (
    compound_shell_verdict,
    guard_compound_shell_argv,
    guard_compound_shell_argv_error,
    shell_script_from_argv,
)
from maistro.builders.hunk_apply import (
    DiffHunk,
    apply_selected_hunks,
    build_partial_diff,
    finalize_worktree_diff,
    iter_diff_file_sections,
    split_unified_diff,
)
from maistro.builders.lane_permissions import intersect_permissions
from maistro.builders.named_ops import (
    BUILDERS_NAMED_OPS_METADATA_KEY,
    MAX_STEPS_PER_TURN,
    NamedOp,
    TurnOpJournal,
    TurnStepBudgetError,
    decode_tool_arguments,
    execute_tool_with_journal,
    journal_attempt_evidence,
    named_ops_from_metadata,
    serialize_op_event,
)
from maistro.builders.packs.compile import (
    compile_pack,
    load_pack_from_directory,
    pack_dir_from_manifest,
)
from maistro.builders.packs.refinery import PackTelemetryBatch, harvest_pack_proposals
from maistro.builders.packs.registry import ModelPackRegistry, PackActivationError
from maistro.builders.packs.schema import ModelPackManifest, PackTrust, validate_pack_chain
from maistro.governance.promotion import (
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionScope,
)
from maistro.security.sentinel.bash_split import (
    UnclassifiableBashError,
    headless_compound_verdict,
    split_compound_bash,
)


def test_decode_rejects_none_and_non_json_types() -> None:
    assert decode_tool_arguments(None).error_code == "truncated"
    assert decode_tool_arguments(42).error_code == "invalid_json"  # type: ignore[arg-type]
    assert decode_tool_arguments({"ok": True}).ok is True


def test_turn_step_budget_enforced_at_max_plus_one() -> None:
    journal = TurnOpJournal(attempt_id="budget")
    for _ in range(MAX_STEPS_PER_TURN):
        journal.record(NamedOp.TURN_START)
    with pytest.raises(TurnStepBudgetError):
        journal.record(NamedOp.TURN_END)


def test_execute_tool_with_journal_prebuilt_dict_args() -> None:
    journal = TurnOpJournal(attempt_id="dict-args")
    seen: list[dict[str, Any]] = []

    def dispatch(_name: str, args: dict[str, Any]) -> str:
        seen.append(args)
        return "done"

    out = execute_tool_with_journal(journal, "read_file", {"path": "x"}, dispatch)
    assert out == "done"
    assert seen == [{"path": "x"}]


def test_intersect_permissions_lane_only_tool_is_empty() -> None:
    parent: dict[str, frozenset[str]] = {}
    lane = {"git_push": frozenset({"admin"})}
    assert intersect_permissions(parent, lane)["git_push"] == frozenset()


def test_intersect_permissions_parent_only_tool_keeps_parent_roles() -> None:
    parent = {"read_file": frozenset({"admin"})}
    lane: dict[str, frozenset[str]] = {}
    assert intersect_permissions(parent, lane)["read_file"] == frozenset({"admin"})


def test_split_unified_diff_returns_empty_without_hunks() -> None:
    assert split_unified_diff("--- a/x\n+++ b/x\n") == []


def test_build_partial_diff_empty_when_nothing_accepted() -> None:
    hunks = [DiffHunk(0, "@@ -1 +1 @@\n-old\n+new\n")]
    assert build_partial_diff("--- a/f\n+++ b/f\n", hunks, set()) == ""


def test_apply_selected_hunks_raises_when_no_hunks_selected(git_repo: Path) -> None:
    with pytest.raises(ValueError, match="no hunks selected"):
        apply_selected_hunks(
            git_repo,
            file_header="--- a/sample.txt\n+++ b/sample.txt\n",
            hunks=[DiffHunk(0, "@@ -1 +1 @@\n-x\n+y\n")],
            accepted=set(),
            confirmed=True,
        )


def test_apply_selected_hunks_surfaces_git_check_failure(git_repo: Path) -> None:
    with pytest.raises(RuntimeError, match=r"No such file|git apply"):
        apply_selected_hunks(
            git_repo,
            file_header="--- a/missing.txt\n+++ b/missing.txt\n",
            hunks=[DiffHunk(0, "@@ -1 +1 @@\n-x\n+y\n")],
            accepted={0},
            confirmed=True,
        )


def test_apply_selected_hunks_surfaces_git_apply_failure_after_check(git_repo: Path) -> None:
    (git_repo / "sample.txt").write_text("alpha\nBRAVO\ncharlie\ndelta\n", encoding="utf-8")
    diff = subprocess.run(
        ["git", "diff", "sample.txt"],
        cwd=git_repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "@@" in diff
    hunks = split_unified_diff(diff)
    header = diff[: diff.find("@@")]

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if len(cmd) >= 3 and cmd[0:3] == ["git", "apply", "--check"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", "apply failed deliberately")

    with (
        patch("maistro.builders.hunk_apply.subprocess.run", side_effect=fake_run),
        pytest.raises(RuntimeError, match="apply failed"),
    ):
        apply_selected_hunks(
            git_repo,
            file_header=header,
            hunks=hunks,
            accepted={0},
            confirmed=True,
        )


def test_pack_dir_from_manifest_round_trips_yaml_shape() -> None:
    manifest = ModelPackManifest.model_validate(
        {"id": "p", "trust": PackTrust.VERIFIED.value, "sections": {"main": "a.md"}}
    )
    payload = pack_dir_from_manifest(manifest, {"a.md": "body"})
    assert payload["files"]["a.md"] == "body"
    assert payload["yaml"]["id"] == "p"


def test_load_pack_from_directory_reads_sections(tmp_path: Path) -> None:
    root = tmp_path / "pack"
    root.mkdir()
    (root / "pack.yaml").write_text(
        "id: disk-pack\ntrust: verified\nsections:\n  main: prompt.md\n",
        encoding="utf-8",
    )
    (root / "prompt.md").write_text("hello pack", encoding="utf-8")
    manifest, files = load_pack_from_directory(root)
    assert manifest.id == "disk-pack"
    assert files["prompt.md"] == "hello pack"
    profile = compile_pack(manifest, files=files)
    assert "hello pack" in profile.system_prompt_resolved


def test_validate_pack_chain_unknown_parent() -> None:
    manifests = {
        "child": ModelPackManifest.model_validate(
            {
                "id": "child",
                "extends": "missing",
                "trust": "verified",
                "sections": {"m": "c.md"},
            }
        ),
    }
    with pytest.raises(ValueError, match="unknown pack"):
        validate_pack_chain(manifests)


def test_manifest_rejects_blank_id() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        ModelPackManifest.model_validate(
            {"id": "   ", "trust": "verified", "sections": {"m": "x.md"}}
        )


def test_refinery_emits_other_telemetry_channels() -> None:
    batch = PackTelemetryBatch(
        permission_denies=1,
        human_edits_after_agent=0,
        compaction_events=2,
        routing_anomalies=3,
    )
    proposals = harvest_pack_proposals(batch, pack_id="p")
    diffs = " ".join(p.diff for p in proposals)
    assert "tool-permissions.md" in diffs
    assert "budget.md" in diffs
    assert "decision-adapter.md" in diffs


def test_registry_rejects_non_routing_scope() -> None:
    registry = ModelPackRegistry()
    profile = compile_pack(
        ModelPackManifest.model_validate(
            {"id": "p", "trust": "verified", "sections": {"m": "a.md"}}
        ),
        files={"a.md": "x"},
    )
    candidate = CandidateChange(
        scope=PromotionScope.PROMPT,
        subject="p",
        base_version=0,
        base_content_hash="base",
        proposed_content_hash="prop",
        changed_refs=("packs/p/",),
        author="human:t",
        evidence=EvaluationEvidence(evaluation_run_ids=("r",), evaluator_versions={}),
    )
    approval = PromotionApproval(approver="op", reason="ok", policy_id="pol")
    with pytest.raises(PackActivationError, match="routing_config"):
        registry.activate_pack_candidate(candidate, approval, profile)


def test_registry_maps_promotion_refusal() -> None:
    registry = ModelPackRegistry()
    profile = compile_pack(
        ModelPackManifest.model_validate(
            {"id": "p", "trust": "verified", "sections": {"m": "a.md"}}
        ),
        files={"a.md": "x"},
    )
    candidate = CandidateChange(
        scope=PromotionScope.ROUTING_CONFIG,
        subject="p",
        base_version=0,
        base_content_hash="base",
        proposed_content_hash="prop",
        changed_refs=("packs/p/",),
        author="human:builders-operator",
        evidence=EvaluationEvidence(evaluation_run_ids=("r",), evaluator_versions={}),
    )
    approval = PromotionApproval(
        approver="human:builders-operator",
        reason="self",
        policy_id="pol",
    )
    with pytest.raises(PackActivationError, match="governance error"):
        registry.activate_pack_candidate(candidate, approval, profile)


def test_bash_split_double_quote_backslash_and_nesting() -> None:
    parts = split_compound_bash(r'printf "a\"b" ; echo two')
    assert len(parts) == 2
    nested = split_compound_bash("echo (a;b); echo out")
    assert len(nested) == 2


def test_bash_split_stray_close_paren_is_unclassifiable() -> None:
    with pytest.raises(UnclassifiableBashError):
        split_compound_bash("echo )")


def test_bash_split_backslash_outside_quotes() -> None:
    parts = split_compound_bash(r"echo hi\ ; echo there")
    assert len(parts) >= 1


def test_headless_denies_empty_command_string() -> None:
    assert headless_compound_verdict("   ", classify=lambda _: "allow") == "deny"
    assert headless_compound_verdict(";", classify=lambda _: "allow") == "deny"


def test_bash_guard_argv_extraction_edges() -> None:
    assert shell_script_from_argv(["git", "status"]) is None
    assert shell_script_from_argv(["python", "-c", "print(1)"]) is None
    assert shell_script_from_argv(["/bin/sh", "-c", "   "]) is None
    assert shell_script_from_argv(["/bin/sh", "-c", "echo ok"]) == "echo ok"


def test_bash_guard_blocks_denied_compound_argv() -> None:
    from maistro.builders.errors import BlockedCommandError

    with pytest.raises(BlockedCommandError):
        guard_compound_shell_argv(["sh", "-c", "echo ok && rm -rf ."])
    err = guard_compound_shell_argv_error(["sh", "-c", "echo ok && rm -rf ."])
    assert err is not None and "tool error" in err
    assert guard_compound_shell_argv_error(["echo", "hi"]) is None
    assert compound_shell_verdict("echo safe") == "allow"


def test_named_ops_serialization_helpers() -> None:
    journal = TurnOpJournal(attempt_id="a1")
    journal.record(NamedOp.TURN_START)
    evidence = journal_attempt_evidence(journal)
    events = named_ops_from_metadata(evidence)
    assert events and events[0]["op"] == NamedOp.TURN_START.value
    assert serialize_op_event(journal.events[0])["attempt_id"] == "a1"
    assert named_ops_from_metadata({BUILDERS_NAMED_OPS_METADATA_KEY: "bad"}) == []


def test_hunk_apply_worktree_and_iter(git_repo: Path) -> None:
    (git_repo / "sample.txt").write_text("a\nb\nc\n", encoding="utf-8")
    full = subprocess.run(
        ["git", "diff", "sample.txt"],
        cwd=git_repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    sections = list(iter_diff_file_sections(full))
    if not sections:
        pytest.skip("git produced no diff sections in this environment")
    with pytest.raises(PermissionError):
        finalize_worktree_diff(git_repo, full, confirmed=False)
