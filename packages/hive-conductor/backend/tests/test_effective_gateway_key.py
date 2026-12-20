"""The one effective model-gateway credential reaches every runtime consumer (#1824).

Three contracts are pinned here:

1. **The effective-key precedence matrix** (`services.secrets.effective_llm_gateway_key`):
   vault ``MAISTRO_LLM_API_KEY`` -> settings/env ``MAISTRO_LLM_API_KEY`` ->
   vault/env ``LITELLM_API_KEY`` -> supported proxy aliases
   (``LITELLM_PROXY_KEY``, then ``LITELLM_MASTER_KEY``) -> ``None``. An empty
   value at any layer is *unset* and falls through; a conflict resolves to the
   earlier layer; nothing is ever synthesized.

2. **No placeholder credential, no adapter-local dispatch door** (#1824
   removes ``sk-noop``; #1084 removes the legacy client that bore it): the
   embedded runtime composes no HTTP model client of its own -- roster and
   off-roster calls cross the governed Invocation boundary -- and an
   unconfigured deployment has no key at all, never a fake token a real
   gateway can only answer 401.

3. **One contract, two doors**: the canonical governed egress endpoint
   (`services.governed_model._endpoint`) resolves the same credential through
   the same contract as the embedded runtime, so the doors cannot drift onto
   different credentials.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from config import Settings

#: Every alias the matrix reads, cleared so a test's result reflects only the
#: variables it states itself.
_KEY_ENV_VARS = (
    "MAISTRO_LLM_API_KEY",
    "LITELLM_API_KEY",
    "LITELLM_PROXY_KEY",
    "LITELLM_MASTER_KEY",
)


@pytest.fixture(autouse=True)
def _no_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _KEY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _no_vault():
    """No vault is available unless a test installs one (SPEC-003 legs)."""
    import services.foundation as f

    prev = f._singleton
    f._singleton = None
    yield
    f._singleton = prev


class _FakeVault:
    def __init__(self, secrets: dict[str, str]) -> None:
        self._secrets = secrets

    def use(self, name: str, callback):
        if name not in self._secrets:
            raise KeyError(name)
        return callback(self._secrets[name])


class _FakeFoundation:
    def __init__(self, vault) -> None:
        self.vault = vault
        self.vault_available = True


def _settings(**kwargs: Any) -> Settings:
    # `_env_file=None`: a developer checkout's .env must not answer for the
    # matrix a test is stating.
    return Settings(_env_file=None, **kwargs)


class TestEffectiveKeyMatrix:
    def test_only_maistro_llm_api_key_is_used(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "sk-maistro-only")
        assert effective_llm_gateway_key(_settings()) == "sk-maistro-only"

    def test_only_litellm_api_key_is_used(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("LITELLM_API_KEY", "sk-litellm-only")
        assert effective_llm_gateway_key(_settings()) == "sk-litellm-only"

    def test_supported_proxy_alias_proxy_key_is_used(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("LITELLM_PROXY_KEY", "sk-proxy-alias")
        assert effective_llm_gateway_key(_settings()) == "sk-proxy-alias"

    def test_supported_proxy_alias_master_key_is_used(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("LITELLM_MASTER_KEY", "sk-master-alias")
        assert effective_llm_gateway_key(_settings()) == "sk-master-alias"

    def test_proxy_key_alias_outranks_master_key_alias(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("LITELLM_MASTER_KEY", "sk-master-alias")
        monkeypatch.setenv("LITELLM_PROXY_KEY", "sk-proxy-alias")
        assert effective_llm_gateway_key(_settings()) == "sk-proxy-alias"

    def test_vault_maistro_key_outranks_every_env_alias(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import services.foundation as f
        from services.secrets import effective_llm_gateway_key

        f._singleton = _FakeFoundation(
            _FakeVault(
                {"MAISTRO_LLM_API_KEY": "sk-from-vault", "LITELLM_API_KEY": "sk-vault-litellm"}
            )
        )
        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "sk-from-env")
        monkeypatch.setenv("LITELLM_API_KEY", "sk-litellm-env")
        assert effective_llm_gateway_key(_settings()) == "sk-from-vault"

    def test_vault_litellm_key_outranks_env_aliases(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import services.foundation as f
        from services.secrets import effective_llm_gateway_key

        f._singleton = _FakeFoundation(_FakeVault({"LITELLM_API_KEY": "sk-vault-litellm"}))
        monkeypatch.setenv("LITELLM_PROXY_KEY", "sk-proxy-alias")
        assert effective_llm_gateway_key(_settings()) == "sk-vault-litellm"

    def test_conflicting_maistro_and_litellm_resolve_to_maistro(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "sk-maistro-wins")
        monkeypatch.setenv("LITELLM_API_KEY", "sk-litellm-loses")
        assert effective_llm_gateway_key(_settings()) == "sk-maistro-wins"

    def test_empty_value_falls_through_to_the_next_layer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A blanked variable is *unset*: it must not shadow a configured one.

        The shipped compose file emits ``MAISTRO_LLM_API_KEY=${MAISTRO_LLM_API_KEY:-}``,
        so an unset operator key arrives as an empty string while
        ``LITELLM_API_KEY`` carries the real credential.
        """
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "")
        monkeypatch.setenv("LITELLM_API_KEY", "sk-litellm-answers")
        assert effective_llm_gateway_key(_settings()) == "sk-litellm-answers"

    def test_no_configuration_is_none_not_empty(self) -> None:
        from services.secrets import effective_llm_gateway_key

        assert effective_llm_gateway_key(_settings()) is None


