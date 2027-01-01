"""Operator pause and inspection for the built-in System workers (#3381)."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.system_workers import (
    WorkerControl,
    WorkerOperationRefused,
    WorkerPaused,
    WorkerSnapshot,
)
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

router = APIRouter(prefix="/system-workers", tags=["system-workers"])
logger = logging.getLogger("maistro_server.system_workers")

_control: WorkerControl | None = None


class WorkerReason(BaseModel):
    """Why an operator paused or resumed a worker."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


class WorkerAlertBody(BaseModel):
    """The open pause alert for one worker."""

    model_config = ConfigDict(extra="forbid")

    worker_id: str
    identity: str
    reason: str
    actor_id: str
    event_id: str


class WorkerBody(BaseModel):
    """One System worker as the operator API returns it."""

    model_config = ConfigDict(extra="forbid")

    worker_id: str
    identity: str
    operations: list[str]
    paused: bool
    alert: WorkerAlertBody | None


def configure_system_workers(control: WorkerControl | None) -> None:
    """Bind the process control. ``None`` clears it on shutdown."""
    global _control
    _control = control


def get_system_worker_control() -> WorkerControl:
    if _control is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="system worker control is not configured",
        )
    return _control


def _require_admin(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    if not auth.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required for system workers",
        )
    return auth


def _body(snapshot: WorkerSnapshot) -> WorkerBody:
    alert = None
    if snapshot.alert is not None:
        alert = WorkerAlertBody(
            worker_id=snapshot.alert.worker_id,
            identity=snapshot.alert.identity,
            reason=snapshot.alert.reason,
            actor_id=snapshot.alert.actor_id,
            event_id=snapshot.alert.event_id,
        )
    return WorkerBody(
        worker_id=snapshot.worker_id,
        identity=snapshot.identity,
        operations=list(snapshot.operations),
        paused=snapshot.paused,
        alert=alert,
    )


Control = Annotated[WorkerControl, Depends(get_system_worker_control)]


@router.get("")
async def list_system_workers(auth: RequireAuth, control: Control) -> list[WorkerBody]:
    """List every System worker, including an open pause alert."""
    _require_admin(auth)
    return [_body(item) for item in await control.list_workers()]


@router.post("/{worker_id}/pause")
async def pause_system_worker(
    worker_id: str,
    body: WorkerReason,
    auth: RequireAuth,
    control: Control,
) -> WorkerBody:
    """Pause one worker. The worker stops and the pause raises an alert."""
    admin = _require_admin(auth)
    try:
        await control.pause(worker_id, actor_id=admin.user_id, reason=body.reason)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="unknown worker"
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return _body(await control.snapshot(worker_id))


@router.post("/{worker_id}/resume")
async def resume_system_worker(
    worker_id: str,
    body: WorkerReason,
    auth: RequireAuth,
    control: Control,
) -> WorkerBody:
    """Resume one paused worker and clear its alert."""
    admin = _require_admin(auth)
    try:
        return _body(await control.resume(worker_id, actor_id=admin.user_id, reason=body.reason))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="unknown worker"
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


async def worker_may_run(worker_id: str, operation: str) -> bool:
    """True when the configured worker may run ``operation``.

    An unconfigured control leaves the existing tick behavior unchanged, so a
    process that has not mounted the operator door keeps its current cadence.
    A paused worker returns False. A foreign operation is refused and returns
    False. A pause-state read failure also returns False, so the cadence skips
    this tick and the next tick can retry.
    """
    control = _control
    if control is None:
        return True
    try:
        await control.require_running(worker_id, operation)
    except (WorkerPaused, WorkerOperationRefused):
        return False
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("system_worker_pause_read_failed")
        return False
    return True
