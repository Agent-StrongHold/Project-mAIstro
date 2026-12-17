"""Weak ETag / conditional GET (304 Not Modified) helpers for read-heavy JSON routes."""

from __future__ import annotations

import hashlib
import json
from typing import Any, TypeVar

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder

T = TypeVar("T")

DEFAULT_CACHE_CONTROL = "private, no-cache"
DEFAULT_VARY = "Cookie, Authorization"


def compute_weak_etag(payload: Any) -> str:
    """Compute a deterministic weak ETag (SHA-256) over the JSON representation of ``payload``."""
    encoded = jsonable_encoder(payload)
    canonical = json.dumps(
        encoded,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()[:32]
    return f'W/"{digest}"'


def _strip_weak_prefix(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith(("W/", "w/")):
        return cleaned[2:].strip()
    return cleaned


def if_none_match_matches(header_value: str | None, etag: str) -> bool:
    """RFC 9110 §13.1.2 / §8.8.3.2 weak comparison for ``If-None-Match``."""
    if not header_value:
        return False
    target = _strip_weak_prefix(etag)
    for raw_candidate in header_value.split(","):
        candidate = raw_candidate.strip()
        if not candidate:
            continue
        if candidate == "*":
            return True
        if _strip_weak_prefix(candidate) == target:
            return True
    return False


def apply_conditional_etag(
    request: Request | None,
    response: Response | None,
    payload: T,
    *,
    etag_source: Any | None = None,
    cache_control: str = DEFAULT_CACHE_CONTROL,
    vary: str = DEFAULT_VARY,
) -> T | Response:
    """Attach weak ``ETag`` headers and return ``304 Not Modified`` on match.

    When called directly outside an HTTP request (``request is None`` or
    ``response is None``), returns ``payload`` unchanged so unit tests invoking
    the handler function directly keep working identically.
    """
    if request is None or response is None:
        return payload

    etag = compute_weak_etag(payload if etag_source is None else etag_source)
    headers = {
        "ETag": etag,
        "Cache-Control": cache_control,
        "Vary": vary,
    }
    if if_none_match_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)

    for key, value in headers.items():
        response.headers[key] = value
    return payload
