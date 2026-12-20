"""Personal Eisenhower priority projection on Workspace Home (#2807).

Projects authorized Attention, Goal, Backlog, and adaptive suggestion items in
the active Workspace onto a 2x2 Eisenhower matrix without replacing or
duplicating the durable Attention/Waiting authority (#1049).

Invariants enforced here:

- **No second inbox:** Every item is read live from its owning canonical
  service (`services.attention`, `services.goal_inspection`, `services.backlog`,
  `services.home_projections`) and carries its canonical ids and live
  `source_revision`.
- **Personal preferences only:** Overrides, snoozes, and widget visibility are
  keyed by `(user_id, workspace_id)` in one durable `JsonStore` registered via
  `stores.register_json_store`. Two members of the same Workspace keep
  independent personal priorities over identical canonical facts.
- **Authority & ordering preserved:** `#1049` priority classes
  (`severity -> time_sensitive -> blocking -> queued -> follow_up -> proactive`)
  govern ordering and critical escalation. Critical items (`severity`,
  `time_sensitive`, `blocking`) remain visible above the matrix even after a
  personal quadrant move or when the matrix widget is hidden.
- **No silent mutations:** Moving an item to a quadrant never delegates,
  dismisses, snoozes, or changes a deadline. Dismissing a suggestion never
  writes a priority preference. Snoozing never answers or settles HITL.
- **Severity breaks through snooze:** An item snoozed while `queued` or
  `proactive` resurfaces in critical escalation if its canonical priority class
  escalates to `severity` (or to `time_sensitive` from a lower tier).
- **Honest unknowns & outages:** Urgency and importance distinguish `"unknown"`
  from `"low"`. An unavailable source reports `status="unavailable"` with its
  `synced_at` timestamp instead of fabricating zero.
- **Fail-closed authorization:** Workspace membership and Project scope are
  rechecked on every read and write before aggregation, ranking, summarizing,
  or drill-down.
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import stores
from pydantic import BaseModel, ConfigDict, Field

from maistro.projects.scope import Project, ProjectNotFound, ProjectScopeDenied
from services import (
    attention as attention_service,
)
from services import (
    backlog as backlog_service,
)
from services import (
    dag_agents,
    goal_inspection,
    home_projections,
    project_authority,
    workspace_authority,
)
from services.home_projections import WorkspaceNotVisible
from services.model_store import JsonStore

logger = logging.getLogger("hive.home.eisenhower")

Quadrant = Literal["decide_now", "schedule", "delegate", "defer"]
AxisLevel = Literal["high", "low", "unknown"]
ConfidenceLevel = Literal["high", "medium", "low"]
PriorityClass = Literal[
    "severity",
    "time_sensitive",
    "blocking",
    "queued",
    "follow_up",
    "proactive",
]
InterruptionTier = Literal["blocking", "popup", "queued", "waiting"]
OverrideScope = Literal["item", "preference"]
ViewMode = Literal["matrix", "list"]
ProjectionState = Literal["ready", "empty", "no_authorized_projects", "degraded"]

QUADRANTS: tuple[Quadrant, ...] = ("decide_now", "schedule", "delegate", "defer")

CRITICAL_CLASSES: frozenset[str] = frozenset({"severity", "time_sensitive", "blocking"})

_CLASS_RANK: dict[str, int] = {
    name: idx for idx, name in enumerate(attention_service.ATTENTION_CLASSES)
}
_INTERRUPTION_TIERS: frozenset[str] = frozenset({"blocking", "popup", "queued", "waiting"})

_URGENCY_HORIZON = attention_service.DEFAULT_TIME_SENSITIVE_HORIZON

ORDERING_POLICY = (
    "Preserves canonical Attention tiers (severity -> time-sensitive -> blocking -> "
    "queued -> follow-up -> proactive) with deterministic deadline and canonical ID "
    "tie-breaking. Quadrants are personal projections only; critical Attention items "
    "stay visible above the matrix even after a preference edit or when the matrix is hidden."
)

PREFERENCES_STORE = "home_eisenhower_preferences"

#: Durable per-principal personal priority preferences, owned by this module
#: (not `stores.py`) and wired centrally via `stores.register_json_store`.
preferences_store: JsonStore = stores.register_json_store(JsonStore(PREFERENCES_STORE))

_pref_lock = threading.RLock()
_last_synced: dict[tuple[str, str], str] = {}

_HITL_APPROVAL_REASONS = frozenset({"awaiting_human_approval", "awaiting_human_review"})
_SUGGESTION_KINDS = frozenset({"optimizer_proposal", "discovery_item", "evolve_pack_promotion"})
_KIND_ACTION_VERBS: dict[str, str] = {
    "stacked_run_decision": "Decide stack",
    "failed_run": "Inspect failure",
    "optimizer_proposal": "Evaluate",
    "evolve_pack_promotion": "Evaluate",
    "agent_message": "Review alert",
}
_HITL_PAUSE_VERBS: dict[str, str] = {
    "awaiting_human_approval": "Approve",
    "awaiting_human_review": "Review",
}
_GOAL_PRIORITY_BY_DISPOSITION: dict[str, PriorityClass] = {
    "blocked": "blocking",
    "waiting_human": "queued",
}
_ACTIVE_GOAL_DISPOSITIONS = frozenset({"blocked", "waiting_human", "active"})
_RUN_BLOCKED_STATUSES = frozenset({"failed", "timed_out"})
_RUN_ACTIVE_STATUSES = frozenset({"created", "queued", "running", "paused"})
_BINDABLE_SUGGESTION_TYPES = frozenset({"backlog_item", "run", "goal"})


class EisenhowerConflictError(Exception):
    """Raised when an override or snooze targets a stale or already-settled item."""

    def __init__(
        self,
        code: Literal["stale_revision", "item_gone_or_answered"],
        message: str,
        *,
        current_revision: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.current_revision = current_revision


class ProjectNotAuthorizedError(LookupError):
    """The requested Project is unknown, foreign, or not visible to the caller."""


# ---------------------------------------------------------------------------
# Typed projection contract (AC1 — exported to OpenAPI / types.gen.ts)
# ---------------------------------------------------------------------------


class AuthorizedProjectRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    project_name: str
    workspace_id: str


class AuthorizedProjectSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    project_name: str
    workspace_id: str
    parent_project_id: str | None = None
    item_count: int = 0
    critical_count: int = 0


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    ref_id: str
    label: str
    value: str


class AxisAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: AxisLevel
    confidence: ConfidenceLevel
    summary: str
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)


class OverrideProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quadrant: Quadrant
    scope: OverrideScope
    reason: str
    recorded_at: str
    recorded_revision: str
    rule_key: str | None = None
    stale_against_source: bool = False


class ItemFreshness(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    synced_at: str | None = None
    status: Literal["ok", "unavailable"] = "ok"
    stale: bool = False


class EisenhowerItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    source_kind: str
    source_id: str
    resource_type: str
    resource_id: str
    project_ref: AuthorizedProjectRef
    source_revision: str
    priority_class: PriorityClass
    interruption: InterruptionTier
    action_verb: str
    title: str
    consequence_of_waiting: str
    due_at: str | None = None
    affected_work: str
    who_can_act: str
    urgency: AxisAssessment
    importance: AxisAssessment
    computed_quadrant: Quadrant
    quadrant: Quadrant
    why: str
    promotion_reason: str | None = None
    permitted_actions: list[str] = Field(default_factory=list)
    override_provenance: OverrideProvenance | None = None
    freshness: ItemFreshness
    critical_escalation: bool = False
    snoozed: bool = False
    escalation_broke_snooze: bool = False
    is_suggestion: bool = False
    href: str
    answer_href: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class SourceFreshness(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    status: Literal["ok", "partial", "unavailable"]
    synced_at: str | None = None
    reason: str | None = None


class GoalOutcomeGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_id: str
    title: str
    project_ref: AuthorizedProjectRef
    disposition: str
    run_count: int
    settled_count: int
    blocked_count: int
    active_count: int
    href: str


class AgentSuggestionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    item_type: str
    resource_type: str
    resource_id: str
    title: str
    explain: str
    project_ref: AuthorizedProjectRef
    href: str
    dismiss_key: str


class EisenhowerCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    decisions_needing_you: int
    can_wait: int
    critical_escalation: int
    snoozed: int
    by_quadrant: dict[Quadrant, int]


class EisenhowerQuadrants(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decide_now: list[EisenhowerItem] = Field(default_factory=list)
    schedule: list[EisenhowerItem] = Field(default_factory=list)
    delegate: list[EisenhowerItem] = Field(default_factory=list)
    defer: list[EisenhowerItem] = Field(default_factory=list)


class EisenhowerUiPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget_hidden: bool = False
    view_mode: ViewMode = "matrix"


class HomeEisenhowerPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    generated_at: str
    last_synced_at: str
    state: ProjectionState
    authorized_projects: list[AuthorizedProjectSummary] = Field(default_factory=list)
    active_project_id: str | None = None
    counts: EisenhowerCounts
    critical_items: list[EisenhowerItem] = Field(default_factory=list)
    quadrants: EisenhowerQuadrants
    items: list[EisenhowerItem] = Field(default_factory=list)
    goal_outcomes: list[GoalOutcomeGroup] = Field(default_factory=list)
    agent_suggestions: list[AgentSuggestionItem] = Field(default_factory=list)
    sources: list[SourceFreshness] = Field(default_factory=list)
    preferences: EisenhowerUiPreferences
    viewer_can_pin: bool = False
    ordering_policy: str = ORDERING_POLICY


# ---------------------------------------------------------------------------
# Personal preference persistence (per-principal, per-Workspace)
# ---------------------------------------------------------------------------


def _store() -> Any:
    return preferences_store


def _pref_key(user_id: str, workspace_id: str) -> str:
    return f"{user_id}:{workspace_id}"


def _empty_prefs() -> dict[str, Any]:
    return {
        "item_overrides": {},
        "preference_rules": {},
        "snoozes": {},
        "ui_preferences": {"widget_hidden": False, "view_mode": "matrix"},
    }


def _load_prefs(user_id: str, workspace_id: str) -> dict[str, Any]:
    raw = _store().get(_pref_key(user_id, workspace_id))
    if not isinstance(raw, dict):
        return _empty_prefs()
    ui_raw = raw.get("ui_preferences") if isinstance(raw.get("ui_preferences"), dict) else {}
    view_mode = ui_raw.get("view_mode")
    return {
        "item_overrides": dict(raw.get("item_overrides") or {}),
        "preference_rules": dict(raw.get("preference_rules") or {}),
        "snoozes": dict(raw.get("snoozes") or {}),
        "ui_preferences": {
            "widget_hidden": bool(ui_raw.get("widget_hidden", False)),
            "view_mode": view_mode if view_mode in ("matrix", "list") else "matrix",
        },
    }


def _save_prefs(user_id: str, workspace_id: str, prefs: dict[str, Any]) -> None:
    _store()[_pref_key(user_id, workspace_id)] = prefs


def _rule_key(source_kind: str, project_id: str) -> str:
    return f"{source_kind}:{project_id}"


def _parse_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _nonempty_str(raw: Any) -> str | None:
    if isinstance(raw, str):
        cleaned = raw.strip()
        return cleaned or None
    return None


def _evidence_dict(entry: dict[str, Any]) -> dict[str, Any]:
    ev = entry.get("evidence")
    return ev if isinstance(ev, dict) else {}


def _record_sync(workspace_id: str, source: str, now_iso: str) -> None:
    _last_synced[(workspace_id, source)] = now_iso


def _last_sync_of(workspace_id: str, source: str) -> str | None:
    return _last_synced.get((workspace_id, source))


# ---------------------------------------------------------------------------
# Authorized Project discovery (fail-closed)
# ---------------------------------------------------------------------------


async def _walk_child_projects(
    user_id: str, workspace_id: str, root: Project
) -> dict[str, Project]:
    projects: dict[str, Project] = {root.project_id: root}
    queue = [root.project_id]
    while queue:
        current = queue.pop(0)
        try:
            children = await project_authority.child_projects(current, user_id)
        except (ProjectNotFound, ProjectScopeDenied):
            continue
        except Exception as exc:
            logger.warning("eisenhower child_projects(%s) failed: %s", current, exc)
            continue
        for child in children:
            if child.workspace_id == workspace_id and child.project_id not in projects:
                projects[child.project_id] = child
                queue.append(child.project_id)
    return projects


async def _discover_authorized_projects(
    user_id: str, workspace_id: str, now_iso: str
) -> tuple[dict[str, Project], Project | None, SourceFreshness]:
    try:
        root = await project_authority.root_project(workspace_id, user_id)
    except project_authority.ProjectAuthorityUnavailable as exc:
        return (
            {},
            None,
            SourceFreshness(
                source="projects",
                status="unavailable",
                synced_at=_last_sync_of(workspace_id, "projects"),
                reason=str(exc),
            ),
        )
    except (ProjectNotFound, ProjectScopeDenied):
        _record_sync(workspace_id, "projects", now_iso)
        return {}, None, SourceFreshness(source="projects", status="ok", synced_at=now_iso)
    except Exception as exc:
        logger.warning("eisenhower projects read failed: %s", exc)
        return (
            {},
            None,
            SourceFreshness(
                source="projects",
                status="unavailable",
                synced_at=_last_sync_of(workspace_id, "projects"),
                reason=f"{type(exc).__name__} while reading projects",
            ),
        )

    projects = await _walk_child_projects(user_id, workspace_id, root)
    _record_sync(workspace_id, "projects", now_iso)
    return projects, root, SourceFreshness(source="projects", status="ok", synced_at=now_iso)


async def _resolve_item_project(
    user_id: str,
    workspace_id: str,
    candidate_project_id: str | None,
    authorized: dict[str, Project],
    root: Project | None,
) -> AuthorizedProjectRef | None:
    """Resolve an item's Project ref strictly within the caller's authorized set."""
    if candidate_project_id:
        known = authorized.get(candidate_project_id)
        if known is not None:
            return AuthorizedProjectRef(
                project_id=known.project_id, project_name=known.name, workspace_id=workspace_id
            )
        return await _check_unlisted_project(
            user_id, workspace_id, candidate_project_id, authorized, root
        )
    if root is None:
        return None
    return AuthorizedProjectRef(
        project_id=root.project_id, project_name=root.name, workspace_id=workspace_id
    )


async def _check_unlisted_project(
    user_id: str,
    workspace_id: str,
    project_id: str,
    authorized: dict[str, Project],
    root: Project | None,
) -> AuthorizedProjectRef | None:
    try:
        store = await project_authority.canonical_project_store()
    except project_authority.ProjectAuthorityUnavailable:
        return None
    try:
        visible = await store.get(project_id, principal_id=user_id)
    except ProjectScopeDenied:
        return None
    if visible is not None:
        if visible.workspace_id != workspace_id:
            return None
        authorized[visible.project_id] = visible
        return AuthorizedProjectRef(
            project_id=visible.project_id, project_name=visible.name, workspace_id=workspace_id
        )
    exists = await store.get(project_id, principal_id=None)
    if exists is not None or root is None:
        return None
    return AuthorizedProjectRef(
        project_id=root.project_id, project_name=root.name, workspace_id=workspace_id
    )


# ---------------------------------------------------------------------------
# Deterministic urgency, importance, quadrant & revision builders
# ---------------------------------------------------------------------------


def _compute_quadrant(
    urgency: AxisLevel, importance: AxisLevel, priority_class: PriorityClass
) -> Quadrant:
    if priority_class == "severity":
        return "decide_now"
    urgent = urgency == "high"
    important = importance == "high"
    if urgent and important:
        return "decide_now"
    if not urgent and important:
        return "schedule"
    if urgent and not important:
        return "delegate"
    return "defer"


def _normalize_priority_class(raw: Any) -> PriorityClass:
    value = str(raw or "queued")
    if value in _CLASS_RANK:
        return value  # type: ignore[return-value]
    return "queued"


def _normalize_interruption(raw: Any, priority_class: PriorityClass) -> InterruptionTier:
    value = str(raw or attention_service.INTERRUPTION_FOR_CLASS.get(priority_class, "queued"))
    if value in _INTERRUPTION_TIERS:
        return value  # type: ignore[return-value]
    return "queued"


def _attention_resource(source_kind: str, source_id: str) -> tuple[str, str]:
    if source_kind in ("failed_run", "stacked_run_decision"):
        return "run", source_id
    return "attention_item", source_id


def _attention_href(entry: dict[str, Any]) -> str:
    kind = str(entry.get("source_kind") or "")
    sid = str(entry.get("source_id") or "")
    if kind in ("failed_run", "stacked_run_decision"):
        return f"/dag-runs?run={sid}"
    if kind == "hitl_node_run":
        run_id = sid.split("/", 1)[0] or sid
        return f"/dag-runs?run={run_id}"
    return "/attention"


def _attention_action_verb(entry: dict[str, Any]) -> str:
    kind = str(entry.get("source_kind") or "")
    if kind == "hitl_node_run":
        paused = str(_evidence_dict(entry).get("paused_reason") or "")
        return _HITL_PAUSE_VERBS.get(paused, "Answer")
    return _KIND_ACTION_VERBS.get(kind, "Review")


def _attention_revision(entry: dict[str, Any]) -> str:
    kind = str(entry.get("source_kind") or "")
    sid = str(entry.get("source_id") or "")
    cls_name = str(entry.get("attention_class") or "queued")
    ev = _evidence_dict(entry)
    if kind == "hitl_node_run":
        paused_at = ev.get("paused_at") or ""
        deadline = ev.get("deadline") or ""
        return f"hitl:{sid}:{cls_name}:{paused_at}:{deadline}"
    if kind == "stacked_run_decision":
        return _stack_revision(sid, ev)
    if kind == "failed_run":
        return f"run:{sid}:{ev.get('finished_at') or ''}:{cls_name}"
    return f"{kind}:{sid}:{cls_name}"


def _stack_revision(sid: str, ev: dict[str, Any]) -> str:
    status = ev.get("overall_status") or ""
    return (
        f"stack:{sid}:{status}:{ev.get('pending_count')}:"
        f"{ev.get('approved_count')}:{ev.get('denied_count')}"
    )


def _deadline_urgency(sid: str, due_dt: datetime, now: datetime) -> AxisAssessment:
    refs = [EvidenceRef(kind="deadline", ref_id=sid, label="Deadline", value=due_dt.isoformat())]
    if due_dt <= now:
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Urgent: deadline passed at {due_dt.isoformat()}.",
            evidence_refs=refs,
        )
    if due_dt - now <= _URGENCY_HORIZON:
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Urgent: verified deadline at {due_dt.isoformat()} is within 24h.",
            evidence_refs=refs,
        )
    return AxisAssessment(
        level="low",
        confidence="high",
        summary=f"Later: verified deadline at {due_dt.isoformat()} is outside the 24h window.",
        evidence_refs=refs,
    )


def _assess_attention_urgency(
    entry: dict[str, Any], due_dt: datetime | None, now: datetime
) -> AxisAssessment:
    cls_name = str(entry.get("attention_class") or "queued")
    sid = str(entry.get("source_id") or "")
    if cls_name == "severity":
        return AxisAssessment(
            level="high",
            confidence="high",
            summary="Urgent: canonical severity escalation requires immediate attention.",
            evidence_refs=[
                EvidenceRef(kind="attention_class", ref_id=sid, label="Class", value="severity")
            ],
        )
    if due_dt is not None:
        return _deadline_urgency(sid, due_dt, now)
    if cls_name in ("time_sensitive", "blocking"):
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Urgent: classified {cls_name} by canonical Attention.",
            evidence_refs=[
                EvidenceRef(kind="attention_class", ref_id=sid, label="Class", value=cls_name)
            ],
        )
    if cls_name in ("proactive", "follow_up"):
        return AxisAssessment(
            level="low",
            confidence="high",
            summary="Later: proactive/follow-up Waiting item with no verified near deadline.",
            evidence_refs=[
                EvidenceRef(kind="attention_class", ref_id=sid, label="Class", value=cls_name)
            ],
        )
    return AxisAssessment(
        level="unknown",
        confidence="low",
        summary="Unknown urgency: no verified deadline or time-bound dependency recorded.",
        evidence_refs=[],
    )


def _goal_importance(
    ev: dict[str, Any], goals_by_id: dict[str, dict[str, Any]]
) -> AxisAssessment | None:
    goal_id = _nonempty_str(ev.get("goal_id"))
    if not goal_id or goal_id not in goals_by_id:
        return None
    goal_title = str(goals_by_id[goal_id].get("desired_state") or goal_id)
    return AxisAssessment(
        level="high",
        confidence="high",
        summary=f"Important: linked to active Goal {goal_title}.",
        evidence_refs=[EvidenceRef(kind="goal", ref_id=goal_id, label="Goal", value=goal_title)],
    )


def _source_importance(
    kind: str, sid: str, cls_name: str, ev: dict[str, Any]
) -> AxisAssessment | None:
    if cls_name == "severity":
        return AxisAssessment(
            level="high",
            confidence="high",
            summary="Important: severity-class incident.",
            evidence_refs=[
                EvidenceRef(kind="attention_class", ref_id=sid, label="Class", value="severity")
            ],
        )
    if kind == "hitl_node_run" and str(ev.get("paused_reason") or "") in _HITL_APPROVAL_REASONS:
        paused = str(ev.get("paused_reason"))
        return AxisAssessment(
            level="high",
            confidence="high",
            summary="Important: human approval/review gate on active execution.",
            evidence_refs=[EvidenceRef(kind="hitl_pause", ref_id=sid, label="Gate", value=paused)],
        )
    if kind == "stacked_run_decision":
        count = len(ev.get("nodes") or [])
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Important: governs {count} dependent Run generation(s).",
            evidence_refs=[
                EvidenceRef(kind="run_stack", ref_id=sid, label="Generations", value=str(count))
            ],
        )
    return None


def _assess_attention_importance(
    entry: dict[str, Any], goals_by_id: dict[str, dict[str, Any]]
) -> AxisAssessment:
    kind = str(entry.get("source_kind") or "")
    sid = str(entry.get("source_id") or "")
    cls_name = str(entry.get("attention_class") or "queued")
    ev = _evidence_dict(entry)
    linked = _goal_importance(ev, goals_by_id)
    if linked is not None:
        return linked
    by_source = _source_importance(kind, sid, cls_name, ev)
    if by_source is not None:
        return by_source
    if kind in _SUGGESTION_KINDS or cls_name == "proactive":
        return AxisAssessment(
            level="low",
            confidence="medium",
            summary="Lower importance: proactive suggestion (not an approval).",
            evidence_refs=[EvidenceRef(kind="source", ref_id=sid, label="Source", value=kind)],
        )
    return AxisAssessment(
        level="unknown",
        confidence="low",
        summary="Unknown importance: no verified Goal link or downstream impact recorded.",
        evidence_refs=[],
    )


def _attention_who_can_act(entry: dict[str, Any]) -> str:
    recipient = _evidence_dict(entry).get("recipient")
    if isinstance(recipient, dict) and recipient.get("reviewer_id"):
        return f"Assigned reviewer: {recipient['reviewer_id']}"
    if entry.get("source_kind") == "hitl_node_run":
        return "Authorized Workspace member (dags.write)"
    return "Authorized Workspace member"


def _attention_consequence(entry: dict[str, Any]) -> str:
    kind = str(entry.get("source_kind") or "")
    ev = _evidence_dict(entry)
    if kind == "hitl_node_run":
        deadline = ev.get("deadline")
        if deadline:
            return f"Execution remains paused until answered; expires at {deadline}."
        return "Execution remains paused at this node until answered."
    if kind == "stacked_run_decision":
        pending = int(ev.get("pending_count") or 0)
        return f"{pending} dependent Run decision(s) remain blocked awaiting your decision."
    if kind == "failed_run":
        return "Run stopped in failed state; downstream work may be stalled."
    if kind in _SUGGESTION_KINDS:
        return "Waiting only — a suggestion is not an approval."
    return "Unknown — no verified downstream dependency recorded."


def _hitl_actions(entry: dict[str, Any], ev: dict[str, Any]) -> list[str]:
    if not entry.get("answer_href"):
        return ["delegate"]
    paused = str(ev.get("paused_reason") or "")
    if paused in _HITL_APPROVAL_REASONS:
        return ["approve", "reject", "delegate"]
    return ["answer", "delegate"]


def _attention_permitted_actions(entry: dict[str, Any], *, can_pin: bool) -> list[str]:
    kind = str(entry.get("source_kind") or "")
    sid = str(entry.get("source_id") or "")
    ev = _evidence_dict(entry)
    actions = ["open", "move", "snooze"]
    if kind == "hitl_node_run":
        actions.extend(_hitl_actions(entry, ev))
    elif kind == "optimizer_proposal":
        actions.extend(["approve", "reject", "dismiss_suggestion"])
    elif kind == "stacked_run_decision":
        if ev.get("can_approve_all"):
            actions.append("approve")
    elif kind in _SUGGESTION_KINDS:
        actions.append("dismiss_suggestion")
    else:
        actions.append("delegate")
    resource_type, _ = _attention_resource(kind, sid)
    if can_pin and resource_type in _BINDABLE_SUGGESTION_TYPES:
        actions.append("pin_to_home")
    return actions


def _build_attention_item(
    entry: dict[str, Any],
    *,
    project_ref: AuthorizedProjectRef,
    goals_by_id: dict[str, dict[str, Any]],
    now: datetime,
    synced_at: str,
    can_pin: bool,
) -> EisenhowerItem:
    kind = str(entry.get("source_kind") or "attention_item")
    sid = str(entry.get("source_id") or "")
    priority_class = _normalize_priority_class(entry.get("attention_class"))
    interruption = _normalize_interruption(entry.get("interruption"), priority_class)
    ev = _evidence_dict(entry)
    due_dt = _parse_iso(ev.get("deadline") or ev.get("expires_at"))
    urgency = _assess_attention_urgency(entry, due_dt, now)
    importance = _assess_attention_importance(entry, goals_by_id)
    computed = _compute_quadrant(urgency.level, importance.level, priority_class)
    resource_type, resource_id = _attention_resource(kind, sid)
    promo = (
        "Promoted by canonical Attention severity/deadline escalation."
        if priority_class in CRITICAL_CLASSES
        else None
    )
    return EisenhowerItem(
        item_id=f"{kind}:{sid}",
        source_kind=kind,
        source_id=sid,
        resource_type=resource_type,
        resource_id=resource_id,
        project_ref=project_ref,
        source_revision=_attention_revision(entry),
        priority_class=priority_class,
        interruption=interruption,
        action_verb=_attention_action_verb(entry),
        title=str(entry.get("reason") or f"{kind} {sid}"),
        consequence_of_waiting=_attention_consequence(entry),
        due_at=due_dt.isoformat() if due_dt else None,
        affected_work=str(ev.get("dag_id") or ev.get("goal_id") or sid),
        who_can_act=_attention_who_can_act(entry),
        urgency=urgency,
        importance=importance,
        computed_quadrant=computed,
        quadrant=computed,
        why=f"{urgency.summary} {importance.summary}",
        promotion_reason=promo,
        permitted_actions=_attention_permitted_actions(entry, can_pin=can_pin),
        override_provenance=None,
        freshness=ItemFreshness(source="attention", synced_at=synced_at, status="ok", stale=False),
        critical_escalation=priority_class in CRITICAL_CLASSES,
        snoozed=False,
        escalation_broke_snooze=False,
        is_suggestion=kind in _SUGGESTION_KINDS,
        href=_attention_href(entry),
        answer_href=entry.get("answer_href"),
        evidence=ev,
    )


def _backlog_priority_class(item: Any, dependents_count: int) -> PriorityClass:
    if item.status == "blocked":
        return "blocking"
    if item.priority == 1 or dependents_count > 0:
        return "queued"
    if item.priority <= 3:
        return "follow_up"
    return "proactive"


def _assess_backlog_urgency(item: Any, dependents_count: int) -> AxisAssessment:
    if item.status == "blocked":
        return AxisAssessment(
            level="high",
            confidence="high",
            summary="Urgent: item is blocked in active backlog.",
            evidence_refs=[
                EvidenceRef(
                    kind="backlog_status",
                    ref_id=item.id,
                    label="Status",
                    value=item.blocked_reason or "blocked",
                )
            ],
        )
    if dependents_count > 0:
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Urgent: {dependents_count} downstream backlog item(s) depend on this.",
            evidence_refs=[
                EvidenceRef(
                    kind="dependency",
                    ref_id=item.id,
                    label="Downstream items",
                    value=str(dependents_count),
                )
            ],
        )
    if item.priority >= 4:
        return AxisAssessment(
            level="low",
            confidence="medium",
            summary=f"Later: explicit human priority P{item.priority} with no verified deadline.",
            evidence_refs=[
                EvidenceRef(
                    kind="priority",
                    ref_id=item.id,
                    label="Human priority",
                    value=f"P{item.priority}",
                )
            ],
        )
    return AxisAssessment(
        level="unknown",
        confidence="low",
        summary="Unknown urgency: backlog item has no verified deadline.",
        evidence_refs=[],
    )


def _assess_backlog_importance(
    item: Any, goals_by_id: dict[str, dict[str, Any]], dependents_count: int
) -> AxisAssessment:
    if item.goal_id and item.goal_id in goals_by_id:
        goal_title = str(goals_by_id[item.goal_id].get("desired_state") or item.goal_id)
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Important: linked to Goal {goal_title}.",
            evidence_refs=[
                EvidenceRef(kind="goal", ref_id=item.goal_id, label="Goal", value=goal_title)
            ],
        )
    if item.priority <= 2 or item.risk == "high" or item.pinned or dependents_count > 0:
        return AxisAssessment(
            level="high",
            confidence="high",
            summary=f"Important: human priority P{item.priority} (risk: {item.risk}).",
            evidence_refs=[
                EvidenceRef(
                    kind="backlog_priority",
                    ref_id=item.id,
                    label="Priority / Risk",
                    value=f"P{item.priority} / risk={item.risk}",
                )
            ],
        )
    if item.priority >= 4 and item.risk == "low":
        return AxisAssessment(
            level="low",
            confidence="high",
            summary=f"Lower importance: P{item.priority} with low risk and no Goal link.",
            evidence_refs=[
                EvidenceRef(
                    kind="backlog_priority",
                    ref_id=item.id,
                    label="Priority",
                    value=f"P{item.priority}",
                )
            ],
        )
    return AxisAssessment(
        level="unknown",
        confidence="low",
        summary="Unknown importance: no linked Goal or high-impact evidence.",
        evidence_refs=[],
    )


def _backlog_consequence(item: Any, dependents_count: int) -> str:
    if item.status == "blocked" and item.blocked_reason:
        return f"Blocked ({item.blocked_reason}); {dependents_count} downstream item(s) affected."
    if dependents_count > 0:
        return f"Unblocks {dependents_count} downstream backlog item(s)."
    return "Unknown — no verified downstream dependency recorded."


def _build_backlog_item(
    item: Any,
    *,
    project_ref: AuthorizedProjectRef,
    goals_by_id: dict[str, dict[str, Any]],
    dependents_count: int,
    synced_at: str,
    can_pin: bool,
) -> EisenhowerItem:
    priority_class = _backlog_priority_class(item, dependents_count)
    interruption = _normalize_interruption(None, priority_class)
    urgency = _assess_backlog_urgency(item, dependents_count)
    importance = _assess_backlog_importance(item, goals_by_id, dependents_count)
    computed = _compute_quadrant(urgency.level, importance.level, priority_class)
    actions = ["open", "move", "snooze", "delegate"]
    if can_pin:
        actions.append("pin_to_home")
    return EisenhowerItem(
        item_id=f"backlog_item:{item.id}",
        source_kind="backlog_item",
        source_id=item.id,
        resource_type="backlog_item",
        resource_id=item.id,
        project_ref=project_ref,
        source_revision=f"backlog:v{item.version}:{item.status}:p{item.priority}",
        priority_class=priority_class,
        interruption=interruption,
        action_verb="Unblock" if item.status == "blocked" else "Advance",
        title=item.title,
        consequence_of_waiting=_backlog_consequence(item, dependents_count),
        due_at=None,
        affected_work=f"{dependents_count} dependent item(s)"
        if dependents_count
        else "Backlog item",
        who_can_act=f"Autonomy: {item.autonomy_mode}",
        urgency=urgency,
        importance=importance,
        computed_quadrant=computed,
        quadrant=computed,
        why=f"{urgency.summary} {importance.summary}",
        promotion_reason="Blocked backlog work." if item.status == "blocked" else None,
        permitted_actions=actions,
        override_provenance=None,
        freshness=ItemFreshness(source="backlog", synced_at=synced_at, status="ok", stale=False),
        critical_escalation=priority_class in CRITICAL_CLASSES,
        snoozed=False,
        escalation_broke_snooze=False,
        is_suggestion=False,
        href=f"/backlog?item={item.id}",
        answer_href=None,
        evidence={
            "status": item.status,
            "priority": item.priority,
            "risk": item.risk,
            "goal_id": item.goal_id,
            "blocked_reason": item.blocked_reason,
            "dependents_count": dependents_count,
            "version": item.version,
        },
    )


def _goal_urgency(goal_id: str, disposition: str) -> AxisAssessment:
    is_urgent = disposition in ("blocked", "waiting_human")
    return AxisAssessment(
        level="high" if is_urgent else "unknown",
        confidence="high" if is_urgent else "low",
        summary=(
            f"Urgent: Goal execution disposition is {disposition}."
            if is_urgent
            else "Unknown urgency: active Goal has no verified deadline."
        ),
        evidence_refs=[
            EvidenceRef(
                kind="goal_disposition", ref_id=goal_id, label="Disposition", value=disposition
            )
        ],
    )


def _goal_meta(view: dict[str, Any]) -> tuple[str, str, str, int, str]:
    goal_id = str(view.get("goal_id") or "")
    title = str(view.get("desired_state") or view.get("goal_state") or goal_id)
    disposition = str(view.get("execution_disposition") or "no_execution_evidence")
    run_count = int(view.get("run_count") or 0)
    rev = f"goal:{view.get('goal_revision_seen') or '0'}:{disposition}:{run_count}"
    return goal_id, title, disposition, run_count, rev


def _build_goal_item(
    view: dict[str, Any],
    *,
    project_ref: AuthorizedProjectRef,
    synced_at: str,
    can_pin: bool,
) -> EisenhowerItem:
    goal_id, title, disposition, run_count, rev = _goal_meta(view)
    priority_class = _GOAL_PRIORITY_BY_DISPOSITION.get(disposition, "follow_up")
    urgency = _goal_urgency(goal_id, disposition)
    importance = AxisAssessment(
        level="high",
        confidence="high",
        summary="Important: user-stated canonical Goal.",
        evidence_refs=[EvidenceRef(kind="goal", ref_id=goal_id, label="Goal", value=title)],
    )
    computed = _compute_quadrant(urgency.level, importance.level, priority_class)
    actions = ["open", "move", "snooze", *(["pin_to_home"] if can_pin else [])]
    return EisenhowerItem(
        item_id=f"goal:{goal_id}",
        source_kind="goal",
        source_id=goal_id,
        resource_type="goal",
        resource_id=goal_id,
        project_ref=project_ref,
        source_revision=rev,
        priority_class=priority_class,
        interruption=_normalize_interruption(None, priority_class),
        action_verb="Unblock Goal" if disposition == "blocked" else "Review Goal",
        title=title,
        consequence_of_waiting=f"Goal progress is {disposition} ({run_count} run(s)).",
        due_at=None,
        affected_work=f"{run_count} run(s)",
        who_can_act=str(view.get("accountable_agent_id") or "Workspace member"),
        urgency=urgency,
        importance=importance,
        computed_quadrant=computed,
        quadrant=computed,
        why=f"{urgency.summary} {importance.summary}",
        promotion_reason="Goal execution blocked." if disposition == "blocked" else None,
        permitted_actions=actions,
        override_provenance=None,
        freshness=ItemFreshness(source="goals", synced_at=synced_at, status="ok", stale=False),
        critical_escalation=priority_class in CRITICAL_CLASSES,
        snoozed=False,
        escalation_broke_snooze=False,
        is_suggestion=False,
        href=f"/goals?goal={goal_id}",
        answer_href=None,
        evidence={
            "goal_state": view.get("goal_state"),
            "execution_disposition": disposition,
            "run_count": run_count,
            "blocker": view.get("blocker"),
        },
    )


# ---------------------------------------------------------------------------
# Applying personal overrides & snooze (preserving authority + escalation)
# ---------------------------------------------------------------------------


def _find_override_record(
    item: EisenhowerItem, prefs: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    direct = (prefs.get("item_overrides") or {}).get(item.item_id)
    if isinstance(direct, dict):
        return direct, None
    rk = _rule_key(item.source_kind, item.project_ref.project_id)
    rule = (prefs.get("preference_rules") or {}).get(rk)
    if isinstance(rule, dict):
        return rule, rk
    return None, None


def _apply_override(item: EisenhowerItem, prefs: dict[str, Any]) -> EisenhowerItem:
    record, rule_key = _find_override_record(item, prefs)
    if record is None:
        return item
    quadrant = record.get("quadrant")
    if quadrant not in QUADRANTS:
        return item
    scope: OverrideScope = "preference" if record.get("scope") == "preference" else "item"
    recorded_rev = str(record.get("recorded_revision") or "")
    provenance = OverrideProvenance(
        quadrant=quadrant,
        scope=scope,
        reason=str(record.get("reason") or ""),
        recorded_at=str(record.get("recorded_at") or ""),
        recorded_revision=recorded_rev,
        rule_key=rule_key,
        stale_against_source=bool(recorded_rev and recorded_rev != item.source_revision),
    )
    actions = list(item.permitted_actions)
    if "reset_override" not in actions:
        actions.append("reset_override")
    return item.model_copy(
        update={
            "quadrant": quadrant,
            "override_provenance": provenance,
            "permitted_actions": actions,
        }
    )


def _active_snooze_class(
    item: EisenhowerItem,
    prefs: dict[str, Any],
    attention_dismissed: set[tuple[str, str]],
    now: datetime,
) -> str | None:
    snooze_rec = (prefs.get("snoozes") or {}).get(item.item_id)
    if isinstance(snooze_rec, dict):
        until = _parse_iso(snooze_rec.get("snoozed_until"))
        if until is None or until > now:
            return str(snooze_rec.get("snoozed_class") or "queued")
        return None
    if (item.source_kind, item.source_id) in attention_dismissed:
        return "queued"
    return None


def _did_escalate_past_snooze(priority_class: PriorityClass, snoozed_class: str) -> bool:
    if priority_class == "severity":
        return True
    if priority_class != "time_sensitive":
        return False
    return _CLASS_RANK.get(priority_class, 99) < _CLASS_RANK.get(snoozed_class, 99)


def _evaluate_snooze(
    item: EisenhowerItem,
    prefs: dict[str, Any],
    attention_dismissed: set[tuple[str, str]],
    now: datetime,
) -> tuple[EisenhowerItem, bool]:
    """Return `(updated_item, hidden_by_snooze)`.

    Severity escalation breaks through snooze: an item snoozed while queued or
    proactive surfaces in critical escalation if its canonical priority class
    escalates to ``severity`` (or to ``time_sensitive`` from a lower class).
    """
    snoozed_class = _active_snooze_class(item, prefs, attention_dismissed, now)
    if snoozed_class is None:
        return item, False
    if _did_escalate_past_snooze(item.priority_class, snoozed_class):
        promo = f"Escalated to {item.priority_class} — broke through snooze (was {snoozed_class})."
        return (
            item.model_copy(
                update={
                    "snoozed": False,
                    "escalation_broke_snooze": True,
                    "critical_escalation": True,
                    "promotion_reason": promo,
                }
            ),
            False,
        )
    return item.model_copy(update={"snoozed": True}), True


def _sort_key(item: EisenhowerItem) -> tuple[int, float, str]:
    due = _parse_iso(item.due_at)
    return (
        _CLASS_RANK.get(item.priority_class, 99),
        due.timestamp() if due is not None else math.inf,
        item.item_id,
    )


# ---------------------------------------------------------------------------
# Source readers (isolated so one outage degrades honestly, never 500s)
# ---------------------------------------------------------------------------


async def _read_attention_source(
    user_id: str, workspace_id: str, now: datetime, now_iso: str
) -> tuple[list[dict[str, Any]], list[SourceFreshness]]:
    try:
        body = await attention_service.list_attention(
            user_id, workspace_id, now=now, include_dismissed=True
        )
    except Exception as exc:
        logger.warning("eisenhower attention read failed: %s", exc)
        return (
            [],
            [
                SourceFreshness(
                    source="attention",
                    status="unavailable",
                    synced_at=_last_sync_of(workspace_id, "attention"),
                    reason=f"{type(exc).__name__} while reading attention",
                )
            ],
        )
    if body is None:
        raise WorkspaceNotVisible(workspace_id)
    _record_sync(workspace_id, "attention", now_iso)
    summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
    if summary.get("truncated"):
        sources = [
            SourceFreshness(
                source="attention",
                status="partial",
                synced_at=now_iso,
                reason="canonical Attention output was truncated at its scan/page limit; additional items may remain beyond this window",
            )
        ]
    else:
        sources = [SourceFreshness(source="attention", status="ok", synced_at=now_iso)]
    if summary.get("hitl_unavailable"):
        sources.append(
            SourceFreshness(
                source="hitl",
                status="unavailable",
                synced_at=_last_sync_of(workspace_id, "hitl"),
                reason="canonical HITL graph spine is unavailable",
            )
        )
    else:
        _record_sync(workspace_id, "hitl", now_iso)
    return list(body.get("items") or []), sources


async def _read_goals_source(
    user_id: str, workspace_id: str, now_iso: str
) -> tuple[list[dict[str, Any]], SourceFreshness]:
    try:
        views = await goal_inspection.list_goal_views(user_id, limit=50, workspace_id=workspace_id)
    except Exception as exc:
        logger.warning("eisenhower goals read failed: %s", exc)
        return (
            [],
            SourceFreshness(
                source="goals",
                status="unavailable",
                synced_at=_last_sync_of(workspace_id, "goals"),
                reason=f"{type(exc).__name__} while reading goals",
            ),
        )
    _record_sync(workspace_id, "goals", now_iso)
    return [dict(v) for v in views], SourceFreshness(source="goals", status="ok", synced_at=now_iso)


async def _read_backlog_source(
    user_id: str, workspace_id: str, now_iso: str
) -> tuple[list[Any], SourceFreshness]:
    try:
        items = await backlog_service.list_items(user_id, workspace_id=workspace_id)
    except Exception as exc:
        logger.warning("eisenhower backlog read failed: %s", exc)
        return (
            [],
            SourceFreshness(
                source="backlog",
                status="unavailable",
                synced_at=_last_sync_of(workspace_id, "backlog"),
                reason=f"{type(exc).__name__} while reading backlog",
            ),
        )
    _record_sync(workspace_id, "backlog", now_iso)
    active = [i for i in items if not i.archived and i.status != "done"]
    return active, SourceFreshness(source="backlog", status="ok", synced_at=now_iso)


async def _read_suggestions_source(
    user_id: str, workspace_id: str, now_iso: str
) -> tuple[list[dict[str, Any]], SourceFreshness]:
    try:
        body = await home_projections.adaptive_items(user_id, workspace_id)
    except Exception as exc:
        logger.warning("eisenhower adaptive suggestions read failed: %s", exc)
        return (
            [],
            SourceFreshness(
                source="suggestions",
                status="unavailable",
                synced_at=_last_sync_of(workspace_id, "suggestions"),
                reason=f"{type(exc).__name__} while reading adaptive suggestions",
            ),
        )
    _record_sync(workspace_id, "suggestions", now_iso)
    return list(body.get("candidates") or []), SourceFreshness(
        source="suggestions", status="ok", synced_at=now_iso
    )


# ---------------------------------------------------------------------------
# Goal outcomes ("While away · outcomes grouped by Goal") & suggestions
# ---------------------------------------------------------------------------


def _count_goal_run_states(runs: list[Any]) -> tuple[int, int, int]:
    settled = blocked = active = 0
    for run in runs:
        if not isinstance(run, dict):
            continue
        status = run.get("status")
        if status == "completed":
            settled += 1
        elif status in _RUN_BLOCKED_STATUSES:
            blocked += 1
        elif status in _RUN_ACTIVE_STATUSES:
            active += 1
    return settled, blocked, active


def _one_goal_outcome(view: dict[str, Any], proj_ref: AuthorizedProjectRef) -> GoalOutcomeGroup:
    goal_id = str(view.get("goal_id") or "")
    runs = view.get("runs") if isinstance(view.get("runs"), list) else []
    settled, blocked, active = _count_goal_run_states(runs)
    return GoalOutcomeGroup(
        goal_id=goal_id,
        title=str(view.get("desired_state") or view.get("goal_state") or goal_id),
        project_ref=proj_ref,
        disposition=str(view.get("execution_disposition") or "no_execution_evidence"),
        run_count=int(view.get("run_count") or len(runs)),
        settled_count=settled,
        blocked_count=blocked,
        active_count=active,
        href=f"/goals?goal={goal_id}",
    )


async def _build_goal_outcomes(
    views: list[dict[str, Any]],
    *,
    user_id: str,
    workspace_id: str,
    authorized: dict[str, Project],
    root: Project | None,
    project_filter: str | None,
) -> list[GoalOutcomeGroup]:
    outcomes: list[GoalOutcomeGroup] = []
    for view in views:
        if not view.get("goal_id"):
            continue
        proj_ref = await _resolve_item_project(
            user_id, workspace_id, view.get("project_id"), authorized, root
        )
        if proj_ref is None:
            continue
        if project_filter and proj_ref.project_id != project_filter:
            continue
        outcomes.append(_one_goal_outcome(view, proj_ref))
    return outcomes


def _one_suggestion(
    row: dict[str, Any], proj_ref: AuthorizedProjectRef
) -> AgentSuggestionItem | None:
    item_type = _nonempty_str(row.get("item_type"))
    rid = _nonempty_str(row.get("resource_id"))
    if not item_type or not rid:
        return None
    rtype = item_type if item_type in _BINDABLE_SUGGESTION_TYPES else "attention_item"
    return AgentSuggestionItem(
        key=str(row.get("key") or f"{item_type}:{rid}"),
        item_type=item_type,
        resource_type=rtype,
        resource_id=rid,
        title=str(row.get("title") or rid),
        explain=str(row.get("explain") or "Suggested from Workspace activity"),
        project_ref=proj_ref,
        href=str(row.get("href") or "/home"),
        dismiss_key=f"{item_type}:{rid}",
    )


async def _lookup_run_project_id(rid: str, run_project_by_id: dict[str, str]) -> str | None:
    if rid in run_project_by_id:
        return run_project_by_id[rid]
    try:
        record = await dag_agents.get_canonical_run_store().get(rid)
    except Exception:
        return None
    if record is None:
        return None
    run = getattr(record, "run", record)
    return _nonempty_str(getattr(run, "project_id", None))


def _lookup_backlog_project_id(
    rid: str, backlog_by_id: dict[str, Any], goals_by_id: dict[str, dict[str, Any]]
) -> str | None:
    bkl = backlog_by_id.get(rid)
    if bkl is None:
        return None
    direct_pid = _nonempty_str(getattr(bkl, "project_id", None))
    if direct_pid is not None:
        return direct_pid
    goal_id = _nonempty_str(getattr(bkl, "goal_id", None))
    return _nonempty_str(goals_by_id[goal_id].get("project_id")) if goal_id in goals_by_id else None


async def _resolve_suggestion_project_id(
    row: dict[str, Any],
    *,
    backlog_by_id: dict[str, Any],
    goals_by_id: dict[str, dict[str, Any]],
    run_project_by_id: dict[str, str],
) -> str | None:
    direct = _nonempty_str(row.get("project_id"))
    if direct is not None:
        return direct
    item_type = _nonempty_str(row.get("item_type"))
    rid = _nonempty_str(row.get("resource_id"))
    if not item_type or not rid:
        return None
    if item_type == "backlog_item":
        return _lookup_backlog_project_id(rid, backlog_by_id, goals_by_id)
    if item_type == "goal":
        goal = goals_by_id.get(rid)
        return _nonempty_str(goal.get("project_id")) if goal is not None else None
    if item_type == "run":
        return await _lookup_run_project_id(rid, run_project_by_id)
    return None


def _index_run_projects(
    attention_rows: list[dict[str, Any]], goal_views: list[dict[str, Any]]
) -> dict[str, str]:
    run_project_by_id: dict[str, str] = {}
    for entry in attention_rows:
        if entry.get("source_kind") in ("failed_run", "stacked_run_decision"):
            sid = _nonempty_str(entry.get("source_id"))
            pid = _extract_attention_project_id(_evidence_dict(entry))
            if sid and pid:
                run_project_by_id[sid] = pid
    for view in goal_views:
        gpid = _nonempty_str(view.get("project_id"))
        if not gpid:
            continue
        for run in view.get("runs") or []:
            if isinstance(run, dict):
                rid = _nonempty_str(run.get("id") or run.get("run_id"))
                if rid and rid not in run_project_by_id:
                    run_project_by_id[rid] = gpid
    return run_project_by_id


async def _build_suggestions(
    candidates: list[dict[str, Any]],
    *,
    user_id: str,
    workspace_id: str,
    authorized: dict[str, Project],
    root: Project | None,
    project_filter: str | None,
    backlog_items: list[Any],
    goal_views: list[dict[str, Any]],
    attention_rows: list[dict[str, Any]],
) -> list[AgentSuggestionItem]:
    backlog_by_id = {str(getattr(i, "id", "")): i for i in backlog_items if getattr(i, "id", None)}
    goals_by_id = {str(v["goal_id"]): v for v in goal_views if v.get("goal_id")}
    run_project_by_id = _index_run_projects(attention_rows, goal_views)

    out: list[AgentSuggestionItem] = []
    for row in candidates:
        cand_pid = await _resolve_suggestion_project_id(
            row,
            backlog_by_id=backlog_by_id,
            goals_by_id=goals_by_id,
            run_project_by_id=run_project_by_id,
        )
        proj_ref = await _resolve_item_project(user_id, workspace_id, cand_pid, authorized, root)
        if proj_ref is None:
            continue
        if project_filter and proj_ref.project_id != project_filter:
            continue
        item = _one_suggestion(row, proj_ref)
        if item is not None:
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# Main read projection
# ---------------------------------------------------------------------------


def _count_dependents(backlog_items: list[Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in backlog_items:
        for dep in getattr(item, "dependencies", []) or []:
            counts[str(dep)] = counts.get(str(dep), 0) + 1
    return counts


def _extract_attention_project_id(ev: dict[str, Any]) -> str | None:
    direct = _nonempty_str(ev.get("project_id"))
    if direct is not None:
        return direct
    payload = ev.get("payload")
    if isinstance(payload, dict):
        from_payload = _nonempty_str(payload.get("project_id"))
        if from_payload is not None:
            return from_payload
    nodes = ev.get("nodes")
    if isinstance(nodes, list) and nodes and isinstance(nodes[0], dict):
        return _nonempty_str(nodes[0].get("project_id"))
    return None


async def _collect_attention_items(
    user_id: str,
    workspace_id: str,
    attention_rows: list[dict[str, Any]],
    *,
    goals_by_id: dict[str, dict[str, Any]],
    authorized: dict[str, Project],
    root: Project | None,
    now: datetime,
    now_iso: str,
    can_pin: bool,
) -> list[EisenhowerItem]:
    out: list[EisenhowerItem] = []
    for entry in attention_rows:
        cand_pid = _extract_attention_project_id(_evidence_dict(entry))
        proj_ref = await _resolve_item_project(user_id, workspace_id, cand_pid, authorized, root)
        if proj_ref is None:
            continue
        out.append(
            _build_attention_item(
                entry,
                project_ref=proj_ref,
                goals_by_id=goals_by_id,
                now=now,
                synced_at=now_iso,
                can_pin=can_pin,
            )
        )
    return out


async def _collect_backlog_items(
    user_id: str,
    workspace_id: str,
    backlog_items: list[Any],
    *,
    goals_by_id: dict[str, dict[str, Any]],
    authorized: dict[str, Project],
    root: Project | None,
    now_iso: str,
    can_pin: bool,
) -> list[EisenhowerItem]:
    dependents = _count_dependents(backlog_items)
    out: list[EisenhowerItem] = []
    for b_item in backlog_items:
        linked_goal = goals_by_id.get(b_item.goal_id) if b_item.goal_id else None
        cand_pid = linked_goal.get("project_id") if linked_goal else None
        proj_ref = await _resolve_item_project(user_id, workspace_id, cand_pid, authorized, root)
        if proj_ref is None:
            continue
        out.append(
            _build_backlog_item(
                b_item,
                project_ref=proj_ref,
                goals_by_id=goals_by_id,
                dependents_count=dependents.get(b_item.id, 0),
                synced_at=now_iso,
                can_pin=can_pin,
            )
        )
    return out


async def _collect_goal_items(
    user_id: str,
    workspace_id: str,
    goal_views: list[dict[str, Any]],
    *,
    authorized: dict[str, Project],
    root: Project | None,
    now_iso: str,
    can_pin: bool,
) -> list[EisenhowerItem]:
    out: list[EisenhowerItem] = []
    for view in goal_views:
        if str(view.get("execution_disposition") or "") not in _ACTIVE_GOAL_DISPOSITIONS:
            continue
        proj_ref = await _resolve_item_project(
            user_id, workspace_id, view.get("project_id"), authorized, root
        )
        if proj_ref is None:
            continue
        out.append(_build_goal_item(view, project_ref=proj_ref, synced_at=now_iso, can_pin=can_pin))
    return out


def _apply_preferences_and_sort(
    raw_items: list[EisenhowerItem],
    prefs: dict[str, Any],
    attention_dismissed: set[tuple[str, str]],
    clock: datetime,
    *,
    include_snoozed: bool,
) -> tuple[list[EisenhowerItem], int]:
    visible: list[EisenhowerItem] = []
    snoozed_count = 0
    for item in raw_items:
        with_override = _apply_override(item, prefs)
        evaluated, hidden = _evaluate_snooze(with_override, prefs, attention_dismissed, clock)
        if hidden:
            snoozed_count += 1
            if not include_snoozed:
                continue
        visible.append(evaluated)
    visible.sort(key=_sort_key)
    return visible, snoozed_count


def _build_quadrants(items: list[EisenhowerItem]) -> EisenhowerQuadrants:
    buckets: dict[Quadrant, list[EisenhowerItem]] = {q: [] for q in QUADRANTS}
    for item in items:
        buckets[item.quadrant].append(item)
    return EisenhowerQuadrants(**buckets)


def _build_counts(
    items: list[EisenhowerItem],
    quadrants: EisenhowerQuadrants,
    critical_count: int,
    snoozed_count: int,
) -> EisenhowerCounts:
    decisions_needing_you = sum(
        1 for i in items if i.critical_escalation or i.quadrant == "decide_now"
    )
    return EisenhowerCounts(
        total=len(items),
        decisions_needing_you=decisions_needing_you,
        can_wait=max(0, len(items) - decisions_needing_you),
        critical_escalation=critical_count,
        snoozed=snoozed_count,
        by_quadrant={
            "decide_now": len(quadrants.decide_now),
            "schedule": len(quadrants.schedule),
            "delegate": len(quadrants.delegate),
            "defer": len(quadrants.defer),
        },
    )


def _summarize_projects(
    authorized: dict[str, Project], items: list[EisenhowerItem]
) -> list[AuthorizedProjectSummary]:
    counts: dict[str, int] = {}
    crit: dict[str, int] = {}
    for item in items:
        pid = item.project_ref.project_id
        counts[pid] = counts.get(pid, 0) + 1
        if item.critical_escalation:
            crit[pid] = crit.get(pid, 0) + 1
    ordered = sorted(
        authorized.values(), key=lambda p: (p.parent_project_id is not None, p.name, p.project_id)
    )
    return [
        AuthorizedProjectSummary(
            project_id=p.project_id,
            project_name=p.name,
            workspace_id=p.workspace_id,
            parent_project_id=p.parent_project_id,
            item_count=counts.get(p.project_id, 0),
            critical_count=crit.get(p.project_id, 0),
        )
        for p in ordered
    ]


def _projection_state(
    authorized: dict[str, Project],
    sources: list[SourceFreshness],
    items: list[EisenhowerItem],
) -> ProjectionState:
    projects_source = next((s for s in sources if s.source == "projects"), None)
    if projects_source is not None and projects_source.status == "ok" and not authorized:
        return "no_authorized_projects"
    if any(s.status in ("unavailable", "partial") for s in sources):
        return "degraded"
    if not items:
        return "empty"
    return "ready"


def _scope_items(items: list[EisenhowerItem], project_id: str | None) -> list[EisenhowerItem]:
    if project_id is None:
        return items
    return [i for i in items if i.project_ref.project_id == project_id]


async def _gather_raw_items(
    user_id: str,
    workspace_id: str,
    *,
    attention_rows: list[dict[str, Any]],
    goal_views: list[dict[str, Any]],
    backlog_items: list[Any],
    authorized: dict[str, Project],
    root: Project | None,
    clock: datetime,
    now_iso: str,
    can_pin: bool,
) -> list[EisenhowerItem]:
    goals_by_id = {str(v["goal_id"]): v for v in goal_views if v.get("goal_id")}
    att, bkl, gls = await asyncio.gather(
        _collect_attention_items(
            user_id,
            workspace_id,
            attention_rows,
            goals_by_id=goals_by_id,
            authorized=authorized,
            root=root,
            now=clock,
            now_iso=now_iso,
            can_pin=can_pin,
        ),
        _collect_backlog_items(
            user_id,
            workspace_id,
            backlog_items,
            goals_by_id=goals_by_id,
            authorized=authorized,
            root=root,
            now_iso=now_iso,
            can_pin=can_pin,
        ),
        _collect_goal_items(
            user_id,
            workspace_id,
            goal_views,
            authorized=authorized,
            root=root,
            now_iso=now_iso,
            can_pin=can_pin,
        ),
    )
    return [*att, *bkl, *gls]


async def list_eisenhower_priorities(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime | None = None,
    project_id: str | None = None,
    include_snoozed: bool = False,
    can_read_attention: bool = False,
) -> HomeEisenhowerPayload:
    """Compute the personal Eisenhower projection for one caller in one Workspace.

    Rechecks Workspace membership and Project scope on every call before any
    aggregation, ranking, summarizing, or counting. Canonical Attention evidence
    (including HITL question payloads) is disclosed only when ``can_read_attention``
    is explicitly verified (``dags.write``, matching ``routes/attention.py``).
    """
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise WorkspaceNotVisible(workspace_id)

    role = await workspace_authority.member_role(user_id, workspace_id)
    can_pin = role in ("owner", "editor")
    clock = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    now_iso = clock.isoformat()

    authorized, root, projects_src = await _discover_authorized_projects(
        user_id, workspace_id, now_iso
    )
    if project_id is not None and project_id not in authorized:
        raise ProjectNotAuthorizedError(project_id)

    async def _attention_or_gated() -> tuple[list[dict[str, Any]], list[SourceFreshness]]:
        if not can_read_attention:
            return (
                [],
                [
                    SourceFreshness(
                        source="attention",
                        status="unavailable",
                        synced_at=None,
                        reason="Permission 'dags.write' required to read canonical Attention evidence.",
                    )
                ],
            )
        return await _read_attention_source(user_id, workspace_id, clock, now_iso)

    (
        (attention_rows, attention_srcs),
        (goal_views, goals_src),
        (backlog_items, backlog_src),
        (suggestion_rows, suggestions_src),
    ) = await asyncio.gather(
        _attention_or_gated(),
        _read_goals_source(user_id, workspace_id, now_iso),
        _read_backlog_source(user_id, workspace_id, now_iso),
        _read_suggestions_source(user_id, workspace_id, now_iso),
    )
    sources = [projects_src, *attention_srcs, goals_src, backlog_src, suggestions_src]
    raw_items = await _gather_raw_items(
        user_id,
        workspace_id,
        attention_rows=attention_rows,
        goal_views=goal_views,
        backlog_items=backlog_items,
        authorized=authorized,
        root=root,
        clock=clock,
        now_iso=now_iso,
        can_pin=can_pin,
    )

    prefs = _load_prefs(user_id, workspace_id)
    all_visible, snoozed_count = _apply_preferences_and_sort(
        raw_items,
        prefs,
        attention_service.dismissed_source_ids(workspace_id),
        clock,
        include_snoozed=include_snoozed,
    )
    scoped_items = _scope_items(all_visible, project_id)
    quadrants = _build_quadrants(scoped_items)
    critical_items = [i for i in scoped_items if i.critical_escalation]

    goal_outcomes = await _build_goal_outcomes(
        goal_views,
        user_id=user_id,
        workspace_id=workspace_id,
        authorized=authorized,
        root=root,
        project_filter=project_id,
    )
    agent_suggestions = await _build_suggestions(
        suggestion_rows,
        user_id=user_id,
        workspace_id=workspace_id,
        authorized=authorized,
        root=root,
        project_filter=project_id,
        backlog_items=backlog_items,
        goal_views=goal_views,
        attention_rows=attention_rows,
    )

    return HomeEisenhowerPayload(
        workspace_id=workspace_id,
        generated_at=now_iso,
        last_synced_at=now_iso,
        state=_projection_state(authorized, sources, scoped_items),
        authorized_projects=_summarize_projects(authorized, all_visible),
        active_project_id=project_id,
        counts=_build_counts(scoped_items, quadrants, len(critical_items), snoozed_count),
        critical_items=critical_items,
        quadrants=quadrants,
        items=scoped_items,
        goal_outcomes=goal_outcomes,
        agent_suggestions=agent_suggestions,
        sources=sources,
        preferences=EisenhowerUiPreferences(**prefs["ui_preferences"]),
        viewer_can_pin=can_pin,
    )


# ---------------------------------------------------------------------------
# Personal override, reset, snooze, and UI preference mutations
# ---------------------------------------------------------------------------


async def _find_live_item(
    user_id: str,
    workspace_id: str,
    item_id: str,
    *,
    expected_revision: str | None,
    now: datetime,
    can_read_attention: bool = False,
) -> EisenhowerItem:
    payload = await list_eisenhower_priorities(
        user_id,
        workspace_id,
        now=now,
        include_snoozed=True,
        can_read_attention=can_read_attention,
    )
    live = next((i for i in payload.items if i.item_id == item_id), None)
    if live is None:
        raise EisenhowerConflictError(
            "item_gone_or_answered",
            "This item was already answered or is no longer active; Home refreshed.",
        )
    if expected_revision is not None and expected_revision != live.source_revision:
        raise EisenhowerConflictError(
            "stale_revision",
            "This item changed since you loaded it; Home refreshed.",
            current_revision=live.source_revision,
        )
    return live


async def record_priority_override(
    user_id: str,
    workspace_id: str,
    *,
    item_id: str,
    quadrant: Quadrant,
    scope: OverrideScope = "item",
    reason: str = "",
    expected_revision: str | None = None,
    now: datetime | None = None,
    can_read_attention: bool = False,
) -> dict[str, Any]:
    """Record a personal Eisenhower quadrant override (item-only or preference rule).

    Never mutates canonical Attention/HITL/Backlog/Goal state, never delegates,
    never dismisses, and never alters deadlines.
    """
    clock = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    live = await _find_live_item(
        user_id,
        workspace_id,
        item_id,
        expected_revision=expected_revision,
        now=clock,
        can_read_attention=can_read_attention,
    )
    entry = {
        "quadrant": quadrant,
        "scope": scope,
        "reason": reason.strip()[:280],
        "recorded_at": clock.isoformat(),
        "recorded_revision": live.source_revision,
        "source_kind": live.source_kind,
        "project_id": live.project_ref.project_id,
    }
    with _pref_lock:
        prefs = _load_prefs(user_id, workspace_id)
        if scope == "preference":
            rk = _rule_key(live.source_kind, live.project_ref.project_id)
            prefs["preference_rules"][rk] = entry
            prefs["item_overrides"].pop(item_id, None)
        else:
            prefs["item_overrides"][item_id] = entry
        _save_prefs(user_id, workspace_id, prefs)
    return {
        "ok": True,
        "item_id": item_id,
        "quadrant": quadrant,
        "scope": scope,
        "recorded_revision": live.source_revision,
        "recorded_at": entry["recorded_at"],
        "reason": entry["reason"],
    }


async def _resolve_live_rule_key(
    user_id: str,
    workspace_id: str,
    item_id: str,
    clock: datetime,
    *,
    can_read_attention: bool = False,
) -> str | None:
    payload = await list_eisenhower_priorities(
        user_id,
        workspace_id,
        now=clock,
        include_snoozed=True,
        can_read_attention=can_read_attention,
    )
    live = next((i for i in payload.items if i.item_id == item_id), None)
    if live is None:
        return None
    return _rule_key(live.source_kind, live.project_ref.project_id)


async def reset_priority_override(
    user_id: str,
    workspace_id: str,
    *,
    item_id: str,
    scope: Literal["item", "preference", "all"] = "all",
    now: datetime | None = None,
    can_read_attention: bool = False,
) -> dict[str, Any]:
    """Reset a caller's personal quadrant override back to computed ordering."""
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise WorkspaceNotVisible(workspace_id)
    clock = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    live_rule_key = (
        await _resolve_live_rule_key(
            user_id,
            workspace_id,
            item_id,
            clock,
            can_read_attention=can_read_attention,
        )
        if scope in ("preference", "all")
        else None
    )
    cleared = False
    with _pref_lock:
        prefs = _load_prefs(user_id, workspace_id)
        if scope in ("item", "all") and item_id in prefs["item_overrides"]:
            prefs["item_overrides"].pop(item_id, None)
            cleared = True
        if live_rule_key and live_rule_key in prefs["preference_rules"]:
            prefs["preference_rules"].pop(live_rule_key, None)
            cleared = True
        if cleared:
            _save_prefs(user_id, workspace_id, prefs)
    return {"ok": True, "cleared": cleared, "item_id": item_id}


