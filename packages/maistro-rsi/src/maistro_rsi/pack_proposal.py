"""Pack-driven RSI proposals, telemetry refinery, governed tier promotion, and crash-safe recovery.

Reworks RSI proposals around the canonical pack and promotion contracts (#2830):

- **Proposal = candidate pack variant + diff**, produced by a pack-driven lane
  (:class:`maistro.tasks.lanes.Lane`) on the canonical ``Goal -> Graph -> Run``
  spine — never by the retired ``maistro_bootstrap.builders`` loop. Candidate
  pack bytes are validated through :func:`maistro.extensions.packs.inspect_pack_manifest`.
- **Telemetry refinery** inspects canonical :class:`maistro.capabilities.invocation.Invocation`
  outcomes (error rate, retry rate, tool-call validity, cost per decision; absent
  measurements stay ``None`` per ADR-083026-a91e) and produces structured
  improvement signals with immutable Invocation provenance.
- **Validation** composes the eval gate (:class:`ProposalEvalEvidence`, convertible
  from canonical :class:`maistro.runs.eval.EvalSummary`), sandboxed test evidence,
  the existing Warden :func:`maistro_rsi.quarantine.quarantine_scan` bound to
  ``diff_sha256``, and an optional :class:`FusionJudge`.
- **Promotion** is a tier promotion (``candidate -> staged -> active``) gated by
  BOTH the operator-recorded activation contract file (exact fail-closed schema
  of ``services/rsi_activation.py``, empty/disabled by default) AND a matching
  passing eval, plus the shared M4 :class:`maistro.governance.promotion.PromotionContract`
  (no self-approval, own-constitution fence, staleness/no-op fences). Nothing
  self-activates.
- **Crash-safe mid-run recovery** writes a durable atomic write-ahead journal
  before staging or committing any pack state; a kill at any stage leaves the
  live target untouched and :func:`recover_interrupted_proposals` cleanly rolls
  back and removes staged leftovers idempotently.
- **Chartered unattended principal** mirrors Evolution (ADR-113026-8c41):
  ``svc-rsi-refinery`` carries exhaustive read/propose/eval grants resolved via
  canonical :func:`maistro.projects.authorization.resolve_project_authorization`
  (deny-wins, fail-closed) and deliberately holds no promotion/activation grant.
- **End-to-end audit trail** appends correlated JSONL records from
  ``telemetry -> proposal -> eval -> decision`` and verifies unbroken lineage.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Protocol

from maistro.capabilities.invocation import Invocation, InvocationStatus
from maistro.extensions.packs import PackManifest, inspect_pack_manifest
from maistro.governance.promotion import (
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionLedger,
    PromotionRecord,
    PromotionRefused,
    PromotionScope,
)
from maistro.projects.authorization import resolve_project_authorization
from maistro.projects.scope_store import ProjectScopeStore
from maistro.runs.eval import EvalSummary
from maistro.security.warden.detector import Warden
from maistro.tasks.lanes import Lane
from maistro_rsi.promotion_contract import rsi_promotion_contract
from maistro_rsi.quarantine import (
    AdversarialReview,
    QuarantineVerdict,
    diff_sha256,
    quarantine_scan,
)

__all__ = [
    "ACTIVATION_CONTRACT_VERSION",
    "ACTIVATION_DECISION_TOKENS",
    "DEFAULT_REQUIRED_BACKEND",
    "RSI_REFINERY_GRANTS",
    "RSI_REFINERY_PRINCIPAL_ID",
    "ActivationContractError",
    "AuditEntry",
    "AuditStage",
    "FusionJudge",
    "FusionJudgeVerdict",
    "PackActivationContract",
    "PackProposal",
    "PackProposalTransaction",
    "PackTier",
    "ProposalAuditTrail",
    "ProposalEvalEvidence",
    "ProposalJournalEntry",
    "ProposalStage",
    "ProposalValidationResult",
    "RecoveryReport",
    "RefinerySignal",
    "RefineryThresholds",
    "RsiCharterResolution",
    "SandboxedTestEvidence",
    "TelemetrySnapshot",
    "TierPromotionDecision",
    "analyze_invocation_telemetry",
    "eval_evidence_from_summary",
    "produce_pack_proposal",
    "promote_pack_proposal",
    "propose_from_telemetry",
    "recover_interrupted_proposals",
    "resolve_rsi_refinery_charter",
    "validate_activation_contract_file",
    "validate_pack_proposal",
    "verify_audit_chain",
]

#: Mirrors ``services/rsi_activation.py`` (PR #2804) — single contract schema.
ACTIVATION_CONTRACT_VERSION: Final[int] = 1
DEFAULT_REQUIRED_BACKEND: Final[str] = "container"
ACTIVATION_DECISION_TOKENS: Final[Mapping[str, str]] = {
    "topology": "conductor-dispatches-ephemeral-runner",
    "cancellation": "bounded-docker-stop",
    "restart": "run-state-not-durable",
    "report_trust": "reports-untrusted-until-validated",
}

#: Chartered unattended service principal for telemetry refining (ADR-113026-8c41).
#: Deliberately excludes any promotion or activation capability so unattended
#: RSI work can never self-activate.
RSI_REFINERY_PRINCIPAL_ID: Final[str] = "svc-rsi-refinery"
RSI_REFINERY_GRANTS: Final[frozenset[str]] = frozenset(
    {
        "rsi.telemetry.read",
        "rsi.proposal.create",
        "rsi.eval.run",
        "binding.invoke(model.chat)",
    }
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    """Persist text atomically via temp file + rename in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Persist bytes atomically via temp file + rename in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------------
# 1. Chartered unattended service principal (ADR-113026-8c41 pattern)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RsiCharterResolution:
    """Outcome of resolving the unattended RSI refinery charter (fail-closed)."""

    authorized: bool
    principal_id: str | None
    reason: str
    missing_grants: tuple[str, ...] = ()
    denied_grants: tuple[str, ...] = ()


