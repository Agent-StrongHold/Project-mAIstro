from __future__ import annotations

from typing import Any

from maistro.testing.faux_provider import FauxProvider, FauxResponse, ToolCallDef
from maistro.testing.harness import HarnessEnvironment, create_test_environment

#: Stable principal for tests that do not care which actor admitted the Run.
DEFAULT_TEST_ACTOR_PRINCIPAL_ID = "test-actor-principal"


async def grant_workspace_membership(
    store: Any,
    workspace_id: str,
    *user_ids: str,
    role: Any = None,
) -> None:
    """Make test actors current members of one Workspace."""
    from maistro.workspaces import WorkspaceRole

    resolved = WorkspaceRole.CONTRIBUTOR if role is None else role
    targets = user_ids or (DEFAULT_TEST_ACTOR_PRINCIPAL_ID,)
    for user_id in targets:
        if await store.get_membership(workspace_id, user_id=user_id) is None:
            await store.set_membership(workspace_id, user_id=user_id, role=resolved)


async def grant_configured_workspace_membership(
    container: Any,
    *user_ids: str,
    role: Any = None,
) -> None:
    """Make container test actors current members of the configured Workspace.

    Production admission rechecks membership (#3343). Tests that admit as
    ``DEFAULT_TEST_ACTOR_PRINCIPAL_ID`` or another non-owner principal grant
    that membership here rather than teaching the composition root about
    test identities.
    """
    await grant_workspace_membership(
        container.workspace_store,
        container.config.workspace_id,
        *user_ids,
        role=role,
    )


__all__ = [
    "DEFAULT_TEST_ACTOR_PRINCIPAL_ID",
    "FauxProvider",
    "FauxResponse",
    "HarnessEnvironment",
    "ToolCallDef",
    "create_test_environment",
    "grant_configured_workspace_membership",
    "grant_workspace_membership",
]
