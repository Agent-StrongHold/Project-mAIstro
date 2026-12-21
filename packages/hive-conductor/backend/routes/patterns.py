"""Workspace pattern import/export routes (#2866).

A thin HTTP adapter over `services.workspace_patterns` — the versioned
pattern-document contract and the BookMaker pattern as importable data. The
service owns every decision (schema validation, package/widget governance
through the module registry, composition persistence through
`services.home_layouts`, the canonical GraphTemplate store, the verified
byte-stable export); these routes only carry the caller's identity, the
Workspace membership check, and the service's typed refusals onto the wire.

The routes live under the already-declared `/v1/workspaces` prefix — the same
mount Home (#1048), Attention (#1049), Discovery and Goals (#65) use — rather
than minting a new `/v1/patterns` prefix the route-permission registry would
have to re-review. A pattern import installs regions into a Workspace's Home
composition, so it is a Workspace mutation: middleware resolves it through the
existing `POST /v1/workspaces` -> `workspaces.write` scope, and the route
additionally refuses read-only members, exactly like every other Home write.

Membership is the Workspace's own, fail closed (same contract as routes/home.py
and routes/goals.py): a caller who is not a member gets the same 404 a missing
Workspace gets, so the route is not an existence oracle. An import record is
scoped to the Workspace it was imported into — a record filed under another
Workspace is answered with the same 404 a missing record gets.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from services import workspace_patterns
from services.request_principal import require_actor_id
from services.workspace_authority import member_role, visible_view

router = APIRouter(tags=["patterns"])
logger = logging.getLogger("hive.patterns")


async def _require_member(request: Request, workspace_id: str) -> str:
    """The actor, after a membership check that cannot be skipped.

    Not a member and not a Workspace look identical from the outside: both are
    404, so the route is not an existence oracle for other people's Workspaces.
    """
    user_id = require_actor_id(request)
    if await visible_view(user_id, workspace_id) is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return user_id


async def _require_writer(request: Request, workspace_id: str) -> str:
    user_id = await _require_member(request, workspace_id)
    if await member_role(user_id, workspace_id) == "viewer":
        raise HTTPException(
            status_code=403, detail="read-only Workspace members cannot import patterns"
        )
    return user_id


class PatternImportBody(BaseModel):
    """The import request: one pattern document, verbatim, plus its target.

    `pattern` is the versioned document exactly as `data/patterns` authors it —
    the service parses and validates it against the governed schema; this body
    model only closes the envelope (`extra="forbid"`) so nothing outside the
    document contract rides along.
    """

    model_config = ConfigDict(extra="forbid")

    pattern: dict[str, Any]
    project_id: str | None = None


@router.post("/{workspace_id}/patterns/import")
async def import_pattern(
    workspace_id: str, request: Request, body: PatternImportBody
) -> dict[str, Any]:
    """Validate and install one pattern document into this Workspace.

    Every refusal the service makes is the issue's own vocabulary — unknown
    packages, incompatible host versions, unknown widget ids, a graph that is
    not a well-formed DAG over the canonical node types, a composition the
    layout store refuses — answered 422 with the service's reason verbatim.
    An install write failure answers the same way with the store's reason.
    This does not imply rollback of a separately filed template or of a
    transaction whose acknowledgment timed out.
    """
    user_id = await _require_writer(request, workspace_id)
    try:
        receipt = await workspace_patterns.import_pattern(
            body.pattern,
            workspace_id=workspace_id,
            project_id=body.project_id,
            actor=user_id,
        )
    except (
        ValidationError,
        workspace_patterns.UnknownPackage,
        workspace_patterns.IncompatibleHostVersion,
        workspace_patterns.UnknownWidget,
        workspace_patterns.PatternSchemaRejected,
        workspace_patterns.PatternCompositionRefused,
        workspace_patterns.PatternInstallFailed,
    ) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    logger.info(
        "pattern %s@%s imported into workspace %s by %s (revision %s)",
        receipt.pattern_id,
        receipt.pattern_version,
        workspace_id,
        user_id,
        receipt.layout_revision,
    )
    return receipt.model_dump(mode="json")


@router.get("/{workspace_id}/patterns")
async def list_pattern_imports(workspace_id: str, request: Request) -> list[dict[str, Any]]:
    """The import records filed under this Workspace, oldest pattern first."""
    await _require_member(request, workspace_id)
    return [
        record
        for record in workspace_patterns.list_records()
        if record.get("workspace_id") == workspace_id
    ]


@router.get("/{workspace_id}/patterns/{record_id}/export")
async def export_pattern(workspace_id: str, record_id: str, request: Request) -> Response:
    """The pattern's canonical bytes, after the service verified durable state.

    The bytes are emitted exactly as the service canonicalized them (sorted
    keys, fixed separators) — no re-serialization on the way out, so an
    export → import → export cycle stays byte-stable over HTTP too. Drift —
    durable layout/graph state that no longer matches the recorded import —
    refuses 409 rather than shipping a document the import would not
    reproduce.
    """
    await _require_member(request, workspace_id)
    try:
        record = workspace_patterns.get_record(record_id)
    except workspace_patterns.PatternRecordNotFound:
        raise HTTPException(status_code=404, detail="pattern import record not found") from None
    if record.get("workspace_id") != workspace_id:
        # A record filed under another Workspace does not exist here — the
        # same answer a missing record gets (no cross-Workspace oracle).
        raise HTTPException(status_code=404, detail="pattern import record not found") from None
    try:
        exported = await workspace_patterns.export_pattern(record_id)
    except workspace_patterns.PatternStateDrift as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(content=exported, media_type="application/json")
