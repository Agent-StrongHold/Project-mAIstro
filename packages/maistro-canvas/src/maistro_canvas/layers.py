"""Canvas layer model — ADR-039.

Adds a typed scene-graph layer model on top of the existing
`maistro_canvas.types` primitives.

POC modifications (book-maker-poc branch):
  - ChildProfile: likeness_refs capped at 5 via __post_init__
    (SPEC invariant photo_count_capped_at_5)
  - AssetInstance.history mirrors the per-layer version history from SPEC
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from maistro_canvas.types import _MAX_REFERENCE_PHOTOS, LayerType

# ─────────────────────────────────────────────────────────────────────
# Enums
# ─────────────────────────────────────────────────────────────────────


class LayerKind(StrEnum):
    """Per ADR-039 §1. Pragmatic 7-kind split."""

    BACKGROUND = "background"
    STRUCTURE = "structure"
    VEHICLE = "vehicle"
    PROP = "prop"
    CHARACTER = "character"
    FX = "fx"
    TEXT = "text"


class Anchor(StrEnum):
    """Per ADR-039 §2. Small subset; everything else uses parent_id + socket."""

    GROUND_CONTACT = "ground_contact"
    HORIZON = "horizon"
    FLOATING = "floating"


_LAYER_TYPE_TO_KIND: dict[str, LayerKind] = {
    LayerType.BACKGROUND: LayerKind.BACKGROUND,
    LayerType.CHARACTER: LayerKind.CHARACTER,
    LayerType.OBJECT: LayerKind.PROP,
    LayerType.TEXT: LayerKind.TEXT,
}


def layer_type_to_kind(layer_type: str) -> LayerKind:
    """Map a legacy `LayerType` string to the new `LayerKind`."""
    try:
        return _LAYER_TYPE_TO_KIND[layer_type]
    except KeyError as exc:
        msg = f"Unknown LayerType: {layer_type!r}"
        raise ValueError(msg) from exc


# ─────────────────────────────────────────────────────────────────────
# Geometry value objects
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Slot:
    """Rectangular bounding hint, normalised 0..1."""

    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True)
class Socket:
    """Named attachment point on an AssetDefinition."""

    name: str
    x: float
    y: float
    role: str | None = None


@dataclass(frozen=True)
class OcclusionHint:
    """Typed in-front-of / behind constraints between sibling instances.

    References are `instance_id` strings on the same canvas. The
    compositor resolves these to a topological z-order at render time.
    Cycles raise `OcclusionCycleError`.
    """

    in_front_of: tuple[str, ...] = ()
    behind: tuple[str, ...] = ()


@dataclass(frozen=True)
class Transform:
    """2D transform on an `AssetInstance`. Local to the parent if any."""

    tx: float = 0.0
    ty: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rotation: float = 0.0


@dataclass(frozen=True)
class GroundPlane:
    """Horizon line. Lives on a `BackgroundComposition`."""

    horizon_y: float
    vanishing_x: float | None = None


@dataclass(frozen=True)
class BackgroundComposition:
    """Layered background carrying sky / mid / foreground sub-images
    plus a typed ground plane other layers can anchor against."""

    ground_plane: GroundPlane
    sky: str | None = None
    mid: str | None = None
    foreground: str | None = None


# ─────────────────────────────────────────────────────────────────────
# Pose geometry, discriminated by kind (ADR-039 §8)
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FoundationFootprint:
    """Where a STRUCTURE meets the ground. Polygon, normalised 0..1."""

    polygon: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class WheelAnchors:
    """Where a VEHICLE contacts the ground. Wheel/keel/landing points."""

    points: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class CharacterPose:
    """Named bone positions for a CHARACTER layer."""

    bones: dict[str, tuple[float, float]]
    facial_keypoints: dict[str, tuple[float, float]] | None = None


PoseGeometry = FoundationFootprint | WheelAnchors | CharacterPose

POSE_GEOMETRY_FOR_KIND: dict[LayerKind, type] = {
    LayerKind.STRUCTURE: FoundationFootprint,
    LayerKind.VEHICLE: WheelAnchors,
    LayerKind.CHARACTER: CharacterPose,
}


# ─────────────────────────────────────────────────────────────────────
# Personalisation (ADR-039 §5)
# ─────────────────────────────────────────────────────────────────────


PersonalizationKind = Literal[
    "child_name",
    "child_likeness",
    "companion",
    "pet",
    "gift",
    "place_name",
    "pronouns",
]


@dataclass(frozen=True)
class PersonalizationSlot:
    """Declarative personalisation intent."""

    kind: PersonalizationKind
    binding: str


@dataclass(frozen=True)
class ChildProfile:
    """The personalisation key for a book render.

    likeness_refs holds data URLs or file paths for reference photos.
    Capped at _MAX_REFERENCE_PHOTOS (5) per SPEC invariant
    photo_count_capped_at_5.

    `accommodations` follows the storybook-series shape: fidget,
    headphones, AAC tablet, comfort objects.
    """

    profile_id: str
    name: str
    pronouns: str | None = None
    likeness_refs: tuple[str, ...] = ()
    accommodations: tuple[str, ...] = ()
    age_range: str | None = None
    reading_level: str | None = None

    def __post_init__(self) -> None:
        if len(self.likeness_refs) > _MAX_REFERENCE_PHOTOS:
            object.__setattr__(
                self,
                "likeness_refs",
                self.likeness_refs[:_MAX_REFERENCE_PHOTOS],
            )


# ─────────────────────────────────────────────────────────────────────
# LoRA stack + character rig (#2865, ADR-121326)
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LoraRef:
    """One LoRA adapter in a layer's generation stack.

    Ordered by position in ``AssetInstance.lora_stack``; ``weight`` is the
    adapter strength passed to backends that support LoRA conditioning.
    Backends that do not support it ignore the stack (ADR-041 §9).
    """

    name: str
    weight: float = 1.0


@dataclass(frozen=True)
class HeadRegion:
    """Normalised (0..1) head rectangle on a character, with the identity
    face mask for identity protection (#2865).

    ``face_mask`` references the mask image that conditions an
    identity-preserving edit of the head area. A rig without one refuses
    head-touching refines: the protection exists only when the mask that
    preserves identity exists.
    """

    x: float
    y: float
    w: float
    h: float
    face_mask: str | None = None

    def __post_init__(self) -> None:
        for name, value in (("x", self.x), ("y", self.y)):
            if not 0.0 <= value <= 1.0:
                msg = f"HeadRegion.{name} must be within 0..1, got {value}"
                raise ValueError(msg)
        for name, value in (("w", self.w), ("h", self.h)):
            if not 0.0 < value <= 1.0:
                msg = f"HeadRegion.{name} must be within (0..1], got {value}"
                raise ValueError(msg)
        if self.x + self.w > 1.0 or self.y + self.h > 1.0:
            msg = "HeadRegion rectangle must fit within the 0..1 frame"
            raise ValueError(msg)


@dataclass(frozen=True)
class CharacterRig:
    """Character rig for a character asset (#2865).

    ``geometry`` is the bind pose (named bones + facial keypoints);
    ``pose_library`` maps a named pose to a full ``CharacterPose``;
    ``head_region`` carries the identity-protection rectangle and face
    mask. Lives on the character's ``AssetDefinition`` so it rides the
    canonical asset store — no parallel rig store.
    """

    rig_id: str
    asset_id: str
    geometry: CharacterPose
    pose_library: dict[str, CharacterPose] = field(default_factory=dict)
    head_region: HeadRegion | None = None

    def __post_init__(self) -> None:
        if not self.geometry.bones:
            msg = "CharacterRig.geometry must carry at least one bone"
            raise ValueError(msg)


@dataclass(frozen=True)
class RigBinding:
    """Per-instance skeleton binding (#2865): which rig drives the
    instance, which library pose it holds, and any per-bone overrides.
    """

    rig_id: str
    pose: str | None = None
    bone_overrides: dict[str, tuple[float, float]] = field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────
# Asset model — definition / instance split with inline support
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AssetSheet:
    """Generalised reference sheet for any named asset."""

    asset_id: str
    refs: tuple[str, ...]
    sheet_image: str
    revision: int = 1
    generation_params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorldStylePartial:
    """Sparse override; any field None inherits from the parent."""

    era: str | None = None
    realism: Literal["cel", "painterly", "watercolor", "photoreal", "line"] | None = None
    architectural_register: str | None = None
    vehicle_register: str | None = None
    palette_anchors: tuple[str, ...] | None = None
    fauna_realism: Literal["cute", "realistic"] | None = None
    perspective: Literal["flat", "one_point", "two_point", "isometric"] | None = None


@dataclass(frozen=True)
class AssetDefinition:
    """Per ADR-039 §3. Either registered (named, reusable) or inline."""

    asset_id: str
    kind: LayerKind
    base_prompt: str
    asset_sheet: AssetSheet | None = None
    sockets: tuple[Socket, ...] = ()
    skin_set: dict[str, tuple[str, ...]] | None = None
    default_world_style: WorldStylePartial | None = None
    pose_geometry: PoseGeometry | None = None
    #: Character rigs ride the definition (#2865); None for non-character
    #: assets and for characters not yet rigged.
    rig: CharacterRig | None = None


@dataclass
class AssetInstance:
    """Per ADR-039 §3. Placement of a definition on a canvas.

    `definition` is either a registry id (`str`) or an inline
    `AssetDefinition` object. Scene-graph parenting via `parent_id` +
    `parent_socket`. `history` mirrors the POC's per-layer version
    history (frontend SPEC).
    """

    instance_id: str
    canvas_id: str
    definition: AssetDefinition | str
    parent_id: str | None = None
    parent_socket: str | None = None
    transform: Transform = field(default_factory=Transform)
    slot: Slot | None = None
    anchor: Anchor | None = None
    occlusion: OcclusionHint = field(default_factory=OcclusionHint)
    personalization: PersonalizationSlot | None = None
    skin_binding: dict[str, str] | None = None
    prompt_nudge: str | None = None
    visible: bool = True
    locked: bool = False
    history: tuple[str, ...] = ()
    z_index: int = 0
    #: Per-layer conditioning (#2865): IP-adapter reference images and the
    #: ordered LoRA stack forwarded to the generation backend.
    ip_adapter_refs: tuple[str, ...] = ()
    lora_stack: tuple[LoraRef, ...] = ()
    #: Skeleton binding to the definition's rig (#2865).
    rig_binding: RigBinding | None = None


# ─────────────────────────────────────────────────────────────────────
# World style + render style + style volumes (ADR-039 §6)
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class WorldStyle:
    """Book-level world style. Bound once to the book, applied to every
    generation unless a `StyleVolume` overrides for a page range."""

    era: str
    realism: Literal["cel", "painterly", "watercolor", "photoreal", "line"]
    architectural_register: str
    vehicle_register: str
    palette_anchors: tuple[str, ...]
    fauna_realism: Literal["cute", "realistic"]
    #: ADR-039 world-style perspective vocabulary; default keeps existing
    #: construction sites and persisted rows valid.
    perspective: Literal["flat", "one_point", "two_point", "isometric"] = "flat"


@dataclass(frozen=True)
class RenderStyle:
    """Per-image overrides applied above WorldStyle."""

    style_token: str | None = None
    palette_override: tuple[str, ...] | None = None
    line_weight: float | None = None


@dataclass(frozen=True)
class StyleVolume:
    """Page-range world-style override. Models dream sequences, flashbacks.

    `page_range` is inclusive. `partial_world_style` and
    `partial_render_style` are sparse; setting `era="dream"` does not
    imply any other field.
    """

    page_range: tuple[int, int]
    partial_world_style: WorldStylePartial | None = None
    partial_render_style: RenderStyle | None = None


def merge_world_style(
    base: WorldStyle,
    *partials: WorldStylePartial | None,
) -> WorldStyle:
    """Compose `WorldStyle` with sparse partials, later wins.

    Per ADR-039 §6, the prompt-time composition is:
        WorldStyle ⊕ matching StyleVolume.partial ⊕ RenderStyle ⊕ layer
    This helper handles the WorldStyle ⊕ partials portion.
    """
    era = base.era
    realism = base.realism
    architectural_register = base.architectural_register
    vehicle_register = base.vehicle_register
    palette_anchors = base.palette_anchors
    fauna_realism = base.fauna_realism
    perspective = base.perspective

    for p in partials:
        if p is None:
            continue
        if p.era is not None:
            era = p.era
        if p.realism is not None:
            realism = p.realism
        if p.architectural_register is not None:
            architectural_register = p.architectural_register
        if p.vehicle_register is not None:
            vehicle_register = p.vehicle_register
        if p.palette_anchors is not None:
            palette_anchors = p.palette_anchors
        if p.fauna_realism is not None:
            fauna_realism = p.fauna_realism
        if p.perspective is not None:
            perspective = p.perspective

    return WorldStyle(
        era=era,
        realism=realism,
        architectural_register=architectural_register,
        vehicle_register=vehicle_register,
        palette_anchors=palette_anchors,
        fauna_realism=fauna_realism,
        perspective=perspective,
    )


__all__ = [
    "POSE_GEOMETRY_FOR_KIND",
    "Anchor",
    "AssetDefinition",
    "AssetInstance",
    "AssetSheet",
    "BackgroundComposition",
    "CharacterPose",
    "CharacterRig",
    "ChildProfile",
    "FoundationFootprint",
    "GroundPlane",
    "HeadRegion",
    "LayerKind",
    "LoraRef",
    "OcclusionHint",
    "PersonalizationKind",
    "PersonalizationSlot",
    "PoseGeometry",
    "RenderStyle",
    "RigBinding",
    "Slot",
    "Socket",
    "StyleVolume",
    "Transform",
    "WheelAnchors",
    "WorldStyle",
    "WorldStylePartial",
    "layer_type_to_kind",
    "merge_world_style",
]
