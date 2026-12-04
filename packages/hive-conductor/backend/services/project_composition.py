"""Project-scoped composition: the persistent Workspace Agent composes Project
widgets (#2556).

A Project tab's widgets are the same presentation instances Home (#1048)
already models: miniature surfaces holding *references* into canonical
services — never domain rows, never copies. This module applies the Home
layout authority at Project scope instead of writing a competing store, which
is what the #2551 contract ("Generalize existing Home layout authority rather
than writing a competing store") and the project-first direction (PR #2558)
both require. Concretely, the shared vocabulary is literal:

- the same `HomeRegion`/`HomeLayout`/`HomeLayoutRecord` models (one region
  shape; `HomeRegion` grew the optional `module` field naming which first-party
  module a Project widget instantiates — additive, absent on every Home
  region);
- the same error classes (`LayoutConflictError`, `LayoutPersistenceError`,
  `PinnedRegionWriteError`) and the same writer-settle durability contract
  `services.home_layouts` holds: a write that did not land is not a success;
- the same authority split: `save_layout`/`set_region_pinned` are the *user*
  authority (pin anything, or nothing), `compose_adaptive` is the *Agent*
  authority and can only fill unpinned space.

What is Project-specific here:

- **Scope and authorization.** Layouts and module preferences are keyed by
  (Workspace, Project). Every read and write re-resolves authorization from
  canonical persistence — `services.workspace_authority` membership plus the
  embedded Container's `ProjectScopeStore` (the same store `chat_runs` admits
  Runs against, and the one `hitl_authorization` resolves HITL scope in).
  A Project that does not exist, or that lives in another Workspace, is the
  same answer as any other denial: fail closed, no existence oracle. Writing
  follows the Workspace's own rule — viewer members read; every other member
  writes. Composition is presentation, so this adds no permission beyond what
  composing Home already grants, and it never consults (or widens) the
  Project-scoped action grants HITL uses.

- **The module manifest.** The Agent cannot choose what it cannot name. This
  module publishes the Project host's first-party modules — bounded, derived
  from the canonical resource kinds the composition vocabulary already has.
  The versioned, host-owned *registry* is #2552's deliverable and is not
  duplicated here: this manifest is the composition layer's view of which
  modules a Project widget may instantiate, and an unknown `module` id on a
  region is refused at the same door that validates every other payload field.

- **Module preferences.** "More of this, less of that, dismiss this" is
  durable, attributed, per-(Workspace, Project) state — the same shape as
  `services.home_projections` dismissals, keyed by module instead of item.
  The Agent reads preferences in its composition context and records them
  through this one service, so a preference expressed in chat and one
  expressed over the API land in the same row.

- **The Agent's composition context.** `composition_context` is what the
  Agent receives instead of a browser: the authorized current Project, the
  canonical resource references visible from it, the module manifest, the
  durable layout with its revision, and the module preferences. Nothing from
  any other Project is included — cross-Project leakage is a refusal, not a
  field to omit.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import UTC, datetime
from typing import Any, Literal

import stores
from pydantic import BaseModel, ConfigDict, Field

from maistro.projects.scope import Project
from maistro.projects.scope_store import ProjectScopeStore
from services.dashboard_layouts import _backend, _settle
from services.home_layouts import (
    SCHEMA_VERSION,
    HomeLayout,
    HomeLayoutRecord,
    HomeRegion,
    LayoutConflictError,
    LayoutError,
    LayoutPersistenceError,
    PinnedRegionWriteError,
    _validate_resource_pairs,
)
from services.model_store import JsonStore

logger = logging.getLogger("hive.project_composition")

#: The `stores.py`-wired key this service reads and writes. Service-owned
#: (`register_json_store`), exactly like `home_layouts` — durable state added
#: by composition lives beside the only code that writes it, while the
#: deployment's persistence wiring stays centralized so the store cannot
#: silently miss the configured backend and stop surviving a restart.
STORE_NAME = "project_layouts"
PREFERENCES_STORE_NAME = "project_module_preferences"

layout_store: JsonStore = stores.register_json_store(JsonStore(STORE_NAME))
preference_store: JsonStore = stores.register_json_store(JsonStore(PREFERENCES_STORE_NAME))

#: A module preference is one of exactly three directions. Anything else —
#: "always", numeric weights, free text — is a policy engine, not a preference,
#: and is refused rather than stored.
ModulePreference = Literal["dismiss", "more", "less"]
MODULE_PREFERENCES: tuple[str, ...] = ("dismiss", "more", "less")

# ---------------------------------------------------------------------------
# First-party module manifest for the Project host
# ---------------------------------------------------------------------------

#: What a Project widget may be an instance of. Each module names the one
#: region `kind` it renders and the canonical service whose projections it
#: reads at read time (`services.home_projections`). `representations` lists
#: the contextual hosts the #2551 contract defines; M3 ships the compact
#: widget and treats the rest as future host work — naming them keeps the
#: manifest honest about what the module *is* rather than letting the Agent
#: invent module identities it was never offered.
PROJECT_MODULES: dict[str, dict[str, Any]] = {
    module["module_id"]: module
    for module in (
        {
            "module_id": "goal-tracker",
            "title": "Goal tracker",
            "kind": "goals",
            "description": (
                "Miniature projection of the Project's Goals and their run "
                "progress, read from the canonical Goal inspection view."
            ),
            "representations": ["compact-widget", "expanded-widget"],
            "resource_type": "goal",
        },
        {
            "module_id": "backlog-board",
            "title": "Backlog board",
            "kind": "backlog",
            "description": (
                "Miniature projection of the Workspace backlog the Project's "
                "work items live in, read from the canonical backlog service."
            ),
            "representations": ["compact-widget", "expanded-widget"],
            "resource_type": "backlog_item",
        },
        {
            "module_id": "approval-queue",
            "title": "Approval queue",
            "kind": "runs",
            "description": (
                "Runs paused for human settlement — approvals are Run-spine "
                "pauses answered through the governed HITL door, never a "
                "side channel."
            ),
            "representations": ["compact-widget"],
            "resource_type": "run",
        },
        {
            "module_id": "creative-studio",
            "title": "Creative studio",
            "kind": "design",
            "description": (
                "Design surfaces the Project's creative work happens on, "
                "read from the canonical design service."
            ),
            "representations": ["compact-widget", "expanded-widget", "full-screen-editor"],
            "resource_type": "design_surface",
        },
        {
            "module_id": "run-lens",
            "title": "Run lens",
            "kind": "runs",
            "description": (
                "Recent canonical Runs in this Project's Workspace, read "
                "from the Run inspection projection."
            ),
            "representations": ["compact-widget"],
            "resource_type": "run",
        },
        {
            "module_id": "conversation",
            "title": "Conversation",
            "kind": "chat",
            "description": (
                "The Workspace Agent's durable conversation surface — quick "
                "chat and full conversation are the same session."
            ),
            "representations": ["conversation-component"],
            "resource_type": "chat_session",
        },
        {
            "module_id": "attention",
            "title": "Needs you",
            "kind": "attention",
            "description": (
                "Attention items the canonical attention service flags for this Workspace."
            ),
            "representations": ["compact-widget"],
            "resource_type": "attention_item",
        },
        {
            "module_id": "note",
            "title": "Note",
            "kind": "note",
            "description": (
                "A text region the user or the Agent wrote. References no "
                "canonical resource, because it has no other owner."
            ),
            "representations": ["compact-widget"],
            "resource_type": "none",
        },
    )
}

_MODULE_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")

# One lock per service (Home keeps its own): the revision check and the write
# must be one critical section, and this Project scope's serialization must
# not wait behind Home's saves.
_save_lock = threading.RLock()


class ProjectCompositionDenied(PermissionError):
    """The caller is not authorized for this Project's composition.

    Missing Project, foreign-Workspace Project and unauthorized caller are
    deliberately one exception: routes map every denial to the same 404, so
    the boundary is not an existence oracle for other Workspaces' Projects.
    """


class ModulePreferenceError(ValueError):
    """The preference payload names an unknown module or an unknown direction."""


def _key(workspace_id: str, project_id: str) -> str:
    """The store key for one Project's composition.

    `:` is the namespace separator, so an id carrying one would make
    `(ws, project)` and a mangled id collide; canonical ids never carry one,
    and a payload that does is refused at the same validation door as every
    other malformed id.
    """
    for name, value in (("workspace_id", workspace_id), ("project_id", project_id)):
        if not isinstance(value, str) or not value.strip() or ":" in value:
            raise ValueError(f"{name} must be a non-empty id without ':'")
    return f"{workspace_id}:{project_id}"


def _project_store() -> ProjectScopeStore | None:
    """The Project store paired with the canonical Workspace store.

    Same resolution order as `services.hitl_authorization`: the embedded
    Container's store first, the canonical fallback store second. `None`
    means this deployment has no Project scope at all, and every
    authorization denies.
    """
    try:
        from services.engine import get_engine

        container = getattr(getattr(get_engine(), "_agent_port", None), "container", None)
        project_store = getattr(container, "project_scope_store", None)
        if project_store is not None:
            return project_store
    except RuntimeError:
        pass
    from services.workspace_authority import canonical_store_for_tests

    workspace_store = canonical_store_for_tests()
    project_store = getattr(workspace_store, "project_store", None)
    return project_store if project_store is not None else None


async def authorize_composition(
    user_id: str,
    workspace_id: str,
    project_id: str,
) -> tuple[Project, bool]:
    """Resolve `(project, can_write)` or raise `ProjectCompositionDenied`.

    Canonical persistence is the only source of both answers: membership from
    `services.workspace_authority`, the Project row from the `ProjectScopeStore`.
    A Project from another Workspace is `ProjectCompositionDenied` — the same
    exception, so no caller can distinguish "foreign" from "missing".
    """
    from services import workspace_authority

    role = await workspace_authority.member_role(user_id, workspace_id)
    if role is None:
        raise ProjectCompositionDenied("project not found")
    project_store = _project_store()
    if project_store is None:
        raise ProjectCompositionDenied("project not found")
    try:
        project = await project_store.get(project_id)
    except (KeyError, ValueError) as exc:
        raise ProjectCompositionDenied("project not found") from exc
    if project is None or getattr(project, "workspace_id", None) != workspace_id:
        raise ProjectCompositionDenied("project not found")
    return project, role != "viewer"


# ---------------------------------------------------------------------------
# Durable layout — the Home contract at Project scope
# ---------------------------------------------------------------------------


def _store() -> JsonStore:
    return layout_store


def _empty() -> HomeLayoutRecord:
    return HomeLayoutRecord(layout=HomeLayout())


def load(workspace_id: str, project_id: str) -> HomeLayoutRecord:
    """This Project's stored record, or an empty one if it never saved."""
    raw = _store().get(_key(workspace_id, project_id))
    if not isinstance(raw, dict):
        return _empty()
    try:
        return HomeLayoutRecord.model_validate(raw)
    except Exception:
        # A layout is a preference: degrade to "not saved yet" rather than
        # brick the Project tab — the same rule Home applies to its row.
        logger.warning(
            "project layout for %s was unreadable; serving empty", _key(workspace_id, project_id)
        )
        return _empty()


