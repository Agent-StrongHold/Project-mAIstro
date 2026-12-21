"""The Workshop consumer flow, end to end over real stores (#2861).

This is the flow the host runs, in the order the host runs it:

1. inspect package manifests **from bytes** — the ``ui`` contribution is data
   the operator was shown, anchored by the snapshot digest;
2. populate the widget registry from exactly the manifests that mounted —
   a router that failed to mount contributes nothing;
3. only then render/save compositions: an unknown widget id resolves to the
   honest unavailable state, and a layout naming one is refused;
4. import a template ("pattern") as validated data, export it byte-stable.

Nothing here is a mock: the stores are the production in-memory references,
the manifest pipeline is the production parser, and the durable path is
proven separately by the conformance suite over SQLite/PostgreSQL.
"""

from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from maistro.extensions.manifest import inspect_manifest
from maistro.workshop.exporter import WorkspaceTemplateExporter
from maistro.workshop.importer import WorkspaceTemplateImporter, canonical_document_bytes
from maistro.workshop.model import (
    CompositionLayout,
    CompositionScope,
    PackageRequirement,
    PinnedRegionWriteError,
    RequiredPackageUnmet,
    TemplateRejected,
    WidgetInstance,
    WidgetNotAvailable,
    WidgetResolution,
    WorkspaceTemplate,
    Worksurface,
)
from maistro.workshop.registry import (
    InMemoryWidgetRegistry,
    WidgetRegistrationConflict,
    populate_widget_registry,
)
from maistro.workshop.runtime import WorkshopCompositionRuntime
from maistro.workshop.stores import InMemoryWorkspaceLayoutStore, InMemoryWorkspaceTemplateStore


def _manifest_bytes(
    extension_id: str,
    widgets: list[dict[str, str]],
    *,
    permissions: list[str] | None = None,
) -> bytes:
    document = {
        "manifest_version": 1,
        "id": extension_id,
        "name": extension_id.replace(".", " ").title(),
        "version": "1.0.0",
        "publisher": "acme",
        "api_version": "1.0.0",
        "permissions": permissions or [],
        "entry_points": [{"name": "plugin", "module": "acme_plugin.main", "attribute": "PLUGIN"}],
        "artifact": {"sha256": hashlib.sha256(b"payload").hexdigest(), "size": 7},
        "ui": {"widgets": widgets},
    }
    return json.dumps(document).encode("utf-8")


@pytest.fixture
def registry() -> InMemoryWidgetRegistry:
    return InMemoryWidgetRegistry()


@pytest.fixture
def runtime(registry: InMemoryWidgetRegistry) -> WorkshopCompositionRuntime:
    return WorkshopCompositionRuntime(InMemoryWorkspaceLayoutStore(), registry)


