"""Skill records on maistro-server (H-35).

Create, read, update, delete, scan, forge, and toggle skill records. Every
write runs ``maistro.skills.parser.security_scan`` over the stored text.
Records persist under ``MAISTRO_DATA_DIR``. These CRUD records are a
content-scanned product store. They are not catalog admissions and they do
not go through the import pipeline.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.skills.parser import SKILL_SECURITY_SCAN_VERSION, security_scan
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.skills")

router = APIRouter(prefix="/skills", tags=["skills"])

_STATE_PATH: Path | None = None
_SKILLS: dict[str, SkillRecord] = {}
_UPDATE_LOCK = asyncio.Lock()


class SkillRecord(BaseModel):
    """One stored skill record."""

    id: str
    name: str
    description: str = ""
    version: str = "1.0.0"
    category: str = "general"
    author: str = "maistro"
    enabled: bool = True
    parameters: list[dict[str, Any]] = Field(default_factory=list)


class CreateSkillBody(BaseModel):
    """Fields accepted when a skill is created."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    version: str = "1.0.0"
    category: str = "general"
    author: str = "maistro"
    parameters: list[dict[str, Any]] = Field(default_factory=list)


class UpdateSkillBody(BaseModel):
    """Partial skill update. Omitted fields stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    version: str | None = None
    category: str | None = None
    author: str | None = None
    parameters: list[dict[str, Any]] | None = None
    enabled: bool | None = None


class ScanSkillsBody(BaseModel):
    """Optional ad-hoc scan payload. Omitted content scans stored skills."""

    model_config = ConfigDict(extra="forbid")

    content: str | None = None


class ForgeSkillBody(BaseModel):
    """Description used to forge a generated skill record."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1)


def configure_skill_store(path: Path | None) -> None:
    """Bind the durable skill file and load any records already stored there."""
    global _STATE_PATH
    _STATE_PATH = path
    _SKILLS.clear()
    if path is None or not path.is_file():
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("skill store could not be read: %s", exc)
        return
    rows = payload.get("skills") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        logger.warning("skill store is not a list of skills")
        return
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            record = SkillRecord.model_validate(row)
            _SKILLS[record.id] = record


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(auth: Principal) -> None:
    if not auth.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to change skills",
        )


