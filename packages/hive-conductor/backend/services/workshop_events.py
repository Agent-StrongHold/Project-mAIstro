"""Workshop Event Bus, Kanban Auto-Actions, Cross-Lane CI Triage, Quota Pacing & Library Governance.

Implements Slice 2G backend services for ADR-121626-c306 / SPEC-121626-52fd:

- Declarative opt-in automatic action rules (`WorkshopAutoAction`) scoped per
  Workspace (`backlog_status_changed`, `gate_resolved`, `run_paused`) driving
  `spawn_builders_dag`, `salvage_worktree`, or `wake_workspace_agent`.
- `WorkshopEventBus`:
  - Checks Sentinel `APPROVAL_REQUIRED_EFFECTS` via
    `maistro.security.sentinel.approval_effects.check_effect_approval_gate`
    before executing protected actions (never bypassing mandatory HITL gates).
  - Runs `maistro.builders.context.check_admission_holds` before admitting a
    canonical Builders `Run` through `RunStore`, recording explicit holds
    (`dependency_blocked`, `external_pr_overlap`, `surface_overlap`) instead of
    spawning when any hold applies.
  - Invokes the `maistro.builders.worktree_resume` salvage seam on pause/archive
    and emits structured `WORKTREE_RESUME_EVIDENCE_KEY` receipts for the
    Workshop SSE stream (`worktree.salvaged`).
  - Records bounded, workspace-scoped auditable event receipts.
- Shared local read-only projections (ZERO outbound network/GitHub calls):
  - `detect_workspace_trunk_incidents` via `maistro.builders.ci_triage`
  - `collect_workspace_quota_pace` via `maistro.quota.pacing` +
    `maistro.router.scarcity` (strictly advisory, preserving `UNKNOWN != 0%`)
  - `get_workspace_library_status` projecting `ModelPack` trust tiers,
    `ShadowRecorder` agreement stats, and `PromotionLedger` `ActivationStatus`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import stores
from pydantic import BaseModel, ConfigDict, Field
from routes.audit import log_audit

from maistro.builders.ci_triage import (
    CiFailureClass,
    ObservedCiFailure,
    ci_failure_signature,
    classify_cross_lane_failure,
)
from maistro.builders.context import AdmissionHold, check_admission_holds
from maistro.builders.grants import (
    DelegationGrant,
    GrantRejectedError,
    validate_delegation_grant,
)
from maistro.builders.grants import (
    grant_digest as compute_grant_digest,
)
from maistro.builders.local_ci import CheckResult, LocalCiReport
from maistro.builders.packs.refinery import harvest_pack_proposals_from_retros
from maistro.builders.packs.registry import ModelPackRegistry
from maistro.builders.retro import AttemptRetro
from maistro.builders.verifier import VERIFICATION_REPORT_EVIDENCE_KEY
from maistro.builders.worktree_resume import (
    WORKTREE_RESUME_EVIDENCE_KEY,
    SalvageBundle,
    salvage_worktree,
)
from maistro.governance.promotion import ActivationStatus, PromotionLedger
from maistro.governance.shadow import ShadowAgreementStats, ShadowRecorder
from maistro.quota.pacing import QuotaPaceSnapshot, compute_quota_pace
from maistro.router.scarcity import INELIGIBLE_COST, compute_shadow_price
from maistro.runs.model import RunStatus
from maistro.runs.store import RunNotFound
from maistro.security.sentinel.approval_effects import (
    EffectApprovalRecord,
    check_effect_approval_gate,
)
from services import engine as engine_service
from services.dag_run_inspection import list_visible_runs, visible_run_detail
from services.dag_run_store import MAX_RUNS, get_dag_run_store
from services.model_store import JsonStore
from services.workshop_builder import (
    BUILDER_NODE_ID,
    builder_graph,
    builder_provenance,
    grant_verifier,
)
from services.workspace_authority import canonical_workspace_store

logger = logging.getLogger("hive.workshop_events")

WorkshopEventTrigger = Literal["backlog_status_changed", "gate_resolved", "run_paused"]
WorkshopAutoActionKind = Literal["spawn_builders_dag", "salvage_worktree", "wake_workspace_agent"]

AUTO_ACTIONS_STORE = "workshop_auto_actions"
EVENT_RECEIPTS_STORE = "workshop_event_receipts"
MAX_RECEIPTS_PER_WORKSPACE = 200

auto_actions_store: JsonStore = stores.register_json_store(JsonStore(AUTO_ACTIONS_STORE))
event_receipts_store: JsonStore = stores.register_json_store(JsonStore(EVENT_RECEIPTS_STORE))

_ACTIVATION_STATUS_LABELS: dict[ActivationStatus, str] = {
    ActivationStatus.NOT_DECLARED: "not-declared",
    ActivationStatus.CRITERIA_PENDING: "criteria-pending",
    ActivationStatus.ACTIVATED_UNPROVEN: "activated-unproven",
    ActivationStatus.VERIFIED: "verified",
}


class WorkshopAutoAction(BaseModel):
    """Declarative opt-in rule binding a Workshop event to a governed action."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1, max_length=120)
    trigger: WorkshopEventTrigger
    enabled: bool = False
    source_column: str | None = None
    target_column: str | None = None
    action: WorkshopAutoActionKind
    dag_template: str = "builders-verify-and-revise"
    pack_id: str | None = None
    description: str = ""


