"""FastAPI router for the ADR-039 canvas asset model. Per ADR-042.

Mounted at ``/v2/canvas`` (legacy ``/v1`` routes in routes.py are
unchanged). The router takes a ``get_store`` factory dependency so the
same code works with ``InMemoryAssetStore`` (tests) and
``PostgresAssetStore`` (production).

Each handler is a thin wrapper around the asset store + compositor.
Pydantic models define the request/response wire schemas; conversion
to/from the dataclasses uses the existing ``_ser_*`` / ``_deser_*``
helpers in ``asset_store.py`` (single source of truth for shape).
"""

# B008 (function-call-in-default-argument) is the standard FastAPI
# dependency-injection pattern (Body(...), Depends(...), Path(...),
# Query(...)). C901 (complex-structure) fires on make_router because
# the router exposes ~15 endpoints in one factory and on render_plan
# because the planner has many optional inputs to reconcile; both are
# inherent to the design.
# ruff: noqa: B008, C901

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any, Protocol

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Response, status
from pydantic import BaseModel, Field

from maistro.identity import Principal
from maistro_canvas.auth import get_current_user, scope_org_id
from maistro_canvas.canvas.asset_compositor import (
    PlannedRender,
    RenderPlan,
    plan_render,
)
from maistro_canvas.canvas.asset_store import (
    Book,
    _deser_definition,
    _deser_render_style,
    _deser_style_volume,
    _ser_definition,
    _ser_rig,
    _ser_style_volume,
    _ser_world_style,
)
from maistro_canvas.canvas.asset_store import _deser_rig as _deser_rig_wire
from maistro_canvas.layers import Anchor as AnchorEnum
from maistro_canvas.layers import (
    AssetDefinition,
    AssetInstance,
    AssetSheet,
    ChildProfile,
    OcclusionHint,
    PersonalizationSlot,
    Slot,
    StyleVolume,
    Transform,
    WorldStyle,
)
from maistro_canvas.page import AssetStorePageService
from maistro_canvas.rig import AssetRigService
from maistro_canvas.types import (
    AssetDefinitionNotFoundError,
    AssetSheetNotFoundError,
    IdentityProtectionError,
    LayerImageMissingError,
    MissingSocketError,
    OcclusionCycleError,
    PoseGeometryMismatchError,
    SkinBindingError,
    UnknownPoseError,
    WorldStyleConflictError,
)


class AssetStore(Protocol):
    """Structural protocol covering the methods this router calls.
    Both ``InMemoryAssetStore`` and ``PostgresAssetStore`` satisfy it.

    Every method takes the caller's ``org_id`` as a required keyword
    argument (#857): the store, not the route body, is where scope is
    decided.
    """

    async def register_definition(
        self, defn: AssetDefinition, *, org_id: str
    ) -> AssetDefinition: ...
    async def get_definition(self, asset_id: str, *, org_id: str) -> AssetDefinition | None: ...
    async def list_definitions_by_kind(
        self, kind: str, *, org_id: str
    ) -> list[AssetDefinition]: ...
    async def update_definition(self, defn: AssetDefinition, *, org_id: str) -> AssetDefinition: ...
    async def upsert_sheet(self, sheet: AssetSheet, *, org_id: str) -> AssetSheet: ...
    async def get_sheet(self, asset_id: str, *, org_id: str) -> AssetSheet | None: ...
    async def regenerate_sheet(
        self,
        asset_id: str,
        sheet_image: str,
        refs: tuple[str, ...] | None = None,
        params: dict[str, Any] | None = None,
        *,
        org_id: str,
    ) -> AssetSheet: ...
    async def upsert_instance(self, instance: AssetInstance, *, org_id: str) -> AssetInstance: ...
    async def get_instance(self, instance_id: str, *, org_id: str) -> AssetInstance | None: ...
    async def list_instances(self, canvas_id: str, *, org_id: str) -> list[AssetInstance]: ...
    async def remove_instance(self, instance_id: str, *, org_id: str) -> None: ...
    async def upsert_profile(self, profile: ChildProfile, *, org_id: str) -> ChildProfile: ...
    async def get_profile(self, profile_id: str, *, org_id: str) -> ChildProfile | None: ...
    async def create_book(
        self,
        *,
        book_id: str,
        title: str,
        world_style: WorldStyle,
        style_volumes: tuple[StyleVolume, ...] = (),
        profile_id: str | None = None,
        org_id: str = "",
    ) -> Book: ...
    async def get_book(self, book_id: str, *, org_id: str) -> Book | None: ...
    async def update_book(self, book: Book, *, org_id: str) -> Book: ...


GetStore = Callable[[], AssetStore]


# ─────────────────────────────────────────────────────────────────────
# Pydantic wire schemas
# ─────────────────────────────────────────────────────────────────────


class AssetSheetIn(BaseModel):
    asset_id: str
    refs: list[str]
    sheet_image: str
    revision: int = 1
    generation_params: dict[str, Any] = Field(default_factory=dict)


