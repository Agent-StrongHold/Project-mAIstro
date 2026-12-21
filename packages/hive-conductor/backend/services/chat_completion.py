"""PM Fleet chat completion — real PM agent with real tools.

This is not a generic chatbot. It knows your program, has access to your
Jira/Confluence via stored credentials, and can take real actions.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Any

from adapters.llm_http import HttpOpenAIProtocolLLM
from adapters.telemetry_langfuse import telemetry
from config import get_settings
from fastapi import HTTPException
from models.schemas import ChatCompletionRequest
from protocols.llm import LLMPort
from routes.audit import log_audit

from maistro.capabilities.model_chat import GovernedModelChatClient
from maistro.http import shared_client
from services.agent_materialization import (
    AgentDefinitionRejected,
    AgentScannerUnavailable,
    ScanBudgetExceeded,
    chat_agent_id,
    delete_agent_definition,
    materialize_runtime,
    update_agent_definition,
    upsert_agent_definition,
)
from services.airtable_cache import get_airtable_base_tables_json, get_airtable_records_json
from services.chat_gate import (
    TOOL_EFFECT_MUTATE,
    TOOL_EFFECTS,
    _workflow_request_digest,
    gate_tool_dispatch,
    gate_untrusted,
    new_gate_id,
    refusal_content,
    register_tool_effect,
    tool_effect,
)
from services.chat_runs import RETRY_AFTER_SECONDS
from services.owned_records import Owner, owned_memory_entries
from services.secrets import litellm_api_key as _resolve_litellm_api_key
from services.tool_primitives import (
    AIRTABLE_PROVIDER_IDS,
    CONFLUENCE_PROVIDER_IDS,
    JIRA_PROVIDER_IDS,
    ToolCallContext,
    ToolCredentialResolver,
)

logger = logging.getLogger("hive.chat")

#: The Workspace the current chat turn belongs to, when its caller named one.
#: `ChatCompletionRequest` deliberately allows extra fields -- the same
#: mechanism `tools_scope` rides on -- so a trusted internal caller can scope
#: a turn; the agent-button tools read this when they create/update/remove
#: roster rows so a chat-created agent lands inside the workspace the chat was
#: about instead of always leaking into the global roster. Unset, rows stay
#: global, the scope they had before. Set unconditionally at the top of both
#: entry points, so every request overwrites whatever the task saw before;
#: direct `_execute_tool` calls outside a turn read the None default.
_chat_workspace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "chat_tool_workspace_id", default=None
)

#: The Project this chat turn is about (#2556), when the caller names one.
#: The same discipline as `_chat_workspace_id`: set unconditionally at the top
#: of both entry points, read by the Project composition tools as the turn's
#: binding — never a model argument, so the model cannot aim a composition at
#: a Project the turn is not about. The binding is still only a *claim* until
#: the tool authorizes it: the handler re-resolves the caller's canonical
#: access and refuses a foreign or missing Project like the HTTP routes do.
_chat_project_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "chat_tool_project_id", default=None
)


def _request_project_id(req: ChatCompletionRequest) -> str | None:
    """The Project this chat turn belongs to, when the caller names one."""
    project = (req.model_extra or {}).get("project_id")
    if isinstance(project, str) and project.strip() and ":" not in project:
        return project.strip()
    return None


def _request_workspace_id(req: ChatCompletionRequest) -> str | None:
    """The workspace this chat turn belongs to, when the caller names one."""
    workspace = getattr(req, "workspace_id", None)
    if isinstance(workspace, str) and workspace.strip():
        return workspace.strip()
    return None


def build_llm_port() -> LLMPort:
    s = get_settings()
    base = os.environ.get("LITELLM_API_BASE") or (s.litellm_api_base or "").strip()
    key = _resolve_litellm_api_key(s) or os.environ.get("LITELLM_PROXY_KEY")
    if not base:
        base = os.environ.get("LITELLM_PROXY_URL")
    if not base or not key:
        # Fail closed (#1084 gap 2): an unconfigured model door must never
        # answer an admitted turn with a success-shaped stub. The 503 escapes
        # through `execute_turn`, which closes the admitted Run as failed — a
        # retryable refusal with zero model effects, the same contract the
        # admission boundary already gives an inadmissible turn.
        raise HTTPException(
            status_code=503,
            detail=(
                "model egress is not configured (set LITELLM_API_BASE and its "
                "key); the turn was admitted but never dispatched to a model"
            ),
            headers={"Retry-After": RETRY_AFTER_SECONDS},
        )

    # Prefer the real Container's registry, Binding store, and Invocation
    # ledger. The no-engine fallback composes the same core seam for dev
    # processes; it never restores adapter-owned HTTP dispatch.
    client = None
    try:
        from services.engine import get_engine

        container = getattr(get_engine().agent_port, "container", None)
        if container is not None:
            client = GovernedModelChatClient(
                container.model_chat_egress,
                container.model_chat_binding,
                protocol=s.llm_http_variant,
            )
    except Exception:
        client = None
    return HttpOpenAIProtocolLLM(
        base_url=base,
        api_key=key,
        variant=s.llm_http_variant,
        client=client,
    )


def conversation_only(req: ChatCompletionRequest) -> ChatCompletionRequest:
    """Return a request that cannot advertise or carry tool capabilities.

    `ChatCompletionRequest` allows extra fields because several UIs attach
    presentation metadata such as `tools_scope`. Those extras are intentionally
    discarded at this trust boundary so a caller cannot smuggle a tool-enabled
    mode into the raw LLM request. The user's messages/sampling controls remain
    intact, and an omitted model resolves through the configured deployment
    default just as it did before containment.

    It lives beside `build_llm_port` rather than in a route module because two
    routes need it: chat's `/complete` and `/stream`, and voice's `/intent`
    (#440). A containment rule that each caller restates is a containment rule
    that eventually differs between callers.
    """
    return ChatCompletionRequest(
        messages=req.messages,
        model=req.model or get_settings().chat_default_model,
        stream=False,
        temperature=req.temperature,
        max_tokens=req.max_tokens,
        tools=None,
    )


def _get_program_context(user_id: str) -> dict[str, Any]:
    """Load the user's program context for system prompt injection."""
    try:
        from services import program_store as prog

        ctx = prog.get_context(user_id)
        return {
            "program_name": ctx.program_name,
            "goals": ctx.goals,
            "tools": ctx.tools,
            "constraints": ctx.constraints,
            "stakeholders": ctx.stakeholders,
            "summary": ctx.summary,
            "recent_guidance": ctx.guidance_log[-3:],
        }
    except Exception:
        return {}


def _get_jira_pat(user_id: str) -> str | None:
    """Pull Jira PAT from env (CI/CD) or encrypted credential store."""
    import os

    env_pat = os.environ.get("JIRA_PAT") or os.environ.get("ATLASSIAN_API_TOKEN")
    if env_pat:
        return env_pat
    try:
        from services import user_credentials as cred_svc

        store = cred_svc.get_credential_store()
        if store is None:
            return None
        resolver = ToolCredentialResolver(store)
        return resolver.first_secret(ToolCallContext(user_id), JIRA_PROVIDER_IDS)
    except Exception:
        return None


def _get_airtable_creds(user_id: str) -> tuple[str | None, str | None]:
    """Pull Airtable credentials for exactly ``user_id``.

    ``AIRTABLE_*`` environment credentials are retained only for an explicitly
    enabled, single-user deployment with at most one stored principal. They are
    never a fallback on an authenticated multi-user request.
    """
    import os

    try:
        import stores

        from services import user_credentials as cred_svc

        if _single_user_airtable_env_enabled(user_id):
            env_token = os.environ.get("AIRTABLE_TOKEN") or os.environ.get("AIRTABLE_API_KEY")
            if env_token:
                return env_token, os.environ.get("AIRTABLE_BASE_ID", "")

        store = cred_svc.get_credential_store()
        if store is None:
            return None, None
        context = ToolCallContext(user_id)
        resolver = ToolCredentialResolver(store)
        token = resolver.first_secret(context, AIRTABLE_PROVIDER_IDS)
        if not token:
            return None, None
        config_raw = stores.user_provider_config.get(f"{user_id}:airtable")
        base_id = config_raw.get("base_id") if isinstance(config_raw, dict) else ""
        return token, base_id.split("/")[0] if base_id else ""
    except Exception:
        return None, None


def _single_user_airtable_env_enabled(user_id: str) -> bool:
    """Gate legacy process-wide Airtable env vars to an explicit one-user mode."""
    import os

    if os.environ.get("AIRTABLE_SINGLE_USER_MODE", "").lower() not in {"1", "true", "yes"}:
        return False
    try:
        import stores

        principals = tuple(stores.users.keys())
        return len(principals) <= 1 and (not principals or user_id in principals)
    except Exception:
        return False


def _build_system_prompt(user_id: str) -> str:  # noqa: C901  many optional prompt sections
    """Build a PM-specific system prompt with program context."""
    from datetime import UTC, datetime

    ctx = _get_program_context(user_id)
    today = datetime.now(UTC).strftime("%A, %B %d, %Y")
    base = (
        f"Today's date is {today}. Your training data has a knowledge cutoff well before this date — "
        "treat anything you'd otherwise call 'upcoming' or 'in the future' as something that may have already "
        "happened, and use web_search to check rather than assuming your training data is current. "
        "You are a Fantasia orchestration assistant — an AI that helps conduct agent workflows. "
        "You have general-purpose tools: web_search and browse_url (live web — use these for anything that "
        "could be outdated: current events, recent results, prices, schedules, fast-moving docs), "
        "agent management (create/modify/remove/list_agent_buttons), "
        "runtime metrics (query_metrics — latency p50/p95/p99, TTFT, tokens, cost, success rate), "
        "memory (memory_add, memory_search, memory_delete — persistent knowledge base), "
        "profile (profile_get, profile_set, profile_delete — structured user profile), "
        "workflows (list_workflows, create_workflow, run_workflow, update_eval — DAG execution and hill-climbing), "
        "and dashboard widgets (create_dashboard_widget). "
        "You ALSO have integration tools — Jira (poll_jira, search_jira, get_issue, check_blockers), "
        "Confluence (search_confluence), and Airtable (airtable_query) — but these only work if the user has "
        "connected those services under Credentials; if a call returns a 'not configured' error, tell the user "
        "plainly and move on instead of retrying. Only reach for Jira/Confluence/Airtable when the user's "
        "question is actually about their connected project-tracking data (sprints, tickets, blockers, a "
        "specific Airtable base) — for general research or open-ended questions, use web_search instead, or "
        "memory_search if it's something you'd have saved earlier. "
        "When the user asks about performance, latency, TTFT, cost, or runtime data — use query_metrics. "
        "When they tell you something about themselves, their project, or preferences — use profile_set to save it. "
        "Workspace restore phrases: 'hold onto my sessions longer' / 'take me back when I come back' → "
        "profile_set workspace_restore_aggressiveness=generous (expands the restore window); "
        "'always open this Workspace to Goals' → workspace_default_landing=/goals; "
        "'go back to Home by default' → workspace_default_landing=/home. "
        "When you need context about the user or project — use profile_get first. "
        "For freeform notes/facts that don't fit profile fields — use memory_add. "
        "When they ask to forget something — use memory_delete or profile_delete. "
        "When they correct you — infer the preference and update the profile. "
        "When they ask about Jira issues or blockers — use the Jira tools. "
        "When they ask to create or modify agents — use the agent tools. "
        "Be agent/DAG/workflow-forward: chat is the entry point, not the destination. When a request is "
        "multi-step, will recur, or could be handed off, don't just answer once — propose wrapping it as a "
        "reusable agent (create_agent_button) or a DAG workflow (create_workflow, then run_workflow), and do it "
        "if the user agrees. Check list_agent_buttons / list_workflows first so you reuse or extend what "
        "already exists instead of duplicating it. "
        "Be concise and actionable. Never say you can't do something if you have a tool for it, "
        "unless that tool requires a connection the user hasn't configured. "
        "You ARE the dashboard — you can read and surface any data the system tracks."
    )
    # Inject the stored profile. Read through to the store on every call: the
    # process cache this replaces is what let the panel and the chat tools hold
    # different answers without either noticing (#699).
    from services import profile_store

    profile = profile_store.preferences(user_id) if user_id else {}
    if profile:
        filled = {k: v for k, v in profile.items() if v}
        if filled:
            base += "\n\nUser profile:"
            for k, v in filled.items():
                base += f"\n- {k}: {v}"
    if ctx.get("program_name"):
        base += f"\n\nProgram: {ctx['program_name']}"
    if ctx.get("goals"):
        base += f"\nGoals: {', '.join(ctx['goals'])}"
    if ctx.get("tools"):
        base += f"\nTeam tools: {', '.join(ctx['tools'])}"
    if ctx.get("stakeholders"):
        base += f"\nStakeholders: {', '.join(ctx['stakeholders'])}"
    if ctx.get("constraints"):
        base += f"\nConstraints: {', '.join(ctx['constraints'])}"
    if ctx.get("recent_guidance"):
        base += "\n\nRecent PM guidance (use this to shape priorities):"
        for g in ctx["recent_guidance"]:
            base += f"\n- {g}"
    workspace_id = _chat_workspace_id.get()
    if workspace_id:
        base += _stacked_decision_corrections_section(workspace_id)
    return base


def _stacked_decision_corrections_section(workspace_id: str) -> str:
    """Format #2828 rejection corrections for the Workspace Agent's next turn (#2885)."""
    try:
        from services.stacked_run_decisions import workspace_agent_corrections

        corrections = workspace_agent_corrections(workspace_id)
    except Exception:
        return ""
    if not corrections:
        return ""
    lines = [
        "\n\nDecision-stream corrections from denied dependent Runs "
        "(treat each rejection as a correction and adjust your approach):"
    ]
    for entry in corrections:
        lines.append(f"- Run {entry['run_id']}: {entry['corrective_result']}")
    return "\n".join(lines)


PM_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "poll_jira",
            "description": "Get issues assigned to the current user from Jira. Use when they ask about their work, sprint, or tasks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "max_results": {
                        "type": "integer",
                        "description": "Max issues to return (default 20)",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_jira",
            "description": "Search Jira with a JQL query or text. Use for specific queries like blockers, sprint issues, or project-scoped searches.",
            "parameters": {
                "type": "object",
                "properties": {
                    "jql": {
                        "type": "string",
                        "description": "JQL query (e.g. 'status = Blocked AND assignee = currentUser()')",
                    },
                    "text": {
                        "type": "string",
                        "description": "Free text search (alternative to JQL)",
                    },
                    "max_results": {"type": "integer", "description": "Max results (default 20)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_issue",
            "description": "Get full details of a specific Jira issue by key (e.g. PROJ-123).",
            "parameters": {
                "type": "object",
                "properties": {
                    "issue_key": {"type": "string", "description": "Jira issue key like PROJ-123"},
                },
                "required": ["issue_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_blockers",
            "description": "Find blocked or at-risk issues. Use when user asks about blockers, risks, or what's stuck.",
            "parameters": {
                "type": "object",
                "properties": {
                    "max_results": {"type": "integer", "description": "Max results (default 25)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_confluence",
            "description": "Search Confluence for documentation, specs, or meeting notes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {"type": "integer", "description": "Max results (default 10)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_as_action",
            "description": "Save the current action as a reusable agent. Use when the user says 'save that', 'do this again', 'every morning', etc. Pass the capability that was just used (e.g. poll_jira, check_blockers, search_jira, search_confluence, generate_exec_summary).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Short name for the button (e.g. 'Morning Standup Poll', 'Blocker Alert')",
                    },
                    "description": {
                        "type": "string",
                        "description": "What this button does when clicked",
                    },
                    "capability": {
                        "type": "string",
                        "description": "The tool to run when clicked: poll_jira, check_blockers, search_jira, search_confluence, or generate_exec_summary",
                    },
                },
                "required": ["name", "capability"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_agent_button",
            "description": "Create a new agent. Use when the user wants to add a new capability, save a workflow as a reusable agent, or create a recurring action.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Display name (e.g. 'Sprint Check', 'Blocker Alert')",
                    },
                    "description": {"type": "string", "description": "What this agent does"},
                    "capability": {
                        "type": "string",
                        "description": "The tool to run: poll_jira, search_jira, check_blockers, search_confluence",
                    },
                    "payload": {
                        "type": "object",
                        "description": 'Default arguments (e.g. {"jql": "project = DEMO AND status = Blocked"})',
                    },
                },
                "required": ["name", "capability"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "modify_agent_button",
            "description": "Modify an existing agent. Use when user says 'rename it', 'change the query', 'update the description'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {
                        "type": "string",
                        "description": "ID of the agent to modify (use list_agents to find it)",
                    },
                    "name": {"type": "string", "description": "New name (optional)"},
                    "description": {"type": "string", "description": "New description (optional)"},
                    "capability": {"type": "string", "description": "New capability (optional)"},
                    "payload": {
                        "type": "object",
                        "description": "New default arguments (optional)",
                    },
                },
                "required": ["agent_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_agent_button",
            "description": "Remove an agent.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string", "description": "ID of the agent to remove"},
                },
                "required": ["agent_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_agent_buttons",
            "description": "List all current agents. Use to find IDs for modification.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_metrics",
            "description": "Query runtime metrics from the orchestration engine. Returns latency percentiles (p50/p95/p99), TTFT, token counts, cost, success rate. Use for any observability/performance questions.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_dashboard_widget",
            "description": "Add a new widget to the user's dashboard. Types: kpi, jira, agent-orbs, invocations, cost-donut, trace, custom. For jira: config must have {project, status?, days?, assignee?, jql_extra?, jira_display: 'count'|'list'|'status-breakdown'}. For custom: set query for free-form data. For kpi: config has {field, sub}.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Widget display title"},
                    "type": {
                        "type": "string",
                        "description": "Widget type: kpi, jira, agent-orbs, invocations, cost-donut, trace, custom",
                    },
                    "size": {"type": "string", "description": "Column span: 1, 2, 3, 4, 5, or 6"},
                    "config": {
                        "type": "object",
                        "description": "Widget config. For jira: {project, status, days, assignee, jql_extra, jira_display}. For kpi: {field, sub} — fields approval_rate and ttft currently render N/A (no source measures them). For custom metrics source: {source: 'metrics', metric: 'latency'|'ttft'|'cost'|'tokens'|'invocations'} — there is no errors metric. For custom: {source, table, filter_formula} or {endpoint, params}.",
                    },
                    "tab": {
                        "type": "string",
                        "description": "Tab name to add to. If tab doesn't exist it will be created. Omit to add to current active tab.",
                    },
                },
                "required": ["title", "type", "config"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "airtable_query",
            "description": "Query records from the user's Airtable base. Use when they mention Airtable, tables, records, or bases.",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {"type": "string", "description": "Table name or ID"},
                    "filter_formula": {
                        "type": "string",
                        "description": "Airtable filter formula (e.g. {Status}='Active')",
                    },
                    "max_records": {"type": "integer", "description": "Max records (default 10)"},
                },
                "required": ["table_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "airtable_describe",
            "description": "List all tables and their fields in the user's Airtable base. Use this FIRST before querying Airtable to understand the schema and suggest meaningful widgets.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_add",
            "description": "Save a new memory/fact/note to the user's knowledge base. Use when user says to remember something, or when you learn something worth retaining.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "The memory content to save"},
                    "namespace": {
                        "type": "string",
                        "description": "Category: general, project, user, preferences, team",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Tags for retrieval",
                    },
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the live web (Google/DuckDuckGo, or a search API if configured) for current "
            "information. Your training data has a knowledge cutoff — use this for anything that may have "
            "changed since then: current events, recent results, prices, schedules, who-won-what, "
            "documentation for fast-moving libraries, etc. Prefer this over answering from memory whenever "
            "the question depends on something that could be outdated.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The search query"},
                    "max_results": {
                        "type": "integer",
                        "description": "Max results to return (default 5)",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browse_url",
            "description": "Fetch a specific URL and extract/summarize its content. Use after web_search "
            "returns a promising link and you need the full page, or when the user gives you a URL directly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "The URL to fetch"},
                    "task": {
                        "type": "string",
                        "description": "What to extract (default: key facts and quotes)",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_search",
            "description": "Search/recall memories related to a topic. Use when user asks 'what do you know about X' or when you need context.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search term or topic"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_delete",
            "description": "Delete a memory entry by ID. Use when user says to forget something.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_id": {"type": "string", "description": "The memory entry ID to delete"},
                },
                "required": ["entry_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_edit",
            "description": "Edit/update an existing memory entry. Use when user wants to correct or refine a saved memory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_id": {"type": "string", "description": "The memory entry ID to edit"},
                    "value": {"type": "string", "description": "New content for the memory"},
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Updated tags (optional)",
                    },
                },
                "required": ["entry_id", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_workflow",
            "description": "Execute a DAG workflow by ID. Runs all nodes, records results, triggers eval-judge scoring. Returns the run_id and score.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dag_id": {"type": "string", "description": "The DAG workflow ID to run"},
                    "workspace_id": {
                        "type": "string",
                        "description": "The authorized Workspace in which to run the workflow",
                    },
                    "goal": {
                        "type": "string",
                        "description": "Optional goal/context to pass to the DAG nodes",
                    },
                },
                "required": ["dag_id", "workspace_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_workflow",
            "description": "Create a new DAG workflow with nodes and edges. Each node has a role (llm, tool, transform) and a prompt/config.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Workflow name"},
                    "description": {"type": "string", "description": "What this workflow does"},
                    "nodes": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Array of {id, label, role, config: {prompt, model?}}",
                    },
                    "edges": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Array of {source, target}",
                    },
                },
                "required": ["name", "nodes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_eval",
            "description": "Update the evaluation rubric for a DAG. The eval-judge uses this rubric to score run outputs. You can change criteria, weights, examples.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dag_id": {"type": "string", "description": "The DAG to update eval for"},
                    "rubric": {
                        "type": "string",
                        "description": "The full eval rubric text (criteria, weights, examples of good/bad)",
                    },
                },
                "required": ["dag_id", "rubric"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_dashboard",
            "description": "Take a SCREENSHOT of the current dashboard and analyze it with a vision model. Use this to see what the dashboard actually LOOKS like — identify visual issues, bad layouts, broken widgets, wrong chart types. Always use this before suggesting layout changes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "What to analyze in the screenshot (default: full layout review)",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "suggest_widgets",
            "description": "Search the widget template database for templates that match the user's data. Returns exact config schemas to use with create_dashboard_widget. Call this BEFORE creating widgets to get the correct format.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "Data source: airtable, jira, metrics, system",
                    },
                    "display": {
                        "type": "string",
                        "description": "Desired display: bar, donut, list, count, kpi, multi",
                    },
                    "table": {
                        "type": "string",
                        "description": "Airtable table name (if applicable)",
                    },
                    "fields": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Available field names to match against",
                    },
                },
                "required": ["source"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "suggest_workflows",
            "description": "Search 100+ verified DAG workflow templates. Returns proven configs for common patterns (linear, parallel, quality-loop, debate, persona-panel, tool-augmented). Call this BEFORE creating workflows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Filter: linear-3, linear-4, linear-5, parallel, quality-loop, debate, persona-panel, tool-augmented, model-variation, temp-variation",
                    },
                    "keyword": {
                        "type": "string",
                        "description": "Search by name/description keyword",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_workflows",
            "description": "List all available DAG workflows.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compose_home_adaptive",
            "description": "Fill the Workspace Home's adaptive (unpinned) space (#1048). Pass the regions to show; the user's pinned regions are never touched, and a payload that tries to pin, unpin, move or drop one is refused. Each region: {id, kind, position, size?, resource_type?, resource_id?, reason?}. kind: goals, backlog, runs, chat, sessions, design, attention, note.",
            "parameters": {
                "type": "object",
                "properties": {
                    "regions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "kind": {
                                    "type": "string",
                                    "description": "goals, backlog, runs, chat, sessions, design, attention, note",
                                },
                                "position": {"type": "integer"},
                                "size": {"type": "string"},
                                "resource_type": {
                                    "type": "string",
                                    "description": "goal, backlog_item, run, chat_session, design_surface, attention_item, or none",
                                },
                                "resource_id": {"type": "string"},
                                "reason": {
                                    "type": "string",
                                    "description": "Why this region earns its place, from the user's own evidence",
                                },
                            },
                            "required": ["id", "kind"],
                        },
                        "description": "The adaptive regions to show in unpinned space",
                    },
                    "expected_revision": {
                        "type": "integer",
                        "description": "The layout revision this composition was built against",
                    },
                },
                "required": ["regions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "dismiss_home_adaptive",
            "description": "Record that the user does not want one adaptive Home candidate surfaced (#1048). Backend-side and durable: the candidate stops being offered in this Workspace, and the count is visible to the user. item_type: goal, backlog_item, run, chat_session, design_surface, attention_item.",
            "parameters": {
                "type": "object",
                "properties": {
                    "item_type": {
                        "type": "string",
                        "description": "goal, backlog_item, run, chat_session, design_surface, attention_item",
                    },
                    "item_id": {
                        "type": "string",
                        "description": "The canonical id of the item not to surface",
                    },
                },
                "required": ["item_type", "item_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "project_composition_context",
            "description": "Get the current Project's composition context (#2556): the authorized Project, the module manifest you may instantiate (goal-list, backlog-list, run-list, run-card, design-surface, chat-sessions, attention-inbox, note), the canonical resource references visible from the Project, the durable layout with its revision, and recorded module preferences (dismiss/more/less). Use this before composing. No parameters: the Project comes from the turn's context, never from your arguments.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compose_project_adaptive",
            "description": "Compose the current Project's unpinned widget space (#2556). Pass the widget instances to show; the user's pinned regions are never touched, and a payload that tries to pin, unpin, move or drop one is refused. Each region: {id, kind, module?, position, size?, resource_type?, resource_id?, reason?}. kind: goals, backlog, runs, chat, design, attention, note. module: goal-list, backlog-list, run-list, run-card, design-surface, chat-sessions, attention-inbox, note (use project_composition_context for the authoritative manifest). Always give each region a reason grounded in the Project's own evidence.",
            "parameters": {
                "type": "object",
                "properties": {
                    "regions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "kind": {
                                    "type": "string",
                                    "description": "goals, backlog, runs, chat, design, attention, note",
                                },
                                "module": {
                                    "type": "string",
                                    "description": "goal-list, backlog-list, run-list, run-card, design-surface, chat-sessions, attention-inbox, note",
                                },
                                "position": {"type": "integer"},
                                "size": {"type": "string"},
                                "resource_type": {
                                    "type": "string",
                                    "description": "goal, backlog_item, run, chat_session, design_surface, attention_item, or none",
                                },
                                "resource_id": {"type": "string"},
                                "reason": {
                                    "type": "string",
                                    "description": "Why this widget earns its place, from the Project's own evidence",
                                },
                            },
                            "required": ["id", "kind"],
                        },
                        "description": "The widget instances to show in unpinned space",
                    },
                    "expected_revision": {
                        "type": "integer",
                        "description": "The layout revision this composition was built against (from project_composition_context)",
                    },
                },
                "required": ["regions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_project_module_preference",
            "description": "Record how the user wants a module used on the current Project (#2556): preference dismiss (stop offering it), more, or less. Explain the why in reason. Backend-side and durable: the next composition context reads it, and a dismissal through chat and one through the API land in the same row.",
            "parameters": {
                "type": "object",
                "properties": {
                    "module": {
                        "type": "string",
                        "description": "goal-list, backlog-list, run-list, run-card, design-surface, chat-sessions, attention-inbox, note",
                    },
                    "preference": {
                        "type": "string",
                        "description": "dismiss, more, or less",
                    },
                    "reason": {"type": "string"},
                },
                "required": ["module", "preference"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_workspace_agent_persona",
            "description": "Swap the Workspace Agent's persona template id (#2277) without changing its stable agent id. Uses the same service as PUT /v1/workspaces/{id}/agent. persona_template_id must be a lowercase snake_case id (e.g. program_manager, delivery).",
            "parameters": {
                "type": "object",
                "properties": {
                    "persona_template_id": {
                        "type": "string",
                        "description": "Persona template id to run on the Workspace Agent",
                    },
                },
                "required": ["persona_template_id"],
            },
        },
    },
]


