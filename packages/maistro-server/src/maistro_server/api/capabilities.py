"""Capability slot API over the Container registry (H-34).

Lists slots and provider health, rediscovers entry-point providers, and
updates a slot's enabled flag or active provider. Slot changes persist under
``MAISTRO_DATA_DIR`` so a restart restores the operator's choice. Approval
resolution stays on the human-pause surface. Self-repair reads and runs only
when a provider is already registered on the ``self_repair`` slot.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from maistro.capabilities.discovery import discover_into
from maistro.capabilities.registry import CapabilityRegistry
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.capabilities")

router = APIRouter(prefix="/capabilities", tags=["capabilities"])

_STATE_PATH: Path | None = None
_UPDATE_LOCK = asyncio.Lock()


class DiscoverBody(BaseModel):
    """Optional discover body. Extra fields are ignored."""

    model_config = ConfigDict(extra="ignore")


class PatchCapabilityBody(BaseModel):
    """Slot update. Omitted fields stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    active_provider: str | None = None


def configure_capability_state(path: Path | None) -> None:
    """Bind the durable slot-state file used by patch and restore."""
    global _STATE_PATH
    _STATE_PATH = path


def _load_slot_state() -> dict[str, Any] | None:
    """Read persisted slot state, or None when the file cannot be applied."""
    path = _STATE_PATH
    if path is None or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("capability slot state could not be read: %s", exc)
        return None
    slots = payload.get("slots") if isinstance(payload, dict) else None
    if isinstance(slots, dict):
        return slots
    logger.warning("capability slot state is not an object of slots")
    return None


def _apply_slot_state(registry: CapabilityRegistry, slot: str, raw: object) -> None:
    """Apply one persisted slot record when the slot and provider still exist."""
    if slot not in registry.slots() or not isinstance(raw, dict):
        return
    enabled = raw.get("enabled")
    if isinstance(enabled, bool):
        registry.set_enabled(slot, enabled)
    active = raw.get("active_provider")
    if isinstance(active, str) and active in registry.installed(slot):
        registry.activate(slot, active)


def restore_capability_slots(registry: CapabilityRegistry) -> None:
    """Apply persisted slot state onto a freshly built registry.

    A missing or unreadable file leaves the registry at its boot defaults.
    Unknown slots and providers that are not installed are skipped.
    """
    slots = _load_slot_state()
    if slots is None:
        return
    for slot, raw in slots.items():
        _apply_slot_state(registry, slot, raw)


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(auth: Principal) -> None:
    if not auth.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to change capability slots",
        )


def _registry(request: Request) -> CapabilityRegistry:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="container not ready",
        )
    registry = container.capabilities
    if registry is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="capability registry is not configured",
        )
    return cast(CapabilityRegistry, registry)


async def _provider_view(registry: CapabilityRegistry, slot: str, name: str) -> dict[str, Any]:
    provider = registry.provider(slot, name)
    healthy = False
    if provider is not None:
        try:
            health = await provider.healthcheck()
            healthy = bool(health.healthy)
        except Exception as exc:  # a failed probe must not hide the rest of the list
            logger.debug("healthcheck failed for %s/%s: %s", slot, name, exc)
            healthy = False
    metadata = registry.provider_trust(slot, name)
    trust_tier, provenance = metadata or ("t3", "unknown")
    return {
        "name": name,
        "trust_tier": trust_tier,
        "provenance": provenance,
        "healthy": healthy,
    }


async def _slot_view(registry: CapabilityRegistry, slot: str) -> dict[str, Any]:
    providers = [await _provider_view(registry, slot, name) for name in registry.installed(slot)]
    return {
        "slot": slot,
        "enabled": registry.is_enabled(slot),
        "active_provider": registry.active_name(slot),
        "providers": providers,
    }


async def _list_slots(registry: CapabilityRegistry) -> list[dict[str, Any]]:
    return [await _slot_view(registry, slot) for slot in sorted(registry.slots())]


def _snapshot_slots(registry: CapabilityRegistry) -> dict[str, dict[str, object]]:
    return {
        slot: {
            "enabled": registry.is_enabled(slot),
            "active_provider": registry.active_name(slot),
        }
        for slot in registry.slots()
    }


def _persist_slots(registry: CapabilityRegistry) -> None:
    path = _STATE_PATH
    if path is None:
        raise OSError("capability slot state path is not configured")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"slots": _snapshot_slots(registry)}, indent=2, sort_keys=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(payload + "\n", encoding="utf-8")
    temporary.replace(path)