def effective(workspace_id: str, project_id: str) -> HomeLayoutRecord:
    """What the Project tab renders: the stored record, else an empty one.

    Unlike Home, a Project tab that was never composed starts *empty*, not
    with a default composition: Home is the Workspace-wide surface whose
    default is product-defined, while a Project's widgets are composed for it
    — by the user or by the Agent — from the module manifest.
    """
    return load(workspace_id, project_id)


def default_layout() -> HomeLayout:
    """A Project tab starts with no regions: nothing is presumed for it."""
    return HomeLayout(regions=[])


def _validate_module_bindings(regions: list[HomeRegion]) -> None:
    """A region naming a module must name a module the manifest publishes."""
    for region in regions:
        if region.module is not None and region.module not in PROJECT_MODULES:
            raise LayoutError(
                f"region {region.id!r} instantiates module {region.module!r}, "
                "which the Project host does not offer"
            )


def _write(key: str, record: HomeLayoutRecord) -> None:
    try:
        _store()[key] = record.model_dump(mode="json")
    except Exception as exc:
        raise LayoutPersistenceError(
            f"the project layout store refused the write for {key!r}: {exc}"
        ) from exc


def _read_back(key: str, written: HomeLayoutRecord) -> HomeLayoutRecord:
    """Confirm the write against the durable row, not the cache dict.

    Same writer-settle discipline as Home and the dashboard: with a backend
    configured, settle the queued transaction and read the raw document; a
    revision mismatch after settle is a persistence failure, not a 200.
    """
    store = _store()
    backend = _backend(store)
    if backend is None:
        confirmed = load(*key.split(":", 1))
    else:
        _settle(backend)
        confirmed = _from_document(backend.get_raw(STORE_NAME, key), key)
    if confirmed.revision != written.revision:
        raise LayoutPersistenceError(
            f"the project layout {key!r} read back at revision "
            f"{confirmed.revision}, not the {written.revision} just written"
        )
    return confirmed


