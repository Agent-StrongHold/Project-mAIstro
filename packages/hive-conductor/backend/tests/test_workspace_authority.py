from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import stores
from models.schemas import Agent
from models.workspace import AgentToolBinding, Workspace, WorkspaceMember, WorkspacePresentation
from services import engine as engine_service
from services import workspace_authority

from maistro.branding.policy import TenantBrandingDeclaration
from maistro.workspaces.model import WorkspaceMembership
from maistro.workspaces.model import WorkspaceRole as CanonicalWorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore


@pytest.fixture(autouse=True)
def _clear_workspace_test_state():
    for store in (stores.workspaces, stores.agents):
        for key in list(store.keys()):
            store.pop(key, None)
    yield
    for store in (stores.workspaces, stores.agents):
        for key in list(store.keys()):
            store.pop(key, None)


def _legacy_workspace(
    *,
    workspace_id: str = "legacy-ws",
    owner: str = "alice",
    members: list[WorkspaceMember] | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> Workspace:
    created = created_at or datetime(2024, 1, 2, 3, 4, tzinfo=UTC)
    updated = updated_at or created + timedelta(days=5)
    return Workspace(
        id=workspace_id,
        persona_template_id="pm_fleet",
        name="Legacy",
        members=members if members is not None else [WorkspaceMember(user_id=owner, role="owner")],
        checklist=["tool:jira"],
        theme_id="default",
        created_at=created,
        updated_at=updated,
    )


def _agent(workspace_id: str) -> Agent:
    now = datetime.now(UTC)
    return Agent(
        id=f"{workspace_id}.intake",
        workspace_id=workspace_id,
        name="pm_fleet.intake",
        description="",
        model="x",
        status="idle",
        created_at=now,
    )


@pytest.mark.asyncio
async def test_legacy_workspace_import_keeps_exact_identity_root_and_chronology(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    legacy = _legacy_workspace()
    stores.workspaces["legacy-ws"] = legacy

    view = await workspace_authority.visible_view("alice", "legacy-ws")
    persisted = await canonical.get("legacy-ws")
    root = await canonical.project_store.root_for_workspace("legacy-ws")

    assert view is not None
    assert view.id == "legacy-ws"
    assert view.created_at == legacy.created_at
    assert view.updated_at == legacy.updated_at
    assert persisted is not None
    assert persisted.workspace_id == "legacy-ws"
    assert persisted.created_at == legacy.created_at
    assert persisted.updated_at == legacy.updated_at
    assert root.workspace_id == "legacy-ws"


@pytest.mark.asyncio
async def test_live_membership_authority_does_not_follow_legacy_store_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    stores.workspaces["legacy-ws"] = _legacy_workspace()

    assert await workspace_authority.is_member("alice", "legacy-ws")

    legacy = stores.workspaces["legacy-ws"]
    stores.workspaces["legacy-ws"] = legacy.model_copy(
        update={
            "members": [
                *legacy.members,
                WorkspaceMember(user_id="intruder", role="owner"),
            ]
        }
    )

    assert not await workspace_authority.is_member("intruder", "legacy-ws")


@pytest.mark.asyncio
async def test_fallback_created_workspace_survives_adapter_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical_ref = [InMemoryWorkspaceStore()]
    monkeypatch.setattr(
        workspace_authority,
        "_engine_workspace_store",
        lambda: canonical_ref[0],
    )

    view = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="Canonical",
        persona_template_id="content_creator",
        checklist=["tool:search"],
        theme_id="default",
        voice_tone_override=None,
    )

    assert await canonical_ref[0].get(view.id) is not None
    assert view.id in workspace_authority.presentation_store()
    assert view.id in stores.workspaces

    # Simulate process-local canonical state disappearing while the persisted
    # Hive recovery record remains available to the next process.
    canonical_ref[0] = InMemoryWorkspaceStore()
    workspace_authority.reset_for_tests()
    recovered = await workspace_authority.visible_view("alice", view.id)

    assert recovered is not None
    assert recovered.id == view.id
    assert recovered.name == "Canonical"
    assert recovered.members == [WorkspaceMember(user_id="alice", role="owner")]
    assert await canonical_ref[0].get(view.id) is not None


@pytest.mark.asyncio
async def test_interrupted_membership_import_resumes_instead_of_dropping_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailOnceStore(InMemoryWorkspaceStore):
        failed = False

        async def set_membership(
            self,
            workspace_id: str,
            *,
            user_id: str,
            role: CanonicalWorkspaceRole,
        ) -> WorkspaceMembership:
            if user_id == "bob" and not self.failed:
                self.failed = True
                raise RuntimeError("transient membership write failure")
            return await super().set_membership(workspace_id, user_id=user_id, role=role)

    canonical = _FailOnceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    stores.workspaces["legacy-ws"] = _legacy_workspace(
        members=[
            WorkspaceMember(user_id="alice", role="owner"),
            WorkspaceMember(user_id="bob", role="editor"),
        ]
    )

    # A pre-atomic-create ephemeral import may already have committed identity
    # without its roster. Preserve that dev-only recovery path explicitly;
    # fresh imports now commit the roster with identity and cannot hit this seam.
    await canonical.create(creator_user_id="alice", name="Legacy", workspace_id="legacy-ws")
    workspace_authority.quarantine_store()  # Bind the adapter's persisted journal.
    workspace_authority._write_journal("legacy-ws", status="importing", mode="fallback_recovery")
    with pytest.raises(RuntimeError, match="transient membership write failure"):
        await workspace_authority.visible_view("alice", "legacy-ws")

    assert await canonical.get("legacy-ws") is not None
    assert await canonical.get_membership("legacy-ws", user_id="bob") is None

    recovered = await workspace_authority.visible_view("bob", "legacy-ws")
    bob = await canonical.get_membership("legacy-ws", user_id="bob")

    assert recovered is not None
    assert bob is not None
    assert bob.role is CanonicalWorkspaceRole.CONTRIBUTOR


@pytest.mark.asyncio
async def test_ownerless_legacy_row_is_quarantined_without_blocking_valid_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    stores.workspaces["bad"] = _legacy_workspace(workspace_id="bad", members=[])
    stores.workspaces["good"] = _legacy_workspace(workspace_id="good")

    visible = await workspace_authority.list_views_for_user("alice")

    assert {workspace.id for workspace in visible} == {"good"}
    assert "bad" in stores.workspaces
    quarantined = workspace_authority.quarantine_store().get("bad")
    assert quarantined is not None
    assert "no owner" in quarantined["reason"]


@pytest.mark.asyncio
async def test_durable_import_leaves_the_mirror_and_materialized_agents_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    monkeypatch.setattr(workspace_authority, "_is_durable_store", lambda store: True)
    legacy = _legacy_workspace()
    stores.workspaces["legacy-ws"] = legacy
    agent = _agent("legacy-ws")
    stores.agents[agent.id] = agent

    view = await workspace_authority.visible_view("alice", "legacy-ws")

    assert view is not None
    assert stores.workspaces.get("legacy-ws") == legacy
    assert stores.agents.get(agent.id) is not None


@pytest.mark.asyncio
async def test_preexisting_canonical_workspace_wins_over_stale_legacy_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical = InMemoryWorkspaceStore()
    await canonical.create(
        creator_user_id="canonical-owner",
        name="Canonical",
        workspace_id="legacy-ws",
    )
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    stores.workspaces["legacy-ws"] = _legacy_workspace(
        owner="legacy-owner",
        members=[WorkspaceMember(user_id="legacy-owner", role="owner")],
    )

    assert await workspace_authority.is_member("canonical-owner", "legacy-ws")
    assert not await workspace_authority.is_member("legacy-owner", "legacy-ws")


@pytest.mark.asyncio
async def test_member_writes_fail_closed_when_the_view_cannot_compose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A membership write whose presentation no longer composes is an error.

    The canonical membership itself is durable, but returning a half-truth
    view would let a caller believe a write landed on a Workspace that no
    longer exists, so the authority raises instead. Both write paths — add
    and remove — hold the HITL serialization lock across that decision.
    """
    workspace = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="View compose guard",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    # A second member first, so the guarded remove below is not refused
    # earlier by the canonical at-least-one-owner rule.
    await workspace_authority.set_member(workspace.id, user_id="bob", role="editor")

    async def _no_view(_workspace_id: str) -> Workspace | None:
        return None

    monkeypatch.setattr(workspace_authority, "get_view", _no_view)

    with pytest.raises(KeyError):
        await workspace_authority.set_member(workspace.id, user_id="carol", role="editor")
    with pytest.raises(KeyError):
        await workspace_authority.remove_member(workspace.id, user_id="bob")


@pytest.mark.asyncio
async def test_delete_workspace_retires_a_hive_projection_row_when_one_exists() -> None:
    """Deletion cleans the Hive projection row too, and tolerates its absence.

    A canonical Workspace created without a legacy Hive row takes the same
    deletion path as one that still carries a projection row; only the latter
    must pop from `stores.workspaces`.
    """
    projected = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="Projected",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    stores.workspaces[projected.id] = _legacy_workspace(workspace_id=projected.id)
    unprojected = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="Unprojected",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )

    await workspace_authority.delete_workspace(projected.id)
    await workspace_authority.delete_workspace(unprojected.id)

    assert projected.id not in stores.workspaces
    assert await workspace_authority.get_view(projected.id) is None
    assert await workspace_authority.get_view(unprojected.id) is None


def test_presentation_fields_never_restate_canonical_identity() -> None:
    """The projection carries no field that could make it a second identity owner.

    Name, membership, and creation time live only in the canonical store; the
    projection's ``workspace_id`` is a reference to that identity, not its
    owner. If a projection field ever restated one of those facts, a stale
    projection would have something authoritative-looking to override with.

    #2716 adds ``branding``, and holds it to the same rule instead of exempting
    it: the declaration owns no workspace, name, or membership, and its alias
    is honoured only after this record's canonical Workspace has been read --
    ``services.tenant_branding`` resolves the policy from the canonical
    identity, never the other way round.
    """
    assert set(WorkspacePresentation.model_fields) == {
        "workspace_id",
        "persona_template_id",
        "checklist",
        "tool_bindings",
        "theme_id",
        "voice_tone_override",
        "branding",
        "active",
        "updated_at",
    }
    assert not {"name", "members", "created_at"} & set(WorkspacePresentation.model_fields)
    branding_fields = set(TenantBrandingDeclaration.model_fields)
    assert branding_fields == {"mode", "display_name", "logo_url", "adoption_offers_enabled"}
    assert not {"workspace_id", "name", "tenant_id", "user_id"} & branding_fields


@pytest.mark.asyncio
async def test_a_presentation_record_alone_cannot_authorize_or_compose_a_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale or orphaned projection grants no membership and surfaces no view.

    The projection exists so Hive can attach persona/UI choices to a canonical
    Workspace. Every authorization question is answered by the canonical store,
    so a projection row whose canonical identity does not exist must not
    authenticate anyone, list anywhere, or compose a view.
    """
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)
    projection = workspace_authority.presentation_store()
    projection["orphan-projection-ws"] = WorkspacePresentation(
        workspace_id="orphan-projection-ws",
        persona_template_id="pm_fleet",
        checklist=["tool:jira"],
        tool_bindings=[],
        theme_id="default",
        voice_tone_override=None,
        active=True,
        updated_at=datetime.now(UTC),
    )
    try:
        assert not await workspace_authority.is_member("alice", "orphan-projection-ws")
        assert await workspace_authority.member_role("alice", "orphan-projection-ws") is None
        assert await workspace_authority.get_view("orphan-projection-ws") is None
        assert await workspace_authority.visible_view("alice", "orphan-projection-ws") is None
        assert await workspace_authority.list_views_for_user("alice") == []
        assert await workspace_authority.list_workspace_ids_for_user("alice") == []
    finally:
        projection.pop("orphan-projection-ws", None)


