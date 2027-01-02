"""Setup checklist on maistro-server (H-05).

``GET /v1/setup-checklist`` lists the remaining post-setup steps for the
caller. Completion is read from live Workspace membership, provider
connection, and model-access grants. A completed item drops out. A manual
dismissal lasts seven days, then the item returns if it is still incomplete.

This door does not copy Hive's integration PAT, interview, or fleet catalog.
It is not a first-run gate.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, status

from maistro.capabilities.model_access import WorkspaceModelAccess
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.model_access import get_model_access
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import get_workspace_store, user_id

logger = logging.getLogger("maistro_server.setup_checklist")

router = APIRouter(prefix="/setup-checklist", tags=["setup-checklist"])

__all__ = [
    "configure_setup_checklist_door",
    "dismiss_setup_checklist_item",
    "get_setup_checklist",
    "router",
    "undismiss_setup_checklist_item",
]

DISMISS_TTL_DAYS = 7
SCHEMA_VERSION = 1
ITEM_JOIN_WORKSPACE = "join_workspace"
ITEM_CONNECT_PROVIDER = "connect_provider"
ITEM_GRANT_MODEL_ACCESS = "grant_model_access"
CATALOG_IDS = (ITEM_JOIN_WORKSPACE, ITEM_CONNECT_PROVIDER, ITEM_GRANT_MODEL_ACCESS)

_STATE_PATH: Path | None = None
_GATEWAY_READY = False
_RECORD: dict[str, Any] | None = None
_LOAD_ERROR: str | None = None
_UPDATE_LOCK = threading.Lock()


def configure_setup_checklist_door(path: Path | None, *, gateway_ready: bool = False) -> None:
    """Bind the durable dismissal file. ``None`` takes the door offline."""
    global _STATE_PATH, _GATEWAY_READY, _RECORD, _LOAD_ERROR
    _STATE_PATH = path
    _GATEWAY_READY = gateway_ready
    _RECORD = None
    _LOAD_ERROR = None
    if path is None or not path.is_file():
        return
    _reload(path)


def _catalog() -> tuple[dict[str, str], ...]:
    """Return the three post-setup steps this door can still show."""
    return (
        {
            "id": ITEM_JOIN_WORKSPACE,
            "title": "Join a Workspace",
            "description": (
                "Provider connection and model access are Workspace-scoped. "
                "Create or join a Workspace before those steps can complete."
            ),
            "category": "setup",
        },
        {
            "id": ITEM_CONNECT_PROVIDER,
            "title": "Connect a model provider",
            "description": (
                "A fresh install cannot call a model until a provider is connected. "
                "Connect a Workspace provider, or configure the deployment gateway."
            ),
            "category": "setup",
        },
        {
            "id": ITEM_GRANT_MODEL_ACCESS,
            "title": "Grant model access",
            "description": (
                "Chat and tasks stay refused until a Workspace grant covers the models they use."
            ),
            "category": "setup",
        },
    )


def _require_principal(auth: Principal | None) -> Principal:
    """Return the signed-in caller, or refuse the request."""
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _configured_path() -> Path:
    """Return the dismissal file, or 503 when the door is unconfigured."""
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Setup checklist store is not configured",
        )
    return _STATE_PATH


def _empty_record() -> dict[str, Any]:
    """Return a dismissal record with no stored rows."""
    return {"schema_version": SCHEMA_VERSION, "dismissals": {}}


def _decode_row(items: object) -> dict[str, str]:
    """Read one caller's dismissal stamps, refusing an unreadable row."""
    if not isinstance(items, dict):
        raise ValueError("setup checklist dismissal row is not readable")
    row: dict[str, str] = {}
    for item_id, stamp in items.items():
        if not isinstance(item_id, str) or not isinstance(stamp, str):
            raise ValueError("setup checklist dismissal stamp is not readable")
        datetime.fromisoformat(stamp)
        row[item_id] = stamp
    return row


