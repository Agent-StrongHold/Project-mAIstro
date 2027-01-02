"""The Workshop composition contract, run unchanged on every backend (#2861).

Same discipline as ``_invocation_contract.py``/``_approval_contract.py``: one
behavior-level contract, written once against the protocols in
:mod:`maistro.protocols.workshop`, checked through the wiring the host will
use — the composition runtime, the importer and the exporter are real
consumers over the three stores, never mocks.

What the contract encodes (issue #2861 + the composition contract #2554):

- templates are versioned data; versions coexist and "latest" is the highest
  semver; absence is explicit;
- the widget registry answers honestly in every state — available with its
  registration, ``unknown_widget`` or ``host_mismatch`` otherwise — and a
  re-declaration that disagrees with what is registered refuses instead of
  overwriting, while an identical remount is idempotent;
- the layout boundary holds the revision contract (stale saves conflict
  loudly) and the read-back discipline (a write that did not land is not a
  success); scopes are isolated, not shared buckets;
- the runtime validates every instance against the registry before storing —
  an ungoverned widget is a refusal, not a silent render — and the Agent's
  adaptive compose never touches pinned space: not to drop, add, or rewrite;
- an import that names widget ids the registry does not govern is refused
  naming them; an import whose ``required_packages`` the trusted installed
  view cannot meet — uninstalled, out of range, or an ungenuine range —
  refuses before any mutation and never installs or runs package code; a
  met requirement imports; a clean import materializes its default
  composition and an export of it round-trips byte-stable;
- a registration carries the package identity its manifest snapshot attests
  — publisher, permissions, version, digest — and a resolution rides it;
- what was written survives a restart on the durable legs.
"""

from __future__ import annotations

import uuid
from typing import Any

from maistro.workshop.model import (
    CompositionLayout,
    CompositionScope,
    ImportResult,
    LayoutConflictError,
    PackageRequirement,
    PinnedRegionWriteError,
    TemplateRejected,
    UnknownTemplate,
    WidgetInstance,
    WidgetNotAvailable,
    WidgetRegistration,
    WidgetResolution,
    WorkshopError,
    WorkspaceTemplate,
    Worksurface,
)

from ._invocation_contract import ConformanceViolation


def _fail(text: str) -> ConformanceViolation:
    return ConformanceViolation(text)


def _ns() -> str:
    return uuid.uuid4().hex[:8]


def _registration(widget_id: str = "goal_widget", host: str = "home") -> WidgetRegistration:
    return WidgetRegistration(
        widget_id=widget_id,
        host=host,  # type: ignore[arg-type]
        title="Goal widget",
        extension_id=f"acme.{_ns().lower()}",
        version="1.2.3",
        source_sha256="a" * 64,
        publisher="acme",
        permissions=("ui.render",),
    )


def _instance(
    id: str = "wi-1",
    widget_id: str = "goal_widget",
    pinned: bool = False,
    position: int = 0,
    reason: str | None = None,
) -> WidgetInstance:
    return WidgetInstance(
        id=id, widget_id=widget_id, pinned=pinned, position=position, reason=reason
    )


def _layout(*instances: WidgetInstance) -> CompositionLayout:
    return CompositionLayout(regions=list(instances))


def _template(
    template_id: str = "bookmaker",
    version: str = "1.0.0",
    *,
    widget_id: str = "goal_widget",
    **kw: Any,
) -> WorkspaceTemplate:
    kw.setdefault("name", "BookMaker")
    kw.setdefault(
        "required_packages", [PackageRequirement(package_id="acme.canvas", range_spec="^1.0.0")]
    )
    kw.setdefault(
        "worksurfaces",
        [
            Worksurface(id="story", title="Story", widgets=[widget_id], adaptive_slots=2),
        ],
    )
    return WorkspaceTemplate(template_id=template_id, version=version, **kw)


def _home(workspace: str) -> CompositionScope:
    return CompositionScope(host="home", workspace_id=workspace)


def _project(workspace: str, project_id: str) -> CompositionScope:
    return CompositionScope(host="project", workspace_id=workspace, project_id=project_id)


# ---------------------------------------------------------------------------
# WorkspaceTemplateStore
# ---------------------------------------------------------------------------


async def template_round_trip_by_id_and_version(bundle: Any, leg: Any) -> None:
    ns = _ns()
    template = _template(f"tpl-{ns}", "2.3.4")
    await bundle.templates.save_template(template)
    got = await bundle.templates.get_template(f"tpl-{ns}")
    if got != template:
        raise _fail("get_template without a version did not return the saved template")
    got = await bundle.templates.get_template(f"tpl-{ns}", version="2.3.4")
    if got != template:
        raise _fail("get_template with the exact version did not return the saved template")


