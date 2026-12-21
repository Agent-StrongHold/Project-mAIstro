"""LayeredPage protocol and service tests (#2865, ADR-121326).

The page is a view over the canonical stores, never a second authority.
These tests pin the behaviors the issue names: z-order with occlusion,
per-layer history that advances only the regenerated layer, conditioning
(IP-adapter refs, LoRA stack, sheet reuse) forwarded to the governed
client, identity-guarded refine, compositing on demand, and an export
path that yields the flat composite alone.
"""

from __future__ import annotations

import dataclasses
import io
from dataclasses import dataclass, field
from typing import Any

import pytest
from PIL import Image

from maistro_canvas.canvas.asset_store import InMemoryAssetStore
from maistro_canvas.canvas.compositor import PilCompositorService
from maistro_canvas.layers import (
    AssetDefinition,
    AssetInstance,
    AssetSheet,
    CharacterPose,
    CharacterRig,
    HeadRegion,
    LayerKind,
    LoraRef,
    OcclusionHint,
    RigBinding,
    WorldStyle,
)
from maistro_canvas.page import AssetStorePageService
from maistro_canvas.protocols import (
    CharacterRigService,
    ImageData,
    LayeredPageService,
)
from maistro_canvas.rig import AssetRigService
from maistro_canvas.types import (
    CanvasNotFoundError,
    CanvasRecord,
    CompositeResult,
    IdentityProtectionError,
    LayerImageMissingError,
    LayerNotFoundError,
    UnknownPoseError,
)

ORG = "org-page"

pytestmark = [pytest.mark.contract("behavioral")]


@pytest.fixture
def store() -> InMemoryAssetStore:
    return InMemoryAssetStore()


def _world_style() -> WorldStyle:
    return WorldStyle(
        era="modern",
        realism="watercolor",
        architectural_register="cottage",
        vehicle_register="pickup",
        palette_anchors=("sage",),
        fauna_realism="cute",
    )


class FakeImageGenClient:
    """Captures generate/refine calls; returns distinguishable images."""

    def __init__(self) -> None:
        self.generate_calls: list[dict[str, Any]] = []
        self.refine_calls: list[dict[str, Any]] = []
        self._counter = 0

    async def generate(self, **kwargs: Any) -> list[ImageData]:
        self._counter += 1
        self.generate_calls.append(kwargs)
        return [
            ImageData(
                width=kwargs["width"], height=kwargs["height"], url=f"/gen-{self._counter}.png"
            )
        ]

    async def refine(
        self,
        *,
        model_id: str,
        source_url: str,
        prompt: str,
        region: str = "full",
        strength: float = 0.6,
    ) -> ImageData:
        self._counter += 1
        self.refine_calls.append(
            {
                "model_id": model_id,
                "source_url": source_url,
                "prompt": prompt,
                "region": region,
                "strength": strength,
            }
        )
        return ImageData(width=64, height=64, url=f"/refined-{self._counter}.png")


@dataclass
class FakeCanvasStore:
    """get_canvas + save_composite only — the page service's canvas-side
    contract. Records saved composites so the export test can pin that
    the flat composite, and only it, is persisted."""

    canvas: CanvasRecord
    saved: list[CompositeResult] = field(default_factory=list)

    async def get_canvas(self, canvas_id: str, *, org_id: str) -> CanvasRecord | None:
        return self.canvas if canvas_id == self.canvas.id else None

    async def save_composite(self, result: CompositeResult, *, org_id: str) -> CompositeResult:
        self.saved.append(result)
        return result


class DictImageStore:
    """PIL-image fetch over a dict (the compositor test's pattern)."""

    def __init__(self, images: dict[str, Image.Image]) -> None:
        self.images = images

    async def fetch(self, url: str) -> Image.Image:
        return self.images[url]


def _png(size: tuple[int, int], color: tuple[int, int, int, int]) -> Image.Image:
    return Image.new("RGBA", size, color)


