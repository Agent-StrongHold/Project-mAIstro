"""Workspace work-item drafts on maistro-server (H-23).

A member suggests a draft, answers clarifying questions, edits the fields,
and either discards it or confirms it. Confirmation writes one canonical
Workspace backlog item. It does not post to Jira and it does not require a
PM persona. Suggesting a draft does not call a model.

Drafts persist under ``MAISTRO_DATA_DIR``. A write is acknowledged only after
the store reads the same record back. A storage failure is 503. An outsider,
or a draft owned by someone else, gets the same 404 a missing draft gets.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from maistro.agents.pm_capabilities import WorkItemType
from maistro.agents.program_context import ProgramContext
from maistro.agents.work_items import (
    WorkItemDraft,
    apply_clarifying_answers,
    suggest_work_item,
    update_draft_fields,
)
from maistro.workspaces import WorkspaceStore
from maistro.workspaces.backlog import BacklogItem, BacklogItemAlreadyExists, BacklogItemStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

logger = logging.getLogger("maistro_server.work_item_drafts")

router = APIRouter(prefix="/{workspace_id}/work-items", tags=["work-items"])

__all__ = [
    "clarify_workspace_work_item",
    "configure_work_item_drafts",
    "confirm_workspace_work_item",
    "discard_workspace_work_item",
    "get_workspace_work_item_draft",
    "list_workspace_work_item_drafts",
    "patch_workspace_work_item",
    "router",
    "suggest_workspace_work_item",
]

_STATE_PATH: Path | None = None
_LOAD_ERROR: str | None = None
_LOCK = threading.Lock()

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class SuggestBody(BaseModel):
    """Start one draft. Extra fields are refused."""

    model_config = ConfigDict(extra="forbid")

    work_type: WorkItemType
    reason: str = ""
    hint: str = ""
    parent_key: str = ""


class ClarifyBody(BaseModel):
    """Answers keyed by clarifying-question id."""

    model_config = ConfigDict(extra="forbid")

    answers: dict[str, str] = Field(default_factory=dict)


class PatchFieldsBody(BaseModel):
    """Editable draft fields. Omitted fields stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    summary: str | None = None
    description: str | None = None
    project_key: str | None = None
    parent_key: str | None = None
    priority: str | None = None
    labels: list[str] | None = None
    assignee: str | None = None
    due_date: str | None = None


def configure_work_item_drafts(path: Path | None) -> None:
    """Bind the durable draft file. ``None`` leaves the door unconfigured."""
    global _STATE_PATH, _LOAD_ERROR
    _STATE_PATH = path
    _LOAD_ERROR = None
    if path is None:
        return
    try:
        _read_records(path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        _LOAD_ERROR = "work-item draft store is unreadable"
        logger.warning("work-item draft store could not be read: %s", exc)


def _require_store() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Work-item draft store is not configured",
        )
    if _LOAD_ERROR is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_LOAD_ERROR,
        )
    return _STATE_PATH


