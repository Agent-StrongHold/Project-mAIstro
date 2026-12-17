"""Compose canonical Workspace identity with Hive-owned presentation state (#37).

The canonical ``maistro.workspaces.WorkspaceStore`` is the only live owner of
Workspace identity, name, membership, and Root Project provisioning. Hive's
historic ``stores.workspaces`` records are migration/recovery input only;
routes and authorization never consult them as authority.

In the shipped stack the canonical store is maistro-engine's PostgreSQL, shared
with maistro-server (ADR-092326-97c4). There the mirror is imported once and
never written again. Only the no-database dev path, whose canonical store is
in-process, still keeps it as restart recovery evidence.

Hive still owns persona/UI choices. Those are persisted separately as
``WorkspacePresentation`` records keyed by the canonical Workspace ID. The key
is a reference, not another identity namespace.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Final, TypeVar, cast

import stores
from models.workspace import (
    AgentToolBinding,
    Workspace,
    WorkspaceMember,
    WorkspacePresentation,
    WorkspaceRole,
)

from maistro.branding.policy import TenantBrandingDeclaration
from maistro.config.database import resolve_database_url
from maistro.workspaces.model import (
    WorkspaceDeleted,
    WorkspaceNotFound,
)
from maistro.workspaces.model import (
    WorkspaceRole as CanonicalWorkspaceRole,
)
from maistro.workspaces.store import InMemoryWorkspaceStore, WorkspaceStore
from services.model_store import JsonStore, ModelStore

logger = logging.getLogger("hive.workspace_authority")

_HIVE_TO_CANONICAL_ROLE: Final = {
    "viewer": CanonicalWorkspaceRole.MEMBER,
    "editor": CanonicalWorkspaceRole.CONTRIBUTOR,
    "owner": CanonicalWorkspaceRole.OWNER,
}
_CANONICAL_TO_HIVE_ROLE: Final = {
    CanonicalWorkspaceRole.MEMBER: "viewer",
    CanonicalWorkspaceRole.CONTRIBUTOR: "editor",
    CanonicalWorkspaceRole.OWNER: "owner",
}

_presentations: ModelStore[WorkspacePresentation] = ModelStore(
    "workspace_presentations", WorkspacePresentation
)
_migration_journal = JsonStore("workspace_convergence_journal")
_quarantine = JsonStore("workspace_convergence_quarantine")
_fallback_store: InMemoryWorkspaceStore | None = None
_initialized_persistence: object | None = None
_migration_lock = asyncio.Lock()
# HITL settlement keeps this lock from live membership verification through its
# durable write; membership revocation takes the same lock. This closes the
# in-process revoke-to-settlement interval without making the HITL route a
# second Workspace authority.
_hitl_membership_mutation_lock = asyncio.Lock()
_migrated_store_identity: int | None = None
#: Journal modes recorded against a durable canonical store. A mirror row whose
#: journal carries one of these was already imported (or born canonical), so the
#: canonical store's current state wins even when it no longer has that
#: Workspace or membership: it was deleted or revoked there.
_DURABLE_JOURNAL_MODES: Final = frozenset({"legacy_import", "canonical_create"})


class LegacyWorkspaceQuarantined(ValueError):
    """A legacy row is unsafe to import and must not block other Workspaces."""


class EmbeddedRuntimeUnavailable(RuntimeError):
    """A database is configured but the Container that owns it never started."""


def _now() -> datetime:
    return datetime.now(UTC)


def _engine_workspace_store() -> WorkspaceStore:
    """Return the canonical store already owned by this process's Container.

    Stub/dev mode has no Container. It receives one in-memory *canonical* store.
    When Hive persistence is configured, ``stores.workspaces`` is retained only
    as restart recovery evidence for that ephemeral canonical store.
    """
    global _fallback_store
    try:
        from services.engine import get_engine

        engine = get_engine()
    except RuntimeError:
        engine = None
    container = getattr(getattr(engine, "_agent_port", None), "container", None)
    store = getattr(container, "workspace_store", None)
    if store is not None:
        return cast(WorkspaceStore, store)
    if _database_is_configured():
        # Falling back here would replay the mirror, which stopped receiving
        # writes once the shared database became the owner, and bring back
        # every membership revoked and Workspace deleted since.
        raise EmbeddedRuntimeUnavailable(
            "a database is configured but the maistro-core Container holding the "
            "canonical Workspace store is not running"
        )
    if _fallback_store is None:
        _fallback_store = InMemoryWorkspaceStore()
    return _fallback_store


def canonical_store_available() -> bool:
    """Whether a Workspace request can reach its canonical store right now.

    False only when a database is configured and the Container owning it never
    started: every Workspace request then raises ``EmbeddedRuntimeUnavailable``,
    so readiness must not report the instance usable.
    """
    try:
        _engine_workspace_store()
    except EmbeddedRuntimeUnavailable:
        return False
    return True


async def canonical_workspace_store() -> WorkspaceStore:
    """Return the live canonical Workspace authority for authorization.

    Authorization must not trigger legacy-row migration.  Startup/convergence
    code may import recovery evidence through ``_ensure_ready``; an execution
    request reads the already-wired canonical store only.
    """
    return _engine_workspace_store()


def canonical_store_for_tests() -> WorkspaceStore:
    """Expose the canonical test seam without making legacy rows authoritative."""
    return _engine_workspace_store()


def _database_is_configured() -> bool:
    url = resolve_database_url()
    return bool(url) and not url.startswith("memory://")


def _database_survives_restart() -> bool:
    url = resolve_database_url()
    if url.startswith("sqlite:"):
        # `sqlite://` with no path is SQLite on `:memory:`.
        return url.removeprefix("sqlite:///").removeprefix("sqlite://") not in ("", ":memory:")
    return _database_is_configured()


def _is_durable_store(store: WorkspaceStore) -> bool:
    return not isinstance(store, InMemoryWorkspaceStore) and _database_survives_restart()


def _initialize_adapter_stores() -> None:
    """Bind adapter-owned records to Hive's already-selected persistence backend."""
    global _initialized_persistence
    persisted = getattr(stores, "_persisted", None)
    if _initialized_persistence is persisted:
        return
    for adapter_store in (_presentations, _migration_journal, _quarantine):
        adapter_store._persisted = persisted
        adapter_store.initialize()
    _initialized_persistence = persisted