async def template_absence_is_explicit(bundle: Any, leg: Any) -> None:
    ns = _ns()
    if await bundle.templates.get_template(f"absent-{ns}") is not None:
        raise _fail("an unknown template id must read back None, not a plausible template")
    await bundle.templates.save_template(_template(f"del-{ns}"))
    await bundle.templates.delete_template(f"del-{ns}")
    if await bundle.templates.get_template(f"del-{ns}") is not None:
        raise _fail("a deleted template must read back None")


async def template_versions_coexist_and_latest_wins(bundle: Any, leg: Any) -> None:
    ns = _ns()
    old = _template(f"ver-{ns}", "1.0.0", name="Old")
    new = _template(f"ver-{ns}", "10.0.0", name="New")
    await bundle.templates.save_template(old)
    await bundle.templates.save_template(new)
    latest = await bundle.templates.get_template(f"ver-{ns}")
    if latest is None or latest.name != "New":
        raise _fail("the unversioned read must return the highest semver, not insertion order")
    pinned = await bundle.templates.get_template(f"ver-{ns}", version="1.0.0")
    if pinned is None or pinned.name != "Old":
        raise _fail("the exact-version read must return that version, not the latest")


async def template_list_is_ordered(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.templates.save_template(_template(f"list-{ns}-b", "1.0.0"))
    await bundle.templates.save_template(_template(f"list-{ns}-a", "2.0.0"))
    await bundle.templates.save_template(_template(f"list-{ns}-a", "1.5.0"))
    listed = [t.template_id + "@" + t.version for t in await bundle.templates.list_templates()]
    mine = [entry for entry in listed if entry.startswith(f"list-{ns}")]
    if mine != [f"list-{ns}-a@1.5.0", f"list-{ns}-a@2.0.0", f"list-{ns}-b@1.0.0"]:
        raise _fail(f"list_templates must order by (id, numeric semver), got {mine}")


async def template_survives_restart(bundle: Any, leg: Any) -> None:
    ns = _ns()
    template = _template(f"dur-{ns}", "1.0.0")
    await bundle.templates.save_template(template)
    restarted = await leg.restart()
    got = await restarted.templates.get_template(f"dur-{ns}")
    if got != template:
        raise _fail("a stored template did not survive a restart over the same durable state")


# ---------------------------------------------------------------------------
# WidgetRegistry
# ---------------------------------------------------------------------------


async def widget_registration_round_trip(bundle: Any, leg: Any) -> None:
    ns = _ns()
    registration = _registration(f"widget-{ns}", "home")
    await bundle.registry.register(registration)
    resolution = await bundle.registry.resolve(f"widget-{ns}", host="home")
    if not resolution.available:
        raise _fail(f"a registered widget must resolve available, got {resolution.reason!r}")
    if resolution.registration != registration:
        raise _fail("the resolution must carry the registration that admitted it")


async def widget_version_pin_is_exact(bundle: Any, leg: Any) -> None:
    widget_id = f"pinned-{_ns()}"
    registration = _registration(widget_id).model_copy(update={"version": "1.0.0"})
    await bundle.registry.register(registration)
    for host in (None, "home"):
        exact = await bundle.registry.resolve(widget_id, host=host, version="1.0.0")
        if not exact.available or exact.registration != registration:
            raise _fail("an exact pin must carry its installed manifest registration")
        missing = await bundle.registry.resolve(widget_id, host=host, version="9.9.9")
        if missing.available or missing.reason != "version_mismatch":
            raise _fail("membership must not satisfy a different version pin")
        if missing.registration is not None:
            raise _fail("an unavailable pin must not expose a substitute registration")
    wrong_host = await bundle.registry.resolve(widget_id, host="project", version="1.0.0")
    if wrong_host.available or wrong_host.reason != "host_mismatch":
        raise _fail("an exact version must not bypass the required host")
    unknown = await bundle.registry.resolve(f"absent-{_ns()}", version="1.2.3")
    if unknown.available or unknown.reason != "unknown_widget":
        raise _fail("an absent pinned widget must remain unknown")


def _manifest_bytes(extension_id: str, widget_id: str, host: str) -> bytes:
    """One inspected-manifest shape, identical to the production parser's input."""
    import hashlib
    import json

    document = {
        "manifest_version": 1,
        "id": extension_id,
        "name": extension_id.replace(".", " ").title(),
        "version": "1.4.2",
        "publisher": "acme",
        "api_version": "1.0.0",
        "permissions": ["ui.render", "data.read"],
        "entry_points": [{"name": "plugin", "module": "acme_plugin.main", "attribute": "PLUGIN"}],
        "artifact": {"sha256": hashlib.sha256(b"payload").hexdigest(), "size": 7},
        "ui": {"widgets": [{"id": widget_id, "host": host, "title": "Identity widget"}]},
    }
    return json.dumps(document).encode("utf-8")


async def registration_identity_rides_the_resolution(bundle: Any, leg: Any) -> None:
    """The resolution carries the package identity the operator was shown (#3153).

    Population goes through the production door — ``populate_widget_registry``
    over an inspected manifest snapshot — so the identity on the resolution is
    exactly what inspection admitted, never re-derived.
    """
    from maistro.extensions.manifest import inspect_manifest
    from maistro.workshop.registry import populate_widget_registry

    ns = _ns()
    extension_id = f"acme.ident.x{ns}"
    widget_id = f"ident_x{ns}"
    mounted = inspect_manifest(_manifest_bytes(extension_id, widget_id, "home"))
    admitted = await populate_widget_registry(bundle.registry, [mounted])
    if admitted != 1:
        raise _fail("a mounted ui manifest must contribute its one widget")
    resolution = await bundle.registry.resolve(widget_id, host="home")
    if not resolution.available or resolution.registration is None:
        raise _fail("a populated widget must resolve available with its registration")
    expected = WidgetRegistration(
        widget_id=widget_id,
        host="home",
        title="Identity widget",
        extension_id=extension_id,
        version="1.4.2",
        source_sha256=mounted.source_sha256,
        publisher="acme",
        permissions=("ui.render", "data.read"),
    )
    if resolution.registration != expected:
        raise _fail("publisher and permissions must ride the registration, not a re-derivation")
    restarted = await leg.restart()
    after = await restarted.registry.resolve(widget_id, host="home")
    if not after.available or after.registration != expected:
        raise _fail("package identity must survive a restart on the durable leg")


async def widget_unknown_id_is_honest(bundle: Any, leg: Any) -> None:
    ns = _ns()
    resolution = await bundle.registry.resolve(f"never-{ns}")
    if resolution.available or resolution.reason != "unknown_widget":
        raise _fail(
            f"an unknown widget id must resolve unavailable/unknown_widget, got {resolution}"
        )
    if resolution.registration is not None:
        raise _fail("an unavailable resolution must not carry a registration")


async def widget_host_mismatch_is_honest(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"hosted-{ns}", "home"))
    resolution = await bundle.registry.resolve(f"hosted-{ns}", host="project")
    if resolution.available or resolution.reason != "host_mismatch":
        raise _fail(
            f"a widget registered on home but asked on project must be host_mismatch, got {resolution}"
        )
    unfiltered = await bundle.registry.resolve(f"hosted-{ns}")
    if not unfiltered.available:
        raise _fail("a host-less resolve must find the widget on any surface")


