"""Node contract for graph hooks (#94).

The durable executor feeds a node only the merged outputs of its immediate
predecessors. A hook step therefore carries the original hook request forward
in its own output, so a multi-step hook keeps the caller's request and options
at every step.

The carried request is checked against the request the Run was admitted with.
A step cannot be handed a different request by a template parameter or by an
upstream node, and the identity a step acts for is read from the canonical Run.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field

from maistro.graph.durable_runs.launch import launch_state_from_run
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.nodes.base import BaseNode, NodeCompositionError, NodeContext

HOOK_PROVENANCE_KEY = "graph_hook"
HOOK_REQUEST_KEY = "hook_request"
HOOK_STATE_KEY = "hook_state"
HOOK_RESERVED_KEYS = frozenset({HOOK_REQUEST_KEY, HOOK_STATE_KEY})

ServiceT = TypeVar("ServiceT")


class HookNodeRefused(PermissionError):
    """A hook step was asked to run outside an admitted hook Run."""


class HookServiceUnavailable(RuntimeError):
    """The composition did not wire the service a hook step needs."""


class HookServices:
    """Container-owned table of domain services hook steps resolve by name.

    The Container always owns the table; the composition root fills it. A
    step whose service is absent fails closed when it runs.
    """

    def __init__(self) -> None:
        self._services: dict[str, object] = {}

    def provide(self, name: str, service: object) -> None:
        if not name.strip():
            raise ValueError("a hook service needs a name")
        self._services[name] = service

    def require(self, name: str, expected: type[ServiceT]) -> ServiceT:
        service = self._services.get(name)
        if not isinstance(service, expected):
            raise HookServiceUnavailable(f"hook service {name!r} is not configured")
        return service


class HookStepInput(BaseModel):
    """What every hook step receives: the carried request and prior state."""

    model_config = ConfigDict(extra="ignore")

    hook_request: Any = None
    hook_state: Any = None


class HookStepOutput(BaseModel):
    """What every hook step emits. Terminal steps subclass this to add fields."""

    model_config = ConfigDict(extra="forbid")

    hook_request: dict[str, Any]
    hook_state: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class HookStep:
    """One hook step's trusted inputs."""

    hook: str
    request: dict[str, Any]
    state: dict[str, Any]
    parameters: dict[str, Any]
    ctx: NodeContext
    workspace_id: str
    project_id: str
    #: The principal whose authority the Run acts under: the manual caller, or
    #: the principal that granted a delegated Workshop Agent.
    owner_principal_id: str
    #: The principal performing the work.
    acting_principal_id: str
    binding_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class HookStepResult:
    """A step's contribution: state for later steps and terminal output fields."""

    state: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)


def _mapping(value: object) -> dict[str, Any] | None:
    thawed = thaw_json_value(value)
    return dict(thawed) if isinstance(thawed, Mapping) else None