class WorkshopEventReceipt(BaseModel):
    """Bounded auditable receipt emitted for every processed Workshop Event Bus trigger."""

    model_config = ConfigDict(extra="ignore")

    receipt_id: str
    workspace_id: str
    trigger: WorkshopEventTrigger
    actor: str
    item_id: str | None = None
    run_id: str | None = None
    matched_rule_ids: list[str] = Field(default_factory=list)
    action_taken: str = "none"
    holds: list[dict[str, Any]] = Field(default_factory=list)
    wake_agent: bool = False
    salvage_artifact: dict[str, Any] | None = None
    gate_event: dict[str, Any] | None = None
    recorded_at: str


@dataclass(frozen=True)
class QuotaTelemetryInput:
    """Local advisory quota telemetry sample registered for a Workspace provider."""

    provider: str
    window: str = "hourly"
    unit: str = "tokens"
    source: str = "telemetry"
    cap: float | None = None
    used: float | None = None
    remaining: float | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    stale: bool = False
    unlimited: bool = False
    paygo_anchor: float | None = None
    hot_burn_threshold: float = 1.25


@dataclass(frozen=True)
class ModelPackStatus:
    """Read-only ModelPack trust-tier metadata surfaced in the Workshop Library."""

    pack_id: str
    name: str
    trust_tier: Literal["verified", "inferred"] = "inferred"
    source: str = "catalog"
    updated_at: str = ""


@dataclass
class _WorkspaceLibrarySources:
    model_packs: list[ModelPackStatus]
    pack_registry: ModelPackRegistry | None = None
    attempt_retros: tuple[AttemptRetro, ...] = ()
    permission_denies: int = 0
    compaction_events: int = 0
    shadow_recorder: ShadowRecorder | None = None
    shadow_points: tuple[str, ...] = ()
    promotion_ledger: PromotionLedger | None = None


_quota_telemetry_by_workspace: dict[str, list[QuotaTelemetryInput]] = {}
_library_sources_by_workspace: dict[str, _WorkspaceLibrarySources] = {}


def _now() -> datetime:
    return datetime.now(UTC)


def _optional_run_store() -> Any | None:
    try:
        engine = engine_service.get_engine()
    except RuntimeError:
        return None
    return getattr(engine, "run_store", None)


def _serialize_hold(hold: AdmissionHold) -> dict[str, Any]:
    return {
        "kind": hold.kind.value,
        "reason": hold.reason,
        "blocking_refs": list(hold.blocking_refs),
    }


def _rule_matches(
    rule: WorkshopAutoAction,
    *,
    trigger: WorkshopEventTrigger,
    source_column: str | None,
    target_column: str | None,
) -> bool:
    if not rule.enabled or rule.trigger != trigger:
        return False
    if rule.source_column is not None and rule.source_column != source_column:
        return False
    return not (rule.target_column is not None and rule.target_column != target_column)


def _resolve_issue_number(item_id: str | None, explicit: int | None) -> int:
    if explicit is not None and explicit > 0:
        return explicit
    if item_id:
        digits = "".join(ch for ch in item_id if ch.isdigit())
        if digits:
            parsed = int(digits[:9])
            if parsed > 0:
                return parsed
    return 1


async def _admit_canonical_builders_run(
    *,
    workspace_id: str,
    actor: str,
    dag_template: str,
    item_id: str | None,
    declared_surfaces: Sequence[str],
    issue_number: int,
) -> str | None:
    """Admit a canonical Run via RunStore (never creating a shadow run store)."""
    # SECURITY-REVIEW: Canonical Run admission goes strictly through RunStore
    # bound to the caller's already-authorized Workspace and Root Project.
    run_store = _optional_run_store()
    if run_store is None:
        return None

    ws_store = await canonical_workspace_store()
    root_project = await ws_store.project_store.root_for_workspace(workspace_id)
    # One node the Builder worker claims and runs (`services.workshop_builder`).
    # The provenance is what makes the Run that worker's: a Run without it is
    # never picked up, whatever its Graph looks like.
    graph = builder_graph(
        workspace_id=workspace_id,
        project_id=root_project.project_id,
        name=dag_template or "builders-verify-and-revise",
        item_id=item_id,
        issue_number=issue_number,
        declared_surfaces=list(declared_surfaces),
    )
    run = await run_store.create_run(
        graph, actor_principal_id=actor, provenance=builder_provenance(item_id)
    )
    await run_store.transition_run(run.run_id, RunStatus.QUEUED)

    # Mirror read-only projection so Workshop UI surfaces observe the newly admitted Run.
    proj = get_dag_run_store()
    await proj.start_run(
        run_id=run.run_id,
        canonical_run_id=run.run_id,
        workspace_id=workspace_id,
        dag_id=dag_template,
    )
    await proj.append_event(
        run.run_id,
        event_type="workshop.auto_action.spawned",
        role="orchestrator",
        capability="builders.spawn",
        payload={
            "node_id": BUILDER_NODE_ID,
            "item_id": item_id,
            "issue_number": issue_number,
            "declared_surfaces": list(declared_surfaces),
            "dag_template": dag_template,
        },
    )
    return str(run.run_id)


