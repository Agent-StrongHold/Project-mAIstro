"""Provider, model, and outcome quota reads on maistro-server (H-40).

The panel reads ``maistro.quota`` and the canonical outcome store. Model
rows come from the configured gateway catalog. An unmeasured quantity stays
``None``; a missing free-token quota is not reported as zero.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, status

from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, discover_gateway_models
from maistro.quota.billing import cycle_key
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.quotas")

router = APIRouter(prefix="/quotas", tags=["quotas"])
settings_router = APIRouter(prefix="/settings", tags=["settings"])

# FastAPI registers handlers from the decorators, which static import scanning
# cannot see. Naming them here keeps each handler out of unbanked dead-code debt.
__all__ = [
    "configure_quota_door",
    "list_model_quotas",
    "list_outcome_quotas",
    "list_provider_quotas",
    "list_settings_quotas",
    "router",
    "settings_router",
]

OUTCOME_WINDOW_DAYS = 7

_TRACKER: Any = None
_OUTCOMES: Any = None
_GATEWAY: GatewayEndpoint | None = None


def configure_quota_door(
    tracker: Any,
    outcomes: Any,
    gateway: GatewayEndpoint | None,
) -> None:
    """Bind the quota tracker, outcome store, and configured gateway."""
    global _TRACKER, _OUTCOMES, _GATEWAY
    _TRACKER = tracker
    _OUTCOMES = outcomes
    _GATEWAY = gateway


def _envelope(
    *,
    state: str,
    source: str,
    reason: str | None = None,
    window_days: int | None = None,
) -> dict[str, Any]:
    """Outer envelope every quota panel answers with."""
    return {
        "state": state,
        "source": source,
        "window_days": window_days,
        "computed_at": datetime.now(UTC).isoformat(),
        "reason": reason,
    }


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_tracker() -> Any:
    if _TRACKER is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Quota tracker is not configured",
        )
    return _TRACKER


def _require_outcomes() -> Any:
    if _OUTCOMES is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Outcome store is not configured",
        )
    return _OUTCOMES


def _provider_row(row: dict[str, object]) -> dict[str, object]:
    """One usage row. Limits stay unmeasured because the tracker has none."""
    complete = row.get("usage_complete", True) is not False
    return {
        "provider": row.get("provider"),
        "cycle_key": row.get("cycle_key"),
        "used_tokens": row.get("total_tokens", 0),
        "input_tokens": row.get("input_tokens", 0),
        "output_tokens": row.get("output_tokens", 0),
        "request_count": row.get("request_count", 0),
        "usage_complete": complete,
        "unreported_count": row.get("unreported_count", 0),
        "free_tokens": None,
        "remaining_tokens": None,
        "limit": None,
        "usage_pct": None,
    }


async def _provider_panel() -> dict[str, Any]:
    """Per-provider token usage from the quota tracker."""
    tracker = _require_tracker()
    source = "maistro.quota"
    try:
        rows = await tracker.get_all_usage()
    except Exception as exc:
        logger.warning("provider quota panel: tracker read failed: %s", exc)
        return {
            **_envelope(
                state="error",
                source=source,
                reason=f"{type(exc).__name__}: quota tracker read failed; see server logs",
            ),
            "providers": [],
        }
    current = {cycle_key("daily"), cycle_key("monthly")}
    providers = [_provider_row(row) for row in rows if row.get("cycle_key") in current]
    return {
        **_envelope(
            state="ok" if providers else "no_data",
            source=source,
            reason=None if providers else "no provider usage recorded",
        ),
        "providers": providers,
    }


def _model_row(name: str) -> dict[str, object]:
    """One catalog row. Quality, tier, and speed stay unmeasured."""
    return {
        "model": name,
        "provider": None,
        "tier": None,
        "quality": None,
        "speed": None,
        "usage_pct": None,
        "available": None,
        "context": None,
        "modality": None,
        "strengths": [],
    }


def _discovery_state(kind: str) -> str:
    if kind == "not_configured":
        return "unavailable"
    if kind == "empty":
        return "no_data"
    return "error"


@router.get("/providers")
async def list_provider_quotas(_auth: RequireAuth) -> dict[str, Any]:
    """Read recorded provider usage for the current billing cycles."""
    _require_principal(_auth)
    return await _provider_panel()


@router.get("/models")
async def list_model_quotas(_auth: RequireAuth) -> dict[str, Any]:
    """Read the configured gateway's model catalog."""
    _require_principal(_auth)
    source = "configured gateway /models"
    gateway = _GATEWAY
    if gateway is None:
        return {
            **_envelope(
                state="unavailable",
                source=source,
                reason="no model gateway is configured",
            ),
            "models": [],
        }
    discovery = await discover_gateway_models(gateway)
    if discovery.error is not None:
        return {
            **_envelope(
                state=_discovery_state(discovery.error.kind),
                source=source,
                reason=discovery.error.message,
            ),
            "models": [],
        }
    models = [_model_row(name) for name in discovery.models]
    return {
        **_envelope(
            state="ok" if models else "no_data",
            source=source,
            reason=None if models else "no models registered on the gateway",
        ),
        "models": models,
    }


@router.get("/outcomes")
async def list_outcome_quotas(_auth: RequireAuth) -> dict[str, Any]:
    """Read task-completion outcomes for the last seven days."""
    _require_principal(_auth)
    store = _require_outcomes()
    source = "outcome store"
    try:
        data = await store.get_task_completion_rate(days=OUTCOME_WINDOW_DAYS)
    except Exception as exc:
        logger.warning("outcomes panel: outcome store read failed: %s", exc)
        return _envelope(
            state="error",
            source=source,
            reason=f"{type(exc).__name__}: outcome store read failed; see server logs",
            window_days=OUTCOME_WINDOW_DAYS,
        )
    total = int(data.get("total", 0) or 0)
    return {
        **_envelope(
            state="ok" if total else "no_data",
            source=source,
            reason=None if total else "no outcomes recorded in the window",
            window_days=OUTCOME_WINDOW_DAYS,
        ),
        **data,
    }


@settings_router.get("/quotas")
async def list_settings_quotas(_auth: RequireAuth) -> dict[str, Any]:
    """The settings quota panel is the same provider usage read."""
    _require_principal(_auth)
    return await _provider_panel()
