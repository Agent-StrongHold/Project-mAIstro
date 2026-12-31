"""Inbound A2A admission at the canonical Run boundary (#1194).

Cross-installation delegation is deferred (#3337). ``POST /a2a/tasks/create``
is unavailable so this process cannot admit a Run nobody executes. The
idempotency receipt lookup remains for keys claimed before that cutoff.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from maistro.a2a.delegation_context import DelegationContext
from maistro.projects.scope_store import ProjectScopeStore
from maistro.runs.store import RunStore
from maistro_server.api.auth import RequireAuth

router = APIRouter(prefix="/a2a", tags=["a2a"])

_run_store: RunStore | None = None
_project_store: ProjectScopeStore | None = None
_workspace_id = ""


class A2ATaskCreate(BaseModel):
    """The small transport envelope accepted from a trusted guest peer."""

    agent_id: str = Field(min_length=1)
    messages: list[dict[str, str]] = Field(default_factory=list)
    idempotency_key: str = Field(min_length=1)
    # The sending side's canonical caller/scope/Goal/Run binding (issue #959).
    # Optional for peers predating the field; when present it is validated and
    # recorded as provenance evidence. It is *not* authorization: this
    # Workspace's own configured scope and the authenticated peer principal
    # decide admission, exactly as before.
    delegation_context: DelegationContext | None = None


class A2ATaskCreated(BaseModel):
    task_id: str
    run_id: str
    status: str = "submitted"


def configure_a2a_admission(
    store: RunStore | None,
    project_store: ProjectScopeStore | None,
    *,
    workspace_id: str = "",
) -> None:
    """Install the same canonical stores used by the rest of the server."""
    global _run_store, _project_store, _workspace_id
    _run_store = store
    _project_store = project_store
    _workspace_id = workspace_id


def _stores() -> tuple[RunStore, ProjectScopeStore, str]:
    if _run_store is None or _project_store is None or not _workspace_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="A2A admission is not configured",
        )
    return _run_store, _project_store, _workspace_id


@router.post("/tasks/create", status_code=status.HTTP_202_ACCEPTED)
async def create_a2a_task(
    request: A2ATaskCreate,
    auth: RequireAuth,
) -> A2ATaskCreated:
    """Refuse inbound cross-installation delegation until v1.2 (#3337).

    Same-installation handoff runs as an ordinary child Run. Admitting a
    CREATED ``a2a_delegation`` Run here would leave work with no executor.
    """
    del auth
    # Keep the inbound envelope live: the schema still accepts a peer's
    # delegation context even while admission itself is unavailable.
    _ = request.delegation_context
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="cross-installation delegation is unavailable",
    )


@router.get("/tasks/by-idempotency-key/{idempotency_key}")
async def get_a2a_task_by_idempotency_key(
    idempotency_key: str,
    auth: RequireAuth,
) -> dict[str, str]:
    """Reconcile one admitted delegation without re-submitting it (#1194).

    The other half of transport idempotency: a dispatching worker that lost its
    lease after an ambiguous POST polls this endpoint with the same key and
    receives the original receipt. A key nobody claimed is a 404, so the
    caller can distinguish "never accepted" from "accepted, receipt lost".
    """
    store, _projects, _workspace_id = _stores()
    run = await store.find_run_by_effect(idempotency_key)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown idempotency key")
    # The receipt is the canonical Run id -- the same value the admitting POST
    # returned as `task_id`, so a reconciling caller resumes the original work.
    return {"task_id": run.run_id}


#: Vulture reference: FastAPI dispatches the handler through the
#: ``@router.post``/``@router.get`` decorators, which the static call graph
#: cannot see (the same framework-dispatch blindness ``maistro-core``'s
#: ``_vulture_whitelist`` documents for pydantic hooks). The tuple keeps the
#: live routes visible to the dead-code scanner without any runtime effect.
_A2A_ROUTE_HANDLERS = (create_a2a_task, get_a2a_task_by_idempotency_key)

# The handlers are this module's public surface: FastAPI registers them from
# the decorators, which static import scanning cannot see (the same statement
# every api module's __all__ makes -- see projects.py / workspace_access.py).
__all__ = [
    "A2ATaskCreate",
    "A2ATaskCreated",
    "configure_a2a_admission",
    "create_a2a_task",
    "get_a2a_task_by_idempotency_key",
    "router",
]