def _restore_slot(
    registry: CapabilityRegistry,
    slot: str,
    enabled: bool,
    active: str | None,
) -> None:
    try:
        registry.set_enabled(slot, enabled)
        if active is None:
            registry.clear_active(slot)
        elif active in registry.installed(slot):
            registry.activate(slot, active)
    except Exception as exc:  # pragma: no cover - registry writes do not raise here
        logger.error("capability %s could not be restored after a failed persist: %s", slot, exc)


async def _self_repair_provider(registry: CapabilityRegistry) -> Any | None:
    if "self_repair" not in registry.slots():
        return None
    provider = await registry.resolve("self_repair")
    if provider is None or not hasattr(provider, "run_once"):
        return None
    return provider


def _proposal_view(result: Any) -> dict[str, Any]:
    proposal = result.proposal
    return {
        "resource": proposal.resource,
        "symptom": proposal.symptom,
        "action": proposal.action,
        "params": proposal.params,
        "tier": proposal.tier,
        "rationale": proposal.rationale,
        "decision": str(result.decision),
        "detail": result.detail,
    }


def _cycle_view(provider: Any, cycle: Any | None = None) -> dict[str, Any]:
    if cycle is None:
        cycle = getattr(provider, "last_cycle", None)
    proposals = [_proposal_view(item) for item in cycle.results] if cycle is not None else []
    governor = provider.governor_state() if hasattr(provider, "governor_state") else {}
    return {
        "ts": cycle.ts if cycle is not None else "",
        "proposals": proposals,
        "governor": governor,
    }


@router.get("")
async def list_capabilities(request: Request, auth: RequireAuth) -> dict[str, Any]:
    """List every capability slot, its providers, and their health."""
    _require_principal(auth)
    return {"slots": await _list_slots(_registry(request))}


@router.post("/discover")
async def discover_capabilities(
    request: Request,
    auth: RequireAuth,
    body: DiscoverBody | None = None,
) -> dict[str, Any]:
    """Re-run the entry-point sweep and register newly installed providers."""
    del body
    principal = _require_principal(auth)
    _require_admin(principal)
    registry = _registry(request)
    async with _UPDATE_LOCK:
        registered = discover_into(registry)
        restore_capability_slots(registry)
        return {"registered": registered, "slots": await _list_slots(registry)}


@router.get("/self-repair/proposals")
async def self_repair_proposals(request: Request, auth: RequireAuth) -> dict[str, Any]:
    """Return the last self-repair cycle, or an empty view when none is wired."""
    _require_principal(auth)
    provider = await _self_repair_provider(_registry(request))
    if provider is None:
        return {"ts": "", "proposals": [], "governor": {}}
    return _cycle_view(provider)


@router.post("/self-repair/run")
async def self_repair_run(request: Request, auth: RequireAuth) -> dict[str, Any]:
    """Run one self-repair cycle on the registered provider."""
    principal = _require_principal(auth)
    _require_admin(principal)
    provider = await _self_repair_provider(_registry(request))
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="self_repair unavailable (disabled or no provider)",
        )
    cycle = await provider.run_once()
    return _cycle_view(provider, cycle)


@router.patch("/{slot}")
async def patch_capability(
    slot: str,
    body: PatchCapabilityBody,
    request: Request,
    auth: RequireAuth,
) -> dict[str, Any]:
    """Enable, disable, or activate a provider, then persist the slot state."""
    principal = _require_principal(auth)
    _require_admin(principal)
    registry = _registry(request)
    if slot not in registry.slots():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"unknown capability slot '{slot}'",
        )
    if body.active_provider is not None and body.active_provider not in registry.installed(slot):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"provider '{body.active_provider}' is not installed for slot '{slot}'",
        )
    async with _UPDATE_LOCK:
        previous_enabled = registry.is_enabled(slot)
        previous_active = registry.active_name(slot)
        if body.enabled is not None:
            registry.set_enabled(slot, body.enabled)
        if body.active_provider is not None:
            registry.activate(slot, body.active_provider)
        try:
            await run_in_threadpool(_persist_slots, registry)
        except Exception:
            _restore_slot(registry, slot, previous_enabled, previous_active)
            raise
        return await _slot_view(registry, slot)
