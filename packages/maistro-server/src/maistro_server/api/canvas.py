"""Canvas API — /v2/canvas routes proxying the canvas ability (SPEC-070226-8239 Phase 1).

Implements ADR-045 Phase 1: maistro-server exposes ``/v2/canvas/*`` as the
canonical HTTP boundary for Canvas Studio, wrapping the canvas ability's
``CanvasStore`` / ``CompositorService``. The legacy routes in
``maistro_canvas.canvas.routes`` remain untouched and keep working in parallel.

Publish/export (M3-B4, #94) is a **governed** capability on this boundary:
``POST /designs/{id}/publish`` and ``GET /designs/{id}/export/{format}`` cross
the Capability -> Provider -> Binding -> Invocation seam via the injected
``app.state.canvas_exporter``. The lifespan wires the ``canvas.export`` graph
hook (``maistro_canvas.canvas.export_hook.CanvasExportHook``), which runs the
export as a canonical Run and composites the exact state it pins.
Routes never call a compositor/export provider directly. Each successful call
appends an immutable ``ExportVersion`` — a canonical artifact version with
provenance to the exact accepted canvas state, the producing Invocation, and
the Workspace/Project Binding — so re-export after an edit creates a new
version instead of overwriting history. Unconfigured governance is reported
truthfully (501); unsupported formats (pdf/svg) are refused with a
machine-readable 422, never simulated.

Dependency injection follows the existing maistro-server convention of app
state:

- ``app.state.canvas_store`` — required; an object satisfying the
  ``maistro_canvas.protocols.CanvasStore`` protocol (duck-typed here so
  maistro-server carries no hard dependency on maistro-canvas). If unset,
  every route returns 503.
- ``app.state.canvas_exporter`` — optional; the governed export façade.
  Publish/export return 501 when absent rather than degrading to direct
  provider calls.
- ``app.state.canvas_exports`` — optional; an ``ExportStore`` for listing and
  re-downloading historical export versions. Falls back to
  ``canvas_exporter.export_store`` when unset.
- ``app.state.canvas_compositor`` — optional; used only to acquire/refresh
  the pinned composite pixels underneath the governed export, never as the
  export path itself.
- ``app.state.canvas_events`` — optional; a (sync or async) callable
  ``(event: str, payload: dict) -> None``. maistro-server has no in-process
  event bus today, so mutation events (design.created / design.updated /
  design.deleted / design.exported / design.published) are emitted through
  this injected callable when wired (e.g. to the reactor bus per ADR-086) and
  are a no-op otherwise.
- ``app.state.canvas_asset_registry`` — optional; an ``AssetRegistry``
  (``list_by_kind``). Backs GET /v2/canvas/assets; 501 when absent.

Content negotiation (canvas-local, distinct from ADR-076's general scheme):
requests may send ``Accept: application/vnd.canvas+json;version=2`` and receive the same body
with that content type; plain ``application/json`` is the default. Unknown
requested versions get 406. The repository-wide ADR-076 version negotiation
(``application/vnd.maistro.vN`` / ``api_version``) is a separate mechanism in
``maistro.api_versioning``; the two never rewrite each other's media types.

A "design" in the /v2 surface is a canvas ability ``CanvasRecord``;
soft-delete maps to the record's ``archived_at`` marker (the ability's own
soft-delete), after which GET returns 404.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import asdict, is_dataclass
from typing import Annotated, Any, Protocol, runtime_checkable

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.governed_invocation import (
    InvocationApprovalRequired,
    InvocationDenied,
)
from maistro.graph.hooks import HookError, HookInputInvalid, HookScopeDenied
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.workspaces import WorkspaceAuthorizationDenied
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
    workspace_denial,
)

router = APIRouter(prefix="/v2/canvas", tags=["canvas"])
logger = logging.getLogger("maistro_server.api.canvas")

# ── Content negotiation (canvas-local; see maistro.api_versioning for the
# ── repository-wide ADR-076 mechanism) ──────────────────────────────────

CANVAS_MEDIA_TYPE = "application/vnd.canvas+json"
_SUPPORTED_VERSION = "2"
_API_VERSION_HEADER = "Maistro-API-Version"
_RUN_ID_HEADER = "X-Maistro-Run-Id"

# Asset kinds per ADR-039 §1 (mirrors maistro_canvas.layers.LayerKind).
_ASSET_KINDS = ("background", "structure", "vehicle", "prop", "character", "fx", "text")


def _negotiated_media_type(request: Request) -> str:
    """Resolve the response media type from the Accept header.

    ``application/vnd.canvas+json`` (optionally with ``;version=2``) selects
    the versioned media type; anything else falls back to application/json.
    An explicit unsupported version is a 406.
    """
    accept = request.headers.get("accept", "")
    for raw_part in accept.split(","):
        part = raw_part.strip()
        if not part.startswith(CANVAS_MEDIA_TYPE):
            continue
        version = _SUPPORTED_VERSION
        for param in part.split(";")[1:]:
            key, _, value = param.strip().partition("=")
            if key.strip() == "version":
                version = value.strip()
        if version != _SUPPORTED_VERSION:
            raise HTTPException(
                status_code=status.HTTP_406_NOT_ACCEPTABLE,
                detail=f"Unsupported canvas API version {version!r}; supported: 2",
            )
        return f"{CANVAS_MEDIA_TYPE};version={_SUPPORTED_VERSION}"
    return "application/json"


def _json(request: Request, content: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content=content,
        status_code=status_code,
        media_type=_negotiated_media_type(request),
        headers={_API_VERSION_HEADER: _SUPPORTED_VERSION},
    )


# ── Duck-typed views of the canvas ability (no maistro-canvas import) ─


@runtime_checkable
class _DesignRecord(Protocol):
    """Structural subset of maistro_canvas.types.CanvasRecord used here."""

    id: str
    org_id: str
    name: str
    width: int
    height: int
    background_color: str
    archived_at: Any

    def to_dict(self) -> dict[str, Any]: ...


def _store(request: Request) -> Any:
    store = getattr(request.app.state, "canvas_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Canvas ability is not configured (app.state.canvas_store missing)",
        )
    return store


async def _emit(request: Request, event: str, payload: dict[str, Any]) -> None:
    """Emit a canvas event via the injected callable, if any (see module docstring)."""
    emit = getattr(request.app.state, "canvas_events", None)
    if emit is None:
        return
    result = emit(event, payload)
    if inspect.isawaitable(result):
        await result


def _owner_id(auth: Principal | None) -> str:
    return "dev" if auth is None else auth.user_id


async def _require_design(store: Any, design_id: str, org_id: str) -> _DesignRecord:
    # Scoped read (#857): the org rides into the SQL predicate, so another
    # org's canvas reads as absent rather than as a filtered row.
    record = await store.get_canvas(design_id, org_id=org_id)
    if (
        record is None
        or record.org_id != org_id
        or getattr(record, "archived_at", None) is not None
    ):
        raise HTTPException(status_code=404, detail="Design not found")
    return record  # type: ignore[no-any-return]


def _design_dict(record: _DesignRecord) -> dict[str, Any]:
    return record.to_dict()


def _layer_presentation(layer: dict[str, Any]) -> dict[str, Any]:
    """Map stored image references to browser-resolvable URLs (#2311).

    Durable storage keeps internal ``canvas_blobs`` references; this is the
    boundary where they become ``GET /v2/canvas/blobs/{id}`` presentation
    paths an ``<img src>`` can actually load. The conversion is a pass-through
    for data URLs / remote URLs / paths, so a layer written by any producer
    serializes the same way. The raw reference never leaves the boundary as a
    URL-shaped value.
    """
    from maistro_canvas.canvas.blob_presentation import to_presentation_url

    for field in ("image_path", "image_url"):
        value = layer.get(field)
        if value is not None:
            layer[field] = to_presentation_url(str(value))
    return layer


# ── Authorized blob bytes (ADR-045 presentation surface, #2311) ───────


@router.get("/blobs/{blob_id}")
async def get_canvas_blob(request: Request, blob_id: str, auth: RequireAuth) -> Response:
    """Serve one generated image's bytes, authorized, at a real HTTP URL.

    This is the browser-resolvable half of the governed image path: storage
    keeps internal ``canvas_blobs`` references, and this route is the only
    bytes door — the same ``/v2/canvas`` boundary, the same bearer
    authentication as every other route, and the Workspace membership the
    write-time scope stamp names. There is deliberately no unscoped variant.

    Authorization anchors on the canonical scope the governed egress stamped
    into the blob's metadata (Workspace + Project — the scope its Runs were
    admitted in, one scope for asset and Run). A caller must hold at least a
    VIEW membership in that Workspace: a member of a foreign Workspace, a
    revoked member and a guessed id all read as absent (404), exactly like
    the other scoped reads on this surface; a principal the Workspace store
    cannot vouch for is a refusal, not a leak.

    No anchor (metadata without a Workspace stamp — possible only from an
    adapter constructed without a scope) fails closed: bytes that cannot name
    their authority are not served.
    """
    store = _store(request)
    read_blob = getattr(store, "read_blob", None)
    if read_blob is None:
        # A store without the whole-row read cannot authorize anything; that
        # is a wiring gap, answered truthfully like every other missing
        # dependency on this surface rather than as a fabricated 404.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Canvas store does not support authorized blob reads (read_blob missing)",
        )
    record = await read_blob(blob_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blob not found")
    metadata = getattr(record, "metadata", None) or {}
    scope_workspace = str(metadata.get("workspace_id") or "")
    if not scope_workspace:
        # Fail closed: no recorded scope, no authority to read under.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blob not found")
    await require_workspace_membership(get_workspace_store(), scope_workspace, user_id(auth))
    media_type = str(getattr(record, "format", "") or "application/octet-stream")
    return Response(
        content=record.data,
        media_type=media_type,
        headers={
            # Byte immutability is not read authority: every load must
            # re-run the membership check on this route, so caching (even
            # private, even per-principal via Vary) is disallowed entirely.
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ── Request bodies ────────────────────────────────────────────────────


class CreateDesignRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    width: int = Field(gt=0, le=16384)
    height: int = Field(gt=0, le=16384)
    background_color: str = "#FFFFFF"


class UpdateDesignRequest(BaseModel):
    """PATCH semantics: omitted fields are unchanged."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    background_color: str | None = None


