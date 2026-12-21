"""Character rig service — pose libraries and identity protection (#2865).

Implements :class:`maistro_canvas.protocols.CharacterRigService` over the
canonical asset store: the rig lives on the character's
``AssetDefinition`` (``rig`` field), so rigging introduces no second
store. Per ADR-121326:

- ``define_rig`` writes the rig onto the definition (idempotent per
  asset; one rig per asset — the asset's identity anchor).
- ``resolve_pose`` turns a per-instance ``RigBinding`` into a concrete
  ``CharacterPose``: the named pose must exist in the rig's library
  (``UnknownPoseError``) and every bone override must name a bind bone
  (``ValueError``).
- ``assert_face_protection`` is the identity guard. A refine whose
  region can alter a character's head — the whole frame (``full``) or a
  named head/face region — is refused with
  :class:`maistro_canvas.types.IdentityProtectionError` unless the rig's
  ``head_region`` carries a ``face_mask``: the protection exists only
  when the mask that preserves identity exists. A rig without a head
  region refuses head-touching edits outright.

Generation-side identity protection is the AssetSheet conditioning
(generated once, reused for every render of the asset); the face mask
guards the edit/refine path, which is the one that could repaint the
identity area.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from maistro_canvas.layers import CharacterPose, CharacterRig, RigBinding
from maistro_canvas.types import IdentityProtectionError, UnknownPoseError

if TYPE_CHECKING:
    from maistro_canvas.layers import AssetDefinition

#: Refine regions that can alter the head area of a framed character.
#: ``full`` repaints the whole frame, which includes the head; ``face``
#: and ``head`` name it directly. Any other named region is assumed to
#: leave the head untouched.
HEAD_TOUCHING_REGIONS = frozenset({"full", "face", "head"})


class _RigStore(Protocol):
    """Structural protocol over the asset store the rig service needs.

    Both ``InMemoryAssetStore`` and ``PostgresAssetStore`` satisfy it.
    Every method takes the caller's ``org_id`` (#857).
    """

    async def get_definition(self, asset_id: str, *, org_id: str) -> AssetDefinition | None: ...
    async def update_definition(self, defn: AssetDefinition, *, org_id: str) -> AssetDefinition: ...


class AssetRigService:
    """``CharacterRigService`` over the canonical asset store.

    Constructed with the org scope every action runs under (#857), the
    same binding rule as ``AssetExecutor``: scope is bound at
    construction, never derived from asset ids.
    """

    def __init__(self, store: _RigStore, *, org_id: str) -> None:
        if not org_id:
            msg = "AssetRigService requires the org scope its actions run under"
            raise ValueError(msg)
        self._store = store
        self._org_id = org_id

    async def define_rig(self, rig: CharacterRig) -> CharacterRig:
        """Attach (or replace) the rig on the rig's own asset definition.

        The rig's ``asset_id`` names the definition it belongs to; rigging
        an unregistered asset is refused rather than silently creating a
        floating rig.
        """
        defn = await self._store.get_definition(rig.asset_id, org_id=self._org_id)
        if defn is None:
            from maistro_canvas.types import AssetDefinitionNotFoundError

            raise AssetDefinitionNotFoundError(rig.asset_id)
        rigged = _replace_definition(defn, rig=rig)
        await self._store.update_definition(rigged, org_id=self._org_id)
        return rig

    async def get_rig(self, asset_id: str) -> CharacterRig | None:
        defn = await self._store.get_definition(asset_id, org_id=self._org_id)
        return defn.rig if defn is not None else None

    async def resolve_pose(self, asset_id: str, binding: RigBinding) -> CharacterPose:
        """Concrete pose for a skeleton binding.

        The binding must name this asset's rig (cross-rig binding is a
        caller bug, not a pose lookup), the pose must exist in the rig's
        library, and bone overrides must name bind-pose bones.
        """
        rig = await self.get_rig(asset_id)
        if rig is None:
            msg = f"Asset {asset_id!r} has no rig to resolve a pose against"
            raise UnknownPoseError(msg)
        return self.resolve_pose_for_rig(rig, asset_id, binding)

    @staticmethod
    def resolve_pose_for_rig(
        rig: CharacterRig, asset_id: str, binding: RigBinding
    ) -> CharacterPose:
        """Resolve a skeleton binding against an already-loaded rig.

        Same rules as :meth:`resolve_pose`, for inline (unregistered)
        definitions that carry their rig directly.
        """
        if binding.rig_id != rig.rig_id:
            msg = (
                f"RigBinding names rig {binding.rig_id!r} but asset"
                f" {asset_id!r} is rigged as {rig.rig_id!r}"
            )
            raise UnknownPoseError(msg)
        if binding.pose is None:
            selected = rig.geometry
        elif binding.pose in rig.pose_library:
            selected = rig.pose_library[binding.pose]
        else:
            msg = (
                f"Pose {binding.pose!r} is not in rig {rig.rig_id!r}'s library;"
                f" available: {sorted(rig.pose_library)}"
            )
            raise UnknownPoseError(msg)
        if not binding.bone_overrides:
            return selected
        unknown = set(binding.bone_overrides) - set(selected.bones)
        if unknown:
            msg = f"Bone overrides name bones absent from the pose: {sorted(unknown)}"
            raise ValueError(msg)
        return CharacterPose(
            bones={**selected.bones, **binding.bone_overrides},
            facial_keypoints=selected.facial_keypoints,
        )

    async def assert_face_protection(self, asset_id: str, region: str) -> None:
        """Refuse head-touching edits unless the rig carries a face mask.

        Called before any refine of a rigged character. ``region`` is the
        refine region string. Passes silently when the edit cannot touch
        the head or when identity is protected by a face mask; raises
        :class:`IdentityProtectionError` otherwise, before any egress.
        """
        rig = await self.get_rig(asset_id)
        if rig is None:
            # An unrigged character has no declared identity area; the
            # generation-side protection is its AssetSheet conditioning.
            return
        self.assert_face_protection_for_rig(rig, asset_id, region)

    @staticmethod
    def assert_face_protection_for_rig(rig: CharacterRig, asset_id: str, region: str) -> None:
        """Face-protection guard against an already-resolved rig.

        Same rules as :meth:`assert_face_protection`, but takes the rig
        directly so inline (unregistered) definitions get the same
        protection as registry-backed ones.
        """
        if region not in HEAD_TOUCHING_REGIONS:
            return
        mask = rig.head_region.face_mask if rig.head_region is not None else None
        if not mask:
            msg = (
                f"Refine region {region!r} can alter the head of asset"
                f" {asset_id!r}; identity protection requires the rig's"
                " head_region.face_mask, which is not set"
            )
            raise IdentityProtectionError(msg)


def _replace_definition(defn: AssetDefinition, **changes: Any) -> AssetDefinition:
    import dataclasses

    return dataclasses.replace(defn, **changes)


__all__ = ["HEAD_TOUCHING_REGIONS", "AssetRigService"]
