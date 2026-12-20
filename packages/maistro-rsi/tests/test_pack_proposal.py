"""Tests for #2830: pack-driven RSI proposals, telemetry refinery, governed tier promotion,
crash-safe mid-run recovery, chartered service principal, and unbroken audit trail."""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.capabilities.binding import ResolvedBinding
from maistro.capabilities.invocation import Invocation, InvocationStatus, InvocationUsage
from maistro.extensions.packs import SUPPORTED_PACK_MANIFEST_VERSION, PackManifestRejected
from maistro.governance.promotion import PromotionApproval, PromotionLedger
from maistro.projects.scope import ProjectMembership
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.eval import EvalSummary
from maistro.runs.model import RunEvalScore
from maistro.security.warden.detector import Warden
from maistro.tasks.lanes import Lane
from maistro_rsi.cli import build_parser
from maistro_rsi.cli import main as cli_main
from maistro_rsi.pack_proposal import (
    ACTIVATION_CONTRACT_VERSION,
    ACTIVATION_DECISION_TOKENS,
    DEFAULT_REQUIRED_BACKEND,
    RSI_REFINERY_GRANTS,
    RSI_REFINERY_PRINCIPAL_ID,
    ActivationContractError,
    AuditStage,
    FusionJudgeVerdict,
    PackProposal,
    PackProposalTransaction,
    PackTier,
    ProposalAuditTrail,
    ProposalEvalEvidence,
    ProposalJournalEntry,
    ProposalStage,
    RefineryThresholds,
    SandboxedTestEvidence,
    StaleTargetError,
    TierPromotionDecision,
    analyze_invocation_telemetry,
    eval_evidence_from_summary,
    produce_pack_proposal,
    promote_pack_proposal,
    propose_from_telemetry,
    recover_interrupted_proposals,
    resolve_rsi_refinery_charter,
    validate_activation_contract_file,
    validate_pack_proposal,
    verify_audit_chain,
)
from maistro_rsi.quarantine import diff_sha256

ROOT = Path(__file__).resolve().parents[3]
RSI_SRC = ROOT / "packages" / "maistro-rsi" / "src" / "maistro_rsi"


def _pack_bytes(
    *,
    pack_id: str = "acme.ops_pack",
    publisher: str = "acme",
    version: str = "1.0.0",
    persona_purpose: str = "operate safely",
) -> bytes:
    document: dict[str, Any] = {
        "manifest_version": SUPPORTED_PACK_MANIFEST_VERSION,
        "kind": "domain-pack",
        "pack_id": pack_id,
        "name": pack_id,
        "version": version,
        "publisher": publisher,
        "api_version": "1.0.0",
        "capabilities": ["run.read"],
        "assets": [
            {
                "asset_id": "worker-graph",
                "version": version,
                "kind": "graph",
                "graph": {
                    "name": "Ops loop",
                    "description": "plan -> execute",
                    "entry_node": "plan",
                    "nodes": [
                        {"node_id": "plan", "node_type": "pack.plan", "name": "Plan"},
                        {"node_id": "execute", "node_type": "pack.execute", "name": "Execute"},
                    ],
                    "edges": [["plan", "execute"]],
                },
            },
            {
                "asset_id": "operator",
                "version": version,
                "kind": "persona",
                "persona": {
                    "name": "Operator",
                    "purpose": persona_purpose,
                    "style_guidance": "concise",
                    "surfaces": ["ui"],
                    "defaults": {},
                    "behavior": {},
                },
            },
        ],
    }
    return json.dumps(document, sort_keys=True).encode("utf-8")


def _pretty_pack_bytes(**kwargs: Any) -> bytes:
    """Same manifest as :func:`_pack_bytes` but pretty-printed with newlines."""
    return (
        json.dumps(json.loads(_pack_bytes(**kwargs).decode("utf-8")), indent=2, sort_keys=True)
        + "\n"
    ).encode("utf-8")


def _sample_diff(target_file: str = "packs/acme.ops_pack.json") -> str:
    return (
        f"diff --git a/{target_file} b/{target_file}\n"
        f"--- a/{target_file}\n"
        f"+++ b/{target_file}\n"
        "@@ -1 +1 @@\n"
        "-operate safely\n"
        "+operate safely with strict tool validation\n"
    )


_NO_FINAL_NEWLINE_MARKER = "\\ No newline at end of file"


def _diff_between(base: bytes, cand: bytes, target_file: str = "packs/acme.ops_pack.json") -> str:
    """Build a single-file unified diff that truly transforms base into cand.

    Emits the shape ``git diff`` (the canonical producer) emits, including its
    ``\\ No newline at end of file`` markers: after the last ``-`` line when the
    base ends unterminated, and after the last line when the candidate does.
    """
    if base == cand:
        return ""
    base_text = base.decode("utf-8")
    cand_text = cand.decode("utf-8")
    body = list(
        difflib.unified_diff(
            base_text.splitlines(),
            cand_text.splitlines(),
            fromfile=f"a/{target_file}",
            tofile=f"b/{target_file}",
            lineterm="",
        )
    )
    if cand_text.endswith("\n") and not base_text.endswith("\n"):
        last_removed = max((i for i, line in enumerate(body) if line.startswith("-")), default=None)
        if last_removed is not None:
            body.insert(last_removed + 1, _NO_FINAL_NEWLINE_MARKER)
    elif not cand_text.endswith("\n"):
        body.append(_NO_FINAL_NEWLINE_MARKER)
    return f"diff --git a/{target_file} b/{target_file}\n" + "\n".join(body) + "\n"


def _write_contract_file(
    tmp_path: Path,
    *,
    expired: bool = False,
    overrides: dict[str, Any] | None = None,
) -> Path:
    now = datetime.now(UTC)
    activated_at = (now - timedelta(hours=2)).isoformat()
    expires_at = (
        (now - timedelta(minutes=5)).isoformat()
        if expired
        else (now + timedelta(hours=12)).isoformat()
    )
    payload: dict[str, Any] = {
        "version": ACTIVATION_CONTRACT_VERSION,
        "backend": DEFAULT_REQUIRED_BACKEND,
        **ACTIVATION_DECISION_TOKENS,
        "activated_by": "owner@stronghold",
        "activated_at": activated_at,
        "expires_at": expires_at,
    }
    if overrides:
        payload.update(overrides)
    path = tmp_path / "rsi-activation-contract.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _make_invocation(
    *,
    invocation_id: str,
    run_id: str = "run-1",
    node_run_id: str = "nr-1",
    attempt_id: str = "att-1",
    capability: str = "model.chat",
    effect_key: str = "eff-1",
    status: InvocationStatus = InvocationStatus.COMPLETED,
    cost_cents: float | None = 10.0,
    result: dict[str, Any] | None = None,
) -> Invocation:
    now = datetime.now(UTC)
    binding = ResolvedBinding(
        binding_id="bind-1",
        workspace_id="ws-1",
        project_id="proj-1",
        capability=capability,
        provider_name="litellm-gateway",
        provider_trust_tier="t1",
    )
    usage = (
        InvocationUsage(input_units=100, output_units=50, cost_cents=cost_cents)
        if cost_cents is not None
        else InvocationUsage(input_units=100, output_units=50, cost_cents=None)
    )
    return Invocation(
        invocation_id=invocation_id,
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        workspace_id="ws-1",
        project_id="proj-1",
        binding=binding,
        effect_key=effect_key,
        status=status,
        result=result,
        usage=usage,
        finished_at=now,
    )


def _human_approval(approver: str = "owner@stronghold") -> PromotionApproval:
    return PromotionApproval(
        approver=approver,
        reason="validated pack improvement after review",
        policy_id="rsi-pack-tier-promotion-v1",
        authority=approver,
    )


