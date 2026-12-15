from __future__ import annotations

import json
import logging
import re
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from models.schemas import (
    ChatCompletionRequest,
    ChatMessage,
    ChatSession,
    ChatSessionSummary,
    CreateSessionBody,
)
from pydantic import BaseModel, ConfigDict
from services import (
    conversation_sessions,
    project_composition,
    workspace_authority,
    worksurface_views,
)
from services.brief_chat import BriefTurn, brief_turn
from services.chat_completion import _execute_workflow_with_approval, build_llm_port
from services.chat_completion import conversation_only as _conversation_only
from services.chat_gate import (
    REASON_BUDGET_EXCEEDED,
    REASON_SCANNER_ERROR,
    REASON_SCANNER_TIMEOUT,
    gate_untrusted,
    openai_refusal,
)
from services.chat_runs import AdmittedTurn, admit_turn, cancel_unstarted, execute_turn
from services.program_hyperagent import user_id_from_request
from services.request_principal import require_actor_id

from maistro.capabilities.model_chat import model_execution_context

router = APIRouter(tags=["chat"])

logger = logging.getLogger(__name__)

# The input half of #315 has landed: every conversational message crosses the
# Warden boundary (`_gate_messages` -> `services.chat_gate`) before the model is
# called. External completion stays conversational-only; the separate workflow
# route below is explicitly permission- and approval-gated before it enters the
# existing canonical DAG execution path.
_DASHBOARD_EDIT_SCOPE = "dashboard_edit"
_DASHBOARD_EDIT_DISABLED = "AI dashboard editing is temporarily disabled until the governed widget capability boundary is enabled."
_CONVERSATION_SYSTEM_PROMPT = (
    "You are a Fantasia orchestration assistant. This external chat surface is temporarily "
    "conversational-only while governed tool boundaries are being completed. Answer concisely "
    "and helpfully, but do not claim to have executed tools, changed external systems, or taken actions."
)

# Bounded per-actor turn receipt ring (#2809 AC2: refresh by request/turn ID
# before retry, distinguish confirmed cancellation from unknown completion, and
# deduplicate retries for already-completed turns).
_MAX_TURN_RECEIPTS = 256
_TURN_RECEIPTS: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
_AMBIGUOUS_SELECTION_RE = re.compile(
    r"\b(?:that one|this one|open that|bring that|show that|open it|bring it)\b",
    re.IGNORECASE,
)


def _record_turn_receipt(
    user_id: str,
    turn_id: str | None,
    *,
    status: Literal["pending", "completed", "cancelled", "failed"],
    run_id: str | None = None,
    session_id: str | None = None,
    workspace_id: str | None = None,
    project_id: str | None = None,
    view_id: str | None = None,
    request_id: str | None = None,
    content: str | None = None,
) -> None:
    if not turn_id:
        return
    key = (user_id, turn_id)
    _TURN_RECEIPTS[key] = {
        "turn_id": turn_id,
        "status": status,
        "run_id": run_id,
        "session_id": session_id,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "view_id": view_id,
        "request_id": request_id,
        "content": content,
        "updated_at": _now().isoformat(),
    }
    _TURN_RECEIPTS.move_to_end(key)
    while len(_TURN_RECEIPTS) > _MAX_TURN_RECEIPTS:
        _TURN_RECEIPTS.popitem(last=False)


def _lookup_turn_receipt(user_id: str, turn_id: str | None) -> dict[str, Any] | None:
    if not turn_id:
        return None
    receipt = _TURN_RECEIPTS.get((user_id, turn_id))
    return dict(receipt) if receipt is not None else None


def reset_turn_receipts_for_tests() -> None:
    _TURN_RECEIPTS.clear()


@router.get("/turns/{turn_id}")
async def get_chat_turn_status(turn_id: str, request: Request) -> dict[str, Any]:
    """Check one client turn/request ID's server status before retrying (#2809 AC2).

    Scoped strictly to the authenticated actor: unknown or foreign turn IDs
    return 404 (no existence oracle).
    """
    user_id = require_actor_id(request)
    receipt = _lookup_turn_receipt(user_id, turn_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="turn not found")
    return receipt


def _now() -> datetime:
    return datetime.now(UTC)