def _canvas(canvas_id: str = "c1") -> CanvasRecord:
    return CanvasRecord(id=canvas_id, name="p", width=64, height=64, background_color="#000000")


def _services(
    store: InMemoryAssetStore,
    gen: FakeImageGenClient,
    canvas: CanvasRecord | None = None,
    images: dict[str, Image.Image] | None = None,
) -> tuple[AssetStorePageService, FakeCanvasStore]:
    canvas_store = FakeCanvasStore(canvas or _canvas())
    compositor = PilCompositorService(DictImageStore(images or {}))
    service = AssetStorePageService(
        store,
        canvas_store,
        gen,
        compositor,
        org_id=ORG,
        default_model_id="draft-1",
    )
    return service, canvas_store


# ── Protocol shape ──────────────────────────────────────────────────


def test_page_and_rig_services_are_runtime_checkable() -> None:
    service = AssetStorePageService(
        InMemoryAssetStore(),
        FakeCanvasStore(_canvas()),
        FakeImageGenClient(),
        PilCompositorService(DictImageStore({})),
        org_id=ORG,
    )
    assert isinstance(service, LayeredPageService)
    assert isinstance(AssetRigService(InMemoryAssetStore(), org_id=ORG), CharacterRigService)


# ── Page view: z-order + occlusion ──────────────────────────────────


@pytest.mark.asyncio
async def test_page_orders_by_z_then_occlusion(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.register_definition(
        AssetDefinition(asset_id="char", kind=LayerKind.CHARACTER, base_prompt="hero"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky", z_index=0),
        org_id=ORG,
    )
    # 'hero' must paint before 'bg' despite the higher z: the occlusion
    # constraint, not the tiebreak, drives the order.
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero",
            canvas_id="c1",
            definition="char",
            z_index=1,
            occlusion=OcclusionHint(behind=("bg",)),
        ),
        org_id=ORG,
    )
    view = await service.page("c1")
    assert [layer.instance_id for layer in view.layers] == ["hero", "bg"]


@pytest.mark.asyncio
async def test_page_missing_canvas_raises(store: InMemoryAssetStore) -> None:
    service, _ = _services(store, FakeImageGenClient())
    with pytest.raises(CanvasNotFoundError):
        await service.page("nope")


# ── Regenerate one layer in isolation ───────────────────────────────


@pytest.mark.asyncio
async def test_regenerate_layer_appends_history_in_isolation(
    store: InMemoryAssetStore,
) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.register_definition(
        AssetDefinition(asset_id="char", kind=LayerKind.CHARACTER, base_prompt="hero"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky", history=("/old-bg.png",)),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="hero", canvas_id="c1", definition="char"),
        org_id=ORG,
    )
    result = await service.regenerate_layer("hero", world_style=_world_style())
    assert result.previous_image is None
    assert result.image == "/gen-1.png"
    assert result.history == ("/gen-1.png",)
    # Isolation: the other layer's history is untouched, on the store.
    bg = await store.get_instance("bg", org_id=ORG)
    assert bg is not None and bg.history == ("/old-bg.png",)
    persisted = await store.get_instance("hero", org_id=ORG)
    assert persisted is not None and persisted.history == ("/gen-1.png",)


@pytest.mark.asyncio
async def test_regenerate_layer_second_pass_chains_history(
    store: InMemoryAssetStore,
) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky"),
        org_id=ORG,
    )
    first = await service.regenerate_layer("bg", world_style=_world_style())
    second = await service.regenerate_layer("bg", world_style=_world_style())
    assert second.previous_image == first.image
    assert second.history == (first.image, second.image)