# ── Design CRUD ───────────────────────────────────────────────────────


@router.get("/designs")
async def list_designs(request: Request, auth: RequireAuth) -> JSONResponse:
    store = _store(request)
    records = await store.list_canvases(_owner_id(auth))
    return _json(request, [_design_dict(r) for r in records])


@router.post("/designs", status_code=status.HTTP_201_CREATED)
async def create_design(
    request: Request, body: CreateDesignRequest, auth: RequireAuth
) -> JSONResponse:
    store = _store(request)
    try:
        record = await store.create_canvas(
            name=body.name,
            width=body.width,
            height=body.height,
            background_color=body.background_color,
            org_id=_owner_id(auth),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await _emit(request, "design.created", {"design_id": record.id, "org_id": record.org_id})
    return _json(request, _design_dict(record), status_code=status.HTTP_201_CREATED)


@router.get("/designs/{design_id}")
async def get_design(request: Request, design_id: str, auth: RequireAuth) -> JSONResponse:
    store = _store(request)
    record = await _require_design(store, design_id, _owner_id(auth))
    body = _design_dict(record)
    body["layers"] = [
        _layer_presentation(layer.to_dict() if hasattr(layer, "to_dict") else asdict(layer))
        for layer in await store.list_layers(design_id, org_id=_owner_id(auth))
        if hasattr(layer, "to_dict") or is_dataclass(layer)
    ]
    return _json(request, body)


@router.put("/designs/{design_id}")
async def update_design(
    request: Request, design_id: str, body: UpdateDesignRequest, auth: RequireAuth
) -> JSONResponse:
    store = _store(request)
    record = await _require_design(store, design_id, _owner_id(auth))
    if body.name is not None:
        record.name = body.name
    if body.background_color is not None:
        record.background_color = body.background_color
    updated = await store.update_canvas(record, org_id=_owner_id(auth))
    await _emit(request, "design.updated", {"design_id": design_id, "org_id": record.org_id})
    return _json(request, _design_dict(updated))


@router.delete("/designs/{design_id}")
async def delete_design(request: Request, design_id: str, auth: RequireAuth) -> JSONResponse:
    """Soft-delete: mark the canvas ability's ``archived_at``; no hard delete."""
    from datetime import UTC, datetime

    store = _store(request)
    record = await _require_design(store, design_id, _owner_id(auth))
    record.archived_at = datetime.now(UTC)
    await store.update_canvas(record, org_id=_owner_id(auth))
    await _emit(request, "design.deleted", {"design_id": design_id, "org_id": record.org_id})
    return _json(request, {"deleted": True, "id": design_id})


# ── Publish / export (governed, M3-B4 #94) ───────────────────────────


class ExportOptions(BaseModel):
    """Preprocessing options applied to the composited design."""

    model_config = ConfigDict(extra="forbid")

    scale: float | None = Field(default=None, gt=0, le=8)
    width: int | None = Field(default=None, gt=0, le=16384)
    height: int | None = Field(default=None, gt=0, le=16384)
    background: str | None = Field(
        default=None, pattern=r"^(transparent|#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}))$"
    )


class PublishDesignRequest(BaseModel):
    """Publish one accepted canvas state as a canonical deliverable version.

    Publishing here records a governed export + provenance; outbound external
    destinations (print-on-demand, stores, media platforms) remain separate
    governed connectors that must consume accepted versions (#773) and are
    deliberately not implied by this call.
    """

    format: str = Field(default="png", pattern="^[a-z0-9_]+$")
    quality: int | None = Field(default=None, ge=1, le=100)
    design_project_id: str = Field(default="", max_length=200)
    preprocessing: ExportOptions = Field(default_factory=ExportOptions)
    #: The accepted state digest; the export is refused if the design changed.
    state_digest: str = Field(default="", max_length=64)
    workspace_id: str | None = Field(default=None, min_length=1)
    project_id: str | None = Field(default=None, min_length=1)


def _exporter(request: Request) -> Any:
    exporter = getattr(request.app.state, "canvas_exporter", None)
    if exporter is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Publish/export is not available: no governed export capability "
            "is configured (app.state.canvas_exporter missing). The engine will "
            "not fall back to a direct, ungoverned compositor call.",
        )
    return exporter