def _partition_grants(
    required_grants: frozenset[str], effective: Any
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    denied = tuple(sorted(grant for grant in required_grants if grant in effective.denies))
    missing = tuple(sorted(grant for grant in required_grants if not effective.allows(grant)))
    return denied, missing


async def resolve_rsi_refinery_charter(
    scope_store: ProjectScopeStore,
    *,
    project_id: str,
    principal_id: str = RSI_REFINERY_PRINCIPAL_ID,
    required_grants: frozenset[str] = RSI_REFINERY_GRANTS,
) -> RsiCharterResolution:
    """Resolve the unattended RSI principal via canonical Project authorization.

    Mirrors Evolution's charter gate (ADR-113026-8c41): fail-closed when the
    project is unconfigured, the lookup fails, any enumerated grant is missing,
    or a deny overrides a grant (deny-wins). Never invents or falls back to an
    alternate principal.
    """
    if not project_id.strip():
        return RsiCharterResolution(
            authorized=False,
            principal_id=None,
            reason="charter unresolvable: project_id is empty",
        )
    try:
        effective = await resolve_project_authorization(
            scope_store,
            project_id=project_id,
            principal_id=principal_id,
        )
    except Exception as exc:
        return RsiCharterResolution(
            authorized=False,
            principal_id=None,
            reason=f"charter resolution failed: {type(exc).__name__}",
        )

    denied, missing = _partition_grants(required_grants, effective)
    if denied:
        res = RsiCharterResolution(
            authorized=False,
            principal_id=None,
            reason=f"charter denied required grant(s): {', '.join(denied)}",
            denied_grants=denied,
        )
        assert res.denied_grants
        return res
    if missing:
        res = RsiCharterResolution(
            authorized=False,
            principal_id=None,
            reason=f"charter missing required grant(s): {', '.join(missing)}",
            missing_grants=missing,
        )
        assert res.missing_grants
        return res
    return RsiCharterResolution(
        authorized=True,
        principal_id=principal_id,
        reason="authorized",
    )


# ---------------------------------------------------------------------------
# 2. Telemetry refinery over canonical Invocation outcomes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TelemetrySnapshot:
    """Measured telemetry over a window of canonical ``Invocation`` records.

    Per ADR-083026-a91e, any metric with zero observations is ``None``, never
    a fabricated ``0.0``.
    """

    telemetry_id: str
    captured_at: str
    invocation_ids: tuple[str, ...]
    total_invocations: int
    error_rate: float | None
    retry_rate: float | None
    tool_call_validity_rate: float | None
    cost_per_decision_usd: float | None


@dataclass(frozen=True)
class RefineryThresholds:
    """Trigger thresholds for proposing pack improvements from telemetry."""

    max_error_rate: float = 0.10
    max_retry_rate: float = 0.15
    min_tool_call_validity_rate: float = 0.90
    max_cost_per_decision_usd: float = 0.25


@dataclass(frozen=True)
class RefinerySignal:
    """One concrete improvement signal proposed from observed Invocation metrics."""

    telemetry_id: str
    metric: str
    observed: float
    threshold: float
    recommendation: str


def _tool_validity_outcome(invocation: Invocation) -> bool | None:
    """Return True/False if ``invocation`` carries a tool-call validity signal."""
    result = invocation.result
    if isinstance(result, Mapping) and "tool_call_valid" in result:
        return bool(result["tool_call_valid"])
    capability = invocation.binding.capability
    if capability.startswith("tool."):
        return invocation.status is InvocationStatus.COMPLETED
    return None


def _compute_retry_rate(invocations: Sequence[Invocation]) -> float | None:
    if not invocations:
        return None
    counts: dict[tuple[str, str, str, str], int] = {}
    for inv in invocations:
        key = inv.effect_identity
        counts[key] = counts.get(key, 0) + 1
    retried = sum(1 for count in counts.values() if count > 1)
    return retried / len(counts)


def _compute_cost_per_decision(invocations: Sequence[Invocation]) -> float | None:
    # Pair each invocation with its measured cost inside one comprehension so
    # mypy sees the narrowed ``float`` — binding ``inv.usage.cost_cents`` in a
    # later generator over the plain list loses the ``usage is not None``
    # narrowing and reads as ``float | None``.
    measured = [
        (inv, inv.usage.cost_cents)
        for inv in invocations
        if inv.usage is not None and inv.usage.cost_cents is not None
    ]
    if not measured:
        return None
    decisions = {inv.run_id for inv, _ in measured}
    # Keep numerator and denominator on the same measured population: runs with
    # no cost telemetry are excluded rather than counted as free. If any run in
    # the window lacks measurement, coverage is incomplete and the metric is
    # reported as unknown instead of a diluted average.
    all_run_ids = {inv.run_id for inv in invocations}
    if decisions != all_run_ids:
        return None
    return float(sum(cents for _, cents in measured) / 100.0) / max(1, len(decisions))


def _compute_error_rate(invocations: Sequence[Invocation]) -> float:
    errors = sum(
        1
        for inv in invocations
        if inv.status in (InvocationStatus.FAILED, InvocationStatus.UNKNOWN)
    )
    return errors / len(invocations)


def _compute_tool_validity_rate(invocations: Sequence[Invocation]) -> float | None:
    tool_outcomes = [
        outcome for inv in invocations if (outcome := _tool_validity_outcome(inv)) is not None
    ]
    if not tool_outcomes:
        return None
    return sum(1 for valid in tool_outcomes if valid) / len(tool_outcomes)


def analyze_invocation_telemetry(
    invocations: Sequence[Invocation],
    *,
    telemetry_id: str | None = None,
) -> TelemetrySnapshot:
    """Aggregate canonical ``Invocation`` outcomes into a ``TelemetrySnapshot``."""
    tid = telemetry_id or _new_id("tel")
    total = len(invocations)
    if total == 0:
        return TelemetrySnapshot(
            telemetry_id=tid,
            captured_at=_now_iso(),
            invocation_ids=(),
            total_invocations=0,
            error_rate=None,
            retry_rate=None,
            tool_call_validity_rate=None,
            cost_per_decision_usd=None,
        )

    return TelemetrySnapshot(
        telemetry_id=tid,
        captured_at=_now_iso(),
        invocation_ids=tuple(inv.invocation_id for inv in invocations),
        total_invocations=total,
        error_rate=_compute_error_rate(invocations),
        retry_rate=_compute_retry_rate(invocations),
        tool_call_validity_rate=_compute_tool_validity_rate(invocations),
        cost_per_decision_usd=_compute_cost_per_decision(invocations),
    )


def _threshold_signal(
    telemetry_id: str,
    metric: str,
    observed: float | None,
    threshold: float,
    recommendation: str,
    *,
    above: bool = True,
) -> RefinerySignal | None:
    if observed is None:
        return None
    breached = observed > threshold if above else observed < threshold
    if not breached:
        return None
    return RefinerySignal(
        telemetry_id=telemetry_id,
        metric=metric,
        observed=observed,
        threshold=threshold,
        recommendation=recommendation,
    )


def propose_from_telemetry(
    snapshot: TelemetrySnapshot,
    *,
    thresholds: RefineryThresholds | None = None,
    audit_trail: ProposalAuditTrail | None = None,
) -> tuple[RefinerySignal, ...]:
    """Emit pack-improvement signals for every breached telemetry threshold."""
    limits = thresholds or RefineryThresholds()
    checks = (
        _threshold_signal(
            snapshot.telemetry_id,
            "error_rate",
            snapshot.error_rate,
            limits.max_error_rate,
            "tighten pack prompt/guardrails to reduce invocation failures",
        ),
        _threshold_signal(
            snapshot.telemetry_id,
            "retry_rate",
            snapshot.retry_rate,
            limits.max_retry_rate,
            "adjust pack retry/routing defaults to reduce repeated attempts",
        ),
        _threshold_signal(
            snapshot.telemetry_id,
            "tool_call_validity_rate",
            snapshot.tool_call_validity_rate,
            limits.min_tool_call_validity_rate,
            "refine pack tool-schema guidance to improve tool-call validity",
            above=False,
        ),
        _threshold_signal(
            snapshot.telemetry_id,
            "cost_per_decision_usd",
            snapshot.cost_per_decision_usd,
            limits.max_cost_per_decision_usd,
            "optimize pack model/tier routing to lower cost per decision",
        ),
    )
    result = tuple(sig for sig in checks if sig is not None)
    if audit_trail is not None:
        audit_trail.record_telemetry(snapshot, result)
    return result


# ---------------------------------------------------------------------------
# 3. Audit trail: telemetry -> proposal -> eval -> decision
# ---------------------------------------------------------------------------


class AuditStage(StrEnum):
    TELEMETRY = "telemetry"
    PROPOSAL = "proposal"
    EVAL = "eval"
    DECISION = "decision"


@dataclass(frozen=True)
class AuditEntry:
    """One append-only record in the telemetry -> proposal -> eval -> decision trail."""

    stage: AuditStage
    timestamp: str
    telemetry_id: str | None
    proposal_id: str | None
    eval_id: str | None
    decision_id: str | None
    payload: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage.value,
            "timestamp": self.timestamp,
            "telemetry_id": self.telemetry_id,
            "proposal_id": self.proposal_id,
            "eval_id": self.eval_id,
            "decision_id": self.decision_id,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> AuditEntry:
        return cls(
            stage=AuditStage(str(raw["stage"])),
            timestamp=str(raw["timestamp"]),
            telemetry_id=raw.get("telemetry_id"),
            proposal_id=raw.get("proposal_id"),
            eval_id=raw.get("eval_id"),
            decision_id=raw.get("decision_id"),
            payload=dict(raw.get("payload") or {}),
        )


class ProposalAuditTrail:
    """Append-only durable JSONL audit trail across all four RSI stages."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._entries: list[AuditEntry] = []
        if self._path is not None and self._path.exists():
            self._load_existing()

    def _load_existing(self) -> None:
        assert self._path is not None
        for line in self._path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                self._entries.append(AuditEntry.from_dict(json.loads(stripped)))

    @property
    def entries(self) -> tuple[AuditEntry, ...]:
        return tuple(self._entries)

    def append(self, entry: AuditEntry) -> AuditEntry:
        self._entries.append(entry)
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry.to_dict(), sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return entry

    def record_telemetry(
        self, snapshot: TelemetrySnapshot, signals: Sequence[RefinerySignal] = ()
    ) -> AuditEntry:
        return self.append(
            AuditEntry(
                stage=AuditStage.TELEMETRY,
                timestamp=_now_iso(),
                telemetry_id=snapshot.telemetry_id,
                proposal_id=None,
                eval_id=None,
                decision_id=None,
                payload={
                    "captured_at": snapshot.captured_at,
                    "invocation_ids": list(snapshot.invocation_ids),
                    "total_invocations": snapshot.total_invocations,
                    "error_rate": snapshot.error_rate,
                    "retry_rate": snapshot.retry_rate,
                    "tool_call_validity_rate": snapshot.tool_call_validity_rate,
                    "cost_per_decision_usd": snapshot.cost_per_decision_usd,
                    "signal_metrics": [s.metric for s in signals],
                    "recommendations": [s.recommendation for s in signals],
                },
            )
        )

    def record_proposal(self, proposal: PackProposal) -> AuditEntry:
        return self.append(
            AuditEntry(
                stage=AuditStage.PROPOSAL,
                timestamp=_now_iso(),
                telemetry_id=proposal.telemetry_id,
                proposal_id=proposal.proposal_id,
                eval_id=None,
                decision_id=None,
                payload={
                    "pack_id": proposal.pack_id,
                    "base_pack_version": proposal.base_pack_version,
                    "candidate_pack_version": proposal.candidate_pack_version,
                    "candidate_pack_digest": proposal.candidate_pack_digest,
                    "diff_sha256": proposal.diff_sha256,
                    "lane": proposal.lane.value,
                    "run_id": proposal.run_id,
                    "author": proposal.author,
                    "tier": proposal.tier.value,
                },
            )
        )

    def record_eval(self, validation: ProposalValidationResult) -> AuditEntry:
        return self.append(
            AuditEntry(
                stage=AuditStage.EVAL,
                timestamp=_now_iso(),
                telemetry_id=None,
                proposal_id=validation.proposal_id,
                eval_id=validation.eval_id,
                decision_id=None,
                payload={
                    "passed": validation.passed,
                    "candidate_pack_digest": validation.candidate_pack_digest,
                    "diff_sha256": validation.diff_sha256,
                    "evaluation_run_ids": list(validation.evaluation_run_ids),
                    "tests_passed": validation.tests.passed,
                    "quarantine_cleared": validation.quarantine.cleared,
                    "quarantine_diff_sha256": validation.quarantine.diff_sha256,
                    "fusion_judge_passed": (
                        validation.fusion_judge.passed
                        if validation.fusion_judge is not None
                        else None
                    ),
                    "fusion_judge_version": (
                        validation.fusion_judge.judge_version
                        if validation.fusion_judge is not None
                        else None
                    ),
                    "reasons": list(validation.reasons),
                },
            )
        )

    def record_decision(
        self,
        *,
        proposal_id: str,
        eval_id: str | None,
        outcome: str,
        target_tier: str,
        reason: str,
        decision_id: str | None = None,
        contract_activated_by: str | None = None,
        promotion_record_id: str | None = None,
    ) -> AuditEntry:
        return self.append(
            AuditEntry(
                stage=AuditStage.DECISION,
                timestamp=_now_iso(),
                telemetry_id=None,
                proposal_id=proposal_id,
                eval_id=eval_id,
                decision_id=decision_id or _new_id("dec"),
                payload={
                    "outcome": outcome,
                    "target_tier": target_tier,
                    "reason": reason,
                    "contract_activated_by": contract_activated_by,
                    "promotion_record_id": promotion_record_id,
                },
            )
        )


def _latest_entry(
    entries: Sequence[AuditEntry],
    stage: AuditStage,
    predicate: Callable[[AuditEntry], bool],
) -> AuditEntry | None:
    matched = [entry for entry in entries if entry.stage is stage and predicate(entry)]
    return matched[-1] if matched else None


def verify_audit_chain(entries: Sequence[AuditEntry], proposal_id: str) -> tuple[bool, str]:
    """Verify an unbroken ``telemetry -> proposal -> eval -> decision`` chain."""
    prop = _latest_entry(entries, AuditStage.PROPOSAL, lambda e: e.proposal_id == proposal_id)
    if prop is None:
        return False, f"no proposal audit entry for {proposal_id!r}"
    if not prop.telemetry_id:
        return False, f"proposal {proposal_id!r} has no telemetry_id provenance"
    telemetry = _latest_entry(
        entries, AuditStage.TELEMETRY, lambda e: e.telemetry_id == prop.telemetry_id
    )
    if telemetry is None:
        return False, f"telemetry entry {prop.telemetry_id!r} missing for {proposal_id!r}"
    latest_eval = _latest_entry(entries, AuditStage.EVAL, lambda e: e.proposal_id == proposal_id)
    if latest_eval is None:
        return False, f"no eval audit entry for {proposal_id!r}"
    if latest_eval.payload.get("diff_sha256") != prop.payload.get("diff_sha256"):
        return False, f"eval diff_sha256 does not match proposal {proposal_id!r}"
    decision = _latest_entry(
        entries,
        AuditStage.DECISION,
        lambda e: e.proposal_id == proposal_id and e.eval_id == latest_eval.eval_id,
    )
    if decision is None:
        return False, f"no decision audit entry linked to eval {latest_eval.eval_id!r}"
    return True, "ok"


# ---------------------------------------------------------------------------
# 4. Candidate pack proposal produced by a pack-driven lane
# ---------------------------------------------------------------------------


class PackTier(StrEnum):
    """Promotion tiers for pack variants. Nothing starts ACTIVE."""

    CANDIDATE = "candidate"
    STAGED = "staged"
    ACTIVE = "active"


@dataclass(frozen=True)
class PackProposal:
    """An RSI proposal: a validated candidate pack variant plus a diff.

    Pure value object — constructing one mutates no pack registry, no branch,
    and activates nothing.
    """

    proposal_id: str
    telemetry_id: str
    lane: Lane
    run_id: str
    pack_id: str
    base_pack_version: str
    base_pack_digest: str
    candidate_pack_version: str
    candidate_pack_digest: str
    candidate_manifest_raw: bytes = field(repr=False)
    diff: str
    diff_sha256: str
    touched_paths: tuple[str, ...]
    author: str
    tier: PackTier = PackTier.CANDIDATE
    created_at: str = field(default_factory=_now_iso)


_UNIFIED_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DIFF_HEADER_PREFIXES = ("diff --git", "--- ", "+++ ", "index ", "new file mode")


def _iter_diff_body(diff: str) -> Iterator[str]:
    """Yield diff lines from the first ``@@`` hunk header onward.

    Raises ``ValueError`` if the text before the first hunk header contains a
    line that is neither a known header nor a hunk header.
    """
    in_headers = True
    for raw_line in diff.splitlines(keepends=True):
        if not in_headers:
            yield raw_line
            continue
        if _UNIFIED_HUNK_RE.match(raw_line):
            in_headers = False
            yield raw_line
        elif raw_line.startswith(_DIFF_HEADER_PREFIXES):
            continue
        else:
            raise ValueError("malformed diff: no @@ hunk header")


def _parse_unified_diff_hunks(
    diff: str,
) -> tuple[list[tuple[int, list[str], list[str]]], bool]:
    """Parse a single-file unified diff into ``(hunks, no_final_newline)``.

    Hunk content lines keep their line endings so they compare consistently
    with the ``keepends=True`` lines of the base manifest in
    ``_apply_hunks_to_lines``. ``no_final_newline`` is True when a
    ``\\ No newline at end of file`` marker terminates the diff.
    """
    hunks: list[tuple[int, list[str], list[str]]] = []
    current: tuple[int, list[str], list[str]] | None = None
    no_final_newline = False
    for raw_line in _iter_diff_body(diff):
        no_final_newline = False
        hunk_match = _UNIFIED_HUNK_RE.match(raw_line)
        if hunk_match:
            current = (int(hunk_match.group(1)), [], [])
            hunks.append(current)
            continue
        assert current is not None  # _iter_diff_body yields the first hunk header first
        tag, rest = raw_line[:1], raw_line[1:]
        if tag == " " or raw_line in ("", "\n", "\r\n"):
            current[1].append(rest)
            current[2].append(rest)
        elif tag == "-":
            current[1].append(rest)
        elif tag == "+":
            current[2].append(rest)
        elif tag == "\\":  # "\\ No newline at end of file"
            no_final_newline = True
        else:
            raise ValueError(f"malformed diff line: {raw_line!r}")
    if not hunks:
        raise ValueError("malformed diff: no hunks")
    return hunks, no_final_newline


def _strip_eol(line: str) -> str:
    """Return ``line`` without its trailing ``\\r\\n``/``\\n``, if any."""
    return line.rstrip("\r\n")


def _line_ending(line: str) -> str:
    """Return ``"\\r\\n"``, ``"\\n"`` or ``""`` — the terminator ``line`` carries."""
    if line.endswith("\r\n"):
        return "\r\n"
    return "\n" if line.endswith("\n") else ""


def _dominant_eol(lines: Sequence[str]) -> str:
    """Return the terminator of the first terminated line in ``lines`` (``\\n`` default)."""
    for line in lines:
        if line.endswith("\r\n"):
            return "\r\n"
        if line.endswith("\n"):
            break
    return "\n"


def _context_matches(lines: Sequence[str], idx: int, before: Sequence[str]) -> bool:
    """Compare the base lines under a hunk with its ``before`` lines, ignoring endings.

    Both sides keep their line endings, so diffs generated with or without
    newline terminators apply equally to ``keepends=True`` base lines.
    """
    return [_strip_eol(line) for line in lines[idx : idx + len(before)]] == [
        _strip_eol(line) for line in before
    ]


def _terminate_final_line(
    emitted: str,
    lines: Sequence[str],
    *,
    idx: int,
    before: Sequence[str],
    no_final_newline: bool,
    default_eol: str,
) -> str:
    """Terminate the last emitted line of the last hunk.

    A ``\\ No newline at end of file`` marker wins. Otherwise a diff line that
    carries its own terminator (``git diff`` — the canonical producer — and
    ``difflib`` with ``lineterm="\\n"``) keeps it, so a candidate that gains or
    loses a final newline round-trips. Only a bare final line (``lineterm=""``
    output joined with newlines, which cannot express the ending) inherits the
    ending of the base line the hunk lands on.
    """
    if no_final_newline:
        return _strip_eol(emitted)
    if _line_ending(emitted):
        return emitted
    anchor = idx + len(before) - 1
    inherited = _line_ending(lines[anchor]) if 0 <= anchor < len(lines) else default_eol
    return _strip_eol(emitted) + inherited


def _hunk_index(start: int, before: Sequence[str]) -> int:
    """Return the 0-based base index a hunk lands on.

    ``@@ -0,0 +1,N @@`` is an insertion before the first line; such a hunk
    cannot remove lines.
    """
    if start == 0:
        if before:
            raise ValueError("malformed diff: hunk starting at line 0 cannot remove lines")
        return 0
    return start - 1


def _apply_hunks_to_lines(
    lines: list[str], hunks: list[tuple[int, list[str], list[str]]], *, no_final_newline: bool
) -> str:
    """Apply parsed hunks to ``lines``, raising on overlap or context mismatch.

    Both the base lines and the hunk content keep their line endings
    (``keepends=True`` on both sides). Non-final hunk lines are re-terminated
    with the base manifest's dominant line ending (``"\\n".join``-style diffs
    carry join artifacts, not content endings); the final line follows
    :func:`_terminate_final_line`.
    """
    default_eol = _dominant_eol(lines)
    out: list[str] = []
    pos = 0
    for hunk_idx, (start, before, after) in enumerate(hunks):
        idx = _hunk_index(start, before)
        if idx < pos:
            raise ValueError("overlapping diff hunks")
        out.extend(lines[pos:idx])
        if not _context_matches(lines, idx, before):
            raise ValueError("diff context does not match base manifest")
        is_last_hunk = hunk_idx == len(hunks) - 1
        for line_idx, emitted in enumerate(after):
            if is_last_hunk and line_idx == len(after) - 1:
                emitted = _terminate_final_line(
                    emitted,
                    lines,
                    idx=idx,
                    before=before,
                    no_final_newline=no_final_newline,
                    default_eol=default_eol,
                )
            else:
                emitted = _strip_eol(emitted) + default_eol
            out.append(emitted)
        pos = idx + len(before)
    out.extend(lines[pos:])
    return "".join(out)


def _apply_unified_diff(base_text: str, diff: str) -> str:
    """Apply a single-file unified diff to ``base_text`` and return the result.

    Raises ``ValueError`` if the diff is malformed or its context lines do not
    match ``base_text`` (fail-closed: never silently produces a wrong file).
    """
    lines = base_text.splitlines(keepends=True)
    hunks, no_final_newline = _parse_unified_diff_hunks(diff)
    return _apply_hunks_to_lines(lines, hunks, no_final_newline=no_final_newline)


def _verify_diff_describes_candidate(
    base_manifest_raw: bytes, candidate_manifest_raw: bytes, diff: str
) -> None:
    """Fail closed unless applying ``diff`` to the base yields the candidate bytes.

    Guards against an empty, stale, or unrelated ``diff`` masking candidate
    content from the Warden quarantine scan while the candidate manifest is
    installed verbatim at apply time.
    """
    base_text = base_manifest_raw.decode("utf-8")
    candidate_text = candidate_manifest_raw.decode("utf-8")
    if not diff.strip():
        if base_text != candidate_text:
            raise ValueError("diff is empty but candidate manifest differs from base manifest")
        return
    try:
        patched = _apply_unified_diff(base_text, diff)
    except ValueError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise ValueError(f"malformed diff: {exc}") from exc
    if patched != candidate_text:
        raise ValueError(
            "diff does not describe the candidate manifest: applying it to the "
            "base manifest does not reproduce the candidate bytes"
        )


def produce_pack_proposal(
    *,
    base_manifest_raw: bytes,
    candidate_manifest_raw: bytes,
    diff: str,
    lane: Lane,
    run_id: str,
    telemetry_id: str,
    author: str = RSI_REFINERY_PRINCIPAL_ID,
    proposal_id: str | None = None,
    audit_trail: ProposalAuditTrail | None = None,
) -> PackProposal:
    """Validate base + candidate pack manifests and emit a candidate PackProposal.

    Uses canonical :func:`maistro.extensions.packs.inspect_pack_manifest` so an
    invalid candidate pack fails closed at creation time. Produces a CANDIDATE
    tier value only — never merges or self-activates.
    """
    # Imported lazily, not at module scope: ``maistro_rsi.selfbranch`` imports
    # ``maistro.tools.git.server``, which imports fastmcp at import time, and
    # the hive-conductor backend test environment installs only
    # ``packages/hive-conductor/backend/requirements.txt`` (no fastmcp — see
    # its sys.path-maistro-core contract). ``promotion_review`` reaches this
    # module through the package ``__init__``, so a module-level import here
    # would make every ``import maistro_rsi`` in that environment fail with
    # ``ModuleNotFoundError: No module named 'fastmcp'`` — the same reason
    # ``__main__`` imports ``maistro.tools.git.server`` inside its functions.
    from maistro_rsi.selfbranch import paths_touched_by_diff

    if not run_id.strip():
        raise ValueError("run_id must be non-empty")
    if not telemetry_id.strip():
        raise ValueError("telemetry_id must be non-empty")
    if not author.strip():
        raise ValueError("author must be non-empty")

    base_manifest: PackManifest = inspect_pack_manifest(base_manifest_raw)
    candidate_manifest: PackManifest = inspect_pack_manifest(candidate_manifest_raw)
    if base_manifest.pack_id != candidate_manifest.pack_id:
        raise ValueError(
            f"candidate pack_id {candidate_manifest.pack_id!r} does not match "
            f"base pack_id {base_manifest.pack_id!r}"
        )
    _verify_diff_describes_candidate(base_manifest_raw, candidate_manifest_raw, diff)

    proposal = PackProposal(
        proposal_id=proposal_id or _new_id("prop"),
        telemetry_id=telemetry_id.strip(),
        lane=lane,
        run_id=run_id.strip(),
        pack_id=candidate_manifest.pack_id,
        base_pack_version=base_manifest.version,
        base_pack_digest=base_manifest.source_sha256,
        candidate_pack_version=candidate_manifest.version,
        candidate_pack_digest=candidate_manifest.source_sha256,
        candidate_manifest_raw=candidate_manifest_raw,
        diff=diff,
        diff_sha256=diff_sha256(diff),
        touched_paths=tuple(paths_touched_by_diff(diff)),
        author=author.strip(),
        tier=PackTier.CANDIDATE,
    )
    if audit_trail is not None:
        audit_trail.record_proposal(proposal)
    return proposal


# ---------------------------------------------------------------------------
# 5. Validation gate: eval + sandboxed tests + Warden quarantine + optional fusion judge
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProposalEvalEvidence:
    """Eval evidence bound to a specific proposal, candidate pack digest, and diff."""

    eval_id: str
    proposal_id: str
    candidate_pack_digest: str
    diff_sha256: str
    evaluation_run_ids: tuple[str, ...]
    evaluator_versions: Mapping[str, str]
    passed: bool
    summary: str = ""


def eval_evidence_from_summary(
    summary: EvalSummary,
    *,
    proposal: PackProposal,
    evaluator_version: str,
    eval_id: str | None = None,
) -> ProposalEvalEvidence:
    """Adapt a canonical :class:`maistro.runs.eval.EvalSummary` into bound eval evidence."""
    return ProposalEvalEvidence(
        eval_id=eval_id or _new_id("eval"),
        proposal_id=proposal.proposal_id,
        candidate_pack_digest=proposal.candidate_pack_digest,
        diff_sha256=proposal.diff_sha256,
        evaluation_run_ids=(summary.run_id,),
        evaluator_versions={f"rubric:{summary.rubric_id}": evaluator_version},
        passed=summary.passed,
        summary=(
            "passed"
            if summary.passed
            else f"missing={list(summary.missing_dimensions)} failed={list(summary.failed_dimensions)}"
        ),
    )


@dataclass(frozen=True)
class SandboxedTestEvidence:
    """Recorded result of sandboxed test execution for one candidate proposal."""

    command: str
    exit_code: int
    output_sha256: str

    @property
    def passed(self) -> bool:
        return (
            self.exit_code == 0 and bool(self.command.strip()) and bool(self.output_sha256.strip())
        )


@dataclass(frozen=True)
class FusionJudgeVerdict:
    """Optional fusion judge verdict bound to the judged diff."""

    passed: bool
    diff_sha256: str
    judge_version: str
    rationale: str = ""


class FusionJudge(Protocol):
    """Optional multi-signal judge over a candidate proposal and its eval evidence."""

    async def judge(
        self, proposal: PackProposal, eval_evidence: ProposalEvalEvidence
    ) -> FusionJudgeVerdict: ...


@dataclass(frozen=True)
class ProposalValidationResult:
    """Combined outcome of eval gate, sandboxed tests, Warden scan, and optional fusion judge."""

    proposal_id: str
    eval_id: str
    candidate_pack_digest: str
    diff_sha256: str
    evaluation_run_ids: tuple[str, ...]
    evaluator_versions: Mapping[str, str]
    eval_passed: bool
    tests: SandboxedTestEvidence
    quarantine: QuarantineVerdict
    fusion_judge: FusionJudgeVerdict | None
    passed: bool
    reasons: tuple[str, ...]


def _check_eval_binding(
    proposal: PackProposal, eval_evidence: ProposalEvalEvidence | None
) -> list[str]:
    if eval_evidence is None:
        return ["missing_eval_evidence"]
    reasons: list[str] = []
    if eval_evidence.proposal_id != proposal.proposal_id:
        reasons.append("eval_proposal_mismatch")
    if eval_evidence.candidate_pack_digest != proposal.candidate_pack_digest:
        reasons.append("eval_pack_digest_mismatch")
    if eval_evidence.diff_sha256 != proposal.diff_sha256:
        reasons.append("eval_diff_digest_mismatch")
    if not eval_evidence.evaluation_run_ids:
        reasons.append("eval_missing_run_ids")
    if not eval_evidence.evaluator_versions:
        reasons.append("eval_missing_evaluator_versions")
    if not eval_evidence.passed:
        reasons.append("eval_failed")
    return reasons


async def _run_optional_fusion_judge(
    fusion_judge: FusionJudge | None,
    proposal: PackProposal,
    eval_evidence: ProposalEvalEvidence | None,
) -> tuple[FusionJudgeVerdict | None, str | None]:
    if fusion_judge is None or eval_evidence is None:
        return None, None
    verdict = await fusion_judge.judge(proposal, eval_evidence)
    if not verdict.passed or verdict.diff_sha256 != proposal.diff_sha256:
        return verdict, "fusion_judge_refused"
    return verdict, None


def _eval_metadata(
    eval_evidence: ProposalEvalEvidence | None,
) -> tuple[str, tuple[str, ...], dict[str, str]]:
    if eval_evidence is None:
        return _new_id("eval-missing"), (), {}
    return (
        eval_evidence.eval_id,
        eval_evidence.evaluation_run_ids,
        dict(eval_evidence.evaluator_versions),
    )


async def validate_pack_proposal(
    proposal: PackProposal,
    *,
    eval_evidence: ProposalEvalEvidence | None,
    tests: SandboxedTestEvidence,
    warden: Warden,
    adversarial_review: AdversarialReview | None = None,
    fusion_judge: FusionJudge | None = None,
    audit_trail: ProposalAuditTrail | None = None,
) -> ProposalValidationResult:
    """Run all validation gates on a candidate pack proposal (fail-closed)."""
    eval_reasons = _check_eval_binding(proposal, eval_evidence)
    reasons = list(eval_reasons)
    if not tests.passed:
        reasons.append("sandboxed_tests_failed")

    quarantine = await quarantine_scan(
        proposal.diff,
        list(proposal.touched_paths),
        warden,
        adversarial_review=adversarial_review,
    )
    if not quarantine.cleared or quarantine.diff_sha256 != proposal.diff_sha256:
        reasons.append(quarantine.reason or "quarantine_not_cleared")

    judge_verdict, judge_reason = await _run_optional_fusion_judge(
        fusion_judge, proposal, eval_evidence
    )
    if judge_reason is not None:
        reasons.append(judge_reason)

    eval_id, eval_run_ids, evaluator_versions = _eval_metadata(eval_evidence)
    result = ProposalValidationResult(
        proposal_id=proposal.proposal_id,
        eval_id=eval_id,
        candidate_pack_digest=proposal.candidate_pack_digest,
        diff_sha256=proposal.diff_sha256,
        evaluation_run_ids=eval_run_ids,
        evaluator_versions=evaluator_versions,
        eval_passed=eval_evidence is not None and not eval_reasons,
        tests=tests,
        quarantine=quarantine,
        fusion_judge=judge_verdict,
        passed=not reasons,
        reasons=tuple(reasons),
    )
    if audit_trail is not None:
        audit_trail.record_eval(result)
    return result


# ---------------------------------------------------------------------------
# 6. Activation contract & governed tier promotion (no self-activation)
# ---------------------------------------------------------------------------


class ActivationContractError(RuntimeError):
    """Raised when the operator-recorded RSI activation contract refuses."""


@dataclass(frozen=True)
class PackActivationContract:
    """Validated, non-expired operator activation contract (matches services/rsi_activation.py)."""

    version: int
    backend: str
    topology: str
    cancellation: str
    restart: str
    report_trust: str
    activated_by: str
    activated_at: str
    expires_at: str


def _parse_utc_timestamp(field_name: str, raw: Any) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise ActivationContractError(
            f"contract field {field_name!r} must be an ISO-8601 timestamp"
        )
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ActivationContractError(f"contract field {field_name!r} invalid: {exc}") from exc
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise ActivationContractError(f"contract field {field_name!r} must include a UTC offset")
    return parsed


def _require_contract_token(payload: Mapping[str, Any], key: str, expected: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or value != expected:
        raise ActivationContractError(
            f"contract field {key!r} must equal {expected!r} (got {value!r})"
        )
    return value


def _read_contract_payload(contract_file: Path | str | None) -> dict[str, Any]:
    if contract_file is None or not str(contract_file).strip():
        raise ActivationContractError(
            "RSI activation refused: no activation contract file configured"
        )
    path = Path(contract_file).expanduser()
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ActivationContractError(f"activation contract file unreadable: {exc}") from exc
    try:
        payload = json.loads(raw_text)
    except ValueError as exc:
        raise ActivationContractError(f"activation contract is malformed JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ActivationContractError("activation contract must be a JSON object")
    return payload


def validate_activation_contract_file(
    contract_file: Path | str | None,
    *,
    now: datetime | None = None,
    required_backend: str = DEFAULT_REQUIRED_BACKEND,
) -> PackActivationContract:
    """Load and validate the operator-recorded activation contract file (fail-closed)."""
    payload = _read_contract_payload(contract_file)
    version = payload.get("version")
    if version != ACTIVATION_CONTRACT_VERSION:
        raise ActivationContractError(
            f"activation contract version {version!r} unsupported "
            f"(requires {ACTIVATION_CONTRACT_VERSION})"
        )
    backend = _require_contract_token(payload, "backend", required_backend)
    tokens = {
        key: _require_contract_token(payload, key, expected)
        for key, expected in ACTIVATION_DECISION_TOKENS.items()
    }
    activated_by = payload.get("activated_by")
    if not isinstance(activated_by, str) or not activated_by.strip():
        raise ActivationContractError("contract field 'activated_by' must be non-empty")

    _parse_utc_timestamp("activated_at", payload.get("activated_at"))
    expiry = _parse_utc_timestamp("expires_at", payload.get("expires_at"))
    if expiry <= (now or datetime.now(UTC)):
        raise ActivationContractError(f"activation contract expired at {payload['expires_at']}")

    contract = PackActivationContract(
        version=version,
        backend=backend,
        topology=tokens["topology"],
        cancellation=tokens["cancellation"],
        restart=tokens["restart"],
        report_trust=tokens["report_trust"],
        activated_by=activated_by.strip(),
        activated_at=str(payload["activated_at"]).strip(),
        expires_at=str(payload["expires_at"]).strip(),
    )
    assert contract.restart and contract.report_trust
    return contract


@dataclass(frozen=True)
class TierPromotionDecision:
    """Result of gating a pack proposal for tier promotion / merge / activation."""

    decision_id: str
    proposal_id: str
    eval_id: str | None
    promoted: bool
    target_tier: PackTier
    reason: str
    contract: PackActivationContract | None = None
    promotion_record: PromotionRecord | None = None


def _refuse_promotion(
    *,
    proposal: PackProposal,
    eval_id: str | None,
    target_tier: PackTier,
    reason: str,
    audit_trail: ProposalAuditTrail | None,
    contract: PackActivationContract | None = None,
) -> TierPromotionDecision:
    decision_id = _new_id("dec")
    if audit_trail is not None:
        audit_trail.record_decision(
            decision_id=decision_id,
            proposal_id=proposal.proposal_id,
            eval_id=eval_id,
            outcome="refused",
            target_tier=target_tier.value,
            reason=reason,
            contract_activated_by=contract.activated_by if contract is not None else None,
        )
    return TierPromotionDecision(
        decision_id=decision_id,
        proposal_id=proposal.proposal_id,
        eval_id=eval_id,
        promoted=False,
        target_tier=target_tier,
        reason=reason,
        contract=contract,
    )


def _validation_matches_proposal(
    proposal: PackProposal, validation: ProposalValidationResult
) -> bool:
    return (
        validation.passed
        and validation.eval_passed
        and validation.proposal_id == proposal.proposal_id
        and validation.candidate_pack_digest == proposal.candidate_pack_digest
        and validation.diff_sha256 == proposal.diff_sha256
    )


def promote_pack_proposal(
    proposal: PackProposal,
    *,
    validation: ProposalValidationResult | None,
    contract_file: Path | str | None,
    approval: PromotionApproval,
    current_version: int,
    current_content_hash: str,
    target_tier: PackTier = PackTier.STAGED,
    ledger: PromotionLedger | None = None,
    audit_trail: ProposalAuditTrail | None = None,
    now: datetime | None = None,
) -> TierPromotionDecision:
    """Gate a candidate pack proposal through the activation contract, matching eval, and M4 contract.

    Refuses (never merges or activates) when:
    1. ``contract_file`` is missing, unreadable, malformed, wrong-token, or expired;
    2. ``validation`` is missing, failed, or not bound to this exact proposal/pack/diff;
    3. The shared M4 :class:`PromotionContract` refuses (self-approval, own-constitution
       edit, stale base, no-op, or missing evaluation Run IDs).
    """
    eval_id = validation.eval_id if validation is not None else None

    try:
        contract = validate_activation_contract_file(contract_file, now=now)
    except ActivationContractError as exc:
        return _refuse_promotion(
            proposal=proposal,
            eval_id=eval_id,
            target_tier=target_tier,
            reason=f"activation_contract_refused: {exc}",
            audit_trail=audit_trail,
        )

    if validation is None:
        return _refuse_promotion(
            proposal=proposal,
            eval_id=None,
            target_tier=target_tier,
            reason="eval_refused: missing validation evidence",
            audit_trail=audit_trail,
            contract=contract,
        )
    if not _validation_matches_proposal(proposal, validation):
        return _refuse_promotion(
            proposal=proposal,
            eval_id=eval_id,
            target_tier=target_tier,
            reason=f"eval_refused: validation did not match or pass ({', '.join(validation.reasons) or 'mismatch'})",
            audit_trail=audit_trail,
            contract=contract,
        )

    m4_contract = rsi_promotion_contract(ledger=ledger)
    candidate = CandidateChange(
        scope=PromotionScope.CODE,
        subject=f"pack:{proposal.pack_id}:{target_tier.value}",
        base_version=current_version,
        base_content_hash=proposal.base_pack_digest,
        proposed_content_hash=proposal.candidate_pack_digest,
        changed_refs=proposal.touched_paths,
        author=proposal.author,
        evidence=EvaluationEvidence(
            evaluation_run_ids=validation.evaluation_run_ids,
            evaluator_versions=dict(validation.evaluator_versions),
        ),
    )
    try:
        record = m4_contract.promote(
            candidate,
            approval=approval,
            current_version=current_version,
            current_content_hash=current_content_hash,
        )
    except PromotionRefused as exc:
        return _refuse_promotion(
            proposal=proposal,
            eval_id=eval_id,
            target_tier=target_tier,
            reason=f"promotion_contract_refused: {exc}",
            audit_trail=audit_trail,
            contract=contract,
        )

    decision_id = _new_id("dec")
    if audit_trail is not None:
        audit_trail.record_decision(
            decision_id=decision_id,
            proposal_id=proposal.proposal_id,
            eval_id=eval_id,
            outcome="promoted",
            target_tier=target_tier.value,
            reason="approved_and_validated",
            contract_activated_by=contract.activated_by,
            promotion_record_id=record.record_id,
        )
    return TierPromotionDecision(
        decision_id=decision_id,
        proposal_id=proposal.proposal_id,
        eval_id=eval_id,
        promoted=True,
        target_tier=target_tier,
        reason="approved_and_validated",
        contract=contract,
        promotion_record=record,
    )


# ---------------------------------------------------------------------------
# 7. Crash-safe mid-run staged application & idempotent recovery
# ---------------------------------------------------------------------------


class StaleTargetError(RuntimeError):
    """The live target no longer matches the proposal's base digest."""