class TestNoPlaceholderCredential:
    """#1824 removes `sk-noop`; #1084 removes the client that bore it.

    The legacy ``_HttpOpenAILLMClient`` was the only hive-side code that could
    synthesize or carry a placeholder credential, because it was the only
    model dispatch door the adapter owned. The #1084 convergence deleted that
    door: roster and off-roster model calls cross the governed Invocation
    boundary through the Container's canonical model-chat client. These tests
    pin the structural form of both removals, so neither the placeholder nor
    an unrecorded transport can return quietly.
    """

    def test_adapter_defines_no_legacy_http_client(self) -> None:
        """The #1824 refusal tests' subject is gone, and stays gone."""
        import adapters.maistro_core as adapter

        assert not hasattr(adapter, "_HttpOpenAILLMClient"), (
            "an adapter-local model client is an unrecorded dispatch door; "
            "model egress crosses the governed Invocation boundary (#1084)"
        )

    def test_adapter_source_bears_no_placeholder_credential(self) -> None:
        """No placeholder literal -- and no HTTP headers of its own -- exists
        anywhere in the adapter: transport belongs to the governed provider
        adapters, and the adapter composes none."""
        import inspect

        import adapters.maistro_core as adapter

        source = inspect.getsource(adapter)
        assert "sk-noop" not in source
        assert "Authorization" not in source, (
            "the adapter composes no HTTP dispatch of its own (#1084)"
        )

    def test_adapter_imports_no_private_transport(self) -> None:
        """`shared_client` was the legacy client's transport seam; the
        converged adapter owns no transport at all."""
        import adapters.maistro_core as adapter

        assert "shared_client" not in vars(adapter)

    def test_runtime_key_flows_through_the_one_contract(self) -> None:
        """The adapter resolves its credential through the effective-key
        contract, never by assembling the alias chain beneath it (#1824)."""
        import inspect

        import adapters.maistro_core as adapter

        source = inspect.getsource(adapter)
        assert "effective_llm_gateway_key" in source
        assert "maistro_llm_api_key" not in source.replace("effective_llm_gateway_key", ""), (
            "the adapter must not bypass the one-contract precedence matrix"
        )

    async def test_runtime_builds_the_roster_client_with_the_effective_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only LITELLM_API_KEY stated: the roster's governed client and the
        governed egress endpoint both carry it -- and the placeholder is gone."""
        from adapters.maistro_core import _construct_runtime

        monkeypatch.setenv("LITELLM_API_KEY", "sk-effective-key")
        container = SimpleNamespace(
            prompt_manager=object(),
            context_assembly_policy=object(),
            context_builder=object(),
            warden=object(),
            sentinel=object(),
            learning_store=object(),
            learning_extractor=object(),
            outcome_store=object(),
            session_store=object(),
            quota_tracker=object(),
            capability_effects=object(),
            provider_registry=object(),
            llm_router=object(),
            # The canonical client the Container composes; None keeps the
            # fallback composition under test (#1084 seam).
            model_chat_client=None,
            a2a_delegator=object(),
            agents={},
            # The real Container always carries these; the merged
            # _construct_runtime reads them (#1152, #1824 merge).
            run_store=None,
            provider_adapter_catalog=None,
            # M4-B slice 4: the bridge reads the promotion door off the
            # container (None = no door; the real Container always carries it).
            learning_promoter=None,
            # #847: the adapter threads the container's canonical audit log into
            # create_agents, so a faithful Container stub must carry it too.
            audit_log=None,
        )
        captured: dict[str, Any] = {}

        async def fake_create_container(config):
            return container

        async def fake_create_agents(**kwargs):
            captured.update(kwargs)
            return {}

        monkeypatch.setattr("maistro.container.create_container", fake_create_container)
        monkeypatch.setattr("maistro.agents.factory.create_agents", fake_create_agents)

        runtime = await _construct_runtime(_settings(litellm_api_base="http://gw.test/v1"))

        assert captured["admitted_calls"]._endpoint.api_key == "sk-effective-key"
        # The roster's client is the admitted governed client composed over
        # the configured gateway, carrying the effective credential (#1084).
        assert runtime.llm._calls._endpoint.api_key == "sk-effective-key"
        # The two doors share one endpoint object: they cannot drift.
        assert runtime.governed_egress._endpoint is captured["admitted_calls"]._endpoint

    async def test_unconfigured_runtime_holds_no_key_at_all(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Empty configuration -> empty key everywhere, never `sk-noop`."""
        from adapters.maistro_core import _construct_runtime

        container = SimpleNamespace(
            prompt_manager=object(),
            context_assembly_policy=object(),
            context_builder=object(),
            warden=object(),
            sentinel=object(),
            learning_store=object(),
            learning_extractor=object(),
            outcome_store=object(),
            session_store=object(),
            quota_tracker=object(),
            capability_effects=object(),
            provider_registry=object(),
            llm_router=object(),
            model_chat_client=None,
            a2a_delegator=object(),
            agents={},
            run_store=None,
            provider_adapter_catalog=None,
            # M4-B slice 4: the bridge reads the promotion door off the
            # container (None = no door; the real Container always carries it).
            learning_promoter=None,
            # #847: the adapter reads container.audit_log when building the
            # agent roster; the real Container always carries it.
            audit_log=None,
        )

        async def fake_create_container(config):
            return container

        async def fake_create_agents(**kwargs):
            return {}

        monkeypatch.setattr("maistro.container.create_container", fake_create_container)
        monkeypatch.setattr("maistro.agents.factory.create_agents", fake_create_agents)

        runtime = await _construct_runtime(_settings(litellm_api_base="http://gw.test/v1"))

        assert runtime.llm._calls._endpoint.api_key == ""
        assert runtime.governed_egress._endpoint.api_key == ""


