from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro.auth.resources import (
    AuthorizationDecision,
    AuthorizationResolver,
    MembershipStatus,
    ProjectMembership,
    ResourceKind,
    ResourceScope,
    ResourceScopeKind,
    WorkspaceMembership,
)


@pytest.fixture
def resolver() -> AuthorizationResolver:
    return AuthorizationResolver()


@pytest.fixture
def workspace_member() -> WorkspaceMembership:
    return WorkspaceMembership(
        workspace_id="ws-1",
        principal_id="user-1",
        grants=frozenset(
            {"run:read", "run:execute", "credential:use", "binding:use", "policy:read"}
        ),
    )


def test_workspace_membership_is_required(resolver: AuthorizationResolver) -> None:
    decision = resolver.resolve(permission="run:read", workspace_membership=None)
    assert decision.allowed is False
    assert decision.reason == "active workspace membership required"


def test_suspended_workspace_membership_is_rejected(resolver: AuthorizationResolver) -> None:
    membership = WorkspaceMembership(
        workspace_id="ws-1",
        principal_id="user-1",
        grants=frozenset({"run:read"}),
        status=MembershipStatus.SUSPENDED,
    )
    decision = resolver.resolve(permission="run:read", workspace_membership=membership)
    assert decision.allowed is False
    assert decision.effective_permissions == frozenset()


