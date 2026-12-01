"""Coverage for `bootstrap_model_bindings` (#1079/#1091).

Loading an operator-declared `model.chat` Binding is the only way a
Workspace/Project gains authority to call the governed model gateway -- these
tests pin both branch points the diff-coverage floor flagged:

- whether a declared Binding's `credential_refs` are widened to the
  deployment's default gateway credential (only when the operator named none
  *and* a physical `litellm_key` exists to register), and
- whether a reload preserves an already-registered Binding's `created_at`
  (idempotent operator config reload) versus minting a fresh one (first load).
"""

from __future__ import annotations

import pytest

from maistro.capabilities.effect_context import new_in_memory_effect_context
from maistro.capabilities.model_binding_bootstrap import bootstrap_model_bindings
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_CHAT_CAPABILITY,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
)
from maistro.types.config import AgentConfig, ModelBindingConfig
from maistro.types.errors import ConfigError


def _config(*, litellm_key: str = "", bindings: tuple[ModelBindingConfig, ...] = ()) -> AgentConfig:
    return AgentConfig(litellm_key=litellm_key, model_bindings=list(bindings), workspace_id="ws-1")


async def test_bootstrap_defaults_credential_refs_when_none_declared() -> None:
    """Arc 60 True: no operator-named refs, but a physical key exists -- the
    Binding is authorized for exactly the one default gateway credential id,
    never a blanket "everything this workspace holds"."""

    effects = new_in_memory_effect_context()
    config = _config(
        litellm_key="sk-gateway",
        bindings=(ModelBindingConfig(binding_id="b1", project_id="p1"),),
    )

    loaded = await bootstrap_model_bindings(config, effects)

    assert len(loaded) == 1
    assert loaded[0].credential_refs == (DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,)
    assert loaded[0].workspace_id == "ws-1"  # blank declared workspace_id inherits config's
    assert loaded[0].capability == MODEL_CHAT_CAPABILITY

    record = await effects.credentials.acquire(
        workspace_id="ws-1",
        project_id="p1",
        provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
        credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
    )
    assert record.key_id == DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF
    assert record.api_key == "sk-gateway"


async def test_bootstrap_preserves_explicit_default_credential_ref() -> None:
    """Arc 60 False: an operator who already named the default ref explicitly
    is never silently rewritten -- the exact declared tuple survives."""

    effects = new_in_memory_effect_context()
    config = _config(
        litellm_key="sk-gateway",
        bindings=(
            ModelBindingConfig(
                binding_id="b1",
                project_id="p1",
                credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
            ),
        ),
    )

    loaded = await bootstrap_model_bindings(config, effects)

    assert loaded[0].credential_refs == (DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,)


async def test_bootstrap_refuses_a_custom_credential_ref_nothing_can_register() -> None:
    """#1079 Finding 4: production has no surface that registers a credential
    under any ref but the default gateway one -- a Binding naming a custom ref
    must fail fast at startup, not authorize a call that can only ever reach
    CredentialScopeError at runtime."""

    effects = new_in_memory_effect_context()
    config = _config(
        litellm_key="sk-gateway",
        bindings=(
            ModelBindingConfig(binding_id="b1", project_id="p1", credential_refs=("custom-ref",)),
        ),
    )

    with pytest.raises(ConfigError, match="custom-ref"):
        await bootstrap_model_bindings(config, effects)


async def test_bootstrap_refuses_a_custom_credential_ref_even_without_a_gateway_key() -> None:
    """The refusal does not depend on a physical ``litellm_key`` being set --
    a custom ref is unregistrable either way, so the failure must be just as
    fast and just as clear when no gateway key exists at all."""

    effects = new_in_memory_effect_context()
    config = _config(
        bindings=(
            ModelBindingConfig(binding_id="b1", project_id="p1", credential_refs=("custom-ref",)),
        ),
    )

    with pytest.raises(ConfigError, match="custom-ref"):
        await bootstrap_model_bindings(config, effects)


