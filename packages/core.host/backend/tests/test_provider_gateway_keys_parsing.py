"""The per-pool gateway-keys env (#2614) decodes at its consumer, not in compose.

`MAISTRO_PROVIDER_GATEWAY_KEYS` is secret-shaped, so compose hands it over
optional-and-empty (#367) -- which is why hive `Settings` carries the raw
string: a `dict` field would make pydantic-settings `json.loads("")` and
refuse every unconfigured boot (caught live by
tests/security/test_sentinel_permission_table_armed.py on the compose
render). `parse_provider_gateway_keys` is that consumer.
"""

from __future__ import annotations

import pytest
from config import Settings, parse_provider_gateway_keys


def test_an_empty_raw_value_parses_to_no_pools() -> None:
    assert parse_provider_gateway_keys("") == {}
    assert parse_provider_gateway_keys("   ") == {}


def test_a_json_object_of_strings_parses_to_its_entries() -> None:
    raw = '{"litellm-gateway:zai": "sk-zai", "litellm-gateway:qwen": "sk-qwen"}'
    assert parse_provider_gateway_keys(raw) == {
        "litellm-gateway:zai": "sk-zai",
        "litellm-gateway:qwen": "sk-qwen",
    }


def test_malformed_or_non_string_json_refuses_instead_of_authorizing_partial_pools() -> None:
    with pytest.raises(ValueError, match="JSON object"):
        parse_provider_gateway_keys("{litellm-gateway:zai}")
    with pytest.raises(ValueError, match="string to string"):
        parse_provider_gateway_keys('{"litellm-gateway:zai": 42}')


def test_settings_accepts_the_optional_and_empty_env_shape() -> None:
    """The rendered compose default is an empty string; Settings construction
    must accept it (it did not when the field was a `dict`)."""
    assert Settings(_env_file=None).maistro_provider_gateway_keys == ""
