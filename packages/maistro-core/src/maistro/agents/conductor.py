"""Conductor agent — top-level orchestrator for engineering tasks.

Phase 1: Single Pydantic AI agent that handles plan/code/review in one pass.
Phase 2 will split this into sub-agents (planner, coder, reviewer, scout).

For Ollama models that don't support complex tool schemas, the conductor falls
back to JSON-prompt mode: it instructs the model to return JSON directly and
parses/validates the response with Pydantic.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx
import structlog
from pydantic import ValidationError

from maistro.agents.circuit_breaker import (
    CircuitOpenError,
    DomainCircuitBank,
    FailureDomain,
    llm_circuits,
    resolve_failure_domain,
)
from maistro.agents.prompts import CONDUCTOR_SYSTEM
from maistro.agents.types import ConductorOutput, LLMProviderError, PlanOutput, SubTask
from maistro.capabilities.admitted_model import AdmittedModelCalls
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import BindingResolutionError
from maistro.capabilities.invocation import EffectNotApplied
from maistro.capabilities.model_chat import (
    ModelChatEgress,
    ModelChatRequest,
    build_model_chat_client,
)
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    GatewayEndpoint,
)
from maistro.config.model_resolver import resolve_model
from maistro.config.models import DEFAULT_TIERS, Tier, TierConfig
from maistro.config.settings import get_settings
from maistro.constants import DESCRIPTION_LOG_PREVIEW_LEN
from maistro.observability.correlation import current_execution_context
from maistro.observability.metrics import llm_errors_total, llm_requests_total
from maistro.observability.tracing import trace_agent
from maistro.providers.errors import ModelNotFoundError
from maistro.tasks.models import TaskCreate

if TYPE_CHECKING:
    from maistro.providers.protocols import LLMRouter

OnResponseHook = Callable[[dict[str, Any], httpx.Response], None]

logger = structlog.get_logger()

# HTTP status codes that indicate transient failures worth retrying
_RETRYABLE_STATUS_CODES = {429, 502, 503, 504}

# JSON schema appended to the system prompt for Ollama JSON-mode fallback
_CONDUCTOR_JSON_SCHEMA = """\