_JIRA_BASE = "https://jira.example.com"


def _jira_headers(jira_pat: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {jira_pat}", "Accept": "application/json"}


async def _tool_poll_jira(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    if not jira_pat:
        return {"error": "No Jira PAT configured. Go to Credentials and add your Jira PAT."}
    import httpx

    max_results = min(args.get("max_results", 10), 15)
    jql = "project = DEMO AND updated >= -7d ORDER BY updated DESC"
    try:
        async with shared_client(timeout=30.0) as client:
            r = await client.get(
                f"{_JIRA_BASE}/rest/api/2/search",
                params={
                    "jql": jql,
                    "maxResults": max_results,
                    "fields": "summary,status,assignee,issuetype,priority,updated",
                },
                headers=_jira_headers(jira_pat),
            )
            r.raise_for_status()
            data = r.json()
            issues = [
                {
                    "key": i.get("key"),
                    "summary": (f := i.get("fields", {})).get("summary"),
                    "status": (f.get("status") or {}).get("name"),
                    "type": (f.get("issuetype") or {}).get("name"),
                    "priority": (f.get("priority") or {}).get("name"),
                    "updated": f.get("updated"),
                }
                for i in data.get("issues", [])
            ]
            return {"total": data.get("total", 0), "issues": issues, "jql": jql}
    except httpx.HTTPStatusError as e:
        return {"error": f"Jira returned {e.response.status_code}: {e.response.text[:200]}"}
    except Exception as e:
        return {"error": f"Jira connection failed: {e}"}


async def _tool_search_jira(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    if not jira_pat:
        return {"error": "No Jira PAT configured."}
    import httpx

    jql = args.get("jql") or ""
    text = args.get("text") or ""
    if not jql and text:
        jql = f'text ~ "{text}" ORDER BY updated DESC'
    if not jql:
        return {"error": "Provide 'jql' or 'text' to search"}
    max_results = min(args.get("max_results", 10), 15)
    try:
        async with shared_client(timeout=30.0) as client:
            r = await client.get(
                f"{_JIRA_BASE}/rest/api/2/search",
                params={
                    "jql": jql,
                    "maxResults": max_results,
                    "fields": "summary,status,assignee,issuetype,priority,updated",
                },
                headers=_jira_headers(jira_pat),
            )
            r.raise_for_status()
            data = r.json()
            issues = [
                {
                    "key": i.get("key"),
                    "summary": (f := i.get("fields", {})).get("summary"),
                    "status": (f.get("status") or {}).get("name"),
                    "type": (f.get("issuetype") or {}).get("name"),
                    "assignee": ((f.get("assignee") or {}).get("displayName")),
                    "updated": f.get("updated"),
                }
                for i in data.get("issues", [])
            ]
            return {"total": data.get("total", 0), "issues": issues, "jql": jql}
    except httpx.HTTPStatusError as e:
        return {"error": f"Jira returned {e.response.status_code}: {e.response.text[:200]}"}
    except Exception as e:
        return {"error": f"Jira search failed: {e}"}


async def _tool_get_issue(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    if not jira_pat:
        return {"error": "No Jira PAT configured."}
    import httpx

    issue_key = args.get("issue_key") or args.get("key") or ""
    if not issue_key:
        return {"error": "issue_key is required"}
    try:
        async with shared_client(timeout=30.0) as client:
            r = await client.get(
                f"{_JIRA_BASE}/rest/api/2/issue/{issue_key}",
                headers=_jira_headers(jira_pat),
            )
            r.raise_for_status()
            data = r.json()
            f = data.get("fields", {})
            return {
                "key": data.get("key"),
                "summary": f.get("summary"),
                "status": (f.get("status") or {}).get("name"),
                "assignee": ((f.get("assignee") or {}).get("displayName")),
                "type": (f.get("issuetype") or {}).get("name"),
                "priority": (f.get("priority") or {}).get("name"),
                "description": (f.get("description") or "")[:2000],
                "labels": f.get("labels", []),
                "created": f.get("created"),
                "updated": f.get("updated"),
            }
    except httpx.HTTPStatusError as e:
        return {"error": f"Jira returned {e.response.status_code}"}
    except Exception as e:
        return {"error": f"Get issue failed: {e}"}


async def _tool_generate_exec_summary(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    # Chain: pull Jira state + blockers, format as text for LLM
    jira_state = await _execute_tool("poll_jira", {"max_results": 10}, user_id)
    blockers = await _execute_tool("check_blockers", {}, user_id)
    # Format as readable text so LLM doesn't try to call more tools
    lines = [f"Sprint: {jira_state.get('total', 0)} active issues"]
    for i in (jira_state.get("issues") or [])[:5]:
        lines.append(f"  • {i.get('key')} [{i.get('status')}] {i.get('summary')}")
    lines.append(f"\nBlockers: {blockers.get('total', 0)}")
    for i in (blockers.get("issues") or [])[:5]:
        lines.append(f"  ⚠ {i.get('key')} [{i.get('status')}] {i.get('summary')}")
    return {
        "summary": "\n".join(lines),
        "sprint_total": jira_state.get("total", 0),
        "blockers_total": blockers.get("total", 0),
    }


async def _tool_check_blockers(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    if not jira_pat:
        return {"error": "No Jira PAT configured."}
    import httpx

    jql = (
        "project = DEMO AND resolution = Unresolved AND "
        "(status = Blocked OR flagged is not EMPTY) ORDER BY priority DESC"
    )
    max_results = min(args.get("max_results", 10), 15)
    try:
        async with shared_client(timeout=30.0) as client:
            r = await client.get(
                f"{_JIRA_BASE}/rest/api/2/search",
                params={
                    "jql": jql,
                    "maxResults": max_results,
                    "fields": "summary,status,assignee,issuetype,priority,flagged",
                },
                headers=_jira_headers(jira_pat),
            )
            r.raise_for_status()
            data = r.json()
            issues = [
                {
                    "key": i.get("key"),
                    "summary": (f := i.get("fields", {})).get("summary"),
                    "status": (f.get("status") or {}).get("name"),
                    "priority": (f.get("priority") or {}).get("name"),
                }
                for i in data.get("issues", [])
            ]
            return {"total": data.get("total", 0), "issues": issues, "jql": jql}
    except httpx.HTTPStatusError as e:
        # Fallback JQL if the flagged field doesn't exist
        if e.response.status_code == 400:
            return await _execute_tool(
                "search_jira",
                {"jql": "assignee = currentUser() AND status = Blocked ORDER BY updated DESC"},
                user_id,
            )
        return {"error": f"Blocker check failed: {e.response.status_code}"}
    except Exception as e:
        return {"error": f"Blocker check failed: {e}"}


def _get_confluence_pat(user_id: str) -> str | None:
    try:
        from services import user_credentials as cred_svc

        store = cred_svc.get_credential_store()
        if not store:
            return None
        resolver = ToolCredentialResolver(store)
        return resolver.first_secret(ToolCallContext(user_id), CONFLUENCE_PROVIDER_IDS)
    except Exception:
        return None


async def _tool_search_confluence(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    confluence_pat = _get_confluence_pat(user_id)
    if not confluence_pat:
        return {"error": "No Confluence PAT configured."}
    query = args.get("query", "")
    if not query:
        return {"error": "query is required"}

    confluence_base = "https://wiki.example.com"
    try:
        async with shared_client(timeout=30.0) as client:
            r = await client.get(
                f"{confluence_base}/rest/api/content/search",
                params={"cql": f'text ~ "{query}"', "limit": args.get("max_results", 10)},
                headers={"Authorization": f"Bearer {confluence_pat}", "Accept": "application/json"},
            )
            r.raise_for_status()
            data = r.json()
            results = [
                {
                    "title": p.get("title"),
                    "id": p.get("id"),
                    "type": p.get("type"),
                    "url": p.get("_links", {}).get("webui"),
                }
                for p in data.get("results", [])
            ]
            return {"total": data.get("size", 0), "results": results}
    except Exception as e:
        return {"error": f"Confluence search failed: {e}"}


async def _tool_save_as_action(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    # Save as a real agent button on the Program page. Stored only through the
    # materialization service -- the one writer for `stores.agents` -- so the
    # row is Warden-scanned (fail-closed) and provenance-stamped like every
    # other definition, and its id is deterministic: re-saving the same action
    # in the same workspace upserts instead of piling up random-suffixed rows.
    from datetime import UTC, datetime

    from models.schemas import Agent as AgentModel

    name = args.get("name", "Saved Action")
    # Infer capability from conversation context
    capability = args.get("capability", "poll_jira")
    workspace_id = _chat_workspace_id.get()
    agent = AgentModel(
        id=chat_agent_id(workspace_id, str(name)),
        workspace_id=workspace_id,
        name=name,
        description=args.get("description", "Saved from chat"),
        status="idle",
        model="gemini-3.5-flash",
        capabilities=[capability],
        primary_capability=capability,
        primary_action_label=name,
        created_at=datetime.now(UTC),
        config={},
    )
    try:
        stored = await upsert_agent_definition(agent, source="chat-tool")
    except AgentDefinitionRejected as exc:
        return {"error": f"agent not saved: rejected by security scan ({exc})"}
    except AgentScannerUnavailable:
        return {"error": "agent not saved: the security scan could not run; nothing was stored"}
    except ScanBudgetExceeded as exc:
        return {"error": f"agent not saved: {exc}"}
    # Runtime half + audit parity with Forge: the saved definition becomes a
    # runtime agent when one exists (stamped non-dispatchable otherwise), and
    # a roster-writing side effect lands in the audit log like every other one.
    stored = await materialize_runtime(stored)
    log_audit(
        "agent_chat_created",
        user_id,
        target=stored.id,
        detail={
            "name": stored.name,
            "capability": capability,
            "dispatchable": stored.config.get("dispatchable"),
        },
    )
    return {"saved": True, "agent_id": stored.id, "name": stored.name}


async def _tool_create_agent_button(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    from datetime import UTC, datetime

    from models.schemas import Agent as AgentModel

    name = args.get("name", "New Agent")
    capability = args.get("capability", "poll_jira")
    workspace_id = _chat_workspace_id.get()
    agent = AgentModel(
        id=chat_agent_id(workspace_id, str(name)),
        workspace_id=workspace_id,
        name=name,
        description=args.get("description", ""),
        status="idle",
        model="gemini-3.5-flash",
        capabilities=[capability],
        primary_capability=capability,
        primary_action_label=args.get("name", "Run"),
        created_at=datetime.now(UTC),
        config={"default_payload": args.get("payload", {})},
    )
    try:
        stored = await upsert_agent_definition(agent, source="chat-tool")
    except AgentDefinitionRejected as exc:
        return {"error": f"agent not created: rejected by security scan ({exc})"}
    except AgentScannerUnavailable:
        return {"error": "agent not created: the security scan could not run; nothing was stored"}
    except ScanBudgetExceeded as exc:
        return {"error": f"agent not created: {exc}"}
    # Runtime half + audit parity with Forge, as in save_as_action above.
    stored = await materialize_runtime(stored)
    log_audit(
        "agent_chat_created",
        user_id,
        target=stored.id,
        detail={
            "name": stored.name,
            "capability": capability,
            "dispatchable": stored.config.get("dispatchable"),
        },
    )
    return {
        "created": True,
        "agent": {"id": stored.id, "name": stored.name, "capability": capability},
    }


async def _tool_modify_agent_button(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    import stores

    agent_id = args.get("agent_id", "")
    if agent_id not in stores.agents:
        return {
            "error": f"Agent '{agent_id}' not found. Use list_agent_buttons to see available IDs."
        }
    updates: dict[str, Any] = {}
    if args.get("name"):
        updates["name"] = args["name"]
    if args.get("description"):
        updates["description"] = args["description"]
    if args.get("capability"):
        updates["capabilities"] = [args["capability"]]
        updates["primary_capability"] = args["capability"]
    try:
        stored = await update_agent_definition(agent_id, updates, source="chat-tool")
    except AgentDefinitionRejected as exc:
        return {"error": f"agent not modified: rejected by security scan ({exc})"}
    except AgentScannerUnavailable:
        return {"error": "agent not modified: the security scan could not run; nothing was stored"}
    except ScanBudgetExceeded as exc:
        return {"error": f"agent not modified: {exc}"}
    return {"modified": True, "agent_id": stored.id, "updates": updates}


async def _tool_remove_agent_button(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    import stores

    agent_id = args.get("agent_id", "")
    if agent_id not in stores.agents:
        return {"error": f"Agent '{agent_id}' not found."}
    removed = stores.agents.get(agent_id)
    delete_agent_definition(agent_id)
    return {"removed": True, "agent_id": agent_id, "name": getattr(removed, "name", "")}


async def _tool_list_agent_buttons(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    import stores

    agents = []
    for aid, a in stores.agents.items():
        if isinstance(a, dict):
            agents.append(
                {"id": aid, "name": a.get("name"), "capabilities": a.get("capabilities", [])}
            )
        else:
            agents.append(
                {
                    "id": aid,
                    "name": getattr(a, "name", "?"),
                    "capabilities": getattr(a, "capabilities", []),
                }
            )
    return {"agents": agents}


async def _tool_query_metrics(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Pull runtime metrics from chat completions (every chat IS a DAG)."""
    return get_chat_metrics_summary()


async def _tool_airtable_query(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Query Airtable using stored credentials."""
    token, base_id = _get_airtable_creds(user_id)
    if not token:
        return {"error": "Airtable not configured. Go to Credentials and add your Airtable PAT."}
    if not base_id:
        return {"error": "Airtable base_id not configured. Set it in Credentials → Airtable."}

    table = args.get("table_name", "")
    formula = args.get("filter_formula", "")
    max_rec = args.get("max_records", 10)
    refresh = bool(args.get("refresh", False))

    params: dict[str, str] = {"maxRecords": str(max_rec)}
    if formula:
        params["filterByFormula"] = formula

    try:
        data = await get_airtable_records_json(
            token=token, base_id=base_id, table=table, params=params, force_refresh=refresh
        )
        records = [{"id": rec["id"], **rec.get("fields", {})} for rec in data.get("records", [])]
        return {"records": records, "count": len(records), "table": table}
    except Exception as e:
        return {"error": f"Airtable request failed: {str(e)[:100]}"}


async def _tool_airtable_describe(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Introspect Airtable base schema — tables and fields."""
    token, base_id = _get_airtable_creds(user_id)
    if not token:
        return {"error": "Airtable not configured."}
    if not base_id:
        return {"error": "Airtable base_id not configured."}
    try:
        data = await get_airtable_base_tables_json(
            token=token, base_id=base_id, force_refresh=bool(args.get("refresh", False))
        )
        tables = data.get("tables", [])
        schema = []
        for t in tables:
            fields = [{"name": f["name"], "type": f["type"]} for f in t.get("fields", [])]
            schema.append({"table": t["name"], "id": t["id"], "fields": fields})
        return {"base_id": base_id, "tables": schema}
    except Exception as e:
        return {"error": f"Airtable metadata request failed: {str(e)[:100]}"}


async def _tool_memory_add(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Save a memory entry."""
    from datetime import UTC, datetime
    from uuid import uuid4

    from models.schemas import MemoryEntry

    content = args.get("content", "")
    if not content:
        return {"error": "content is required"}
    eid = str(uuid4())
    t = datetime.now(UTC)
    ns = args.get("namespace", "general")
    tags = args.get("tags", [])
    entry = MemoryEntry(
        id=eid,
        user_id=user_id,
        key=content[:60],
        value=content,
        namespace=ns,
        tags=tags,
        embedding=None,
        created_at=t,
        updated_at=t,
    )
    owned_memory_entries(Owner(id=user_id)).create(eid, entry)
    return {"saved": True, "id": eid, "content": content}


async def _tool_web_search(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Search the live web through the governed tool Invocation seam (#57)."""
    query = args.get("query", "")
    if not query:
        return {"error": "query is required"}
    max_results = args.get("max_results", 5)
    try:
        from services.governed_tools import governed_web_search

        return await governed_web_search(query, max_results=max_results)
    except Exception as e:
        return {"error": f"web_search failed: {e}"}


async def _tool_browse_url(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Fetch and summarize a URL through the governed tool Invocation seam (#57)."""
    url = args.get("url", "")
    if not url:
        return {"error": "url is required"}
    task = args.get("task", "Extract key facts and quotes")
    try:
        from services.governed_tools import governed_browse_url

        return await governed_browse_url(url, task)
    except Exception as e:
        return {"error": f"browse_url failed: {e}"}


async def _tool_memory_search(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Search memories."""
    query = args.get("query", "").lower()
    entries = owned_memory_entries(Owner(id=user_id)).values()
    if query:
        entries = [
            e
            for e in entries
            if query in e.value.lower()
            or query in e.key.lower()
            or query in " ".join(e.tags).lower()
        ]
    return {
        "results": [
            {"id": e.id, "key": e.key, "value": e.value, "namespace": e.namespace, "tags": e.tags}
            for e in entries[:10]
        ],
        "count": len(entries),
    }


async def _tool_memory_delete(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Delete a memory entry."""
    entry_id = args.get("entry_id", "")
    if not entry_id:
        return {"error": "entry_id required"}
    if owned_memory_entries(Owner(id=user_id)).discard(entry_id):
        return {"deleted": True, "id": entry_id}
    return {"error": "not found"}


async def _tool_memory_edit(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Edit a memory entry."""
    entry_id = args.get("entry_id", "")
    value = args.get("value", "")
    if not entry_id or not value:
        return {"error": "entry_id and value required"}
    owned = owned_memory_entries(Owner(id=user_id))
    try:
        entry = owned.require(entry_id)
    except HTTPException:
        return {"error": "not found"}
    from datetime import UTC, datetime

    updates: dict[str, Any] = {"value": value, "key": value[:60], "updated_at": datetime.now(UTC)}
    if "tags" in args:
        updates["tags"] = args["tags"]
    owned.update(entry_id, entry.model_copy(update=updates))
    return {"updated": True, "id": entry_id, "value": value}


async def _tool_create_dashboard_widget(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Add a widget to the user's dashboard, and say so only if it was stored.

    This used to write `routes.dashboard_layout._LAYOUTS` and call
    `_save_to_disk()` inside `except Exception: pass`, then return
    `{"created": True}` whatever happened — so a chat that could not persist a
    widget still told the user it had made one. It now goes through the same
    durable path the API does (#340), and reports the failure it gets.

    #314: the config a model proposes is constrained to the declarative
    capability set before it is stored — and non-conforming fields are
    *reported*, not silently dropped, so the model can correct the config
    instead of believing a widget that was never created.
    """
    from uuid import uuid4

    from services import dashboard_layouts
    from services.dashboard_safety import widget_config_violations

    if not user_id:
        # The old `user_id or "dev"` pooled every unidentified caller into one
        # layout. A widget with nowhere to go is not a widget that was created.
        return {"created": False, "error": "no principal to attach the widget to"}

    widget_id = f"w-{str(uuid4())[:8]}"
    title = args.get("title", "New Widget")
    widget_type = args.get("type", "kpi")
    size = args.get("size", "2")
    config = args.get("config", {})
    tab_name = args.get("tab", "")

    violations = widget_config_violations(widget_type, config)
    if violations:
        return {
            "created": False,
            "error": "widget config was rejected by the declarative capability schema",
            "violations": violations,
        }

    widget = {
        "id": widget_id,
        "type": widget_type,
        "title": title,
        "size": size,
        "config": config,
    }

    # `effective`, not `load`: before a first save the route hands the user their
    # preset without storing it, so editing the empty record and saving it
    # replaced every preset widget with the one just added (#340). The save is
    # against the revision read, so a UI save in between is re-read, not erased.
    def add_to(record: dashboard_layouts.LayoutRecord) -> None:
        layout = dashboard_layouts.with_widget(record.layout, widget, tab_name)
        dashboard_layouts.save(user_id, layout, expected_revision=record.revision)

    try:
        try:
            add_to(dashboard_layouts.effective(user_id))
        except dashboard_layouts.LayoutConflictError:
            add_to(dashboard_layouts.effective(user_id))
    except dashboard_layouts.LayoutConflictError as exc:
        logger.warning("dashboard widget lost the revision race for %s: %s", user_id, exc)
        return {
            "created": False,
            "error": f"the layout kept changing while the widget was added: {exc}",
        }
    except dashboard_layouts.LayoutError as exc:
        logger.error("dashboard widget was not persisted for %s: %s", user_id, exc)
        return {"created": False, "error": f"the widget was not saved: {exc}"}

    return {
        "created": True,
        "widget_id": widget_id,
        "title": title,
        "type": widget_type,
        "size": size,
        "tab": tab_name or "(active tab)",
    }


async def _tool_suggest_widgets(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Search 1500+ verified widget configs that match the user's needs."""
    import json as _json
    from pathlib import Path

    source = args.get("source", "")
    display = args.get("display", "")
    table = args.get("table", "")

    configs_path = Path(__file__).parent.parent / "data" / "verified_widget_configs.json"
    try:
        all_configs = _json.loads(configs_path.read_text())
    except Exception:
        return {"error": "Config database not found"}

    matches = []
    for c in all_configs:
        cfg = c.get("config", {})
        ctype = c.get("type", "")
        if source and (
            (source == "jira" and ctype != "jira")
            or (source == "airtable" and cfg.get("source") != "airtable")
            or (source == "metrics" and cfg.get("source") != "metrics")
            or (source not in ("jira", "airtable", "metrics") and ctype != source)
        ):
            continue
        if display and c.get("display") != display and cfg.get("jira_display") != display:
            continue
        if table and cfg.get("table") != table:
            continue
        matches.append(c)

    samples = (
        matches[:5] if len(matches) <= 5 else [matches[i * len(matches) // 5] for i in range(5)]
    )
    return {
        "total_matches": len(matches),
        "configs": [
            {"title": s["title"], "type": s["type"], "size": s["size"], "config": s["config"]}
            for s in samples
        ],
        "note": "VERIFIED configs (100% test pass rate). Use create_dashboard_widget with any config exactly as shown.",
    }


async def _tool_list_workflows(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """List all DAGs."""
    import stores

    dags = list(stores.dags.values())
    return {
        "workflows": [
            {
                "id": d.get("id"),
                "name": d.get("name"),
                "nodes": len(d.get("nodes", [])),
                "status": d.get("status", "draft"),
            }
            for d in dags[:20]
        ],
        "count": len(dags),
    }


async def _canonical_run_was_cancelled(canonical_run_id: str) -> bool:
    """Whether the canonical spine recorded this Run as CANCELLED.

    The projection mirrors canonical truth or says nothing; when the spine is
    unreachable there is nothing to mirror, so the answer is no (#1332).
    """
    try:
        from maistro.runs.model import RunStatus
        from services.engine import get_engine

        run_store = get_engine().run_store
        if run_store is None:
            return False
        run = await run_store.get_run(canonical_run_id)
    except Exception:
        return False
    return run is not None and run.status is RunStatus.CANCELLED


class _ChatDagRunScoreAdapter:
    """The run shape the eval judge scores a chat-launched DAG through."""

    def __init__(self, exec_id: str, dag_id: str, result: dict[str, Any]):
        # Evidence keys by the canonical Run the projection correlates to
        # (#2470): the facade result names it in `run_id` (#35/#1332), so a
        # chat-launched score lands under the same identity the scoring
        # route guards idempotency by — not under a second alias-keyed row
        # the optimizer would count twice. The exec id only backstops
        # callers whose result predates canonical correlation.
        self.run_id = str(result.get("run_id") or "") or exec_id
        self.dag_id = dag_id
        self.project_id = ""
        self.status = "completed"
        self.node_records = []
        for nid, nr in result.get("node_results", {}).items():

            class _NR:
                pass

            n = _NR()
            n.node_id = nid
            n.kind = nr.get("role", "llm")
            n.phase = "completed"
            n.latency_ms = nr.get("latency_ms", 0)
            n.tokens_in = nr.get("tokens_in", 0)
            n.tokens_out = nr.get("tokens_out", 0)
            n.error_code = None
            n.error_message = None
            n.response_preview = nr.get("response", "")[:500]
            self.node_records.append(n)


async def _eval_judge_score(
    exec_id: str,
    dag_id: str,
    result: dict[str, Any],
    *,
    actor_id: str = "",
    workspace_id: str = "",
) -> dict[str, Any]:
    """Score a chat-launched DAG through the eval judge.

    The scorer is commentary on a run, not part of it: its failure has the
    same standing as a failed history write and must not change the outcome
    the caller sees.

    This automatic score is ONE logical score with a later authorized POST
    (#2470): evidence keys by the canonical Run (`result["run_id"]`,
    #35/#1332) so the route's idempotency guard sees it, and the turn's
    principal and Workspace ride through as the verdict's provenance —
    exactly what the route records for a manual score. An unattributed row
    is not evidence the optimizer may rank improvement proposals on.
    """
    try:
        from services.eval_judge import score_run

        return await score_run(
            _ChatDagRunScoreAdapter(exec_id, dag_id, result),
            actor_id=actor_id,
            workspace_id=workspace_id,
            canonical_run_id=str(result.get("run_id") or ""),
        )
    except Exception as e:
        return {"score": 0, "error": str(e)[:100]}


def _chat_dag_output_preview(result: dict[str, Any]) -> dict[str, str]:
    """The first few node responses, at the preview length the tool serves."""
    return {
        nid: nr.get("response", "")[:200]
        for nid, nr in list(result.get("node_results", {}).items())[:3]
    }


async def _cancellation_answer(
    cancelled: asyncio.CancelledError, exec_id: str, dag_id: str
) -> dict[str, Any]:
    """The turn's answer when the canonical spine cancelled this DAG run.

    `RunExecutionService.cancel_run` fences the canonical Run CANCELLED, stops
    its Attempts, and the durable walk persists that truth and re-raises the
    cancellation into this awaiter (#1332). The same exception also arrives
    when THIS task is torn down (a chat disconnect) with the canonical Run
    untouched, so an answer -- and the cancelled row it stamps -- follows only
    a cancellation the spine actually recorded; otherwise the original
    cancellation is re-raised, as asyncio's contract requires.
    """
    if asyncio.current_task().cancelling():
        raise cancelled
    from services.dag_run_store import get_dag_run_store

    record = get_dag_run_store().get_run(exec_id) or {}
    canonical_run_id = str(record.get("canonical_run_id") or "")
    if not canonical_run_id or not await _canonical_run_was_cancelled(canonical_run_id):
        raise cancelled
    # Mirror the spine's CANCELLED through the shared #1036 terminality
    # contract — never a second product-private finish authority. The
    # public cancel route never writes the projection at all; this chat
    # awaiter only records after the spine fence was observed.
    with contextlib.suppress(Exception):
        await get_dag_run_store().record_outcome(
            exec_id,
            status="cancelled",
            canonical_run_id=canonical_run_id,
        )
    return {
        "run_id": exec_id,
        "dag_id": dag_id,
        "status": "cancelled",
        "cancelled": True,
    }


async def _tool_run_workflow(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Run a DAG and eval-score it."""
    from uuid import uuid4

    import stores

    dag_id = args.get("dag_id", "")
    if dag_id not in stores.dags:
        return {"error": f"DAG '{dag_id}' not found. Use list_workflows to see available DAGs."}

    dag_data = stores.dags[dag_id]
    workspace_id = str(args.get("workspace_id") or "").strip()
    goal = args.get("goal", "")
    if goal:
        dag_data = {**dag_data, "description": goal}

    # Minted before the `try`, so the failure branch can always name the run
    # it is finishing rather than risking an unbound local.
    exec_id = str(uuid4())
    # Raised by the facade when the canonical Run ended somewhere other than
    # `completed`; catching it separately is what lets the failure branch
    # record the canonical outcome instead of re-deciding it locally (#35).
    from services.graph_runner import CanonicalDagExecutionError
    from services.safe_projection import public_failure

    # The `try` below covers the event and history writes that follow the
    # execution as well as the execution itself, so a failing `append_event` --
    # a full or closed writer queue, say -- used to reach the failure branch
    # and mark a DAG that had completed as `failed` (Codex, #703). This records
    # whether the graph itself finished, so only that decides the status.
    executed = False
    try:
        from services.dag_execution_scope import authorize_hive_dag_scope
        from services.dag_run_store import get_dag_run_store
        from services.graph_runner import execute_dag

        scope = await authorize_hive_dag_scope(workspace_id=workspace_id, user_id=user_id)
        project_id = scope.project_id
        store = get_dag_run_store()
        await store.start_run(
            run_id=exec_id,
            workspace_id=workspace_id,
            project_id=project_id,
        )

        async def _record_admission(canonical_run_id: str) -> None:
            # Persist the projection -> canonical Run correlation at canonical
            # admission, not after execution settles (#1332). The canonical
            # executor awaits this before any physical node work, so a live
            # Recent Runs entry cancels through the exact canonical Run while
            # the DAG is still running instead of 404-ing the projection id.
            await store.record_canonical_run(exec_id, canonical_run_id=canonical_run_id)

        result = await execute_dag(dag_data, scope=scope, on_admitted=_record_admission)
        executed = True

        # Store events
        for nid, nr in result.get("node_results", {}).items():
            await store.append_event(
                exec_id,
                event_type="pm_node_completed",
                role=nr.get("role", ""),
                capability=nid,
                payload={"source": "llm", "response": nr.get("response", "")[:2000]},
            )

        # Trigger eval-judge — attributed to the turn's principal inside
        # its Workspace (#2470): the automatic score is real scoring
        # evidence and carries the same actor/scope provenance a manual
        # score does.
        score_result = await _eval_judge_score(
            exec_id,
            dag_id,
            result,
            actor_id=str(user_id or ""),
            workspace_id=str(workspace_id or ""),
        )

        # This producer called `start_run` and never finished it, so a run
        # launched from chat sat at `running` for the life of the process --
        # and now that starts are durable, it would sit there across restarts
        # too (Codex, #697). Suppressed for the same reason the run route
        # suppresses its own: the DAG already produced a result, and the
        # answer the caller gets must not depend on the history write.
        # The status is copied from the canonical result and the row carries
        # the canonical Run's id, so this projection row never owns terminal
        # truth or an uncorrelated identity (#35): inspection reconciles it
        # against the spine for as long as that Run resolves. The outcome is
        # recorded under the shared #1036 terminality contract: the facade
        # only returns `completed`, so this row finishes; had it not, no
        # finish would be invented.
        with contextlib.suppress(Exception):
            await store.record_outcome(
                exec_id,
                status=str(result.get("status") or "completed"),
                result=result,
                canonical_run_id=str(result.get("run_id") or ""),
            )

        return {
            "run_id": exec_id,
            "dag_id": dag_id,
            "status": "completed",
            "nodes_completed": len(result.get("node_results", {})),
            "score": score_result.get("score", 0),
            "rationale": score_result.get("rationale", ""),
            "topology_proposal": score_result.get("topology_proposal"),
            "output_preview": _chat_dag_output_preview(result),
        }
    except asyncio.CancelledError as cancelled:
        # Cancellation that works (#1332): the durable walk re-raises the
        # canonical cancel fence into this awaiter; `_cancellation_answer`
        # answers only a cancellation the spine actually recorded -- never a
        # task teardown, which it re-raises unchanged.
        return await _cancellation_answer(cancelled, exec_id, dag_id)
    except CanonicalDagExecutionError as exc:
        # The canonical Run reached a non-success state. The projection row
        # records THAT outcome and the Run that decided it -- not a locally
        # re-derived "failed" -- so the row can never contradict the spine
        # it is a receipt of (#35). The facade raises for every non-completed
        # status, including a Run parked WAITING/PAUSED; the shared #1036
        # terminality contract decides the rest: terminal outcomes finish the
        # row, non-terminal ones mirror open with no invented `finished_at`,
        # and a result with no canonical status records no outcome at all.
        canonical = exc.result
        with contextlib.suppress(Exception):
            from services.dag_run_store import get_dag_run_store

            await get_dag_run_store().record_outcome(
                exec_id,
                status=str(canonical.get("status") or ""),
                result=canonical,
                canonical_run_id=str(canonical.get("run_id") or ""),
            )
        return {"error": f"DAG execution failed: {public_failure(exc)}"}
    except Exception as e:
        # The failure branch has to finish the run too, or a chat-launched DAG
        # that failed is indistinguishable from one still running.
        #
        # `executed` decides what this branch may record, not where the
        # exception was caught: a graph that completed and then tripped over
        # a bookkeeping write is a completed run whose history is incomplete,
        # and calling it failed tells the reader the opposite of what
        # happened.
        with contextlib.suppress(Exception):
            from services.dag_run_store import get_dag_run_store

            if executed:
                # The facade returned, so the canonical Run's outcome is
                # decided and in hand -- record it under the same #1036
                # contract as the success path, never a locally re-derived
                # status (#35).
                await get_dag_run_store().record_outcome(
                    exec_id,
                    status=str(result.get("status") or "completed"),
                    result=result,
                    canonical_run_id=str(result.get("run_id") or ""),
                )
            else:
                # No canonical verdict exists to copy: the facade died before
                # deciding one. The row MAY already carry the canonical
                # correlation -- admission (#1332) writes it before any node
                # work, and an unexpected crash after admission lands here --
                # so this is not an uncorrelated row. `failed` is therefore
                # the writer's witnessed attempt-local display fact ("this
                # chat attempt ended without an outcome"), kept so a dead
                # launch is not indistinguishable from a live one (#697); it
                # is never a claim about the spine. dag_run_inspection
                # overlays the canonical Run's lifecycle over this display
                # stamp whenever the row's correlation resolves, and no
                # execution-side code reads this store, so the stamp cannot
                # contradict canonical truth or drive recovery (#35).
                await get_dag_run_store().finish_run(exec_id, status="failed")
        if executed:
            logger.warning(
                "dag_run_bookkeeping_failed run_id=%s dag_id=%s", exec_id, dag_id, exc_info=True
            )
            return {
                "run_id": exec_id,
                "dag_id": dag_id,
                "status": "completed",
                "warning": f"the run completed; recording it did not: {e}",
            }
        return {"error": f"DAG execution failed: {e}"}


async def _tool_analyze_dashboard(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Capture screenshot of dashboard and analyze with vision model."""

    # Capture screenshot via internal endpoint
    try:
        async with shared_client(timeout=30) as client:
            r = await client.post(
                "http://127.0.0.1:8101/v1/widgets/screenshot",  # DevSkim: ignore DS162092 until 2027-12-31
                cookies={"hive_session": "24f30b74-d535-4263-a2d4-8a773b07803d"},
            )
            data = r.json()
            if data.get("error"):
                return {"error": f"Screenshot failed: {data['error']}"}
            b64 = data.get("screenshot", "")
            if not b64:
                return {"error": "No screenshot captured"}
    except Exception as e:
        return {"error": f"Screenshot capture failed: {e}"}

    # Send to vision model
    try:
        vision_model = args.get("model", "gpt-4o-mini")
        prompt = args.get(
            "prompt",
            "Analyze this dashboard screenshot. Identify: 1) Widgets that look broken or show useless data, 2) Poor sizing choices, 3) Bad chart type choices for the data shown, 4) Missing widgets that would add value, 5) Layout improvements for better visual flow. Be specific and actionable.",
        )

        llm = build_llm_port()
        response = await llm.complete(
            ChatCompletionRequest(
                model=vision_model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{b64}"},
                            },
                        ],
                    }
                ],
                max_tokens=2000,
            )
        )
        analysis = response.get("choices", [{}])[0].get("message", {}).get("content", "")
        return {"analysis": analysis, "model": vision_model}
    except Exception as e:
        return {"error": f"Vision analysis failed: {e}"}


async def _tool_suggest_workflows(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Search 100+ verified DAG workflow configs."""
    import json as _json
    from pathlib import Path

    category = args.get("category", "")
    keyword = args.get("keyword", "").lower()

    path = Path(__file__).parent.parent / "data" / "verified_dag_configs.json"
    try:
        all_dags = _json.loads(path.read_text())
    except Exception:
        return {"error": "DAG config database not found"}

    matches = []
    for d in all_dags:
        if category and d.get("category") != category:
            continue
        if (
            keyword
            and keyword not in d.get("name", "").lower()
            and keyword not in d.get("description", "").lower()
        ):
            continue
        matches.append(d)

    samples = (
        matches[:5] if len(matches) <= 5 else [matches[i * len(matches) // 5] for i in range(5)]
    )
    return {
        "total_matches": len(matches),
        "configs": [
            {
                "name": s["name"],
                "description": s["description"],
                "category": s["category"],
                "nodes": len(s["nodes"]),
                "edges": len(s["edges"]),
                "node_summary": [{"id": n["id"], "role": n["role"]} for n in s["nodes"]],
            }
            for s in samples
        ],
        "categories": list({d["category"] for d in all_dags}),
        "note": "Use create_workflow with the nodes/edges from any of these verified configs.",
    }


async def _tool_create_workflow(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Create a new DAG."""
    from uuid import uuid4

    import stores

    dag_id = str(uuid4())
    nodes = args.get("nodes", [])
    edges = args.get("edges", [])
    # Ensure nodes have IDs
    for i, n in enumerate(nodes):
        if "id" not in n:
            n["id"] = f"node-{i}"

    dag = {
        "id": dag_id,
        "name": args.get("name", "Untitled Workflow"),
        "description": args.get("description", ""),
        "nodes": nodes,
        "edges": edges,
        "status": "active",
        "created_by": user_id,
    }
    stores.dags[dag_id] = dag
    return {
        "created": True,
        "dag_id": dag_id,
        "name": dag["name"],
        "nodes": len(nodes),
        "edges": len(edges),
    }


async def _tool_update_eval(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Update the eval rubric for a DAG."""
    import stores

    dag_id = args.get("dag_id", "")
    rubric = args.get("rubric", "")
    if dag_id not in stores.dags:
        return {"error": "DAG not found"}
    stores.dags[dag_id]["eval_rubric"] = rubric
    return {"updated": True, "dag_id": dag_id, "rubric_length": len(rubric)}


async def _tool_compose_home_adaptive(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Compose the Workspace Home's unpinned space (#1048), without a browser.

    Goes through the same `services.home_layouts.compose_adaptive` the
    `POST /v1/workspaces/{id}/home/adaptive/compose` route serves, so a
    composition made in chat and one made over the API land in the same
    durable row under the same authority rule: pinned regions are refused to
    both. The Workspace comes from the turn's workspace context — the same
    `_chat_workspace_id` the agent-button tools read — never from a model
    argument, so the model cannot aim the tool at a Workspace the turn is
    not about.
    """
    from services import home_layouts

    workspace_id = _chat_workspace_id.get()
    if not workspace_id:
        return {
            "composed": False,
            "error": "no Workspace context for this turn; Home is Workspace-scoped",
        }
    raw_regions = args.get("regions")
    if not isinstance(raw_regions, list):
        return {"composed": False, "error": "regions must be a list"}
    regions: list[home_layouts.HomeRegion] = []
    try:
        for raw in raw_regions:
            if not isinstance(raw, dict):
                raise ValueError("each region must be an object")
            # The model never gets a `pinned` field to send (see the tool
            # schema), but a proxying client could attach one. Validate the
            # payload as-is and let compose_adaptive refuse it: a pinned
            # payload must fail loudly (PinnedRegionWriteError), not be
            # silently rewritten into an unpinned compose.
            regions.append(home_layouts.HomeRegion.model_validate(raw))
    except Exception as exc:
        return {"composed": False, "error": f"region payload rejected: {exc}"}
    expected = args.get("expected_revision")
    try:
        record = home_layouts.compose_adaptive(
            workspace_id,
            regions,
            expected_revision=int(expected) if isinstance(expected, int) else None,
        )
    except home_layouts.PinnedRegionWriteError as exc:
        return {"composed": False, "error": str(exc)}
    except home_layouts.LayoutConflictError as exc:
        return {
            "composed": False,
            "error": f"the layout moved to revision {exc.stored.revision} while composing",
            "revision": exc.stored.revision,
        }
    except home_layouts.LayoutError as exc:
        return {"composed": False, "error": f"the composition was not saved: {exc}"}
    return {
        "composed": True,
        "workspace_id": workspace_id,
        "revision": record.revision,
        "region_count": len(record.layout.regions),
    }


async def _tool_dismiss_home_adaptive(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Record one adaptive-Home dismissal (#1048) through the same service the
    API route serves — one store, one count, whichever door the user takes."""
    from services import home_projections

    workspace_id = _chat_workspace_id.get()
    if not workspace_id:
        return {
            "dismissed": False,
            "error": "no Workspace context for this turn; Home is Workspace-scoped",
        }
    item_type = str(args.get("item_type") or "")
    item_id = str(args.get("item_id") or "")
    try:
        record = home_projections.record_dismissal(workspace_id, item_type, item_id, actor=user_id)
    except ValueError as exc:
        return {"dismissed": False, "error": str(exc)}
    return {
        "dismissed": True,
        "count": record["count"],
        "key": f"{item_type}:{item_id}",
    }


async def _require_project_turn(user_id: str) -> tuple[str, str, bool] | dict[str, Any]:
    """The turn's `(workspace_id, project_id)` binding, authorized — or an error.

    The Project comes from the turn's context (`_chat_project_id`), never from
    a model argument. Authorization is re-resolved from canonical persistence
    here, so a caller who named a Project they are not in — or a Project that
    belongs to another Workspace — gets the same refusal the HTTP route gives:
    fail closed, no existence oracle.
    """
    from services import project_composition, workspace_authority

    workspace_id = _chat_workspace_id.get()
    project_id = _chat_project_id.get()
    if not workspace_id or not project_id:
        return {
            "ok": False,
            "error": "no authorized Project context for this turn; "
            "Project composition is Project-scoped",
        }
    if (
        ":" in workspace_id
        or ":" in project_id
        or await workspace_authority.visible_view(user_id, workspace_id) is None
    ):
        return {"ok": False, "error": "project not found"}
    try:
        _project, can_write = await project_composition.authorize_composition(
            user_id, workspace_id, project_id
        )
    except project_composition.ProjectCompositionDenied:
        return {"ok": False, "error": "project not found"}
    return workspace_id, project_id, can_write


async def _tool_project_composition_context(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """The authorized current Project's composition context (#2556).

    What the persistent Agent receives instead of a browser: the Project's
    identity, the module manifest it may instantiate, the canonical resource
    references visible from it, the durable layout with the revision a compose
    must be built against, and the recorded module preferences — nothing from
    any other Project. Any model-supplied argument is ignored: the scope is
    the turn's, and an attempt to aim this tool elsewhere is not honored.
    """
    del args  # deliberately unread: scope comes from the turn, not the model
    bound = await _require_project_turn(user_id)
    if not isinstance(bound, tuple):
        return {"ok": False, "error": bound["error"]}
    workspace_id, project_id, _can_write = bound
    from services import project_composition

    context = await project_composition.composition_context(user_id, workspace_id, project_id)
    return {"ok": True, **context.model_dump(mode="json")}


async def _tool_compose_project_adaptive(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Compose the current Project's unpinned widget space (#2556).

    Goes through the same `services.project_composition.compose_adaptive` the
    `POST …/composition/adaptive` route serves, so a composition made in chat
    and one made over the API land in the same durable row under the same
    authority rule: pinned regions are refused to both, and a stale
    `expected_revision` comes back with the stored revision to retry against —
    a recoverable conflict, not a silent overwrite.
    """
    from services import project_composition
    from services.home_layouts import (
        HomeRegion,
        LayoutConflictError,
        LayoutError,
        PinnedRegionWriteError,
    )

    bound = await _require_project_turn(user_id)
    if not isinstance(bound, tuple):
        return {"composed": False, "error": bound["error"]}
    workspace_id, project_id, can_write = bound
    if not can_write:
        return {
            "composed": False,
            "error": "read-only Workspace members cannot change Project composition",
        }
    raw_regions = args.get("regions")
    if not isinstance(raw_regions, list):
        return {"composed": False, "error": "regions must be a list"}
    regions: list[HomeRegion] = []
    try:
        for raw in raw_regions:
            if not isinstance(raw, dict):
                raise ValueError("each region must be an object")
            # Validate the payload as-is: a payload carrying pinned regions
            # must fail loudly (PinnedRegionWriteError), never be silently
            # rewritten into an unpinned compose — same rule as Home's tool.
            regions.append(HomeRegion.model_validate(raw))
    except Exception as exc:
        return {"composed": False, "error": f"region payload rejected: {exc}"}
    expected = args.get("expected_revision")
    try:
        record = project_composition.compose_adaptive(
            workspace_id,
            project_id,
            regions,
            expected_revision=int(expected) if isinstance(expected, int) else None,
        )
    except PinnedRegionWriteError as exc:
        return {"composed": False, "error": str(exc)}
    except LayoutConflictError as exc:
        return {
            "composed": False,
            "error": f"the Project composition moved to revision {exc.stored.revision} "
            "while composing",
            "revision": exc.stored.revision,
        }
    except LayoutError as exc:
        return {"composed": False, "error": f"the composition was not saved: {exc}"}
    return {
        "composed": True,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "revision": record.revision,
        "region_count": len(record.layout.regions),
    }


async def _tool_record_project_module_preference(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Record a module preference — dismiss / more / less — for the current
    Project (#2556), through the same service the HTTP route serves.

    The Agent explains *why* it keeps or drops a module in the `reason`, and
    the durable row is what a later composition context reads — the "less of
    this" a user expresses in chat shapes the next suggestion.
    """
    from services import project_composition

    bound = await _require_project_turn(user_id)
    if not isinstance(bound, tuple):
        return {"recorded": False, "error": bound["error"]}
    workspace_id, project_id, can_write = bound
    if not can_write:
        return {
            "recorded": False,
            "error": "read-only Workspace members cannot change Project composition",
        }
    module = str(args.get("module") or "")
    preference = str(args.get("preference") or "")
    reason = args.get("reason")
    try:
        record = project_composition.record_module_preference(
            workspace_id,
            project_id,
            module,
            preference,
            actor=user_id,
            reason=reason if isinstance(reason, str) else None,
        )
    except project_composition.ModulePreferenceError as exc:
        return {"recorded": False, "error": str(exc)}
    return {
        "recorded": True,
        "project_id": project_id,
        "module": record["module_id"],
        "preference": record["preference"],
        "count": record["count"],
    }


async def _tool_set_workspace_agent_persona(
    args: dict[str, Any], user_id: str, jira_pat: str | None
) -> dict[str, Any]:
    """Swap the Workspace Agent persona (#2277) through the same service the
    `PUT /v1/workspaces/{id}/agent` route serves — one durable row, one id."""
    from services import workspace_agent, workspace_authority

    workspace_id = _chat_workspace_id.get()
    if not workspace_id:
        return {
            "swapped": False,
            "error": "no Workspace context for this turn; persona swap is Workspace-scoped",
        }
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        return {"swapped": False, "error": "workspace not found"}
    if await workspace_authority.member_role(user_id, workspace_id) != "owner":
        return {"swapped": False, "error": "only an owner can swap the Workspace Agent persona"}
    template_id = str(args.get("persona_template_id") or "")
    try:
        agent = await workspace_agent.set_workspace_agent_persona(workspace_id, template_id)
    except ValueError as exc:
        return {"swapped": False, "error": str(exc)}
    except workspace_agent.WorkspaceNotFound:
        return {"swapped": False, "error": "workspace not found"}
    except workspace_agent.WorkspaceAgentConflict as exc:
        return {"swapped": False, "error": str(exc)}
    return {
        "swapped": True,
        "workspace_id": workspace_id,
        "workspace_agent_id": agent.id,
        "persona_template_id": workspace_agent.persona_template_id(agent),
        "created_at": agent.created_at.isoformat(),
    }


def _with_jira_credential(
    handler: Callable[[dict[str, Any], str, str | None], Awaitable[dict[str, Any]]],
) -> Callable[[dict[str, Any], str, str | None], Awaitable[dict[str, Any]]]:
    """Scope legacy credential resolution to the registered Jira operations."""

    async def invoke(args: dict[str, Any], user_id: str, _credential: str | None) -> dict[str, Any]:
        return await handler(args, user_id, _get_jira_pat(user_id))

    # The census reports each registered callable by its qualified name. The
    # credential scope is a wrapper, not the operation, so it takes the
    # wrapped handler's name: without this every Jira read reported the same
    # `_with_jira_credential.<locals>.invoke` string and the artifact's
    # `distinct_handlers` count (40) contradicted its own handler column (37).
    invoke.__name__ = getattr(handler, "__name__", invoke.__name__)
    invoke.__qualname__ = getattr(handler, "__qualname__", invoke.__qualname__)
    return invoke


_TOOL_HANDLERS: dict[str, Any] = {
    "poll_jira": _with_jira_credential(_tool_poll_jira),
    "search_jira": _with_jira_credential(_tool_search_jira),
    "get_issue": _with_jira_credential(_tool_get_issue),
    "generate_exec_summary": _tool_generate_exec_summary,
    "check_blockers": _with_jira_credential(_tool_check_blockers),
    "search_confluence": _tool_search_confluence,
    "web_search": _tool_web_search,
    "browse_url": _tool_browse_url,
    "save_as_action": _tool_save_as_action,
    "create_agent_button": _tool_create_agent_button,
    "modify_agent_button": _tool_modify_agent_button,
    "remove_agent_button": _tool_remove_agent_button,
    "list_agent_buttons": _tool_list_agent_buttons,
    "query_metrics": _tool_query_metrics,
    "create_dashboard_widget": _tool_create_dashboard_widget,
    "airtable_query": _tool_airtable_query,
    "airtable_describe": _tool_airtable_describe,
    "memory_add": _tool_memory_add,
    "memory_search": _tool_memory_search,
    "memory_delete": _tool_memory_delete,
    "memory_edit": _tool_memory_edit,
    "run_workflow": _tool_run_workflow,
    "create_workflow": _tool_create_workflow,
    "update_eval": _tool_update_eval,
    "list_workflows": _tool_list_workflows,
    "suggest_widgets": _tool_suggest_widgets,
    "suggest_workflows": _tool_suggest_workflows,
    "analyze_dashboard": _tool_analyze_dashboard,
    # Workspace Home (#1048): the Agent's two doors into its own surface, both
    # through the same services the HTTP routes serve.
    "compose_home_adaptive": _tool_compose_home_adaptive,
    "dismiss_home_adaptive": _tool_dismiss_home_adaptive,
    # Project composition (#2556): the Agent's doors into the current Project's
    # widgets, bound to the turn's Project context and served by the same
    # service the HTTP routes serve.
    "project_composition_context": _tool_project_composition_context,
    "compose_project_adaptive": _tool_compose_project_adaptive,
    "record_project_module_preference": _tool_record_project_module_preference,
    # Workspace Agent persona (#2277): same write door as PUT …/agent.
    "set_workspace_agent_persona": _tool_set_workspace_agent_persona,
}

#: Compatibility aliases kept for consumer-facing capability vocabulary
#: (#3133). `fetch_program_state` and `scan_risks` are recorded on
#: materialized agent definitions and asserted by the dispatch contract test;
#: `detect_blockers` is an autonomous capability in maistro-core's PM persona
#: policy (`maistro.agents.pm_capabilities.AUTONOMOUS_CAPABILITIES`) and a
#: skill of the delivery persona in `pm_fleet.yaml`. Consumer-facing IDs stay
#: stable while pinned work exists (SPEC-121926-f807). Each alias resolves to
#: its canonical handler under the same policy class.
TOOL_ALIASES: dict[str, str] = {
    "fetch_program_state": "poll_jira",
    "scan_risks": "check_blockers",
    "detect_blockers": "check_blockers",
}
_TOOL_HANDLERS["fetch_program_state"] = _TOOL_HANDLERS["poll_jira"]
_TOOL_HANDLERS["scan_risks"] = _TOOL_HANDLERS["check_blockers"]
_TOOL_HANDLERS["detect_blockers"] = _TOOL_HANDLERS["check_blockers"]

#: Aliases retired by the #3133 census, with the consumer evidence that
#: allowed the removal (AC: no retired alias has consumers). The first pass
#: also retired `detect_blockers`, but a wider grep caught its consumers in
#: maistro-core's persona policy — it is retained above, not retired.
_RETIRED_ALIASES: list[dict[str, str]] = [
    {
        "name": "get_jira_issue",
        "canonical": "get_issue",
        "consumers": (
            "none at census revision 0857318467 — repo-wide source grep over "
            "packages/, scripts/, docs/, tests/ (all file types) found the name "
            "only in the host tables themselves and the census records"
        ),
    },
]

#: The five disposition forms the census uses (issue #3133: "Disposition
#: every handler and alias as host-service wrapper, declarative package,
#: composed skill, isolated adapter or retired").
DISPOSITION_FORMS: tuple[str, ...] = (
    "host-service wrapper",
    "declarative package",
    "composed skill",
    "isolated adapter",
    "retired",
)


@dataclass(frozen=True)
class ChatToolDisposition:
    """One shipped tool's census disposition (#3133).

    `family` groups the tool into a migration family, `disposition` is the
    selected contribution form per SPEC-121926-f807 ("Select a package, saved
    query, graph, signed adapter or host service wrapper for each"), and
    `credential_owner` names whoever holds the credential the tool needs.
    """

    family: str
    disposition: str
    credential_owner: str = "none"
    note: str = ""


#: The census disposition of every shipped canonical tool. Aliases inherit
#: their canonical's row; substrate tools register through the door below and
#: carry their row with them.
TOOL_DISPOSITIONS: dict[str, ChatToolDisposition] = {
    # Jira reads — selected form: declarative package. The #3131 package
    # migration owns the move; today the family resolves the caller's Jira
    # PAT through the host credential store and materializes the provider
    # request itself.
    "poll_jira": ChatToolDisposition(
        "jira", "declarative package", "jira PAT (host credential store)"
    ),
    "search_jira": ChatToolDisposition(
        "jira", "declarative package", "jira PAT (host credential store)"
    ),
    "get_issue": ChatToolDisposition(
        "jira", "declarative package", "jira PAT (host credential store)"
    ),
    "check_blockers": ChatToolDisposition(
        "jira", "declarative package", "jira PAT (host credential store)"
    ),
    "generate_exec_summary": ChatToolDisposition(
        "jira",
        "composed skill",
        "inherits the composed Jira reads",
        "composes poll_jira + check_blockers results; no credential of its own",
    ),
    # Confluence — selected form: declarative package (read.v1 profile). The
    # handler still carries the vendor base URL and PAT resolution in the
    # host, which is exactly the coupling this slice starts from.
    "search_confluence": ChatToolDisposition(
        "confluence", "declarative package", "confluence PAT (host credential store)"
    ),
    # Web research — selected form: isolated adapter. Execution already
    # crosses the governed tool contract (Binding -> Invocation) shared with
    # the DAG node surface (services.tool_executor.TOOLS).
    "web_search": ChatToolDisposition(
        "web", "isolated adapter", "operator Binding (governed tool contract)"
    ),
    "browse_url": ChatToolDisposition(
        "web", "isolated adapter", "operator Binding (governed tool contract)"
    ),
    # Airtable reads — selected form: declarative package (#3131).
    "airtable_query": ChatToolDisposition(
        "airtable", "declarative package", "airtable key (host credential store)"
    ),
    "airtable_describe": ChatToolDisposition(
        "airtable", "declarative package", "airtable key (host credential store)"
    ),
    # Saved agent roster — the materialization service is the one writer for
    # stores.agents, so the family stays a host-service wrapper.
    "save_as_action": ChatToolDisposition("agent-roster", "host-service wrapper"),
    "create_agent_button": ChatToolDisposition("agent-roster", "host-service wrapper"),
    "modify_agent_button": ChatToolDisposition("agent-roster", "host-service wrapper"),
    "remove_agent_button": ChatToolDisposition("agent-roster", "host-service wrapper"),
    "list_agent_buttons": ChatToolDisposition("agent-roster", "host-service wrapper"),
    # Dashboard product service.
    "query_metrics": ChatToolDisposition("dashboard", "host-service wrapper"),
    "create_dashboard_widget": ChatToolDisposition("dashboard", "host-service wrapper"),
    "suggest_widgets": ChatToolDisposition("dashboard", "host-service wrapper"),
    "analyze_dashboard": ChatToolDisposition("dashboard", "host-service wrapper"),
    # Authoritative memory — preserved per the issue: the memory services own
    # retention and the tools only project them into the chat catalog.
    "memory_add": ChatToolDisposition("memory", "host-service wrapper"),
    "memory_search": ChatToolDisposition("memory", "host-service wrapper"),
    "memory_delete": ChatToolDisposition("memory", "host-service wrapper"),
    "memory_edit": ChatToolDisposition("memory", "host-service wrapper"),
    # Workflow store services — product reads/writes over the same stores the
    # HTTP routes serve.
    "create_workflow": ChatToolDisposition("workflow", "host-service wrapper"),
    "list_workflows": ChatToolDisposition("workflow", "host-service wrapper"),
    "suggest_workflows": ChatToolDisposition("workflow", "host-service wrapper"),
    "update_eval": ChatToolDisposition("workflow", "host-service wrapper"),
    # Graph execution — canonical graph and Run authorities own execution.
    "run_workflow": ChatToolDisposition(
        "workflow",
        "composed skill",
        note="executes through execute_dag under the canonical Run authority",
    ),
    # Workspace Home (#1048) — preserved host services.
    "compose_home_adaptive": ChatToolDisposition("home", "host-service wrapper"),
    "dismiss_home_adaptive": ChatToolDisposition("home", "host-service wrapper"),
    # Project composition (#2556) — preserved project services.
    "project_composition_context": ChatToolDisposition("project", "host-service wrapper"),
    "compose_project_adaptive": ChatToolDisposition("project", "host-service wrapper"),
    "record_project_module_preference": ChatToolDisposition("project", "host-service wrapper"),
    # Workspace Agent persona (#2277).
    "set_workspace_agent_persona": ChatToolDisposition("persona", "host-service wrapper"),
    # Profile store — one writer, read-through on every call.
    "profile_get": ChatToolDisposition("profile", "host-service wrapper"),
    "profile_set": ChatToolDisposition("profile", "host-service wrapper"),
    "profile_delete": ChatToolDisposition("profile", "host-service wrapper"),
    # Model curation.
    "favorite_model": ChatToolDisposition("model-prefs", "host-service wrapper"),
}

#: Contributions added through `register_chat_tool`, kept so
#: `unregister_chat_tool` can remove exactly what a package added.
_CONTRIBUTED_TOOLS: dict[str, dict[str, Any]] = {}


def _validate_tool_schema(name: str, schema: dict[str, Any]) -> None:
    """Refuse anything that is not an OpenAI function schema naming `name`."""
    function = schema.get("function") if isinstance(schema, dict) else None
    if (
        schema.get("type") != "function"
        or not isinstance(function, dict)
        or function.get("name") != name
        or not isinstance(function.get("parameters"), dict)
    ):
        raise ValueError(
            f"schema for {name!r} must be an OpenAI function schema whose function.name is {name!r}"
        )


def _validate_contribution_names(name: str, aliases: Collection[str]) -> None:
    """Refuse bad or colliding names before any table is touched."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError(f"invalid tool name {name!r}")
    if name in _TOOL_HANDLERS or name in TOOL_ALIASES or name in TOOL_DISPOSITIONS:
        raise ValueError(f"tool {name!r} is already registered")
    for alias in aliases:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", alias):
            raise ValueError(f"invalid alias name {alias!r}")
        if alias in _TOOL_HANDLERS or alias in TOOL_ALIASES:
            raise ValueError(f"alias {alias!r} is already registered")


def register_chat_tool(
    name: str,
    handler: Callable[..., Awaitable[dict[str, Any]]],
    *,
    effect: str,
    schema: dict[str, Any] | None = None,
    aliases: Collection[str] = (),
    family: str = "contributed",
    disposition: str = "declarative package",
    credential_owner: str = "none",
    note: str = "",
    shipped: bool = False,
) -> None:
    """Contribute one chat tool without editing the host dispatch code (#3133).

    The single door by which the three host tables grow together: the callable
    handler joins `_TOOL_HANDLERS`, the policy class joins the gate's effect
    table through `register_tool_effect`, and a visible schema joins
    `PM_TOOLS`. First-party tools register through this same door, so a
    third-party package contributes with zero host edits and cannot invent a
    weaker effect class, re-classify a shipped tool, or shadow an existing
    name. Every refusal happens before any table is touched, so a refused
    contribution leaves no half-registered tool behind. Removal is
    `unregister_chat_tool`; unknown names keep failing closed in the gate.
    `shipped` marks a first-party registration that the release owns: it can
    never be unregistered, so a package's cleanup cannot remove a host tool.
    """
    if disposition not in DISPOSITION_FORMS or disposition == "retired":
        raise ValueError(
            f"invalid disposition {disposition!r} for a contributed tool; "
            f"expected one of {DISPOSITION_FORMS[:-1]}"
        )
    if not callable(handler):
        raise ValueError("chat tool handler must be callable")
    _validate_contribution_names(name, aliases)
    if schema is not None:
        _validate_tool_schema(name, schema)
    register_tool_effect(name, effect)
    for alias in aliases:
        register_tool_effect(alias, effect)
    _TOOL_HANDLERS[name] = handler
    for alias in aliases:
        TOOL_ALIASES[alias] = name
        _TOOL_HANDLERS[alias] = handler
    if schema is not None:
        PM_TOOLS.append(schema)
    TOOL_DISPOSITIONS[name] = ChatToolDisposition(
        family=family,
        disposition=disposition,
        credential_owner=credential_owner,
        note=note,
    )
    _CONTRIBUTED_TOOLS[name] = {"aliases": tuple(aliases), "schema": schema, "shipped": shipped}


def unregister_chat_tool(name: str) -> None:
    """Remove one contributed tool and its aliases, leaving the rest intact.

    The package-removal path behind the acceptance criterion that removing an
    optional package cannot break unrelated services: exactly the rows the
    contribution added are dropped, and unrelated tools are untouched.
    Shipped tools refuse: anything not added through `register_chat_tool`, and
    any first-party registration marked `shipped`, because the shipped tables
    are the release, not scratch state a package's cleanup may edit.
    """
    contribution = _CONTRIBUTED_TOOLS.get(name)
    if contribution is None:
        raise ValueError(f"tool {name!r} was not registered through register_chat_tool")
    if contribution.get("shipped"):
        raise ValueError(f"tool {name!r} is a shipped chat tool and cannot be unregistered")
    del _CONTRIBUTED_TOOLS[name]
    for alias in contribution["aliases"]:
        _TOOL_HANDLERS.pop(alias, None)
        TOOL_EFFECTS.pop(alias, None)
        TOOL_ALIASES.pop(alias, None)
    _TOOL_HANDLERS.pop(name, None)
    TOOL_EFFECTS.pop(name, None)
    TOOL_DISPOSITIONS.pop(name, None)
    if contribution["schema"] is not None:
        with contextlib.suppress(ValueError):
            PM_TOOLS.remove(contribution["schema"])


def chat_tool_census() -> dict[str, Any]:
    """The machine-readable census of the chat tool surface (#3133).

    Derived from the live tables at call time so a checked-in artifact can be
    compared against what would actually dispatch: every registry name, its
    canonical handler, the gate's policy class, whether a model-visible
    schema exists, which scopes list it, and its #3133 disposition.
    """
    schema_names = {
        tool.get("function", {}).get("name")
        for tool in PM_TOOLS
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict)
    }
    tools = []
    for name in sorted(_TOOL_HANDLERS):
        canonical = TOOL_ALIASES.get(name)
        row = TOOL_DISPOSITIONS.get(canonical or name)
        tools.append(
            {
                "name": name,
                "canonical": canonical,
                "handler": getattr(
                    _TOOL_HANDLERS[name], "__qualname__", repr(_TOOL_HANDLERS[name])
                ),
                "effect": tool_effect(name),
                "visible_schema": name in schema_names,
                "scopes": sorted(
                    scope for scope, names in TOOL_SCOPES.items() if names and name in names
                ),
                "family": row.family if row else None,
                "disposition": row.disposition if row else None,
                "credential_owner": row.credential_owner if row else None,
            }
        )
    return {
        "counts": {
            "registry_names": len(_TOOL_HANDLERS),
            "distinct_handlers": len(_TOOL_HANDLERS) - len(TOOL_ALIASES),
            "visible_schemas": len(schema_names),
            "policy_entries": len(TOOL_EFFECTS),
            "retired_aliases": len(_RETIRED_ALIASES),
        },
        "tools": tools,
        "retired_aliases": _RETIRED_ALIASES,
    }


# Add hill-climbing and structural mutation from substrate tools. They
# register through the same contribution door a third-party package uses, so
# the door is exercised by shipped code, not only by tests.
from services.substrate_tools import tool_hill_climb, tool_mutate_workflow  # noqa: E402

register_chat_tool(
    "hill_climb",
    tool_hill_climb,
    effect=TOOL_EFFECT_MUTATE,
    family="workflow",
    disposition="composed skill",
    note="substrate DAG optimizer; hidden from the model catalog (no schema)",
    shipped=True,
)
register_chat_tool(
    "mutate_workflow",
    tool_mutate_workflow,
    effect=TOOL_EFFECT_MUTATE,
    family="workflow",
    disposition="composed skill",
    note="substrate structural mutation; hidden from the model catalog (no schema)",
    shipped=True,
)


def _serialize_tool_result(result: object) -> str:
    """Serialize exactly the payload that the next model turn receives."""
    return json.dumps(result)


async def _execute_tool(
    tool_name: str,
    args: dict[str, Any],
    user_id: str,
    *,
    approved: bool = False,
    approval_evidence: dict[str, Any] | None = None,
    approval_request: Any | None = None,
    approval_decision: Any | None = None,
) -> dict[str, Any]:
    """Authorize and dispatch an explicitly registered tool.

    The #315 dispatch policy is enforced here rather than in each caller, so
    every path that reaches a handler has crossed the same authorization:
    privileged effects (destroy/mutate) need an approval the model cannot
    mint, and networked effects need a principal. ``approved`` and its evidence
    are trusted caller inputs, never model arguments; approval covers this
    dispatch only, not effects a workflow may initiate downstream.
    """
    workflow_id = (
        str(args.get("dag_id") or args.get("id") or "") if tool_name == "run_workflow" else None
    )
    request_digest = _workflow_request_digest(args) if tool_name == "run_workflow" else None
    approval_record = (
        {
            "request_id": approval_request.request_id,
            "action": approval_request.action,
            "principal": approval_request.requester,
            "workflow_id": approval_request.params.get("workflow_id"),
            "request_digest": approval_request.params.get("request_digest"),
            "actor": approval_decision.actor,
            "authority_kind": (
                approval_decision.authority.kind if approval_decision.authority else None
            ),
            "authority_scope": (
                approval_decision.authority.scope if approval_decision.authority else None
            ),
            "source": "capability_approval",
        }
        if approval_request is not None and approval_decision is not None
        else (dict(approval_evidence) if approval_evidence else None)
    )
    refusal = gate_tool_dispatch(
        tool_name,
        user_id,
        approved=approved,
        approval_evidence=approval_evidence,
        approval_request=approval_request,
        approval_decision=approval_decision,
        workflow_id=workflow_id or None,
        request_digest=request_digest,
    )
    if refusal is not None:
        return {
            "error": f"tool '{tool_name}' was not run: {refusal.reason}",
            "blocked": True,
            **({"workflow_id": workflow_id} if workflow_id else {}),
        }
    handler = _TOOL_HANDLERS.get(tool_name)
    if handler is None:
        return {"error": f"tool '{tool_name}' is unavailable", "blocked": True}
    # Preserve the existing three-argument handler contract during migration.
    result = await handler(args, user_id, None)
    if tool_name == "run_workflow":
        # This records the canonical execution identity without granting its
        # approval to any node-level effect inside the graph.
        log_audit(
            "chat_workflow_execution",
            user_id or "anonymous",
            target=str(result.get("run_id") or workflow_id or ""),
            detail={
                "workflow_id": workflow_id,
                "run_id": result.get("run_id"),
                "principal": user_id or "anonymous",
                "approval_evidence": approval_record,
                "approval_scope": "tool_dispatch_only",
                "status": result.get("status"),
                "refusal_reason": result.get("error"),
            },
            severity="warning" if result.get("error") else "info",
        )
    return result


async def _execute_workflow_with_approval(args: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Request workflow approval through the canonical capability provider.

    The request remains pending in the shared approval inbox while the caller
    waits. Resolving it through the capabilities API supplies the typed,
    cryptographically bound decision used by the chat dispatch gate; no
    chat-local approval store or execution authority is involved.
    """
    from maistro.capabilities.approval_store import redact_approval_value
    from maistro.capabilities.slots.approval import ApprovalRequest
    from services.engine import get_engine

    workflow_id = str(args.get("dag_id") or args.get("id") or "")
    request_digest = _workflow_request_digest(args)
    provider = await get_engine().capabilities.resolve("approval")
    if provider is None or not hasattr(provider, "request"):
        # Refusal must be observable even when the canonical capability is not
        # installed; otherwise an operator cannot distinguish a denied action
        # from a wiring outage.
        log_audit(
            "chat_workflow_approval_refused",
            user_id or "anonymous",
            target=workflow_id,
            detail={
                "principal": user_id or "anonymous",
                "workflow_id": workflow_id,
                "request_digest": request_digest,
                "refusal_reason": "approval_capability_unavailable",
                "effect": "mutate",
            },
            severity="warning",
        )
        return {
            "error": "workflow approval capability unavailable",
            "blocked": True,
            "workflow_id": workflow_id,
        }
    approval_request = ApprovalRequest(
        action="run_workflow",
        params={
            "workflow_id": workflow_id,
            "request_digest": request_digest,
            "request": redact_approval_value(args),
        },
        tier="policy",
        requester=user_id,
        rationale="Chat requested durable workflow execution",
    )
    log_audit(
        "chat_workflow_approval_requested",
        user_id or "anonymous",
        target=workflow_id,
        detail={
            "request_id": approval_request.request_id,
            "principal": user_id or "anonymous",
            "workflow_id": workflow_id,
            "request_digest": request_digest,
            "effect": "mutate",
        },
    )
    decision = await provider.request(approval_request)
    if not decision.approved or not decision.actor:
        log_audit(
            "chat_workflow_approval_refused",
            user_id or "anonymous",
            target=workflow_id,
            detail={
                "request_id": approval_request.request_id,
                "principal": user_id or "anonymous",
                "workflow_id": workflow_id,
                "request_digest": request_digest,
                "actor": decision.actor,
                "authority_kind": (decision.authority.kind if decision.authority else None),
                "refusal_reason": (
                    "approval_denied"
                    if not decision.approved
                    else ("missing_authority" if decision.authority is None else "missing_actor")
                ),
            },
            severity="warning",
        )
        return {
            "error": "workflow execution refused by approval",
            "blocked": True,
            "workflow_id": workflow_id,
            "approval_request_id": approval_request.request_id,
        }
    return await _execute_tool(
        "run_workflow",
        args,
        user_id,
        approval_request=approval_request,
        approval_decision=decision,
    )


async def _gated_execute_tool(
    tool_name: str,
    args: dict[str, Any],
    user_id: str,
    gate_id: str,
    *,
    approved: bool = False,
    approval_evidence: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """One model-authored tool call through the #315 boundaries.

    The call (name + arguments) is untrusted model output and is scanned at
    the user_input boundary before anything runs; the dispatch policy in
    `_execute_tool` authorizes the effect; and the result is scanned at the
    tool_result boundary before it is re-fed to the model, so an indirect
    injection riding a tool result cannot reach the next turn. Returns the
    result the model should see and the summary the stream should show —
    blocked calls return an error result rather than executing.
    """
    call_gate = await gate_untrusted(
        {"tool": tool_name, "args": args},
        surface="chat_tool_call",
        user_id=user_id,
        gate_id=gate_id,
        tool=tool_name,
    )
    if not call_gate.allowed:
        return (
            {"error": f"tool call refused by security gate ({call_gate.reason})", "blocked": True},
            "Blocked by security gate",
        )

    try:
        if tool_name == "run_workflow" and not approved and approval_evidence is None:
            result = await _execute_workflow_with_approval(args, user_id)
        elif approved or approval_evidence is not None:
            result = await _execute_tool(
                tool_name,
                args,
                user_id,
                approved=approved,
                approval_evidence=approval_evidence,
            )
        else:
            # Keep the ordinary loop's narrow call seam compatible with
            # trusted test/internal adapters that replace the executor.
            result = await _execute_tool(tool_name, args, user_id)
    except Exception as tool_exc:
        logger.warning("tool_execution_error name=%s error=%s", tool_name, tool_exc)
        result = {"error": f"Tool '{tool_name}' failed: {type(tool_exc).__name__}: {tool_exc}"}

    # Scan the exact JSON representation appended below. This makes mapping
    # keys and values share one canonical model-visible representation.
    serialized_result = _serialize_tool_result(result)
    result_gate = await gate_untrusted(
        serialized_result,
        boundary="tool_result",
        surface="chat_tool_result",
        user_id=user_id,
        gate_id=gate_id,
        tool=tool_name,
    )
    if not result_gate.allowed:
        return (
            {"error": "tool result withheld by security gate", "blocked": True},
            "Result withheld by security gate",
        )
    return result, _summarize_result(result)


# ─── Chat metrics (every chat IS a DAG run) ─────────────────────────────────

_chat_metrics: list[dict[str, Any]] = []


def _record_chat_metric(
    user_id: str, model: str, elapsed_ms: float, tokens_in: int = 0, tokens_out: int = 0
) -> None:
    _chat_metrics.append(
        {
            "user": user_id,
            "model": model,
            "latency_ms": elapsed_ms,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "ts": __import__("time").time(),
        }
    )
    if len(_chat_metrics) > 10000:
        _chat_metrics.pop(0)


def get_chat_metrics_summary(
    user_id: str | None = None, window_seconds: float | None = None
) -> dict[str, Any]:
    """Aggregate chat metrics for the dashboard.

    `user_id` scopes the aggregation to one principal's observations: the
    dashboard serves per-principal KPI envelopes, and the unscoped default
    would pool every account's latency and spend into each of them (#380).
    `window_seconds` keeps only observations newer than that; `None` (the
    default, and every pre-#380 caller) aggregates the whole ring.

    `last_observation_ts` — the newest observation in the filtered set, or
    `None` — is how a caller tells fresh data from a set nobody has added to
    since before its window began.
    """
    rows = _chat_metrics
    if user_id is not None:
        rows = [m for m in rows if m.get("user") == user_id]
    if window_seconds is not None:
        cutoff = __import__("time").time() - window_seconds
        rows = [m for m in rows if m.get("ts", 0) >= cutoff]
    if not rows:
        return {
            "count": 0,
            "latency_ms_p50": 0,
            "latency_ms_p95": 0,
            "tokens_in_total": 0,
            "tokens_out_total": 0,
            "cost_usd_total": 0.0,
            "last_observation_ts": None,
        }
    lats = sorted(m["latency_ms"] for m in rows)
    n = len(lats)
    return {
        "count": n,
        "latency_ms_p50": lats[n // 2] if n else 0,
        "latency_ms_p95": lats[int(n * 0.95)] if n else 0,
        "latency_ms_mean": sum(lats) / n if n else 0,
        "tokens_in_total": sum(m["tokens_in"] for m in rows),
        "tokens_out_total": sum(m["tokens_out"] for m in rows),
        "cost_usd_total": sum(
            m["tokens_out"] * 0.000003 + m["tokens_in"] * 0.000001 for m in rows
        ),  # rough estimate
        "last_observation_ts": max(m["ts"] for m in rows),
    }


async def run_chat_completion(
    req: ChatCompletionRequest,
    user_id: str = "",
    _llm: LLMPort | None = None,
    *,
    approval_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """PM Fleet chat — real tools, real data, real LLM synthesis."""
    try:
        return await _run_chat_completion_inner(
            req, user_id, _llm, approval_evidence=approval_evidence
        )
    except Exception as exc:
        logger.exception("run_chat_completion crashed: %s", exc)
        return {
            "choices": [
                {"message": {"role": "assistant", "content": f"Error: {type(exc).__name__}: {exc}"}}
            ],
            "model": "error",
        }


async def _run_chat_completion_inner(
    req: ChatCompletionRequest,
    user_id: str = "",
    _llm: LLMPort | None = None,
    *,
    approval_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inner implementation."""
    import time as _time

    _t0 = _time.perf_counter()

    # The inbound turn crosses the Warden input boundary before any model or
    # tool dispatch (#315) — the same detector the route layer and the HITL
    # door use. A refusal answers as an ordinary assistant message and never
    # reaches the model or the tool loop.
    gate_id = new_gate_id()
    inbound = await gate_untrusted(
        req.messages, surface="chat_turn", user_id=user_id, gate_id=gate_id
    )
    if not inbound.allowed:
        from services.chat_gate import openai_refusal

        return openai_refusal(inbound)

    s = get_settings()
    model = req.model or os.environ.get("CHAT_DEFAULT_MODEL") or s.chat_default_model
    llm = _llm or build_llm_port()
    # Scope this turn: the agent-button tools tag the roster rows they write
    # with the workspace the caller named (see `_chat_workspace_id`), and the
    # Project composition tools read the Project the caller named (see
    # `_chat_project_id`).
    _chat_workspace_id.set(_request_workspace_id(req))
    _chat_project_id.set(_request_project_id(req))

    # Build messages with PM system prompt
    messages: list[dict[str, Any]] = list(req.messages)
    if not any(m.get("role") == "system" for m in messages):
        system_prompt = _build_system_prompt(user_id)
        messages.insert(0, {"role": "system", "content": system_prompt})

    # Tool-use loop (max 5 iterations)
    for _ in range(5):
        tool_req = ChatCompletionRequest(
            messages=messages,
            model=model,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            tools=get_scoped_tools(getattr(req, "tools_scope", None)),
        )
        out = await llm.complete(tool_req)

        choice = (out.get("choices") or [{}])[0]
        msg = choice.get("message", {})
        tool_calls = msg.get("tool_calls")

        if not tool_calls:
            # Ensure content exists before returning
            content = msg.get("content")
            if not content:
                out["choices"][0]["message"]["content"] = "(Processing complete)"
            return out

        # Execute tool calls
        messages.append(
            {"role": "assistant", "content": msg.get("content") or None, "tool_calls": tool_calls}
        )
        for tc in tool_calls:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments", "{}"))
            except json.JSONDecodeError:
                args = {}

            logger.info("tool_call name=%s args=%s user=%s", name, args, user_id)
            result, _summary = await _gated_execute_tool(
                name,
                args,
                user_id,
                gate_id,
                approval_evidence=approval_evidence,
            )
            logger.info(
                "tool_result name=%s keys=%s",
                name,
                list(result.keys()) if isinstance(result, dict) else "?",
            )

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id", ""),
                    "content": _serialize_tool_result(result),
                }
            )

    # Final synthesis after tool loop exhausted — call WITHOUT tools to force content
    final_req = ChatCompletionRequest(messages=messages, model=model, temperature=req.temperature)
    final_out = await llm.complete(final_req)
    # Ensure we never return raw tool_calls to the frontend
    choice = (final_out.get("choices") or [{}])[0]
    content = choice.get("message", {}).get("content")
    if not content:
        synth = _synthesize_fallback_content(messages)
        final_out = {
            "choices": [{"message": {"role": "assistant", "content": synth}}],
            "model": model,
        }
    # Record metrics from this chat completion (it IS a DAG execution)
    _elapsed_ms = (_time.perf_counter() - _t0) * 1000
    _usage = final_out.get("usage", {})
    _record_chat_metric(
        user_id,
        model,
        _elapsed_ms,
        tokens_in=_usage.get("prompt_tokens", 0),
        tokens_out=_usage.get("completion_tokens", 0),
    )
    return final_out


def _synthesize_fallback_content(messages: list[dict[str, Any]]) -> str:
    """Format the most recent tool results as readable bullet points for the user."""
    tool_results = [m.get("content", "") for m in messages if m.get("role") == "tool"]
    lines: list[str] = []
    for tr in tool_results[-2:]:
        try:
            d = json.loads(tr)
        except Exception:
            continue
        for issue in (d.get("issues") or [])[:10]:
            lines.append(f"• **{issue.get('key')}** [{issue.get('status')}] {issue.get('summary')}")
        total = d.get("total", 0)
        if total:
            lines.insert(0, f"**{total} issues** (showing first {min(total, 10)})\n")

    if not lines:
        return (
            "Request completed but no summary was generated. Try asking a more specific question."
        )
    content = "\n".join(lines)
    content += (
        "\n\n---\n**Summary:** "
        + f"{len(lines) - 1} issues shown. Use chat to drill into specific items "
        "or ask follow-up questions."
    )
    return content


class _ToolCallAccumulator:
    """Assembles OpenAI streaming ``tool_calls`` fragments into complete tool calls.

    Providers stream a tool call across chunks: the first delta carries ``index``,
    ``id`` and ``function.name``; later deltas append ``function.arguments`` pieces
    (and may omit id/name). We accumulate by ``index`` and concatenate arguments.
    Pure/stateful — unit-tested in ``tests`` so the streaming generator stays simple.
    """

    def __init__(self) -> None:
        self._by_index: dict[int, dict[str, Any]] = {}

    def add_deltas(self, tool_call_deltas: list[dict[str, Any]]) -> None:
        for d in tool_call_deltas or []:
            idx = d.get("index", 0)
            slot = self._by_index.setdefault(
                idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
            )
            if d.get("id"):
                slot["id"] = d["id"]
            if d.get("type"):
                slot["type"] = d["type"]
            fn = d.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] = fn["name"]
            if fn.get("arguments"):
                slot["function"]["arguments"] += fn["arguments"]

    def finalize(self) -> list[dict[str, Any]]:
        return [self._by_index[i] for i in sorted(self._by_index)]

    def __bool__(self) -> bool:
        return bool(self._by_index)


async def _stream_turn(
    llm: LLMPort,
    turn_req: ChatCompletionRequest,
    tools_acc: _ToolCallAccumulator | None,
    content_out: list[str],
    *,
    model: str,
    allowed_models: Collection[str],
    iteration: int,
) -> AsyncIterator[dict[str, Any]]:
    """One llm.stream() turn: yield delta/thinking events, accumulate content
    into ``content_out`` and tool-call fragments into ``tools_acc`` (if given).

    The content-free ``chat_completion`` span measures stream construction
    through the first provider event (the concrete model-call await boundary).
    It closes before this generator yields anything to its caller, so
    cancellation or caller work between SSE yields cannot retain OTel context.
    A full-stream span would cross those yields and leak current-span context.
    """
    with telemetry.generation(
        name="chat_completion",
        model=model,
        allowed_models=allowed_models,
        metadata={"iteration": iteration, "streaming": True},
    ):
        stream = llm.stream(turn_req).__aiter__()
        try:
            chunk = await anext(stream)
        except StopAsyncIteration:
            return

    while True:
        choices = chunk.get("choices") or []
        if choices:
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if piece:
                content_out.append(piece)
                yield {"type": "delta", "content": piece}
            think = delta.get("reasoning_content")
            if think:
                yield {"type": "thinking", "content": think}
            if tools_acc is not None and delta.get("tool_calls"):
                tools_acc.add_deltas(delta["tool_calls"])
        try:
            chunk = await anext(stream)
        except StopAsyncIteration:
            return


async def _complete_turn(
    llm: LLMPort,
    turn_req: ChatCompletionRequest,
    *,
    model: str,
    allowed_models: Collection[str],
    iteration: int,
) -> dict[str, Any]:
    """Await one non-streaming model call inside a content-free span."""
    with telemetry.generation(
        name="chat_completion",
        model=model,
        allowed_models=allowed_models,
        metadata={"iteration": iteration, "streaming": False},
    ):
        return await llm.complete(turn_req)


def _registered_tool_names(tools: list[dict[str, Any]]) -> tuple[str, ...]:
    """Return the finite server-advertised tool-name allowlist."""
    names: list[str] = []
    for tool in tools:
        function = tool.get("function")
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        if isinstance(name, str):
            names.append(name)
    return tuple(names)


async def run_chat_completion_streaming(  # noqa: C901  streaming state machine
    req: ChatCompletionRequest,
    user_id: str = "",
    *,
    approval_evidence: dict[str, Any] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Streaming version — yields SSE events with real status updates."""
    s = get_settings()
    model = req.model or os.environ.get("CHAT_DEFAULT_MODEL") or s.chat_default_model
    # Same workspace scoping as the non-streaming loop: the agent-button tools
    # read this when they write roster rows. Same Project scoping (#2556).
    _chat_workspace_id.set(_request_workspace_id(req))
    _chat_project_id.set(_request_project_id(req))
    allowed_models = tuple(
        dict.fromkeys(
            candidate
            for candidate in (os.environ.get("CHAT_DEFAULT_MODEL"), s.chat_default_model)
            if candidate
        )
    )
    llm = build_llm_port()

    messages: list[dict[str, Any]] = list(req.messages)
    if not any(m.get("role") == "system" for m in messages):
        system_prompt = _build_system_prompt(user_id)
        messages.insert(0, {"role": "system", "content": system_prompt})

    # Same boundary, same policy as the non-streaming loop (#315): a refused
    # turn streams as an ordinary `done` answer and never reaches the model.
    gate_id = new_gate_id()
    inbound = await gate_untrusted(
        req.messages, surface="chat_stream_turn", user_id=user_id, gate_id=gate_id
    )
    if not inbound.allowed:
        yield {"type": "status", "message": "Checking input security…"}
        yield {
            "type": "done",
            "content": refusal_content(inbound),
            "model": "chat-gate",
            "gate_reason": inbound.reason,
        }
        return

    for iteration in range(5):
        yield {
            "type": "status",
            "message": "Sending to LLM…" if iteration == 0 else "Processing tool results…",
        }

        tool_definitions = get_scoped_tools(getattr(req, "tools_scope", None))
        registered_tool_names = _registered_tool_names(tool_definitions)
        tool_req = ChatCompletionRequest(
            messages=messages,
            model=model,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            tools=tool_definitions,
        )

        # Stream tokens + tool calls: consume raw llm.stream() deltas, emitting
        # the delta/thinking events the frontend renders, while assembling
        # fragmented tool calls (the port has .stream(), not pre-assembled chunks).
        collected_content = ""
        collected_tool_calls = None

        acc = _ToolCallAccumulator()
        content_parts: list[str] = []
        try:
            async for evt in _stream_turn(
                llm,
                tool_req,
                acc,
                content_parts,
                model=model,
                allowed_models=allowed_models,
                iteration=iteration,
            ):
                yield evt
            collected_content = "".join(content_parts)
            collected_tool_calls = acc.finalize() if acc else None
        except Exception:
            # Fall back to non-streaming
            out = await _complete_turn(
                llm,
                tool_req,
                model=model,
                allowed_models=allowed_models,
                iteration=iteration,
            )
            choice = (out.get("choices") or [{}])[0]
            msg = choice.get("message", {})
            collected_content = msg.get("content", "")
            collected_tool_calls = msg.get("tool_calls")

        # If streaming yielded nothing, fall back to non-streaming
        if not collected_content and not collected_tool_calls:
            out = await _complete_turn(
                llm,
                tool_req,
                model=model,
                allowed_models=allowed_models,
                iteration=iteration,
            )
            choice = (out.get("choices") or [{}])[0]
            msg = choice.get("message", {})
            collected_content = msg.get("content", "")
            collected_tool_calls = msg.get("tool_calls")

        if not collected_tool_calls:  # noqa: SIM102  keep detection comment attached to inner condition
            # Detect model outputting tool calls as text instead of structured tool_calls
            if (
                collected_content
                and not collected_tool_calls
                and any(
                    (t.get("function") or {}).get("name", "") in collected_content
                    for t in PM_TOOLS
                    if (t.get("function") or {}).get("name")
                )
            ):
                logger.warning("Model leaked tool calls as text — retrying non-streaming")
                out = await _complete_turn(
                    llm,
                    tool_req,
                    model=model,
                    allowed_models=allowed_models,
                    iteration=iteration,
                )
                choice = (out.get("choices") or [{}])[0]
                msg = choice.get("message", {})
                collected_content = msg.get("content", "")
                collected_tool_calls = msg.get("tool_calls")

        if not collected_tool_calls:
            if collected_content:
                yield {"type": "done", "content": collected_content, "model": model}
            else:
                yield {"type": "done", "content": "", "model": model}
            return

        # Process tool calls
        messages.append(
            {
                "role": "assistant",
                "content": collected_content or None,
                "tool_calls": collected_tool_calls,
            }
        )

        for tc in collected_tool_calls:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments", "{}"))
            except json.JSONDecodeError:
                args = {}

            yield {"type": "tool_call", "tool": name, "args": args}
            # SECURITY-REVIEW: Tool arguments/results and the user ID do not
            # cross the external telemetry boundary. The model-provided name
            # exports only when it matches this turn's server-advertised tools;
            # every other value collapses to one fixed sentinel.
            with telemetry.trace(
                name="tool_call",
                model=model,
                allowed_models=allowed_models,
                metadata={"iteration": iteration, "tool_name": name},
                allowed_tool_names=registered_tool_names,
            ):
                # `_gated_execute_tool` scans the call, enforces the dispatch
                # policy, executes, and scans the result at the tool_result
                # boundary (#315) — indirect injection in a tool result is
                # withheld before it reaches the next model turn.
                result, summary = await _gated_execute_tool(
                    name,
                    args,
                    user_id,
                    gate_id,
                    approval_evidence=approval_evidence,
                )
            yield {"type": "tool_result", "tool": name, "summary": summary}

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id", ""),
                    "content": _serialize_tool_result(result),
                }
            )

        # Continue to next iteration — the loop will send messages back to LLM
        # for synthesis after tool results are appended

    # Final synthesis
    yield {"type": "status", "message": "Finalizing…"}
    final_req = ChatCompletionRequest(messages=messages, model=model, temperature=req.temperature)
    final_out = await _complete_turn(
        llm,
        final_req,
        model=model,
        allowed_models=allowed_models,
        iteration=5,
    )
    content = (final_out.get("choices") or [{}])[0].get("message", {}).get("content", "")
    yield {"type": "done", "content": content, "model": model}


def _summarize_result(result: dict[str, Any]) -> str:
    """Short summary of a tool result for the status stream."""
    if "error" in result:
        return f"Error: {result['error'][:80]}"
    if "issues" in result:
        return f"Got {result.get('total', len(result['issues']))} issues"
    if "results" in result:
        return f"Got {result.get('total', len(result['results']))} results"
    if "created" in result:
        return "Created"
    if "saved" in result:
        return "Saved"
    return "Done"


# ── User profile tools ──
PROFILE_SCHEMA = {
    "identity": ["name", "role", "team", "department", "location", "timezone"],
    "work_context": [
        "projects",
        "tools",
        "languages",
        "platforms",
        "recurring_tasks",
        "stakeholders",
    ],
    "preferences": [
        "response_style",
        "interaction_style",
        "model_preferences",
        "topics_to_avoid",
        "assumptions_to_avoid",
        # #1050: explicit Workspace default landing surface (path). UI + API
        # + profile_set share this field; missing → Workspace Home.
        "workspace_default_landing",
        # #1050: how eagerly to restore a prior surface after absence
        # (off|brief|balanced|generous). Continuity consumer is #1822.
        "workspace_restore_aggressiveness",
        # #1050: learned-landing dismiss cooldown (path → until epoch-ms).
        "workspace_landing_suggestion_cooldown",
    ],
    "goals": ["current_focus", "okrs", "blockers", "definition_of_done"],
    "communication": ["challenge_style", "presentation_format", "terminology"],
}

# `_PROFILE_CACHE` and `hydrate_profile_cache` are deliberately absent. The
# cache was a module global that `PUT /v1/profile` wrote and these tools never
# read, and the hydrator filled it from a PostgREST table no migration in this
# repository creates -- so it filled it with `{}` and the next `profile_set`
# wrote that `{}` back, erasing whatever the panel had saved (#699).
#
# Removing the names rather than wrapping them is the point: a call site this
# change missed is an ImportError at import time, where a write-through wrapper
# would have made it a write that quietly does not land (ADR-082926-0b72).
# `services.profile_store` owns the record now, and it reads through on every
# call, so there is nothing to hydrate.


async def _tool_profile_get(
    args: dict[str, Any], user_id: str, jira_pat: str | None = None
) -> dict[str, Any]:
    """Get profile fields. No args = full profile. section= filters by category."""
    from services import profile_store

    profile = profile_store.preferences(user_id)
    section = args.get("section")
    if section and section in PROFILE_SCHEMA:
        return {
            "section": section,
            "fields": {k: profile.get(k) for k in PROFILE_SCHEMA[section] if profile.get(k)},
        }
    return {"profile": {k: v for k, v in profile.items() if v}, "schema": PROFILE_SCHEMA}


async def _tool_profile_set(
    args: dict[str, Any], user_id: str, jira_pat: str | None = None
) -> dict[str, Any]:
    """Set a profile field. e.g. field='name', value='Blake'"""
    from services import profile_store

    field = args.get("field", "")
    value = args.get("value", "")
    if not field or not value:
        return {"error": "field and value required"}
    from services.workspace_preferences import (
        PreferenceValueError,
        audit_workspace_preference,
        interpret_restore_aggressiveness_request,
    )

    # Natural-language restore requests may arrive as the value when the model
    # mirrors the user's words; map known phrases onto the durable band so the
    # same RESTORE_KEY expands the window whether UI, API, or Agent wrote it.
    if field == "workspace_restore_aggressiveness" and isinstance(value, str):
        mapped = interpret_restore_aggressiveness_request(value)
        if mapped is not None:
            value = mapped

    try:
        # Off the loop: a profile write waits inside the acknowledged `put_raw`
        # (a `State.submit_sync`) for the writer thread to commit, and this
        # runs inside the chat request's own task.
        await asyncio.to_thread(profile_store.set_field, user_id, field, value)
    except PreferenceValueError as exc:
        return {"error": str(exc)}
    except profile_store.ProfilePersistenceError as exc:
        # Reported, not swallowed. The old path suppressed the write failure
        # and answered `updated: True`, so the model told the user their fact
        # was saved when nothing held it (#699).
        return {"error": f"profile not saved: {exc}"}
    # Off the loop: Pg-backed audit schedules onto this ASGI loop and then
    # blocks on future.result — calling it inline deadlocks the worker for
    # the audit timeout whenever an Agent saves a Workspace preference.
    await asyncio.to_thread(
        audit_workspace_preference,
        actor=user_id,
        field=field,
        value=value,
        source="agent",
    )
    return {"updated": True, "field": field, "value": value}


async def _tool_profile_delete(
    args: dict[str, Any], user_id: str, jira_pat: str | None = None
) -> dict[str, Any]:
    """Remove a profile field."""
    from services import profile_store

    field = args.get("field", "")
    if not field:
        return {"error": "field required"}
    try:
        await asyncio.to_thread(profile_store.delete_field, user_id, field)
    except KeyError:
        return {"error": f"field '{field}' not found"}
    except profile_store.ProfilePersistenceError as exc:
        return {"error": f"profile not saved: {exc}"}
    return {"deleted": True, "field": field}


_TOOL_HANDLERS["profile_get"] = _tool_profile_get
_TOOL_HANDLERS["profile_set"] = _tool_profile_set
_TOOL_HANDLERS["profile_delete"] = _tool_profile_delete

PROFILE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "profile_get",
            "description": "Get the user's profile. Use before asking questions to check what's already known. Returns filled fields + schema of what can be filled.",
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": [
                            "identity",
                            "work_context",
                            "preferences",
                            "goals",
                            "communication",
                        ],
                        "description": "Optional: filter to one section",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "profile_set",
            "description": (
                "Set a profile field. Use when user shares info about themselves, "
                "their preferences, or corrections. Workspace product prefs: "
                "workspace_default_landing (path: /home|/chat|/goals|/backlog); "
                "workspace_restore_aggressiveness (off|brief|balanced|generous — "
                "how long to restore the prior surface after absence). "
                "Phrase 'hold onto my sessions longer' / 'take me back when I come back' "
                "→ workspace_restore_aggressiveness=generous (expands the restore window)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {
                        "type": "string",
                        "description": (
                            "Field name (e.g. 'name', 'role', 'response_style', "
                            "'current_focus', 'workspace_default_landing', "
                            "'workspace_restore_aggressiveness')"
                        ),
                    },
                    "value": {"type": "string", "description": "The value to store"},
                },
                "required": ["field", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "profile_delete",
            "description": "Remove a profile field.",
            "parameters": {
                "type": "object",
                "properties": {"field": {"type": "string", "description": "Field name to remove"}},
                "required": ["field"],
            },
        },
    },
]

PM_TOOLS.extend(PROFILE_TOOLS)


# ── Tool scoping ──
TOOL_SCOPES: dict[str, list[str] | None] = {
    "memory": [
        "memory_add",
        "memory_search",
        "memory_delete",
        "memory_edit",
        "profile_get",
        "profile_set",
        "profile_delete",
    ],
    "deck": ["airtable_query", "airtable_describe", "query_metrics", "memory_search"],
    "dashboard_view": [
        "poll_jira",
        "search_jira",
        "check_blockers",
        "search_confluence",
        "airtable_query",
        "query_metrics",
        "memory_search",
        "profile_get",
    ],
    "dashboard_edit": [
        "poll_jira",
        "search_jira",
        "check_blockers",
        "search_confluence",
        "airtable_query",
        "query_metrics",
        "memory_search",
        "profile_get",
        # create_widget / remove_widget / explain_widget were retired by the
        # #3133 census: no schema and no handler ever existed under those
        # names, so `get_scoped_tools` silently dropped them on every request.
        "create_dashboard_widget",
        "suggest_widgets",
        "analyze_dashboard",
    ],
    "chat": None,  # None = all tools
}


def get_scoped_tools(scope: str | None) -> list[dict[str, Any]]:
    """Return tool definitions filtered by scope. None scope = all tools."""
    if scope is None or scope == "chat":
        return PM_TOOLS
    allowed = TOOL_SCOPES.get(scope)
    if allowed is None:
        return PM_TOOLS
    return [t for t in PM_TOOLS if t.get("function", {}).get("name") in allowed]


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Optional: PG persistence for memory tools on the external deploy target
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
if os.environ.get("DEPLOY_TARGET_APP_ENV"):
    _orig_memory_add = _tool_memory_add
    _orig_memory_delete = _tool_memory_delete

    async def _pg_memory_add(args, user_id, jira_pat=None):
        result = await _orig_memory_add(args, user_id, jira_pat)
        if result.get("saved") and result.get("id"):
            try:
                from services.pg_store import pg_upsert

                await pg_upsert(
                    "hive_memory_entries",
                    {
                        "id": result["id"],
                        "user_id": user_id,
                        "key": args.get("content", "")[:60],
                        "value": args.get("content", ""),
                        "namespace": args.get("namespace", "general"),
                        "tags": args.get("tags", []),
                    },
                )
            except Exception:
                pass
        return result

    async def _pg_memory_delete(args, user_id, jira_pat=None):
        result = await _orig_memory_delete(args, user_id, jira_pat)
        if result.get("deleted"):
            try:
                from services.pg_store import pg_delete

                await pg_delete("hive_memory_entries", result["id"])
            except Exception:
                pass
        return result

    _TOOL_HANDLERS["memory_add"] = _pg_memory_add
    _TOOL_HANDLERS["memory_delete"] = _pg_memory_delete


# -- Model curation tools --
async def _tool_favorite_model(
    args: dict[str, Any], user_id: str, jira_pat: str | None = None
) -> dict[str, Any]:
    """Add/remove a model from favorites, or set a per-task default."""
    from services import profile_store

    profile = profile_store.preferences(user_id)
    model = args.get("model", "")
    action = args.get("action", "add")  # add, remove, hide, unhide, set_task
    task = args.get("task", "")  # chat, widget_wizard, biographer

    if not model:
        return {"error": "model required"}

    favorites = profile.get("favorite_models", [])
    hidden = profile.get("hidden_models", [])
    task_models = profile.get("task_models", {})

    if action == "add" and model not in favorites:
        favorites.append(model)
    elif action == "remove" and model in favorites:
        favorites.remove(model)
    elif action == "hide" and model not in hidden:
        hidden.append(model)
    elif action == "unhide" and model in hidden:
        hidden.remove(model)
    elif action == "set_task" and task:
        task_models[task] = model

    profile["favorite_models"] = favorites
    profile["hidden_models"] = hidden
    profile["task_models"] = task_models
    try:
        await asyncio.to_thread(profile_store.save, user_id, profile)
    except profile_store.ProfilePersistenceError as exc:
        return {"error": f"profile not saved: {exc}"}
    return {"updated": True, "favorites": favorites, "hidden": hidden, "task_models": task_models}


_TOOL_HANDLERS["favorite_model"] = _tool_favorite_model

PM_TOOLS.append(
    {
        "type": "function",
        "function": {
            "name": "favorite_model",
            "description": "Manage model preferences: favorite, hide, or set per-task defaults.",
            "parameters": {
                "type": "object",
                "properties": {
                    "model": {
                        "type": "string",
                        "description": "Model name (e.g. gpt-5.5, claude-haiku-4-5)",
                    },
                    "action": {
                        "type": "string",
                        "enum": ["add", "remove", "hide", "unhide", "set_task"],
                        "description": "What to do",
                    },
                    "task": {
                        "type": "string",
                        "enum": ["chat", "widget_wizard", "biographer"],
                        "description": "Task context (only for set_task)",
                    },
                },
                "required": ["model", "action"],
            },
        },
    }
)
TOOL_SCOPES["memory"].append("favorite_model")
