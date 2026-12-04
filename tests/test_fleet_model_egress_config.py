"""The fleet egress config ships in the repo, not just on the staging host (#2614).

Three defects were found live on the deployed stack: the bundled gateway had
no fleet pools (a bare `"*"` catch-all funneling every family through
commandcode), the litellm service was DB-backed on a password that never
matched its volume, and the router composed against an empty provider
registry because nothing shipped a catalog or pointed a deployment at one.
These tests read the shipped files — the YAML the containers actually load —
rather than grepping prose: a config that parses wrong is a boot failure in
production, so each test parses like the loader does.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from maistro.providers.config import (
    QuotaAllocationSpec,
    load_provider_config,
    load_provider_registry,
    load_quota_allocations,
)
from maistro.providers.errors import ProviderConfigError
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import RouterBudget, RoutingTask

# `test_litellm_service_is_db_less_and_config_driven` imports hive's backend
# `config` module (the consumer side of the rendered MAISTRO_PROVIDER_GATEWAY_KEYS
# value). CI runs the root suite as `uv run pytest tests/` with only the
# repo root on sys.path, where `import config` resolves to this repo's
# `config/` data directory -- a namespace package with no such name. Put the
# backend directory on sys.path first, exactly like
# tests/security/test_sentinel_permission_table_armed.py does for the same
# reason; a module file also beats any namespace-package portion regardless
# of position, so the import cannot be order-dependent.
sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "packages" / "hive-conductor" / "backend")
)

ROOT = Path(__file__).resolve().parents[1]
LITELLM_CONFIG = ROOT / "litellm_config.yaml"
PROVIDERS_CONFIG = ROOT / "config" / "providers.yaml"
MAISTRO_CONFIG = ROOT / "config" / "maistro.yaml"
DEV_COMPOSE = ROOT / "docker-compose.yml"

#: The three product pools (#2614), with the gateway env each pool's routes
#: authenticate with. The litellm routes and the provider catalog must name
#: the same families, or a Binding pin resolves in the catalog and dies at
#: the gateway (or the reverse).
FLEET_POOLS: dict[str, tuple[str, ...]] = {
    "ZAI_CODE_PLAN": ("zai/glm-5.4", "zai/glm-5.3-flash", "zai/glm-5.3-flashx"),
    "QWEN_TOKEN_PLAN": (
        "qwen/qwen4-max",
        "qwen/qwen3.8-max",
        "qwen/qwen3.8-flash",
        "qwen/qwen3.7-plus",
    ),
    "COMMANDCODE": ("commandcode/auto",),
}

#: Tier catalog the issue pins: flash = glm-5.3-flash / qwen3.8-flash,
#: balanced = glm-5.3-flashx / qwen3.7-plus, powerful = glm-5.4 / qwen4-max.
TIER_MEMBERS: dict[str, set[str]] = {
    "fast": {"zai/glm-5.3-flash", "qwen/qwen3.8-flash"},
    "balanced": {"zai/glm-5.3-flashx", "qwen/qwen3.7-plus"},
    "powerful": {"zai/glm-5.4", "qwen/qwen4-max"},
}


def _litellm_routes() -> dict[str, dict]:
    doc = yaml.safe_load(LITELLM_CONFIG.read_text(encoding="utf-8"))
    assert isinstance(doc, dict) and isinstance(doc.get("model_list"), list)
    return {entry["model_name"]: entry.get("litellm_params", {}) for entry in doc["model_list"]}


# --- AC1: the gateway config carries the fleet pools, deploy-survivably -----


def test_every_fleet_pool_is_routed_with_its_own_endpoint_and_key() -> None:
    routes = _litellm_routes()

    for env_prefix, model_names in FLEET_POOLS.items():
        for name in model_names:
            assert name in routes, (env_prefix, name)
            params = routes[name]
            assert params["model"].startswith("openai/"), (name, params)
            assert params["api_base"] == f"os.environ/{env_prefix}_API_BASE", name
            assert params["api_key"] == f"os.environ/{env_prefix}_API_KEY", name


def test_the_catch_all_wildcard_explicitly_targets_commandcode() -> None:
    """The staging defect was an empty `"*"` route: unpinned names went where
    the gateway happened to point. The shipped catch-all now names the
    commandcode pool explicitly, so unpinned/unknown models still egress
    through the governed gateway — by decision, not accident."""
    params = _litellm_routes()["*"]

    assert params["model"] == "openai/*"
    assert params["api_base"] == "os.environ/COMMANDCODE_API_BASE"
    assert params["api_key"] == "os.environ/COMMANDCODE_API_KEY"


def test_fleet_pools_carry_secrets_only_through_environment() -> None:
    """No literal key material anywhere in the shipped gateway config: every
    pool route reads os.environ, like the vendor routes before it."""
    text = LITELLM_CONFIG.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)

    for entry in doc["model_list"]:
        params = entry.get("litellm_params", {})
        assert str(params.get("api_key", "")).startswith("os.environ/"), entry
        if "api_base" in params:
            assert str(params["api_base"]).startswith("os.environ/"), entry


def test_litellm_service_is_db_less_and_config_driven() -> None:
    """The deployed service crash-looped on a DATABASE_URL whose password
    never matched its initialized volume. DB-less config-driven routing is
    the durable fix: no DATABASE_URL and no postgres dependency on the
    litellm service — the compose render proves the container's env."""
    doc = yaml.safe_load(DEV_COMPOSE.read_text(encoding="utf-8"))
    litellm = doc["services"]["litellm"]

    env = litellm.get("environment") or []
    env_names = {item.partition("=")[0] for item in env} if isinstance(env, list) else set(env)
    assert "DATABASE_URL" not in env_names
    depends = litellm.get("depends_on") or {}
    assert "postgres" not in depends

    # And every pool key the routes read reaches the container, defaulting to
    # empty so an unconfigured pool fails at the pool, not at `docker up`.
    rendered = _render(DEV_COMPOSE, _dev_required())
    for key in (
        "ZAI_CODE_PLAN_API_BASE",
        "ZAI_CODE_PLAN_API_KEY",
        "QWEN_TOKEN_PLAN_API_BASE",
        "QWEN_TOKEN_PLAN_API_KEY",
        "COMMANDCODE_API_BASE",
        "COMMANDCODE_API_KEY",
    ):
        assert rendered["litellm"].get(key) == "", key

    # The gateway-keys variable is secret-shaped, so compose hands it over
    # optional-and-empty (#367) and the consumer parses the JSON: the raw
    # rendered value stays "" (an empty-string default fed to hive's dict
    # Settings field once failed Settings construction at boot via
    # json.loads(""), and a non-empty default failed
    # scripts/check-compose-secrets.py -- the two halves of that sandwich).
    assert rendered["hive-conductor"].get("MAISTRO_PROVIDER_GATEWAY_KEYS") == ""
    # The engine loads config/maistro.yaml and registers per-pool credentials
    # from the same variable through its config loader.
    assert rendered["maistro-server"].get("MAISTRO_PROVIDER_GATEWAY_KEYS") == ""
    # An operator-set value passes through to both consumers verbatim.
    operator_env = {
        **_dev_required(),
        "MAISTRO_PROVIDER_GATEWAY_KEYS": '{"litellm-gateway:zai": "sk-zai-pool"}',
    }
    armed = _render(DEV_COMPOSE, operator_env)
    for service in ("maistro-server", "hive-conductor"):
        assert (
            armed[service]["MAISTRO_PROVIDER_GATEWAY_KEYS"]
            == '{"litellm-gateway:zai": "sk-zai-pool"}'
        ), service
    # And the rendered raw string is exactly what the consumer parser accepts.
    from config import parse_provider_gateway_keys

    assert (
        parse_provider_gateway_keys(rendered["hive-conductor"]["MAISTRO_PROVIDER_GATEWAY_KEYS"])
        == {}
    )


