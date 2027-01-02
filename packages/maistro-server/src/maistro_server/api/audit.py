"""Durable audit read, export, retention, and append on maistro-server (H-44).

The door reads and writes the bound canonical audit log. It does not keep a
second corpus. Decision audit is administrator-only. An append is stamped
with the authenticated principal and is acknowledged only after the store
returns that row.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from maistro.persistence.audit_pages import MAX_PAGE_SIZE
from maistro.types.security import AuditEntry
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.audit")

router = APIRouter(prefix="/audit", tags=["audit"])
settings_router = APIRouter(prefix="/settings", tags=["settings"])

__all__ = [
    "append_audit_entry",
    "audit_retention",
    "configure_audit_door",
    "export_audit_entries",
    "list_audit_entries",
    "list_settings_audit",
    "router",
    "settings_router",
]

DEFAULT_PAGE_SIZE = 50
EXPORT_MAX_ENTRIES = 10_000
APPEND_CONFIRM_PAGES = 5
SETTINGS_BOUNDARIES = (
    "profile_preference_set",
    "settings_patch",
    "settings_reload",
    "settings_update",
)

_AUDIT_LOG: Any = None


class AppendAuditBody(BaseModel):
    """One operator-appended audit row. The actor comes from the principal."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=1, max_length=128)
    boundary: str = Field(default="operator", min_length=1, max_length=128)
    detail: str = Field(default="", max_length=2000)
    verdict: Literal["allowed", "denied"] = "allowed"


def configure_audit_door(audit_log: Any) -> None:
    """Bind the canonical audit log the server already wired."""
    global _AUDIT_LOG
    _AUDIT_LOG = audit_log


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to read or append the audit log",
        )


def _require_log() -> Any:
    if _AUDIT_LOG is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Audit store is not configured",
        )
    return _AUDIT_LOG


def _durable(audit_log: Any) -> bool:
    return callable(getattr(audit_log, "ensure_schema", None))


def _integrity(entry: AuditEntry) -> dict[str, str] | None:
    proof = entry.integrity
    if proof is None:
        return None
    return {
        "key_id": proof.key_id,
        "algorithm": proof.algorithm,
        "signature": proof.signature,
        "public_key": proof.public_key,
    }


def _project(row_id: int, entry: AuditEntry) -> dict[str, Any]:
    """Return the stored row, including the evidence a verifier needs."""
    return {
        "id": row_id,
        "timestamp": entry.timestamp.isoformat(),
        "boundary": entry.boundary,
        "user_id": entry.user_id,
        "org_id": entry.org_id,
        "team_id": entry.team_id,
        "agent_id": entry.agent_id,
        "tool_name": entry.tool_name,
        "action": entry.action,
        "principal_id": entry.principal_id,
        "verdict": entry.verdict,
        "detail": entry.detail,
        "trace_id": entry.trace_id,
        "request_id": entry.request_id,
        "policy_snapshot": entry.policy_snapshot,
        "payload": entry.payload,
        "inputs_hash": entry.inputs_hash,
        "violations": [asdict(item) for item in entry.violations],
        "signature": entry.signature,
        "signing_key_id": entry.signing_key_id,
        "proof_type": entry.proof_type,
        "integrity": _integrity(entry),
    }


