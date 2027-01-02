"""Workspace program interview, brief, and pulse on maistro-server (H-21).

A member answers the workspace interview, records guidance, and keeps one
brief interview. The interview uses the domain-neutral script. Pulse records
the time and returns the open questions. It does not start work and it does
not propose an external tracker item. The Hive typo alias is not a second
store.

Records persist under ``MAISTRO_DATA_DIR``. A write is acknowledged only
after the store reads the same record back. A storage failure is 503. An
outsider gets the same 404 a missing Workspace gets. Each member sees only
their own interview.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from maistro.agents.brief_interview import (
    VIDEO_BRIEF_ALIASES,
    VIDEO_BRIEF_SCRIPT,
    BriefField,
    BriefIncompleteError,
    BriefInterview,
    apply_brief_answer,
    brief_summary,
    commit_brief,
    next_brief_question,
    start_brief_interview,
)
from maistro.agents.program_context import (
    ProgramContext,
    apply_guidance,
    apply_interview_answer,
    current_interview_question,
    interview_steps_for,
)
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

logger = logging.getLogger("maistro_server.program_context")

router = APIRouter(prefix="/{workspace_id}/program", tags=["program"])

__all__ = [
    "answer_workspace_brief",
    "answer_workspace_interview",
    "configure_program_context",
    "draft_workspace_brief",
    "drop_workspace_brief",
    "get_workspace_brief",
    "get_workspace_program_context",
    "pulse_workspace_program",
    "record_workspace_guidance",
    "router",
    "start_workspace_brief",
]

_USE_CASE = "_generic"
_STATE_PATH: Path | None = None
_LOAD_ERROR: str | None = None
_LOCK = threading.Lock()

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class InterviewAnswerBody(BaseModel):
    """One interview answer. Extra fields are refused."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=4000)


class GuidanceBody(BaseModel):
    """Guidance the member wants the workspace record to keep."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8000)


class PulseBody(BaseModel):
    """A pulse request. The door records the pulse and starts no work."""

    model_config = ConfigDict(extra="forbid")

    max_actions: int = Field(default=3, ge=1, le=8)


class BriefStartBody(BaseModel):
    """Open a brief from the turn that asked for the work."""

    model_config = ConfigDict(extra="forbid")

    opening: str = Field(min_length=1, max_length=4000)
    script: str = Field(default=VIDEO_BRIEF_SCRIPT.id, max_length=64)


class BriefAnswerBody(BaseModel):
    """One free-text brief turn."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=4000)


def configure_program_context(path: Path | None) -> None:
    """Bind the durable program file. ``None`` leaves the door unconfigured."""
    global _STATE_PATH, _LOAD_ERROR
    _STATE_PATH = path
    _LOAD_ERROR = None
    if path is None:
        return
    try:
        _read_store(path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        _LOAD_ERROR = "program context store is unreadable"
        logger.warning("program context store could not be read: %s", exc)


def _require_store() -> Path:
    """Return the configured store path, or 503 when the door cannot read it."""
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Program context store is not configured",
        )
    if _LOAD_ERROR is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_LOAD_ERROR,
        )
    return _STATE_PATH


def _windows_lock_module() -> Any:
    """Load the Windows file-lock module only on that platform."""
    return importlib.import_module("msvcrt")


def _lock_exclusive(handle: Any) -> None:
    """Take an exclusive lock on POSIX and on Windows."""
    if os.name == "nt":
        locker = _windows_lock_module()
        handle.seek(0)
        if handle.read(1) == "":
            handle.write("0")
            handle.flush()
        handle.seek(0)
        locker.locking(handle.fileno(), locker.LK_LOCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_exclusive(handle: Any) -> None:
    """Release the exclusive lock taken by ``_lock_exclusive``."""
    if os.name == "nt":
        locker = _windows_lock_module()
        handle.seek(0)
        locker.locking(handle.fileno(), locker.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _empty_store() -> dict[str, dict[str, dict[str, Any]]]:
    """Return an empty program store with no interviews and no briefs."""
    return {"contexts": {}, "briefs": {}}


def _read_bucket(payload: dict[str, Any], name: str) -> dict[str, dict[str, Any]]:
    """Return one named object bucket, refusing a non-object value."""
    raw = payload.get(name)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"program context store {name} is not an object")
    bucket: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, dict):
            bucket[key] = value
    return bucket


