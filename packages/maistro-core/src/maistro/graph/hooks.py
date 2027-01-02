"""Graph hooks: named entry points bound to versioned GraphTemplates (#94).

A hook such as ``canvas.export`` names a unit of product work. Each Workspace
holds that hook's graph as a ``GraphTemplate`` in the canonical
``GraphTemplateStore``. Triggering a hook admits a canonical Run and executes
it through the durable Graph executor.

Improvements are stored as ``candidate`` versions and only run after an
audited promotion.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import BaseModel, ValidationError

from maistro.events.envelope import EventEnvelope, EventStore
from maistro.governance.promotion import PromotionApproval
from maistro.graph.definitions import Edge, Graph, GraphTemplate, Node
from maistro.graph.durable_runs import DurableRunRecord, DurableRunStore, run_durable_graph
from maistro.graph.durable_runs.launch import durable_graph_launch_provenance
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.hook_nodes import (
    HOOK_PROVENANCE_KEY,
    HOOK_REQUEST_KEY,
    HOOK_RESERVED_KEYS,
    HookNode,
    HookServiceUnavailable,
)
from maistro.graph.nodes import get_node, list_kinds
from maistro.graph.templates import (
    GraphTemplateConflict,
    GraphTemplateNotFound,
    GraphTemplateStore,
    promote_audited,
    require_template,
)
from maistro.runs.model import RunStatus
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.workspaces.agent_delegation.model import (
    ACTION_INSPECT_HOOK,
    ACTION_PREPARE_HOOK,
    ACTION_PROPOSE_HOOK,
)
from maistro.workspaces.authorization import (
    WorkspaceAction,
    WorkspaceAuthorizationDenied,
    WorkspaceAuthorizer,
)

if TYPE_CHECKING:
    from maistro.capabilities.binding_store import BindingStore
    from maistro.container import Container
    from maistro.projects.scope_store import ProjectScopeStore
    from maistro.runs.store import RunStore
    from maistro.workspaces.agent_delegation.capability import (
        CapabilityProof,
        SignedCapabilityLink,
        TrustedUserRoots,
    )
    from maistro.workspaces.agent_delegation.model import WorkshopAgentGrant
    from maistro.workspaces.agent_delegation.store import WorkshopAgentGrantStore
    from maistro.workspaces.store import WorkspaceStore

_HOOK_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
HOOK_METADATA_KEY = "graph_hook"
MAX_HOOK_NODES = 32
_BINDING_PARAMETER_KEYS = ("binding_id", "binding_ids")


class HookError(Exception):
    """Base class for graph hook refusals."""


class HookNotFound(HookError, LookupError):
    """No hook is registered under that name."""


class HookInputInvalid(HookError, ValueError):
    """The trigger input does not satisfy the hook's input contract."""


class HookCandidateInvalid(HookError, ValueError):
    """A hook graph violates the hook's contract."""


class HookScopeDenied(HookError, PermissionError):
    """The requested Project is outside the Workspace."""


class HookUnavailable(HookError, RuntimeError):
    """The runtime lacks a store graph hooks need."""


def hook_template_id(workspace_id: str, hook_name: str) -> str:
    """Deterministic, collision-free template id for one Workspace's hook.

    Each part is percent-encoded with ``/`` escaped, so the separator can only
    appear between the parts and distinct pairs never share an id.
    """
    if not workspace_id.strip():
        raise ValueError("workspace_id must be a non-empty string")
    return f"hook/{quote(workspace_id, safe='')}/{quote(hook_name, safe='')}"


@dataclass(frozen=True)
class HookCaller:
    """The authorized caller of one hook operation."""

    workspace_id: str
    project_id: str
    #: Whose authority applies: the user, or the agent's granting principal.
    owner_principal_id: str
    acting_principal_id: str
    delegated: bool = False


HookPrepare = Callable[[HookCaller, Any], Awaitable[BaseModel]]


