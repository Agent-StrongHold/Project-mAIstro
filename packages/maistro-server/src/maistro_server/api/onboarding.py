"""Project onboarding create, scan, deploy, events, and webhook (H-49).

Records are scoped to the authenticated caller. A missing store is 503.
Scan refuses a private or loopback repository before any clone. Deploy stays
unavailable until a builder is configured. The external-build webhook has no
default token.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import os
import shutil
import tempfile
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from maistro.security.outbound import enforce_outbound_policy
from maistro.security.ssrf import SSRFBlockedError
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.onboarding")

router = APIRouter(prefix="/projects", tags=["onboarding"])

__all__ = [
    "configure_onboarding_door",
    "create_onboarding_project",
    "delete_onboarding_project",
    "deploy_onboarding_project",
    "external_build_webhook",
    "get_onboarding_project",
    "get_onboarding_scan",
    "list_onboarding_events",
    "list_onboarding_projects",
    "router",
    "scan_onboarding_project",
]

SCHEMA_VERSION = 1
_UPDATE_LOCK = threading.Lock()
_STATE_PATH: Path | None = None
_SCANNER: Any = None
_CALLBACK_TOKEN: str | None = None
_BUILDER_CONFIGURED = False
_LOAD_ERROR: str | None = None
_STATE: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "projects": {},
    "scans": {},
    "events": {},
}


class ProjectCreate(BaseModel):
    """One onboarding intake."""

    model_config = ConfigDict(extra="forbid")

    repo_url: str = Field(min_length=1, max_length=512)
    branch: str = Field(default="main", min_length=1, max_length=128)
    name: str | None = Field(default=None, max_length=128)
    dockerfile_path: str = Field(default="Dockerfile", min_length=1, max_length=256)

    @field_validator("repo_url")
    @classmethod
    def validate_repo_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"https", "http", "git"} or not parsed.netloc:
            raise ValueError("repo_url must be an http(s) or git URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("repo_url must not include credentials, query, or fragment")
        return value


class DeployTrigger(BaseModel):
    """One deploy request."""

    model_config = ConfigDict(extra="forbid")

    skip_scan: bool = False
    force: bool = False


class GitRepoScanner:
    """Clone a public repository and run the scanners that are installed."""

    async def scan(self, repo_url: str, branch: str) -> dict[str, Any]:
        workdir = Path(tempfile.mkdtemp(prefix="maistro-onboard-"))
        try:
            await _clone(repo_url, branch, workdir)
            return await _scan_dir(workdir)
        except Exception:
            logger.exception("onboarding repository scan failed")
            return _scan_failure()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


def configure_onboarding_door(
    *,
    path: Path | None,
    scanner: Any = None,
    callback_token: str | None = None,
    builder_configured: bool = False,
) -> None:
    """Bind the durable onboarding file, scanner, and webhook token."""
    global _STATE_PATH, _SCANNER, _CALLBACK_TOKEN, _BUILDER_CONFIGURED, _LOAD_ERROR, _STATE
    _STATE_PATH = path
    _SCANNER = scanner if scanner is not None else GitRepoScanner()
    _CALLBACK_TOKEN = callback_token
    _BUILDER_CONFIGURED = builder_configured
    _LOAD_ERROR = None
    _STATE = _empty_state()
    if path is not None and path.is_file():
        _reload(path)


def _empty_state() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "projects": {}, "scans": {}, "events": {}}


def _scan_failure() -> dict[str, Any]:
    """Record a scan failure without returning the exception text."""
    return {
        "status": "error",
        "findings": [],
        "summary": {"total": 0, "blocking": False},
        "error": "repository scan failed",
    }


def _reload(path: Path) -> None:
    global _STATE, _LOAD_ERROR
    if not path.is_file():
        _STATE = _empty_state()
        _LOAD_ERROR = None
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        _STATE = _decode(payload)
        _LOAD_ERROR = None
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("onboarding store could not be read: %s", exc)
        _STATE = _empty_state()
        _LOAD_ERROR = "onboarding store could not be read"


def _decode(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("onboarding store is not an object")
    version = payload.get("schema_version", 0)
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise ValueError("stored onboarding cannot be read at this schema version")
    projects = payload.get("projects", {})
    scans = payload.get("scans", {})
    events = payload.get("events", {})
    if (
        not isinstance(projects, dict)
        or not isinstance(scans, dict)
        or not isinstance(events, dict)
    ):
        raise ValueError("onboarding store collections are not objects")
    return {
        "schema_version": SCHEMA_VERSION,
        "projects": projects,
        "scans": scans,
        "events": events,
    }


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to change onboarding projects",
        )


def _configured_path() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Onboarding store is not configured",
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


@contextmanager
def _locked_store() -> Iterator[Path]:
    path = _configured_path()
    try:
        with _UPDATE_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            lock_path = path.with_name(path.name + ".lock")
            with lock_path.open("a+", encoding="utf-8") as handle:
                _lock_exclusive(handle)
                try:
                    _reload(path)
                    if _LOAD_ERROR is not None:
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=_LOAD_ERROR,
                        )
                    yield path
                finally:
                    _unlock_exclusive(handle)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="onboarding store is unavailable",
        ) from exc


def _persist(path: Path) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(_STATE, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)
    _reload(path)
    if _LOAD_ERROR is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="onboarding write was not confirmed",
        )


def _owned(project_id: str, user_id: str) -> dict[str, Any]:
    project = _STATE["projects"].get(project_id)
    if not isinstance(project, dict) or project.get("user_id") != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _append_event(project_id: str, event: str, data: dict[str, Any] | None = None) -> None:
    rows = _STATE["events"].setdefault(project_id, [])
    rows.append(
        {
            "event": event,
            "project_id": project_id,
            "data": data or {},
            "timestamp": datetime.now(UTC).isoformat(),
        }
    )


def _derive_name(repo_url: str) -> str:
    return repo_url.rstrip("/").split("/")[-1].removesuffix(".git")


async def _refuse_private_repo(repo_url: str) -> None:
    parsed = urlparse(repo_url)
    probe = repo_url if parsed.scheme in {"http", "https"} else f"https://{parsed.netloc}"
    try:
        await enforce_outbound_policy(probe)
    except SSRFBlockedError as exc:
        raise HTTPException(
            status_code=422,
            detail="repository URL is not allowed",
        ) from exc


_SCAN_TIMEOUT_S = 120
_FINDING_EXIT = {
    "bandit": {0, 1},
    "semgrep": {0, 1},
    "trivy": {0, 1},
}
_SEMGREP_SEVERITY = {
    "error": "high",
    "warning": "medium",
    "info": "info",
}


async def _communicate(proc: asyncio.subprocess.Process, timeout: float) -> tuple[bytes, bytes]:
    """Read a child process and reap it if the wait is cancelled or times out."""
    try:
        return await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise


async def _clone(repo_url: str, branch: str, workdir: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-c",
        "http.followRedirects=false",
        "clone",
        "--depth",
        "1",
        "--branch",
        branch,
        repo_url,
        str(workdir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await _communicate(proc, _SCAN_TIMEOUT_S)
    if proc.returncode != 0:
        raise RuntimeError(f"git clone failed: {stderr.decode()[:500]}")


async def _scan_dir(workdir: Path) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    ran = False
    for tool, args in (
        ("bandit", ["bandit", "-r", str(workdir), "-f", "json", "-q"]),
        ("semgrep", ["semgrep", "--config", "auto", "--json", "--quiet", str(workdir)]),
        ("trivy", ["trivy", "fs", "--format", "json", "--quiet", str(workdir)]),
    ):
        if shutil.which(args[0]) is None:
            continue
        ran = True
        findings.extend(await _run_tool(tool, args, workdir))
    if not ran:
        return {
            "status": "error",
            "findings": [],
            "summary": {"total": 0, "blocking": False},
            "error": "no repository scanner is installed",
        }
    summary = _summarize(findings)
    return {"status": "passed", "findings": findings, "summary": summary}


async def _scanner_document(tool: str, args: list[str]) -> dict[str, Any] | None:
    """Run one scanner and return its JSON object, or None for a clean empty report."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await _communicate(proc, _SCAN_TIMEOUT_S)
    if proc.returncode not in _FINDING_EXIT.get(tool, {0}):
        detail = stderr.decode(errors="replace")[:500] or "scanner produced no diagnostic output"
        raise RuntimeError(f"{tool} failed with exit {proc.returncode}: {detail}")
    if not stdout.strip():
        if proc.returncode == 0:
            return None
        raise RuntimeError(f"{tool} failed with exit {proc.returncode} and no JSON output")
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{tool} returned malformed JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{tool} returned a non-object JSON document")
    return data