def _validate_format(exporter: Any, fmt: str) -> None:
    """Refuse deliberately-unsupported formats before any compositing work.

    When the wired exporter declares its supported formats (the shipped
    ``GovernedCanvasExporter`` does), a format outside the contract is a 422
    with a machine-readable code — a narrowed claim, never a simulated one.
    """
    declared = getattr(exporter, "supported_formats", None)
    if declared is None:
        return
    formats = declared() if callable(declared) else declared
    if fmt not in formats:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "EXPORT_FORMAT_UNSUPPORTED",
                "reason": f"Export format {fmt!r} is not supported; supported "
                f"formats: {sorted(formats)}.",
            },
        )


def _export_store(request: Request) -> Any:
    store = getattr(request.app.state, "canvas_exports", None)
    if store is not None:
        return store
    exporter = _exporter(request)
    store = getattr(exporter, "export_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Export history is not available: no export store is configured "
            "(app.state.canvas_exports missing and the exporter exposes none).",
        )
    return store


async def _pinned_composite(request: Request, store: Any, design_id: str, org_id: str) -> Any:
    """Acquire the composite that pins the exact exported pixels.

    Used only by an injected exporter that takes a composite. The configured
    compositor renders the current state; a stored composite is used only when
    no compositor is configured, because it may predate the latest edit. A compositor
    failure propagates as a truthful 502 — a configured provider failing is
    never converted into fake success.
    """
    compositor = getattr(request.app.state, "canvas_compositor", None)
    if compositor is None:
        composite = await store.latest_composite(design_id, org_id=org_id)
        if composite is None:
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail="Export is not available: no composite exists and no compositor "
                "is configured (app.state.canvas_compositor missing).",
            )
        return composite
    try:
        composite = await compositor.composite(
            await _require_design(store, design_id, org_id),
            await store.list_layers(design_id, org_id=org_id),
        )
    except HTTPException:
        raise
    except Exception as exc:
        code = getattr(exc, "code", None)
        typed_status = _COMPOSITOR_LIMIT_STATUS.get(code) if isinstance(code, str) else None
        if typed_status is not None:
            # A #393 image-limit rejection: the caller's payload violates
            # a server-configured cap (422) or the bounded worker timed
            # out (504) — not a downstream provider failure, so 502 would
            # misreport it (and the retry it invites would never help).
            raise HTTPException(
                status_code=typed_status,
                detail={"code": code, "reason": str(exc)},
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Composite failed: {exc}",
        ) from exc
    save = getattr(store, "save_composite", None)
    if callable(save):
        try:
            await save(composite, org_id=org_id)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Composite persistence failed: {exc}",
            ) from exc
    return composite


