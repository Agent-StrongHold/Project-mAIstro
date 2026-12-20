"""Tests for maistro.auth.registry — loading, validation, authentication."""

from __future__ import annotations

import builtins
import os
import tempfile
from pathlib import Path

import pytest

from maistro.auth._types import Scope
from maistro.auth.registry import ServiceKeyRegistry


def _make_registry() -> ServiceKeyRegistry:
    registry = ServiceKeyRegistry()
    registry.load_dict(
        {
            "conductor-router": {
                "key": "sk-svc-conductor-test-key",
                "scopes": ["llm:*", "events:*", "trading:read"],
            },
            "coinswarm": {
                "key": "sk-svc-coinswarm-test-key",
                "scopes": ["trading:*", "events:emit", "llm:chat_completions"],
            },
            "turing": {
                "key": "sk-svc-turing-test-key",
                "scopes": ["turing:*", "events:*", "memory:read"],
            },
        }
    )
    return registry


class TestLoadDict:
    def test_loads_services(self) -> None:
        registry = _make_registry()
        assert len(registry.services) == 3

    def test_scopes_expanded(self) -> None:
        registry = _make_registry()
        conductor = registry.services["conductor-router"]
        assert Scope.CHAT_COMPLETIONS in conductor.scopes
        assert Scope.EVENTS_EMIT in conductor.scopes
        assert Scope.TRADING_READ in conductor.scopes

    def test_skips_no_key(self) -> None:
        registry = ServiceKeyRegistry()
        registry.load_dict({"bad-service": {"scopes": ["llm:*"]}})
        assert len(registry.services) == 0

    def test_authenticate_valid_key(self) -> None:
        registry = _make_registry()
        identity = registry.authenticate("sk-svc-conductor-test-key")
        assert identity is not None
        assert identity.name == "conductor-router"

    def test_authenticate_invalid_key(self) -> None:
        registry = _make_registry()
        identity = registry.authenticate("sk-svc-nonexistent")
        assert identity is None


