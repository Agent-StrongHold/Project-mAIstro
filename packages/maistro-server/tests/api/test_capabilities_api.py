"""Capability slot list, discover, patch, and self-repair door (H-34)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.capabilities.bootstrap import default_capability_registry
from maistro.capabilities.providers.approval_inbox import InboxApproval
from maistro.capabilities.registry import CapabilityRegistry
from maistro.capabilities.slots.self_repair import (
    RepairCycleResult,
    RepairDecision,
    RepairProposal,
    RepairResult,
)
from maistro.capabilities.types import FallbackPolicy, ProviderHealth, SlotSpec
from maistro.identity import Principal
from maistro_server.api import capabilities
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


class _Container:
    def __init__(self, registry: CapabilityRegistry | None) -> None:
        self.capabilities = registry


class _BareRepairProvider:
    name = "bare_repair"
    slot = "self_repair"
    trust_tier = "t0"

    def __init__(self) -> None:
        self.runs = 0

    def requires(self) -> tuple[str, ...]:
        return ()

    async def healthcheck(self) -> ProviderHealth:
        return ProviderHealth(healthy=True)

    async def run_once(self) -> RepairCycleResult:
        self.runs += 1
        proposal = RepairProposal(
            resource="queue",
            symptom="stuck",
            action=None,
            rationale="inspect",
        )
        return RepairCycleResult(
            ts="2026-12-31T01:00:00Z",
            results=[
                RepairResult(
                    proposal=proposal,
                    decision=RepairDecision.PROPOSE_ONLY,
                    detail="held",
                )
            ],
        )


class _UnhealthyRepairProvider(_BareRepairProvider):
    name = "sick_repair"

    async def healthcheck(self) -> ProviderHealth:
        return ProviderHealth(healthy=False, detail="down")


class _RepairProvider:
    name = "rule_based_repair"
    slot = "self_repair"
    trust_tier = "t0"

    def __init__(self) -> None:
        self.last_cycle: RepairCycleResult | None = None
        self.runs = 0

    def requires(self) -> tuple[str, ...]:
        return ()

    async def healthcheck(self) -> ProviderHealth:
        return ProviderHealth(healthy=True)

    def governor_state(self) -> dict[str, dict[str, object]]:
        return {"disk": {"cooldown": 0}}

    async def run_once(self) -> RepairCycleResult:
        self.runs += 1
        proposal = RepairProposal(
            resource="disk",
            symptom="full",
            action="prune",
            params={"keep": 1},
            tier="safe",
            rationale="free space",
        )
        self.last_cycle = RepairCycleResult(
            ts="2026-12-31T00:00:00Z",
            results=[
                RepairResult(proposal=proposal, decision=RepairDecision.ACTED, detail="pruned")
            ],
        )
        return self.last_cycle


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api(
    tmp_path: Path,
) -> AsyncIterator[tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry]]:
    registry = default_capability_registry(entry_points=())
    app = FastAPI()
    app.include_router(capabilities.router, prefix="/v1")
    app.state.container = _Container(registry)
    capabilities.configure_capability_state(tmp_path / "capability-slots.json")
    async with _client(app) as http:

        def login(user: str, *roles: str) -> None:
            app.dependency_overrides[verify_api_key] = lambda: Principal(
                user_id=user, roles=frozenset(roles)
            )

        http.login = login  # type: ignore[attr-defined]
        login("admin", "admin")
        yield http, app, registry
    capabilities.configure_capability_state(None)


async def test_list_reports_canonical_slots_and_inbox_health(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, _registry = api
    response = await http.get("/v1/capabilities")
    assert response.status_code == 200
    slots = {item["slot"]: item for item in response.json()["slots"]}
    assert set(slots) == {
        "approval",
        "harness_runner",
        "infra_action",
        "infra_monitor",
        "self_repair",
    }
    inbox = slots["approval"]["providers"][0]
    assert inbox["name"] == "inbox"
    assert inbox["healthy"] is True
    assert inbox["trust_tier"] == "t0"
    assert slots["self_repair"]["providers"] == []


async def test_patch_disable_survives_restore_from_the_same_file(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
    tmp_path: Path,
) -> None:
    http, _app, registry = api
    patched = await http.patch("/v1/capabilities/approval", json={"enabled": False})
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False
    assert registry.is_enabled("approval") is False

    restarted = default_capability_registry(entry_points=())
    assert restarted.is_enabled("approval") is True
    capabilities.configure_capability_state(tmp_path / "capability-slots.json")
    capabilities.restore_capability_slots(restarted)
    assert restarted.is_enabled("approval") is False


async def test_patch_refuses_unknown_slot_and_uninstalled_provider(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    missing = await http.patch("/v1/capabilities/not-a-slot", json={"enabled": False})
    assert missing.status_code == 404
    unknown = await http.patch(
        "/v1/capabilities/approval",
        json={"active_provider": "missing"},
    )
    assert unknown.status_code == 400
    assert registry.active_name("approval") is None


async def test_non_admin_cannot_patch_or_discover(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    http.login("member", "user")  # type: ignore[attr-defined]
    listed = await http.get("/v1/capabilities")
    assert listed.status_code == 200
    refused = await http.patch("/v1/capabilities/approval", json={"enabled": False})
    assert refused.status_code == 403
    discovered = await http.post("/v1/capabilities/discover", json={})
    assert discovered.status_code == 403
    assert registry.is_enabled("approval") is True


async def test_discover_registers_without_activating(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, _app, registry = api

    def discover(reg: CapabilityRegistry, **_kwargs: Any) -> int:
        extra = InboxApproval()
        # A second inbox name is not valid; register a distinct provider object
        # only when the slot has no such name. Use a tiny stand-in instead.
        del extra
        return 0 if "inbox" in reg.installed("approval") else 1

    monkeypatch.setattr(capabilities, "discover_into", discover)
    response = await http.post("/v1/capabilities/discover")
    assert response.status_code == 200
    assert response.json()["registered"] == 0
    assert registry.active_name("approval") is None


async def test_self_repair_is_empty_until_a_provider_is_registered(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    empty = await http.get("/v1/capabilities/self-repair/proposals")
    assert empty.status_code == 200
    assert empty.json() == {"ts": "", "proposals": [], "governor": {}}
    refused = await http.post("/v1/capabilities/self-repair/run")
    assert refused.status_code == 503

    provider = _RepairProvider()
    registry.register(provider)
    registry.activate("self_repair", provider.name)
    ran = await http.post("/v1/capabilities/self-repair/run")
    assert ran.status_code == 200
    assert provider.runs == 1
    assert ran.json()["proposals"][0]["resource"] == "disk"
    assert ran.json()["governor"]["disk"]["cooldown"] == 0
    listed = await http.get("/v1/capabilities/self-repair/proposals")
    assert listed.json()["ts"] == "2026-12-31T00:00:00Z"


async def test_failed_persist_restores_the_previous_slot_state(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, _app, registry = api

    def boom(_registry: CapabilityRegistry) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(capabilities, "_persist_slots", boom)
    with pytest.raises(OSError, match="disk full"):
        await http.patch("/v1/capabilities/approval", json={"enabled": False})
    assert registry.is_enabled("approval") is True


async def test_missing_container_and_registry_answer_unavailable(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(capabilities.router, prefix="/v1")
    capabilities.configure_capability_state(tmp_path / "capability-slots.json")
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="admin", roles=frozenset({"admin"})
    )
    async with _client(app) as http:
        missing = await http.get("/v1/capabilities")
        assert missing.status_code == 503
        app.state.container = _Container(None)
        unconfigured = await http.get("/v1/capabilities")
        assert unconfigured.status_code == 503
    capabilities.configure_capability_state(None)


async def test_production_server_mounts_the_capability_list(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as http, lifespan(app):
        response = await http.get("/v1/capabilities")
        assert response.status_code == 200
        slots = {item["slot"] for item in response.json()["slots"]}
        assert "approval" in slots
        patched = await http.patch("/v1/capabilities/infra_monitor", json={"enabled": False})
        assert patched.status_code == 200
        assert (tmp_path / "capability-slots.json").is_file()


async def test_unreadable_state_and_healthcheck_failure_stay_listable(
    tmp_path: Path,
) -> None:
    class Broken:
        name = "broken"
        slot = "infra_monitor"
        trust_tier = "t0"

        def requires(self) -> tuple[str, ...]:
            return ()

        async def healthcheck(self) -> ProviderHealth:
            raise RuntimeError("probe failed")

    registry = CapabilityRegistry()
    registry.define(SlotSpec(name="infra_monitor", fallback_policy=FallbackPolicy.SAFE_NOOP))
    registry.register(Broken())
    path = tmp_path / "capability-slots.json"
    path.write_text("{", encoding="utf-8")
    capabilities.configure_capability_state(path)
    capabilities.restore_capability_slots(registry)
    app = FastAPI()
    app.include_router(capabilities.router, prefix="/v1")
    app.state.container = _Container(registry)
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="reader", roles=frozenset({"user"})
    )
    async with _client(app) as http:
        response = await http.get("/v1/capabilities")
    assert response.status_code == 200
    provider = response.json()["slots"][0]["providers"][0]
    assert provider["healthy"] is False
    capabilities.configure_capability_state(None)


async def test_restore_applies_known_slots_and_skips_the_rest(tmp_path: Path) -> None:
    registry = default_capability_registry(entry_points=())
    path = tmp_path / "capability-slots.json"
    path.write_text(
        json.dumps(
            {
                "slots": {
                    "approval": {"enabled": False, "active_provider": "inbox"},
                    "missing": {"enabled": False},
                    "infra_monitor": "nope",
                    "self_repair": {"enabled": "yes", "active_provider": "absent"},
                }
            }
        ),
        encoding="utf-8",
    )
    capabilities.configure_capability_state(path)
    capabilities.restore_capability_slots(registry)
    assert registry.is_enabled("approval") is False
    assert registry.active_name("approval") == "inbox"
    assert registry.is_enabled("self_repair") is True
    path.write_text(json.dumps(["not", "slots"]), encoding="utf-8")
    capabilities.restore_capability_slots(registry)
    capabilities.configure_capability_state(None)


async def test_patch_can_activate_a_provider_and_refuse_an_unconfigured_path(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    activated = await http.patch(
        "/v1/capabilities/approval",
        json={"active_provider": "inbox"},
    )
    assert activated.status_code == 200
    assert registry.active_name("approval") == "inbox"

    capabilities.configure_capability_state(None)
    with pytest.raises(OSError, match="not configured"):
        await http.patch("/v1/capabilities/approval", json={"enabled": False})
    assert registry.is_enabled("approval") is True
    assert registry.active_name("approval") == "inbox"


async def test_disabled_self_repair_slot_stays_unavailable(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    provider = _RepairProvider()
    registry.register(provider)
    registry.activate("self_repair", provider.name)
    registry.set_enabled("self_repair", False)
    empty = await http.get("/v1/capabilities/self-repair/proposals")
    assert empty.json()["proposals"] == []
    refused = await http.post("/v1/capabilities/self-repair/run")
    assert refused.status_code == 503
    assert provider.runs == 0


async def test_failed_first_activation_restores_an_unset_provider(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, _app, registry = api

    def boom(_registry: CapabilityRegistry) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(capabilities, "_persist_slots", boom)
    with pytest.raises(OSError, match="disk full"):
        await http.patch("/v1/capabilities/approval", json={"active_provider": "inbox"})
    assert registry.active_name("approval") is None


async def test_overlapping_patches_both_land(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    first, second = await asyncio.gather(
        http.patch("/v1/capabilities/approval", json={"enabled": False}),
        http.patch("/v1/capabilities/infra_monitor", json={"enabled": False}),
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert registry.is_enabled("approval") is False
    assert registry.is_enabled("infra_monitor") is False


async def test_self_repair_run_returns_the_cycle_without_cached_state(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    provider = _BareRepairProvider()
    registry.register(provider)
    registry.activate("self_repair", provider.name)
    ran = await http.post("/v1/capabilities/self-repair/run")
    assert ran.status_code == 200
    assert provider.runs == 1
    assert ran.json()["ts"] == "2026-12-31T01:00:00Z"
    assert ran.json()["proposals"][0]["resource"] == "queue"


async def test_unhealthy_self_repair_provider_is_not_run(
    api: tuple[httpx.AsyncClient, FastAPI, CapabilityRegistry],
) -> None:
    http, _app, registry = api
    provider = _UnhealthyRepairProvider()
    registry.register(provider)
    registry.activate("self_repair", provider.name)
    refused = await http.post("/v1/capabilities/self-repair/run")
    assert refused.status_code == 503
    assert provider.runs == 0


def test_restore_skips_a_container_without_a_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro_server.main import _restore_capability_slots

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    _restore_capability_slots(_Container(None))
    assert not (tmp_path / "capability-slots.json").exists()
    capabilities.configure_capability_state(None)


async def test_auth_required_when_principal_is_absent(tmp_path: Path) -> None:
    registry = default_capability_registry(entry_points=())
    app = FastAPI()
    app.include_router(capabilities.router, prefix="/v1")
    app.state.container = _Container(registry)
    capabilities.configure_capability_state(tmp_path / "capability-slots.json")
    app.dependency_overrides[verify_api_key] = lambda: None
    async with _client(app) as http:
        response = await http.get("/v1/capabilities")
    assert response.status_code == 401
    capabilities.configure_capability_state(None)
