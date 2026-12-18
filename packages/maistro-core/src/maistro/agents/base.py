"""Agent base class and handle() pipeline.

An agent is data, not a process. The runtime is shared.
handle() runs: Warden scan -> build context -> strategy.reason() -> post-turn.
"""

from __future__ import annotations

import asyncio
import logging as _logging
from collections import deque
from collections.abc import Coroutine
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from maistro.agents.tool_dispatch import ToolCallExecutor, dispatch_tool_call
from maistro.observability.correlation import current_execution_context
from maistro.security._types import ANONYMOUS_AUTH
from maistro.security.guardrail import GuardrailAction, GuardrailThresholds, ToolGuardrail
from maistro.security.normalize import to_scan_string
from maistro.security.sentinel.audit import log_scoped_tool_denial
from maistro.security.sentinel.pii_filter import scan_and_redact
from maistro.security.warden.detector import WardenContext, prior_message_context
from maistro.tools.contracts import ToolArgumentError, validate_tool_arguments
from maistro.types.agent import AgentResponse
from maistro.types.tool import ToolCall

# Bounded tool-result analysis context. Tool output is untrusted; a payload
# split across individually-benign results is only visible when the later
# fragment is scanned together with the bounded prefix of prior ones.
_TOOL_CONTEXT_MAX_TURNS = 8

_POST_TURN_SEMAPHORE = asyncio.Semaphore(8)
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()

# Admission bound for deferred post-turn work (outcome persistence, learning
# feedback, RCA/extraction). The semaphore above bounds how much of it RUNS at
# once; this bounds how much may be QUEUED, so a slow extraction provider under
# sustained traffic cannot grow memory without limit -- every queued coroutine
# retains its turn's result, tool history, input and trace.
#
# The bound is backpressure, never a drop: these are durable outcome writes. At
# the limit the finishing turn waits up to _POST_TURN_ADMISSION_WAIT_S for a
# slot to free; if none does, it waits for its own post-turn work before
# returning, as `defer_post_turn = False` already does. The response has been
# produced either way, so only its return is delayed, and the delay is bounded
# by the work itself. A turn cancelled while it waits for a slot still hands its
# work to the scheduler, and the work it pays for itself runs in a task of its
# own that the turn awaits through a shield, so cancelling a turn at either
# point cannot lose a write. That task is tracked like deferred work (shutdown
# drains it), so live tasks exceed the limit by at most the number of turns
# currently paying for their own work.
#
# Post-turn work that itself runs an agent turn (a nested handle()) already
# holds a slot, so its own post-turn work runs inline in that task: waiting for
# a slot the waiter is occupying is how a full scheduler would deadlock.
_POST_TURN_TASK_LIMIT = 256
_POST_TURN_ADMISSION_WAIT_S = 5.0
_IN_POST_TURN: ContextVar[bool] = ContextVar("maistro_in_post_turn", default=False)


def _live_post_turn_tasks(loop: asyncio.AbstractEventLoop) -> list[asyncio.Task[None]]:
    """Unfinished deferred tasks on `loop`; tasks left on a closed loop are forgotten."""
    live: list[asyncio.Task[None]] = []
    for task in list(_BACKGROUND_TASKS):
        if task.done():
            continue
        task_loop = task.get_loop()
        if task_loop.is_closed():
            _BACKGROUND_TASKS.discard(task)
        elif task_loop is loop:
            live.append(task)
    return live


async def drain_background_tasks(*, timeout: float | None = 30.0) -> None:
    """Await in-flight deferred post-turn work (shutdown and deterministic tests).

    Bounded and non-raising: work still running when `timeout` elapses is
    cancelled and logged, never left to run against storage the caller is
    about to release. Work scheduled while the drain waits is drained too, and
    a second call simply finds nothing left to wait for.
    """
    if not _BACKGROUND_TASKS:
        return
    loop = asyncio.get_running_loop()
    current = asyncio.current_task()
    deadline = None if timeout is None else loop.time() + timeout
    pending: list[asyncio.Task[None]] = []
    try:
        async with asyncio.timeout_at(deadline):
            while pending := [t for t in _live_post_turn_tasks(loop) if t is not current]:
                await asyncio.gather(*pending, return_exceptions=True)
    except TimeoutError:
        _logging.getLogger("maistro.agent").warning(
            "post_turn_drain_timeout timeout=%s cancelled=%d",
            timeout,
            sum(1 for task in pending if task.cancelled()),
        )


def _start_post_turn_task(loop: asyncio.AbstractEventLoop, coro: Coroutine[Any, Any, Any]) -> None:
    async def _runner() -> None:
        _IN_POST_TURN.set(True)
        async with _POST_TURN_SEMAPHORE:
            await coro

    task = loop.create_task(_runner())
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _run_post_turn_inline(coro: Coroutine[Any, Any, Any]) -> None:
    """Run post-turn work in the caller's task, failing as quietly as the deferred form."""
    token = _IN_POST_TURN.set(True)
    try:
        await coro
    except Exception:
        _logging.getLogger("maistro.agent").exception("post_turn_inline_failed")
    finally:
        _IN_POST_TURN.reset(token)


async def _run_post_turn_overflow(
    loop: asyncio.AbstractEventLoop, coro: Coroutine[Any, Any, Any]
) -> None:
    """The full-scheduler fallback: the turn waits for its own work, which outlives its cancellation.

    The work runs outside the semaphore, as the inline form does, but in a task
    of its own that the turn awaits through a shield. A turn cancelled while it
    waits lets the work finish, and the task is tracked with the deferred work,
    so shutdown's drain waits for it (or cancels it at its bound) like any other.
    """
    task = loop.create_task(_run_post_turn_inline(coro))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    await asyncio.shield(task)


async def _schedule_post_turn(coro: Coroutine[Any, Any, Any]) -> None:
    if _IN_POST_TURN.get():
        await _run_post_turn_inline(coro)
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _POST_TURN_ADMISSION_WAIT_S
    try:
        live = _live_post_turn_tasks(loop)
        while len(live) >= _POST_TURN_TASK_LIMIT and (remaining := deadline - loop.time()) > 0:
            await asyncio.wait(live, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            live = _live_post_turn_tasks(loop)
    except asyncio.CancelledError:
        _start_post_turn_task(loop, coro)
        raise
    if len(live) < _POST_TURN_TASK_LIMIT:
        _start_post_turn_task(loop, coro)
        return
    _logging.getLogger("maistro.agent").warning(
        "post_turn_task_limit_reached count=%d limit=%d running_inline",
        len(live),
        _POST_TURN_TASK_LIMIT,
    )
    await _run_post_turn_overflow(loop, coro)


_TOOL_SCHEMAS: dict[str, dict[str, object]] = {
    "read_file": {
        "description": "Read the contents of a file. Returns the file content as a string.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path relative to workspace root"},
            },
            "required": ["path"],
        },
    },
    "write_file": {
        "description": "Create or overwrite a file with the given content.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path relative to workspace root"},
                "content": {"type": "string", "description": "The full file content to write"},
            },
            "required": ["path", "content"],
        },
    },
    "list_files": {
        "description": "List files and directories at the given path.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Directory path (default: '.')",
                    "default": ".",
                },
            },
        },
    },
    "run_pytest": {
        "description": "Run the pytest test suite. Returns pass/fail with details.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Test path (default: 'tests/')",
                    "default": "tests/",
                },
            },
        },
    },
    "run_ruff_check": {
        "description": "Run ruff linter. Returns violations with file:line:rule.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to check", "default": "src/"},
            },
        },
    },
    "run_mypy": {
        "description": "Run mypy type checker in strict mode. Returns type errors.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to check", "default": "src/"},
            },
        },
    },
    "run_bandit": {
        "description": "Run bandit security scanner. Returns security findings.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to scan", "default": "src/"},
            },
        },
    },
    "run_ruff_format": {
        "description": "Check code formatting with ruff. Returns formatting issues.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to check", "default": "src/"},
            },
        },
    },
    "git_commit": {
        "description": "Stage all changes and create a git commit.",
        "parameters": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Commit message"},
            },
            "required": ["message"],
        },
    },
}