@dataclass(frozen=True)
class HookProofRequest:
    """One operation a delegated agent is asked to sign (ADR-122826-8b40).

    ``subject`` is a copy of exactly what ``request_digest`` covers, so the
    signer can inspect it and decline by raising.
    """

    action: str
    hook: str
    workspace_id: str
    project_id: str
    agent_principal_id: str
    grant_id: str
    request_digest: str
    subject: Mapping[str, Any]

    def sign(
        self, signer: Callable[[bytes], bytes], chain: Sequence[SignedCapabilityLink]
    ) -> CapabilityProof:
        """Sign a fresh single-use proof for this request."""
        from maistro.workspaces.agent_delegation.capability import build_capability_proof

        return build_capability_proof(
            signer,
            chain,
            action=self.action,
            project_id=self.project_id,
            request_digest=self.request_digest,
        )


type HookProofProvider = Callable[[HookProofRequest], Awaitable[CapabilityProof]]


@dataclass(frozen=True)
class HookDelegate:
    """A Workshop Agent acting under signed proofs minted by ``prove``.

    M1 product-local projection: Agent
    """

    agent_principal_id: str
    prove: HookProofProvider


@dataclass(frozen=True)
class _Authority:
    caller: HookCaller
    grant: WorkshopAgentGrant | None = None
    delegate: HookDelegate | None = None
    chain: tuple[dict[str, object], ...] = ()


@dataclass(frozen=True)
class HookDefinition:
    """The contract of one hook.

    ``input_model`` is the typed input contract. ``terminal_kinds`` are the
    node kinds that may end the graph, and ``required_outputs`` are the fields
    each of them must produce. ``prepare`` may authorize and pin the input
    before a Run is admitted.
    """

    name: str
    input_model: type[BaseModel]
    nodes: tuple[Node, ...]
    terminal_kinds: frozenset[str]
    edges: tuple[Edge, ...] = ()
    required_outputs: frozenset[str] = frozenset()
    capabilities: frozenset[str] = frozenset()
    allowed_kinds: frozenset[str] | None = None
    description: str = ""
    prepare: HookPrepare | None = None

    def __post_init__(self) -> None:
        if not _HOOK_NAME.fullmatch(self.name):
            raise ValueError(f"hook name {self.name!r} must be a dotted lowercase name")
        if not self.nodes:
            raise ValueError(f"hook {self.name!r} needs at least one default node")
        if not self.terminal_kinds:
            raise ValueError(f"hook {self.name!r} needs a terminal node kind")


@dataclass(frozen=True)
class HookResult:
    """The outcome of one hook trigger."""

    hook: str
    run_id: str
    status: RunStatus
    template_id: str
    template_version: int
    output: dict[str, Any] | None
    error: str | None = None
    failure: dict[str, Any] = field(default_factory=dict)
    #: Whose authority the Run was admitted under.
    owner_principal_id: str = ""


@dataclass(frozen=True)
class HookAdmission:
    """A hook Run admitted as QUEUED and not yet executed."""

    hook: str
    run_id: str
    graph: Graph
    launch: dict[str, Any]
    definition: HookDefinition
    template: GraphTemplate
    owner_principal_id: str


@dataclass(frozen=True)
class HookView:
    """A hook's active graph and every stored version."""

    definition: HookDefinition
    active: GraphTemplate
    versions: tuple[GraphTemplate, ...]


class HookPromotionAudit:
    """Template promotion audit sink over the canonical EventStore."""

    def __init__(
        self,
        events: EventStore,
        *,
        workspace_id: str,
        hook: str,
        approval: PromotionApproval,
    ) -> None:
        self._events = events
        self._workspace_id = workspace_id
        self._hook = hook
        self._approval = approval

    async def record(self, event: str, template_id: str, version: int) -> None:
        await self._events.append(
            EventEnvelope(
                type=f"graph_hook.{event}",
                workspace_id=self._workspace_id,
                correlation_id=template_id,
                source="maistro.graph.hooks",
                actor_id=self._approval.approver,
                payload={
                    "hook": self._hook,
                    "template_id": template_id,
                    "version": version,
                    "approver": self._approval.approver,
                    "authority": self._approval.effective_authority,
                    "reason": self._approval.reason,
                    "policy_id": self._approval.policy_id,
                },
            )
        )