def _from_document(document: str | None, key: str) -> HomeLayoutRecord:
    import json

    if not document:
        return _empty()
    try:
        return HomeLayoutRecord.model_validate(json.loads(document))
    except Exception:
        logger.warning("project layout document for %s was unreadable", key)
        return _empty()


def save_layout(
    workspace_id: str,
    project_id: str,
    layout: HomeLayout,
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Store the user's full layout for this Project, or raise.

    The user authority: pin any, all, or no regions; move, add, remove.
    Returns the record as read back from durability.
    """
    _validate_resource_pairs(layout.regions)
    _validate_module_bindings(layout.regions)
    key = _key(workspace_id, project_id)
    with _save_lock:
        stored = load(workspace_id, project_id)
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        written = HomeLayoutRecord(
            schema_version=SCHEMA_VERSION,
            revision=stored.revision + 1,
            updated_at=datetime.now(UTC),
            layout=layout,
        )
        _write(key, written)
        return _read_back(key, written)


def set_region_pinned(
    workspace_id: str,
    project_id: str,
    region_id: str,
    *,
    pinned: bool,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Pin or unpin one region — the smallest user-authority operation.

    One door for the route, the tool and any client; pinning into a Project
    that never saved persists the (empty) composition with the pin applied.
    """
    with _save_lock:
        stored = load(workspace_id, project_id)
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        regions = [r.model_copy() for r in stored.layout.regions]
        target = next((r for r in regions if r.id == region_id), None)
        if target is None:
            raise LayoutError(f"no region {region_id!r} in the Project composition")
        target.pinned = pinned
        return save_layout(
            workspace_id,
            project_id,
            HomeLayout(regions=regions),
            expected_revision=stored.revision,
        )


def compose_adaptive(
    workspace_id: str,
    project_id: str,
    adaptive_regions: list[HomeRegion],
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Write the Agent's composition of this Project's unpinned space.

    The *Agent* authority, identical in kind to Home's: pinned regions are
    refused (a pinned payload, an overlap with stored pinned regions, or
    composing a fully pinned Project), stale revisions are
    `LayoutConflictError` carrying the stored record so the caller can retry
    against it, and unpinned regions absent from the payload are dropped —
    the Agent owns the unpinned composition, including removals.
    """
    for region in adaptive_regions:
        if region.pinned:
            raise PinnedRegionWriteError(
                f"region {region.id!r} is pinned: the Agent composes only unpinned space"
            )
    _validate_resource_pairs(adaptive_regions)
    _validate_module_bindings(adaptive_regions)
    key = _key(workspace_id, project_id)
    with _save_lock:
        stored = load(workspace_id, project_id)
        if expected_revision is not None and expected_revision != stored.revision:
            raise LayoutConflictError(expected_revision, stored)
        visible = stored.layout if stored.revision else default_layout()
        # An untouched Project (revision 0) is all composable space: the Agent
        # setting up a generic Project is exactly the journey this service
        # exists for. Only a layout the user actually saved — pin 100%, or a
        # composition explicitly emptied — leaves the Agent nothing.
        if stored.revision and not any(not r.pinned for r in visible.regions) and adaptive_regions:
            raise PinnedRegionWriteError(
                "the user left no unpinned space: every region of this Project "
                "is pinned or the Project is explicitly empty, so there is "
                "nothing for the Agent to compose"
            )
        pinned = [r for r in visible.regions if r.pinned]
        pinned_ids = {r.id for r in pinned}
        overlap = pinned_ids & {r.id for r in adaptive_regions}
        if overlap:
            raise PinnedRegionWriteError(
                f"the compose payload rewrites pinned region(s) {sorted(overlap)}"
            )
        layout = HomeLayout(regions=[*pinned, *adaptive_regions])
        written = HomeLayoutRecord(
            schema_version=SCHEMA_VERSION,
            revision=stored.revision + 1,
            updated_at=datetime.now(UTC),
            layout=layout,
        )
        _write(key, written)
        return _read_back(key, written)


# ---------------------------------------------------------------------------
# Module preferences — "more of this / less of this / not this"
# ---------------------------------------------------------------------------


def _preference_key(workspace_id: str, project_id: str, module_id: str) -> str:
    return f"{_key(workspace_id, project_id)}:{module_id}"


def record_module_preference(
    workspace_id: str,
    project_id: str,
    module_id: str,
    preference: str,
    *,
    actor: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Record one module preference. Durable, attributed, counted.

    The key is `(Workspace, Project, module)`, so "less backlog on this
    Project" never touches another Project's composition — the same scoping
    rule Home dismissals apply to items. Re-recording a module updates the
    row in place (last preference wins, counts accumulate) rather than
    forking one row per expression.
    """
    if module_id not in PROJECT_MODULES:
        raise ModulePreferenceError(f"module {module_id!r} is not one the Project host offers")
    if preference not in MODULE_PREFERENCES:
        raise ModulePreferenceError(
            f"preference {preference!r} is not one of {list(MODULE_PREFERENCES)}"
        )
    clean_reason = (reason or "").strip()[:512] or None
    key = _preference_key(workspace_id, project_id, module_id)
    now = datetime.now(UTC).isoformat()
    prior = preference_store.get(key)
    prior_count = int(prior.get("count", 0)) if isinstance(prior, dict) else 0
    prior_first = prior.get("first_at") if isinstance(prior, dict) else None
    # The latest expression wins for the direction; a re-expression without a
    # new reason keeps the recorded why rather than erasing it.
    if clean_reason is None and isinstance(prior, dict):
        clean_reason = prior.get("reason")
    record = {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "module_id": module_id,
        "preference": preference,
        "count": prior_count + 1,
        "first_at": prior_first or now,
        "last_at": now,
        "recorded_by": actor,
        "reason": clean_reason,
    }
    preference_store[key] = record
    return record


def module_preferences(workspace_id: str, project_id: str) -> dict[str, dict[str, Any]]:
    """This Project's module preferences, keyed by module id. Nothing else."""
    prefix = f"{_key(workspace_id, project_id)}:"
    out: dict[str, dict[str, Any]] = {}
    for key, record in preference_store.items():
        if not key.startswith(prefix) or not isinstance(record, dict):
            continue
        module_id = key.removeprefix(prefix)
        out[module_id] = {
            "preference": record.get("preference"),
            "count": int(record.get("count", 1)),
            "reason": record.get("reason"),
            "last_at": record.get("last_at"),
        }
    return out


# ---------------------------------------------------------------------------
# The Agent's composition context
# ---------------------------------------------------------------------------


class CompositionContext(BaseModel):
    """What the persistent Agent receives instead of a browser.

    Exactly the authorized Project's own state: its identity, the modules it
    may instantiate, the canonical resource references visible from it, the
    durable layout with the revision a compose must be built against, and the
    recorded module preferences. There is no field by which another Project's
    state could appear, and `composition_context` never queries one.
    """

    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    project_id: str
    project_name: str
    parent_project_id: str | None = None
    is_root: bool = False
    modules: list[dict[str, Any]] = Field(default_factory=list)
    regions: list[dict[str, Any]] = Field(default_factory=list)
    revision: int = 0
    resources: list[dict[str, Any]] = Field(default_factory=list)
    preferences: dict[str, dict[str, Any]] = Field(default_factory=dict)


async def composition_context(
    user_id: str,
    workspace_id: str,
    project_id: str,
) -> CompositionContext:
    """Build the composition context, authorized, for one Project.

    Authorization first (`authorize_composition`), then reads that only
    address this Project: its layout row, its preference rows, and the
    resource references the canonical Project scope says are visible from its
    ancestry. Resource references are reported as references — resolution to
    live rows is the projection read's job, exactly as on Home.
    """
    project, _can_write = await authorize_composition(user_id, workspace_id, project_id)
    record = effective(workspace_id, project_id)
    resources: list[dict[str, Any]] = []
    project_store = _project_store()
    if project_store is not None:
        try:
            visible = await project_store.visible_resources(project_id)
        except (KeyError, ValueError):
            visible = []
        for resource in visible:
            resources.append(
                {
                    "resource_id": resource.resource_id,
                    "resource_type": resource.resource_type,
                    "project_id": resource.project_id,
                }
            )
    return CompositionContext(
        workspace_id=workspace_id,
        project_id=project.project_id,
        project_name=project.name,
        parent_project_id=project.parent_project_id,
        is_root=project.is_root,
        modules=[dict(module) for module in PROJECT_MODULES.values()],
        regions=[r.model_dump(mode="json") for r in record.layout.regions],
        revision=record.revision,
        resources=resources,
        preferences=module_preferences(workspace_id, project_id),
    )


def reset_for_tests() -> None:
    """Clear both durable stores between tests."""
    for store in (layout_store, preference_store):
        for key in list(store.keys()):
            store.pop(key, None)
