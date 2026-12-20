"""Pre-built trigger recipes for common cross-service integrations.

Service key auth handled by ServiceKeyClient (set via handlers.set_service_client).
Import and register what you need, or use as templates.

Process entry points subscribe the catalog via :func:`install_builtin_recipes`
(#2313): triggers land on the legacy bus **disabled** until ops enable them,
so Cross-service localhost defaults cannot fire against an unconfigured fleet.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from maistro.events.bus import EventBus, Trigger

RecipeBuilder = Callable[..., Trigger]


def coinswarm_evolution_complete(
    ha_url: str = "http://localhost:8123",  # DevSkim: ignore DS162092 until 2027-12-31
    ha_token: str = "",  # nosec B107 — empty-string default; real token comes from caller
    entity_id: str = "sensor.coinswarm_evolution_status",
) -> Trigger:
    return Trigger(
        name="coinswarm-evolution-done",
        event_types=["evolution_cycle_complete"],
        conditions=[],
        action_type="ha",
        action_config={
            "ha_url": ha_url,
            "ha_token": ha_token,
            "domain": "input_number",
            "service": "set_value",
            "entity_id": entity_id,
            "service_data": {"value": "{best_fitness}"},
        },
    )


def turing_reflection_trigger(
    turing_url: str = "http://localhost:9101",  # DevSkim: ignore DS162092 until 2027-12-31
) -> Trigger:
    return Trigger(
        name="turing-daily-reflection",
        event_types=["daily_schedule"],
        conditions=[],
        action_type="webhook",
        action_config={
            "url": f"{turing_url}/api/reflect",
            "method": "POST",
        },
    )


#: Catalog of ADR-086 recipe builders a process may arm on the legacy bus.
BUILTIN_RECIPE_BUILDERS: tuple[RecipeBuilder, ...] = (
    coinswarm_evolution_complete,
    turing_reflection_trigger,
)


def install_builtin_recipes(
    bus: EventBus,
    *,
    builders: Sequence[RecipeBuilder] | None = None,
    enabled: bool = False,
) -> list[Trigger]:
    """Build and subscribe recipe triggers onto ``bus`` (#2313).

    Defaults to the full :data:`BUILTIN_RECIPE_BUILDERS` catalog with
    ``enabled=False`` so the process owns the subscription without arming
    cross-service side effects against recipe default endpoints. Callers that
    have configured real endpoints pass ``enabled=True`` and/or a narrower
    ``builders`` set (built with their own kwargs before enable).
    """
    installed: list[Trigger] = []
    for builder in builders if builders is not None else BUILTIN_RECIPE_BUILDERS:
        trigger = builder()
        trigger.enabled = enabled
        bus.add_trigger(trigger)
        installed.append(trigger)
    return installed