class TestLoadYaml:
    def test_loads_from_file(self) -> None:
        yaml_content = """
services:
  test-svc:
    key: sk-svc-test-123
    scopes:
      - "llm:chat_completions"
      - "events:*"
"""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
            f.write(yaml_content)
            f.flush()
            registry = ServiceKeyRegistry()
            registry.load_yaml(f.name)
            assert len(registry.services) == 1
            identity = registry.authenticate("sk-svc-test-123")
            assert identity is not None
            assert identity.name == "test-svc"
            assert Scope.CHAT_COMPLETIONS in identity.scopes
            assert Scope.EVENTS_EMIT in identity.scopes
        os.unlink(f.name)

    def test_missing_file_graceful(self) -> None:
        registry = ServiceKeyRegistry()
        registry.load_yaml("/nonexistent/path.yaml")
        assert len(registry.services) == 0

    def test_empty_yaml_graceful(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
            f.write("")
            f.flush()
            registry = ServiceKeyRegistry()
            registry.load_yaml(f.name)
            assert len(registry.services) == 0
        os.unlink(f.name)


class TestLoadEnv:
    def test_loads_from_env(self) -> None:
        os.environ["SERVICE_KEY_CONDUCTOR"] = "sk-svc-env-test"
        os.environ["SERVICE_SCOPES_CONDUCTOR"] = "llm:chat_completions,events:*"
        try:
            registry = ServiceKeyRegistry()
            registry.load_env()
            assert len(registry.services) >= 1
            identity = registry.authenticate("sk-svc-env-test")
            assert identity is not None
            assert identity.name == "conductor"
            assert Scope.CHAT_COMPLETIONS in identity.scopes
            assert Scope.EVENTS_EMIT in identity.scopes
        finally:
            del os.environ["SERVICE_KEY_CONDUCTOR"]
            if "SERVICE_SCOPES_CONDUCTOR" in os.environ:
                del os.environ["SERVICE_SCOPES_CONDUCTOR"]

    def test_env_no_scopes(self) -> None:
        os.environ["SERVICE_KEY_BARE"] = "sk-svc-bare-test"
        try:
            registry = ServiceKeyRegistry()
            registry.load_env()
            identity = registry.authenticate("sk-svc-bare-test")
            assert identity is not None
            assert len(identity.scopes) == 0
        finally:
            del os.environ["SERVICE_KEY_BARE"]


class TestValidation:
    def test_no_issues(self) -> None:
        registry = _make_registry()
        issues = registry.validate()
        assert len(issues) == 0

    def test_detects_no_scopes(self) -> None:
        registry = ServiceKeyRegistry()
        registry.load_dict({"empty-svc": {"key": "sk-svc-empty", "scopes": []}})
        issues = registry.validate()
        assert any("no scopes" in i for i in issues)

    def test_detects_duplicate_keys(self) -> None:
        registry = ServiceKeyRegistry()
        registry.load_dict(
            {
                "svc-a": {"key": "sk-svc-same-key", "scopes": ["llm:*"]},
                "svc-b": {"key": "sk-svc-same-key", "scopes": ["events:*"]},
            }
        )
        issues = registry.validate()
        assert any("Duplicate" in i for i in issues)


class TestKeyRotationAndResilience:
    def test_key_hash_length_is_exact_16_hex_chars(self) -> None:
        registry = _make_registry()
        assert len(registry.services["conductor-router"].key_hash) == 16

    def test_load_dict_continues_after_entry_missing_key(self) -> None:
        registry = ServiceKeyRegistry()
        registry.load_dict(
            {
                "missing-key": {"scopes": ["llm:*"]},
                "valid-svc": {"key": "sk-svc-valid", "scopes": ["llm:*"]},
            }
        )
        assert "missing-key" not in registry.services
        assert registry.authenticate("sk-svc-valid") is not None

    def test_key_rotation_evicts_old_key_both_directions_and_preserves_same_key(self) -> None:
        registry = ServiceKeyRegistry()
        svc_name_1 = "".join(["rot", "-svc"])
        key_mid = "".join(["sk-svc-", "mmm"])
        registry.load_dict({svc_name_1: {"key": key_mid, "scopes": ["llm:*"]}})
        assert registry.authenticate(key_mid) is not None

        # Re-register identical key via fresh string objects (kills != -> == / is / is not / >= / <=)
        svc_name_2 = "".join(["rot", "-svc"])
        key_mid_copy = "".join(["sk-svc-", "mmm"])
        assert svc_name_1 is not svc_name_2
        assert key_mid is not key_mid_copy
        registry.load_dict({svc_name_2: {"key": key_mid_copy, "scopes": ["llm:*"]}})
        assert registry.authenticate(key_mid) is not None

        # Rotate to lexicographically larger key (kills != -> < and ZeroIterationForLoop)
        svc_name_3 = "".join(["rot", "-svc"])
        key_high = "".join(["sk-svc-", "zzz"])
        registry.load_dict({svc_name_3: {"key": key_high, "scopes": ["llm:*"]}})
        assert registry.authenticate(key_mid) is None
        assert registry.authenticate(key_high) is not None

        # Rotate to lexicographically smaller key (kills != -> >)
        svc_name_4 = "".join(["rot", "-svc"])
        key_low = "".join(["sk-svc-", "aaa"])
        registry.load_dict({svc_name_4: {"key": key_low, "scopes": ["llm:*"]}})
        assert registry.authenticate(key_high) is None
        assert registry.authenticate(key_low) is not None

    def test_load_yaml_handles_missing_pyyaml_malformed_yaml_and_bad_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text("services:\n  - [\n", encoding="utf-8")
        reg = ServiceKeyRegistry()
        reg.load_yaml(bad_yaml)
        assert reg.services == {}

        attr_yaml = tmp_path / "attr.yaml"
        attr_yaml.write_text("services:\n  bad: not-a-mapping\n", encoding="utf-8")
        reg.load_yaml(attr_yaml)
        assert reg.services == {}

        type_yaml = tmp_path / "type.yaml"
        type_yaml.write_text(
            "services:\n  bad:\n    key: sk-svc-x\n    scopes: 123\n", encoding="utf-8"
        )
        reg.load_yaml(type_yaml)
        assert reg.services == {}

        real_import = builtins.__import__

        def _deny_yaml(name: str, *args: object, **kwargs: object) -> object:
            if name == "yaml":
                raise ImportError("no yaml")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _deny_yaml)
        reg.load_yaml(bad_yaml)
        assert reg.services == {}

    def test_load_env_skips_empty_service_keys_and_non_prefix_vars(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SERVICE_KEY_EMPTY", "")
        monkeypatch.setenv("UNRELATED_NONEMPTY_VAR", "some-value")
        monkeypatch.setenv("SERVICE_KEY_REAL_SVC", "sk-svc-real-env")
        reg = ServiceKeyRegistry()
        reg.load_env()
        assert "empty" not in reg.services
        assert reg.authenticate("some-value") is None
        assert reg.authenticate("sk-svc-real-env") is not None

    def test_load_all_explicit_yaml_and_env_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        y = tmp_path / "keys.yaml"
        y.write_text(
            "services:\n  from-yaml:\n    key: sk-svc-yaml-all\n    scopes: ['llm:*']\n",
            encoding="utf-8",
        )
        reg1 = ServiceKeyRegistry()
        reg1.load_all(yaml_path=y)
        assert reg1.authenticate("sk-svc-yaml-all") is not None

        monkeypatch.setenv("SERVICE_KEYS_FILE", str(y))
        reg2 = ServiceKeyRegistry()
        reg2.load_all()
        assert reg2.authenticate("sk-svc-yaml-all") is not None
