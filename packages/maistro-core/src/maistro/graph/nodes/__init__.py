"""Node catalog + registry.

Public surface:
  - :func:`register_node(cls)` — decorator + plain registration for node kinds
  - :func:`get_node(kind)` — fetch a node class by its `kind` identifier
  - :func:`compose_node(kind, authorities)` — construct a node from the
    authorities it declares, refusing when a required one is missing (#1193)
  - :func:`list_kinds()` — enumerate all registered kinds
  - :func:`catalog_json()` — serialize the catalog for the frontend palette
  - :func:`invoke_capability_effect()` — map governed capability approval into
    the canonical Graph pause/resume contract
  - :class:`Node`, :class:`BaseNode`, :class:`NodeContext`, :class:`NodeResult`
    (re-exported from :mod:`.base`)

Concrete node implementations import + register themselves at module import
time. Importing this package triggers the eager-import sweep so every kind
is available without callers having to discover modules manually.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from typing import Any, Final, TypeVar

from .base import (
    BaseNode,
    KindCategory,
    Node,
    NodeCompositionError,
    NodeContext,
    NodeResult,
    ReplaySemantics,
    now_utc,
    pause_until,
    register_pause_reason,
)
from .capability_effect import invoke_capability_effect

_REGISTRY: dict[str, type[BaseNode[Any, Any]]] = {}

#: The authorities a production resolver can hand to a node, by name. A node
#: declares which of these it needs (`BaseNode.required_authorities`) or uses
#: (`BaseNode.optional_authorities`); `register_node` refuses a declaration
#: naming anything else, so a typo cannot become a silently-missing
#: dependency (#1193, #1082).
AUTHORITY_NAMES: Final[frozenset[str]] = frozenset(
    {
        "harness_adapters",
        "usage_log",
        "a2a_delegator",
        "guest_peers",
        "run_store",
        "graph_run_store",
        "effect_context",
        "node_resolver",
        "provider_registry",
        "llm_router",
        # Container-owned capability slot registry (#2405): the reconstructible
        # infra.approval_gated_action node resolves its infra_action provider
        # through the live registry on resume instead of a serialized object.
        # Optional for every existing kind; the approval node requires it.
        "capability_registry",
        # Inbound A2A content policy and its audit trail (#1137): the delegate
        # node scans peer-controlled payloads at the canonical boundary and
        # records verdicts beside the canonical security audit log. Optional
        # everywhere; `scan_inbound` fails closed when the policy is absent.
        "warden",
        "audit_log",
        # Per-cycle discovery context (#1051): Workspace config, budgets and
        # fresh Persona/user-model/Goal notes, read at execution time so a
        # scheduled fire with no HTTP caller still runs a bounded, configured
        # cycle. Optional everywhere; the bare default provides nothing.
        "discovery_context",
        # Graph template store (#2827): `fusion.fan_out` resolves the
        # pack-driven lane graph template by `lane_graph_id`. Optional
        # everywhere; template-driven fan-out fails closed without it.
        "graph_template_store",
        # Domain services for graph hook steps (#94). The Container owns the
        # table and the composition root fills it; steps fail closed without one.
        "hook_services",
        # Reusable Subagent definitions and the task-agent authority record
        # (#3382). The node refuses to run without both.
        "subagent_definitions",
        "delegated_agents",
        # Governed tool handlers the Subagent node may call (#3382). Optional:
        # a missing handler fails the tool call closed.
        "subagent_tools",
    }
)

#: Bound to the *class object*, so a decorated subclass keeps its own
#: constructor signature instead of collapsing to the base class's.
NodeClassT = TypeVar("NodeClassT", bound=type[BaseNode[Any, Any]])


def register_node(node_cls: NodeClassT) -> NodeClassT:
    """Register a node class by its `kind` identifier. Usable as a decorator.

    Generic in the class it decorates, rather than
    `type[BaseNode[Any, Any]] -> type[BaseNode[Any, Any]]`. The widening form
    erased each subclass's own `__init__` for type checkers, so every
    dependency-injected construction in `build_node_resolver` was reported as
    `No parameter named "adapters"` / `"a2a_delegator"` -- three of pyright's
    baseline findings were exactly this, and #147 would have added three more
    by wiring one more node the same way. Fixing the decorator removes the
    cause rather than raising the baseline.

    Raises ``ValueError`` on:
      - kind collision (cannot register two classes with the same kind)
      - missing required ClassVars (kind, input_schema, output_schema)
    """
    kind = getattr(node_cls, "kind", "") or ""
    if not kind:
        raise ValueError(f"{node_cls.__name__} missing required `kind` ClassVar")
    for required in ("input_schema", "output_schema"):
        if not hasattr(node_cls, required):
            raise ValueError(f"{node_cls.__name__} missing required `{required}` ClassVar")
    if kind in _REGISTRY and _REGISTRY[kind] is not node_cls:
        raise ValueError(
            f"Node kind collision: {kind!r} already registered to "
            f"{_REGISTRY[kind].__name__}, refusing to overwrite with {node_cls.__name__}"
        )
    _validate_authority_declaration(node_cls)
    _REGISTRY[kind] = node_cls
    return node_cls


def _validate_authority_declaration(node_cls: type[BaseNode[Any, Any]]) -> None:
    """Refuse a dependency declaration the resolver could not honour.

    Checked at registration rather than at resolution so a wrong declaration
    fails the import that made it, not the first production Run that reaches
    the node.
    """
    parameters = inspect.signature(node_cls.__init__).parameters
    for label, declared in (
        ("required_authorities", node_cls.required_authorities),
        ("optional_authorities", node_cls.optional_authorities),
    ):
        for keyword, authority in declared.items():
            if authority not in AUTHORITY_NAMES:
                raise ValueError(
                    f"{node_cls.__name__}.{label} names unknown authority {authority!r}; "
                    f"known: {sorted(AUTHORITY_NAMES)}"
                )
            if keyword not in parameters:
                raise ValueError(
                    f"{node_cls.__name__}.{label} maps {keyword!r} to {authority!r}, "
                    f"but __init__ accepts no parameter named {keyword!r}"
                )


def compose_node(kind: str, authorities: Mapping[str, Any]) -> BaseNode[Any, Any]:
    """Construct a node kind from the authorities it declares (#1193).

    `authorities` maps `AUTHORITY_NAMES` entries to the Container-owned
    instances a resolver holds; `None` means "not wired". A required authority
    that is `None` raises `NodeCompositionError` before anything is
    constructed, so generic fallback construction — the constructor's own
    permissive default filling in for a missing Run store — is not reachable
    for a node that declared the store as required. Optional authorities are
    passed when present and left to the constructor's default otherwise.
    """
    node_cls = get_node(kind)
    missing = sorted(
        {name for name in node_cls.required_authorities.values() if authorities.get(name) is None}
    )
    if missing:
        raise NodeCompositionError(kind, missing=missing)
    kwargs: dict[str, Any] = {
        keyword: authorities[name] for keyword, name in node_cls.required_authorities.items()
    }
    for keyword, name in node_cls.optional_authorities.items():
        supplied = authorities.get(name)
        if supplied is not None:
            kwargs[keyword] = supplied
    return node_cls(**kwargs)


def get_node(kind: str) -> type[BaseNode[Any, Any]]:
    """Look up a node class by kind. Raises ``KeyError`` if not registered."""
    if kind not in _REGISTRY:
        raise KeyError(
            f"No node registered for kind={kind!r}. "
            f"Available: {sorted(_REGISTRY.keys())[:10]}{'...' if len(_REGISTRY) > 10 else ''}"
        )
    return _REGISTRY[kind]


def list_kinds() -> list[str]:
    """Sorted list of all registered node kinds."""
    return sorted(_REGISTRY.keys())


def catalog_json() -> list[dict[str, Any]]:
    """Catalog serialized for the frontend palette.

    One entry per registered kind, ordered by category then kind, with the
    metadata the DagBuilder UI needs to render a draggable tile + the schemas
    it uses to validate edge connections.
    """
    entries: list[dict[str, Any]] = []
    for kind in list_kinds():
        cls = _REGISTRY[kind]
        entries.append(
            {
                "kind": cls.kind,
                "kind_category": cls.kind_category,
                "display_name": cls.display_name or cls.kind,
                "description": cls.description or "",
                "cost_hint": cls.cost_hint,
                # Compatibility metadata is derived from the executable
                # replay contract; node classes have no second boolean policy.
                "replay_semantics": cls.replay_semantics.value,
                "idempotent": cls.replay_semantics.idempotent,
                "external_io": cls.external_io,
                "input_schema": _schema_summary(cls.input_schema),
                "output_schema": _schema_summary(cls.output_schema),
            }
        )
    entries.sort(key=lambda e: (e["kind_category"], e["kind"]))
    return entries


def _schema_summary(model_cls: type) -> dict[str, Any]:
    """Compact representation of a Pydantic schema for the frontend.

    Full JSON Schema is overkill for the palette tooltip; the UI only needs
    field name + type + required-ness for the wiring validator.
    """
    if not hasattr(model_cls, "model_fields"):
        return {"fields": []}
    fields = []
    for name, info in model_cls.model_fields.items():
        fields.append(
            {
                "name": name,
                "type": _annotation_str(info.annotation),
                "required": info.is_required(),
                "description": info.description or "",
            }
        )
    return {"name": model_cls.__name__, "fields": fields}


def _annotation_str(ann: Any) -> str:
    if ann is None:
        return "Any"
    name = getattr(ann, "__name__", None)
    if name:
        return str(name)
    return str(ann).replace("typing.", "")


def _import_node_modules() -> None:
    """Eagerly import every concrete node module so each self-registers.

    Done via ``importlib`` (not a top-level ``from . import ...``) because the
    concrete modules call :func:`register_node` at import time, so they must be
    imported only after this module's registry + ``register_node`` are defined.
    Keep this list flat + alphabetical so new kinds are obvious to add.
    """
    import importlib

    module_names = (
        "agent_delegate_remote",  # registers "agent.delegate_remote"
        "agent_spawn_harness",  # registers "agent.spawn_harness"
        "agent_subagent",  # registers "agent.subagent"
        "agent_synth_dag",  # registers "agent.synth_dag"
        "airtable_poll",  # registers "airtable.poll"
        "compliance_block",  # registers "compliance.block"
        "dashboard_append_section",  # registers "dashboard.append_section"
        "discovery_curate",  # registers "discovery.curate"
        "discovery_scout",  # registers "discovery.scout"
        "discovery_source_fetch",  # registers "discovery.source_fetch"
        "fusion_fan_out",  # registers "fusion.fan_out"
        "fusion_judge",  # registers "fusion.judge"
        "fusion_merge_back",  # registers "fusion.merge_back"
        "fusion_propose",  # registers "fusion.propose"
        "fusion_test_run",  # registers "fusion.test_run"
        "fusion_decide",  # registers "fusion.decide"
        "human_approve_draft",  # registers "human.approve_draft"
        "human_ask_question",  # registers "human.ask_question"
        "human_delegate_to_role",  # registers "human.delegate_to_role"
        "human_fence",  # registers "human.fence_decision"
        "human_review_and_edit",  # registers "human.review_and_edit"
        "infra_approval_action",  # registers "infra.approval_gated_action" (#2405)
        "jira_poll",  # registers "jira.poll"
        "jira_wait_for_subtasks",  # registers "jira.wait_for_subtasks"
        "llm_summarize",  # registers "llm.summarize"
        "rsi_quota_pace_trigger",  # registers "rsi.quota_pace_trigger"
        "transform_alias_keys",  # registers "transform.alias_keys"
        "transform_extract_field",  # registers "transform.extract_field"
        "transform_filter_by_type",  # registers "transform.filter_by_type"
        "transform_format_markdown",  # registers "transform.format_markdown"
    )
    for name in module_names:
        importlib.import_module(f"{__name__}.{name}")


_import_node_modules()

__all__ = [
    "AUTHORITY_NAMES",
    "BaseNode",
    "KindCategory",
    "Node",
    "NodeCompositionError",
    "NodeContext",
    "NodeResult",
    "ReplaySemantics",
    "catalog_json",
    "compose_node",
    "get_node",
    "invoke_capability_effect",
    "list_kinds",
    "now_utc",
    "pause_until",
    "register_node",
    "register_pause_reason",
]
