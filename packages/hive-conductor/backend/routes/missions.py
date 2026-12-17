from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import uuid4

import stores
from adapters.task_backend import WORKSPACE_NOT_ROUTABLE_DETAIL, WorkspaceNotRoutable
from fastapi import APIRouter, HTTPException, Request
from models.schemas import Mission, MissionStep
from pydantic import BaseModel, ConfigDict
from services.engine import get_engine
from services.request_principal import require_actor_id
from services.workspace_mode import is_workspace_member

from maistro.security.task_policy import TaskPolicyDenied
from routes import auth as auth_routes
from routes.audit import log_audit

router = APIRouter(tags=["missions"])
logger = logging.getLogger("hive.missions")


def _lookup_local_mission(task_id: str) -> tuple[str | None, str | None] | None:
    """Expose local mission owner and lifecycle status for task-scoped elevation (#1239)."""
    mission = stores.missions.get(task_id)
    if mission is None:
        return None
    owner = mission.user_id if mission.user_id else None
    return owner, str(mission.status)


auth_routes.register_task_authority(_lookup_local_mission)


def _now() -> datetime:
    return datetime.now(UTC)


def _mission_owned_by(mission: Mission, user_id: str) -> bool:
    """Keep legacy demo fixtures visible without weakening new ownership.

    Seeded missions predate per-user ownership and have an empty owner. Every
    mission created through this route carries an explicit owner, so only that
    compatibility data takes the system-fixture path.
    """
    return mission.user_id in ("", "system", user_id)


def _task_to_mission(rec: object) -> Mission:
    """Convert a TaskRecord from EngineService into a hive Mission."""
    metadata: dict[str, object] = {"engine_backed": True}
    err = getattr(rec, "error", None)
    if err:
        metadata["error"] = err
    return Mission(
        id=rec.id,  # type: ignore[attr-defined]
        run_id=getattr(rec, "run_id", None),  # type: ignore[attr-defined]
        name=rec.name,  # type: ignore[attr-defined]
        description=rec.description,  # type: ignore[attr-defined]
        status=rec.mission_status,  # type: ignore[attr-defined]
        priority="medium",
        created_at=rec.created_at,  # type: ignore[attr-defined]
        updated_at=rec.completed_at or rec.started_at or rec.created_at,  # type: ignore[attr-defined]
        started_at=rec.started_at,  # type: ignore[attr-defined]
        completed_at=rec.completed_at,  # type: ignore[attr-defined]
        progress=rec.progress,  # type: ignore[attr-defined]
        user_id=(
            getattr(rec, "user_id", "") if isinstance(getattr(rec, "user_id", ""), str) else ""
        ),
        metadata=metadata,
    )


def _public_mission(mission: Mission) -> Mission:
    """Do not report an agent a canonical Run did not record.

    A hive mission row is a queue projection, not a Run. ``assigned_agents``
    used to echo a seed name or the create body, and task detail rendered
    that name as if the agent had been assigned. Nothing here reads a Run's
    attempt agent, so the public row names none.
    """
    if not mission.assigned_agents:
        return mission
    return mission.model_copy(update={"assigned_agents": []})


def _public_steps(steps: list[object]) -> list[MissionStep]:
    """Same rule as ``_public_mission`` for step ``agent_id``."""
    public: list[MissionStep] = []
    for raw in steps:
        step = raw if isinstance(raw, MissionStep) else MissionStep.model_validate(raw)
        if step.agent_id is not None:
            step = step.model_copy(update={"agent_id": None})
        public.append(step)
    return public


@router.get("", response_model=list[Mission])
def list_missions(request: Request) -> list[Mission]:
    uid = _user_id(request)
    engine = get_engine()
    if engine.is_configured or engine._backend is not None:
        tasks = engine.list_tasks(user_id=uid)
        if tasks:
            return [_public_mission(_task_to_mission(t)) for t in tasks]
    return [
        _public_mission(mission)
        for mission in stores.missions.values()
        if _mission_owned_by(mission, uid)
    ]


class ClearMissionsBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str | None = None


@router.post("/clear")
def clear_missions(body: ClearMissionsBody) -> dict[str, int]:
    """Remove terminal missions from the in-memory queue (POC cleanup)."""
    engine = get_engine()
    if engine._backend is None:
        return {"removed": 0}
    removed = engine.clear_tasks(status=body.status)
    log_audit("missions_clear", "system", detail={"status": body.status, "removed": removed})
    return {"removed": removed}


@router.get("/{mission_id}", response_model=Mission)
def get_mission(mission_id: str, request: Request) -> Mission:
    uid = _user_id(request)
    engine = get_engine()
    if engine.is_configured or engine._backend is not None:
        rec = engine.get_task(mission_id, user_id=uid)
        if rec is not None:
            return _public_mission(_task_to_mission(rec))
    mission = stores.missions.get(mission_id)
    if mission is None or not _mission_owned_by(mission, uid):
        raise HTTPException(status_code=404, detail="mission not found")
    return _public_mission(mission)


@router.get("/{mission_id}/steps", response_model=list[MissionStep])
def get_steps(mission_id: str, request: Request) -> list[MissionStep]:
    uid = _user_id(request)
    engine = get_engine()
    if engine.is_configured or engine._backend is not None:
        rec = engine.get_task(mission_id, user_id=uid)
        if rec is not None:
            step_status = "running" if rec.mission_status == "running" else rec.mission_status  # type: ignore[attr-defined]
            step: MissionStep | None = None
            current = rec.current_step  # type: ignore[attr-defined]
            if current:
                step = MissionStep(
                    id=f"{mission_id}-step-1",
                    mission_id=mission_id,
                    name=current,
                    description=current,
                    status=step_status,
                    order=1,
                )
            return _public_steps([step] if step else [])
    mission = stores.missions.get(mission_id)
    if mission is None or not _mission_owned_by(mission, uid):
        raise HTTPException(status_code=404, detail="mission not found")
    return _public_steps(list(stores.mission_steps.get(mission_id, [])))


class CreateMissionBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    priority: str = "medium"


def _user_id(request: Request) -> str:
    return require_actor_id(request)


@router.post("", response_model=Mission)
async def create_mission(
    body: CreateMissionBody, request: Request, workspace_id: str | None = None
) -> Mission:
    """Create a mission, optionally scoped to one of the caller's Workspaces."""
    if workspace_id and not await is_workspace_member(_user_id(request), workspace_id):
        raise HTTPException(status_code=403, detail="only a workspace member can submit work to it")
    engine = get_engine()
    if engine.is_configured or engine._backend is not None:
        try:
            rec = await engine.submit_task(
                body.name,
                body.description or body.name,
                user_id=_user_id(request),
                workspace_id=workspace_id,
            )
        except WorkspaceNotRoutable as exc:
            logger.warning("workspace_not_routable %s", exc)
            raise HTTPException(status_code=501, detail=WORKSPACE_NOT_ROUTABLE_DETAIL) from exc
        except TaskPolicyDenied as exc:
            # #2315: the wired acceptance policy refused the (user, agent)
            # pair before any receipt or Run existed. 403 says who was
            # refused and by what; a 500 would read as an outage.
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        log_audit("mission_create", _user_id(request), target=rec.id, detail={"name": body.name})
        return _public_mission(_task_to_mission(rec))

    uid = _user_id(request)
    mid = str(uuid4())[:12]
    t = _now()
    m = Mission(
        id=mid,
        user_id=uid,
        name=body.name,
        description=body.description or body.name,
        status="pending",
        priority=body.priority,
        created_at=t,
        updated_at=t,
        progress=0.0,
        steps_total=0,
        steps_completed=0,
    )
    stores.missions[mid] = m
    stores.mission_steps[mid] = []
    log_audit("mission_create", _user_id(request), target=mid, detail={"name": body.name})
    return _public_mission(m)


class UpdateMissionStatusBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str


_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})


@router.patch("/{mission_id}/status", response_model=Mission)
def update_mission_status(
    mission_id: str,
    body: UpdateMissionStatusBody,
    request: Request,
) -> Mission:
    engine = get_engine()
    uid = _user_id(request)
    if engine._backend is not None:
        rec = engine.get_task(mission_id, user_id=uid)
        if rec is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Engine-backed mission — status is read-only. "
                    "Delete it or invoke a new task from Program / Agent Fleet."
                ),
            )

    m = stores.missions.get(mission_id)
    if m is None or not _mission_owned_by(m, uid):
        raise HTTPException(status_code=404, detail="mission not found")
    m.status = body.status  # type: ignore[assignment]
    m.updated_at = _now()
    if body.status in _TERMINAL_STATUSES:
        m.completed_at = _now()
        m.progress = 1.0 if body.status == "completed" else m.progress
        _revoke_task_elevation(request, mission_id)
    stores.missions[mission_id] = m
    log_audit("mission_status", uid, target=mission_id, detail={"status": body.status})
    return _public_mission(m)


def _revoke_task_elevation(request: Request, task_id: str) -> None:
    del request  # Revoke across all active sessions (cookie or Bearer) for this task.
    try:
        auth_routes.revoke_task_elevation_for_task(task_id)
    except Exception as exc:
        logger.warning("Failed to revoke task elevation for %s: %s", task_id, exc)


@router.delete("/{mission_id}", status_code=204)
async def delete_mission(mission_id: str, request: Request) -> None:
    engine = get_engine()
    if engine._backend is not None:
        uid = _user_id(request)
        if not await engine.cancel_task(mission_id, user_id=uid):
            raise HTTPException(
                status_code=404,
                detail="Mission not found or still running (only completed/failed can be deleted)",
            )
        await stores.run_blocking_store_call(lambda: _revoke_task_elevation(request, mission_id))
        log_audit("mission_delete", uid, target=mission_id)
        return
    uid = _user_id(request)
    mission = stores.missions.get(mission_id)
    if mission is None or not _mission_owned_by(mission, uid):
        raise HTTPException(status_code=404, detail="mission not found")
    stores.missions.pop(mission_id, None)
    stores.mission_steps.pop(mission_id, None)
    await stores.run_blocking_store_call(lambda: _revoke_task_elevation(request, mission_id))
    log_audit("mission_delete", uid, target=mission_id)


class MissionGuidanceBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str


@router.post("/{mission_id}/guidance")
async def post_mission_guidance(
    mission_id: str,
    body: MissionGuidanceBody,
    request: Request,
    workspace_id: str | None = None,
) -> dict[str, object]:
    """Human guidance on a mission — feeds the meta hyperagent."""
    from services.program_hyperagent import (
        apply_guidance_and_pulse,
        require_program_access,
        user_id_from_request,
    )

    uid = user_id_from_request(request)
    await require_program_access(uid, workspace_id)
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="Guidance text required")

    log_audit("mission_guidance", uid, target=mission_id, detail={"chars": len(body.text)})
    result = await apply_guidance_and_pulse(uid, body.text.strip(), workspace_id=workspace_id)
    return {"ok": True, "mission_id": mission_id, **result}
