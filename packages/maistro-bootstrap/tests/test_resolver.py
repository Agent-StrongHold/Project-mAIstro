"""Copier command resolution for the updateable monorepo dispatcher."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from maistro_bootstrap.resolver import (
    COMPOSE_ADDONS,
    FEATURES,
    ComposeAddon,
    commands_for,
    commands_for_compose_addons_run_podman,
    commands_for_compose_addons_validate,
    copier_command,
    should_print_podman_preface,
)

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]


def test_product_uses_root_dispatcher_without_blanket_trust() -> None:
    command = copier_command("autonoetic", "../my product")

    assert command == (
        "uv run copier copy --data product_template=autonoetic "
        "https://github.com/Agent-StrongHold/Project-mAIstro.git '../my product'"
    )
    assert "--trust" not in command


def test_destination_is_shell_quoted_even_though_command_is_print_only() -> None:
    command = copier_command(
        "single-tenant-multi-user",
        "$(touch /tmp/copier-command-injection)",
    )

    assert command is not None
    assert command.endswith(" '$(touch /tmp/copier-command-injection)'")


def test_incomplete_multi_tenant_seed_stays_outside_root_dispatcher() -> None:
    command = copier_command("multi-tenant", "../stronghold-seed")

    assert command == "uv run copier copy templates/multi-tenant ../stronghold-seed"
    assert "product_template" not in command


def test_unknown_product_has_no_command() -> None:
    assert copier_command("not-a-product", "../output") is None


def test_resolver_features_compose_addons_podman_and_immutability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Frozen dataclasses
    feat = FEATURES["core_lib"]
    with pytest.raises(FrozenInstanceError):
        feat.id = "x"  # type: ignore[misc]
    addon = COMPOSE_ADDONS["hive_phoenix"]
    with pytest.raises(FrozenInstanceError):
        addon.id = "x"  # type: ignore[misc]

    # product > "multi-tenant" still uses root dispatcher with product_template (kills == -> >=)
    st_cmd = copier_command("single-tenant-multi-user", "../dest")
    assert st_cmd is not None
    assert "--data product_template=single-tenant-multi-user" in st_cmd

    # commands_for: unknown sorted before known still continues to known
    feat_lines = commands_for({"aaa_unknown", "core_lib"})
    assert feat_lines[0] == "# Unknown feature id: aaa_unknown"
    assert "uv sync" in feat_lines

    # commands_for_compose_addons_validate: empty vs unknown+known
    assert commands_for_compose_addons_validate(set()) == []
    val_lines = commands_for_compose_addons_validate({"aaa_unknown", "hive_phoenix"})
    assert val_lines[0] == "# --- Compose add-ons: validate merge (Docker) ---"
    assert "# Unknown compose addon id: aaa_unknown" in val_lines
    assert any("phoenix.yml" in line for line in val_lines)

    # commands_for_compose_addons_run_podman & should_print_podman_preface
    assert commands_for_compose_addons_run_podman(set()) == []
    assert should_print_podman_preface(set()) is False
    assert should_print_podman_preface({"unknown"}) is False
    assert should_print_podman_preface({"hive_phoenix"}) is True

    # Unknown-only addon has body but has_podman=False (no Podman preface header)
    unknown_only = commands_for_compose_addons_run_podman({"only_unknown"})
    assert unknown_only == ["# Unknown compose addon id: only_unknown"]

    # Unknown + known continues past unknown and includes Podman header
    mixed = commands_for_compose_addons_run_podman({"aaa_unknown", "hive_phoenix"})
    assert mixed[0] == "# --- Compose add-ons: run stack (Podman) ---"
    assert "# Unknown compose addon id: aaa_unknown" in mixed
    assert any("podman compose" in line for line in mixed)

    # Addon with empty run_with_podman is skipped without stopping iteration
    no_podman = ComposeAddon(id="aaa_nopod", label="NoPod", validate=("v",), run_with_podman=())
    monkeypatch.setitem(COMPOSE_ADDONS, "aaa_nopod", no_podman)
    assert commands_for_compose_addons_run_podman({"aaa_nopod"}) == []
    assert should_print_podman_preface({"aaa_nopod"}) is False
    after_skip = commands_for_compose_addons_run_podman({"aaa_nopod", "hive_phoenix"})
    assert after_skip[0] == "# --- Compose add-ons: run stack (Podman) ---"
    assert any("podman compose" in line for line in after_skip)