# --- Mutation-hardening coverage for workspace_authority ---


def test_engine_store_availability_and_database_durability_predicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_authority.reset_for_tests()

    def _raise_runtime() -> Any:
        raise RuntimeError("engine not booted")

    monkeypatch.setattr(engine_service, "get_engine", _raise_runtime)
    monkeypatch.setattr(workspace_authority, "resolve_database_url", lambda: "")
    assert workspace_authority.canonical_store_available() is True
    assert isinstance(workspace_authority._engine_workspace_store(), InMemoryWorkspaceStore)

    monkeypatch.setattr(
        workspace_authority,
        "resolve_database_url",
        lambda: "postgresql://user:pass@localhost:5432/maistro",
    )
    assert workspace_authority.canonical_store_available() is False
    with pytest.raises(workspace_authority.EmbeddedRuntimeUnavailable):
        workspace_authority._engine_workspace_store()

    # _database_is_configured & _database_survives_restart edge cases
    for url, configured, survives in [
        ("", False, False),
        ("memory://", False, False),
        ("sqlite://", True, False),
        ("sqlite:///:memory:", True, False),
        ("sqlite:///tmp/maistro.db", True, True),
        ("postgresql://localhost/maistro", True, True),
    ]:
        monkeypatch.setattr(workspace_authority, "resolve_database_url", lambda u=url: u)
        assert workspace_authority._database_is_configured() is configured, url
        assert workspace_authority._database_survives_restart() is survives, url

    # _is_durable_store requires BOTH non-InMemory store AND restart-surviving DB
    fake_pg_store: Any = object()
    monkeypatch.setattr(
        workspace_authority, "resolve_database_url", lambda: "postgresql://localhost/maistro"
    )
    assert workspace_authority._is_durable_store(InMemoryWorkspaceStore()) is False
    assert workspace_authority._is_durable_store(fake_pg_store) is True

    monkeypatch.setattr(workspace_authority, "resolve_database_url", lambda: "sqlite:///:memory:")
    assert workspace_authority._is_durable_store(fake_pg_store) is False