def _read_store(path: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """Read the durable program store, or an empty store when the file is absent."""
    if not path.is_file():
        return _empty_store()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("program context store is not an object")
    return {
        "contexts": _read_bucket(payload, "contexts"),
        "briefs": _read_bucket(payload, "briefs"),
    }


def _write_store(path: Path, store: dict[str, dict[str, dict[str, Any]]]) -> None:
    """Write the store and refuse the write unless the same records read back."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    if _read_store(path) != store:
        raise OSError("program context store did not read back the written records")


def _store_unavailable(exc: Exception) -> HTTPException:
    """Log a store failure and return the 503 the door reports."""
    logger.exception("program context store is unavailable")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Program context store is unreadable",
    )


@contextmanager
def _locked_store() -> Iterator[tuple[Path, dict[str, dict[str, dict[str, Any]]]]]:
    """Hold the store lock while a request reads or writes the records."""
    path = _require_store()
    lock_path = path.with_suffix(path.suffix + ".lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, lock_path.open("a+", encoding="utf-8") as handle:
            _lock_exclusive(handle)
            try:
                try:
                    records = _read_store(path)
                except (OSError, json.JSONDecodeError, ValueError) as exc:
                    raise _store_unavailable(exc) from exc
                yield path, records
            finally:
                _unlock_exclusive(handle)
    except HTTPException:
        raise
    except OSError as exc:
        raise _store_unavailable(exc) from exc


def _record_key(workspace_id: str, owner: str) -> str:
    """Name one member's record inside one Workspace."""
    return f"{workspace_id}\n{owner}"


def _save(
    path: Path,
    store: dict[str, dict[str, dict[str, Any]]],
) -> None:
    """Persist the store, and report 503 when the write cannot be confirmed."""
    try:
        _write_store(path, store)
    except OSError as exc:
        logger.exception("program context store write failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Program context store could not confirm the write",
        ) from exc


def _validated(model: type[BaseModel], raw: dict[str, Any]) -> Any:
    """Parse one stored record, and treat a bad record as an unreadable store."""
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        raise _store_unavailable(exc) from exc


def _load_context(
    store: dict[str, dict[str, dict[str, Any]]], workspace_id: str, owner: str
) -> ProgramContext:
    """Load this member's program context, or an empty interview when none exists."""
    raw = store["contexts"].get(_record_key(workspace_id, owner))
    if raw is None:
        return ProgramContext.empty(owner, project_id=workspace_id)
    loaded = _validated(ProgramContext, raw)
    if not isinstance(loaded, ProgramContext):
        raise _store_unavailable(TypeError("program context record is not a ProgramContext"))
    return loaded


def _interview_view(ctx: ProgramContext) -> dict[str, Any]:
    """Describe the open interview step, or that the interview is complete."""
    steps = interview_steps_for(_USE_CASE)
    question = current_interview_question(ctx, use_case=_USE_CASE)
    if ctx.interview_complete or question is None:
        return {
            "complete": True,
            "step": len(steps) if ctx.interview_complete else 0,
            "total_steps": len(steps),
            "question": None,
        }
    return {
        "complete": False,
        "step": ctx.interview_step + 1,
        "total_steps": len(steps),
        "question": question["question"],
    }


def _context_view(ctx: ProgramContext) -> dict[str, Any]:
    """Return the stored context together with the interview view."""
    return {"context": ctx.model_dump(mode="json"), "interview": _interview_view(ctx)}


def _question_view(field: BriefField | None) -> dict[str, Any] | None:
    """Describe the next brief question, or none when the brief has no open field."""
    if field is None:
        return None
    return {
        "key": field.key,
        "label": field.label,
        "question": field.question,
        "options": [{"key": option.key, "value": option.value} for option in field.options],
        "can_assume": field.default is not None,
    }


def _brief_view(state: BriefInterview | None) -> dict[str, Any]:
    """Return the open brief, its summary, and the next question."""
    if state is None:
        return {"interview": None, "summary": None, "question": None}
    return {
        "interview": state.model_dump(mode="json"),
        "summary": brief_summary(VIDEO_BRIEF_SCRIPT, state),
        "question": _question_view(next_brief_question(VIDEO_BRIEF_SCRIPT, state)),
    }


def _load_brief(
    store: dict[str, dict[str, dict[str, Any]]], workspace_id: str, owner: str
) -> BriefInterview | None:
    """Load this member's open brief, or none when it is missing or dropped."""
    raw = store["briefs"].get(_record_key(workspace_id, owner))
    if raw is None:
        return None
    state = _validated(BriefInterview, raw)
    if not isinstance(state, BriefInterview):
        raise _store_unavailable(TypeError("brief record is not a BriefInterview"))
    if state.dropped:
        return None
    return state


async def _member(store: WorkspaceStore, workspace_id: str, auth: Any) -> str:
    """Return the caller after confirming Workspace membership."""
    owner = user_id(auth)
    await require_workspace_membership(store, workspace_id, owner)
    return owner


@router.get("/context")
async def get_workspace_program_context(
    workspace_id: str, auth: RequireAuth, store: Workspaces
) -> dict[str, Any]:
    """Read this member's program interview for the Workspace."""
    owner = await _member(store, workspace_id, auth)

    def _load() -> dict[str, Any]:
        """Read the member's program context under the store lock."""
        with _locked_store() as (_path, records):
            return _context_view(_load_context(records, workspace_id, owner))

    return await run_in_threadpool(_load)


@router.post("/interview/answer")
async def answer_workspace_interview(
    workspace_id: str,
    body: InterviewAnswerBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Record one interview answer. Completing the interview starts no work."""
    owner = await _member(store, workspace_id, auth)

    def _answer() -> dict[str, Any]:
        """Apply the interview answer and persist the updated context."""
        with _locked_store() as (path, records):
            current = _load_context(records, workspace_id, owner)
            updated = apply_interview_answer(current, body.answer, use_case=_USE_CASE)
            records["contexts"][_record_key(workspace_id, owner)] = updated.model_dump(mode="json")
            _save(path, records)
            return _context_view(updated)

    return await run_in_threadpool(_answer)


@router.post("/guidance")
async def record_workspace_guidance(
    workspace_id: str,
    body: GuidanceBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Keep one piece of guidance on this member's program record."""
    owner = await _member(store, workspace_id, auth)

    def _record() -> dict[str, Any]:
        """Persist the guidance on this member's program record."""
        with _locked_store() as (path, records):
            current = _load_context(records, workspace_id, owner)
            updated = apply_guidance(current, body.text)
            records["contexts"][_record_key(workspace_id, owner)] = updated.model_dump(mode="json")
            _save(path, records)
            view = _context_view(updated)
            view["queued_tasks"] = []
            return view

    return await run_in_threadpool(_record)


@router.post("/pulse")
async def pulse_workspace_program(
    workspace_id: str,
    body: PulseBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Record a pulse and return the open questions. No work is started."""
    owner = await _member(store, workspace_id, auth)
    _ = body.max_actions

    def _pulse() -> dict[str, Any]:
        """Record the pulse when the interview is complete, and start no work."""
        with _locked_store() as (path, records):
            current = _load_context(records, workspace_id, owner)
            if not current.interview_complete:
                return {
                    "queued": [],
                    "skipped": "interview_incomplete",
                    "interview": _interview_view(current),
                    "context": current.model_dump(mode="json"),
                }
            now = datetime.now(UTC).isoformat()
            updated = current.model_copy(update={"last_pulse_at": now, "updated_at": now})
            records["contexts"][_record_key(workspace_id, owner)] = updated.model_dump(mode="json")
            _save(path, records)
            return {
                "queued": [],
                "open_questions": list(updated.open_questions),
                "context": updated.model_dump(mode="json"),
                "note": "Pulse recorded. This door does not start work.",
            }

    return await run_in_threadpool(_pulse)


@router.get("/brief")
async def get_workspace_brief(
    workspace_id: str, auth: RequireAuth, store: Workspaces
) -> dict[str, Any]:
    """Read this member's open brief, or an empty brief."""
    owner = await _member(store, workspace_id, auth)

    def _load() -> dict[str, Any]:
        """Read the member's open brief under the store lock."""
        with _locked_store() as (_path, records):
            return _brief_view(_load_brief(records, workspace_id, owner))

    return await run_in_threadpool(_load)


@router.post("/brief/start", status_code=status.HTTP_201_CREATED)
async def start_workspace_brief(
    workspace_id: str,
    body: BriefStartBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Open a brief interview. This does not write a Goal."""
    owner = await _member(store, workspace_id, auth)
    if body.script != VIDEO_BRIEF_SCRIPT.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Brief script not found",
        )

    def _start() -> dict[str, Any]:
        """Open the brief interview and persist it for this member."""
        with _locked_store() as (path, records):
            state = start_brief_interview(VIDEO_BRIEF_SCRIPT, body.opening)
            records["briefs"][_record_key(workspace_id, owner)] = state.model_dump(mode="json")
            _save(path, records)
            return _brief_view(state)

    return await run_in_threadpool(_start)


@router.post("/brief/answer")
async def answer_workspace_brief(
    workspace_id: str,
    body: BriefAnswerBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Apply one brief turn. Nothing is committed by the answer."""
    owner = await _member(store, workspace_id, auth)

    def _answer() -> dict[str, Any]:
        """Apply one brief turn and persist the updated brief."""
        with _locked_store() as (path, records):
            state = _load_brief(records, workspace_id, owner)
            if state is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No brief interview is open",
                )
            reply = apply_brief_answer(
                VIDEO_BRIEF_SCRIPT,
                state,
                body.answer,
                aliases=VIDEO_BRIEF_ALIASES,
            )
            records["briefs"][_record_key(workspace_id, owner)] = reply.state.model_dump(
                mode="json"
            )
            _save(path, records)
            return {"event": reply.event, "field": reply.field, **_brief_view(reply.state)}

    return await run_in_threadpool(_answer)


@router.post("/brief/draft")
async def draft_workspace_brief(
    workspace_id: str, auth: RequireAuth, store: Workspaces
) -> dict[str, Any]:
    """Return the brief draft. An incomplete brief is refused. Nothing is written."""
    owner = await _member(store, workspace_id, auth)

    def _draft() -> dict[str, Any]:
        """Return the brief draft without writing a Goal."""
        with _locked_store() as (_path, records):
            state = _load_brief(records, workspace_id, owner)
            if state is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No brief interview is open",
                )
            try:
                draft = commit_brief(VIDEO_BRIEF_SCRIPT, state)
            except BriefIncompleteError as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"missing": list(exc.missing), "reason": str(exc)},
                ) from exc
            return {"draft": draft, "written": [], **_brief_view(state)}

    return await run_in_threadpool(_draft)


@router.delete("/brief")
async def drop_workspace_brief(
    workspace_id: str, auth: RequireAuth, store: Workspaces
) -> dict[str, Any]:
    """Forget this member's open brief. Nothing committed is undone."""
    owner = await _member(store, workspace_id, auth)

    def _drop() -> dict[str, Any]:
        """Remove this member's open brief when one exists."""
        with _locked_store() as (path, records):
            key = _record_key(workspace_id, owner)
            existed = key in records["briefs"]
            records["briefs"].pop(key, None)
            if existed:
                _save(path, records)
            return {"dropped": existed}

    return await run_in_threadpool(_drop)
