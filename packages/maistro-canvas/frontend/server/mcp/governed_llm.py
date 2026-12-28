"""Canvas MCP calls cross maistro-server's governed chat hook.

The standalone MCP tools used to post chat completions to the model gateway
with a process-held key. They now call ``POST /v2/canvas/chat``, which admits
a ``canvas.chat`` Run and records the Binding/Invocation. Missing server
configuration fails closed.
"""

from __future__ import annotations

import os
from typing import Any

import httpx


def chat_completion(
    messages: list[dict[str, Any]],
    model: str,
    *,
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> dict[str, Any]:
    base = os.environ.get("MAISTRO_SERVER_URL", "").rstrip("/")
    token = os.environ.get("MAISTRO_API_KEY", "")
    if not base or not token:
        raise RuntimeError(
            "MAISTRO_SERVER_URL and MAISTRO_API_KEY are required for Canvas model calls"
        )
    response = httpx.post(
        f"{base}/v2/canvas/chat",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={
            "messages": messages,
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise RuntimeError("Canvas chat returned a non-object response")
    return body


def generate_image_data_url(prompt: str, *, timeout: float, model: str = "") -> str:
    base = os.environ.get("MAISTRO_SERVER_URL", "").rstrip("/")
    token = os.environ.get("MAISTRO_API_KEY", "")
    if not base or not token:
        raise RuntimeError(
            "MAISTRO_SERVER_URL and MAISTRO_API_KEY are required for Canvas model calls"
        )
    response = httpx.post(
        f"{base}/v2/canvas/image",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"prompt": prompt, "model": model},
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.json()
    image = body.get("image") if isinstance(body, dict) else None
    if not isinstance(image, str) or not image.startswith("data:"):
        raise RuntimeError("Canvas image generation returned no image")
    return image
