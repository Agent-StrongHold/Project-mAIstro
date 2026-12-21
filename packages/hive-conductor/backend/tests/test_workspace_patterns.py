"""Workspace patterns (#2866) — the versioned pattern contract end to end.

The contract under test is the one the issue makes non-negotiable:

- the document schema is versioned and closed: identity, required packages
  with version ranges, worksurfaces (fixed representations + adaptive slot
  count), a Run graph with HITL gates, seed data and layout defaults;
- validation refuses what the issue names — unknown packages, incompatible
  host versions (document envelope and module version ranges) and unknown
  widget ids — with typed errors against the *real* module registry, not a
  fixture copy of it;
- import validates packages present, instantiates widgets through the
  module registry's one instantiation door, persists the composition through
  the one layout authority (`services.home_layouts.save_composition`), and
  files the graph as a canonical `GraphTemplate` — no second authority for
  any of the three;
- export is a verified round-trip: the layout, graph and seed are re-read
  from their durable authorities and verified against the recorded import
  before the canonical bytes are emitted, so `import → export` and
  `export → import → export` are byte-stable, and drift refuses instead of
  shipping a document the import would not reproduce;
- composition and provenance share ONE SQLite transaction on the real State
  writer: genuine statement faults on either row roll back both, and fresh
  stores reopening the database agree. Template filing remains separate;
  a retry reuses an unreferenced template left by a later failure;
- BookMaker ships as the first built-in pattern document, with the POC's
  StoryTemplate YAML verbatim as its seed data, and honestly refuses to
  import until the canvas/catalog/commerce packages (#2865/#2863/#2864)
  register the widgets it names.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
import stores
from services import home_layouts, optimizer_candidates, workspace_patterns
from services.home_layouts import CompositionScope, HomeLayout, HomeRegion
from services.workspace_patterns import (
    IncompatibleHostVersion,
    PatternCompositionRefused,
    PatternDocument,
    PatternInstallFailed,
    PatternRecordNotFound,
    PatternSchemaRejected,
    PatternStateDrift,
    UnknownPackage,
    UnknownWidget,
)

from maistro.graph.templates import InMemoryGraphTemplateStore

_REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(autouse=True)
def _clean_stores():
    layout_store = home_layouts._store()
    record_store = workspace_patterns._records()
    saved_layouts = dict(layout_store)
    saved_records = dict(record_store.items())
    for key in list(layout_store.keys()):
        layout_store.pop(key, None)
    for key in list(record_store.keys()):
        record_store.pop(key, None)
    optimizer_candidates.set_template_store(InMemoryGraphTemplateStore())
    yield
    optimizer_candidates.set_template_store(None)
    for key in list(layout_store.keys()):
        layout_store.pop(key, None)
    for key, value in saved_layouts.items():
        layout_store[key] = value
    for key in list(record_store.keys()):
        record_store.pop(key, None)
    for key, value in saved_records.items():
        record_store[key] = value


def _canonical(document: dict[str, Any]) -> bytes:
    return workspace_patterns._canonical_bytes(document)


def _widget(module_id: str, representation_id: str) -> dict[str, Any]:
    return {"module_id": module_id, "representation_id": representation_id, "config": {}}


def _document(**overrides: Any) -> dict[str, Any]:
    """A fully explicit pattern over the shipped first-party modules.

    Every field is present so the canonical bytes of the raw document equal
    the canonical bytes of its normalized form — the precondition the
    byte-stability assertions rely on.
    """
    document: dict[str, Any] = {
        "schema_version": 1,
        "identity": {
            "pattern_id": "test.studio",
            "version": "1.0.0",
            "title": "Test Studio",
            "description": "A pattern over the shipped first-party modules.",
        },
        "requires_modules": [
            {"module_id": "core.design", "version": "1.0.0"},
            {"module_id": "core.notes", "version": "1.0.0"},
        ],
        "worksurfaces": [
            {
                "worksurface_id": "test.surface",
                "title": "Test Surface",
                "description": "One fixed design lens, one note, two adaptive slots.",
                "fixed": [
                    _widget("core.design", "design.surface"),
                    _widget("core.notes", "note.card"),
                ],
                "adaptive_slots": 2,
            }
        ],
        "layout_defaults": [
            {
                "region_id": "studio.board",
                "widget": _widget("core.design", "design.surface"),
                "pinned": True,
                "position": 0,
                "size": "1",
                "resource_type": "none",
                "resource_id": None,
            },
            {
                "region_id": "studio.note",
                "widget": _widget("core.notes", "note.card"),
                "pinned": False,
                "position": 1,
                "size": "1",
                "resource_type": "none",
                "resource_id": None,
            },
        ],
        "graph": {
            "name": "Test flow",
            "description": "One step, one gate.",
            "entry_node": "work",
            "nodes": [
                {"node_id": "work", "node_type": "agent", "name": "Work", "parameters": {}},
                {"node_id": "review", "node_type": "human", "name": "Review", "parameters": {}},
            ],
            "edges": [{"edge_id": "e1", "from_node": "work", "to_node": "review"}],
            "hitl_gates": ["review"],
        },
        "seed": {"story": "unit"},
    }
    document.update(overrides)
    return document


# --- the built-in BookMaker document -----------------------------------------


def test_bookmaker_ships_as_a_schema_valid_pattern_document() -> None:
    raw = workspace_patterns.load_builtin_pattern("bookmaker")
    document = PatternDocument.model_validate(raw)
    assert document.identity.pattern_id == "workshop.bookmaker"
    assert {r.module_id for r in document.requires_modules} == {
        "canvas.studio",
        "catalog.books",
        "commerce.fulfillment",
    }
    assert "bookmaker" in workspace_patterns.list_builtin_patterns()


def test_bookmaker_carries_five_hitl_gates_in_canonical_vocabulary() -> None:
    raw = workspace_patterns.load_builtin_pattern("bookmaker")
    graph = PatternDocument.model_validate(raw).graph
    assert graph is not None
    assert [node.node_id for node in graph.nodes if node.node_type == "human"] == list(
        graph.hitl_gates
    )
    assert len(graph.hitl_gates) == 5
    # The five steps in the issue's order, each closing with its gate.
    ordered = [node.node_id for node in graph.nodes]
    assert ordered == [
        "story_agent",
        "story_gate",
        "style_agent",
        "style_gate",
        "character_agent",
        "character_gate",
        "storyboard_agent",
        "storyboard_gate",
        "pages_agent",
        "pages_gate",
    ]


def test_bookmaker_seed_is_the_poc_story_template_yaml_verbatim() -> None:
    raw = workspace_patterns.load_builtin_pattern("bookmaker")
    poc_yaml = (
        _REPO_ROOT / "packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml"
    ).read_text(encoding="utf-8")
    assert raw["seed"]["story_template_yaml"] == poc_yaml
    assert raw["seed"]["story_template_slug"] == "dragons-new-friend"


async def test_bookmaker_refuses_to_import_until_its_packages_register() -> None:
    """The BookMaker pattern names the canvas/catalog/commerce widgets the
    issue scopes to #2865/#2863/#2864; none of those packages register a
    module today, and the import refuses with the missing package named."""
    raw = workspace_patterns.load_builtin_pattern("bookmaker")
    with pytest.raises(UnknownPackage, match=re.escape("canvas.studio")):
        await workspace_patterns.import_pattern(raw, workspace_id="ws-bookmaker", actor="tester")


# --- schema refusals the issue names -----------------------------------------


async def test_unknown_package_refuses_with_the_package_named() -> None:
    document = _document(requires_modules=[{"module_id": "catalog.books", "version": "1.0.0"}])
    with pytest.raises(UnknownPackage, match=re.escape("catalog.books")):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


def test_incompatible_document_envelope_refuses() -> None:
    """A document authored for a schema this host does not govern is refused
    at parse: a forward-compat guess would install patterns nobody reviewed."""
    import pydantic

    document = _document(schema_version=workspace_patterns.PATTERN_SCHEMA_VERSION + 1)
    with pytest.raises(pydantic.ValidationError, match="not one this host governs"):
        PatternDocument.model_validate(document)


async def test_unsatisfiable_module_version_range_refuses() -> None:
    document = _document(
        requires_modules=[
            {"module_id": "core.design", "version": "99.0.0"},
            {"module_id": "core.notes", "version": "1.0.0"},
        ]
    )
    with pytest.raises(IncompatibleHostVersion, match=re.escape("core.design")):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_unknown_widget_id_refuses() -> None:
    document = _document(
        layout_defaults=[
            {
                "region_id": "studio.ghost",
                "widget": _widget("core.design", "not.a.widget"),
                "pinned": True,
                "position": 0,
                "size": "1",
                "resource_type": "none",
                "resource_id": None,
            }
        ]
    )
    with pytest.raises(UnknownWidget, match=re.escape("not.a.widget")):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_widget_naming_an_undeclared_module_refuses() -> None:
    document = _document(
        layout_defaults=[
            {
                "region_id": "studio.stowaway",
                "widget": _widget("core.goals", "goal.summary"),
                "pinned": True,
                "position": 0,
                "size": "1",
                "resource_type": "none",
                "resource_id": None,
            }
        ]
    )
    with pytest.raises(PatternSchemaRejected, match="requires_modules"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


# --- graph hostilities --------------------------------------------------------


async def test_hitl_gate_must_name_a_human_node() -> None:
    document = _document()
    document["graph"] = dict(document["graph"], hitl_gates=["work"])
    with pytest.raises(PatternSchemaRejected, match="'agent', not 'human'"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_unknown_node_type_refuses() -> None:
    document = _document()
    document["graph"] = dict(
        document["graph"],
        nodes=[
            {"node_id": "work", "node_type": "oracle", "name": "Work", "parameters": {}},
            {"node_id": "review", "node_type": "human", "name": "Review", "parameters": {}},
        ],
        edges=[{"edge_id": "e1", "from_node": "work", "to_node": "review"}],
    )
    with pytest.raises(PatternSchemaRejected, match="unknown node type"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_cyclic_graph_refuses() -> None:
    document = _document()
    document["graph"] = dict(
        document["graph"],
        nodes=[
            {"node_id": "a", "node_type": "agent", "name": "A", "parameters": {}},
            {"node_id": "b", "node_type": "human", "name": "B", "parameters": {}},
        ],
        entry_node="a",
        edges=[
            {"edge_id": "e1", "from_node": "a", "to_node": "b"},
            {"edge_id": "e2", "from_node": "b", "to_node": "a"},
        ],
        hitl_gates=["b"],
    )
    with pytest.raises(Exception, match="cycle"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_dangling_edge_endpoint_refuses() -> None:
    document = _document()
    document["graph"] = dict(
        document["graph"],
        edges=[{"edge_id": "e1", "from_node": "work", "to_node": "ghost"}],
    )
    with pytest.raises(Exception, match="outside the graph"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_unreachable_node_refuses() -> None:
    document = _document()
    document["graph"] = dict(
        document["graph"],
        nodes=[
            {"node_id": "work", "node_type": "agent", "name": "Work", "parameters": {}},
            {"node_id": "review", "node_type": "human", "name": "Review", "parameters": {}},
            {"node_id": "stranded", "node_type": "agent", "name": "Stranded", "parameters": {}},
        ],
        edges=[{"edge_id": "e1", "from_node": "work", "to_node": "review"}],
    )
    with pytest.raises(Exception, match="not reachable"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


# --- the import contract -------------------------------------------------------


async def test_import_persists_layout_and_graph_through_the_existing_authorities() -> None:
    document = _document()
    receipt = await workspace_patterns.import_pattern(
        document, workspace_id="ws-patterns", actor="tester"
    )
    assert receipt.pattern_region_count == 2
    # Home starts from its product default; the pattern adds its two rows to it.
    assert (
        receipt.layout_region_count
        == len(home_layouts.default_layout().regions) + receipt.pattern_region_count
    )
    assert receipt.template_id == "ws-patterns:test.studio.graph"
    assert receipt.template_version == 1
    assert receipt.graph_hitl_gates == 1
    assert receipt.adaptive_slots == 2
    assert receipt.seed_keys == ("story",)

    # The composition landed in the one layout store, self-describing. The
    # durable row stores the hosted composition identity — derived from the
    # pattern's governed widget through the kind bridge — not the catalog id.
    record_layout = home_layouts.load(
        CompositionScope(host="home", workspace_id="ws-patterns").durable_key()
    )
    by_id = {region.id: region for region in record_layout.layout.regions}
    board = by_id["studio.board"]
    assert board.module == "design-surface"
    assert board.module_version == "1.0.0"
    assert board.representation == "compact"
    assert board.kind == "design"
    assert board.pinned is True
    assert board.reason.startswith("pattern:test.studio@")
    note = by_id["studio.note"]
    assert note.pinned is False

    # The graph landed as a canonical GraphTemplate in the one template store.
    store = optimizer_candidates.template_store()
    template = await store.get(receipt.template_id, version=1)
    assert template is not None
    assert {node.node_type for node in template.nodes} == {"agent", "human"}
    assert template.metadata["hitl_gates"] == ["review"]

    # The record rides the service-owned store with the seed intact.
    record = workspace_patterns.get_record(receipt.record_id)
    assert record["document"]["seed"] == {"story": "unit"}
    assert record["layout_revision"] == receipt.layout_revision


async def test_import_files_distinct_templates_for_each_workspace() -> None:
    first = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-first", actor="tester"
    )
    second = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-second", actor="tester"
    )
    store = optimizer_candidates.template_store()
    assert second.template_id != first.template_id
    for workspace_id, receipt in (("ws-first", first), ("ws-second", second)):
        template = await store.get(receipt.template_id, version=receipt.template_version)
        assert template is not None
        assert template.workspace_id == workspace_id
        assert [item.template_id for item in await store.list_for_workspace(workspace_id)] == [
            receipt.template_id
        ]
        assert await workspace_patterns.export_pattern(receipt.record_id) == _canonical(_document())

    # Legacy/shared IDs must not let export endorse another Workspace's row.
    record = workspace_patterns.get_record(second.record_id)
    record["template_id"] = first.template_id
    workspace_patterns._records()[second.record_id] = record
    with pytest.raises(PatternStateDrift, match="no longer matches"):
        await workspace_patterns.export_pattern(second.record_id)


async def test_import_keeps_user_rows_and_replaces_only_its_own() -> None:
    # A user region, saved through the user authority before any import.
    home_layouts.save_composition(
        CompositionScope(host="home", workspace_id="ws-patterns"),
        HomeLayout(regions=[HomeRegion(id="user.own", kind="note", pinned=True)]),
    )
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-patterns", actor="tester"
    )
    assert receipt.layout_region_count == 3  # the user's + the pattern's two

    # Re-import at a new pattern version: the pattern's rows (any version)
    # are replaced; the user's row survives untouched.
    document = _document(identity=dict(_document()["identity"], version="1.0.1"))
    receipt_v2 = await workspace_patterns.import_pattern(
        document, workspace_id="ws-patterns", actor="tester"
    )
    record_layout = home_layouts.load(
        CompositionScope(host="home", workspace_id="ws-patterns").durable_key()
    )
    by_id = {region.id: region for region in record_layout.layout.regions}
    assert by_id["user.own"].pinned is True
    assert by_id["studio.board"].reason.startswith("pattern:test.studio@1.0.1")
    reasons = [
        r.reason for r in record_layout.layout.regions if (r.reason or "").startswith("pattern:")
    ]
    assert reasons == ["pattern:test.studio@1.0.1", "pattern:test.studio@1.0.1"]
    assert receipt_v2.layout_revision > receipt.layout_revision

    # The unchanged graph re-registers idempotently at the same version.
    assert receipt_v2.template_version == receipt.template_version


async def test_import_refuses_a_region_id_it_does_not_own() -> None:
    home_layouts.save_composition(
        CompositionScope(host="home", workspace_id="ws-patterns"),
        HomeLayout(regions=[HomeRegion(id="studio.board", kind="note", pinned=True)]),
    )
    with pytest.raises(PatternCompositionRefused, match=re.escape("studio.board")):
        await workspace_patterns.import_pattern(
            _document(), workspace_id="ws-patterns", actor="tester"
        )


async def test_import_refuses_when_regions_and_slots_exceed_the_composition_bound() -> None:
    document = _document(
        worksurfaces=[
            {
                "worksurface_id": f"test.surface{i}",
                "title": f"Surface {i}",
                "description": "Maxed out.",
                "fixed": [],
                "adaptive_slots": 16,
            }
            for i in range(4)
        ]
    )
    with pytest.raises(PatternCompositionRefused, match="bound"):
        await workspace_patterns.import_pattern(
            document, workspace_id="ws-patterns", actor="tester"
        )


async def test_import_never_displaces_kept_geometry_and_reimport_is_stable() -> None:
    """A pin anchors a row's place, so installation appends the pattern's rows
    after the geometry the User and Agent already built — in the pattern's
    declared relative order — and a re-import reproduces the same final
    ordering instead of re-shuffling it by region id (the defect this pins:
    the ``(position, id)`` merge used to tie a user row against a pattern row
    at position 0, pushing the pinned row down on every install and again on
    every retry).

    Ordering must come from declared positions and stable ids, never from
    wall-clock or dict iteration luck, so the fresh-composition half asserts
    the dense declared layout byte-exactly.
    """
    scope = CompositionScope(host="home", workspace_id="ws-patterns")

    def geometry() -> dict[str, tuple[int, bool, str]]:
        layout = home_layouts.load_scope(scope).layout
        return {r.id: (r.position, r.pinned, r.kind) for r in layout.regions}

    # The user pinned a row at position 0 before any import.
    home_layouts.save_composition(
        scope,
        HomeLayout(
            regions=[
                HomeRegion(id="user.own", kind="note", pinned=True, position=0),
                HomeRegion(id="user.second", kind="runs", pinned=False, position=1),
            ]
        ),
    )
    await workspace_patterns.import_pattern(_document(), workspace_id="ws-patterns", actor="tester")
    after_first = geometry()
    # Kept rows are exactly where the user put them — position included.
    assert after_first["user.own"] == (0, True, "note")
    assert after_first["user.second"] == (1, False, "runs")
    # The pattern's rows follow, in declared relative order, densely ranked.
    assert [r.id for r in home_layouts.load_scope(scope).layout.regions] == [
        "user.own",
        "user.second",
        "studio.board",
        "studio.note",
    ]
    assert [r.position for r in home_layouts.load_scope(scope).layout.regions] == [0, 1, 2, 3]

    # Re-import at a new pattern version: identical final geometry, and the
    # user's rows still untouched.
    document = _document(identity=dict(_document()["identity"], version="1.0.1"))
    await workspace_patterns.import_pattern(document, workspace_id="ws-patterns", actor="tester")
    after_retry = geometry()
    assert after_retry == after_first

    # A composition saved empty (no kept rows at all) lands the declared
    # layout exactly: dense from 0, in declared relative order.
    empty = CompositionScope(host="home", workspace_id="ws-patterns-empty")
    home_layouts.save_composition(empty, HomeLayout(regions=[]))
    await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-patterns-empty", actor="tester"
    )
    fresh_regions = home_layouts.load_scope(empty).layout.regions
    assert [(r.id, r.position, r.pinned) for r in fresh_regions] == [
        ("studio.board", 0, True),
        ("studio.note", 1, False),
    ]


# --- export: the verified byte-stable round-trip -------------------------------


async def test_export_reproduces_the_imported_document_byte_for_byte() -> None:
    document = _document()
    canonical_in = _canonical(document)
    receipt = await workspace_patterns.import_pattern(
        json.loads(canonical_in), workspace_id="ws-patterns", actor="tester"
    )
    exported = await workspace_patterns.export_pattern(receipt.record_id)
    assert exported == canonical_in

    # And again: export → import → export is the identity function.
    receipt2 = await workspace_patterns.import_pattern(
        json.loads(exported), workspace_id="ws-patterns", actor="tester"
    )
    assert receipt2.record_id == receipt.record_id
    exported2 = await workspace_patterns.export_pattern(receipt2.record_id)
    assert exported2 == exported


async def test_export_refuses_when_a_pattern_region_drifted() -> None:
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-patterns", actor="tester"
    )
    home_layouts.set_region_pinned_scope(
        CompositionScope(host="home", workspace_id="ws-patterns"),
        "studio.board",
        pinned=False,
    )
    with pytest.raises(PatternStateDrift, match=re.escape("studio.board")):
        await workspace_patterns.export_pattern(receipt.record_id)


async def test_export_refuses_when_the_pattern_region_is_gone() -> None:
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-patterns", actor="tester"
    )
    scope = CompositionScope(host="home", workspace_id="ws-patterns")
    stored = home_layouts.load_scope(scope)
    regions = [r for r in stored.layout.regions if r.id != "studio.note"]
    home_layouts.save_composition(scope, HomeLayout(regions=regions))
    with pytest.raises(PatternStateDrift, match="no longer in the composition"):
        await workspace_patterns.export_pattern(receipt.record_id)


async def test_export_refuses_when_the_template_changed() -> None:
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-patterns", actor="tester"
    )
    document = _document(identity=dict(_document()["identity"], version="1.0.2"))
    document["graph"] = dict(
        document["graph"], description="Changed under a version the store already holds."
    )

    store = optimizer_candidates.template_store()
    template = await store.get(receipt.template_id, version=1)
    assert template is not None
    tampered = template.model_copy(deep=True, update={"description": "tampered"})
    with pytest.raises(Exception, match="already"):
        await store.put(tampered)  # the store itself refuses version redefinition
    record = workspace_patterns.get_record(receipt.record_id)
    record["document"] = json.loads(json.dumps(document))
    workspace_patterns._records()[record["record_id"]] = record
    with pytest.raises(PatternStateDrift, match="no longer matches"):
        await workspace_patterns.export_pattern(receipt.record_id)


def test_export_of_an_unknown_record_refuses_honestly() -> None:
    with pytest.raises(PatternRecordNotFound):
        workspace_patterns.get_record("workshop.nobody@9.9.9:ws-nowhere")


# --- module-registry compatibility rule is the one compatibility rule ----------


def test_pattern_version_ranges_use_the_module_registry_rule() -> None:
    """Same major, at-or-after minor/patch: the registry's rule, not a copy."""
    assert workspace_patterns._module_range_satisfied("1.2.3", "1.2.3")
    assert workspace_patterns._module_range_satisfied("1.2.0", "1.2.9")
    assert not workspace_patterns._module_range_satisfied("1.0.0", "2.0.0")
    assert not workspace_patterns._module_range_satisfied("1.2.4", "1.2.3")
    assert not workspace_patterns._module_range_satisfied("2.0.0", "1.9.9")
    from services.module_registry import _version_compatible

    for required, available in (("1.2.3", "1.2.3"), ("1.2.0", "1.2.9"), ("2.0.0", "1.9.9")):
        assert workspace_patterns._module_range_satisfied(
            required, available
        ) is _version_compatible(required, available)