def _windows_lock_module() -> Any:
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
    if os.name == "nt":
        locker = _windows_lock_module()
        handle.seek(0)
        locker.locking(handle.fileno(), locker.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_records(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    drafts = payload.get("drafts") if isinstance(payload, dict) else None
    if not isinstance(drafts, dict):
        raise ValueError("work-item draft store is not an object of drafts")
    records: dict[str, dict[str, Any]] = {}
    for draft_id, raw in drafts.items():
        if isinstance(draft_id, str) and isinstance(raw, dict):
            records[draft_id] = raw
    return records


def _write_records(path: Path, records: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"drafts": records}, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    if _read_records(path) != records:
        raise OSError("work-item draft store did not read back the written records")


def _store_unavailable(exc: Exception) -> HTTPException:
    logger.exception("work-item draft store is unavailable")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Work-item draft store is unreadable",
    )


@contextmanager
def _locked_store() -> Iterator[tuple[Path, dict[str, dict[str, Any]]]]:
    path = _require_store()
    lock_path = path.with_suffix(path.suffix + ".lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, lock_path.open("a+", encoding="utf-8") as handle:
            _lock_exclusive(handle)
            try:
                try:
                    records = _read_records(path)
                except (OSError, json.JSONDecodeError, ValueError) as exc:
                    raise _store_unavailable(exc) from exc
                yield path, records
            finally:
                _unlock_exclusive(handle)
    except HTTPException:
        raise
    except OSError as exc:
        raise _store_unavailable(exc) from exc


def _missing() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work-item draft not found")


def _owned_record(
    records: dict[str, dict[str, Any]],
    *,
    draft_id: str,
    workspace_id: str,
    owner: str,
) -> dict[str, Any]:
    raw = records.get(draft_id)
    if raw is None:
        raise _missing()
    if raw.get("workspace_id") != workspace_id or raw.get("user_id") != owner:
        raise _missing()
    if raw.get("status") == "cancelled":
        raise _missing()
    return raw


def _draft_from(raw: dict[str, Any]) -> WorkItemDraft:
    try:
        draft = raw["draft"]
        if not isinstance(draft, dict):
            raise ValueError("work-item draft record is not an object")
        return WorkItemDraft.model_validate(draft)
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise _store_unavailable(exc) from exc


def _public(raw: dict[str, Any]) -> dict[str, Any]:
    body = _draft_from(raw).as_dict()
    if raw.get("status") == "confirming":
        body["status"] = "confirming"
    body["workspace_id"] = raw["workspace_id"]
    body["backlog_item_id"] = raw.get("backlog_item_id")
    return body


_TRACKER_QUESTIONS = frozenset({"project_key", "parent_key"})


def _canonical_draft(draft: WorkItemDraft) -> WorkItemDraft:
    """Drop tracker questions and recompute readiness for the Workspace backlog."""
    questions = []
    for question in draft.clarifying_questions:
        if question.id in _TRACKER_QUESTIONS:
            continue
        if question.id == "summary":
            question = question.model_copy(update={"question": "What should the title be?"})
        questions.append(question)
    required_open = any(question.required and not question.answer.strip() for question in questions)
    ready = bool(
        draft.fields.summary.strip() and draft.fields.description.strip() and not required_open
    )
    status_value = draft.status
    if status_value not in {"posted", "cancelled"}:
        status_value = "ready" if ready else "clarifying"
    return draft.model_copy(update={"clarifying_questions": questions, "status": status_value})


def _refuse_confirming(raw: dict[str, Any]) -> None:
    if raw.get("status") == "confirming":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This draft is being confirmed",
        )


def _save_record(path: Path, records: dict[str, dict[str, Any]], raw: dict[str, Any]) -> None:
    records[str(raw["draft"]["id"])] = raw
    try:
        _write_records(path, records)
    except OSError as exc:
        logger.exception("work-item draft store write failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Work-item draft store could not confirm the write",
        ) from exc


async def _require_member(store: WorkspaceStore, workspace_id: str, auth: Any) -> str:
    owner = user_id(auth)
    await require_workspace_membership(store, workspace_id, owner)
    return owner


async def _require_contributor(store: WorkspaceStore, workspace_id: str, auth: Any) -> str:
    owner = await _require_member(store, workspace_id, auth)
    membership = await require_workspace_membership(store, workspace_id, owner)
    if not membership.can_contribute:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace contributor permission required",
        )
    return owner


def get_backlog_store(request: Request) -> BacklogItemStore:
    try:
        store: BacklogItemStore | None = request.app.state.container.backlog_store
    except AttributeError:
        store = None
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No BacklogItem store is configured",
        )
    return store


def get_project_store(request: Request) -> Any:
    try:
        store = request.app.state.container.project_scope_store
    except AttributeError:
        store = None
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Project store is configured",
        )
    return store


Backlogs = Annotated[BacklogItemStore, Depends(get_backlog_store)]
Projects = Annotated[Any, Depends(get_project_store)]


@router.get("")
async def list_workspace_work_item_drafts(
    workspace_id: str, auth: RequireAuth, store: Workspaces
) -> dict[str, Any]:
    """List the caller's open drafts in this Workspace."""
    owner = await _require_member(store, workspace_id, auth)

    def _load() -> list[dict[str, Any]]:
        with _locked_store() as (_path, records):
            drafts = [
                _public(raw)
                for raw in records.values()
                if raw.get("workspace_id") == workspace_id
                and raw.get("user_id") == owner
                and raw.get("status") != "cancelled"
            ]
        drafts.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        return drafts

    return {"drafts": await run_in_threadpool(_load)}


