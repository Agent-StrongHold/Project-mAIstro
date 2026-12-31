"""Canonical execution adapter for Hive's legacy stored DAG shape.

The stored/UI DAG schemas predate canonical ``Graph`` definitions. This module
normalizes those definitions and hands all traversal, concurrency,
NodeRun/Attempt creation, failure folding, and terminal-state authority to
``run_durable_graph``. Only one-node compatibility behavior remains outside the
canonical executor.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from maistro.events.publisher import CanonicalEventPublisher
from maistro.graph.conditions import CONDITION_OPERATORS
from maistro.graph.definitions import Edge, Graph, Node
from maistro.graph.durable_runs import (
    RunStatus,
    poll_external_results,
    recover_queued_graph_runs,
    resume_due_graph_runs,
    run_durable_graph,
)
from maistro.graph.policies import resolve_max_cycles, resolve_node_timeout_s
from maistro.graph.types import DEFAULT_SYSTEM_PROMPTS, JSON_OUTPUT_SCHEMAS, AgentRole
from maistro.runs.model import TERMINAL_RUN_STATUSES, Run
from maistro.runs.recovery_events import CanonicalRecoveryEventSink
from maistro.runs.sources import DURABLE_GRAPH_FORK_SOURCE
from services.dag_agents import _container, require_graph_execution_spine
from services.dag_execution_scope import DagExecutionScope, DagWorkspaceSelectionError
from services.governed_model import dag_node_runtime
from services.legacy_dag_node import LegacyConductorNode, OnResponseHook
from services.node_metrics_store import record_run_completion
from services.scan_continuations import scan_continuation

logger = logging.getLogger(__name__)
_SCOUT_NODE_ID = "__hive_legacy_scout__"
_SCOUT_EDGE_ID = "__hive_legacy_scout_to_entry__"


def _host_principal_roles(user_id: str) -> tuple[str, ...]:
    """The acting user's host-assigned role, read from the user store.

    The node adapter's Sentinel permission gate is a role intersection over
    the deployment's fail-closed permission table (#1165), so the principal a
    node presents must carry the roles the host actually assigned -- resolved
    here, server-side, from the user record keyed by the authenticated user
    id. Never a request field: a caller-declared role would be exactly the
    request-declared authority #845 forbids. Unknown user (or a store that
    cannot be read) resolves to no roles, and the fail-closed gate denies --
    a standalone boot without a user store stays deny-by-default.
    """
    if not user_id:
        return ()
    try:
        from services import registration_policy

        role = registration_policy.host_user_role(user_id)
    except Exception:  # pragma: no cover - store unavailable in isolation
        return ()
    roles: list[str] = []
    if role:
        roles.append(str(role))
    # Every authenticated human carries the canonical base role, so the
    # shipped host tier record (armed for "user") applies to admins too
    # without widening the tier policy to every stored role (#845).
    if roles and "user" not in roles:
        roles.append("user")
    return tuple(roles)


def _raw_nodes(dag_data: Mapping[str, Any]) -> list[dict[str, Any]]:
    nodes = dag_data.get("nodes", [])
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("DAG has no nodes; refusing success-with-zero-work")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in nodes:
        if not isinstance(raw, Mapping):
            raise ValueError("DAG node must be an object")
        node = dict(raw)
        node_id = str(node.get("id") or "").strip()
        if not node_id:
            raise ValueError("DAG node is missing id")
        if node_id in seen:
            raise ValueError(f"duplicate DAG node id: {node_id!r}")
        seen.add(node_id)
        normalized.append(node)
    return normalized


def _edge_endpoints(raw: Mapping[str, Any]) -> tuple[str, Any]:
    """Normalize both shipped edge dialects.

    The CRUD route stores ``from_node``/``to_node`` while substrate-created
    workflows historically store ``source``/``target``. Both are product data,
    so convergence must read both without preserving two execution engines.
    """
    src = raw.get("from_node") if "from_node" in raw else raw.get("source")
    dst = raw.get("to_node") if "to_node" in raw else raw.get("target")
    return str(src or "").strip(), dst


def _raw_edges(dag_data: Mapping[str, Any], node_ids: set[str]) -> list[dict[str, Any]]:
    edges = dag_data.get("edges", [])
    if not isinstance(edges, list):
        raise ValueError("DAG edges must be a list")
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(edges):
        if not isinstance(raw, Mapping):
            raise ValueError("DAG edge must be an object")
        src, dst_value = _edge_endpoints(raw)
        # Evolution genomes historically use a null destination as a terminal
        # marker. It does not represent a dependency edge in the canonical DAG.
        if dst_value in (None, ""):
            continue
        dst = str(dst_value).strip()
        if src not in node_ids or dst not in node_ids:
            raise ValueError(
                f"edge {raw.get('id', index)!r} references node outside DAG: {src!r}->{dst!r}"
            )
        normalized.append(
            {
                **dict(raw),
                "id": str(raw.get("id") or f"{src}->{dst}"),
                "from_node": src,
                "to_node": dst,
            }
        )
    return normalized


def _entry_node(
    dag_data: Mapping[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> str:
    explicit = str(dag_data.get("entry_node") or "").strip()
    ids = {str(node["id"]) for node in nodes}
    if explicit:
        if explicit not in ids:
            raise ValueError(f"DAG entry node {explicit!r} does not exist")
        return explicit
    incoming = {str(edge["to_node"]) for edge in edges}
    roots = [str(node["id"]) for node in nodes if str(node["id"]) not in incoming]
    if len(roots) == 1:
        return roots[0]
    if not roots:
        # The cycle validator below will emit the more useful diagnosis.
        return str(nodes[0]["id"])
    raise ValueError(
        "DAG has multiple disconnected entry roots; choose one entry_node or connect the graph: "
        + ", ".join(roots)
    )


def _validate_acyclic_and_reachable(
    entry: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> None:
    adjacency: dict[str, list[str]] = {str(node["id"]): [] for node in nodes}
    indegree: dict[str, int] = dict.fromkeys(adjacency, 0)
    for edge in edges:
        src, dst = str(edge["from_node"]), str(edge["to_node"])
        adjacency[src].append(dst)
        indegree[dst] += 1

    queue = [node_id for node_id, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for target in adjacency[current]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if visited != len(nodes):
        raise ValueError("cyclic DAG rejected before execution")

    reachable = {entry}
    frontier = [entry]
    while frontier:
        current = frontier.pop()
        for target in adjacency[current]:
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    missing = sorted(set(adjacency) - reachable)
    if missing:
        raise ValueError(
            "DAG contains nodes unreachable from its entry node: " + ", ".join(missing)
        )


def _legacy_scout_node() -> dict[str, Any]:
    """Represent the old pre-entry Scout as ordinary canonical physical work."""
    return {
        "id": _SCOUT_NODE_ID,
        "name": "Scout",
        "role": AgentRole.SCOUT.value,
        "prompt": DEFAULT_SYSTEM_PROMPTS[AgentRole.SCOUT]
        + JSON_OUTPUT_SCHEMAS.get(AgentRole.SCOUT, ""),
        "config": {"execution_tier": "safe"},
        "compat_synthetic": "legacy_run_scout",
    }


def _execution_shape(
    dag_data: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Return validated nodes, dependency edges, and canonical entry.

    ``run_scout`` used to execute a Scout NodeRun before the configured entry.
    It is represented as a synthetic canonical node rather than being ignored
    or run out-of-band, so it gets the same Run/NodeRun/Attempt provenance as
    every other physical step.
    """
    nodes = _raw_nodes(dag_data)
    node_ids = {str(node["id"]) for node in nodes}
    if _SCOUT_NODE_ID in node_ids:
        raise ValueError(f"DAG node id {_SCOUT_NODE_ID!r} is reserved for run_scout compatibility")
    edges = _raw_edges(dag_data, node_ids)
    entry = _entry_node(dag_data, nodes, edges)
    _validate_acyclic_and_reachable(entry, nodes, edges)
    if not dag_data.get("run_scout"):
        return nodes, edges, entry

    scout = _legacy_scout_node()
    scout_edge = {
        "id": _SCOUT_EDGE_ID,
        "from_node": _SCOUT_NODE_ID,
        "to_node": entry,
        "condition": None,
        "compat_synthetic": "legacy_run_scout",
    }
    return [scout, *nodes], [scout_edge, *edges], _SCOUT_NODE_ID