async def _page(
    *,
    limit: int,
    cursor: str | None,
    boundary: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    audit_log = _require_log()
    size = max(1, min(limit, MAX_PAGE_SIZE))
    try:
        page = await audit_log.get_page(
            limit=size,
            cursor=cursor,
            boundary=boundary,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        "entries": [_project(row_id, entry) for row_id, entry in page.records],
        "next_cursor": page.next_cursor,
        "limit": size,
    }


@router.get("")
async def list_audit_entries(
    auth: RequireAuth,
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    cursor: str | None = None,
    boundary: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Read one bounded page of the canonical audit log."""
    principal = _require_principal(auth)
    _require_admin(principal)
    return await _page(limit=limit, cursor=cursor, boundary=boundary, user_id=user_id)


@router.get("/export")
async def export_audit_entries(
    auth: RequireAuth,
    boundary: str | None = None,
    user_id: str | None = None,
) -> StreamingResponse:
    """Stream the audit log as NDJSON without loading the whole corpus."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_log()

    async def generate() -> AsyncIterator[str]:
        cursor = None
        emitted = 0
        while emitted < EXPORT_MAX_ENTRIES:
            page = await _page(
                limit=min(MAX_PAGE_SIZE, EXPORT_MAX_ENTRIES - emitted),
                cursor=cursor,
                boundary=boundary,
                user_id=user_id,
            )
            for entry in page["entries"]:
                yield json.dumps(entry) + "\n"
            emitted += len(page["entries"])
            if not page["entries"] or page["next_cursor"] is None:
                return
            cursor = page["next_cursor"]

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="audit-log.ndjson"'},
    )


@router.get("/retention")
async def audit_retention(auth: RequireAuth) -> dict[str, Any]:
    """Name the audit read bounds and whether the bound store survives restart."""
    principal = _require_principal(auth)
    _require_admin(principal)
    audit_log = _require_log()
    return {
        "ordering": "timestamp DESC, id DESC",
        "default_page_size": DEFAULT_PAGE_SIZE,
        "max_page_size": MAX_PAGE_SIZE,
        "export_max_entries": EXPORT_MAX_ENTRIES,
        "corpus_purge": "none",
        "durable": _durable(audit_log),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def append_audit_entry(body: AppendAuditBody, auth: RequireAuth) -> dict[str, Any]:
    """Append one row stamped with the caller. A failed write is 503."""
    principal = _require_principal(auth)
    _require_admin(principal)
    audit_log = _require_log()
    request_id = uuid4().hex
    entry = AuditEntry(
        boundary=body.boundary,
        user_id=principal.user_id,
        principal_id=principal.user_id,
        action=body.action,
        detail=body.detail,
        verdict=body.verdict,
        request_id=request_id,
    )
    try:
        await audit_log.log(entry)
        stored = await _confirmed_append(audit_log, body.boundary, principal.user_id, request_id)
    except Exception as exc:
        logger.warning("audit append failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="audit entry was not persisted",
        ) from exc
    if stored is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="audit entry was not persisted",
        )
    return stored


async def _confirmed_append(
    audit_log: Any, boundary: str, user_id: str, request_id: str
) -> dict[str, Any] | None:
    """Find the row this append wrote. A newer sibling row is not confirmation."""
    cursor = None
    for _ in range(APPEND_CONFIRM_PAGES):
        page = await audit_log.get_page(
            limit=MAX_PAGE_SIZE,
            cursor=cursor,
            boundary=boundary,
            user_id=user_id,
        )
        for row_id, stored in page.records:
            if stored.request_id == request_id:
                return _project(row_id, stored)
        if not page.records or page.next_cursor is None:
            return None
        cursor = page.next_cursor
    return None


@settings_router.get("/audit")
async def list_settings_audit(
    auth: RequireAuth,
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[dict[str, Any]]:
    """Read settings-change rows from the same canonical audit log."""
    principal = _require_principal(auth)
    _require_admin(principal)
    collected: list[dict[str, Any]] = []
    for boundary in SETTINGS_BOUNDARIES:
        collected.extend(await _boundary_rows(boundary, limit))
    collected.sort(key=lambda row: (row["timestamp"], row["id"]), reverse=True)
    return collected[:limit]


async def _boundary_rows(boundary: str, limit: int) -> list[dict[str, Any]]:
    """Page one settings boundary without reading the rest of the corpus."""
    collected: list[dict[str, Any]] = []
    cursor = None
    while len(collected) < limit:
        page = await _page(
            limit=min(MAX_PAGE_SIZE, limit - len(collected)),
            cursor=cursor,
            boundary=boundary,
        )
        collected.extend(page["entries"])
        if not page["entries"] or page["next_cursor"] is None:
            break
        cursor = page["next_cursor"]
    return collected
