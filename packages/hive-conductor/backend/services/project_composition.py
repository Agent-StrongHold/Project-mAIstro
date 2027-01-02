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
  shape, the optional `module`/`module_version`/`representation`/`config`
  fields naming which first-party module instance a widget is);
- the same error classes (`LayoutConflictError`, `LayoutPersistenceError`,
  `PinnedRegionWriteError`) and the same writer-settle durability contract
  `services.home_layouts` holds: a write that did not land is not a success;
- the same authority split: `save_layout`/`set_region_pinned` are the *user*
  authority (pin anything, or nothing), `compose_adaptive` is the *Agent*
  authority and can only fill unpinned space.

The durable layout itself is **not** reimplemented here: every function below
is a scope-keyed call into `services.home_layouts` (`CompositionScope(host=
"project", workspace_id=..., project_id=...)`), so Home and Project share one
store, one lock, one revision counter and one read-back contract. That is the
#2551 contract and #2554's "no parallel authoritative store" rule; there is
no `project_layouts` store any more.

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
  module publishes the Project host's first-party modules — a bounded view of
  the one registry (`services.composition_modules`, #2552), *not* a second
  catalog: the ids, kinds, resource types and representations are read from
  the registry, so a row composed through Home, through the granular Project
  controls (#2554) or through the Agent names the same module identity.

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
from datetime import UTC, datetime
from typing import Any, Literal

import stores
from pydantic import BaseModel, ConfigDict, Field

from maistro.projects.scope import Project
from maistro.projects.scope_store import ProjectScopeStore
from services import composition_modules, home_layouts
from services.home_layouts import (
    CompositionScope,
    HomeLayout,
    HomeLayoutRecord,
    HomeRegion,
)
from services.model_store import JsonStore

logger = logging.getLogger("hive.project_composition")

#: Module preferences are a distinct concern ("more/less/dismiss this"), not a
#: second layout authority: the layout rows live in `home_layouts` under the
#: project scope key below. `register_json_store` keeps the deployment's
#: persistence wiring centralized so these rows cannot silently stop
#: surviving a restart.
PREFERENCES_STORE_NAME = "project_module_preferences"

preference_store: JsonStore = stores.register_json_store(JsonStore(PREFERENCES_STORE_NAME))

#: A module preference is one of exactly three directions. Anything else —
#: "always", numeric weights, free text — is a policy engine, not a preference,
#: and is refused rather than stored.
ModulePreference = Literal["dismiss", "more", "less"]
MODULE_PREFERENCES: tuple[str, ...] = ("dismiss", "more", "less")

# ---------------------------------------------------------------------------
# First-party module manifest for the Project host
# ---------------------------------------------------------------------------

#: What a Project widget may be an instance of. Deliberately a *view* of the
#: one registry, not a second catalog: each entry is taken from
#: `services.composition_modules` (ids, kind, representations, resource
#: types), and this module only adds the Project-facing description the
#: Agent sees. Anything not in the registry cannot be composed here either —
#: the layout write path resolves every module against the registry.
_PROJECT_HOSTED_MODULES: tuple[str, ...] = (
    "goal-list",
    "backlog-list",
    "run-list",
    "run-card",
    "design-surface",
    "chat-sessions",
    "attention-inbox",
    "note",
    "github-issues",
    "github-change-inspector",
    "github-checks",
)

_PROJECT_MODULE_DESCRIPTIONS: dict[str, str] = {
    "goal-list": (
        "Miniature projection of the Project's Goals and their run progress, "
        "read from the canonical Goal inspection view."
    ),
    "backlog-list": (
        "Miniature projection of the Workspace backlog the Project's work "
        "items live in, read from the canonical backlog service."
    ),
    "run-list": (
        "Recent canonical Runs in this Project's Workspace, read from the Run "
        "inspection projection."
    ),
    "run-card": (
        "One canonical Run — including a Run paused for human settlement, "
        "answered through the governed HITL door, never a side channel."
    ),
    "design-surface": (
        "Design surfaces the Project's creative work happens on, read from "
        "the canonical design service."
    ),
    "chat-sessions": (
        "The Workspace Agent's durable conversation surface — quick chat and "
        "full conversation are the same session."
    ),
    "attention-inbox": (
        "Attention items the canonical attention service flags for this Workspace."
    ),
    "note": (
        "A text region the user or the Agent wrote. References no canonical "
        "resource, because it has no other owner."
    ),
    "github-issues": (
        "Read-only GitHub issue browser bound to this Project's authorized repository."
    ),
    "github-change-inspector": (
        "Read-only linked PR and change inspector (Files/Diff/Why) separating "
        "explicit links from heuristic mentions."
    ),
    "github-checks": (
        "Head-SHA-pinned GitHub check-run strip that never fabricates passing "
        "status and quarantines stale heads."
    ),
}

PROJECT_MODULES: dict[str, dict[str, Any]] = {
    entry["module_id"]: {
        **entry,
        "description": _PROJECT_MODULE_DESCRIPTIONS[entry["module_id"]],
    }
    for entry in composition_modules.list_modules()
    if entry["module_id"] in _PROJECT_HOSTED_MODULES
}


class ProjectCompositionDenied(PermissionError):
    """The caller is not authorized for this Project's composition.

    Missing Project, foreign-Workspace Project and unauthorized caller are
    deliberately one exception: routes map every denial to the same 404, so
    the boundary is not an existence oracle for other Workspaces' Projects.
    """


class ModulePreferenceError(ValueError):
    """The preference payload names an unknown module or an unknown direction."""


def _key(workspace_id: str, project_id: str) -> str:
    """The durable key for one Project's composition.

    `:` is the namespace separator, so an id carrying one would make
    `(ws, project)` and a mangled id collide; canonical ids never carry one,
    and a payload that does is refused at the same validation door as every
    other malformed id. The value is the `home_layouts` project scope key —
    Home and Project rows live in one store namespace.
    """
    for name, value in (("workspace_id", workspace_id), ("project_id", project_id)):
        if not isinstance(value, str) or not value.strip() or ":" in value:
            raise ValueError(f"{name} must be a non-empty id without ':'")
    return f"project:{workspace_id}:{project_id}"


def _scope(workspace_id: str, project_id: str) -> CompositionScope:
    """The one canonical host scope this Project's composition lives on."""
    _key(workspace_id, project_id)  # validates the ids before any read/write
    return CompositionScope(host="project", workspace_id=workspace_id, project_id=project_id)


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
# Durable layout — delegated to the one Home layout authority
# ---------------------------------------------------------------------------


def load(workspace_id: str, project_id: str) -> HomeLayoutRecord:
    """This Project's stored record, or an empty one if it never saved."""
    return home_layouts.load_scope(_scope(workspace_id, project_id))


def effective(workspace_id: str, project_id: str) -> HomeLayoutRecord:
    """What the Project tab renders: the stored record, else an empty one.

    Unlike Home, a Project tab that was never composed starts *empty*, not
    with a default composition: Home is the Workspace-wide surface whose
    default is product-defined, while a Project's widgets are composed for it
    — by the user or by the Agent — from the one module registry.
    """
    return home_layouts.effective_scope(_scope(workspace_id, project_id))


def default_layout() -> HomeLayout:
    """A Project tab starts with no regions: nothing is presumed for it."""
    return HomeLayout(regions=[])


def save_layout(
    workspace_id: str,
    project_id: str,
    layout: HomeLayout,
    *,
    expected_revision: int | None = None,
) -> HomeLayoutRecord:
    """Store the user's full layout for this Project, or raise.

    The user authority: pin any, all, or no regions; move, add, remove.
    Returns the record as read back from durability — `home_layouts` owns the
    write, the revision counter and the read-back confirmation.
    """
    return home_layouts.save_composition(
        _scope(workspace_id, project_id),
        layout,
        expected_revision=expected_revision,
    )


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
    return home_layouts.set_region_pinned_scope(
        _scope(workspace_id, project_id),
        region_id,
        pinned=pinned,
        expected_revision=expected_revision,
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
    the Agent owns the unpinned composition, including removals. The whole
    boundary lives on `home_layouts.compose_adaptive_scope`; this function is
    the Project-scoped address of that one implementation.
    """
    return home_layouts.compose_adaptive_scope(
        _scope(workspace_id, project_id),
        adaptive_regions,
        expected_revision=expected_revision,
    )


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
        # A widget Focus can suggest (#3098) is one the user can dismiss: the
        # module registry, not the Project host's descriptive manifest, is
        # the identity authority, so any hosted module is dismissible here.
        try:
            composition_modules.resolve(module_id)
        except composition_modules.ModuleUnavailable as exc:
            raise ModulePreferenceError(
                f"module {module_id!r} is not one the Project host offers"
            ) from exc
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
    """Clear this lane's durable rows between tests.

    Layout rows live in the shared `home_layouts` store now, so only the
    `project:` namespace is cleared — a Home row another test is using is not
    this fixture's to drop. Module preferences have their own store.
    """
    store = home_layouts._store()
    for key in list(store.keys()):
        if isinstance(key, str) and key.startswith("project:"):
            store.pop(key, None)
    for key in list(preference_store.keys()):
        preference_store.pop(key, None)