# --- the built-in loader --------------------------------------------------------


def test_builtin_loader_refuses_what_does_not_exist() -> None:
    with pytest.raises(PatternRecordNotFound):
        workspace_patterns.load_builtin_pattern("nonexistent-pattern")


def test_stores_registration_keeps_the_record_store_durable() -> None:
    """The record store is registered centrally, so persistence wiring reaches it."""
    assert workspace_patterns.pattern_records in stores._all_json_stores


def test_pattern_records_survive_a_json_round_trip_with_sorted_keys() -> None:
    """The canonical serialization is deterministic regardless of dict order."""
    document = _document()
    shuffled = json.loads(json.dumps(document))
    assert _canonical(document) == _canonical(dict(reversed(list(shuffled.items()))))


# --- paired composition/provenance transaction (#2866) -------------------------


def _abort_writes_to(db_path: Path, store_name: str) -> None:
    """A real SQLite fault *inside* the writer's transaction.

    Every insert or update of a ``store_name`` row aborts from here on — the
    shape of a constraint, a trigger or a full disk — after any earlier
    statement of the same transaction has already run. Not a mock: the
    writer thread sees the genuine ``sqlite3`` error, rolls back, and
    re-raises it to the acknowledged caller.
    """
    assert re.fullmatch(r"[a-z_]+", store_name)  # trigger DDL takes no bound parameters
    raw = sqlite3.connect(db_path)
    try:
        for verb in ("INSERT", "UPDATE"):
            raw.execute(
                f"CREATE TRIGGER abort_{store_name}_{verb.lower()} "
                f"BEFORE {verb} ON kv_store WHEN NEW.store_name = '{store_name}' "
                f"BEGIN SELECT RAISE(ABORT, 'injected {store_name} outage'); END"
            )
        raw.commit()
    finally:
        raw.close()