def _build_tool_schema(name: str, *, registry: Any = None) -> dict[str, Any] | None:
    if registry is not None:
        defn = registry.get(name)
        if defn is not None:
            if not isinstance(defn.parameters, dict) or defn.parameters.get("type") != "object":
                return None
            return {
                "type": "function",
                "function": {
                    "name": defn.name,
                    "description": defn.description,
                    "parameters": deepcopy(defn.parameters),
                },
            }

    schema = _TOOL_SCHEMAS.get(name)
    if schema:
        return {
            "type": "function",
            "function": {"name": name, **deepcopy(schema)},
        }
    # An Agent declaration is not a schema. Unknown tools must neither be
    # exposed as unrestricted input nor admitted by the shared tool boundary.
    return None


if TYPE_CHECKING:
    from maistro.agents.context_builder import ContextBuilder
    from maistro.protocols.coins import CoinLedger
    from maistro.protocols.llm import LLMClient
    from maistro.protocols.memory import LearningStore, OutcomeStore, SessionStore
    from maistro.protocols.prompts import PromptManager
    from maistro.protocols.quota import QuotaTracker
    from maistro.protocols.tracing import TracingBackend
    from maistro.types.agent import AgentIdentity


class _NullSpan:
    def __enter__(self) -> _NullSpan:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def set_input(self, _data: Any) -> _NullSpan:
        return self

    def set_output(self, _data: Any) -> _NullSpan:
        return self


def _extract_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def _redact_message_content(content: Any) -> Any:
    if isinstance(content, str):
        return scan_and_redact(content)[0]
    if isinstance(content, list):
        redacted = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                part = dict(part)
                part["text"] = scan_and_redact(str(part.get("text", "")))[0]
            redacted.append(part)
        return redacted
    return content


def _message_text(message: dict[str, Any]) -> str:
    """Extract text from one message without treating structured content as trusted."""
    return _extract_message_text(message.get("content", ""))


def _extract_user_text(messages: list[dict[str, Any]]) -> str:
    """Extract the latest user message text (handling string + content-block forms)."""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            return _message_text(msg)
    return ""


def _effective_auth(auth: Any) -> Any:
    """A missing identity is the anonymous principal, never an absence.

    Boundaries downstream (`Sentinel.process_output`, tool authorization) read
    a role-less principal and fail closed on it (#66); handing them `None`
    instead would make "no caller identity" read as "no boundary to enforce".
    A function rather than an inline conditional in `handle`: same behavior,
    and `handle` stays inside its authorized complexity budget.
    """
    return auth if auth is not None else ANONYMOUS_AUTH