async def test_bootstrap_skips_credential_registration_without_a_gateway_key() -> None:
    """No `litellm_key` means nothing physical to register: the declared
    Binding still loads, but its refs (here, none) pass through untouched and
    no credential pool is created for it."""

    effects = new_in_memory_effect_context()
    config = _config(bindings=(ModelBindingConfig(binding_id="b1", project_id="p1"),))

    loaded = await bootstrap_model_bindings(config, effects)

    assert loaded[0].credential_refs == ()
    assert (
        effects.credentials.pool_for(
            workspace_id="ws-1", project_id="p1", provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER
        )
        is None
    )


async def test_bootstrap_first_load_creates_a_fresh_binding() -> None:
    """Arc 74 False: nothing registered yet, so no `created_at` is carried
    over -- the store mints its own on first `put`."""

    effects = new_in_memory_effect_context()
    config = _config(bindings=(ModelBindingConfig(binding_id="b1", project_id="p1"),))

    loaded = await bootstrap_model_bindings(config, effects)

    stored = await effects.bindings.get("b1")
    assert stored is not None
    assert stored.created_at == loaded[0].created_at


async def test_bootstrap_reload_is_idempotent_and_preserves_created_at() -> None:
    """Arc 74 True: reloading identical operator configuration on a later
    process start must not trip the store's immutability check -- the second
    pass has to carry forward the first pass's `created_at` exactly."""

    effects = new_in_memory_effect_context()
    config = _config(bindings=(ModelBindingConfig(binding_id="b1", project_id="p1"),))

    first = await bootstrap_model_bindings(config, effects)
    second = await bootstrap_model_bindings(config, effects)

    assert second[0].created_at == first[0].created_at
    assert second[0] == first[0]


async def test_bootstrap_loads_every_declared_binding() -> None:
    effects = new_in_memory_effect_context()
    config = _config(
        bindings=(
            ModelBindingConfig(binding_id="b1", project_id="p1"),
            ModelBindingConfig(binding_id="b2", project_id="p2", node_id="node-9"),
        )
    )

    loaded = await bootstrap_model_bindings(config, effects)

    assert [b.binding_id for b in loaded] == ["b1", "b2"]
    assert loaded[1].node_id == "node-9"


async def test_bootstrap_with_no_declared_bindings_returns_empty_and_stays_fail_closed() -> None:
    effects = new_in_memory_effect_context()
    config = _config()

    loaded = await bootstrap_model_bindings(config, effects)

    assert loaded == ()
    with pytest.raises(Exception):  # noqa: B017 - BindingNotFound, exact type not the point here
        await effects.bindings.resolve(
            "b1",
            workspace_id="ws-1",
            project_id="p1",
            node_id="",
            capability=MODEL_CHAT_CAPABILITY,
        )


# --- fleet pool provisioning (#2614) ----------------------------------------


async def test_bootstrap_carries_declared_config_onto_the_binding() -> None:
    """The family/pool declaration is configuration, not authority: it must
    survive onto the registered Binding so the persisted ResolvedBinding
    snapshot records the provisioning decision."""

    effects = new_in_memory_effect_context()
    config = _config(
        bindings=(
            ModelBindingConfig(
                binding_id="b1",
                project_id="p1",
                provider_name="zai/glm-5.3-flash",
                config={"pool": "zai-coding-plan", "family": "glm"},
            ),
        ),
    )

    loaded = await bootstrap_model_bindings(config, effects)

    assert loaded[0].config == {"pool": "zai-coding-plan", "family": "glm"}
    stored = await effects.bindings.get("b1")
    assert stored is not None
    assert stored.config == {"pool": "zai-coding-plan", "family": "glm"}