@pytest.mark.asyncio
async def test_regenerate_forwards_conditioning_and_sheet(
    store: InMemoryAssetStore,
) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    sheet = AssetSheet(
        asset_id="hero", refs=("/r1.png",), sheet_image="/hero-sheet.png", revision=2
    )
    await store.register_definition(
        AssetDefinition(
            asset_id="hero",
            kind=LayerKind.CHARACTER,
            base_prompt="a hero",
            asset_sheet=sheet,
        ),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero",
            canvas_id="c1",
            definition="hero",
            prompt_nudge="waving",
            skin_binding={"child_name": "maya"},
            ip_adapter_refs=("/likeness-a.png", "/likeness-b.png"),
            lora_stack=(LoraRef(name="storybook-xl", weight=0.8),),
        ),
        org_id=ORG,
    )
    await service.regenerate_layer("hero", world_style=_world_style())
    [call] = gen.generate_calls
    # Generated once, reused for conditioning: the sheet rides by
    # reference, at its persisted revision — a render never regenerates it.
    assert call["asset_sheet"] is not None
    assert call["asset_sheet"].sheet_image == "/hero-sheet.png"
    assert call["asset_sheet"].revision == 2
    assert call["ip_adapter_refs"] == ("/likeness-a.png", "/likeness-b.png")
    assert call["lora_stack"] == (LoraRef(name="storybook-xl", weight=0.8),)
    assert "a hero" in call["prompt"]
    assert "waving" in call["prompt"]
    assert "maya" in call["prompt"]
    assert call["world_style"] is not None


@pytest.mark.asyncio
async def test_regenerate_requires_world_style(store: InMemoryAssetStore) -> None:
    service, _ = _services(store, FakeImageGenClient())
    with pytest.raises(ValueError, match="world style"):
        await service.regenerate_layer("hero")


@pytest.mark.asyncio
async def test_regenerate_missing_layer_raises(store: InMemoryAssetStore) -> None:
    service, _ = _services(store, FakeImageGenClient())
    with pytest.raises(LayerNotFoundError):
        await service.regenerate_layer("ghost", world_style=_world_style())


@pytest.mark.asyncio
async def test_regenerate_unknown_registry_definition_raises(
    store: InMemoryAssetStore,
) -> None:
    """A registry reference that stops resolving (definition removed after
    the instance was written) fails the regeneration honestly."""
    service, _ = _services(store, FakeImageGenClient())
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky"),
        org_id=ORG,
    )
    # Drop the definition out from under the instance (the write path
    # refuses dangling refs, so the only way to reach this state is
    # removal after the fact).
    store._definitions.clear()
    from maistro_canvas.types import AssetDefinitionNotFoundError

    with pytest.raises(AssetDefinitionNotFoundError):
        await service.regenerate_layer("bg", world_style=_world_style())


# ── set_layer_image: pick and rollback ──────────────────────────────


@pytest.mark.asyncio
async def test_set_layer_image_appends_and_rolls_back(store: InMemoryAssetStore) -> None:
    service, _ = _services(store, FakeImageGenClient())
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky"),
        org_id=ORG,
    )
    first = await service.set_layer_image("bg", image_ref="/v1.png")
    assert first.history == ("/v1.png",)
    second = await service.set_layer_image("bg", image_ref="/v2.png")
    assert second.history == ("/v1.png", "/v2.png")
    # Rollback is a re-append: history is append-only, current is last.
    rolled = await service.set_layer_image("bg", image_ref="/v1.png")
    assert rolled.history == ("/v1.png", "/v2.png", "/v1.png")
    assert rolled.history[-1] == "/v1.png"


# ── Refine: identity-guarded ────────────────────────────────────────


def _rigged_character_definition() -> AssetDefinition:
    return AssetDefinition(
        asset_id="hero",
        kind=LayerKind.CHARACTER,
        base_prompt="a hero",
        rig=CharacterRig(
            rig_id="rig-hero",
            asset_id="hero",
            geometry=CharacterPose(bones={"hip": (0.5, 0.5)}),
            head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3),
        ),
    )


