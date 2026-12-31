"""Settings read and update on maistro-server (H-43).

A write is acknowledged only after the store reads the same record back.
A write that is not confirmed is 503. Preview overrides are not durable.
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
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maistro.security.sentinel.pii_filter import scan_for_pii
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.settings")

router = APIRouter(prefix="/settings", tags=["settings"])

__all__ = [
    "configure_settings_door",
    "delete_volatile_settings",
    "get_settings",
    "get_settings_record",
    "get_volatile_settings",
    "patch_settings",
    "put_settings",
    "put_volatile_settings",
    "reload_settings",
    "router",
    "settings_features",
]

SCHEMA_VERSION = 1
CREDENTIAL_TYPES = frozenset(
    {
        "api_key",
        "aws_key",
        "aws_secret_key",
        "bearer_token",
        "connection_string",
        "github_token",
        "gitlab_token",
        "jwt",
        "password",
        "private_key",
        "secret_assignment",
        "slack_token",
    }
)

_STATE_PATH: Path | None = None
_RECORD: dict[str, Any] | None = None
_PREVIEW: dict[str, Any] = {}
_LOAD_ERROR: str | None = None
_UPDATE_LOCK = threading.Lock()


class SettingsValues(BaseModel):
    """Durable product settings. Secrets do not belong in this record."""

    model_config = ConfigDict(extra="forbid")

    default_model: str = Field(default="", max_length=256)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=8192, ge=1, le=1_000_000)
    stream_responses: bool = True
    theme: Literal["dark", "light", "system"] = "system"
    notifications_enabled: bool = False
    auto_save_sessions: bool = True
    telemetry_enabled: bool = False
    log_level: Literal["debug", "info", "warn", "error"] = "info"


class PatchSettingsBody(BaseModel):
    """Partial settings update. Omitted fields stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    default_model: str | None = Field(default=None, max_length=256)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    stream_responses: bool | None = None
    theme: Literal["dark", "light", "system"] | None = None
    notifications_enabled: bool | None = None
    auto_save_sessions: bool | None = None
    telemetry_enabled: bool | None = None
    log_level: Literal["debug", "info", "warn", "error"] | None = None


def _defaults() -> dict[str, Any]:
    return _values_dict(SettingsValues())


def _values_dict(values: SettingsValues) -> dict[str, Any]:
    """Project a settings model onto the durable field names."""
    return {
        "default_model": values.default_model,
        "temperature": values.temperature,
        "max_tokens": values.max_tokens,
        "stream_responses": values.stream_responses,
        "theme": values.theme,
        "notifications_enabled": values.notifications_enabled,
        "auto_save_sessions": values.auto_save_sessions,
        "telemetry_enabled": values.telemetry_enabled,
        "log_level": values.log_level,
    }


def _patch_updates(body: PatchSettingsBody) -> dict[str, Any]:
    """Collect the fields the caller named. Omitted fields stay unchanged."""
    updates: dict[str, Any] = {}
    if body.default_model is not None:
        updates["default_model"] = body.default_model
    if body.temperature is not None:
        updates["temperature"] = body.temperature
    if body.max_tokens is not None:
        updates["max_tokens"] = body.max_tokens
    if body.stream_responses is not None:
        updates["stream_responses"] = body.stream_responses
    if body.theme is not None:
        updates["theme"] = body.theme
    if body.notifications_enabled is not None:
        updates["notifications_enabled"] = body.notifications_enabled
    if body.auto_save_sessions is not None:
        updates["auto_save_sessions"] = body.auto_save_sessions
    if body.telemetry_enabled is not None:
        updates["telemetry_enabled"] = body.telemetry_enabled
    if body.log_level is not None:
        updates["log_level"] = body.log_level
    return updates


def _empty_record() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "revision": 0,
        "updated_at": None,
        "values": _defaults(),
    }


def configure_settings_door(path: Path | None) -> None:
    """Bind the durable settings file and load a record already stored there."""
    global _STATE_PATH, _RECORD, _LOAD_ERROR, _PREVIEW
    _STATE_PATH = path
    _RECORD = None
    _PREVIEW = {}
    _LOAD_ERROR = None
    if path is None or not path.is_file():
        return
    _reload(path)


def _reload(path: Path) -> None:
    """Replace the in-memory record with the file another process may have written."""
    global _RECORD, _LOAD_ERROR
    if not path.is_file():
        _RECORD = None
        _LOAD_ERROR = None
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        _RECORD = _decode(payload)
    except (OSError, json.JSONDecodeError, ValueError, ValidationError) as exc:
        logger.warning("settings store could not be read: %s", exc)
        _RECORD = None
        _LOAD_ERROR = "settings store could not be read"
        return
    _LOAD_ERROR = None


def _decode(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("settings store is not an object")
    version = payload.get("schema_version", 0)
    if not isinstance(version, int) or version > SCHEMA_VERSION:
        raise ValueError("stored settings cannot be read at this schema version")
    revision = payload.get("revision", 0)
    if not isinstance(revision, int):
        raise ValueError("stored settings revision is not readable")
    values = SettingsValues.model_validate(payload.get("values", {}))
    return {
        "schema_version": SCHEMA_VERSION,
        "revision": revision,
        "updated_at": payload.get("updated_at"),
        "values": _values_dict(values),
    }


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to change settings",
        )


def _configured_path() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Settings store is not configured",
        )
    return _STATE_PATH


def _require_store() -> Path:
    path = _configured_path()
    if _LOAD_ERROR is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_LOAD_ERROR,
        )
    return path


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