You MUST respond with valid JSON matching this exact schema (no markdown, no extra text):
{
  "plan": {
    "summary": "string — brief plan summary",
    "subtasks": [
      {"title": "string", "description": "string"}
    ]
  },
  "final_answer": "string — concise summary of what you would implement",
  "success": true
}
"""


def _get_tier_config(tier: int | None) -> TierConfig:
    t = Tier(tier) if tier and tier in [e.value for e in Tier] else Tier.STANDARD
    return DEFAULT_TIERS[t]


@dataclass(frozen=True)
class ConductorCall:
    """Resolved parameters for one conductor LLM call against the OpenAI-compatible gateway."""

    model: str
    base_url: str | None
    api_key: str
    system_prompt: str


def build_conductor(
    model: str | None = None,
    base_url: str | None = None,
    use_json_mode: bool = False,  # retained for signature compatibility; JSON is now always used
) -> ConductorCall:
    """Resolve the call parameters for the conductor.

    The conductor talks directly to the OpenAI-compatible LiteLLM gateway over HTTP
    (no pydantic-ai). It always requests JSON output and validates the result into
    ConductorOutput — i.e. the former Ollama JSON-mode path is now the only path.
    """
    litellm_key = os.environ.get("LITELLM_MASTER_KEY", "")
    api_key = litellm_key if litellm_key else "ollama"
    model_name = (model or "openai:maistro-default").removeprefix("openai:")
    system_prompt = CONDUCTOR_SYSTEM + _CONDUCTOR_JSON_SCHEMA
    return ConductorCall(
        model=model_name, base_url=base_url, api_key=api_key, system_prompt=system_prompt
    )


async def _governed_completion(
    call: ConductorCall,
    user_prompt: str,
    max_tokens: int,
    governed_egress: ModelChatEgress,
    invocation_identity: tuple[str, str, str] | None,
    invocation_number: int,
    workspace_id: str,
    project_id: str,
) -> str:
    """Run one conductor completion across canonical Binding -> Invocation (#718).

    The Binding names the deployment's registered default gateway key:
    Binding-scoped credential routing (#1091) refuses a Binding that names no
    credential, and acquire still fails closed unless that ref exists in
    exactly this Workspace/Project scope, so naming it widens nothing.

    The identity tuple is the caller's canonical Run/NodeRun/Attempt when it
    holds one; a caller that holds none derives one from the bound execution
    context and, failing that, a correlation-scoped identity — unique per
    call and recorded on the ledger, never the fabricated placeholder tuples
    this path replaced.
    """
    admitted = getattr(governed_egress, "admitted", None)
    if isinstance(admitted, AdmittedModelCalls):
        return _content(
            (
                await admitted.complete(
                    request=_request(call, user_prompt, max_tokens),
                    effect_key=f"conductor-llm-{invocation_number}",
                    identity=invocation_identity,
                    model_is_preference=True,
                )
            ).body
        )
    run_id, node_run_id, attempt_id = invocation_identity or _derived_identity()
    result = await governed_egress.complete(
        binding=Binding(
            workspace_id=workspace_id,
            project_id=project_id,
            capability=MODEL_CHAT_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        ),
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
        effect_key=f"conductor-llm-{invocation_number}",
        request=_request(call, user_prompt, max_tokens),
    )
    return _content(result.body)


def _request(call: ConductorCall, user_prompt: str, max_tokens: int) -> ModelChatRequest:
    return ModelChatRequest(
        model=call.model,
        messages=[
            {"role": "system", "content": call.system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=max_tokens,
        response_format={"type": "json_object"},
    )


def _content(body: dict[str, Any]) -> str:
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMProviderError("conductor: governed gateway returned no choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise LLMProviderError("conductor: governed gateway returned no content")
    return content


def _derived_identity() -> tuple[str, str, str]:
    """The Run/NodeRun/Attempt identity for a caller that holds none.

    Mirrors the compatibility client's derivation: the bound execution
    context's canonical ids when one is open, otherwise unique
    correlation-scoped ids. Never empty — an all-blank tuple would be the
    ``run_id:null`` best-effort path the owner decision forbids, and the
    Invocation ledger refuses empty identities anyway.
    """
    fields = current_execution_context().as_log_fields()
    correlation = str(fields.get("correlation_id") or uuid4().hex)
    return (
        str(fields.get("run_id") or correlation),
        str(fields.get("node_run_id") or f"llm:{correlation}"),
        str(fields.get("attempt_id") or f"attempt:{correlation}"),
    )


async def _call_gateway(
    call: ConductorCall,
    user_prompt: str,
    max_tokens: int,
    timeout: float,
    on_response: OnResponseHook | None = None,
    governed_egress: ModelChatEgress | None = None,
    invocation_identity: tuple[str, str, str] | None = None,
    invocation_number: int = 0,
    workspace_id: str = "default",
    project_id: str = "agent-runtime",
) -> str:
    """POST one chat-completion to the gateway; return the message content.

    Every call crosses the canonical Invocation authority (#718). The
    production server supplies ``governed_egress`` and — for a turn that
    holds one — its canonical Run/NodeRun/Attempt ``invocation_identity``, so
    the call goes out across Binding -> Invocation with the deployment's own
    credential routing. A caller that supplies no egress composes a governed
    client from the call's own endpoint: the physical call is unchanged, but
    it is admitted to the Invocation ledger rather than crossing a raw
    fallback, and it still fails closed when there is no base_url to cross
    at all. ``on_response`` is retained only for legacy callers that have not
    migrated to that authority.
    """
    if governed_egress is not None:
        return await _governed_completion(
            call,
            user_prompt,
            max_tokens,
            governed_egress,
            invocation_identity,
            invocation_number,
            workspace_id,
            project_id,
        )

    if not call.base_url:
        raise LLMProviderError(
            "conductor: no gateway base_url configured (set MAISTRO_LLM_BASE_URL)"
        )
    # The caller supplied no egress, so this composes one from the call's own
    # endpoint. It is still a governed client: the caller's own gateway secret
    # is registered under the deployment's default reference in the process's
    # canonical effect context, and the binding names that reference, so the
    # call acquires its credential through the same credential authority every
    # other governed call uses and lands on the canonical Invocation ledger.
    # No second credential path, and no raw HTTP fallback.
    from maistro.capabilities.effect_context import default_effect_context
    from maistro.credentials.types import CredentialRecord

    effects = default_effect_context()
    effects.credentials.add(
        workspace_id=workspace_id,
        project_id=project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key=call.api_key,
        ),
    )
    client = build_model_chat_client(
        endpoint=GatewayEndpoint(
            base_url=call.base_url,
            timeout_s=timeout,
            append_v1=False,
        ),
        workspace_id=workspace_id,
        project_id=project_id,
        effects=effects,
        binding=Binding(
            workspace_id=workspace_id,
            project_id=project_id,
            capability=MODEL_CHAT_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        ),
        protocol="chat_completions",
    )
    try:
        data = await client.complete(
            [
                {"role": "system", "content": call.system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            call.model,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
    except Exception as exc:
        # Preserve the public retry/circuit contract while the canonical
        # Invocation has already recorded the failed provider attempt.
        if "status=" in str(exc):
            try:
                status = int(str(exc).split("status=", 1)[1].split()[0])
            except (IndexError, ValueError):
                status = 500
            request = httpx.Request("POST", call.base_url)
            response = httpx.Response(status, request=request)
            raise httpx.HTTPStatusError(str(exc), request=request, response=response) from exc
        raise
    from maistro.capabilities.providers.llm_gateway import last_gateway_response_headers

    response_headers = last_gateway_response_headers()
    response = httpx.Response(
        200,
        headers=response_headers if isinstance(response_headers, dict) else {},
        json=data,
        request=httpx.Request("POST", call.base_url),
    )
    if on_response is not None:
        try:
            on_response(data, response)
        except Exception:
            await logger.awarning("conductor_on_response_hook_failed", exc_info=True)
    return str(data["choices"][0]["message"]["content"])


def _is_retryable(exc: Exception) -> bool:
    """Check if an exception represents a transient failure worth retrying."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    # A connect timeout at the gateway is as transient as a refused one, and
    # a refused Invocation admission (EffectNotApplied) is retryable too: the
    # failed provider attempt is already recorded on the canonical ledger.
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, EffectNotApplied)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_STATUS_CODES
    # A malformed/invalid JSON response is often transient — re-prompt may fix it.
    return isinstance(exc, (json.JSONDecodeError, ValidationError, KeyError))


def _parse_json_output(raw: str) -> ConductorOutput:
    """Parse a raw JSON string from the gateway into a validated ConductorOutput."""
    data = json.loads(raw)
    return ConductorOutput.model_validate(data)


def conductor_failure_domain(call: ConductorCall) -> FailureDomain:
    """The failure domain one conductor gateway call depends on (#1203).

    Scoped to what can fail independently: the sanitized gateway endpoint x
    the upstream routing target the model string names — never one global
    process flag.
    """
    return resolve_failure_domain(model=call.model, base_url=call.base_url)


async def _admitted_fallback_call(
    call: ConductorCall,
    circuits: DomainCircuitBank,
    router: LLMRouter,
) -> ConductorCall | None:
    """First fallback-chain candidate whose failure domain admits traffic.

    The chain comes from the router's registry-declared ``fallback_to`` edges
    (ADR-079), so fallback stays inside canonical routing configuration — it
    never widens what the call may touch, and quota recording continues on
    the same ``on_response`` seam. ``None`` when no candidate is admitting.
    """
    try:
        chain = await router.fallback_chain(call.model)
    except ModelNotFoundError:
        return None
    for candidate in chain:
        if candidate.name == call.model:
            continue
        candidate_domain = resolve_failure_domain(
            model=candidate.name, base_url=call.base_url, provider=candidate.provider
        )
        if circuits.admit(candidate_domain):
            return replace(call, model=candidate.name)
    return None


async def _admit_call(
    call: ConductorCall,
    bank: DomainCircuitBank,
    router: LLMRouter | None,
) -> tuple[ConductorCall, FailureDomain]:
    """Resolve the (call, domain) pair allowed to proceed to the gateway.

    Returns the original call when its failure domain admits traffic, or the
    first router-declared fallback candidate whose own domain admits it.
    Raises :class:`CircuitOpenError` when still blocked; the re-check also
    absorbs the race where the domain recovered while the fallback chain was
    resolving — in that case the original call simply proceeds. The raised
    error names the blocking breaker (gateway first) and fails fast.
    """
    domain = conductor_failure_domain(call)
    if bank.admit(domain):
        return call, domain
    fallback_call: ConductorCall | None = None
    if router is not None:
        fallback_call = await _admitted_fallback_call(call, bank, router)
    if fallback_call is not None:
        return fallback_call, conductor_failure_domain(fallback_call)
    if not bank.admit(domain):
        raise CircuitOpenError(bank.blocking_breaker(domain) or bank.breaker(domain))
    return call, domain


def _record_failure(bank: DomainCircuitBank, domain: Any, exc: Exception) -> None:
    # Absent model authority says nothing about gateway health.
    if not isinstance(exc, BindingResolutionError):
        bank.record_failure(domain)


async def _granted_call(
    call: ConductorCall,
    governed_egress: ModelChatEgress | None,
    invocation_identity: tuple[str, str, str] | None,
) -> ConductorCall:
    """Substitute the model a Workspace grant will serve before circuit admission."""
    admitted = getattr(governed_egress, "admitted", None)
    if not isinstance(admitted, AdmittedModelCalls):
        return call
    served = await admitted.served_model(call.model, invocation_identity)
    return call if served == call.model else replace(call, model=served)


async def _run_with_retry(
    call: ConductorCall,
    prompt: str,
    tier_config: TierConfig,
    max_tokens: int,
    on_response: OnResponseHook | None = None,
    governed_egress: ModelChatEgress | None = None,
    invocation_identity: tuple[str, str, str] | None = None,
    workspace_id: str = "default",
    project_id: str = "agent-runtime",
    circuits: DomainCircuitBank | None = None,
    router: LLMRouter | None = None,
) -> ConductorOutput:
    """Call the gateway with timeout and retry logic for transient failures.

    Circuit scope (#1203, ADR-038): breaker state is keyed to the call's
    failure domain — gateway endpoint x upstream provider — so one flaky
    provider cannot open a breaker that blocks unrelated healthy providers.
    A gateway-level breaker intentionally represents failure of the shared
    endpoint itself (connection refused → every provider behind it blocked).

    When the current model's domain is blocked and a ``router`` is supplied,
    admission falls forward through the router's declared fallback chain to
    the first candidate whose own domain admits traffic. Without a router the
    blocked call fails with :class:`CircuitOpenError`, as before.
    """
    bank = circuits if circuits is not None else llm_circuits
    call = await _granted_call(call, governed_egress, invocation_identity)
    call, domain = await _admit_call(call, bank, router)

    last_exc: Exception | None = None
    shared_failure = False

    for attempt in range(tier_config.max_llm_retries):
        try:
            llm_requests_total.inc()
            raw = await asyncio.wait_for(
                _call_gateway(
                    call,
                    prompt,
                    max_tokens,
                    tier_config.timeout,
                    on_response,
                    governed_egress,
                    invocation_identity,
                    attempt,
                    workspace_id,
                    project_id,
                ),
                timeout=tier_config.timeout,
            )
            result = _parse_json_output(raw)
            bank.record_success(domain)
            return result
        except TimeoutError as exc:
            # A slow response is routed-upstream evidence, not proof the shared
            # endpoint died — a dead gateway refuses connections instead.
            last_exc = exc
            shared_failure = False
            await logger.awarning(
                "llm_timeout",
                attempt=attempt + 1,
                max_retries=tier_config.max_llm_retries,
                timeout=tier_config.timeout,
            )
        except Exception as exc:
            if _is_retryable(exc):
                last_exc = exc
                # Both connect failures are shared-endpoint evidence: the
                # TCP/TLS handshake to the gateway never completed, so no
                # routed upstream could be at fault. The governed egress wraps
                # them as EffectNotApplied (the Invocation records the failed
                # attempt), so unwrap the cause to recover the shared signal.
                shared_failure = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)) or (
                    isinstance(exc, EffectNotApplied)
                    and isinstance(exc.__cause__, (httpx.ConnectError, httpx.ConnectTimeout))
                )
                await logger.awarning(
                    "llm_transient_error",
                    attempt=attempt + 1,
                    max_retries=tier_config.max_llm_retries,
                    error=str(exc),
                )
            else:
                # A non-retryable response came from the routed upstream, not
                # from the shared endpoint — scope it to this provider only.
                _record_failure(bank, domain, exc)
                llm_errors_total.inc(error_type="non_retryable")
                raise

        bank.record_failure(domain, shared=shared_failure)
        llm_errors_total.inc(error_type="retryable")

        # Exponential backoff with jitter before retry
        if attempt < tier_config.max_llm_retries - 1:
            delay = tier_config.initial_backoff * (2**attempt) + random.uniform(0, 1)  # nosec B311 — retry jitter, not crypto
            await asyncio.sleep(delay)

    raise LLMProviderError(
        f"LLM call failed after {tier_config.max_llm_retries} retries: {last_exc}"
    )