@pytest.mark.asyncio
async def test_refine_layer_refused_without_face_mask(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(_rigged_character_definition(), org_id=ORG)
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero",
            canvas_id="c1",
            definition="hero",
            history=("/hero-v1.png",),
        ),
        org_id=ORG,
    )
    with pytest.raises(IdentityProtectionError):
        await service.refine_layer("hero", prompt="smile", region="face")
    # The guard runs before the egress: no provider call happened, and the
    # history is untouched.
    assert gen.refine_calls == []
    hero = await store.get_instance("hero", org_id=ORG)
    assert hero is not None and hero.history == ("/hero-v1.png",)


@pytest.mark.asyncio
async def test_refine_layer_with_face_mask_allowed(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    defn = _rigged_character_definition()
    assert defn.rig is not None and defn.rig.head_region is not None
    await store.register_definition(
        dataclasses.replace(
            defn,
            rig=dataclasses.replace(
                defn.rig,
                head_region=dataclasses.replace(defn.rig.head_region, face_mask="/masks/hero.png"),
            ),
        ),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero",
            canvas_id="c1",
            definition="hero",
            history=("/hero-v1.png",),
        ),
        org_id=ORG,
    )
    refined = await service.refine_layer("hero", prompt="smile", region="face")
    assert refined.url == "/refined-1.png"
    [call] = gen.refine_calls
    assert call["source_url"] == "/hero-v1.png"
    assert call["region"] == "face"
    hero = await store.get_instance("hero", org_id=ORG)
    assert hero is not None and hero.history[-1] == "/refined-1.png"


@pytest.mark.asyncio
async def test_refine_layer_non_head_region_needs_no_mask(
    store: InMemoryAssetStore,
) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(_rigged_character_definition(), org_id=ORG)
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero",
            canvas_id="c1",
            definition="hero",
            history=("/hero-v1.png",),
        ),
        org_id=ORG,
    )
    await service.refine_layer("hero", prompt="new boots", region="boots")
    assert len(gen.refine_calls) == 1


@pytest.mark.asyncio
async def test_refine_layer_without_image_raises(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky"),
        org_id=ORG,
    )
    with pytest.raises(LayerImageMissingError):
        await service.refine_layer("bg", prompt="dusk", region="background")
    assert gen.refine_calls == []


# ── Composite on demand / flat-only export ──────────────────────────


def _images_for(
    urls_and_colors: list[tuple[str, tuple[int, int, int, int]]],
) -> dict[str, Image.Image]:
    return {url: _png((32, 32), color) for url, color in urls_and_colors}


@pytest.mark.asyncio
async def test_composite_renders_flat_page_from_history(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    images = _images_for([("/sky.png", (30, 60, 120, 255)), ("/hero.png", (200, 40, 40, 255))])
    service, _ = _services(store, gen, images=images)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.register_definition(
        AssetDefinition(asset_id="char", kind=LayerKind.CHARACTER, base_prompt="hero"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky", history=("/sky.png",)),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero", canvas_id="c1", definition="char", history=("/hero.png",)
        ),
        org_id=ORG,
    )
    result = await service.composite("c1")
    assert result.canvas_id == "c1"
    assert (result.width, result.height) == (64, 64)
    decoded = Image.open(io.BytesIO(result.image_bytes))
    assert decoded.size == (64, 64)


@pytest.mark.asyncio
async def test_composite_skips_layers_without_images(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    images = _images_for([("/sky.png", (30, 60, 120, 255))])
    service, _ = _services(store, gen, images=images)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.register_definition(
        AssetDefinition(asset_id="char", kind=LayerKind.CHARACTER, base_prompt="hero"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="bg", canvas_id="c1", definition="sky", history=("/sky.png",)),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(instance_id="hero", canvas_id="c1", definition="char"),
        org_id=ORG,
    )
    result = await service.composite("c1")
    # The ungenerated layer is a transparent gap, not an error.
    assert result.canvas_id == "c1"


@pytest.mark.asyncio
async def test_composite_refuses_non_uniform_scale(store: InMemoryAssetStore) -> None:
    gen = FakeImageGenClient()
    images = _images_for([("/sky.png", (30, 60, 120, 255))])
    service, _ = _services(store, gen, images=images)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="bg",
            canvas_id="c1",
            definition="sky",
            history=("/sky.png",),
        ),
        org_id=ORG,
    )
    from maistro_canvas.layers import Transform

    await store.upsert_instance(
        AssetInstance(
            instance_id="stretched",
            canvas_id="c1",
            definition="sky",
            history=("/sky.png",),
            transform=Transform(sx=1.5, sy=2.0),
        ),
        org_id=ORG,
    )
    with pytest.raises(ValueError, match="non-uniform scale"):
        await service.composite("c1")


