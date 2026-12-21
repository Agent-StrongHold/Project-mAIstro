"""Per-node compatibility for pre-canonical Hive DAG definitions.

This module deliberately owns no graph traversal, dependency scheduling, Run
lifecycle, or terminal-state decisions. It adapts one legacy Hive DAG node to
the canonical ``BaseNode`` contract so ``run_durable_graph`` can remain the
only physical Graph execution authority.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel, ConfigDict

from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import register_boot_binding
from maistro.capabilities.effect_context import (
    CapabilityEffectContext,
    default_effect_context,
)
from maistro.graph.nodes.base import BaseNode, NodeContext
from maistro.graph.policies import DEFAULT_NODE_TIMEOUT_S, resolve_node_timeout_s
from maistro.http import shared_client
from services.governed_tools import hive_tool_reversibility, validate_hive_tool_arguments
from services.safe_projection import HOST_POLICY_NODE_REFUSAL
from services.tool_executor import ModelCall

logger = logging.getLogger(__name__)
OnResponseHook = Callable[[dict[str, Any], httpx.Response], None]
#: Live per-node progress sink (#1183): awaited with one event dict per node
#: transition. The canonical identity fields (`run_id`, `node_run_id`,
#: `attempt_id`) come from the executing `NodeContext`, so a stream consumer
#: can correlate live frames to durable Run/NodeRun/Attempt truth.
RunProgressHook = Callable[[dict[str, Any]], Any]
#: Longest node response carried verbatim in a live progress event (#1183).
#: Mirrors the projection store's per-event cap: a live frame is a progress
#: signal, not the record, and an uncapped copy of every response in the
#: bounded progress channel would let one chatty node own server memory.
#: The full text stays in the canonical NodeRun and the run record.
_PROGRESS_RESPONSE_MAX_CHARS = 2000
_CONTEXT_PREFIX = "__hive_context__::"


class StubLLMNotAllowedError(RuntimeError):
    """No LLM gateway is configured and the explicit stub opt-in is off."""


STUB_LLM_REFUSAL = (
    "No LLM gateway is configured: neither LITELLM_API_BASE nor LITELLM_PROXY_URL "
    "is set. Refusing to run against a stub LLM, because a stub answer is noise "
    "and would look like a real result. Either set LITELLM_API_BASE (with "
    "LITELLM_API_KEY) to a real gateway, or set ALLOW_STUB_LLM=true "
    "(Settings.allow_stub_llm) to explicitly opt in to clearly-labelled stub "
    "responses."
)


def llm_gateway_configured() -> bool:
    return bool(os.environ.get("LITELLM_API_BASE") or os.environ.get("LITELLM_PROXY_URL"))


def stub_llm_allowed() -> bool:
    try:
        from config import get_settings

        return bool(get_settings().allow_stub_llm)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("allow_stub_llm_settings_unavailable: %s", exc)
        return False


def refuse_ungoverned_llm(_on_response: OnResponseHook | None = None) -> Any:
    """Preserve the unconfigured-gateway refusal and explicit stub opt-in without opening raw egress."""
    if not llm_gateway_configured():
        if not stub_llm_allowed():
            logger.error("llm_not_configured_refusing_stub")
            raise StubLLMNotAllowedError(STUB_LLM_REFUSAL)

        async def _stub_llm(messages: list[dict], **kwargs: Any) -> str:
            logger.warning("llm_stub_response_emitted (ALLOW_STUB_LLM opt-in is on)")
            return json.dumps({"response": "stub: no LLM configured", "done": True, "stub": True})

        return _stub_llm
    raise RuntimeError("governed model authority unavailable for DAG node")


_NODE_SCRIPT = """
import json, os, sys
import httpx

base = os.environ.get("LITELLM_API_BASE", "").rstrip("/")
if not base.endswith("/v1"):
    base += "/v1"
