"""Select one registered chat tool after policy, before any credential read.

A model-facing name is only a request. The registry owns the operation, its
aliases, and the credential scope that operation may read. Unknown, removed,
and handler-less names are unavailable and never consult credentials or
transport. Policy refusal happens on the same side of that boundary.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

TOOL_EFFECT_READ = "read"
TOOL_EFFECT_NETWORK = "network"
TOOL_EFFECT_MUTATE = "mutate"
TOOL_EFFECT_DESTROY = "destroy"

_EFFECTS = frozenset(
    {TOOL_EFFECT_READ, TOOL_EFFECT_NETWORK, TOOL_EFFECT_MUTATE, TOOL_EFFECT_DESTROY}
)

ChatToolHandler = Callable[[dict[str, Any], str, str | None], Awaitable[dict[str, Any]]]
CredentialResolver = Callable[[str, str], Awaitable[str | None]]


@dataclass(frozen=True)
class ChatToolSpec:
    """Host-owned policy for one chat tool name."""

    name: str
    effect: str = TOOL_EFFECT_READ
    credential_scope: str | None = None
    alias_of: str | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("chat tool name is required")
        if self.alias_of is None and self.effect not in _EFFECTS:
            raise ValueError(f"chat tool {self.name!r} has an unknown effect")
        if self.alias_of is not None and not self.alias_of.strip():
            raise ValueError("chat tool alias target is required")


async def _no_credential(scope: str, principal: str) -> str | None:
    """Default resolver: a deployment that wired none has no secret to give."""
    del scope, principal
    return None


class ChatToolDispatcher:
    """Dispatch one chat tool call through policy, then its own handler."""

    def __init__(self, *, credentials: CredentialResolver | None = None) -> None:
        self.credentials: CredentialResolver = credentials or _no_credential
        self.approve_workflow = False
        self._specs: dict[str, ChatToolSpec] = {}
        self._handlers: dict[str, ChatToolHandler] = {}

    def declare(self, spec: ChatToolSpec) -> None:
        """Record the policy for one name. A later declaration replaces it."""
        self._specs[spec.name] = spec

    def register_handler(self, name: str, handler: ChatToolHandler) -> None:
        """Bind the handler for a declared operation. Aliases use the target."""
        self._handlers[name] = handler

    def remove(self, name: str) -> None:
        """Drop a name so a later call is unavailable and reads no credential."""
        self._specs.pop(name, None)
        self._handlers.pop(name, None)

    def resolve(self, name: str) -> ChatToolSpec | None:
        """Return the operation an alias names, or None when the name is gone."""
        seen: set[str] = set()
        current = name
        while current:
            if current in seen:
                return None
            seen.add(current)
            spec = self._specs.get(current)
            if spec is None:
                return None
            if spec.alias_of is None:
                return spec
            current = spec.alias_of
        return None

    async def dispatch(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        principal: str,
        approved: bool = False,
    ) -> dict[str, Any]:
        """Run one selected operation, or refuse it before credentials."""
        spec = self.resolve(name)
        if spec is None:
            return _unavailable(name)
        refusal = self._policy_refusal(spec, principal=principal, approved=approved)
        if refusal is not None:
            return refusal
        handler = self._handlers.get(spec.name)
        if handler is None:
            return _unavailable(name)
        credential = await self._credential_for(spec, principal)
        return await handler(dict(args), principal, credential)

    def _policy_refusal(
        self, spec: ChatToolSpec, *, principal: str, approved: bool
    ) -> dict[str, Any] | None:
        if spec.effect == TOOL_EFFECT_NETWORK and not principal.strip():
            return {
                "error": f"tool '{spec.name}' was not run: a principal is required",
                "blocked": True,
            }
        if spec.effect in {TOOL_EFFECT_MUTATE, TOOL_EFFECT_DESTROY} and not (
            approved or (spec.name == "run_workflow" and self.approve_workflow)
        ):
            return {
                "error": f"tool '{spec.name}' was not run: approval is required",
                "blocked": True,
            }
        return None

    async def _credential_for(self, spec: ChatToolSpec, principal: str) -> str | None:
        if spec.credential_scope is None:
            return None
        return await self.credentials(spec.credential_scope, principal)


def default_chat_tool_dispatcher(
    *, credentials: CredentialResolver | None = None
) -> ChatToolDispatcher:
    """The chat policy table. Handlers are registered by the deployment."""
    dispatcher = ChatToolDispatcher(credentials=credentials)
    for spec in _DEFAULT_SPECS:
        dispatcher.declare(spec)
    return dispatcher


def chat_tool_calls(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Tool calls on an OpenAI-shaped chat result, or an empty list."""
    choices = result.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(first, dict):
        return []
    message = first.get("message")
    if not isinstance(message, dict):
        return []
    calls = message.get("tool_calls")
    if not isinstance(calls, list):
        return []
    return [call for call in calls if isinstance(call, dict)]


def chat_tool_request(call: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The requested name and object arguments from one tool call."""
    function = call.get("function")
    source = function if isinstance(function, dict) else call
    name = source.get("name")
    raw_args = source.get("arguments", {})
    if isinstance(raw_args, str):
        parsed = _parse_arguments(raw_args)
    elif isinstance(raw_args, dict):
        parsed = dict(raw_args)
    else:
        parsed = {}
    return (name if isinstance(name, str) else ""), parsed


def _parse_arguments(raw: str) -> dict[str, Any]:
    import json

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _unavailable(name: str) -> dict[str, Any]:
    return {"error": f"tool '{name}' is unavailable", "blocked": True}


_DEFAULT_SPECS: tuple[ChatToolSpec, ...] = (
    ChatToolSpec(name="memory_search", effect=TOOL_EFFECT_READ),
    ChatToolSpec(name="run_workflow", effect=TOOL_EFFECT_MUTATE),
    ChatToolSpec(name="poll_jira", effect=TOOL_EFFECT_NETWORK, credential_scope="jira"),
    ChatToolSpec(name="fetch_program_state", alias_of="poll_jira"),
    ChatToolSpec(name="get_issue", effect=TOOL_EFFECT_NETWORK, credential_scope="jira"),
    ChatToolSpec(name="get_jira_issue", alias_of="get_issue"),
)