def _drop_faults(db_path: Path, store_name: str) -> None:
    raw = sqlite3.connect(db_path)
    try:
        for verb in ("insert", "update"):
            raw.execute(f"DROP TRIGGER IF EXISTS abort_{store_name}_{verb}")
        raw.commit()
    finally:
        raw.close()


def _restarted_stores(db_path: Path) -> tuple[Any, Any]:
    """What a process that reopens the database after a crash would hold.

    Fresh ``JsonStore``s over a fresh reader on the same file, loaded the way
    ``initialize_stores`` loads them at boot — neither the writer nor any
    in-memory dict of the process that ran the import is consulted.
    """
    from services.model_store import JsonStore

    from maistro.state import PersistedStore, State

    reopened = PersistedStore(State(db_path=str(db_path)))
    layouts = JsonStore(home_layouts.STORE_NAME, reopened)
    records = JsonStore(workspace_patterns.STORE_NAME, reopened)
    layouts.initialize()
    records.initialize()
    return layouts, records


@pytest.fixture
def sqlite_backed_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Bind the two service-owned stores to one real SQLite ``State``.

    The deployment shape ``configure_persistence`` produces: one backend
    behind every registered ``JsonStore``, so the import's composition row
    and record row share one durable transaction.
    """
    from services.model_store import JsonStore

    from maistro.state import PersistedStore, State

    db = tmp_path / "patterns-state.db"
    state = State(db_path=str(db))
    persisted = PersistedStore(state)
    persisted.initialize()
    layouts = JsonStore(home_layouts.STORE_NAME, persisted)
    records = JsonStore(workspace_patterns.STORE_NAME, persisted)
    layouts.initialize()
    records.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: layouts)
    monkeypatch.setattr(workspace_patterns, "_records", lambda: records)
    yield persisted, db
    state.close()


async def test_template_failure_installs_nothing_and_names_it() -> None:
    """The reproduced defect: the template store failing *after* the
    composition was saved left the pattern's regions behind with no record
    to own them. The template is now filed first, so its failure leaves the
    composition at its prior revision, files no record, and refuses with a
    typed error that says nothing was installed and why."""

    class UnavailableTemplates(InMemoryGraphTemplateStore):
        async def put(self, template: Any) -> Any:
            raise RuntimeError("injected template persistence outage")

    scope = CompositionScope(host="home", workspace_id="ws-atomic")
    templates = UnavailableTemplates()
    optimizer_candidates.set_template_store(templates)
    with pytest.raises(
        PatternInstallFailed,
        match=re.escape(
            "template write failed or was not acknowledged: injected template persistence outage"
        ),
    ):
        await workspace_patterns.import_pattern(
            _document(), workspace_id="ws-atomic", actor="tester"
        )
    assert home_layouts.load_scope(scope).revision == 0
    assert home_layouts.load_scope(scope).layout.regions == []
    assert workspace_patterns.list_records() == []
    assert await templates.versions("ws-atomic:test.studio.graph") == []

    # A retry against a healthy store lands everything, once.
    optimizer_candidates.set_template_store(InMemoryGraphTemplateStore())
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-atomic", actor="tester"
    )
    assert receipt.layout_revision == 1
    assert receipt.template_version == 1
    assert await workspace_patterns.export_pattern(receipt.record_id) == _canonical(_document())


async def test_record_failure_rolls_the_composition_back_in_one_transaction(
    sqlite_backed_stores: tuple[Any, Path],
) -> None:
    """A real SQLite fault on the record row — after the layout row's
    statement has already run inside the same transaction — leaves neither
    row durable: not in the live stores, not in what a restarted process
    would load. The complete template filed before the fault is the only
    leftover, and the retry reuses it rather than filing a second version."""
    persisted, db = sqlite_backed_stores
    scope = CompositionScope(host="home", workspace_id="ws-atomic")
    record_id = workspace_patterns.record_key("test.studio", "1.0.0", scope.durable_key())
    _abort_writes_to(db, workspace_patterns.STORE_NAME)

    with pytest.raises(PatternInstallFailed, match="injected workspace_patterns outage"):
        await workspace_patterns.import_pattern(
            _document(), workspace_id="ws-atomic", actor="tester"
        )

    assert persisted.get_raw(home_layouts.STORE_NAME, scope.durable_key()) is None
    assert persisted.get_raw(workspace_patterns.STORE_NAME, record_id) is None
    assert home_layouts.load_scope(scope).revision == 0
    assert workspace_patterns.list_records() == []
    restarted_layouts, restarted_records = _restarted_stores(db)
    assert list(restarted_layouts.keys()) == []
    assert list(restarted_records.keys()) == []
    templates = optimizer_candidates.template_store()
    assert await templates.versions("ws-atomic:test.studio.graph") == [1]

    _drop_faults(db, workspace_patterns.STORE_NAME)
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-atomic", actor="tester"
    )
    assert receipt.layout_revision == 1  # the failed attempt consumed no revision
    assert receipt.template_version == 1  # and no second template version
    assert await templates.versions("ws-atomic:test.studio.graph") == [1]
    record = workspace_patterns.get_record(receipt.record_id)
    assert record["layout_revision"] == 1
    assert (
        json.loads(persisted.get_raw(home_layouts.STORE_NAME, scope.durable_key()))["revision"] == 1
    )
    assert await workspace_patterns.export_pattern(receipt.record_id) == _canonical(_document())


async def test_layout_failure_leaves_no_record_behind(
    sqlite_backed_stores: tuple[Any, Path],
) -> None:
    """The other direction of the same transaction: a composition row that
    cannot be written takes the record that would cite it down with it."""
    persisted, db = sqlite_backed_stores
    scope = CompositionScope(host="home", workspace_id="ws-atomic")
    record_id = workspace_patterns.record_key("test.studio", "1.0.0", scope.durable_key())
    _abort_writes_to(db, home_layouts.STORE_NAME)
    with pytest.raises(PatternInstallFailed, match="injected home_layouts outage"):
        await workspace_patterns.import_pattern(
            _document(), workspace_id="ws-atomic", actor="tester"
        )
    assert persisted.get_raw(home_layouts.STORE_NAME, scope.durable_key()) is None
    assert persisted.get_raw(workspace_patterns.STORE_NAME, record_id) is None
    assert workspace_patterns.list_records() == []


async def test_a_restart_after_a_landed_import_sees_both_rows_and_exports(
    sqlite_backed_stores: tuple[Any, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other half of crash atomicity: once the import has landed, a
    process that reopens the database loads the composition at exactly the
    revision the record cites, and export verifies against that reloaded
    durable state — the restart scenario in miniature, on the SQLite-backed
    stores the import actually writes."""
    _, db = sqlite_backed_stores
    scope = CompositionScope(host="home", workspace_id="ws-atomic")
    receipt = await workspace_patterns.import_pattern(
        _document(), workspace_id="ws-atomic", actor="tester"
    )

    layouts, records = _restarted_stores(db)
    assert list(records.keys()) == [receipt.record_id]
    assert records[receipt.record_id]["layout_revision"] == receipt.layout_revision
    assert layouts[scope.durable_key()]["revision"] == receipt.layout_revision
    monkeypatch.setattr(home_layouts, "_store", lambda: layouts)
    monkeypatch.setattr(workspace_patterns, "_records", lambda: records)
    assert await workspace_patterns.export_pattern(receipt.record_id) == _canonical(_document())