class AssetSheetOut(AssetSheetIn):
    pass


class AssetDefinitionIn(BaseModel):
    """Wire shape mirroring `AssetDefinition`. Nested fields use
    `dict[str, Any]` so the existing deserialiser owns the shape rules."""

    asset_id: str
    kind: str
    base_prompt: str
    asset_sheet: AssetSheetIn | None = None
    sockets: list[dict[str, Any]] = Field(default_factory=list)
    skin_set: dict[str, list[str]] | None = None
    default_world_style: dict[str, Any] | None = None
    pose_geometry: dict[str, Any] | None = None
    #: CharacterRig passthrough (#2865); `_deser_definition` owns the shape.
    rig: dict[str, Any] | None = None


class AssetDefinitionOut(AssetDefinitionIn):
    pass


class TransformModel(BaseModel):
    tx: float = 0.0
    ty: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rotation: float = 0.0


class SlotModel(BaseModel):
    x: float
    y: float
    w: float
    h: float


class OcclusionHintModel(BaseModel):
    in_front_of: list[str] = Field(default_factory=list)
    behind: list[str] = Field(default_factory=list)


class PersonalizationSlotModel(BaseModel):
    kind: str
    binding: str


class AssetInstanceIn(BaseModel):
    """Wire shape for AssetInstance. `definition` is either a registry
    id (string) or an inline AssetDefinitionIn."""

    instance_id: str
    canvas_id: str
    definition: str | AssetDefinitionIn
    parent_id: str | None = None
    parent_socket: str | None = None
    transform: TransformModel = Field(default_factory=TransformModel)
    slot: SlotModel | None = None
    anchor: str | None = None
    occlusion: OcclusionHintModel = Field(default_factory=OcclusionHintModel)
    personalization: PersonalizationSlotModel | None = None
    skin_binding: dict[str, str] | None = None
    prompt_nudge: str | None = None
    visible: bool = True
    locked: bool = False
    history: list[str] = Field(default_factory=list)
    z_index: int = 0
    #: Per-layer conditioning (#2865).
    ip_adapter_refs: list[str] = Field(default_factory=list)
    lora_stack: list[dict[str, Any]] = Field(default_factory=list)
    rig_binding: dict[str, Any] | None = None


class AssetInstanceOut(AssetInstanceIn):
    pass


class ChildProfileIn(BaseModel):
    profile_id: str
    name: str
    pronouns: str | None = None
    likeness_refs: list[str] = Field(default_factory=list)
    accommodations: list[str] = Field(default_factory=list)
    age_range: str | None = None
    reading_level: str | None = None


class ChildProfileOut(ChildProfileIn):
    pass


class WorldStyleModel(BaseModel):
    era: str
    realism: str
    architectural_register: str
    vehicle_register: str
    palette_anchors: list[str]
    fauna_realism: str
    perspective: str = "flat"


class StyleVolumeModel(BaseModel):
    page_range: tuple[int, int]
    partial_world_style: dict[str, Any] | None = None
    partial_render_style: dict[str, Any] | None = None


class RenderStyleModel(BaseModel):
    style_token: str | None = None
    palette_override: list[str] | None = None
    line_weight: float | None = None


class RegenerateRequest(BaseModel):
    sheet_image: str
    refs: list[str] | None = None
    generation_params: dict[str, Any] | None = None


class RigIn(BaseModel):
    """Wire shape for CharacterRig (#2865); `_deser_rig` owns the shape."""

    rig_id: str
    asset_id: str
    geometry: dict[str, Any]
    pose_library: dict[str, dict[str, Any]] = Field(default_factory=dict)
    head_region: dict[str, Any] | None = None


class RigOut(RigIn):
    pass


class PageOut(BaseModel):
    """One layered page in paint order (#2865)."""

    canvas_id: str
    width: int
    height: int
    background_color: str
    layers: list[AssetInstanceOut]


class RegenerateLayerRequest(BaseModel):
    """The world style is required for a usable regeneration; omitted, the
    service refuses before any store read (honest 400 via the error map)."""

    world_style: WorldStyleModel | None = None
    render_style: RenderStyleModel | None = None
    width: int = 1024
    height: int = 1024


class LayerRegenerationOut(BaseModel):
    instance_id: str
    instance: AssetInstanceOut
    previous_image: str | None
    image: str
    history: list[str]


class SetLayerImageRequest(BaseModel):
    image_ref: str


class RefineLayerRequest(BaseModel):
    prompt: str
    region: str = "full"
    strength: float = 0.6


class BookIn(BaseModel):
    book_id: str
    title: str
    world_style: WorldStyleModel
    style_volumes: list[StyleVolumeModel] = Field(default_factory=list)
    profile_id: str | None = None
    org_id: str = ""


class BookOut(BookIn):
    pass


class PlanRequest(BaseModel):
    page_index: int | None = None
    profile_id: str | None = None
    render_style: RenderStyleModel | None = None
    # Override world_style + volumes from the book row when present.
    world_style: WorldStyleModel | None = None
    style_volumes: list[StyleVolumeModel] | None = None
    book_id: str | None = None


