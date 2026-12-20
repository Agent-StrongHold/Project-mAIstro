"""Hive composition for the canonical model Capability/Provider effect path.

This module is an application adapter, not a second model gateway. It obtains
maistro-core's container-owned Binding and Invocation authorities and exposes
small operations for shipped control-plane consumers. Secrets are accepted only
for the provider's transient registration call; health-check requests and
Invocation records contain no credential material. Authorization precedes every
HTTP effect: provider registration is Invocation-internal setup (#1088), and
evaluator/health invocations correlate to canonical Run/NodeRun/Attempt records
minted for the requesting operation, never to invented identifiers.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from maistro.agents.types import LLMProviderError
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import BindingResolutionError
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.governed_invocation import (
    InvocationApprovalRequired,
    InvocationDenied,
)
from maistro.capabilities.invocation import CapabilityUnavailable
from maistro.capabilities.model_chat import ModelCallResult, ModelChatEgress
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    GatewayEndpoint,
    ModelChatRequest,
    ProviderRegistrationError,
    register_provider_models,
)
from maistro.credentials.types import CredentialRecord
from maistro.graph.definitions import Graph, Node
from maistro.graph.nodes.base import NodeContext
from maistro.providers.protocols import LLMProviderRegistry, LLMRouter
from maistro.runs.lifecycle import transition_path
from maistro.runs.model import (
    POST_TERMINAL_CHILD_PROVENANCE,
    TERMINAL_RUN_STATUSES,
    AcceptedNodeOutcome,
    AttemptResult,
    AttemptStatus,
    CancellationCause,
    RunStatus,
)
from maistro.runs.store_boundary import require_admitted_actor


class ProviderActivationError(RuntimeError):
    """Provider registration failed before or during its health operation."""


class ProviderHealthError(RuntimeError):
    """The governed provider health Invocation failed."""


class ProviderAuthorizationError(PermissionError):
    """Canonical Binding/policy denied a provider health Invocation."""


@dataclass(frozen=True)
class GovernedModelRuntime:
    effects: CapabilityEffectContext
    registry: LLMProviderRegistry
    router: LLMRouter
    endpoint: GatewayEndpoint
    project_scope_store: Any | None = None
    run_store: Any | None = None


def _runtime() -> GovernedModelRuntime:
    """Return the live container authorities; fail closed without the bridge."""
    from services.engine import get_engine

    container = getattr(get_engine().agent_port, "container", None)
    if container is None:
        raise RuntimeError("canonical model egress is unavailable without the core Container")
    return GovernedModelRuntime(
        effects=container.capability_effects,
        registry=container.provider_registry,
        router=container.llm_router,
        endpoint=_endpoint(),
        project_scope_store=getattr(container, "project_scope_store", None),
        run_store=getattr(container, "run_store", None),
    )


def _endpoint() -> GatewayEndpoint:
    from config import get_settings

    from services.secrets import effective_llm_gateway_key

    settings = get_settings()
    base_url = (
        os.environ.get("MAISTRO_LLM_BASE_URL")
        or os.environ.get("LITELLM_PROXY_URL")
        or os.environ.get("LITELLM_API_BASE")
        or getattr(settings, "litellm_api_base", "")
        or ""
    ).strip()
    if not base_url:
        raise ProviderActivationError("LLM gateway is not configured")
    # The one effective-key contract (#1824), not a private alias chain: the
    # governed egress and the embedded runtime's roster clients must resolve
    # the deployment's credential the same way, or the two doors drift onto
    # different credentials.
    api_key = effective_llm_gateway_key(settings) or ""
    return GatewayEndpoint(base_url=base_url, api_key=api_key)


def control_plane_binding(
    runtime: GovernedModelRuntime,
    *,
    binding_id: str,
    workspace_id: str,
    project_id: str,
    provider_name: str = "",
) -> Binding:
    """Build the explicit operator-scoped Binding used by control-plane effects.

    Registers the runtime's own gateway credential in this Binding's scope
    (idempotent -- ``CredentialRouter.add`` refreshes the same ``key_id`` in
    place rather than duplicating it, and -- since #1079 Finding 2 -- without
    discarding any ``blocked``/``cooldown_until``/error-counter health state a
    prior 401/403/429 already set for it; consecutive control-plane calls
    reusing the same Workspace/Project must not reset a backoff decision this
    call didn't make) and authorizes it by ref, mirroring
    ``bootstrap_model_bindings`` (#1248, #1091, Binding-scoped credential
    routing): the physical model call refuses with ``CredentialScopeError``
    before any HTTP unless the Binding names a credential actually registered
    in its own Workspace/Project scope, and a control-plane Binding built with
    no ``credential_refs`` at all would always refuse.
    """

    runtime.effects.credentials.add(
        workspace_id=workspace_id,
        project_id=project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key=runtime.endpoint.api_key,
        ),
    )
    return Binding(
        binding_id=binding_id,
        workspace_id=workspace_id,
        project_id=project_id,
        node_id="control-plane",
        capability=MODEL_CHAT_CAPABILITY,
        provider_name=provider_name,
        credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
    )


def dag_node_runtime(container: Any) -> GovernedModelRuntime | None:
    """Compose the authorities a legacy-DAG node model call needs, or None.

    Legacy DAG LLM nodes route their physical completion through the canonical
    Binding -> Invocation egress (#718) whenever the bridge Container is live
    and the deployment gateway is configured. None — which makes the node fall
    back to its compatibility builder — means no canonical authority exists to
    compose (standalone tests, direct construction, unconfigured gateway); it
    never means a second gateway is fabricated here. Precedence lives with the
    node: the governed egress wins over any injected raw builder, because the
    canonical effect path owns the authoritative recording hook once.
    """

    if container is None:
        return None
    effects = getattr(container, "capability_effects", None)
    registry = getattr(container, "provider_registry", None)
    router = getattr(container, "llm_router", None)
    if effects is None or registry is None or router is None:
        return None
    try:
        endpoint = _endpoint()
    except ProviderActivationError:
        return None
    return GovernedModelRuntime(
        effects=effects,
        registry=registry,
        router=router,
        endpoint=endpoint,
    )


async def dag_node_completion(
    runtime: GovernedModelRuntime,
    *,
    run_id: str,
    node_run_id: str,
    attempt_id: str,
    node_id: str,
    workspace_id: str,
    project_id: str,
    system: str,
    user: str,
    model: str,
) -> str:
    """Run one legacy-DAG node completion across canonical Binding -> Invocation.

    The physical call is the governed model egress, so its usage evidence lands
    on the quota ledger through the Invocation authority's single
    terminalization recorder (#718) — no per-node callback, no second ledger.
    The request shape (JSON response format, temperature 0.3) preserves what the
    legacy raw builder sent, so node outputs do not change with the cutover.
    The Binding names the deployment's registered default gateway key; the
    credential is added to this Run's own Workspace/Project scope idempotently
    and without discarding health state (#1248), exactly as control-plane
    effects do.
    """

    runtime.effects.credentials.add(
        workspace_id=workspace_id,
        project_id=project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key=runtime.endpoint.api_key,
        ),
    )
    result = await ModelChatEgress(
        runtime.effects,
        registry=runtime.registry,
        router=runtime.router,
        endpoint=runtime.endpoint,
    ).complete(
        binding=Binding(
            workspace_id=workspace_id,
            project_id=project_id,
            node_id=node_id,
            capability=MODEL_CHAT_CAPABILITY,
            # Pin the node's requested model: the persisted Binding/Invocation
            # then names exactly which provider/model the physical call used,
            # which is the attribution the quota ledger rows carry.
            provider_name=model,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        ),
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        effect_key=f"dag-llm-{node_id}-{attempt_id}",
        request=ModelChatRequest(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=0.3,
            response_format={"type": "json_object"},
        ),
    )
    choices = result.body.get("choices")
    message = (
        choices[0].get("message")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict)
        else None
    )
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise LLMProviderError("dag node: governed gateway returned no content")
    return content


async def dag_tool_completion(
    runtime: GovernedModelRuntime,
    *,
    ctx: NodeContext,
    binding_id: str,
    effect_key: str,
    request: ModelChatRequest,
    timeout_s: float,
) -> str:
    """Execute a tool's model sub-effect using its existing canonical Attempt.

    The DAG only references an operator-declared model Binding. It cannot
    register a credential or authorize its requested model by constructing a
    new Binding. The outer tool Invocation retains tool policy/lifecycle;
    this distinct model Invocation owns model selection, credentials and usage.
    """
    if not binding_id.strip():
        raise BindingResolutionError("model-backed DAG tools require a model_binding_id")
    binding = await runtime.effects.bindings.resolve(
        binding_id,
        workspace_id=str(ctx.workspace_id or ""),
        project_id=str(ctx.project_id or ""),
        node_id=ctx.node_id,
        capability=MODEL_CHAT_CAPABILITY,
    )
    result = await ModelChatEgress(
        runtime.effects,
        registry=runtime.registry,
        router=runtime.router,
        endpoint=runtime.endpoint.model_copy(update={"timeout_s": timeout_s}),
    ).complete(
        binding=binding,
        run_id=ctx.run_id,
        node_run_id=ctx.node_run_id,
        attempt_id=ctx.attempt_id,
        actor_id=str(ctx.user_id or ""),
        effect_key=effect_key,
        request=request,
    )
    choices = result.body.get("choices")
    message = (
        choices[0].get("message")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict)
        else None
    )
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise LLMProviderError("DAG tool model returned no text content")
    return content


async def ensure_binding(runtime: GovernedModelRuntime, binding: Binding) -> Binding:
    """Register an immutable control-plane Binding once, then reuse it."""

    existing = await runtime.effects.bindings.get(binding.binding_id)
    if existing is None:
        return await runtime.effects.bindings.put(binding)
    if existing != binding:
        raise BindingResolutionError(
            f"Binding {binding.binding_id!r} is immutable and does not match the request"
        )
    return existing


async def resolve_binding(
    runtime: GovernedModelRuntime,
    binding: Binding,
) -> Binding:
    """Resolve a control-plane Binding through the canonical scope authority."""

    return await runtime.effects.bindings.resolve(
        binding.binding_id,
        workspace_id=binding.workspace_id,
        project_id=binding.project_id,
        node_id=binding.node_id,
        capability=binding.capability,
    )


async def complete(
    *,
    runtime: GovernedModelRuntime,
    binding: Binding,
    run_id: str,
    node_run_id: str,
    attempt_id: str,
    effect_key: str,
    request: ModelChatRequest,
    setup: Any | None = None,
) -> ModelCallResult:
    """Execute a model request through canonical Binding -> Invocation.

    ``setup`` is Provider-internal preparation handed to the egress; it runs
    only after Binding scope resolution and policy authorization (#1088).
    """

    return await ModelChatEgress(
        runtime.effects,
        registry=runtime.registry,
        router=runtime.router,
        endpoint=runtime.endpoint,
    ).complete(
        binding=binding,
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        effect_key=effect_key,
        request=request,
        setup=setup,
    )


async def register_and_health_check(
    *,
    runtime: GovernedModelRuntime,
    binding: Binding,
    run_id: str,
    node_run_id: str,
    attempt_id: str,
    provider_name: str,
    models: tuple[str, ...],
    api_key: str,
) -> ModelCallResult:
    """Run a provider's health check as one governed Invocation.

    Authorization precedes every HTTP effect (#1088): the credential-bearing
    ``/model/new`` registration is Provider-internal setup handed to the
    Invocation's ``setup`` hook, so a denied policy causes zero gateway calls
    instead of registering models before being told no. The billable/diagnostic
    completion crosses the canonical model egress so its outcome and usage are
    auditable, and the transient registration key never enters the Invocation
    record. The health model is a Binding pin: its metadata must already be
    registered by the configured ProviderRegistry (``provider_config_path``).
    This hook registers gateway transport names, not trusted cost metadata.
    An unknown pin refuses before setup and must remain an actionable error.
    """

    async def register_then_probe() -> None:
        try:
            await register_provider_models(runtime.endpoint, models=models, api_key=api_key)
        except ProviderRegistrationError as exc:
            raise ProviderActivationError(str(exc)) from exc

    health_binding = binding.model_copy(update={"provider_name": provider_name})
    try:
        return await complete(
            runtime=runtime,
            binding=health_binding,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key=f"provider.health:{provider_name}",
            request=ModelChatRequest(
                model=provider_name,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=1,
            ),
            setup=register_then_probe,
        )
    except ProviderActivationError:
        raise
    except CapabilityUnavailable as exc:
        raise ProviderHealthError(
            f"provider health selection unavailable for {provider_name}: {exc}"
        ) from exc
    except (BindingResolutionError, InvocationDenied, InvocationApprovalRequired) as exc:
        raise ProviderAuthorizationError(
            f"provider health authorization failed for {provider_name}"
        ) from exc
    except Exception as exc:
        raise ProviderHealthError(f"provider health check failed for {provider_name}") from exc


@dataclass(frozen=True)
class OperationIdentity:
    """Correlation identity minted as real canonical Run/NodeRun/Attempt records.

    Control-plane model effects (evaluator judgments, provider health checks)
    are not imaginary Attempts on someone else's Run: this adapter mints a
    canonical one-node child Run for the operation, so every Invocation recorded
    beneath it references records that actually exist on the canonical spine
    (#1088). ``parent_run_id`` ties the operation to the Run that requested it.
    """

    run_id: str
    node_run_id: str
    attempt_id: str
    operation: str


async def mint_operation_identity(
    runtime: GovernedModelRuntime,
    *,
    operation: str,
    workspace_id: str,
    project_id: str,
    parent_run_id: str = "",
    actor_principal_id: str | None = None,
    provenance: dict[str, Any] | None = None,
) -> OperationIdentity:
    """Mint the canonical Run -> NodeRun -> Attempt identity for one operation.

    Fails closed when the canonical spine is unavailable or the requesting Run
    does not exist: an Invocation must correlate to records that exist, not to
    invented strings. The child Run terminalizes through
    :func:`settle_operation_identity` once the operation's outcome is known.
    """

    store = runtime.run_store
    if store is None:
        raise RuntimeError(
            "canonical run correlation is unavailable without the core Container run store"
        )
    parent_run_id = parent_run_id.strip()
    parent_run = await store.get_run(parent_run_id) if parent_run_id else None
    if parent_run_id and parent_run is None:
        raise LookupError(f"canonical Run {parent_run_id!r} does not exist")
    resolved_actor = parent_run.actor_principal_id if parent_run is not None else actor_principal_id
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name=operation,
        nodes=[Node(node_id=operation, node_type="control-plane", name=operation)],
    )
    minted_provenance: dict[str, Any] = {
        "admission_source": "control-plane-operation",
        "operation": operation,
        **(provenance or {}),
    }
    if parent_run is not None and parent_run.status in TERMINAL_RUN_STATUSES:
        # The Run store refuses late child admission under a terminal Run
        # (#1621) except when the child's own provenance carries an
        # identity-bound fact naming that parent. An operation minted after
        # its requesting Run terminalized — a judge beneath a COMPLETED Run,
        # a settle racing its requester's outcome — is exactly that child.
        minted_provenance[POST_TERMINAL_CHILD_PROVENANCE] = {
            "parent_run_id": parent_run_id,
            "reason": (
                f"control-plane operation {operation!r} minted after its "
                "requesting Run terminalized"
            ),
        }
    run = await store.create_run(
        graph,
        parent_run_id=parent_run_id or None,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=require_admitted_actor(resolved_actor),
        provenance=minted_provenance,
    )
    run = await store.transition_run(run.run_id, RunStatus.RUNNING)
    node_run = await store.create_node_run(run.run_id, node_id=operation)
    for step in transition_path(node_run.status, RunStatus.RUNNING):
        node_run = await store.transition_node_run(node_run.node_run_id, step)
    attempt = await store.create_attempt(node_run.node_run_id)
    await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
    return OperationIdentity(
        run_id=run.run_id,
        node_run_id=node_run.node_run_id,
        attempt_id=attempt.attempt_id,
        operation=operation,
    )


async def settle_operation_identity(
    runtime: GovernedModelRuntime,
    identity: OperationIdentity,
    *,
    outcome: str,
    result: Any = None,
    error: str | None = None,
) -> None:
    """Terminalize the minted operation records with the operation's truth.

    ``outcome`` is ``completed`` (work succeeded), ``failed`` (the work ran and
    did not succeed), or ``cancelled`` (authorization refused before the work
    ran). Distinct terminal states are what make an authorization refusal
    distinguishable from an execution failure in the canonical record too.
    Authorization-refused cancellation stamps ``cancellation_cause=REQUESTED``
    (#2421 / #232 P3c) so recovery cannot confuse it with RECOVERED death proof.
    """

    store = runtime.run_store
    if store is None:  # pragma: no cover - mint refuses first
        raise RuntimeError("cannot settle an operation without the canonical run store")
    terminal = {
        "completed": (AttemptStatus.COMPLETED, RunStatus.COMPLETED),
        "failed": (AttemptStatus.FAILED, RunStatus.FAILED),
        "cancelled": (AttemptStatus.CANCELLED, RunStatus.CANCELLED),
    }
    if outcome not in terminal:
        raise ValueError(f"unknown operation outcome {outcome!r}")
    attempt_status, run_status = terminal[outcome]
    attempt = await store.transition_attempt(
        identity.attempt_id,
        attempt_status,
        result=result,
        error=error,
        cancellation_cause=(CancellationCause.REQUESTED if outcome == "cancelled" else None),
    )
    if outcome == "completed":
        attempt_result = AttemptResult.from_attempt(attempt)
        await store.transition_node_run(
            identity.node_run_id,
            RunStatus.COMPLETED,
            result=attempt_result.result,
            error=attempt_result.error,
            accepted_outcome=AcceptedNodeOutcome(
                node_run_id=identity.node_run_id,
                attempt_result=attempt_result,
            ),
        )
    else:
        await store.transition_node_run(
            identity.node_run_id,
            run_status,
            error=error,
        )
    await store.transition_run(identity.run_id, run_status, result=result, error=error)


__all__ = [
    "GovernedModelRuntime",
    "OperationIdentity",
    "ProviderActivationError",
    "ProviderAuthorizationError",
    "ProviderHealthError",
    "complete",
    "control_plane_binding",
    "ensure_binding",
    "mint_operation_identity",
    "register_and_health_check",
    "resolve_binding",
    "settle_operation_identity",
]
