"""Nested worksurface views inside a canonical Project (#2806).

Design delta to ADR-120326-b51e: a Project is the resource context; a
worksurface view is a named, ordered presentation within that context.
No parallel store and no second authority: every view index row and every
view's layout row lives in `services.home_layouts.layout_store` under the
`project:{workspace_id}:{project_id}:...` namespace, serialized by the same
`_save_lock` and confirmed with the same read-back durability contract.

Ownership (#2806 AC2):
- Personal by default: each member customizes their own views independently
  under `project:{ws}:{project}:u:{owner_id}:views`.
- Shared Project baseline: an explicit, authorized publish action snapshots
  sanitized presentation structure (no temporary adaptive items, no private
  drafts, selection, chat or grants) under `project:{ws}:{project}:baseline:views`.
  A newly published baseline never silently overwrites an existing personal
  arrangement; users see `hasNewerBaseline` + a structured diff and may opt in.

Migration (#2806 AC1):
- A Project with a single pre-existing composition at `project:{ws}:{project}`
  migrates idempotently to one initial view (`wv-overview`, titled "Overview")
  without duplicating any canonical resource or creating extra views on replay.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from services import home_layouts
from services.dashboard_layouts import LayoutPersistenceError, _backend, _settle
from services.home_layouts import (
    CompositionScope,
    HomeLayout,
    HomeLayoutRecord,
    HomeRegion,
    LayoutError,
    OwnerScope,
    _save_lock,
    check_idempotency_replay,
    payload_fingerprint,
    record_idempotency_receipt,
    validate_idempotency_key,
)

logger = logging.getLogger("hive.worksurface_views")

VIEWS_SCHEMA_VERSION = 1
VIEW_ID_PREFIX = "wv-"
DEFAULT_INITIAL_VIEW_ID = "wv-overview"
DEFAULT_INITIAL_VIEW_TITLE = "Overview"
MAX_VIEWS_PER_PROJECT = 24
MAX_VIEW_TITLE_LEN = 80

_VIEW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class ViewNotFoundError(LayoutError):
    """The named worksurface view does not exist in this Project for this owner."""

    def __init__(self, view_id: str) -> None:
        self.view_id = view_id
        super().__init__(f"worksurface view {view_id!r} was not found in this project")


class ViewConflictError(Exception):
    """The worksurface view list moved while the caller was editing (#2806 AC4)."""

    def __init__(self, expected: int, stored: ProjectViewsRecord) -> None:
        self.expected = expected
        self.stored = stored
        super().__init__(
            f"worksurface views conflict: expected revision {expected}, stored is {stored.revision}"
        )


class WorksurfaceViewMeta(BaseModel):
    """Durable metadata for one worksurface view tab inside a Project (#2806 AC1).

    `view_id` is stable and minted (`wv-...`) — never derived from `title`, so
    renaming a tab never alters its key, deep link, or stored layout row.
    """

    model_config = ConfigDict(extra="forbid")

    view_id: str
    workspace_id: str
    project_id: str
    owner_scope: OwnerScope = "personal"
    owner_id: str | None = None
    title: str
    order: int = Field(default=0, ge=0)
    hidden: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("view_id")
    @classmethod
    def _shape_view_id(cls, value: str) -> str:
        if not _VIEW_ID_RE.fullmatch(value):
            raise ValueError(f"view_id {value!r} is not a valid worksurface view id")
        return value

    @field_validator("title")
    @classmethod
    def _shape_title(cls, value: str) -> str:
        clean = _CONTROL_CHARS.sub("", value).strip()
        if not clean:
            raise ValueError("view title must not be empty")
        if len(clean) > MAX_VIEW_TITLE_LEN:
            raise ValueError(f"view title must be at most {MAX_VIEW_TITLE_LEN} characters")
        return clean


class ProjectViewsRecord(BaseModel):
    """Ordered view tab index for one (Workspace, Project, owner scope)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = VIEWS_SCHEMA_VERSION
    revision: int = 0
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    adopted_baseline_revision: int = 0
    views: list[WorksurfaceViewMeta] = Field(default_factory=list)
    idempotency_receipts: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator("views")
    @classmethod
    def _bounded_unique_views(cls, views: list[WorksurfaceViewMeta]) -> list[WorksurfaceViewMeta]:
        if len(views) > MAX_VIEWS_PER_PROJECT:
            raise ValueError(f"a project holds at most {MAX_VIEWS_PER_PROJECT} worksurface views")
        seen: set[str] = set()
        for view in views:
            if view.view_id in seen:
                raise ValueError(f"duplicate view_id {view.view_id!r}")
            seen.add(view.view_id)
        return sorted(views, key=lambda v: (v.order, v.view_id))


def _validate_id(name: str, value: str) -> str:
    if not isinstance(value, str) or not value.strip() or ":" in value:
        raise LayoutError(f"{name} must be a non-empty id without ':'")
    return value


def _personal_index_key(workspace_id: str, project_id: str, owner_id: str) -> str:
    _validate_id("workspace_id", workspace_id)
    _validate_id("project_id", project_id)
    _validate_id("owner_id", owner_id)
    return f"project:{workspace_id}:{project_id}:u:{owner_id}:views"


def _baseline_index_key(workspace_id: str, project_id: str) -> str:
    _validate_id("workspace_id", workspace_id)
    _validate_id("project_id", project_id)
    return f"project:{workspace_id}:{project_id}:baseline:views"


def view_scope(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str | None = None,
    owner_scope: OwnerScope = "personal",
) -> CompositionScope:
    """The `CompositionScope` addressing one view's durable layout row."""
    _validate_id("workspace_id", workspace_id)
    _validate_id("project_id", project_id)
    if owner_scope == "baseline":
        return CompositionScope(
            host="project",
            workspace_id=workspace_id,
            project_id=project_id,
            view_id=view_id,
            owner_scope="baseline",
        )
    _validate_id("owner_id", owner_id or "")
    return CompositionScope(
        host="project",
        workspace_id=workspace_id,
        project_id=project_id,
        view_id=view_id,
        owner_scope="personal",
        owner_id=owner_id,
    )


def _mint_view_id() -> str:
    """Mint a random stable view id (`wv-<hex>`), never derived from the label."""
    return f"{VIEW_ID_PREFIX}{uuid.uuid4().hex[:12]}"


def _load_index(key: str) -> ProjectViewsRecord:
    raw = home_layouts._store().get(key)
    if not isinstance(raw, dict):
        return ProjectViewsRecord()
    try:
        return ProjectViewsRecord.model_validate(raw)
    except Exception:
        logger.warning("worksurface view index %r was unreadable; serving empty", key)
        return ProjectViewsRecord()


def _write_index(key: str, record: ProjectViewsRecord) -> ProjectViewsRecord:
    store = home_layouts._store()
    try:
        store[key] = record.model_dump(mode="json")
    except Exception as exc:
        raise LayoutPersistenceError(
            f"the worksurface view store refused the write for {key!r}: {exc}"
        ) from exc
    backend = _backend(store)
    if backend is None:
        confirmed = _load_index(key)
    else:
        _settle(backend)
        raw_doc = backend.get_raw(home_layouts.STORE_NAME, key)
        confirmed = (
            ProjectViewsRecord.model_validate(json.loads(raw_doc))
            if raw_doc
            else ProjectViewsRecord()
        )
    if confirmed.revision != record.revision:
        raise LayoutPersistenceError(
            f"worksurface view index {key!r} read back at revision "
            f"{confirmed.revision}, not {record.revision}"
        )
    return confirmed


def _default_initial_view(
    workspace_id: str,
    project_id: str,
    *,
    owner_id: str | None,
    owner_scope: OwnerScope,
) -> WorksurfaceViewMeta:
    now = datetime.now(UTC)
    return WorksurfaceViewMeta(
        view_id=DEFAULT_INITIAL_VIEW_ID,
        workspace_id=workspace_id,
        project_id=project_id,
        owner_scope=owner_scope,
        owner_id=owner_id if owner_scope == "personal" else None,
        title=DEFAULT_INITIAL_VIEW_TITLE,
        order=0,
        hidden=False,
        created_at=now,
        updated_at=now,
    )


def _normalize_order(views: list[WorksurfaceViewMeta]) -> list[WorksurfaceViewMeta]:
    return [v.model_copy(update={"order": idx}) for idx, v in enumerate(views)]


def _effective_personal_index(
    workspace_id: str,
    project_id: str,
    owner_id: str,
) -> tuple[ProjectViewsRecord, ProjectViewsRecord]:
    """Return `(effective_personal, baseline)` without persisting on reads.

    Migration precedence (#2806 AC1/AC2):
    1. If this user already saved personal views (`revision > 0`), return them
       untouched — a newer baseline NEVER silently overwrites them.
    2. Otherwise if a published baseline exists, offer its views as this user's
       starting arrangement (recording `adopted_baseline_revision`).
    3. Otherwise offer one initial "Overview" view (`wv-overview`), seeding its
       layout idempotently from any legacy single Project composition if present.
    """
    personal = _load_index(_personal_index_key(workspace_id, project_id, owner_id))
    baseline = _load_index(_baseline_index_key(workspace_id, project_id))
    if personal.revision > 0 and personal.views:
        return personal, baseline
    if baseline.revision > 0 and baseline.views:
        cloned = [
            v.model_copy(
                update={
                    "owner_scope": "personal",
                    "owner_id": owner_id,
                }
            )
            for v in baseline.views
        ]
        return (
            ProjectViewsRecord(
                revision=0,
                updated_at=baseline.updated_at,
                adopted_baseline_revision=baseline.revision,
                views=cloned,
            ),
            baseline,
        )
    return (
        ProjectViewsRecord(
            revision=0,
            views=[
                _default_initial_view(
                    workspace_id,
                    project_id,
                    owner_id=owner_id,
                    owner_scope="personal",
                )
            ],
        ),
        baseline,
    )


def _effective_view_layout(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
    personal_record: ProjectViewsRecord,
    baseline_record: ProjectViewsRecord,
) -> HomeLayoutRecord:
    """Resolve one view's layout, applying idempotent migration when untouched."""
    scope = view_scope(workspace_id, project_id, view_id, owner_id=owner_id)
    stored = home_layouts.load_scope(scope)
    if stored.revision > 0:
        return stored
    # If the user hasn't written this view yet and a baseline defines it (and
    # this user started from that baseline), offer the baseline's layout.
    if (
        personal_record.revision == 0
        and baseline_record.revision > 0
        and any(v.view_id == view_id for v in baseline_record.views)
    ):
        base_layout = home_layouts.load_scope(
            view_scope(workspace_id, project_id, view_id, owner_scope="baseline")
        )
        if base_layout.revision > 0:
            return HomeLayoutRecord(
                revision=0,
                updated_at=base_layout.updated_at,
                layout=base_layout.layout.model_copy(deep=True),
            )
    # Idempotent legacy migration (#2806 AC1): one existing single Project
    # layout (`project:{ws}:{project}`) migrates to `wv-overview` without
    # duplicating canonical resources.
    if view_id == DEFAULT_INITIAL_VIEW_ID:
        legacy_scope = CompositionScope(
            host="project", workspace_id=workspace_id, project_id=project_id
        )
        legacy = home_layouts.load_scope(legacy_scope)
        if legacy.revision > 0:
            migrated_regions = [
                r.model_copy(update={"slot_role": r.slot_role or "fixed"})
                for r in legacy.layout.regions
            ]
            return HomeLayoutRecord(
                revision=0,
                updated_at=legacy.updated_at,
                layout=HomeLayout(regions=migrated_regions),
            )
    return HomeLayoutRecord(revision=0, layout=HomeLayout(regions=[]))


def ensure_view_exists(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
) -> tuple[WorksurfaceViewMeta, CompositionScope, HomeLayoutRecord]:
    """Resolve an authorized view and its effective layout for read/write doors."""
    personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
    meta = next((v for v in personal.views if v.view_id == view_id), None)
    if meta is None:
        raise ViewNotFoundError(view_id)
    scope = view_scope(workspace_id, project_id, view_id, owner_id=owner_id)
    layout = _effective_view_layout(
        workspace_id,
        project_id,
        view_id,
        owner_id=owner_id,
        personal_record=personal,
        baseline_record=baseline,
    )
    return meta, scope, layout


def _materialize_seeded_layout_if_needed(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
) -> CompositionScope:
    """When a view's first write lands on a migrated/baseline-seeded layout,
    copy those initial regions into the view's own row at revision 0 and
    materialize the personal view index so future baseline publishes never
    silently overwrite this user's customizations (#2806 AC2)."""
    scope = view_scope(workspace_id, project_id, view_id, owner_id=owner_id)
    personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
    if not any(v.view_id == view_id for v in personal.views):
        raise ViewNotFoundError(view_id)
    if personal.revision == 0:
        index_key = _personal_index_key(workspace_id, project_id, owner_id)
        now = datetime.now(UTC)
        _write_index(
            index_key,
            ProjectViewsRecord(
                schema_version=VIEWS_SCHEMA_VERSION,
                revision=1,
                updated_at=now,
                adopted_baseline_revision=personal.adopted_baseline_revision,
                views=personal.views,
            ),
        )
    stored = home_layouts.load_scope(scope)
    if stored.revision > 0:
        return scope
    seeded = _effective_view_layout(
        workspace_id,
        project_id,
        view_id,
        owner_id=owner_id,
        personal_record=personal,
        baseline_record=baseline,
    )
    if seeded.layout.regions:
        # Write the migrated regions at revision 0 so `expected_revision=0`
        # still matches the revision the GET offered to the client!
        home_layouts._write(
            scope.durable_key(),
            HomeLayoutRecord(
                schema_version=home_layouts.SCHEMA_VERSION,
                revision=0,
                updated_at=seeded.updated_at,
                layout=seeded.layout,
            ),
        )
    return scope


def _view_dict(meta: WorksurfaceViewMeta, layout: HomeLayoutRecord) -> dict[str, Any]:
    return {
        "view_id": meta.view_id,
        "workspace_id": meta.workspace_id,
        "project_id": meta.project_id,
        "owner_scope": meta.owner_scope,
        "title": meta.title,
        "order": meta.order,
        "hidden": meta.hidden,
        "layout_revision": layout.revision,
        "updated_at": meta.updated_at.isoformat(),
        "created_at": meta.created_at.isoformat(),
    }


def list_views(workspace_id: str, project_id: str, *, owner_id: str) -> dict[str, Any]:
    """List this user's worksurface views for one Project, plus baseline status."""
    personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
    views_out = []
    for meta in personal.views:
        layout = _effective_view_layout(
            workspace_id,
            project_id,
            meta.view_id,
            owner_id=owner_id,
            personal_record=personal,
            baseline_record=baseline,
        )
        views_out.append(_view_dict(meta, layout))
    has_newer_baseline = (
        baseline.revision > 0
        and personal.revision > 0
        and baseline.revision > personal.adopted_baseline_revision
    )
    return {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "owner_scope": "personal",
        "revision": personal.revision,
        "updatedAt": personal.updated_at.isoformat(),
        "views": views_out,
        "baseline": {
            "revision": baseline.revision,
            "updatedAt": baseline.updated_at.isoformat() if baseline.revision > 0 else None,
            "adoptedRevision": personal.adopted_baseline_revision,
            "hasNewerBaseline": has_newer_baseline,
        },
    }


def get_view(workspace_id: str, project_id: str, view_id: str, *, owner_id: str) -> dict[str, Any]:
    """Return one view's metadata and durable layout, or raise `ViewNotFoundError`."""
    meta, _scope, layout = ensure_view_exists(workspace_id, project_id, view_id, owner_id=owner_id)
    return {
        "view": _view_dict(meta, layout),
        "revision": layout.revision,
        "updatedAt": layout.updated_at.isoformat(),
        "regions": [r.model_dump(mode="json") for r in layout.layout.regions],
    }


def _seed_personal_views_for_write(
    workspace_id: str,
    project_id: str,
    owner_id: str,
    personal: ProjectViewsRecord,
    baseline: ProjectViewsRecord,
) -> None:
    """When first materializing a personal view index, copy any baseline/legacy
    layouts into the user's personal view layout rows so later baseline updates
    cannot retroactively mutate this user's views."""
    if personal.revision > 0:
        return
    for meta in personal.views:
        scope = view_scope(workspace_id, project_id, meta.view_id, owner_id=owner_id)
        if home_layouts.load_scope(scope).revision > 0:
            continue
        effective = _effective_view_layout(
            workspace_id,
            project_id,
            meta.view_id,
            owner_id=owner_id,
            personal_record=personal,
            baseline_record=baseline,
        )
        if effective.layout.regions:
            home_layouts.save_composition(scope, effective.layout)


def _check_view_conflict(stored: ProjectViewsRecord, expected_revision: int | None) -> None:
    if expected_revision is not None and expected_revision != stored.revision:
        raise ViewConflictError(expected_revision, stored)


def create_view(
    workspace_id: str,
    project_id: str,
    *,
    owner_id: str,
    title: str,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> tuple[WorksurfaceViewMeta, ProjectViewsRecord]:
    """Create a new empty worksurface view (no unrequested starter modules)."""
    key = validate_idempotency_key(idempotency_key)
    clean_title = _CONTROL_CHARS.sub("", title).strip()
    if not clean_title or len(clean_title) > MAX_VIEW_TITLE_LEN:
        raise LayoutError(f"view title must be 1..{MAX_VIEW_TITLE_LEN} characters")
    fingerprint = payload_fingerprint("create_view", {"title": clean_title})
    index_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        stored_raw = _load_index(index_key)
        if check_idempotency_replay(stored_raw.idempotency_receipts, key, fingerprint):
            return stored_raw.views[-1], stored_raw
        _check_view_conflict(personal, expected_revision)
        if len(personal.views) >= MAX_VIEWS_PER_PROJECT:
            raise LayoutError(f"a project holds at most {MAX_VIEWS_PER_PROJECT} worksurface views")
        _seed_personal_views_for_write(workspace_id, project_id, owner_id, personal, baseline)
        now = datetime.now(UTC)
        created = WorksurfaceViewMeta(
            view_id=_mint_view_id(),
            workspace_id=workspace_id,
            project_id=project_id,
            owner_scope="personal",
            owner_id=owner_id,
            title=clean_title,
            order=len(personal.views),
            hidden=False,
            created_at=now,
            updated_at=now,
        )
        next_views = _normalize_order([*personal.views, created])
        next_rev = personal.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=personal.adopted_baseline_revision,
            views=next_views,
            idempotency_receipts=record_idempotency_receipt(
                stored_raw.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        confirmed = _write_index(index_key, written)
        final_meta = next(v for v in confirmed.views if v.view_id == created.view_id)
        return final_meta, confirmed


def rename_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
    title: str,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> tuple[WorksurfaceViewMeta, ProjectViewsRecord]:
    """Rename a view in place. `view_id` and its durable layout key never change."""
    key = validate_idempotency_key(idempotency_key)
    clean_title = _CONTROL_CHARS.sub("", title).strip()
    if not clean_title or len(clean_title) > MAX_VIEW_TITLE_LEN:
        raise LayoutError(f"view title must be 1..{MAX_VIEW_TITLE_LEN} characters")
    fingerprint = payload_fingerprint("rename_view", {"view_id": view_id, "title": clean_title})
    index_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        stored_raw = _load_index(index_key)
        if check_idempotency_replay(stored_raw.idempotency_receipts, key, fingerprint):
            found = next((v for v in stored_raw.views if v.view_id == view_id), None)
            if found is None:
                raise ViewNotFoundError(view_id)
            return found, stored_raw
        _check_view_conflict(personal, expected_revision)
        if not any(v.view_id == view_id for v in personal.views):
            raise ViewNotFoundError(view_id)
        _seed_personal_views_for_write(workspace_id, project_id, owner_id, personal, baseline)
        now = datetime.now(UTC)
        next_views = [
            v.model_copy(update={"title": clean_title, "updated_at": now})
            if v.view_id == view_id
            else v
            for v in personal.views
        ]
        next_rev = personal.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=personal.adopted_baseline_revision,
            views=next_views,
            idempotency_receipts=record_idempotency_receipt(
                stored_raw.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        confirmed = _write_index(index_key, written)
        return next(v for v in confirmed.views if v.view_id == view_id), confirmed


def duplicate_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
    title: str | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> tuple[WorksurfaceViewMeta, ProjectViewsRecord]:
    """Duplicate a view's presentation layout with fresh widget instance ids.

    Never duplicates canonical resources: every copied widget references the
    same `(resource_type, resource_id)` with its own `wi-*` presentation id.
    """
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("duplicate_view", {"view_id": view_id, "title": title})
    index_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        stored_raw = _load_index(index_key)
        if check_idempotency_replay(stored_raw.idempotency_receipts, key, fingerprint):
            return stored_raw.views[-1], stored_raw
        _check_view_conflict(personal, expected_revision)
        source_meta = next((v for v in personal.views if v.view_id == view_id), None)
        if source_meta is None:
            raise ViewNotFoundError(view_id)
        if len(personal.views) >= MAX_VIEWS_PER_PROJECT:
            raise LayoutError(f"a project holds at most {MAX_VIEWS_PER_PROJECT} worksurface views")
        _seed_personal_views_for_write(workspace_id, project_id, owner_id, personal, baseline)
        source_layout = _effective_view_layout(
            workspace_id,
            project_id,
            view_id,
            owner_id=owner_id,
            personal_record=personal,
            baseline_record=baseline,
        )
        raw_title = (title or f"{source_meta.title} copy").strip()
        clean_title = _CONTROL_CHARS.sub("", raw_title).strip()[:MAX_VIEW_TITLE_LEN]
        if not clean_title:
            raise LayoutError("view title must not be empty")
        now = datetime.now(UTC)
        new_view_id = _mint_view_id()
        cloned_regions = [
            r.model_copy(update={"id": home_layouts._mint_instance_id(r.module or r.kind)})
            for r in source_layout.layout.regions
            if not r.temporary
        ]
        if cloned_regions:
            home_layouts.save_composition(
                view_scope(workspace_id, project_id, new_view_id, owner_id=owner_id),
                HomeLayout(regions=cloned_regions),
            )
        duplicated = WorksurfaceViewMeta(
            view_id=new_view_id,
            workspace_id=workspace_id,
            project_id=project_id,
            owner_scope="personal",
            owner_id=owner_id,
            title=clean_title,
            order=source_meta.order + 1,
            hidden=False,
            created_at=now,
            updated_at=now,
        )
        updated_list = list(personal.views)
        insert_at = next(i for i, v in enumerate(updated_list) if v.view_id == view_id) + 1
        updated_list.insert(insert_at, duplicated)
        next_views = _normalize_order(updated_list)
        next_rev = personal.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=personal.adopted_baseline_revision,
            views=next_views,
            idempotency_receipts=record_idempotency_receipt(
                stored_raw.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        confirmed = _write_index(index_key, written)
        return next(v for v in confirmed.views if v.view_id == new_view_id), confirmed


def reorder_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
    order: int,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> ProjectViewsRecord:
    """Move a view tab to dense ordinal `order` (0..n-1)."""
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("reorder_view", {"view_id": view_id, "order": order})
    index_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        stored_raw = _load_index(index_key)
        if check_idempotency_replay(stored_raw.idempotency_receipts, key, fingerprint):
            return stored_raw
        _check_view_conflict(personal, expected_revision)
        idx = next((i for i, v in enumerate(personal.views) if v.view_id == view_id), None)
        if idx is None:
            raise ViewNotFoundError(view_id)
        if order < 0 or order >= len(personal.views):
            raise LayoutError(f"order {order} is outside 0..{len(personal.views) - 1}")
        _seed_personal_views_for_write(workspace_id, project_id, owner_id, personal, baseline)
        items = list(personal.views)
        target = items.pop(idx)
        items.insert(order, target)
        now = datetime.now(UTC)
        next_views = _normalize_order(items)
        next_rev = personal.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=personal.adopted_baseline_revision,
            views=next_views,
            idempotency_receipts=record_idempotency_receipt(
                stored_raw.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        return _write_index(index_key, written)


def set_view_hidden(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
    hidden: bool,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> ProjectViewsRecord:
    """Close (`hidden=True`) or reopen (`hidden=False`) a view tab without deleting it."""
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("set_view_hidden", {"view_id": view_id, "hidden": hidden})
    index_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        stored_raw = _load_index(index_key)
        if check_idempotency_replay(stored_raw.idempotency_receipts, key, fingerprint):
            return stored_raw
        _check_view_conflict(personal, expected_revision)
        target = next((v for v in personal.views if v.view_id == view_id), None)
        if target is None:
            raise ViewNotFoundError(view_id)
        if hidden:
            visible_after = [v for v in personal.views if not v.hidden and v.view_id != view_id]
            if not visible_after:
                raise LayoutError("cannot close the only visible view; create another view first")
        _seed_personal_views_for_write(workspace_id, project_id, owner_id, personal, baseline)
        now = datetime.now(UTC)
        next_views = [
            v.model_copy(update={"hidden": hidden, "updated_at": now})
            if v.view_id == view_id
            else v
            for v in personal.views
        ]
        next_rev = personal.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=personal.adopted_baseline_revision,
            views=next_views,
            idempotency_receipts=record_idempotency_receipt(
                stored_raw.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        return _write_index(index_key, written)


def delete_view(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> ProjectViewsRecord:
    """Delete one presentation view only; never touches canonical Project assets."""
    key = validate_idempotency_key(idempotency_key)
    fingerprint = payload_fingerprint("delete_view", {"view_id": view_id})
    index_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        stored_raw = _load_index(index_key)
        if check_idempotency_replay(stored_raw.idempotency_receipts, key, fingerprint):
            return stored_raw
        _check_view_conflict(personal, expected_revision)
        if not any(v.view_id == view_id for v in personal.views):
            raise ViewNotFoundError(view_id)
        remaining = [v for v in personal.views if v.view_id != view_id]
        if not remaining:
            raise LayoutError("cannot delete the only worksurface view in a project")
        _seed_personal_views_for_write(workspace_id, project_id, owner_id, personal, baseline)
        # Ensure at least one remaining view is visible.
        if all(v.hidden for v in remaining):
            remaining[0] = remaining[0].model_copy(update={"hidden": False})
        now = datetime.now(UTC)
        next_views = _normalize_order(remaining)
        next_rev = personal.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=personal.adopted_baseline_revision,
            views=next_views,
            idempotency_receipts=record_idempotency_receipt(
                stored_raw.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        confirmed = _write_index(index_key, written)
        # Drop the deleted view's presentation layout row.
        layout_key = view_scope(workspace_id, project_id, view_id, owner_id=owner_id).durable_key()
        home_layouts._store().pop(layout_key, None)
        return confirmed


def _sanitize_regions_for_baseline(regions: list[HomeRegion]) -> list[HomeRegion]:
    """Strip temporary/ephemeral adaptive results before baseline publish (#2806 AC2).

    `HomeRegion` already holds presentation state only (no drafts, selection,
    chat, or grants); filtering `not r.temporary` additionally ensures
    transient adaptive suggestions are never leaked into a shared baseline.
    """
    return [r.model_copy(deep=True) for r in regions if not r.temporary]


def _region_signature(regions: list[HomeRegion]) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            "module": r.module,
            "kind": r.kind,
            "pinned": r.pinned,
            "slot_role": r.slot_role,
            "adaptive_slot": r.adaptive_slot,
            "col_span": r.col_span,
            "size": r.size,
            "position": r.position,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "config": r.config,
        }
        for r in _sanitize_regions_for_baseline(regions)
    ]


def baseline_diff(workspace_id: str, project_id: str, *, owner_id: str) -> dict[str, Any]:
    """Compute a structured diff between this user's personal views and the
    published Project baseline (#2806 AC2)."""
    personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
    personal_by_id = {v.view_id: v for v in personal.views}
    baseline_by_id = {v.view_id: v for v in baseline.views}

    added_views: list[dict[str, Any]] = []
    removed_views: list[dict[str, Any]] = []
    changed_views: list[dict[str, Any]] = []

    for meta in personal.views:
        p_layout = _effective_view_layout(
            workspace_id,
            project_id,
            meta.view_id,
            owner_id=owner_id,
            personal_record=personal,
            baseline_record=baseline,
        )
        p_sig = _region_signature(p_layout.layout.regions)
        b_meta = baseline_by_id.get(meta.view_id)
        if b_meta is None:
            added_views.append(
                {
                    "view_id": meta.view_id,
                    "title": meta.title,
                    "order": meta.order,
                    "region_count": len(p_sig),
                }
            )
            continue
        b_layout = home_layouts.load_scope(
            view_scope(workspace_id, project_id, meta.view_id, owner_scope="baseline")
        )
        b_sig = _region_signature(b_layout.layout.regions)
        changes: list[str] = []
        if meta.title != b_meta.title:
            changes.append(f"title: {b_meta.title!r} -> {meta.title!r}")
        if meta.order != b_meta.order:
            changes.append(f"order: {b_meta.order} -> {meta.order}")
        if meta.hidden != b_meta.hidden:
            changes.append(f"hidden: {b_meta.hidden} -> {meta.hidden}")
        if p_sig != b_sig:
            changes.append(f"regions: {len(b_sig)} -> {len(p_sig)}")
        if changes:
            changed_views.append(
                {
                    "view_id": meta.view_id,
                    "title": meta.title,
                    "changes": changes,
                }
            )

    for b_meta in baseline.views:
        if b_meta.view_id not in personal_by_id:
            removed_views.append({"view_id": b_meta.view_id, "title": b_meta.title})

    return {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "baselineRevision": baseline.revision,
        "personalRevision": personal.revision,
        "addedViews": added_views,
        "removedViews": removed_views,
        "changedViews": changed_views,
        "hasChanges": bool(added_views or removed_views or changed_views),
        "excludedFromBaseline": ["temporary_adaptive", "drafts", "selection", "chat", "grants"],
    }


def publish_baseline(
    workspace_id: str,
    project_id: str,
    *,
    owner_id: str,
    expected_baseline_revision: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Publish a sanitized shared baseline from the caller's personal views (#2806 AC2).

    Other users' personal arrangements are NEVER overwritten by publishing a
    new baseline; only users who have never customized (or who explicitly call
    `adopt_baseline`) receive the new baseline.
    """
    key = validate_idempotency_key(idempotency_key)
    diff = baseline_diff(workspace_id, project_id, owner_id=owner_id)
    fingerprint = payload_fingerprint("publish_baseline", diff)
    base_key = _baseline_index_key(workspace_id, project_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        if check_idempotency_replay(baseline.idempotency_receipts, key, fingerprint):
            return {
                "ok": True,
                "baselineRevision": baseline.revision,
                "updatedAt": baseline.updated_at.isoformat(),
                "viewsCount": len(baseline.views),
                "diff": diff,
            }
        _check_view_conflict(baseline, expected_baseline_revision)
        now = datetime.now(UTC)
        baseline_views: list[WorksurfaceViewMeta] = []
        for meta in personal.views:
            p_layout = _effective_view_layout(
                workspace_id,
                project_id,
                meta.view_id,
                owner_id=owner_id,
                personal_record=personal,
                baseline_record=baseline,
            )
            sanitized = _sanitize_regions_for_baseline(p_layout.layout.regions)
            home_layouts.save_composition(
                view_scope(workspace_id, project_id, meta.view_id, owner_scope="baseline"),
                HomeLayout(regions=sanitized),
            )
            baseline_views.append(
                meta.model_copy(
                    update={
                        "owner_scope": "baseline",
                        "owner_id": None,
                        "updated_at": now,
                    }
                )
            )
        next_rev = baseline.revision + 1
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=next_rev,
            updated_at=now,
            adopted_baseline_revision=next_rev,
            views=_normalize_order(baseline_views),
            idempotency_receipts=record_idempotency_receipt(
                baseline.idempotency_receipts, key, fingerprint, next_rev
            ),
        )
        confirmed = _write_index(base_key, written)
        # Update the publisher's adopted_baseline_revision if they have a personal row.
        personal_key = _personal_index_key(workspace_id, project_id, owner_id)
        personal_raw = _load_index(personal_key)
        if personal_raw.revision > 0:
            _write_index(
                personal_key,
                personal_raw.model_copy(
                    update={
                        "adopted_baseline_revision": confirmed.revision,
                        "revision": personal_raw.revision + 1,
                        "updated_at": now,
                    }
                ),
            )
        return {
            "ok": True,
            "baselineRevision": confirmed.revision,
            "updatedAt": confirmed.updated_at.isoformat(),
            "viewsCount": len(confirmed.views),
            "diff": diff,
        }


def adopt_baseline(
    workspace_id: str,
    project_id: str,
    *,
    owner_id: str,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Explicit opt-in: replace this user's personal views with the published baseline."""
    personal_key = _personal_index_key(workspace_id, project_id, owner_id)
    with _save_lock:
        personal, baseline = _effective_personal_index(workspace_id, project_id, owner_id)
        if baseline.revision == 0 or not baseline.views:
            raise LayoutError("no published baseline exists for this project")
        _check_view_conflict(personal, expected_revision)
        now = datetime.now(UTC)
        adopted_views: list[WorksurfaceViewMeta] = []
        for meta in baseline.views:
            b_layout = home_layouts.load_scope(
                view_scope(workspace_id, project_id, meta.view_id, owner_scope="baseline")
            )
            home_layouts.save_composition(
                view_scope(workspace_id, project_id, meta.view_id, owner_id=owner_id),
                b_layout.layout.model_copy(deep=True),
            )
            adopted_views.append(
                meta.model_copy(
                    update={
                        "owner_scope": "personal",
                        "owner_id": owner_id,
                        "updated_at": now,
                    }
                )
            )
        written = ProjectViewsRecord(
            schema_version=VIEWS_SCHEMA_VERSION,
            revision=personal.revision + 1,
            updated_at=now,
            adopted_baseline_revision=baseline.revision,
            views=_normalize_order(adopted_views),
        )
        _write_index(personal_key, written)
    return list_views(workspace_id, project_id, owner_id=owner_id)


def view_layout_scope_for_write(
    workspace_id: str,
    project_id: str,
    view_id: str,
    *,
    owner_id: str,
) -> CompositionScope:
    """Resolve and seed a personal view's `CompositionScope` for layout writes."""
    with _save_lock:
        return _materialize_seeded_layout_if_needed(
            workspace_id, project_id, view_id, owner_id=owner_id
        )