def _dev_required() -> dict[str, str]:
    return {
        "API_KEYS": "x",
        "ADMIN_API_KEYS": "[]",
        "DB_PASSWORD": "x",
        "LANGFUSE_NEXTAUTH_SECRET": "x",
        "LANGFUSE_SALT": "x",
        "LITELLM_MASTER_KEY": "bundled-master",
        "MAISTRO_ROUTER_API_KEY": "x",
        "ROUTER_API_KEY": "x",
        "TASK_DELEGATION_KEY": "x",
    }


def _render(path: Path, env: dict[str, str]) -> dict[str, dict[str, str]]:
    from tests._compose_render import _render as compose_render

    return compose_render(path, env)


# --- AC3: the catalog ships, loads, and routes by tier with fallbacks -------


def _registry_models() -> dict:
    models, _ = load_provider_config(PROVIDERS_CONFIG)
    return {m.name: m for m in models}


def test_the_shipped_catalog_loads_and_covers_the_fleet_families() -> None:
    models = _registry_models()

    for env_prefix, model_names in FLEET_POOLS.items():
        for name in model_names:
            assert name in models, (env_prefix, name)


def test_catalog_tiers_match_the_issue_pinned_mapping() -> None:
    models = _registry_models()

    for tier, names in TIER_MEMBERS.items():
        for name in names:
            assert models[name].tier == tier, (name, models[name].tier)


