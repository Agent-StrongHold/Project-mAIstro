"""Tests for maistro.credentials.providers — credential provider catalog."""

from __future__ import annotations

import pytest

from maistro.credentials.providers import (
    PM_CREDENTIAL_PROVIDERS,
    ConfigField,
    get_provider,
)


class TestGetProvider:
    def test_returns_matching_provider(self) -> None:
        existing_id = PM_CREDENTIAL_PROVIDERS[0].id
        provider = get_provider(existing_id)
        assert provider is not None
        assert provider.id == existing_id

    def test_returns_none_for_unknown_id(self) -> None:
        assert get_provider("nonexistent-provider") is None

    def test_matches_by_value_not_identity(self) -> None:
        fresh_id = "".join(["ji", "ra"])
        provider = get_provider(fresh_id)
        assert provider is not None
        assert provider.id == "jira"


class TestCatalog:
    def test_catalog_is_non_empty(self) -> None:
        assert len(PM_CREDENTIAL_PROVIDERS) > 0

    def test_provider_ids_are_unique(self) -> None:
        ids = [p.id for p in PM_CREDENTIAL_PROVIDERS]
        assert len(ids) == len(set(ids))

    def test_dataclasses_are_frozen_and_config_field_defaults_optional(self) -> None:
        field = ConfigField(name="org", label="Organization")
        assert field.required is False
        with pytest.raises(AttributeError):
            field.required = True  # type: ignore[misc]

        provider = PM_CREDENTIAL_PROVIDERS[0]
        with pytest.raises(AttributeError):
            provider.label = "changed"  # type: ignore[misc]

    def test_provider_config_field_required_flags(self) -> None:
        expected = {
            "jira": {"jql": False, "site_url": False},
            "atlassian_server_jira": {"jql": False},
            "openai_compatible": {
                "display_name": True,
                "base_url": True,
                "organization": False,
                "project": False,
            },
            "airtable": {"base_id": True, "table": False},
        }
        for provider_id, field_flags in expected.items():
            provider = get_provider(provider_id)
            assert provider is not None
            actual = {f.name: f.required for f in provider.config_fields}
            assert actual == field_flags