# ── Typed canvas image-limit errors (#393) ────────────────────────────

# The compositor's typed rejections are recognized by their stable ``code``
# attribute — the same surface ``_map_export_error`` uses — because
# maistro-server carries no maistro-canvas dependency. A scale/pixel-cap
# rejection describes the caller's payload (422, matching the canvas
# routes' own mapping in maistro_canvas.canvas.routes); a worker timeout is
# 504. Anything unrecognized stays a downstream failure (502).
_COMPOSITOR_LIMIT_STATUS: dict[str, int] = {
    "LAYER_SCALE_OUT_OF_RANGE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "LAYER_PIXEL_BUDGET_EXCEEDED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "COMPOSITE_TIMEOUT": status.HTTP_504_GATEWAY_TIMEOUT,
}


_HOOK_EXPORT_STATUS: dict[str, int] = {
    "CANVAS_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "EXPORT_STATE_CHANGED": status.HTTP_409_CONFLICT,
    "LAYER_IMAGE_UNAVAILABLE": status.HTTP_422_UNPROCESSABLE_ENTITY,
}


def _map_hook_export_error(exc: Exception) -> HTTPException:
    if getattr(exc, "failure_kind", None) in ("InvocationDenied", "InvocationApprovalRequired"):
        return HTTPException(status_code=403, detail=str(exc))
    code = getattr(exc, "code", None)
    mapped = _HOOK_EXPORT_STATUS.get(code) if isinstance(code, str) else None
    if mapped is not None:
        return HTTPException(status_code=mapped, detail={"code": code, "reason": str(exc)})
    return _map_export_error(exc)