def presentation_store() -> ModelStore[WorkspacePresentation]:
    """Testing/adapter seam for the Hive-owned presentation half only."""
    _initialize_adapter_stores()
    return _presentations


def quarantine_store() -> JsonStore:
    """Inspection seam for unsafe legacy rows held out of migration."""
    _initialize_adapter_stores()
    return _quarantine


def _canonical_role(role: WorkspaceRole) -> CanonicalWorkspaceRole:
    return _HIVE_TO_CANONICAL_ROLE[role]


def _hive_role(role: CanonicalWorkspaceRole) -> WorkspaceRole:
    return cast(WorkspaceRole, _CANONICAL_TO_HIVE_ROLE[role])


def _presentation_from_legacy(legacy: Workspace) -> WorkspacePresentation:
    return WorkspacePresentation(
        workspace_id=legacy.id,
        persona_template_id=legacy.persona_template_id,
        checklist=list(legacy.checklist),
        tool_bindings=list(legacy.tool_bindings),
        theme_id=legacy.theme_id,
        voice_tone_override=legacy.voice_tone_override,
        active=legacy.active,
        updated_at=legacy.updated_at,
    )


def _legacy_owner(legacy: Workspace) -> WorkspaceMember | None:
    return next((member for member in legacy.members if member.role == "owner"), None)


