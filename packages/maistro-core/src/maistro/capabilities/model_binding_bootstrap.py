"""Bootstrap operator-declared model Bindings into one canonical effect context.

Provider discovery and authorization are deliberately separate. A configured
model becomes selectable only after an explicit Workspace/Project Binding is
loaded here; no Provider registry entry auto-authorizes itself.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
)
from maistro.credentials.types import CredentialRecord
from maistro.types.config import AgentConfig, ModelBindingConfig
from maistro.types.errors import ConfigError

logger = logging.getLogger(__name__)


async def bootstrap_model_bindings(
    config: AgentConfig,
    effects: CapabilityEffectContext,
) -> tuple[Binding, ...]:
    """Load configured ``model.chat`` Bindings into ``effects``.

    The returned immutable snapshots are informational. Authorization lives in
    ``effects.bindings`` and remains fail-closed when ``config.model_bindings``
    is empty. A declaration with no ``workspace_id`` inherits the deployment's
    canonical Workspace; Project scope is always explicit.

    ``AgentConfig.litellm_key`` is the deployment's physical gateway secret. It
    is registered in the scoped credential router under one non-secret default
    key id; a Binding with no explicit ``credential_refs`` authorizes exactly
    that id. Fleet deployments state one key per pool in
    ``AgentConfig.provider_gateway_keys`` (#2614); each entry is registered
    under its own reference id (e.g. ``litellm-gateway:zai``) so a
    family-provisioned Binding authenticates to its own pool. Explicit refs
    are preserved unchanged, so configuration can narrow or rotate credentials
    without this bootstrap silently widening authority.

    A Binding that names a ref this bootstrap never registers -- anything
    outside the default id and ``provider_gateway_keys`` -- is refused here
    rather than loaded (#1079 Finding 4). Production configuration has no
    surface to register a credential under any other reference id, so letting
    such a declaration through would authorize a Binding that can never
    acquire a credential: every call would reach ``CredentialScopeError`` at
    runtime instead of a clear failure at startup, while the config itself
    looked like a valid narrowing/rotation setup.

    Durable stores may already contain the same Binding from a prior process.
    Preserve that record's ``created_at`` so reloading unchanged operator
    configuration is idempotent while any authority-changing field still trips
    the store's immutability check.
    """

    loaded: list[Binding] = []
    for declared in config.model_bindings:
        workspace_id = declared.workspace_id.strip() or config.workspace_id
        credential_refs = _resolved_credential_refs(config, declared)
        _register_gateway_credentials(config, declared, effects, workspace_id)

        existing = await effects.bindings.get(declared.binding_id)
        values: dict[str, Any] = {
            "binding_id": declared.binding_id,
            "workspace_id": workspace_id,
            "project_id": declared.project_id,
            "node_id": declared.node_id,
            "capability": MODEL_CHAT_CAPABILITY,
            "provider_name": declared.provider_name,
            "disabled": declared.disabled,
            # Non-secret family/pool configuration declared by the operator
            # (#2614): carried through so the persisted ResolvedBinding
            # snapshot records the provisioning decision, not just the pin.
            "config": dict(declared.config),
            "credential_refs": credential_refs,
            "policy_refs": declared.policy_refs,
        }
        if existing is not None:
            values["created_at"] = existing.created_at
        binding = Binding.model_validate(values)
        loaded.append(await effects.bindings.put(binding))
    if isinstance(config, AgentConfig) and config.evaluator_binding.strip():
        evaluator_id = config.evaluator_binding.strip()
        if await effects.bindings.get(evaluator_id) is None:
            logger.warning(
                "evaluator_binding_not_registered_at_boot binding_id=%s",
                evaluator_id,
            )
    return tuple(loaded)


def _pool_keys(config: AgentConfig) -> dict[str, str]:
    """The deployment's per-pool gateway credentials (#2614).

    getattr: the field postdates the function, and composition-root tests
    pass duck-typed config doubles; a real AgentConfig always carries it.
    Missing reads as "no pool keys configured".
    """

    return getattr(config, "provider_gateway_keys", None) or {}


def _resolved_credential_refs(config: AgentConfig, declared: ModelBindingConfig) -> tuple[str, ...]:
    """The Binding's credential refs, fail-closed against the registrable set.

    The default ref widens nothing: it is substituted only when the operator
    named no refs and a physical key exists to register. A named ref this
    bootstrap never registers is refused (#1079 Finding 4) unless the Binding
    is disabled: the kill-switch exemption (#2614) — a disabled Binding
    resolves its identity but authorizes nothing (#56), so the runtime-failure
    mode cannot occur while it stays disabled. Dormant fleet rows ship with
    per-pool refs before their keys are configured; arming one without its
    key still fails per call (CredentialScopeError), never silently routes
    elsewhere.
    """

    provider_gateway_keys = _pool_keys(config)
    registrable = {DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF, *provider_gateway_keys}
    unregistrable = [ref for ref in declared.credential_refs if ref not in registrable]
    if unregistrable and not declared.disabled:
        raise ConfigError(
            f"model Binding {declared.binding_id!r} declares credential_refs="
            f"{declared.credential_refs!r}, but this deployment's bootstrap only ever "
            f"registers credentials under {sorted(registrable)!r}: the default "
            "gateway credential (AgentConfig.litellm_key under "
            f"{DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF!r}) plus one credential per "
            "entry of AgentConfig.provider_gateway_keys. There is no production "
            f"configuration surface that registers a credential under {unregistrable!r}, "
            "so this Binding would authorize nothing and every call through it "
            "would fail at runtime with CredentialScopeError. Remove the unknown "
            "refs, name a registered pool ref, or configure the pool's key in "
            "provider_gateway_keys."
        )
    if declared.credential_refs or not config.litellm_key:
        return declared.credential_refs
    return (DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,)


def _register_gateway_credentials(
    config: AgentConfig,
    declared: ModelBindingConfig,
    effects: CapabilityEffectContext,
    workspace_id: str,
) -> None:
    """Register the deployment's gateway credentials in the Binding's scope.

    Per-pool credentials (#2614) land under the exact reference id a Binding
    names, so a family-provisioned Binding authenticates to its own pool
    instead of funneling through the deployment's single default key; the
    default key registers beside them exactly as before.
    """

    for ref, key in _pool_keys(config).items():
        if not key:
            continue
        effects.credentials.add(
            workspace_id=workspace_id,
            project_id=declared.project_id,
            record=CredentialRecord(
                key_id=ref,
                provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
                api_key=key,
            ),
        )
    if config.litellm_key:
        effects.credentials.add(
            workspace_id=workspace_id,
            project_id=declared.project_id,
            record=CredentialRecord(
                key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
                provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
                api_key=config.litellm_key,
            ),
        )


__all__ = ["bootstrap_model_bindings"]
