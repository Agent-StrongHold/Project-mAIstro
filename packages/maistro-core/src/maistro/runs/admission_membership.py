"""Recheck Workspace membership in the transaction that creates a Run (#3343)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast

from maistro.runs.model import Run
from maistro.workspaces.agent_delegation.identity import AGENT_ID_PREFIX, AgentId
from maistro.workspaces.agent_delegation.model import workspace_agent_principal_id
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceNotFound, WorkspaceRole
from maistro.workspaces.store import WorkspaceStore

_ADMISSIBLE_ROLES = frozenset(role.value for role in WorkspaceRole)


def admission_principal_id(run: Run) -> str:
    """The principal whose Workspace authority the insert must still hold."""
    return (run.initiating_principal_id or run.actor_principal_id or "").strip()


def membership_user_id(principal_id: str) -> str:
    """The user whose membership stands for this admission principal.

    A delegated Agent ID carries its owning user. Any other spelling is
    checked as itself: a human caller, or a legacy actor string.
    """
    if principal_id.startswith(AGENT_ID_PREFIX):
        try:
            return AgentId.parse(principal_id).user_id
        except ValueError as exc:
            raise WorkspaceAuthorizationDenied from exc
    return principal_id


def require_membership_role(role: str | None) -> None:
    """Refuse a missing membership or a role the Workspace model does not know."""
    if role not in _ADMISSIBLE_ROLES:
        raise WorkspaceAuthorizationDenied


async def _workspace_present_on_conn(conn: Any, workspace_id: str) -> bool | None:
    """Whether the insert connection can see the Workspace. ``None`` if it cannot ask."""

    if conn is None:
        return None
    fetchval = getattr(conn, "fetchval", None)
    if callable(fetchval):
        found = await cast(Callable[..., Awaitable[Any]], fetchval)(
            "SELECT 1 FROM canonical_workspaces WHERE workspace_id = $1",
            workspace_id,
        )
        return found is not None
    execute = getattr(conn, "execute", None)
    if not callable(execute):
        return None
    cursor = await cast(Callable[..., Awaitable[Any]], execute)(
        "SELECT 1 FROM canonical_workspaces WHERE workspace_id = ?",
        (workspace_id,),
    )
    fetchone = getattr(cursor, "fetchone", None)
    if not callable(fetchone):
        return None
    return await cast(Callable[..., Awaitable[Any]], fetchone)() is not None


async def _require_workspace_present(
    workspace_store: WorkspaceStore,
    workspace_id: str,
    *,
    conn: Any = None,
) -> None:
    present = await _workspace_present_on_conn(conn, workspace_id)
    if present is None:
        try:
            workspace = await workspace_store.get(workspace_id)
        except WorkspaceNotFound:
            workspace = None
        present = workspace is not None
    if not present:
        raise WorkspaceAuthorizationDenied


async def require_store_membership(
    workspace_store: WorkspaceStore | None,
    *,
    workspace_id: str,
    principal_id: str,
) -> None:
    """Refuse when the bound Workspace store has no current membership."""
    if workspace_store is None:
        return
    if not principal_id:
        raise WorkspaceAuthorizationDenied
    # The Workspace Agent is the Workspace's own accountable identity, not a
    # human member. Goal pursuit admits as that principal; the insert still
    # refuses a deleted Workspace and a foreign Workspace Agent.
    if principal_id == workspace_agent_principal_id(workspace_id):
        await _require_workspace_present(workspace_store, workspace_id)
        return
    user_id = membership_user_id(principal_id)
    membership = None
    try:
        membership = await workspace_store.get_membership(workspace_id, user_id=user_id)
    except WorkspaceNotFound:
        membership = None
    if membership is None:
        raise WorkspaceAuthorizationDenied
    require_membership_role(membership.role.value)


async def require_insert_membership(
    workspace_store: WorkspaceStore | None,
    conn: Any,
    *,
    workspace_id: str,
    principal_id: str,
) -> None:
    """Recheck membership on the connection that will insert the Run."""
    if workspace_store is None:
        return
    if not principal_id:
        raise WorkspaceAuthorizationDenied
    if principal_id == workspace_agent_principal_id(workspace_id):
        await _require_workspace_present(workspace_store, workspace_id, conn=conn)
        return
    user_id = membership_user_id(principal_id)
    lock = getattr(workspace_store, "lock_and_read_membership", None)
    if lock is None or conn is None:
        await require_store_membership(
            workspace_store, workspace_id=workspace_id, principal_id=principal_id
        )
        return
    membership = await lock(conn, workspace_id, user_id=user_id)
    if membership is None:
        raise WorkspaceAuthorizationDenied
    require_membership_role(membership.role.value)


async def require_pg_membership(
    conn: Any,
    workspace_store: WorkspaceStore | None,
    *,
    workspace_id: str,
    principal_id: str,
) -> None:
    """Lock the Workspace row, then recheck membership on the insert connection."""
    if workspace_store is None:
        return
    locked = await conn.fetchval(
        "SELECT workspace_id FROM canonical_workspaces WHERE workspace_id = $1 FOR UPDATE",
        workspace_id,
    )
    if locked is None:
        raise WorkspaceAuthorizationDenied
    await require_insert_membership(
        workspace_store,
        conn,
        workspace_id=workspace_id,
        principal_id=principal_id,
    )