def _json_object(value: object) -> dict[str, Any] | None:
    thawed = thaw_json_value(value)
    return dict(thawed) if isinstance(thawed, Mapping) else None


def _failure_of(record: DurableRunRecord) -> dict[str, Any]:
    for attempt in reversed(record.attempts):
        result = _json_object(attempt.result) or {}
        metadata = _json_object(result.get("metadata")) or {}
        failure = _json_object(metadata.get("hook_failure"))
        if failure is not None:
            return failure
        if result.get("error_code"):
            return {"kind": str(result["error_code"])}
    return {}


def _hook_node(definition: HookDefinition, node: Node) -> type[HookNode]:
    if node.node_type not in list_kinds():
        raise HookCandidateInvalid(f"unknown node kind {node.node_type!r}")
    node_cls = get_node(node.node_type)
    if not issubclass(node_cls, HookNode):
        raise HookCandidateInvalid(
            f"node kind {node.node_type!r} does not carry the hook request forward"
        )
    if node_cls.hook_names and definition.name not in node_cls.hook_names:
        raise HookCandidateInvalid(
            f"node kind {node.node_type!r} cannot be used by hook {definition.name!r}"
        )
    if definition.allowed_kinds is not None and node.node_type not in definition.allowed_kinds:
        raise HookCandidateInvalid(
            f"node kind {node.node_type!r} is not allowed for hook {definition.name!r}"
        )
    unauthorized = node_cls.hook_capabilities - definition.capabilities
    if unauthorized:
        raise HookCandidateInvalid(
            f"node kind {node.node_type!r} uses unauthorized capabilities {sorted(unauthorized)}"
        )
    reserved = HOOK_RESERVED_KEYS & (node.parameters.keys() | node.inputs.keys())
    if reserved:
        raise HookCandidateInvalid(f"node {node.node_id!r} sets reserved inputs {sorted(reserved)}")
    _check_parameters(node_cls, node)
    return node_cls


def _check_parameters(node_cls: type[HookNode], node: Node) -> None:
    try:
        node_cls.check_parameters({**node.parameters, **node.inputs})
    except ValueError as exc:
        raise HookCandidateInvalid(f"invalid parameters for node {node.node_id!r}: {exc}") from exc


def _binding_refs(node: Node) -> list[str]:
    refs = list(node.binding_ids)
    for source in (node.parameters, node.inputs, node.permissions, node.policies, node.metadata):
        for key in _BINDING_PARAMETER_KEYS:
            value = source.get(key)
            if value is None:
                continue
            values = value if isinstance(value, list) else [value]
            refs.extend(str(item) for item in values)
    return refs


def _outgoing_edges(nodes: Sequence[Node], edges: Sequence[Edge]) -> dict[str, list[Edge]]:
    ids = [node.node_id for node in nodes]
    if not 1 <= len(ids) <= MAX_HOOK_NODES:
        raise HookCandidateInvalid(f"a hook graph needs between 1 and {MAX_HOOK_NODES} nodes")
    outgoing: dict[str, list[Edge]] = {node_id: [] for node_id in ids}
    if len(outgoing) != len(ids):
        raise HookCandidateInvalid("hook graph node ids must be unique")
    for edge in edges:
        if edge.from_node not in outgoing or edge.to_node not in outgoing:
            raise HookCandidateInvalid(f"edge {edge.edge_id!r} references a missing node")
        outgoing[edge.from_node].append(edge)
    return outgoing


def _check_topology(nodes: Sequence[Node], edges: Sequence[Edge]) -> list[Node]:
    """Return the leaf nodes of a single-entry, acyclic, fully reachable graph."""
    outgoing = _outgoing_edges(nodes, edges)
    targets = {edge.to_node for edge in edges}
    roots = [node_id for node_id in outgoing if node_id not in targets]
    if len(roots) != 1:
        raise HookCandidateInvalid("a hook graph needs exactly one entry node")
    reachable: set[str] = set()
    _walk_acyclic(roots[0], outgoing, set(), reachable)
    if reachable != set(outgoing):
        raise HookCandidateInvalid("every hook node must be reachable from the entry node")
    for node_id, leaving in outgoing.items():
        _require_fallback(node_id, leaving)
    return [node for node in nodes if not outgoing[node.node_id]]