@trace_agent("conductor")
async def run_task(
    task: TaskCreate,
    on_response: OnResponseHook | None = None,
    *,
    governed_egress: ModelChatEgress | None = None,
    invocation_identity: tuple[str, str, str] | None = None,
    workspace_id: str = "default",
    project_id: str = "agent-runtime",
    router: LLMRouter | None = None,
) -> ConductorOutput:
    """Execute a full engineering task through the conductor pipeline.

    This is the main entry point for task execution. It:
    1. Selects the appropriate tier/model configuration
    2. Builds the conductor agent
    3. Runs the agent with timeout and retry logic
    4. Returns structured output

    ``governed_egress`` is forwarded on every physical retry, and each retry
    gets its own canonical Invocation effect key. A turn that holds one
    passes its canonical Run/NodeRun/Attempt ``invocation_identity``; a
    caller that holds none leaves it unset and the identity is derived from
    the bound execution context, never fabricated. ``on_response`` remains a
    compatibility hook for legacy callers only.

    `router`, if given, lets a provider-scoped circuit block (#1203) fall
    forward through the router's declared fallback chain to a healthy
    candidate instead of failing; without one a blocked domain raises
    `CircuitOpenError`.

    If maistro_dry_run is set in settings, returns a mock result without calling any LLM.
    """
    settings = get_settings()

    # Dry-run mode — return mock result without LLM call
    if settings.maistro_dry_run:
        await logger.ainfo(
            "conductor_dry_run", description=task.description[:DESCRIPTION_LOG_PREVIEW_LEN]
        )
        return ConductorOutput(
            plan=PlanOutput(
                summary=f"[DRY RUN] Plan for: {task.description}",
                subtasks=[
                    SubTask(title="Analyze requirements", description=task.description),
                    SubTask(title="Implement solution", description="Write the code changes"),
                    SubTask(title="Add tests", description="Write test coverage"),
                ],
            ),
            final_answer=f"[DRY RUN] Task planned: {task.description}",
            success=True,
        )

    # MAJ-08: Enforce token budget from settings
    max_tokens = settings.max_tokens_per_task

    tier_config = _get_tier_config(task.tier)
    resolved_model, base_url, _use_json_mode = resolve_model(tier_config.model)

    await logger.ainfo(
        "conductor_start",
        tier=tier_config.tier,
        model=resolved_model,
        base_url=base_url or "default",
        json_mode=True,
        max_tokens=max_tokens,
        description=task.description[:DESCRIPTION_LOG_PREVIEW_LEN],
    )

    call = build_conductor(model=resolved_model, base_url=base_url)

    constraints_text = "\n".join(f"- {c}" for c in task.constraints) if task.constraints else "None"
    prompt = (
        f"Task: {task.description}\n\nWorkspace: {task.workspace}\nConstraints:\n{constraints_text}"
    )

    result = await _run_with_retry(
        call,
        prompt,
        tier_config,
        max_tokens=max_tokens,
        on_response=on_response,
        governed_egress=governed_egress,
        invocation_identity=invocation_identity,
        workspace_id=workspace_id,
        project_id=project_id,
        router=router,
    )
    await logger.ainfo("conductor_complete", success=result.success)
    return result
