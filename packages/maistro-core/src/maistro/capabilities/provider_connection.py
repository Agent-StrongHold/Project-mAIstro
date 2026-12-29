"""Workspace-owned model provider credentials (ADR-122926-4d81).

A Workspace owner connects an OpenAI-compatible provider by supplying its
address and key. The key is stored in the encrypted credential store and is
never written to a Binding, a list response, or a discovery error. Non-secret
connection details survive restart beside that store.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from maistro.capabilities.providers.llm_gateway import (
    GatewayEndpoint,
    ModelDiscovery,
    discover_gateway_models,
)
from maistro.credentials.store import CredentialNotFound, UserCredentialStore
from maistro.security.outbound import configure_outbound_policy

PROVIDER_ID = "openai_compatible"
WORKSPACE_PROVIDER_CREDENTIAL_REF = "workspace-provider"
_STATUS = {
    "auth": 401,
    "not_found": 502,
    "server": 502,
    "http": 502,
    "policy": 422,
    "connectivity": 502,
    "tls": 502,
    "malformed": 502,
    "empty": 502,
    "not_configured": 409,
}


class ProviderConnectionError(Exception):
    """A provider probe or stored connection could not be used."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = _STATUS.get(kind, 502)


class ProviderConnectionView(BaseModel):
    """Public connection state. The key is never part of this view."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connected: bool
    base_url: str = ""
    organization: str = ""
    project: str = ""
    connected_by: str = ""
    updated_at: datetime | None = None


def _unsafe_provider_url(raw: str) -> bool:
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return True
    host = parsed.netloc.rsplit("]", 1)[-1]
    marked = ("?" in raw, "#" in raw, "\\" in raw, port is None and ":" in host)
    dirty = any(char.isspace() or ord(char) < 32 for char in raw)
    blocked = (
        parsed.scheme.lower() not in {"http", "https"},
        not parsed.hostname,
        parsed.username is not None,
        parsed.password is not None,
        bool(parsed.query or parsed.fragment),
    )
    return any(marked) or dirty or any(blocked)


def validate_provider_url(base_url: str) -> str:
    """Accept an http(s) provider URL with no credentials, query, or fragment."""
    raw = base_url.strip().rstrip("/")
    if not raw or len(raw) > 2048:
        raise ValueError("base_url is required and must be at most 2048 characters")
    if _unsafe_provider_url(raw):
        try:
            urlsplit(raw).port  # noqa: B018 — invalid ports raise here
        except ValueError as exc:
            raise ValueError("base_url has an invalid port") from exc
        raise ValueError("base_url must be an http(s) URL without credentials, query, or fragment")
    configure_outbound_policy(raw)
    return raw


def _owner(workspace_id: str) -> str:
    return f"workspace:{workspace_id}"


class WorkspaceProviderConnections:
    """Connect, read, and discover one provider per Workspace."""

    def __init__(self, store: UserCredentialStore, metadata_path: Path) -> None:
        self._store = store
        self._path = metadata_path
        self._records = self._load()
        self.allow_saved_origins()

    def _load(self) -> dict[str, dict[str, str]]:
        if not self._path.exists():
            return {}
        raw = json.loads(self._path.read_text())
        if not isinstance(raw, dict):
            raise ProviderConnectionError("malformed", "Saved provider connections are unreadable.")
        return {str(key): dict(value) for key, value in raw.items() if isinstance(value, dict)}

    def _persist(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._records, sort_keys=True).encode()
        temporary = self._path.with_suffix(".tmp")
        temporary.write_bytes(payload)
        os.chmod(temporary, 0o600)
        os.replace(temporary, self._path)

    def allow_saved_origins(self) -> None:
        """Permit previously accepted provider origins after a restart."""
        for record in self._records.values():
            base = record.get("base_url", "")
            if base:
                configure_outbound_policy(base)

    def connected(self, workspace_id: str) -> bool:
        return workspace_id in self._records and self._store.has_secret(
            _owner(workspace_id), PROVIDER_ID, workspace_id=workspace_id
        )

    def public(self, workspace_id: str) -> ProviderConnectionView | None:
        record = self._records.get(workspace_id)
        if record is None or not self.connected(workspace_id):
            return None
        updated = record.get("updated_at") or None
        return ProviderConnectionView(
            connected=True,
            base_url=record.get("base_url", ""),
            organization=record.get("organization", ""),
            project=record.get("project", ""),
            connected_by=record.get("connected_by", ""),
            updated_at=datetime.fromisoformat(updated) if updated else None,
        )

    def secret(self, workspace_id: str) -> str:
        try:
            return self._store.use_secret(
                _owner(workspace_id),
                PROVIDER_ID,
                lambda value: value,
                workspace_id=workspace_id,
            )
        except CredentialNotFound as exc:
            raise ProviderConnectionError(
                "not_configured", "No provider key is stored for this Workspace."
            ) from exc

    def endpoint(self, workspace_id: str) -> GatewayEndpoint:
        view = self.public(workspace_id)
        if view is None:
            raise ProviderConnectionError(
                "not_configured", "No provider is connected for this Workspace."
            )
        return GatewayEndpoint(
            base_url=view.base_url,
            api_key=self.secret(workspace_id),
            organization=view.organization,
            project=view.project,
        )

    async def probe(
        self,
        *,
        base_url: str,
        api_key: str,
        organization: str = "",
        project: str = "",
    ) -> ModelDiscovery:
        endpoint = GatewayEndpoint(
            base_url=validate_provider_url(base_url),
            api_key=api_key.strip(),
            organization=organization.strip(),
            project=project.strip(),
        )
        return await discover_gateway_models(endpoint)

    async def connect(
        self,
        workspace_id: str,
        *,
        base_url: str,
        api_key: str,
        connected_by: str,
        organization: str = "",
        project: str = "",
    ) -> ProviderConnectionView:
        if not connected_by.strip():
            raise ValueError("a connection needs the connecting principal")
        key = api_key.strip()
        if not key:
            raise ValueError("api_key is required")
        discovery = await self.probe(
            base_url=base_url,
            api_key=key,
            organization=organization,
            project=project,
        )
        if not discovery.discovered or discovery.error is not None:
            failure = discovery.error
            kind = failure.kind if failure is not None else "malformed"
            message = (
                failure.message if failure is not None else "The provider could not be verified."
            )
            raise ProviderConnectionError(kind, message)
        self._store.set_secret(_owner(workspace_id), PROVIDER_ID, key, workspace_id=workspace_id)
        self._records[workspace_id] = {
            "base_url": validate_provider_url(base_url),
            "organization": organization.strip(),
            "project": project.strip(),
            "connected_by": connected_by,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        self._persist()
        view = self.public(workspace_id)
        assert view is not None
        return view

    async def discover(self, workspace_id: str) -> ModelDiscovery:
        return await discover_gateway_models(self.endpoint(workspace_id))

    def forget(self, workspace_id: str) -> bool:
        existed = workspace_id in self._records or self.connected(workspace_id)
        self._store.delete_secret(_owner(workspace_id), PROVIDER_ID, workspace_id=workspace_id)
        self._records.pop(workspace_id, None)
        if existed:
            self._persist()
        return existed