class TestGovernedEndpointUsesTheContract:
    def test_endpoint_resolves_the_effective_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import config
        from services.governed_model import _endpoint

        monkeypatch.setenv("LITELLM_API_BASE", "http://gw.test/v1")
        monkeypatch.setenv("LITELLM_PROXY_KEY", "sk-proxy-alias")
        # `get_settings` caches: an earlier test in a full-suite run can leave
        # a Settings carrying its own gateway key. State the env, then resolve
        # through exactly that construction (same hygiene as the sibling
        # one-contract test below).
        config.get_settings.cache_clear()
        try:
            endpoint = _endpoint()
        finally:
            config.get_settings.cache_clear()
        assert endpoint.api_key == "sk-proxy-alias"

    def test_endpoint_and_runtime_key_cannot_disagree(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both doors resolve through one contract: same env, same key."""
        import config
        from services.governed_model import _endpoint
        from services.secrets import effective_llm_gateway_key

        monkeypatch.setenv("LITELLM_API_BASE", "http://gw.test/v1")
        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "sk-one-contract")
        # `get_settings` caches; the test states the env first, then resolves
        # both doors through that exact construction.
        config.get_settings.cache_clear()
        try:
            assert _endpoint().api_key == effective_llm_gateway_key(config.get_settings())
        finally:
            config.get_settings.cache_clear()


class TestOneMatrixAcrossCompositions:
    """#2247: the engine (maistro-server) and Hive must answer "which key does
    model egress authenticate with?" identically. The precedence decision now
    lives in one canonical core function
    (`maistro.config.gateway_key.effective_gateway_key`); Hive's contract and
    the engine's `_gateway_credential` both order their legs through it, so a
    deployment stating `MAISTRO_LLM_API_KEY` and `LITELLM_API_KEY`
    differently can no longer get split-brain credential state.

    These tests pin the Hive side of that: the wrapper delegates to the core
    matrix (never reassembles an alias chain of its own), and its answer is
    exactly what the shared contract resolves for the same environment.
    """

    def test_the_contract_delegates_to_the_shared_core_matrix(self) -> None:
        """The ordering is decided in core, not reassembled here: the wrapper
        names the shared function and no longer walks the alias chain by
        hand."""
        import inspect

        import services.secrets as secrets_module

        source = inspect.getsource(secrets_module)
        assert "effective_gateway_key(" in source, (
            "effective_llm_gateway_key must order its legs through the one "
            "canonical matrix in maistro.config.gateway_key (#2247)"
        )
        # The private reassembly the delegation replaced must stay gone.
        assert 'for alias in ("LITELLM_PROXY_KEY", "LITELLM_MASTER_KEY")' not in source

    def test_conflicting_aliases_resolve_identically_in_both_compositions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The split-brain regression (#2247): both aliases stated, differing.

        Hive's answer must be exactly what the shared core matrix resolves
        from the same environment — which is also what the engine's
        `_gateway_credential` resolves (pinned on the maistro-server side),
        so the two compositions cannot select different credentials."""
        import os

        from services.secrets import effective_llm_gateway_key

        from maistro.config.gateway_key import effective_gateway_key

        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "sk-maistro-wins")
        monkeypatch.setenv("LITELLM_API_KEY", "sk-litellm-loses")

        settings = _settings()
        resolved = effective_llm_gateway_key(settings)
        assert resolved == "sk-maistro-wins"
        assert resolved == effective_gateway_key(
            maistro_key=os.environ.get("MAISTRO_LLM_API_KEY"),
            litellm_key=os.environ.get("LITELLM_API_KEY"),
            proxy_alias=os.environ.get("LITELLM_PROXY_KEY"),
            master_alias=os.environ.get("LITELLM_MASTER_KEY"),
        )

    def test_a_blanked_alias_falls_through_in_both_compositions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Empty is *unset* through the shared matrix in Hive too: the
        compose-emitted blank operator key never shadows a configured
        gateway alias."""
        import os

        from services.secrets import effective_llm_gateway_key

        from maistro.config.gateway_key import effective_gateway_key

        monkeypatch.setenv("MAISTRO_LLM_API_KEY", "")
        monkeypatch.setenv("LITELLM_API_KEY", "sk-litellm-answers")

        settings = _settings()
        resolved = effective_llm_gateway_key(settings)
        assert resolved == "sk-litellm-answers"
        assert resolved == effective_gateway_key(
            maistro_key=os.environ.get("MAISTRO_LLM_API_KEY"),
            litellm_key=os.environ.get("LITELLM_API_KEY"),
            proxy_alias=os.environ.get("LITELLM_PROXY_KEY"),
            master_alias=os.environ.get("LITELLM_MASTER_KEY"),
        )

    def test_a_winning_leg_is_resolved_without_touching_the_ones_beneath(
        self,
    ) -> None:
        """Regression (#2247 round): the wrapper must hand its settings-backed
        legs over as resolvers, not eagerly resolved values. An eager
        `litellm_key=litellm_api_key(settings)` argument read the alias
        beneath a winning operator key — opening `LITELLM_API_KEY`'s vault
        name and reading `Settings.litellm_api_key` even when the operator
        key answered — and AttributeError'd on duck-typed settings that only
        carry the aliases the deployment actually states (the stub in
        test_provider_pin_registration.py). Leg resolution stays as lazy as
        the pre-#2247 chain it replaced; only the ordering moved to core."""

        class _OperatorKeyOnlySettings:
            """Exactly the #2185 provider-pin stub: one alias, no others."""

            maistro_llm_api_key = "sk-operator-answers"

            @property
            def litellm_api_key(self) -> str:  # pragma: no cover - proves non-eagerness
                raise AssertionError("a winning earlier leg must not read the alias beneath it")

        from services.secrets import effective_llm_gateway_key

        assert effective_llm_gateway_key(_OperatorKeyOnlySettings()) == "sk-operator-answers"