def _map_export_error(exc: Exception) -> HTTPException:
    """Map governed-export domain errors onto truthful HTTP failures.

    maistro-server carries no maistro-canvas dependency, so capability-domain
    errors are recognized by their stable ``code``/attribute surface rather
    than imported classes. Everything unrecognized is a downstream failure
    (502) — never masked as success.
    """
    if isinstance(exc, (InvocationDenied, InvocationApprovalRequired)):
        return HTTPException(status_code=403, detail=str(exc))
    code = getattr(exc, "code", None)
    if code == "EXPORT_FORMAT_UNSUPPORTED":
        return HTTPException(status_code=422, detail={"code": code, "reason": str(exc)})
    if code == "EXPORTER_DEPENDENCY_MISSING":
        return HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail={"code": code, "reason": str(exc)},
        )
    typed_status = _COMPOSITOR_LIMIT_STATUS.get(code) if code is not None else None
    if typed_status is not None:
        # A #393 image-limit rejection that reached the exporter (its encode
        # step shares the compositor's limits): same truthful status as the
        # composite path, so the publish/export contract is uniform.
        return HTTPException(status_code=typed_status, detail={"code": code, "reason": str(exc)})
    invocation_id = getattr(exc, "invocation_id", None)
    if invocation_id is not None:
        # An ExportFailed-shaped error: the governed Invocation settled
        # non-completed. Surface the invocation identity for audit.
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": code or "EXPORT_FAILED",
                "reason": str(exc),
                "invocation_id": invocation_id,
                "invocation_status": getattr(exc, "invocation_status", "unknown"),
            },
        )
    return HTTPException(status_code=502, detail=f"Export failed: {exc}")


async def _export_workspace(request: Request, caller: str, workspace_id: str | None) -> str:
    """The Workspace an export Run is admitted to."""
    if workspace_id is not None:
        return workspace_id
    joined = [item.workspace_id for item in await get_workspace_store().list_for_user(caller)]
    admitter = getattr(getattr(request.app.state, "container", None), "chat_admitter", None)
    if admitter is not None:
        default, _ = await admitter.admission_scope()
        if default in joined:
            return str(default)
    if len(joined) == 1:
        return joined[0]
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="workspace_id is required to admit the export Run",
    )


async def _run_export_hook(
    request: Request,
    exporter: Any,
    design_id: str,
    caller: str,
    body: PublishDesignRequest,
    *,
    published: bool,
) -> Any:
    workspace_id = await _export_workspace(request, caller, body.workspace_id)
    payload = {
        "canvas_id": design_id,
        "format": body.format,
        "quality": body.quality,
        "preprocessing": body.preprocessing.model_dump(),
        "published": published,
        "design_project_id": body.design_project_id,
        "state_digest": body.state_digest,
    }
    try:
        outcome = await exporter.run_export(
            payload,
            workspace_id=workspace_id,
            project_id=body.project_id,
            actor_principal_id=caller,
        )
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except HookScopeDenied as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HookInputInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RunConcurrencyExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except HookError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        mapped = _map_hook_export_error(exc)
        run_id = getattr(exc, "run_id", None)
        if run_id:
            mapped.headers = {_RUN_ID_HEADER: str(run_id)}
        raise mapped from exc
    return outcome.version


class CanvasChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[dict[str, Any]] = Field(min_length=1, max_length=64)
    model: str = Field(default="", max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=32000)
    workspace_id: str | None = Field(default=None, min_length=1)
    project_id: str | None = Field(default=None, min_length=1)


class CanvasImageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=8000)
    model: str = Field(default="", max_length=200)
    model_id: str = Field(default="", max_length=200)
    size: str = Field(default="", max_length=20)
    n: int = Field(default=1, ge=1, le=4)
    quality: str | None = Field(default=None, max_length=20)
    workspace_id: str | None = Field(default=None, min_length=1)
    project_id: str | None = Field(default=None, min_length=1)


def _generation_hooks(request: Request) -> Any:
    hooks = getattr(request.app.state, "graph_hooks", None)
    runtime = getattr(request.app.state, "canvas_generation", None)
    if hooks is None or runtime is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Canvas chat and image generation are not configured",
        )
    return hooks, runtime


async def _run_generation(
    request: Request,
    auth: Principal | None,
    name: str,
    inputs: dict[str, Any],
    workspace_id: str | None,
    project_id: str | None,
) -> Any:
    from maistro_canvas.canvas.generation_hook import GenerationHookFailed, trigger_generation

    hooks, _runtime = _generation_hooks(request)
    caller = _owner_id(auth)
    admitted = await _export_workspace(request, caller, workspace_id)
    try:
        return await trigger_generation(
            hooks,
            name,
            inputs,
            workspace_id=admitted,
            project_id=project_id,
            actor_principal_id=caller,
        )
    except GenerationHookFailed as exc:
        refused = exc.failure_kind in {"PromptRefused", "GenerationBindingMissing"}
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN if refused else status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": exc.failure_kind or exc.code,
                "message": str(exc),
                "run_id": exc.run_id,
            },
            headers={"X-Maistro-Run-Id": exc.run_id},
        ) from exc
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except HookScopeDenied as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except HookInputInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RunConcurrencyExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except HookError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/chat")
async def canvas_chat(request: Request, body: CanvasChatRequest, auth: RequireAuth) -> JSONResponse:
    """Run Canvas chat as a ``canvas.chat`` hook on a canonical Run."""
    _store(request)
    result = await _run_generation(
        request,
        auth,
        "canvas.chat",
        {
            "messages": body.messages,
            "model": body.model,
            "temperature": body.temperature,
            "max_tokens": body.max_tokens,
        },
        body.workspace_id,
        body.project_id,
    )
    output = result.output or {}
    raw_content = output.get("raw_content", output.get("content", ""))
    return JSONResponse(
        {
            "choices": [{"message": {"role": "assistant", "content": raw_content}}],
            "model": output.get("model", ""),
            "run_id": result.run_id,
            "invocation_id": output.get("invocation_id", ""),
        },
        headers={"X-Maistro-Run-Id": result.run_id},
    )


def _image_admission_refusal(exc: Exception) -> HTTPException:
    """Map a refused image admission onto the route's HTTP answer."""
    if isinstance(exc, WorkspaceAuthorizationDenied):
        return workspace_denial(exc)
    if isinstance(exc, HookScopeDenied):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, HookInputInvalid):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, RunConcurrencyExceeded):
        return HTTPException(status_code=429, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


def _schedule_generation(app: Any, hooks: Any, admission: Any) -> None:
    """Execute an admitted image Run after the request has returned."""
    from maistro_canvas.canvas.generation_hook import execute_generation

    async def finish() -> None:
        try:
            await execute_generation(hooks, admission)
        except Exception:
            logger.exception("canvas_image_run_failed run_id=%s", admission.run_id)

    task = asyncio.create_task(finish(), name=f"canvas-image:{admission.run_id}")
    tasks = getattr(app.state, "canvas_generation_tasks", None)
    if tasks is None:
        tasks = set()
        app.state.canvas_generation_tasks = tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)


@router.post("/image", status_code=status.HTTP_202_ACCEPTED)
async def canvas_image(
    request: Request, body: CanvasImageRequest, auth: RequireAuth
) -> JSONResponse:
    """Admit Canvas image generation as a background ``canvas.image`` Run."""
    _store(request)
    from maistro_canvas.canvas.generation_hook import admit_generation, generated_asset_id

    hooks, _runtime = _generation_hooks(request)
    caller = _owner_id(auth)
    admitted = await _export_workspace(request, caller, body.workspace_id)
    model = body.model or body.model_id
    try:
        admission = await admit_generation(
            hooks,
            "canvas.image",
            {
                "prompt": body.prompt,
                "model": model,
                "size": body.size,
                "n": body.n,
                "quality": body.quality,
            },
            workspace_id=admitted,
            project_id=body.project_id,
            actor_principal_id=caller,
        )
    except (
        WorkspaceAuthorizationDenied,
        HookScopeDenied,
        HookInputInvalid,
        RunConcurrencyExceeded,
        HookError,
    ) as exc:
        raise _image_admission_refusal(exc) from exc
    _schedule_generation(request.app, hooks, admission)
    asset_id = generated_asset_id(admission.run_id)
    return JSONResponse(
        {
            "run_id": admission.run_id,
            "asset_id": asset_id,
            "workspace_id": admitted,
            "status": "queued",
        },
        status_code=status.HTTP_202_ACCEPTED,
        headers={"X-Maistro-Run-Id": admission.run_id},
    )