def _execute_salvage_hook(
    *,
    run_id: str | None,
    item_id: str | None,
    branch: str | None,
    worktree_path: Path | None,
    salvage_artifact_dir: Path | None,
    salvage_fn: Callable[[Path, Path], SalvageBundle] | None,
) -> dict[str, Any]:
    """Invoke the worktree salvage seam and return a canonical provenance payload."""
    # SECURITY-REVIEW: Filesystem salvage paths are accepted only from trusted
    # internal callers (never raw HTTP fields) and delegated to `salvage_worktree`,
    # which rejects symlinks and path escapes fail-closed.
    now_iso = _now().isoformat()
    if worktree_path is not None and salvage_artifact_dir is not None:
        runner = salvage_fn or salvage_worktree
        bundle = runner(worktree_path, salvage_artifact_dir)
        return {
            "evidence_key": WORKTREE_RESUME_EVIDENCE_KEY,
            "run_id": run_id,
            "item_id": item_id,
            "branch": branch or "",
            "source": "quarantine_salvage",
            "tree_digest": bundle.tree_digest,
            "patch_path": str(bundle.patch_path),
            "untracked_archive_path": str(bundle.untracked_archive_path),
            "files_salvaged": list(bundle.files_salvaged),
            "conflicts": [],
            "warning": "",
            "salvaged_at": bundle.created_at.isoformat(),
        }
    return {
        "evidence_key": WORKTREE_RESUME_EVIDENCE_KEY,
        "run_id": run_id,
        "item_id": item_id,
        "branch": branch or "",
        "source": "salvage_hook_recorded",
        "tree_digest": "",
        "patch_path": "",
        "untracked_archive_path": "",
        "files_salvaged": [],
        "conflicts": [],
        "warning": "No local worktree path attached; salvage intent recorded for worker handoff.",
        "salvaged_at": now_iso,
    }