def test_initialize_adapter_stores_tracks_identity_not_equality(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_authority.reset_for_tests()
    calls: list[tuple[int, str]] = []

    class _AlwaysEqualPersisted:
        def __eq__(self, other: object) -> bool:
            return True

        def list_all(self, name: str, _cls: Any) -> list[Any]:
            calls.append((id(self), name))
            return []

        def list_all_raw(self, name: str) -> list[tuple[str, str]]:
            calls.append((id(self), name))
            return []

        def put(self, _name: str, _key: str, _value: Any) -> None:
            return None

        def put_raw(self, _name: str, _key: str, _value: str) -> None:
            return None

    p1 = _AlwaysEqualPersisted()
    p2 = _AlwaysEqualPersisted()
    monkeypatch.setattr(stores, "_persisted", p1, raising=False)

    workspace_authority._initialize_adapter_stores()
    assert len(calls) == 3
    assert workspace_authority._presentations._persisted is p1
    assert workspace_authority._migration_journal._persisted is p1
    assert workspace_authority._quarantine._persisted is p1

    # Same object identity -> memoized no-op
    workspace_authority._initialize_adapter_stores()
    assert len(calls) == 3

    # Distinct object identity that compares == p1 -> must rebind and re-initialize
    monkeypatch.setattr(stores, "_persisted", p2, raising=False)
    workspace_authority._initialize_adapter_stores()
    assert len(calls) == 6
    assert workspace_authority._presentations._persisted is p2
    assert workspace_authority._migration_journal._persisted is p2
    assert workspace_authority._quarantine._persisted is p2

    # reset_for_tests clears all three adapter stores and their _persisted pointers
    workspace_authority._presentations["w1"] = WorkspacePresentation(
        workspace_id="w1",
        persona_template_id="default",
        updated_at=datetime.now(UTC),
    )
    workspace_authority._migration_journal["w1"] = {"status": "complete", "mode": "legacy_import"}
    workspace_authority._quarantine["w1"] = {"workspace_id": "w1", "reason": "bad"}
    workspace_authority.reset_for_tests()
    assert dict(workspace_authority._presentations.items()) == {}
    assert dict(workspace_authority._migration_journal.items()) == {}
    assert dict(workspace_authority._quarantine.items()) == {}
    assert workspace_authority._presentations._persisted is None
    assert workspace_authority._migration_journal._persisted is None
    assert workspace_authority._quarantine._persisted is None


def test_legacy_owner_validation_and_journal_helpers() -> None:
    workspace_authority.reset_for_tests()

    # _legacy_owner: neither editor (< "owner") nor viewer (> "owner") counts; non-interned "owner" does
    assert (
        workspace_authority._legacy_owner(
            _legacy_workspace(members=[WorkspaceMember(user_id="e", role="editor")])
        )
        is None
    )
    assert (
        workspace_authority._legacy_owner(
            _legacy_workspace(members=[WorkspaceMember(user_id="v", role="viewer")])
        )
        is None
    )
    non_interned_owner = "".join(["ow", "ner"])
    assert id(non_interned_owner) != id("owner")
    fake_legacy: Any = SimpleNamespace(
        members=[SimpleNamespace(user_id="a", role=non_interned_owner)]
    )
    assert workspace_authority._legacy_owner(fake_legacy) is fake_legacy.members[0]

    # _validate_import_source rejects blank user_id and duplicate user_id
    with pytest.raises(workspace_authority.LegacyWorkspaceQuarantined, match="blank member"):
        workspace_authority._validate_import_source(
            _legacy_workspace(
                members=[
                    WorkspaceMember(user_id="alice", role="owner"),
                    WorkspaceMember(user_id="   ", role="editor"),
                ]
            )
        )
    with pytest.raises(workspace_authority.LegacyWorkspaceQuarantined, match="duplicate member"):
        workspace_authority._validate_import_source(
            _legacy_workspace(
                members=[
                    WorkspaceMember(user_id="alice", role="owner"),
                    WorkspaceMember(user_id="alice", role="viewer"),
                ]
            )
        )

    # _imported_into_durable_store checks both exact status == "complete" (by value) and durable mode
    non_interned_complete = "".join(["comp", "lete"])
    assert id(non_interned_complete) != id("complete")
    workspace_authority._migration_journal["w-ok"] = {
        "status": non_interned_complete,
        "mode": "legacy_import",
    }
    workspace_authority._migration_journal["w-imp"] = {
        "status": "importing",
        "mode": "legacy_import",
    }
    workspace_authority._migration_journal["w-fb"] = {
        "status": "complete",
        "mode": "fallback_recovery",
    }
    assert workspace_authority._imported_into_durable_store("w-ok") is True
    assert workspace_authority._imported_into_durable_store("w-imp") is False
    assert workspace_authority._imported_into_durable_store("w-fb") is False

    # Keyword-only signature on _write_journal
    with pytest.raises(TypeError):
        workspace_authority._write_journal("w", "complete", "legacy_import")  # type: ignore[misc]


@pytest.mark.asyncio
async def test_migration_logging_resumption_durable_skip_and_identity_fast_paths(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    workspace_authority.reset_for_tests()
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)

    # _migrate_one keyword-only durable parameter
    with pytest.raises(TypeError):
        await workspace_authority._migrate_one(canonical, "k", _legacy_workspace(), False)  # type: ignore[misc]

    # _sync_fallback_recovery_evidence returns early when either canonical or presentation is missing
    await canonical.create(creator_user_id="alice", name="NoPres", workspace_id="no-pres")
    await workspace_authority._sync_fallback_recovery_evidence(canonical, "no-pres")
    assert "no-pres" not in stores.workspaces

    workspace_authority._presentations["no-canon"] = WorkspacePresentation(
        workspace_id="no-canon",
        persona_template_id="default",
        updated_at=datetime.now(UTC),
    )
    await workspace_authority._sync_fallback_recovery_evidence(canonical, "no-canon")
    assert "no-canon" not in stores.workspaces

    # Non-interned "importing" status triggers durable quarantine
    non_interned_importing = "".join(["import", "ing"])
    assert id(non_interned_importing) != id("importing")
    workspace_authority._migration_journal["q-ws"] = {
        "status": non_interned_importing,
        "mode": "legacy_import",
    }
    with pytest.raises(workspace_authority.LegacyWorkspaceQuarantined, match="interrupted durable"):
        await workspace_authority._migrate_one(
            canonical, "q-ws", _legacy_workspace(workspace_id="q-ws"), durable=True
        )

    # Fresh vs resumed vs preexisting log fields and durable vs fallback journal modes
    caplog.set_level(logging.INFO, logger="hive.workspace_authority")
    caplog.clear()
    await workspace_authority._migrate_one(
        canonical, "fresh", _legacy_workspace(workspace_id="fresh"), durable=False
    )
    assert workspace_authority._migration_journal["fresh"]["mode"] == "fallback_recovery"
    assert "workspace_id=fresh created=True resumed=False durable=False" in caplog.text

    caplog.clear()
    workspace_authority._migration_journal["fresh"] = {
        "status": "importing",
        "mode": "legacy_import",
    }
    await workspace_authority._migrate_one(
        canonical, "fresh", _legacy_workspace(workspace_id="fresh"), durable=False
    )
    assert "workspace_id=fresh created=False resumed=True durable=False" in caplog.text

    caplog.clear()
    await canonical.create(creator_user_id="alice", name="Pre", workspace_id="pre")
    await workspace_authority._migrate_one(
        canonical, "pre", _legacy_workspace(workspace_id="pre"), durable=True
    )
    assert workspace_authority._migration_journal["pre"]["mode"] == "legacy_import"
    assert "workspace_id=pre created=False resumed=False durable=True" in caplog.text

    # Durable _ensure_ready skips already-imported row and continues to later rows (not break)
    workspace_authority.reset_for_tests()
    durable_store = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: durable_store)
    monkeypatch.setattr(workspace_authority, "_is_durable_store", lambda _s: True)
    workspace_authority._migration_journal["already-done"] = {
        "status": "complete",
        "mode": "legacy_import",
    }
    stores.workspaces["already-done"] = _legacy_workspace(workspace_id="already-done")
    stores.workspaces["still-pending"] = _legacy_workspace(workspace_id="still-pending")
    await workspace_authority._ensure_ready()
    assert await durable_store.get("already-done") is None
    assert await durable_store.get("still-pending") is not None

    # Non-durable _ensure_ready does NOT skip even if journal carries durable mode
    workspace_authority.reset_for_tests()
    fallback_store = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: fallback_store)
    monkeypatch.setattr(workspace_authority, "_is_durable_store", lambda _s: False)
    workspace_authority._migration_journal["replay-me"] = {
        "status": "complete",
        "mode": "legacy_import",
    }
    stores.workspaces.pop("already-done", None)
    stores.workspaces.pop("still-pending", None)
    stores.workspaces["replay-me"] = _legacy_workspace(workspace_id="replay-me")
    await workspace_authority._ensure_ready()
    assert await fallback_store.get("replay-me") is not None

    # Outer and inner _migrated_store_identity equality check works across distinct int objects.
    # Holding _migration_lock proves the outer fast path (L386) returns without acquiring the lock.
    same_id_new_int = int(str(id(fallback_store)))
    assert same_id_new_int == id(fallback_store) and same_id_new_int is not id(fallback_store)
    workspace_authority._migrated_store_identity = same_id_new_int
    stores.workspaces["should-not-run-outer"] = _legacy_workspace(
        workspace_id="should-not-run-outer"
    )
    async with workspace_authority._migration_lock:
        await asyncio.wait_for(workspace_authority._ensure_ready(), timeout=0.2)
    assert await fallback_store.get("should-not-run-outer") is None

    # Inner double-check inside _migration_lock
    workspace_authority._migrated_store_identity = None
    async with workspace_authority._migration_lock:
        task = asyncio.create_task(workspace_authority._ensure_ready())
        await asyncio.sleep(0)
        workspace_authority._migrated_store_identity = int(str(id(fallback_store)))
    await task
    assert await fallback_store.get("should-not-run-outer") is None


