"""Project-scoped interaction management routes (#2722 A9).

The read side is the interaction projection over canonical HITL state; the
write side is one idempotent reminder request. Settlement stays on the HITL
door (`answer_href`), reassignment on its canonical store seam
(`reassign_href`), cancellation on the HITL cancel door (`cancel_href`) —
this router deliberately exposes no competing lifecycle route.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from services.hitl_authorization import HITL_INSPECT, authorize_project, authorized_project_ids
from services.interactions import list_interactions, record_reminder
from services.request_principal import require_actor_id, require_principal
from services.workspace_authority import is_member

from routes.audit import log_audit
from routes.hitl import _request_user_id, _session_principal

router = APIRouter(tags=["interactions"])


async def _authorized_project_or_404(
    request: Request, workspace_id: str, project_id: str | None
) -> None:
    """Workspace membership plus Project `hitl.inspect` before any disclosure.

    Interactions carry in-flight execution payload of the same sensitivity as
    `/v1/hitl/pending`, so the read gate is the HITL walk's own authorization,
    resolved from canonical Workspace/Project state — a caller-supplied
    project_id is a selector, never a grant.
    """
    user_id = _request_user_id(request)
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    if project_id is not None:
        try:
            await authorize_project(
                principal_id=user_id,
                workspace_id=workspace_id,
                project_id=project_id,
                permission=HITL_INSPECT,
            )
        except Exception as exc:
            # Authorized-project resolution refuses silently for a foreign
            # Project; the route answers the same 404 the Workspace check does.
            raise HTTPException(status_code=404, detail="workspace not found") from exc


@router.get("/{workspace_id}/interactions")
async def get_workspace_interactions(
    workspace_id: str,
    request: Request,
    project_id: str | None = None,
    include_resolved: bool = True,
    limit: int = 100,
) -> dict[str, Any]:
    user_id = _request_user_id(request)
    if not require_principal(request).has_permission("dags.write"):
        raise HTTPException(
            status_code=403,
            detail="Permission 'dags.write' required. Elevate to proceed.",
        )
    await _authorized_project_or_404(request, workspace_id, project_id)
    if project_id is not None:
        # Authorized above: the walk narrows to the selected Project only.
        scopes: Sequence[str] = [project_id]
    else:
        # A selector, never a grant (#1110): without one, resolve this
        # principal's authorized Project set from canonical state before any
        # store query — the same resolution the HITL door applies — so a
        # Workspace-wide read cannot cross the per-Project disclosure
        # boundary.
        scopes = await authorized_project_ids(
            principal_id=user_id,
            workspace_id=workspace_id,
            permission=HITL_INSPECT,
        )
    body = await list_interactions(
        user_id,
        workspace_id,
        project_id,
        include_resolved=include_resolved,
        limit=limit,
        authorized_project_ids=scopes,
    )
    if body is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return body


@router.post("/{workspace_id}/interactions/{run_id}/{node_id}/remind")
async def remind_workspace_interaction(
    workspace_id: str,
    run_id: str,
    node_id: str,
    request: Request,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Request one reminder for a pending interaction (idempotent).

    Repeated requests inside the dedupe window return the same logical
    reminder with ``deduplicated`` true — the answer an idempotent client
    (and a double-clicked button) needs, without ever minting a second
    delivery or touching canonical pause state. A caller-supplied project_id
    is only ever a selector: without it, Project authorization falls back to
    the pause's canonical Project.
    """
    user_id = _request_user_id(request)
    if not require_principal(request).has_permission("dags.write"):
        raise HTTPException(
            status_code=403,
            detail="Permission 'dags.write' required. Elevate to proceed.",
        )
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    if project_id is not None:
        try:
            await authorize_project(
                principal_id=user_id,
                workspace_id=workspace_id,
                project_id=project_id,
                permission=HITL_INSPECT,
            )
        except Exception as exc:
            raise HTTPException(status_code=404, detail="workspace not found") from exc

    try:
        record = await record_reminder(
            workspace_id,
            project_id,
            run_id,
            node_id,
            actor=require_actor_id(request),
            principal_id=user_id,
        )
    except LookupError as exc:
        # Missing, foreign, settled, and machine-paused targets share one
        # refusal so this door cannot become an existence oracle.
        raise HTTPException(status_code=404, detail="interaction not found") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    log_audit(
        "interaction_remind",
        _session_principal(request),
        target=f"{run_id}/{node_id}",
        detail={
            "generation": record.get("generation"),
            "occurrences": record.get("occurrences"),
            "deduplicated": record.get("deduplicated"),
        },
    )
    return {
        "ok": True,
        "interaction_id": f"{run_id}/{node_id}",
        "generation": record.get("generation"),
        "occurrences": record.get("occurrences"),
        "deduplicated": record.get("deduplicated"),
        "last_at": record.get("last_at"),
    }