@router.get("/generated-assets/{asset_id}")
async def get_generated_asset(
    request: Request,
    asset_id: str,
    auth: RequireAuth,
    workspace_id: Annotated[str, Query(min_length=1)],
) -> JSONResponse:
    """Return one generated asset to a current member of its Workspace."""
    try:
        await require_workspace_membership(get_workspace_store(), workspace_id, user_id(auth))
    except HTTPException:
        raise
    store = getattr(request.app.state, "canvas_asset_store", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Canvas asset store is not configured",
        )
    sheet = await store.get_sheet(asset_id, org_id=workspace_id)
    if sheet is None or sheet.generation_params.get("workspace_id") != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    blob_ref = sheet.sheet_image
    return JSONResponse(
        {
            "asset_id": sheet.asset_id,
            "revision": sheet.revision,
            "run_id": sheet.generation_params.get("run_id", ""),
            "workspace_id": workspace_id,
            "project_id": sheet.generation_params.get("project_id", ""),
            "invocation_id": sheet.generation_params.get("invocation_id", ""),
            "blob_ref": blob_ref,
            "image_url": f"/v2/canvas/blobs/{blob_ref}",
        }
    )


@router.post("/designs/{design_id}/publish")
async def publish_design(
    request: Request, design_id: str, body: PublishDesignRequest, auth: RequireAuth
) -> JSONResponse:
    """Publish one accepted design state as a governed deliverable version.

    Crosses the governed Binding/Invocation boundary: the export runs as a
    capability Invocation under the caller's Binding, and the produced
    artifact version is append-only with provenance to the exact accepted
    state, the producing Invocation, and the DesignProject when supplied.
    """
    store = _store(request)
    record = await _require_design(store, design_id, _owner_id(auth))
    exporter = _exporter(request)
    _validate_format(exporter, body.format)
    if callable(getattr(exporter, "run_export", None)):
        version = await _run_export_hook(
            request, exporter, design_id, _owner_id(auth), body, published=True
        )
    else:
        composite = await _pinned_composite(request, store, design_id, _owner_id(auth))
        layers = await store.list_layers(design_id, org_id=_owner_id(auth))
        try:
            version = await exporter.export_canvas(
                record,
                layers,
                composite,
                fmt=body.format,
                quality=body.quality or 90,
                actor_principal_id=_owner_id(auth),
                published=True,
                design_project_id=body.design_project_id,
            )
        except Exception as exc:
            raise _map_export_error(exc) from exc
    await _emit(
        request,
        "design.published",
        {
            "design_id": design_id,
            "org_id": record.org_id,
            "export_id": version.export_id,
            "format": version.format,
            "invocation_id": version.invocation_id,
            "state_digest": version.state_digest,
        },
    )
    response = dict(version.to_dict())
    response["download_url"] = f"/v2/canvas/designs/{design_id}/exports/{version.export_id}"
    reply = _json(request, response)
    reply.headers[_RUN_ID_HEADER] = version.run_id
    return reply


