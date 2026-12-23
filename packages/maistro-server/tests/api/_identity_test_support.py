"""Shared test double: app-state User store for canonical identity resolution."""

from __future__ import annotations

from typing import Any

from maistro.users.store import InMemoryUserStore


def install_user_store(app: Any) -> Any:
    """Attach an InMemoryUserStore as the app's canonical identity owner."""
    app.state.user_store = InMemoryUserStore()
    return app