@pytest.mark.asyncio
async def test_export_persists_and_returns_the_flat_composite_only(
    store: InMemoryAssetStore,
) -> None:
    gen = FakeImageGenClient()
    images = _images_for([("/sky.png", (30, 60, 120, 255))])
    service, canvas_store = _services(store, gen, images=images)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="bg",
            canvas_id="c1",
            definition="sky",
            history=("/sky.png",),
            # Generation-intent conditioning: must not reach the export.
            ip_adapter_refs=("/likeness.png",),
            lora_stack=(LoraRef(name="storybook-xl", weight=0.8),),
        ),
        org_id=ORG,
    )
    exported = await service.export_snapshot("c1")
    [saved] = canvas_store.saved
    assert saved is exported
    # The durable export record is the flat composite: ids and z only, no
    # per-layer conditioning or image references beyond the snapshot.
    for entry in exported.layer_snapshot:
        assert set(entry) <= {"id", "z_index", "visible"}
    decoded = Image.open(io.BytesIO(exported.image_bytes))
    assert decoded.size == (64, 64)


# ── Construction guard ──────────────────────────────────────────────


def test_service_requires_org_scope() -> None:
    with pytest.raises(ValueError, match="org scope"):
        AssetStorePageService(
            InMemoryAssetStore(),
            FakeCanvasStore(_canvas()),
            FakeImageGenClient(),
            PilCompositorService(DictImageStore({})),
            org_id="",
        )


@pytest.mark.asyncio
async def test_refine_inline_rigged_character_enforces_face_protection(
    store: InMemoryAssetStore,
) -> None:
    """Inline (unregistered) rigged definitions get the same face-protection
    guard as registry-backed ones before any egress."""
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    bind = CharacterPose(bones={"hip": (0.5, 0.5), "head": (0.5, 0.2)})
    unmasked_rig = CharacterRig(
        rig_id="rig-inline",
        asset_id="inline-hero",
        geometry=bind,
        head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3, face_mask=None),
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero-inline",
            canvas_id="c1",
            definition=AssetDefinition(
                asset_id="inline-hero",
                kind=LayerKind.CHARACTER,
                base_prompt="an inline hero",
                rig=unmasked_rig,
            ),
            history=("/hero-v1.png",),
        ),
        org_id=ORG,
    )
    with pytest.raises(IdentityProtectionError):
        await service.refine_layer("hero-inline", prompt="brighter lighting", region="full")
    assert gen.refine_calls == []

    masked_rig = CharacterRig(
        rig_id="rig-inline",
        asset_id="inline-hero",
        geometry=bind,
        head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3, face_mask="/masks/inline.png"),
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero-inline",
            canvas_id="c1",
            definition=AssetDefinition(
                asset_id="inline-hero",
                kind=LayerKind.CHARACTER,
                base_prompt="an inline hero",
                rig=masked_rig,
            ),
            history=("/hero-v1.png",),
        ),
        org_id=ORG,
    )
    refined = await service.refine_layer("hero-inline", prompt="brighter lighting", region="face")
    assert refined.url == "/refined-1.png"
    assert len(gen.refine_calls) == 1