async def record_priority_snooze(
    user_id: str,
    workspace_id: str,
    *,
    item_id: str,
    reason: str = "",
    duration_minutes: int = 240,
    expected_revision: str | None = None,
    now: datetime | None = None,
    can_read_attention: bool = False,
) -> dict[str, Any]:
    """Record a personal snooze preference. Snooze != answer: never settles HITL."""
    clock = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    live = await _find_live_item(
        user_id,
        workspace_id,
        item_id,
        expected_revision=expected_revision,
        now=clock,
        can_read_attention=can_read_attention,
    )
    until = clock + timedelta(minutes=max(5, min(duration_minutes, 10080)))
    record = {
        "snoozed_at": clock.isoformat(),
        "snoozed_until": until.isoformat(),
        "snoozed_class": live.priority_class,
        "reason": reason.strip()[:280],
        "recorded_revision": live.source_revision,
    }
    with _pref_lock:
        prefs = _load_prefs(user_id, workspace_id)
        prefs["snoozes"][item_id] = record
        _save_prefs(user_id, workspace_id, prefs)
    return {"ok": True, "item_id": item_id, "snooze": record}


async def clear_priority_snooze(
    user_id: str,
    workspace_id: str,
    *,
    item_id: str,
) -> dict[str, Any]:
    """Clear a caller's personal snooze for one item."""
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise WorkspaceNotVisible(workspace_id)
    cleared = False
    with _pref_lock:
        prefs = _load_prefs(user_id, workspace_id)
        if item_id in prefs["snoozes"]:
            prefs["snoozes"].pop(item_id, None)
            _save_prefs(user_id, workspace_id, prefs)
            cleared = True
    return {"ok": True, "cleared": cleared, "item_id": item_id}


async def save_ui_preferences(
    user_id: str,
    workspace_id: str,
    *,
    widget_hidden: bool | None = None,
    view_mode: ViewMode | None = None,
) -> EisenhowerUiPreferences:
    """Persist personal Eisenhower widget visibility / view mode (never disables critical escalation)."""
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise WorkspaceNotVisible(workspace_id)
    with _pref_lock:
        prefs = _load_prefs(user_id, workspace_id)
        ui = dict(prefs["ui_preferences"])
        if widget_hidden is not None:
            ui["widget_hidden"] = widget_hidden
        if view_mode is not None:
            ui["view_mode"] = view_mode
        prefs["ui_preferences"] = ui
        _save_prefs(user_id, workspace_id, prefs)
    return EisenhowerUiPreferences(**ui)
