"""Workspace-wide model access with optional per-Project limits (ADR-122926-d90d).

A grant lives in the canonical Binding store under the Workspace's Root
Project. Using it in a Project derives an ordinary per-Project ``model.chat``
Binding, so every Invocation keeps its exact scope. Derived Bindings resolve
only while their grant is live (``require_live_grant``), which makes one
revocation effective for every Project and replica.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import (
    MODEL_ACCESS_CAPABILITY,
    MODEL_ACCESS_GRANT_KEY,
    MODEL_ACCESS_PREFIX,
    BindingNotFound,
    BindingResolutionError,
    ListableBindingStore,
)
from maistro.capabilities.model_chat import ALLOWED_MODELS_KEY
from maistro.capabilities.provider_connection import (
    WORKSPACE_PROVIDER_CREDENTIAL_REF,
    WorkspaceProviderConnections,
)
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    DiscoveryFailure,
    GatewayEndpoint,
    ModelDiscovery,
    discover_gateway_models,
)
from maistro.credentials.router import CredentialScopeError
from maistro.credentials.types import CredentialRecord
from maistro.types.config import AgentConfig

if TYPE_CHECKING:
    from maistro.capabilities.effect_context import CapabilityEffectContext
    from maistro.projects.scope_store import ProjectScopeStore

PROVIDER_BASE_URL_KEY = "provider_base_url"
PROVIDER_ORGANIZATION_KEY = "provider_organization"
PROVIDER_PROJECT_KEY = "provider_project"

_GRANT = MODEL_ACCESS_PREFIX + "grant:"
_USE = MODEL_ACCESS_PREFIX + "use:"


class ModelAccessNotGranted(BindingResolutionError):
    """No declared model access covers the Run's Workspace and Project."""


