"""The engine reports the controls it can actually offer (#190 review).

The missions surface these controls were discovered on was later deleted
with the other dead-weight Conductor routers, but the capability contract
survives on the engine: `supports_clear` is read from the backend, is
False with none, and `/health` reports it as `task_clear_supported` so
the UI decides from capability rather than from deployment mode.
"""

from __future__ import annotations

from typing import Any

import pytest


@pytest.mark.parametrize("has_remove_where", [True, False])
def test_clear_support_reflects_the_backend(has_remove_where: bool) -> None:
    from services.engine import EngineService

    class _Backend:
        pass

    class _Clearable:
        def remove_where(self, **_kw: Any) -> int:
            return 0

    svc = EngineService()
    svc._backend = _Clearable() if has_remove_where else _Backend()

    assert svc.supports_clear is has_remove_where


def test_clear_support_is_false_with_no_backend() -> None:
    from services.engine import EngineService

    assert EngineService().supports_clear is False


def test_health_reports_clear_support(admin_client) -> None:
    body = admin_client.get("/health").json()

    assert "task_clear_supported" in body
    assert isinstance(body["task_clear_supported"], bool)