class Agent:
    """A running agent instance. All behavior determined by identity + strategy."""

    def __init__(
        self,
        identity: AgentIdentity,
        strategy: Any,
        *,
        llm: LLMClient,
        context_builder: ContextBuilder,
        prompt_manager: PromptManager,
        warden: Any,
        learning_store: LearningStore | None = None,
        context_assembly_policy: Any = None,
        learning_extractor: Any = None,
        rca_extractor: Any = None,
        learning_promoter: Any = None,
        sentinel: Any = None,
        outcome_store: OutcomeStore | None = None,
        session_store: SessionStore | None = None,
        quota_tracker: QuotaTracker | None = None,
        coin_ledger: CoinLedger | None = None,
        tracer: TracingBackend | None = None,
        tool_executor: Any = None,
        tool_registry: Any = None,
        agent_resolver: Any = None,
        audit_log: Any = None,
        tool_guardrail: ToolGuardrail | None = None,
    ) -> None:
        self.identity = identity
        self._strategy = strategy
        self._llm = llm
        self._context_builder = context_builder
        self._prompt_manager = prompt_manager
        self._warden = warden
        self._learning_store = learning_store
        self._context_assembly_policy = context_assembly_policy
        self._learning_extractor = learning_extractor
        self._rca_extractor = rca_extractor
        self._learning_promoter = learning_promoter
        self._sentinel = sentinel
        self._outcome_store = outcome_store
        self._session_store = session_store
        self._quota_tracker = quota_tracker
        self._coin_ledger = coin_ledger
        self._tool_executor = tool_executor
        self._tool_registry = tool_registry
        self._tracer = tracer
        # Resolves a sub-agent name -> Agent for delegation. Callable or mapping.
        self._agent_resolver = agent_resolver
        self.defer_post_turn = True
        self.enable_cache_breakpoints = True
        # Canonical audit trail for refusals that happen before Sentinel
        # pre_call (#847): the strategy gate and this boundary's own denials.
        self._audit_log = audit_log
        # #2315: loop detection thresholds only. History is execution-scoped
        # (created in `_governed_tool_executor`) so concurrent/unrelated turns
        # on a long-lived Agent do not share repeat counts.
        self._tool_guardrail_thresholds = (
            tool_guardrail.thresholds if tool_guardrail is not None else GuardrailThresholds()
        )

    async def handle(
        self,
        messages: list[dict[str, Any]],
        auth: Any,
        *,
        intent: Any = None,
        session_id: str | None = None,
        model_override: str | None = None,
        status_callback: Any = None,
        classified_task_type: str = "",
        turn_id: str | None = None,
        goal_id: str | None = None,
        run_id: str | None = None,
        invocation_id: str | None = None,
        delegation_scope: str | None = None,
        _delegation_depth: int = 0,
    ) -> AgentResponse:
        # A missing identity is an anonymous principal, never a reason to skip
        # Sentinel. This keeps direct Agent callers on the same fail-closed path
        # as the Container composition root.
        auth = _effective_auth(auth)

        # `intent` was accepted and never read — line 219 was the only mention of
        # the name in this file. Callers that classify a request naturally pass
        # the Intent rather than restating its task_type, so honour it as the
        # fallback source instead of leaving the parameter inert. An explicit
        # `classified_task_type` still wins: the delegation path below passes it
        # deliberately and has no Intent to hand down.
        if not classified_task_type and intent is not None:
            classified_task_type = getattr(intent, "task_type", "") or ""

        trace = (
            self._tracer.create_trace(
                user_id=getattr(auth, "user_id", ""),
                session_id=session_id or "",
                name=f"agent.{self.identity.name}",
                metadata={"agent": self.identity.name},
            )
            if self._tracer
            else None
        )

        try:
            return await self._handle_traced(
                messages,
                auth,
                trace=trace,
                session_id=session_id,
                model_override=model_override,
                status_callback=status_callback,
                classified_task_type=classified_task_type,
                turn_id=turn_id,
                goal_id=goal_id,
                run_id=run_id,
                invocation_id=invocation_id,
                delegation_scope=delegation_scope,
                _delegation_depth=_delegation_depth,
            )
        except Exception as exc:
            # `handle()` had no try/finally at all, so any exception escaping the
            # body skipped `trace.end()` and `_persist_run` outright — the run
            # simply vanished, and the caller got a raw traceback string via
            # `conduit.route_request`'s catch, which by then was too late to
            # clean anything up. Provider outages are the common case (see the
            # widened catch in `_run_strategy`), so "the LLM is down" used to
            # mean "no trace, no persisted outcome, no learning".
            import logging as _log

            _log.getLogger("maistro.agent").exception(
                "handle() failed: agent=%s error=%s", self.identity.name, type(exc).__name__
            )
            if trace:
                trace.score("handle_error", 0.0, f"{type(exc).__name__}: {exc}")
            # `failed=True` is load-bearing, not decoration. Converting the
            # exception into a response is what lets the finally below run in
            # order, but a caller that branches on success would otherwise read
            # this as an answer — the A2A broker maps "no exception" straight to
            # TaskStatus.COMPLETED, so a failed delegation reported success.
            return AgentResponse.error_response(
                "I encountered an internal error. Please try again.",
                agent_name=self.identity.name,
                error=f"{type(exc).__name__}: {exc}",
            )
        finally:
            if trace:
                try:
                    trace.end()
                except Exception:  # pragma: no cover - telemetry must never mask a result
                    _logging.getLogger("maistro.agent").warning("trace.end() failed", exc_info=True)

    async def _handle_traced(
        self,
        messages: list[dict[str, Any]],
        auth: Any,
        *,
        trace: Any,
        session_id: str | None,
        model_override: str | None,
        status_callback: Any,
        classified_task_type: str,
        turn_id: str | None,
        goal_id: str | None,
        run_id: str | None,
        invocation_id: str | None,
        delegation_scope: str | None,
        _delegation_depth: int,
    ) -> AgentResponse:
        """The body of `handle()`. Never ends `trace` — the caller owns that."""
        # Session history is injected before the trust gate so prior untrusted
        # turns are part of the bounded analysis context: an override split
        # across individually-benign turns of one session is refused here,
        # before it reaches the strategy or any provider call.
        messages, session_history_count = await self._inject_session_history(messages, session_id)
        messages, blocked_response = await self._prepare_user_input(messages, trace)
        if blocked_response is not None:
            return blocked_response
        user_text = _extract_user_text(messages)

        # `user_id` (learning-scope provenance) is resolved after the trust
        # gate; session history was already injected above it, before
        # `_prepare_user_input`, so prior untrusted turns are part of the
        # bounded Warden analysis context.
        user_id = getattr(auth, "user_id", "")
        org_id = getattr(auth, "org_id", "")
        team_id = getattr(auth, "team_id", "")

        context_messages, injected_learning_ids = await self._build_context(
            messages, user_id, org_id, team_id, trace, session_id
        )

        tool_defs: list[dict[str, Any]] | None = None
        if self.identity.tools:
            tool_defs = self._tool_definitions() or None

        model = model_override or self.identity.model
        strategy_kwargs = self._build_strategy_kwargs(
            auth, trace, status_callback, classified_task_type
        )

        result = await self._run_strategy_for_turn(
            context_messages,
            model,
            tool_defs,
            strategy_kwargs,
            trace,
            turn_id,
            delegation_depth=_delegation_depth,
        )
        if result is None:
            # `_run_strategy` already caught and logged; mark it failed so this
            # is distinguishable from an answer by anything that branches on
            # success rather than on the content string.
            return AgentResponse.error_response(
                "I encountered an internal error. Please try again.",
                agent_name=self.identity.name,
                error="strategy failed",
            )

        # Delegation: the strategy decided to route to a sub-agent. Resolve the
        # target and return *its* response. Without this, a DelegateStrategy
        # result (response=None, done=False, delegate_to=<name>) would fall
        # through and produce an empty AgentResponse.
        if result.delegate_to:
            delegated = await self._delegate(
                result,
                auth=auth,
                session_id=session_id,
                model_override=model_override,
                status_callback=status_callback,
                classified_task_type=classified_task_type,
                depth=_delegation_depth,
                trace=trace,
                turn_id=turn_id,
                goal_id=goal_id,
                run_id=run_id,
                invocation_id=invocation_id,
                delegation_scope=delegation_scope,
            )
            if delegated is not None:
                return await self._sanitize_agent_response(delegated, trace)

        final_response, blocked_response = await self._prepare_final_output(
            result.response or "", trace
        )
        if blocked_response is not None:
            return blocked_response
        result.response = final_response

        tool_had_failures = bool(
            result.tool_history
            and any(
                str(h.get("result", "")).startswith("Error")
                or "error" in str(h.get("result", ""))[:50].lower()
                for h in result.tool_history
            )
        )
        await self._persist_session_messages(
            result,
            user_text=user_text,
            session_id=session_id,
            turn_id=turn_id,
        )

        post_turn = self._run_post_turn(
            result,
            auth=auth,
            model=model,
            trace=trace,
            user_text=user_text,
            user_id=user_id,
            org_id=org_id,
            team_id=team_id,
            session_id=session_id,
            tool_had_failures=tool_had_failures,
            injected_learning_ids=injected_learning_ids,
        )
        if bool(getattr(self, "defer_post_turn", True)):
            await _schedule_post_turn(post_turn)
        else:
            await post_turn

        self._finalize_trace_if_present(
            trace, result, model, session_history_count, injected_learning_ids
        )

        return AgentResponse(
            content=result.response or "",
            agent_name=self.identity.name,
        )

    async def _run_post_turn(
        self,
        result: Any,
        *,
        auth: Any,
        model: str,
        trace: Any,
        user_text: str,
        user_id: str,
        org_id: str,
        team_id: str,
        session_id: str | None,
        tool_had_failures: bool,
        injected_learning_ids: list[int],
    ) -> None:
        """RCA, learning extraction, outcome persistence, then promotion."""
        if tool_had_failures:
            await self._extract_rca(result, user_text, user_id, org_id, team_id, trace)
        await self._extract_learnings(result, user_text, user_id, org_id, team_id, trace)
        await self._persist_run_outcomes(
            result,
            auth=auth,
            model=model,
            session_id=session_id,
            org_id=org_id,
            team_id=team_id,
            tool_had_failures=tool_had_failures,
            injected_learning_ids=injected_learning_ids,
        )
        # Promote only after the current Run's outcome is recorded: the
        # outcome updates the confidence counters this turn just paid for.
        if self._learning_promoter and injected_learning_ids:
            await self._learning_promoter.check_and_promote(org_id=org_id)

    async def _inject_session_history(
        self,
        messages: list[dict[str, Any]],
        session_id: str | None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Prepend prior session history to ``messages`` (after a leading system
        message, if present). Returns ``(messages, history_count)``."""
        if not (session_id and self._session_store):
            return messages, 0
        history = await self._session_store.get_history(session_id)
        if not history:
            return messages, 0
        if messages and messages[0].get("role") == "system":
            return [messages[0], *history, *messages[1:]], len(history)
        return [*history, *messages], len(history)

    def _build_strategy_kwargs(
        self,
        auth: Any,
        trace: Any,
        status_callback: Any,
        classified_task_type: str,
    ) -> dict[str, Any]:
        """Assemble the keyword arguments passed into the reasoning strategy."""
        strategy_kwargs: dict[str, Any] = {}
        if trace:
            strategy_kwargs["trace"] = trace
        # Strategies retain these values for compatibility; the executor below
        # remains the canonical effect and content-security boundary.
        strategy_kwargs["warden"] = self._warden
        strategy_kwargs["auth"] = auth
        strategy_kwargs["security_pipeline"] = True
        if self._sentinel is not None:
            strategy_kwargs["sentinel"] = self._sentinel
        if status_callback:
            strategy_kwargs["status_callback"] = status_callback
        strategy_kwargs["identity"] = self.identity
        # The declaration is an effective allowlist at execution time; a model
        # response cannot add names merely because a provider accepts them.
        strategy_kwargs["allowed_tools"] = frozenset(self.identity.tools)
        # #847: refusals at the strategy gate precede Sentinel.pre_call, so
        # they carry their own scoped denial evidence through the canonical
        # audit log rather than only an error string.
        if self._audit_log is not None:
            strategy_kwargs["audit_log"] = self._audit_log
        if classified_task_type:
            strategy_kwargs["classified_task_type"] = classified_task_type
        return strategy_kwargs

    def _finalize_trace_if_present(
        self,
        trace: Any,
        result: Any,
        model: str,
        session_history_count: int,
        injected_learning_ids: list[int],
    ) -> None:
        if trace:
            self._finalize_trace(trace, result, model, session_history_count, injected_learning_ids)

    async def _persist_session_messages(
        self,
        result: Any,
        *,
        user_text: str,
        session_id: str | None,
        turn_id: str | None,
    ) -> None:
        """Append the user/assistant pair synchronously so the next turn sees history."""
        if not (session_id and self._session_store and result.response):
            return
        save_msgs: list[dict[str, str]] = []
        if user_text:
            save_msgs.append({"role": "user", "content": user_text})
        save_msgs.append({"role": "assistant", "content": result.response})
        await self._session_store.append_messages(session_id, save_msgs, turn_id)

    async def _persist_run_outcomes(
        self,
        result: Any,
        *,
        auth: Any,
        model: str,
        session_id: str | None,
        org_id: str,
        team_id: str,
        tool_had_failures: bool,
        injected_learning_ids: list[int],
    ) -> None:
        """Persist outcome records and learning feedback (may run off the reply path)."""
        writes: list[Coroutine[Any, Any, Any]] = []
        if self._outcome_store:
            writes.append(
                self._record_outcome(
                    result, auth, model, session_id, org_id, team_id, tool_had_failures
                )
            )

        marking_outcomes = bool(injected_learning_ids and self._learning_store)
        if marking_outcomes and self._learning_store is not None:
            writes.append(
                self._learning_store.mark_outcome(
                    injected_learning_ids,
                    success=not tool_had_failures,
                    org_id=org_id,
                )
            )

        if writes:
            await asyncio.gather(*writes)

        if marking_outcomes and tool_had_failures and self._learning_promoter:
            # Failure knowledge capture (#121, ADR-100126-8c2d): this turn's
            # recorded failure is the evidence that just moved. When a
            # learning's recorded failures now dominate its successes,
            # the promoter reclassifies it as retained ANTI_PATTERN
            # knowledge, so later Runs stop re-buying the failure.
            # Reclassification is not validation: the repertoire still
            # requires the Gauntlet like any other learning.
            await self._learning_promoter.capture_anti_patterns(org_id)

    async def _prepare_user_input(
        self,
        messages: list[dict[str, Any]],
        trace: Any,
    ) -> tuple[list[dict[str, Any]], AgentResponse | None]:
        """Scan and redact every user message before context assembly.

        Each user turn is scanned together with the bounded ordered prefix of
        the messages before it (session history included, since it is injected
        before this gate), so an instruction distributed across
        individually-benign turns is refused before it becomes trusted model
        context. Trusted system/developer turns carry an authority label and
        are never concatenated into attacker-controlled analysis text.
        """
        prepared = [dict(message) for message in messages]
        context_manager = trace.span("warden.user_input") if trace else _NullSpan()
        with context_manager as ws:
            ws.set_input({"message_count": len(messages)})
            for index, message in enumerate(prepared):
                if message.get("role") != "user":
                    continue
                content = message.get("content", "")
                text = _extract_message_text(content)
                if text and self._warden is not None:
                    scan_kwargs: dict[str, Any] = {}
                    prior = prior_message_context(prepared[: index + 1])
                    if prior:
                        scan_kwargs["context"] = prior
                    verdict = await self._warden.scan(text, "user_input", **scan_kwargs)
                    if not verdict.clean:
                        ws.set_output({"clean": False, "flags": verdict.flags})
                        if trace:
                            trace.score("blocked", 1.0, comment=f"flags: {verdict.flags}")
                        return prepared, AgentResponse.blocked_response(
                            f"Blocked by Warden: {', '.join(verdict.flags)}"
                        )
                message["content"] = _redact_message_content(content)
            ws.set_output({"clean": True})
        return prepared, None

    async def _sanitize_final_output(
        self,
        content: str,
        trace: Any,
    ) -> tuple[str, tuple[str, ...]]:
        """Scan/redact the exact assistant representation before any sink."""
        if not content:
            return content, ()
        context_manager = trace.span("warden.assistant_output") if trace else _NullSpan()
        with context_manager as ws:
            ws.set_input({"text_length": len(content)})
            if self._warden is not None:
                verdict = await self._warden.scan(content, "assistant_output")
                if not verdict.clean:
                    ws.set_output({"clean": False, "flags": verdict.flags})
                    return "", tuple(verdict.flags)
            redacted, _ = scan_and_redact(content)
            ws.set_output({"clean": True, "redacted": redacted != content})
            return redacted, ()

    async def _prepare_final_output(
        self,
        content: str,
        trace: Any,
    ) -> tuple[str, AgentResponse | None]:
        sanitized, flags = await self._sanitize_final_output(content, trace)
        if not flags:
            return sanitized, None
        if trace:
            trace.score("blocked", 1.0, comment=f"flags: {flags}")
        return "", AgentResponse.blocked_response(f"Blocked by Warden: {', '.join(flags)}")

    async def _sanitize_agent_response(
        self,
        response: AgentResponse,
        trace: Any,
    ) -> AgentResponse:
        """Re-apply the output boundary when a delegated agent returns."""
        if response.blocked or not response.content:
            return response
        content, flags = await self._sanitize_final_output(response.content, trace)
        if flags:
            if trace:
                trace.score("blocked", 1.0, comment=f"flags: {flags}")
            return AgentResponse.blocked_response(f"Blocked by Warden: {', '.join(flags)}")
        return replace(response, content=content)

    async def _build_context(
        self,
        messages: list[dict[str, Any]],
        user_id: str,
        org_id: str,
        team_id: str,
        trace: Any,
        session_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[int]]:
        """Build prompt context with the canonical execution Project scope."""
        from maistro.observability.correlation import current_execution_context

        # Graph execution binds its Project on the canonical execution context.
        # An absent Project deliberately produces no Outcome prompt block rather
        # than widening the read to every project.
        project_id = current_execution_context().project_id
        build_kwargs = {
            "prompt_manager": self._prompt_manager,
            "learning_store": self._learning_store,
            "context_assembly_policy": self._context_assembly_policy,
            "agent_id": self.identity.name,
            "user_id": user_id,
            "org_id": org_id,
            "team_id": team_id,
            "project_id": project_id,
            "session_id": session_id or "",
            "enable_cache_breakpoints": bool(getattr(self, "enable_cache_breakpoints", True)),
        }
        if not trace:
            return await self._context_builder.build(messages, self.identity, **build_kwargs)
        with trace.span("prompt.build") as ps:
            ps.set_input({"message_count": len(messages)})
            context_messages, injected_learning_ids = await self._context_builder.build(
                messages, self.identity, **build_kwargs
            )
            ps.set_output(
                {
                    "context_message_count": len(context_messages),
                    "learnings_injected": len(injected_learning_ids),
                }
            )
        return context_messages, injected_learning_ids

    async def _run_strategy_for_turn(
        self,
        context_messages: list[dict[str, Any]],
        model: str,
        tool_defs: list[dict[str, Any]] | None,
        strategy_kwargs: dict[str, Any],
        trace: Any,
        turn_id: str | None,
        *,
        delegation_depth: int = 0,
    ) -> Any:
        """Set canonical LLM correlation for one turn, then clear it."""
        set_agent_turn = getattr(self._llm, "set_agent_turn", None)
        set_turn = getattr(self._llm, "set_turn", None)
        clear_turn = getattr(self._llm, "clear_turn", None)
        if callable(set_agent_turn):
            # In-agent delegation is one tail-call chain inside one Attempt
            # (ADR-082426-6201). Its existing depth distinguishes revisits to
            # the same Agent without inventing canonical execution records.
            set_agent_turn(agent_name=self.identity.name, delegation_depth=delegation_depth)
        elif callable(set_turn):
            # Domain turn/session ids are not canonical Run ids. The client
            # adopts the identity already bound by the Attempt executor.
            del turn_id
            set_turn(agent_name=self.identity.name)
        try:
            return await self._run_strategy(
                context_messages,
                model,
                tool_defs,
                strategy_kwargs,
                trace,
                delegation_depth=delegation_depth,
            )
        finally:
            if callable(clear_turn):
                clear_turn()

    async def _run_strategy(
        self,
        context_messages: list[dict[str, Any]],
        model: str,
        tool_defs: list[dict[str, Any]] | None,
        strategy_kwargs: dict[str, Any],
        trace: Any,
        *,
        delegation_depth: int = 0,
    ) -> Any:
        """Run the reasoning strategy. Returns the result, or ``None`` on a
        handled error (caller returns a generic error response)."""
        governed_executor = self._governed_tool_executor(
            tool_defs, strategy_kwargs, delegation_depth=delegation_depth
        )
        try:
            if not trace:
                return await self._strategy.reason(
                    context_messages,
                    model,
                    self._llm,
                    tools=tool_defs,
                    tool_executor=governed_executor,
                    **strategy_kwargs,
                )
            with trace.span("strategy.reason") as ss:
                ss.set_input({"model": model, "tools": len(tool_defs) if tool_defs else 0})
                result = await self._strategy.reason(
                    context_messages,
                    model,
                    self._llm,
                    tools=tool_defs,
                    tool_executor=governed_executor,
                    **strategy_kwargs,
                )
                ss.set_output(
                    {
                        "done": result.done,
                        "tool_rounds": len(result.tool_history) if result.tool_history else 0,
                        "response_length": len(result.response or ""),
                    }
                )
            return result
        # Deliberately `Exception`, not the old
        # (ValueError, RuntimeError, TimeoutError, OSError) tuple. The most
        # likely real failure here is a provider outage, and none of the errors
        # that represents are in that tuple: the shipped LLM client raises bare
        # `httpx` errors via `raise_for_status()`, and `httpx.HTTPStatusError`,
        # `httpx.TransportError`, `AgentError`, `LLMProviderError` and
        # `CircuitOpenError` all derive from `Exception` directly. So the single
        # most common way for this to fail was also the one way it was not
        # handled. `BaseException` is still allowed through, so cancellation and
        # KeyboardInterrupt propagate as they must.
        except Exception as exc:
            import logging as _log

            _log.getLogger("maistro.agent").warning(
                "Strategy failed: agent=%s model=%s error=%s",
                self.identity.name,
                model,
                type(exc).__name__,
                exc_info=True,
            )
            if trace:
                trace.score("strategy_error", 0.0, "Strategy raised an exception")
            return None

    def _tool_definitions(self) -> list[dict[str, Any]]:
        return [
            schema
            for name in self.identity.tools
            if (schema := _build_tool_schema(name, registry=self._tool_registry)) is not None
        ]

    def _governed_tool_executor(
        self,
        tool_defs: list[dict[str, Any]] | None,
        strategy_kwargs: dict[str, Any],
        *,
        delegation_depth: int = 0,
    ) -> ToolCallExecutor:
        """Return the only executor a strategy can use at the effect boundary."""
        auth = strategy_kwargs.get("auth")
        # Strategies receive writable model exposures. Keep a host-owned deep
        # snapshot so replacing a definition or editing nested properties
        # cannot widen the contract at dispatch time.
        host_tool_defs = deepcopy(tool_defs)
        if host_tool_defs is None:
            host_tool_defs = self._tool_definitions()
        # Analysis context of prior tool results, bounded by turns regardless
        # of how many tool calls the strategy makes. The sanitized string is
        # what flows back into model context, so that is what aggregates.
        tool_context: deque[WardenContext] = deque(maxlen=_TOOL_CONTEXT_MAX_TURNS)
        # One guardrail per strategy execution — not per Agent lifetime (#2315).
        tool_guardrail = ToolGuardrail(thresholds=self._tool_guardrail_thresholds)

        async def execute(
            call: ToolCall, _agent_name: str, _delegation_depth: int, tool_round: int
        ) -> str:
            # Only the Agent owns its name and delegation depth. Hook callers
            # cannot replace them with model arguments or strategy metadata.
            raw_result = await self._authorize_and_invoke(
                call.name,
                call.arguments,
                auth,
                host_tool_defs,
                tool_call_id=call.id,
                delegation_depth=delegation_depth,
                tool_round=tool_round,
                tool_guardrail=tool_guardrail,
            )
            sanitized = await self._sanitize_tool_result(
                call.name, to_scan_string(raw_result), auth, context=list(tool_context)
            )
            tool_context.append(WardenContext(sanitized))
            return sanitized

        return ToolCallExecutor(execute)

    async def _deny_undeclared_tool(self, tool_name: str, auth: Any) -> str | None:
        """Refuse tools the Agent identity never declared, with an audit row."""
        # Declarations only narrow authority: a host Sentinel grant cannot
        # expose an undeclared tool. Check the Agent-owned identity here,
        # not the mutable tool schemas handed to strategy implementations.
        if tool_name in self.identity.tools:
            return None
        if self._audit_log is not None:
            await log_scoped_tool_denial(
                self._audit_log,
                tool_name=tool_name,
                reason="tool not in agent allowlist",
                auth=auth,
                agent_name=self.identity.name,
            )
        return f"Error: Permission denied for undeclared tool '{tool_name}'"

    async def _deny_unauthorizable_tool(self, tool_name: str, auth: Any) -> str | None:
        """Refuse tool calls with no Sentinel grant or caller auth to check."""
        if self._sentinel is not None and auth is not None:
            return None
        _logging.getLogger("maistro.agent").warning(
            "Denied tool '%s' for agent '%s': no %s to authorize it",
            tool_name,
            self.identity.name,
            "Sentinel" if self._sentinel is None else "caller auth",
        )
        if self._audit_log is not None:
            await log_scoped_tool_denial(
                self._audit_log,
                tool_name=tool_name,
                reason="no sentinel or caller auth to authorize tool",
                auth=auth,
                agent_name=self.identity.name,
            )
        return f"Error: Permission denied for tool '{tool_name}'"

    async def _deny_guardrail_block(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        auth: Any,
        guardrail: ToolGuardrail,
    ) -> str | None:
        """Refuse a call the loop-detection guardrail latched BLOCK on."""
        precheck = guardrail.check(tool_name, tool_args)
        if precheck.action is not GuardrailAction.BLOCK:
            return None
        if self._audit_log is not None:
            await log_scoped_tool_denial(
                self._audit_log,
                tool_name=tool_name,
                reason=precheck.message or "tool guardrail blocked call",
                auth=auth,
                agent_name=self.identity.name,
            )
        return f"Error: {precheck.message or f'tool guardrail blocked {tool_name!r}'}"

    def _record_guardrail_outcome(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        guardrail: ToolGuardrail,
        result: Any,
    ) -> None:
        """Feed the call's outcome into the guardrail's repeat/history counts."""
        if isinstance(result, str) and result.startswith("Error:"):
            guardrail.record(tool_name, tool_args, error=result[:200])
        else:
            guardrail.record(tool_name, tool_args, result=result)

    async def _authorize_and_invoke(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        auth: Any,
        tool_defs: list[dict[str, Any]] | None,
        *,
        tool_call_id: str = "",
        delegation_depth: int = 0,
        tool_round: int = 0,
        tool_guardrail: ToolGuardrail | None = None,
    ) -> Any:
        """Authorize one tool call against every boundary, then dispatch it.

        Model-selected and strategy-authored calls share this boundary:
        allowlist, Sentinel grant/schema check, and the loop-detection
        guardrail all run here, and the call's outcome is recorded back
        into the execution-scoped guardrail history.
        """
        for deny in (
            self._deny_undeclared_tool(tool_name, auth),
            self._deny_unauthorizable_tool(tool_name, auth),
            self._validate_tool_request(tool_name, tool_args, auth, tool_defs),
        ):
            refusal = await deny
            if refusal is not None:
                return refusal
        guardrail = tool_guardrail or ToolGuardrail(thresholds=self._tool_guardrail_thresholds)
        refusal = await self._deny_guardrail_block(tool_name, tool_args, auth, guardrail)
        if refusal is not None:
            return refusal
        try:
            result = await self._invoke_raw_tool(
                tool_name,
                tool_args,
                tool_call_id=tool_call_id,
                delegation_depth=delegation_depth,
                tool_round=tool_round,
            )
        except Exception as exc:
            guardrail.record(tool_name, tool_args, error=type(exc).__name__)
            raise
        self._record_guardrail_outcome(tool_name, tool_args, guardrail, result)
        return result

    async def _validate_tool_request(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        auth: Any,
        tool_defs: list[dict[str, Any]] | None,
    ) -> str | None:
        """Check the host schema and Sentinel's materialized input before dispatch."""
        schema = self._tool_schema(tool_name, tool_defs)
        if schema is None:
            return await self._tool_contract_refusal(
                tool_name,
                auth,
                reason="no schema registered for requested tool",
                message=f"Error: no schema is registered for tool '{tool_name}'",
            )
        verdict = await self._sentinel.pre_call(tool_name, tool_args, auth, deepcopy(schema))
        if not verdict.allowed:
            return f"Error: Permission denied for tool '{tool_name}'"
        if verdict.repaired_data is not None:
            tool_args.clear()
            tool_args.update(verdict.repaired_data)
        # Sentinel may repair arguments. Validate the exact materialized input,
        # including empty repairs and unsupported schema types, before dispatch.
        try:
            validate_tool_arguments(schema, tool_args)
        except ToolArgumentError as exc:
            return await self._tool_contract_refusal(
                tool_name,
                auth,
                reason="invalid tool arguments",
                message=f"Error: invalid arguments for tool '{tool_name}': {exc}",
            )
        return None

    async def _tool_contract_refusal(
        self, tool_name: str, auth: Any, *, reason: str, message: str
    ) -> str:
        if self._audit_log is not None:
            await log_scoped_tool_denial(
                self._audit_log,
                tool_name=tool_name,
                reason=reason,
                auth=auth,
                agent_name=self.identity.name,
            )
        return message

    @staticmethod
    def _tool_schema(
        tool_name: str, tool_defs: list[dict[str, Any]] | None
    ) -> dict[str, Any] | None:
        for tool in tool_defs or []:
            function = tool.get("function", {})
            if function.get("name") == tool_name:
                parameters = function.get("parameters")
                if isinstance(parameters, dict) and parameters.get("type") == "object":
                    return parameters
                return None
        return None

    async def _invoke_raw_tool(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        *,
        tool_call_id: str = "",
        delegation_depth: int = 0,
        tool_round: int = 0,
    ) -> Any:
        if not (self._tool_executor and callable(self._tool_executor)):
            return f"Tool '{tool_name}' not available"
        return await dispatch_tool_call(
            self._tool_executor,
            ToolCall(id=tool_call_id, name=tool_name, arguments=tool_args),
            agent_name=self.identity.name,
            delegation_depth=delegation_depth,
            tool_round=tool_round,
        )

    async def _sanitize_tool_result(
        self,
        tool_name: str,
        result: str,
        auth: Any,
        *,
        context: list[WardenContext] | None = None,
    ) -> str:
        """Sanitize tool output before it can re-enter any strategy context.

        The bounded prior tool-result ``context`` makes a payload split across
        individually-benign results detectable at the fragment that completes
        it, instead of only ever seeing one string at a time.
        """
        scan_kwargs: dict[str, Any] = {"context": context} if context else {}
        if self._sentinel is not None and auth is not None:
            return str(await self._sentinel.post_call(tool_name, result, auth, **scan_kwargs))
        if self._warden is not None:
            verdict = await self._warden.scan(result, "tool_result", **scan_kwargs)
            if not verdict.clean:
                return (
                    "[BLOCKED: tool result contained suspicious content: "
                    f"{', '.join(verdict.flags)}]"
                )
        sanitized, _ = scan_and_redact(result)
        return sanitized

    async def _extract_rca(
        self,
        result: Any,
        user_text: str,
        user_id: str,
        org_id: str,
        team_id: str,
        trace: Any,
    ) -> None:
        """Extract + store a root-cause-analysis learning from tool failures."""
        if not (self._rca_extractor and self._learning_store and result.tool_history):
            return
        if trace:
            with trace.span("rca.extraction") as rs:
                rca = await self._rca_extractor.extract_rca(user_text, result.tool_history)
                if rca:
                    rca.agent_id = self.identity.name
                    rca.user_id = user_id
                    rca.org_id = org_id
                    rca.team_id = team_id
                    await self._learning_store.store(rca)
                    rs.set_output({"rca": rca.learning[:200]})
                else:
                    rs.set_output({"rca": "none"})
        else:
            rca = await self._rca_extractor.extract_rca(user_text, result.tool_history)
            if rca:
                rca.agent_id = self.identity.name
                rca.user_id = user_id
                # Scope exactly as the traced branch does. Omitting these left
                # the RCA at its default `org_id=""` whenever tracing was off,
                # so an analysis derived from one org's tool failures was
                # stored unowned and became readable by every org.
                rca.org_id = org_id
                rca.team_id = team_id
                await self._learning_store.store(rca)

    async def _extract_learnings(
        self,
        result: Any,
        user_text: str,
        user_id: str,
        org_id: str,
        team_id: str,
        trace: Any,
    ) -> None:
        """Extract + store corrections (and, when traced, positive patterns)."""
        if not (result.tool_history and self._learning_extractor and self._learning_store):
            return
        if trace:
            with trace.span("learning.extraction") as ls:
                corrections = self._learning_extractor.extract_corrections(
                    user_text, result.tool_history
                )
                positives = self._learning_extractor.extract_positive_patterns(
                    user_text, result.tool_history
                )
                for learning in corrections + positives:
                    learning.agent_id = self.identity.name
                    learning.user_id = user_id
                    learning.org_id = org_id
                    learning.team_id = team_id
                    await self._learning_store.store(learning)
                ls.set_output(
                    {
                        "corrections": len(corrections),
                        "positives": len(positives),
                    }
                )
        else:
            corrections = self._learning_extractor.extract_corrections(
                user_text, result.tool_history
            )
            for learning in corrections:
                learning.agent_id = self.identity.name
                learning.user_id = user_id
                learning.org_id = org_id
                learning.team_id = team_id
                await self._learning_store.store(learning)

    async def _record_outcome(
        self,
        result: Any,
        auth: Any,
        model: str,
        session_id: str | None,
        org_id: str,
        team_id: str,
        tool_had_failures: bool,
    ) -> None:
        """Charge usage (when a ledger is wired) and persist an Outcome record."""
        from maistro.types.memory import Outcome

        assert self._outcome_store is not None

        charge_info: dict[str, Any] = {
            "charged_microchips": 0,
            "pricing_version": "",
        }
        # Audit and idempotency are separate fields under the coin-ledger
        # contract (ADR-100826-c0e1, #827). `charge_key` names the billable
        # unit — the canonical Run, which every governed admission mints and
        # every retry preserves — so canonical retries charge exactly once and
        # unrelated operations cannot collide. `request_id` is audit
        # correlation and may be a client-supplied `X-Request-ID`, so it must
        # never become the dedup key: a turn with no Run in scope charges
        # under no key at all rather than under a value the client chose, and
        # a conforming ledger records an unkeyed charge unconditionally. (The
        # Run-as-key choice itself predates the contract — ADR-083026-56ee —
        # which is why the turn, not its conversation, is what is billed.)
        context = current_execution_context()
        if self._coin_ledger:
            # The idempotency identity is the canonical Run id, or None when
            # this turn ran outside any Run — never a client-supplied value.
            charge_key = context.run_id or None
            charge_info = await self._coin_ledger.charge_usage(
                charge_key=charge_key,
                request_id=context.request_id,
                org_id=org_id,
                team_id=team_id,
                user_id=getattr(auth, "user_id", ""),
                model_used=model,
                provider="",
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            )

        outcome = Outcome(
            # The session goes in the field named for it. Before #748 it went
            # into `request_id`, because `Outcome` had no session field to put
            # it in -- beside the three canonical columns #709 added that do
            # mean what they say.
            session_id=session_id or "",
            request_id=context.request_id,
            task_type="",
            model_used=model,
            provider="",
            tool_calls=[
                {
                    "name": str(h.get("tool_name", "")),
                    "success": not str(h.get("result", "")).startswith("Error"),
                }
                for h in (result.tool_history or [])
            ],
            success=not tool_had_failures,
            error_type="tool_error" if tool_had_failures else "",
            org_id=org_id,
            team_id=team_id,
            user_id=getattr(auth, "user_id", ""),
            agent_id=self.identity.name,
            # Outcome prompt reads use the canonical execution Project. Keep
            # the producer ids beside it so the stored evidence remains
            # attributable to the same Run/NodeRun/Attempt (#844).
            project_id=context.project_id,
            run_id=context.run_id,
            node_run_id=context.node_run_id,
            attempt_id=context.attempt_id,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            # How many of this turn's provider calls reported usage. The token
            # pair above is a sum over those calls, so without the count a turn
            # whose providers reported nothing is stored as one that cost
            # nothing (#717).
            usage_reported_calls=getattr(result, "usage_reported_calls", None),
            charged_microchips=int(str(charge_info.get("charged_microchips", 0))),
            pricing_version=str(charge_info.get("pricing_version", "")),
        )
        await self._outcome_store.record(outcome)

    def _finalize_trace(
        self,
        trace: Any,
        result: Any,
        model: str,
        session_history_count: int,
        injected_learning_ids: list[int],
    ) -> None:
        """Attach summary metadata to the trace.

        Ending it is `handle()`'s job, in a `finally` — this used to end the
        trace here, which meant the trace was only ever closed on the one path
        that reached this call.
        """
        tool_success_count = 0
        tool_fail_count = 0
        tools_used: list[str] = []
        for th in result.tool_history or []:
            r = str(th.get("result", ""))
            tools_used.append(str(th.get("tool_name", "")))
            if r.startswith("Error") or "error" in r[:50].lower():
                tool_fail_count += 1
            else:
                tool_success_count += 1

        trace.update(
            {
                "agent": self.identity.name,
                "model": model,
                "response_length": str(len(result.response or "")),
                "tool_calls_total": str(len(result.tool_history) if result.tool_history else 0),
                "tool_calls_success": str(tool_success_count),
                "tool_calls_failed": str(tool_fail_count),
                "tools_used": ",".join(dict.fromkeys(tools_used)),
                "session_history_injected": str(session_history_count),
                "learnings_injected": str(len(injected_learning_ids)),
            }
        )

    async def _delegate(
        self,
        result: Any,
        *,
        auth: Any,
        session_id: str | None,
        model_override: str | None,
        status_callback: Any,
        classified_task_type: str,
        depth: int,
        turn_id: str | None,
        goal_id: str | None,
        run_id: str | None,
        invocation_id: str | None,
        delegation_scope: str | None,
        trace: Any,
    ) -> AgentResponse | None:
        """Invoke the sub-agent chosen by the reasoning strategy.

        Returns the sub-agent's :class:`AgentResponse`, or ``None`` if the
        target cannot be resolved (caller then falls back to normal handling).
        """
        import logging as _log

        log = _log.getLogger("maistro.agent")
        target_name = result.delegate_to

        _MAX_DELEGATION_DEPTH = 5
        if depth >= _MAX_DELEGATION_DEPTH:
            log.warning(
                "Delegation depth limit reached: agent=%s target=%s depth=%d",
                self.identity.name,
                target_name,
                depth,
            )
            if trace:
                # Score only. `handle()`'s finally owns the end; ending here too
                # would double-close the trace it is still inside.
                trace.score("delegation_depth_exceeded", 0.0, comment=target_name)
            return AgentResponse(
                content="Delegation chain too deep; aborting.",
                agent_name=self.identity.name,
            )

        target = self._resolve_agent(target_name)
        if target is None:
            log.warning(
                "Delegation target unresolved: agent=%s target=%s",
                self.identity.name,
                target_name,
            )
            return None

        delegate_text = result.delegate_message or ""

        # When Sentinel is wired (the production composition root), the
        # manifest's roster is only a request. Host policy must issue the
        # exact grant and the child receives only its effective action subset.
        delegated_auth, refusal = await self._authorize_delegation(
            auth=auth,
            target=target,
            delegate_text=delegate_text,
            session_id=session_id,
            turn_id=turn_id,
            goal_id=goal_id,
            run_id=run_id,
            invocation_id=invocation_id,
            delegation_scope=delegation_scope,
            log=log,
        )
        if refusal is not None:
            return refusal

        delegate_messages = [{"role": "user", "content": delegate_text}]

        if trace:
            trace.update({"delegated_to": target_name})

        delegated = await target.handle(
            messages=delegate_messages,
            auth=delegated_auth,
            session_id=session_id,
            model_override=model_override,
            status_callback=status_callback,
            classified_task_type=classified_task_type,
            # The delegate is the agent that persists the turn -- this one
            # returns the delegate's answer without writing a session of its
            # own -- so the identity has to reach it, or a retried delegated
            # turn is the one that duplicates (#327).
            turn_id=turn_id,
            goal_id=goal_id,
            run_id=run_id,
            invocation_id=invocation_id,
            delegation_scope=delegation_scope,
            _delegation_depth=depth + 1,
        )
        # Record who asked, on the way back out. The delegate's response is
        # returned wholesale — that is what makes the answer the delegate's —
        # so without this the agent that was actually asked is absent from
        # every record of the turn (#225, ADR-082426-6201). Prepending at each
        # level leaves the chain outermost-first however deep it went.
        return replace(
            delegated,
            delegation_chain=(self.identity.name, *delegated.delegation_chain),
        )

    async def _authorize_delegation(
        self,
        *,
        auth: Any,
        target: Agent,
        delegate_text: str,
        session_id: str | None,
        turn_id: str | None,
        goal_id: str | None,
        run_id: str | None,
        invocation_id: str | None,
        delegation_scope: str | None,
        log: Any,
    ) -> tuple[Any, AgentResponse | None]:
        """Resolve delegated authority from host policy (#845, ADR-068).

        The manifest's roster is only a request. Sentinel (when wired) must
        issue the exact grant; the child receives only its effective action
        subset. Returns ``(auth_for_target, refusal)`` — ``refusal`` is set
        exactly when host policy denies the delegation.
        """
        authorize_delegation = getattr(self._sentinel, "authorize_delegation", None)
        if authorize_delegation is None:
            return auth, None
        from dataclasses import replace as replace_dataclass

        from maistro.security.sentinel.authz_types import Principal

        owner_id = str(getattr(auth, "user_id", "") or "")
        if not owner_id:
            return auth, AgentResponse(
                content="Delegation refused: no owning principal.",
                agent_name=self.identity.name,
            )
        principal = Principal(
            id=self.identity.name,
            kind="agent",
            roles=tuple(getattr(auth, "roles", ()) or ()),
            scopes=tuple(
                value
                for value in (
                    getattr(auth, "org_id", ""),
                    getattr(auth, "team_id", ""),
                    getattr(auth, "project_id", ""),
                    f"agent:{self.identity.name}",
                )
                if value
            ),
            owner=owner_id,
        )
        decision = await authorize_delegation(
            principal=principal,
            owner_id=owner_id,
            delegating_agent_id=self.identity.name,
            target_agent_id=target.identity.name,
            goal_id=self._first_set(goal_id, getattr(auth, "goal_id", ""), session_id),
            run_id=self._first_set(run_id, getattr(auth, "run_id", ""), turn_id),
            invocation_id=self._first_set(
                invocation_id, getattr(auth, "invocation_id", ""), turn_id
            ),
            scope=self._first_set(
                delegation_scope,
                getattr(auth, "project_id", ""),
                getattr(auth, "team_id", ""),
                getattr(auth, "org_id", ""),
                owner_id,
            ),
            requested_actions=frozenset(self._delegated_target_actions(target)),
            artifact=delegate_text,
        )
        if not decision.allowed:
            log.warning(
                "Delegation refused by host policy: agent=%s target=%s reason=%s",
                self.identity.name,
                target.identity.name,
                decision.reason,
            )
            return auth, AgentResponse(
                content=f"Delegation refused: {decision.reason}",
                agent_name=self.identity.name,
            )
        if not hasattr(auth, "delegated_actions"):
            return auth, AgentResponse(
                content="Delegation refused: authorization envelope cannot be carried.",
                agent_name=self.identity.name,
            )
        log.info(
            "Delegation authorized by host policy: agent=%s target=%s grant_ref=%s granted_by=%s",
            self.identity.name,
            target.identity.name,
            decision.grant_ref,
            decision.granted_by,
        )
        delegated_auth = replace_dataclass(
            auth,
            delegated_actions=decision.effective_actions,
            delegation_grant_ref=decision.grant_ref,
            delegation_expires_at=decision.expires_at,
            on_behalf_of=self.identity.name,
        )
        return delegated_auth, None

    @staticmethod
    def _first_set(*values: str | None) -> str:
        """First non-empty string, mirroring the ``a or b or c`` fallbacks."""
        for value in values:
            if value:
                return value
        return ""

    @staticmethod
    def _delegated_target_actions(target: Agent) -> tuple[str, ...]:
        """Return advertised tools as requests, never as authority."""
        return tuple(target.identity.tools)

    def _resolve_agent(self, name: str) -> Agent | None:
        """Look up a sub-agent by name via the configured resolver.

        The resolver may be a callable ``name -> Agent | None`` or a mapping.
        """
        resolver = self._agent_resolver
        if resolver is None:
            return None
        target = resolver(name) if callable(resolver) else resolver.get(name)
        return target if isinstance(target, Agent) else None