def _bundle(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> tuple[WorkspaceTemplateImporter, WorkspaceTemplateExporter]:
    templates = InMemoryWorkspaceTemplateStore()
    return WorkspaceTemplateImporter(templates, runtime, registry), WorkspaceTemplateExporter(
        templates, runtime
    )


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-121326-2861/AC-2")
def test_manifest_ui_is_inspectable_without_importing_package_code() -> None:
    manifest = inspect_manifest(
        _manifest_bytes(
            "acme.catalog",
            [{"id": "acme_catalog_picker", "host": "project", "title": "Catalog picker"}],
        )
    )
    assert manifest.ui is not None
    assert [w.id for w in manifest.ui.widgets] == ["acme_catalog_picker"]
    assert manifest.ui.widgets[0].host == "project"
    # The contribution is derived from the same inspected bytes: the digest
    # the operator's decision is anchored to is the digest that declared it.
    assert manifest.source_sha256 == hashlib.sha256(manifest.raw).hexdigest()


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-121326-2861/AC-2")
def test_manifest_without_ui_contributes_nothing() -> None:
    document = json.loads(_manifest_bytes("acme.plain", []))
    del document["ui"]
    manifest = inspect_manifest(json.dumps(document).encode("utf-8"))
    assert manifest.ui is None


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-121326-2861/AC-2")
@pytest.mark.parametrize(
    "bad_ui",
    [
        {},
        {"widgets": []},
        {"widgets": [{"id": "w", "host": "desktop", "title": "W"}]},
        {"widgets": [{"id": "W", "host": "home", "title": "W"}]},
        {"widgets": [{"id": "w", "host": "home", "title": ""}]},
        {
            "widgets": [{"id": "w", "host": "home", "title": "W"}],
            "views": [{"id": "w", "host": "home", "title": "V"}],
        },
        {"widgets": [{"id": "w", "host": "home"}]},
        {"gadgets": [{"id": "w", "host": "home", "title": "W"}]},
    ],
)
def test_manifest_ui_closed_vocabulary_refuses(bad_ui: dict[str, object]) -> None:
    document = json.loads(_manifest_bytes("acme.bad_ui", []))
    document["ui"] = bad_ui
    with pytest.raises(Exception, match="invalid extension manifest"):
        inspect_manifest(json.dumps(document).encode("utf-8"))


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-4")
def test_mounted_manifests_populate_the_registry_before_any_layout_renders(
    registry: InMemoryWidgetRegistry,
) -> None:
    mounted = [
        inspect_manifest(
            _manifest_bytes(
                "acme.catalog",
                [
                    {"id": "acme_catalog_picker", "host": "project", "title": "Catalog picker"},
                    {"id": "acme_product_form", "host": "project", "title": "Product form"},
                ],
            )
        ),
        inspect_manifest(
            _manifest_bytes(
                "acme.board", [{"id": "acme_storyboard", "host": "home", "title": "Storyboard"}]
            )
        ),
    ]
    # A package whose router failed to mount contributes nothing: its
    # manifest is never handed to populate_widget_registry, so the registry
    # never learns about the widget it declared.
    inspect_manifest(
        _manifest_bytes(
            "acme.orders", [{"id": "acme_orders_table", "host": "home", "title": "Orders"}]
        )
    )

    admitted = asyncio.run(populate_widget_registry(registry, mounted))
    assert admitted == 3
    assert asyncio.run(registry.registered_ids()) == [
        "acme_catalog_picker",
        "acme_product_form",
        "acme_storyboard",
    ]
    assert asyncio.run(registry.registered_ids(host="project")) == [
        "acme_catalog_picker",
        "acme_product_form",
    ]
    # The registry never learned about the package that did not mount.
    assert asyncio.run(registry.resolve("acme_orders_table")) == WidgetResolution(
        widget_id="acme_orders_table", available=False, reason="unknown_widget"
    )


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-4")
def test_two_mounted_manifests_claiming_one_widget_refuse_loudly(
    registry: InMemoryWidgetRegistry,
) -> None:
    mounted = [
        inspect_manifest(
            _manifest_bytes(
                "acme.first", [{"id": "acme_widget", "host": "home", "title": "Widget"}]
            )
        ),
        inspect_manifest(
            _manifest_bytes(
                "acme.second", [{"id": "acme_widget", "host": "home", "title": "Widget"}]
            )
        ),
    ]
    with pytest.raises(WidgetRegistrationConflict):
        asyncio.run(populate_widget_registry(registry, mounted))


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-4")
def test_before_population_every_widget_resolves_unavailable(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    resolution = asyncio.run(runtime.resolve_widget("acme_catalog_picker", host="project"))
    assert resolution.available is False
    assert resolution.reason == "unknown_widget"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-4")
def test_runtime_refuses_a_layout_naming_an_ungoverned_widget(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    scope = CompositionScope(host="project", workspace_id="ws-1", project_id="p-1")
    layout = CompositionLayout(regions=[WidgetInstance(id="wi-1", widget_id="acme_catalog_picker")])
    with pytest.raises(WidgetNotAvailable):
        asyncio.run(runtime.save_composition(scope, layout))


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-3")
@pytest.mark.ac("ADR-121326-2861/AC-4")
def test_populated_registry_lets_the_composition_render_and_save(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    mounted = inspect_manifest(
        _manifest_bytes(
            "acme.catalog", [{"id": "acme_catalog_picker", "host": "project", "title": "Catalog"}]
        )
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    scope = CompositionScope(host="project", workspace_id="ws-1", project_id="p-1")
    layout = CompositionLayout(
        regions=[
            WidgetInstance(
                id="wi-1",
                widget_id="acme_catalog_picker",
                resource_type="goal",
                resource_id="goal-1",
            )
        ]
    )
    record = asyncio.run(runtime.save_composition(scope, layout))
    assert record.revision == 1
    loaded = asyncio.run(runtime.load_composition(scope))
    assert loaded.layout.regions[0].widget_id == "acme_catalog_picker"


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-3")
def test_agent_compose_cannot_touch_pinned_space(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    mounted = inspect_manifest(
        _manifest_bytes("acme.board", [{"id": "acme_storyboard", "host": "home", "title": "Board"}])
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    scope = CompositionScope(host="home", workspace_id="ws-1")
    pinned = WidgetInstance(id="wi-pinned", widget_id="acme_storyboard", pinned=True, position=0)
    asyncio.run(runtime.save_composition(scope, CompositionLayout(regions=[pinned])))

    with pytest.raises(PinnedRegionWriteError):
        asyncio.run(
            runtime.compose_adaptive(
                scope, [WidgetInstance(id="wi-pinned", widget_id="acme_storyboard", position=9)]
            )
        )
    with pytest.raises(PinnedRegionWriteError):
        asyncio.run(
            runtime.compose_adaptive(
                scope, [WidgetInstance(id="wi-new", widget_id="acme_storyboard", pinned=True)]
            )
        )
    composed = asyncio.run(
        runtime.compose_adaptive(
            scope, [WidgetInstance(id="wi-2", widget_id="acme_storyboard", position=1)]
        )
    )
    assert [r.id for r in composed.layout.regions] == ["wi-pinned", "wi-2"]
    assert composed.layout.regions[0].position == 0


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
def test_template_import_export_round_trip_is_byte_stable(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    importer, exporter = _bundle(registry, runtime)
    mounted = inspect_manifest(
        _manifest_bytes(
            "acme.catalog",
            [{"id": "acme_catalog_picker", "host": "home", "title": "Catalog picker"}],
        )
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    template = WorkspaceTemplate(
        template_id="plant_shop",
        name="Plant shop",
        version="1.2.0",
        required_packages=[PackageRequirement(package_id="acme.catalog", range_spec="^1.0.0")],
        worksurfaces=[
            Worksurface(
                id="catalog", title="Catalog", widgets=["acme_catalog_picker"], adaptive_slots=1
            )
        ],
        seed_data={"shop_name": "Fern & Fiddle"},
        layout_defaults=CompositionLayout(
            regions=[WidgetInstance(id="wi-1", widget_id="acme_catalog_picker")]
        ),
    )
    document = canonical_document_bytes(template)
    result = asyncio.run(
        importer.import_workspace(
            document, workspace_id="ws-1", installed_packages={"acme.catalog": "1.4.2"}
        )
    )
    assert result.template_id == "plant_shop"
    assert result.revision == 1
    exported = asyncio.run(exporter.export_workspace("plant_shop", workspace_id="ws-1"))
    assert exported == document


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
@pytest.mark.ac("ADR-121326-2861/AC-4")
def test_import_refuses_a_pattern_naming_ungoverned_widget_ids(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    importer, _ = _bundle(registry, runtime)
    template = WorkspaceTemplate(
        template_id="ghost_pattern",
        name="Ghost",
        version="1.0.0",
        worksurfaces=[Worksurface(id="s", title="S", widgets=["never_mounted"])],
    )
    document = canonical_document_bytes(template)
    with pytest.raises(TemplateRejected, match="never_mounted"):
        asyncio.run(importer.import_workspace(document, workspace_id="ws-1", installed_packages={}))


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
def test_registration_carries_the_manifest_identity(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    """A resolution rides the package identity the operator was shown (#3153)."""
    mounted = inspect_manifest(
        _manifest_bytes(
            "acme.catalog",
            [{"id": "acme_catalog_picker", "host": "home", "title": "Catalog picker"}],
            permissions=["ui.render", "data.read"],
        )
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    resolution = asyncio.run(runtime.resolve_widget("acme_catalog_picker", host="home"))
    assert resolution.available
    assert resolution.registration is not None
    assert resolution.registration.publisher == "acme"
    assert resolution.registration.permissions == ("ui.render", "data.read")
    assert resolution.registration.extension_id == "acme.catalog"
    assert resolution.registration.version == "1.0.0"
    assert resolution.registration.source_sha256 == mounted.source_sha256


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
def test_import_refuses_a_required_package_that_is_not_installed(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    """An uninstalled package refuses before any mutation; nothing auto-runs."""
    templates = InMemoryWorkspaceTemplateStore()
    importer = WorkspaceTemplateImporter(templates, runtime, registry)
    mounted = inspect_manifest(
        _manifest_bytes(
            "acme.catalog",
            [{"id": "acme_catalog_picker", "host": "home", "title": "Catalog picker"}],
        )
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    template = WorkspaceTemplate(
        template_id="plant_shop",
        name="Plant shop",
        version="1.0.0",
        required_packages=[PackageRequirement(package_id="acme.catalog", range_spec="^1.0.0")],
        worksurfaces=[Worksurface(id="catalog", title="Catalog", widgets=["acme_catalog_picker"])],
    )
    document = canonical_document_bytes(template)
    with pytest.raises(RequiredPackageUnmet, match="not installed"):
        asyncio.run(importer.import_workspace(document, workspace_id="ws-1", installed_packages={}))
    assert asyncio.run(templates.get_template("plant_shop")) is None
    record = asyncio.run(
        runtime.load_composition(CompositionScope(host="home", workspace_id="ws-1"))
    )
    assert record.revision == 0


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
def test_import_refuses_a_required_package_installed_out_of_range(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    """An installed version outside the declared range refuses, both named."""
    templates = InMemoryWorkspaceTemplateStore()
    importer = WorkspaceTemplateImporter(templates, runtime, registry)
    mounted = inspect_manifest(
        _manifest_bytes(
            "acme.catalog",
            [{"id": "acme_catalog_picker", "host": "home", "title": "Catalog picker"}],
        )
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    template = WorkspaceTemplate(
        template_id="plant_shop",
        name="Plant shop",
        version="1.0.0",
        required_packages=[PackageRequirement(package_id="acme.catalog", range_spec="^1.0.0")],
        worksurfaces=[Worksurface(id="catalog", title="Catalog", widgets=["acme_catalog_picker"])],
    )
    document = canonical_document_bytes(template)
    for installed_version in ("0.9.0", "2.0.0"):
        with pytest.raises(RequiredPackageUnmet, match=installed_version):
            asyncio.run(
                importer.import_workspace(
                    document,
                    workspace_id="ws-1",
                    installed_packages={"acme.catalog": installed_version},
                )
            )
    assert asyncio.run(templates.get_template("plant_shop")) is None


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
def test_import_refuses_a_required_package_range_outside_the_grammar(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    """A range the contract does not define is ungenuine, never lenient."""
    templates = InMemoryWorkspaceTemplateStore()
    importer = WorkspaceTemplateImporter(templates, runtime, registry)
    template = WorkspaceTemplate(
        template_id="fuzzy_range",
        name="Fuzzy",
        version="1.0.0",
        required_packages=[PackageRequirement(package_id="acme.catalog", range_spec="~1.0.0")],
    )
    document = canonical_document_bytes(template)
    with pytest.raises(RequiredPackageUnmet, match="genuine"):
        asyncio.run(
            importer.import_workspace(
                document,
                workspace_id="ws-1",
                installed_packages={"acme.catalog": "1.0.5"},
            )
        )
    assert asyncio.run(templates.get_template("fuzzy_range")) is None


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121326-2861/AC-1")
def test_import_accepts_a_required_package_range_it_satisfies(
    registry: InMemoryWidgetRegistry, runtime: WorkshopCompositionRuntime
) -> None:
    """A met requirement imports: the honest "compatible" answer is yes."""
    templates = InMemoryWorkspaceTemplateStore()
    importer = WorkspaceTemplateImporter(templates, runtime, registry)
    mounted = inspect_manifest(
        _manifest_bytes(
            "acme.catalog",
            [{"id": "acme_catalog_picker", "host": "home", "title": "Catalog picker"}],
        )
    )
    asyncio.run(populate_widget_registry(registry, [mounted]))
    template = WorkspaceTemplate(
        template_id="plant_shop",
        name="Plant shop",
        version="1.0.0",
        required_packages=[
            PackageRequirement(package_id="acme.catalog", range_spec="^1.0.0"),
            PackageRequirement(package_id="acme.canvas", range_spec="*"),
        ],
    )
    document = canonical_document_bytes(template)
    result = asyncio.run(
        importer.import_workspace(
            document,
            workspace_id="ws-1",
            installed_packages={"acme.catalog": "1.4.2", "acme.canvas": "0.0.1"},
        )
    )
    assert result.template_id == "plant_shop"


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-121326-2861/AC-1")
@pytest.mark.ac("ADR-121326-2861/AC-3")
def test_workshop_boundary_models_reject_invalid_shapes_and_invariants() -> None:
    from pydantic import ValidationError

    from maistro.workshop.model import (
        MAX_REGIONS,
        CompositionRecord,
        WidgetRegistration,
        parse_host_surface,
    )

    assert parse_host_surface("home") == "home"
    with pytest.raises(ValueError, match="host must be one of"):
        parse_host_surface("desktop")

    with pytest.raises(ValidationError, match="project_id"):
        CompositionScope(host="project", workspace_id="ws-1")
    with pytest.raises(ValidationError, match="project_id"):
        CompositionScope(host="home", workspace_id="ws-1", project_id="p-1")

    with pytest.raises(ValidationError, match="wi-"):
        WidgetInstance(id="bad-1", widget_id="acme_widget")
    with pytest.raises(ValidationError, match="registry id"):
        WidgetInstance(id="wi-1", widget_id="BadWidget")
    with pytest.raises(ValidationError, match="semver"):
        WidgetInstance(id="wi-1", widget_id="acme_widget", version="v1")
    with pytest.raises(ValidationError, match="resource_id"):
        WidgetInstance(id="wi-1", widget_id="acme_widget", resource_id="has space")
    sanitized = WidgetInstance(id="wi-1", widget_id="acme_widget", reason="  hello\nworld  ")
    assert sanitized.reason == "hello world"

    with pytest.raises(ValidationError, match="at most"):
        CompositionLayout(
            regions=[
                WidgetInstance(id=f"wi-{i}", widget_id="acme_widget", position=i)
                for i in range(MAX_REGIONS + 1)
            ]
        )
    with pytest.raises(ValidationError, match="duplicate instance id"):
        CompositionLayout(
            regions=[
                WidgetInstance(id="wi-dup", widget_id="acme_widget"),
                WidgetInstance(id="wi-dup", widget_id="acme_widget"),
            ]
        )
    layout = CompositionLayout(
        regions=[
            WidgetInstance(id="wi-a", widget_id="acme_widget", pinned=True, position=0),
            WidgetInstance(id="wi-b", widget_id="acme_widget", pinned=False, position=1),
        ]
    )
    assert layout.pinned_ids() == ["wi-a"]

    with pytest.raises(ValidationError, match="negative"):
        CompositionRecord(revision=-1)

    digest = "a" * 64
    valid_reg = WidgetRegistration(
        widget_id="acme_widget",
        host="home",
        title="Widget",
        extension_id="acme.ext",
        version="1.0.0",
        source_sha256=digest,
    )
    with pytest.raises(ValidationError, match="registry id"):
        WidgetRegistration(
            widget_id="BAD",
            host="home",
            title="Widget",
            extension_id="acme.ext",
            version="1.0.0",
            source_sha256=digest,
        )
    with pytest.raises(ValidationError, match="visible text"):
        WidgetRegistration(
            widget_id="acme_widget",
            host="home",
            title="   ",
            extension_id="acme.ext",
            version="1.0.0",
            source_sha256=digest,
        )
    with pytest.raises(ValidationError, match="control characters"):
        WidgetRegistration(
            widget_id="acme_widget",
            host="home",
            title="bad\ntitle",
            extension_id="acme.ext",
            version="1.0.0",
            source_sha256=digest,
        )
    with pytest.raises(ValidationError, match="manifest id"):
        WidgetRegistration(
            widget_id="acme_widget",
            host="home",
            title="Widget",
            extension_id="BAD",
            version="1.0.0",
            source_sha256=digest,
        )
    with pytest.raises(ValidationError, match="semver"):
        WidgetRegistration(
            widget_id="acme_widget",
            host="home",
            title="Widget",
            extension_id="acme.ext",
            version="1.0",
            source_sha256=digest,
        )
    with pytest.raises(ValidationError, match="64-hex"):
        WidgetRegistration(
            widget_id="acme_widget",
            host="home",
            title="Widget",
            extension_id="acme.ext",
            version="1.0.0",
            source_sha256="short",
        )

    with pytest.raises(ValidationError, match="available resolution"):
        WidgetResolution(widget_id="acme_widget", available=True, reason="unknown_widget")
    with pytest.raises(ValidationError, match="unavailable resolution"):
        WidgetResolution(widget_id="acme_widget", available=False, registration=valid_reg)

    with pytest.raises(ValidationError, match="package id"):
        PackageRequirement(package_id="BAD", range_spec="^1.0.0")
    with pytest.raises(ValidationError, match="non-empty"):
        PackageRequirement(package_id="acme.pkg", range_spec="   ")
    with pytest.raises(ValidationError, match="control characters"):
        PackageRequirement(package_id="acme.pkg", range_spec="^1.0.0\n")

    with pytest.raises(ValidationError, match="worksurface id"):
        Worksurface(id="BAD", title="Surface")
    with pytest.raises(ValidationError, match="visible text"):
        Worksurface(id="surface", title=" ")
    with pytest.raises(ValidationError, match="control characters"):
        Worksurface(id="surface", title="bad\ttitle")
    with pytest.raises(ValidationError, match="registry id"):
        Worksurface(id="surface", title="Surface", widgets=["BAD"])

    with pytest.raises(ValidationError, match="template id"):
        WorkspaceTemplate(template_id="BAD", name="Shop", version="1.0.0")
    with pytest.raises(ValidationError, match="visible text"):
        WorkspaceTemplate(template_id="shop", name=" ", version="1.0.0")
    with pytest.raises(ValidationError, match="control characters"):
        WorkspaceTemplate(template_id="shop", name="bad\nname", version="1.0.0")
    with pytest.raises(ValidationError, match="semver"):
        WorkspaceTemplate(template_id="shop", name="Shop", version="1.0")
    with pytest.raises(ValidationError, match="duplicate worksurface"):
        WorkspaceTemplate(
            template_id="shop",
            name="Shop",
            version="1.0.0",
            worksurfaces=[
                Worksurface(id="dup", title="One"),
                Worksurface(id="dup", title="Two"),
            ],
        )