def _passing_tests() -> SandboxedTestEvidence:
    return SandboxedTestEvidence(
        command="pytest packages/maistro-rsi/tests -q",
        exit_code=0,
        output_sha256="a" * 64,
    )


class _StubFusionJudge:
    def __init__(self, *, passed: bool = True, override_digest: str | None = None) -> None:
        self._passed = passed
        self._override_digest = override_digest

    async def judge(self, proposal: Any, eval_evidence: ProposalEvalEvidence) -> FusionJudgeVerdict:
        return FusionJudgeVerdict(
            passed=self._passed,
            diff_sha256=self._override_digest or proposal.diff_sha256,
            judge_version="fusion-judge-v1",
            rationale="consensus pass" if self._passed else "consensus reject",
        )


# ---------------------------------------------------------------------------
# AC-1: No raw model HTTP in maistro-rsi & pack_proposal never imports builders
# ---------------------------------------------------------------------------


class TestNoRawModelHttpOrBuildersLoop:
    def test_no_raw_model_http_call_sites_in_maistro_rsi(self) -> None:
        """AC-1: every module in maistro-rsi uses the approved Provider seam."""
        import importlib.util
        import sys

        spec = importlib.util.spec_from_file_location(
            "_test_check_model_egress", ROOT / "scripts" / "check-model-egress.py"
        )
        assert spec is not None and spec.loader is not None
        gate = importlib.util.module_from_spec(spec)
        sys.modules["_test_check_model_egress"] = gate
        try:
            spec.loader.exec_module(gate)
        finally:
            sys.modules.pop("_test_check_model_egress", None)

        offenders: dict[str, list[int]] = {}
        for py_file in sorted(RSI_SRC.rglob("*.py")):
            sites = gate.find_egress_sites(
                py_file.read_text(encoding="utf-8"),
                path=py_file.relative_to(ROOT).as_posix(),
            )
            if sites:
                offenders[py_file.relative_to(ROOT).as_posix()] = [s.line for s in sites]
        assert offenders == {}

    def test_pack_proposal_module_never_imports_retired_builders_loop(self) -> None:
        """A proposal is produced by a pack-driven lane, never the retired builders loop."""
        tree = ast.parse((RSI_SRC / "pack_proposal.py").read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        assert not any("maistro_bootstrap.builders" in mod for mod in imported)

    def test_invalid_candidate_pack_manifest_is_rejected_at_creation(self) -> None:
        """Candidate pack bytes are validated through canonical inspect_pack_manifest."""
        with pytest.raises(PackManifestRejected):
            produce_pack_proposal(
                base_manifest_raw=_pack_bytes(version="1.0.0"),
                candidate_manifest_raw=b'{"not": "a valid pack"}',
                diff="diff --git a/packs/acme.ops_pack.json b/packs/acme.ops_pack.json\n@@ -1 +1 @@\n-x\n+y\n",
                lane=Lane.BACKGROUND,
                run_id="run-1",
                telemetry_id="tel-1",
            )

    def test_stale_or_unrelated_diff_is_rejected_at_creation(self) -> None:
        """The supplied diff must actually describe the candidate manifest (P1 review fix)."""
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="operate safely with validation")
        with pytest.raises(ValueError, match="diff does not describe the candidate manifest"):
            produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=cand,
                diff=_diff_between(base, _pack_bytes(version="1.1.0", persona_purpose="unrelated")),
                lane=Lane.BACKGROUND,
                run_id="run-1",
                telemetry_id="tel-1",
            )
        with pytest.raises(ValueError, match="diff is empty"):
            produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=cand,
                diff="",
                lane=Lane.BACKGROUND,
                run_id="run-1",
                telemetry_id="tel-1",
            )

    def test_matching_diff_is_accepted_and_identical_manifests_need_no_diff(self) -> None:
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="operate safely with validation")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-2",
            telemetry_id="tel-2",
        )
        assert proposal.touched_paths == ("packs/acme.ops_pack.json",)
        same = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=base,
            diff="",
            lane=Lane.BACKGROUND,
            run_id="run-3",
            telemetry_id="tel-3",
        )
        assert same.base_pack_digest == same.candidate_pack_digest

    def test_pretty_printed_manifest_diff_preserves_line_endings(self) -> None:
        """Newline-terminated pretty-printed manifests accept valid diffs (P1 review fix).

        Regression: ``diff.splitlines()`` stripped hunk endings while the base kept
        them (``keepends=True``), so every multi-line, newline-terminated manifest
        raised ``ValueError: diff context does not match base manifest``.
        """
        base = _pretty_pack_bytes(version="1.0.0")
        cand = _pretty_pack_bytes(version="1.1.0")
        assert b"\n" in base  # multi-line, newline-terminated fixture
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-eol",
            telemetry_id="tel-eol",
        )
        # The diff was applied to the base and reproduced the exact candidate bytes.
        assert proposal.candidate_pack_digest == hashlib.sha256(cand).hexdigest()

    @pytest.mark.parametrize(
        ("base", "cand", "diff"),
        [
            pytest.param(
                "line1\nline2\nline3",
                "line1\nline2 changed\nline3",
                "@@ -1,3 +1,3 @@\n line1\n-line2\n+line2 changed\n line3\n"
                "\\ No newline at end of file\n",
                id="git-marker-both-lack-final-newline",
            ),
            pytest.param(
                "line1\nline2\n",
                "line1\nline2",
                "@@ -1,2 +1,2 @@\n line1\n-line2\n+line2\n\\ No newline at end of file\n",
                id="git-candidate-loses-final-newline",
            ),
            pytest.param(
                "line1\nline2",
                "line1\nline2\nline3\n",
                "@@ -1,2 +1,3 @@\n line1\n-line2\n\\ No newline at end of file\n+line2\n+line3\n",
                id="git-candidate-gains-final-newline",
            ),
            pytest.param(
                "a\r\nb\r\n",
                "a\r\nB\r\n",
                "@@ -1,2 +1,2 @@\n a\r\n-b\r\n+B\r\n",
                id="crlf-manifest",
            ),
            pytest.param(
                "a\nb\nc\nd\ne\nf\n",
                "A\nb\nc\nd\nE\nf\n",
                "@@ -1,3 +1,3 @@\n-a\n+A\n b\n c\n@@ -4,3 +4,3 @@\n d\n-e\n+E\n f\n",
                id="multi-hunk",
            ),
            pytest.param(
                "",
                '{\n  "version": "1.0.0"\n}\n',
                '@@ -0,0 +1,3 @@\n+{\n+  "version": "1.0.0"\n+}\n',
                id="git-insertion-before-first-line",
            ),
            pytest.param(
                "a\nb\n",
                "# header\na\nb\n",
                "@@ -0,0 +1,1 @@\n+# header\n",
                id="git-prepend-line",
            ),
        ],
    )
    def test_apply_unified_diff_round_trips_line_endings(
        self, base: str, cand: str, diff: str
    ) -> None:
        from maistro_rsi.pack_proposal import _apply_unified_diff

        assert _apply_unified_diff(base, diff) == cand

    @pytest.mark.parametrize(
        ("base", "cand"),
        [
            pytest.param("line1\nline2", "line1\nline2 changed", id="lineterm-empty-both-no-eol"),
            pytest.param("line1\nline2\n", "line1\nline2 changed\n", id="lineterm-empty-eol"),
            pytest.param("a\r\nb\r\n", "a\r\nB\r\n", id="lineterm-empty-crlf"),
        ],
    )
    def test_bare_final_diff_line_inherits_base_ending(self, base: str, cand: str) -> None:
        """``lineterm=""`` output joined with newlines cannot express the ending; inherit the base's."""
        from maistro_rsi.pack_proposal import _apply_unified_diff

        diff = "\n".join(difflib.unified_diff(base.splitlines(), cand.splitlines(), lineterm=""))
        assert not diff.endswith("\n")
        assert _apply_unified_diff(base, diff) == cand


