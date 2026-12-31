"""Resolve the authenticated actor for task and Run boundaries."""

from __future__ import annotations

from fastapi import HTTPException, status

from maistro.tasks.models import TaskActorKind
from maistro_server.api.principal import Principal


def resolve_delegated_identity(
    auth: Principal | None,
    delegation: str | None,
) -> tuple[str, str, str | None, TaskActorKind]:
    """Resolve the authenticated actor.

    Users authenticate to maistro-server directly. A Hive delegation envelope
    is no longer authority: the shared Hive delegation-key trust is gone
    (#3343), so a presented envelope is refused rather than trusted or ignored.
    """
    if delegation is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Delegation assertion is not authorized",
        )
    owner = "dev" if auth is None else auth.user_id
    service = owner
    actor_kind: TaskActorKind = "service" if auth is not None else "system"
    return owner, service, None, actor_kind


__all__ = ["resolve_delegated_identity"]
