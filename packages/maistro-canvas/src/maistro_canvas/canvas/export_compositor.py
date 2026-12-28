"""Scoped compositing for the ``canvas.export`` hook (#94).

Layer images come only from ``canvas_blobs`` rows stamped with the same
Workspace as the export Run, or from inline ``data:image/...;base64`` URLs.
Remote URLs and filesystem paths are refused, and a missing layer image fails
the export.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import io
import re
from dataclasses import replace
from typing import Any

from PIL import Image, ImageColor, UnidentifiedImageError

from maistro_canvas.canvas.blob_presentation import (
    BLOB_URL_PREFIX,
    is_blob_ref,
    is_presentation_url,
)
from maistro_canvas.canvas.compositor import PilCompositorService
from maistro_canvas.canvas.limits import (
    configure_pillow_decompression_limit,
    load_image_limits,
    run_with_resize_timeout,
    validate_decoded_pixels,
)
from maistro_canvas.canvas.publishing import ExportError, ExportPreprocessing
from maistro_canvas.types import CanvasRecord, CompositeResult, LayerPixelBudgetError, LayerRecord

_DATA_URL = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.*)$", re.DOTALL)
MAX_LAYER_IMAGE_BYTES = 32 * 1024 * 1024


class LayerImageUnavailable(ExportError):
    """A layer image is missing, out of scope, or not an allowed reference."""

    code = "LAYER_IMAGE_UNAVAILABLE"


def _decode_data_url(value: str) -> bytes:
    match = _DATA_URL.fullmatch(value)
    if match is None:
        raise LayerImageUnavailable("layer image data URL must be a base64 image")
    payload = match.group(1)
    if len(payload) > MAX_LAYER_IMAGE_BYTES * 4 // 3 + 4:
        raise LayerImageUnavailable("layer image data URL is too large")
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise LayerImageUnavailable("layer image data URL is not valid base64") from exc


class ScopedLayerImages:
    """``ImageStore`` limited to one Workspace's blobs and inline data URLs."""

    def __init__(self, store: Any, workspace_id: str) -> None:
        self._store = store
        self._workspace_id = workspace_id
        self._limits = load_image_limits()
        configure_pillow_decompression_limit(self._limits)

    async def fetch(self, url: str) -> Image.Image:
        data = await self._bytes(url)
        image: Image.Image = await run_with_resize_timeout(
            asyncio.to_thread(self._open, data), self._limits
        )
        return image

    async def _bytes(self, url: str) -> bytes:
        if url.startswith("data:"):
            return _decode_data_url(url)
        ref = url[len(BLOB_URL_PREFIX) :] if is_presentation_url(url) else url
        if not is_blob_ref(ref):
            raise LayerImageUnavailable(
                "layer image must be a Canvas blob reference or an inline data URL"
            )
        record = await self._store.read_blob(ref)
        metadata = getattr(record, "metadata", None) or {}
        if (
            record is None
            or not self._workspace_id
            or metadata.get("workspace_id") != (self._workspace_id)
        ):
            raise LayerImageUnavailable(f"layer image {ref} is not available in this Workspace")
        data = bytes(record.data)
        if len(data) > MAX_LAYER_IMAGE_BYTES:
            raise LayerImageUnavailable(f"layer image {ref} is too large")
        return data

    def _open(self, data: bytes) -> Image.Image:
        try:
            image = Image.open(io.BytesIO(data))
            validate_decoded_pixels(image.width, image.height, self._limits, what="layer source")
            return image.convert("RGBA")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise LayerImageUnavailable("layer image could not be decoded") from exc


def target_size(width: int, height: int, options: ExportPreprocessing) -> tuple[int, int]:
    """The output size the preprocessing options ask for."""
    if options.scale is not None:
        return max(1, round(width * options.scale)), max(1, round(height * options.scale))
    if options.width is not None and options.height is not None:
        return options.width, options.height
    if options.width is not None:
        return options.width, max(1, round(height * options.width / width))
    if options.height is not None:
        return max(1, round(width * options.height / height)), options.height
    return width, height


def _apply(png: bytes, size: tuple[int, int], background: str | None) -> bytes:
    image = Image.open(io.BytesIO(png)).convert("RGBA")
    if background is not None and background != "transparent":
        base = Image.new("RGBA", image.size, ImageColor.getrgb(background))
        image = Image.alpha_composite(base, image)
    if image.size != size:
        image = image.resize(size, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class ExportCompositor:
    """Composites an exact canvas state for export and applies preprocessing."""

    def __init__(self, store: Any) -> None:
        self._store = store
        self._limits = load_image_limits()
        self._encoder = PilCompositorService(ScopedLayerImages(store, ""))

    async def composite(
        self,
        canvas: CanvasRecord,
        layers: list[LayerRecord],
        *,
        workspace_id: str,
        options: ExportPreprocessing | None = None,
    ) -> CompositeResult:
        chosen = options or ExportPreprocessing()
        size = target_size(canvas.width, canvas.height, chosen)
        limit = self._limits
        if max(size) > limit.max_dimension or size[0] * size[1] > limit.max_layer_pixels:
            raise LayerPixelBudgetError(f"export size {size[0]}x{size[1]} exceeds image limits")
        validate_decoded_pixels(canvas.width, canvas.height, limit, what="canvas")
        compositor = PilCompositorService(ScopedLayerImages(self._store, workspace_id))
        result = await compositor.composite(
            canvas, layers, strict=True, transparent=chosen.background is not None
        )
        if size == (canvas.width, canvas.height) and chosen.background in (None, "transparent"):
            return result
        png = await run_with_resize_timeout(
            asyncio.to_thread(_apply, result.image_bytes, size, chosen.background), limit
        )
        return replace(result, image_bytes=png, width=size[0], height=size[1])

    async def encode(self, image_bytes: bytes, *, fmt: str = "png", quality: int = 90) -> bytes:
        return await self._encoder.encode(image_bytes, fmt=fmt, quality=quality)


__all__ = [
    "MAX_LAYER_IMAGE_BYTES",
    "ExportCompositor",
    "LayerImageUnavailable",
    "ScopedLayerImages",
    "target_size",
]