def _require_fallback(node_id: str, leaving: list[Edge]) -> None:
    if leaving and not any(_is_fallback(edge) for edge in leaving):
        raise HookCandidateInvalid(f"node {node_id!r} has no unconditional successor")


def _is_fallback(edge: Edge) -> bool:
    return edge.condition is None and not edge.metadata.get("parallel")


def _walk_acyclic(
    node_id: str, outgoing: Mapping[str, list[Edge]], path: set[str], done: set[str]
) -> None:
    if node_id in path:
        raise HookCandidateInvalid("a hook graph cannot contain cycles")
    if node_id in done:
        return
    path.add(node_id)
    for edge in outgoing[node_id]:
        _walk_acyclic(edge.to_node, outgoing, path, done)
    path.discard(node_id)
    done.add(node_id)


def _check_terminal(definition: HookDefinition, node: Node) -> None:
    if node.node_type not in definition.terminal_kinds:
        raise HookCandidateInvalid(
            f"hook graph ends in {node.node_type!r}; expected one of "
            f"{sorted(definition.terminal_kinds)}"
        )
    produced = set(get_node(node.node_type).output_schema.model_fields)
    missing = definition.required_outputs - produced
    if missing:
        raise HookCandidateInvalid(
            f"terminal node {node.node_type!r} does not produce {sorted(missing)}"
        )