async def widget_duplicate_declaration_refused_and_remount_idempotent(
    bundle: Any, leg: Any
) -> None:
    ns = _ns()
    registration = _registration(f"dup-{ns}", "home")
    await bundle.registry.register(registration)
    await bundle.registry.register(registration)  # identical remount: idempotent
    changed = registration.model_copy(update={"title": "Different", "source_sha256": "b" * 64})
    try:
        await bundle.registry.register(changed)
    except WorkshopError:
        return
    raise _fail("a re-declaration that disagrees with the registered one must refuse")


async def widget_registered_ids_filter_by_host(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"ids-{ns}-home", "home"))
    await bundle.registry.register(_registration(f"ids-{ns}-project", "project"))
    everything = await bundle.registry.registered_ids()
    if f"ids-{ns}-home" not in everything or f"ids-{ns}-project" not in everything:
        raise _fail("registered_ids must list every governed widget id")
    homes = await bundle.registry.registered_ids(host="home")
    if f"ids-{ns}-home" not in homes or f"ids-{ns}-project" in homes:
        raise _fail("registered_ids(host=...) must filter to the asked surface")


async def widget_registrations_survive_restart(bundle: Any, leg: Any) -> None:
    ns = _ns()
    registration = _registration(f"durable-{ns}", "home")
    await bundle.registry.register(registration)
    restarted = await leg.restart()
    resolution = await restarted.registry.resolve(f"durable-{ns}", host="home")
    if not resolution.available:
        raise _fail("a widget registration did not survive a restart over the same durable state")


# ---------------------------------------------------------------------------
# WorkspaceLayoutStore
# ---------------------------------------------------------------------------


async def layout_first_save_is_revision_one_and_read_back(bundle: Any, leg: Any) -> None:
    ns = _ns()
    scope = _home(f"ws-{ns}")
    layout = _layout(_instance(f"wi-{ns}"))
    record = await bundle.layouts.save_layout(scope, layout)
    if record.revision != 1:
        raise _fail(f"the first save must land at revision 1, got {record.revision}")
    loaded = await bundle.layouts.load_layout(scope)
    if loaded is None or loaded.layout.model_dump() != layout.model_dump():
        raise _fail("the saved layout must read back exactly as written")


async def layout_stale_revision_is_a_loud_conflict(bundle: Any, leg: Any) -> None:
    ns = _ns()
    scope = _home(f"ws-{ns}")
    await bundle.layouts.save_layout(scope, _layout(_instance(f"wi-a-{ns}")))
    try:
        await bundle.layouts.save_layout(
            scope, _layout(_instance(f"wi-b-{ns}")), expected_revision=42
        )
    except LayoutConflictError:
        return
    raise _fail("a save against a stale revision must conflict loudly")