class WorkshopEventBus:
    """Workspace-scoped declarative event bus for Workshop automatic actions.

    M1 product-local projection: Event

    Evaluates workspace-local declarative auto-action rules over projected
    Workshop event payloads; canonical Event persistence lives in
    ``maistro.events``.
    """

    def list_auto_actions(self, workspace_id: str) -> list[WorkshopAutoAction]:
        raw = auto_actions_store.get(workspace_id)
        if not isinstance(raw, list):
            return []
        rules: list[WorkshopAutoAction] = []
        for entry in raw:
            if isinstance(entry, Mapping):
                rules.append(WorkshopAutoAction.model_validate(entry))
        return rules

    def set_auto_actions(
        self,
        workspace_id: str,
        rules: Sequence[WorkshopAutoAction],
    ) -> list[WorkshopAutoAction]:
        seen: set[str] = set()
        validated: list[WorkshopAutoAction] = []
        for rule in rules:
            if rule.rule_id in seen:
                raise ValueError(f"duplicate auto-action rule_id: {rule.rule_id!r}")
            seen.add(rule.rule_id)
            validated.append(rule)
        auto_actions_store[workspace_id] = [r.model_dump(mode="json") for r in validated]
        return validated

    def list_receipts(self, workspace_id: str, *, limit: int = 50) -> list[WorkshopEventReceipt]:
        raw = event_receipts_store.get(workspace_id)
        if not isinstance(raw, list):
            return []
        bounded = raw[-max(1, min(limit, MAX_RECEIPTS_PER_WORKSPACE)) :]
        return [
            WorkshopEventReceipt.model_validate(entry)
            for entry in reversed(bounded)
            if isinstance(entry, Mapping)
        ]

    def _record_receipt(self, receipt: WorkshopEventReceipt) -> WorkshopEventReceipt:
        raw = event_receipts_store.get(receipt.workspace_id)
        rows = list(raw) if isinstance(raw, list) else []
        rows.append(receipt.model_dump(mode="json"))
        if len(rows) > MAX_RECEIPTS_PER_WORKSPACE:
            rows = rows[-MAX_RECEIPTS_PER_WORKSPACE:]
        event_receipts_store[receipt.workspace_id] = rows
        log_audit(
            f"workshop.event.{receipt.trigger}",
            receipt.actor,
            target=receipt.item_id or receipt.run_id or receipt.workspace_id,
            detail={
                "workspace_id": receipt.workspace_id,
                "action_taken": receipt.action_taken,
                "matched_rule_ids": receipt.matched_rule_ids,
                "holds_count": len(receipt.holds),
                "run_id": receipt.run_id,
                "wake_agent": receipt.wake_agent,
            },
        )
        return receipt

    async def emit(
        self,
        workspace_id: str,
        *,
        trigger: WorkshopEventTrigger,
        actor: str,
        item_id: str | None = None,
        source_column: str | None = None,
        target_column: str | None = None,
        run_id: str | None = None,
        issue_number: int | None = None,
        declared_dependencies: Sequence[int] = (),
        closed_issue_numbers: Sequence[int] = (),
        declared_surfaces: Sequence[str] = (),
        open_prs: Sequence[Mapping[str, Any]] = (),
        autonomy_mode: str = "human-review-required",
        effect_class: str | None = None,
        approval_record: EffectApprovalRecord | Mapping[str, Any] | None = None,
        grant_digest: str | None = None,
        delegation_grant: DelegationGrant | Mapping[str, Any] | None = None,
        branch: str | None = None,
        worktree_path: Path | None = None,
        salvage_artifact_dir: Path | None = None,
        salvage_fn: Callable[[Path, Path], SalvageBundle] | None = None,
    ) -> WorkshopEventReceipt:
        """Evaluate matching Workspace auto-actions and execute through governed seams."""
        recorded_at = _now().isoformat()
        matched = [
            rule
            for rule in self.list_auto_actions(workspace_id)
            if _rule_matches(
                rule,
                trigger=trigger,
                source_column=source_column,
                target_column=target_column,
            )
        ]

        if not matched:
            return self._record_receipt(
                WorkshopEventReceipt(
                    receipt_id=str(uuid4()),
                    workspace_id=workspace_id,
                    trigger=trigger,
                    actor=actor,
                    item_id=item_id,
                    run_id=run_id,
                    matched_rule_ids=[],
                    action_taken="none",
                    recorded_at=recorded_at,
                )
            )

        matched_ids = [rule.rule_id for rule in matched]

        # SECURITY-REVIEW: Validate scoped DelegationGrant fail-closed when
        # attached so expired/forged grants can never authorize automatic actions.
        resolved_grant_digest = grant_digest
        if delegation_grant is not None:
            try:
                validated_grant = validate_delegation_grant(
                    delegation_grant, now=_now(), signature_verifier=grant_verifier()
                )
            except GrantRejectedError as exc:
                return self._record_receipt(
                    WorkshopEventReceipt(
                        receipt_id=str(uuid4()),
                        workspace_id=workspace_id,
                        trigger=trigger,
                        actor=actor,
                        item_id=item_id,
                        run_id=run_id,
                        matched_rule_ids=matched_ids,
                        action_taken="grant_denied",
                        gate_event={
                            "event": "gate.queued",
                            "reason": str(exc),
                        },
                        recorded_at=recorded_at,
                    )
                )
            resolved_grant_digest = compute_grant_digest(validated_grant)

        # SECURITY-REVIEW: Mandatory Sentinel approval gate check runs before any
        # automatic action executes so auto-actions can never bypass
        # APPROVAL_REQUIRED_EFFECTS even when autonomy_mode="autonomous".
        if effect_class is not None and effect_class.strip():
            decision = check_effect_approval_gate(
                effect_class,
                approval_record=approval_record,
                autonomy_mode=autonomy_mode,
                run_id=run_id,
                grant_digest=resolved_grant_digest,
            )
            if not decision.allowed:
                return self._record_receipt(
                    WorkshopEventReceipt(
                        receipt_id=str(uuid4()),
                        workspace_id=workspace_id,
                        trigger=trigger,
                        actor=actor,
                        item_id=item_id,
                        run_id=run_id,
                        matched_rule_ids=matched_ids,
                        action_taken="approval_required",
                        gate_event=decision.gate_event,
                        recorded_at=recorded_at,
                    )
                )

        primary = matched[0]
        if primary.action == "spawn_builders_dag":
            return await self._handle_spawn(
                workspace_id=workspace_id,
                trigger=trigger,
                actor=actor,
                rule=primary,
                matched_ids=matched_ids,
                item_id=item_id,
                issue_number=issue_number,
                declared_dependencies=declared_dependencies,
                closed_issue_numbers=closed_issue_numbers,
                declared_surfaces=declared_surfaces,
                open_prs=open_prs,
                recorded_at=recorded_at,
            )

        if primary.action == "salvage_worktree":
            artifact = _execute_salvage_hook(
                run_id=run_id,
                item_id=item_id,
                branch=branch,
                worktree_path=worktree_path,
                salvage_artifact_dir=salvage_artifact_dir,
                salvage_fn=salvage_fn,
            )
            return self._record_receipt(
                WorkshopEventReceipt(
                    receipt_id=str(uuid4()),
                    workspace_id=workspace_id,
                    trigger=trigger,
                    actor=actor,
                    item_id=item_id,
                    run_id=run_id,
                    matched_rule_ids=matched_ids,
                    action_taken="salvage_worktree",
                    salvage_artifact=artifact,
                    recorded_at=recorded_at,
                )
            )

        return self._record_receipt(
            WorkshopEventReceipt(
                receipt_id=str(uuid4()),
                workspace_id=workspace_id,
                trigger=trigger,
                actor=actor,
                item_id=item_id,
                run_id=run_id,
                matched_rule_ids=matched_ids,
                action_taken="wake_workspace_agent",
                wake_agent=True,
                recorded_at=recorded_at,
            )
        )

    async def _handle_spawn(
        self,
        *,
        workspace_id: str,
        trigger: WorkshopEventTrigger,
        actor: str,
        rule: WorkshopAutoAction,
        matched_ids: list[str],
        item_id: str | None,
        issue_number: int | None,
        declared_dependencies: Sequence[int],
        closed_issue_numbers: Sequence[int],
        declared_surfaces: Sequence[str],
        open_prs: Sequence[Mapping[str, Any]],
        recorded_at: str,
    ) -> WorkshopEventReceipt:
        visible = [
            run
            for run in await list_visible_runs(actor, limit=MAX_RUNS)
            if str(run.get("workspace_id") or "") == workspace_id
        ]
        active_runs: list[dict[str, Any]] = []
        for run in visible:
            run_id_str = str(run.get("id") or "")
            status_str = str(run.get("status") or "running")
            surfaces = list(run.get("declared_surfaces") or run.get("surfaces") or ())
            detail = (
                await visible_run_detail(actor, run_id_str)
                if run_id_str
                and status_str.lower()
                not in {"completed", "succeeded", "failed", "cancelled", "canceled", "aborted"}
                else None
            )
            raw_events = (detail or run).get("events")
            issue_num = run.get("issue_number")
            if isinstance(raw_events, list):
                for ev in raw_events:
                    if not isinstance(ev, Mapping):
                        continue
                    payload = ev.get("payload") if isinstance(ev.get("payload"), Mapping) else ev
                    ev_surfaces = payload.get("declared_surfaces") or payload.get("surfaces")
                    if isinstance(ev_surfaces, list):
                        surfaces.extend(str(s) for s in ev_surfaces)
                    if issue_num is None and isinstance(payload.get("issue_number"), int):
                        issue_num = payload.get("issue_number")
            active_runs.append(
                {
                    "run_id": run_id_str,
                    "status": status_str,
                    "issue_number": issue_num,
                    "declared_surfaces": surfaces,
                }
            )

        resolved_issue = _resolve_issue_number(item_id, issue_number)
        holds = check_admission_holds(
            issue_number=resolved_issue,
            declared_dependencies=declared_dependencies,
            closed_issue_numbers=closed_issue_numbers,
            declared_surfaces=declared_surfaces,
            active_runs=active_runs,
            open_prs=open_prs,
        )
        if holds:
            return self._record_receipt(
                WorkshopEventReceipt(
                    receipt_id=str(uuid4()),
                    workspace_id=workspace_id,
                    trigger=trigger,
                    actor=actor,
                    item_id=item_id,
                    run_id=None,
                    matched_rule_ids=matched_ids,
                    action_taken="held",
                    holds=[_serialize_hold(h) for h in holds],
                    wake_agent=False,
                    recorded_at=recorded_at,
                )
            )

        admitted_run_id = await _admit_canonical_builders_run(
            workspace_id=workspace_id,
            actor=actor,
            dag_template=rule.dag_template,
            item_id=item_id,
            declared_surfaces=declared_surfaces,
            issue_number=resolved_issue,
        )
        if admitted_run_id is None:
            return self._record_receipt(
                WorkshopEventReceipt(
                    receipt_id=str(uuid4()),
                    workspace_id=workspace_id,
                    trigger=trigger,
                    actor=actor,
                    item_id=item_id,
                    run_id=None,
                    matched_rule_ids=matched_ids,
                    action_taken="canonical_spine_unavailable",
                    wake_agent=False,
                    recorded_at=recorded_at,
                )
            )

        return self._record_receipt(
            WorkshopEventReceipt(
                receipt_id=str(uuid4()),
                workspace_id=workspace_id,
                trigger=trigger,
                actor=actor,
                item_id=item_id,
                run_id=admitted_run_id,
                matched_rule_ids=matched_ids,
                action_taken="spawn_builders_dag",
                wake_agent=False,
                recorded_at=recorded_at,
            )
        )