class HookNode(BaseNode[HookStepInput, HookStepOutput]):
    """Base class for every node kind a hook graph may contain."""

    input_schema: ClassVar[type[BaseModel]] = HookStepInput
    output_schema: ClassVar[type[BaseModel]] = HookStepOutput
    required_authorities: ClassVar[Mapping[str, str]] = {
        "run_store": "run_store",
        "hook_services": "hook_services",
    }
    #: Hooks this kind may appear in. Empty means any hook.
    hook_names: ClassVar[frozenset[str]] = frozenset()
    #: Capabilities this kind invokes; a hook must authorize each of them.
    hook_capabilities: ClassVar[frozenset[str]] = frozenset()

    #: Schema for the node's tunable parameters. ``None`` leaves them unchecked.
    parameter_model: ClassVar[type[BaseModel] | None] = None

    @classmethod
    def check_parameters(cls, parameters: Mapping[str, Any]) -> None:
        """Raise ``ValueError`` when ``parameters`` are not valid for this kind."""
        if cls.parameter_model is not None:
            cls.parameter_model.model_validate(dict(parameters))

    def __init__(self, run_store: Any = None, hook_services: Any = None) -> None:
        self._run_store = run_store
        self._hook_services = hook_services

    def service(self, name: str, expected: type[ServiceT]) -> ServiceT:
        if not isinstance(self._hook_services, HookServices):
            raise HookServiceUnavailable(f"hook service {name!r} is not configured")
        return self._hook_services.require(name, expected)

    async def _execute(self, inputs: HookStepInput, ctx: NodeContext) -> HookStepOutput:
        step = await self._step(inputs, ctx)
        try:
            result = await self.run_step(step)
        except Exception as exc:
            _attach_failure(exc)
            raise
        overlap = HOOK_RESERVED_KEYS & result.outputs.keys()
        if overlap:
            raise ValueError(f"hook step outputs cannot replace {sorted(overlap)}")
        output = self.output_schema.model_validate(
            {
                **result.outputs,
                HOOK_REQUEST_KEY: step.request,
                HOOK_STATE_KEY: {**step.state, **result.state},
            }
        )
        return cast(HookStepOutput, output)

    async def run_step(self, step: HookStep) -> HookStepResult:
        raise NotImplementedError(f"{type(self).__name__}.run_step not implemented")

    async def _admitted_run(self, ctx: NodeContext) -> tuple[Any, str]:
        if self._run_store is None:
            raise NodeCompositionError(self.kind, missing=["run_store"])
        run = await self._run_store.get_run(ctx.run_id)
        if run is None:
            raise HookNodeRefused(f"{self.kind} requires a canonical Run")
        hook = run.provenance.get(HOOK_PROVENANCE_KEY)
        if not isinstance(hook, str) or not hook:
            raise HookNodeRefused(f"{self.kind} only runs inside a graph hook Run")
        if self.hook_names and hook not in self.hook_names:
            raise HookNodeRefused(f"{self.kind} cannot run inside hook {hook!r}")
        return run, hook

    async def _step(self, inputs: HookStepInput, ctx: NodeContext) -> HookStep:
        run, hook = await self._admitted_run(ctx)
        admitted = _mapping(launch_state_from_run(run)[0].get(HOOK_REQUEST_KEY))
        if admitted is None or _mapping(inputs.hook_request) != admitted:
            raise HookNodeRefused("hook request does not match the admitted request")
        owner, acting = _principals(run)
        spec = next((n for n in run.graph.materialize().nodes if n.node_id == ctx.node_id), None)
        if spec is None:
            raise HookNodeRefused("hook step is not part of the admitted Graph")
        return HookStep(
            hook=hook,
            request=admitted,
            state=_mapping(inputs.hook_state) or {},
            parameters={**spec.parameters, **spec.inputs},
            ctx=ctx,
            workspace_id=run.workspace_id,
            project_id=run.project_id,
            owner_principal_id=owner,
            acting_principal_id=acting,
            binding_ids=tuple(spec.binding_ids),
        )


def _principals(run: Any) -> tuple[str, str]:
    owner = run.initiating_principal_id or run.actor_principal_id
    acting = run.accounting_principal_id
    if not owner or not acting:
        raise HookNodeRefused("hook Run has no principal")
    return owner, acting


def _attach_failure(exc: Exception) -> None:
    """Carry a typed domain failure onto the failed Attempt."""
    existing = getattr(exc, "result_metadata", None)
    metadata = dict(existing) if isinstance(existing, Mapping) else {}
    failure: dict[str, Any] = {"kind": type(exc).__name__}
    for name in ("code", "invocation_id", "invocation_status"):
        value = getattr(exc, name, None)
        if isinstance(value, str) and value:
            failure[name] = value
    metadata["hook_failure"] = failure
    exc.result_metadata = metadata  # type: ignore[attr-defined]


__all__ = [
    "HOOK_PROVENANCE_KEY",
    "HOOK_REQUEST_KEY",
    "HOOK_RESERVED_KEYS",
    "HOOK_STATE_KEY",
    "HookNode",
    "HookNodeRefused",
    "HookServiceUnavailable",
    "HookServices",
    "HookStep",
    "HookStepInput",
    "HookStepOutput",
    "HookStepResult",
]
