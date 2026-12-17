"""Tests for maistro.events.recipes pre-built trigger factories."""

from __future__ import annotations

import inspect

from maistro.events.bus import EventBus
from maistro.events.recipes import (
    BUILTIN_RECIPE_BUILDERS,
    install_builtin_recipes,
    turing_reflection_trigger,
)


class TestTuringReflectionTrigger:
    def test_builds_webhook_trigger_with_url(self) -> None:
        trigger = turing_reflection_trigger(turing_url="http://turing.local")
        assert trigger.action_type == "webhook"
        assert trigger.action_config["url"] == "http://turing.local/api/reflect"
        assert trigger.action_config["method"] == "POST"


class TestInstallBuiltinRecipes:
    def test_catalog_lands_disabled_by_default(self) -> None:
        bus = EventBus()
        installed = install_builtin_recipes(bus)
        assert len(installed) == len(BUILTIN_RECIPE_BUILDERS)
        assert all(not trigger.enabled for trigger in installed)
        assert all(not row["enabled"] for row in bus.list_triggers())

    def test_enabled_flag_arms_the_catalog(self) -> None:
        bus = EventBus()
        installed = install_builtin_recipes(bus, enabled=True)
        assert all(trigger.enabled for trigger in installed)

    def test_builders_is_keyword_only(self) -> None:
        assert (
            inspect.signature(install_builtin_recipes).parameters["builders"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )


def test_catalog_only_uses_installed_action_types() -> None:
    from maistro.events.handlers import BUILTIN_HANDLERS

    assert {builder().action_type for builder in BUILTIN_RECIPE_BUILDERS} <= set(BUILTIN_HANDLERS)
