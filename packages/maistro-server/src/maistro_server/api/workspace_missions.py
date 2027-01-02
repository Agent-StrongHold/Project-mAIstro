"""Workspace mission queue projected from canonical Runs (H-24).

A member lists, opens, and creates missions. The mission id is the Run id.
Steps are that Run's NodeRuns, and they name no agent. Status is read-only
because the Run owns the lifecycle. Clear and delete hide a terminal Run
from the queue and leave the Run in place. Guidance is recorded and starts
no work.

The Hive ``/v1/tasks`` path is not copied. Create admits through the task
queue so the TaskRunner owns the Run. Queue hide, guidance, and the display
name persist under ``MAISTRO_DATA_DIR``. A storage failure is 503. An outsider
gets the same 404 a missing Workspace gets.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.runs.chat_refusal import CHAT_TURN_RETRY_AFTER_S
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.runs.model import TERMINAL_RUN_STATUSES, NodeRun, Run, RunStatus
from maistro.runs.scoped_reads import RunNotVisible, ScopedRunReader
from maistro.security.task_policy import TaskPolicyDenied
from maistro.tasks.idempotency import InvalidIdempotencyKey
from maistro.tasks.models import TaskCreate
from maistro.tasks.queue import get_task_queue
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

logger = logging.getLogger("maistro_server.workspace_missions")

router = APIRouter(prefix="/{workspace_id}/missions", tags=["missions"])

__all__ = [
    "clear_workspace_missions",
    "configure_workspace_missions",
    "create_workspace_mission",
    "delete_workspace_mission",
    "get_workspace_mission",
    "list_workspace_mission_steps",
    "list_workspace_missions",
    "record_workspace_mission_guidance",
    "router",
    "update_workspace_mission_status",
]

_LIST_LIMIT = 100
_STATE_PATH: Path | None = None
_LOAD_ERROR: str | None = None
_LOCK = threading.Lock()
_PRIORITIES = frozenset({"low", "medium", "high"})

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class CreateMissionBody(BaseModel):
    """A mission the member asked to admit as a Run."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    priority: str = Field(default="medium", max_length=16)


class ClearMissionsBody(BaseModel):
    """Hide terminal missions. An empty status hides every terminal Run."""

    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(default=None, max_length=32)


class MissionStatusBody(BaseModel):
    """A status write. The Run lifecycle refuses it."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(min_length=1, max_length=32)


class MissionGuidanceBody(BaseModel):
    """Guidance kept beside the mission. It starts no work."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8000)


