"""Model discovery and persisted model choice for legacy Builders."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

CACHE_PATH = Path.home() / ".config" / "maistro" / "builders" / "model_cache.json"
CACHE_TTL_SECONDS = 86_400  # 24 h

_SKIP_KEYWORDS = (
    "embed",
    "imagen",
    "image",
    "flux",
    "tts",
    "whisper",
    "dall-e",
    "video",
    "sora",
    "kling",
    "seedance",
    "kontext",
    "codestral-embed",
    "e5-mistral",
    "gemini-embedding",
)


def _base_url() -> str:
    return (
        os.environ.get("LITELLM_URL")
        or os.environ.get("LITELLM_BASE_URL")
        or os.environ.get("LITELLM_PROXY_URL")
        or ""
    ).rstrip("/")


def _api_key() -> str:
    return os.environ.get("LITELLM_MASTER_KEY") or os.environ.get("LITELLM_PROXY_KEY") or ""


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_api_key()}"}


def _is_text_model(model_id: str) -> bool:
    low = model_id.lower()
    return not any(kw in low for kw in _SKIP_KEYWORDS)


def discover_models(client: httpx.Client) -> list[str]:
    resp = client.get(f"{_base_url()}/v1/models", headers=_headers(), timeout=10)
    resp.raise_for_status()
    return [m["id"] for m in resp.json().get("data", []) if _is_text_model(m["id"])]


def fetch_model_info(client: httpx.Client) -> dict[str, dict[str, Any]]:
    """Return per-model quota + cost from /model/info.

    Keys returned per model:
      input  — cost per input token (USD)
      output — cost per output token (USD)
      rpm    — requests per minute limit (from litellm_params)
      tpm    — tokens per minute limit
      max_budget      — budget cap (USD) per budget_duration
      budget_duration — '1d', '30d', etc.
    """
    info_map: dict[str, dict[str, Any]] = {}
    try:
        resp = client.get(f"{_base_url()}/model/info", headers=_headers(), timeout=10)
        resp.raise_for_status()
        for entry in resp.json().get("data", []):
            mid = entry.get("model_name") or entry.get("id", "")
            if not mid:
                continue
            mi = entry.get("model_info") or {}
            lp = entry.get("litellm_params") or {}
            info_map[mid] = {
                "input": mi.get("input_cost_per_token") or 0.0,
                "output": mi.get("output_cost_per_token") or 0.0,
                "rpm": lp.get("rpm"),
                "tpm": lp.get("tpm"),
                "max_budget": lp.get("max_budget"),
                "budget_duration": lp.get("budget_duration"),
                "max_tokens": mi.get("max_tokens"),
            }
    except Exception as exc:
        logger.debug("could not fetch model info: %s", exc)
    return info_map


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


def save_cache(results: dict[str, Any]) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "timestamp": time.time(),
        "fast_model": results["fast"][0]["model"] if results["fast"] else None,
        "capable_model": results["capable"][0]["model"] if results["capable"] else None,
        "fast_top5": [r["model"] for r in results["fast"][:5]],
        "capable_top5": [r["model"] for r in results["capable"][:5]],
        "fast_all": results.get("fast_all", []),
        "capable_all": results.get("capable_all", []),
    }
    CACHE_PATH.write_text(json.dumps(payload, indent=2))
    logger.info("model cache written to %s", CACHE_PATH)


def load_cache() -> dict[str, Any] | None:
    if not CACHE_PATH.exists():
        return None
    try:
        data = json.loads(CACHE_PATH.read_text())
        if not isinstance(data, dict):
            return None
        if time.time() - data.get("timestamp", 0) > CACHE_TTL_SECONDS:
            return None
        return data
    except Exception:
        return None


def best_model(tier: str = "capable") -> str:
    """Return a persisted model choice; never probe from product composition.

    The fallback is cache-only and never performs model egress.
    """
    cache = load_cache()
    if cache and cache.get(f"{tier}_model"):
        return str(cache[f"{tier}_model"])

    if not _base_url() or not _api_key():
        return (
            os.environ.get("MAISTRO_BUILDERS_MODEL")
            or os.environ.get("DEFAULT_MODEL")
            or "google-gemini-2.5-flash"
        )

    logger.info("model cache unavailable — using configured default")
    return (
        os.environ.get("MAISTRO_BUILDERS_MODEL")
        or os.environ.get("DEFAULT_MODEL")
        or "google-gemini-2.5-flash"
    )