@router.post("/suggest")
async def suggest_workspace_work_item(
    workspace_id: str,
    body: SuggestBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Start a draft from the request. This does not call a model or post work."""
    owner = await _require_member(store, workspace_id, auth)
    context = ProgramContext.empty(owner, project_id=workspace_id)
    draft = _canonical_draft(
        suggest_work_item(
            owner,
            body.work_type,
            context,
            reason=body.reason,
            hint=body.hint,
            parent_key=body.parent_key,
        )
    )

    def _persist() -> dict[str, Any]:
        with _locked_store() as (path, records):
            raw = {
                "workspace_id": workspace_id,
                "user_id": owner,
                "status": draft.status,
                "backlog_item_id": None,
                "draft": draft.model_dump(mode="json"),
            }
            _save_record(path, records, raw)
            return _public(raw)

    return {"draft": await run_in_threadpool(_persist)}


@router.get("/{draft_id}")
async def get_workspace_work_item_draft(
    workspace_id: str, draft_id: str, auth: RequireAuth, store: Workspaces
) -> dict[str, Any]:
    """Read one draft the caller owns."""
    owner = await _require_member(store, workspace_id, auth)

    def _load() -> dict[str, Any]:
        with _locked_store() as (_path, records):
            return _public(
                _owned_record(records, draft_id=draft_id, workspace_id=workspace_id, owner=owner)
            )

    return {"draft": await run_in_threadpool(_load)}


def _mutate_owned(
    *,
    workspace_id: str,
    draft_id: str,
    owner: str,
    update: Any,
) -> dict[str, Any]:
    with _locked_store() as (path, records):
        raw = _owned_record(records, draft_id=draft_id, workspace_id=workspace_id, owner=owner)
        if raw.get("status") == "posted":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This draft is already confirmed",
            )
        _refuse_confirming(raw)
        draft = _canonical_draft(update(_draft_from(raw)))
        raw = {
            **raw,
            "status": draft.status,
            "draft": draft.model_dump(mode="json"),
        }
        _save_record(path, records, raw)
        return _public(raw)


@router.post("/{draft_id}/clarify")
async def clarify_workspace_work_item(
    workspace_id: str,
    draft_id: str,
    body: ClarifyBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Apply clarifying answers to a draft the caller owns."""
    owner = await _require_member(store, workspace_id, auth)
    updated = await run_in_threadpool(
        _mutate_owned,
        workspace_id=workspace_id,
        draft_id=draft_id,
        owner=owner,
        update=lambda draft: apply_clarifying_answers(draft, body.answers),
    )
    return {"draft": updated}


@router.patch("/{draft_id}")
async def patch_workspace_work_item(
    workspace_id: str,
    draft_id: str,
    body: PatchFieldsBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Edit draft fields. Filling the required answers can mark the draft ready."""
    owner = await _require_member(store, workspace_id, auth)

    def _edit(draft: WorkItemDraft) -> WorkItemDraft:
        updates = body.model_dump(exclude_none=True)
        edited = update_draft_fields(draft, updates)
        questions = []
        for question in edited.clarifying_questions:
            if question.id in updates and isinstance(updates[question.id], str):
                questions.append(
                    question.model_copy(update={"answer": updates[question.id].strip()})
                )
            else:
                questions.append(question)
        return edited.model_copy(update={"clarifying_questions": questions})

    updated = await run_in_threadpool(
        _mutate_owned,
        workspace_id=workspace_id,
        draft_id=draft_id,
        owner=owner,
        update=_edit,
    )
    return {"draft": updated}


def _confirm_body(draft: dict[str, Any], item: BacklogItem) -> dict[str, Any]:
    return {
        "draft": draft,
        "backlog_item": item.model_dump(mode="json"),
        "external_tracker": None,
    }


async def _posted_confirm(
    backlog: BacklogItemStore, workspace_id: str, raw: dict[str, Any]
) -> dict[str, Any] | None:
    """Return the existing confirmation, or None when the draft is still open."""
    existing_id = raw.get("backlog_item_id")
    if raw.get("status") != "posted" or not isinstance(existing_id, str) or not existing_id:
        return None
    item = await backlog.get(existing_id)
    if item is None or item.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Confirmed backlog item is unavailable",
        )
    return _confirm_body(_public(raw), item)


def _ready_draft(raw: dict[str, Any]) -> WorkItemDraft:
    draft = _canonical_draft(_draft_from(raw))
    if (
        draft.status != "ready"
        or not draft.fields.summary.strip()
        or not draft.fields.description.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete the draft before confirming it",
        )
    return draft


def _snapshot_from(draft: WorkItemDraft) -> dict[str, str]:
    return {
        "draft_id": draft.id,
        "title": draft.fields.summary.strip(),
        "description": draft.fields.description,
        "priority": draft.fields.priority,
    }


def _begin_confirm(*, workspace_id: str, draft_id: str, owner: str) -> dict[str, Any]:
    """Freeze a ready draft before the backlog write. A retry reuses the freeze."""
    with _locked_store() as (path, records):
        raw = _owned_record(records, draft_id=draft_id, workspace_id=workspace_id, owner=owner)
        if raw.get("status") == "posted":
            return raw
        snapshot = raw.get("confirm_snapshot")
        if raw.get("status") != "confirming" or not isinstance(snapshot, dict):
            draft = _ready_draft(raw)
            raw = {
                **raw,
                "status": "confirming",
                "confirm_snapshot": _snapshot_from(draft),
            }
            _save_record(path, records, raw)
        return raw


async def _backlog_item_for_draft(
    *,
    backlog: BacklogItemStore,
    projects: Any,
    workspace_id: str,
    owner: str,
    raw: dict[str, Any],
) -> BacklogItem:
    snapshot = raw.get("confirm_snapshot")
    if not isinstance(snapshot, dict):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Confirmed draft snapshot is unavailable",
        )
    root = await projects.root_for_workspace(workspace_id)
    priority = snapshot.get("priority")
    item = BacklogItem(
        item_id=f"draft-{snapshot['draft_id']}",
        workspace_id=workspace_id,
        project_id=root.project_id,
        title=str(snapshot.get("title") or "").strip(),
        description=str(snapshot.get("description") or ""),
        priority=priority if isinstance(priority, str) and priority else None,
        source="work-item-draft",
        owner_principal_id=owner,
    )
    try:
        return await backlog.create(item)
    except BacklogItemAlreadyExists:
        existing = await backlog.get(item.item_id)
        if existing is None or existing.workspace_id != workspace_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="BacklogItem already exists",
            ) from None
        return existing


@router.post("/{draft_id}/confirm")
async def confirm_workspace_work_item(
    workspace_id: str,
    draft_id: str,
    auth: RequireAuth,
    store: Workspaces,
    backlog: Backlogs,
    projects: Projects,
) -> dict[str, Any]:
    """Confirm a ready draft into one backlog item. No external tracker is contacted."""
    owner = await _require_contributor(store, workspace_id, auth)

    raw = await run_in_threadpool(
        _begin_confirm, workspace_id=workspace_id, draft_id=draft_id, owner=owner
    )
    posted = await _posted_confirm(backlog, workspace_id, raw)
    if posted is not None:
        return posted
    created = await _backlog_item_for_draft(
        backlog=backlog,
        projects=projects,
        workspace_id=workspace_id,
        owner=owner,
        raw=raw,
    )

    def _mark_posted() -> dict[str, Any]:
        with _locked_store() as (path, records):
            current = _owned_record(
                records, draft_id=draft_id, workspace_id=workspace_id, owner=owner
            )
            posted_draft = _draft_from(current).model_copy(update={"status": "posted"})
            saved = {
                **current,
                "status": "posted",
                "backlog_item_id": created.item_id,
                "draft": posted_draft.model_dump(mode="json"),
            }
            _save_record(path, records, saved)
            return _public(saved)

    return _confirm_body(await run_in_threadpool(_mark_posted), created)


@router.delete("/{draft_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_workspace_work_item(
    workspace_id: str, draft_id: str, auth: RequireAuth, store: Workspaces
) -> None:
    """Discard a draft the caller owns. A confirmed draft stays confirmed."""
    owner = await _require_member(store, workspace_id, auth)

    def _discard() -> None:
        with _locked_store() as (path, records):
            raw = _owned_record(records, draft_id=draft_id, workspace_id=workspace_id, owner=owner)
            if raw.get("status") == "posted":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This draft is already confirmed",
                )
            _refuse_confirming(raw)
            draft = _draft_from(raw).model_copy(update={"status": "cancelled"})
            saved = {**raw, "status": "cancelled", "draft": draft.model_dump(mode="json")}
            _save_record(path, records, saved)

    await run_in_threadpool(_discard)