class TestPromotionContractAndEvalRefusals:
    @pytest.mark.asyncio
    async def test_refuses_without_activation_contract_file(self) -> None:
        """AC-2 refusal 1: missing/unset contract file refuses even with passing matching eval."""
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="operate safely with validation")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-10",
            telemetry_id="tel-10",
        )
        eval_ev = ProposalEvalEvidence(
            eval_id="eval-10",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("run-eval-10",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal, eval_evidence=eval_ev, tests=_passing_tests(), warden=Warden()
        )
        assert validation.passed is True

        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=None,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        assert decision.promoted is False
        assert "activation_contract_refused" in decision.reason
        assert decision.promotion_record is None

    @pytest.mark.asyncio
    async def test_refuses_with_expired_or_invalid_contract_file(self, tmp_path: Path) -> None:
        """AC-2 refusal 1b: expired or wrong-token contract files refuse fail-closed."""
        expired_file = _write_contract_file(tmp_path, expired=True)
        with pytest.raises(ActivationContractError, match="expired"):
            validate_activation_contract_file(expired_file)

        wrong_token_file = _write_contract_file(tmp_path, overrides={"backend": "host"})
        with pytest.raises(ActivationContractError, match="backend"):
            validate_activation_contract_file(wrong_token_file)

    @pytest.mark.asyncio
    async def test_refuses_without_matching_eval(self, tmp_path: Path) -> None:
        """AC-2 refusal 2: absent, failed, or mismatched eval refuses even with valid contract."""
        contract_file = _write_contract_file(tmp_path)
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="improved")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-11",
            telemetry_id="tel-11",
        )

        # 2a: Missing eval altogether
        missing = promote_pack_proposal(
            proposal,
            validation=None,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        assert missing.promoted is False
        assert "eval_refused" in missing.reason

        # 2b: Eval bound to a DIFFERENT diff (stale/candidate-mismatched)
        stale_eval = ProposalEvalEvidence(
            eval_id="eval-stale",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=diff_sha256("diff --git a/other.py b/other.py\n+stale\n"),
            evaluation_run_ids=("run-eval-stale",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        stale_validation = await validate_pack_proposal(
            proposal, eval_evidence=stale_eval, tests=_passing_tests(), warden=Warden()
        )
        assert stale_validation.passed is False
        assert "eval_diff_digest_mismatch" in stale_validation.reasons

        refused_stale = promote_pack_proposal(
            proposal,
            validation=stale_validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        assert refused_stale.promoted is False
        assert "eval_refused" in refused_stale.reason

    @pytest.mark.asyncio
    async def test_refuses_self_approval_and_fusion_judge_rejection(self, tmp_path: Path) -> None:
        """Self-approval and rejected fusion judge both refuse promotion."""
        contract_file = _write_contract_file(tmp_path)
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="improved")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-12",
            telemetry_id="tel-12",
            author=RSI_REFINERY_PRINCIPAL_ID,
        )
        eval_ev = ProposalEvalEvidence(
            eval_id="eval-12",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("run-eval-12",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )

        # Optional fusion judge rejecting blocks validation
        rejected_val = await validate_pack_proposal(
            proposal,
            eval_evidence=eval_ev,
            tests=_passing_tests(),
            warden=Warden(),
            fusion_judge=_StubFusionJudge(passed=False),
        )
        assert rejected_val.passed is False
        assert "fusion_judge_refused" in rejected_val.reasons

        # Passing validation, but authoring principal tries to self-approve -> refused by M4 gate
        passing_val = await validate_pack_proposal(
            proposal,
            eval_evidence=eval_ev,
            tests=_passing_tests(),
            warden=Warden(),
            fusion_judge=_StubFusionJudge(passed=True),
        )
        assert passing_val.passed is True
        self_approval = PromotionApproval(
            approver=RSI_REFINERY_PRINCIPAL_ID,
            reason="attempting self-approval",
            policy_id="rsi-pack-tier-promotion-v1",
            authority=RSI_REFINERY_PRINCIPAL_ID,
        )
        refused = promote_pack_proposal(
            proposal,
            validation=passing_val,
            contract_file=contract_file,
            approval=self_approval,
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.STAGED,
        )
        assert refused.promoted is False
        assert "promotion_contract_refused" in refused.reason

    @pytest.mark.asyncio
    async def test_promotes_when_contract_matching_eval_and_approval_all_pass(
        self, tmp_path: Path
    ) -> None:
        """Happy path: contract + canonical EvalSummary + tests + Warden + fusion judge + human approval."""
        contract_file = _write_contract_file(tmp_path)
        ledger = PromotionLedger()
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="improved")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-13",
            telemetry_id="tel-13",
        )
        assert proposal.tier is PackTier.CANDIDATE

        score = RunEvalScore(
            run_id="run-eval-13",
            node_run_id="nr-eval-13",
            attempt_id="att-eval-13",
            goal_id="goal-13",
            goal_revision=1,
            rubric_id="rubric-ops",
            rubric_revision=1,
            dimension_id="reliability",
            method="deterministic",
            raw_score=0.98,
            passed=True,
        )
        summary = EvalSummary(
            run_id="run-eval-13",
            rubric_id="rubric-ops",
            rubric_revision=1,
            dimension_ids=("reliability",),
            records=(score,),
            latest_by_dimension={"reliability": score},
            missing_dimensions=(),
            failed_dimensions=(),
        )
        eval_ev = eval_evidence_from_summary(summary, proposal=proposal, evaluator_version="v1")
        validation = await validate_pack_proposal(
            proposal,
            eval_evidence=eval_ev,
            tests=_passing_tests(),
            warden=Warden(),
            fusion_judge=_StubFusionJudge(passed=True),
        )
        assert validation.passed is True

        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.STAGED,
            ledger=ledger,
        )
        assert decision.promoted is True
        assert decision.target_tier is PackTier.STAGED
        assert decision.promotion_record is not None
        assert decision.contract is not None
        assert decision.contract.activated_by == "owner@stronghold"
        assert len(ledger.records()) == 1

    def test_activation_contract_tokens_match_conductor_rsi_activation(self) -> None:
        """Schema parity with services/rsi_activation.py (PR #2804)."""
        import importlib.util

        conductor_backend = ROOT / "packages" / "hive-conductor" / "backend"
        spec = importlib.util.spec_from_file_location(
            "_conductor_rsi_activation_check",
            conductor_backend / "services" / "rsi_activation.py",
        )
        assert spec is not None and spec.loader is not None
        tree = ast.parse(
            (conductor_backend / "services" / "rsi_activation.py").read_text(encoding="utf-8")
        )
        constants: dict[str, Any] = {}
        for node in tree.body:
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and isinstance(node.value, ast.Constant)
            ):
                constants[node.target.id] = node.value.value
        assert constants["CONTRACT_VERSION"] == ACTIVATION_CONTRACT_VERSION
        assert constants["TOPOLOGY_TOKEN"] == ACTIVATION_DECISION_TOKENS["topology"]
        assert constants["CANCELLATION_TOKEN"] == ACTIVATION_DECISION_TOKENS["cancellation"]
        assert constants["RESTART_TOKEN"] == ACTIVATION_DECISION_TOKENS["restart"]
        assert constants["REPORT_TRUST_TOKEN"] == ACTIVATION_DECISION_TOKENS["report_trust"]


# ---------------------------------------------------------------------------
# AC-3: A proposal killed mid-run recovers without partial application
# ---------------------------------------------------------------------------


