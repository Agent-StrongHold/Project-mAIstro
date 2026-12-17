"""Behavioral and property-based tests for Slice 1A independent verifier and verdict_gate."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.builders.dag import (
    BuildersDAG,
    StageResult,
    StageSpec,
    run_builders_dag,
    verdict_gate,
)
from maistro.builders.graph import RunContext
from maistro.builders.graph_executor import DispatchResult
from maistro.builders.verifier import (
    READ_ONLY_TOOLS,
    IndependentVerifier,
    InvariantVerifier,
    ParsedVerdict,
    PermissionIntersector,
    ReadOnlyVerificationGate,
    SecondaryLaneResult,
    SecondaryVerifyLaneRegistry,
    VerificationParseError,
    VerificationPermissionError,
    VerificationReport,
    VerificationVerdict,
    WorktreePathEscapeError,
    compute_tree_digest,
    derive_acceptance_criteria,
    intersect_read_only_permissions,
    parse_verification_result,
)
from maistro.graph.types import AgentRole
from maistro.types.spec import Invariant, InvariantKind, PropertyTest, Spec


class _ScriptedVerificationRunner:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def run(
        self,
        *,
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str:
        return str(await self._handler(worktree, gate, derived_acs, context))


class _ScriptedSecondaryLane:
    def __init__(self, name: str, handler: Any) -> None:
        self.name = name
        self._handler = handler

    async def run(
        self,
        *,
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        primary_verdict: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> SecondaryLaneResult:
        result: SecondaryLaneResult = await self._handler(
            worktree, gate, primary_verdict, derived_acs, context
        )
        return result


class _VerdictDagDispatcher:
    def __init__(
        self,
        verify_outputs: list[str],
        *,
        verify_context_writes: list[dict[str, Any]] | None = None,
    ) -> None:
        self._verify_outputs = verify_outputs
        self._verify_context_writes = verify_context_writes or []
        self.calls: list[str] = []

    def supports(self, agent_name: str, node_name: str) -> bool:
        return True

    async def run(
        self,
        *,
        run_id: str,
        node_name: str,
        agent_name: str,
        prompt: str,
        context: RunContext,
    ) -> DispatchResult:
        self.calls.append(node_name)
        if node_name == "verify":
            idx = self.calls.count("verify") - 1
            if self._verify_context_writes:
                write = self._verify_context_writes[min(idx, len(self._verify_context_writes) - 1)]
                context.update(write)
            out = self._verify_outputs[min(idx, len(self._verify_outputs) - 1)]
            return DispatchResult(ok=True, output=out)
        return DispatchResult(ok=True, output=f"{node_name} done")


def _make_verdict_dag(max_iterations: int = 3) -> BuildersDAG:
    return BuildersDAG(
        stages=(
            StageSpec(
                name="implement",
                agent_name="mason",
                role=AgentRole.CODER,
                prompt_template="Implement {title}",
            ),
            StageSpec(
                name="verify",
                agent_name="verifier",
                role=AgentRole.REVIEWER,
                prompt_template="Verify {implement}",
            ),
        ),
        edges=(("implement", "verify"),),
        gates={"verify": verdict_gate(max_iterations=max_iterations)},
        loop_targets={"verify": "implement"},
    )


# ── Preserved InvariantVerifier ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invariant_verifier_preserved() -> None:
    verifier = InvariantVerifier()
    empty_spec = Spec(issue_number=1, title="empty")
    res_empty = await verifier.verify(empty_spec, "test", {})
    assert res_empty.passed is True
    assert res_empty.coverage_pct == 100.0

    spec = Spec(
        issue_number=2,
        title="partial",
        invariants=(
            Invariant(
                name="inv_a",
                description="A",
                kind=InvariantKind.STATE_INVARIANT,
                expression="a >= 0",
            ),
            Invariant(
                name="inv_b",
                description="B",
                kind=InvariantKind.STATE_INVARIANT,
                expression="b >= 0",
            ),
        ),
        property_tests=(
            PropertyTest(
                name="pt_a",
                invariant_name="inv_a",
                strategy_code="st.integers()",
                test_body="assert a >= 0",
            ),
        ),
    )
    res_partial = await verifier.verify(spec, "test", {})
    assert res_partial.passed is False
    assert res_partial.coverage_pct == 50.0
    assert res_partial.failures == ("Invariant 'inv_b' has no property test",)


# ── ReadOnlyVerificationGate & PermissionIntersector ─────────────────────────


@pytest.mark.ac("SPEC-121626-52fd/AC-1")
@pytest.mark.contract("boundary")
def test_read_only_gate_authorizes_read_only_and_refuses_mutations() -> None:
    assert isinstance(intersect_read_only_permissions, PermissionIntersector)
    gate = ReadOnlyVerificationGate()
    for tool in READ_ONLY_TOOLS:
        assert gate.is_allowed(tool)
        gate.authorize_tool(tool)

    assert not gate.is_allowed("write_file")
    with pytest.raises(VerificationPermissionError, match="not permitted"):
        gate.authorize_tool("write_file")
    with pytest.raises(VerificationPermissionError, match="record_effect"):
        gate.record_effect("deploy")
    with pytest.raises(VerificationPermissionError, match="record_checkpoint"):
        gate.record_checkpoint("cp-1")


def test_read_only_gate_rejects_mutating_allowlist_and_intersects_parent() -> None:
    with pytest.raises(VerificationPermissionError, match="mutating tools"):
        ReadOnlyVerificationGate(allowed_tools=frozenset({"read_file", "edit_file"}))

    narrowed = ReadOnlyVerificationGate(
        allowed_tools=frozenset({"read_file", "grep", "git_status_readonly"}),
        parent_permissions={"tools": frozenset({"read_file", "write_file"})},
    )
    assert narrowed.effective_tools == frozenset({"read_file"})
    assert narrowed.is_allowed("read_file")
    assert not narrowed.is_allowed("grep")
    assert not narrowed.is_allowed("write_file")

    # Even a buggy/permissive intersector cannot escalate past allowed_tools or MUTATING_TOOLS.
    def overly_permissive(
        parent: Mapping[str, frozenset[str]],
        lane: Mapping[str, frozenset[str]],
    ) -> dict[str, frozenset[str]]:
        return {"tools": frozenset({"read_file", "write_file", "unexpected_tool"})}

    hardened = ReadOnlyVerificationGate(
        allowed_tools=frozenset({"read_file"}),
        intersector=overly_permissive,
    )
    assert hardened.effective_tools == frozenset({"read_file"})

    missing_scope = ReadOnlyVerificationGate(parent_permissions={"other": frozenset({"read_file"})})
    assert missing_scope.effective_tools == frozenset()


# ── derive_acceptance_criteria ───────────────────────────────────────────────


def test_derive_acceptance_criteria_detects_conflicts_unsourced_and_malformed() -> None:
    derived, issues = derive_acceptance_criteria(
        [
            "SPEC-121626-52fd@AC-1",
            "SPEC-121626-52fd@AC-1",  # idempotent same owner
            "SPEC-121626-52fd@AC-2",
            "SPEC-OTHER@AC-2",  # distinct owner conflict
            "",
            "no-at-sign",
            "@AC-9",
        ],
        ["AC-1", "AC-3", "AC-3", "   "],
    )
    assert derived == ("AC-1", "AC-2")
    assert any("Multi-owner AC conflict for AC-2" in item for item in issues)
    assert any("Unsourced declared AC: AC-3" in item for item in issues)
    assert sum("Unsourced declared AC: AC-3" in item for item in issues) == 1
    assert any("empty reference" in item for item in issues)
    assert any("no-at-sign" in item for item in issues)
    assert any("@AC-9" in item for item in issues)


# ── compute_tree_digest ──────────────────────────────────────────────────────


def test_compute_tree_digest_determinism_git_exclusion_and_tamper_sensitivity(
    tmp_path: Path,
) -> None:
    worktree = tmp_path / "repo"
    worktree.mkdir()
    (worktree / ".git").mkdir()
    (worktree / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (worktree / "a.py").write_text("x = 1\n", encoding="utf-8")
    (worktree / "sub").mkdir()
    (worktree / "sub" / "b.py").write_text("y = 2\n", encoding="utf-8")

    d1 = compute_tree_digest(worktree)
    assert d1.startswith("sha256:")
    assert compute_tree_digest(worktree) == d1

    # Changes inside .git do not affect tree digest.
    (worktree / ".git" / "index").write_bytes(b"transient-git-bytes")
    assert compute_tree_digest(worktree) == d1

    # Internal symlink is hashed deterministically.
    internal_link = worktree / "alias.py"
    os.symlink("a.py", internal_link)
    d2 = compute_tree_digest(worktree)
    assert d2 != d1

    # Content modification changes digest.
    (worktree / "a.py").write_text("x = 2\n", encoding="utf-8")
    d3 = compute_tree_digest(worktree)
    assert d3 != d2


def test_compute_tree_digest_fails_closed_on_missing_or_escaping_paths(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        compute_tree_digest(tmp_path / "missing")

    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        compute_tree_digest(regular_file)

    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    wt1 = tmp_path / "wt_file_escape"
    wt1.mkdir()
    os.symlink(outside, wt1 / "leak.txt")
    with pytest.raises(WorktreePathEscapeError, match="escapes worktree root"):
        compute_tree_digest(wt1)

    wt2 = tmp_path / "wt_dangling_escape"
    wt2.mkdir()
    os.symlink(tmp_path / "does-not-exist-outside", wt2 / "dangling.txt")
    with pytest.raises(WorktreePathEscapeError, match="escapes worktree root"):
        compute_tree_digest(wt2)

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    wt3 = tmp_path / "wt_dir_escape"
    wt3.mkdir()
    os.symlink(outside_dir, wt3 / "escape_dir")
    with pytest.raises(WorktreePathEscapeError, match="escapes worktree root"):
        compute_tree_digest(wt3)

    # Internal directory symlink inside worktree is allowed and hashed as a symlink entry.
    wt4 = tmp_path / "wt_internal_dir_link"
    wt4.mkdir()
    (wt4 / "real_dir").mkdir()
    (wt4 / "real_dir" / "f.txt").write_text("ok", encoding="utf-8")
    os.symlink("real_dir", wt4 / "link_dir")
    assert compute_tree_digest(wt4).startswith("sha256:")


# ── parse_verification_result ────────────────────────────────────────────────


@pytest.mark.ac("SPEC-121626-52fd/AC-3")
def test_parse_verification_result_happy_paths_and_fail_closed_errors() -> None:
    parsed = parse_verification_result(
        "Review complete.\n"
        '`MAISTRO_RESULT={"verdict": "MERGE-READY", "findings": "minor note", '
        '"acceptance": ["AC-1", "AC-2"], "summary": "All good"}`\n'
    )
    assert parsed.verdict is VerificationVerdict.MERGE_READY
    assert parsed.findings == ("minor note",)
    assert parsed.acceptance == ("AC-1", "AC-2")
    assert parsed.summary == "All good"

    minimal = parse_verification_result(
        'MAISTRO_RESULT={"verdict": "NEEDS-REPAIR", "findings": null, "acceptance": "", "summary": null}'
    )
    assert minimal.verdict is VerificationVerdict.NEEDS_REPAIR
    assert minimal.findings == ()
    assert minimal.acceptance == ()
    assert minimal.summary == ""

    with pytest.raises(VerificationParseError, match="Missing"):
        parse_verification_result("No marker here")

    with pytest.raises(VerificationParseError, match="Expected exactly 1"):
        parse_verification_result(
            'MAISTRO_RESULT={"verdict": "MERGE-READY"}\nMAISTRO_RESULT={"verdict": "BLOCKED"}\n'
        )

    with pytest.raises(VerificationParseError, match="Invalid MAISTRO_RESULT JSON"):
        parse_verification_result("MAISTRO_RESULT={not-json}")

    with pytest.raises(VerificationParseError, match="must be an object"):
        parse_verification_result('MAISTRO_RESULT=["MERGE-READY"]')

    with pytest.raises(VerificationParseError, match="missing string 'verdict'"):
        parse_verification_result('MAISTRO_RESULT={"verdict": 123}')

    with pytest.raises(VerificationParseError, match="Unknown verification verdict"):
        parse_verification_result('MAISTRO_RESULT={"verdict": "SHIP-IT"}')

    with pytest.raises(VerificationParseError, match="entries must be strings"):
        parse_verification_result('MAISTRO_RESULT={"verdict": "BLOCKED", "findings": [1, 2]}')

    with pytest.raises(VerificationParseError, match="must be a string or list of strings"):
        parse_verification_result('MAISTRO_RESULT={"verdict": "BLOCKED", "acceptance": {"a": 1}}')

    with pytest.raises(VerificationParseError, match="'summary' must be a string"):
        parse_verification_result('MAISTRO_RESULT={"verdict": "BLOCKED", "summary": 42}')


# ── IndependentVerifier & SecondaryVerifyLaneRegistry ────────────────────────


@pytest.mark.asyncio
async def test_independent_verifier_clean_run_and_secondary_lanes(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "module.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    async def primary_handler(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str:
        gate.authorize_tool("read_file")
        assert derived_acs == ("AC-1",)
        return (
            'MAISTRO_RESULT={"verdict": "MERGE-READY", '
            '"acceptance": ["AC-1"], "summary": "Verified"}'
        )

    async def adversarial_handler(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        primary: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> SecondaryLaneResult:
        gate.authorize_tool("grep")
        return SecondaryLaneResult(
            lane="adversarial",
            status="passed",
            verdict=VerificationVerdict.MERGE_READY,
            model_ref="alt-model",
            detail="No counterexample found",
        )

    registry = SecondaryVerifyLaneRegistry(
        {"adversarial": _ScriptedSecondaryLane("adversarial", adversarial_handler)}
    )
    assert registry.get("adversarial") is not None
    assert registry.get("refuter") is None
    with pytest.raises(ValueError, match="Unknown secondary verify lane"):
        registry.get("mystery_lane")

    verifier = IndependentVerifier(
        runner=_ScriptedVerificationRunner(primary_handler),
        lane_registry=registry,
    )
    assert isinstance(verifier.gate, ReadOnlyVerificationGate)
    assert verifier.lane_registry is registry

    report = await verifier.verify_worktree(
        wt,
        approved_source_refs=["SPEC-121626-52fd@AC-1"],
        declared_ac_ids=["AC-1"],
        enabled_lanes=("fast_local", "adversarial"),
    )
    assert report.verdict is VerificationVerdict.MERGE_READY
    assert report.tampered is False
    assert report.tree_digest_before == report.tree_digest_after
    assert report.derived_acs == ("AC-1",)
    assert report.ac_issues == ()
    assert [lane.lane for lane in report.secondary_lanes] == ["fast_local", "adversarial"]
    assert report.secondary_lanes[0].status == "skipped"
    assert report.secondary_lanes[1].status == "passed"

    round_tripped = VerificationReport.from_dict(report.to_dict())
    assert round_tripped == report

    with pytest.raises(ValueError, match="Unknown secondary verify lane"):
        await verifier.verify_worktree(wt, enabled_lanes=("bogus",))


@pytest.mark.ac("SPEC-121626-52fd/AC-2")
@pytest.mark.asyncio
async def test_independent_verifier_tamper_detection_and_escalations(tmp_path: Path) -> None:
    wt = tmp_path / "wt_tamper"
    wt.mkdir()
    target = wt / "app.py"
    target.write_text("value = 1\n", encoding="utf-8")

    # 1. File modified during verification -> BLOCKED + tampered=True.
    async def mutating_runner(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str:
        (worktree / "app.py").write_text("value = 999\n", encoding="utf-8")
        return 'MAISTRO_RESULT={"verdict": "MERGE-READY"}'

    verifier = IndependentVerifier(runner=_ScriptedVerificationRunner(mutating_runner))
    report = await verifier.verify_worktree(wt)
    assert report.verdict is VerificationVerdict.BLOCKED
    assert report.tampered is True
    assert report.tree_digest_before != report.tree_digest_after
    assert any("Tamper detected" in f for f in report.findings)

    # 2. File added during verification -> BLOCKED + tampered=True.
    async def adding_runner(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str:
        (worktree / "injected.py").write_text("x = 1\n", encoding="utf-8")
        return 'MAISTRO_RESULT={"verdict": "MERGE-READY"}'

    report_added = await IndependentVerifier(
        runner=_ScriptedVerificationRunner(adding_runner)
    ).verify_worktree(wt)
    assert report_added.verdict is VerificationVerdict.BLOCKED
    assert report_added.tampered is True

    # 3. Runner attempting mutating tool -> VerificationPermissionError -> BLOCKED.
    async def forbidden_tool_runner(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str:
        gate.authorize_tool("write_file")
        return 'MAISTRO_RESULT={"verdict": "MERGE-READY"}'

    report_perm = await IndependentVerifier(
        runner=_ScriptedVerificationRunner(forbidden_tool_runner)
    ).verify_worktree(wt)
    assert report_perm.verdict is VerificationVerdict.BLOCKED
    assert any("not permitted" in f for f in report_perm.findings)

    # 4. AC conflict downgrades MERGE-READY to BLOCKED.
    async def clean_runner(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str:
        return 'MAISTRO_RESULT={"verdict": "MERGE-READY"}'

    report_ac = await IndependentVerifier(
        runner=_ScriptedVerificationRunner(clean_runner)
    ).verify_worktree(
        wt,
        approved_source_refs=["SPEC-A@AC-1", "SPEC-B@AC-1"],
        declared_ac_ids=["AC-1", "AC-99"],
    )
    assert report_ac.verdict is VerificationVerdict.BLOCKED
    assert len(report_ac.ac_issues) == 2

    # 5. Secondary lanes escalate verdict and catch permission violations.
    async def refuter_failed(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        primary: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> SecondaryLaneResult:
        return SecondaryLaneResult(
            lane="refuter",
            status="failed",
            findings=("Counterexample found",),
        )

    async def fast_local_perm_err(
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        primary: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> SecondaryLaneResult:
        gate.record_effect("mutation")

    reg = SecondaryVerifyLaneRegistry(
        {
            "refuter": _ScriptedSecondaryLane("refuter", refuter_failed),
            "fast_local": _ScriptedSecondaryLane("fast_local", fast_local_perm_err),
        }
    )
    report_refuted = await IndependentVerifier(
        runner=_ScriptedVerificationRunner(clean_runner),
        lane_registry=reg,
    ).verify_worktree(wt, enabled_lanes=("refuter",))
    assert report_refuted.verdict is VerificationVerdict.NEEDS_DEEP_REVIEW
    assert "Counterexample found" in report_refuted.findings

    report_lane_perm = await IndependentVerifier(
        runner=_ScriptedVerificationRunner(clean_runner),
        lane_registry=reg,
    ).verify_worktree(wt, enabled_lanes=("fast_local",))
    assert report_lane_perm.verdict is VerificationVerdict.BLOCKED
    assert report_lane_perm.secondary_lanes[0].status == "failed"
    assert (
        SecondaryLaneResult.from_dict(report_lane_perm.secondary_lanes[0].to_dict()).status
        == "failed"
    )


# ── verdict_gate unit & DAG integration tests ────────────────────────────────


def test_verdict_gate_direct_extraction_branches() -> None:
    with pytest.raises(ValueError, match="max_iterations must be >= 0"):
        verdict_gate(max_iterations=-1)

    gate = verdict_gate(max_iterations=2)

    # VerificationReport pass + tampered override.
    clean_report = VerificationReport(
        verdict=VerificationVerdict.MERGE_READY,
        findings=(),
        acceptance=("AC-1",),
        derived_acs=("AC-1",),
        ac_issues=(),
        tree_digest_before="sha256:aaa",
        tree_digest_after="sha256:aaa",
        tampered=False,
    )
    ctx: dict[str, Any] = {"verification_report": clean_report}
    assert gate.predicate(StageResult("verify", "", ctx, iterations=0)) is True
    assert ctx["awaiting_human_review"] is False

    tampered_report = VerificationReport(
        verdict=VerificationVerdict.MERGE_READY,
        findings=(),
        acceptance=(),
        derived_acs=(),
        ac_issues=(),
        tree_digest_before="sha256:aaa",
        tree_digest_after="sha256:bbb",
        tampered=True,
    )
    ctx_tampered: dict[str, Any] = {"verification_report": tampered_report}
    assert gate.predicate(StageResult("verify", "", ctx_tampered, iterations=0)) is False
    assert ctx_tampered["awaiting_human_review"] is True
    assert ctx_tampered["verification_verdict"] == "BLOCKED"

    # Dict forms (tampered, valid, invalid, non-string).
    ctx_dict_tampered: dict[str, Any] = {
        "verification_report": {"verdict": "MERGE-READY", "tampered": True}
    }
    assert gate.predicate(StageResult("verify", "", ctx_dict_tampered, iterations=0)) is False
    assert ctx_dict_tampered["awaiting_human_review"] is True

    ctx_dict_bad: dict[str, Any] = {"verification_report": {"verdict": "UNKNOWN"}}
    assert gate.predicate(StageResult("verify", "", ctx_dict_bad, iterations=0)) is False
    assert ctx_dict_bad["awaiting_human_review"] is True

    ctx_dict_nonstr: dict[str, Any] = {"verification_report": {"verdict": 123}}
    assert gate.predicate(StageResult("verify", "", ctx_dict_nonstr, iterations=0)) is False
    assert ctx_dict_nonstr["awaiting_human_review"] is True

    # Enum + string forms in context + invalid type.
    assert (
        gate.predicate(
            StageResult("verify", "", {"verification_report": VerificationVerdict.MERGE_READY})
        )
        is True
    )
    assert gate.predicate(StageResult("verify", "", {"verification_report": "MERGE-READY"})) is True
    assert (
        gate.predicate(
            StageResult(
                "verify",
                "",
                {"verification_report": 'MAISTRO_RESULT={"verdict": "MERGE-READY"}'},
            )
        )
        is True
    )
    assert (
        gate.predicate(StageResult("verify", "", {"verification_report": "MAISTRO_RESULT={bad}"}))
        is False
    )
    assert gate.predicate(StageResult("verify", "", {"verification_report": "NOPE"})) is False
    assert gate.predicate(StageResult("verify", "", {"verification_report": 42})) is False

    # Output fallback + read-only mapping context.
    ro_ctx = MappingProxyType({})
    assert gate.predicate(StageResult("verify", "MERGE-READY", ro_ctx)) is True
    assert (
        gate.predicate(StageResult("verify", 'MAISTRO_RESULT={"verdict": "MERGE-READY"}', ro_ctx))
        is True
    )
    assert gate.predicate(StageResult("verify", "MAISTRO_RESULT={bad}", ro_ctx)) is False
    assert gate.predicate(StageResult("verify", "UNKNOWN", ro_ctx)) is False
    assert gate.predicate(StageResult("verify", "", ro_ctx)) is False


@pytest.mark.ac("SPEC-121626-52fd/AC-4")
@pytest.mark.contract("behavioral")
@pytest.mark.asyncio
async def test_verdict_gate_dag_repair_loop_and_exhaustion() -> None:
    # Loops back on NEEDS-REPAIR and succeeds on MERGE-READY.
    dispatcher_ok = _VerdictDagDispatcher(
        [
            'MAISTRO_RESULT={"verdict": "NEEDS-REPAIR", "findings": ["fix edge case"]}',
            'MAISTRO_RESULT={"verdict": "MERGE-READY", "acceptance": ["AC-4"]}',
        ]
    )
    res_ok = await run_builders_dag(
        _make_verdict_dag(max_iterations=3),
        dispatcher_ok,
        params={"title": "repairable"},
    )
    assert res_ok.ok is True
    assert dispatcher_ok.calls == ["implement", "verify", "implement", "verify"]
    assert res_ok.run.context.get("awaiting_human_review") is False

    # Exhausts max_iterations=2 on repeated NEEDS-REPAIR -> fails closed awaiting human review.
    dispatcher_exhaust = _VerdictDagDispatcher(
        ['MAISTRO_RESULT={"verdict": "NEEDS-REPAIR", "findings": ["still broken"]}']
    )
    res_exhaust = await run_builders_dag(
        _make_verdict_dag(max_iterations=2),
        dispatcher_exhaust,
        params={"title": "exhausted"},
    )
    assert res_exhaust.ok is False
    assert res_exhaust.failure is not None
    assert res_exhaust.failure.kind == "gate_exhausted"
    assert res_exhaust.run.context.get("awaiting_human_review") is True
    assert dispatcher_exhaust.calls.count("verify") == 3  # initial + 2 retries

    # BLOCKED fails closed immediately with 0 repair loops.
    dispatcher_blocked = _VerdictDagDispatcher(
        ['MAISTRO_RESULT={"verdict": "BLOCKED", "findings": ["tamper"]}']
    )
    res_blocked = await run_builders_dag(
        _make_verdict_dag(max_iterations=3),
        dispatcher_blocked,
        params={"title": "blocked"},
    )
    assert res_blocked.ok is False
    assert res_blocked.run.context.get("awaiting_human_review") is True
    assert dispatcher_blocked.calls == ["implement", "verify"]

    # NEEDS-DEEP-REVIEW fails closed immediately with 0 repair loops.
    dispatcher_deep = _VerdictDagDispatcher(
        [""],
        verify_context_writes=[{"verification_report": {"verdict": "NEEDS-DEEP-REVIEW"}}],
    )
    res_deep = await run_builders_dag(
        _make_verdict_dag(max_iterations=3),
        dispatcher_deep,
        params={"title": "deep-review"},
    )
    assert res_deep.ok is False
    assert res_deep.run.context.get("awaiting_human_review") is True
    assert dispatcher_deep.calls == ["implement", "verify"]

    # Missing/invalid verdict fails closed immediately (no silent pass).
    dispatcher_missing = _VerdictDagDispatcher(["plain prose with no verdict"])
    res_missing = await run_builders_dag(
        _make_verdict_dag(max_iterations=3),
        dispatcher_missing,
        params={"title": "missing"},
    )
    assert res_missing.ok is False
    assert res_missing.run.context.get("awaiting_human_review") is True
    assert dispatcher_missing.calls == ["implement", "verify"]


# ── Hypothesis property tests ────────────────────────────────────────────────


_safe_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n`"),
    max_size=40,
).filter(lambda s: "MAISTRO_RESULT" not in s)


@settings(max_examples=50)
@given(
    verdict=st.sampled_from(list(VerificationVerdict)),
    findings=st.lists(_safe_text, max_size=5),
    acceptance=st.lists(_safe_text, max_size=5),
    prefix=_safe_text,
    suffix=_safe_text,
)
def test_property_parse_verification_result_round_trips_valid_single_marker(
    verdict: VerificationVerdict,
    findings: list[str],
    acceptance: list[str],
    prefix: str,
    suffix: str,
) -> None:
    payload = {
        "verdict": verdict.value,
        "findings": findings,
        "acceptance": acceptance,
    }
    text = f"{prefix}\nMAISTRO_RESULT={json.dumps(payload)}\n{suffix}"
    parsed = parse_verification_result(text)
    assert parsed.verdict is verdict
    assert parsed.findings == tuple(item.strip() for item in findings if item.strip())
    assert parsed.acceptance == tuple(item.strip() for item in acceptance if item.strip())


@settings(max_examples=40)
@given(
    verdicts=st.lists(st.sampled_from(list(VerificationVerdict)), min_size=2, max_size=4),
)
def test_property_parse_verification_result_rejects_multiple_markers(
    verdicts: list[VerificationVerdict],
) -> None:
    text = "\n".join(f"MAISTRO_RESULT={json.dumps({'verdict': v.value})}" for v in verdicts)
    with pytest.raises(VerificationParseError, match="Expected exactly 1"):
        parse_verification_result(text)


_source_strategy = st.from_regex(r"[A-Za-z0-9_.-]{1,12}", fullmatch=True)
_ac_id_strategy = st.from_regex(r"AC-[0-9]{1,3}", fullmatch=True)


@settings(max_examples=50)
@given(
    pairs=st.lists(st.tuples(_source_strategy, _ac_id_strategy), max_size=10),
    declared=st.lists(_ac_id_strategy, max_size=10),
)
def test_property_derive_acceptance_criteria_invariants(
    pairs: list[tuple[str, str]],
    declared: list[str],
) -> None:
    refs = [f"{src}@{ac}" for src, ac in pairs]
    derived, issues = derive_acceptance_criteria(refs, declared)
    derived_reversed, _ = derive_acceptance_criteria(list(reversed(refs)), declared)

    # Order-independent canonical derived AC set.
    assert derived == derived_reversed
    expected_set = {ac for _, ac in pairs}
    assert set(derived) == expected_set

    # Every multi-owner AC is flagged.
    owners: dict[str, set[str]] = {}
    for src, ac in pairs:
        owners.setdefault(ac, set()).add(src)
    for ac, src_set in owners.items():
        has_conflict = any(f"Multi-owner AC conflict for {ac}:" in msg for msg in issues)
        assert has_conflict is (len(src_set) > 1)

    # Every unsourced declared AC is flagged.
    for ac in set(declared):
        has_unsourced = any(f"Unsourced declared AC: {ac}" == msg for msg in issues)
        assert has_unsourced is (ac not in expected_set)