class GraphHooks:
    """Register, trigger, and improve graph hooks over the canonical stores."""

    def __init__(
        self,
        *,
        template_store: GraphTemplateStore,
        run_store: RunStore,
        graph_run_store: DurableRunStore,
        node_resolver: Callable[[str, Any], Any],
        workspace_store: WorkspaceStore,
        project_store: ProjectScopeStore,
        event_store: EventStore,
        binding_store: BindingStore,
        grant_store: WorkshopAgentGrantStore | None = None,
        trusted_user_roots: TrustedUserRoots | None = None,
        delegation_custody: Any = None,
    ) -> None:
        self._templates = template_store
        self._runs = run_store
        self._graph_runs = graph_run_store
        self._resolver = node_resolver
        self._authorizer = WorkspaceAuthorizer(workspace_store)
        self._projects = project_store
        self._events = event_store
        self._bindings = binding_store
        self._boundary = RunStoreBoundary(
            run_store,
            workspace_store,
            project_store,
            grant_store=grant_store,
            trusted_user_roots=trusted_user_roots,
            delegation_custody=delegation_custody,
        )
        self._definitions: dict[str, HookDefinition] = {}
        self._write_lock = asyncio.Lock()

    @classmethod
    async def from_container(
        cls,
        container: Container,
        *,
        trusted_user_roots: TrustedUserRoots | None = None,
        delegation_custody: Any = None,
    ) -> GraphHooks:
        """Build hooks over the stores and node resolver a Container owns.

        Without ``trusted_user_roots`` every delegated caller is refused.
        ``delegation_custody`` re-reads a durable opt-out before a delegated
        hook operation is authorized.
        """
        if container.template_store is None or container.graph_run_store is None:
            raise HookUnavailable("graph hooks need a template store and a graph run store")
        effects = container.capability_effects
        return cls(
            template_store=container.template_store,
            run_store=container.run_store,
            graph_run_store=container.graph_run_store,
            node_resolver=container.node_resolver(),
            workspace_store=container.workspace_store,
            project_store=container.project_scope_store,
            event_store=effects.event_store,
            binding_store=effects.bindings,
            grant_store=container.workshop_agent_grant_store,
            trusted_user_roots=trusted_user_roots,
            delegation_custody=delegation_custody,
        )

    def register(self, definition: HookDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"hook {definition.name!r} is already registered")
        self._check_shape(definition, definition.nodes, definition.edges)
        self._definitions[definition.name] = definition

    def definition(self, name: str) -> HookDefinition:
        found = self._definitions.get(name)
        if found is None:
            raise HookNotFound(f"unknown hook {name!r}")
        return found

    def list_hooks(self) -> list[HookDefinition]:
        return [self._definitions[name] for name in sorted(self._definitions)]

    async def authorize(
        self,
        *,
        workspace_id: str,
        project_id: str | None = None,
        actor_principal_id: str | None = None,
    ) -> HookCaller:
        """Resolve the scope in which a user may run work.

        Delegated agents have no general authorization here: each of their
        operations proves its own authority with a signed proof.
        """
        if actor_principal_id is None:
            raise ValueError("actor_principal_id or delegate is required")
        await self._authorizer.require(actor_principal_id, workspace_id, WorkspaceAction.VIEW)
        scope = project_id or await self._root_project(workspace_id)
        project = await self._projects.get(scope)
        if project is None or project.workspace_id != workspace_id:
            raise HookScopeDenied("Project not found")
        return HookCaller(workspace_id, scope, actor_principal_id, actor_principal_id)

    async def _authority(
        self,
        action: str,
        request: Mapping[str, Any],
        *,
        workspace_id: str,
        project_id: str | None,
        actor_principal_id: str | None,
        delegate: HookDelegate | None,
    ) -> _Authority:
        """Authorize one operation before it reads or writes hook state."""
        if delegate is None:
            caller = await self.authorize(
                workspace_id=workspace_id,
                project_id=project_id,
                actor_principal_id=actor_principal_id,
            )
            return _Authority(caller)
        if actor_principal_id is not None:
            raise ValueError("pass exactly one of actor_principal_id or delegate")
        scope = project_id or await self._root_project(workspace_id)
        signer = delegate

        async def prove(grant: WorkshopAgentGrant, digest: str) -> CapabilityProof:
            return await signer.prove(
                HookProofRequest(
                    action=action,
                    hook=str(request["hook"]),
                    workspace_id=workspace_id,
                    project_id=scope,
                    agent_principal_id=grant.agent_principal_id,
                    grant_id=grant.grant_id,
                    request_digest=digest,
                    subject=copy.deepcopy(dict(request)),
                )
            )

        grant, chain = await self._boundary.authorize_hook_operation(
            workspace_id=workspace_id,
            project_id=scope,
            agent_principal_id=delegate.agent_principal_id,
            action=action,
            request=request,
            prove=prove,
        )
        caller = HookCaller(
            workspace_id, scope, grant.granted_by, grant.agent_principal_id, delegated=True
        )
        return _Authority(caller, grant, delegate, tuple(chain))

    async def _admit(
        self,
        authority: _Authority,
        name: str,
        graph: Graph,
        provenance: dict[str, Any],
        *,
        user_requested: bool,
    ) -> str:
        caller, grant, delegate = authority.caller, authority.grant, authority.delegate
        if grant is None or delegate is None:
            run = await self._boundary.create_run(
                graph,
                actor_principal_id=caller.acting_principal_id,
                provenance=provenance,
                initial_status=RunStatus.QUEUED,
            )
            return run.run_id
        from maistro.workspaces.agent_delegation.capability import (
            ACTION_ADMIT_RUN,
            admission_digest,
        )

        proof = await delegate.prove(
            HookProofRequest(
                action=ACTION_ADMIT_RUN,
                hook=name,
                workspace_id=graph.workspace_id,
                project_id=graph.project_id,
                agent_principal_id=grant.agent_principal_id,
                grant_id=grant.grant_id,
                request_digest=admission_digest(
                    graph, provenance=provenance, initial_status=RunStatus.QUEUED
                ),
                subject={
                    "graph": graph.model_copy(deep=True),
                    "provenance": copy.deepcopy(provenance),
                    "initial_status": RunStatus.QUEUED,
                },
            )
        )
        run = await self._boundary.create_run(
            graph,
            delegated_agent_principal_id=grant.agent_principal_id,
            capability_proof=proof,
            cached_grant=grant,
            provenance=provenance,
            initial_status=RunStatus.QUEUED,
            user_requested=user_requested,
        )
        return run.run_id

    async def _root_project(self, workspace_id: str) -> str:
        from maistro.projects.scope import ProjectNotFound

        try:
            return (await self._projects.root_for_workspace(workspace_id)).project_id
        except ProjectNotFound:
            return ""

    async def admit(
        self,
        name: str,
        *,
        workspace_id: str,
        inputs: BaseModel | Mapping[str, Any],
        project_id: str | None = None,
        actor_principal_id: str | None = None,
        delegate: HookDelegate | None = None,
        user_requested: bool = False,
    ) -> HookAdmission:
        """Admit the hook's active graph as a QUEUED canonical Run.

        Execution is a separate step so a caller can return the Run before
        the graph finishes. A delegate signs twice: once for these inputs
        before they are prepared, and once for the exact Graph and admission
        parameters.
        ``user_requested`` is host context. Hook inputs cannot set it.
        """
        definition = self.definition(name)
        raw = inputs.model_dump() if isinstance(inputs, BaseModel) else dict(inputs)
        if delegate is not None:
            # Signed and admitted from one snapshot of the validated input.
            try:
                raw = json.loads(definition.input_model.model_validate(raw).model_dump_json())
            except ValidationError as exc:
                raise HookInputInvalid(str(exc)) from exc
        authority = await self._authority(
            ACTION_PREPARE_HOOK,
            {"hook": name, "inputs": raw},
            workspace_id=workspace_id,
            project_id=project_id,
            actor_principal_id=actor_principal_id,
            delegate=delegate,
        )
        caller = authority.caller
        request = await self._request(definition, caller, raw)
        template = await self._active(definition, workspace_id)
        await self._validate(definition, workspace_id, template.nodes, template.edges)
        graph = template.instantiate(project_id=caller.project_id, workspace_id=workspace_id)
        self._preflight(graph)
        launch = {HOOK_REQUEST_KEY: request}
        provenance = {
            **durable_graph_launch_provenance(inputs=launch),
            HOOK_PROVENANCE_KEY: name,
            "graph_hook_template_version": template.version,
        }
        run_id = await self._admit(
            authority, name, graph, provenance, user_requested=user_requested
        )
        return HookAdmission(
            hook=name,
            run_id=run_id,
            graph=graph,
            launch=launch,
            definition=definition,
            template=template,
            owner_principal_id=caller.owner_principal_id,
        )

    async def execute(self, admission: HookAdmission) -> HookResult:
        """Run one previously admitted hook graph to a terminal result."""
        record = await run_durable_graph(
            admission.graph,
            store=self._graph_runs,
            node_resolver=self._resolver,
            inputs=admission.launch,
            run_id=admission.run_id,
            run_store=self._runs,
            run_boundary=self._boundary,
        )
        return replace(
            self._result(admission.definition, admission.template, record),
            owner_principal_id=admission.owner_principal_id,
        )

    async def trigger(
        self,
        name: str,
        *,
        workspace_id: str,
        inputs: BaseModel | Mapping[str, Any],
        project_id: str | None = None,
        actor_principal_id: str | None = None,
        delegate: HookDelegate | None = None,
        user_requested: bool = False,
    ) -> HookResult:
        """Run the hook's active graph as a canonical Run.

        A delegate signs twice: once for these inputs before they are
        prepared, and once for the exact Graph and admission parameters.
        ``user_requested`` is host context. Hook inputs cannot set it.
        """
        admission = await self.admit(
            name,
            workspace_id=workspace_id,
            inputs=inputs,
            project_id=project_id,
            actor_principal_id=actor_principal_id,
            delegate=delegate,
            user_requested=user_requested,
        )
        return await self.execute(admission)

    async def _request(
        self, definition: HookDefinition, caller: HookCaller, raw: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            parsed = definition.input_model.model_validate(raw)
            if definition.prepare is not None:
                parsed = definition.input_model.model_validate(
                    (await definition.prepare(caller, parsed)).model_dump()
                )
        except ValidationError as exc:
            raise HookInputInvalid(str(exc)) from exc
        return dict(json.loads(parsed.model_dump_json()))

    def _preflight(self, graph: Graph) -> None:
        """Refuse before admission when a node cannot be composed."""
        for node in graph.nodes:
            self._resolver(node.node_id, graph)

    def _result(
        self, definition: HookDefinition, template: GraphTemplate, record: DurableRunRecord
    ) -> HookResult:
        output: dict[str, Any] | None = None
        error = record.run.error
        failure: dict[str, Any] = {}
        if record.status is RunStatus.COMPLETED:
            output = _json_object(record.run.result) or {}
            missing = sorted(key for key in definition.required_outputs if not output.get(key))
            if missing:
                error = f"hook output is missing {missing}"
                failure = {"kind": "HookOutputMissing"}
                output = None
        elif record.status is RunStatus.FAILED:
            failure = _failure_of(record)
        return HookResult(
            hook=definition.name,
            run_id=record.run_id,
            status=record.status,
            template_id=template.template_id,
            template_version=template.version,
            output=output,
            error=error,
            failure=failure,
        )

    async def inspect(
        self,
        name: str,
        *,
        workspace_id: str,
        actor_principal_id: str | None = None,
        delegate: HookDelegate | None = None,
    ) -> HookView:
        definition = self.definition(name)
        await self._authority(
            ACTION_INSPECT_HOOK,
            {"hook": name},
            workspace_id=workspace_id,
            project_id=None,
            actor_principal_id=actor_principal_id,
            delegate=delegate,
        )
        active = await self._active(definition, workspace_id)
        stored = [
            await self._templates.get(active.template_id, version=version)
            for version in await self._templates.versions(active.template_id)
        ]
        return HookView(definition, active, tuple(item for item in stored if item is not None))

    async def propose_candidate(
        self,
        name: str,
        *,
        workspace_id: str,
        nodes: Sequence[Node],
        edges: Sequence[Edge] = (),
        rationale: str = "",
        actor_principal_id: str | None = None,
        delegate: HookDelegate | None = None,
    ) -> GraphTemplate:
        """Store a validated candidate version. It does not run until promoted."""
        definition = self.definition(name)
        proposal: dict[str, Any] = {}
        if delegate is not None:
            nodes = [node.model_copy(deep=True) for node in nodes]
            edges = [edge.model_copy(deep=True) for edge in edges]
            proposal = {"hook": name, "nodes": nodes, "edges": edges, "rationale": rationale}
        authority = await self._authority(
            ACTION_PROPOSE_HOOK,
            proposal,
            workspace_id=workspace_id,
            project_id=None,
            actor_principal_id=actor_principal_id,
            delegate=delegate,
        )
        caller = authority.caller
        attribution: dict[str, Any] = {}
        if authority.grant is not None:
            attribution = {"grant_id": authority.grant.grant_id, "chain": list(authority.chain)}
        membership = await self._authorizer.require(
            caller.owner_principal_id, workspace_id, WorkspaceAction.VIEW
        )
        if not membership.can_contribute:
            raise WorkspaceAuthorizationDenied(membership)
        await self._validate(definition, workspace_id, nodes, edges)
        base = await self._active(definition, workspace_id)
        async with self._write_lock:
            version = max(await self._templates.versions(base.template_id)) + 1
            try:
                candidate = GraphTemplate(
                    template_id=base.template_id,
                    workspace_id=workspace_id,
                    version=version,
                    lifecycle="candidate",
                    name=name,
                    description=definition.description,
                    nodes=list(nodes),
                    edges=list(edges),
                    metadata={
                        HOOK_METADATA_KEY: {
                            "name": name,
                            "base_version": base.version,
                            "proposed_by": caller.acting_principal_id,
                            "proposed_for": caller.owner_principal_id,
                            "rationale": rationale,
                            **attribution,
                        }
                    },
                )
            except ValidationError as exc:
                raise HookCandidateInvalid(str(exc)) from exc
            await self._templates.put(candidate)
        return candidate

    async def promote_candidate(
        self,
        name: str,
        version: int,
        *,
        workspace_id: str,
        approval: PromotionApproval,
    ) -> GraphTemplate:
        """Activate a candidate through the audited promotion gate."""
        definition = self.definition(name)
        for principal in {approval.approver, approval.effective_authority}:
            await self._authorizer.require(principal, workspace_id, WorkspaceAction.ADMINISTER)
        template_id = hook_template_id(workspace_id, name)
        async with self._write_lock:
            candidate = await self._templates.get(template_id, version=version)
            if candidate is None:
                raise GraphTemplateNotFound(f"hook {name!r} has no version {version}")
            if candidate.lifecycle != "candidate":
                raise HookCandidateInvalid(f"version {version} is {candidate.lifecycle}")
            current = await require_template(self._templates, template_id)
            if version < current.version:
                raise HookCandidateInvalid(
                    f"version {version} is older than active version {current.version}"
                )
            if candidate.metadata.keys() & {"entry", "entry_node"}:
                raise HookCandidateInvalid("a hook graph cannot override its entry node")
            await self._validate(definition, workspace_id, candidate.nodes, candidate.edges)
            audit = HookPromotionAudit(
                self._events, workspace_id=workspace_id, hook=name, approval=approval
            )
            await promote_audited(
                self._templates, template_id, version, audit=audit, approval=approval
            )
        return await require_template(self._templates, template_id, version=version)

    async def _active(self, definition: HookDefinition, workspace_id: str) -> GraphTemplate:
        template_id = hook_template_id(workspace_id, definition.name)
        if not await self._templates.versions(template_id):
            async with self._write_lock:
                if not await self._templates.versions(template_id):
                    await self._seed(definition, workspace_id, template_id)
        template = await require_template(self._templates, template_id)
        if template.workspace_id != workspace_id:
            raise HookScopeDenied("hook template belongs to another Workspace")
        if template.metadata.keys() & {"entry", "entry_node"}:
            raise HookCandidateInvalid("a hook graph cannot override its entry node")
        return template

    async def _seed(self, definition: HookDefinition, workspace_id: str, template_id: str) -> None:
        seed = GraphTemplate(
            template_id=template_id,
            workspace_id=workspace_id,
            version=1,
            lifecycle="active",
            name=definition.name,
            description=definition.description,
            nodes=list(definition.nodes),
            edges=list(definition.edges),
            metadata={HOOK_METADATA_KEY: {"name": definition.name}},
        )
        try:
            await self._templates.put(seed)
        except GraphTemplateConflict:
            # Another replica seeded first; its stored version is authoritative.
            return

    def _check_shape(
        self, definition: HookDefinition, nodes: Sequence[Node], edges: Sequence[Edge]
    ) -> None:
        for node in nodes:
            _hook_node(definition, node)
        for leaf in _check_topology(nodes, edges):
            _check_terminal(definition, leaf)

    async def _validate(
        self,
        definition: HookDefinition,
        workspace_id: str,
        nodes: Sequence[Node],
        edges: Sequence[Edge],
    ) -> None:
        self._check_shape(definition, nodes, edges)
        for node in nodes:
            for binding_id in _binding_refs(node):
                binding = await self._bindings.get(binding_id)
                if (
                    binding is None
                    or binding.workspace_id != workspace_id
                    or binding.capability not in definition.capabilities
                ):
                    raise HookCandidateInvalid(
                        f"binding {binding_id!r} is not authorized for hook {definition.name!r}"
                    )


__all__ = [
    "HOOK_METADATA_KEY",
    "HOOK_PROVENANCE_KEY",
    "HOOK_REQUEST_KEY",
    "MAX_HOOK_NODES",
    "GraphHooks",
    "HookAdmission",
    "HookCaller",
    "HookCandidateInvalid",
    "HookDefinition",
    "HookDelegate",
    "HookError",
    "HookInputInvalid",
    "HookNotFound",
    "HookPromotionAudit",
    "HookProofProvider",
    "HookProofRequest",
    "HookResult",
    "HookScopeDenied",
    "HookServiceUnavailable",
    "HookUnavailable",
    "HookView",
    "hook_template_id",
]