def _decode(payload: object) -> dict[str, Any]:
    """Read the stored dismissal file, refusing an unsupported schema."""
    if not isinstance(payload, dict):
        raise ValueError("setup checklist store is not an object")
    version = payload.get("schema_version", 0)
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise ValueError("stored setup checklist cannot be read at this schema version")
    raw = payload.get("dismissals", {})
    if not isinstance(raw, dict):
        raise ValueError("setup checklist dismissals are not an object")
    dismissals = {
        owner: _decode_row(items) for owner, items in raw.items() if isinstance(owner, str)
    }
    if len(dismissals) != len(raw):
        raise ValueError("setup checklist dismissal row is not readable")
    return {"schema_version": SCHEMA_VERSION, "dismissals": dismissals}


def _reload(path: Path) -> None:
    """Reload the dismissal file, and mark the store unreadable on failure."""
    global _RECORD, _LOAD_ERROR
    if not path.is_file():
        _RECORD = None
        _LOAD_ERROR = None
        return
    try:
        _RECORD = _decode(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("setup checklist store could not be read: %s", exc)
        _RECORD = None
        _LOAD_ERROR = "setup checklist store could not be read"
        return
    _LOAD_ERROR = None


def _current() -> dict[str, Any]:
    """Return a copy of the loaded record, or an empty record."""
    return dict(_RECORD) if _RECORD is not None else _empty_record()


def _windows_lock_module() -> Any:
    """Load the Windows file-lock module only on that platform."""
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
    """Release the exclusive lock taken by ``_lock_exclusive``."""
    if os.name == "nt":
        locker = _windows_lock_module()
        handle.seek(0)
        locker.locking(handle.fileno(), locker.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _locked_store() -> Iterator[Path]:
    """Hold the dismissal lock while a request reads or writes the file."""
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
    except OSError as exc:
        raise _storage_failure(exc) from exc


def _persist() -> None:
    """Write the dismissal record and refuse the write unless it reads back."""
    path = _configured_path()
    if _RECORD is None:
        raise OSError("setup checklist record is missing")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(_RECORD, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
    observed = json.loads(path.read_text(encoding="utf-8"))
    if observed != _RECORD:
        raise OSError("setup checklist store read-back did not match the write")


def _storage_failure(exc: Exception) -> HTTPException:
    """Log a store failure and return the 503 the door reports."""
    logger.warning("setup checklist store write failed: %s", exc)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="setup checklist dismissal was not persisted",
    )


def _owner_row(record: dict[str, Any], owner: str) -> dict[str, str]:
    """Return this caller's dismissal stamps, or an empty row."""
    dismissals = record["dismissals"]
    row = dismissals.get(owner)
    if isinstance(row, dict):
        return dict(row)
    return {}


def _parse_stamp(stamp: str) -> datetime:
    """Parse a dismissal stamp and treat a naive stamp as UTC."""
    parsed = datetime.fromisoformat(stamp)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _live_dismissals(owner: str, now: datetime) -> dict[str, datetime]:
    """Return unexpired dismissals and drop the ones whose seven days have passed."""
    live: dict[str, datetime] = {}
    expired: list[str] = []
    for item_id, stamp in _owner_row(_current(), owner).items():
        parsed = _parse_stamp(stamp)
        if parsed + timedelta(days=DISMISS_TTL_DAYS) <= now:
            expired.append(item_id)
            continue
        live[item_id] = parsed
    if expired:
        _drop_items(owner, expired)
    return live


def _drop_items(owner: str, item_ids: list[str]) -> None:
    """Remove the named dismissal stamps and persist the remaining row."""
    global _RECORD
    record = _current()
    row = _owner_row(record, owner)
    for item_id in item_ids:
        row.pop(item_id, None)
    if row:
        record["dismissals"][owner] = row
    else:
        record["dismissals"].pop(owner, None)
    _RECORD = record
    try:
        _persist()
    except OSError as exc:
        raise _storage_failure(exc) from exc


def _write_dismissal(owner: str, item_id: str, dismissed_at: datetime | None) -> None:
    """Store or clear one dismissal, restoring the previous record if the write fails."""
    global _RECORD
    record = _current()
    row = _owner_row(record, owner)
    if dismissed_at is None:
        row.pop(item_id, None)
    else:
        row[item_id] = dismissed_at.isoformat()
    if row:
        record["dismissals"][owner] = row
    else:
        record["dismissals"].pop(owner, None)
    previous = _RECORD
    _RECORD = record
    try:
        _persist()
    except OSError as exc:
        _RECORD = previous
        raise _storage_failure(exc) from exc


def _require_catalog_item(item_id: str) -> None:
    """Refuse a checklist item that is not in the catalog."""
    if item_id not in CATALOG_IDS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown checklist item {item_id!r}",
        )


async def _completion(owner: str) -> dict[str, bool]:
    """Read which setup steps the live Workspace, provider, and grant state complete."""
    store: WorkspaceStore = get_workspace_store()
    workspaces = await store.list_for_user(owner)
    joined = bool(workspaces)
    provider = _GATEWAY_READY
    granted = False
    access: WorkspaceModelAccess | None
    try:
        access = get_model_access()
    except HTTPException:
        access = None
    if access is not None:
        for workspace in workspaces:
            if access.workspace_has_provider(workspace.workspace_id):
                provider = True
            if await access.grants(workspace.workspace_id):
                granted = True
    return {
        ITEM_JOIN_WORKSPACE: joined,
        ITEM_CONNECT_PROVIDER: provider,
        ITEM_GRANT_MODEL_ACCESS: granted,
    }


def _visible_item(
    entry: dict[str, str],
    dismissed_at: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    """Describe one remaining item, including a live dismissal when one exists."""
    item: dict[str, Any] = dict(entry)
    if dismissed_at is None:
        item["status"] = "incomplete"
        return item
    expires_at = dismissed_at + timedelta(days=DISMISS_TTL_DAYS)
    item["status"] = "dismissed"
    item["dismissed_at"] = dismissed_at.isoformat()
    item["expires_at"] = expires_at.isoformat()
    item["seconds_until_expiry"] = max(0, int((expires_at - now).total_seconds()))
    return item


@router.get("")
async def get_setup_checklist(auth: RequireAuth) -> dict[str, Any]:
    """List remaining setup steps for the caller."""
    principal = _require_principal(auth)
    owner = user_id(principal)
    now = datetime.now(UTC)
    complete = await _completion(owner)
    with _locked_store():
        dismissals = _live_dismissals(owner, now)
        stale = [item_id for item_id, done in complete.items() if done and item_id in dismissals]
        if stale:
            _drop_items(owner, stale)
            dismissals = {key: value for key, value in dismissals.items() if key not in stale}
        items = [
            _visible_item(entry, dismissals.get(entry["id"]), now)
            for entry in _catalog()
            if not complete[entry["id"]]
        ]
    return {
        "items": items,
        "dismiss_ttl_days": DISMISS_TTL_DAYS,
        "generated_at": now.isoformat(),
    }


@router.post("/{item_id}/dismiss")
def dismiss_setup_checklist_item(item_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Hide one incomplete checklist item for seven days."""
    principal = _require_principal(auth)
    _require_catalog_item(item_id)
    now = datetime.now(UTC)
    with _locked_store():
        _write_dismissal(user_id(principal), item_id, now)
    expires_at = now + timedelta(days=DISMISS_TTL_DAYS)
    return {
        "id": item_id,
        "status": "dismissed",
        "dismissed_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "seconds_until_expiry": int((expires_at - now).total_seconds()),
    }


@router.post("/{item_id}/undismiss")
def undismiss_setup_checklist_item(item_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Restore a dismissed checklist item."""
    principal = _require_principal(auth)
    _require_catalog_item(item_id)
    with _locked_store():
        _write_dismissal(user_id(principal), item_id, None)
    return {"id": item_id, "status": "incomplete"}
