"""Gateway-backed ``llm_call`` for real benchmark evaluation.

`maistro_evolve`'s benchmark runners score a genome by calling an async
``llm_call(messages, *, temperature, max_tokens) -> str`` against a model — but
only when one is supplied. Given ``llm_call=None`` they fall back to a heuristic
(near-noise) score. `RsiCycle` used to pass nothing, so its "real benchmarks"
were never actually real. This module builds the missing callable by delegating
every model request to the approved gateway Provider seam
(``maistro.capabilities.providers.llm_gateway.execute_model_chat``), so no raw
model HTTP lives in ``maistro-rsi`` and every provider the gateway exposes is
reachable by model alias.

Reads the gateway URL/key from the environment at call time, so it never bakes
in config and picks up whatever the caller has loaded (e.g. from the engine .env).
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable

import httpx
import structlog

from maistro.capabilities.providers.llm_gateway import (
    GatewayEndpoint,
    LlmGatewayProvider,
    ModelChatRequest,
    execute_model_chat,
)
from maistro.security.warden.detector import Warden
from maistro_rsi.harvest_boundary import AuditSink, HarvestCorrelation, WardenHarvestBoundary

logger = structlog.get_logger()

# What the evolve benchmark runners expect: given a chat-message list (and
# optional sampling params), return the model's text response.
LlmCall = Callable[..., Awaitable[str]]


def _gateway_base() -> str:
    return (
        os.environ.get("LITELLM_URL")
        or os.environ.get("LITELLM_BASE_URL")
        or os.environ.get("LITELLM_PROXY_URL")
        or ""
    ).rstrip("/")


def _gateway_key() -> str:
    return os.environ.get("LITELLM_MASTER_KEY") or os.environ.get("LITELLM_PROXY_KEY") or ""


def make_gateway_llm_call(
    model: str,
    *,
    timeout: float = 60.0,
    on_response: Callable[[dict[str, object], httpx.Response], None] | None = None,
    correlation: HarvestCorrelation | None = None,
    audit_sink: AuditSink | None = None,
) -> LlmCall:
    """Return an async ``llm_call`` that routes to ``model`` via the gateway.

    The URL/key are resolved on each call (not captured here), so the callable
    keeps working if the environment is populated after it's constructed.

    `on_response`, if given, is invoked with the parsed body and the raw response
    right after the request succeeds — the same additive quota-recording seam
    `pm_llm_call.maistro_llm_call`/`conductor._call_gateway` expose, so RSI-cycle
    evaluation traffic can feed `maistro.quota.recorder` too. A failing hook is
    logged and swallowed since instrumentation on an already-successful call must
    never turn into a failure the caller has to handle.
    """

    boundary = WardenHarvestBoundary(
        Warden(),
        correlation=correlation or HarvestCorrelation(candidate_id=model),
        audit_sink=audit_sink,
    )

    async def llm_call(
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> str:
        # The gateway is the last shared seam before RSI evaluation context
        # reaches a model. Scan the exact structured messages, including keys,
        # filenames, tool fields, and nested values, before doing any I/O.
        admission = await boundary.scan(messages)
        if not admission.admitted:
            from maistro_rsi.harvest_boundary import HarvestInputRefused

            raise HarvestInputRefused(admission)
        base = _gateway_base()
        if not base:
            raise RuntimeError(
                "LiteLLM gateway not configured — set LITELLM_URL (+ LITELLM_MASTER_KEY). "
                "Benchmark scoring needs a live gateway to be real."
            )
        provider = LlmGatewayProvider(None, model=model)
        request = ModelChatRequest(
            model=model,
            messages=[dict(m) for m in messages],
            temperature=temperature,
            max_tokens=max_tokens,
            protocol="chat_completions",
        )
        endpoint = GatewayEndpoint(
            base_url=base,
            api_key=_gateway_key(),
            timeout_s=timeout,
        )
        data = await execute_model_chat(provider, request, endpoint=endpoint)
        if on_response is not None:
            from maistro.capabilities.providers.llm_gateway import last_gateway_response_headers

            headers = last_gateway_response_headers()
            resp = httpx.Response(200, headers=headers)
            try:
                on_response(data, resp)
            except Exception:
                await logger.awarning("rsi_gateway_on_response_hook_failed", exc_info=True)
        choices = data.get("choices")
        first = choices[0] if isinstance(choices, list) and choices else {}
        message = first.get("message") if isinstance(first, dict) else {}
        content = str(message.get("content") or "") if isinstance(message, dict) else ""

        usage_raw = data.get("usage")
        usage = usage_raw if isinstance(usage_raw, dict) else {}
        llm_call.usage_input += int(usage.get("prompt_tokens") or 0)  # type: ignore[attr-defined]
        llm_call.usage_output += int(usage.get("completion_tokens") or 0)  # type: ignore[attr-defined]
        details_raw = usage.get("completion_tokens_details")
        details = details_raw if isinstance(details_raw, dict) else {}
        reasoning = int(details.get("reasoning_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        if reasoning and not content.strip():
            await logger.awarning(
                "gateway_output_starved_by_reasoning",
                model=model,
                reasoning_tokens=reasoning,
                completion_tokens=completion,
                max_tokens=max_tokens,
                hint="raise max_tokens or lower reasoning_effort",
            )
        elif reasoning:
            await logger.adebug(
                "gateway_token_split",
                model=model,
                reasoning_tokens=reasoning,
                output_tokens=completion - reasoning,
            )
        return content

    llm_call.usage_input = 0  # type: ignore[attr-defined]
    llm_call.usage_output = 0  # type: ignore[attr-defined]
    return llm_call