def _canonical_condition(raw: Mapping[str, Any]) -> str | None:
    """Translate only syntactically canonical predicates; keep legacy labels as dependencies."""
    value = raw.get("condition")
    if value is None:
        return None
    condition = str(value).strip()
    if not condition:
        return None

    # The shipped wave runner ignored this field, and the legacy CRUD surface
    # accepted arbitrary human labels (for example ``if x``). Passing such a
    # label to the canonical evaluator silently makes the edge ineligible. A
    # condition becomes routing authority only when it is recognizably in the
    # canonical safe predicate dialect: one supported operator and a dotted
    # identifier path on the left. The original string remains provenance in
    # ``legacy_condition`` either way.
    for operator in CONDITION_OPERATORS:
        if operator not in condition:
            continue
        lhs_text, rhs_text = condition.split(operator, 1)
        lhs = lhs_text.strip()
        rhs = rhs_text.strip()
        if lhs and rhs and all(part.isidentifier() for part in lhs.split(".")):
            return condition
        return None
    return None


def _edge_metadata(raw: Mapping[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {"parallel": True, "legacy_dependency_edge": True}
    if raw.get("condition") not in (None, ""):
        metadata["legacy_condition"] = str(raw["condition"])
    if raw.get("compat_synthetic"):
        metadata["compat_synthetic"] = str(raw["compat_synthetic"])
    return metadata


def _cycle_budget_metadata(dag_data: Mapping[str, Any]) -> dict[str, Any]:
    """Translate the declared DAG cycle budget into canonical graph metadata.

    ``DAGFile.max_cycles`` used to be accepted everywhere and read nowhere; it
    now names the canonical frontier-wave budget the durable executor
    enforces (``maistro.graph.policies``) — the incumbent ``GraphConfig``
    cycle semantics. Both the declared and the effective value are recorded so
    a clamped out-of-policy value is visible, not silent. A DAG that declares
    nothing gets no budget key — the platform floors alone apply, exactly as
    for any other canonical Graph.
    """
    declared = dag_data.get("max_cycles")
    if declared is None:
        return {}
    return {
        "max_cycles_declared": declared,
        "max_cycles_effective": resolve_max_cycles(declared),
    }


def _node_budget(raw: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Lift a legacy node's declared timeout into canonical policy + provenance.

    ``config.timeout_s`` becomes ``Node.policies["timeout_s"]`` — the field the
    durable walker resolves into the Attempt's canonical ExecutionRuntime
    deadline. The declared value stays in metadata so a clamp is explainable;
    nodes that declare nothing keep the incumbent behavior untouched.
    """
    config = raw.get("config") if isinstance(raw.get("config"), Mapping) else {}
    declared = config.get("timeout_s") if config else None
    if declared is None:
        return {}, {}
    return (
        {"timeout_s": resolve_node_timeout_s(declared)},
        {"legacy_timeout_s_declared": declared},
    )


def graph_from_legacy_dag(
    dag_data: Mapping[str, Any], *, workspace_id: str, project_id: str
) -> Graph:
    """Translate one shipped legacy DAG into an immutable canonical Graph."""
    nodes, raw_edges, entry = _execution_shape(dag_data)

    graph_nodes = []
    for raw in nodes:
        policies, budget_metadata = _node_budget(raw)
        graph_nodes.append(
            Node(
                node_id=str(raw["id"]),
                node_type="hive.legacy_node",
                name=str(raw.get("name") or raw["id"]),
                policies=policies,
                metadata={
                    "role": str(raw.get("role") or "worker"),
                    "legacy_node": dict(raw),
                    **budget_metadata,
                    **(
                        {"compat_synthetic": str(raw["compat_synthetic"])}
                        if raw.get("compat_synthetic")
                        else {}
                    ),
                },
            )
        )
    graph_edges = [
        Edge(
            edge_id=str(raw["id"]),
            from_node=str(raw["from_node"]),
            to_node=str(raw["to_node"]),
            condition=_canonical_condition(raw),
            # Legacy edges are dependency edges. Marking each selected edge as
            # parallel preserves fan-out while the canonical executor owns the
            # frontier, concurrency cap, fan-in readiness, and terminal state.
            metadata=_edge_metadata(raw),
        )
        for raw in raw_edges
    ]
    graph_kwargs: dict[str, Any] = {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "name": str(dag_data.get("name") or "Unnamed DAG"),
        "description": str(dag_data.get("description") or ""),
        "nodes": graph_nodes,
        "edges": graph_edges,
        "metadata": {
            "entry_node": entry,
            "source": "hive_legacy_dag",
            "legacy_dag_id": str(dag_data.get("id") or ""),
            "legacy_run_scout": bool(dag_data.get("run_scout")),
            **_cycle_budget_metadata(dag_data),
        },
    }
    legacy_id = str(dag_data.get("id") or "").strip()
    if legacy_id:
        graph_kwargs["graph_id"] = legacy_id
    return Graph(**graph_kwargs)


async def resolve_execution_scope(
    dag_data: Mapping[str, Any],
    *,
    scope: DagExecutionScope | None = None,
    workspace_id: str | None = None,
    project_id: str | None = None,
) -> tuple[str, str]:
    """Resolve the Workspace/Project a legacy-DAG execution will be admitted into.

    The projection writers that open a run's history BEFORE the execution
    produces its canonical Run (the chat workflow tool) must record the same
    scope the execution will resolve, so the projection row carries its
    canonical Workspace from birth instead of being patched after the fact
    (#1174). This is the resolver `execute_dag` itself uses -- a second call,
    never a second mapping.
    """
    resolved_workspace, resolved_project = await _scope(
        dag_data,
        scope=scope,
        workspace_id=workspace_id,
        project_id=project_id,
    )
    return resolved_workspace, resolved_project


async def _scope(
    dag_data: Mapping[str, Any],
    *,
    scope: DagExecutionScope | None,
    workspace_id: str | None,
    project_id: str | None,
) -> tuple[str, str]:
    del dag_data
    if scope is None:
        raise DagWorkspaceSelectionError("authorized DAG execution scope is required")
    if workspace_id is not None and workspace_id != scope.workspace_id:
        raise DagWorkspaceSelectionError("workspace_id does not match authorized scope")
    if project_id is not None and project_id != scope.project_id:
        raise DagWorkspaceSelectionError("project_id does not match authorized scope")
    return scope.workspace_id, scope.project_id


def _node_env(
    dag_data: Mapping[str, Any], *, user_id: str, user_credentials: Mapping[str, str] | None
) -> dict[str, str]:
    environment = {
        "LITELLM_API_BASE": os.environ.get("LITELLM_API_BASE", ""),
        "LITELLM_API_KEY": os.environ.get("LITELLM_API_KEY", ""),
        "CHAT_DEFAULT_MODEL": os.environ.get("CHAT_DEFAULT_MODEL", "gemini-3.5-flash"),
        "DAG_USER_ID": user_id,
        "DAG_ID": str(dag_data.get("id") or ""),
        "PATH": os.environ.get("PATH", ""),
    }
    for key, value in (user_credentials or {}).items():
        environment[f"USER_CRED_{key.upper()}"] = value
    return environment


def _resolver(
    raw_by_id: Mapping[str, dict[str, Any]],
    *,
    task_desc: str,
    node_env: dict[str, str],
    execution_mode: str,
    on_response: OnResponseHook | None,
    llm_builder: Callable[[OnResponseHook | None], Any] | None,
    effect_context: Any = None,
    governed_runtime: Any = None,
    progress: Any = None,
    sentinel: Any = None,
    host_mode: str | None = None,
    principal_roles: tuple[str, ...] = (),
):
    def resolve(node_id: str, _graph: Graph) -> LegacyConductorNode:
        try:
            raw = raw_by_id[node_id]
        except KeyError as exc:
            raise KeyError(f"legacy DAG node {node_id!r} is missing from adapter map") from exc
        return LegacyConductorNode(
            raw_node=raw,
            task_desc=task_desc,
            node_env=node_env,
            execution_mode=execution_mode,
            on_response=on_response,
            llm_builder=llm_builder,
            effect_context=effect_context,
            governed_runtime=governed_runtime,
            progress=progress,
            sentinel=sentinel,
            host_mode=host_mode,
            principal_roles=principal_roles,
        )

    return resolve


def _host_execution_authority(container: Any) -> tuple[Any, str | None]:
    """Pair the Sentinel with the host mode Sentinel actually produced.

    ``host_mode`` is a Sentinel verdict, never a default. A container that
    wires the canonical stores but no Sentinel yields ``(None, None)`` so
    node classification fails closed to sandbox (untrusted nodes block)
    instead of inheriting an authorized inline mode Sentinel never granted.
    """

    if container is None:
        # No container at all: standalone / test execution keeps the historical
        # inline floor. A container that wires canonical stores but no Sentinel
        # is the fail-closed case below.
        return None, "async"
    sentinel = getattr(container, "sentinel", None)
    if sentinel is not None:
        return sentinel, "async"
    # A container that carries the canonical stores but no Sentinel never
    # received host authorization: fail closed to (None, None) so node
    # classification lands on the sandbox floor instead of an unearned inline
    # mode. Containers without the spine (test doubles, partial fakes) keep
    # the compatibility inline floor.
    if (
        getattr(container, "run_store", None) is not None
        or getattr(container, "graph_run_store", None) is not None
    ):
        return None, None
    return None, "async"


def _recovery_resolver(run: Run):
    """Rebuild one legacy-node resolver entirely from durable canonical Run facts."""
    graph = run.graph.materialize()
    raw_by_id: dict[str, dict[str, Any]] = {}
    for node in graph.nodes:
        raw = node.metadata.get("legacy_node")
        if not isinstance(raw, Mapping):
            raise ValueError(
                f"Run {run.run_id!r} node {node.node_id!r} lacks durable legacy_node metadata"
            )
        raw_by_id[node.node_id] = dict(raw)

    execution_mode = str(run.provenance.get("execution_mode") or "autonomous")
    if execution_mode not in {"interactive", "autonomous"}:
        raise ValueError(f"Run {run.run_id!r} has invalid legacy execution_mode {execution_mode!r}")
    legacy_dag_id = str(graph.metadata.get("legacy_dag_id") or graph.graph_id)
    container = _container()
    sentinel, host_mode = _host_execution_authority(container)
    return _resolver(
        raw_by_id,
        task_desc=graph.description or graph.name,
        node_env=_node_env(
            {"id": legacy_dag_id},
            user_id=run.actor_principal_id or "",
            # Never persist request-time credential values into Run/Graph
            # provenance. The legacy adapter did not consume USER_CRED_* keys;
            # durable recovery reuses deployment credentials only.
            user_credentials=None,
        ),
        execution_mode=execution_mode,
        on_response=None,
        llm_builder=None,
        effect_context=(getattr(container, "capability_effects", None) if container else None),
        governed_runtime=dag_node_runtime(container),
        sentinel=sentinel,
        host_mode=host_mode,
        principal_roles=_host_principal_roles(run.actor_principal_id or ""),
    )


async def recover_stranded_dag_runs(*, limit: int = 100) -> int:
    """Recover legacy DAG Runs, including time-travel forks of those DAGs."""
    container = _container()
    if container is None or container.graph_run_store is None:
        return 0
    recovered = await recover_queued_graph_runs(
        store=container.graph_run_store,
        run_store=container.run_store,
        node_resolver_factory=_recovery_resolver,
        eligible=lambda run: run.provenance.get("admission_source") == "hive_legacy_dag",
        admission_source="hive_legacy_dag",
        events=_canonical_recovery_events(container),
        limit=limit,
        # Held across ticks: the scan is bounded per call, and only a tick
        # that resumes where the last stopped crosses a foreign-owned QUEUED
        # prefix longer than that bound (#1127).
        scan=scan_continuation("recover_queued_graph_runs", container.run_store),
    )
    # A time-travel fork of a legacy DAG is QUEUED with its own source (#3338).
    # The legacy resolver is the one that can execute those nodes.
    remaining = max(limit - recovered, 0)
    if remaining == 0:
        return recovered
    recovered += await recover_queued_graph_runs(
        store=container.graph_run_store,
        run_store=container.run_store,
        node_resolver_factory=_recovery_resolver,
        eligible=lambda run: (
            run.provenance.get("admission_source") == DURABLE_GRAPH_FORK_SOURCE
            and any(
                isinstance(node.metadata.get("legacy_node"), dict)
                for node in run.graph.materialize().nodes
            )
        ),
        admission_source=DURABLE_GRAPH_FORK_SOURCE,
        events=_canonical_recovery_events(container),
        limit=remaining,
        scan=scan_continuation("recover_queued_fork_runs", container.run_store),
    )
    return recovered


async def wake_due_dag_runs(*, limit: int = 100) -> int:
    """Wake elapsed legacy-DAG timed waits through the canonical resume seam.

    The timed half of #837/#913 reachability: a durable legacy-DAG
    continuation parked WAITING with an elapsed ``resume_at`` is resumed from
    its own persisted Run facts, by the same ownership rule the bootstrap
    half uses. The resolver is rebuilt per Run because which legacy node
    implementation may execute is durable Run metadata, not state this
    process holds. Crash dispositions reach the Container's canonical
    EventStore exactly as ``recover_abandoned_attempts`` reports them (#62).
    """
    container = _container()
    if container is None or container.graph_run_store is None:
        return 0

    # Completion polling is the cross-process counterpart to the in-process
    # A2A receipt callback. A successful poll queues the canonical parent, so
    # the normal queued recovery path consumes it without a second lifecycle.
    # Containers without delegation surfaces (and partial test doubles) have
    # nothing to poll, so the timed half proceeds on its own.
    guest_peers = getattr(container, "guest_peers", None)
    harness_adapters = getattr(container, "harness_adapters", None) or {}
    polled = 0
    if guest_peers is not None or harness_adapters:
        polled = await poll_external_results(
            store=container.graph_run_store,
            guest_peers=guest_peers,
            harness_adapters=harness_adapters,
            limit=limit,
            eligible=lambda run: run.provenance.get("admission_source") == "hive_legacy_dag",
        )
    recovered = 0
    if polled:
        recovered = await recover_queued_graph_runs(
            store=container.graph_run_store,
            run_store=container.run_store,
            node_resolver_factory=_recovery_resolver,
            eligible=lambda run: run.provenance.get("admission_source") == "hive_legacy_dag",
            admission_source="hive_legacy_dag",
            events=_canonical_recovery_events(container),
            limit=limit,
        )
    resumed = await resume_due_graph_runs(
        store=container.graph_run_store,
        run_store=container.run_store,
        node_resolver_factory=_recovery_resolver,
        eligible=lambda run: run.provenance.get("admission_source") == "hive_legacy_dag",
        events=_canonical_recovery_events(container),
        limit=limit,
        scan=scan_continuation("resume_due_graph_runs", container.graph_run_store),
    )
    return recovered + resumed


def _canonical_recovery_events(container: Any) -> CanonicalRecoveryEventSink:
    """Route recovery facts through the Container's canonical Event publisher.

    Persistence lands in the canonical EventStore first; the same publisher
    then projects each inserted Event onto the legacy ``EventBus``, so the
    durable-log bridge and configured triggers/subscribers keep firing on
    recovered and resumed runs exactly as the pre-canonical path did.
    """
    publisher = container.canonical_event_publisher
    if not isinstance(publisher, CanonicalEventPublisher):
        raise RuntimeError("canonical recovery Event publisher is not configured")
    return CanonicalRecoveryEventSink(container.run_store, publisher)


def _node_results(
    record: Any, raw_by_id: Mapping[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """The projected node results, under the shared #2465 disclosure policy.

    A failed node's ``response`` used to be its raw error text — the same
    evidence the top-level error policy exists to hide, leaking back in
    through the nested mapping (#2465). Projection applies
    ``safe_projection.node_failure_text`` here, once, so every transport that
    projects this mapping (HTTP receipt, websocket frames, SSE recorder)
    inherits the policy; the raw error remains on the canonical NodeRun for
    authorized inspection. Successful nodes' responses are the caller's own
    task output and cross verbatim.
    """
    from services.safe_projection import node_failure_text

    projected: dict[str, dict[str, Any]] = {}
    for node_run in record.node_runs:
        raw = raw_by_id.get(node_run.node_id, {})
        result = node_run.result if isinstance(node_run.result, Mapping) else {}
        success = node_run.status is RunStatus.COMPLETED
        response = (
            str(result.get("response") or "")
            if success
            else node_failure_text(result.get("response") or node_run.error)
        )
        projected[node_run.node_id] = {
            "role": str(result.get("role") or raw.get("role") or "worker"),
            "response": response,
            "success": success,
            "model": result.get("model") or raw.get("model"),
            **({"isolation": result.get("isolation")} if result.get("isolation") else {}),
        }
    return projected


def _project(record: Any, raw_by_id: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    status = record.run.status
    node_results = _node_results(record, raw_by_id)
    error = record.run.error
    if not error:
        error = next(
            (value["response"] for value in node_results.values() if not value["success"]),
            None,
        )
    return {
        "status": status.value,
        "run_id": record.run_id,
        # The canonical scope the Run was admitted into. The projection
        # mirrors it verbatim (#1174): Hive inspection authorizes a run at
        # the Workspace boundary the canonical Run already carries, so the
        # result says where it ran rather than leaving every reader to
        # re-derive -- or guess -- the mapping.
        "workspace_id": record.run.workspace_id,
        "project_id": record.run.project_id,
        "cycles": record.graph_state.cycle,
        # The cycle budget the Run was admitted under, when the DAG declared
        # one. Together with `cycles` and any budget error this explains a
        # stop without re-deriving the policy (#1184).
        **(
            {"max_cycles_effective": provenance["max_cycles_effective"]}
            if "max_cycles_effective"
            in (provenance := getattr(record.run, "provenance", None) or {})
            else {}
        ),
        "node_results": node_results,
        "annotations": dict(record.graph_state.blackboard_snapshot.get("node_annotations") or {}),
        **({"error": str(error)} if error else {}),
    }


async def execute_dag(
    dag_data: dict,
    *,
    user_id: str = "",
    user_credentials: dict[str, str] | None = None,
    execution_mode: str = "autonomous",
    on_response: OnResponseHook | None = None,
    on_event: Callable[[dict[str, Any]], Any] | None = None,
    workspace_id: str | None = None,
    project_id: str | None = None,
    llm_builder: Callable[[OnResponseHook | None], Any] | None = None,
    scope: DagExecutionScope | None = None,
    on_admitted: Callable[[str], Awaitable[Any]] | None = None,
) -> dict[str, Any]:
    """Run a shipped Hive DAG as one canonical durable Graph Run.

    ``on_event`` (#1183) is an optional live per-node progress sink: it is
    awaited with one event dict per node transition (``node_started`` /
    ``node_completed`` / ``node_failed``) carrying the executing NodeRun's
    canonical identity (``run_id``/``node_run_id``/``attempt_id``). It is a
    presentation seam only -- it can neither change traversal nor outcomes,
    and a raising sink is suppressed by the node adapter. Durable recovery
    never attaches one: there is no live stream to serve.

    ``on_admitted`` (#1332) is the admission seam for producers that opened a
    projection row under their own execution id before calling this: it is
    awaited exactly once with the admitted canonical Run id, after
    ``create_run`` and BEFORE ``run_durable_graph`` starts any physical work,
    so the producer can persist the projection -> canonical Run correlation
    while the execution is still cancellable rather than after it settles.
    Like ``on_event`` it is a presentation seam: a raising sink is suppressed
    and logged, because the canonical Run is already admitted at that point
    and aborting execution over a projection write would strand it QUEUED for
    recovery while the caller is told the DAG failed. Missing canonical authority
    refuses execution before admission, so the sink never fires and the
    projection row keeps its honest empty correlation.
    """
    if scope is None:
        # Keep the user parameter only as a consistency check for old callers;
        # it is never an authorization source.
        raise DagWorkspaceSelectionError("authorized DAG execution scope is required")
    if user_id and user_id != scope.user_id:
        raise DagWorkspaceSelectionError("user_id does not match authorized scope")
    user_id = scope.user_id
    resolved_workspace, resolved_project = await _scope(
        dag_data,
        scope=scope,
        workspace_id=workspace_id,
        project_id=project_id,
    )
    container = _container()
    require_graph_execution_spine(container)
    sentinel, host_mode = _host_execution_authority(container)
    canonical_run_store = container.run_store
    graph = graph_from_legacy_dag(
        dag_data,
        workspace_id=resolved_workspace,
        project_id=resolved_project,
    )
    execution_nodes, _, _ = _execution_shape(dag_data)
    raw_by_id = {str(raw["id"]): raw for raw in execution_nodes}
    task_desc = str(dag_data.get("description") or dag_data.get("name") or "")
    budget = _cycle_budget_metadata(dag_data)
    provenance = {
        "admission_source": "hive_legacy_dag",
        "legacy_dag_id": str(dag_data.get("id") or ""),
        "executor": "durable_graph",
        "execution_mode": execution_mode,
        # Effective budgets ride the Run provenance so "why did the work
        # stop" is answerable from the Run alone (#1184).
        **budget,
    }

    admitted = await canonical_run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=user_id or None,
        provenance=provenance,
    )
    admitted_run_id = admitted.run_id
    if on_admitted is not None:
        try:
            await on_admitted(admitted_run_id)
        except Exception:
            logger.warning(
                "dag_admission_sink_failed run_id=%s dag_id=%s",
                admitted_run_id,
                dag_data.get("id", ""),
                exc_info=True,
            )

    def _build_resolver() -> Any:
        # Effects and traversal use the same Container captured before admission.
        return _resolver(
            raw_by_id,
            task_desc=task_desc,
            node_env=_node_env(
                dag_data,
                user_id=user_id,
                user_credentials=user_credentials,
            ),
            execution_mode=execution_mode,
            on_response=on_response,
            llm_builder=llm_builder,
            progress=on_event,
            effect_context=(getattr(container, "capability_effects", None) if container else None),
            governed_runtime=dag_node_runtime(container),
            sentinel=sentinel,
            host_mode=host_mode,
            principal_roles=_host_principal_roles(user_id),
        )

    record = await run_durable_graph(
        graph,
        store=container.graph_run_store,
        node_resolver=_build_resolver(),
        actor_principal_id=user_id or None,
        run_id=admitted_run_id,
        run_store=canonical_run_store,
        provenance=provenance,
    )
    if record.run.status in TERMINAL_RUN_STATUSES:
        try:
            record_run_completion(record)
        except Exception:
            logger.warning(
                "node_metrics_not_recorded run_id=%s dag_id=%s",
                record.run_id,
                dag_data.get("id", ""),
                exc_info=True,
            )
    return _project(record, raw_by_id)


def genome_to_dag(genome: Any) -> dict[str, Any]:
    nodes = [
        {
            "id": node.id,
            "name": f"{node.role}-{node.id[:6]}",
            "role": node.role,
            "model": node.model,
            "prompt": node.system_prompt,
            "strategy": node.strategy,
            "temperature": node.temperature,
            "max_tokens": node.max_tokens,
            "max_tool_rounds": node.max_tool_rounds,
        }
        for node in genome.topology.nodes
    ]
    edges = [
        {
            "id": edge.id,
            "from_node": edge.from_node,
            "to_node": edge.to_node,
            "condition": edge.condition,
        }
        for edge in genome.topology.edges
    ]
    return {
        "name": genome.name,
        "description": (
            f"Evolved pipeline (gen={genome.generation}, fitness={genome.fitness_score})"
        ),
        "nodes": nodes,
        "edges": edges,
        "entry_node": genome.topology.entry_node,
        "max_cycles": genome.topology.max_cycles,
        "run_scout": genome.topology.use_scout,
        "genome_id": genome.id,
        "evolved": True,
    }