def _decoded_text(value: Any) -> str:
    """Flatten stored values so the scanner sees the original characters."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        parts: list[str] = []
        for key, item in value.items():
            parts.append(_decoded_text(key))
            parts.append(_decoded_text(item))
        return "\n".join(parts)
    if isinstance(value, list):
        return "\n".join(_decoded_text(item) for item in value)
    return str(value)


def _skill_text(name: str, description: str, parameters: list[dict[str, Any]]) -> str:
    return "\n".join([name, description, _decoded_text(parameters)])


def _reject_if_unsafe(name: str, description: str, parameters: list[dict[str, Any]]) -> None:
    safe, findings = security_scan(_skill_text(name, description, parameters), raw=True)
    if safe:
        return
    critical = [item for item in findings if item.startswith("CRITICAL:")]
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"skill content failed security scan: {', '.join(critical)}",
    )


def _persist() -> None:
    path = _STATE_PATH
    if path is None:
        raise OSError("skill store path is not configured")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "skills": [
            record.model_dump() for record in sorted(_SKILLS.values(), key=lambda item: item.id)
        ]
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _commit(previous: dict[str, SkillRecord]) -> None:
    try:
        _persist()
    except Exception:
        _SKILLS.clear()
        _SKILLS.update(previous)
        raise


def _get(skill_id: str) -> SkillRecord:
    record = _SKILLS.get(skill_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="skill not found")
    return record


def _scan_provenance(*, target_kind: str, scanned_values: int) -> dict[str, Any]:
    return {
        "scanner": {
            "name": "skills-security-scan",
            "policy_version": SKILL_SECURITY_SCAN_VERSION,
        },
        "target": {"kind": target_kind, "id": None},
        "scanned_at": datetime.now(UTC).isoformat(),
        "scanned_values": scanned_values,
    }


@router.get("")
async def list_skill_records(auth: RequireAuth) -> list[SkillRecord]:
    """List stored skill records."""
    _require_principal(auth)
    return sorted(_SKILLS.values(), key=lambda item: item.id)


@router.post("/scan")
async def scan_skills(auth: RequireAuth, body: ScanSkillsBody | None = None) -> dict[str, Any]:
    """Scan one ad-hoc payload, or every stored skill, with the content scanner."""
    principal = _require_principal(auth)
    _require_admin(principal)
    findings: list[dict[str, Any]] = []
    if body is not None and body.content is not None:
        safe, issues = security_scan(body.content, raw=True)
        if not safe or issues:
            findings.append({"skill_id": None, "skill_name": None, "issues": issues})
        return {
            "findings": findings,
            "status": "clean" if not findings else "flagged",
            "scanned": 1,
            "scan": "content_only",
            **_scan_provenance(target_kind="adhoc_skill_content", scanned_values=1),
        }
    scanned = list(_SKILLS.values())
    for skill in scanned:
        safe, issues = security_scan(
            _skill_text(skill.name, skill.description, skill.parameters),
            raw=True,
        )
        if not safe or issues:
            findings.append({"skill_id": skill.id, "skill_name": skill.name, "issues": issues})
    return {
        "findings": findings,
        "status": "clean" if not findings else "flagged",
        "scanned": len(scanned),
        "scan": "content_only",
        **_scan_provenance(target_kind="stored_skills", scanned_values=len(scanned)),
    }


@router.post("/forge", status_code=status.HTTP_201_CREATED)
async def forge_skill(body: ForgeSkillBody, auth: RequireAuth) -> SkillRecord:
    """Store a generated skill record from a description."""
    principal = _require_principal(auth)
    _require_admin(principal)
    skill_id = str(uuid4())
    name = f"forge-{skill_id[:8]}"
    _reject_if_unsafe(name, body.description, [])
    record = SkillRecord(
        id=skill_id,
        name=name,
        description=body.description,
        version="0.1.0",
        category="generated",
        author="forge",
    )
    async with _UPDATE_LOCK:
        previous = dict(_SKILLS)
        _SKILLS[skill_id] = record
        _commit(previous)
    return record


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_skill(body: CreateSkillBody, auth: RequireAuth) -> SkillRecord:
    """Create a skill record after the content scan accepts it."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _reject_if_unsafe(body.name, body.description, body.parameters)
    record = SkillRecord(id=str(uuid4()), **body.model_dump())
    async with _UPDATE_LOCK:
        previous = dict(_SKILLS)
        _SKILLS[record.id] = record
        _commit(previous)
    return record


@router.get("/{skill_id}")
async def get_skill(skill_id: str, auth: RequireAuth) -> SkillRecord:
    """Return one stored skill record."""
    _require_principal(auth)
    return _get(skill_id)


@router.put("/{skill_id}")
async def update_skill(skill_id: str, body: UpdateSkillBody, auth: RequireAuth) -> SkillRecord:
    """Update a skill record and scan the resulting stored text."""
    principal = _require_principal(auth)
    _require_admin(principal)
    current = _get(skill_id)
    updated = current.model_copy(update=body.model_dump(exclude_none=True))
    _reject_if_unsafe(updated.name, updated.description, updated.parameters)
    async with _UPDATE_LOCK:
        previous = dict(_SKILLS)
        _SKILLS[skill_id] = updated
        _commit(previous)
    return updated


@router.delete("/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(skill_id: str, auth: RequireAuth) -> None:
    """Delete a stored skill record."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _get(skill_id)
    async with _UPDATE_LOCK:
        previous = dict(_SKILLS)
        del _SKILLS[skill_id]
        _commit(previous)


@router.patch("/{skill_id}/toggle")
async def toggle_skill(skill_id: str, auth: RequireAuth) -> SkillRecord:
    """Flip a stored skill's enabled flag."""
    principal = _require_principal(auth)
    _require_admin(principal)
    current = _get(skill_id)
    updated = current.model_copy(update={"enabled": not current.enabled})
    async with _UPDATE_LOCK:
        previous = dict(_SKILLS)
        _SKILLS[skill_id] = updated
        _commit(previous)
    return updated
