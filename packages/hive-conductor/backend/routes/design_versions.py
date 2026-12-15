"""Versioned Make artifacts over HTTP (SPEC-092826-a780, make-versions slice).

GET  /design/workspaces/{ws}/artifacts                         — lineages in the Workspace
POST /design/workspaces/{ws}/artifacts                         — create lineage (human v1)
GET  /design/workspaces/{ws}/artifacts/{lineage}/versions      — list versions
GET  /design/workspaces/{ws}/artifacts/{lineage}/versions/{v}  — one version + diff vs parent
POST /design/workspaces/{ws}/artifacts/{lineage}/edits         — record a manual edit
POST /design/workspaces/{ws}/artifacts/{lineage}/refinements   — agent output as a draft
POST /design/workspaces/{ws}/artifacts/{lineage}/versions/{v}/accept
POST /design/workspaces/{ws}/artifacts/{lineage}/versions/{v}/reject
POST /design/workspaces/{ws}/artifacts/{lineage}/versions/{v}/resolve — per-slide decisions

Mounted under `/v1/design`, which `scripts/check_enumerations.ROUTE_EXEMPT`
classifies as the daily account's own content-authoring surface: these are
authenticated-only at the middleware (no per-task elevation, which would gate
every save), and authorized here against the Workspace the lineage is bound
to — non-member 404 (no existence oracle), viewer 403 on writes.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import design_versions as dv
from services.workspace_authority import member_role

from maistro_design.types import DesignError
from maistro_design.versions import (
    ArtifactLockConflict,
    ArtifactVersionExistsError,
    ArtifactVersionNotFoundError,
    VersionStateError,
)
from routes.design import _get_org_id, _request_principal_id, _require_ready, _require_store

router = APIRouter(prefix="/design/workspaces/{workspace_id}/artifacts", tags=["design"])


class CreateLineageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    design_project_id: str = Field(min_length=1, max_length=64)
    editor: dv.EditorKind
    content: dict[str, Any]


class ManualEditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_version: int = Field(ge=1)
    content: dict[str, Any]


class SelectionRef(BaseModel):
    """Selection-as-context v0: the one slide the person had selected."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["slide"]
    address: dv.SlideAddress


class RefinementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_version: int = Field(ge=1)
    run_id: str = Field(min_length=1, max_length=128)
    #: The reply as the client received it. Optional when the Run recorded
    #: the whole answer (the recorded answer is then used verbatim).
    reply: str | None = Field(default=None, max_length=400_000)
    selection: SelectionRef | None = None


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted_addresses: list[str] = Field(default_factory=list, max_length=dv.MAX_SLIDES)


# ─── authorization + error mapping ────────────────────────────────────────────


