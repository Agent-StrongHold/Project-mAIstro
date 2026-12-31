"""Bounded real-user telemetry on maistro-server (H-61).

``POST /v1/rum/events`` accepts a bounded batch. Ingest stays off unless
``RUM_INGEST_ENABLED=true``. A valid batch is acknowledged with 202 and
discarded while ingest is off. An invalid batch is refused with 422 in
either state. The ring is in memory and bounded. Reads are administrator
only.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections import deque
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

router = APIRouter(prefix="/rum", tags=["rum"])

__all__ = [
    "ensure_rum_openapi_contract",
    "ingest_rum_events",
    "list_rum_events",
    "router",
    "summarize_rum_events",
]

RUM_SCHEMA = "maistro.rum.v1"
MAX_BATCH_EVENTS = 25
MAX_BATCH_BYTES = 64 * 1024
MIN_MAX_EVENTS = 50
MAX_MAX_EVENTS = 10_000
DEFAULT_MAX_EVENTS = 500

_IDENTIFIER_RE = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")
_REQUEST_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,128}\Z")
_REQUEST_ID_ALNUM = re.compile(r"[A-Za-z0-9]")
_API_V1_ROOTS = frozenset(
    {
        "a2a",
        "adoption",
        "catalog",
        "chat",
        "decisions",
        "delegated-agents",
        "extensions",
        "models",
        "rum",
        "runs",
        "strikes",
        "tasks",
        "user-model",
        "webhooks",
        "workspaces",
        "ws",
    }
)
_PAGE_ROOTS = frozenset({"docs"})

WebVitalName = Literal["LCP", "load"]
ApiOutcome = Literal["ok", "http_error", "timeout", "network_error"]


def rum_ingest_enabled() -> bool:
    return os.environ.get("RUM_INGEST_ENABLED", "").strip().lower() == "true"


def configured_max_events() -> int:
    raw = os.environ.get("RUM_MAX_EVENTS", "").strip()
    if not raw:
        return DEFAULT_MAX_EVENTS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_EVENTS
    return max(MIN_MAX_EVENTS, min(value, MAX_MAX_EVENTS))


def is_allowed_route(value: str, *, event_type: str) -> bool:
    if value == "unknown":
        return True
    if event_type == "api_request":
        return _api_route_allowed(value)
    if event_type == "web_vital":
        return _page_route_allowed(value)
    return False


def _api_route_allowed(value: str) -> bool:
    if value in {"/health", "/health/*", "/metrics"}:
        return True
    if value in {"/v2/canvas", "/v2/canvas/*"}:
        return True
    match = re.fullmatch(r"/v1/([A-Za-z0-9._-]{1,64})(?:/\*)?", value)
    return match is not None and match.group(1) in _API_V1_ROOTS


def _page_route_allowed(value: str) -> bool:
    if value == "/":
        return True
    match = re.fullmatch(r"/([a-z0-9-]{1,40})(?:/\*)?", value)
    return match is not None and match.group(1) in _PAGE_ROOTS


class WebVitalEventIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["web_vital"]
    name: WebVitalName
    value_ms: float = Field(ge=0, allow_inf_nan=False)
    route: str = Field(min_length=1, max_length=80)
    ts: float = Field(ge=0, allow_inf_nan=False)


class ApiRequestEventIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["api_request"]
    method: str = Field(min_length=3, max_length=10)
    route: str = Field(min_length=1, max_length=80)
    status_class: Literal[0, 2, 3, 4, 5]
    outcome: ApiOutcome
    duration_ms: float = Field(ge=0, allow_inf_nan=False)
    request_id: str | None = Field(default=None, max_length=128)
    ts: float = Field(ge=0, allow_inf_nan=False)


class RumBatchIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = Field(alias="schema")
    build_id: str = Field(min_length=1, max_length=64)
    session_id: str = Field(min_length=1, max_length=64)
    events: list[WebVitalEventIn | ApiRequestEventIn] = Field(
        min_length=1, max_length=MAX_BATCH_EVENTS
    )


def _nearest_rank(ordered: list[float], percentile: float) -> float:
    rank = math.ceil(percentile * len(ordered)) - 1
    return ordered[max(0, rank)]


def _identifier_ok(value: str) -> bool:
    return _IDENTIFIER_RE.fullmatch(value) is not None


def _method_ok(value: str) -> bool:
    return value.isupper() and value.isalpha()


def _request_id_ok(value: str | None) -> bool:
    if value is None:
        return True
    return bool(_REQUEST_ID_RE.fullmatch(value) and _REQUEST_ID_ALNUM.search(value))


def _event_ok(event: WebVitalEventIn | ApiRequestEventIn) -> bool:
    if isinstance(event, WebVitalEventIn):
        return is_allowed_route(event.route, event_type=event.type)
    if not _method_ok(event.method):
        return False
    if not is_allowed_route(event.route, event_type=event.type):
        return False
    return _request_id_ok(event.request_id)


def batch_is_valid(batch: RumBatchIn) -> bool:
    if batch.schema_version != RUM_SCHEMA:
        return False
    if not _identifier_ok(batch.build_id) or not _identifier_ok(batch.session_id):
        return False
    return all(_event_ok(event) for event in batch.events)


def _web_vital_row(event: WebVitalEventIn, batch: RumBatchIn) -> dict[str, Any]:
    return {
        "type": event.type,
        "name": event.name,
        "value_ms": event.value_ms,
        "route": event.route,
        "ts": event.ts,
        "build_id": batch.build_id,
        "session_id": batch.session_id,
        "received_at": time.time(),
    }


def _api_request_row(event: ApiRequestEventIn, batch: RumBatchIn) -> dict[str, Any]:
    return {
        "type": event.type,
        "method": event.method,
        "route": event.route,
        "status_class": event.status_class,
        "outcome": event.outcome,
        "duration_ms": event.duration_ms,
        "request_id": event.request_id,
        "ts": event.ts,
        "build_id": batch.build_id,
        "session_id": batch.session_id,
        "received_at": time.time(),
    }


class RumStore:
    """Bounded in-memory ring of accepted observations."""

    def __init__(self, *, max_events: int | None = None) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque()
        bound = configured_max_events() if max_events is None else max_events
        self.max_events = max(MIN_MAX_EVENTS, min(int(bound), MAX_MAX_EVENTS))

    def accept_batch(self, batch: RumBatchIn) -> int:
        kept = 0
        with self._lock:
            for event in batch.events:
                if isinstance(event, WebVitalEventIn):
                    self._events.append(_web_vital_row(event, batch))
                else:
                    self._events.append(_api_request_row(event, batch))
                kept += 1
            while len(self._events) > self.max_events:
                self._events.popleft()
        return kept

    def read_ring(self, limit: int) -> dict[str, Any]:
        limit = max(1, min(int(limit), self.max_events))
        with self._lock:
            events = list(self._events)
        return {
            "events": events[-limit:],
            "total": len(events),
            "truncated": len(events) > limit,
        }

    def ring_summary(self) -> dict[str, Any]:
        with self._lock:
            events = list(self._events)
        groups: dict[tuple[Any, ...], list[float]] = {}
        for event in events:
            if event["type"] == "web_vital":
                key = (event["build_id"], "web_vital", event["name"], event["route"], None, None)
                sample = float(event["value_ms"])
            else:
                key = (
                    event["build_id"],
                    "api_request",
                    event["method"],
                    event["route"],
                    event["outcome"],
                    event["status_class"],
                )
                sample = float(event["duration_ms"])
            groups.setdefault(key, []).append(sample)
        rows = []
        for key, samples in groups.items():
            ordered = sorted(samples)
            rows.append(
                {
                    "build_id": key[0],
                    "type": key[1],
                    "metric": key[2],
                    "route": key[3],
                    "outcome": key[4],
                    "status_class": key[5],
                    "count": len(ordered),
                    "p50": _nearest_rank(ordered, 0.50),
                    "p95": _nearest_rank(ordered, 0.95),
                }
            )
        return {"groups": rows, "total": len(events)}


_STORE = RumStore()


def _require_user(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(auth: Principal | None) -> Principal:
    principal = _require_user(auth)
    if not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to read telemetry",
        )
    return principal


async def _read_bounded_body(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            declared = 0
        if declared > MAX_BATCH_BYTES:
            raise HTTPException(status_code=413, detail="rum batch exceeds byte limit")
    chunks: list[bytes] = []
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_BATCH_BYTES:
            raise HTTPException(status_code=413, detail="rum batch exceeds byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _parse_batch(body: bytes) -> RumBatchIn:
    try:
        batch = RumBatchIn.model_validate(json.loads(body))
    except (ValueError, ValidationError, json.JSONDecodeError):
        raise HTTPException(status_code=422, detail="invalid rum batch") from None
    if not batch_is_valid(batch):
        raise HTTPException(status_code=422, detail="invalid rum batch")
    return batch


#: The handler reads the body itself so the 64 KiB cap applies before parse.
#: FastAPI therefore cannot infer the request body from the signature.
_INGEST_OPENAPI_EXTRA: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/RumBatchIn"}}},
    },
    "responses": {
        "422": {
            "description": "Validation Error",
            "content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/HTTPValidationError"}}
            },
        },
    },
}


def ensure_rum_openapi_contract(app: FastAPI) -> None:
    """Register the ingest models that ``openapi_extra`` references."""
    base_openapi = app.openapi

    def openapi_with_rum_contract() -> Any:
        if app.openapi_schema is not None:
            return app.openapi_schema
        document = base_openapi()
        schemas = document.setdefault("components", {}).setdefault("schemas", {})
        for name, schema in _ingest_component_schemas().items():
            schemas.setdefault(name, schema)
        app.openapi_schema = document
        return document

    app.openapi = openapi_with_rum_contract  # type: ignore[method-assign]


def _ingest_component_schemas() -> dict[str, Any]:
    """Render the ingest models the way a declared body parameter would."""
    scratch = FastAPI(version="rum-contract")

    @scratch.post("/rum-contract")
    def _contract(batch: RumBatchIn) -> dict[str, Any]:
        return {"accepted": len(batch.events), "enabled": True}

    document = scratch.openapi()
    wanted = {WebVitalEventIn.__name__, ApiRequestEventIn.__name__, RumBatchIn.__name__}
    return {
        name: schema
        for name, schema in document.get("components", {}).get("schemas", {}).items()
        if name in wanted
    }


@router.post("/events", openapi_extra=_INGEST_OPENAPI_EXTRA)
async def ingest_rum_events(
    request: Request, response: Response, auth: RequireAuth
) -> dict[str, Any]:
    """Accept one bounded telemetry batch. Disabled ingest stores nothing."""
    _require_user(auth)
    batch = _parse_batch(await _read_bounded_body(request))
    if not rum_ingest_enabled():
        response.status_code = 202
        return {"accepted": 0, "enabled": False}
    accepted = _STORE.accept_batch(batch)
    return {"accepted": accepted, "enabled": True}


@router.get("/events")
def list_rum_events(
    auth: RequireAuth,
    limit: int = Query(default=200, ge=1, le=MAX_MAX_EVENTS),
) -> dict[str, Any]:
    """Read the retained telemetry ring."""
    _require_admin(auth)
    return _STORE.read_ring(limit)


@router.get("/events/summary")
def summarize_rum_events(auth: RequireAuth) -> dict[str, Any]:
    """Summarize the retained telemetry ring."""
    _require_admin(auth)
    return _STORE.ring_summary()