def _validate_import_source(legacy: Workspace) -> WorkspaceMember:
    """Validate the whole roster before the first canonical migration write."""
    if not legacy.id.strip():
        raise LegacyWorkspaceQuarantined("workspace id is blank")
    if not legacy.name.strip():
        raise LegacyWorkspaceQuarantined("workspace name is blank")
    owner = _legacy_owner(legacy)
    if owner is None:
        raise LegacyWorkspaceQuarantined("workspace has no owner")
    seen: set[str] = set()
    for member in legacy.members:
        if not member.user_id.strip():
            raise LegacyWorkspaceQuarantined("workspace has a blank member user_id")
        if member.user_id in seen:
            raise LegacyWorkspaceQuarantined(
                f"workspace has duplicate member user_id {member.user_id!r}"
            )
        seen.add(member.user_id)
    return owner


def _journal_status(workspace_id: str) -> str:
    raw = _migration_journal.get(workspace_id, {})
    return str(raw.get("status", "")) if isinstance(raw, dict) else ""


def _imported_into_durable_store(workspace_id: str) -> bool:
    raw = _migration_journal.get(workspace_id, {})
    return (
        isinstance(raw, dict)
        and raw.get("status") == "complete"
        and raw.get("mode") in _DURABLE_JOURNAL_MODES
    )


def _write_journal(workspace_id: str, *, status: str, mode: str) -> None:
    _migration_journal[workspace_id] = {
        "status": status,
        "mode": mode,
        "updated_at": _now().isoformat(),
    }


def _quarantine_source(source_key: str, legacy: Workspace, exc: Exception) -> None:
    _quarantine[source_key] = {
        "workspace_id": legacy.id,
        "reason": str(exc),
        "quarantined_at": _now().isoformat(),
    }
    logger.error(
        "workspace_convergence_quarantined source_key=%s workspace_id=%s reason=%s",
        source_key,
        legacy.id,
        exc,
    )


async def _sync_fallback_recovery_evidence(
    store: WorkspaceStore,
    workspace_id: str,
) -> None:
    """Persist enough source evidence to rebuild an ephemeral canonical fallback.

    This record is never consulted for authorization. It exists only because an
    in-memory canonical store cannot survive process restart while Hive's
    persisted store can.
    """
    if _is_durable_store(store):
        return
    canonical = await store.get(workspace_id)
    presentation = _presentations.get(workspace_id)
    if canonical is None or presentation is None:
        return
    memberships = await store.list_memberships(workspace_id)
    recovery = Workspace(
        id=canonical.workspace_id,
        persona_template_id=presentation.persona_template_id,
        name=canonical.name,
        members=[WorkspaceMember(user_id=m.user_id, role=_hive_role(m.role)) for m in memberships],
        checklist=list(presentation.checklist),
        tool_bindings=list(presentation.tool_bindings),
        theme_id=presentation.theme_id,
        voice_tone_override=presentation.voice_tone_override,
        active=presentation.active,
        created_at=canonical.created_at,
        updated_at=max(canonical.updated_at, presentation.updated_at),
    )
    stores.workspaces[workspace_id] = recovery


async def _copy_import_roster(store: WorkspaceStore, legacy: Workspace) -> None:
    """Idempotently copy the validated roster; safe to resume after interruption."""
    for member in legacy.members:
        await store.set_membership(
            legacy.id,
            user_id=member.user_id,
            role=_canonical_role(member.role),
        )