key = os.environ.get("LITELLM_API_KEY", "")
model = os.environ.get("DAG_NODE_MODEL", "gemini-3.5-flash")
system = os.environ.get("DAG_NODE_SYSTEM", "")
task = os.environ.get("DAG_NODE_TASK", "")
context = os.environ.get("DAG_NODE_CONTEXT", "")
# Fallback mirrors the policy default for a bare sandbox run; canonical
# execution always passes DAG_NODE_TIMEOUT_S (resolved by maistro.graph.policies).
timeout = float(os.environ.get("DAG_NODE_TIMEOUT_S", "120"))
user = "Task: " + task + "\\n\\nContext:\\n" + context
r = httpx.post(
    base + "/chat/completions",
    headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    json={
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    },
    timeout=timeout,
)
r.raise_for_status()
data = r.json()
print(json.dumps({"content": data["choices"][0]["message"]["content"], "usage": data.get("usage")}))
"""


def declared_raw_node_timeout_s(node: Mapping[str, Any]) -> float:
    """The effective per-node timeout for one legacy raw node.

    ``config.timeout_s`` resolves through the canonical bounded policy
    (``maistro.graph.policies``); a node that declares nothing keeps the
    incumbent default. This replaces the hard-coded 120-second constants this
    module used to carry: the policy module is the only place the default
    lives, so a declared value reaches the sandbox script, the isolation
    executor, and the HTTP client as one number, and none of them can extend
    work past the canonical Attempt deadline the durable walker enforces from
    the same declaration (#1184).
    """
    config = node.get("config")
    declared = config.get("timeout_s") if isinstance(config, Mapping) else None
    return resolve_node_timeout_s(declared)


def _parse_node_script_output(raw_output: str) -> tuple[str, dict[str, Any] | None]:
    try:
        envelope = json.loads(raw_output.strip())
        return str(envelope.get("content") or ""), envelope.get("usage")
    except (json.JSONDecodeError, AttributeError, TypeError):
        return raw_output.strip(), None


def _run_node_subprocess(
    node: dict[str, Any],
    task_desc: str,
    context: str,
    base_env: dict[str, str],
    execution_mode: str = "autonomous",
) -> dict[str, Any]:
    """Execute one compatibility node inside the configured isolation provider."""
    import asyncio as _aio

    from services.hyperlight_executor import get_executor

    model = node.get("model", "gemini-3.5-flash")
    timeout_s = declared_raw_node_timeout_s(node)
    node_env = {
        **base_env,
        "DAG_NODE_MODEL": model,
        "DAG_NODE_SYSTEM": node.get("prompt", "") or "",
        "DAG_NODE_TASK": task_desc,
        "DAG_NODE_CONTEXT": context[:2000],
        # Same resolved policy value the walker enforces at the Attempt
        # boundary; the in-sandbox HTTP read cannot outwait the canonical
        # deadline that is actually in charge (#1184).
        "DAG_NODE_TIMEOUT_S": str(timeout_s),
    }
    try:
        executor = get_executor()
        result = _aio.run(
            executor.execute_node(
                _NODE_SCRIPT,
                env=node_env,
                timeout_s=int(timeout_s),
                allow_network=True,
                mode=execution_mode,
            )
        )
        if result["success"]:
            content, usage = _parse_node_script_output(result["output"])
            return {
                "role": node.get("role", "worker"),
                "response": content,
                "success": True,
                "isolation": result.get("isolation", "unknown"),
                "usage": usage,
                "model": model,
            }
        return {
            "role": node.get("role", "worker"),
            "response": result.get("error", "")[:500],
            "success": False,
            "isolation": result.get("isolation", "unknown"),
            "model": model,
        }
    except Exception as exc:
        return {
            "role": node.get("role", "worker"),
            "response": str(exc),
            "success": False,
            "model": model,
        }


async def _tool_web_search(
    tool_config: dict[str, Any],
    parent_outputs: dict[str, Any],
    task_desc: str,
    *,
    model_call: ModelCall | None = None,
) -> str:
    iterate_over = tool_config.get("iterate_over", "")
    queries: list[str] = []
    if iterate_over and "." in iterate_over:
        src_node, src_field = iterate_over.split(".", 1)
        src_data = parent_outputs.get(src_node, "")
        try:
            parsed = json.loads(src_data) if isinstance(src_data, str) else src_data
            queries = parsed.get(src_field, []) if isinstance(parsed, dict) else []
        except (json.JSONDecodeError, AttributeError):
            queries = [task_desc]
    elif tool_config.get("queries_from_input"):
        template = tool_config.get("query_template", "{input}")
        queries = [template.replace("{input}", task_desc)]
    if not queries:
        queries = [task_desc]

    from services.tool_executor import web_search

    all_results = []
    max_r = tool_config.get("max_results", 5)
    # Validate the entire batch before its first effect: a malformed later
    # parent-derived query must not leave a partially executed tool batch.
    for query in queries[:5]:
        validate_hive_tool_arguments("web_search", {"query": query, "max_results": max_r})
    for query in queries[:5]:
        model_kwargs = {"model_call": model_call} if model_call is not None else {}
        all_results.append(await web_search(query, max_results=max_r, **model_kwargs))
    return json.dumps(all_results, indent=2)


async def _tool_clarify(
    tool_config: dict[str, Any], task_desc: str, *, model_call: ModelCall | None = None
) -> str:
    from services.tool_executor import clarify

    questions = tool_config.get("questions", [])
    validate_hive_tool_arguments(
        "clarify", {"questions": questions, "context": {"input": task_desc}}
    )
    model_kwargs = {"model_call": model_call} if model_call is not None else {}
    answers = await clarify(questions, {"input": task_desc}, **model_kwargs)
    return "\n".join(
        f"Q: {question}\nA: {answers.get(str(index + 1), answers.get(question, 'Not specified'))}\n"
        for index, question in enumerate(questions)
    )


async def _tool_browse_url(tool_config: dict[str, Any]) -> str:
    from services.tool_executor import browse_url

    arguments = {
        "url": tool_config.get("url", ""),
        "task": tool_config.get("task", "Extract key information"),
    }
    validate_hive_tool_arguments("browse_url", arguments)
    result = await browse_url(arguments["url"], arguments["task"])
    return json.dumps(result, indent=2)


_MUTATING_LEGACY_TOOLS = frozenset({"jira_write", "deploy", "git_push", "file_write"})


class _LegacyToolProvider:
    """Provider metadata for one legacy tool inside the canonical boundary."""

    def __init__(self, tool_name: str) -> None:
        self._tool_name = tool_name

    @property
    def name(self) -> str:
        return f"legacy:{self._tool_name}"

    @property
    def slot(self) -> str:
        return f"legacy_tool:{self._tool_name}"

    @property
    def trust_tier(self) -> str:
        return "t1"

    def requires(self) -> tuple[str, ...]:
        return ()

    async def healthcheck(self) -> Any:
        from maistro.capabilities.types import ProviderHealth

        return ProviderHealth(healthy=True)


def _legacy_tool_effect(tool_name: str) -> str:
    return "mutate" if tool_name in _MUTATING_LEGACY_TOOLS else "network"


#: Per-tool node adapters (#3133). The mapping — not an if/elif chain in the
#: dispatcher — is what makes the legacy tool node extensible: a tool either
#: declares an adapter here or uses the generic single-argument convention
#: below, and neither path edits `_call_tool_node`.
_TOOL_NODE_INVOKERS: dict[str, Callable[..., Awaitable[str]]] = {
    "web_search": lambda cfg, parents, task, mc: _tool_web_search(
        cfg, parents, task, model_call=mc
    ),
    "clarify": lambda cfg, parents, task, mc: _tool_clarify(cfg, task, model_call=mc),
    "browse_url": lambda cfg, parents, task, mc: _tool_browse_url(cfg),
}


async def _call_tool_node(
    node: dict[str, Any],
    nid: str,
    inbound: dict[str, set[str]],
    results: dict[str, dict[str, Any]],
    task_desc: str,
    *,
    model_call: ModelCall | None = None,
) -> str:
    """Run the historical tool adapter, without deciding authorization."""
    tool_name = str(node.get("tool") or "")
    from services.tool_executor import TOOLS

    spec = TOOLS.get(tool_name)
    if spec is None:
        raise LookupError(f"Unknown tool: {tool_name}")
    tool_config = node.get("tool_config", {})
    if not isinstance(tool_config, dict):
        tool_config = {}
    parent_outputs = {
        pid: results[pid]["response"]
        for pid in inbound.get(nid, set())
        if pid in results and results[pid].get("success")
    }
    invoker = _TOOL_NODE_INVOKERS.get(tool_name)
    if invoker is not None:
        return await invoker(tool_config, parent_outputs, task_desc, model_call)
    result = await spec.resolve()(task_desc)
    return json.dumps(result) if isinstance(result, dict) else str(result)


def _tool_model_caller(node: dict[str, Any], ctx: NodeContext, runtime: Any) -> ModelCall:
    """Bind model sub-effects to this node without granting model authority."""
    from maistro.capabilities.providers.llm_gateway import ModelChatRequest
    from services.governed_model import dag_tool_completion

    sequence = 0

    async def call(request: ModelChatRequest) -> str:
        nonlocal sequence
        if runtime is None:
            raise RuntimeError("model-backed DAG tool has no governed model runtime")
        config = node.get("config", {})
        configured_id = config.get("model_binding_id", "") if isinstance(config, dict) else ""
        binding_id = str(node.get("model_binding_id") or configured_id)
        sequence += 1
        return await dag_tool_completion(
            runtime,
            ctx=ctx,
            binding_id=binding_id,
            effect_key=f"legacy-tool:{node.get('tool')}:model:{sequence}",
            request=request,
            timeout_s=min(30.0, declared_raw_node_timeout_s(node)),
        )

    return call


async def _register_tool_binding(effects: CapabilityEffectContext, binding: Binding) -> Binding:
    """Reconcile simultaneous first registrations through the same strict check."""
    try:
        return await register_boot_binding(effects.bindings, binding)
    except ValueError:
        # Two first users can both observe no record before one wins put().
        # Re-read once through the canonical helper: only the exact immutable
        # definition can be reused. A conflict or revocation still refuses.
        return await register_boot_binding(effects.bindings, binding)


async def _run_tool_node(
    node: dict[str, Any],
    nid: str,
    inbound: dict[str, set[str]],
    results: dict[str, dict[str, Any]],
    task_desc: str,
    *,
    effect_context: CapabilityEffectContext | None = None,
    ctx: NodeContext | None = None,
    governed_runtime: Any | None = None,
) -> None:
    role = node.get("role", "worker")
    tool_name = str(node.get("tool") or "")
    try:
        from services.tool_executor import TOOLS

        if tool_name not in TOOLS:
            results[nid] = {
                "role": role,
                "response": f"Unknown tool: {tool_name}",
                "success": False,
            }
            return
        if ctx is not None:
            # Canonical NodeContext is the execution boundary. Even standalone
            # compatibility runs must use the canonical policy context rather
            # than falling back to a direct provider call when the Container is
            # not wired.
            effect_context = effect_context or default_effect_context()
            if not ctx.node_run_id or not ctx.attempt_id:
                raise RuntimeError(
                    "governed legacy tool call requires NodeRun and Attempt identity"
                )
            workspace_id = str(ctx.workspace_id or "hive-standalone-compat")
            project_id = str(ctx.project_id or "hive-standalone-compat")
            # Dispatcher membership is not a contract or an authorization
            # grant. Use the same host registry as Agent/chat admission and
            # refuse names with no schema before entering any provider code.
            reversibility = hive_tool_reversibility(tool_name)
            binding = Binding(
                workspace_id=workspace_id,
                project_id=project_id,
                binding_id=f"legacy-tool:{workspace_id}:{project_id}:{nid}:{tool_name}",
                node_id=nid,
                capability=f"legacy_tool:{tool_name}",
                config={"effect": _legacy_tool_effect(tool_name)},
            )
            # Repeated Runs reuse this immutable tool definition. A fresh
            # registration timestamp must not make the second Run fail.
            binding = await _register_tool_binding(effect_context, binding)
            provider = _LegacyToolProvider(tool_name)

            async def resolve(_binding: Binding) -> _LegacyToolProvider:
                return provider

            async def execute(_provider: Any, request: Any) -> str:
                scratch = {
                    pid: results[pid]
                    for pid in inbound.get(nid, set())
                    if pid in results and results[pid].get("success")
                }
                return await _call_tool_node(
                    node,
                    nid,
                    inbound,
                    scratch,
                    str(request["task"]),
                    model_call=_tool_model_caller(node, ctx, governed_runtime),
                )

            invocation = await effect_context.invocations.invoke(
                binding=binding,
                run_id=ctx.run_id,
                node_run_id=ctx.node_run_id,
                attempt_id=ctx.attempt_id,
                effect_key=f"legacy-tool:{tool_name}",
                request={
                    "_tool_name": tool_name,
                    "_tool_reversibility": reversibility.value,
                    "task": task_desc,
                    "tool_config": node.get("tool_config", {}),
                },
                resolver=resolve,
                executor=execute,
                actor_id=str(ctx.user_id or ""),
            )
            response = str(invocation.result or "")
        else:
            # Retired (#57): executing a shipped tool effect with no canonical
            # identity was the direct-effect bypass this issue closes. The
            # canonical production path (LegacyConductorNode) always supplies
            # NodeContext; a caller that cannot is refused rather than run
            # ungoverned.
            raise RuntimeError("governed legacy tool call requires NodeContext identity")
        results[nid] = {"role": role, "response": response, "success": True}
    except Exception as exc:
        logger.error("Tool node %s failed: %s", nid, exc)
        results[nid] = {"role": role, "response": f"Tool error: {exc}", "success": False}


def _node_reaches_the_world(config: Mapping[str, Any]) -> bool:
    """Whether the node's own declared capabilities can change the world.

    This is the host's reading of the DAG definition, not a caller label: the
    capabilities a node declares are part of the plan the host admitted. A
    node that can run shell commands, write files, or use credentials is
    irreversible, so the host tier for it resolves to an elevation tier and it
    runs sandboxed. A node that declares none of them is reversible and runs
    at the inline floor.
    """
    capabilities = config.get("capabilities", [])
    dangerous = any(c in ("shell", "file_write", "code_exec", "browser") for c in capabilities)
    needs_secrets = any(c in ("jira_write", "deploy", "git_push") for c in capabilities)
    needs_filesystem = any(
        c in ("code_exec", "file_write", "repo_clone", "pytest") for c in capabilities
    )
    return dangerous or needs_secrets or needs_filesystem


def _classify_node_execution(
    node: dict[str, Any], nid: str, *, host_mode: str | None = None
) -> str:
    """Choose isolation without treating request/config tiers as authority.

    ``host_mode`` is produced by Sentinel. Without it, compatibility callers
    fail closed to sandbox (and untrusted nodes block); ``execution_tier`` and
    ``tier_approved_by`` are metadata only.
    """
    config = node.get("config", {})
    if config.get("untrusted", False) and host_mode != "sandbox":
        logger.warning("node_blocked node=%s reason=host_policy_required", nid)
        return "blocked"
    if host_mode == "blocked":
        logger.warning("node_blocked node=%s reason=host_policy", nid)
        return "blocked"
    # A host can choose a stricter mode, but a request cannot lower this floor.
    if _node_reaches_the_world(config):
        return "sandbox"
    if host_mode in {"async", "sandbox"}:
        return host_mode
    logger.info("node_default_sandbox node=%s reason=host_policy_unavailable", nid)
    return "sandbox"


def _build_dependency_graph(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    """Compatibility-only dependency metadata; never used to schedule a Graph."""
    node_map = {node["id"]: node for node in nodes}
    inbound: dict[str, set[str]] = {node["id"]: set() for node in nodes}
    for edge in edges:
        src, dst = edge.get("from_node", ""), edge.get("to_node", "")
        if src and dst and src in node_map and dst in node_map:
            inbound[dst].add(src)
    return node_map, inbound


async def _run_llm_node(
    node: dict[str, Any],
    nid: str,
    inbound: dict[str, set[str]],
    results: dict[str, dict[str, Any]],
    task_desc: str,
    on_response: OnResponseHook | None = None,
    llm_builder: Callable[[OnResponseHook | None], Any] | None = None,
    *,
    effect_context: CapabilityEffectContext | None = None,
    ctx: NodeContext | None = None,
    governed_runtime: Any | None = None,
) -> None:
    role = node.get("role", "worker")
    if node.get("tool"):
        await _run_tool_node(
            node,
            nid,
            inbound,
            results,
            task_desc,
            effect_context=effect_context,
            ctx=ctx,
            governed_runtime=governed_runtime,
        )
        return
    model = node.get("model", os.environ.get("CHAT_DEFAULT_MODEL", "gemini-3.5-flash"))
    system = node.get("prompt", "") or f"You are a {node.get('name', 'worker')} agent."
    user_content = f"Task: {task_desc}"
    parent_outputs = [
        results[pid]["response"]
        for pid in inbound.get(nid, set())
        if pid in results and results[pid].get("success")
    ]
    if parent_outputs:
        user_content += "\n\nContext from previous steps:\n" + "\n---\n".join(parent_outputs[-3:])
    try:
        if governed_runtime is not None and ctx is not None and ctx.attempt_id:
            # Canonical cutover (#718): the physical model call crosses the
            # governed Binding -> Invocation egress, so its usage evidence is
            # recorded once by the Invocation authority's terminalization
            # recorder. This node supplies no callback of its own; the raw
            # builder below is the compatibility fallback for callers with no
            # canonical effect authority (standalone tests, direct calls).
            from services.governed_model import dag_node_completion

            response = await dag_node_completion(
                governed_runtime,
                run_id=ctx.run_id,
                node_run_id=ctx.node_run_id,
                attempt_id=ctx.attempt_id,
                node_id=nid,
                workspace_id=ctx.workspace_id or "default",
                project_id=ctx.project_id or "agent-runtime",
                system=system,
                user=user_content,
                model=model,
            )
        else:
            builder = (
                llm_builder
                if llm_builder is not None
                else (
                    _build_llm_call
                    if _build_llm_call is not _RAW_LLM_BUILDER
                    else refuse_ungoverned_llm
                )
            )
            response = await builder(on_response)(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_content},
                ],
                model=model,
                # The node's declared (resolved) timeout reaches the transport
                # as data. The durable walker enforces the same resolved value
                # as the Attempt's canonical deadline; a node-level transport
                # timeout can only agree with it or lose the race (#1184).
                timeout=declared_raw_node_timeout_s(node),
            )
        results[nid] = {"role": role, "response": response, "success": True, "model": model}
    except Exception as exc:
        results[nid] = {"role": role, "response": str(exc), "success": False, "model": model}


def _invoke_subprocess_usage_hooks(
    subprocess_nodes: list[str],
    results: dict[str, dict[str, Any]],
    on_response: OnResponseHook | None,
) -> None:
    if on_response is None:
        return
    for nid in subprocess_nodes:
        usage = results.get(nid, {}).get("usage")
        if usage is None:
            continue
        try:
            response = httpx.Response(200, json={"usage": usage})
            on_response({"usage": usage}, response)
        except Exception:
            logger.warning("graph_runner_subprocess_on_response_hook_failed", exc_info=True)


async def _run_subprocess_wave(
    subprocess_nodes: list[str],
    node_map: dict[str, dict[str, Any]],
    inbound: dict[str, set[str]],
    results: dict[str, dict[str, Any]],
    task_desc: str,
    node_env: dict[str, str],
    execution_mode: str = "autonomous",
    on_response: OnResponseHook | None = None,
) -> None:
    """Compatibility helper retained for tests; canonical execution never calls it."""
    for nid in subprocess_nodes:
        context = "\n---\n".join(
            results[pid]["response"]
            for pid in inbound.get(nid, set())
            if pid in results and results[pid].get("success")
        )
        results[nid] = await asyncio.to_thread(
            _run_node_subprocess,
            node_map[nid],
            task_desc,
            context,
            node_env,
            execution_mode,
        )
    _invoke_subprocess_usage_hooks(subprocess_nodes, results, on_response)


def _build_llm_call(on_response: OnResponseHook | None = None):
    base = os.environ.get("LITELLM_API_BASE") or os.environ.get("LITELLM_PROXY_URL") or ""
    raw_key = os.environ.get("LITELLM_API_KEY") or os.environ.get("LITELLM_PROXY_KEY") or ""
    model = os.environ.get("CHAT_DEFAULT_MODEL", "gemini-3.5-flash")
    if not base:
        if not stub_llm_allowed():
            logger.error("llm_not_configured_refusing_stub")
            raise StubLLMNotAllowedError(STUB_LLM_REFUSAL)

        async def _stub_llm(messages: list[dict], **kwargs: Any) -> str:
            logger.warning("llm_stub_response_emitted (ALLOW_STUB_LLM opt-in is on)")
            return json.dumps({"response": "stub: no LLM configured", "done": True, "stub": True})

        return _stub_llm
    if not base.endswith("/v1"):
        base = base.rstrip("/") + "/v1"

    async def _httpx_llm(messages: list[dict], **kwargs: Any) -> str:
        selected_model = kwargs.get("model", model)
        payload: dict[str, Any] = {
            "model": selected_model,
            "messages": messages,
            "temperature": kwargs.get("temperature", 0.3),
            "max_tokens": kwargs.get("max_tokens", 4096),
        }
        schema = kwargs.get("response_schema")
        payload["response_format"] = (
            {"type": "json_schema", "json_schema": {"name": "output", "schema": schema}}
            if schema
            else {"type": "json_object"}
        )
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {raw_key}"}
        # The declared per-node timeout when the caller resolved one; the
        # incumbent default otherwise. Never a local constant: the value comes
        # from the shared budget policy so the transport cannot disagree with
        # the canonical Attempt deadline (#1184).
        timeout_s = float(kwargs.get("timeout") or DEFAULT_NODE_TIMEOUT_S)
        async with shared_client(timeout=timeout_s) as client:
            response = await client.post(f"{base}/chat/completions", json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            if on_response is not None:
                try:
                    on_response(data, response)
                except Exception:
                    logger.warning("graph_runner_on_response_hook_failed", exc_info=True)
            content = data["choices"][0]["message"]["content"]
            logger.info(
                "graph_llm_response model=%s content_len=%d content_start=%s",
                selected_model,
                len(content) if content else 0,
                (content or "")[:100],
            )
            return content or ""

    return _httpx_llm


_RAW_LLM_BUILDER = _build_llm_call


class _LegacyInputs(BaseModel):
    model_config = ConfigDict(extra="allow")


class _LegacyOutput(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    response: str
    model: str | None = None
    isolation: str | None = None


def _context_from_inputs(inputs: BaseModel | Mapping[str, Any]) -> dict[str, str]:
    raw = inputs.model_dump() if isinstance(inputs, BaseModel) else dict(inputs)
    return {
        key[len(_CONTEXT_PREFIX) :]: str(value)
        for key, value in raw.items()
        if key.startswith(_CONTEXT_PREFIX)
    }


def _carry_context(
    inputs: BaseModel | Mapping[str, Any], node_id: str, response: str
) -> dict[str, str]:
    raw = inputs.model_dump() if isinstance(inputs, BaseModel) else dict(inputs)
    carried = {key: str(value) for key, value in raw.items() if key.startswith(_CONTEXT_PREFIX)}
    carried[f"{_CONTEXT_PREFIX}{node_id}"] = response
    return carried


class LegacyConductorNode(BaseNode[_LegacyInputs, _LegacyOutput]):
    """Execute exactly one legacy Hive node under a canonical NodeRun/Attempt."""

    kind: ClassVar[str] = "hive.legacy_node"
    input_schema: ClassVar[type[BaseModel]] = _LegacyInputs
    output_schema: ClassVar[type[BaseModel]] = _LegacyOutput
    display_name: ClassVar[str] = "Hive legacy node adapter"
    description: ClassVar[str] = "Compatibility adapter; canonical runtime owns traversal."
    external_io: ClassVar[bool] = True

    def __init__(
        self,
        *,
        raw_node: dict[str, Any],
        task_desc: str,
        node_env: dict[str, str],
        execution_mode: str,
        on_response: OnResponseHook | None,
        llm_builder: Callable[[OnResponseHook | None], Any] | None = None,
        effect_context: CapabilityEffectContext | None = None,
        governed_runtime: Any | None = None,
        progress: RunProgressHook | None = None,
        sentinel: Any = None,
        host_mode: str | None = None,
        principal_roles: tuple[str, ...] = (),
    ) -> None:
        self._raw_node = dict(raw_node)
        self._task_desc = task_desc
        self._node_env = dict(node_env)
        self._execution_mode = execution_mode
        self._on_response = on_response
        self._llm_builder = llm_builder
        self._effect_context = effect_context
        # GovernedModelRuntime composed from the live Container; when present
        # the node's model call crosses the canonical Invocation egress (#718)
        # and ``_llm_builder``/``_on_response`` stay compatibility fallbacks.
        self._governed_runtime = governed_runtime
        self._progress = progress
        self._sentinel = sentinel
        self._host_mode = host_mode
        # Host-resolved roles for the acting principal, resolved by the runner
        # from host records (the user store) keyed by the authenticated
        # user id -- never from request/manifest fields. Without them the
        # Sentinel permission gate (role intersection, fail-closed) denies
        # every node no matter what the deployment configures, so the gate
        # this adapter consults would be unsatisfiable rather than strict.
        self._principal_roles = tuple(principal_roles)

    async def _emit_progress(self, event: dict[str, Any]) -> None:
        """Publish one live node transition; never fail the node for it.

        Progress fan-out is presentation, not execution truth: a slow or
        broken subscriber must not flip a NodeRun's outcome. Failures are
        logged and dropped, exactly like the `on_response` hook failures.
        """
        if self._progress is None:
            return
        try:
            await self._progress(event)
        except Exception:
            logger.warning(
                "graph_runner_progress_hook_failed node=%s", event.get("node_id"), exc_info=True
            )

    async def _execute(self, inputs: _LegacyInputs, ctx: NodeContext) -> _LegacyOutput:
        node_id = ctx.node_id
        host_mode: str | None = self._host_mode
        if self._sentinel is not None:
            from maistro.security.sentinel.authz_types import Principal, Tier
            from services.execution_mode import resolve_authorized_execution_mode

            config = self._raw_node.get("config", {})
            untrusted = bool(config.get("untrusted", False))
            principal = Principal(
                id=ctx.user_id or "anonymous",
                kind="human",
                roles=self._principal_roles,
                scopes=tuple(
                    value for value in (ctx.workspace_id, ctx.project_id, ctx.user_id) if value
                ),
            )
            host_mode = await resolve_authorized_execution_mode(
                self._sentinel,
                "graph.node.untrusted" if untrusted else "graph.node.execute",
                principal,
                args={"node_id": node_id, "artifact": self._task_desc},
                # The host's own reading of the node decides the floor it is
                # resolved at: a node whose declared capabilities can reach the
                # world is irreversible (the host tier resolves to an
                # elevation tier, so it runs sandboxed), and a node that
                # declares none of them is reversible (the host tier resolves
                # to the inline floor). The caller's ``execution_tier`` label
                # is not an input to either.
                reversibility="irreversible" if _node_reaches_the_world(config) else "reversible",
                # An untrusted node stays blocked unless the host states a tier
                # record for it; a trusted node takes the tier the host
                # policy resolves (no blanket elevation default).
                default=Tier.BLOCKED if untrusted else None,
            )
        tier = _classify_node_execution(self._raw_node, node_id, host_mode=host_mode)
        if tier == "blocked":
            # One sentence, defined once in the #2465 public-disclosure policy:
            # what the host raises here is exactly what the DAG receipt may
            # disclose — host-authored, names no node id, path or provider.
            # The projection (safe_projection.public_failure_text) matches
            # this sentence, so editing it moves both ends together.
            raise PermissionError(HOST_POLICY_NODE_REFUSAL)

        role = str(self._raw_node.get("role", "worker"))
        await self._emit_progress(
            {
                "kind": "node_started",
                "run_id": ctx.run_id,
                "node_run_id": ctx.node_run_id,
                "attempt_id": ctx.attempt_id,
                "node_id": node_id,
                "role": role,
            }
        )
        try:
            output = await self._run_node_tier(inputs, ctx, node_id=node_id, tier=tier)
        except Exception:
            # One failure signal per started node, whatever the failure was,
            # so a live consumer never waits on a node that will never answer
            # (#1183). CancelledError is BaseException: a cancelled node is
            # not a node that failed, and its Run's cancellation is reported
            # by the Run itself.
            await self._emit_progress(
                {
                    "kind": "node_failed",
                    "run_id": ctx.run_id,
                    "node_run_id": ctx.node_run_id,
                    "attempt_id": ctx.attempt_id,
                    "node_id": node_id,
                    "role": role,
                }
            )
            raise
        await self._emit_progress(
            {
                "kind": "node_completed",
                "run_id": ctx.run_id,
                "node_run_id": ctx.node_run_id,
                "attempt_id": ctx.attempt_id,
                "node_id": node_id,
                "role": role,
                "response": output.response[:_PROGRESS_RESPONSE_MAX_CHARS],
                **(
                    {"response_truncated": True}
                    if len(output.response) > _PROGRESS_RESPONSE_MAX_CHARS
                    else {}
                ),
            }
        )
        return output

    async def _run_node_tier(
        self,
        inputs: _LegacyInputs,
        ctx: NodeContext,
        *,
        node_id: str,
        tier: str,
    ) -> _LegacyOutput:
        """Execute one classified node tier; raises on failure."""
        parent_outputs = _context_from_inputs(inputs)
        if tier == "sandbox":
            context = "\n---\n".join(parent_outputs.values())
            result = await asyncio.to_thread(
                _run_node_subprocess,
                self._raw_node,
                self._task_desc,
                context,
                self._node_env,
                self._execution_mode,
            )
            _invoke_subprocess_usage_hooks([node_id], {node_id: result}, self._on_response)
        else:
            scratch: dict[str, dict[str, Any]] = {
                source: {"response": value, "success": True}
                for source, value in parent_outputs.items()
            }
            inbound = {node_id: set(parent_outputs)}
            await _run_llm_node(
                self._raw_node,
                node_id,
                inbound,
                scratch,
                self._task_desc,
                on_response=self._on_response,
                llm_builder=self._llm_builder,
                effect_context=self._effect_context,
                ctx=ctx,
                governed_runtime=self._governed_runtime,
            )
            result = scratch[node_id]

        if not result.get("success"):
            raise RuntimeError(str(result.get("response") or result.get("error") or "node failed"))
        response = str(result.get("response") or "")
        return _LegacyOutput.model_validate(
            {
                "role": str(result.get("role") or self._raw_node.get("role") or "worker"),
                "response": response,
                "model": result.get("model") or self._raw_node.get("model"),
                "isolation": result.get("isolation"),
                **_carry_context(inputs, node_id, response),
            }
        )