default_workshop_event_bus = WorkshopEventBus()


# ── Shared Local Projections (Cross-Lane CI Triage, Quota Pacing, Library) ──


def _parse_iso_dt(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return fallback
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return fallback


def _extend_ci_strings(findings: list[str], raw: Any) -> None:
    if isinstance(raw, list):
        findings.extend(str(item) for item in raw if isinstance(item, str) and item.strip())
    elif isinstance(raw, str) and raw.strip():
        findings.append(raw)


def _extract_attempt_ci_findings(att: Any) -> list[str]:
    findings: list[str] = []
    if isinstance(att.error, str) and att.error.strip():
        findings.append(att.error)
    result = att.result if isinstance(att.result, Mapping) else {}
    meta = result.get("metadata") if isinstance(result, Mapping) else None
    if not isinstance(meta, Mapping):
        return findings
    _extend_ci_strings(findings, meta.get("ci_findings"))
    vrep = meta.get(VERIFICATION_REPORT_EVIDENCE_KEY)
    if isinstance(vrep, Mapping):
        for entry in vrep.get("findings") or ():
            if isinstance(entry, str) and entry.strip():
                findings.append(entry)
            elif isinstance(entry, Mapping) and entry.get("message"):
                findings.append(str(entry["message"]))
    return findings


async def _collect_run_ci_findings(
    run_summary: Mapping[str, Any],
    run_store: Any | None,
) -> list[str]:
    findings: list[str] = []
    _extend_ci_strings(findings, run_summary.get("ci_findings"))
    _extend_ci_strings(findings, run_summary.get("error"))
    if run_store is None:
        return findings
    canonical_id = str(run_summary.get("canonical_run_id") or run_summary.get("id") or "")
    if not canonical_id:
        return findings
    try:
        node_runs = await run_store.list_node_runs(canonical_id)
    except RunNotFound:
        return findings
    for nr in node_runs:
        for att in await run_store.list_attempts(nr.node_run_id):
            findings.extend(_extract_attempt_ci_findings(att))
    return findings


async def detect_workspace_trunk_incidents(
    visible_runs: Sequence[Mapping[str, Any]],
    run_store: Any | None = None,
    *,
    now: datetime | None = None,
    lookback_s: float = 3600.0,
    shared_lane_threshold: int = 2,
) -> list[dict[str, Any]]:
    """Group cross-lane CI failures across one Workspace's visible Runs (zero network)."""
    moment = now or _now()
    observations: list[ObservedCiFailure] = []
    run_ids_by_signature: dict[str, set[str]] = {}

    for summary in visible_runs:
        run_id = str(summary.get("id") or "")
        if not run_id:
            continue
        findings = await _collect_run_ci_findings(summary, run_store)
        if not findings:
            continue
        signature = ci_failure_signature(findings)
        if not signature:
            continue
        observed_at = _parse_iso_dt(
            summary.get("finished_at") or summary.get("started_at"),
            fallback=moment,
        )
        observations.append(
            ObservedCiFailure(
                run_id=run_id,
                signature=signature,
                observed_at=observed_at,
                lane=run_id,
            )
        )
        run_ids_by_signature.setdefault(signature, set()).add(run_id)

    incidents: list[dict[str, Any]] = []
    for signature in sorted(run_ids_by_signature):
        verdict = classify_cross_lane_failure(
            signature,
            observations,
            lookback_s=lookback_s,
            shared_lane_threshold=shared_lane_threshold,
            now=moment,
        )
        if verdict.classification is not CiFailureClass.TRUNK_INCIDENT:
            continue
        affected_run_ids = sorted(run_ids_by_signature[signature])
        is_advisory = bool(
            verdict.stream_event and verdict.stream_event.get("is_dependency_advisory")
        )
        incidents.append(
            {
                "signature": signature,
                "affected_run_ids": affected_run_ids,
                "affected_lanes": list(verdict.affected_lanes),
                "lane_count": len(affected_run_ids),
                "classification": verdict.classification.value,
                "is_dependency_advisory": is_advisory,
                "why": verdict.reason,
                "actions": ["pause_affected", "resume_when_green"],
                "detected_at": moment.isoformat(),
            }
        )
    return incidents


def set_workspace_quota_telemetry(
    workspace_id: str,
    entries: Sequence[QuotaTelemetryInput],
) -> None:
    """Register local advisory quota telemetry inputs for one Workspace (no network)."""
    _quota_telemetry_by_workspace[workspace_id] = list(entries)


def collect_workspace_quota_pace(
    workspace_id: str,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Compute advisory quota pacing & shadow-price snapshots (UNKNOWN != 0%)."""
    moment = now or _now()
    inputs = _quota_telemetry_by_workspace.get(workspace_id)
    if not inputs:
        # Honest UNKNOWN telemetry when no provider sample is present — NEVER 0%.
        unknown = compute_quota_pace(
            provider="workspace-default",
            window="hourly",
            source="absent",
            stale=True,
            now=moment,
        )
        return [
            {
                **unknown.to_stream_event(),
                "shadow_price": None,
                "paygo_anchor": None,
            }
        ]

    projected: list[dict[str, Any]] = []
    for sample in inputs:
        snap: QuotaPaceSnapshot = compute_quota_pace(
            provider=sample.provider,
            window=sample.window,
            unit=sample.unit,
            source=sample.source,
            cap=sample.cap,
            used=sample.used,
            remaining=sample.remaining,
            window_start=sample.window_start,
            window_end=sample.window_end,
            now=moment,
            stale=sample.stale,
            unlimited=sample.unlimited,
            hot_burn_threshold=sample.hot_burn_threshold,
            advisory_only=True,
        )
        shadow_price: float | None = None
        if (
            sample.paygo_anchor is not None
            and snap.remaining is not None
            and snap.cap is not None
            and snap.cap > 0
            and sample.window_start is not None
            and sample.window_end is not None
            and not sample.stale
        ):
            total_s = (sample.window_end - sample.window_start).total_seconds()
            rem_s = max(0.0, (sample.window_end - moment).total_seconds())
            if total_s > 0:
                price = compute_shadow_price(
                    sample.paygo_anchor,
                    rem_s / total_s,
                    snap.remaining / snap.cap,
                )
                shadow_price = None if price == INELIGIBLE_COST else round(price, 6)
        projected.append(
            {
                **snap.to_stream_event(),
                "shadow_price": shadow_price,
                "paygo_anchor": sample.paygo_anchor,
            }
        )
    return projected


def set_workspace_library_sources(
    workspace_id: str,
    *,
    model_packs: Sequence[ModelPackStatus] = (),
    pack_registry: ModelPackRegistry | None = None,
    attempt_retros: Sequence[AttemptRetro] = (),
    permission_denies: int = 0,
    compaction_events: int = 0,
    shadow_recorder: ShadowRecorder | None = None,
    shadow_points: Sequence[str] = (),
    promotion_ledger: PromotionLedger | None = None,
) -> None:
    """Attach read-only governance telemetry sources for a Workspace Library view."""
    _library_sources_by_workspace[workspace_id] = _WorkspaceLibrarySources(
        model_packs=list(model_packs),
        pack_registry=pack_registry,
        attempt_retros=tuple(attempt_retros),
        permission_denies=max(0, int(permission_denies)),
        compaction_events=max(0, int(compaction_events)),
        shadow_recorder=shadow_recorder,
        shadow_points=tuple(shadow_points),
        promotion_ledger=promotion_ledger,
    )


def _project_library_model_packs(sources: _WorkspaceLibrarySources) -> list[dict[str, Any]]:
    packs_by_id: dict[str, dict[str, Any]] = {
        pack.pack_id: {
            "pack_id": pack.pack_id,
            "name": pack.name,
            "trust_tier": pack.trust_tier,
            "source": pack.source,
            "updated_at": pack.updated_at,
        }
        for pack in sources.model_packs
    }
    if sources.pack_registry is not None:
        for profile in sources.pack_registry.list_active():
            packs_by_id[profile.pack_id] = {
                "pack_id": profile.pack_id,
                "name": profile.pack_id,
                "trust_tier": profile.trust.value,
                "source": "pack_registry",
                "updated_at": "",
            }
    return [packs_by_id[key] for key in sorted(packs_by_id)]


def _project_library_shadow_rows(
    sources: _WorkspaceLibrarySources,
    *,
    moment: datetime,
) -> tuple[list[dict[str, Any]], list[ShadowAgreementStats]]:
    if sources.shadow_recorder is None:
        return [], []
    points = list(sources.shadow_points) or sorted(
        {sample.point for sample in sources.shadow_recorder.samples()}
    )
    shadow_rows: list[dict[str, Any]] = []
    shadow_stats_list: list[ShadowAgreementStats] = []
    for point in points:
        stats = sources.shadow_recorder.agreement_stats(point, now=moment)
        shadow_stats_list.append(stats)
        shadow_rows.append(
            {
                "point": stats.point,
                "total": stats.total,
                "agree": stats.agree,
                "rate": stats.rate,
                "agreement_pct": round(stats.rate * 100.0, 2),
                "candidate_errors": stats.candidate_errors,
                "ready_for_cutover": stats.ready_for_cutover,
            }
        )
    return shadow_rows, shadow_stats_list


def _harvest_library_pack_proposals(
    sources: _WorkspaceLibrarySources,
    *,
    packs: Sequence[Mapping[str, Any]],
    shadow_stats: Sequence[ShadowAgreementStats],
) -> list[dict[str, Any]]:
    # SECURITY-REVIEW: Harvested proposals are strictly read-only candidates;
    # promotion/activation always requires an explicit PromotionApproval.
    has_refinery_input = bool(
        sources.attempt_retros
        or sources.permission_denies > 0
        or sources.compaction_events > 0
        or any(max(max(0, s.total - s.agree), max(0, s.candidate_errors)) > 0 for s in shadow_stats)
    )
    if not has_refinery_input:
        return []
    proposal_pack_ids = [str(pack["pack_id"]) for pack in packs] or ["workspace-default"]
    return [
        {
            "pack_id": prop.pack_id,
            "diff": prop.diff,
            "derived_from": list(prop.derived_from),
            "requires_approval": True,
        }
        for target_pack_id in proposal_pack_ids
        for prop in harvest_pack_proposals_from_retros(
            sources.attempt_retros,
            pack_id=target_pack_id,
            permission_denies=sources.permission_denies,
            compaction_events=sources.compaction_events,
            shadow_stats=shadow_stats,
        )
    ]


def _project_library_promotions(sources: _WorkspaceLibrarySources) -> list[dict[str, Any]]:
    effective_ledger = sources.promotion_ledger
    if effective_ledger is None and sources.pack_registry is not None:
        effective_ledger = sources.pack_registry.promotion_ledger
    if effective_ledger is None:
        return []
    promotions: list[dict[str, Any]] = []
    for record in effective_ledger.records():
        status = effective_ledger.activation_status(record.record_id)
        receipts = effective_ledger.activation_receipts(record.record_id)
        promotions.append(
            {
                "record_id": record.record_id,
                "scope": record.scope.value,
                "subject": record.subject,
                "new_version": record.new_version,
                "activation_criteria": list(record.activation_criteria),
                "activation_status": _ACTIVATION_STATUS_LABELS[status],
                "raw_activation_status": status.value,
                "receipts_count": len(receipts),
                "promoted_at": record.promoted_at.isoformat(),
            }
        )
    return promotions


def get_workspace_library_status(
    workspace_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return read-only ModelPack trust tiers, harvested proposals, shadow stats, and activation proof."""
    moment = now or _now()
    sources = _library_sources_by_workspace.get(workspace_id)
    if sources is None:
        return {
            "workspace_id": workspace_id,
            "model_packs": [],
            "pack_proposals": [],
            "shadow_agreement": [],
            "promotions": [],
            "computed_at": moment.isoformat(),
        }

    packs = _project_library_model_packs(sources)
    shadow_rows, shadow_stats_list = _project_library_shadow_rows(sources, moment=moment)
    pack_proposals = _harvest_library_pack_proposals(
        sources, packs=packs, shadow_stats=shadow_stats_list
    )
    promotions = _project_library_promotions(sources)
    return {
        "workspace_id": workspace_id,
        "model_packs": packs,
        "pack_proposals": pack_proposals,
        "shadow_agreement": shadow_rows,
        "promotions": promotions,
        "computed_at": moment.isoformat(),
    }


def serialize_local_ci_checks(raw_checks: Any) -> list[dict[str, Any]]:
    """Normalize local ci-check-map results into allowlisted Workshop stream rows."""
    if isinstance(raw_checks, LocalCiReport):
        entries: Sequence[Any] = raw_checks.results
    elif isinstance(raw_checks, Sequence) and not isinstance(raw_checks, (str, bytes)):
        entries = raw_checks
    else:
        return []

    rows: list[dict[str, Any]] = []
    for entry in entries:
        if isinstance(entry, CheckResult):
            rows.append(
                {
                    "name": entry.name,
                    "status": entry.status,
                    "duration_s": round(entry.duration_s, 3),
                    "returncode": entry.returncode,
                    "message": entry.message,
                }
            )
        elif isinstance(entry, Mapping):
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            rows.append(
                {
                    "name": name,
                    "status": str(entry.get("status") or "fail"),
                    "duration_s": entry.get("duration_s"),
                    "returncode": entry.get("returncode"),
                    "message": str(entry.get("message") or ""),
                    "reason": str(entry.get("reason") or ""),
                }
            )
    return rows


def reset_workshop_events_for_tests() -> None:
    """Clear in-memory Event Bus, quota telemetry, and library governance state between tests."""
    auto_actions_store._data.clear()
    event_receipts_store._data.clear()
    _quota_telemetry_by_workspace.clear()
    _library_sources_by_workspace.clear()