class ProposalStage(StrEnum):
    PROPOSED = "proposed"
    APPLYING = "applying"
    COMMITTING = "committing"
    APPLIED = "applied"
    RECOVERED_ROLLED_BACK = "recovered_rolled_back"


_INTERRUPTED_STAGES = frozenset(
    {
        ProposalStage.PROPOSED,
        ProposalStage.APPLYING,
        ProposalStage.COMMITTING,
    }
)


@dataclass(frozen=True)
class ProposalJournalEntry:
    """Durable write-ahead journal record for one pack proposal transaction."""

    proposal_id: str
    pack_id: str
    target_filename: str
    stage: ProposalStage
    pre_apply_exists: bool
    pre_apply_sha256: str | None
    candidate_sha256: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw["stage"] = self.stage.value
        return raw

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ProposalJournalEntry:
        return cls(
            proposal_id=str(raw["proposal_id"]),
            pack_id=str(raw["pack_id"]),
            target_filename=str(raw["target_filename"]),
            stage=ProposalStage(str(raw["stage"])),
            pre_apply_exists=bool(raw["pre_apply_exists"]),
            pre_apply_sha256=raw.get("pre_apply_sha256"),
            candidate_sha256=str(raw["candidate_sha256"]),
            updated_at=str(raw["updated_at"]),
        )


