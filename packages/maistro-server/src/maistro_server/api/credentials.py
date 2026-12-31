"""Per-user integration credentials on maistro-server (H-39).

Store, list, test, and delete secrets for the authenticated user. List and
config responses never include a secret value. Secrets live in
``UserCredentialStore``. Non-secret provider config persists beside that
store under ``MAISTRO_DATA_DIR``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.provider_connection import validate_provider_url
from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, discover_gateway_models
from maistro.credentials import PM_CREDENTIAL_PROVIDERS, get_provider
from maistro.credentials.store import (
    CredentialNotFound,
    CredentialStoreUnavailable,
    UserCredentialStore,
)
from maistro.security.outbound import configure_outbound_policy
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import user_id

logger = logging.getLogger("maistro_server.credentials")

router = APIRouter(prefix="/credentials", tags=["credentials"])

_OPENAI_COMPATIBLE_ID = "openai_compatible"
_STORE: UserCredentialStore | None = None
_CONFIG_PATH: Path | None = None
_CONFIG: dict[str, dict[str, str]] = {}
_UPDATE_LOCK = asyncio.Lock()
_PROBE_STATUS = {
    "auth": status.HTTP_401_UNAUTHORIZED,
    "policy": 422,
    "not_configured": 422,
}


class SetCredentialBody(BaseModel):
    """A secret accepted on write and never returned."""

    model_config = ConfigDict(extra="forbid")

    secret: str = Field(min_length=1, max_length=4096)


class SetConfigBody(BaseModel):
    """Non-secret provider fields, plus an optional enabled flag."""

    model_config = ConfigDict(extra="forbid")

    config: dict[str, str] = Field(default_factory=dict)
    enabled: bool | None = None


class TestCredentialBody(BaseModel):
    """A probe payload. An omitted secret uses the stored key."""

    model_config = ConfigDict(extra="forbid")

    config: dict[str, str] = Field(default_factory=dict)
    secret: str | None = Field(default=None, max_length=4096)


def configure_credential_door(
    store: UserCredentialStore | None,
    config_path: Path | None,
) -> None:
    """Bind the encrypted store and load any saved non-secret config."""
    global _STORE, _CONFIG_PATH
    _STORE = store
    _CONFIG_PATH = config_path
    _CONFIG.clear()
    if config_path is None or not config_path.is_file():
        return
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("credential config could not be read: %s", exc)
        return
    if not isinstance(payload, dict):
        logger.warning("credential config is not an object")
        return
    for key, value in payload.items():
        if isinstance(key, str) and isinstance(value, dict):
            _CONFIG[key] = {str(field): str(item) for field, item in value.items()}


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_store() -> UserCredentialStore:
    if _STORE is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Credential store is not configured",
        )
    return _STORE


def _provider_or_404(provider_id: str) -> Any:
    provider = get_provider(provider_id)
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown credential provider"
        )
    return provider


def _config_key(owner: str, provider_id: str) -> str:
    return f"{owner}:{provider_id}"


def _read_config(owner: str, provider_id: str) -> dict[str, str]:
    return dict(_CONFIG.get(_config_key(owner, provider_id), {}))


def _public_config(config: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in config.items() if key != "enabled"}


def _config_enabled(config: dict[str, str]) -> bool:
    return config.get("enabled", "true").lower() not in {"0", "false", "no", "off"}


def _field_dicts(provider: Any) -> list[dict[str, Any]]:
    return [
        {
            "name": field.name,
            "label": field.label,
            "placeholder": field.placeholder,
            "required": field.required,
        }
        for field in provider.config_fields
    ]


def _catalog_entry(provider: Any) -> dict[str, Any]:
    return {
        "id": provider.id,
        "label": provider.label,
        "description": provider.description,
        "help_url": provider.help_url,
        "placeholder": provider.placeholder,
    }


def _allowed_config(provider: Any, config: dict[str, str]) -> None:
    allowed = {field.name for field in provider.config_fields}
    unknown = set(config) - allowed
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown config field(s): {sorted(unknown)}",
        )
    for key, value in config.items():
        limit = 2048 if provider.id == _OPENAI_COMPATIBLE_ID and key == "base_url" else 256
        if len(value) > limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Field {key!r} exceeds {limit}-char limit",
            )


def _validate_openai_config(config: dict[str, str]) -> dict[str, str]:
    display_name = config.get("display_name", "").strip()
    if not display_name:
        raise HTTPException(status_code=422, detail="display_name is required")
    if len(display_name) > 128:
        raise HTTPException(status_code=422, detail="display_name exceeds 128 characters")
    try:
        base_url = validate_provider_url(config.get("base_url", ""))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = dict(config)
    result.update({"display_name": display_name, "base_url": base_url})
    for field in ("organization", "project"):
        result[field] = result.get(field, "").strip()
        if len(result[field]) > 256:
            raise HTTPException(status_code=422, detail=f"{field} exceeds 256 characters")
    configure_outbound_policy(base_url)
    return result


def _persist_config() -> None:
    path = _CONFIG_PATH
    if path is None:
        raise OSError("credential config path is not configured")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(_CONFIG, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _probe_error(kind: str, message: str) -> HTTPException:
    return HTTPException(status_code=_PROBE_STATUS.get(kind, 502), detail=message)


async def _discover(config: dict[str, str], secret: str) -> dict[str, Any]:
    endpoint = GatewayEndpoint(
        base_url=config["base_url"],
        api_key=secret,
        organization=config.get("organization", ""),
        project=config.get("project", ""),
        timeout_s=15.0,
    )
    result = await discover_gateway_models(endpoint)
    if not result.discovered or result.error is not None:
        failure = result.error
        kind = failure.kind if failure is not None else "malformed"
        message = failure.message if failure is not None else "The provider could not be verified."
        raise _probe_error(kind, message)
    models = list(result.models)
    return {
        "ok": True,
        "provider": _OPENAI_COMPATIBLE_ID,
        "display_name": config["display_name"],
        "models": models,
        "model_count": len(models),
        "config": _public_config(config),
    }


@router.get("/providers")
async def list_credential_providers(auth: RequireAuth) -> dict[str, Any]:
    """List the integration credential catalog. Secrets are not part of it."""
    _require_principal(auth)
    return {"providers": [_catalog_entry(provider) for provider in PM_CREDENTIAL_PROVIDERS]}


@router.get("")
async def list_credentials(auth: RequireAuth) -> dict[str, Any]:
    """List this user's credential status. Secret values are omitted."""
    principal = _require_principal(auth)
    store = _require_store()
    owner = user_id(principal)
    try:
        configured = store.list_providers_for_user(owner)
    except CredentialStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    items = []
    for provider in PM_CREDENTIAL_PROVIDERS:
        meta = configured.get(provider.id, {})
        config = _read_config(owner, provider.id)
        items.append(
            {
                **_catalog_entry(provider),
                "configured": provider.id in configured,
                "enabled": _config_enabled(config),
                "updated_at": meta.get("updated_at"),
                "config_fields": _field_dicts(provider),
                "config_values": _public_config(config),
            }
        )
    return {"credentials": items}


