"""Unified CodeSaber-class Workshop run stream projection (`subscribe_runs`).

Implements Slice 1C of ADR-121626-c306 / SPEC-121626-52fd:

- Projects allowlisted, typed canonical events strictly from local canonical
  services (`services.dag_run_inspection`, `services.attention`, and read-only
  `engine.run_store`) for one authorized Workspace.
- Performs ZERO outbound network or GitHub API calls on request paths.
- Strips raw prompts, messages, credentials, and secrets via both strict
  per-event field allowlists and recursive defense-in-depth scrubbing.
- Stamps every event with the four Workshop trust fields (`actor`, `tier`,
  `wait_age`, `origin`) so optional Workshop modules bind without inventing
  client-side attribution.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from maistro.builders.named_ops import named_ops_from_metadata
from maistro.builders.worktree_resume import WORKTREE_RESUME_EVIDENCE_KEY
from maistro.runs.lineage import UNKNOWN_COST, export_run_evidence_bundle
from maistro.runs.model import AttemptStatus
from maistro.runs.store import RunNotFound
from services import engine as engine_service
from services.attention import (
    DEFAULT_STALE_HEARTBEAT_THRESHOLD,
    INTERRUPTION_FOR_CLASS,
    list_attention,
)
from services.dag_run_inspection import list_visible_runs, visible_run_detail
from services.dag_run_store import MAX_RUNS
from services.stacked_run_decisions import STACKED_RUN_SOURCE_KIND
from services.workshop_events import (
    collect_workspace_quota_pace,
    default_workshop_event_bus,
    serialize_local_ci_checks,
)
from services.workspace_authority import is_member

ALLOWED_STREAM_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "snapshot",
        "attempt.started",
        "attempt.heartbeat",
        "attempt.op",
        "attempt.retro",
        "verification.verdict",
        "gate.queued",
        "gate.resolved",
        "run.stale",
        "ci.trunk_incident",
        "quota.pace",
        "worktree.salvaged",
    }
)

_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "prompt",
        "prompts",
        "raw_prompt",
        "system_prompt",
        "messages",
        "secret",
        "secrets",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "password",
        "passwd",
        "authorization",
        "cookie",
        "cookies",
        "private_key",
        "credential",
        "credentials",
    }
)

_SECRET_VALUE_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._-]+|sk-[A-Za-z0-9]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|AIza[0-9A-Za-z_-]{16,})"
)

_GATE_ATTENTION_KINDS: frozenset[str] = frozenset(
    {
        "hitl_node_run",
        STACKED_RUN_SOURCE_KIND,
        "builders_repair_exhausted",
        "evolve_pack_promotion",
        "mandatory_effect_approval",
    }
)

_ALLOWED_OP_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "event_type",
        "op",
        "role",
        "capability",
        "node_id",
        "status",
        "seq",
        "timestamp",
    }
)

_ALLOWED_NAMED_OP_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "tool",
        "ok",
        "error_code",
        "args_digest",
        "pack_id",
        "trust",
        "status",
        "stop_reason",
        "node_id",
        "stage",
        "role",
        "capability",
    }
)


def _scrub_string(value: str) -> str:
    return _SECRET_VALUE_RE.sub("[REDACTED]", value)


def _sanitize_value(value: Any) -> Any:
    """Defense-in-depth recursive allowlist scrubber removing forbidden keys and secret tokens."""
    if isinstance(value, str):
        return _scrub_string(value)
    if isinstance(value, BaseModel):
        return _sanitize_value(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if key_str.lower() in _FORBIDDEN_KEYS:
                continue
            sanitized[key_str] = _sanitize_value(item)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value]
    return value


def _wait_age_seconds(timestamp_iso: str | None, *, now: datetime) -> int:
    if not timestamp_iso:
        return 0
    try:
        parsed = datetime.fromisoformat(timestamp_iso.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return max(0, int((now - parsed).total_seconds()))


def _envelope(
    *,
    event_type: str,
    seq: int,
    workspace_id: str,
    timestamp: str,
    actor: str,
    tier: str,
    wait_age: int,
    origin: str,
    payload: Mapping[str, Any],
    run_id: str | None = None,
    node_run_id: str | None = None,
    attempt_id: str | None = None,
) -> dict[str, Any]:
    if event_type not in ALLOWED_STREAM_EVENT_TYPES:
        raise ValueError(f"Stream event type {event_type!r} is not allowlisted")
    return {
        "event_type": event_type,
        "seq": seq,
        "workspace_id": workspace_id,
        "timestamp": timestamp,
        "run_id": run_id,
        "node_run_id": node_run_id,
        "attempt_id": attempt_id,
        "actor": actor,
        "tier": tier,
        "wait_age": max(0, int(wait_age)),
        "origin": origin,
        "payload": _sanitize_value(dict(payload)),
    }


def _optional_run_store() -> Any | None:
    try:
        engine = engine_service.get_engine()
    except RuntimeError:
        return None
    return getattr(engine, "run_store", None)


def _attempt_metadata_events(
    att_meta: Mapping[str, Any] | None,
    *,
    run_id: str,
    node_run_id: str,
    node_id: str,
    attempt_id: str,
    started_at: str | None,
    finished_at: str | None,
    now: datetime,
    now_iso: str,
) -> list[tuple[str, dict[str, Any]]]:
    if att_meta is None:
        return []
    events: list[tuple[str, dict[str, Any]]] = []
    wt_evidence = att_meta.get(WORKTREE_RESUME_EVIDENCE_KEY)
    if isinstance(wt_evidence, Mapping):
        salvaged_at = str(
            wt_evidence.get("resumed_at")
            or wt_evidence.get("salvaged_at")
            or finished_at
            or now_iso
        )
        branch = str(wt_evidence.get("branch") or "")
        digest = str(
            wt_evidence.get("tree_digest_after")
            or wt_evidence.get("salvage_tree_digest")
            or wt_evidence.get("tree_digest")
            or ""
        )
        events.append(
            (
                f"worktree.salvaged:{run_id}:{attempt_id}:{digest or branch}",
                {
                    "event_type": "worktree.salvaged",
                    "run_id": run_id,
                    "node_run_id": node_run_id,
                    "attempt_id": attempt_id,
                    "timestamp": salvaged_at,
                    "actor": "System",
                    "tier": "info",
                    "wait_age": _wait_age_seconds(salvaged_at, now=now),
                    "origin": "builders.worktree_resume",
                    "payload": {
                        "branch": branch,
                        "source": str(wt_evidence.get("source") or "worktree_resume"),
                        "tree_digest": digest,
                        "patch_applied": bool(wt_evidence.get("patch_applied", False)),
                        "conflicts": list(wt_evidence.get("conflicts") or ()),
                        "files_salvaged": list(
                            wt_evidence.get("files_salvaged")
                            or wt_evidence.get("untracked_restored")
                            or ()
                        ),
                        "warning": str(wt_evidence.get("warning") or ""),
                    },
                },
            )
        )

    for op_entry in named_ops_from_metadata(att_meta):
        op_name = str(op_entry.get("op") or "").strip()
        if not op_name:
            continue
        op_step = op_entry.get("step")
        op_attempt_id = str(op_entry.get("attempt_id") or attempt_id)
        raw_op_payload = op_entry.get("payload")
        allowlisted_op_payload = (
            {
                key: raw_op_payload[key]
                for key in _ALLOWED_NAMED_OP_PAYLOAD_KEYS
                if key in raw_op_payload
            }
            if isinstance(raw_op_payload, Mapping)
            else {}
        )
        op_ts = str(finished_at or started_at or now_iso)
        events.append(
            (
                f"attempt.op:named:{run_id}:{op_attempt_id}:{op_step}:{op_name}",
                {
                    "event_type": "attempt.op",
                    "run_id": run_id,
                    "node_run_id": node_run_id,
                    "attempt_id": op_attempt_id or attempt_id,
                    "timestamp": op_ts,
                    "actor": "Agent",
                    "tier": "info",
                    "wait_age": _wait_age_seconds(op_ts, now=now),
                    "origin": "builders.named_ops",
                    "payload": {
                        "op": op_name,
                        "step": op_step,
                        "attempt_id": op_attempt_id or attempt_id,
                        "node_id": node_id,
                        **allowlisted_op_payload,
                    },
                },
            )
        )
    return events


async def _canonical_events_for_run(
    *,
    run_store: Any,
    run_id: str,
    workspace_id: str,
    now: datetime,
) -> tuple[list[tuple[str, dict[str, Any]]], float | str]:
    """Extract allowlisted canonical Attempt/Retro/Verdict/Heartbeat events for one Run."""
    try:
        bundle = await export_run_evidence_bundle(run_store, run_id)
    except RunNotFound:
        return [], UNKNOWN_COST
    if bundle.workspace_id != workspace_id:
        return [], UNKNOWN_COST

    emitted: list[tuple[str, dict[str, Any]]] = []
    now_iso = now.isoformat()

    for nr in bundle.node_runs:
        node_run_id = str(nr.get("node_run_id") or "")
        node_id = str(nr.get("node_id") or "")
        node_name = str(nr.get("node_name") or "")
        for att in nr.get("attempts", []):
            attempt_id = str(att.get("attempt_id") or "")
            started_at = att.get("started_at")
            status = str(att.get("status") or "")
            emitted.append(
                (
                    f"attempt.started:{run_id}:{attempt_id}:{status}",
                    {
                        "event_type": "attempt.started",
                        "run_id": run_id,
                        "node_run_id": node_run_id,
                        "attempt_id": attempt_id,
                        "timestamp": started_at or now_iso,
                        "actor": "Agent",
                        "tier": "info",
                        "wait_age": _wait_age_seconds(started_at, now=now),
                        "origin": "runs",
                        "payload": {
                            "node_id": node_id,
                            "node_name": node_name,
                            "ordinal": att.get("ordinal"),
                            "status": status,
                            "runtime_id": att.get("runtime_id"),
                            "started_at": started_at,
                            "finished_at": att.get("finished_at"),
                        },
                    },
                )
            )
            # Extract worktree salvage/resume and named-ops journal evidence from canonical Attempts.
            att_model = await run_store.get_attempt(attempt_id) if attempt_id else None
            att_result = getattr(att_model, "result", None) if att_model is not None else None
            raw_meta = (
                att_result.get("metadata")
                if isinstance(att_result, Mapping)
                else getattr(att_result, "metadata", None)
            )
            att_meta = raw_meta if isinstance(raw_meta, Mapping) else None
            emitted.extend(
                _attempt_metadata_events(
                    att_meta,
                    run_id=run_id,
                    node_run_id=node_run_id,
                    node_id=node_id,
                    attempt_id=attempt_id,
                    started_at=started_at,
                    finished_at=att.get("finished_at"),
                    now=now,
                    now_iso=now_iso,
                )
            )
            issued_at = att.get("lease_issued_at")
            expires_at = att.get("lease_expires_at")
            if status == AttemptStatus.RUNNING.value and issued_at:
                age_s = _wait_age_seconds(issued_at, now=now)
                threshold_s = int(DEFAULT_STALE_HEARTBEAT_THRESHOLD.total_seconds())
                emitted.append(
                    (
                        f"attempt.heartbeat:{run_id}:{attempt_id}:{issued_at}",
                        {
                            "event_type": "attempt.heartbeat",
                            "run_id": run_id,
                            "node_run_id": node_run_id,
                            "attempt_id": attempt_id,
                            "timestamp": issued_at,
                            "actor": "System",
                            "tier": "blocking" if age_s > threshold_s else "info",
                            "wait_age": age_s,
                            "origin": "runs.lease",
                            "payload": {
                                "issued_at": issued_at,
                                "expires_at": expires_at,
                                "age_s": age_s,
                                "healthy": age_s <= threshold_s,
                            },
                        },
                    )
                )

    for retro in bundle.attempt_retros:
        att_id = str(retro.get("attempt_id") or "")
        nr_id = str(retro.get("node_run_id") or "")
        created_at = str(retro.get("created_at") or now_iso)
        source = str(retro.get("source") or "mined")
        emitted.append(
            (
                f"attempt.retro:{run_id}:{att_id}:{source}",
                {
                    "event_type": "attempt.retro",
                    "run_id": run_id,
                    "node_run_id": nr_id or None,
                    "attempt_id": att_id or None,
                    "timestamp": created_at,
                    "actor": "Agent" if source == "agent" else "System",
                    "tier": "info",
                    "wait_age": _wait_age_seconds(created_at, now=now),
                    "origin": "builders.retro",
                    "payload": {
                        "source": source,
                        "outcome": str(retro.get("outcome") or ""),
                        "what_tried": list(retro.get("what_tried") or ()),
                        "what_worked": list(retro.get("what_worked") or ()),
                        "what_didnt": list(retro.get("what_didnt") or ()),
                        "what_next": list(retro.get("what_next") or ()),
                        "files_changed": list(retro.get("files_changed") or ()),
                        "created_at": created_at,
                    },
                },
            )
        )

    for report in bundle.verification_reports:
        att_id = str(report.get("attempt_id") or "")
        nr_id = str(report.get("node_run_id") or "")
        verdict = str(report.get("verdict") or "BLOCKED")
        tampered = bool(report.get("tampered", False))
        tier = "blocking" if tampered or verdict in {"BLOCKED", "NEEDS-DEEP-REVIEW"} else "info"
        emitted.append(
            (
                f"verification.verdict:{run_id}:{att_id}:{verdict}",
                {
                    "event_type": "verification.verdict",
                    "run_id": run_id,
                    "node_run_id": nr_id or None,
                    "attempt_id": att_id or None,
                    "timestamp": now_iso,
                    "actor": "Gate",
                    "tier": tier,
                    "wait_age": 0,
                    "origin": "builders.verifier",
                    "payload": {
                        "verdict": verdict,
                        "tampered": tampered,
                        "findings": list(report.get("findings") or ()),
                        "acceptance": list(report.get("acceptance") or ()),
                        "derived_acs": list(report.get("derived_acs") or ()),
                        "ac_issues": list(report.get("ac_issues") or ()),
                        "tree_digest_before": str(report.get("tree_digest_before") or ""),
                        "tree_digest_after": str(report.get("tree_digest_after") or ""),
                        "secondary_lanes": list(report.get("secondary_lanes") or ()),
                        "local_ci_checks": serialize_local_ci_checks(report.get("local_ci_checks")),
                        "summary": str(report.get("summary") or ""),
                    },
                },
            )
        )

    return emitted, bundle.total_cost_usd


def _projection_op_events(
    run_summary: Mapping[str, Any],
    *,
    now: datetime,
) -> list[tuple[str, dict[str, Any]]]:
    """Project allowlisted op and gate-resolved events from local run summaries."""
    run_id = str(run_summary.get("id") or "")
    now_iso = now.isoformat()
    out: list[tuple[str, dict[str, Any]]] = []
    raw_events = run_summary.get("events")
    if not isinstance(raw_events, list):
        return out
    for idx, ev in enumerate(raw_events[-25:]):
        if not isinstance(ev, Mapping):
            continue
        ev_type = str(ev.get("event_type") or "")
        seq_val = ev.get("seq", idx + 1)
        ts = str(ev.get("timestamp") or now_iso)
        if ev_type in {"hitl_resolved", "gate_resolved", "gate.resolved"}:
            out.append(
                (
                    f"gate.resolved:{run_id}:{seq_val}",
                    {
                        "event_type": "gate.resolved",
                        "run_id": run_id,
                        "node_run_id": None,
                        "attempt_id": None,
                        "timestamp": ts,
                        "actor": "You",
                        "tier": "info",
                        "wait_age": _wait_age_seconds(ts, now=now),
                        "origin": "hitl",
                        "payload": {
                            "source_id": str(ev.get("source_id") or run_id),
                            "resolution": str(ev.get("resolution") or "resolved"),
                            "resolved_at": ts,
                        },
                    },
                )
            )
            continue

        filtered = {k: ev.get(k) for k in _ALLOWED_OP_EVENT_KEYS if k in ev}
        if not filtered:
            continue
        out.append(
            (
                f"attempt.op:{run_id}:{seq_val}:{ev_type}",
                {
                    "event_type": "attempt.op",
                    "run_id": run_id,
                    "node_run_id": None,
                    "attempt_id": None,
                    "timestamp": ts,
                    "actor": "Agent",
                    "tier": "info",
                    "wait_age": _wait_age_seconds(ts, now=now),
                    "origin": "runs.events",
                    "payload": filtered,
                },
            )
        )
    return out


def _attention_stream_events(
    attention_body: Mapping[str, Any],
    *,
    now: datetime,
) -> tuple[list[tuple[str, dict[str, Any]]], int, int]:
    """Project `gate.queued` and `run.stale` stream events from canonical Attention."""
    now_iso = now.isoformat()
    emitted: list[tuple[str, dict[str, Any]]] = []
    pending_gates = 0
    stale_runs = 0
    items = attention_body.get("items")
    if not isinstance(items, list):
        return emitted, 0, 0

    for item in items:
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("source_kind") or "")
        source_id = str(item.get("source_id") or "")
        att_class = str(item.get("attention_class") or "queued")
        tier = INTERRUPTION_FOR_CLASS.get(att_class, "queued")
        reason = str(item.get("reason") or "")
        evidence = item.get("evidence")
        ev_map = dict(evidence) if isinstance(evidence, Mapping) else {}
        run_id = str(ev_map.get("run_id") or source_id.split("/", 1)[0] or "")

        if kind == "stale_worker_heartbeat":
            stale_runs += 1
            emitted.append(
                (
                    f"run.stale:{source_id}:{ev_map.get('telemetry_state')}",
                    {
                        "event_type": "run.stale",
                        "run_id": run_id or None,
                        "node_run_id": None,
                        "attempt_id": ev_map.get("attempt_id"),
                        "timestamp": now_iso,
                        "actor": "System",
                        "tier": tier,
                        "wait_age": int(ev_map.get("heartbeat_age_s") or 0),
                        "origin": "attention",
                        "payload": {
                            "run_id": run_id,
                            "telemetry_state": str(ev_map.get("telemetry_state") or "missing"),
                            "heartbeat_age_s": ev_map.get("heartbeat_age_s"),
                            "threshold_s": ev_map.get("threshold_s"),
                            "attention_class": att_class,
                            "reason": reason,
                        },
                    },
                )
            )
            continue

        if kind == "ci_trunk_incident":
            signature = str(ev_map.get("signature") or source_id)
            affected_run_ids = [str(r) for r in (ev_map.get("affected_run_ids") or ())]
            emitted.append(
                (
                    f"ci.trunk_incident:{signature}:{','.join(sorted(affected_run_ids))}",
                    {
                        "event_type": "ci.trunk_incident",
                        "run_id": affected_run_ids[0] if affected_run_ids else None,
                        "node_run_id": None,
                        "attempt_id": None,
                        "timestamp": now_iso,
                        "actor": "System",
                        "tier": "blocking",
                        "wait_age": 0,
                        "origin": "builders.ci_triage",
                        "payload": {
                            "signature": signature,
                            "affected_run_ids": affected_run_ids,
                            "affected_lanes": list(
                                ev_map.get("affected_lanes") or affected_run_ids
                            ),
                            "lane_count": int(ev_map.get("lane_count") or len(affected_run_ids)),
                            "classification": str(ev_map.get("classification") or "trunk_incident"),
                            "is_dependency_advisory": bool(
                                ev_map.get("is_dependency_advisory", False)
                            ),
                            "why": str(ev_map.get("why") or reason),
                            "actions": list(
                                ev_map.get("actions") or ["pause_affected", "resume_when_green"]
                            ),
                        },
                    },
                )
            )
            continue

        if kind in _GATE_ATTENTION_KINDS:
            pending_gates += 1
            gate_payload: dict[str, Any] = {
                "source_kind": kind,
                "source_id": source_id,
                "attention_class": att_class,
                "reason": reason,
                "answer_href": item.get("answer_href"),
                "actions": list(ev_map.get("actions") or ()),
            }
            if kind == "mandatory_effect_approval":
                gate_payload["effect_class"] = ev_map.get("effect_class")
                gate_payload["mandatory_approval"] = True
                gate_payload["autonomy_mode"] = ev_map.get("autonomy_mode")
            emitted.append(
                (
                    f"gate.queued:{kind}:{source_id}:{att_class}",
                    {
                        "event_type": "gate.queued",
                        "run_id": run_id or None,
                        "node_run_id": None,
                        "attempt_id": None,
                        "timestamp": now_iso,
                        "actor": "Gate",
                        "tier": tier,
                        "wait_age": 0,
                        "origin": "attention",
                        "payload": gate_payload,
                    },
                )
            )

    return emitted, pending_gates, stale_runs


async def collect_workspace_stream_batch(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]] | None:
    """Collect snapshot payload + keyed allowlisted stream events for one Workspace.

    Returns ``None`` when ``user_id`` is not a member of ``workspace_id`` or
    the Workspace does not exist (fail-closed, non-disclosing).
    """
    moment = now or datetime.now(UTC)
    if not await is_member(user_id, workspace_id):
        return None

    visible_runs = [
        run
        for run in await list_visible_runs(user_id, limit=MAX_RUNS)
        if str(run.get("workspace_id") or "") == workspace_id
    ]
    attention_body = await list_attention(user_id, workspace_id, now=moment)
    if attention_body is None:
        return None

    run_store = _optional_run_store()
    events: list[tuple[str, dict[str, Any]]] = []
    run_snapshots: list[dict[str, Any]] = []

    for run_summary in visible_runs:
        run_id = str(run_summary.get("id") or "")
        canonical_id = str(run_summary.get("canonical_run_id") or run_id)
        total_cost: float | str = UNKNOWN_COST
        if run_store is not None and canonical_id:
            canonical_events, total_cost = await _canonical_events_for_run(
                run_store=run_store,
                run_id=canonical_id,
                workspace_id=workspace_id,
                now=moment,
            )
            events.extend(canonical_events)
        detail = await visible_run_detail(user_id, run_id) if run_id else None
        events.extend(_projection_op_events(detail or run_summary, now=moment))
        run_snapshots.append(
            {
                "run_id": run_id,
                "canonical_run_id": canonical_id,
                "dag_id": str(run_summary.get("dag_id") or ""),
                "status": str(run_summary.get("status") or ""),
                "started_at": run_summary.get("started_at"),
                "finished_at": run_summary.get("finished_at"),
                "node_states": dict(run_summary.get("node_states") or {}),
                "cost_usd": total_cost,
            }
        )

    attention_events, pending_gates, stale_runs = _attention_stream_events(
        attention_body, now=moment
    )
    events.extend(attention_events)

    # Advisory quota pacing & shadow-price snapshots (strictly UNKNOWN != 0%).
    now_iso = moment.isoformat()
    for pace in collect_workspace_quota_pace(workspace_id, now=moment):
        provider = str(pace.get("provider") or "workspace-default")
        window = str(pace.get("window") or "hourly")
        status = str(pace.get("status") or "unknown")
        tier = (
            "blocking"
            if status == "exhausted"
            else "queued"
            if status in {"hot", "unknown"}
            else "info"
        )
        events.append(
            (
                f"quota.pace:{provider}:{window}:{status}",
                {
                    "event_type": "quota.pace",
                    "run_id": None,
                    "node_run_id": None,
                    "attempt_id": None,
                    "timestamp": now_iso,
                    "actor": "System",
                    "tier": tier,
                    "wait_age": 0,
                    "origin": "quota.pacing",
                    "payload": pace,
                },
            )
        )

    # Emit worktree.salvaged events recorded via Workshop Event Bus receipts.
    for receipt in default_workshop_event_bus.list_receipts(workspace_id, limit=50):
        artifact = receipt.salvage_artifact
        if receipt.action_taken != "salvage_worktree" or not isinstance(artifact, Mapping):
            continue
        salvaged_at = str(artifact.get("salvaged_at") or receipt.recorded_at or now_iso)
        events.append(
            (
                f"worktree.salvaged:receipt:{receipt.receipt_id}",
                {
                    "event_type": "worktree.salvaged",
                    "run_id": receipt.run_id,
                    "node_run_id": None,
                    "attempt_id": None,
                    "timestamp": salvaged_at,
                    "actor": "System",
                    "tier": "info",
                    "wait_age": _wait_age_seconds(salvaged_at, now=moment),
                    "origin": "builders.worktree_resume",
                    "payload": {
                        "branch": str(artifact.get("branch") or ""),
                        "source": str(artifact.get("source") or "quarantine_salvage"),
                        "tree_digest": str(artifact.get("tree_digest") or ""),
                        "patch_applied": False,
                        "conflicts": list(artifact.get("conflicts") or ()),
                        "files_salvaged": list(artifact.get("files_salvaged") or ()),
                        "warning": str(artifact.get("warning") or ""),
                    },
                },
            )
        )

    att_summary = attention_body.get("summary")
    snapshot_payload = {
        "runs": run_snapshots,
        "attention_summary": dict(att_summary) if isinstance(att_summary, Mapping) else {},
        "pending_gates_count": pending_gates,
        "stale_runs_count": stale_runs,
    }
    return snapshot_payload, events


def format_sse_frame(envelope: Mapping[str, Any]) -> str:
    """Serialize one allowlisted event envelope as an SSE frame."""
    event_type = str(envelope["event_type"])
    return f"event: {event_type}\ndata: {json.dumps(envelope, default=str)}\n\n"


async def stream_workspace_events(
    *,
    user_id: str,
    workspace_id: str,
    is_disconnected: Any,
    once: bool = False,
    poll_interval_s: float = 1.0,
) -> AsyncIterator[str]:
    """Yield allowlisted SSE frames for one authorized Workspace (`subscribe_runs`)."""
    seq = 0
    seen_keys: set[str] = set()
    last_snapshot: str | None = None

    while True:
        if await is_disconnected():
            break
        now = datetime.now(UTC)
        batch = await collect_workspace_stream_batch(user_id, workspace_id, now=now)
        if batch is None:
            # Membership revoked or Workspace removed: terminate stream immediately.
            break

        snapshot_payload, keyed_events = batch
        # The snapshot is the only frame that carries the run list, each run's
        # status and node states, and its cost, so it is sent again whenever
        # any of that changes: a run admitted after the client subscribed, or
        # one that finished, must reach a client that stays connected.
        snapshot_state = json.dumps(snapshot_payload, sort_keys=True, default=str)
        if snapshot_state != last_snapshot:
            last_snapshot = snapshot_state
            seq += 1
            snap_env = _envelope(
                event_type="snapshot",
                seq=seq,
                workspace_id=workspace_id,
                timestamp=now.isoformat(),
                actor="System",
                tier="info",
                wait_age=0,
                origin="workshop.stream",
                payload=snapshot_payload,
            )
            yield format_sse_frame(snap_env)

        for dedupe_key, raw in keyed_events:
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            seq += 1
            env = _envelope(
                event_type=str(raw["event_type"]),
                seq=seq,
                workspace_id=workspace_id,
                timestamp=str(raw["timestamp"]),
                actor=str(raw["actor"]),
                tier=str(raw["tier"]),
                wait_age=int(raw["wait_age"]),
                origin=str(raw["origin"]),
                payload=raw["payload"],
                run_id=raw.get("run_id"),
                node_run_id=raw.get("node_run_id"),
                attempt_id=raw.get("attempt_id"),
            )
            yield format_sse_frame(env)

        if once:
            break

        yield ": keepalive\n\n"
        await asyncio.sleep(poll_interval_s)