@pytest.mark.asyncio
async def test_membership_views_create_rollback_and_update_presentation_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_authority.reset_for_tests()
    canonical = InMemoryWorkspaceStore()
    monkeypatch.setattr(workspace_authority, "_engine_workspace_store", lambda: canonical)

    # is_member and member_role negative + positive paths
    assert await workspace_authority.is_member("alice", None) is False
    assert await workspace_authority.is_member("alice", "") is False
    assert await workspace_authority.is_member("alice", "missing-ws") is False
    assert await workspace_authority.member_role("alice", "missing-ws") is None

    ws = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="Alpha",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    assert workspace_authority._migration_journal[ws.id]["mode"] == "fallback_recovery"
    assert await workspace_authority.member_role("alice", ws.id) == "owner"
    assert await workspace_authority.member_role("stranger", ws.id) is None

    # get_view returns None when either canonical or presentation is missing
    await canonical.create(creator_user_id="alice", name="NoPres", workspace_id="orphan-canon")
    assert await workspace_authority.get_view("orphan-canon") is None

    # list_views_for_user skips orphan canonical workspaces without stopping (continue, not break)
    workspace_authority._presentations["orphan-pres"] = WorkspacePresentation(
        workspace_id="orphan-pres",
        persona_template_id="default",
        updated_at=datetime.now(UTC),
    )
    assert await workspace_authority.get_view("orphan-pres") is None

    ws2 = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="Beta",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    views = await workspace_authority.list_views_for_user("alice")
    assert {v.id for v in views} == {ws.id, ws2.id}

    # Keyword-only signatures on set_member, remove_member, update_presentation, delete_workspace
    with pytest.raises(TypeError):
        await workspace_authority.set_member(ws.id, "bob", "editor")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await workspace_authority.remove_member(ws.id, "bob")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await workspace_authority.update_presentation(ws.id, False)  # type: ignore[misc]
    with pytest.raises(TypeError):
        await workspace_authority.delete_workspace(ws.id, "alice")  # type: ignore[misc]

    # update_presentation: missing presentation, active-only, tool_bindings-only, uncomposable view
    with pytest.raises(KeyError):
        await workspace_authority.update_presentation("nonexistent", active=False)

    binding = AgentToolBinding(agent_id="a1", tools=["search"])
    updated_tb = await workspace_authority.update_presentation(ws.id, tool_bindings=[binding])
    assert updated_tb.tool_bindings == [binding]
    assert updated_tb.active is True

    updated_act = await workspace_authority.update_presentation(ws.id, active=False)
    assert updated_act.active is False
    assert updated_act.tool_bindings == [binding]

    real_get_view = workspace_authority.get_view

    async def _none_view(_wid: str) -> Workspace | None:
        return None

    monkeypatch.setattr(workspace_authority, "get_view", _none_view)
    with pytest.raises(KeyError):
        await workspace_authority.update_presentation(ws.id, active=True)
    monkeypatch.setattr(workspace_authority, "get_view", real_get_view)

    # create_workspace durable mode journal + rollback paths
    retired: list[str] = []
    real_retire = stores.workspaces.retire_record

    def _spy_retire(key: str, reason: Any = None) -> Any:
        retired.append(key)
        return real_retire(key, reason)

    monkeypatch.setattr(stores.workspaces, "retire_record", _spy_retire)

    # 1) Fallback rollback AFTER recovery evidence written -> retires row & cleans canonical/pres
    real_write_journal = workspace_authority._write_journal

    def _boom_journal(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("journal failed")

    monkeypatch.setattr(workspace_authority, "_write_journal", _boom_journal)
    with pytest.raises(RuntimeError, match="journal failed"):
        await workspace_authority.create_workspace(
            creator_user_id="alice",
            name="FailFallbackAfterSync",
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
    assert len(retired) == 1
    assert await canonical.get(retired[0]) is None
    assert retired[0] not in workspace_authority._presentations

    # 2) Fallback rollback BEFORE recovery evidence written -> does NOT call retire_record
    retired.clear()
    real_sync = workspace_authority._sync_fallback_recovery_evidence

    async def _boom_sync(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("sync failed")

    monkeypatch.setattr(workspace_authority, "_sync_fallback_recovery_evidence", _boom_sync)
    with pytest.raises(RuntimeError, match="sync failed"):
        await workspace_authority.create_workspace(
            creator_user_id="alice",
            name="FailFallbackBeforeSync",
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
    assert retired == []
    monkeypatch.setattr(workspace_authority, "_sync_fallback_recovery_evidence", real_sync)

    # 3) Durable create writes canonical_create mode; durable rollback does NOT touch stores.workspaces
    monkeypatch.setattr(workspace_authority, "_is_durable_store", lambda _s: True)
    monkeypatch.setattr(workspace_authority, "_write_journal", real_write_journal)
    durable_ws = await workspace_authority.create_workspace(
        creator_user_id="alice",
        name="DurableOk",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    assert workspace_authority._migration_journal[durable_ws.id]["mode"] == "canonical_create"

    monkeypatch.setattr(workspace_authority, "_write_journal", _boom_journal)
    # Seed a mirror row under the ID that canonical.create will return so durable rollback proves it skips retire_record
    orig_create = canonical.create

    async def _seeded_create(*, creator_user_id: str, name: str, **kw: Any) -> Any:
        rec = await orig_create(creator_user_id=creator_user_id, name=name, **kw)
        stores.workspaces[rec.workspace_id] = _legacy_workspace(workspace_id=rec.workspace_id)
        return rec

    monkeypatch.setattr(canonical, "create", _seeded_create)
    with pytest.raises(RuntimeError, match="journal failed"):
        await workspace_authority.create_workspace(
            creator_user_id="alice",
            name="DurableFail",
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
    assert retired == []