def _bandit_findings(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "tool": "bandit",
            "severity": str(row.get("issue_severity", "medium")).lower(),
            "file": str(row.get("filename", "")),
            "line": row.get("line_number"),
            "rule_id": row.get("test_id", ""),
            "message": row.get("issue_text", ""),
        }
        for row in data.get("results", [])
    ]


def _semgrep_findings(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "tool": "semgrep",
            "severity": _semgrep_severity(row.get("extra", {}).get("severity", "medium")),
            "file": str(row.get("path", "")),
            "line": row.get("start", {}).get("line"),
            "rule_id": row.get("check_id", ""),
            "message": row.get("extra", {}).get("message", ""),
        }
        for row in data.get("results", [])
    ]


def _trivy_findings(data: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for result in data.get("Results", []):
        for vuln in result.get("Vulnerabilities", []):
            findings.append(
                {
                    "tool": "trivy",
                    "severity": str(vuln.get("Severity", "MEDIUM")).lower(),
                    "file": result.get("Target", "Dockerfile"),
                    "line": None,
                    "rule_id": vuln.get("VulnerabilityID", ""),
                    "message": vuln.get("Title", ""),
                }
            )
    return findings


async def _run_tool(tool: str, args: list[str], workdir: Path) -> list[dict[str, Any]]:
    del workdir
    data = await _scanner_document(tool, args)
    if data is None:
        return []
    parsers = {
        "bandit": _bandit_findings,
        "semgrep": _semgrep_findings,
        "trivy": _trivy_findings,
    }
    parser = parsers.get(tool)
    if parser is None:
        raise RuntimeError(f"unknown scanner {tool}")
    return parser(data)


def _semgrep_severity(value: object) -> str:
    """Map Semgrep's ERROR/WARNING/INFO vocabulary onto the scan summary buckets."""
    raw = str(value).lower()
    return _SEMGREP_SEVERITY.get(raw, raw)


def _summarize(findings: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    for finding in findings:
        severity = str(finding.get("severity", "info"))
        if severity in counts:
            counts[severity] += 1
    return {
        "total": sum(counts.values()),
        **counts,
        "blocking": counts["critical"] > 0 or counts["high"] > 0,
    }


@router.post("/webhooks/external-build")
async def external_build_webhook(request: Request) -> dict[str, bool]:
    """Accept an external build callback when a token is configured."""
    if not _CALLBACK_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="external build callback is not configured",
        )
    auth = request.headers.get("Authorization", "")
    if auth != f"Bearer {_CALLBACK_TOKEN}":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid callback token"
        )
    payload = await request.json()
    job_id = str(payload.get("id", ""))
    state = str(payload.get("state", ""))
    with _locked_store() as path:
        for project_id, project in _STATE["projects"].items():
            if project.get("build_job_id") != job_id:
                continue
            if state == "FAILED":
                project["status"] = "build_failed"
                _append_event(project_id, "build_failed")
            elif state == "COMPLETED":
                project["status"] = "build_complete"
                _append_event(project_id, "build_complete")
            _persist(path)
            break
    return {"ok": True}


