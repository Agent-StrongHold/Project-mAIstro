"""The Workshop composition contract, run unchanged on every backend (#2861).

One contract check x one production implementation per node (``memory``,
``sqlite``, ``postgres``). The PostgreSQL leg skips without a real server —
a skipped leg is untested, not passing; ``MAISTRO_REQUIRE_PG_LEGS`` turns
that skip into a loud failure in the jobs that own a server.

Structure guards pin the suite to the container-wired surface: one leg per
production stack, and check registry keys that cannot drift from the checks
they run.
"""

from __future__ import annotations

import pytest

from ._workshop_contract import WORKSHOP_CHECKS

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.ac("ADR-121326-2861/AC-1"),
    pytest.mark.ac("ADR-121326-2861/AC-3"),
]


@pytest.mark.parametrize("check_name", sorted(WORKSHOP_CHECKS))
async def test_workshop_composition_contract(
    workshop_leg: object, request: pytest.FixtureRequest, check_name: str
) -> None:
    """One contract check against one Workshop composition stack."""
    check = WORKSHOP_CHECKS[check_name]
    leg = workshop_leg
    await check(leg.store(), leg)


def test_the_workshop_suite_covers_the_whole_wired_surface() -> None:
    """Every stack the wiring can build has a leg in the matrix."""
    from maistro.workshop.pg_store import (
        PgWidgetRegistry,
        PgWorkspaceLayoutStore,
        PgWorkspaceTemplateStore,
    )
    from maistro.workshop.registry import InMemoryWidgetRegistry
    from maistro.workshop.sqlite_store import (
        SqliteWidgetRegistry,
        SqliteWorkspaceLayoutStore,
        SqliteWorkspaceTemplateStore,
    )
    from maistro.workshop.stores import InMemoryWorkspaceLayoutStore, InMemoryWorkspaceTemplateStore

    from .conftest import BACKENDS

    wired = {
        (InMemoryWidgetRegistry, InMemoryWorkspaceTemplateStore, InMemoryWorkspaceLayoutStore),
        (SqliteWidgetRegistry, SqliteWorkspaceTemplateStore, SqliteWorkspaceLayoutStore),
        (PgWidgetRegistry, PgWorkspaceTemplateStore, PgWorkspaceLayoutStore),
    }
    assert len(wired) == len(BACKENDS), "one leg per wired Workshop stack"
    assert set(BACKENDS) == {"memory", "sqlite", "postgres"}


def test_every_workshop_check_is_named_by_its_function() -> None:
    """Registry keys cannot drift from the checks they run."""
    for name, check in WORKSHOP_CHECKS.items():
        assert name == check.__name__, name