def configure_workspace_missions(path: Path | None) -> None:
    """Bind the durable mission queue file. ``None`` leaves the door unconfigured."""
    global _STATE_PATH, _LOAD_ERROR
    _STATE_PATH = path
    _LOAD_ERROR = None
    if path is None:
        return
    try:
        _read_store(path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        _LOAD_ERROR = "mission store is unreadable"
        logger.warning("mission store could not be read: %s", exc)


def _require_store() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Mission store is not configured",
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


def _empty_store() -> dict[str, Any]:
    return {"hidden": {}, "guidance": {}, "missions": {}}


def _string_lists(raw: object, label: str) -> dict[str, list[str]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"mission store {label} is not an object")
    parsed: dict[str, list[str]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, list):
            raise ValueError(f"mission store {label} entry is invalid")
        ids = [item for item in value if isinstance(item, str) and item]
        if len(ids) != len(value):
            raise ValueError(f"mission store {label} entry is invalid")
        parsed[key] = ids
    return parsed


def _guidance_row(item: object) -> dict[str, str]:
    if not isinstance(item, dict):
        raise ValueError("mission store guidance entry is invalid")
    text = item.get("text")
    user = item.get("user_id")
    recorded = item.get("recorded_at")
    if not isinstance(text, str) or not isinstance(user, str) or not isinstance(recorded, str):
        raise ValueError("mission store guidance entry is invalid")
    return {"text": text, "user_id": user, "recorded_at": recorded}


def _guidance_bucket(raw: object) -> dict[str, list[dict[str, str]]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("mission store guidance is not an object")
    parsed: dict[str, list[dict[str, str]]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, list):
            raise ValueError("mission store guidance entry is invalid")
        parsed[key] = [_guidance_row(item) for item in value]
    return parsed


def _mission_record(item: object) -> dict[str, str]:
    if not isinstance(item, dict):
        raise ValueError("mission store mission entry is invalid")
    name = item.get("name")
    description = item.get("description")
    priority = item.get("priority")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("mission store mission entry is invalid")
    if not isinstance(description, str) or not isinstance(priority, str):
        raise ValueError("mission store mission entry is invalid")
    if priority not in _PRIORITIES:
        raise ValueError("mission store mission entry is invalid")
    return {"name": name, "description": description, "priority": priority}


def _mission_bucket(raw: object) -> dict[str, dict[str, str]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("mission store missions is not an object")
    parsed: dict[str, dict[str, str]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key:
            raise ValueError("mission store mission entry is invalid")
        parsed[key] = _mission_record(value)
    return parsed


def _read_store(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return _empty_store()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("mission store is not an object")
    return {
        "hidden": _string_lists(payload.get("hidden"), "hidden"),
        "guidance": _guidance_bucket(payload.get("guidance")),
        "missions": _mission_bucket(payload.get("missions")),
    }


def _write_store(path: Path, store: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    if _read_store(path) != store:
        raise OSError("mission store did not read back the written records")


def _store_unavailable(exc: Exception) -> HTTPException:
    logger.exception("mission store is unavailable")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Mission store is unreadable",
    )


@contextmanager
def _locked_store() -> Iterator[tuple[Path, dict[str, Any]]]:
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


def _save(path: Path, store: dict[str, Any]) -> None:
    try:
        _write_store(path, store)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.exception("mission store write failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Mission store could not confirm the write",
        ) from exc


def _container(request: Request) -> Any:
    try:
        return request.app.state.container
    except AttributeError:
        return None


def _reader(request: Request) -> ScopedRunReader:
    container = _container(request)
    reader = None if container is None else getattr(container, "run_reader", None)
    if reader is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return cast(ScopedRunReader, reader)


def _run_store(request: Request) -> Any:
    container = _container(request)
    run_store = None if container is None else getattr(container, "run_store", None)
    if run_store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run store is configured",
        )
    return run_store


def _hidden_ids(store: dict[str, Any], workspace_id: str) -> set[str]:
    hidden = store["hidden"].get(workspace_id, [])
    return set(hidden)


def _stored_mission(records: dict[str, Any], run_id: str) -> dict[str, str] | None:
    raw = records["missions"].get(run_id)
    if not isinstance(raw, dict):
        return None
    return raw


def _priority_of(run: Run, record: dict[str, str] | None) -> str:
    if record is not None:
        return record["priority"]
    raw = run.provenance.get("mission_priority")
    if isinstance(raw, str) and raw in _PRIORITIES:
        return raw
    return "medium"


def _progress(run: Run, steps: list[NodeRun]) -> float:
    if run.status is RunStatus.COMPLETED:
        return 1.0
    if not steps:
        return 0.0
    done = sum(1 for step in steps if step.status in TERMINAL_RUN_STATUSES)
    return done / len(steps)


def _mission_view(
    run: Run, steps: list[NodeRun], record: dict[str, str] | None = None
) -> dict[str, Any]:
    graph = run.graph.materialize()
    name = graph.name if record is None else record["name"]
    description = graph.description if record is None else record["description"]
    return {
        "id": run.run_id,
        "run_id": run.run_id,
        "name": name,
        "description": description,
        "status": run.status.value,
        "priority": _priority_of(run, record),
        "progress": _progress(run, steps),
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
        "started_at": None if run.started_at is None else run.started_at.isoformat(),
        "completed_at": None if run.finished_at is None else run.finished_at.isoformat(),
        "assigned_agents": [],
    }


def _step_view(step: NodeRun) -> dict[str, Any]:
    return {
        "id": step.node_run_id,
        "mission_id": step.run_id,
        "name": step.node_id,
        "status": step.status.value,
        "order": step.ordinal,
        "agent_id": None,
    }


async def _visible_run(
    reader: ScopedRunReader,
    *,
    workspace_id: str,
    mission_id: str,
    principal_id: str,
) -> Run:
    try:
        run = await reader.get_run(mission_id, principal_id=principal_id)
    except RunNotVisible:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Mission not found"
        ) from None
    if run.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mission not found")
    return run


async def _steps(reader: ScopedRunReader, run: Run, principal_id: str) -> list[NodeRun]:
    try:
        return await reader.list_node_runs(run.run_id, principal_id=principal_id)
    except RunNotVisible:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Mission not found"
        ) from None


def _hide(store: dict[str, Any], workspace_id: str, run_id: str) -> None:
    hidden = store["hidden"].setdefault(workspace_id, [])
    if run_id not in hidden:
        hidden.append(run_id)


async def _workspace_runs(request: Request, *, workspace_id: str, principal_id: str) -> list[Run]:
    """Page the store until it ends. A short visible page is not the end."""
    reader = _reader(request)
    run_store = _run_store(request)
    collected: list[Run] = []
    offset = 0
    while True:
        page = await run_store.list_recent_runs(workspace_id, limit=_LIST_LIMIT, offset=offset)
        if not page:
            break
        visible = await reader.get_runs([run.run_id for run in page], principal_id=principal_id)
        for run in page:
            found = visible.get(run.run_id)
            if found is not None and found.workspace_id == workspace_id:
                collected.append(found)
        if len(page) < _LIST_LIMIT:
            break
        offset += len(page)
    return collected


def _backpressure(exc: RunConcurrencyExceeded) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"too many active runs for this {exc.scope}; retry shortly",
        headers={"Retry-After": str(CHAT_TURN_RETRY_AFTER_S)},
    )


async def _admit_mission(
    request: Request, *, workspace_id: str, principal_id: str, body: CreateMissionBody
) -> Run:
    _reader(request)
    run_store = _run_store(request)
    description = body.description.strip() or body.name.strip()
    try:
        task = await get_task_queue().submit(
            TaskCreate(description=description),
            user_id=principal_id,
            workspace_id=workspace_id,
            idempotency_key=uuid.uuid4().hex,
        )
    except InvalidIdempotencyKey as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except TaskPolicyDenied as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except RunConcurrencyExceeded as exc:
        raise _backpressure(exc) from exc
    if not task.run_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run was admitted",
        )
    run = await run_store.get_run(task.run_id)
    if run is None or run.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run was admitted",
        )
    return cast(Run, run)