async def test_refusals_that_cost_nothing_file_no_template(
    sqlite_backed_stores: tuple[Any, Path],
) -> None:
    """Every pure refusal runs before the first durable write, so a refused
    import leaves no template version behind for a later import to trip on."""
    _persisted, _db = sqlite_backed_stores
    home_layouts.save_composition(
        CompositionScope(host="home", workspace_id="ws-atomic"),
        HomeLayout(regions=[HomeRegion(id="studio.board", kind="note", pinned=True)]),
    )
    templates = InMemoryGraphTemplateStore()
    with pytest.raises(PatternCompositionRefused, match=re.escape("studio.board")):
        await workspace_patterns.import_pattern(
            _document(),
            workspace_id="ws-atomic",
            actor="tester",
            graph_templates=templates,
        )
    assert await templates.versions("ws-atomic:test.studio.graph") == []
    assert workspace_patterns.list_records() == []


def test_put_together_refuses_stores_that_cannot_share_one_transaction(
    tmp_path: Path,
) -> None:
    """One transaction needs one backend: a store with a backend and one
    without cannot be written together, and a backend without the multi-row
    primitive cannot either — both refuse before any dict is touched."""
    from services.model_store import JsonStore, put_together

    from maistro.state import PersistedStore, State

    state = State(db_path=str(tmp_path / "a.db"))
    backed = PersistedStore(state)
    backed.initialize()
    try:
        a = JsonStore("put_together_a", backed)
        b = JsonStore("put_together_b")
        with pytest.raises(RuntimeError, match="share one persistence backend"):
            put_together([(a, "k", {"x": 1}), (b, "k", {"x": 1})])
        assert "k" not in a and "k" not in b

        uncapable = JsonStore("put_together_c", object())  # a backend with no put_raw_many
        with pytest.raises(RuntimeError, match="cannot perform multi-row transactions"):
            put_together([(uncapable, "k", {"x": 1})])
        assert "k" not in uncapable
    finally:
        state.close()