class TestMidRunCrashRecovery:
    @pytest.mark.asyncio
    async def test_killed_during_staging_leaves_target_untouched_and_recovers_cleanly(
        self, tmp_path: Path
    ) -> None:
        """AC-3: killing mid-run during staging leaves pre-existing pack untouched."""
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir()
        audit_path = tmp_path / "audit.jsonl"
        trail = ProposalAuditTrail(audit_path)

        base = _pack_bytes(version="1.0.0", persona_purpose="baseline")
        cand = _pack_bytes(version="1.1.0", persona_purpose="candidate")
        live_pack = target_dir / "acme.ops_pack.pack.json"
        live_pack.write_bytes(base)

        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-crash-1",
            telemetry_id="tel-crash-1",
            audit_trail=trail,
        )
        eval_ev = ProposalEvalEvidence(
            eval_id="eval-crash-1",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("run-eval-crash-1",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal,
            eval_evidence=eval_ev,
            tests=_passing_tests(),
            warden=Warden(),
            audit_trail=trail,
        )
        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
            audit_trail=trail,
        )
        assert decision.promoted is True

        def _simulate_kill(stage_dir: Path) -> None:
            # Leave a stray temp file inside target_dir too, simulating a mid-write crash.
            (target_dir / ".acme.ops_pack.pack.json.stray.tmp").write_bytes(b"partial")
            raise KeyboardInterrupt("SIGKILL simulated mid-run")

        tx = PackProposalTransaction(state_dir, target_dir)
        with pytest.raises(KeyboardInterrupt):
            tx.apply(proposal, decision, on_stage_complete=_simulate_kill)

        # Target was never partially mutated.
        assert live_pack.read_bytes() == base
        assert (state_dir / "staging" / proposal.proposal_id).exists()

        # Recover cleanly via production recovery routine.
        report = recover_interrupted_proposals(state_dir, target_dir, audit_trail=trail)
        assert report.recovered_proposal_ids == (proposal.proposal_id,)
        assert report.cleaned_staging_dirs == (proposal.proposal_id,)
        assert live_pack.read_bytes() == base
        assert not (state_dir / "staging" / proposal.proposal_id).exists()
        assert list(target_dir.glob(".*.tmp")) == []

        # Recovery is idempotent.
        second = recover_interrupted_proposals(state_dir, target_dir, audit_trail=trail)
        assert second.recovered_proposal_ids == ()
        assert second.cleaned_staging_dirs == ()

    def test_recovers_corrupted_target_and_new_target_partial_writes(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """AC-3: recovery restores pre-apply bytes for modified targets and removes stray new targets."""
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        (state_dir / "journal").mkdir(parents=True)
        (state_dir / "backups").mkdir(parents=True)
        (state_dir / "staging" / "prop-existing").mkdir(parents=True)
        target_dir.mkdir(parents=True)

        # Case A: existing target corrupted mid-commit -> backup restores exact baseline bytes.
        baseline = _pack_bytes(version="1.0.0")
        live = target_dir / "acme.ops_pack.pack.json"
        live.write_bytes(b"CORRUPTED_PARTIAL")
        (state_dir / "backups" / "prop-existing.bak").write_bytes(baseline)
        import hashlib

        entry_a = ProposalJournalEntry(
            proposal_id="prop-existing",
            pack_id="acme.ops_pack",
            target_filename="acme.ops_pack.pack.json",
            stage=ProposalStage.COMMITTING,
            pre_apply_exists=True,
            pre_apply_sha256=hashlib.sha256(baseline).hexdigest(),
            candidate_sha256="f" * 64,
            updated_at="2026-12-12T00:00:00+00:00",
        )
        (state_dir / "journal" / "prop-existing.json").write_text(
            json.dumps(entry_a.to_dict()), encoding="utf-8"
        )

        # Case B: brand-new target partially written -> removed completely.
        stray_new = target_dir / "acme.new_pack.pack.json"
        stray_new.write_bytes(b"PARTIAL_NEW")
        entry_b = ProposalJournalEntry(
            proposal_id="prop-new",
            pack_id="acme.new_pack",
            target_filename="acme.new_pack.pack.json",
            stage=ProposalStage.COMMITTING,
            pre_apply_exists=False,
            pre_apply_sha256=None,
            candidate_sha256="e" * 64,
            updated_at="2026-12-12T00:00:00+00:00",
        )
        (state_dir / "journal" / "prop-new.json").write_text(
            json.dumps(entry_b.to_dict()), encoding="utf-8"
        )

        exit_code = cli_main(
            [
                "recover-proposals",
                "--state-dir",
                str(state_dir),
                "--target-dir",
                str(target_dir),
                "--audit-log",
                str(tmp_path / "cli-audit.jsonl"),
                "--json",
            ]
        )
        assert exit_code == 0
        payload = json.loads(capsys.readouterr().out)
        assert set(payload["recovered_proposal_ids"]) == {"prop-existing", "prop-new"}
        assert live.read_bytes() == baseline
        assert not stray_new.exists()
        assert (tmp_path / "cli-audit.jsonl").exists()
        # Also verify the non-audit-log CLI path (idempotent second run).
        assert (
            cli_main(
                [
                    "recover-proposals",
                    "--state-dir",
                    str(state_dir),
                    "--target-dir",
                    str(target_dir),
                    "--json",
                ]
            )
            == 0
        )

    def test_recover_proposals_human_output_reports_recovery_fields(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Default (non-``--json``) ``recover-proposals`` output renders its own shape.

        Regression: reusing the RSI-cycle ``_print_summary`` crashed the
        human-readable path with ``KeyError: 'run_id'`` because a recovery
        report carries proposal ids/targets, not cycle fields.
        """
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir()

        assert (
            cli_main(
                [
                    "recover-proposals",
                    "--state-dir",
                    str(state_dir),
                    "--target-dir",
                    str(target_dir),
                ]
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "recovered_proposal_ids:" in out
        assert "cleaned_staging_dirs:" in out
        assert "restored_targets:" in out
        assert "run_id" not in out

    def test_cli_unhandled_command_reaches_parser_error(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """main() fails closed on a parsed command its dispatcher does not handle.

        argparse ``choices`` reject unknown names at parse time, so the dispatcher's
        ``parser.error`` fallback (defense in depth against an unhandled command
        choice) is exercised with a hand-crafted parsed namespace.
        """
        parser = build_parser()
        monkeypatch.setattr("maistro_rsi.cli.build_parser", lambda: parser)
        monkeypatch.setattr(
            parser, "parse_args", lambda argv=None: SimpleNamespace(command="bogus-but-parsed")
        )
        with pytest.raises(SystemExit) as excinfo:
            cli_main([])
        assert excinfo.value.code == 2
        assert "unknown command" in capsys.readouterr().err

    def test_unpromoted_proposal_cannot_be_applied(self, tmp_path: Path) -> None:
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="improved")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-unpromoted",
            telemetry_id="tel-unpromoted",
        )
        refused = promote_pack_proposal(
            proposal,
            validation=None,
            contract_file=None,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
        )
        tx = PackProposalTransaction(tmp_path / "state", tmp_path / "packs")
        with pytest.raises(PermissionError):
            tx.apply(proposal, refused)

    @pytest.mark.asyncio
    async def test_promoted_proposal_applies_atomically_and_cleans_staging(
        self, tmp_path: Path
    ) -> None:
        """Full atomic apply commits candidate bytes, marks journal APPLIED, cleans staging."""
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        base = _pack_bytes(version="1.0.0", persona_purpose="old")
        cand = _pack_bytes(version="1.1.0", persona_purpose="new")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-apply-ok",
            telemetry_id="tel-apply-ok",
        )
        eval_ev = ProposalEvalEvidence(
            eval_id="eval-apply-ok",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("run-eval-ok",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal, eval_evidence=eval_ev, tests=_passing_tests(), warden=Warden()
        )
        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        tx = PackProposalTransaction(state_dir, target_dir)
        applied_path = tx.apply(proposal, decision)
        assert applied_path.read_bytes() == cand
        assert not (state_dir / "staging" / proposal.proposal_id).exists()
        journal = json.loads(
            (state_dir / "journal" / f"{proposal.proposal_id}.json").read_text(encoding="utf-8")
        )
        assert journal["stage"] == ProposalStage.APPLIED.value
        report = recover_interrupted_proposals(state_dir, target_dir)
        assert report.recovered_proposal_ids == ()
        assert applied_path.read_bytes() == cand


class TestRecoveryDoesNotClobberNewerCommits:
    """Codex P1 (pack_proposal.py:1615): recovery of an interrupted proposal must
    not replace a later transaction's committed bytes (nor an operator's) with
    its own stale backup, and its journal/audit record must tell the truth."""

    @staticmethod
    async def _promoted(
        proposal: PackProposal, contract_file: Path, eval_id: str
    ) -> TierPromotionDecision:
        eval_ev = ProposalEvalEvidence(
            eval_id=eval_id,
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=(f"run-{eval_id}",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal, eval_evidence=eval_ev, tests=_passing_tests(), warden=Warden()
        )
        return promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )

    @staticmethod
    def _write_journal(state_dir: Path, entry: ProposalJournalEntry) -> None:
        (state_dir / "journal").mkdir(parents=True, exist_ok=True)
        (state_dir / "backups").mkdir(parents=True, exist_ok=True)
        (state_dir / "journal" / f"{entry.proposal_id}.json").write_text(
            json.dumps(entry.to_dict()), encoding="utf-8"
        )

    @staticmethod
    def _journal_stage(state_dir: Path, proposal_id: str) -> str:
        return str(
            json.loads((state_dir / "journal" / f"{proposal_id}.json").read_text(encoding="utf-8"))[
                "stage"
            ]
        )

    @pytest.mark.asyncio
    async def test_recovering_interrupted_a_leaves_later_applied_b_intact(
        self, tmp_path: Path
    ) -> None:
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir()
        audit_path = tmp_path / "audit.jsonl"
        trail = ProposalAuditTrail(audit_path)
        base = _pack_bytes(version="1.0.0", persona_purpose="baseline")
        live = target_dir / "acme.ops_pack.pack.json"
        live.write_bytes(base)

        def _proposal(purpose: str, run_id: str) -> tuple[PackProposal, bytes]:
            cand = _pack_bytes(version="1.1.0", persona_purpose=purpose)
            return (
                produce_pack_proposal(
                    base_manifest_raw=base,
                    candidate_manifest_raw=cand,
                    diff=_diff_between(base, cand),
                    lane=Lane.BACKGROUND,
                    run_id=run_id,
                    telemetry_id=f"tel-{run_id}",
                ),
                cand,
            )

        proposal_a, _ = _proposal("candidate-a", "run-a")
        proposal_b, cand_b = _proposal("candidate-b", "run-b")
        decision_a = await self._promoted(proposal_a, contract_file, "eval-a")
        decision_b = await self._promoted(proposal_b, contract_file, "eval-b")

        def _kill(stage_dir: Path) -> None:
            raise KeyboardInterrupt("SIGKILL simulated mid-run")

        # A is killed during staging: journal + backup + staging remain, target = base.
        with pytest.raises(KeyboardInterrupt):
            PackProposalTransaction(state_dir, target_dir).apply(
                proposal_a, decision_a, on_stage_complete=_kill
            )
        assert live.read_bytes() == base
        # B then applies successfully against the same base.
        PackProposalTransaction(state_dir, target_dir).apply(proposal_b, decision_b)
        assert live.read_bytes() == cand_b

        report = recover_interrupted_proposals(state_dir, target_dir, audit_trail=trail)
        assert live.read_bytes() == cand_b  # B's committed bytes survive A's recovery
        assert report.skipped_foreign_targets == ("acme.ops_pack.pack.json",)
        assert report.recovered_proposal_ids == ()
        assert report.restored_targets == ()
        # A stays interrupted (journal, backup, staging intact) so the next pass retries.
        assert (
            self._journal_stage(state_dir, proposal_a.proposal_id) == ProposalStage.APPLYING.value
        )
        assert (state_dir / "backups" / f"{proposal_a.proposal_id}.bak").exists()
        assert (state_dir / "staging" / proposal_a.proposal_id).exists()
        outcomes = [
            json.loads(line)["payload"]["outcome"]
            for line in audit_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert "recovery_skipped" in outcomes
        assert "rolled_back" not in outcomes

        # Once the live target no longer belongs to B, the next pass recovers A cleanly.
        live.write_bytes(base)
        second = recover_interrupted_proposals(state_dir, target_dir, audit_trail=trail)
        assert second.recovered_proposal_ids == (proposal_a.proposal_id,)
        assert second.skipped_foreign_targets == ()
        assert live.read_bytes() == base
        assert self._journal_stage(state_dir, proposal_a.proposal_id) == (
            ProposalStage.RECOVERED_ROLLED_BACK.value
        )
        assert recover_interrupted_proposals(state_dir, target_dir).recovered_proposal_ids == ()

    def test_commit_that_landed_before_kill_is_rolled_back_truthfully(self, tmp_path: Path) -> None:
        """Kill after the atomic target write but before the APPLIED journal write."""
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir()
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0")
        live = target_dir / "acme.ops_pack.pack.json"
        live.write_bytes(cand)  # the commit landed
        (state_dir / "backups").mkdir(parents=True)
        (state_dir / "backups" / "prop-a.bak").write_bytes(base)
        self._write_journal(
            state_dir,
            ProposalJournalEntry(
                proposal_id="prop-a",
                pack_id="acme.ops_pack",
                target_filename="acme.ops_pack.pack.json",
                stage=ProposalStage.COMMITTING,
                pre_apply_exists=True,
                pre_apply_sha256=hashlib.sha256(base).hexdigest(),
                candidate_sha256=hashlib.sha256(cand).hexdigest(),
                updated_at="2026-12-20T00:00:00+00:00",
            ),
        )

        report = recover_interrupted_proposals(state_dir, target_dir)
        assert report.restored_targets == ("acme.ops_pack.pack.json",)
        assert report.skipped_foreign_targets == ()
        assert live.read_bytes() == base  # journal says rolled back; target agrees
        assert self._journal_stage(state_dir, "prop-a") == ProposalStage.RECOVERED_ROLLED_BACK.value

    def test_chained_interruptions_roll_back_newest_first(self, tmp_path: Path) -> None:
        """A's commit landed, B applied on top of it and also died mid-commit: undo B, then A."""
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir()
        base = _pack_bytes(version="1.0.0")
        cand_a = _pack_bytes(version="1.1.0", persona_purpose="a")
        cand_b = _pack_bytes(version="1.1.0", persona_purpose="b")
        live = target_dir / "acme.ops_pack.pack.json"
        live.write_bytes(cand_b)
        (state_dir / "backups").mkdir(parents=True)
        (state_dir / "backups" / "prop-a.bak").write_bytes(base)
        (state_dir / "backups" / "prop-b.bak").write_bytes(cand_a)
        self._write_journal(
            state_dir,
            ProposalJournalEntry(
                proposal_id="prop-a",
                pack_id="acme.ops_pack",
                target_filename="acme.ops_pack.pack.json",
                stage=ProposalStage.COMMITTING,
                pre_apply_exists=True,
                pre_apply_sha256=hashlib.sha256(base).hexdigest(),
                candidate_sha256=hashlib.sha256(cand_a).hexdigest(),
                updated_at="2026-12-20T00:00:00+00:00",
            ),
        )
        self._write_journal(
            state_dir,
            ProposalJournalEntry(
                proposal_id="prop-b",
                pack_id="acme.ops_pack",
                target_filename="acme.ops_pack.pack.json",
                stage=ProposalStage.COMMITTING,
                pre_apply_exists=True,
                pre_apply_sha256=hashlib.sha256(cand_a).hexdigest(),
                candidate_sha256=hashlib.sha256(cand_b).hexdigest(),
                updated_at="2026-12-20T00:01:00+00:00",
            ),
        )

        report = recover_interrupted_proposals(state_dir, target_dir)
        assert report.skipped_foreign_targets == ()
        assert report.recovered_proposal_ids == ("prop-b", "prop-a")
        assert report.restored_targets == ("acme.ops_pack.pack.json",) * 2
        assert live.read_bytes() == base  # the true pre-apply state of the whole chain

    def test_new_pack_first_install_is_not_deleted_under_another_owner(
        self, tmp_path: Path
    ) -> None:
        """An interrupted first install must not delete a target another transaction committed."""
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir()
        committed = _pack_bytes(pack_id="acme.new_pack", version="1.0.0")
        live = target_dir / "acme.new_pack.pack.json"
        live.write_bytes(committed)
        self._write_journal(
            state_dir,
            ProposalJournalEntry(
                proposal_id="prop-new-interrupted",
                pack_id="acme.new_pack",
                target_filename="acme.new_pack.pack.json",
                stage=ProposalStage.COMMITTING,
                pre_apply_exists=False,
                pre_apply_sha256=None,
                candidate_sha256="e" * 64,
                updated_at="2026-12-20T00:00:00+00:00",
            ),
        )
        self._write_journal(
            state_dir,
            ProposalJournalEntry(
                proposal_id="prop-new-owner",
                pack_id="acme.new_pack",
                target_filename="acme.new_pack.pack.json",
                stage=ProposalStage.APPLIED,
                pre_apply_exists=False,
                pre_apply_sha256=None,
                candidate_sha256=hashlib.sha256(committed).hexdigest(),
                updated_at="2026-12-20T00:02:00+00:00",
            ),
        )

        report = recover_interrupted_proposals(state_dir, target_dir)
        assert report.skipped_foreign_targets == ("acme.new_pack.pack.json",)
        assert report.recovered_proposal_ids == ()
        assert live.read_bytes() == committed


# ---------------------------------------------------------------------------
# AC-4: End-to-end audit trail from telemetry -> proposal -> eval -> decision
# ---------------------------------------------------------------------------


class TestTelemetryRefineryAndAuditTrail:
    @pytest.mark.asyncio
    async def test_full_audit_chain_from_telemetry_to_decision(self, tmp_path: Path) -> None:
        """AC-4: telemetry -> proposal -> eval -> decision persists to JSONL and verifies."""
        audit_path = tmp_path / "rsi-audit.jsonl"
        trail = ProposalAuditTrail(audit_path)
        contract_file = _write_contract_file(tmp_path)

        invocations = [
            _make_invocation(
                invocation_id="inv-1",
                run_id="run-a",
                effect_key="step-1",
                capability="tool.search",
                status=InvocationStatus.FAILED,
                cost_cents=30.0,
                result={"tool_call_valid": False},
            ),
            # Retry of the exact same logical effect_identity
            _make_invocation(
                invocation_id="inv-2",
                run_id="run-a",
                attempt_id="att-2",
                effect_key="step-1",
                capability="tool.search",
                status=InvocationStatus.COMPLETED,
                cost_cents=30.0,
                result={"tool_call_valid": True},
            ),
            _make_invocation(
                invocation_id="inv-3",
                run_id="run-b",
                effect_key="step-2",
                capability="model.chat",
                status=InvocationStatus.COMPLETED,
                cost_cents=20.0,
            ),
        ]

        snapshot = analyze_invocation_telemetry(invocations)
        assert snapshot.total_invocations == 3
        assert snapshot.error_rate == pytest.approx(1 / 3)
        assert snapshot.retry_rate == pytest.approx(0.5)
        assert snapshot.tool_call_validity_rate == pytest.approx(0.5)
        assert snapshot.cost_per_decision_usd == pytest.approx(0.40)

        signals = propose_from_telemetry(snapshot, thresholds=RefineryThresholds())
        assert {s.metric for s in signals} == {
            "error_rate",
            "retry_rate",
            "tool_call_validity_rate",
            "cost_per_decision_usd",
        }
        trail.record_telemetry(snapshot, signals)

        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="strict tool schema validation")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-propose-1",
            telemetry_id=snapshot.telemetry_id,
            audit_trail=trail,
        )
        eval_ev = ProposalEvalEvidence(
            eval_id="eval-chain-1",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("run-eval-chain-1",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal,
            eval_evidence=eval_ev,
            tests=_passing_tests(),
            warden=Warden(),
            audit_trail=trail,
        )
        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.STAGED,
            audit_trail=trail,
        )
        assert decision.promoted is True

        # Reload from durable JSONL on disk and verify the complete 4-stage chain.
        reloaded = ProposalAuditTrail(audit_path)
        assert [e.stage for e in reloaded.entries] == [
            AuditStage.TELEMETRY,
            AuditStage.PROPOSAL,
            AuditStage.EVAL,
            AuditStage.DECISION,
        ]
        ok, msg = verify_audit_chain(reloaded.entries, proposal.proposal_id)
        assert ok is True, msg

        # Removing telemetry breaks the chain verification.
        broken_ok, broken_msg = verify_audit_chain(reloaded.entries[1:], proposal.proposal_id)
        assert broken_ok is False
        assert "telemetry" in broken_msg

    def test_empty_or_unmeasured_telemetry_stays_none_not_zero(self) -> None:
        """ADR-083026-a91e: absent metrics are None, never fabricated 0.0."""
        empty = analyze_invocation_telemetry(())
        assert empty.error_rate is None
        assert empty.retry_rate is None
        assert empty.tool_call_validity_rate is None
        assert empty.cost_per_decision_usd is None
        assert propose_from_telemetry(empty) == ()

        unmeasured = analyze_invocation_telemetry(
            [_make_invocation(invocation_id="inv-u1", cost_cents=None)]
        )
        assert unmeasured.cost_per_decision_usd is None
        assert unmeasured.tool_call_validity_rate is None

    def test_partial_cost_coverage_reports_unknown_not_diluted_average(self) -> None:
        """A run lacking cost telemetry makes coverage incomplete: None, not a diluted average."""
        partial = analyze_invocation_telemetry(
            [
                _make_invocation(invocation_id="inv-p1", run_id="run-a", cost_cents=50.0),
                _make_invocation(invocation_id="inv-p2", run_id="run-b", cost_cents=None),
            ]
        )
        # The pre-#2830-rework behavior divided $0.50 by 2 decisions (a diluted
        # $0.25 average that counts an unmeasured run as free); coverage is
        # incomplete, so the metric must be unknown rather than fabricated.
        assert partial.cost_per_decision_usd is None

        fully_measured = analyze_invocation_telemetry(
            [
                _make_invocation(invocation_id="inv-f1", run_id="run-a", cost_cents=50.0),
                _make_invocation(invocation_id="inv-f2", run_id="run-b", cost_cents=50.0),
            ]
        )
        assert fully_measured.cost_per_decision_usd == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# Chartered unattended principal (Evolution pattern, ADR-113026-8c41)
