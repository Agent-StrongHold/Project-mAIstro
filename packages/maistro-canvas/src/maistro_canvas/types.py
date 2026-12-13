"""Canvas Studio types: enums, dataclasses, and domain errors.

All runtime data flows through these types. The persistence layer
serialises/deserialises to/from storage; the API layer serialises
to/from JSON. Neither layer is imported here.

POC additions (book-maker-poc branch):
  - BookLayer: per-page layer with version history[], retry() + upgrade()
    methods enforcing version_history_never_loses_images invariant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

# maistro-core ships no py.typed marker yet, so its modules are untyped here.
from maistro.types.errors import AgentError

# ─────────────────────────────────────────────────────────────────────
# Enums
# ─────────────────────────────────────────────────────────────────────


class LayerType(StrEnum):
    BACKGROUND = "background"
    CHARACTER = "character"
    OBJECT = "object"
    TEXT = "text"


class BlendMode(StrEnum):
    NORMAL = "normal"
    MULTIPLY = "multiply"
    SCREEN = "screen"
    OVERLAY = "overlay"
    DARKEN = "darken"
    LIGHTEN = "lighten"


class JobAction(StrEnum):
    GENERATE = "generate"
    REFINE = "refine"
    REFERENCE = "reference"
    COMPOSITE = "composite"
    TEXT = "text"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CanvasTier(StrEnum):
    DRAFT = "draft"
    PROOF = "proof"


_IMAGE_GEN_ACTIONS = frozenset({JobAction.GENERATE, JobAction.REFINE, JobAction.REFERENCE})

# ─────────────────────────────────────────────────────────────────────
# POC addition: per-page layer with version history
# ─────────────────────────────────────────────────────────────────────


@dataclass
class BookLayer:
    """Per-page layer with version history.

    Enforces the SPEC invariant version_history_never_loses_images:
    old image_url is always pushed to history[] before replacement.
    """

    name: str
    layer_type: str  # 'background' | 'character' | 'prop' | 'text'
    image_url: str | None = None
    prompt: str | None = None
    z_index: int = 0
    visible: bool = True
    quality: str = "draft"  # 'draft' | 'final'
    history: list[str] = field(default_factory=list)
    slot: dict[str, Any] | str | None = None
    pose: dict[str, Any] | None = None
    face_mask: str | None = None
    head_region: dict[str, Any] | None = None

    def retry(self, new_url: str) -> BookLayer:
        """Return new layer with new_url active and old image pushed to history."""
        history = list(self.history)
        if self.image_url:
            history.append(self.image_url)
        return BookLayer(
            name=self.name,
            layer_type=self.layer_type,
            image_url=new_url,
            prompt=self.prompt,
            z_index=self.z_index,
            visible=self.visible,
            quality=self.quality,
            history=history,
            slot=self.slot,
            pose=self.pose,
            face_mask=self.face_mask,
            head_region=self.head_region,
        )

    def upgrade(self, new_url: str) -> BookLayer:
        """Return new layer upgraded to final quality; history preserved."""
        upgraded = self.retry(new_url)
        upgraded.quality = "final"
        return upgraded


# ─────────────────────────────────────────────────────────────────────
# Value objects
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TextConfig:
    content: str
    font: str = "sans-serif"
    size: int = 48
    color: str = "#FFFFFF"
    weight: str = "normal"
    alignment: str = "center"
    shadow_color: str | None = None
    shadow_offset: tuple[int, int] = (2, 2)


@dataclass(frozen=True)
class ModelInfo:
    id: str
    display_name: str
    provider: str
    supports_generate: bool = True
    supports_refine: bool = False
    tier_class: str = "draft"
    cost_per_image_usd: float = 0.0
    is_free: bool = True


# ─────────────────────────────────────────────────────────────────────
# Mutable records
# ─────────────────────────────────────────────────────────────────────


@dataclass
class CanvasRecord:
    id: str
    name: str
    width: int
    height: int
    background_color: str = "#FFFFFF"
    org_id: str = ""
    layer_count: int = 0
    archived_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def is_archived(self) -> bool:
        return self.archived_at is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "background_color": self.background_color,
            "org_id": self.org_id,
            "layer_count": self.layer_count,
            "archived_at": self.archived_at.isoformat() if self.archived_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class LayerRecord:
    id: str
    canvas_id: str
    name: str
    layer_type: str = LayerType.BACKGROUND
    z_index: int = 0
    x: float = 0.0
    y: float = 0.0
    scale: float = 1.0
    rotation: float = 0.0
    opacity: float = 1.0
    blend_mode: str = BlendMode.NORMAL
    visible: bool = True
    locked: bool = False
    image_path: str | None = None
    prompt: str | None = None
    negative_prompt: str | None = None
    model_id: str | None = None
    tier: str = CanvasTier.DRAFT
    generation_seed: int | None = None
    text_config: TextConfig | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        tc: dict[str, Any] | None = None
        if self.text_config is not None:
            tc = {
                "content": self.text_config.content,
                "font": self.text_config.font,
                "size": self.text_config.size,
                "color": self.text_config.color,
                "weight": self.text_config.weight,
                "alignment": self.text_config.alignment,
                "shadow_color": self.text_config.shadow_color,
                "shadow_offset": list(self.text_config.shadow_offset),
            }
        return {
            "id": self.id,
            "canvas_id": self.canvas_id,
            "name": self.name,
            "layer_type": self.layer_type,
            "z_index": self.z_index,
            "x": self.x,
            "y": self.y,
            "scale": self.scale,
            "rotation": self.rotation,
            "opacity": self.opacity,
            "blend_mode": self.blend_mode,
            "visible": self.visible,
            "locked": self.locked,
            "image_path": self.image_path,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "model_id": self.model_id,
            "tier": self.tier,
            "generation_seed": self.generation_seed,
            "text_config": tc,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class GenerationJobRecord:
    id: str
    layer_id: str
    canvas_id: str
    action: str = JobAction.GENERATE
    status: str = JobStatus.PENDING
    model_id: str = ""
    prompt: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    result_paths: list[str] = field(default_factory=list)
    selected_index: int | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # SPEC-203: lease/retry fields
    attempts: int = 0
    max_attempts: int = 3
    leased_by: str | None = None
    lease_expires_at: datetime | None = None
    # Issue #398: earliest instant the runner may re-claim this receipt after a
    # requeue. Set by the requeueing writer (runner failure path or the lease
    # reaper) from the shared retry policy, cleared by the claim that finally
    # takes the attempt; NULL on a never-failed job. Durable so a requeued job
    # whose worker dies cannot lose its backoff and hammer the provider.
    next_retry_at: datetime | None = None
    # The soft org scope this job belongs to (#857). The route stamps it from
    # the authenticated principal when the job is admitted; the background
    # runner reads it back off the claimed record so execution resolves the
    # same scope the request did, rather than a global one. Empty on legacy
    # records claimed before scope was threaded; those rows still cannot be
    # read through any route, which now predicate on the canvas's org.
    org_id: str = ""

    def is_terminal(self) -> bool:
        return self.status in (JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED)

    def is_active(self) -> bool:
        return self.status in (JobStatus.PENDING, JobStatus.RUNNING)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "layer_id": self.layer_id,
            "canvas_id": self.canvas_id,
            "action": self.action,
            "status": self.status,
            "model_id": self.model_id,
            "prompt": self.prompt,
            "params": self.params,
            "result_paths": self.result_paths,
            "selected_index": self.selected_index,
            "error_message": self.error_message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "created_at": self.created_at.isoformat(),
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "leased_by": self.leased_by,
            "lease_expires_at": (
                self.lease_expires_at.isoformat() if self.lease_expires_at else None
            ),
            "next_retry_at": self.next_retry_at.isoformat() if self.next_retry_at else None,
            "org_id": self.org_id,
        }


@dataclass(frozen=True)
class JobQueueStats:
    """Point-in-time health counts for one org's generation-job queue (#398).

    The three states the issue names, plus the two ordinary ones they are
    measured against:

    - ``stuck`` — ``running`` whose lease has already expired: a worker died
      (or stalled past ``max_execution_seconds``) mid-attempt and no reaper
      sweep has run since. Sustained non-zero ``stuck`` means the reaper is
      not keeping up or workers keep dying.
    - ``retrying`` — ``pending`` with at least one charged attempt: failures
      currently waiting out their backoff, not fresh work. Growth here means
      the provider (or the prompt) is failing systematically.
    - ``exhausted`` — out of attempt budget but not yet terminal: the reaper
      has surfaced them and canonical reconciliation still owes them a
      terminal write. A non-zero value that never drains means
      ``fail_job_execution`` is failing for those receipts.
    """

    org_id: str
    pending: int
    running: int
    stuck: int
    retrying: int
    exhausted: int

    def to_dict(self) -> dict[str, int | str]:
        return {
            "org_id": self.org_id,
            "pending": self.pending,
            "running": self.running,
            "stuck": self.stuck,
            "retrying": self.retrying,
            "exhausted": self.exhausted,
        }


@dataclass
class CompositeResult:
    canvas_id: str
    image_bytes: bytes
    width: int
    height: int
    layer_snapshot: list[dict[str, Any]] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


# ─────────────────────────────────────────────────────────────────────
# Domain errors
# ─────────────────────────────────────────────────────────────────────


class CanvasError(AgentError):
    code = "CANVAS_ERROR"


class CanvasNotFoundError(CanvasError):
    code = "CANVAS_NOT_FOUND"


class CanvasArchivedError(CanvasError):
    code = "CANVAS_ARCHIVED"


class CanvasHasLayersError(CanvasError):
    code = "CANVAS_HAS_LAYERS"


class LayerNotFoundError(CanvasError):
    code = "LAYER_NOT_FOUND"


class LayerLimitExceededError(CanvasError):
    code = "LAYER_LIMIT_EXCEEDED"


class LayerLockedError(CanvasError):
    code = "LAYER_LOCKED"


class DuplicateZIndexError(CanvasError):
    code = "DUPLICATE_Z_INDEX"


class IncompleteReorderError(CanvasError):
    code = "INCOMPLETE_REORDER"


class JobNotFoundError(CanvasError):
    code = "JOB_NOT_FOUND"


class JobInProgressError(CanvasError):
    code = "JOB_IN_PROGRESS"


class JobNotDoneError(CanvasError):
    code = "JOB_NOT_DONE"


class JobAlreadyTerminalError(CanvasError):
    code = "JOB_ALREADY_TERMINAL"


class JobLeaseLostError(CanvasError):
    """A fenced job write lost the race to a newer writer.

    Raised by ``CanvasStore.update_job`` when a given ``expected_leased_by`` /
    ``expected_attempts`` / ``expected_status`` no longer matches the row: the
    lease expired and the job was reclaimed (possibly under the same worker
    id, as a new claim generation), or a concurrent terminal write such as a
    user cancellation landed first. The caller's result is stale and must be
    discarded rather than persisted over the newer state.
    """

    code = "JOB_LEASE_LOST"


class TextLayerNoGenError(CanvasError):
    code = "TEXT_LAYER_NO_GEN"


class UnknownModelError(CanvasError):
    code = "UNKNOWN_MODEL"


class PromptBlockedError(CanvasError):
    code = "PROMPT_BLOCKED"


class RefineNoSourceError(CanvasError):
    code = "REFINE_NO_SOURCE"


class VariantIndexOutOfRangeError(CanvasError):
    code = "VARIANT_INDEX_OUT_OF_RANGE"


class UnsupportedFormatError(CanvasError):
    code = "UNSUPPORTED_FORMAT"


# ─────────────────────────────────────────────────────────────────────
# Layer-model domain errors (ADR-039 §9)
# ─────────────────────────────────────────────────────────────────────


class UnknownLayerKindError(CanvasError):
    code = "UNKNOWN_LAYER_KIND"


class MissingAnchorError(CanvasError):
    code = "MISSING_ANCHOR"


class MissingSocketError(CanvasError):
    code = "MISSING_SOCKET"


class OcclusionCycleError(CanvasError):
    code = "OCCLUSION_CYCLE"


class AssetSheetNotFoundError(CanvasError):
    code = "ASSET_SHEET_NOT_FOUND"


class AssetDefinitionNotFoundError(CanvasError):
    code = "ASSET_DEFINITION_NOT_FOUND"


class WorldStyleConflictError(CanvasError):
    code = "WORLD_STYLE_CONFLICT"


class SkinBindingError(CanvasError):
    code = "SKIN_BINDING_ERROR"


class PoseGeometryMismatchError(CanvasError):
    code = "POSE_GEOMETRY_MISMATCH"


class UnknownPoseError(CanvasError):
    """A named pose is not in the rig's pose library (#2865)."""

    code = "UNKNOWN_POSE"