async def _migrate_one(
    store: WorkspaceStore,
    source_key: str,
    legacy: Workspace,
    *,
    durable: bool,
) -> None:
    """Import one source without remapping identity or treating partial work as complete."""
    canonical = await store.get(legacy.id) if legacy.id.strip() else None
    status = _journal_status(legacy.id) if legacy.id.strip() else ""
    managed_import = status == "importing"
    if durable and managed_import:
        # An interrupted import may already have committed canonical writes.
        # The canonical Workspace or roster may then have been deleted/revoked
        # by another client. This Hive-local marker cannot authorize replay,
        # even when the canonical Workspace is now absent. Preserve the source
        # and marker for the operational recovery owner; never mint authority.
        raise LegacyWorkspaceQuarantined(
            "interrupted durable import requires canonical recovery review; "
            "legacy identity and membership were not replayed"
        )
    created = False

    if canonical is None:
        owner = _validate_import_source(legacy)
        _write_journal(legacy.id, status="importing", mode="legacy_import")
        try:
            canonical = await store.create(
                creator_user_id=owner.user_id,
                name=legacy.name,
                workspace_id=legacy.id,
                created_at=legacy.created_at,
                updated_at=legacy.updated_at,
                initial_memberships={
                    member.user_id: _canonical_role(member.role) for member in legacy.members
                },
            )
        except WorkspaceDeleted as exc:
            # The canonical store tombstones deleted ids (#37): this id was a
            # Workspace once, its delete committed, and no journal state can
            # change that — not a lost journal, not a corrupt one, not one a
            # concurrent client deleted the Workspace through. Quarantine the
            # source for the recovery owner instead of minting authority.
            raise LegacyWorkspaceQuarantined(
                "canonical store refuses a deleted Workspace id; "
                "legacy source is held out rather than resurrecting deleted authority"
            ) from exc
        managed_import = True
        created = True
    elif managed_import:
        _validate_import_source(legacy)

    # Only an import started by this adapter owns the right to replay source
    # membership. A canonical Workspace that pre-dated the migration remains
    # authoritative and stale legacy membership is ignored.
    if managed_import and not created:
        # Only ephemeral interrupted imports resume. Fresh imports committed
        # the complete roster with identity/Root; replaying even one upsert
        # after that commit could undo another client's canonical revocation.
        try:
            await _copy_import_roster(store, legacy)
        except WorkspaceNotFound as exc:
            # The Workspace was deleted by another client while this import
            # was in flight. The canonical deletion outranks this journal;
            # replaying the roster would revive revoked membership against a
            # Workspace that no longer exists (#37).
            raise LegacyWorkspaceQuarantined(
                "canonical Workspace vanished during import; deletion outranks the journal"
            ) from exc

    if legacy.id not in _presentations:
        _presentations[legacy.id] = _presentation_from_legacy(legacy)

    if durable:
        # The mirror row stays as it is: this journal entry, not the row's
        # absence, is what stops the next start importing it again.
        _write_journal(legacy.id, status="complete", mode="legacy_import")
    else:
        # Keep the migration source synchronized as recovery evidence before
        # declaring the import complete. On restart a fresh fallback can replay
        # this exact canonical state.
        await _sync_fallback_recovery_evidence(store, legacy.id)
        _write_journal(legacy.id, status="complete", mode="fallback_recovery")

    _quarantine.pop(source_key, None)
    logger.info(
        "workspace_convergence_import workspace_id=%s created=%s resumed=%s durable=%s",
        legacy.id,
        created,
        managed_import and not created,
        durable,
    )


_T = TypeVar("_T")


async def _run_sync_store(fn: Callable[[], _T]) -> _T:
    """Offload sync ModelStore/JsonStore calls when backed by multi-pod Postgres."""
    if getattr(stores._persisted, "bypass_local_cache", False):
        return await asyncio.to_thread(fn)
    return fn()


async def _ensure_ready() -> WorkspaceStore:
    global _migrated_store_identity
    store = _engine_workspace_store()
    await _run_sync_store(_initialize_adapter_stores)
    identity = id(store)
    if _migrated_store_identity == identity:
        return store

    async with _migration_lock:
        if _migrated_store_identity == identity:
            return store
        durable = _is_durable_store(store)
        legacy_items = await _run_sync_store(lambda: list(stores.workspaces.items()))
        for source_key, legacy in legacy_items:
            if durable and await _run_sync_store(
                lambda lid=legacy.id: _imported_into_durable_store(lid)
            ):
                continue
            try:
                await _migrate_one(
                    store,
                    source_key,
                    legacy,
                    durable=durable,
                )
            except LegacyWorkspaceQuarantined as exc:
                await _run_sync_store(
                    lambda sk=source_key, leg=legacy, e=exc: _quarantine_source(sk, leg, e)
                )
                continue
        _migrated_store_identity = identity
    return store


