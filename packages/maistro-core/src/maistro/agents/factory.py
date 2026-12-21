"""Agent factory: seed from filesystem, load from database.

Boot sequence:
  1. If SQLAlchemy engine provided and agents exist in DB: load from DB.
  2. If not: seed from agents/ directory -> persist to DB (if available).
  3. InMemory mode (no DB): always seeds from filesystem.

The agents/ directory is SEED DATA for first boot. After seeding, the database
is the source of truth. CRUD via API, not filesystem edits.

GitAgent format on disk:
  agents/
  ├── PREAMBLE.md          # Shared system preamble (prepended to all souls)
  ├── arbiter/
  │   ├── agent.yaml       # Identity manifest
  │   ├── SOUL.md          # System prompt
  │   └── RULES.md         # Hard constraints (optional)
  └── ...
"""

from __future__ import annotations

import inspect
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from sqlalchemy.exc import SQLAlchemyError

from maistro.agents.base import Agent
from maistro.agents.strategies.direct import DirectStrategy
from maistro.agents.wallet_spawn import scope_agent_coin_ledger
from maistro.runs.task_kinds import DIRECT_SUBMISSION_AGENT, GOAL_RECONCILIATION_AGENT
from maistro.types.agent import AgentIdentity
from maistro.types.errors import ConfigError

if TYPE_CHECKING:
    from maistro.capabilities.admitted_model import AdmittedModelCalls
    from maistro.protocols.coins import CoinLedger

logger = logging.getLogger("maistro.agents.factory")

_STRATEGY_REGISTRY: dict[str, Any] = {
    "direct": DirectStrategy,
}


async def _upsert_agent_soul(
    prompt_manager: Any,
    name: str,
    content: str,
    *,
    label: str = "production",
) -> list[Any] | None:
    """Upsert a soul prompt, recording a structured diff when production content changes.

    Roots ``maistro.prompts.diff.compute_diff`` on the agent factory seed/load
    path (ADR-060-shaped prompt compare; disposition root).
    """
    from maistro.prompts.diff import compute_diff

    previous = ""
    getter = getattr(prompt_manager, "get", None)
    if callable(getter):
        fetched = getter(name, label=label)
        if inspect.isawaitable(fetched):
            fetched = await fetched
        previous = "" if fetched is None else str(fetched)
    diff: list[Any] | None = None
    if previous and previous != content:
        diff = compute_diff(
            previous,
            content,
            old_label=f"{name}@{label}",
            new_label="incoming",
        )
        adds = sum(1 for line in diff if line.op == "add")
        removes = sum(1 for line in diff if line.op == "remove")
        logger.info(
            "Prompt soul change for %s: +%d -%d lines (%d diff entries)",
            name,
            adds,
            removes,
            len(diff),
        )
    await prompt_manager.upsert(name, content, label=label)
    return diff


def register_strategy(name: str, cls: type) -> None:
    _STRATEGY_REGISTRY[name] = cls


def _load_preamble(agents_dir: Path) -> str:
    preamble_path = agents_dir / "PREAMBLE.md"
    if not preamble_path.is_file():
        raise ConfigError(
            f"agents directory {agents_dir} is missing required versioned PREAMBLE.md"
        )
    preamble = preamble_path.read_text(encoding="utf-8")
    if not preamble.strip():
        raise ConfigError(f"agents preamble {preamble_path} is empty")
    return preamble


_VAR_PATTERN = re.compile(r"\{\{(\w+)\}\}")

_PREAMBLE_DEFAULTS: dict[str, str] = {
    "agent_name": "Maistro Agent",
    "agent_description": "a specialist agent operating within the Maistro platform",
    "capabilities": (
        "You are a **text-based AI assistant**. You can:\n"
        "- Analyze, explain, summarize, compare, and reason about information\n"
        "- Generate and review code\n"
        "- Write professional and creative content\n"
        "- Answer factual questions\n"
        "- Execute **approved tools only** through the Sentinel-validated dispatch system\n"
        "- Remember context within a session and learn from corrections over time"
    ),
    "boundaries": (
        "These are platform limitations, not suggestions:\n"
        "- **No image generation or editing.** Route image requests to the Canvas agent.\n"
        "- **No audio, video, or multimedia.**\n"
        "- **No direct internet access.** Approved tools handle external data.\n"
        "- **No arbitrary code execution** outside Sentinel-approved tools.\n"
        "- **No file system access** outside the approved workspace.\n"
        "- **No cross-tenant data access.** You see only your org's data."
    ),
}


