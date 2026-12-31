"""Workspace node latency and token reads (H-30).

These routes do not keep a second metrics store. They read the canonical
Attempt records already filed under this Workspace's Runs. A field nobody
measured stays absent. A caller outside the Workspace gets the same 404 a
missing Workspace gets.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from maistro.runs.model import Attempt, AttemptStatus, NodeRun, Run
from maistro.runs.store import RunStore
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/run-metrics", tags=["run-metrics"])

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]

SCAN_LIMIT = 100
DEFAULT_WINDOW_SECONDS = 3600
MAX_WINDOW_SECONDS = 7 * 24 * 3600
MAX_OBSERVATION_LIMIT = 1000
_TERMINAL = frozenset(
    {
        AttemptStatus.COMPLETED,
        AttemptStatus.FAILED,
        AttemptStatus.CANCELLED,
        AttemptStatus.TIMED_OUT,
    }
)


def _container(request: Request) -> Any:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No runtime container is configured",
        )
    return container


def _run_store(container: Any) -> RunStore:
    store = getattr(container, "run_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return cast(RunStore, store)


def _window(seconds: int) -> int:
    return max(60, min(seconds, MAX_WINDOW_SECONDS))


def _payload(attempt: Attempt) -> dict[str, Any]:
    result = attempt.result
    dump = getattr(result, "model_dump", None)
    if callable(dump):
        dumped = dump()
        return dumped if isinstance(dumped, dict) else {}
    return result if isinstance(result, dict) else {}


def _metrics(attempt: Attempt) -> dict[str, Any]:
    return attempt.metrics if isinstance(attempt.metrics, dict) else {}


def _evidence(payload: dict[str, Any]) -> dict[str, Any]:
    """Envelope fields overlaid with the wrapped node output.

    ``BaseNode.run()`` wraps the typed output in a ``NodeResult`` envelope
    without populating the envelope's model/token fields; for LLM nodes the
    measured usage lives inside ``output`` (e.g. ``LlmSummarizeOut``
    ``model_used``/``tokens_in``/``tokens_out``). The executor persists that
    envelope unchanged, so evidence must be read one level down. Default
    zeros there are unmeasured, never evidence.
    """
    merged = dict(payload)
    output = payload.get("output")
    if isinstance(output, dict):
        for key, value in output.items():
            if value is None or (
                isinstance(value, int) and not isinstance(value, bool) and value == 0
            ):
                continue
            merged.setdefault(key, value)
    return merged


def _optional_int(mapping: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        if key not in mapping or mapping[key] is None:
            continue
        value = mapping[key]
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        return value
    return None


def _optional_float(mapping: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key not in mapping or mapping[key] is None:
            continue
        value = mapping[key]
        if isinstance(value, bool) or not isinstance(value, int | float):
            continue
        return float(value)
    return None


def _latency_ms(attempt: Attempt, payload: dict[str, Any], metrics: dict[str, Any]) -> int | None:
    recorded = _optional_int(metrics, "latency_ms")
    if recorded is not None:
        return recorded
    if "latency_ms" in payload:
        recorded = _optional_int(payload, "latency_ms")
        if recorded is not None:
            return recorded
    if attempt.started_at is None or attempt.finished_at is None:
        return None
    elapsed = attempt.finished_at - attempt.started_at
    return max(0, int(elapsed.total_seconds() * 1000))


def _model_used(payload: dict[str, Any], metrics: dict[str, Any]) -> str:
    for mapping in (metrics, payload):
        raw = mapping.get("model_used", mapping.get("model"))
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _node_kind(run: Run, node_id: str) -> str:
    graph = run.graph.materialize()
    node = next((item for item in graph.nodes if item.node_id == node_id), None)
    return node.node_type if node is not None else ""


def _observation(run: Run, node_run: NodeRun, attempt: Attempt) -> dict[str, Any]:
    payload = _evidence(_payload(attempt))
    metrics = _metrics(attempt)
    model = _model_used(payload, metrics)
    tokens_in = _optional_int(metrics, "tokens_in", "input_tokens")
    tokens_out = _optional_int(metrics, "tokens_out", "output_tokens")
    if tokens_in is None and model:
        tokens_in = _optional_int(payload, "tokens_in", "input_tokens")
    if tokens_out is None and model:
        tokens_out = _optional_int(payload, "tokens_out", "output_tokens")
    cost = _optional_float(metrics, "cost_usd", "cost")
    if cost is None and model:
        cost = _optional_float(payload, "cost_usd")
    recorded = attempt.finished_at or attempt.created_at
    return {
        "run_id": run.run_id,
        "node_id": node_run.node_id,
        "node_kind": _node_kind(run, node_run.node_id),
        "project_id": run.project_id,
        "dag_id": run.graph.graph_id,
        "phase": attempt.status.value,
        "latency_ms": _latency_ms(attempt, payload, metrics),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_usd": cost,
        "model_used": model,
        "node_run_id": node_run.node_run_id,
        "attempt_id": attempt.attempt_id,
        "workspace_id": run.workspace_id,
        "recorded_at": recorded.isoformat(),
        "_recorded": recorded,
    }


async def _observations(store: RunStore, workspace_id: str) -> list[dict[str, Any]]:
    runs = await store.list_recent_runs(workspace_id, limit=SCAN_LIMIT)
    rows: list[dict[str, Any]] = []
    for run in runs:
        for node_run in await store.list_node_runs(run.run_id):
            for attempt in await store.list_attempts(node_run.node_run_id):
                if attempt.status not in _TERMINAL:
                    continue
                rows.append(_observation(run, node_run, attempt))
    return rows


def _recorded_at(row: dict[str, Any]) -> datetime:
    recorded = row["_recorded"]
    if isinstance(recorded, datetime) and recorded.tzinfo is None:
        return recorded.replace(tzinfo=UTC)
    return recorded if isinstance(recorded, datetime) else datetime.min.replace(tzinfo=UTC)


def _matches(
    row: dict[str, Any],
    *,
    node_kind: str,
    node_id: str,
    project_id: str,
    dag_id: str,
    cutoff: datetime,
) -> bool:
    recorded = row["_recorded"]
    if recorded.tzinfo is None:
        recorded = recorded.replace(tzinfo=UTC)
    if recorded < cutoff:
        return False
    if node_kind and row["node_kind"] != node_kind:
        return False
    if node_id and row["node_id"] != node_id:
        return False
    if project_id and row["project_id"] != project_id:
        return False
    return not dag_id or row["dag_id"] == dag_id


def _percentile(values: list[int], pct: float) -> int | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    rank = (pct / 100.0) * (len(values) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return values[low]
    fraction = rank - low
    return int(values[low] + (values[high] - values[low]) * fraction)


def _empty_aggregate() -> dict[str, Any]:
    return {
        "count": 0,
        "succeeded": 0,
        "failed": 0,
        "success_rate": 0.0,
        "latency_ms_measured": 0,
        "latency_ms_p50": None,
        "latency_ms_p95": None,
        "latency_ms_p99": None,
        "latency_ms_mean": None,
        "tokens_measured": 0,
        "tokens_in_total": None,
        "tokens_in_mean": None,
        "tokens_out_total": None,
        "tokens_out_mean": None,
        "cost_measured": 0,
        "cost_usd_total": None,
    }


def _measured(rows: list[dict[str, Any]], key: str) -> list[Any]:
    return [row[key] for row in rows if row[key] is not None]


def _mean(values: list[Any]) -> float | None:
    if not values:
        return None
    return float(round(sum(values) / len(values), 1))


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return _empty_aggregate()
    latencies = sorted(_measured(rows, "latency_ms"))
    tokens_in = _measured(rows, "tokens_in")
    tokens_out = _measured(rows, "tokens_out")
    costs = _measured(rows, "cost_usd")
    succeeded = sum(1 for row in rows if row["phase"] == "completed")
    failed = sum(1 for row in rows if row["phase"] == "failed")
    return {
        "count": len(rows),
        "succeeded": succeeded,
        "failed": failed,
        "success_rate": round(succeeded / len(rows), 4),
        "latency_ms_measured": len(latencies),
        "latency_ms_p50": _percentile(latencies, 50),
        "latency_ms_p95": _percentile(latencies, 95),
        "latency_ms_p99": _percentile(latencies, 99),
        "latency_ms_mean": _mean(latencies),
        "tokens_measured": len(tokens_in),
        "tokens_in_total": sum(tokens_in) if tokens_in else None,
        "tokens_in_mean": _mean(tokens_in),
        "tokens_out_total": sum(tokens_out) if tokens_out else None,
        "tokens_out_mean": _mean(tokens_out),
        "cost_measured": len(costs),
        "cost_usd_total": round(sum(costs), 4) if costs else None,
    }


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "_recorded"}


async def _filtered(
    request: Request,
    workspaces: WorkspaceStore,
    workspace_id: str,
    caller: str,
    *,
    node_kind: str,
    node_id: str,
    project_id: str,
    dag_id: str,
    window_seconds: int,
) -> list[dict[str, Any]]:
    await require_workspace_membership(workspaces, workspace_id, caller)
    store = _run_store(_container(request))
    cutoff = datetime.now(UTC) - timedelta(seconds=_window(window_seconds))
    return [
        row
        for row in await _observations(store, workspace_id)
        if _matches(
            row,
            node_kind=node_kind,
            node_id=node_id,
            project_id=project_id,
            dag_id=dag_id,
            cutoff=cutoff,
        )
    ]


@router.get("/retention")  # noqa: V103
async def workspace_run_metrics_retention(
    workspace_id: str,
    auth: RequireAuth,
    workspaces: Workspaces,
) -> dict[str, Any]:
    """Describe how node metrics are derived and how long the read scans."""
    await require_workspace_membership(workspaces, workspace_id, user_id(auth))
    return {
        "source": "canonical Attempt records",
        "scan_limit": SCAN_LIMIT,
        "window_seconds_default": DEFAULT_WINDOW_SECONDS,
        "max_window_seconds": MAX_WINDOW_SECONDS,
        "unmeasured": "absent, never coerced to zero",
        "deletion": "canonical Run retention owns execution deletion; this read has no separate store",
    }


@router.get("")  # noqa: V103
async def aggregate_workspace_run_metrics(
    workspace_id: str,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
    node_kind: str = "",
    node_id: str = "",
    project_id: str = "",
    dag_id: str = "",
    window_seconds: Annotated[int, Query(ge=1)] = DEFAULT_WINDOW_SECONDS,
) -> dict[str, Any]:
    """Aggregate latency and token evidence for one Workspace."""
    rows = await _filtered(
        request,
        workspaces,
        workspace_id,
        user_id(auth),
        node_kind=node_kind,
        node_id=node_id,
        project_id=project_id,
        dag_id=dag_id,
        window_seconds=window_seconds,
    )
    return _aggregate(rows)


@router.get("/observations")  # noqa: V103
async def list_workspace_run_metric_observations(
    workspace_id: str,
    request: Request,
    auth: RequireAuth,
    workspaces: Workspaces,
    node_kind: str = "",
    node_id: str = "",
    project_id: str = "",
    dag_id: str = "",
    window_seconds: Annotated[int, Query(ge=1)] = DEFAULT_WINDOW_SECONDS,
    limit: Annotated[int, Query(ge=1, le=MAX_OBSERVATION_LIMIT)] = 100,
) -> list[dict[str, Any]]:
    """List the Attempt rows behind the Workspace aggregate."""
    rows = await _filtered(
        request,
        workspaces,
        workspace_id,
        user_id(auth),
        node_kind=node_kind,
        node_id=node_id,
        project_id=project_id,
        dag_id=dag_id,
        window_seconds=window_seconds,
    )
    rows.sort(key=_recorded_at, reverse=True)
    return [_public(row) for row in rows[:limit]]


__all__ = [
    "aggregate_workspace_run_metrics",
    "list_workspace_run_metric_observations",
    "router",
    "workspace_run_metrics_retention",
]