async def test_bootstrap_registers_per_pool_credentials_and_authorizes_their_ref() -> None:
    """A fleet pool key registers under its own reference id, and a Binding
    naming that ref keeps exactly it -- the family authenticates to its own
    pool instead of funneling through the deployment's default key."""

    effects = new_in_memory_effect_context()
    config = _config(
        litellm_key="sk-gateway",
        bindings=(
            ModelBindingConfig(
                binding_id="b1",
                project_id="p1",
                provider_name="zai/glm-5.3-flash",
                config={"pool": "zai-coding-plan"},
                credential_refs=("litellm-gateway:zai",),
            ),
        ),
    )
    config.provider_gateway_keys = {"litellm-gateway:zai": "sk-zai-pool"}

    loaded = await bootstrap_model_bindings(config, effects)

    assert loaded[0].credential_refs == ("litellm-gateway:zai",)
    record = await effects.credentials.acquire(
        workspace_id="ws-1",
        project_id="p1",
        provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
        credential_refs=("litellm-gateway:zai",),
    )
    assert record.key_id == "litellm-gateway:zai"
    assert record.api_key == "sk-zai-pool"
    # The default key registers too -- a Binding that names none still works.
    record = await effects.credentials.acquire(
        workspace_id="ws-1",
        project_id="p1",
        provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
        credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
    )
    assert record.api_key == "sk-gateway"


async def test_bootstrap_refuses_an_enabled_binding_naming_an_unregistrable_pool_ref() -> None:
    """#1079 Finding 4 still holds for per-pool refs: an *enabled* Binding
    naming a ref no configured key registers must fail at startup -- arming
    it would only reach CredentialScopeError per call."""

    effects = new_in_memory_effect_context()
    config = _config(
        litellm_key="sk-gateway",
        bindings=(
            ModelBindingConfig(
                binding_id="b1",
                project_id="p1",
                credential_refs=("litellm-gateway:qwen",),
            ),
        ),
    )
    # Only the zai pool has a key: the qwen ref is unregistrable here.
    config.provider_gateway_keys = {"litellm-gateway:zai": "sk-zai-pool"}

    with pytest.raises(ConfigError, match="litellm-gateway:qwen"):
        await bootstrap_model_bindings(config, effects)


async def test_bootstrap_loads_a_disabled_binding_whose_pool_key_is_absent() -> None:
    """The shipped fleet rows are dormant: a disabled Binding authorizes
    nothing (#56), so shipping it before its key exists cannot cause the
    #1079 runtime-failure mode. It loads, keeps its declared refs, and its
    ref becomes registrable once the key is configured. Arming is a NEW
    binding_id -- Bindings are immutable, so the disabled row stays as the
    audit record instead of being flipped in place."""

    effects = new_in_memory_effect_context()
    config = _config(
        bindings=(
            ModelBindingConfig(
                binding_id="b1",
                project_id="p1",
                provider_name="zai/glm-5.3-flash",
                disabled=True,
                config={"pool": "zai-coding-plan"},
                credential_refs=("litellm-gateway:zai",),
            ),
        ),
    )

    loaded = await bootstrap_model_bindings(config, effects)

    assert len(loaded) == 1
    assert loaded[0].disabled is True
    assert loaded[0].credential_refs == ("litellm-gateway:zai",)
    pool = effects.credentials.pool_for(
        workspace_id="ws-1", project_id="p1", provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER
    )
    assert pool is None  # no key configured, nothing registered

    # Arming the pool registers the credential under the same ref an armed,
    # freshly-id'd Binding names; the dormant row reloads unchanged beside it.
    config.provider_gateway_keys = {"litellm-gateway:zai": "sk-zai-pool"}
    config.model_bindings = [
        ModelBindingConfig(
            binding_id="b1",
            project_id="p1",
            provider_name="zai/glm-5.3-flash",
            disabled=True,
            config={"pool": "zai-coding-plan"},
            credential_refs=("litellm-gateway:zai",),
        ),
        ModelBindingConfig(
            binding_id="b1-armed",
            project_id="p1",
            provider_name="zai/glm-5.3-flash",
            config={"pool": "zai-coding-plan"},
            credential_refs=("litellm-gateway:zai",),
        ),
    ]
    reloaded = await bootstrap_model_bindings(config, effects)
    assert [b.binding_id for b in reloaded] == ["b1", "b1-armed"]
    assert reloaded[0].disabled is True
    assert reloaded[1].disabled is False
    assert reloaded[1].credential_refs == ("litellm-gateway:zai",)
    record = await effects.credentials.acquire(
        workspace_id="ws-1",
        project_id="p1",
        provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
        credential_refs=("litellm-gateway:zai",),
    )
    assert record.api_key == "sk-zai-pool"