class PlannedRenderModel(BaseModel):
    instance_id: str
    parent_chain: list[str]
    resolved_transform: TransformModel
    prompt: str
    asset_sheet_ref: str | None
    skin_binding: dict[str, str] | None
    z_index: int
    ip_adapter_refs: list[str] = Field(default_factory=list)
    lora_stack: list[dict[str, Any]] = Field(default_factory=list)


class RenderPlanModel(BaseModel):
    canvas_id: str
    page_index: int | None
    world_style: WorldStyleModel
    rendered: list[PlannedRenderModel]


# ─────────────────────────────────────────────────────────────────────
# Conversion helpers (Pydantic ↔ dataclass)
# ─────────────────────────────────────────────────────────────────────


def _definition_in_to_dataclass(d: AssetDefinitionIn) -> AssetDefinition:
    sheet_dict = d.asset_sheet.model_dump() if d.asset_sheet is not None else None
    payload = {
        "asset_id": d.asset_id,
        "kind": d.kind,
        "base_prompt": d.base_prompt,
        "asset_sheet": sheet_dict,
        "sockets": d.sockets,
        "skin_set": d.skin_set,
        "default_world_style": d.default_world_style,
        "pose_geometry": d.pose_geometry,
        "rig": d.rig,
    }
    return _deser_definition(payload)


def _definition_to_out(d: AssetDefinition) -> AssetDefinitionOut:
    ser = _ser_definition(d)
    return AssetDefinitionOut.model_validate(ser)


def _instance_in_to_dataclass(i: AssetInstanceIn) -> AssetInstance:
    if isinstance(i.definition, str):
        definition: AssetDefinition | str = i.definition
    else:
        definition = _definition_in_to_dataclass(i.definition)
    return AssetInstance(
        instance_id=i.instance_id,
        canvas_id=i.canvas_id,
        definition=definition,
        parent_id=i.parent_id,
        parent_socket=i.parent_socket,
        transform=Transform(**i.transform.model_dump()),
        slot=Slot(**i.slot.model_dump()) if i.slot is not None else None,
        anchor=AnchorEnum(i.anchor) if i.anchor is not None else None,
        occlusion=OcclusionHint(
            in_front_of=tuple(i.occlusion.in_front_of),
            behind=tuple(i.occlusion.behind),
        ),
        personalization=(
            PersonalizationSlot(
                kind=i.personalization.kind,  # type: ignore[arg-type]
                binding=i.personalization.binding,
            )
            if i.personalization is not None
            else None
        ),
        skin_binding=dict(i.skin_binding) if i.skin_binding is not None else None,
        prompt_nudge=i.prompt_nudge,
        visible=i.visible,
        locked=i.locked,
        history=tuple(i.history),
        z_index=i.z_index,
        ip_adapter_refs=tuple(i.ip_adapter_refs),
        lora_stack=tuple(_deser_lora(item) for item in i.lora_stack),
        rig_binding=(_deser_rig_binding_wire(i.rig_binding) if i.rig_binding is not None else None),
    )


def _instance_to_out(i: AssetInstance) -> AssetInstanceOut:
    if isinstance(i.definition, str):
        defn_field: str | AssetDefinitionIn = i.definition
    else:
        defn_field = AssetDefinitionIn.model_validate(_ser_definition(i.definition))
    return AssetInstanceOut(
        instance_id=i.instance_id,
        canvas_id=i.canvas_id,
        definition=defn_field,
        parent_id=i.parent_id,
        parent_socket=i.parent_socket,
        transform=TransformModel(**dataclasses.asdict(i.transform)),
        slot=SlotModel(**dataclasses.asdict(i.slot)) if i.slot is not None else None,
        anchor=i.anchor.value if i.anchor is not None else None,
        occlusion=OcclusionHintModel(
            in_front_of=list(i.occlusion.in_front_of),
            behind=list(i.occlusion.behind),
        ),
        personalization=(
            PersonalizationSlotModel(kind=i.personalization.kind, binding=i.personalization.binding)
            if i.personalization is not None
            else None
        ),
        skin_binding=i.skin_binding,
        prompt_nudge=i.prompt_nudge,
        visible=i.visible,
        locked=i.locked,
        history=list(i.history),
        z_index=i.z_index,
        ip_adapter_refs=list(i.ip_adapter_refs),
        lora_stack=[{"name": lora.name, "weight": lora.weight} for lora in i.lora_stack],
        rig_binding=(
            {
                "rig_id": i.rig_binding.rig_id,
                "pose": i.rig_binding.pose,
                "bone_overrides": {k: list(v) for k, v in i.rig_binding.bone_overrides.items()},
            }
            if i.rig_binding is not None
            else None
        ),
    )


def _world_style_in_to_dc(w: WorldStyleModel) -> WorldStyle:
    return WorldStyle(
        era=w.era,
        realism=w.realism,  # type: ignore[arg-type]
        architectural_register=w.architectural_register,
        vehicle_register=w.vehicle_register,
        palette_anchors=tuple(w.palette_anchors),
        fauna_realism=w.fauna_realism,  # type: ignore[arg-type]
        perspective=w.perspective,  # type: ignore[arg-type]
    )