@router.get("")  # noqa: V103
async def list_workspace_missions(
    workspace_id: str,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> list[dict[str, Any]]:
    """List visible Runs in this Workspace as the mission queue."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    reader = _reader(request)
    runs = await _workspace_runs(request, workspace_id=workspace_id, principal_id=principal)
    with _locked_store() as (_path, records):
        hidden = _hidden_ids(records, workspace_id)
        missions = dict(records["missions"])
    views: list[dict[str, Any]] = []
    for run in runs:
        if run.run_id in hidden:
            continue
        views.append(
            _mission_view(
                run,
                await _steps(reader, run, principal),
                _stored_mission({"missions": missions}, run.run_id),
            )
        )
        if len(views) == _LIST_LIMIT:
            break
    return views


@router.post("", status_code=status.HTTP_201_CREATED)  # noqa: V103
async def create_workspace_mission(
    workspace_id: str,
    body: CreateMissionBody,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Admit one queued Run. The mission id is that Run's id."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    if body.priority not in _PRIORITIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="priority must be low, medium, or high",
        )
    with _locked_store():
        pass
    run = await _admit_mission(
        request, workspace_id=workspace_id, principal_id=principal, body=body
    )
    record = {
        "name": body.name.strip(),
        "description": body.description,
        "priority": body.priority,
    }
    with _locked_store() as (path, records):
        records["missions"][run.run_id] = record
        _save(path, records)
    return _mission_view(run, [], record)


@router.post("/clear")  # noqa: V103
async def clear_workspace_missions(
    workspace_id: str,
    body: ClearMissionsBody,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, int]:
    """Hide terminal Runs from the queue. The Runs themselves stay."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    runs = await _workspace_runs(request, workspace_id=workspace_id, principal_id=principal)
    wanted = None if body.status is None else body.status.strip()
    removed = 0
    with _locked_store() as (path, records):
        hidden = _hidden_ids(records, workspace_id)
        for run in runs:
            if run.run_id in hidden or run.status not in TERMINAL_RUN_STATUSES:
                continue
            if wanted and run.status.value != wanted:
                continue
            _hide(records, workspace_id, run.run_id)
            removed += 1
        if removed:
            _save(path, records)
    return {"removed": removed}


@router.get("/{mission_id}")  # noqa: V103
async def get_workspace_mission(
    workspace_id: str,
    mission_id: str,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Open one mission. The id is the canonical Run id."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    reader = _reader(request)
    run = await _visible_run(
        reader, workspace_id=workspace_id, mission_id=mission_id, principal_id=principal
    )
    with _locked_store() as (_path, records):
        record = _stored_mission(records, run.run_id)
    return _mission_view(run, await _steps(reader, run, principal), record)


@router.get("/{mission_id}/steps")  # noqa: V103
async def list_workspace_mission_steps(
    workspace_id: str,
    mission_id: str,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> list[dict[str, Any]]:
    """List the Run's NodeRuns as steps. No step names an agent."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    reader = _reader(request)
    run = await _visible_run(
        reader, workspace_id=workspace_id, mission_id=mission_id, principal_id=principal
    )
    return [_step_view(step) for step in await _steps(reader, run, principal)]


@router.patch("/{mission_id}/status")  # noqa: V103
async def update_workspace_mission_status(
    workspace_id: str,
    mission_id: str,
    body: MissionStatusBody,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Refuse a status write. The canonical Run owns the lifecycle."""
    del body
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    reader = _reader(request)
    await _visible_run(
        reader, workspace_id=workspace_id, mission_id=mission_id, principal_id=principal
    )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Mission status is read-only. The Run owns the lifecycle.",
    )


@router.delete("/{mission_id}", status_code=status.HTTP_204_NO_CONTENT)  # noqa: V103
async def delete_workspace_mission(
    workspace_id: str,
    mission_id: str,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> None:
    """Hide a terminal mission. A Run that is still open stays on the queue."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    reader = _reader(request)
    run = await _visible_run(
        reader, workspace_id=workspace_id, mission_id=mission_id, principal_id=principal
    )
    if run.status not in TERMINAL_RUN_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a terminal mission can leave the queue",
        )
    with _locked_store() as (path, records):
        _hide(records, workspace_id, run.run_id)
        _save(path, records)


@router.post("/{mission_id}/guidance")  # noqa: V103
async def record_workspace_mission_guidance(
    workspace_id: str,
    mission_id: str,
    body: MissionGuidanceBody,
    request: Request,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Record guidance. The Run is left as it was, and no work starts."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    text = body.text.strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Guidance text required",
        )
    reader = _reader(request)
    run = await _visible_run(
        reader, workspace_id=workspace_id, mission_id=mission_id, principal_id=principal
    )
    recorded_at = datetime.now(UTC).isoformat()
    key = f"{workspace_id}\n{run.run_id}"
    with _locked_store() as (path, records):
        rows = records["guidance"].setdefault(key, [])
        rows.append({"text": text, "user_id": principal, "recorded_at": recorded_at})
        _save(path, records)
    return {
        "ok": True,
        "mission_id": run.run_id,
        "run_id": run.run_id,
        "queued_tasks": [],
        "status": run.status.value,
    }