async def layout_scopes_are_isolated(bundle: Any, leg: Any) -> None:
    ns = _ns()
    workspace = f"ws-{ns}"
    home = _home(workspace)
    project_a = _project(workspace, f"proj-a-{ns}")
    project_b = _project(workspace, f"proj-b-{ns}")
    await bundle.layouts.save_layout(
        home, _layout(_instance(f"wi-home-{ns}", widget_id="goal_widget"))
    )
    await bundle.layouts.save_layout(
        project_a, _layout(_instance(f"wi-a-{ns}", widget_id="goal_widget", position=1))
    )
    await bundle.layouts.save_layout(
        project_b, _layout(_instance(f"wi-b-{ns}", widget_id="goal_widget", position=2))
    )
    home_layout = await bundle.layouts.load_layout(home)
    a_layout = await bundle.layouts.load_layout(project_a)
    b_layout = await bundle.layouts.load_layout(project_b)
    if home_layout is None or a_layout is None or b_layout is None:
        raise _fail("each scope's composition must be stored under its own key")
    ids = {
        home_layout.layout.regions[0].id,
        a_layout.layout.regions[0].id,
        b_layout.layout.regions[0].id,
    }
    if len(ids) != 3:
        raise _fail(f"three scopes must hold three distinct compositions, got {ids}")


async def layout_absence_is_explicit(bundle: Any, leg: Any) -> None:
    ns = _ns()
    if await bundle.layouts.load_layout(_home(f"fresh-{ns}")) is not None:
        raise _fail("a scope with no composition must read back None, not an empty record")


async def layout_survives_restart(bundle: Any, leg: Any) -> None:
    ns = _ns()
    scope = _home(f"ws-{ns}")
    layout = _layout(_instance(f"wi-{ns}"))
    saved = await bundle.layouts.save_layout(scope, layout)
    restarted = await leg.restart()
    loaded = await restarted.layouts.load_layout(scope)
    if loaded is None or loaded.revision != saved.revision:
        raise _fail("the composition record did not survive a restart over the same durable state")
    if loaded.layout.model_dump() != layout.model_dump():
        raise _fail("the composition layout drifted across a restart")


# ---------------------------------------------------------------------------
# CompositionRuntime (the consumer)
# ---------------------------------------------------------------------------


async def runtime_empty_composition_is_honest(bundle: Any, leg: Any) -> None:
    ns = _ns()
    record = await bundle.runtime.load_composition(_home(f"ws-{ns}"))
    if record.revision != 0 or record.layout.regions:
        raise _fail("a host with no composition must read back an empty revision-0 record")


async def runtime_save_refuses_ungoverned_widgets(bundle: Any, leg: Any) -> None:
    ns = _ns()
    scope = _home(f"ws-{ns}")
    layout = _layout(_instance(f"wi-{ns}", widget_id=f"unmounted-{ns}"))
    try:
        await bundle.runtime.save_composition(scope, layout)
    except WidgetNotAvailable:
        return
    raise _fail(
        "a layout naming an ungoverned widget must be refused, not stored as if it rendered"
    )


async def runtime_save_renders_governed_widgets(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"ok-{ns}", "home"))
    scope = _home(f"ws-{ns}")
    layout = _layout(_instance(f"wi-{ns}", widget_id=f"ok-{ns}"))
    record = await bundle.runtime.save_composition(scope, layout)
    loaded = await bundle.runtime.load_composition(scope)
    if loaded.revision != record.revision or loaded.layout.regions[0].widget_id != f"ok-{ns}":
        raise _fail(
            "a governed layout must persist through the layout store's own revision contract"
        )


async def runtime_adaptive_compose_never_touches_pinned_space(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"pin-{ns}", "home"))
    scope = _home(f"ws-{ns}")
    pinned = _instance(f"wi-pin-{ns}", widget_id=f"pin-{ns}", pinned=True, position=0)
    await bundle.runtime.save_composition(scope, _layout(pinned))

    async def _refused(regions: list[WidgetInstance], what: str) -> None:
        try:
            await bundle.runtime.compose_adaptive(scope, regions)
        except PinnedRegionWriteError:
            return
        raise _fail(f"the Agent's compose must refuse to {what}")

    # Adds a new pinned instance.
    await _refused(
        [_instance(f"wi-add-{ns}", widget_id=f"pin-{ns}", pinned=True, position=1)],
        "add a pinned instance",
    )
    # Rewrites the pinned instance by reusing its id (the pinned set is the
    # user's; the Agent cannot move, resize, reconfigure or replace it).
    await _refused(
        [
            _instance(f"wi-pin-{ns}", widget_id=f"pin-{ns}", position=1),
            _instance(f"wi-new-{ns}", widget_id=f"pin-{ns}", position=2),
        ],
        "rewrite a pinned instance by reusing its id",
    )
    # A compose that names only unpinned space leaves the pinned instance
    # exactly as the user left it — and the user may pin everything, which
    # is the Agent composing nothing.
    empty = await bundle.runtime.compose_adaptive(scope, [])
    if [r.id for r in empty.layout.regions] != [f"wi-pin-{ns}"]:
        raise _fail("an empty compose must preserve the pinned instance untouched")
    if empty.layout.regions[0].position != 0:
        raise _fail("the pinned instance's position must survive an empty compose")


