"""Tests for elevation flows (SPEC-247 / ADR-068 §D)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.security._types import AuditEntry
from maistro.security.sentinel.authz_types import Principal, Tier
from maistro.security.sentinel.elevation import (
    InMemoryElevationStore,
    ScopedTwoFactorForHumanError,
    confirm_scoped_2fa,
    confirm_self_elevation,
    hash_args,
    request_scoped_2fa,
    request_self_elevation,
    store_grant_with_audit,
)
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden


class _RecordingAuditLog:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def log(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


def test_self_elevation_grant_is_self_signed() -> None:
    challenge = request_self_elevation("u1", "delete_directory")

    grant = confirm_self_elevation(challenge, proof="opaque-proof")

    assert grant.kind == "self_elevation"
    assert grant.signed_by == "u1"
    assert grant.principal_id == "u1"


def test_request_scoped_2fa_rejects_human_principal() -> None:
    with pytest.raises(ScopedTwoFactorForHumanError):
        request_scoped_2fa(
            "u1", "owner-1", "delete_directory", {"path": "/x"}, principal_kind="human"
        )


def test_scoped_2fa_grant_bound_to_specific_args() -> None:
    request = request_scoped_2fa(
        "agent-1", "u1", "delete_directory", {"path": "/x"}, principal_kind="agent"
    )
    grant = confirm_scoped_2fa(request, owner_signature="opaque-sig")

    now = datetime.now(UTC)
    assert grant.is_valid(
        now=now, action_class="delete_directory", args_hash=hash_args({"path": "/x"})
    )
    assert not grant.is_valid(
        now=now, action_class="delete_directory", args_hash=hash_args({"path": "/y"})
    )


def test_expired_grant_fails_is_valid() -> None:
    challenge = request_self_elevation("u1", "delete_directory")
    granted_at = datetime.now(UTC) - timedelta(seconds=1000)
    grant = confirm_self_elevation(challenge, proof="x", now=granted_at, ttl_seconds=300)

    assert not grant.is_valid(now=datetime.now(UTC), action_class="delete_directory")


async def test_store_grant_with_audit_emits_audit_event() -> None:
    store = InMemoryElevationStore()
    audit_log = _RecordingAuditLog()
    challenge = request_self_elevation("u1", "delete_directory")
    grant = confirm_self_elevation(challenge, proof="x")

    await store_grant_with_audit(store, grant, audit_log)

    assert store.grants == [grant]
    assert len(audit_log.entries) == 1
    assert audit_log.entries[0].verdict == "granted"


async def test_sentinel_authorize_short_circuits_on_valid_grant() -> None:
    store = InMemoryElevationStore()
    # COMPATIBILITY (#1165): suite tests elevation-grant plumbing, not misses
    sentinel = Sentinel(
        warden=Warden(), permission_table={}, elevation_store=store, allow_on_miss=True
    )
    principal = Principal(id="u1", kind="human", roles=(), scopes=())

    challenge = request_self_elevation("u1", "delete_directory")
    grant = confirm_self_elevation(challenge, proof="x")
    await store.store(grant)

    decision = await sentinel.authorize(
        "delete_directory", principal, reversibility="irreversible", within_budget=True
    )

    assert decision.tier == Tier.SELF_ELEVATION
    assert decision.needs == "none"
    assert decision.authorized is True


async def test_sentinel_authorize_without_grant_still_requires_elevation() -> None:
    store = InMemoryElevationStore()
    # COMPATIBILITY (#1165): suite tests elevation-grant plumbing, not misses
    sentinel = Sentinel(
        warden=Warden(), permission_table={}, elevation_store=store, allow_on_miss=True
    )
    principal = Principal(id="u1", kind="human", roles=(), scopes=())

    decision = await sentinel.authorize(
        "delete_directory", principal, reversibility="irreversible", within_budget=True
    )

    assert decision.needs == "self_elevation"


def test_task_scoped_self_elevation_matches_only_its_bound_task() -> None:
    """Task-scoped elevation must not bleed across tasks or into untasked calls (#1239)."""
    challenge = request_self_elevation("u1", "delete_directory", task_id="task-A")
    grant = confirm_self_elevation(challenge, proof="opaque-proof")
    now = datetime.now(UTC)

    assert grant.task_id == "task-A"
    assert grant.is_valid(now=now, action_class="delete_directory", task_id="task-A")
    assert not grant.is_valid(now=now, action_class="delete_directory", task_id="task-B")
    assert not grant.is_valid(now=now, action_class="delete_directory", task_id=None)
    assert not grant.is_valid(now=now, action_class="delete_directory", task_id="   ")


def test_unbound_grant_fails_closed_for_task_scoped_action() -> None:
    """An elevation grant without a task_id fails closed for task-scoped actions (#1239)."""
    challenge = request_self_elevation("u1", "delete_directory")
    grant = confirm_self_elevation(challenge, proof="opaque-proof")
    now = datetime.now(UTC)

    assert grant.task_id is None
    assert not grant.is_valid(now=now, action_class="delete_directory", task_id="task-A")


def test_task_scoped_2fa_requires_matching_task_and_args() -> None:
    request = request_scoped_2fa(
        "agent-1",
        "u1",
        "delete_directory",
        {"path": "/x"},
        principal_kind="agent",
        task_id="task-A",
    )
    grant = confirm_scoped_2fa(request, owner_signature="opaque-sig")
    now = datetime.now(UTC)
    good_hash = hash_args({"path": "/x"})

    assert grant.is_valid(
        now=now, action_class="delete_directory", args_hash=good_hash, task_id="task-A"
    )
    assert not grant.is_valid(
        now=now, action_class="delete_directory", args_hash=good_hash, task_id="task-B"
    )
    assert not grant.is_valid(
        now=now, action_class="delete_directory", args_hash=good_hash, task_id=None
    )


def test_request_elevation_rejects_blank_task_id() -> None:
    with pytest.raises(ValueError, match="task_id"):
        request_self_elevation("u1", "delete_directory", task_id="   ")
    with pytest.raises(ValueError, match="task_id"):
        request_scoped_2fa(
            "agent-1",
            "u1",
            "delete_directory",
            {"path": "/x"},
            principal_kind="agent",
            task_id="",
        )


async def test_store_grant_with_audit_records_task_id() -> None:
    store = InMemoryElevationStore()
    audit_log = _RecordingAuditLog()
    challenge = request_self_elevation("u1", "delete_directory", task_id="task-A")
    grant = confirm_self_elevation(challenge, proof="x")

    await store_grant_with_audit(store, grant, audit_log)

    assert len(audit_log.entries) == 1
    assert "task_id=task-A" in audit_log.entries[0].detail


async def test_sentinel_authorize_enforces_task_scoped_elevation_boundary() -> None:
    """Sentinel clears task-A only; task-B, missing task, and unbound grants fail closed (#1239)."""
    store = InMemoryElevationStore()
    sentinel = Sentinel(
        warden=Warden(), permission_table={}, elevation_store=store, allow_on_miss=True
    )
    principal = Principal(id="u1", kind="human", roles=(), scopes=())

    challenge = request_self_elevation("u1", "delete_directory", task_id="task-A")
    await store.store(confirm_self_elevation(challenge, proof="x"))

    decision_a = await sentinel.authorize(
        "delete_directory",
        principal,
        reversibility="irreversible",
        within_budget=True,
        task_id="task-A",
    )
    assert decision_a.authorized is True
    assert decision_a.needs == "none"

    decision_b = await sentinel.authorize(
        "delete_directory",
        principal,
        reversibility="irreversible",
        within_budget=True,
        task_id="task-B",
    )
    assert decision_b.needs == "self_elevation"

    decision_missing = await sentinel.authorize(
        "delete_directory",
        principal,
        reversibility="irreversible",
        within_budget=True,
    )
    assert decision_missing.needs == "self_elevation"

    # Unbound grant cannot satisfy a task-scoped request.
    unbound_store = InMemoryElevationStore()
    unbound_sentinel = Sentinel(
        warden=Warden(), permission_table={}, elevation_store=unbound_store, allow_on_miss=True
    )
    await unbound_store.store(
        confirm_self_elevation(request_self_elevation("u1", "delete_directory"), proof="x")
    )
    decision_unbound = await unbound_sentinel.authorize(
        "delete_directory",
        principal,
        reversibility="irreversible",
        within_budget=True,
        task_id="task-A",
    )
    assert decision_unbound.needs == "self_elevation"