@router.post("", status_code=201)
def create_onboarding_project(body: ProjectCreate, auth: RequireAuth) -> dict[str, Any]:
    """Create one onboarding project for the caller."""
    principal = _require_principal(auth)
    _require_admin(principal)
    ProjectCreate.validate_repo_url(body.repo_url)
    with _locked_store() as path:
        project = {
            "id": str(uuid.uuid4()),
            "user_id": principal.user_id,
            "name": body.name or _derive_name(body.repo_url),
            "repo_url": body.repo_url,
            "branch": body.branch,
            "dockerfile_path": body.dockerfile_path,
            "status": "created",
        }
        _STATE["projects"][project["id"]] = project
        _append_event(project["id"], "created")
        _persist(path)
        return dict(project)


@router.get("")
def list_onboarding_projects(auth: RequireAuth) -> list[dict[str, Any]]:
    """List the caller's onboarding projects."""
    principal = _require_principal(auth)
    with _locked_store():
        return [
            dict(project)
            for project in _STATE["projects"].values()
            if project.get("user_id") == principal.user_id
        ]


@router.get("/{project_id}")
def get_onboarding_project(project_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Read one onboarding project owned by the caller."""
    principal = _require_principal(auth)
    with _locked_store():
        return dict(_owned(project_id, principal.user_id))


@router.delete("/{project_id}", status_code=204)
def delete_onboarding_project(project_id: str, auth: RequireAuth) -> None:
    """Delete one onboarding project owned by the caller."""
    principal = _require_principal(auth)
    _require_admin(principal)
    with _locked_store() as path:
        _owned(project_id, principal.user_id)
        _STATE["projects"].pop(project_id, None)
        _STATE["scans"].pop(project_id, None)
        _STATE["events"].pop(project_id, None)
        _persist(path)


@router.post("/{project_id}/scan")
async def scan_onboarding_project(project_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Scan the project's repository and record the result."""
    principal = _require_principal(auth)
    _require_admin(principal)
    with _locked_store():
        project = dict(_owned(project_id, principal.user_id))
    await _refuse_private_repo(project["repo_url"])
    scanner = _SCANNER or GitRepoScanner()
    try:
        result = await scanner.scan(project["repo_url"], project["branch"])
    except Exception:
        logger.exception("onboarding repository scan failed")
        result = _scan_failure()
    status_value = "error" if result.get("error") or result.get("status") == "error" else "passed"
    scan = {
        "id": str(uuid.uuid4()),
        "project_id": project_id,
        "status": status_value,
        "findings": result.get("findings", []),
        "summary": result.get("summary", {"total": 0, "blocking": False}),
        "error": result.get("error"),
        "completed_at": datetime.now(UTC).isoformat(),
    }
    with _locked_store() as path:
        owned = _owned(project_id, principal.user_id)
        _STATE["scans"][project_id] = scan
        owned["status"] = "scan_failed" if status_value == "error" else "scan_passed"
        _append_event(project_id, "scan_complete", {"status": owned["status"]})
        _persist(path)
    return scan


@router.get("/{project_id}/scan")
def get_onboarding_scan(project_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Read the latest scan for one owned project."""
    principal = _require_principal(auth)
    with _locked_store():
        _owned(project_id, principal.user_id)
        scan = _STATE["scans"].get(project_id)
        if not isinstance(scan, dict):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No scan results")
        return dict(scan)


@router.post("/{project_id}/deploy", status_code=202)
def deploy_onboarding_project(
    project_id: str, body: DeployTrigger, auth: RequireAuth
) -> dict[str, Any]:
    """Refuse deploy until a builder is configured. A blocking scan stays refused."""
    principal = _require_principal(auth)
    _require_admin(principal)
    with _locked_store():
        _owned(project_id, principal.user_id)
        scan = _STATE["scans"].get(project_id)
        summary = scan.get("summary") if isinstance(scan, dict) else None
        if (
            not body.skip_scan
            and isinstance(summary, dict)
            and summary.get("blocking")
            and not body.force
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="blocking: scan has critical/high findings. Use force=True to override.",
            )
        if not _BUILDER_CONFIGURED:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="deploy builder is not configured",
            )
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="deploy builder is not configured",
    )


@router.get("/{project_id}/events")
def list_onboarding_events(project_id: str, auth: RequireAuth) -> list[dict[str, Any]]:
    """Read recorded onboarding events for one owned project."""
    principal = _require_principal(auth)
    with _locked_store():
        _owned(project_id, principal.user_id)
        rows = _STATE["events"].get(project_id, [])
        return [dict(row) for row in rows if isinstance(row, dict)]


def production_callback_token() -> str | None:
    """Return the configured callback token, or None when unset."""
    token = os.environ.get("EXTERNAL_BUILD_CALLBACK_TOKEN", "").strip()
    return token or None