async def runtime_adaptive_compose_fills_unpinned_space(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"fill-{ns}", "home"))
    scope = _home(f"ws-{ns}")
    pinned = _instance(f"wi-pin-{ns}", widget_id=f"fill-{ns}", pinned=True, position=0)
    await bundle.runtime.save_composition(scope, _layout(pinned))
    filler = _instance(f"wi-fill-{ns}", widget_id=f"fill-{ns}", position=1, reason="fills the gap")
    record = await bundle.runtime.compose_adaptive(scope, [filler])
    ids = [r.id for r in record.layout.regions]
    if ids != [f"wi-pin-{ns}", f"wi-fill-{ns}"]:
        raise _fail(f"adaptive compose must keep pinned space and add unpinned, got {ids}")
    if record.layout.regions[0].position != 0 or record.layout.regions[0].reason is not None:
        raise _fail("the pinned instance must survive the compose exactly as the user left it")


async def runtime_revision_conflict_surfaces_through_save(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"rev-{ns}", "home"))
    scope = _home(f"ws-{ns}")
    await bundle.runtime.save_composition(
        scope, _layout(_instance(f"wi-a-{ns}", widget_id=f"rev-{ns}"))
    )
    try:
        await bundle.runtime.save_composition(
            scope,
            _layout(_instance(f"wi-b-{ns}", widget_id=f"rev-{ns}")),
            expected_revision=99,
        )
    except LayoutConflictError:
        return
    raise _fail("a stale revision through the runtime must conflict loudly")


async def runtime_rejects_wrong_version_before_user_or_agent_write(bundle: Any, leg: Any) -> None:
    ns = _ns()
    widget_id = f"pin-{ns}"
    await bundle.registry.register(_registration(widget_id))
    scope = _home(f"ws-{ns}")
    good = WidgetInstance(id="wi-good", widget_id=widget_id, version="1.2.3")
    initial = await bundle.runtime.save_composition(scope, _layout(good))
    resolution = await bundle.runtime.resolve_widget(widget_id, host="home", version="9.9.9")
    if resolution.available or resolution.reason != "version_mismatch":
        raise _fail("renderer resolution must honor the same pin as writes")
    bad = WidgetInstance(id="wi-bad", widget_id=widget_id, version="9.9.9")
    for agent in (False, True):
        try:
            if agent:
                await bundle.runtime.compose_adaptive(scope, [bad])
            else:
                await bundle.runtime.save_composition(scope, _layout(bad))
        except WidgetNotAvailable as exc:
            if "version_mismatch" not in str(exc):
                raise _fail("pin refusal must identify the incompatibility") from exc
        else:
            raise _fail("user and agent writes must refuse the wrong installed version")
        if await bundle.runtime.load_composition(scope) != initial:
            raise _fail("a rejected pin must preserve the previous composition and revision")


async def runtime_widget_resolution_is_honest(bundle: Any, leg: Any) -> None:
    ns = _ns()
    resolution = await bundle.runtime.resolve_widget(f"nothing-{ns}", host="home")
    if not isinstance(resolution, WidgetResolution) or resolution.available:
        raise _fail("the runtime's resolve must answer with the registry's honest state")


# ---------------------------------------------------------------------------
# WorkspaceImporter / WorkspaceExporter (the consumers)
# ---------------------------------------------------------------------------


def _canonical_document(template: WorkspaceTemplate) -> bytes:
    from maistro.workshop.importer import canonical_document_bytes

    return canonical_document_bytes(template)


def _installed(**packages: str) -> dict[str, str]:
    """A trusted installed-package view; the default satisfies ``_template``'s
    built-in ``acme.canvas ^1.0.0`` requirement."""
    view = {"acme.canvas": "1.2.3"}
    view.update(packages)
    return view


async def _import(bundle: Any, document: bytes, workspace_id: str, **packages: str) -> Any:
    """Import through the wired importer with the trusted installed view."""
    return await bundle.importer.import_workspace(
        document, workspace_id=workspace_id, installed_packages=_installed(**packages)
    )