def test_put_together_without_a_backend_sets_every_dict() -> None:
    """An in-memory deployment (#333) has no transaction to hold; the rows
    still land together in order, so the service's one write path serves it."""
    from services.model_store import JsonStore, put_together

    a, b = JsonStore("put_together_plain_a"), JsonStore("put_together_plain_b")
    put_together([(a, "k", {"x": 1}), (b, "k", {"y": 2})])
    assert a["k"] == {"x": 1}
    assert b["k"] == {"y": 2}


# --- the HTTP doors (#2866): import/export under /v1/workspaces ----------------


@pytest.fixture
def admin() -> Any:
    from fastapi.testclient import TestClient
    from main import app

    client = TestClient(app)
    r = client.post("/v1/auth/login", json={"username": "testadmin", "password": "adminpass"})
    assert r.status_code == 200
    return client


@pytest.fixture
def viewer() -> Any:
    """A read-only member of the admin's Workspace, with its own client."""
    from fastapi.testclient import TestClient
    from main import app

    client = TestClient(app)
    r = client.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert r.status_code == 200
    return client


def _create_workspace(admin: Any, name: str = "Patterns WS") -> str:
    r = admin.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add_member(admin: Any, workspace_id: str, user_id: str, role: str) -> None:
    r = admin.post(
        f"/v1/workspaces/{workspace_id}/members", json={"user_id": user_id, "role": role}
    )
    assert r.status_code == 200, r.text


