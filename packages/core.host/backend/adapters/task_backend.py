"""TaskBackend boundary (SPEC-226 / ADR-096).

EngineService depends on this Protocol instead of constructing a concrete
TaskQueue/TaskRunner pair. MaistroServerTaskBackend (production default)
calls maistro-server's /tasks API. LocalTaskBackend (demo/dev mode only,
gated behind settings.hive_mode == "demo") wraps the in-process
TaskQueue + TaskRunner.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx

from maistro.http import shared_client, sync_client
from maistro.observability.correlation import current_execution_context
from maistro.observability.middleware import REQUEST_ID_HEADER
from maistro.security.outbound import configure_outbound_policy
from maistro.tasks.http_contract import (
    DELEGATION_HEADER,
    WORKSPACE_ID_HEADER,
    WORKSPACE_SCOPE_SIGNATURE_HEADER,
    sign_delegation_context,
    sign_workspace_scope,
)
from maistro.tasks.models import TaskCreate, TaskResponse, TaskStatus

_TERMINAL = frozenset({"completed", "failed"})

_STATUS_MAP = {
    "queued": "pending",
    "planning": "running",
    "coding": "running",
    "reviewing": "running",
    "testing": "running",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "failed",
}


class TaskRecord:
    def __init__(self, task: Any) -> None:
        self._task = task

    @property
    def id(self) -> str:
        return self._task.task_id

    @property
    def run_id(self) -> str | None:
        """Canonical execution identity (#41), or None where none was admitted."""
        return getattr(self._task, "run_id", None)

    @property
    def user_id(self) -> str:
        return getattr(self._task, "user_id", "")

    @property
    def name(self) -> str:
        return self._task.description[:60]

    @property
    def description(self) -> str:
        return self._task.description

    @property
    def mission_status(self) -> str:
        return _STATUS_MAP.get(str(self._task.status), "pending")

    @property
    def progress(self) -> float:
        p = self._task.progress
        if p.subtasks:
            return p.completed / p.subtasks
        if self.mission_status == "completed":
            return 1.0
        return 0.0

    @property
    def current_step(self) -> str:
        return self._task.progress.current or self._task.phase or ""

    @property
    def created_at(self) -> Any:
        return self._task.created_at

    @property
    def started_at(self) -> Any:
        return self._task.started_at

    @property
    def completed_at(self) -> Any:
        return self._task.completed_at

    @property
    def error(self) -> str | None:
        result = self._task.result
        return result.error if result is not None else None

    @property
    def raw(self) -> Any:
        """The underlying TaskResponse — for PM-fleet status logic needing
        task_type/status/description beyond TaskRecord's view."""
        return self._task


#: Legacy route-facing detail retained while older backend implementations may
#: still raise WorkspaceNotRoutable. The production MaistroServerTaskBackend no
#: longer does when its cross-process Workspace assertion key is configured.
WORKSPACE_NOT_ROUTABLE_DETAIL = (
    "this deployment routes tasks to a single-Workspace task server, which "
    "cannot admit work into a named workspace"
)


class WorkspaceNotRoutable(RuntimeError):
    """A backend cannot safely file work in the Workspace the submission named."""


SYSTEM_PRINCIPAL = "system"


class DelegationNotConfigured(RuntimeError):
    """The production bridge cannot attest a human without its host key."""


class TaskBackend(Protocol):
    async def submit(
        self, create: TaskCreate, *, user_id: str, workspace_id: str | None = None
    ) -> TaskRecord: ...

    def get(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None: ...

    async def get_async(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None: ...

    def list_tasks(self, *, user_id: str | None = None) -> list[TaskRecord]: ...

    async def cancel(self, task_id: str, *, user_id: str | None = None) -> bool: ...

    async def iter_events(
        self, task_id: str, *, user_id: str | None = None
    ) -> AsyncIterator[dict[str, Any]]: ...

    async def stop(self) -> None: ...


class LocalTaskBackend:
    """Wraps TaskQueue + TaskRunner in-process. Demo/dev mode only (ADR-096)."""

    def __init__(
        self,
        *,
        executor: Any,
        admitter: Any = None,
        run_store: Any = None,
        idempotency_store: Any = None,
        acceptance_policy: Any = None,
    ) -> None:
        from maistro.tasks.execution import TaskAttemptExecutor
        from maistro.tasks.queue import TaskQueue
        from maistro.tasks.runner import TaskRunner

        # `admitter` is the core Container's seam onto the canonical Run spine
        # (#41). None means this process has no Container — the stub path — and
        # the queue then admits without a Run rather than inventing one.
        # The claim store must travel with the Run admitter. Otherwise the
        # demo backend has a canonical Run but retries still mint a second one.
        # `acceptance_policy` is the #2315 admission gate: demo mode wires the
        # same task-acceptance policy maistro-server wires, so a (user, agent)
        # pair an operator denied is refused at submit in every backend shape,
        # not only the remote one.
        self._queue = TaskQueue(
            admitter=admitter,
            idempotency_store=idempotency_store,
            acceptance_policy=acceptance_policy,
        )
        # `run_store` is the other half (#143): with it, a task's work runs as
        # an Attempt under its Run's NodeRun. Without it the executor is called
        # directly, exactly as before — there is no Run here to hang one on.
        attempts = TaskAttemptExecutor(run_store) if run_store is not None else None
        self._runner = TaskRunner(self._queue, executor=executor, attempts=attempts)

    async def start(self) -> None:
        await self._runner.start()

    async def submit(
        self, create: TaskCreate, *, user_id: str, workspace_id: str | None = None
    ) -> TaskRecord:
        task = await self._queue.submit(create, user_id=user_id, workspace_id=workspace_id)
        return TaskRecord(task)

    def get(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None:
        task = self._queue.get(task_id, user_id=user_id)
        return TaskRecord(task) if task is not None else None

    async def get_async(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None:
        return self.get(task_id, user_id=user_id)

    def list_tasks(self, *, user_id: str | None = None) -> list[TaskRecord]:
        items, _ = self._queue.list_tasks(limit=200, user_id=user_id)
        return [TaskRecord(t) for t in reversed(items)]

    async def cancel(self, task_id: str, *, user_id: str | None = None) -> bool:
        if user_id is not None and self._queue.get(task_id, user_id=user_id) is None:
            return False
        return await self._queue.cancel(task_id)

    def remove(self, task_id: str) -> bool:
        return self._queue.remove(task_id)

    def remove_where(self, *, status: TaskStatus | None = None) -> int:
        return self._queue.remove_where(status=status)

    async def iter_events(
        self, task_id: str, *, user_id: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        while True:
            task = self._queue.get(task_id, user_id=user_id)
            if task is None:
                return
            rec = TaskRecord(task)
            yield {
                "id": rec.id,
                "status": rec.mission_status,
                "progress": rec.progress,
                "current_step": rec.current_step,
            }
            if rec.mission_status in _TERMINAL:
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._queue.wait_for_update(task_id), timeout=30.0)

    async def stop(self) -> None:
        with contextlib.suppress(Exception):
            await self._runner.stop()


class MaistroServerTaskBackend:
    """httpx client against maistro-server's /tasks API. Production default."""

    _POLL_INTERVAL_S = 2.0

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        workspace_scope_key: str | None = None,
        delegation_key: str | None = None,
        service_principal: str | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key or ""
        # This endpoint is supplied by deployment configuration. Keep its
        # exact origin reachable while the shared transports guard everything
        # else, including redirect hops.
        configure_outbound_policy(self._base)
        # Production compose supplies a service-only proof key to both Hive and
        # maistro-server. Explicit constructor injection keeps focused tests and
        # non-compose deployments deterministic.
        self._workspace_scope_key = (
            workspace_scope_key
            if workspace_scope_key is not None
            else os.getenv("WORKSPACE_SCOPE_KEY", "")
        )
        self._delegation_key = (
            delegation_key
            if delegation_key is not None
            else os.getenv("MAISTRO_DELEGATION_KEY", "")
        )
        self._service_principal = (
            service_principal
            if service_principal is not None
            else os.getenv("MAISTRO_SERVICE_PRINCIPAL", "conductor")
        ).strip()
        if not self._service_principal:
            raise ValueError("MAISTRO_SERVICE_PRINCIPAL must be non-empty")
        # Sync callers are threadpool routes; async callers never touch this.
        self._sync: httpx.Client | None = None
        self._sync_lock = threading.Lock()

    def _sync_client(self) -> httpx.Client:
        with self._sync_lock:
            if self._sync is None:
                self._sync = sync_client(timeout=30.0)
            return self._sync

    def _headers(self, *, user_id: str | None = None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        if user_id is not None:
            if not self._delegation_key:
                raise DelegationNotConfigured(
                    "MAISTRO_DELEGATION_KEY is required for originating-principal propagation"
                )
            headers[DELEGATION_HEADER] = sign_delegation_context(
                service_principal=self._service_principal,
                originating_principal=user_id,
                principal_kind="system" if user_id == SYSTEM_PRINCIPAL else "user",
                key=self._delegation_key,
            )
        # Correlation metadata, not authorization (#1063): forwards the
        # request id RequestIDMiddleware already validated/generated for
        # this request, so maistro-server's own RequestIDMiddleware adopts
        # the same id instead of allocating an unrelated one. Never signed,
        # unlike the Workspace-scope headers above — this cannot assert
        # scope, only let the two services' logs/Runs agree on one id.
        request_id = current_execution_context().request_id
        if request_id:
            headers[REQUEST_ID_HEADER] = request_id
        return headers

    async def submit(
        self, create: TaskCreate, *, user_id: str, workspace_id: str | None = None
    ) -> TaskRecord:
        effective_user_id = user_id or SYSTEM_PRINCIPAL
        if workspace_id is not None:
            if not workspace_id.strip():
                raise ValueError("workspace_id must be a non-empty string")
            if not self._workspace_scope_key:
                # A bare Workspace header would turn every ordinary API token
                # into a tenant selector. Keep the old fail-closed behavior
                # unless this deployment can prove the scope came from Hive.
                raise WorkspaceNotRoutable(WORKSPACE_NOT_ROUTABLE_DETAIL)
        headers = self._headers(user_id=effective_user_id)
        if workspace_id is not None:
            headers[WORKSPACE_ID_HEADER] = workspace_id
            headers[WORKSPACE_SCOPE_SIGNATURE_HEADER] = sign_workspace_scope(
                workspace_id, self._workspace_scope_key
            )
        async with shared_client(timeout=30.0) as client:
            r = await client.post(
                f"{self._base}/tasks",
                headers=headers,
                json=create.model_dump(mode="json"),
            )
            r.raise_for_status()
            body = r.json()
            task = TaskResponse.model_validate(body["task"])
            return TaskRecord(task)

    def get(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None:
        # The persistent sync client routes through the central SSRF guard
        # (ADR-102) while the signed delegation envelope preserves the
        # originating principal (#1057): neither concern replaces the other.
        r = self._sync_client().get(
            f"{self._base}/tasks/{task_id}", headers=self._headers(user_id=user_id)
        )
        return _task_or_none(r)

    async def get_async(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None:
        async with shared_client(timeout=30.0) as client:
            r = await client.get(
                f"{self._base}/tasks/{task_id}", headers=self._headers(user_id=user_id)
            )
            return _task_or_none(r)

    def list_tasks(self, *, user_id: str | None = None) -> list[TaskRecord]:
        r = self._sync_client().get(
            f"{self._base}/tasks",
            headers=self._headers(user_id=user_id),
            params={"limit": 200},
        )
        r.raise_for_status()
        body = r.json()
        items = [TaskResponse.model_validate(t) for t in body["items"]]
        return [TaskRecord(t) for t in items]

    async def cancel(self, task_id: str, *, user_id: str | None = None) -> bool:
        async with shared_client(timeout=30.0) as client:
            r = await client.delete(
                f"{self._base}/tasks/{task_id}", headers=self._headers(user_id=user_id)
            )
            if r.status_code == 404:
                return False
            if r.status_code == 400:
                return False
            r.raise_for_status()
            return bool(r.json().get("cancelled", False))

    async def iter_events(
        self, task_id: str, *, user_id: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        async with shared_client(timeout=30.0) as client:
            while True:
                r = await client.get(
                    f"{self._base}/tasks/{task_id}", headers=self._headers(user_id=user_id)
                )
                if r.status_code == 404:
                    return
                r.raise_for_status()
                rec = TaskRecord(TaskResponse.model_validate(r.json()))
                yield {
                    "id": rec.id,
                    "status": rec.mission_status,
                    "progress": rec.progress,
                    "current_step": rec.current_step,
                }
                if rec.mission_status in _TERMINAL:
                    return
                await asyncio.sleep(self._POLL_INTERVAL_S)

    async def stop(self) -> None:
        with self._sync_lock:
            client, self._sync = self._sync, None
        if client is not None:
            client.close()


def _task_or_none(r: httpx.Response) -> TaskRecord | None:
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return TaskRecord(TaskResponse.model_validate(r.json()))