async def import_round_trip_is_byte_stable(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"rt-{ns}", "home"))
    template = _template(
        f"rt-{ns}",
        "1.0.0",
        widget_id=f"rt-{ns}",
        layout_defaults=_layout(_instance(f"wi-{ns}", widget_id=f"rt-{ns}")),
    )
    document = _canonical_document(template)
    await _import(bundle, document, f"ws-{ns}")
    exported = await bundle.exporter.export_workspace(f"rt-{ns}", workspace_id=f"ws-{ns}")
    if exported != document:
        raise _fail("export(import(document)) must round-trip byte-stable")
    await _import(bundle, exported, f"ws-2-{ns}")
    exported_again = await bundle.exporter.export_workspace(f"rt-{ns}", workspace_id=f"ws-2-{ns}")
    if exported_again != exported:
        raise _fail("a second import/export cycle must be byte-stable too")


async def import_refuses_unknown_widget_ids(bundle: Any, leg: Any) -> None:
    ns = _ns()
    template = _template(
        f"ghost-{ns}",
        "1.0.0",
        worksurfaces=[Worksurface(id="s", title="S", widgets=[f"unmounted-{ns}"])],
        layout_defaults=_layout(_instance(f"wi-{ns}", widget_id=f"unmounted-{ns}")),
    )
    document = _canonical_document(template)
    try:
        await _import(bundle, document, f"ws-{ns}")
    except TemplateRejected as exc:
        if f"unmounted-{ns}" not in str(exc):
            raise _fail(
                "the refusal must name the widget ids the registry does not govern"
            ) from exc
        return
    raise _fail("a pattern naming ungoverned widget ids must be refused")


async def import_refuses_an_uninstalled_required_package_before_mutation(
    bundle: Any, leg: Any
) -> None:
    """A package the trusted view does not govern refuses before any mutation (#3153)."""
    ns = _ns()
    widget_id = f"pkg-{ns}"
    await bundle.registry.register(_registration(widget_id))
    template = _template(f"req-{ns}", widget_id=widget_id)
    scope = _home(f"ws-{ns}")
    initial = await bundle.runtime.save_composition(scope, _layout(_instance(widget_id=widget_id)))
    document = _canonical_document(template)
    try:
        await bundle.importer.import_workspace(
            document, workspace_id=scope.workspace_id, installed_packages={}
        )
    except TemplateRejected as exc:
        if "acme.canvas" not in str(exc) or "not installed" not in str(exc):
            raise _fail(
                "the refusal must name the uninstalled package and the explicit path"
            ) from exc
    else:
        raise _fail("an uninstalled required package must refuse the import")
    if await bundle.templates.get_template(template.template_id) is not None:
        raise _fail("an unmet package must be rejected before storing the template")
    if await bundle.runtime.load_composition(scope) != initial:
        raise _fail("an unmet package must preserve the previous layout and revision")


async def import_refuses_an_incompatible_required_package_before_mutation(
    bundle: Any, leg: Any
) -> None:
    """An installed version outside the declared range refuses, both named (#3153)."""
    ns = _ns()
    widget_id = f"pkgv-{ns}"
    await bundle.registry.register(_registration(widget_id))
    template = _template(f"reqv-{ns}", widget_id=widget_id)
    scope = _home(f"ws-{ns}")
    initial = await bundle.runtime.save_composition(scope, _layout(_instance(widget_id=widget_id)))
    document = _canonical_document(template)
    for installed_version in ("0.9.0", "2.0.0"):
        try:
            await bundle.importer.import_workspace(
                document,
                workspace_id=scope.workspace_id,
                installed_packages={"acme.canvas": installed_version},
            )
        except TemplateRejected as exc:
            if installed_version not in str(exc) or "^1.0.0" not in str(exc):
                raise _fail(
                    "the refusal must name the installed version and the required range"
                ) from exc
        else:
            raise _fail(f"installed {installed_version} must not satisfy ^1.0.0")
    if await bundle.templates.get_template(template.template_id) is not None:
        raise _fail("an incompatible package must be rejected before storing the template")
    if await bundle.runtime.load_composition(scope) != initial:
        raise _fail("an incompatible package must preserve the previous layout and revision")


async def import_accepts_satisfied_required_packages(bundle: Any, leg: Any) -> None:
    """A met requirement imports; the honest "compatible" answer is yes (#3153)."""
    ns = _ns()
    widget_id = f"pkgok-{ns}"
    await bundle.registry.register(_registration(widget_id))
    template = _template(
        f"reqok-{ns}",
        widget_id=widget_id,
        required_packages=[
            PackageRequirement(package_id="acme.canvas", range_spec="^1.0.0"),
            PackageRequirement(package_id="acme.extra", range_spec="*"),
        ],
    )
    result = await _import(
        bundle, _canonical_document(template), f"ws-{ns}", **{"acme.extra": "0.0.1"}
    )
    if result.template_id != f"reqok-{ns}":
        raise _fail("a met required-package set must import")
    if await bundle.templates.get_template(template.template_id) != template:
        raise _fail("the met requirement must store the template")


