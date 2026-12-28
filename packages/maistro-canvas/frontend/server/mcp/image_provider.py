"""Canvas image generation through the governed ``canvas.image`` hook.

Vendor keys and provider fallback used to live in this process. Image bytes
now come from ``POST /v2/canvas/image``, which admits a canonical Run.
Reference-image conditioning is not part of the governed image contract and
is not sent around that boundary.
"""

from __future__ import annotations

import base64
import io
import logging

from PIL import Image

from .governed_llm import generate_image_data_url

logger = logging.getLogger(__name__)


def generate_image(
    prompt: str,
    reference_image: Image.Image | None = None,
    preferred_provider: str | None = None,
    timeout: int | None = None,
) -> Image.Image:
    del preferred_provider
    if reference_image is not None:
        logger.info("reference image ignored; governed image generation has no conditioning input")
    data_url = generate_image_data_url(prompt, timeout=float(timeout or 120))
    _header, encoded = data_url.split(",", 1)
    return Image.open(io.BytesIO(base64.b64decode(encoded)))