@router.get("/designs/{design_id}/export/{format}")
async def export_design(
    request: Request,
    design_id: str,
    format: str,
    auth: RequireAuth,
    workspace_id: Annotated[str | None, Query(min_length=1)] = None,
    project_id: Annotated[str | None, Query(min_length=1)] = None,
    quality: Annotated[int | None, Query(ge=1, le=100)] = None,
) -> Response:
    """Export via the governed design.export capability (png/webp/jpg/jpeg/html/pptx).

    pdf/svg are refused with a machine-readable 422: they are deliberately out
    of scope, not temporarily unavailable. Response headers carry the export
    provenance (version id, Invocation id, state digest) so a downloaded file
    is traceable to the exact accepted state and governed Invocation.
    """
    store = _store(request)
    record = await _require_design(store, design_id, _owner_id(auth))
    exporter = _exporter(request)
    fmt = format.lower()
    _validate_format(exporter, fmt)
    if callable(getattr(exporter, "run_export", None)):
        options = PublishDesignRequest.model_construct(
            format=fmt, quality=quality, workspace_id=workspace_id, project_id=project_id
        )
        version = await _run_export_hook(
            request, exporter, design_id, _owner_id(auth), options, published=False
        )
    else:
        composite = await _pinned_composite(request, store, design_id, _owner_id(auth))
        layers = await store.list_layers(design_id, org_id=_owner_id(auth))
        try:
            version = await exporter.export_canvas(
                record,
                layers,
                composite,
                fmt=fmt,
                quality=quality or 90,
                actor_principal_id=_owner_id(auth),
            )
        except Exception as exc:
            raise _map_export_error(exc) from exc
    await _emit(
        request,
        "design.exported",
        {
            "design_id": design_id,
            "org_id": record.org_id,
            "export_id": version.export_id,
            "format": version.format,
            "invocation_id": version.invocation_id,
        },
    )
    filename = f"design-{design_id[:8]}-{version.export_id[:8]}.{version.format}"
    return Response(
        content=version.content,
        media_type=version.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            _API_VERSION_HEADER: _SUPPORTED_VERSION,
            "X-Maistro-Export-Id": version.export_id,
            "X-Maistro-Invocation-Id": version.invocation_id,
            "X-Maistro-State-Digest": version.state_digest,
            _RUN_ID_HEADER: version.run_id,
        },
    )


@router.get("/designs/{design_id}/exports")
async def list_design_exports(request: Request, design_id: str, auth: RequireAuth) -> JSONResponse:
    """List every exported artifact version of this design (append-only history)."""
    store = _store(request)
    await _require_design(store, design_id, _owner_id(auth))
    exports = _export_store(request)
    versions = await exports.list_for_canvas(design_id, org_id=_owner_id(auth))
    return _json(request, [v.to_dict() for v in versions])


@router.get("/designs/{design_id}/exports/{export_id}")
async def get_design_export(
    request: Request, design_id: str, export_id: str, auth: RequireAuth
) -> Response:
    """Re-download one historical export version — the exact historical bytes.

    Historical versions are immutable: a later edit never overwrites them,
    which is what keeps provenance between preview, acceptance, and export.
    """
    store = _store(request)
    await _require_design(store, design_id, _owner_id(auth))
    exports = _export_store(request)
    version = await exports.get(design_id, export_id, org_id=_owner_id(auth))
    if version is None:
        raise HTTPException(status_code=404, detail="Export version not found")
    filename = f"design-{design_id[:8]}-{version.export_id[:8]}.{version.format}"
    return Response(
        content=version.content,
        media_type=version.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            _API_VERSION_HEADER: _SUPPORTED_VERSION,
            "X-Maistro-Export-Id": version.export_id,
            "X-Maistro-Invocation-Id": version.invocation_id,
            "X-Maistro-State-Digest": version.state_digest,
            _RUN_ID_HEADER: version.run_id,
        },
    )


# ── Assets ────────────────────────────────────────────────────────────


@router.get("/assets")
async def list_assets(request: Request, auth: RequireAuth, kind: str | None = None) -> JSONResponse:
    """List registered asset definitions via the injected AssetRegistry.

    Optional ``kind`` filters by ADR-039 layer kind; otherwise all kinds are
    aggregated. 501 when no registry is wired.
    """
    _ = auth
    registry = getattr(request.app.state, "canvas_asset_registry", None)
    if registry is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Asset listing is not available: no asset registry is configured "
            "(app.state.canvas_asset_registry missing).",
        )
    kinds = (kind,) if kind else _ASSET_KINDS
    assets: list[dict[str, Any]] = []
    for k in kinds:
        for definition in await registry.list_by_kind(k):
            if is_dataclass(definition) and not isinstance(definition, type):
                assets.append(asdict(definition))
            else:
                assets.append(dict(definition))
    return _json(request, assets)


# The handlers are this module's public surface: FastAPI registers them from
# the decorators, which static import scanning cannot see. Declaring them here
# is the same statement a2a.py's __all__ makes (see the comment there), and is
# what keeps this module's route handlers out of the fastapi-route-handler
# Vulture ledger: a new handler must join this list (the drift is caught by
# test_canvas_all_covers_every_route_handler), not silently re-enter the
# dead-code ratchet as unbanked debt.
__all__ = [
    "canvas_chat",
    "canvas_image",
    "create_design",
    "delete_design",
    "export_design",
    "get_canvas_blob",
    "get_design",
    "get_design_export",
    "get_generated_asset",
    "list_assets",
    "list_design_exports",
    "list_designs",
    "publish_design",
    "router",
    "update_design",
]
