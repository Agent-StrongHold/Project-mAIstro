"""CharacterRig protocol and service tests (#2865, ADR-121326).

The rig rides the canonical asset definition — these tests pin that no
second store is involved (the definition row carries the rig), that pose
resolution is library-validated, and that the identity guard refuses
head-touching edits exactly when no face mask protects them.
"""

from __future__ import annotations

import pytest

from maistro_canvas.canvas.asset_store import (
    InMemoryAssetStore,
    _deser_definition,
    _ser_definition,
)
from maistro_canvas.layers import (
    AssetDefinition,
    CharacterPose,
    CharacterRig,
    HeadRegion,
    LayerKind,
    RigBinding,
)
from maistro_canvas.rig import AssetRigService
from maistro_canvas.types import (
    AssetDefinitionNotFoundError,
    IdentityProtectionError,
    UnknownPoseError,
)

ORG = "org-rig"

pytestmark = [pytest.mark.contract("behavioral")]


def _bind_pose() -> CharacterPose:
    return CharacterPose(
        bones={"hip": (0.5, 0.5), "head": (0.5, 0.2), "hand_l": (0.3, 0.6)},
        facial_keypoints={"eye_l": (0.45, 0.18), "eye_r": (0.55, 0.18)},
    )


def _rig(**overrides: object) -> CharacterRig:
    base: dict = {
        "rig_id": "rig-hero",
        "asset_id": "hero",
        "geometry": _bind_pose(),
        "pose_library": {
            "wave": CharacterPose(
                bones={"hip": (0.5, 0.5), "head": (0.5, 0.2), "hand_l": (0.2, 0.3)},
            )
        },
    }
    base.update(overrides)
    return CharacterRig(**base)


@pytest.fixture
def store() -> InMemoryAssetStore:
    return InMemoryAssetStore()


@pytest.fixture
def service(store: InMemoryAssetStore) -> AssetRigService:
    return AssetRigService(store, org_id=ORG)


async def _register_character(store: InMemoryAssetStore) -> None:
    await store.register_definition(
        AssetDefinition(asset_id="hero", kind=LayerKind.CHARACTER, base_prompt="a hero"),
        org_id=ORG,
    )


# ── Rig persistence rides the definition ────────────────────────────


@pytest.mark.asyncio
async def test_define_and_get_rig_round_trip(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    saved = await service.define_rig(_rig(head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3)))
    assert saved.rig_id == "rig-hero"
    loaded = await service.get_rig("hero")
    assert loaded is not None
    assert loaded.rig_id == "rig-hero"
    assert loaded.pose_library["wave"].bones["hand_l"] == (0.2, 0.3)
    assert loaded.head_region is not None
    assert loaded.head_region.face_mask is None


@pytest.mark.asyncio
async def test_define_rig_on_unknown_asset_raises(service: AssetRigService) -> None:
    with pytest.raises(AssetDefinitionNotFoundError):
        await service.define_rig(_rig())


@pytest.mark.asyncio
async def test_rig_survives_definition_serdes(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(
        _rig(head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3, face_mask="/masks/hero.png"))
    )
    defn = await store.get_definition("hero", org_id=ORG)
    assert defn is not None and defn.rig is not None
    # Single source of truth: the store's SerDes owns the wire shape, so
    # the rig must survive its round trip unchanged.
    restored = _deser_definition(_ser_definition(defn))
    assert restored.rig is not None
    assert restored.rig.head_region is not None
    assert restored.rig.head_region.face_mask == "/masks/hero.png"
    assert restored.rig.pose_library["wave"].bones == {
        "hip": (0.5, 0.5),
        "head": (0.5, 0.2),
        "hand_l": (0.2, 0.3),
    }


