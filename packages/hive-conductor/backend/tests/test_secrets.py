"""services/secrets.py — vault-first secret resolution (SPEC-003)."""

from __future__ import annotations

import inspect
import pathlib
import sys
from types import SimpleNamespace

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import services.foundation as foundation_mod  # noqa: E402
from services.secrets import (  # noqa: E402
    effective_llm_gateway_key,
    litellm_api_key,
    maistro_llm_api_key,
    resolve_secret,
)


class _FakeVault:
    def __init__(self, secrets: dict[str, str]) -> None:
        self._secrets = secrets

    def use(self, name: str, callback):
        if name not in self._secrets:
            raise KeyError(name)
        return callback(self._secrets[name])


class _FakeFoundation:
    def __init__(self, vault, *, vault_available: bool) -> None:
        self.vault = vault
        self.vault_available = vault_available


@pytest.fixture(autouse=True)
def _reset_singleton():
    import services.foundation as f

    prev = f._singleton
    f._singleton = None
    yield
    f._singleton = prev


def test_resolve_secret_prefers_vault(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.foundation as f
    from services.secrets import resolve_secret

    f._singleton = _FakeFoundation(_FakeVault({"K": "from-vault"}), vault_available=True)
    monkeypatch.setenv("K", "from-env")
    assert resolve_secret("K", config_value="from-config", env_var="K") == "from-vault"


def test_resolve_secret_falls_back_to_config_then_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.secrets import resolve_secret

    monkeypatch.setenv("K", "from-env")
    assert resolve_secret("K", config_value="from-config", env_var="K") == "from-config"
    assert resolve_secret("K", config_value=None, env_var="K") == "from-env"


def test_resolve_secret_no_vault_no_value_returns_none() -> None:
    from services.secrets import resolve_secret

    assert resolve_secret("MISSING_KEY") is None


def test_resolve_secret_required_and_missing_raises() -> None:
    from services.secrets import resolve_secret

    with pytest.raises(SystemExit, match="SECRET_MISSING: MISSING_KEY"):
        resolve_secret("MISSING_KEY", required=True)


def test_resolve_secret_required_and_present_in_vault_does_not_raise() -> None:
    import services.foundation as f
    from services.secrets import resolve_secret

    f._singleton = _FakeFoundation(_FakeVault({"K": "v"}), vault_available=True)
    assert resolve_secret("K", required=True) == "v"


def test_vault_unavailable_falls_through_to_config(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.foundation as f
    from services.secrets import resolve_secret

    f._singleton = _FakeFoundation(_FakeVault({"K": "from-vault"}), vault_available=False)
    assert resolve_secret("K", config_value="from-config") == "from-config"


def test_secrets_vault_miss_kwonly_defaults_and_effective_gateway_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kills L37 ExceptionReplacer, L43/L72/L128 *,->/,, L72/L128 required=False, L116/L119/L121/L123."""
    for fn, kw_name in (
        (resolve_secret, "config_value"),
        (litellm_api_key, "required"),
        (maistro_llm_api_key, "required"),
    ):
        assert inspect.signature(fn).parameters[kw_name].kind is inspect.Parameter.KEYWORD_ONLY

    # L37: available vault missing key catches KeyError and falls back to config.
    foundation_mod._singleton = _FakeFoundation(_FakeVault({}), vault_available=True)
    assert resolve_secret("ABSENT", config_value="fallback") == "fallback"

    # Clear all gateway env vars for clean precedence checks.
    for var in (
        "MAISTRO_LLM_API_KEY",
        "LITELLM_API_KEY",
        "LITELLM_PROXY_KEY",
        "LITELLM_MASTER_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    empty = SimpleNamespace(litellm_api_key=None, maistro_llm_api_key=None)
    # L72/L128 default required=False returns None rather than raising SystemExit.
    assert litellm_api_key(empty) is None  # type: ignore[arg-type]
    assert maistro_llm_api_key(empty) is None  # type: ignore[arg-type]
    assert effective_llm_gateway_key(empty) is None  # type: ignore[arg-type]

    # Precedence: LITELLM_MASTER_KEY < LITELLM_PROXY_KEY < litellm_api_key < maistro_llm_api_key.
    monkeypatch.setenv("LITELLM_MASTER_KEY", "master-key")
    assert effective_llm_gateway_key(empty) == "master-key"  # type: ignore[arg-type]

    monkeypatch.setenv("LITELLM_PROXY_KEY", "proxy-key")
    assert effective_llm_gateway_key(empty) == "proxy-key"  # type: ignore[arg-type]

    with_litellm = SimpleNamespace(litellm_api_key="litellm-key", maistro_llm_api_key=None)
    assert effective_llm_gateway_key(with_litellm) == "litellm-key"  # type: ignore[arg-type]

    with_maistro = SimpleNamespace(litellm_api_key="litellm-key", maistro_llm_api_key="maistro-key")
    assert effective_llm_gateway_key(with_maistro) == "maistro-key"  # type: ignore[arg-type]