@router.get("/{provider_id}/config")
async def get_credential_config(provider_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Return this user's non-secret config for one provider."""
    principal = _require_principal(auth)
    _provider_or_404(provider_id)
    config = _read_config(user_id(principal), provider_id)
    return {
        "provider": provider_id,
        "config": _public_config(config),
        "enabled": _config_enabled(config),
    }


@router.put("/{provider_id}/config")
async def save_credential_config(
    provider_id: str,
    body: SetConfigBody,
    auth: RequireAuth,
) -> dict[str, Any]:
    """Save allow-listed non-secret config for this user and provider."""
    principal = _require_principal(auth)
    provider = _provider_or_404(provider_id)
    _allowed_config(provider, body.config)
    owner = user_id(principal)
    current = _read_config(owner, provider_id)
    if provider_id == _OPENAI_COMPATIBLE_ID:
        config = _validate_openai_config({**current, **body.config})
    else:
        config = {**_public_config(current), **body.config}
        if "enabled" in current:
            config["enabled"] = current["enabled"]
    if body.enabled is not None:
        config["enabled"] = "true" if body.enabled else "false"
    async with _UPDATE_LOCK:
        previous = dict(_CONFIG)
        _CONFIG[_config_key(owner, provider_id)] = config
        try:
            _persist_config()
        except Exception:
            _CONFIG.clear()
            _CONFIG.update(previous)
            raise
    return {
        "ok": True,
        "provider": provider_id,
        "config": _public_config(config),
        "enabled": _config_enabled(config),
    }


@router.post("/{provider_id}/test")
async def test_credential(
    provider_id: str,
    body: TestCredentialBody,
    auth: RequireAuth,
) -> dict[str, Any]:
    """Probe an OpenAI-compatible catalog without persisting the input."""
    principal = _require_principal(auth)
    provider = _provider_or_404(provider_id)
    if provider_id != _OPENAI_COMPATIBLE_ID:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown credential provider"
        )
    _allowed_config(provider, body.config)
    owner = user_id(principal)
    config = _validate_openai_config({**_read_config(owner, provider_id), **body.config})
    if body.secret is not None:
        if not body.secret.strip():
            raise HTTPException(status_code=422, detail="API key is required for a test")
        return await _discover(config, body.secret.strip())
    store = _require_store()
    try:
        secret = store.use_secret(owner, provider_id, lambda value: value)
    except CredentialNotFound as exc:
        raise HTTPException(status_code=422, detail="API key is required for a test") from exc
    except CredentialStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return await _discover(config, secret)


@router.put("/{provider_id}")
async def save_credential(
    provider_id: str,
    body: SetCredentialBody,
    auth: RequireAuth,
) -> dict[str, Any]:
    """Store this user's secret for one provider. The secret is not returned."""
    principal = _require_principal(auth)
    _provider_or_404(provider_id)
    store = _require_store()
    owner = user_id(principal)
    async with _UPDATE_LOCK:
        try:
            store.set_secret(owner, provider_id, body.secret)
        except CredentialStoreUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "provider": provider_id, "configured": True}


@router.delete("/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(provider_id: str, auth: RequireAuth) -> None:
    """Delete this user's secret and non-secret config for one provider."""
    principal = _require_principal(auth)
    _provider_or_404(provider_id)
    store = _require_store()
    owner = user_id(principal)
    key = _config_key(owner, provider_id)
    async with _UPDATE_LOCK:
        try:
            deleted_secret = store.delete_secret(owner, provider_id)
        except CredentialStoreUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        previous = dict(_CONFIG)
        deleted_config = _CONFIG.pop(key, None)
        if deleted_config is not None:
            try:
                _persist_config()
            except Exception:
                _CONFIG.clear()
                _CONFIG.update(previous)
                raise
        if not deleted_secret and deleted_config is None:
            raise HTTPException(status_code=404, detail="Credential not configured")
