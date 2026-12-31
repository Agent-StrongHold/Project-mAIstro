"""Workspace graph-run comparison on maistro-server (H-55).

These routes do not keep a second metrics store. They group recent canonical
Attempts in one Workspace by model, node kind, or node id and rank the
buckets. A latency nobody measured stays absent and cannot win the
comparison. Feedback is not scored here: this door has no canonical thumb
store, so every bucket is treated as unmeasured on that term.

A caller outside the Workspace gets the same 404 a missing Workspace gets.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from maistro.runs.model import Attempt, AttemptStatus, NodeRun, Run
from maistro.runs.store import RunStore
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.runs import get_run_store
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/run-compare", tags=["run-compare"])

__all__ = [
    "compare_workspace_runs",
    "list_run_compare_group_fields",
    "router",
]

ALLOWED_GROUP_FIELDS = ("model_used", "node_kind", "node_id")
SCAN_LIMIT = 100
#: Cap how far a graph filter walks older Runs after newer Runs of other graphs.
MAX_RUN_SCAN = 1000
DEFAULT_WINDOW_SECONDS = 24 * 3600
MAX_WINDOW_SECONDS = 7 * 24 * 3600
W_SUCCESS = 0.5
W_LATENCY = 0.5
_TERMINAL = frozenset(
    {
        AttemptStatus.COMPLETED,
        AttemptStatus.FAILED,
        AttemptStatus.CANCELLED,
        AttemptStatus.TIMED_OUT,
    }
)

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]
Runs = Annotated[RunStore, Depends(get_run_store)]


def _window(seconds: int) -> int:
    return max(60, min(seconds, MAX_WINDOW_SECONDS))


def _payload(attempt: Attempt) -> dict[str, Any]:
    result = attempt.result
    if isinstance(result, BaseModel):
        dumped = result.model_dump(mode="json")
        return dumped if isinstance(dumped, dict) else {}
    return result if isinstance(result, dict) else {}


def _succeeded(attempt: Attempt, payload: dict[str, Any]) -> bool:
    """A physically completed Attempt can still carry a logical node failure."""
    if attempt.status is not AttemptStatus.COMPLETED:
        return False
    return not (payload.get("success") is False or payload.get("status") == "failed")


def _optional_int(mapping: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        if key not in mapping or mapping[key] is None:
            continue
        value = mapping[key]
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        return value
    return None


def _latency_ms(attempt: Attempt, payload: dict[str, Any], metrics: dict[str, Any]) -> int | None:
    """Return a measured latency, or None when nobody timed the Attempt.

    A missing metric is not zero. Elapsed Attempt time counts only when both
    timestamps exist; otherwise the latency stays absent and cannot win.
    """
    recorded = _optional_int(metrics, "latency_ms")
    if recorded is not None:
        return recorded
    recorded = _optional_int(payload, "latency_ms")
    if recorded is not None:
        return recorded
    if attempt.started_at is None or attempt.finished_at is None:
        return None
    elapsed = attempt.finished_at - attempt.started_at
    return max(0, int(elapsed.total_seconds() * 1000))


def _model_used(payload: dict[str, Any], metrics: dict[str, Any]) -> str:
    output = payload.get("output")
    mappings: list[dict[str, Any]] = [metrics, payload]
    if isinstance(output, dict):
        mappings.append(output)
    for mapping in mappings:
        raw = mapping.get("model_used", mapping.get("model"))
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _node_kind(run: Run, node_id: str) -> str:
    graph = run.graph.materialize()
    node = next((item for item in graph.nodes if item.node_id == node_id), None)
    return node.node_type if node is not None else ""


def _label(observation: dict[str, Any], group_by: str) -> str:
    raw = observation.get(group_by, "") or ""
    return raw if isinstance(raw, str) and raw else "(unset)"


def _p95(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def _normalize_faster(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if hi == lo:
        return [0.5 for _ in values]
    return [1.0 - ((value - lo) / (hi - lo)) for value in values]


def _normalize_measured(values: list[float | None]) -> list[float]:
    measured = [value for value in values if value is not None]
    if not measured:
        return [0.5 for _ in values]
    scale = dict(zip(measured, _normalize_faster(measured), strict=False))
    return [0.5 if value is None else scale[value] for value in values]


def _observation(run: Run, node_run: NodeRun, attempt: Attempt) -> dict[str, Any]:
    payload = _payload(attempt)
    metrics = attempt.metrics if isinstance(attempt.metrics, dict) else {}
    recorded = attempt.finished_at or attempt.created_at
    return {
        "node_id": node_run.node_id,
        "node_kind": _node_kind(run, node_run.node_id),
        "model_used": _model_used(payload, metrics),
        "succeeded": _succeeded(attempt, payload),
        "latency_ms": _latency_ms(attempt, payload, metrics),
        "graph_id": run.graph.graph_id,
        "recorded_at": recorded,
    }


async def _recent_runs(store: RunStore, workspace_id: str, *, graph_id: str) -> list[Run]:
    """Newest Runs in the Workspace, paging past other graphs when asked."""
    if not graph_id:
        return await store.list_recent_runs(workspace_id, limit=SCAN_LIMIT)
    matched: list[Run] = []
    offset = 0
    scanned = 0
    while len(matched) < SCAN_LIMIT and scanned < MAX_RUN_SCAN:
        page = await store.list_recent_runs(workspace_id, limit=SCAN_LIMIT, offset=offset)
        if not page:
            break
        scanned += len(page)
        offset += len(page)
        for run in page:
            if run.graph.graph_id != graph_id:
                continue
            matched.append(run)
            if len(matched) >= SCAN_LIMIT:
                break
        if len(page) < SCAN_LIMIT:
            break
    return matched


async def _observations(
    store: RunStore, workspace_id: str, *, graph_id: str, cutoff: datetime
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for run in await _recent_runs(store, workspace_id, graph_id=graph_id):
        for node_run in await store.list_node_runs(run.run_id):
            for attempt in await store.list_attempts(node_run.node_run_id):
                if attempt.status not in _TERMINAL:
                    continue
                row = _observation(run, node_run, attempt)
                if row["recorded_at"] < cutoff:
                    continue
                rows.append(row)
    return rows


def _buckets(observations: list[dict[str, Any]], group_by: str) -> dict[str, list[dict[str, Any]]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in observations:
        buckets.setdefault(_label(row, group_by), []).append(row)
    return buckets


def _bucket_p95(rows: list[dict[str, Any]]) -> float | None:
    measured = [row["latency_ms"] for row in rows if row["latency_ms"] is not None]
    p95 = _p95(measured)
    return None if p95 is None else float(p95)


def _variant_row(
    label: str,
    rows: list[dict[str, Any]],
    success_rate: float,
    p95: float | None,
    latency_score: float,
) -> dict[str, Any]:
    return {
        "label": label,
        "count": len(rows),
        "succeeded": sum(1 for row in rows if row["succeeded"]),
        "success_rate": round(success_rate, 4),
        "p95_latency_ms": None if p95 is None else int(p95),
        "latency_measured": p95 is not None,
        "feedback_measured": False,
        "composite_score": round(W_SUCCESS * success_rate + W_LATENCY * latency_score, 4),
    }


def _rank(observations: list[dict[str, Any]], group_by: str) -> list[dict[str, Any]]:
    buckets = _buckets(observations, group_by)
    if not buckets:
        return []
    labels = list(buckets)
    success_rates = [
        sum(1 for row in buckets[label] if row["succeeded"]) / len(buckets[label])
        for label in labels
    ]
    p95s = [_bucket_p95(buckets[label]) for label in labels]
    norm_lat = _normalize_measured(p95s)
    ranked = [
        _variant_row(label, buckets[label], success_rates[index], p95s[index], norm_lat[index])
        for index, label in enumerate(labels)
    ]
    # Equal scores keep a measured latency ahead of the unmeasured midpoint.
    ranked.sort(
        key=lambda row: (row["composite_score"], row["latency_measured"]),
        reverse=True,
    )
    for rank, row in enumerate(ranked, 1):
        row["rank"] = rank
    return ranked


async def _require_member(store: WorkspaceStore, workspace_id: str, auth: Any) -> None:
    await require_workspace_membership(store, workspace_id, user_id(auth))


@router.get("/group-fields")
async def list_run_compare_group_fields(
    workspace_id: str, auth: RequireAuth, store: Workspaces
) -> list[str]:
    """Group fields this comparison accepts."""
    await _require_member(store, workspace_id, auth)
    return list(ALLOWED_GROUP_FIELDS)


@router.get("")
async def compare_workspace_runs(
    workspace_id: str,
    auth: RequireAuth,
    store: Workspaces,
    runs: Runs,
    graph_id: str = Query(default=""),
    group_by: str = Query(default="model_used"),
    window_seconds: int = Query(default=DEFAULT_WINDOW_SECONDS, ge=60),
) -> dict[str, Any]:
    """Rank recent Attempts in this Workspace by the chosen group field."""
    await _require_member(store, workspace_id, auth)
    if group_by not in ALLOWED_GROUP_FIELDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"group_by must be one of {ALLOWED_GROUP_FIELDS!r}",
        )
    cutoff = datetime.now(UTC) - timedelta(seconds=_window(window_seconds))
    variants = _rank(
        await _observations(runs, workspace_id, graph_id=graph_id, cutoff=cutoff),
        group_by,
    )
    winner = variants[0]["label"] if variants else ""
    return {
        "workspace_id": workspace_id,
        "graph_id": graph_id,
        "group_by": group_by,
        "variants": variants,
        "winner": winner,
    }
