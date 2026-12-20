"""Direct unit tests for maistro.identity.principal."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from maistro.identity.principal import Principal


def test_principal_frozen_and_slotted() -> None:
    p = Principal(user_id="u1")
    assert not hasattr(p, "__dict__")
    with pytest.raises(FrozenInstanceError):
        p.user_id = "u2"  # type: ignore[misc]


def test_principal_properties_actor_id_audit_label_and_permissions() -> None:
    empty = Principal(user_id="")
    assert empty.primary_role is None
    assert empty.is_admin is False
    assert empty.actor_id() == ""
    assert empty.audit_label() == "unverified"
    assert empty.has_permission("read") is False

    by_user_id = Principal(user_id="u1", roles=frozenset({"writer", "editor"}))
    assert by_user_id.primary_role == "editor"
    assert by_user_id.is_admin is False
    assert by_user_id.actor_id() == "u1"
    assert by_user_id.audit_label() == "u1"

    by_username = Principal(user_id="", username="alice")
    assert by_username.actor_id() == "alice"
    assert by_username.audit_label() == "alice"

    both = Principal(user_id="u1", username="alice")
    assert both.actor_id() == "u1"
    assert both.audit_label() == "alice"

    admin = Principal(user_id="a1", roles=frozenset({"admin"}))
    assert admin.is_admin is True
    assert admin.has_permission("anything") is True

    granted_only = Principal(user_id="u2", permissions=frozenset({"write"}))
    assert granted_only.has_permission("write") is False
    assert granted_only.has_permission("other") is False

    elevated_only = Principal(user_id="u3", elevated_permissions=frozenset({"write"}))
    assert elevated_only.has_permission("write") is False

    both_perm = Principal(
        user_id="u4",
        permissions=frozenset({"write"}),
        elevated_permissions=frozenset({"write"}),
    )
    assert both_perm.has_permission("write") is True


def test_principal_from_and_to_legacy_dict() -> None:
    minimal = Principal.from_legacy_dict({})
    assert minimal.user_id == ""
    assert minimal.org_id is None
    assert minimal.username is None
    assert minimal.to_legacy_dict() == {"id": "", "roles": []}

    from_uid = Principal.from_legacy_dict({"user_id": "u-alt", "org_id": 42, "username": "bob"})
    assert from_uid.user_id == "u-alt"
    assert from_uid.org_id == "42"
    assert from_uid.username == "bob"

    full = Principal(
        user_id="u1",
        roles=frozenset({"member"}),
        scopes=frozenset({"s1"}),
        workspace_ids=frozenset({"ws1"}),
        org_id="org1",
        team_ids=frozenset({"t1"}),
        username="alice",
        permissions=frozenset({"p1"}),
        elevated_permissions=frozenset({"p1"}),
    )
    assert full.to_legacy_dict() == {
        "id": "u1",
        "roles": ["member"],
        "role": "member",
        "username": "alice",
        "scopes": ["s1"],
        "workspace_ids": ["ws1"],
        "org_id": "org1",
        "team_ids": ["t1"],
        "permissions": ["p1"],
        "elevated_permissions": ["p1"],
    }