async def import_refuses_an_ungenuine_required_package_range(bundle: Any, leg: Any) -> None:
    """A range the contract does not define is ungenuine, never lenient (#3153)."""
    ns = _ns()
    template = _template(
        f"reqbad-{ns}",
        required_packages=[PackageRequirement(package_id="acme.canvas", range_spec="~1.0.0")],
    )
    try:
        await bundle.importer.import_workspace(
            _canonical_document(template),
            workspace_id=f"ws-{ns}",
            installed_packages={"acme.canvas": "1.0.5"},
        )
    except TemplateRejected as exc:
        if "~1.0.0" not in str(exc):
            raise _fail("the refusal must name the ungenuine range") from exc
        return
    raise _fail("an ungenuine range must refuse the import")


async def import_rejects_wrong_pin_before_any_mutation(bundle: Any, leg: Any) -> None:
    ns = _ns()
    widget_id = f"import-pin-{ns}"
    await bundle.registry.register(_registration(widget_id))
    scope = _home(f"ws-{ns}")
    initial = await bundle.runtime.save_composition(scope, _layout(_instance(widget_id=widget_id)))
    template = _template(
        f"pin-{ns}",
        widget_id=widget_id,
        layout_defaults=_layout(WidgetInstance(id="wi-bad", widget_id=widget_id, version="9.9.9")),
    )
    try:
        await _import(bundle, _canonical_document(template), scope.workspace_id)
    except TemplateRejected as exc:
        if widget_id not in str(exc):
            raise _fail("import refusal must name the incompatible widget") from exc
    else:
        raise _fail("import must refuse a pin absent from the mounted registration")
    if await bundle.templates.get_template(template.template_id) is not None:
        raise _fail("invalid pin must be rejected before storing the template")
    if await bundle.runtime.load_composition(scope) != initial:
        raise _fail("invalid pin must preserve the previous layout and revision")


async def import_validates_each_worksurface_host(bundle: Any, leg: Any) -> None:
    ns = _ns()
    widget_id = f"home-only-{ns}"
    await bundle.registry.register(_registration(widget_id, "home"))
    template = _template(
        f"host-{ns}",
        worksurfaces=[
            Worksurface(id="project", title="Project", host="project", widgets=[widget_id])
        ],
    )
    scope = _home(f"ws-{ns}")
    try:
        await _import(bundle, _canonical_document(template), scope.workspace_id)
    except TemplateRejected:
        pass
    else:
        raise _fail("a Home-only widget must not enter a Project worksurface")
    if await bundle.templates.get_template(template.template_id) is not None:
        raise _fail("host incompatibility must be rejected before storing the template")
    if (await bundle.runtime.load_composition(scope)).revision != 0:
        raise _fail("host incompatibility must not materialize a layout")
    template.worksurfaces[0].host = "home"
    await _import(bundle, _canonical_document(template), scope.workspace_id)
    if await bundle.templates.get_template(template.template_id) != template:
        raise _fail("the same widget must import on its declared host")


async def import_refuses_malformed_documents(bundle: Any, leg: Any) -> None:
    bad_documents = [
        b"not json",
        b"[]",
        b'{"schema_version": 1}',
        b'{"schema_version": 99, "template": {}}',
        b'{"schema_version": 1, "template": {}, "extra": true}',
        b'{"schema_version": 1, "template": {"template_id": "t", "name": "T", "version": "not-semver"}}',
    ]
    for document in bad_documents:
        try:
            await _import(bundle, document, "ws-any")
        except TemplateRejected:
            continue
        raise _fail(f"a malformed template document must be refused: {document[:40]!r}")


async def import_materializes_default_composition_and_stores_template(
    bundle: Any, leg: Any
) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"mat-{ns}", "home"))
    template = _template(
        f"mat-{ns}",
        "1.0.0",
        widget_id=f"mat-{ns}",
        layout_defaults=_layout(_instance(f"wi-{ns}", widget_id=f"mat-{ns}", position=3)),
    )
    result: ImportResult = await _import(bundle, _canonical_document(template), f"ws-{ns}")
    if result.template_id != f"mat-{ns}" or result.revision < 1:
        raise _fail("the import result must name the template and the materialized revision")
    scope = CompositionScope(host="home", workspace_id=f"ws-{ns}")
    record = await bundle.runtime.load_composition(scope)
    if not record.layout.regions or record.layout.regions[0].widget_id != f"mat-{ns}":
        raise _fail("the import must materialize the template's default composition")
    stored = await bundle.templates.get_template(f"mat-{ns}")
    if stored != template:
        raise _fail("the import must store the template for later export")


async def export_refuses_absent_templates(bundle: Any, leg: Any) -> None:
    ns = _ns()
    try:
        await bundle.exporter.export_workspace(f"absent-{ns}", workspace_id="ws-any")
    except UnknownTemplate:
        return
    raise _fail("exporting a template nobody stored must refuse with the typed error")