@pytest.mark.asyncio
async def test_regenerate_layer_validates_rig_binding_before_egress(
    store: InMemoryAssetStore,
) -> None:
    """A layer carrying a RigBinding resolves/validates its pose against the
    rig before hitting the governed image client — for both registered and
    inline definitions."""
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    bind = CharacterPose(bones={"hip": (0.5, 0.5), "hand_l": (0.3, 0.6)})
    rig = CharacterRig(
        rig_id="rig-hero",
        asset_id="hero",
        geometry=bind,
        pose_library={"wave": CharacterPose(bones={"hip": (0.5, 0.5), "hand_l": (0.2, 0.3)})},
    )
    await store.register_definition(
        AssetDefinition(asset_id="hero", kind=LayerKind.CHARACTER, base_prompt="hero", rig=rig),
        org_id=ORG,
    )
    # Invalid pose on a registered definition fails before egress.
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero-bad",
            canvas_id="c1",
            definition="hero",
            rig_binding=RigBinding(rig_id="rig-hero", pose="jump"),
        ),
        org_id=ORG,
    )
    with pytest.raises(UnknownPoseError):
        await service.regenerate_layer("hero-bad", world_style=_world_style())
    assert gen.generate_calls == []

    # Valid pose on a registered definition proceeds to egress.
    await store.upsert_instance(
        AssetInstance(
            instance_id="hero-good",
            canvas_id="c1",
            definition="hero",
            rig_binding=RigBinding(rig_id="rig-hero", pose="wave"),
        ),
        org_id=ORG,
    )
    result = await service.regenerate_layer("hero-good", world_style=_world_style())
    assert result.image == "/gen-1.png"
    assert len(gen.generate_calls) == 1
    # The resolved library pose is forwarded to the governed client —
    # changing the binding's pose must change the generation request.
    [call] = gen.generate_calls
    assert call["pose"] == rig.pose_library["wave"]

    # Inline definition with no rig refuses a RigBinding before egress.
    await store.upsert_instance(
        AssetInstance(
            instance_id="inline-unrigged",
            canvas_id="c1",
            definition=AssetDefinition(
                asset_id="inline-x", kind=LayerKind.CHARACTER, base_prompt="x"
            ),
            rig_binding=RigBinding(rig_id="rig-hero", pose="wave"),
        ),
        org_id=ORG,
    )
    with pytest.raises(UnknownPoseError):
        await service.regenerate_layer("inline-unrigged", world_style=_world_style())
    assert len(gen.generate_calls) == 1

    # Inline rigged definition validates against its inline rig.
    await store.upsert_instance(
        AssetInstance(
            instance_id="inline-rigged",
            canvas_id="c1",
            definition=AssetDefinition(
                asset_id="hero", kind=LayerKind.CHARACTER, base_prompt="hero", rig=rig
            ),
            rig_binding=RigBinding(rig_id="rig-hero", pose="wave"),
        ),
        org_id=ORG,
    )
    inline_res = await service.regenerate_layer("inline-rigged", world_style=_world_style())
    assert inline_res.image == "/gen-2.png"
    assert len(gen.generate_calls) == 2
    assert gen.generate_calls[1]["pose"] == rig.pose_library["wave"]


@pytest.mark.asyncio
async def test_regenerate_layer_without_binding_sends_no_pose(
    store: InMemoryAssetStore,
) -> None:
    """An unrigged layer carries no pose conditioning: the generated call
    must pass ``pose=None`` rather than a stale or fabricated CharacterPose."""
    gen = FakeImageGenClient()
    service, _ = _services(store, gen)
    await store.register_definition(
        AssetDefinition(asset_id="sky", kind=LayerKind.BACKGROUND, base_prompt="sky"),
        org_id=ORG,
    )
    await store.upsert_instance(
        AssetInstance(
            instance_id="bg",
            canvas_id="c1",
            definition="sky",
            history=("/sky.png",),
        ),
        org_id=ORG,
    )
    result = await service.regenerate_layer("bg", world_style=_world_style())
    assert result.image == "/gen-1.png"
    [call] = gen.generate_calls
    assert call["pose"] is None