def test_pattern_import_route_refuses_anonymous_and_non_member_callers(
    admin: Any, authed_client: Any
) -> None:
    """Fail closed like every Workspace door: 401 anonymous; a write carries
    the API-wide workspaces.write scope (a principal without elevation is 403
    at the middleware, before the route runs); reads answer the Workspace's
    own 404 for a non-member (no existence oracle)."""
    from fastapi.testclient import TestClient
    from main import app

    ws = _create_workspace(admin)
    anon = TestClient(app)
    body = {"pattern": _document()}
    assert anon.post(f"/v1/workspaces/{ws}/patterns/import", json=body).status_code == 401
    assert anon.get(f"/v1/workspaces/{ws}/patterns").status_code == 401
    assert anon.get(f"/v1/workspaces/{ws}/patterns/whatever/export").status_code == 401
    assert authed_client.post(f"/v1/workspaces/{ws}/patterns/import", json=body).status_code == 403
    assert authed_client.get(f"/v1/workspaces/{ws}/patterns").status_code == 404
    assert authed_client.get(f"/v1/workspaces/{ws}/patterns/whatever/export").status_code == 404


def test_pattern_import_route_refuses_a_read_only_member(admin: Any, viewer: Any) -> None:
    """A read-only member cannot import: the write carries the API-wide
    workspaces.write scope, so a principal without its elevation is refused
    before the route runs (the same posture routes/home.py pins for Home
    writes)."""
    ws = _create_workspace(admin)
    _add_member(admin, ws, "user", "viewer")
    r = viewer.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": _document()})
    assert r.status_code == 403
    assert "workspaces.write" in r.json()["detail"]


