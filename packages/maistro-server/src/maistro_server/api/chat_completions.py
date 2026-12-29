"""OpenAI-compatible /v1/chat/completions endpoint for Open WebUI integration.

This translates between OpenAI chat format and the Maistro conductor pipeline.
Supports streaming SSE responses.

**The turn goes through the Conduit** (#142, ADR-082426-2192). It used to call
`maistro.agents.conductor.run_task` directly — the executor the `TaskRunner`
invokes, not an entry point — so it skipped the classifier, the intent registry,
the router and the session store. `Container.route_request` is the seam every
other chat turn in the process uses, and this door now uses it too.

That seam also owns the two things #150 had to build here for want of a
Container, so they are gone from this module rather than maintained beside it:

- **The Gate scan.** `CLAUDE.md`'s sixth decision is that all input is untrusted
  and the Warden scans at every trust boundary. `Conduit.route_request` scans
  first and answers a refusal as an ordinary OpenAI-shaped assistant message
  with `finish_reason="content_filter"` — a refusal is a normal answer, not a
  500 — and never reaches an agent.
- **The canonical Run.** One Run per turn (ADR-082326-c126), terminalized by
  `Container.route_request` however the turn ends, with `run_id` returned
  additively. A turn that cannot get its Run is refused with a retryable 503
  and never dispatched (#1108).

What stays here is what is genuinely this endpoint's: the OpenAI request and
response shapes, the SSE framing, the `X-Maistro-Run-Id` header, the
abandoned-stream cleanup, and the 502/504 sanitisation that keeps upstream
detail out of client-visible errors.

Two lifecycle notes that do not move.

`Container.route_request` closes the Run before returning, so by the time the
stream starts the Run is already terminal — a client that disconnects mid-stream
cannot leave one open. `_close_if_open` remains for the one case it cannot
cover: a client that disconnects at the very first `yield`, before
`route_request` is ever called, would otherwise strand a Run this module
admitted for the response header. It leaves alone a Run `route_request`
deliberately left open for recovery after `ChatDispatchUnrecorded` (#1108).

The Run is admitted here, not by `route_request`, for exactly that header: the
streaming branch has to name the Run before the first byte, and the seam cannot
hand it back until the turn is over. `route_request` is told about it so it does
not admit a second.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import structlog
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from maistro.agents.types import LLMProviderError
from maistro.capabilities.binding_store import BindingResolutionError
from maistro.constants import STREAM_CHUNK_SIZE
from maistro.runs.chat_refusal import CHAT_TURN_RETRY_AFTER_S, ChatTurnRefused
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.runs.model import TERMINAL_ATTEMPT_STATUSES, AttemptStatus, Run
from maistro.runs.store import RunStore
from maistro.security._types import AuthContext
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = structlog.get_logger()

router = APIRouter(prefix="/v1", tags=["openai-compat"])
_NO_MODEL_ACCESS = "A provider needs to be connected."

#: OpenAI's own finish_reason for a refusal, so a client that already handles
#: moderation needs no Maistro-specific case.
CONTENT_FILTER = "content_filter"

#: Response header naming a streamed turn's canonical Run. Listed in the app's
#: CORS `expose_headers`, without which a browser client is sent it and then
#: cannot read it.
RUN_ID_HEADER = "X-Maistro-Run-Id"

#: What a failed turn records on its Run — re-exported from core, which now
#: owns the mapping because `Container.route_request` is what writes it (#142).
#: Kept as names here so a test or a client reading this module still finds
#: them where they were.

#: The process's Container (#142). None before the lifespan installs one, and
#: in tests that exercise the response shapes without wiring a runtime.
_container: Any = None


def configure_container(container: Any) -> None:
    """Install the Container this endpoint routes through, from the lifespan.

    One object rather than the three #150 installed separately (a Gate, an
    admitter, a store). The Container carries all of them, already agreeing
    with each other and with the rest of the process — which is the point of
    building one, and why a Gate this module wired itself would now be the odd
    one out rather than the safe default it was.
    """
    global _container
    _container = container


class ChatMessage(BaseModel):
    role: str
    content: str | None = None


class ChatCompletionRequest(BaseModel):
    model: str = "maistro-tier-2"
    messages: list[ChatMessage]
    # Optional Maistro correlation for clients that already have a session.
    # OpenAI clients ignore this additive field, while the canonical Run keeps
    # the conversation identity separate from the HTTP request identity.
    session_id: str | None = None
    stream: bool = False
    temperature: float | None = None
    max_tokens: int | None = None


class Choice(BaseModel):
    index: int = 0
    message: ChatMessage
    finish_reason: str = "stop"


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatCompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: f"chatcmpl-{uuid.uuid4().hex[:8]}")
    object: str = "chat.completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str = ""
    choices: list[Choice]
    usage: Usage = Field(default_factory=Usage)
    #: The canonical Run this turn was admitted as (#150). Additive: every
    #: field an OpenAI client reads is unchanged, and this one sits beside
    #: them. Always set on an answered turn: one with no Run is refused (#1108).
    run_id: str | None = None


class DeltaMessage(BaseModel):
    role: str | None = None
    content: str | None = None


class StreamChoice(BaseModel):
    index: int = 0
    delta: DeltaMessage
    finish_reason: str | None = None


class ChatCompletionChunk(BaseModel):
    id: str = ""
    object: str = "chat.completion.chunk"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str = ""
    choices: list[StreamChoice]
    #: Set on the opening and closing chunks of a stream (#150), so a consumer
    #: that keeps only one of them still learns the turn's canonical identity.
    #: Content chunks leave it null rather than repeating it on every frame.
    run_id: str | None = None


def _log_chat_failure(
    event: str,
    *,
    request_id: str | None,
    run: Run | None,
    method: str,
    with_traceback: bool = False,
) -> None:
    """Log a chat failure with identifiers only. Message content stays out."""
    fields: dict[str, object] = {
        "request_id": request_id,
        "run_id": None if run is None else run.run_id,
    }
    if with_traceback:
        fields["exc_info"] = True
    getattr(logger, method)(event, **fields)


def _auth_context(auth: Principal | None) -> AuthContext | None:
    """The identity every strike path keys on.

    Built rather than passed through: handing the pipeline an object that
    merely happens to have a `user_id` would work until one of those paths
    reached for anything else. `Container.route_request` also refuses to run
    with `auth=None` while a permission table or strike tracker is armed, so
    this is what keeps an authenticated caller from tripping that refusal.
    """
    if auth is None:
        return None
    return AuthContext(
        user_id=auth.user_id,
        roles=auth.roles,
        org_id=getattr(auth, "org_id", ""),
        team_id=getattr(auth, "team_id", ""),
        project_id=getattr(auth, "project_id", ""),
    )


def _unavailable(retry_after_s: int = CHAT_TURN_RETRY_AFTER_S) -> HTTPException:
    """The retryable refusal a turn gets when it cannot be governed by a Run."""
    return HTTPException(
        status_code=503,
        detail="Chat is temporarily unavailable; retry the request",
        headers={"Retry-After": str(retry_after_s)},
    )


async def _admit_turn(
    request: ChatCompletionRequest,
    auth: Principal | None,
    *,
    request_id: str | None = None,
) -> Run:
    """Admit this turn as a canonical Run, or refuse it with a retryable 503.

    Admitted here rather than left to `Container.route_request` because the
    streaming branch names the Run in a response header, and headers go out
    before the first byte — the seam cannot hand one back until the turn is
    over. The Run is then passed to `route_request`, which adopts it instead
    of admitting a second.

    Through the seam's own admission, so this door refuses, and compensates a
    half-admitted Run, exactly as `route_request` would. A turn that cannot get
    its canonical Run is refused and never dispatched (#1108 owner decision,
    amending ADR-082326-c126) — raised before the `StreamingResponse` exists,
    so a streaming caller gets a real 503 too.

    The turn's provenance travels with the admission: `session_id` keeps the
    conversation identity on the Run, and `request_id` the HTTP request that
    carried it, exactly as the task path records them.

    A full active-Run ceiling (#1182) is answered with 429 instead: that is
    backpressure, not an outage.
    """
    if _container is None:
        raise _unavailable()
    try:
        run: Run = await _container._admit_chat_turn(
            [m.model_dump() for m in request.messages],
            auth=_auth_context(auth),
            session_id=request.session_id,
            request_id=request_id,
            # A dispatch follows in this process — `_route` below — so the
            # Run is shielded from the chat retention window until the turn
            # closes. Without the shield, a burst could evict this Run in the
            # gap between its admission (here, for the response header) and
            # its first Attempt, turning a live turn into a refusal.
            dispatch_pending=True,
        )
    except RunConcurrencyExceeded as exc:
        # Backpressure, not an admission outage (#1182): 429, not 503.
        raise HTTPException(
            status_code=429,
            detail=f"too many active runs for this {exc.scope}; retry shortly",
            headers={"Retry-After": str(CHAT_TURN_RETRY_AFTER_S)},
        ) from exc
    except ChatTurnRefused as exc:
        logger.warning("chat_completions_turn_refused", reason=exc.detail)
        raise _unavailable(exc.retry_after_s) from exc
    return run


async def _route(
    request: ChatCompletionRequest,
    auth: Principal | None,
    run: Run | None,
    *,
    request_id: str | None = None,
) -> tuple[str, str]:
    """The turn's answer and its finish reason, from the Conduit.

    `route_request` scans, classifies, resolves an agent, and terminalizes the
    Run — including when the turn raises. So there is nothing to close here on
    either path, and a refusal arrives as an ordinary answer carrying
    `content_filter` rather than as a separate branch this module has to
    recognise.

    A turn that reaches here without a Container has nowhere to go. That is a
    wiring failure, not a request failure, so it raises and the caller maps it
    to a 500 like any other.
    """
    if _container is None:
        raise RuntimeError("chat completions received a request before a Container was wired")
    result = await _container.route_request(
        [m.model_dump() for m in request.messages],
        auth=_auth_context(auth),
        session_id=request.session_id,
        request_id=request_id,
        run=run,
    )
    return _answer_of(result)


def _answer_of(result: dict[str, Any]) -> tuple[str, str]:
    """The assistant text and finish reason inside an OpenAI-shaped result.

    Defensive at every hop rather than indexing through: the shape comes from
    whichever agent handled the turn, and a malformed one should degrade to an
    empty answer that a client can render, not to a `KeyError` that becomes a
    500 after the work already succeeded.
    """
    choices = result.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else {}
    if not isinstance(first, dict):
        return "", "stop"
    message = first.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    finish = first.get("finish_reason")
    return (
        content if isinstance(content, str) else "",
        finish if isinstance(finish, str) else "stop",
    )


def _text_chunks(chunk_id: str, model: str, text: str) -> Iterator[str]:
    """The SSE content chunks for one answer, one at a time.

    A generator, not a list: each frame carries `STREAM_CHUNK_SIZE`
    characters, so a long answer becomes thousands of separate Pydantic models
    and JSON strings. Building them all before yielding the first one holds
    many times the answer's own size in memory and delays the first frame for
    no reason.
    """
    for i in range(0, len(text), STREAM_CHUNK_SIZE):
        chunk = ChatCompletionChunk(
            id=chunk_id,
            model=model,
            choices=[StreamChoice(delta=DeltaMessage(content=text[i : i + STREAM_CHUNK_SIZE]))],
        )
        yield f"data: {chunk.model_dump_json()}\n\n"


#: What an abandoned turn's Run records. Cancelled, not failed: nothing went
#: wrong with the work, the reader left before it was done.
ABANDONED = "stream abandoned before the turn completed"

#: Strong references to in-flight cleanup writes, so the loop cannot collect
#: one mid-write. Discarded as each finishes.
_pending_closes: set[asyncio.Task[None]] = set()


async def _left_for_recovery(store: RunStore, run_id: str) -> bool:
    """Whether an Attempt under this Run is recovery's to settle, not ours.

    A live Attempt is reclaimed by `recover_abandoned_attempts`; a COMPLETED
    one is the evidence `AttemptLifecycleReconciler` re-derives the record
    from. A failed or cancelled Attempt, or none at all, leaves nothing to
    recover, so a Run still open over one is the stream's to close.
    """
    for node_run in await store.list_node_runs(run_id):
        for attempt in await store.list_attempts(node_run.node_run_id):
            if (
                attempt.status not in TERMINAL_ATTEMPT_STATUSES
                or attempt.status is AttemptStatus.COMPLETED
            ):
                return True
    return False


async def _close_if_open(run: Run) -> None:
    """Terminalize a Run abandoned before its turn was dispatched.

    Idempotent by design: every ordinary path closes its own Run, so this reads
    the Run back and does nothing when it is already terminal.

    After `ChatDispatchUnrecorded`, `Container.route_request` leaves the Run
    RUNNING on purpose over an Attempt recovery can settle (#1108).
    Cancelling it here would overwrite that evidence with an abandonment that
    never happened, so such a Run is left alone.
    """
    if _container is None:
        return
    try:
        if await _left_for_recovery(_container.run_store, run.run_id):
            return
        from maistro.runs.service import RunExecutionService
        from maistro.runtime import PythonExecutionRuntime

        # Released before the cancel rather than after: the mark shields a
        # Run only until its dispatch settles, and an abandoned stream is
        # past that — this close is the settlement, whichever write wins.
        _container._release_chat_dispatch(run)
        await RunExecutionService(
            store=_container.run_store,
            runtime=PythonExecutionRuntime(),
        ).cancel_run(run.run_id, error=ABANDONED)
        # The stream admits before dispatch, so a burst can make every Run live
        # until cleanup. Sweep after terminalizing the last one as well as on
        # the normal route so abandoned streams cannot bypass the chat bound.
        await _container._sweep_chat_runs()
    except Exception:
        logger.exception("chat_completions_abandoned_run_close_failed", run_id=run.run_id)


async def _stream_conductor_response(
    request: ChatCompletionRequest,
    auth: Principal | None = None,
    run: Run | None = None,
    *,
    request_id: str | None = None,
) -> AsyncIterator[str]:
    """Stream the turn, and close its Run however the stream ends.

    The Run is RUNNING from before the generator starts — it is admitted in the
    route handler so the header can carry it — which means a client that
    disconnects at the very first `yield`, before the scan or the conductor
    runs, would strand it there forever. `ChatRunAdmitter` refuses to sweep a
    non-terminal Run, so repeated early disconnects would grow the store
    without bound as well as lying about a process that died.

    The cleanup is started as a task before being awaited, so it completes even
    when this frame is torn down by `GeneratorExit`, where awaiting is not
    allowed to suspend.
    """
    try:
        async for chunk in _stream_turn(request, auth, run, request_id=request_id):
            yield chunk
    finally:
        if run is not None:
            closing = asyncio.ensure_future(_close_if_open(run))
            _pending_closes.add(closing)
            closing.add_done_callback(_pending_closes.discard)
            with contextlib.suppress(BaseException):
                await asyncio.shield(closing)


async def _stream_turn(
    request: ChatCompletionRequest,
    auth: Principal | None = None,
    run: Run | None = None,
    *,
    request_id: str | None = None,
) -> AsyncIterator[str]:
    """Stream the conductor response as SSE chunks."""
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:8]}"
    run_id = run.run_id if run is not None else None

    # Send role chunk
    role_chunk = ChatCompletionChunk(
        id=chunk_id,
        model=request.model,
        choices=[StreamChoice(delta=DeltaMessage(role="assistant"))],
        run_id=run_id,
    )
    yield f"data: {role_chunk.model_dump_json()}\n\n"

    # The whole answer is computed and then chunked — the endpoint has always
    # worked this way, and routing through the Conduit does not change it. The
    # refusal path is no longer separate: a Gate block arrives as an ordinary
    # answer carrying `content_filter`, so it streams like any other.
    try:
        response_text, finish_reason = await _route(request, auth, run, request_id=request_id)
    except TimeoutError:
        _log_chat_failure(
            "chat_completions_timeout",
            request_id=request_id,
            run=run,
            method="error",
        )
        error_event = {"error": {"type": "timeout", "message": "LLM call timed out"}}
        yield f"data: {json.dumps(error_event)}\n\n"
        yield "data: [DONE]\n\n"
        return
    except LLMProviderError:
        _log_chat_failure(
            "chat_completions_llm_error",
            request_id=request_id,
            run=run,
            method="exception",
        )
        error_event = {"error": {"type": "upstream_error", "message": "LLM provider error"}}
        yield f"data: {json.dumps(error_event)}\n\n"
        yield "data: [DONE]\n\n"
        return
    except BindingResolutionError:
        logger.warning("chat_completions_model_access_refused")
        error_event = {"error": {"type": "model_access_required", "message": _NO_MODEL_ACCESS}}
        yield f"data: {json.dumps(error_event)}\n\n"
        yield "data: [DONE]\n\n"
        return
    except ChatTurnRefused:
        # Refused before dispatch, after the 200 headers went out: the only
        # place left to say "retry" is the stream itself.
        _log_chat_failure(
            "chat_completions_turn_refused",
            request_id=request_id,
            run=run,
            method="warning",
            with_traceback=True,
        )
        error_event = {"error": {"type": "unavailable", "message": "Retry the request"}}
        yield f"data: {json.dumps(error_event)}\n\n"
        yield "data: [DONE]\n\n"
        return
    except Exception:
        _log_chat_failure(
            "chat_completions_error",
            request_id=request_id,
            run=run,
            method="exception",
        )
        error_event = {"error": {"type": "internal_error", "message": "Internal server error"}}
        yield f"data: {json.dumps(error_event)}\n\n"
        yield "data: [DONE]\n\n"
        return

    # Stream content in small chunks for responsive feel
    for chunk in _text_chunks(chunk_id, request.model, response_text):
        yield chunk

    # Send finish chunk
    finish_chunk = ChatCompletionChunk(
        id=chunk_id,
        model=request.model,
        choices=[StreamChoice(delta=DeltaMessage(), finish_reason=finish_reason)],
        run_id=run_id,
    )
    yield f"data: {finish_chunk.model_dump_json()}\n\n"
    yield "data: [DONE]\n\n"


@router.post("/chat/completions", response_model=None)
async def chat_completions(
    request: ChatCompletionRequest,
    auth: RequireAuth,
    http_request: Request,
) -> ChatCompletionResponse | StreamingResponse:
    # Admitted here rather than inside the generator, so the streaming branch
    # can name the Run in a response header — the one place a client can read
    # it without parsing SSE at all. RequestIDMiddleware has already assigned
    # the id before FastAPI enters this handler.
    request_id = getattr(http_request.state, "request_id", None)
    run = await _admit_turn(request, auth, request_id=request_id)

    if request.stream:
        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        if run is not None:
            headers[RUN_ID_HEADER] = run.run_id
        return StreamingResponse(
            _stream_conductor_response(request, auth, run, request_id=request_id),
            media_type="text/event-stream",
            headers=headers,
        )

    # Non-streaming: route the turn and return the whole answer. A Gate block
    # needs no branch of its own — it arrives as an ordinary answer carrying
    # `content_filter`, which is what a moderation-aware client already reads.
    try:
        response_text, finish_reason = await _route(request, auth, run, request_id=request_id)
    except TimeoutError:
        _log_chat_failure(
            "chat_completions_timeout",
            request_id=request_id,
            run=run,
            method="error",
        )
        raise HTTPException(status_code=504, detail="LLM call timed out") from None
    except LLMProviderError as exc:
        # Upstream detail goes to the log only — echoing it leaks provider
        # internals to clients (June audit 3.5; the streaming branch already
        # sanitizes the same way).
        _log_chat_failure(
            "chat_completions_llm_error",
            request_id=request_id,
            run=run,
            method="exception",
        )
        raise HTTPException(status_code=502, detail="LLM provider error") from exc
    except BindingResolutionError as exc:
        logger.warning("chat_completions_model_access_refused")
        raise HTTPException(status_code=403, detail=_NO_MODEL_ACCESS) from exc
    except ChatTurnRefused as exc:
        _log_chat_failure(
            "chat_completions_turn_refused",
            request_id=request_id,
            run=run,
            method="warning",
            with_traceback=True,
        )
        raise _unavailable(exc.retry_after_s) from exc
    except Exception as exc:
        _log_chat_failure(
            "chat_completions_error",
            request_id=request_id,
            run=run,
            method="exception",
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc

    return _answer(request, response_text, run, finish_reason=finish_reason)


def _answer(
    request: ChatCompletionRequest,
    text: str,
    run: Run | None,
    *,
    finish_reason: str = "stop",
) -> ChatCompletionResponse:
    """One assistant answer, with `run_id` alongside rather than instead."""
    response = ChatCompletionResponse(
        model=request.model,
        choices=[
            Choice(
                message=ChatMessage(role="assistant", content=text),
                finish_reason=finish_reason,
            )
        ],
    )
    if run is not None:
        response.run_id = run.run_id
    return response