def _world_style_to_out(w: WorldStyle) -> WorldStyleModel:
    return WorldStyleModel.model_validate(_ser_world_style(w))


def _book_to_out(b: Book) -> BookOut:
    return BookOut(
        book_id=b.book_id,
        title=b.title,
        world_style=_world_style_to_out(b.world_style),
        style_volumes=[
            StyleVolumeModel.model_validate(_ser_style_volume(sv)) for sv in b.style_volumes
        ],
        profile_id=b.profile_id,
        org_id=b.org_id,
    )


def _planned_to_model(p: PlannedRender) -> PlannedRenderModel:
    return PlannedRenderModel(
        instance_id=p.instance_id,
        parent_chain=list(p.parent_chain),
        resolved_transform=TransformModel(**dataclasses.asdict(p.resolved_transform)),
        prompt=p.prompt,
        asset_sheet_ref=p.asset_sheet_ref,
        skin_binding=p.skin_binding,
        z_index=p.z_index,
        ip_adapter_refs=list(p.ip_adapter_refs),
        lora_stack=[{"name": lora.name, "weight": lora.weight} for lora in p.lora_stack],
    )


def _deser_lora(item: dict[str, Any]) -> Any:
    from maistro_canvas.layers import LoraRef

    return LoraRef(name=str(item["name"]), weight=float(item.get("weight", 1.0)))


def _deser_rig_binding_wire(d: dict[str, Any]) -> Any:
    from maistro_canvas.layers import RigBinding

    return RigBinding(
        rig_id=str(d["rig_id"]),
        pose=d.get("pose"),
        bone_overrides={
            k: (float(v[0]), float(v[1])) for k, v in (d.get("bone_overrides") or {}).items()
        },
    )


def _plan_to_model(plan: RenderPlan) -> RenderPlanModel:
    return RenderPlanModel(
        canvas_id=plan.canvas_id,
        page_index=plan.page_index,
        world_style=_world_style_to_out(plan.world_style),
        rendered=[_planned_to_model(p) for p in plan.rendered],
    )


# ─────────────────────────────────────────────────────────────────────
# Domain-error → HTTP mapping
# ─────────────────────────────────────────────────────────────────────


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AssetDefinitionNotFoundError):
        return HTTPException(404, {"detail": str(exc), "code": exc.code})
    if isinstance(exc, AssetSheetNotFoundError):
        return HTTPException(404, {"detail": str(exc), "code": exc.code})
    if isinstance(
        exc,
        OcclusionCycleError
        | SkinBindingError
        | MissingSocketError
        | PoseGeometryMismatchError
        | WorldStyleConflictError
        | UnknownPoseError,
    ):
        return HTTPException(422, {"detail": str(exc), "code": exc.code})
    if isinstance(exc, IdentityProtectionError | LayerImageMissingError):
        return HTTPException(409, {"detail": str(exc), "code": exc.code})
    if isinstance(exc, ValueError):
        return HTTPException(400, {"detail": str(exc)})
    return HTTPException(500, {"detail": str(exc)})


# ─────────────────────────────────────────────────────────────────────
# Router factory
# ─────────────────────────────────────────────────────────────────────