def test_pattern_import_route_installs_and_export_round_trips_over_http(admin: Any) -> None:
    """The full door: import over HTTP persists through the same authorities the
    service tests pin, the receipt names where everything landed, and the
    exported bytes are the canonical bytes the request carried — so the HTTP
    round-trip is the byte-stable one."""
    ws = _create_workspace(admin)
    canonical_in = _canonical(_document())
    r = admin.post(
        f"/v1/workspaces/{ws}/patterns/import",
        json={"pattern": json.loads(canonical_in)},
    )
    assert r.status_code == 200, r.text
    receipt = r.json()
    assert receipt["pattern_id"] == "test.studio"
    assert receipt["workspace_id"] == ws
    assert receipt["template_id"] == f"{ws}:test.studio.graph"
    assert receipt["graph_hitl_gates"] == 1

    # The composition landed in the one layout store, under the Workspace.
    record_layout = home_layouts.load(CompositionScope(host="home", workspace_id=ws).durable_key())
    assert {r.id for r in record_layout.layout.regions} >= {"studio.board", "studio.note"}

    # The listing door shows exactly this Workspace's import.
    listing = admin.get(f"/v1/workspaces/{ws}/patterns")
    assert listing.status_code == 200
    assert [row["record_id"] for row in listing.json()] == [receipt["record_id"]]

    # Export over HTTP returns the canonical bytes verbatim — the response body
    # is not re-serialized — and re-importing them lands on the same record.
    exported = admin.get(f"/v1/workspaces/{ws}/patterns/{receipt['record_id']}/export")
    assert exported.status_code == 200
    assert exported.content == canonical_in
    r2 = admin.post(
        f"/v1/workspaces/{ws}/patterns/import", json={"pattern": json.loads(exported.content)}
    )
    assert r2.status_code == 200
    assert r2.json()["record_id"] == receipt["record_id"]