# ---------------------------------------------------------------------------


class TestCharteredUnattendedPrincipal:
    @pytest.mark.asyncio
    async def test_charter_enforces_enumerated_grants_and_deny_wins(self) -> None:
        store = InMemoryProjectScopeStore()
        root = await store.create_root("ws-rsi")

        # Absent charter refuses fail-closed.
        absent = await resolve_rsi_refinery_charter(store, project_id=root.project_id)
        assert absent.authorized is False
        assert absent.principal_id is None
        assert set(absent.missing_grants) == RSI_REFINERY_GRANTS

        # Incomplete charter refuses naming missing grant.
        partial_grants = frozenset(RSI_REFINERY_GRANTS - {"rsi.eval.run"})
        await store.set_membership(
            ProjectMembership(
                workspace_id="ws-rsi",
                project_id=root.project_id,
                principal_id=RSI_REFINERY_PRINCIPAL_ID,
                grants=partial_grants,
            )
        )
        incomplete = await resolve_rsi_refinery_charter(store, project_id=root.project_id)
        assert incomplete.authorized is False
        assert incomplete.missing_grants == ("rsi.eval.run",)

        # Complete charter authorizes, and NEVER grants promotion/activation.
        await store.set_membership(
            ProjectMembership(
                workspace_id="ws-rsi",
                project_id=root.project_id,
                principal_id=RSI_REFINERY_PRINCIPAL_ID,
                grants=RSI_REFINERY_GRANTS,
            )
        )
        ok = await resolve_rsi_refinery_charter(store, project_id=root.project_id)
        assert ok.authorized is True
        assert ok.principal_id == RSI_REFINERY_PRINCIPAL_ID
        assert "rsi.proposal.activate" not in RSI_REFINERY_GRANTS
        assert "rsi.proposal.promote" not in RSI_REFINERY_GRANTS

        # Deny-wins overrides an apparent grant.
        await store.set_membership(
            ProjectMembership(
                workspace_id="ws-rsi",
                project_id=root.project_id,
                principal_id=RSI_REFINERY_PRINCIPAL_ID,
                grants=RSI_REFINERY_GRANTS,
                denies=frozenset({"rsi.proposal.create"}),
            )
        )
        denied = await resolve_rsi_refinery_charter(store, project_id=root.project_id)
        assert denied.authorized is False
        assert denied.denied_grants == ("rsi.proposal.create",)