def _current() -> dict[str, Any]:
    return dict(_RECORD) if _RECORD is not None else _empty_record()


def _record_answer(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "durable": True,
        "schema_version": record["schema_version"],
        "revision": record["revision"],
        "updated_at": record["updated_at"],
        "values": dict(record["values"]),
    }


def _reject_secrets(values: dict[str, Any]) -> None:
    for field, value in values.items():
        if not isinstance(value, str):
            continue
        for match in scan_for_pii(value):
            if match.pii_type in CREDENTIAL_TYPES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"settings field {field!r} carries {match.pii_type} material; "
                        "store the secret in the vault and reference it here"
                    ),
                )


def _persist() -> None:
    path = _require_store()
    if _RECORD is None:
        raise OSError("settings record is missing")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(_RECORD, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
    observed = json.loads(path.read_text(encoding="utf-8"))
    if observed != _RECORD:
        raise OSError("settings store read-back did not match the write")


def _storage_failure(exc: Exception) -> HTTPException:
    logger.warning("settings store write failed: %s", exc)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="settings were not persisted",
    )


def _reconcile_failed_write(path: Path, previous: dict[str, Any] | None) -> None:
    """Keep memory aligned with disk after a write that could not be confirmed."""
    global _RECORD, _LOAD_ERROR
    try:
        observed = _decode(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else None
    except (OSError, json.JSONDecodeError, ValueError, ValidationError):
        _LOAD_ERROR = "settings store could not confirm the write"
        return
    if observed == _RECORD:
        return
    _RECORD = previous


def _save(
    values: SettingsValues | None,
    expected_revision: int | None,
    updates: dict[str, Any] | None = None,
) -> dict[str, Any]:
    global _RECORD
    with _locked_store() as path:
        current = _current()
        if updates is not None:
            values = SettingsValues.model_validate({**current["values"], **updates})
        if values is None:
            raise HTTPException(status_code=422, detail="settings values are required")
        dumped = _values_dict(values)
        _reject_secrets(dumped)
        if expected_revision is not None and expected_revision != current["revision"]:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error": "settings were modified by someone else",
                    "expected_revision": expected_revision,
                    "current_revision": current["revision"],
                    "current": current["values"],
                },
            )
        previous = None if _RECORD is None else dict(_RECORD)
        _RECORD = {
            "schema_version": SCHEMA_VERSION,
            "revision": int(current["revision"]) + 1,
            "updated_at": datetime.now(UTC).isoformat(),
            "values": dumped,
        }
        try:
            _persist()
        except Exception as exc:
            _reconcile_failed_write(path, previous)
            raise _storage_failure(exc) from exc
        return dict(_RECORD["values"])


@router.get("")
def get_settings(auth: RequireAuth) -> dict[str, Any]:
    """Read durable settings. A missing file returns defaults and is not written."""
    _require_principal(auth)
    with _locked_store():
        return dict(_current()["values"])


@router.get("/record")
def get_settings_record(auth: RequireAuth) -> dict[str, Any]:
    """Read the durable record and the revision a conditional write needs."""
    _require_principal(auth)
    with _locked_store():
        return _record_answer(_current())


@router.put("")
def put_settings(
    body: SettingsValues,
    auth: RequireAuth,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Replace durable settings and return what the store read back."""
    principal = _require_principal(auth)
    _require_admin(principal)
    return _save(body, expected_revision)


@router.patch("")
def patch_settings(
    body: PatchSettingsBody,
    auth: RequireAuth,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Change the named settings fields and leave the rest of the record alone."""
    principal = _require_principal(auth)
    _require_admin(principal)
    return _save(None, expected_revision, _patch_updates(body))


@router.get("/features")
def settings_features(auth: RequireAuth) -> dict[str, bool]:
    """Read the feature flags stored in the durable settings record."""
    _require_principal(auth)
    with _locked_store():
        values = _current()["values"]
    return {
        "stream_responses": bool(values["stream_responses"]),
        "notifications_enabled": bool(values["notifications_enabled"]),
        "auto_save_sessions": bool(values["auto_save_sessions"]),
        "telemetry_enabled": bool(values["telemetry_enabled"]),
    }


@router.get("/volatile")
def get_volatile_settings(auth: RequireAuth) -> dict[str, Any]:
    """Read preview overrides. These values are not durable."""
    _require_principal(auth)
    _require_store()
    return {"durable": False, "values": dict(_PREVIEW)}


@router.put("/volatile")
def put_volatile_settings(body: dict[str, Any], auth: RequireAuth) -> dict[str, Any]:
    """Replace preview overrides without writing the durable record."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    try:
        values = _values_dict(SettingsValues.model_validate({**_defaults(), **body}))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc
    preview = {key: values[key] for key in body if key in values}
    _reject_secrets(preview)
    _PREVIEW.clear()
    _PREVIEW.update(preview)
    return {"durable": False, "values": dict(_PREVIEW)}


@router.delete("/volatile")
def delete_volatile_settings(auth: RequireAuth) -> dict[str, Any]:
    """Drop every preview override."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    _PREVIEW.clear()
    return {"durable": False, "values": {}}


@router.post("/reload")
def reload_settings(auth: RequireAuth) -> dict[str, Any]:
    """Re-read the durable settings file. A failed read is 503, not a claimed reload."""
    principal = _require_principal(auth)
    _require_admin(principal)
    with _locked_store():
        return _record_answer(_current())