def make_router(
    get_store: GetStore,
    *,
    page_service: AssetStorePageService | None = None,
) -> APIRouter:
    """Build a FastAPI router wired to a store factory.

    Tests pass an ``InMemoryAssetStore`` factory; production passes a
    factory producing a session-bound ``PostgresAssetStore``.

    Scope (#857): every handler resolves the caller's org from the
    authenticated principal's org scope and passes it to the store;
    a body-provided ``org_id`` (books) is only a selection, refused when it
    names a scope other than the caller's. The store predicates every
    query on it, so a guessed id from another org answers 404.
    """
    router = APIRouter(prefix="/v2/canvas", tags=["canvas-v2"])

    async def store_dep() -> AssetStore:
        return get_store()

    # ── AssetDefinition ─────────────────────────────────────────────

    @router.post(
        "/asset-definitions",
        response_model=AssetDefinitionOut,
        status_code=status.HTTP_201_CREATED,
    )
    async def register_definition(
        body: AssetDefinitionIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetDefinitionOut:
        try:
            defn = _definition_in_to_dataclass(body)
            saved = await store.register_definition(defn, org_id=scope_org_id(auth))
            return _definition_to_out(saved)
        except Exception as exc:
            raise _http_error(exc) from exc

    @router.get("/asset-definitions/{asset_id}", response_model=AssetDefinitionOut)
    async def get_definition(
        asset_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetDefinitionOut:
        defn = await store.get_definition(asset_id, org_id=scope_org_id(auth))
        if defn is None:
            raise HTTPException(
                404,
                {
                    "detail": f"AssetDefinition {asset_id!r} not found",
                    "code": "ASSET_DEFINITION_NOT_FOUND",
                },
            )
        return _definition_to_out(defn)

    @router.get("/asset-definitions", response_model=list[AssetDefinitionOut])
    async def list_definitions(
        kind: str = Query(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> list[AssetDefinitionOut]:
        defs = await store.list_definitions_by_kind(kind, org_id=scope_org_id(auth))
        return [_definition_to_out(d) for d in defs]

    @router.put("/asset-definitions/{asset_id}", response_model=AssetDefinitionOut)
    async def update_definition(
        asset_id: str = Path(...),
        body: AssetDefinitionIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetDefinitionOut:
        if asset_id != body.asset_id:
            raise HTTPException(409, {"detail": "asset_id in path and body do not match"})
        try:
            saved = await store.update_definition(
                _definition_in_to_dataclass(body), org_id=scope_org_id(auth)
            )
            return _definition_to_out(saved)
        except Exception as exc:
            raise _http_error(exc) from exc

    # ── AssetSheet ──────────────────────────────────────────────────

    @router.put("/asset-sheets/{asset_id}", response_model=AssetSheetOut)
    async def upsert_sheet(
        asset_id: str = Path(...),
        body: AssetSheetIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetSheetOut:
        if asset_id != body.asset_id:
            raise HTTPException(409, {"detail": "asset_id in path and body do not match"})
        sheet = AssetSheet(
            asset_id=body.asset_id,
            refs=tuple(body.refs),
            sheet_image=body.sheet_image,
            revision=body.revision,
            generation_params=dict(body.generation_params),
        )
        try:
            await store.upsert_sheet(sheet, org_id=scope_org_id(auth))
        except Exception as exc:
            raise _http_error(exc) from exc
        return AssetSheetOut(**body.model_dump())

    @router.get("/asset-sheets/{asset_id}", response_model=AssetSheetOut)
    async def get_sheet(
        asset_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetSheetOut:
        sheet = await store.get_sheet(asset_id, org_id=scope_org_id(auth))
        if sheet is None:
            raise HTTPException(
                404,
                {"detail": f"AssetSheet {asset_id!r} not found", "code": "ASSET_SHEET_NOT_FOUND"},
            )
        return AssetSheetOut(
            asset_id=sheet.asset_id,
            refs=list(sheet.refs),
            sheet_image=sheet.sheet_image,
            revision=sheet.revision,
            generation_params=dict(sheet.generation_params),
        )

    @router.post("/asset-sheets/{asset_id}/regenerate", response_model=AssetSheetOut)
    async def regenerate_sheet(
        asset_id: str = Path(...),
        body: RegenerateRequest = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetSheetOut:
        try:
            sheet = await store.regenerate_sheet(
                asset_id,
                body.sheet_image,
                refs=tuple(body.refs) if body.refs is not None else None,
                params=body.generation_params,
                org_id=scope_org_id(auth),
            )
            return AssetSheetOut(
                asset_id=sheet.asset_id,
                refs=list(sheet.refs),
                sheet_image=sheet.sheet_image,
                revision=sheet.revision,
                generation_params=dict(sheet.generation_params),
            )
        except Exception as exc:
            raise _http_error(exc) from exc

    # ── AssetInstance ───────────────────────────────────────────────

    @router.post("/asset-instances", response_model=AssetInstanceOut)
    async def upsert_instance(
        body: AssetInstanceIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetInstanceOut:
        try:
            instance = _instance_in_to_dataclass(body)
            saved = await store.upsert_instance(instance, org_id=scope_org_id(auth))
            return _instance_to_out(saved)
        except Exception as exc:
            raise _http_error(exc) from exc

    @router.get("/asset-instances/{instance_id}", response_model=AssetInstanceOut)
    async def get_instance(
        instance_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetInstanceOut:
        instance = await store.get_instance(instance_id, org_id=scope_org_id(auth))
        if instance is None:
            raise HTTPException(404, {"detail": f"AssetInstance {instance_id!r} not found"})
        return _instance_to_out(instance)

    @router.delete("/asset-instances/{instance_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def remove_instance(
        instance_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> None:
        await store.remove_instance(instance_id, org_id=scope_org_id(auth))

    @router.get(
        "/canvases/{canvas_id}/instances",
        response_model=list[AssetInstanceOut],
    )
    async def list_instances(
        canvas_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> list[AssetInstanceOut]:
        rows = await store.list_instances(canvas_id, org_id=scope_org_id(auth))
        return [_instance_to_out(r) for r in rows]

    # ── ChildProfile ────────────────────────────────────────────────

    @router.put("/child-profiles/{profile_id}", response_model=ChildProfileOut)
    async def upsert_profile(
        profile_id: str = Path(...),
        body: ChildProfileIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> ChildProfileOut:
        if profile_id != body.profile_id:
            raise HTTPException(409, {"detail": "profile_id in path and body do not match"})
        profile = ChildProfile(
            profile_id=body.profile_id,
            name=body.name,
            pronouns=body.pronouns,
            likeness_refs=tuple(body.likeness_refs),
            accommodations=tuple(body.accommodations),
            age_range=body.age_range,
            reading_level=body.reading_level,
        )
        try:
            await store.upsert_profile(profile, org_id=scope_org_id(auth))
        except Exception as exc:
            raise _http_error(exc) from exc
        return ChildProfileOut(**body.model_dump())

    @router.get("/child-profiles/{profile_id}", response_model=ChildProfileOut)
    async def get_profile(
        profile_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> ChildProfileOut:
        profile = await store.get_profile(profile_id, org_id=scope_org_id(auth))
        if profile is None:
            raise HTTPException(404, {"detail": f"ChildProfile {profile_id!r} not found"})
        return ChildProfileOut(
            profile_id=profile.profile_id,
            name=profile.name,
            pronouns=profile.pronouns,
            likeness_refs=list(profile.likeness_refs),
            accommodations=list(profile.accommodations),
            age_range=profile.age_range,
            reading_level=profile.reading_level,
        )

    # ── Book ────────────────────────────────────────────────────────

    @router.post(
        "/books",
        response_model=BookOut,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_book(
        body: BookIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> BookOut:
        # The body's ``org_id`` is a selection, never an authority (#857):
        # naming a scope other than the caller's is refused rather than
        # silently re-scoped, and the stored scope is always the caller's.
        if body.org_id and body.org_id != scope_org_id(auth):
            raise HTTPException(
                403,
                {
                    "detail": (
                        f"org_id {body.org_id!r} is not selectable by this principal;"
                        f" resources are created in {scope_org_id(auth)!r}"
                    )
                },
            )
        try:
            volumes = tuple(_deser_style_volume(sv.model_dump()) for sv in body.style_volumes)
            world_style = _world_style_in_to_dc(body.world_style)
            # In-memory store has create_book; same on PostgresAssetStore.
            book = await _create_book_via(
                store,
                book_id=body.book_id,
                title=body.title,
                world_style=world_style,
                style_volumes=volumes,
                profile_id=body.profile_id,
                org_id=scope_org_id(auth),
            )
            return _book_to_out(book)
        except Exception as exc:
            raise _http_error(exc) from exc

    @router.get("/books/{book_id}", response_model=BookOut)
    async def get_book(
        book_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> BookOut:
        book = await store.get_book(book_id, org_id=scope_org_id(auth))
        if book is None:
            raise HTTPException(404, {"detail": f"Book {book_id!r} not found"})
        return _book_to_out(book)

    @router.put("/books/{book_id}", response_model=BookOut)
    async def update_book(
        book_id: str = Path(...),
        body: BookIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> BookOut:
        if book_id != body.book_id:
            raise HTTPException(409, {"detail": "book_id in path and body do not match"})
        if body.org_id and body.org_id != scope_org_id(auth):
            raise HTTPException(
                403,
                {
                    "detail": (
                        f"org_id {body.org_id!r} is not selectable by this principal;"
                        f" resources are updated in {scope_org_id(auth)!r}"
                    )
                },
            )
        try:
            volumes = tuple(_deser_style_volume(sv.model_dump()) for sv in body.style_volumes)
            book = Book(
                book_id=body.book_id,
                title=body.title,
                world_style=_world_style_in_to_dc(body.world_style),
                style_volumes=volumes,
                profile_id=body.profile_id,
                org_id=scope_org_id(auth),
            )
            saved = await store.update_book(book, org_id=scope_org_id(auth))
            return _book_to_out(saved)
        except Exception as exc:
            raise _http_error(exc) from exc

    # ── Render plan ─────────────────────────────────────────────────

    @router.post("/canvases/{canvas_id}/plan", response_model=RenderPlanModel)
    async def render_plan(
        canvas_id: str = Path(...),
        body: PlanRequest = Body(default_factory=PlanRequest),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> RenderPlanModel:
        try:
            instances = await store.list_instances(canvas_id, org_id=scope_org_id(auth))
            world_style: WorldStyle | None = None
            volumes: tuple[StyleVolume, ...] = ()
            profile: ChildProfile | None = None

            if body.book_id is not None:
                book = await store.get_book(body.book_id, org_id=scope_org_id(auth))
                if book is None:
                    raise HTTPException(404, {"detail": f"Book {body.book_id!r} not found"})
                world_style = book.world_style
                volumes = book.style_volumes
                if profile is None and book.profile_id is not None:
                    profile = await store.get_profile(book.profile_id, org_id=scope_org_id(auth))

            if body.world_style is not None:
                world_style = _world_style_in_to_dc(body.world_style)
            if body.style_volumes is not None:
                volumes = tuple(_deser_style_volume(sv.model_dump()) for sv in body.style_volumes)
            if body.profile_id is not None:
                profile = await store.get_profile(body.profile_id, org_id=scope_org_id(auth))

            if world_style is None:
                raise HTTPException(
                    400,
                    {
                        "detail": "world_style is required: provide it in the body, "
                        "or pass a book_id whose row carries one.",
                    },
                )

            render_style = (
                _deser_render_style(body.render_style.model_dump())
                if body.render_style is not None
                else None
            )

            async def _registry_lookup(
                asset_id: str,
            ) -> AssetDefinition | None:
                return await store.get_definition(asset_id, org_id=scope_org_id(auth))

            # plan_render expects a sync callable; wrap by pre-fetching
            # all referenced definitions. For most pages this is small.
            referenced_ids = {i.definition for i in instances if isinstance(i.definition, str)}
            preloaded: dict[str, AssetDefinition | None] = {}
            for aid in referenced_ids:
                preloaded[aid] = await store.get_definition(aid, org_id=scope_org_id(auth))

            def lookup(asset_id: str) -> AssetDefinition | None:
                return preloaded.get(asset_id)

            plan = plan_render(
                canvas_id=canvas_id,
                instances=instances,
                world_style=world_style,
                style_volumes=volumes,
                page_index=body.page_index,
                render_style=render_style,
                profile=profile,
                registry_lookup=lookup,
            )
            return _plan_to_model(plan)
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc

    # ── CharacterRig (#2865) ───────────────────────────────────────

    @router.put("/asset-definitions/{asset_id}/rig", response_model=AssetDefinitionOut)
    async def define_rig(
        asset_id: str = Path(...),
        body: RigIn = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetDefinitionOut:
        if asset_id != body.asset_id:
            raise HTTPException(409, {"detail": "asset_id in path and body do not match"})
        try:
            defn = await store.get_definition(asset_id, org_id=scope_org_id(auth))
            if defn is None:
                raise AssetDefinitionNotFoundError(asset_id)
            rig = _deser_rig_wire(body.model_dump())
            rigs = AssetRigService(store, org_id=scope_org_id(auth))
            await rigs.define_rig(rig)
            saved = await store.get_definition(asset_id, org_id=scope_org_id(auth))
            assert saved is not None  # just read back
            return _definition_to_out(saved)
        except Exception as exc:
            raise _http_error(exc) from exc

    @router.get("/asset-definitions/{asset_id}/rig", response_model=RigOut)
    async def get_rig(
        asset_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> RigOut:
        defn = await store.get_definition(asset_id, org_id=scope_org_id(auth))
        if defn is None:
            raise HTTPException(
                404,
                {
                    "detail": f"AssetDefinition {asset_id!r} not found",
                    "code": "ASSET_DEFINITION_NOT_FOUND",
                },
            )
        if defn.rig is None:
            raise HTTPException(
                404, {"detail": f"Asset {asset_id!r} is not rigged", "code": "RIG_NOT_FOUND"}
            )
        return RigOut.model_validate(_ser_rig(defn.rig))

    # ── Layered page (#2865) ──────────────────────────────────────

    def _require_page_scope(auth: Principal) -> None:
        """Reject when the caller's org differs from the page service's scope.

        ``AssetStorePageService`` runs every store operation under its
        constructor-bound ``_org_id``; the caller-scoped check must therefore
        happen here, before any page access (#857).
        """
        if page_service is not None and page_service.org_id != scope_org_id(auth):
            raise HTTPException(
                403,
                {
                    "detail": "canvas is not accessible from this organization",
                    "code": "ORG_SCOPE_MISMATCH",
                },
            )

    @router.get("/canvases/{canvas_id}/page", response_model=PageOut)
    async def page(
        canvas_id: str = Path(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> PageOut:
        if page_service is None:
            raise HTTPException(
                503,
                {
                    "detail": (
                        "layered page service not wired into this router; the page"
                        " surface needs canvas geometry, generation and compositing"
                    ),
                    "code": "PAGE_SERVICE_UNAVAILABLE",
                },
            )
        try:
            _require_page_scope(auth)
            view = await page_service.page(canvas_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc
        return PageOut(
            canvas_id=view.canvas.id,
            width=view.canvas.width,
            height=view.canvas.height,
            background_color=view.canvas.background_color,
            layers=[_instance_to_out(layer) for layer in view.layers],
        )

    @router.post(
        "/canvases/{canvas_id}/layers/{instance_id}/regenerate",
        response_model=LayerRegenerationOut,
    )
    async def regenerate_layer(
        canvas_id: str = Path(...),
        instance_id: str = Path(...),
        body: RegenerateLayerRequest = Body(default_factory=RegenerateLayerRequest),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> LayerRegenerationOut:
        if page_service is None:
            raise HTTPException(
                503,
                {
                    "detail": "layered page service not wired into this router",
                    "code": "PAGE_SERVICE_UNAVAILABLE",
                },
            )
        try:
            _require_page_scope(auth)
            instance = await store.get_instance(instance_id, org_id=scope_org_id(auth))
            if instance is None or instance.canvas_id != canvas_id:
                raise HTTPException(404, {"detail": f"AssetInstance {instance_id!r} not found"})
            result = await page_service.regenerate_layer(
                instance_id,
                world_style=(
                    _world_style_in_to_dc(body.world_style)
                    if body.world_style is not None
                    else None
                ),
                render_style=(
                    _deser_render_style(body.render_style.model_dump())
                    if body.render_style is not None
                    else None
                ),
                size=(body.width, body.height),
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc
        return LayerRegenerationOut(
            instance_id=result.instance_id,
            instance=_instance_to_out(result.instance),
            previous_image=result.previous_image,
            image=result.image,
            history=list(result.history),
        )

    @router.post(
        "/canvases/{canvas_id}/layers/{instance_id}/image", response_model=AssetInstanceOut
    )
    async def set_layer_image(
        canvas_id: str = Path(...),
        instance_id: str = Path(...),
        body: SetLayerImageRequest = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetInstanceOut:
        if page_service is None:
            raise HTTPException(
                503,
                {
                    "detail": "layered page service not wired into this router",
                    "code": "PAGE_SERVICE_UNAVAILABLE",
                },
            )
        try:
            _require_page_scope(auth)
            instance = await store.get_instance(instance_id, org_id=scope_org_id(auth))
            if instance is None or instance.canvas_id != canvas_id:
                raise HTTPException(404, {"detail": f"AssetInstance {instance_id!r} not found"})
            updated = await page_service.set_layer_image(instance_id, image_ref=body.image_ref)
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc
        return _instance_to_out(updated)

    @router.post(
        "/canvases/{canvas_id}/layers/{instance_id}/refine", response_model=AssetInstanceOut
    )
    async def refine_layer(
        canvas_id: str = Path(...),
        instance_id: str = Path(...),
        body: RefineLayerRequest = Body(...),
        store: AssetStore = Depends(store_dep),
        auth: Principal = Depends(get_current_user),
    ) -> AssetInstanceOut:
        if page_service is None:
            raise HTTPException(
                503,
                {
                    "detail": "layered page service not wired into this router",
                    "code": "PAGE_SERVICE_UNAVAILABLE",
                },
            )
        try:
            _require_page_scope(auth)
            instance = await store.get_instance(instance_id, org_id=scope_org_id(auth))
            if instance is None or instance.canvas_id != canvas_id:
                raise HTTPException(404, {"detail": f"AssetInstance {instance_id!r} not found"})
            await page_service.refine_layer(
                instance_id,
                prompt=body.prompt,
                region=body.region,
                strength=body.strength,
            )
            updated = await store.get_instance(instance_id, org_id=scope_org_id(auth))
            assert updated is not None  # just persisted by refine_layer
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc
        return _instance_to_out(updated)

    async def _composite_response(canvas_id: str, auth: Principal) -> Response:
        if page_service is None:
            raise HTTPException(
                503,
                {
                    "detail": "layered page service not wired into this router",
                    "code": "PAGE_SERVICE_UNAVAILABLE",
                },
            )
        _require_page_scope(auth)
        try:
            result = await page_service.composite(canvas_id)
        except Exception as exc:
            raise _http_error(exc) from exc
        return Response(content=result.image_bytes, media_type="image/png")

    @router.post("/canvases/{canvas_id}/composite", response_class=Response)
    async def composite(
        canvas_id: str = Path(...),
        auth: Principal = Depends(get_current_user),
    ) -> Response:
        return await _composite_response(canvas_id, auth)

    @router.post("/canvases/{canvas_id}/export", response_class=Response)
    async def export_snapshot(
        canvas_id: str = Path(...),
        auth: Principal = Depends(get_current_user),
    ) -> Response:
        if page_service is None:
            raise HTTPException(
                503,
                {
                    "detail": "layered page service not wired into this router",
                    "code": "PAGE_SERVICE_UNAVAILABLE",
                },
            )
        try:
            _require_page_scope(auth)
            # The only export path: the flat composite, persisted.
            result = await page_service.export_snapshot(canvas_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc
        return Response(content=result.image_bytes, media_type="image/png")

    return router


async def _create_book_via(
    store: AssetStore,
    *,
    book_id: str,
    title: str,
    world_style: WorldStyle,
    style_volumes: tuple[StyleVolume, ...],
    profile_id: str | None,
    org_id: str,
) -> Book:
    """Helper that calls create_book regardless of the store flavour."""
    book: Book = await store.create_book(
        book_id=book_id,
        title=title,
        world_style=world_style,
        style_volumes=style_volumes,
        profile_id=profile_id,
        org_id=org_id,
    )
    return book


__all__ = [
    "AssetDefinitionIn",
    "AssetDefinitionOut",
    "AssetInstanceIn",
    "AssetInstanceOut",
    "AssetSheetIn",
    "AssetSheetOut",
    "BookIn",
    "BookOut",
    "ChildProfileIn",
    "ChildProfileOut",
    "LayerRegenerationOut",
    "PageOut",
    "PlanRequest",
    "PlannedRenderModel",
    "RegenerateLayerRequest",
    "RenderPlanModel",
    "RigIn",
    "RigOut",
    "SetLayerImageRequest",
    "TransformModel",
    "WorldStyleModel",
    "make_router",
]