def _render_preamble(template: str, manifest: dict[str, Any]) -> str:
    variables = dict(_PREAMBLE_DEFAULTS)
    variables["agent_name"] = manifest.get("name", variables["agent_name"])
    variables["agent_description"] = manifest.get("description", variables["agent_description"])

    for key in ("capabilities", "boundaries"):
        if key in manifest:
            val = manifest[key]
            if isinstance(val, str):
                variables[key] = val.strip()

    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        return variables.get(var_name, "")

    return _VAR_PATTERN.sub(_replace, template)


def _parse_agent_dir(agent_dir: Path) -> tuple[dict[str, Any], str, str] | None:
    manifest_path = agent_dir / "agent.yaml"
    if not manifest_path.exists():
        return None

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or "name" not in manifest:
        logger.warning("Invalid agent.yaml in %s -- skipping", agent_dir)
        return None

    soul_file = manifest.get("soul", "SOUL.md")
    soul_path = agent_dir / soul_file
    soul = soul_path.read_text(encoding="utf-8") if soul_path.exists() else ""

    rules_path = agent_dir / "RULES.md"
    rules = rules_path.read_text(encoding="utf-8") if rules_path.exists() else ""

    return manifest, soul, rules


def _safe_tuple(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return () if not value else (value,)
    if isinstance(value, (list, tuple)):
        return tuple(
            item["name"] if isinstance(item, dict) and "name" in item else item for item in value
        )
    return ()


def _strict_str_tuple(value: Any, *, field: str, agent_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, (list, tuple)):
        msg = (
            f"agent '{agent_name}': field '{field}' has type "
            f"{type(value).__name__}; expected list of strings"
        )
        raise ConfigError(msg)
    bad = [item for item in value if not isinstance(item, str)]
    if bad:
        msg = (
            f"agent '{agent_name}': field '{field}' contains non-string entries "
            f"(types: {sorted({type(x).__name__ for x in bad})}); "
            f"expected list of strings"
        )
        raise ConfigError(msg)
    return tuple(value)


def _manifest_sub_agents(manifest: dict[str, Any], *, agent_name: str) -> tuple[str, ...]:
    """Read delegation from the deployment manifest schema.

    ``delegation.sub_agents`` is canonical. The old flat ``sub_agents`` key is
    accepted only as a compatibility input; if both forms are present they must
    agree so one manifest cannot describe two different rosters.
    """
    delegation = manifest.get("delegation")
    if delegation is None:
        nested: Any = None
    elif not isinstance(delegation, dict):
        raise ConfigError(
            f"agent '{agent_name}': field 'delegation' has type "
            f"{type(delegation).__name__}; expected mapping"
        )
    else:
        nested = delegation.get("sub_agents")

    flat = manifest.get("sub_agents")
    nested_values = _strict_str_tuple(nested, field="delegation.sub_agents", agent_name=agent_name)
    flat_values = _strict_str_tuple(flat, field="sub_agents", agent_name=agent_name)
    if nested is not None and flat is not None and nested_values != flat_values:
        raise ConfigError(
            f"agent '{agent_name}': delegation.sub_agents conflicts with legacy sub_agents"
        )
    return nested_values if nested is not None else flat_values


def _build_identity_from_manifest(manifest: dict[str, Any]) -> AgentIdentity:
    name = manifest["name"]
    reasoning = manifest.get("reasoning", {}) or {}
    return AgentIdentity(
        name=name,
        version=manifest.get("version", "1.0.0"),
        description=manifest.get("description", ""),
        soul_prompt_name=f"agent.{name}.soul",
        model=manifest.get("model", "auto"),
        model_fallbacks=_strict_str_tuple(
            manifest.get("model_fallbacks"), field="model_fallbacks", agent_name=name
        ),
        model_constraints=manifest.get("model_constraints", {}) or {},
        tools=_strict_str_tuple(manifest.get("tools"), field="tools", agent_name=name),
        skills=_strict_str_tuple(manifest.get("skills"), field="skills", agent_name=name),
        rules=_safe_tuple(manifest.get("rules")),
        sub_agents=_manifest_sub_agents(manifest, agent_name=name),
        trust_tier=manifest.get("trust_tier", "t2"),
        priority_tier=manifest.get("priority_tier", "P2"),
        max_tool_rounds=reasoning.get("max_subtasks", reasoning.get("max_rounds", 3)),
        reasoning_strategy=reasoning.get("strategy", "direct"),
        memory_config=manifest.get("memory", {}) or {},
        phases=_safe_tuple(reasoning.get("phases")),
    )


_DELEGATE_ROUTING_DEFAULTS: dict[str, str] = {
    "code": "artificer",
    "code_gen": "mason",
    "automation": "warden-at-arms",
    "search": "ranger",
    "creative": "scribe",
    "creative_image": "davinci",
    "story": "fabulist",
    "reasoning": "artificer",
}


def _build_delegate_strategy(identity: AgentIdentity) -> Any:
    from maistro.agents.strategies.delegate import DelegateStrategy

    if not identity.sub_agents:
        msg = (
            f"agent '{identity.name}': reasoning.strategy='delegate' requires a "
            f"non-empty 'sub_agents' list"
        )
        raise ConfigError(msg)
    available = set(identity.sub_agents)
    routing = {tt: agent for tt, agent in _DELEGATE_ROUTING_DEFAULTS.items() if agent in available}
    default_agent = "default" if "default" in available else identity.sub_agents[0]
    return DelegateStrategy(routing_table=routing, default_agent=default_agent)


def _build_strategy(identity: AgentIdentity) -> Any:
    strategy_name = identity.reasoning_strategy
    if strategy_name == "delegate":
        return _build_delegate_strategy(identity)
    strategy_cls = _STRATEGY_REGISTRY.get(strategy_name)
    if strategy_cls is None:
        logger.warning(
            "Unknown strategy '%s' for agent '%s' -- falling back to direct",
            strategy_name,
            identity.name,
        )
        return DirectStrategy()
    try:
        return strategy_cls()
    except TypeError as exc:
        msg = f"agent '{identity.name}': strategy '{strategy_name}' could not be constructed: {exc}"
        raise ConfigError(msg) from exc


def _register_custom_strategies() -> None:
    try:
        from maistro.agents.strategies.react import ReactStrategy

        register_strategy("react", ReactStrategy)
    except ImportError:
        pass

    try:
        from maistro.agents.strategies.delegate import DelegateStrategy

        register_strategy("delegate", DelegateStrategy)
    except ImportError:
        pass

    try:
        from maistro.agents.strategies.builders_learning import BuildersLearningStrategy

        register_strategy("builders_learning", BuildersLearningStrategy)
    except ImportError:
        pass

    try:
        from maistro.agents.strategies.plan_execute import PlanExecuteStrategy

        register_strategy("plan_execute", PlanExecuteStrategy)
    except ImportError:
        pass

    try:
        from maistro.agents.artificer.strategy import ArtificerStrategy

        register_strategy("artificer", ArtificerStrategy)
    except ImportError:
        pass


def _instantiate(identity: AgentIdentity, *, agent_resolver: Any = None, **deps: Any) -> Agent:
    strategy = _build_strategy(identity)
    tool_executor = deps.pop("tool_executor", None)
    coin_ledger = deps.get("coin_ledger")
    if coin_ledger is not None:
        # Wallet economy (#2889 slice 2): a subagent identity sees only the
        # wallet of the principal it names; identities that name none — every
        # roster root and maistro — keep the raw ledger. A half grant (money
        # axis without the identity axis, or the reverse) is refused here,
        # before the agent ever runs.
        deps["coin_ledger"] = scope_agent_coin_ledger(coin_ledger, identity)
    return Agent(
        identity=identity,
        strategy=strategy,
        tool_executor=tool_executor if identity.tools else None,
        agent_resolver=agent_resolver,
        **deps,
    )


def _register_delegation_capabilities(agents: dict[str, Agent], a2a_delegator: Any | None) -> None:
    """Project the loaded roster's allow-lists into the wired A2A receipt service.

    ``A2ADelegator`` deliberately remains the receipt/transport registry; the
    AgentIdentity is the configuration authority for who may delegate. Keeping
    this projection at the one roster construction seam makes both filesystem
    and database boot paths agree without creating a second agent registry.
    """
    if a2a_delegator is None:
        return
    register = getattr(a2a_delegator, "register_agent_capability", None)
    if not callable(register):
        raise ConfigError("configured A2A delegator cannot register agent capabilities")
    system_senders = (DIRECT_SUBMISSION_AGENT, GOAL_RECONCILIATION_AGENT)
    for sender in system_senders:
        if sender in agents:
            raise ConfigError(f"agent roster uses reserved delegation principal {sender!r}")
    for name, agent in agents.items():
        register(name, list(agent.identity.sub_agents))
    # Use the same roster boundary for task/chat and Goal pursuit Runs.
    if agents:
        for sender in system_senders:
            register(sender, list(agents))


def instantiate_agent(identity: AgentIdentity, *, agent_resolver: Any = None, **deps: Any) -> Agent:
    """Build one runtime Agent from a ready identity -- the factory's single
    construction path, without the filesystem walk.

    ``create_agents`` seeds a roster from manifests; materialization paths that
    already HOLD a definition (hive-conductor's agent materialization service
    turning a stored definition into a dispatchable runtime agent, #840) need
    the same construction -- strategy resolution through the registry and the
    tool-executor wiring rule -- rather than a second one that drifts. Strategy
    registration is ensured here so a caller outside the seeding flow resolves
    strategies exactly as a full factory run would.
    """
    _register_custom_strategies()
    return _instantiate(identity, agent_resolver=agent_resolver, **deps)


def _build_persist_registry(sa_engine: Any) -> Any:
    """Construct a ``PgAgentRegistry`` for write-back, or ``None`` if unavailable."""
    if not sa_engine:
        return None
    try:
        from maistro.persistence.pg_agents import PgAgentRegistry

        return PgAgentRegistry(sa_engine)
    except Exception as _exc:
        logger.warning(
            "error_swallowed file=%s line=%d: %s",
            "packages/maistro-core/src/maistro/agents/factory.py",
            374,
            _exc,
        )
        return None


async def _load_agents_from_db(
    sa_engine: Any,
    prompt_manager: Any,
    deps: dict[str, Any],
) -> dict[str, Agent] | None:
    """Load active agents from the Postgres registry. Returns the agent map, or
    ``None`` to signal the caller should fall back to the filesystem (no agents
    in DB, or a load failure)."""
    try:
        from maistro.persistence.pg_agents import PgAgentRegistry

        registry = PgAgentRegistry(sa_engine)
        if await registry.count() <= 0:
            return None
        identities = await registry.list_active()
        souls = await registry.souls()
        agents: dict[str, Agent] = {}
        for identity in identities:
            await _upsert_agent_soul(
                prompt_manager,
                f"agent.{identity.name}.soul",
                souls.get(identity.name, ""),
                label="production",
            )
            agents[identity.name] = _instantiate(identity, agent_resolver=agents.get, **{**deps})
        logger.info("Loaded %d agents from database", len(agents))
        return agents
    except Exception:
        logger.warning("Failed to load agents from DB -- falling back to filesystem", exc_info=True)
        return None


def _builtin_agent_row(identity: Any, full_soul: str, rules: str) -> dict[str, Any]:
    """The registry row for a built-in agent, keyed by the columns it declares.

    `PgAgentRegistry.upsert` takes ``AgentIdentity | Mapping``, and a mapping is
    what this needs: the identity alone carries no soul (that lives in the
    prompt store) and its ``rules`` are the manifest's, not the rendered file.

    This used to construct ``maistro.models.agent.AgentRecord``. That module
    exists nowhere -- not in `maistro-core`, not in the Conductor app, and it
    could not have been contributed from outside `maistro-core` in any case,
    because `maistro` is a regular package rather than a namespace one. So the
    function raised `ModuleNotFoundError` on its first statement on every
    deployment and no built-in agent has ever reached the registry (#297).

    Two of that call's arguments are also gone: `agents` declares neither a
    `preamble` column nor an `org_id` one, and the registry's declared column
    set is the whole contract for what a row may name. `org_id=""` was not a
    scope value in any case -- an empty string is the absence of one.

    Not because org scope is forbidden here. Root decision 7 and ADR-068 put
    the soft axes `global -> org -> team -> user -> agent -> session` in
    maistro-core and keep only the hard `tenant` boundary in the importing
    product; the older "no org_id in core" shorthand conflated the two and is
    superseded (#386).
    """
    return {
        "name": identity.name,
        "version": identity.version,
        "description": identity.description,
        "soul": full_soul,
        "rules": rules,
        "reasoning_strategy": identity.reasoning_strategy,
        "model": identity.model,
        "model_fallbacks": list(identity.model_fallbacks),
        "model_constraints": dict(identity.model_constraints),
        "tools": list(identity.tools),
        "skills": list(identity.skills),
        "max_tool_rounds": identity.max_tool_rounds,
        "memory_config": dict(identity.memory_config),
        "trust_tier": identity.trust_tier,
        "priority_tier": identity.priority_tier,
        "provenance": "builtin",
        "active": True,
    }


async def _persist_agent_record(
    persist_registry: Any,
    identity: Any,
    full_soul: str,
    rules: str,
) -> None:
    """Write a built-in agent identity back to the Postgres registry.

    Tolerant of the database being unreachable, and of nothing else. A
    `SQLAlchemyError` here means the registry is down or the row was rejected,
    and seeding from the filesystem is still the right outcome -- the agents
    load, the write-back does not. Anything else is a defect in the row this
    module builds, and it is raised.

    The old handler was `except Exception` around an import that always failed,
    logged at WARNING as "Failed to persist agent ... to DB". That message is
    indistinguishable from a transient database problem, so a permanent,
    unconditional failure read as an occasional one for as long as it existed.
    """
    try:
        await persist_registry.upsert(_builtin_agent_row(identity, full_soul, rules))
    except SQLAlchemyError:
        logger.warning(
            "Agent '%s' loaded from the filesystem but was not written back to the "
            "registry: the database rejected or refused the upsert",
            identity.name,
            exc_info=True,
        )


async def _seed_agent_directory(
    agent_dir: Path,
    *,
    preamble: str,
    prompt_manager: Any,
    persist_registry: Any,
    deps: dict[str, Any],
    agents: dict[str, Agent],
) -> None:
    """Seed one agent directory into the roster, skipping unusable ones.

    A directory without a valid ``agent.yaml`` leaves no trace, matching the
    seed-data contract: the shipped roster is defined by manifests, not by
    directory presence. Everything else (prompt upsert, registry write-back,
    instantiation) is visible to the caller through ``agents``.
    """
    parsed = _parse_agent_dir(agent_dir)
    if parsed is None:
        return

    manifest, soul, rules = parsed
    identity = _build_identity_from_manifest(manifest)

    rendered_preamble = _render_preamble(preamble, manifest)
    full_soul = rendered_preamble + soul

    await _upsert_agent_soul(
        prompt_manager,
        f"agent.{identity.name}.soul",
        full_soul,
        label="production",
    )

    if persist_registry:
        await _persist_agent_record(persist_registry, identity, full_soul, rules)

    agents[identity.name] = _instantiate(identity, agent_resolver=agents.get, **{**deps})
    logger.info(
        "Seeded agent '%s' (strategy=%s, tools=%d, db=%s)",
        identity.name,
        identity.reasoning_strategy,
        len(identity.tools),
        persist_registry is not None,
    )


def _governed_llm_client(llm: Any, admitted_calls: AdmittedModelCalls | None) -> Any:
    """Reuse the configured runtime client or wrap its admitted-call authority.

    Standalone library callers may supply their own LLMClient explicitly. A
    production composition supplies its canonical AdmittedModelCalls, never
    an incomplete set of stores that silently falls back to a raw client.
    """
    if admitted_calls is None:
        return llm
    from maistro.capabilities.model_chat import GovernedLLMClient

    if isinstance(llm, GovernedLLMClient):
        if llm._calls is not admitted_calls:
            raise ConfigError("Agent client has different admitted model calls than the factory")
        return llm
    return GovernedLLMClient(admitted_calls)


async def create_agents(
    *,
    agents_dir: str | Path,
    prompt_manager: Any,
    llm: Any,
    context_builder: Any,
    warden: Any,
    sentinel: Any,
    learning_store: Any,
    context_assembly_policy: Any = None,
    learning_extractor: Any,
    outcome_store: Any,
    session_store: Any,
    quota_tracker: Any,
    tracer: Any,
    coin_ledger: CoinLedger | None = None,
    tool_executor: Any = None,
    sa_engine: Any = None,
    rca_extractor: Any = None,
    learning_promoter: Any = None,
    tool_registry: Any = None,
    a2a_delegator: Any = None,
    require_agents: bool = False,
    admitted_calls: AdmittedModelCalls | None = None,
    # Retained for call-site compatibility; admission is via admitted_calls.
    capability_effects: Any = None,
    provider_registry: Any = None,
    llm_router: Any = None,
    model_endpoint: Any = None,
    workspace_id: str = "default",
    project_id: str = "agent-runtime",
    audit_log: Any = None,
) -> dict[str, Agent]:
    del capability_effects, provider_registry, llm_router, model_endpoint, workspace_id, project_id
    _register_custom_strategies()

    llm = _governed_llm_client(llm, admitted_calls)

    deps = {
        "llm": llm,
        "context_builder": context_builder,
        "prompt_manager": prompt_manager,
        "warden": warden,
        "sentinel": sentinel,
        "learning_store": learning_store,
        "context_assembly_policy": context_assembly_policy,
        "learning_extractor": learning_extractor,
        "outcome_store": outcome_store,
        "session_store": session_store,
        "quota_tracker": quota_tracker,
        "coin_ledger": coin_ledger,
        "tracer": tracer,
        "tool_executor": tool_executor,
        "rca_extractor": rca_extractor,
        "learning_promoter": learning_promoter,
        "tool_registry": tool_registry,
        # #847: the canonical audit trail reaches the Agent so pre-Sentinel
        # tool denials leave scoped authorization evidence.
        "audit_log": audit_log,
    }

    if sa_engine:
        db_agents = await _load_agents_from_db(sa_engine, prompt_manager, deps)
        if db_agents is not None:
            _register_delegation_capabilities(db_agents, a2a_delegator)
            _wire_agent_runtime_extensions(
                db_agents, llm=llm, prompt_manager=prompt_manager, coin_ledger=coin_ledger
            )
            return db_agents

    agents_path = Path(agents_dir)
    if not agents_path.is_dir():
        if require_agents:
            raise ConfigError(f"required agents directory {agents_dir} was not found")
        logger.warning("Agents directory %s not found -- no agents loaded", agents_dir)
        return {}

    preamble = _load_preamble(agents_path)
    agents: dict[str, Agent] = {}

    persist_registry: Any = _build_persist_registry(sa_engine)

    for agent_dir in sorted(agents_path.iterdir()):
        if not agent_dir.is_dir():
            continue

        await _seed_agent_directory(
            agent_dir,
            preamble=preamble,
            prompt_manager=prompt_manager,
            persist_registry=persist_registry,
            deps=deps,
            agents=agents,
        )

    if not agents:
        if require_agents:
            raise ConfigError(f"required agents directory {agents_dir} contains no valid agents")
        logger.warning("No agents loaded from %s", agents_dir)

    _register_delegation_capabilities(agents, a2a_delegator)
    _wire_agent_runtime_extensions(
        agents, llm=llm, prompt_manager=prompt_manager, coin_ledger=coin_ledger
    )
    return agents


def _wire_agent_runtime_extensions(
    agents: dict[str, Agent],
    *,
    llm: Any,
    prompt_manager: Any,
    coin_ledger: Any = None,
) -> None:
    """Attach auditor/feedback/spawner/store/tournament onto the live roster (#2312)."""
    from maistro.agents.wiring import wire_agent_implementations

    wire_agent_implementations(
        agents, llm=llm, prompt_manager=prompt_manager, coin_ledger=coin_ledger
    )