def test_pattern_import_route_reports_transaction_failure_and_allows_retry(
    admin: Any, sqlite_backed_stores: tuple[Any, Path]
) -> None:
    """An authenticated import reaches a genuine second-row SQLite fault.

    Refusal preserves the existing user layout, creates no provenance, and
    a healthy retry succeeds through the same HTTP route.
    """
    persisted, db = sqlite_backed_stores
    ws = _create_workspace(admin)
    scope = CompositionScope(host="home", workspace_id=ws)
    home_layouts.save_composition(
        scope, HomeLayout(regions=[HomeRegion(id="user.own", kind="note", pinned=True)])
    )
    before = home_layouts.load_scope(scope).model_dump(mode="json")
    _abort_writes_to(db, workspace_patterns.STORE_NAME)
    response = admin.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": _document()})
    assert response.status_code == 422, response.text
    assert "injected workspace_patterns outage" in response.json()["detail"]
    assert home_layouts.load_scope(scope).model_dump(mode="json") == before
    layouts, records = _restarted_stores(db)
    assert layouts[scope.durable_key()] == before
    assert list(records.keys()) == []
    assert admin.get(f"/v1/workspaces/{ws}/patterns").json() == []

    _drop_faults(db, workspace_patterns.STORE_NAME)
    retried = admin.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": _document()})
    assert retried.status_code == 200, retried.text
    receipt = retried.json()
    assert receipt["layout_revision"] == before["revision"] + 1
    assert receipt["template_version"] == 1
    own = next(r for r in home_layouts.load_scope(scope).layout.regions if r.id == "user.own")
    assert own.pinned
    assert own.kind == before["layout"]["regions"][0]["kind"]
    # Installation appends the pattern's rows after kept geometry: the pinned
    # row keeps its exact pre-failure position, on the first success and on
    # the retry that followed the rolled-back transaction.
    assert own.position == before["layout"]["regions"][0]["position"]
    assert (
        json.loads(persisted.get_raw(home_layouts.STORE_NAME, scope.durable_key()))["revision"]
        == receipt["layout_revision"]
    )
    exported = admin.get(f"/v1/workspaces/{ws}/patterns/{receipt['record_id']}/export")
    assert exported.status_code == 200
    assert exported.content == _canonical(_document())


def test_pattern_import_route_carries_the_service_refusal_verbatim(admin: Any) -> None:
    """BookMaker over HTTP refuses 422 with the missing package named — the
    schema's own "rejects unknown packages" behavior, reachable by a user."""
    ws = _create_workspace(admin)
    raw = workspace_patterns.load_builtin_pattern("bookmaker")
    r = admin.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": raw})
    assert r.status_code == 422
    assert "canvas.studio" in r.json()["detail"]


def test_pattern_import_route_refuses_an_unreviewed_envelope(admin: Any) -> None:
    """The request envelope is closed: fields outside the document contract
    (and a pattern that is not even an object) are refused, not ignored."""
    ws = _create_workspace(admin)
    assert (
        admin.post(
            f"/v1/workspaces/{ws}/patterns/import",
            json={"pattern": _document(), "smuggled": True},
        ).status_code
        == 422
    )
    assert (
        admin.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": 7}).status_code == 422
    )


@pytest.mark.parametrize(
    "invalid_fields",
    [
        {"schema_version": 2},
        {"unreviewed": True},
        {"identity": {"pattern_id": "bad id"}},
    ],
)
def test_pattern_import_route_rejects_invalid_document_without_writes(
    admin: Any, invalid_fields: dict[str, Any]
) -> None:
    ws = _create_workspace(admin)
    scope = CompositionScope(host="home", workspace_id=ws)
    home_layouts.save_composition(
        scope, HomeLayout(regions=[HomeRegion(id="user.own", kind="note", pinned=True)])
    )
    before = home_layouts.load_scope(scope).model_dump()
    document = _document(**invalid_fields)
    response = admin.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": document})
    assert response.status_code == 422, response.text
    assert home_layouts.load_scope(scope).model_dump() == before
    assert admin.get(f"/v1/workspaces/{ws}/patterns").json() == []


def test_pattern_export_route_scopes_records_to_their_workspace(
    admin: Any, authed_client: Any
) -> None:
    """A record filed under another Workspace does not exist here — and an
    unknown record gets the same answer (no cross-Workspace oracle)."""
    ws_a = _create_workspace(admin, name="A")
    ws_b = _create_workspace(admin, name="B")
    r = admin.post(f"/v1/workspaces/{ws_a}/patterns/import", json={"pattern": _document()})
    assert r.status_code == 200
    record_id = r.json()["record_id"]

    # Listing is scoped: ws_b shows nothing.
    assert admin.get(f"/v1/workspaces/{ws_b}/patterns").json() == []
    # Export is scoped: the same record under ws_b (and under a stranger's
    # client) is 404, exactly like a missing record.
    assert admin.get(f"/v1/workspaces/{ws_b}/patterns/{record_id}/export").status_code == 404
    missing = f"{ws_a.rsplit('-', 1)[0]}-ghost"
    assert (
        authed_client.get(f"/v1/workspaces/{ws_a}/patterns/nothing.here@9.9.9:x/export").status_code
        == 404
    )
    assert admin.get(f"/v1/workspaces/{missing}/patterns/{record_id}/export").status_code == 404


def test_pattern_export_route_refuses_drift_with_a_conflict(admin: Any) -> None:
    """Durable state that no longer matches the recorded import refuses 409 —
    the route never exports a document the import would not reproduce."""
    ws = _create_workspace(admin)
    r = admin.post(f"/v1/workspaces/{ws}/patterns/import", json={"pattern": _document()})
    record_id = r.json()["record_id"]
    home_layouts.set_region_pinned_scope(
        CompositionScope(host="home", workspace_id=ws),
        "studio.board",
        pinned=False,
    )
    exported = admin.get(f"/v1/workspaces/{ws}/patterns/{record_id}/export")
    assert exported.status_code == 409
    assert "studio.board" in exported.json()["detail"]