@dataclass(frozen=True)
class RecoveryReport:
    """Outcome of recovering interrupted mid-run pack proposals."""

    recovered_proposal_ids: tuple[str, ...]
    cleaned_staging_dirs: tuple[str, ...]
    restored_targets: tuple[str, ...]
    #: Targets left untouched because the live bytes belong to another journal
    #: entry (a later proposal's committed candidate); those proposals stay
    #: interrupted and are retried on the next recovery pass.
    skipped_foreign_targets: tuple[str, ...] = ()


class PackProposalTransaction:
    """Crash-safe staged application of a promoted pack proposal.

    Writes a durable journal entry and pre-apply backup snapshot before
    staging or committing any bytes to ``target_dir``. If killed mid-run
    (before, during, or right after staging), the live target remains intact
    and :func:`recover_interrupted_proposals` restores the pre-apply state and
    removes staged leftovers with zero partial application.
    """

    def __init__(self, state_dir: Path | str, target_dir: Path | str) -> None:
        self.state_dir = Path(state_dir)
        self.target_dir = Path(target_dir)
        self._journal_dir = self.state_dir / "journal"
        self._staging_dir = self.state_dir / "staging"
        self._backup_dir = self.state_dir / "backups"

    def _journal_path(self, proposal_id: str) -> Path:
        return self._journal_dir / f"{proposal_id}.json"

    def _backup_path(self, proposal_id: str) -> Path:
        return self._backup_dir / f"{proposal_id}.bak"

    def _stage_path(self, proposal_id: str) -> Path:
        return self._staging_dir / proposal_id

    def _write_journal(self, entry: ProposalJournalEntry) -> None:
        _atomic_write_text(
            self._journal_path(entry.proposal_id),
            json.dumps(entry.to_dict(), indent=2, sort_keys=True) + "\n",
        )

    @contextmanager
    def _target_lock(self, target_filename: str) -> Iterator[None]:
        """Serialize check-and-replace per target file across concurrent applies."""
        lock_dir = self.state_dir / "locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock_path = lock_dir / f"{target_filename}.lock"
        lock_path.touch(exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def apply(
        self,
        proposal: PackProposal,
        decision: TierPromotionDecision,
        *,
        on_stage_complete: Callable[[Path], None] | None = None,
    ) -> Path:
        """Apply a promoted proposal atomically through durable staging."""
        if (
            not decision.promoted
            or decision.promotion_record is None
            or decision.proposal_id != proposal.proposal_id
        ):
            raise PermissionError(
                f"cannot apply unpromoted proposal {proposal.proposal_id!r}: {decision.reason}"
            )

        # Bind the decision to these exact bytes: a reused caller-supplied
        # proposal_id must not let a decision from a previous revision
        # authorize different candidate bytes or a different pack/tier.
        record = decision.promotion_record
        expected_subject = f"pack:{proposal.pack_id}:{decision.target_tier.value}"
        if (
            record.content_hash != proposal.candidate_pack_digest
            or record.subject != expected_subject
        ):
            raise PermissionError(
                f"promotion record {record.record_id!r} does not match proposal "
                f"{proposal.proposal_id!r}: approved candidate digest "
                f"{record.content_hash!r} vs proposed {proposal.candidate_pack_digest!r}, "
                f"approved subject {record.subject!r} vs {expected_subject!r}"
            )

        target_filename = f"{proposal.pack_id}.pack.json"
        target_path = self.target_dir / target_filename
        with self._target_lock(target_filename):
            return self._apply_locked(
                proposal,
                decision,
                target_path,
                target_filename,
                on_stage_complete=on_stage_complete,
            )

    def _apply_locked(
        self,
        proposal: PackProposal,
        decision: TierPromotionDecision,
        target_path: Path,
        target_filename: str,
        *,
        on_stage_complete: Callable[[Path], None] | None = None,
    ) -> Path:
        pre_exists = target_path.exists()
        pre_bytes = target_path.read_bytes() if pre_exists else None
        pre_sha = _sha256_bytes(pre_bytes) if pre_bytes is not None else None

        # Recheck the live base against the proposal's base digest: another
        # proposal or operator may have changed the target since promotion.
        # Stale/replayed decisions must not overwrite newer pack bytes. An
        # absent target is only acceptable for a first-time install.
        if pre_bytes is not None and pre_sha != proposal.base_pack_digest:
            raise StaleTargetError(
                f"live target {target_filename!r} no longer matches proposal "
                f"base digest {proposal.base_pack_digest!r} "
                f"(live sha256: {pre_sha!r}); re-propose against the current pack"
            )

        if pre_bytes is not None:
            _atomic_write_bytes(self._backup_path(proposal.proposal_id), pre_bytes)

        entry = ProposalJournalEntry(
            proposal_id=proposal.proposal_id,
            pack_id=proposal.pack_id,
            target_filename=target_filename,
            stage=ProposalStage.APPLYING,
            pre_apply_exists=pre_exists,
            pre_apply_sha256=pre_sha,
            candidate_sha256=proposal.candidate_pack_digest,
            updated_at=_now_iso(),
        )
        self._write_journal(entry)

        stage_dir = self._stage_path(proposal.proposal_id)
        stage_dir.mkdir(parents=True, exist_ok=True)
        staged_manifest = stage_dir / target_filename
        _atomic_write_bytes(staged_manifest, proposal.candidate_manifest_raw)
        _atomic_write_text(stage_dir / "proposal.diff", proposal.diff)

        if on_stage_complete is not None:
            on_stage_complete(stage_dir)

        committing = ProposalJournalEntry(
            **{**entry.to_dict(), "stage": ProposalStage.COMMITTING, "updated_at": _now_iso()}
        )
        self._write_journal(committing)

        staged_bytes = staged_manifest.read_bytes()
        if _sha256_bytes(staged_bytes) != entry.candidate_sha256:
            raise RuntimeError(f"staged manifest digest mismatch for {proposal.proposal_id!r}")
        _atomic_write_bytes(target_path, staged_bytes)

        applied = ProposalJournalEntry(
            **{**entry.to_dict(), "stage": ProposalStage.APPLIED, "updated_at": _now_iso()}
        )
        self._write_journal(applied)
        shutil.rmtree(stage_dir, ignore_errors=True)
        self._backup_path(proposal.proposal_id).unlink(missing_ok=True)
        return target_path


def _live_sha256(target_path: Path) -> str | None:
    """Digest of ``target_path`` as observed on disk, or ``None`` when absent."""
    return _sha256_bytes(target_path.read_bytes()) if target_path.exists() else None


def _restore_target_from_entry(
    entry: ProposalJournalEntry,
    *,
    target_dir: Path,
    backup_path: Path,
    live_sha: str | None,
) -> bool:
    """Ensure ``target_dir / entry.target_filename`` matches pre-apply state.

    ``live_sha`` is the digest observed under the per-target lock. A target
    carrying this proposal's own candidate bytes means the commit landed before
    the kill; it is rolled back like any other interrupted stage so the journal
    stage, the audit trail and the live target agree. Returns True only when
    bytes were actually restored or removed.
    """
    target_path = target_dir / entry.target_filename
    if entry.pre_apply_exists:
        if live_sha == entry.pre_apply_sha256:
            return False
        if backup_path.exists():
            _atomic_write_bytes(target_path, backup_path.read_bytes())
            return True
        return False
    if live_sha is not None:
        target_path.unlink()
        return True
    return False


def _load_journal_entries(journal_dir: Path) -> list[tuple[Path, ProposalJournalEntry]]:
    """Return every ``(journal_file, entry)`` pair under ``journal_dir``."""
    entries: list[tuple[Path, ProposalJournalEntry]] = []
    for journal_file in sorted(journal_dir.glob("*.json")):
        entries.append(
            (
                journal_file,
                ProposalJournalEntry.from_dict(
                    json.loads(journal_file.read_text(encoding="utf-8"))
                ),
            )
        )
    return entries


def _committed_candidate_owner(
    entries: Sequence[tuple[Path, ProposalJournalEntry]],
    entry: ProposalJournalEntry,
    live_sha: str | None,
) -> str | None:
    """Return the proposal id whose journal owns the live ``entry.target_filename``.

    The journal records every transaction's ``candidate_sha256``; a live target
    matching another entry's candidate (any stage — a landed commit of an
    interrupted one is that entry's to roll back) is not ``entry``'s to touch.
    """
    if live_sha is None:
        return None
    for _, other in entries:
        if (
            other.proposal_id != entry.proposal_id
            and other.target_filename == entry.target_filename
            and other.candidate_sha256 == live_sha
        ):
            return other.proposal_id
    return None


def _settle_interrupted_entry(
    journal_file: Path,
    entry: ProposalJournalEntry,
    *,
    journal_entries: Sequence[tuple[Path, ProposalJournalEntry]],
    state_path: Path,
    target_path: Path,
    audit_trail: ProposalAuditTrail | None,
) -> tuple[bool, bool, str | None]:
    """Settle one interrupted journal entry under its per-target lock.

    Returns ``(restored, staging_cleaned, foreign_owner)``. ``foreign_owner``
    is the proposal id owning the live target when it is another
    transaction's committed bytes: then nothing is restored, deleted or
    marked — the entry stays interrupted so the next pass retries once that
    transaction settles — and the skip is recorded in the audit trail.
    """
    backup_path = state_path / "backups" / f"{entry.proposal_id}.bak"
    # Coordinate with concurrent applications on the same target so recovery
    # cannot clobber an in-flight or just-committed apply.
    with PackProposalTransaction(state_path, target_path)._target_lock(entry.target_filename):
        live_sha = _live_sha256(target_path / entry.target_filename)
        owner = _committed_candidate_owner(journal_entries, entry, live_sha)
        if owner is None:
            restored = _restore_target_from_entry(
                entry, target_dir=target_path, backup_path=backup_path, live_sha=live_sha
            )
    if owner is not None:
        if audit_trail is not None:
            audit_trail.record_decision(
                proposal_id=entry.proposal_id,
                eval_id=None,
                outcome="recovery_skipped",
                target_tier=PackTier.CANDIDATE.value,
                reason=(
                    f"live target {entry.target_filename!r} carries committed bytes "
                    f"of transaction {owner!r}; left untouched"
                ),
            )
        return False, False, owner

    stage_path = state_path / "staging" / entry.proposal_id
    staging_cleaned = stage_path.exists()
    if staging_cleaned:
        shutil.rmtree(stage_path, ignore_errors=True)
    backup_path.unlink(missing_ok=True)

    rolled_back = ProposalJournalEntry(
        **{
            **entry.to_dict(),
            "stage": ProposalStage.RECOVERED_ROLLED_BACK,
            "updated_at": _now_iso(),
        }
    )
    _atomic_write_text(
        journal_file,
        json.dumps(rolled_back.to_dict(), indent=2, sort_keys=True) + "\n",
    )
    if audit_trail is not None:
        audit_trail.record_decision(
            proposal_id=entry.proposal_id,
            eval_id=None,
            outcome="rolled_back",
            target_tier=PackTier.CANDIDATE.value,
            reason=f"recovered_from_interrupted_stage:{entry.stage.value}",
        )
    return restored, staging_cleaned, None


def recover_interrupted_proposals(
    state_dir: Path | str,
    target_dir: Path | str,
    *,
    audit_trail: ProposalAuditTrail | None = None,
) -> RecoveryReport:
    """Recover every proposal killed mid-run without partial application (idempotent)."""
    state_path = Path(state_dir)
    target_path = Path(target_dir)
    journal_dir = state_path / "journal"

    recovered: list[str] = []
    cleaned_staging: list[str] = []
    restored_targets: list[str] = []
    skipped_foreign: list[str] = []

    if journal_dir.exists():
        journal_entries = _load_journal_entries(journal_dir)
        interrupted = [(f, e) for f, e in journal_entries if e.stage in _INTERRUPTED_STAGES]
        # Undo newest first so chained interruptions (B applied on top of A's
        # landed commit) roll back in reverse order and every target ends at
        # the true pre-apply state.
        interrupted.sort(key=lambda item: (item[1].updated_at, item[1].proposal_id), reverse=True)
        for journal_file, entry in interrupted:
            restored, staging_cleaned, owner = _settle_interrupted_entry(
                journal_file,
                entry,
                journal_entries=journal_entries,
                state_path=state_path,
                target_path=target_path,
                audit_trail=audit_trail,
            )
            if owner is not None:
                skipped_foreign.append(entry.target_filename)
                continue
            recovered.append(entry.proposal_id)
            if restored:
                restored_targets.append(entry.target_filename)
            if staging_cleaned:
                cleaned_staging.append(entry.proposal_id)

    # Clean up any stray temp files in target_dir left by a mid-write kill.
    if target_path.exists():
        for orphan in target_path.glob(".*.tmp"):
            orphan.unlink(missing_ok=True)

    return RecoveryReport(
        recovered_proposal_ids=tuple(recovered),
        cleaned_staging_dirs=tuple(cleaned_staging),
        restored_targets=tuple(restored_targets),
        skipped_foreign_targets=tuple(skipped_foreign),
    )