class IdentityProtectionError(CanvasError):
    """An edit that would alter a character's identity area was refused
    because the rig carries no face mask to preserve identity (#2865)."""

    code = "IDENTITY_PROTECTION"


class LayerImageMissingError(CanvasError):
    """A layer has no current image to composite or refine (#2865)."""

    code = "LAYER_IMAGE_MISSING"


# ── Image resource limits (#393) ─────────────────────────────────────


class LayerScaleLimitError(CanvasError):
    """A layer scale was rejected before any pixel allocation.

    Covers non-numeric (string-encoded) values, NaN, ±infinity, zero and
    negative scales, and scales above the server-configured maximum.
    """

    code = "LAYER_SCALE_OUT_OF_RANGE"


class LayerPixelBudgetError(CanvasError):
    """A computed resize target exceeded a server-configured pixel cap.

    Covers per-side dimension overflow, per-image pixel overflow, and the
    cumulative per-request multi-layer budget.
    """

    code = "LAYER_PIXEL_BUDGET_EXCEEDED"


class CompositeTimeoutError(CanvasError):
    """A decode/resize worker step ran past the server-configured timeout."""

    code = "COMPOSITE_TIMEOUT"


# ─────────────────────────────────────────────────────────────────────
# Validation helpers
# ─────────────────────────────────────────────────────────────────────

_MAX_LAYERS = 50
_MIN_DIM = 64
_MAX_DIM = 8192
_VALID_EXPORT_FORMATS = frozenset({"png", "webp", "jpg", "jpeg"})
_MAX_REFERENCE_PHOTOS = 5
# First-pass reasonable default cap on images requested per generation call
# (no existing "max images per request" constant elsewhere to reuse).
_MAX_GENERATE_COUNT = 20


def validate_canvas_dimensions(width: int, height: int) -> None:
    for dim_name, dim_value in (("width", width), ("height", height)):
        if not (_MIN_DIM <= dim_value <= _MAX_DIM):
            msg = f"{dim_name} must be between {_MIN_DIM} and {_MAX_DIM}, got {dim_value}"
            raise ValueError(msg)
        if dim_value % 8 != 0:
            msg = f"{dim_name} must be divisible by 8, got {dim_value}"
            raise ValueError(msg)


def normalise_rotation(degrees: float) -> float:
    return degrees % 360.0
