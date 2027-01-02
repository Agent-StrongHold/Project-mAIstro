"""Profile read and update on maistro-server (H-42).

Each authenticated principal owns one profile. A read does not create a
record. A write is acknowledged only after the stored document matches what
was sent. A storage failure is 503, never a successful echo of the request.
Handlers are synchronous so a slow store cannot stall the event loop.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.profile")

router = APIRouter(prefix="/profile", tags=["profile"])

__all__ = [
    "configure_profile_door",
    "delete_profile",
    "get_profile",
    "patch_profile",
    "put_profile",
    "router",
]

SCHEMA_VERSION = 1

_STATE_PATH: Path | None = None
_RECORDS: dict[str, dict[str, Any]] = {}
_LOAD_ERROR: str | None = None
_UPDATE_LOCK = threading.Lock()


class ProfileBody(BaseModel):
    """A full preferences document."""

    model_config = ConfigDict(extra="forbid")

    preferences: dict[str, Any] = Field(default_factory=dict)


class ProfileFieldBody(BaseModel):
    """One field on an otherwise unchanged profile."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=128)
    value: Any = None


def _read_store(path: Path) -> dict[str, dict[str, Any]]:
    """Load profile records from disk, or raise when the file cannot be trusted."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("profile store is not an object")
    records: dict[str, dict[str, Any]] = {}
    for user_id, record in payload.items():
        if isinstance(user_id, str) and isinstance(record, dict):
            records[user_id] = dict(record)
    return records


def _reload(path: Path) -> None:
    """Replace the in-memory snapshot with the file another process may have written."""
    global _LOAD_ERROR
    _RECORDS.clear()
    if not path.is_file():
        _LOAD_ERROR = None
        return
    try:
        _RECORDS.update(_read_store(path))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("profile store could not be read: %s", exc)
        _LOAD_ERROR = "profile store could not be read"
        return
    _LOAD_ERROR = None


def configure_profile_door(path: Path | None) -> None:
    """Bind the durable profile file and load any records already stored there."""
    global _STATE_PATH, _LOAD_ERROR
    _STATE_PATH = path
    _RECORDS.clear()
    _LOAD_ERROR = None
    if path is None or not path.is_file():
        return
    _reload(path)


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_store() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Profile store is not configured",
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


@contextmanager
def _locked_store() -> Iterator[Path]:
    """Hold the process lock and the file lock, then reload the shared file."""
    path = _require_store()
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


def _decode(user_id: str, record: dict[str, Any]) -> dict[str, Any]:
    version = record.get("schema_version", 0)
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stored profile cannot be read at this schema version",
        )
    preferences = record.get("preferences", {})
    if not isinstance(preferences, dict):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stored profile is not readable",
        )
    revision = record.get("revision", 0)
    if not isinstance(revision, int):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="stored profile is not readable",
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "user_id": user_id,
        "revision": revision,
        "updated_at": record.get("updated_at"),
        "preferences": dict(preferences),
    }


def _answer(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "preferences": record["preferences"],
        "revision": record["revision"],
        "durable": True,
    }


def _load(user_id: str) -> dict[str, Any]:
    stored = _RECORDS.get(user_id)
    if stored is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "user_id": user_id,
            "revision": 0,
            "updated_at": None,
            "preferences": {},
        }
    return _decode(user_id, stored)


def _persist() -> None:
    path = _require_store()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(_RECORDS, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
    observed = json.loads(path.read_text(encoding="utf-8"))
    if observed != _RECORDS:
        raise OSError("profile store read-back did not match the write")


def _storage_failure(exc: Exception) -> HTTPException:
    logger.warning("profile store write failed: %s", exc)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="profile store could not confirm the write",
    )


def _reconcile_failed_write(path: Path, previous: dict[str, Any] | None, user_id: str) -> None:
    """Keep memory aligned with disk after a write that could not be confirmed."""
    global _LOAD_ERROR
    try:
        observed = _read_store(path) if path.is_file() else {}
    except (OSError, json.JSONDecodeError, ValueError):
        _LOAD_ERROR = "profile store could not confirm the write"
        return
    if observed == _RECORDS:
        return
    if previous is None:
        _RECORDS.pop(user_id, None)
    else:
        _RECORDS[user_id] = previous


def _write_locked(path: Path, user_id: str, preferences: dict[str, Any]) -> dict[str, Any]:
    current = _load(user_id)
    written = {
        "schema_version": SCHEMA_VERSION,
        "user_id": user_id,
        "revision": int(current["revision"]) + 1,
        "updated_at": datetime.now(UTC).isoformat(),
        "preferences": dict(preferences),
    }
    previous = _RECORDS.get(user_id)
    _RECORDS[user_id] = written
    try:
        _persist()
    except Exception as exc:
        _reconcile_failed_write(path, previous, user_id)
        raise _storage_failure(exc) from exc
    return _decode(user_id, _RECORDS[user_id])


def _save(user_id: str, preferences: dict[str, Any]) -> dict[str, Any]:
    with _locked_store() as path:
        return _write_locked(path, user_id, preferences)


@router.get("")
def get_profile(auth: RequireAuth) -> dict[str, Any]:
    """Read the caller's profile. An absent profile is empty and is not stored."""
    principal = _require_principal(auth)
    with _locked_store():
        return _answer(_load(principal.user_id))


@router.put("")
def put_profile(body: ProfileBody, auth: RequireAuth) -> dict[str, Any]:
    """Replace the caller's profile and return what the store read back."""
    principal = _require_principal(auth)
    _require_store()
    return _answer(_save(principal.user_id, body.preferences))


@router.patch("")
def patch_profile(body: ProfileFieldBody, auth: RequireAuth) -> dict[str, Any]:
    """Set one profile field and leave the rest of the record alone."""
    principal = _require_principal(auth)
    with _locked_store() as path:
        current = _load(principal.user_id)
        preferences = dict(current["preferences"])
        preferences[body.field] = body.value
        return _answer(_write_locked(path, principal.user_id, preferences))


@router.delete("")
def delete_profile(auth: RequireAuth) -> dict[str, Any]:
    """Remove the caller's profile record."""
    principal = _require_principal(auth)
    with _locked_store() as path:
        existed = principal.user_id in _RECORDS
        previous = _RECORDS.pop(principal.user_id, None)
        try:
            _persist()
        except Exception as exc:
            _reconcile_failed_write(path, previous, principal.user_id)
            raise _storage_failure(exc) from exc
    return {"deleted": existed}