async def imported_pattern_survives_restart(bundle: Any, leg: Any) -> None:
    ns = _ns()
    await bundle.registry.register(_registration(f"restart-{ns}", "home"))
    template = _template(
        f"restart-{ns}",
        "1.0.0",
        widget_id=f"restart-{ns}",
        layout_defaults=_layout(_instance(f"wi-{ns}", widget_id=f"restart-{ns}")),
    )
    document = _canonical_document(template)
    result = await _import(bundle, document, f"ws-{ns}")
    restarted = await leg.restart()
    stored = await restarted.templates.get_template(f"restart-{ns}")
    if stored != template:
        raise _fail("the imported template did not survive a restart")
    record = await restarted.runtime.load_composition(
        CompositionScope(host="home", workspace_id=f"ws-{ns}")
    )
    if record.revision != result.revision:
        raise _fail("the materialized composition did not survive a restart")


WORKSHOP_CHECKS = {
    widget_version_pin_is_exact.__name__: widget_version_pin_is_exact,
    registration_identity_rides_the_resolution.__name__: registration_identity_rides_the_resolution,
    import_refuses_an_uninstalled_required_package_before_mutation.__name__: (
        import_refuses_an_uninstalled_required_package_before_mutation
    ),
    import_refuses_an_incompatible_required_package_before_mutation.__name__: (
        import_refuses_an_incompatible_required_package_before_mutation
    ),
    import_accepts_satisfied_required_packages.__name__: import_accepts_satisfied_required_packages,
    import_refuses_an_ungenuine_required_package_range.__name__: (
        import_refuses_an_ungenuine_required_package_range
    ),
    runtime_rejects_wrong_version_before_user_or_agent_write.__name__: (
        runtime_rejects_wrong_version_before_user_or_agent_write
    ),
    import_rejects_wrong_pin_before_any_mutation.__name__: import_rejects_wrong_pin_before_any_mutation,
    import_validates_each_worksurface_host.__name__: import_validates_each_worksurface_host,
    template_round_trip_by_id_and_version.__name__: template_round_trip_by_id_and_version,
    template_absence_is_explicit.__name__: template_absence_is_explicit,
    template_versions_coexist_and_latest_wins.__name__: template_versions_coexist_and_latest_wins,
    template_list_is_ordered.__name__: template_list_is_ordered,
    template_survives_restart.__name__: template_survives_restart,
    widget_registration_round_trip.__name__: widget_registration_round_trip,
    widget_unknown_id_is_honest.__name__: widget_unknown_id_is_honest,
    widget_host_mismatch_is_honest.__name__: widget_host_mismatch_is_honest,
    widget_duplicate_declaration_refused_and_remount_idempotent.__name__: (
        widget_duplicate_declaration_refused_and_remount_idempotent
    ),
    widget_registered_ids_filter_by_host.__name__: widget_registered_ids_filter_by_host,
    widget_registrations_survive_restart.__name__: widget_registrations_survive_restart,
    layout_first_save_is_revision_one_and_read_back.__name__: (
        layout_first_save_is_revision_one_and_read_back
    ),
    layout_stale_revision_is_a_loud_conflict.__name__: layout_stale_revision_is_a_loud_conflict,
    layout_scopes_are_isolated.__name__: layout_scopes_are_isolated,
    layout_absence_is_explicit.__name__: layout_absence_is_explicit,
    layout_survives_restart.__name__: layout_survives_restart,
    runtime_empty_composition_is_honest.__name__: runtime_empty_composition_is_honest,
    runtime_save_refuses_ungoverned_widgets.__name__: runtime_save_refuses_ungoverned_widgets,
    runtime_save_renders_governed_widgets.__name__: runtime_save_renders_governed_widgets,
    runtime_adaptive_compose_never_touches_pinned_space.__name__: (
        runtime_adaptive_compose_never_touches_pinned_space
    ),
    runtime_adaptive_compose_fills_unpinned_space.__name__: (
        runtime_adaptive_compose_fills_unpinned_space
    ),
    runtime_revision_conflict_surfaces_through_save.__name__: (
        runtime_revision_conflict_surfaces_through_save
    ),
    runtime_widget_resolution_is_honest.__name__: runtime_widget_resolution_is_honest,
    import_round_trip_is_byte_stable.__name__: import_round_trip_is_byte_stable,
    import_refuses_unknown_widget_ids.__name__: import_refuses_unknown_widget_ids,
    import_refuses_malformed_documents.__name__: import_refuses_malformed_documents,
    import_materializes_default_composition_and_stores_template.__name__: (
        import_materializes_default_composition_and_stores_template
    ),
    export_refuses_absent_templates.__name__: export_refuses_absent_templates,
    imported_pattern_survives_restart.__name__: imported_pattern_survives_restart,
}