def hitl_membership_mutation_lock() -> asyncio.Lock:
    """The authority-local lock shared by HITL settlement and revocation."""
    return _hitl_membership_mutation_lock


@asynccontextmanager
async def hold_hitl_membership_mutation() -> AsyncIterator[None]:
    """Serialize a HITL decision with membership removal in this authority."""
    async with _hitl_membership_mutation_lock:
        yield


async def is_member(user_id: str, workspace_id: str | None) -> bool:
    if not workspace_id:
        return False
    store = await _ensure_ready()
    workspace = await store.get(workspace_id)
    if workspace is None:
        return False
    return await store.get_membership(workspace_id, user_id=user_id) is not None


async def member_role(user_id: str, workspace_id: str) -> WorkspaceRole | None:
    store = await _ensure_ready()
    workspace = await store.get(workspace_id)
    if workspace is None:
        return None
    membership = await store.get_membership(workspace_id, user_id=user_id)
    return _hive_role(membership.role) if membership is not None else None


async def get_view(workspace_id: str) -> Workspace | None:
    store = await _ensure_ready()
    canonical = await store.get(workspace_id)
    presentation = await _run_sync_store(lambda: _presentations.get(workspace_id))
    if canonical is None or presentation is None:
        return None
    memberships = await store.list_memberships(workspace_id)
    return Workspace(
        id=canonical.workspace_id,
        persona_template_id=presentation.persona_template_id,
        name=canonical.name,
        members=[WorkspaceMember(user_id=m.user_id, role=_hive_role(m.role)) for m in memberships],
        checklist=list(presentation.checklist),
        tool_bindings=list(presentation.tool_bindings),
        theme_id=presentation.theme_id,
        voice_tone_override=presentation.voice_tone_override,
        active=presentation.active,
        created_at=canonical.created_at,
        updated_at=max(canonical.updated_at, presentation.updated_at),
    )


async def visible_view(user_id: str, workspace_id: str) -> Workspace | None:
    if not await is_member(user_id, workspace_id):
        return None
    return await get_view(workspace_id)


async def list_views_for_user(user_id: str) -> list[Workspace]:
    store = await _ensure_ready()
    canonical_workspaces = await store.list_for_user(user_id)
    views: list[Workspace] = []
    for canonical in canonical_workspaces:
        if not await _run_sync_store(lambda wid=canonical.workspace_id: wid in _presentations):
            continue
        view = await get_view(canonical.workspace_id)
        if view is not None:
            views.append(view)
    return views


async def list_workspace_ids_for_user(user_id: str) -> list[str]:
    """Return canonical Workspace identities visible to a principal.

    This deliberately does not require a Hive presentation record. Object
    authorization follows canonical membership, while presentation state is
    only a product view and may be absent during migration or recovery.
    """
    store = await _ensure_ready()
    return [workspace.workspace_id for workspace in await store.list_for_user(user_id)]


async def create_workspace(
    *,
    creator_user_id: str,
    name: str,
    persona_template_id: str,
    checklist: list[str],
    theme_id: str,
    voice_tone_override: str | None,
) -> Workspace:
    store = await _ensure_ready()
    canonical = await store.create(creator_user_id=creator_user_id, name=name)
    presentation = WorkspacePresentation(
        workspace_id=canonical.workspace_id,
        persona_template_id=persona_template_id,
        checklist=list(checklist),
        theme_id=theme_id,
        voice_tone_override=voice_tone_override,
        updated_at=_now(),
    )
    try:
        await _run_sync_store(
            lambda: _presentations.__setitem__(canonical.workspace_id, presentation)
        )
        await _sync_fallback_recovery_evidence(store, canonical.workspace_id)
        journal_mode = "fallback_recovery" if not _is_durable_store(store) else "canonical_create"
        await _run_sync_store(
            lambda: _write_journal(
                canonical.workspace_id,
                status="complete",
                mode=journal_mode,
            )
        )
    except BaseException:

        def _rollback_local() -> None:
            if not _is_durable_store(store) and canonical.workspace_id in stores.workspaces:
                stores.workspaces.retire_record(canonical.workspace_id, None)
            _presentations.pop(canonical.workspace_id, None)

        await _run_sync_store(_rollback_local)
        await store.delete(canonical.workspace_id)
        raise
    view = await get_view(canonical.workspace_id)
    if view is None:
        raise RuntimeError("canonical Workspace presentation did not compose")
    return view


