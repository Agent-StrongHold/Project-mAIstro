"""Canvas MCP calls cross maistro-server's governed chat hook.

The standalone MCP tools used to post chat completions to the model gateway
with a process-held key. They now call ``POST /v2/canvas/chat``, which admits
a ``canvas.chat`` Run and records the Binding/Invocation. Missing server
configuration fails closed.
"""

from __future__ import annotations

import base64
import os
import time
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
    if isinstance(image, str) and image.startswith("data:"):
        return image
    if not isinstance(body, dict) or response.status_code != 202:
        raise RuntimeError("Canvas image generation returned no image")
    return _await_generated_image(base, token, body, timeout=timeout)


def _await_generated_image(
    base: str, token: str, admitted: dict[str, Any], *, timeout: float
) -> str:
    """Follow a background image Run until its asset bytes are readable."""
    asset_id = admitted.get("asset_id")
    workspace_id = admitted.get("workspace_id")
    if not isinstance(asset_id, str) or not isinstance(workspace_id, str):
        raise RuntimeError("Canvas image generation returned no image")
    headers = {"Authorization": f"Bearer {token}"}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        asset = httpx.get(
            f"{base}/v2/canvas/generated-assets/{asset_id}",
            params={"workspace_id": workspace_id},
            headers=headers,
            timeout=timeout,
        )
        if asset.status_code == 200:
            image_url = asset.json().get("image_url")
            if not isinstance(image_url, str):
                raise RuntimeError("Canvas image generation returned no image")
            blob = httpx.get(f"{base}{image_url}", headers=headers, timeout=timeout)
            blob.raise_for_status()
            encoded = base64.b64encode(blob.content).decode("ascii")
            return f"data:image/png;base64,{encoded}"
        if asset.status_code != 404:
            asset.raise_for_status()
        time.sleep(0.1)
    raise RuntimeError("Canvas image generation did not finish")