def _history_as_messages(session_id: str, history: list[dict[str, str]]) -> list[ChatMessage]:
    """Build API ChatMessage rows from SessionStore history.

    Stable ids are derived from history order (the store's seq) so a reload
    sees the same identities without a second transcript index.
    """
    out: list[ChatMessage] = []
    for seq, entry in enumerate(history):
        role = entry.get("role", "user")
        if role not in ("user", "assistant", "system", "tool"):
            continue
        out.append(
            ChatMessage(
                id=f"{session_id}:{seq}",
                role=role,  # type: ignore[arg-type]
                content=entry.get("content", ""),
            )
        )
    return out


def _to_chat_session(
    record: conversation_sessions.ConversationSessionRecord,
    history: list[dict[str, str]],
) -> ChatSession:
    return ChatSession(
        id=record.session_id,
        user_id=record.user_id,
        workspace_id=record.workspace_id,
        title=record.title,
        messages=_history_as_messages(record.session_id, history),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.get("/sessions", response_model=list[ChatSessionSummary])
async def list_sessions(
    request: Request,
    workspace_id: str = Query(...),
) -> list[ChatSessionSummary]:
    user_id = require_actor_id(request)
    records = await conversation_sessions.list_for(user_id, workspace_id)
    out: list[ChatSessionSummary] = []
    for record in records:
        _rec, history = await conversation_sessions.get(user_id, record.session_id)
        out.append(
            ChatSessionSummary(
                id=record.session_id,
                user_id=record.user_id,
                workspace_id=record.workspace_id,
                title=record.title,
                message_count=len(history),
                updated_at=record.updated_at,
            )
        )
    return out


@router.post("/sessions", response_model=ChatSession)
async def create_session(body: CreateSessionBody, request: Request) -> ChatSession:
    user_id = require_actor_id(request)
    record = await conversation_sessions.create(user_id, body.workspace_id, body.title)
    return _to_chat_session(record, [])


@router.get("/sessions/{session_id}", response_model=ChatSession)
async def get_session(session_id: str, request: Request) -> ChatSession:
    user_id = require_actor_id(request)
    record, history = await conversation_sessions.get(user_id, session_id)
    return _to_chat_session(record, history)


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(session_id: str, request: Request) -> None:
    user_id = require_actor_id(request)
    await conversation_sessions.delete(user_id, session_id)


class RunWorkflowBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    dag_id: str
    goal: str = ""


@router.post("/workflows/run")
async def run_workflow(body: RunWorkflowBody, request: Request) -> dict:
    """Run a chat-selected workflow only after the shared approval inbox settles it."""
    user_id = require_actor_id(request)
    args = {"dag_id": body.dag_id}
    if body.goal:
        args["goal"] = body.goal
    return await _execute_workflow_with_approval(args, user_id)


class AppendMessageBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["user", "assistant", "system", "tool"] = "user"
    content: str


@router.post("/sessions/{session_id}/messages", response_model=ChatMessage)
async def append_message(session_id: str, body: AppendMessageBody, request: Request) -> ChatMessage:
    user_id = require_actor_id(request)
    conversation_sessions.require_owned(user_id, session_id)
    msg_id = str(uuid4())
    # SessionStore only persists user/assistant turns; other roles are refused
    # at the store boundary. The API still accepts the role for shape parity.
    if body.role in ("user", "assistant"):
        await conversation_sessions.append_turn(
            session_id,
            [{"role": body.role, "content": body.content}],
            turn_id=msg_id,
        )
    return ChatMessage(
        id=msg_id,
        role=body.role,
        content=body.content,
        timestamp=_now(),
    )


def _dashboard_edit_requested(req: ChatCompletionRequest) -> bool:
    extra = req.model_extra or {}
    return extra.get("tools_scope") == _DASHBOARD_EDIT_SCOPE


def _disabled_dashboard_response() -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": _DASHBOARD_EDIT_DISABLED}}]}


def _clean_id(raw: Any, *, max_len: int = 128) -> str | None:
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if not val or len(val) > max_len or ":" in val:
        return None
    return val


def _worksurface_context_hint(req: ChatCompletionRequest) -> dict[str, Any]:
    """Extract browser-supplied worksurface context as an untrusted hint (#2809).

    Browser context is NEVER authority: `_verify_worksurface_context` checks
    every identity against canonical Workspace/Project/View ownership before
    stamping or recording it.
    """
    extra = req.model_extra or {}
    raw_ctx = extra.get("worksurface_context")
    ctx = raw_ctx if isinstance(raw_ctx, dict) else {}
    raw_refs = ctx.get("selection_refs")
    selection_refs: list[str] = []
    if isinstance(raw_refs, list):
        for item in raw_refs[:8]:
            if isinstance(item, str) and item.strip():
                selection_refs.append(item.strip()[:256])
    sel_ref = ctx.get("selection_ref")
    if isinstance(sel_ref, str) and sel_ref.strip() and sel_ref.strip()[:256] not in selection_refs:
        selection_refs.insert(0, sel_ref.strip()[:256])
    layout_rev = ctx.get("layout_revision")
    return {
        "workspace_id": _clean_id(extra.get("workspace_id") or ctx.get("workspace_id")),
        "project_id": _clean_id(extra.get("project_id") or ctx.get("project_id")),
        "view_id": _clean_id(extra.get("view_id") or ctx.get("view_id")),
        "layout_revision": layout_rev if isinstance(layout_rev, int) and layout_rev >= 0 else None,
        "selection_ref": sel_ref.strip()[:256]
        if isinstance(sel_ref, str) and sel_ref.strip()
        else None,
        "selection_label": (
            ctx["selection_label"].strip()[:256]
            if isinstance(ctx.get("selection_label"), str) and ctx["selection_label"].strip()
            else None
        ),
        "selection_refs": selection_refs,
        "request_id": _clean_id(extra.get("request_id") or ctx.get("request_id")),
        "turn_id": _clean_id(extra.get("turn_id")),
        "input_mode": "dictation" if ctx.get("input_mode") == "dictation" else "text",
    }


def _messages_for_warden(req: ChatCompletionRequest) -> list[dict[str, Any]]:
    """Include untrusted worksurface context labels in the Warden scan (#2809 AC2)."""
    messages = list(req.messages)
    hint = _worksurface_context_hint(req)
    untrusted_bits = [
        bit
        for bit in (
            hint["selection_label"],
            hint["selection_ref"],
            *hint["selection_refs"],
        )
        if isinstance(bit, str) and bit
    ]
    if untrusted_bits:
        messages.append(
            {
                "role": "user",
                "content": "worksurface context: " + " | ".join(untrusted_bits),
            }
        )
    return messages


async def _verify_project_and_view(
    user_id: str,
    ws: str,
    project_id: str | None,
    view_id: str | None,
) -> tuple[str | None, str | None]:
    if not project_id:
        return None, None
    try:
        await project_composition.authorize_composition(user_id, ws, project_id)
    except project_composition.ProjectCompositionDenied:
        return None, None
    if not view_id:
        return project_id, None
    try:
        worksurface_views.ensure_view_exists(ws, project_id, view_id, owner_id=user_id)
        return project_id, view_id
    except worksurface_views.ViewNotFoundError:
        return project_id, None


async def _verify_worksurface_context(
    req: ChatCompletionRequest, request: Request
) -> dict[str, Any]:
    """Resolve browser worksurface hints against canonical server authority (#2809).

    Unauthorized/foreign workspace, project, or view IDs are silently dropped
    (fail closed, no existence oracle).
    """
    user_id = user_id_from_request(request)
    hint = _worksurface_context_hint(req)
    ws = hint["workspace_id"]
    verified_ws: str | None = None
    verified_project: str | None = None
    verified_view: str | None = None

    if ws and await workspace_authority.visible_view(user_id, ws) is not None:
        verified_ws = ws
        verified_project, verified_view = await _verify_project_and_view(
            user_id, ws, hint["project_id"], hint["view_id"]
        )

    candidates = {
        "workspace_id": verified_ws,
        "project_id": verified_project,
        "view_id": verified_view,
        "layout_revision": hint["layout_revision"],
        "request_id": hint["request_id"],
        "turn_id": hint["turn_id"],
    }
    return {k: v for k, v in candidates.items() if v is not None}


def _ambiguous_selection_question(req: ChatCompletionRequest) -> str | None:
    """When >=2 items are selected and the prompt is ambiguous ('that one'), ask once (#2809)."""
    hint = _worksurface_context_hint(req)
    refs = hint["selection_refs"]
    if len(refs) < 2:
        return None
    last_user = next(
        (m.get("content") for m in reversed(req.messages) if m.get("role") == "user"),
        None,
    )
    if not isinstance(last_user, str) or not last_user.strip():
        return None
    if not _AMBIGUOUS_SELECTION_RE.search(last_user):
        return None
    lowered = last_user.lower()
    if any(ref.lower() in lowered for ref in refs):
        return None
    choices = ", ".join(f'"{ref}"' for ref in refs[:4])
    return (
        f"You have {len(refs)} items selected ({choices}). "
        "Which one would you like me to act on? No layout changes were made yet."
    )


async def _gate_messages(req: ChatCompletionRequest, request: Request, surface: str):
    """The Warden input boundary every external chat turn crosses (#315).

    One function for both routes so streaming and non-streaming cannot drift:
    the same scan, the same refusal shape, the same failure policy. A refused
    turn answers as an ordinary assistant message (`content_filter`, like the
    engine's #150 gate) and never reaches the model. Scanner failure and
    oversized input are wiring-level refusals, so they surface as HTTP errors
    rather than as conversational text a client might mistake for an answer.
    """
    decision = await gate_untrusted(
        _messages_for_warden(req), surface=surface, user_id=require_actor_id(request)
    )
    if decision.allowed:
        return None
    if decision.reason == REASON_BUDGET_EXCEEDED:
        raise HTTPException(status_code=413, detail="request exceeds the security scan budget")
    if decision.reason in (REASON_SCANNER_TIMEOUT, REASON_SCANNER_ERROR):
        raise HTTPException(status_code=503, detail="security scanner unavailable; request refused")
    return openai_refusal(decision)


async def _interview_turn(req: ChatCompletionRequest, request: Request):
    """The brief interview's answer to this turn, when it is the interview's to answer.

    A turn in a workspace that asks for work opens the interview
    (SPEC-091726-7c2a); while one is open, every turn there is an answer to
    it. The reply comes after the Warden boundary and instead of the model:
    the interview is deterministic and writes nothing but its own state.
    """
    extra = req.model_extra or {}
    workspace_id = extra.get("workspace_id")
    if not isinstance(workspace_id, str) or not workspace_id:
        return None
    last_user = next(
        (m.get("content") for m in reversed(req.messages) if m.get("role") == "user"), None
    )
    if not isinstance(last_user, str):
        return None
    return await brief_turn(user_id_from_request(request), workspace_id, last_user)


async def _persist_brief_exchange(
    req: ChatCompletionRequest, request: Request, turn: BriefTurn
) -> None:
    """Land the interview exchange in the session transcript.

    The interview answers before admission, so `execute_turn`'s transcript
    append never runs for these turns: they existed only in the client's
    in-memory `turns` state, and a closed Workspace Agent dock (which rehydrates
    from the SessionStore) lost them on reopen — including the commit
    confirmation. The same seam, Workspace scoping, and idempotence-key
    discipline as the admitted path (`chat_runs._owned_session`) keeps the
    dock's durable session the one transcript: a session named from another
    Workspace is refused here exactly as `execute_turn` would refuse it, so an
    interview answered in one Workspace can never land in another Workspace's
    transcript. Best-effort, like the admitted path: a transcript failure
    must not turn a decided interview answer into an error the user never sees.
    """
    extra = req.model_extra or {}
    session_id = extra.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return
    # Both call sites run behind `_interview_turn`, which returns None — so
    # neither route reaches this seam at all — for any turn whose last user
    # content is not a str. The extraction below therefore always lands on
    # that str; re-guarding here would be an unreachable branch (the
    # diff-coverage gate refuses exactly that), not defense.
    last_user = next(
        (m.get("content") for m in reversed(req.messages) if m.get("role") == "user"), None
    )
    batch = [
        {"role": "user", "content": str(last_user)},
        {"role": "assistant", "content": turn.text},
    ]
    key = extra.get("turn_id")
    turn_id = key if isinstance(key, str) and key else str(uuid4())
    # Same Workspace scoping as the admitted path's `_owned_session`: the
    # session must belong to the Workspace the turn names, or it is refused
    # (same 404 as list/get). Ownership alone is not enough — without this,
    # an interview answered in wsA could append into a wsB session's
    # transcript, a cross-Workspace write no admitted turn can perform.
    raw_workspace = extra.get("workspace_id")
    workspace_id = raw_workspace if isinstance(raw_workspace, str) and raw_workspace else None
    try:
        conversation_sessions.require_owned(
            user_id_from_request(request), session_id, workspace_id=workspace_id
        )
        await conversation_sessions.append_turn(session_id, batch, turn_id=turn_id)
    except Exception:
        logger.warning(
            "brief transcript append failed for session %s turn %s",
            session_id,
            turn_id,
            exc_info=True,
        )


def _conversation_messages(req: ChatCompletionRequest) -> list[dict]:
    messages = list(req.messages)
    if not any(message.get("role") == "system" for message in messages):
        messages.insert(0, {"role": "system", "content": _CONVERSATION_SYSTEM_PROMPT})
    return messages


async def _admit(req: ChatCompletionRequest, request: Request, messages: list[dict]):
    extra = req.model_extra or {}
    hint = _worksurface_context_hint(req)
    turn = await admit_turn(
        request,
        messages,
        workspace_id=extra.get("workspace_id") or hint["workspace_id"],
        session_id=extra.get("session_id"),
        turn_id=extra.get("turn_id"),
    )
    # Record the session's current Project (and optional worksurface view) scope
    # (#2556, #2809) once the turn is admitted. Fail closed: a Project or view
    # the caller cannot compose leaves the prior scope untouched.
    raw_project = extra.get("project_id") or hint["project_id"]
    raw_workspace = extra.get("workspace_id") or hint["workspace_id"]
    raw_view = extra.get("view_id") or hint["view_id"]
    if (
        turn.session_id
        and isinstance(raw_project, str)
        and raw_project.strip()
        and isinstance(raw_workspace, str)
        and raw_workspace.strip()
        and conversation_sessions.get_session_workspace(turn.session_id) == raw_workspace.strip()
    ):
        await conversation_sessions.set_project_scope(
            user_id_from_request(request),
            turn.session_id,
            raw_workspace.strip(),
            raw_project.strip(),
            view_id=raw_view.strip() if isinstance(raw_view, str) and raw_view.strip() else None,
        )
    return turn


def _turn_project_id(req: ChatCompletionRequest) -> str | None:
    """The Project this streaming turn was admitted under (#2556).

    Stamped into every frame of the stream, so a client that switches Projects
    mid-stream can identify — and drop — late frames that belong to the
    Project just left. The binding is fixed before the stream starts: a
    switch cannot reattribute the in-flight turn.
    """
    extra = req.model_extra or {}
    raw = extra.get("project_id")
    if isinstance(raw, str) and raw.strip() and ":" not in raw:
        return raw.strip()
    return None


def _done_event_data(
    content: str,
    run_id: str,
    project_id: str | None,
    *,
    context: dict[str, Any] | None = None,
    deduplicated: bool = False,
) -> dict[str, Any]:
    """One final frame's payload, carrying the turn's Project and worksurface binding."""
    data: dict[str, Any] = {"type": "done", "content": content, "run_id": run_id}
    if project_id:
        data["project_id"] = project_id
    if context:
        data["context"] = context
    if deduplicated:
        data["deduplicated"] = True
    return data


def _model_call(
    turn: AdmittedTurn,
    req: ChatCompletionRequest,
    messages: list[dict],
    *,
    disambiguation_reply: str | None = None,
):
    run = turn.run

    async def call() -> dict:
        if disambiguation_reply is not None:
            return {
                "choices": [{"message": {"role": "assistant", "content": disambiguation_reply}}]
            }
        llm = build_llm_port()
        # The governed Invocation must carry the execution identities its
        # admission already validated (#1084 acceptance: the request joins the
        # authenticated actor, Run, NodeRun, Attempt and Invocation). They are
        # read from the persisted Run — never from request text, which
        # `conversation_only` drops at the trust boundary — and bound through
        # the one seam the compatibility client reads. The Binding scope stays
        # the deployment's configured model Binding: re-scoping it to the
        # caller's Workspace is a credential-provisioning decision (#1824),
        # not something a route may improvise.
        with model_execution_context(actor_id=run.actor_principal_id or ""):
            return await llm.complete(
                _conversation_only(req.model_copy(update={"messages": messages}))
            )

    return call


def _deduplicated_receipt(
    req: ChatCompletionRequest,
    request: Request,
) -> dict[str, Any] | None:
    """Return an already-completed receipt if this exact client turn_id is retried (#2809 AC2)."""
    extra = req.model_extra or {}
    turn_id = _clean_id(extra.get("turn_id"))
    if not turn_id:
        return None
    user_id = user_id_from_request(request)
    receipt = _lookup_turn_receipt(user_id, turn_id)
    if receipt is None or receipt.get("status") != "completed":
        return None
    req_ws = _clean_id(extra.get("workspace_id"))
    req_session = _clean_id(extra.get("session_id"))
    if req_ws and receipt.get("workspace_id") and receipt["workspace_id"] != req_ws:
        return None
    if req_session and receipt.get("session_id") and receipt["session_id"] != req_session:
        return None
    return receipt


@router.post("/complete")
async def complete(req: ChatCompletionRequest, request: Request) -> dict:
    """Non-streaming conversational completion; model-driven tools are M0-disabled."""
    if _dashboard_edit_requested(req):
        # Do not send the dashboard builder prompt to a model at all. The SPA
        # interprets textual ```widget_update``` blocks, so tool disabling alone
        # would not contain model-authored widget mutations (#483).
        return _disabled_dashboard_response()
    refusal = await _gate_messages(req, request, "chat_complete")
    if refusal is not None:
        return refusal
    prior = _deduplicated_receipt(req, request)
    if prior is not None:
        return {
            "choices": [{"message": {"role": "assistant", "content": prior.get("content") or ""}}],
            "run_id": prior.get("run_id"),
            "deduplicated": True,
        }
    turn = await _interview_turn(req, request)
    if turn is not None:
        await _persist_brief_exchange(req, request, turn)
        return {
            "choices": [{"message": {"role": "assistant", "content": turn.text}}],
            "brief": turn.payload(),
        }
    messages = _conversation_messages(req)
    verified_ctx = await _verify_worksurface_context(req, request)
    disambig = _ambiguous_selection_question(req)
    turn = await _admit(req, request, messages)
    user_id = user_id_from_request(request)
    _record_turn_receipt(
        user_id,
        turn.client_turn_id,
        status="pending",
        run_id=turn.run.run_id,
        session_id=turn.session_id,
        workspace_id=verified_ctx.get("workspace_id"),
        project_id=verified_ctx.get("project_id"),
        view_id=verified_ctx.get("view_id"),
        request_id=verified_ctx.get("request_id"),
    )
    try:
        result = await execute_turn(
            turn,
            messages,
            _model_call(turn, req, messages, disambiguation_reply=disambig),
        )
    except Exception:
        _record_turn_receipt(
            user_id,
            turn.client_turn_id,
            status="failed",
            run_id=turn.run.run_id,
            session_id=turn.session_id,
            workspace_id=verified_ctx.get("workspace_id"),
            project_id=verified_ctx.get("project_id"),
            view_id=verified_ctx.get("view_id"),
            request_id=verified_ctx.get("request_id"),
        )
        raise
    choice = (result.get("choices") or [{}])[0]
    content = (choice.get("message") or {}).get("content") or ""
    _record_turn_receipt(
        user_id,
        turn.client_turn_id,
        status="completed",
        run_id=turn.run.run_id,
        session_id=turn.session_id,
        workspace_id=verified_ctx.get("workspace_id"),
        project_id=verified_ctx.get("project_id"),
        view_id=verified_ctx.get("view_id"),
        request_id=verified_ctx.get("request_id"),
        content=content,
    )
    if verified_ctx:
        result["context"] = verified_ctx
    return result


@router.post("/stream")
async def stream_complete(req: ChatCompletionRequest, request: Request):
    """SSE-compatible conversational completion with tool execution disabled.

    M0 containment deliberately prefers one final `done` event over preserving
    token streaming through the tool-capable agent loop. The Warden input
    boundary (#315) is crossed before the stream starts, through the same
    `_gate_messages` the non-streaming route uses — enforcement that lived in
    the generator would be enforcement only once streaming had begun.
    """
    if _dashboard_edit_requested(req):
        return StreamingResponse(
            _single_done_event(_DASHBOARD_EDIT_DISABLED),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    refusal = await _gate_messages(req, request, "chat_stream")
    if refusal is not None:
        content = refusal["choices"][0]["message"]["content"]
        return StreamingResponse(
            _single_done_event(content),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    prior = _deduplicated_receipt(req, request)
    if prior is not None:
        replay_ctx = {
            k: prior[k]
            for k in ("workspace_id", "project_id", "view_id", "request_id", "turn_id")
            if prior.get(k)
        }
        replay_payload = _done_event_data(
            prior.get("content") or "",
            str(prior.get("run_id") or ""),
            prior.get("project_id"),
            context=replay_ctx or None,
            deduplicated=True,
        )

        async def _replay_gen():
            yield f"data: {json.dumps(replay_payload)}\n\n"

        return StreamingResponse(
            _replay_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    turn = await _interview_turn(req, request)
    if turn is not None:
        await _persist_brief_exchange(req, request, turn)
        return StreamingResponse(
            _brief_events(turn),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Admitted before the response exists, so a turn that cannot be admitted
    # is a 503 rather than a 200 stream that then fails (#1037, #1108).
    messages = _conversation_messages(req)
    verified_ctx = await _verify_worksurface_context(req, request)
    disambig = _ambiguous_selection_question(req)
    turn = await _admit(req, request, messages)
    run_id = turn.run.run_id
    user_id = user_id_from_request(request)
    # Preserve `#2556` top-level `project_id` frame stamp when client passed a
    # valid project_id, while keeping `context` strictly server-verified (#2809).
    project_binding = verified_ctx.get("project_id") or _turn_project_id(req)
    frame_ctx = {**verified_ctx, "run_id": run_id} if verified_ctx else None

    _record_turn_receipt(
        user_id,
        turn.client_turn_id,
        status="pending",
        run_id=run_id,
        session_id=turn.session_id,
        workspace_id=verified_ctx.get("workspace_id"),
        project_id=verified_ctx.get("project_id"),
        view_id=verified_ctx.get("view_id"),
        request_id=verified_ctx.get("request_id"),
    )

    started = False

    async def event_gen():
        nonlocal started
        started = True
        try:
            result = await execute_turn(
                turn,
                messages,
                _model_call(turn, req, messages, disambiguation_reply=disambig),
            )
            choice = (result.get("choices") or [{}])[0]
            content = (choice.get("message") or {}).get("content") or ""
            _record_turn_receipt(
                user_id,
                turn.client_turn_id,
                status="completed",
                run_id=run_id,
                session_id=turn.session_id,
                workspace_id=verified_ctx.get("workspace_id"),
                project_id=verified_ctx.get("project_id"),
                view_id=verified_ctx.get("view_id"),
                request_id=verified_ctx.get("request_id"),
                content=content,
            )
            yield (
                f"data: {json.dumps(_done_event_data(content, run_id, project_binding, context=frame_ctx))}\n\n"
            )
        except Exception as exc:
            _record_turn_receipt(
                user_id,
                turn.client_turn_id,
                status="failed",
                run_id=run_id,
                session_id=turn.session_id,
                workspace_id=verified_ctx.get("workspace_id"),
                project_id=verified_ctx.get("project_id"),
                view_id=verified_ctx.get("view_id"),
                request_id=verified_ctx.get("request_id"),
            )
            content = f"Error: {type(exc).__name__}"
            yield (
                f"data: {json.dumps(_done_event_data(content, run_id, project_binding, context=frame_ctx))}\n\n"
            )

    async def on_finished() -> None:
        if not started:
            await cancel_unstarted(turn)
            _record_turn_receipt(
                user_id,
                turn.client_turn_id,
                status="cancelled",
                run_id=run_id,
                session_id=turn.session_id,
                workspace_id=verified_ctx.get("workspace_id"),
                project_id=verified_ctx.get("project_id"),
                view_id=verified_ctx.get("view_id"),
                request_id=verified_ctx.get("request_id"),
            )

    return _RunStreamingResponse(
        event_gen(),
        on_finished=on_finished,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class _RunStreamingResponse(StreamingResponse):
    """A stream that settles its admitted Run even if its body never runs."""

    def __init__(self, content, *, on_finished, **kwargs) -> None:
        super().__init__(content, **kwargs)
        self._on_finished = on_finished

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._on_finished()


def _brief_events(turn):
    """The interview's SSE frames: the brief so far, then the reply as `done`."""

    async def gen():
        yield f"data: {json.dumps(turn.payload())}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'content': turn.text})}\n\n"

    return gen()


def _single_done_event(content: str):
    """One `done` SSE frame — the shape every contained stream answer takes."""

    async def gen():
        yield f"data: {json.dumps({'type': 'done', 'content': content})}\n\n"

    return gen()