async def set_member(
    workspace_id: str,
    *,
    user_id: str,
    role: WorkspaceRole,
    principal_id: str | None = None,
) -> Workspace:
    async with hold_hitl_membership_mutation():
        store = await _ensure_ready()
        await store.set_membership(
            workspace_id,
            user_id=user_id,
            role=_canonical_role(role),
            principal_id=principal_id,
        )
        await _sync_fallback_recovery_evidence(store, workspace_id)
        view = await get_view(workspace_id)
        if view is None:
            raise KeyError(workspace_id)
        return view


async def remove_member(
    workspace_id: str, *, user_id: str, principal_id: str | None = None
) -> Workspace:
    async with hold_hitl_membership_mutation():
        store = await _ensure_ready()
        await store.remove_membership(workspace_id, user_id=user_id, principal_id=principal_id)
        await _sync_fallback_recovery_evidence(store, workspace_id)
        view = await get_view(workspace_id)
        if view is None:
            raise KeyError(workspace_id)
        return view


async def update_presentation(
    workspace_id: str,
    *,
    active: bool | None = None,
    tool_bindings: list[AgentToolBinding] | None = None,
    branding: TenantBrandingDeclaration | None = None,
) -> Workspace:
    """Persist Hive presentation choices for one canonical Workspace.

    ``branding`` is the tenant's outward branding declaration (#2716). It is
    written here and nowhere else: the presentation record already owns theme
    and tone choices, and a second branding document would be a second
    settings authority. ``None`` means "leave the stored declaration alone"
    -- this seam can set a posture but not erase one, which is deliberate: an
    erasure is a policy change and belongs behind its own reviewed door.
    """
    store = await _ensure_ready()
    presentation = await _run_sync_store(lambda: _presentations.get(workspace_id))
    if presentation is None:
        raise KeyError(workspace_id)
    updates: dict[str, object] = {"updated_at": _now()}
    if active is not None:
        updates["active"] = active
    if tool_bindings is not None:
        updates["tool_bindings"] = list(tool_bindings)
    if branding is not None:
        updates["branding"] = branding
    updated = presentation.model_copy(update=updates)
    await _run_sync_store(lambda: _presentations.__setitem__(workspace_id, updated))
    await _sync_fallback_recovery_evidence(store, workspace_id)
    view = await get_view(workspace_id)
    if view is None:
        raise KeyError(workspace_id)
    return view


async def delete_workspace(workspace_id: str, *, principal_id: str | None = None) -> None:
    async with hold_hitl_membership_mutation():
        store = await _ensure_ready()
        await store.delete(workspace_id, principal_id=principal_id)
        await _run_sync_store(lambda: _presentations.pop(workspace_id, None))
        if _is_durable_store(store):
            # The journal entry is what keeps a legacy mirror row for this id from
            # being imported again; the mirror itself is not an authority to edit.
            return

        def _cleanup_fallback() -> None:
            _migration_journal.pop(workspace_id, None)
            if workspace_id in stores.workspaces:
                # This is a real logical deletion, so the normal pop lifecycle applies.
                stores.workspaces.pop(workspace_id, None)

        await _run_sync_store(_cleanup_fallback)


def reset_for_tests() -> None:
    """Drop process-local adapter state; persisted source data is untouched."""
    global _fallback_store, _initialized_persistence, _migrated_store_identity
    _fallback_store = None
    _initialized_persistence = None
    _migrated_store_identity = None
    for adapter_store in (_presentations, _migration_journal, _quarantine):
        adapter_store._data.clear()
        adapter_store._persisted = None
