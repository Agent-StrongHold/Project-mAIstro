"""Install-session defaults and partial-answer merge on maistro-server (H-54).

``GET /v1/install/session`` returns the wizard template. ``POST`` merges a
partial answer set and validates the result. Answers carry names and intent
flags only. When ``maistro-bootstrap`` is not installed, both routes answer
503 and invent no defaults.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import ValidationError

from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

router = APIRouter(prefix="/install", tags=["install"])

# FastAPI registers handlers from the decorators, which static import scanning
# cannot see. Naming them here keeps each handler out of unbanked dead-code debt.
__all__ = [
    "get_install_session",
    "merge_install_session",
    "router",
]


def _require_user(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(auth: Principal | None) -> Principal:
    principal = _require_user(auth)
    if not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to merge install answers",
        )
    return principal


def _load_bootstrap() -> tuple[Any, Any]:
    from maistro_bootstrap.schema import describe_validation_error
    from maistro_bootstrap.session import get_session_defaults

    return get_session_defaults, describe_validation_error


def _session_api() -> tuple[Any, Any]:
    try:
        return _load_bootstrap()
    except ImportError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="maistro-bootstrap not available",
        ) from None


@router.get("/session")
def get_install_session(auth: RequireAuth) -> dict[str, Any]:
    """Return the install-session template and its defaults."""
    _require_user(auth)
    get_session_defaults, _describe = _session_api()
    payload = get_session_defaults()
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="install session defaults are unavailable",
        )
    return payload


@router.post("/session")
def merge_install_session(body: dict[str, Any], auth: RequireAuth) -> dict[str, Any]:
    """Merge partial install answers and refuse an unknown key."""
    _require_admin(auth)
    get_session_defaults, describe_validation_error = _session_api()
    try:
        payload = get_session_defaults(partial=body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=describe_validation_error(exc),
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="install session merge is unavailable",
        )
    return payload