def test_workspace_grant_is_effective_without_project_overlay(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    decision = resolver.resolve(
        permission="run:execute",
        workspace_membership=workspace_member,
        project_path=("root", "child"),
    )
    assert decision.allowed is True


def test_workspace_deny_cannot_be_regranted_by_project(resolver: AuthorizationResolver) -> None:
    membership = WorkspaceMembership(
        workspace_id="ws-1",
        principal_id="user-1",
        grants=frozenset({"run:read", "run:execute"}),
        denies=frozenset({"run:execute"}),
    )
    decision = resolver.resolve(
        permission="run:execute",
        workspace_membership=membership,
        project_path=("root",),
        project_memberships=(
            ProjectMembership(
                workspace_id="ws-1",
                project_id="root",
                principal_id="user-1",
                grants=frozenset({"run:execute"}),
            ),
        ),
    )
    assert decision.allowed is False
    assert "run:execute" in decision.denied_permissions
    assert "run:execute" not in decision.effective_permissions


def test_project_grant_can_add_authority_inside_narrower_scope(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    memberships = (
        ProjectMembership(
            workspace_id="ws-1",
            project_id="child",
            principal_id="user-1",
            grants=frozenset({"run:admin"}),
        ),
    )

    child = resolver.resolve(
        permission="run:admin",
        workspace_membership=workspace_member,
        project_path=("root", "child"),
        project_memberships=memberships,
    )
    parent = resolver.resolve(
        permission="run:admin",
        workspace_membership=workspace_member,
        project_path=("root",),
        project_memberships=memberships,
    )

    assert child.allowed is True
    assert "run:admin" in child.effective_permissions
    assert parent.allowed is False
    assert "run:admin" not in parent.effective_permissions


def test_deny_is_sticky_and_wins_over_descendant_grant(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    memberships = (
        ProjectMembership(
            workspace_id="ws-1",
            project_id="root",
            principal_id="user-1",
            denies=frozenset({"credential:use"}),
        ),
        ProjectMembership(
            workspace_id="ws-1",
            project_id="child",
            principal_id="user-1",
            grants=frozenset({"credential:use"}),
        ),
    )
    decision = resolver.resolve(
        permission="credential:use",
        workspace_membership=workspace_member,
        project_path=("root", "child"),
        project_memberships=memberships,
    )
    assert decision.allowed is False
    assert "credential:use" in decision.denied_permissions


def test_sibling_membership_does_not_affect_target_path(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    decision = resolver.resolve(
        permission="run:execute",
        workspace_membership=workspace_member,
        project_path=("root", "child-a"),
        project_memberships=(
            ProjectMembership(
                workspace_id="ws-1",
                project_id="child-b",
                principal_id="user-1",
                denies=frozenset({"run:execute"}),
            ),
        ),
    )
    assert decision.allowed is True


def test_sibling_grant_does_not_escape_its_issuance_scope(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    membership = ProjectMembership(
        workspace_id="ws-1",
        project_id="child-b",
        principal_id="user-1",
        grants=frozenset({"run:admin"}),
    )

    sibling = resolver.resolve(
        permission="run:admin",
        workspace_membership=workspace_member,
        project_path=("root", "child-a"),
        project_memberships=(membership,),
    )
    owner = resolver.resolve(
        permission="run:admin",
        workspace_membership=workspace_member,
        project_path=("root", "child-b"),
        project_memberships=(membership,),
    )

    assert sibling.allowed is False
    assert owner.allowed is True


def test_other_principal_membership_does_not_affect_resolution(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    decision = resolver.resolve(
        permission="run:execute",
        workspace_membership=workspace_member,
        project_path=("root",),
        project_memberships=(
            ProjectMembership(
                workspace_id="ws-1",
                project_id="root",
                principal_id="user-2",
                denies=frozenset({"run:execute"}),
            ),
        ),
    )
    assert decision.allowed is True


def test_other_workspace_membership_does_not_affect_resolution(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    decision = resolver.resolve(
        permission="run:execute",
        workspace_membership=workspace_member,
        project_path=("root",),
        project_memberships=(
            ProjectMembership(
                workspace_id="ws-2",
                project_id="root",
                principal_id="user-1",
                denies=frozenset({"run:execute"}),
            ),
        ),
    )
    assert decision.allowed is True


def test_suspended_project_membership_denies_path(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    decision = resolver.resolve(
        permission="run:read",
        workspace_membership=workspace_member,
        project_path=("root",),
        project_memberships=(
            ProjectMembership(
                workspace_id="ws-1",
                project_id="root",
                principal_id="user-1",
                status=MembershipStatus.SUSPENDED,
            ),
        ),
    )
    assert decision.allowed is False


def test_workspace_resource_visible_anywhere_in_same_workspace(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    scope = ResourceScope(
        workspace_id="ws-1",
        kind=ResourceScopeKind.WORKSPACE,
        resource_kind=ResourceKind.CREDENTIAL,
    )
    assert resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=("root", "child"),
    )


def test_project_resource_flows_downward_but_not_upward_or_sideways(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    scope = ResourceScope(
        workspace_id="ws-1",
        kind=ResourceScopeKind.PROJECT,
        project_id="project-a",
        resource_kind=ResourceKind.BINDING,
    )

    assert resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=("root", "project-a"),
    )
    assert resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=("root", "project-a", "project-a-child"),
    )
    assert not resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=("root", "project-b"),
    )
    assert not resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=("root",),
    )


def test_project_resource_requires_target_project_context(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    scope = ResourceScope(
        workspace_id="ws-1",
        kind=ResourceScopeKind.PROJECT,
        project_id="project-a",
        resource_kind=ResourceKind.CREDENTIAL,
    )
    assert not resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=(),
    )


def test_suspended_workspace_member_cannot_view_resource(resolver: AuthorizationResolver) -> None:
    membership = WorkspaceMembership(
        workspace_id="ws-1",
        principal_id="user-1",
        status=MembershipStatus.SUSPENDED,
    )
    scope = ResourceScope(workspace_id="ws-1", kind=ResourceScopeKind.WORKSPACE)
    assert not resolver.can_view_resource(scope=scope, workspace_membership=membership)


def test_policy_scope_is_workspace_isolated(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    scope = ResourceScope(
        workspace_id="ws-2",
        kind=ResourceScopeKind.WORKSPACE,
        resource_kind=ResourceKind.POLICY,
    )
    assert not resolver.can_view_resource(
        scope=scope,
        workspace_membership=workspace_member,
        project_path=("root",),
    )


def test_project_scope_requires_project_id() -> None:
    with pytest.raises(ValueError, match="project_id"):
        ResourceScope(workspace_id="ws-1", kind=ResourceScopeKind.PROJECT)


def test_workspace_scope_rejects_project_id() -> None:
    with pytest.raises(ValueError, match="cannot carry project_id"):
        ResourceScope(
            workspace_id="ws-1",
            kind=ResourceScopeKind.WORKSPACE,
            project_id="root",
        )


def test_duplicate_membership_for_same_project_is_rejected(
    resolver: AuthorizationResolver,
    workspace_member: WorkspaceMembership,
) -> None:
    memberships = (
        ProjectMembership(workspace_id="ws-1", project_id="root", principal_id="user-1"),
        ProjectMembership(workspace_id="ws-1", project_id="root", principal_id="user-1"),
    )
    with pytest.raises(ValueError, match="duplicate project membership"):
        resolver.resolve(
            permission="run:read",
            workspace_membership=workspace_member,
            project_path=("root",),
            project_memberships=memberships,
        )


def test_frozen_slotted_kwonly_reasons_and_overlay_filter_ordering(
    resolver: AuthorizationResolver,
) -> None:
    wm = WorkspaceMembership(
        workspace_id="".join(["ws-", "mid"]),
        principal_id="".join(["user-", "mid"]),
        grants=frozenset({"run:read"}),
    )
    pm = ProjectMembership(
        workspace_id="ws-mid",
        project_id="root",
        principal_id="user-mid",
        grants=frozenset({"run:write"}),
    )
    rs = ResourceScope(workspace_id="".join(["ws-", "mid"]), kind=ResourceScopeKind.WORKSPACE)
    ad = AuthorizationDecision(
        allowed=True,
        permission="run:read",
        effective_permissions=frozenset({"run:read"}),
        denied_permissions=frozenset(),
        reason="allowed",
    )

    for obj, attr, val in (
        (wm, "workspace_id", "x"),
        (pm, "project_id", "x"),
        (rs, "workspace_id", "x"),
        (ad, "allowed", False),
    ):
        assert not hasattr(obj, "__dict__")
        with pytest.raises(FrozenInstanceError):
            setattr(obj, attr, val)

    assert (
        inspect.signature(AuthorizationResolver.resolve).parameters["permission"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(AuthorizationResolver.can_view_resource).parameters["scope"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # Reason strings on allow vs deny
    allowed_dec = resolver.resolve(permission="run:read", workspace_membership=wm)
    assert allowed_dec.allowed is True
    assert allowed_dec.reason == "allowed"
    denied_dec = resolver.resolve(permission="run:delete", workspace_membership=wm)
    assert denied_dec.allowed is False
    assert denied_dec.reason == "permission not granted or explicitly denied"

    # can_view_resource: non-interned matching workspace_id allowed (kills != -> is not),
    # and workspace_membership.workspace_id > scope.workspace_id refused (kills != -> <)
    assert resolver.can_view_resource(scope=rs, workspace_membership=wm) is True
    lower_ws_scope = ResourceScope(workspace_id="ws-aaa", kind=ResourceScopeKind.WORKSPACE)
    assert resolver.can_view_resource(scope=lower_ws_scope, workspace_membership=wm) is False

    # _overlays_for_path: foreign ws (< ws-mid) and foreign principal (< user-mid) BEFORE a
    # matching non-interned membership are skipped with continue (not break)
    dec = resolver.resolve(
        permission="run:write",
        workspace_membership=wm,
        project_path=("root",),
        project_memberships=(
            ProjectMembership(
                workspace_id="aa-other-ws",
                project_id="root",
                principal_id="user-mid",
                denies=frozenset({"run:write"}),
            ),
            ProjectMembership(
                workspace_id="ws-mid",
                project_id="root",
                principal_id="aa-other-user",
                denies=frozenset({"run:write"}),
            ),
            ProjectMembership(
                workspace_id="".join(["ws-", "mid"]),
                project_id="root",
                principal_id="".join(["user-", "mid"]),
                grants=frozenset({"run:write"}),
            ),
        ),
    )
    assert dec.allowed is True
    assert dec.reason == "allowed"