def test_fallback_chains_stay_within_a_family_and_resolve() -> None:
    """Per-family chains (#2614): a family escalates inside its own pool
    before tier selection reroutes new invocations elsewhere; every chain
    member must exist in the catalog (a dangling name would dead-end)."""
    import asyncio

    registry = load_provider_registry(PROVIDERS_CONFIG)
    router = CostAwareRouter(registry)
    models = _registry_models()
    families: dict[str, set[str]] = {}
    for name in models:
        family = name.split("/", 1)[0]
        families.setdefault(family, set()).add(name)

    for name in models:
        chain = asyncio.run(router.fallback_chain(name))
        chain_names = [m.name for m in chain]
        assert chain_names[0] == name
        family = families[name.split("/", 1)[0]]
        assert set(chain_names) <= family, (name, chain_names)


def test_router_walks_the_chain_when_the_preferred_model_is_out() -> None:
    """ADR-038 outage seam: mark the whole fast tier unavailable and tier
    selection must land on the next available candidate, not refuse."""
    import asyncio

    from maistro.providers.errors import NoEligibleModelError

    registry = load_provider_registry(PROVIDERS_CONFIG)
    router = CostAwareRouter(registry)

    selected = asyncio.run(router.select(RoutingTask(), RouterBudget()))
    assert selected.tier == "fast"  # lowest-latency candidates first

    for name in TIER_MEMBERS["fast"]:
        registry.mark_unavailable(name)
    selected = asyncio.run(router.select(RoutingTask(), RouterBudget()))
    assert selected.name not in TIER_MEMBERS["fast"]

    for name in TIER_MEMBERS["balanced"]:
        registry.mark_unavailable(name)
    selected = asyncio.run(router.select(RoutingTask(), RouterBudget()))
    assert selected.tier == "powerful"

    for available in asyncio.run(registry.list_models()):
        registry.mark_unavailable(available.name)
    try:
        asyncio.run(router.select(RoutingTask(), RouterBudget()))
        raise AssertionError("selection succeeded with the whole fleet unavailable")
    except NoEligibleModelError:
        pass


# --- AC4: quota allocations ship from the plan's declared numbers -----------


def test_qwen_plan_allocation_is_shipped_and_parses() -> None:
    allocations = load_quota_allocations(PROVIDERS_CONFIG)

    assert len(allocations) == 1
    spec = allocations[0]
    assert spec.provider == "qwen"
    assert spec.plan == "token-plan-individual"
    assert spec.credits_limit == 45_000
    assert spec.concurrency_cap == 3
    assert spec.discount_window == "22:00-08:00"
    assert spec.discount_timezone == "Asia/Shanghai"


@pytest.mark.parametrize(
    ("window", "timezone"),
    [
        ("2200-0800", "Asia/Shanghai"),  # missing colons
        ("22:00", "Asia/Shanghai"),  # not a range
        ("25:00-08:00", "Asia/Shanghai"),  # out-of-range hour
        ("22:00-08:00", ""),  # window without its timezone
    ],
)
def test_malformed_discount_windows_are_rejected_at_parse_time(window: str, timezone: str) -> None:
    with pytest.raises(ProviderConfigError, match=r"discount_window|discount_timezone"):
        QuotaAllocationSpec(
            provider="qwen",
            plan="token-plan-individual",
            credits_limit=45_000,
            discount_window=window,
            discount_timezone=timezone,
        )


# --- the two shipped config files agree with each other --------------------


def test_shipped_maistro_yaml_points_the_engine_at_the_catalog() -> None:
    doc = yaml.safe_load(MAISTRO_CONFIG.read_text(encoding="utf-8"))

    assert doc["provider_config_path"] == "config/providers.yaml"
    # And the file the path names is the catalog these tests assert on.
    assert PROVIDERS_CONFIG.exists()


def test_shipped_fleet_bindings_name_catalog_models_and_pool_refs() -> None:
    """The dormant fleet rows (#2614) are the per-family provisioning: each
    pins a model the shipped catalog actually registers, carries its pool in
    config, and names its own pool's credential ref — shipped disabled so the
    bundled stack stays fail-closed until an operator arms it."""
    doc = yaml.safe_load(MAISTRO_CONFIG.read_text(encoding="utf-8"))
    models = _registry_models()
    pool_refs = {
        "glm": "litellm-gateway:zai",
        "qwen": "litellm-gateway:qwen",
        "commandcode": "litellm-gateway:commandcode",
    }

    bindings = doc["model_bindings"]
    by_family = {binding["config"]["family"]: binding for binding in bindings}
    assert set(by_family) == {"glm", "qwen", "commandcode"}

    for family, binding in by_family.items():
        assert binding["disabled"] is True, family  # dormant by default
        assert binding["provider_name"] in models, (family, binding["provider_name"])
        assert binding["credential_refs"] == [pool_refs[family]], family
        assert binding["config"]["pool"], family