async def _authorize(request: Request, workspace_id: str, *, write: bool) -> str:
    user_id = _request_principal_id(request)
    role = await member_role(user_id, workspace_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if write and role == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot change artifacts")
    return user_id


def _lineage(workspace_id: str, lineage_id: str) -> dict[str, Any]:
    record = dv.lineage_in_workspace(lineage_id, workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return record


def _scope(request: Request, record: dict[str, Any]) -> dict[str, str]:
    """The version-store scope: the binding's org, re-checked against the caller's."""
    org_id = _get_org_id(request)
    if record.get("org_id") != org_id:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {
        "org_id": org_id,
        "project_id": str(record["design_project_id"]),
        "lineage_id": str(record["lineage_id"]),
    }


def _service() -> Any:
    _require_ready()
    return dv.artifact_service(_require_store())


def _refuse(exc: Exception) -> HTTPException:
    if isinstance(exc, dv.DocumentRejected):
        return HTTPException(status_code=422, detail={"detail": str(exc), "flags": list(exc.flags)})
    if isinstance(exc, ArtifactLockConflict):
        return HTTPException(
            status_code=409,
            detail={
                "detail": str(exc),
                "conflicts": [{"lock_id": lock, "scope": scope} for lock, scope in exc.conflicts],
            },
        )
    if isinstance(exc, ArtifactVersionExistsError):
        return HTTPException(
            status_code=409, detail="The artifact changed since that version; reload it"
        )
    if isinstance(exc, ArtifactVersionNotFoundError):
        return HTTPException(status_code=404, detail="Version not found")
    if isinstance(exc, VersionStateError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, dv.AgentRunRefused):
        return HTTPException(status_code=exc.status, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


_REFUSED = (DesignError, dv.DocumentRejected, dv.AgentRunRefused)


async def _require_writable_tip(service: Any, scope: dict[str, str], parent_version: int) -> Any:
    """The tip, when `parent_version` is it and no agent draft awaits review."""
    tip = await service.tip(**scope)
    if tip is None:
        raise HTTPException(status_code=404, detail="Artifact has no versions")
    if dv.is_pending_agent_draft(tip):
        raise HTTPException(
            status_code=409,
            detail=f"Version {tip.version} is an agent suggestion awaiting review; resolve it first",
        )
    if tip.version != parent_version:
        raise HTTPException(
            status_code=409, detail="The artifact changed since that version; reload it"
        )
    return tip


# ─── reads ────────────────────────────────────────────────────────────────────


@router.get("")
async def list_artifacts(
    workspace_id: str, request: Request, design_project_id: str | None = None
) -> list[dict[str, Any]]:
    await _authorize(request, workspace_id, write=False)
    org_id = _get_org_id(request)
    return [
        row
        for row in dv.lineages_in_workspace(workspace_id, design_project_id=design_project_id)
        if row.get("org_id") == org_id
    ]


@router.get("/{lineage_id}/versions")
async def list_versions(workspace_id: str, lineage_id: str, request: Request) -> dict[str, Any]:
    await _authorize(request, workspace_id, write=False)
    record = _lineage(workspace_id, lineage_id)
    scope = _scope(request, record)
    versions = await _service().versions(**scope)
    return {
        "lineage": record,
        "versions": [dv.version_payload(version, record["editor"]) for version in versions],
    }


@router.get("/{lineage_id}/versions/{version}")
async def get_version(
    workspace_id: str, lineage_id: str, version: int, request: Request
) -> dict[str, Any]:
    await _authorize(request, workspace_id, write=False)
    record = _lineage(workspace_id, lineage_id)
    scope = _scope(request, record)
    service = _service()
    try:
        found = await service.get_version(**scope, version=version)
        parent = (
            await service.get_version(**scope, version=found.parent_version)
            if found.parent_version is not None
            else None
        )
    except _REFUSED as exc:
        raise _refuse(exc) from None
    payload = dv.version_payload(found, record["editor"])
    payload["diff"] = _diff(record["editor"], parent, found)
    return payload


def _diff(editor: dv.EditorKind, parent: Any, version: Any) -> list[dict[str, Any]] | None:
    try:
        after = dv.parse_document(editor, version.content)
        before = dv.parse_document(editor, parent.content) if parent is not None else None
    except dv.DocumentRejected:
        return None
    return dv.diff_documents(before, after)


# ─── writes ───────────────────────────────────────────────────────────────────


@router.post("", status_code=201)
async def create_artifact(
    workspace_id: str, body: CreateLineageBody, request: Request
) -> dict[str, Any]:
    user_id = await _authorize(request, workspace_id, write=True)
    service = _service()
    org_id = _get_org_id(request)
    if await _require_store().get(body.design_project_id, org_id=org_id) is None:
        raise HTTPException(status_code=404, detail="Design project not found")
    try:
        document, content = dv.checked_content(body.editor, body.content)
    except _REFUSED as exc:
        raise _refuse(exc) from None
    record = dv.bind_lineage(
        workspace_id=workspace_id,
        design_project_id=body.design_project_id,
        org_id=org_id,
        editor=body.editor,
        title=document.title,
        created_by=user_id,
    )
    try:
        version = await service.record_initial_edit(
            **_scope(request, record),
            author=user_id,
            content=content,
            format="json",
            title=document.title,
        )
    except _REFUSED as exc:
        dv.lineage_store.pop(record["lineage_id"], None)
        raise _refuse(exc) from None
    return {"lineage": record, "version": dv.version_payload(version, body.editor)}


@router.post("/{lineage_id}/edits", status_code=201)
async def record_edit(
    workspace_id: str, lineage_id: str, body: ManualEditBody, request: Request
) -> dict[str, Any]:
    user_id = await _authorize(request, workspace_id, write=True)
    record = _lineage(workspace_id, lineage_id)
    scope = _scope(request, record)
    service = _service()
    tip = await _require_writable_tip(service, scope, body.parent_version)
    try:
        document, content = dv.checked_content(record["editor"], body.content)
        before = _parsed_or_none(record["editor"], tip.content)
        version = await service.record_manual_edit(
            **scope,
            author=user_id,
            content=content,
            parent_version=tip.version,
            # Computed here, never client-declared: region locks bind the
            # addresses this edit actually changes.
            changed_addresses=dv.changed_addresses(before, document),
            title=document.title,
        )
    except _REFUSED as exc:
        raise _refuse(exc) from None
    return dv.version_payload(version, record["editor"])


def _parsed_or_none(editor: dv.EditorKind, content: str) -> Any:
    try:
        return dv.parse_document(editor, content)
    except dv.DocumentRejected:
        return None


@router.post("/{lineage_id}/refinements", status_code=201)
async def record_refinement(
    workspace_id: str, lineage_id: str, body: RefinementBody, request: Request
) -> dict[str, Any]:
    """Land an agent's reply as a DRAFT version for per-slide review.

    `CreativeArtifactService.record_refinement` takes a `DesignOutput` and no
    `changed_addresses`, so its lock check treats a refinement as touching
    everything: any region lock on the lineage refuses it (fail-closed). The
    changed addresses are computed here and returned for the review UI, not
    passed to the lock check.
    """
    user_id = await _authorize(request, workspace_id, write=True)
    record = _lineage(workspace_id, lineage_id)
    if record["editor"] != "deck":
        raise HTTPException(status_code=422, detail="Agent refinements are deck-only in v0")
    scope = _scope(request, record)
    service = _service()
    tip = await _require_writable_tip(service, scope, body.parent_version)
    from services.engine import get_engine

    try:
        reader = get_engine().run_reader
    except RuntimeError:
        reader = None
    try:
        reply, node_run_id, attempt_id = await dv.verified_agent_reply(
            reader, run_id=body.run_id, principal_id=user_id, reply=body.reply
        )
        parent_doc = dv.parse_document("deck", tip.content)
        assert isinstance(parent_doc, dv.DeckDocument)
        proposed = dv.apply_agent_reply(
            parent_doc,
            reply,
            selected_address=body.selection.address if body.selection else None,
        )
        dv.scan_document(proposed)
        version = await service.record_refinement(
            **scope,
            output=_agent_output(dv.serialize(proposed), body.run_id, node_run_id, attempt_id),
            parent_version=tip.version,
            title=proposed.title,
        )
    except _REFUSED as exc:
        raise _refuse(exc) from None
    payload = dv.version_payload(version, "deck")
    payload["diff"] = dv.diff_documents(parent_doc, proposed)
    payload["changed_addresses"] = list(dv.changed_addresses(parent_doc, proposed))
    return payload


def _agent_output(content: str, run_id: str, node_run_id: str, attempt_id: str) -> Any:
    from maistro_design.types import ArtifactKind, ArtifactNode, DesignOutput, OutputFormat

    return DesignOutput(
        root=ArtifactNode(
            key="root", kind=ArtifactKind.FILE, format=OutputFormat.JSON, value=content
        ),
        run_id=run_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id,
    )


async def _transition(
    request: Request, workspace_id: str, lineage_id: str, version: int, *, accept: bool
) -> dict[str, Any]:
    await _authorize(request, workspace_id, write=True)
    record = _lineage(workspace_id, lineage_id)
    scope = _scope(request, record)
    service = _service()
    try:
        current = await service.get_version(**scope, version=version)
        if current.state.value != "draft":
            raise HTTPException(
                status_code=409, detail=f"Version {version} is already {current.state.value}"
            )
        changed = (
            await service.accept(**scope, version=version)
            if accept
            else await service.reject(**scope, version=version)
        )
    except _REFUSED as exc:
        raise _refuse(exc) from None
    return dv.version_payload(changed, record["editor"])


@router.post("/{lineage_id}/versions/{version}/accept")
async def accept_version(
    workspace_id: str, lineage_id: str, version: int, request: Request
) -> dict[str, Any]:
    return await _transition(request, workspace_id, lineage_id, version, accept=True)


@router.post("/{lineage_id}/versions/{version}/reject")
async def reject_version(
    workspace_id: str, lineage_id: str, version: int, request: Request
) -> dict[str, Any]:
    return await _transition(request, workspace_id, lineage_id, version, accept=False)


@router.post("/{lineage_id}/versions/{version}/resolve")
async def resolve_version(
    workspace_id: str, lineage_id: str, version: int, body: ResolveBody, request: Request
) -> dict[str, Any]:
    """Per-address decisions on a pending agent draft, merged server-side.

    All changed addresses accepted → the draft is accepted. None → rejected.
    A mix → the merged deck (accepted rows from the draft, the rest from its
    parent) is recorded as the person's manual edit on top of the draft, and
    the draft is then rejected: it was not accepted as proposed.
    """
    user_id = await _authorize(request, workspace_id, write=True)
    record = _lineage(workspace_id, lineage_id)
    scope = _scope(request, record)
    service = _service()
    try:
        draft = await service.get_version(**scope, version=version)
        tip = await service.tip(**scope)
        if not dv.is_pending_agent_draft(draft) or tip is None or tip.version != version:
            raise HTTPException(
                status_code=409, detail="Only the pending agent suggestion can be resolved"
            )
        if draft.parent_version is None:
            raise HTTPException(
                status_code=409, detail="The suggestion has no parent to merge onto"
            )
        parent = await service.get_version(**scope, version=draft.parent_version)
        editor = record["editor"]
        parent_doc = dv.parse_document(editor, parent.content)
        draft_doc = dv.parse_document(editor, draft.content)
        changed = set(dv.changed_addresses(parent_doc, draft_doc))
        accepted = set(body.accepted_addresses) & changed
        if accepted == changed:
            return {
                "draft": dv.version_payload(await service.accept(**scope, version=version), editor),
                "merged": None,
            }
        if not accepted:
            return {
                "draft": dv.version_payload(await service.reject(**scope, version=version), editor),
                "merged": None,
            }
        merged_doc = dv.merge_decisions(parent_doc, draft_doc, accepted)
        dv.scan_document(merged_doc)
        merged = await service.record_manual_edit(
            **scope,
            author=user_id,
            content=dv.serialize(merged_doc),
            parent_version=version,
            changed_addresses=dv.changed_addresses(draft_doc, merged_doc),
            title=merged_doc.title,
        )
        rejected = await service.reject(**scope, version=version)
    except _REFUSED as exc:
        raise _refuse(exc) from None
    return {
        "draft": dv.version_payload(rejected, editor),
        "merged": dv.version_payload(merged, editor),
    }