# ---------------------------------------------------------------------------
# AC-5: Deferred-RSI roadmap decision stays untouched
# ---------------------------------------------------------------------------


class TestDeferredRsiRoadmapDecisionUnchanged:
    def test_conductor_activation_contract_defaults_to_empty_disabled(self) -> None:
        """AC-5: rsi_activation_contract_file remains empty/disabled by default."""
        config_src = (ROOT / "packages" / "hive-conductor" / "backend" / "config.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(config_src)
        found_default: Any = "<missing>"
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "rsi_activation_contract_file"
                and isinstance(node.value, ast.Constant)
            ):
                found_default = node.value.value
        assert found_default == ""


# ---------------------------------------------------------------------------
# Fail-closed edge cases across contract parsing, validation, charter, audit
# ---------------------------------------------------------------------------


class TestFailClosedEdgeCases:
    def test_contract_file_rejects_unreadable_malformed_non_object_and_bad_fields(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(ActivationContractError, match="unreadable"):
            validate_activation_contract_file(tmp_path / "does-not-exist.json")

        bad_json = tmp_path / "bad.json"
        bad_json.write_text("{not-json", encoding="utf-8")
        with pytest.raises(ActivationContractError, match="malformed"):
            validate_activation_contract_file(bad_json)

        not_obj = tmp_path / "list.json"
        not_obj.write_text("[]", encoding="utf-8")
        with pytest.raises(ActivationContractError, match="JSON object"):
            validate_activation_contract_file(not_obj)

        bad_ver = _write_contract_file(tmp_path, overrides={"version": 99})
        with pytest.raises(ActivationContractError, match="version"):
            validate_activation_contract_file(bad_ver)

        no_actor = _write_contract_file(tmp_path, overrides={"activated_by": "   "})
        with pytest.raises(ActivationContractError, match="activated_by"):
            validate_activation_contract_file(no_actor)

        naive_ts = _write_contract_file(tmp_path, overrides={"expires_at": "2099-01-01T00:00:00"})
        with pytest.raises(ActivationContractError, match="UTC offset"):
            validate_activation_contract_file(naive_ts)

        bad_ts = _write_contract_file(tmp_path, overrides={"activated_at": "not-a-ts"})
        with pytest.raises(ActivationContractError, match="invalid"):
            validate_activation_contract_file(bad_ts)

        empty_ts = _write_contract_file(tmp_path, overrides={"activated_at": ""})
        with pytest.raises(ActivationContractError, match="ISO-8601"):
            validate_activation_contract_file(empty_ts)

    def test_produce_pack_proposal_validates_inputs_and_pack_id_match(self) -> None:
        base = _pack_bytes(pack_id="acme.ops_pack", version="1.0.0")
        other = _pack_bytes(pack_id="acme.other_pack", version="1.0.0")
        with pytest.raises(ValueError, match="run_id"):
            produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=base,
                diff="",
                lane=Lane.BACKGROUND,
                run_id=" ",
                telemetry_id="tel-1",
            )
        with pytest.raises(ValueError, match="telemetry_id"):
            produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=base,
                diff="",
                lane=Lane.BACKGROUND,
                run_id="run-1",
                telemetry_id="",
            )
        with pytest.raises(ValueError, match="author"):
            produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=base,
                diff="",
                lane=Lane.BACKGROUND,
                run_id="run-1",
                telemetry_id="tel-1",
                author="",
            )
        with pytest.raises(ValueError, match="pack_id"):
            produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=other,
                diff=_diff_between(base, other),
                lane=Lane.BACKGROUND,
                run_id="run-1",
                telemetry_id="tel-1",
            )

    @pytest.mark.asyncio
    async def test_validation_catches_every_mismatched_or_failed_gate(self) -> None:
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="v2")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand, "packages/maistro-rsi/src/maistro_rsi/pack_proposal.py"),
            lane=Lane.BACKGROUND,
            run_id="run-edge",
            telemetry_id="tel-edge",
        )
        val_missing = await validate_pack_proposal(
            proposal,
            eval_evidence=None,
            tests=SandboxedTestEvidence(command="pytest", exit_code=1, output_sha256="b" * 64),
            warden=Warden(),
        )
        assert val_missing.passed is False
        assert "missing_eval_evidence" in val_missing.reasons
        assert "sandboxed_tests_failed" in val_missing.reasons

        bad_eval = ProposalEvalEvidence(
            eval_id="eval-bad",
            proposal_id="other-prop",
            candidate_pack_digest="0" * 64,
            diff_sha256="1" * 64,
            evaluation_run_ids=(),
            evaluator_versions={},
            passed=False,
        )
        val_bad = await validate_pack_proposal(
            proposal,
            eval_evidence=bad_eval,
            tests=_passing_tests(),
            warden=Warden(),
        )
        assert {
            "eval_proposal_mismatch",
            "eval_pack_digest_mismatch",
            "eval_diff_digest_mismatch",
            "eval_missing_run_ids",
            "eval_missing_evaluator_versions",
            "eval_failed",
        } <= set(val_bad.reasons)

    @pytest.mark.asyncio
    async def test_charter_unresolvable_and_audit_chain_failure_modes(self, tmp_path: Path) -> None:
        store = InMemoryProjectScopeStore()
        empty_proj = await resolve_rsi_refinery_charter(store, project_id="  ")
        assert empty_proj.authorized is False
        assert "project_id" in empty_proj.reason

        class _ExplodingStore:
            async def lineage(self, project_id: str) -> Any:
                raise RuntimeError("db down")

        failed = await resolve_rsi_refinery_charter(_ExplodingStore(), project_id="p-1")  # type: ignore[arg-type]
        assert failed.authorized is False
        assert "RuntimeError" in failed.reason

        trail = ProposalAuditTrail(tmp_path / "edge-audit.jsonl")
        inv = _make_invocation(
            invocation_id="inv-t",
            capability="tool.git",
            status=InvocationStatus.COMPLETED,
            result=None,
        )
        snap = analyze_invocation_telemetry([inv])
        assert snap.tool_call_validity_rate == 1.0
        propose_from_telemetry(snap, audit_trail=trail)

        assert verify_audit_chain(trail.entries, "unknown")[0] is False
        base = _pack_bytes(version="1.0.0")
        cand = _pack_bytes(version="1.1.0", persona_purpose="v2")
        prop = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-a",
            telemetry_id=snap.telemetry_id,
            audit_trail=trail,
        )
        assert verify_audit_chain(trail.entries, prop.proposal_id)[0] is False
        ev = ProposalEvalEvidence(
            eval_id="eval-a",
            proposal_id=prop.proposal_id,
            candidate_pack_digest=prop.candidate_pack_digest,
            diff_sha256=prop.diff_sha256,
            evaluation_run_ids=("run-e",),
            evaluator_versions={"r": "1"},
            passed=True,
        )
        await validate_pack_proposal(
            prop, eval_evidence=ev, tests=_passing_tests(), warden=Warden(), audit_trail=trail
        )
        assert verify_audit_chain(trail.entries, prop.proposal_id)[0] is False