@pytest.mark.asyncio
async def test_rig_changes_definition_identity(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    """Re-registering the same asset with a different rig is a diverging
    definition, not a silent overwrite."""
    await _register_character(store)
    await service.define_rig(_rig())
    with pytest.raises(ValueError, match="different canonical fields"):
        await store.register_definition(
            AssetDefinition(
                asset_id="hero",
                kind=LayerKind.CHARACTER,
                base_prompt="a hero",
                rig=_rig(rig_id="rig-hero-v2"),
            ),
            org_id=ORG,
        )


# ── Pose resolution ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_resolve_pose_from_library(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(_rig())
    pose = await service.resolve_pose("hero", RigBinding(rig_id="rig-hero", pose="wave"))
    assert pose.bones["hand_l"] == (0.2, 0.3)


@pytest.mark.asyncio
async def test_resolve_pose_defaults_to_bind_geometry(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(_rig())
    pose = await service.resolve_pose("hero", RigBinding(rig_id="rig-hero"))
    assert pose.bones == _bind_pose().bones


@pytest.mark.asyncio
async def test_resolve_pose_applies_bone_overrides(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(_rig())
    pose = await service.resolve_pose(
        "hero",
        RigBinding(rig_id="rig-hero", pose="wave", bone_overrides={"hand_l": (0.1, 0.9)}),
    )
    assert pose.bones["hand_l"] == (0.1, 0.9)
    assert pose.bones["hip"] == (0.5, 0.5)  # untouched


@pytest.mark.asyncio
async def test_resolve_pose_unknown_name_raises(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(_rig())
    with pytest.raises(UnknownPoseError, match="jump"):
        await service.resolve_pose("hero", RigBinding(rig_id="rig-hero", pose="jump"))


@pytest.mark.asyncio
async def test_resolve_pose_unknown_bone_raises(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(_rig())
    with pytest.raises(ValueError, match="tail"):
        await service.resolve_pose(
            "hero", RigBinding(rig_id="rig-hero", bone_overrides={"tail": (0.1, 0.1)})
        )


@pytest.mark.asyncio
async def test_resolve_pose_rig_mismatch_raises(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(_rig())
    with pytest.raises(UnknownPoseError, match="rigged as"):
        await service.resolve_pose("hero", RigBinding(rig_id="rig-other", pose="wave"))


# ── Identity protection ─────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("region", ["full", "face", "head"])
async def test_face_protection_refuses_without_mask(
    store: InMemoryAssetStore, service: AssetRigService, region: str
) -> None:
    await _register_character(store)
    await service.define_rig(_rig(head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3)))
    with pytest.raises(IdentityProtectionError, match="face_mask"):
        await service.assert_face_protection("hero", region)


@pytest.mark.asyncio
async def test_face_protection_refuses_head_region_without_rect(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    """A rig that names no head region cannot prove protection: head-touching
    edits are refused outright."""
    await _register_character(store)
    await service.define_rig(_rig())
    with pytest.raises(IdentityProtectionError):
        await service.assert_face_protection("hero", "face")


@pytest.mark.asyncio
@pytest.mark.parametrize("region", ["background", "clothing"])
async def test_face_protection_allows_non_head_regions(
    store: InMemoryAssetStore, service: AssetRigService, region: str
) -> None:
    await _register_character(store)
    await service.define_rig(_rig(head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3)))
    await service.assert_face_protection("hero", region)


@pytest.mark.asyncio
async def test_face_protection_passes_with_mask(
    store: InMemoryAssetStore, service: AssetRigService
) -> None:
    await _register_character(store)
    await service.define_rig(
        _rig(head_region=HeadRegion(x=0.3, y=0.1, w=0.4, h=0.3, face_mask="/masks/hero.png"))
    )
    await service.assert_face_protection("hero", "face")


@pytest.mark.asyncio
async def test_face_protection_skips_unrigged_assets(
    service: AssetRigService,
) -> None:
    """An unrigged character has no declared identity area; the guard has
    nothing to protect and passes (its sheet conditioning is the
    generation-side anchor)."""
    await service.assert_face_protection("nobody", "face")


# ── Construction guards ─────────────────────────────────────────────


def test_service_requires_org_scope(store: InMemoryAssetStore) -> None:
    with pytest.raises(ValueError, match="org scope"):
        AssetRigService(store, org_id="")


def test_rig_requires_bind_bones() -> None:
    with pytest.raises(ValueError, match="at least one bone"):
        CharacterRig(rig_id="r", asset_id="a", geometry=CharacterPose(bones={}))


def test_head_region_validates_bounds() -> None:
    with pytest.raises(ValueError, match=r"0\.\.1"):
        HeadRegion(x=1.5, y=0.1, w=0.2, h=0.2)
    with pytest.raises(ValueError, match="fit within"):
        HeadRegion(x=0.8, y=0.1, w=0.4, h=0.2)