class ModelAccessTerms(BaseModel):
    """What an approver allows. Empty lists mean no restriction."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    models: tuple[str, ...] = ()
    project_ids: tuple[str, ...] = ()
    #: Narrows ``models`` further inside one Project.
    project_models: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> ModelAccessTerms:
        names = [*self.models, *self.project_ids, *self.project_models]
        for limited in self.project_models.values():
            if not limited or (self.models and not set(limited) <= set(self.models)):
                raise ValueError("a Project limit must name a subset of the granted models")
            names.extend(limited)
        if self.project_ids and not set(self.project_models) <= set(self.project_ids):
            raise ValueError("a Project limit names a Project outside project_ids")
        if any(not n.strip() for n in names):
            raise ValueError("model and Project names cannot be blank")
        return self

    def covers(self, project_id: str) -> bool:
        """Whether the grant reaches ``project_id``."""
        return not self.project_ids or project_id in self.project_ids

    def models_for(self, project_id: str) -> tuple[str, ...]:
        """Models allowed in ``project_id``; empty means unrestricted."""
        return self.project_models.get(project_id, self.models)


class ModelAccessGrant(ModelAccessTerms):
    """A recorded approval of model access for one Workspace."""

    grant_id: str
    workspace_id: str
    granted_by: str
    created_at: datetime


def _terms(binding: Binding) -> ModelAccessTerms:
    return ModelAccessTerms.model_validate(binding.config["terms"])


def _view(binding: Binding) -> ModelAccessGrant:
    return ModelAccessGrant(
        **_terms(binding).model_dump(),
        grant_id=binding.binding_id.removeprefix(_GRANT),
        workspace_id=binding.workspace_id,
        granted_by=binding.config["granted_by"],
        created_at=binding.created_at,
    )


class WorkspaceModelAccess:
    """Grants, lists, revokes and resolves Workspace model access."""

    def __init__(
        self,
        effects: CapabilityEffectContext,
        projects: ProjectScopeStore,
        keys: Mapping[str, str],
    ) -> None:
        self._effects = effects
        self._projects = projects
        self._keys = {ref: key for ref, key in keys.items() if key}
        self._connections: WorkspaceProviderConnections | None = None
        self._gateway: GatewayEndpoint | None = None

    def attach_connections(self, connections: WorkspaceProviderConnections | None) -> None:
        """Use Workspace-owned provider keys when a Workspace has connected one."""
        self._connections = connections

    def attach_gateway(self, endpoint: GatewayEndpoint | None) -> None:
        """Fall back to the deployment gateway when a Workspace has no connection."""
        self._gateway = endpoint

    @property
    def connections(self) -> WorkspaceProviderConnections | None:
        return self._connections

    @property
    def _store(self) -> ListableBindingStore:
        store = self._effects.bindings
        if not isinstance(store, ListableBindingStore):
            raise ModelAccessNotGranted("this Binding store cannot hold Workspace model access")
        return store

    async def _root(self, workspace_id: str) -> str:
        return (await self._projects.root_for_workspace(workspace_id)).project_id

    async def _records(self, workspace_id: str) -> list[Binding]:
        return await self._store.list_in_scope(
            workspace_id=workspace_id,
            project_id=await self._root(workspace_id),
            capability=MODEL_ACCESS_CAPABILITY,
        )

    async def _check_projects(self, workspace_id: str, project_ids: Iterable[str]) -> None:
        for project_id in project_ids:
            project = await self._projects.get(project_id)
            if project is None or project.workspace_id != workspace_id:
                raise ValueError(f"Project {project_id!r} is not in this Workspace")

    def _key(self, ref: str) -> str:
        if ref not in self._keys:
            raise CredentialScopeError(f"no gateway credential is configured as {ref!r}")
        return self._keys[ref]

    async def grant(
        self, workspace_id: str, terms: ModelAccessTerms, *, granted_by: str
    ) -> ModelAccessGrant:
        """Approve model access for a Workspace."""
        if not granted_by.strip():
            raise ValueError("a grant needs the approving principal")
        ref = self._grant_ref(workspace_id)
        root = await self._root(workspace_id)
        await self._check_projects(workspace_id, {*terms.project_ids, *terms.project_models})
        record = Binding(
            binding_id=_GRANT + uuid4().hex,
            workspace_id=workspace_id,
            project_id=root,
            capability=MODEL_ACCESS_CAPABILITY,
            config={"terms": terms.model_dump(mode="json"), "granted_by": granted_by},
            credential_refs=(ref,),
        )
        return _view(await self._store.put(record))

    async def grants(self, workspace_id: str) -> list[ModelAccessGrant]:
        """Live grants of a Workspace, oldest first."""
        return sorted((_view(r) for r in await self._records(workspace_id)), key=_age)

    async def _find(self, workspace_id: str, grant_id: str) -> Binding:
        for record in await self._records(workspace_id):
            if record.binding_id == _GRANT + grant_id:
                return record
        raise BindingNotFound("no such model access grant")

    async def revoke_grant(self, workspace_id: str, grant_id: str) -> None:
        """Withdraw a grant from every Project at once."""
        await self._store.revoke((await self._find(workspace_id, grant_id)).binding_id)

    async def binding_for(self, workspace_id: str, project_id: str, prefer: str = "") -> Binding:
        """The per-Project Binding through which a covering grant applies."""
        covering = [r for r in await self._records(workspace_id) if _terms(r).covers(project_id)]
        if not covering:
            raise ModelAccessNotGranted("no model access is granted for this Workspace and Project")
        covering.sort(key=lambda r: (_misses(_terms(r), project_id, prefer), r.created_at))
        grant = covering[0]
        ref, key, provider = self._spend(workspace_id, grant.credential_refs[0])
        self._effects.credentials.add(
            workspace_id=workspace_id,
            project_id=project_id,
            record=CredentialRecord(
                key_id=ref, provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER, api_key=key
            ),
        )
        config: dict[str, object] = {
            MODEL_ACCESS_GRANT_KEY: grant.binding_id,
            ALLOWED_MODELS_KEY: list(_terms(grant).models_for(project_id)),
        }
        if provider is not None:
            config[PROVIDER_BASE_URL_KEY] = provider.base_url
            config[PROVIDER_ORGANIZATION_KEY] = provider.organization
            config[PROVIDER_PROJECT_KEY] = provider.project
        digest = _use_digest(project_id, ref, config)
        return await self._store.put(
            Binding(
                binding_id=f"{_USE}{grant.binding_id.removeprefix(_GRANT)}:{digest}",
                workspace_id=workspace_id,
                project_id=project_id,
                capability=MODEL_CHAT_CAPABILITY,
                config=config,
                credential_refs=(ref,),
                created_at=grant.created_at,
            )
        )

    def _grant_ref(self, workspace_id: str) -> str:
        if self._connections is not None and self._connections.connected(workspace_id):
            return WORKSPACE_PROVIDER_CREDENTIAL_REF
        self._key(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF)
        return DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF

    def _spend(
        self, workspace_id: str, recorded_ref: str
    ) -> tuple[str, str, GatewayEndpoint | None]:
        if self._connections is not None and self._connections.connected(workspace_id):
            endpoint = self._connections.endpoint(workspace_id)
            return WORKSPACE_PROVIDER_CREDENTIAL_REF, endpoint.api_key, endpoint
        return recorded_ref, self._key(recorded_ref), None

    def workspace_has_provider(self, workspace_id: str) -> bool:
        return self._connections is not None and self._connections.connected(workspace_id)

    async def discover_models(self, workspace_id: str) -> ModelDiscovery:
        """List models from the Workspace provider, else the deployment gateway."""
        if self.workspace_has_provider(workspace_id):
            assert self._connections is not None
            found = await self._connections.discover(workspace_id)
            return found.model_copy(update={"source": "workspace"})
        if self._gateway is not None and self._gateway.base_url.strip():
            return await discover_gateway_models(self._gateway)
        return ModelDiscovery(
            source="none",
            error=DiscoveryFailure(
                kind="not_configured",
                message="No model provider is connected for this Workspace.",
            ),
        )


def _use_digest(project_id: str, credential_ref: str, config: dict[str, object]) -> str:
    """Identity for one derived Binding. A changed spend target gets a new id."""
    models = config.get(ALLOWED_MODELS_KEY, [])
    model_text = ",".join(str(item) for item in models) if isinstance(models, list) else ""
    material = "\n".join(
        (
            project_id,
            credential_ref,
            str(config.get(PROVIDER_BASE_URL_KEY, "")),
            str(config.get(PROVIDER_ORGANIZATION_KEY, "")),
            str(config.get(PROVIDER_PROJECT_KEY, "")),
            model_text,
        )
    )
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def _misses(terms: ModelAccessTerms, project_id: str, prefer: str) -> bool:
    """Whether ``prefer`` is outside this grant. An empty model list allows every model."""
    allowed = terms.models_for(project_id)
    return bool(prefer) and bool(allowed) and prefer not in allowed


def _age(grant: ModelAccessGrant) -> datetime:
    return grant.created_at


def wire_model_access(
    config: AgentConfig, effects: CapabilityEffectContext, projects: ProjectScopeStore
) -> WorkspaceModelAccess:
    """Compose Workspace model access over the deployment's gateway credential."""
    keys = {DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF: config.litellm_key}
    return WorkspaceModelAccess(effects, projects, keys)