class TestStaleTargetGuard:
    @pytest.mark.asyncio
    async def test_apply_rejects_target_changed_since_promotion(self, tmp_path: Path) -> None:
        """Live target bytes diverging from the proposal base digest must not be replaced."""
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir(parents=True)
        base = _pack_bytes(version="1.0.0", persona_purpose="old")
        cand = _pack_bytes(version="1.1.0", persona_purpose="new")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-stale",
            telemetry_id="tel-stale",
        )
        eval_ev = ProposalEvalEvidence(
            eval_id="eval-stale",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("run-eval-stale",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal, eval_evidence=eval_ev, tests=_passing_tests(), warden=Warden()
        )
        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        newer = _pack_bytes(version="9.9.9", persona_purpose="concurrent-update")
        target = target_dir / "acme.ops_pack.pack.json"
        target.write_bytes(newer)

        tx = PackProposalTransaction(state_dir, target_dir)
        with pytest.raises(StaleTargetError):
            tx.apply(proposal, decision)
        assert target.read_bytes() == newer

    @pytest.mark.asyncio
    async def test_concurrent_applies_serialize_per_target(self, tmp_path: Path) -> None:
        """Two applies racing on the same target: one wins, the other hits the stale guard."""
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir(parents=True)

        def _make(run_id: str):
            base = _pack_bytes(version="1.0.0", persona_purpose="old")
            cand = _pack_bytes(version="1.1.0", persona_purpose=f"new-{run_id}")
            proposal = produce_pack_proposal(
                base_manifest_raw=base,
                candidate_manifest_raw=cand,
                diff=_diff_between(base, cand),
                lane=Lane.BACKGROUND,
                run_id=run_id,
                telemetry_id=f"tel-{run_id}",
            )
            target_dir.joinpath("acme.ops_pack.pack.json").write_bytes(base)
            return proposal, cand

        p1, cand1 = _make("run-race-1")
        p2, _ = _make("run-race-2")
        ev1 = ProposalEvalEvidence(
            eval_id="eval-race-1",
            proposal_id=p1.proposal_id,
            candidate_pack_digest=p1.candidate_pack_digest,
            diff_sha256=p1.diff_sha256,
            evaluation_run_ids=("r",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        ev2 = ProposalEvalEvidence(
            eval_id="eval-race-2",
            proposal_id=p2.proposal_id,
            candidate_pack_digest=p2.candidate_pack_digest,
            diff_sha256=p2.diff_sha256,
            evaluation_run_ids=("r",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        v1 = await validate_pack_proposal(
            p1, eval_evidence=ev1, tests=_passing_tests(), warden=Warden()
        )
        v2 = await validate_pack_proposal(
            p2, eval_evidence=ev2, tests=_passing_tests(), warden=Warden()
        )
        d1 = promote_pack_proposal(
            p1,
            validation=v1,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=p1.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        d2 = promote_pack_proposal(
            p2,
            validation=v2,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=p2.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )

        tx = PackProposalTransaction(state_dir, target_dir)
        tx.apply(p1, d1)
        with pytest.raises(StaleTargetError):
            tx.apply(p2, d2)
        assert (target_dir / "acme.ops_pack.pack.json").read_bytes() == cand1


class TestApplyBindsDecisionToCandidateBytes:
    @pytest.mark.asyncio
    async def test_reused_proposal_id_cannot_replay_decision_for_other_bytes(
        self, tmp_path: Path
    ) -> None:
        """A reused caller-supplied proposal_id must not authorize different candidate bytes."""
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir(parents=True)
        base = _pack_bytes(version="1.0.0", persona_purpose="old")
        cand_a = _pack_bytes(version="1.1.0", persona_purpose="revision-a")
        cand_b = _pack_bytes(version="1.1.0", persona_purpose="revision-b")
        prop_a = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand_a,
            diff=_diff_between(base, cand_a),
            lane=Lane.BACKGROUND,
            run_id="run-bind-a",
            telemetry_id="tel-bind-a",
            proposal_id="prop-reused",
        )
        prop_b = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand_b,
            diff=_diff_between(base, cand_b),
            lane=Lane.BACKGROUND,
            run_id="run-bind-b",
            telemetry_id="tel-bind-b",
            proposal_id="prop-reused",
        )
        assert prop_a.proposal_id == prop_b.proposal_id
        assert prop_a.candidate_pack_digest != prop_b.candidate_pack_digest
        ev = ProposalEvalEvidence(
            eval_id="eval-bind",
            proposal_id=prop_a.proposal_id,
            candidate_pack_digest=prop_a.candidate_pack_digest,
            diff_sha256=prop_a.diff_sha256,
            evaluation_run_ids=("r",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            prop_a, eval_evidence=ev, tests=_passing_tests(), warden=Warden()
        )
        decision = promote_pack_proposal(
            prop_a,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=prop_a.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        target = target_dir / "acme.ops_pack.pack.json"
        target.write_bytes(base)
        tx = PackProposalTransaction(state_dir, target_dir)
        with pytest.raises(PermissionError, match="does not match proposal"):
            tx.apply(prop_b, decision)
        # Nothing was written: the replayed decision never touched the target.
        assert target.read_bytes() == base

    @pytest.mark.asyncio
    async def test_decision_record_for_other_tier_subject_is_refused(self, tmp_path: Path) -> None:
        """A record approved for a different pack/tier subject must not authorize this apply."""
        contract_file = _write_contract_file(tmp_path)
        state_dir = tmp_path / "state"
        target_dir = tmp_path / "packs"
        target_dir.mkdir(parents=True)
        base = _pack_bytes(version="1.0.0", persona_purpose="old")
        cand = _pack_bytes(version="1.1.0", persona_purpose="new")
        proposal = produce_pack_proposal(
            base_manifest_raw=base,
            candidate_manifest_raw=cand,
            diff=_diff_between(base, cand),
            lane=Lane.BACKGROUND,
            run_id="run-subject",
            telemetry_id="tel-subject",
        )
        ev = ProposalEvalEvidence(
            eval_id="eval-subject",
            proposal_id=proposal.proposal_id,
            candidate_pack_digest=proposal.candidate_pack_digest,
            diff_sha256=proposal.diff_sha256,
            evaluation_run_ids=("r",),
            evaluator_versions={"rubric:ops": "1.0"},
            passed=True,
        )
        validation = await validate_pack_proposal(
            proposal, eval_evidence=ev, tests=_passing_tests(), warden=Warden()
        )
        decision = promote_pack_proposal(
            proposal,
            validation=validation,
            contract_file=contract_file,
            approval=_human_approval(),
            current_version=1,
            current_content_hash=proposal.base_pack_digest,
            target_tier=PackTier.ACTIVE,
        )
        tampered = replace(decision.promotion_record, subject="pack:acme.ops_pack:staged")
        mismatched = replace(decision, promotion_record=tampered)
        target = target_dir / "acme.ops_pack.pack.json"
        target.write_bytes(base)
        tx = PackProposalTransaction(state_dir, target_dir)
        with pytest.raises(PermissionError, match="approved subject"):
            tx.apply(proposal, mismatched)
        assert target.read_bytes() == base
