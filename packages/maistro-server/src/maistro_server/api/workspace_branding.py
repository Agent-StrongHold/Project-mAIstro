"""Workspace branding policy on maistro-server (H-07).

A member reads the resolved branding policy for a Workspace. Only an owner
may declare a posture. The answer comes from ``maistro.branding``: the mode
decides the platform mark, a restricted surface never promotes, and a
declaration the contract refuses is a 422. A stored declaration the running
contract can no longer read resolves to the standard posture.

Declarations persist under ``MAISTRO_DATA_DIR``. A storage failure is 503.
An outsider gets the same 404 a missing Workspace gets. Persona templates,
themes, and tool bindings are not part of this door.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from maistro.branding.policy import (
    BrandingPolicyError,
    default_policy,
    resolve_tenant_branding_policy,
    validate_tenant_branding_declaration,
)
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

logger = logging.getLogger("maistro_server.workspace_branding")

router = APIRouter(prefix="/{workspace_id}/branding", tags=["branding"])

__all__ = [
    "configure_workspace_branding",
    "declare_workspace_branding",
    "read_workspace_branding",
    "router",
]

_STATE_PATH: Path | None = None
_LOAD_ERROR: str | None = None
_LOCK = threading.Lock()

Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


class BrandingDeclarationBody(BaseModel):
    """A branding posture the owner asked the server to resolve."""

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(min_length=1, max_length=32)
    display_name: str | None = Field(default=None, max_length=120)
    logo_url: str | None = Field(default=None, max_length=2048)
    adoption_offers_enabled: bool | None = None


def configure_workspace_branding(path: Path | None) -> None:
    """Bind the durable branding file. ``None`` leaves the door unconfigured."""
    global _STATE_PATH, _LOAD_ERROR
    _STATE_PATH = path
    _LOAD_ERROR = None
    if path is None:
        return
    try:
        _read_store(path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        _LOAD_ERROR = "branding store is unreadable"
        logger.warning("branding store could not be read: %s", exc)


def _require_store() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding store is not configured",
        )
    if _LOAD_ERROR is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_LOAD_ERROR,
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


def _empty_store() -> dict[str, Any]:
    return {"declarations": {}}


def _declaration_map(raw: object) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("branding store declarations is not an object")
    parsed: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key or not isinstance(value, dict):
            raise ValueError("branding store declaration is invalid")
        parsed[key] = value
    return parsed


def _read_store(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _empty_store()
    if not path.is_file():
        raise ValueError("branding store path is not a file")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("branding store is not an object")
    return {"declarations": _declaration_map(payload.get("declarations"))}


def _write_store(path: Path, store: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    if _read_store(path) != store:
        raise OSError("branding store did not read back the written records")


def _store_unavailable(exc: Exception) -> HTTPException:
    logger.exception("branding store is unavailable")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Branding store is unreadable",
    )


@contextmanager
def _locked_store() -> Iterator[tuple[Path, dict[str, Any]]]:
    path = _require_store()
    lock_path = path.with_suffix(path.suffix + ".lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, lock_path.open("a+", encoding="utf-8") as handle:
            _lock_exclusive(handle)
            try:
                try:
                    records = _read_store(path)
                except (OSError, json.JSONDecodeError, ValueError) as exc:
                    raise _store_unavailable(exc) from exc
                yield path, records
            finally:
                _unlock_exclusive(handle)
    except HTTPException:
        raise
    except OSError as exc:
        raise _store_unavailable(exc) from exc


def _save(path: Path, store: dict[str, Any]) -> None:
    try:
        _write_store(path, store)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.exception("branding store write failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Branding store could not confirm the write",
        ) from exc


def _policy_view(policy: Any) -> dict[str, Any]:
    return {
        "workspace_id": policy.tenant_id,
        "mode": policy.mode.value,
        "tenant_display_name": policy.tenant_display_name,
        "logo_url": policy.logo_url,
        "shows_platform_mark": policy.shows_platform_mark,
        "adoption_offers_allowed": policy.adoption_offers_allowed,
        "promotion_on_restricted_surface": policy.allows_promotion_on_restricted_surface,
    }


def _resolve(workspace_id: str, name: str, declaration: dict[str, Any] | None) -> Any:
    try:
        return resolve_tenant_branding_policy(
            tenant_id=workspace_id,
            tenant_display_name=name,
            declaration=declaration,
        )
    except BrandingPolicyError as exc:
        logger.warning("branding declaration refused for %s: %s", workspace_id, exc)
        try:
            return default_policy(workspace_id, name)
        except BrandingPolicyError:
            return default_policy(workspace_id, workspace_id)


async def _workspace_name(store: WorkspaceStore, workspace_id: str, principal: str) -> str:
    workspace = await store.get(workspace_id, principal_id=principal)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return workspace.name


def _read_declaration(workspace_id: str) -> dict[str, Any] | None:
    """Return the stored declaration for one Workspace, or ``None``."""
    with _locked_store() as (_path, records):
        declaration = records["declarations"].get(workspace_id)
    if declaration is None:
        return None
    return dict(declaration)


def _persist_declaration(workspace_id: str, stored: dict[str, Any]) -> None:
    """Replace one Workspace declaration and confirm the store read it back."""
    with _locked_store() as (path, records):
        records["declarations"][workspace_id] = stored
        _save(path, records)


@router.get("")  # noqa: V103
async def read_workspace_branding(
    workspace_id: str,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Return the branding policy this Workspace's surfaces are rendered under."""
    principal = user_id(auth)
    await require_workspace_membership(store, workspace_id, principal)
    name = await _workspace_name(store, workspace_id, principal)
    declaration = await run_in_threadpool(_read_declaration, workspace_id)
    return _policy_view(_resolve(workspace_id, name, declaration))


@router.put("")  # noqa: V103
async def declare_workspace_branding(
    workspace_id: str,
    body: BrandingDeclarationBody,
    auth: RequireAuth,
    store: Workspaces,
) -> dict[str, Any]:
    """Validate and store one branding posture. The response is the resolved policy."""
    principal = user_id(auth)
    await require_workspace_owner(store, workspace_id, principal)
    name = await _workspace_name(store, workspace_id, principal)
    declaration = body.model_dump(exclude_none=True)
    try:
        parsed = validate_tenant_branding_declaration(declaration)
        policy = resolve_tenant_branding_policy(
            tenant_id=workspace_id,
            tenant_display_name=name,
            declaration=parsed.model_dump(mode="json", exclude_none=True),
        )
    except BrandingPolicyError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    stored = parsed.model_dump(mode="json", exclude_none=True)
    # The name read yields. Recheck ownership immediately before the write.
    await require_workspace_owner(store, workspace_id, principal)
    await run_in_threadpool(_persist_declaration, workspace_id, stored)
    return _policy_view(policy)
