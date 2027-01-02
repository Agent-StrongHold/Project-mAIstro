"""Scoped operator reconciliation of ambiguous Invocations (#3341)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    binding_scope_policy,
    new_in_memory_effect_context,
)
from maistro.capabilities.invocation import (
    InvocationStatus,
    ReconciliationDisposition,
    UnsafeEffectRetry,
)
from maistro.capabilities.operator_reconciliation import (
    InvocationNotVisible,
    OperatorInvocationReconciliation,
)
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole

OWNER = "owner-1"
MEMBER = "member-1"
OUTSIDER = "outsider-1"


class _Provider:
    name = "provider-a"
    slot = "external_write"
    trust_tier = "trusted"


class _Quota:
    def __init__(self) -> None:
        self.observed: list[tuple[str, InvocationStatus]] = []

    async def reserve(self, _invocation: Any, _binding: Binding) -> None:
        return None

    async def observe(self, invocation: Any) -> None:
        self.observed.append((invocation.invocation_id, invocation.status))


async def _resolver(_binding: Binding) -> _Provider:
    return _Provider()


async def _world() -> tuple[OperatorInvocationReconciliation, Any, str, str, _Quota]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    workspace = await workspaces.create(creator_user_id=OWNER, name="Ops")
    await workspaces.set_membership(
        workspace.workspace_id,
        user_id=MEMBER,
        role=WorkspaceRole.MEMBER,
        principal_id=OWNER,
    )
    root = await projects.root_for_workspace(workspace.workspace_id)
    quota = _Quota()
    effects = new_in_memory_effect_context(
        policy_evaluator=binding_scope_policy,
        quota=quota,
    )
    service = OperatorInvocationReconciliation(effects, workspaces, projects)
    return service, effects, workspace.workspace_id, root.project_id, quota


def _binding(workspace_id: str, project_id: str) -> Binding:
    return Binding(
        binding_id="binding-1",
        workspace_id=workspace_id,
        project_id=project_id,
        capability="external_write",
    )


async def _unknown(
    effects: Any,
    workspace_id: str,
    project_id: str,
    *,
    effect_key: str = "write:1",
    run_id: str = "run-1",
) -> Any:
    async def crash(_provider: Any, _request: Any) -> dict[str, Any]:
        raise RuntimeError("connection dropped after the provider committed")

    with pytest.raises(RuntimeError, match="connection dropped"):
        await effects.invocations.invoke(
            binding=_binding(workspace_id, project_id),
            run_id=run_id,
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key=effect_key,
            effect_scope="logical-write-1",
            request={"id": "remote-1", "secret": "do-not-return"},
            resolver=_resolver,
            executor=crash,
        )
    history = await effects.invocation_store.list_effect(
        run_id=run_id,
        node_run_id="node-run-1",
        binding_id="binding-1",
        effect_key=effect_key,
        effect_scope="logical-write-1",
    )
    assert history[-1].status is InvocationStatus.UNKNOWN
    return history[-1]


@pytest.mark.asyncio
async def test_owner_lists_only_this_project_ambiguous_invocations() -> None:
    service, effects, workspace_id, project_id, _quota = await _world()
    mine = await _unknown(effects, workspace_id, project_id)
    await _unknown(effects, "other-workspace", "other-project", run_id="run-2")

    listed = await service.list_ambiguous(
        principal_id=OWNER,
        workspace_id=workspace_id,
        project_id=project_id,
        stale_before=datetime.now(UTC) + timedelta(seconds=1),
    )

    assert [item.invocation_id for item in listed] == [mine.invocation_id]


@pytest.mark.asyncio
async def test_member_and_outsider_cannot_list_or_inspect() -> None:
    service, effects, workspace_id, project_id, _quota = await _world()
    unknown = await _unknown(effects, workspace_id, project_id)
    cutoff = datetime.now(UTC) + timedelta(seconds=1)

    for principal in (MEMBER, OUTSIDER):
        with pytest.raises(InvocationNotVisible):
            await service.list_ambiguous(
                principal_id=principal,
                workspace_id=workspace_id,
                project_id=project_id,
                stale_before=cutoff,
            )
        with pytest.raises(InvocationNotVisible):
            await service.get(
                unknown.invocation_id,
                principal_id=principal,
                workspace_id=workspace_id,
                project_id=project_id,
            )


@pytest.mark.asyncio
async def test_not_applied_unblocks_the_effect_and_repairs_quota() -> None:
    service, effects, workspace_id, project_id, quota = await _world()
    unknown = await _unknown(effects, workspace_id, project_id)
    assert (unknown.invocation_id, InvocationStatus.UNKNOWN) in quota.observed

    async def blocked(_provider: Any, _request: Any) -> dict[str, Any]:
        raise AssertionError("an ambiguous effect must not dispatch again")

    with pytest.raises(UnsafeEffectRetry):
        await effects.invocations.invoke(
            binding=_binding(workspace_id, project_id),
            run_id="run-1",
            node_run_id="node-run-2",
            attempt_id="attempt-2",
            effect_key="write:1",
            effect_scope="logical-write-1",
            request={"id": "remote-1"},
            resolver=_resolver,
            executor=blocked,
        )

    settled = await service.resolve(
        unknown.invocation_id,
        principal_id=OWNER,
        workspace_id=workspace_id,
        project_id=project_id,
        disposition=ReconciliationDisposition.NOT_APPLIED,
        reason="provider has no receipt",
        evidence={"receipt": None},
        stale_before=datetime.now(UTC),
    )
    assert settled.status is InvocationStatus.FAILED
    assert (settled.invocation_id, InvocationStatus.FAILED) in quota.observed
    assert settled.reconciliation_history[-1].actor == OWNER

    calls = 0

    async def retry_succeed(_provider: Any, request: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"remote_id": request["id"]}

    retried = await effects.invocations.invoke(
        binding=_binding(workspace_id, project_id),
        run_id="run-1",
        node_run_id="node-run-2",
        attempt_id="attempt-2",
        effect_key="write:1",
        effect_scope="logical-write-1",
        request={"id": "remote-1"},
        resolver=_resolver,
        executor=retry_succeed,
    )
    assert calls == 1
    assert retried.status is InvocationStatus.COMPLETED


@pytest.mark.asyncio
async def test_applied_replays_without_a_second_provider_call() -> None:
    service, effects, workspace_id, project_id, quota = await _world()
    unknown = await _unknown(effects, workspace_id, project_id)

    settled = await service.resolve(
        unknown.invocation_id,
        principal_id=OWNER,
        workspace_id=workspace_id,
        project_id=project_id,
        disposition=ReconciliationDisposition.APPLIED,
        reason="provider receipt matched remote-1",
        evidence={"receipt": "receipt-1"},
        result={"remote_id": "remote-1"},
        stale_before=datetime.now(UTC),
    )
    assert settled.status is InvocationStatus.COMPLETED
    assert (settled.invocation_id, InvocationStatus.COMPLETED) in quota.observed

    calls = 0

    async def succeed(_provider: Any, _request: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"remote_id": "again"}

    replayed = await effects.invocations.invoke(
        binding=_binding(workspace_id, project_id),
        run_id="run-1",
        node_run_id="node-run-2",
        attempt_id="attempt-2",
        effect_key="write:1",
        effect_scope="logical-write-1",
        request={"id": "remote-1"},
        resolver=_resolver,
        executor=succeed,
    )
    assert calls == 0
    assert replayed.invocation_id == settled.invocation_id
    assert replayed.result == {"remote_id": "remote-1"}


@pytest.mark.asyncio
async def test_foreign_project_and_missing_invocation_are_indistinguishable() -> None:
    service, effects, workspace_id, project_id, _quota = await _world()
    unknown = await _unknown(effects, workspace_id, project_id)

    with pytest.raises(InvocationNotVisible):
        await service.get(
            unknown.invocation_id,
            principal_id=OWNER,
            workspace_id=workspace_id,
            project_id="not-this-project",
        )
    with pytest.raises(InvocationNotVisible):
        await service.get(
            "missing",
            principal_id=OWNER,
            workspace_id=workspace_id,
            project_id=project_id,
        )
