"""Shared composition runtime (#2554) — module identity, scopes, controls, Agent boundary.

The contract under test is the one #2554 adds on top of the #1048 layout
service, without a second store or a second authority:

- modules resolve or fail closed: unknown module, unknown version, unsupported
  representation, and out-of-contract config are refusals, never guesses;
- widget instances are typed presentation identities: runtime-minted `wi-`
  ids, module@version persisted on the row, one config per instance — so two
  instances of one module can bind two different resources, and two instances
  can bind the *same* resource, without either minting or forking identity;
- the granular controls (add / configure / move / resize / remove / pin) are
  revision-checked writes through the same lock and read-back as a full save;
- Project scopes are canonical hosts (#38): two Projects in one Workspace
  hold independent compositions in the same durable store, and what is
  written survives a real SQLite restart;
- the Agent's compose path still cannot touch pinned space — not to move,
  resize, configure, remove or replace it — on any host.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import stores
from services import composition_modules, home_layouts
from services.home_layouts import (
    CompositionScope,
    HomeLayout,
    HomeRegion,
    LayoutConflictError,
    LayoutError,
    PinnedRegionWriteError,
)


@pytest.fixture(autouse=True)
def _clean_store():
    store = home_layouts._store()
    for key in list(store.keys()):
        store.pop(key, None)
    yield
    for key in list(store.keys()):
        store.pop(key, None)


def _region(id: str, kind: str = "goals", **kw: Any) -> HomeRegion:
    return HomeRegion(id=id, kind=kind, **kw)  # type: ignore[arg-type]


def _home(workspace: str = "ws-home") -> CompositionScope:
    return CompositionScope(host="home", workspace_id=workspace)


def _project(workspace: str, project_id: str) -> CompositionScope:
    return CompositionScope(host="project", workspace_id=workspace, project_id=project_id)


# --- Module identity: resolve or fail closed ---------------------------------


def test_modules_resolve_with_their_version_and_catalog() -> None:
    spec = composition_modules.resolve("goal-card")
    assert spec.module_id == "goal-card"
    assert spec.version == composition_modules.VERSION
    assert spec.kind == "goals"
    assert spec.bindable is True
    assert "compact" in spec.representations
    catalog = {m["module_id"]: m for m in composition_modules.list_modules()}
    assert "goal-card" in catalog and "note" in catalog
    assert catalog["goal-card"]["config_schema"]["additionalProperties"] is False


def test_unknown_modules_and_versions_fail_closed() -> None:
    with pytest.raises(composition_modules.ModuleUnavailable, match="not hosted"):
        composition_modules.resolve("link-card-grid")
    with pytest.raises(composition_modules.ModuleUnavailable, match="hosted at"):
        composition_modules.resolve("goal-card", version="0.0.1")
    # The full-layout path answers with the layout's own vocabulary.
    with pytest.raises(LayoutError, match="not hosted"):
        home_layouts.save_layout(
            "ws-unknown",
            HomeLayout(regions=[_region("r1", "goals", module="link-card-grid")]),
        )


def test_unsupported_representations_fail_closed() -> None:
    with pytest.raises(composition_modules.ModuleUnavailable, match="representation"):
        composition_modules.resolve_representation(
            composition_modules.resolve("goal-card"), "editor"
        )
    with pytest.raises(LayoutError, match="representation"):
        home_layouts.save_layout(
            "ws-rep",
            HomeLayout(
                regions=[_region("r1", "goals", module="goal-card", representation="dialog")]
            ),
        )


def test_expanded_and_inspector_representations_resolve_and_persist() -> None:
    """#2555 adds expanded and inspector widget modes alongside compact while
    keeping unsupported representations closed."""
    catalog = {m["module_id"]: m for m in composition_modules.list_modules()}
    for entry in catalog.values():
        assert entry["representations"] == ["compact", "expanded", "inspector"]

    scope = _home("ws-modes")
    home_layouts.save_composition(scope, HomeLayout())
    added = home_layouts.add_region(
        scope,
        module="goal-card",
        representation="expanded",
        resource_type="goal",
        resource_id="goal-42",
        instance_id="wi-mode-goal",
    )
    assert added.layout.regions[0].representation == "expanded"

    # Omitting representation in configure_region preserves the stored mode.
    updated_cfg = home_layouts.configure_region(
        scope,
        "wi-mode-goal",
        config={"show_runs": False},
        expected_revision=added.revision,
    )
    assert updated_cfg.layout.regions[0].representation == "expanded"
    assert updated_cfg.layout.regions[0].config == {"show_runs": False}

    # Explicit mode update transitions cleanly to inspector and back to compact.
    to_inspector = home_layouts.configure_region(
        scope,
        "wi-mode-goal",
        config={"show_runs": True},
        representation="inspector",
        expected_revision=updated_cfg.revision,
    )
    assert to_inspector.layout.regions[0].representation == "inspector"

    # Unsupported representations fail closed with LayoutError.
    with pytest.raises(LayoutError, match="representation"):
        home_layouts.configure_region(
            scope,
            "wi-mode-goal",
            config={"show_runs": True},
            representation="dialog",
            expected_revision=to_inspector.revision,
        )


def test_config_schemas_are_closed_and_display_shaped() -> None:
    """Every module's config refuses keys it does not declare — which is what
    keeps a URL, endpoint, method or header out of a widget: the closed
    schema has nowhere to put one, and the runtime never dispatches on config
    values."""
    hostile = [
        {"url": "http://attacker.example"},
        {"endpoint": "/v1/admin"},
        {"method": "DELETE"},
        {"headers": {"Authorization": "x"}},
        {"script": "return fetch('/v1/secret')"},
    ]
    for entry in composition_modules.list_modules():
        spec = composition_modules.resolve(entry["module_id"])
        for payload in hostile:
            with pytest.raises(composition_modules.ConfigInvalid):
                composition_modules.validate_config(spec, dict(payload))
        # And an unknown non-hostile key is refused the same way.
        with pytest.raises(composition_modules.ConfigInvalid):
            composition_modules.validate_config(spec, {"nonsense": True})


def test_config_values_are_bounded_and_normalized() -> None:
    spec = composition_modules.resolve("goal-list")
    assert composition_modules.validate_config(spec, None) == {"limit": 6, "only_active": False}
    assert composition_modules.validate_config(spec, {"limit": 20})["limit"] == 20
    for bad in ({"limit": 0}, {"limit": 21}, {"limit": "many"}):
        with pytest.raises(composition_modules.ConfigInvalid):
            composition_modules.validate_config(spec, bad)


def test_a_module_cannot_masquerade_in_another_section_or_bind_foreign_resources() -> None:
    spec = composition_modules.resolve("goal-card")
    with pytest.raises(composition_modules.ConfigInvalid, match="cannot bind"):
        composition_modules.validate_binding(spec, "run", "run-1")
    with pytest.raises(LayoutError, match="projects kind"):
        home_layouts.save_layout(
            "ws-kind",
            HomeLayout(regions=[_region("r1", "runs", module="goal-card")]),
        )


def test_a_non_object_config_payload_is_refused_not_coerced() -> None:
    """A config that is not an object is a refusal, never truthiness: a list
    or a string reaching the validator (a direct service caller; the HTTP
    bodies type the field already) must fail closed rather than iterate."""
    spec = composition_modules.resolve("goal-card")
    for payload in (["limit", 6], "limit=6", 6, None):
        if payload is None:
            # `None` means "defaults" and normalizes, by contract.
            assert composition_modules.validate_config(spec, payload) == {"show_runs": True}
            continue
        with pytest.raises(composition_modules.ConfigInvalid, match="must be an object"):
            composition_modules.validate_config(spec, payload)


def test_a_module_without_a_config_model_takes_no_configuration() -> None:
    """A spec that declares no config model refuses any payload and accepts
    an empty one — the closed schema shape `list_modules` advertises for it
    (`additionalProperties: false`, no properties)."""
    bare = composition_modules.ModuleSpec(
        module_id="bare-card",
        version="1.0.0",
        title="Bare",
        kind="goals",
        resource_types=frozenset({"goal"}),
        config_model=None,
    )
    assert composition_modules.validate_config(bare, {}) == {}
    assert composition_modules.validate_config(bare, None) == {}
    with pytest.raises(composition_modules.ConfigInvalid, match="takes no configuration"):
        composition_modules.validate_config(bare, {"limit": 3})


def test_a_half_bound_instance_is_refused() -> None:
    """`resource_type` and `resource_id` bind together: either alone is a
    refusal, not an unbound instance with a stray field."""
    spec = composition_modules.resolve("goal-card")
    with pytest.raises(composition_modules.ConfigInvalid, match="binds resource_type and"):
        composition_modules.validate_binding(spec, "goal", None)
    with pytest.raises(composition_modules.ConfigInvalid, match="binds resource_type and"):
        composition_modules.validate_binding(spec, None, "goal-1")
    # And a note — a module that binds nothing — carries neither.
    note = composition_modules.resolve("note")
    composition_modules.validate_binding(note, None, None)
    composition_modules.validate_binding(note, "none", None)


def test_an_unknown_kind_has_no_default_module() -> None:
    """The legacy kind-only shape resolves only for kinds a first-party
    module projects; anything else fails closed instead of guessing."""
    with pytest.raises(composition_modules.ModuleUnavailable, match="projects kind"):
        composition_modules.default_module_for_kind("mood-ring")


def test_the_project_scope_seam_fails_closed_without_an_engine(monkeypatch) -> None:
    """`project_scope_store_or_unavailable` answers None — not "projects are
    absent" — when the engine is still booting or its container has no scope
    store wired, so every composition route answers honestly unavailable
    (503) instead of 404ing real Projects during startup."""
    import services.engine as engine_module
    from services.maistro_projects_scope import project_scope_store_or_unavailable

    def _not_up() -> None:
        raise RuntimeError("the engine is not up (yet)")

    monkeypatch.setattr(engine_module, "get_engine", _not_up)
    assert project_scope_store_or_unavailable() is None

    class _EngineWithoutScopeStore:
        project_scope_store = None

    monkeypatch.setattr(engine_module, "get_engine", lambda: _EngineWithoutScopeStore())
    assert project_scope_store_or_unavailable() is None


# --- Typed widget instances ---------------------------------------------------


def test_add_mints_a_typed_instance_id_and_persists_module_identity() -> None:
    record = home_layouts.add_region(
        _home("ws-mint"),
        module="goal-card",
        config={"show_runs": False},
        resource_type="goal",
        resource_id="goal-1",
    )
    minted_id = record.layout.regions[-1].id
    region = record.layout.regions[-1]
    assert region.id.startswith(home_layouts.INSTANCE_ID_PREFIX)
    assert region.module == "goal-card"
    assert region.module_version == composition_modules.VERSION
    assert region.representation == "compact"
    assert region.config == {"show_runs": False}
    # The id is a presentation identity, not a resource identity.
    assert region.id != region.resource_id
    # And it read back from the durable row, not the write's payload: an
    # add into a never-saved host persists the visible default too, with
    # the new instance appended after it.
    stored_all = home_layouts.load("ws-mint").layout.regions
    stored = next(r for r in stored_all if r.id == minted_id)
    assert stored.module == "goal-card"
    assert [r.id for r in stored_all[:-1]] == [
        f"default-{kind}" for kind in ("goals", "backlog", "runs", "chat", "design", "attention")
    ]


def test_two_instances_of_one_module_bind_two_resources_with_two_configs() -> None:
    backlog_before = set(stores.backlog_items.keys())
    record = home_layouts.add_region(
        _home("ws-two"),
        module="goal-card",
        config={"show_runs": True},
        resource_type="goal",
        resource_id="goal-a",
    )
    record = home_layouts.add_region(
        _home("ws-two"),
        module="goal-card",
        config={"show_runs": False},
        resource_type="goal",
        resource_id="goal-b",
        expected_revision=record.revision,
    )
    cards = [r for r in record.layout.regions if r.module == "goal-card"]
    assert len(cards) == 2
    assert {r.resource_id for r in cards} == {"goal-a", "goal-b"}
    assert {r.config["show_runs"] for r in cards} == {True, False}
    assert cards[0].id != cards[1].id
    # Hosting two instances minted no domain rows: the canonical stores the
    # projections read are untouched by composition.
    assert set(stores.backlog_items.keys()) == backlog_before


def test_duplicate_instances_may_reference_one_canonical_resource() -> None:
    """Duplicate *view instances* over one canonical resource are the point of
    instance identity: same resource, two ids, two configs — no fork."""
    backlog_before = set(stores.backlog_items.keys())
    for config in ({"show_dependencies": True}, {"show_dependencies": False}):
        record = home_layouts.add_region(
            _home("ws-dup"),
            module="backlog-card",
            config=config,
            resource_type="backlog_item",
            resource_id="item-9",
        )
    cards = [r for r in record.layout.regions if r.module == "backlog-card"]
    assert len(cards) == 2
    assert {r.resource_id for r in cards} == {"item-9"}
    assert cards[0].id != cards[1].id
    assert set(stores.backlog_items.keys()) == backlog_before  # nothing was created


def test_add_refuses_out_of_contract_bindings_and_positions() -> None:
    with pytest.raises(LayoutError, match="cannot bind"):
        home_layouts.add_region(
            _home("ws-bind"),
            module="note",
            resource_type="goal",
            resource_id="g1",
        )
    home_layouts.save_composition(_home("ws-pos"), HomeLayout())  # explicitly emptied
    home_layouts.add_region(_home("ws-pos"), module="note", instance_id="first")
    home_layouts.add_region(_home("ws-pos"), module="note", instance_id="second")
    with pytest.raises(LayoutError, match="outside the layout"):
        home_layouts.add_region(_home("ws-pos"), module="note", position=99)
    with pytest.raises(LayoutError, match="duplicate region id"):
        home_layouts.add_region(_home("ws-pos"), module="note", instance_id="first")
    # An in-range position is an insert index, not a silent append: the new
    # instance takes that ordinal and the later instances shift down one.
    record = home_layouts.add_region(
        _home("ws-pos"), module="note", instance_id="inserted", position=1
    )
    assert [r.id for r in record.layout.regions] == ["first", "inserted", "second"]
    assert [r.position for r in record.layout.regions] == [0, 1, 2]


def test_add_into_a_full_composition_is_a_layout_refusal_not_a_validator_leak() -> None:
    """`MAX_REGIONS` is an ordinary capacity refusal: `add_region` checks the
    stored count before it constructs the layout, so the add routes' existing
    `LayoutError` handling answers the 422 contract instead of the model
    validator's `ValidationError` surfacing as a 500."""
    full = HomeLayout(regions=[_region(f"r{i}") for i in range(home_layouts.MAX_REGIONS)])
    home_layouts.save_composition(_home("ws-full"), full)
    stored = home_layouts.load_scope(_home("ws-full"))
    with pytest.raises(LayoutError, match="at most"):
        home_layouts.add_region(_home("ws-full"), module="note")
    assert home_layouts.load_scope(_home("ws-full")).revision == stored.revision


# --- The granular controls ----------------------------------------------------


def test_configure_validates_against_the_instances_module() -> None:
    record = home_layouts.add_region(_home("ws-cfg"), module="backlog-list")
    region = record.layout.regions[-1]
    record = home_layouts.configure_region(
        _home("ws-cfg"), region.id, config={"limit": 12, "only_blocked": True}
    )
    assert record.layout.regions[-1].config == {"limit": 12, "only_blocked": True}
    with pytest.raises(LayoutError, match="invalid config"):
        home_layouts.configure_region(_home("ws-cfg"), region.id, config={"limit": 99})
    with pytest.raises(LayoutError, match="no region"):
        home_layouts.configure_region(_home("ws-cfg"), "no-such-region", config={})


def test_configuring_a_legacy_row_resolves_and_persists_its_identity() -> None:
    """A row a pre-module build wrote (no identity fields) still configures:
    it resolves to its kind's default first, and the write persists that
    identity so the row ends up self-describing."""
    home_layouts._store()["ws-legacy-cfg"] = {
        "schema_version": 1,
        "revision": 4,
        "updated_at": datetime.now(UTC).isoformat(),
        "layout": {
            "regions": [
                {
                    "id": "old-region",
                    "kind": "attention",
                    "pinned": False,
                    "resource_type": "none",
                    "resource_id": None,
                    "position": 0,
                    "size": "1",
                    "reason": None,
                }
            ]
        },
    }
    stored = home_layouts.load("ws-legacy-cfg").layout.regions[0]
    assert stored.module is None
    record = home_layouts.configure_region(
        _home("ws-legacy-cfg"), "old-region", config={"limit": 3}
    )
    region = record.layout.regions[0]
    assert region.module == "attention-inbox"
    assert region.module_version == composition_modules.VERSION
    assert region.config == {"limit": 3}


def test_move_reorders_densely_and_remove_keeps_the_ordinal_tight() -> None:
    home_layouts.save_composition(_home("ws-ord"), HomeLayout())  # explicitly emptied
    home_layouts.add_region(_home("ws-ord"), module="note", instance_id="a")
    home_layouts.add_region(_home("ws-ord"), module="note", instance_id="b")
    home_layouts.add_region(_home("ws-ord"), module="note", instance_id="c")
    record = home_layouts.move_region(_home("ws-ord"), "c", position=0)
    assert [r.id for r in record.layout.regions] == ["c", "a", "b"]
    assert [r.position for r in record.layout.regions] == [0, 1, 2]
    record = home_layouts.remove_region(_home("ws-ord"), "a")
    assert [r.id for r in record.layout.regions] == ["c", "b"]
    assert [r.position for r in record.layout.regions] == [0, 1]
    with pytest.raises(LayoutError, match="outside the layout"):
        home_layouts.move_region(_home("ws-ord"), "b", position=7)
    with pytest.raises(LayoutError, match="no region"):
        home_layouts.remove_region(_home("ws-ord"), "a")


def test_resize_stays_in_the_closed_size_set() -> None:
    home_layouts.save_composition(_home("ws-size"), HomeLayout())  # explicitly emptied
    home_layouts.add_region(_home("ws-size"), module="note", instance_id="a")
    record = home_layouts.resize_region(_home("ws-size"), "a", size="2")
    assert record.layout.regions[0].size == "2"
    with pytest.raises(LayoutError, match="known size"):
        home_layouts.resize_region(_home("ws-size"), "a", size="9")


def test_every_control_is_revision_checked() -> None:
    """One revision contract for every control: a stale `expected_revision` is
    refused with the stored record, and the refused write changed nothing."""
    scope = _home("ws-race")
    record = home_layouts.add_region(scope, module="note", instance_id="a")
    stale = record.revision
    home_layouts.add_region(scope, module="note", instance_id="b")
    for op in (
        lambda: home_layouts.add_region(scope, module="note", expected_revision=stale),
        lambda: home_layouts.configure_region(scope, "a", config={}, expected_revision=stale),
        lambda: home_layouts.move_region(scope, "a", position=0, expected_revision=stale),
        lambda: home_layouts.resize_region(scope, "a", size="2", expected_revision=stale),
        lambda: home_layouts.remove_region(scope, "a", expected_revision=stale),
        lambda: home_layouts.set_region_pinned_scope(
            scope, "a", pinned=True, expected_revision=stale
        ),
    ):
        with pytest.raises(LayoutConflictError):
            op()


# --- The Agent boundary, on any host ------------------------------------------


def _pinned_project_layout() -> HomeLayout:
    return HomeLayout(
        regions=[
            HomeRegion(
                id="pinned-card",
                kind="goals",
                pinned=True,
                resource_type="goal",
                resource_id="goal-pinned",
                position=0,
                module="goal-card",
                module_version=composition_modules.VERSION,
                representation="compact",
                config={"show_runs": False},
            )
        ]
    )


def test_the_agent_cannot_move_resize_configure_remove_or_replace_a_pinned_instance() -> None:
    """Every way a compose payload could touch pinned space is the same
    refusal, and the pinned instance survives byte-for-byte."""
    scope = _project("ws-agent", "proj-agent")
    home_layouts.save_composition(scope, _pinned_project_layout())
    before = home_layouts.load_scope(scope)

    attempts: list[list[HomeRegion]] = [
        # Replace: same id, flipped pin and new position (a move).
        [
            HomeRegion(
                id="pinned-card",
                kind="goals",
                pinned=False,
                resource_type="goal",
                resource_id="goal-pinned",
                position=3,
            )
        ],
        # Re-add pinned space.
        [_region("sneaky", "goals", pinned=True)],
        # Edit by id: rewrite config and size under the pinned instance's id.
        [
            HomeRegion(
                id="pinned-card",
                kind="goals",
                size="2",
                position=0,
                module="goal-card",
                config={"show_runs": True},
            )
        ],
    ]
    for payload in attempts:
        with pytest.raises(PinnedRegionWriteError):
            home_layouts.compose_adaptive_scope(scope, payload)
        after = home_layouts.load_scope(scope)
        assert after.revision == before.revision
        assert after.layout == before.layout

    # Removal by omission: pinned regions are not the Agent's to drop.
    # This scope has pinned *and* unpinned space, so the compose is legal.
    scope = _project("ws-agent-mixed", "proj-agent-mixed")
    home_layouts.save_composition(
        scope,
        HomeLayout(
            regions=[
                HomeRegion(
                    id="pinned-card",
                    kind="goals",
                    pinned=True,
                    resource_type="goal",
                    resource_id="goal-pinned",
                    position=0,
                    module="goal-card",
                    module_version=composition_modules.VERSION,
                    representation="compact",
                    config={"show_runs": False},
                ),
                _region("users-region", "chat", pinned=False, position=1),
            ]
        ),
    )
    record = home_layouts.compose_adaptive_scope(
        scope, [_region("agent-region", "backlog", position=9)]
    )
    ids = {r.id for r in record.layout.regions}
    assert "pinned-card" in ids and "agent-region" in ids and "users-region" not in ids
    survivor = next(r for r in record.layout.regions if r.id == "pinned-card")
    assert survivor.pinned is True
    assert survivor.position == 0  # not displaced by the Agent's region
    assert survivor.config == {"show_runs": False}


def test_pin_100_percent_refuses_and_pin_none_invites_compose_on_projects() -> None:
    scope = _project("ws-pins", "proj-pins")
    home_layouts.save_composition(scope, _pinned_project_layout())
    with pytest.raises(PinnedRegionWriteError, match="no unpinned space"):
        home_layouts.compose_adaptive_scope(scope, [_region("agent-anything", "runs", position=9)])
    empty = CompositionScope(host="project", workspace_id="ws-empty", project_id="proj-e")
    home_layouts.save_composition(empty, HomeLayout())  # explicitly emptied
    with pytest.raises(PinnedRegionWriteError):
        home_layouts.compose_adaptive_scope(empty, [_region("agent-x", "runs", position=0)])

    open_scope = _project("ws-open", "proj-open")
    home_layouts.save_composition(
        open_scope, HomeLayout(regions=[_region("only", "goals", pinned=False)])
    )
    record = home_layouts.compose_adaptive_scope(
        open_scope, [_region("agent-free", "runs", position=0)]
    )
    # Pin 0%: the whole surface is the Agent's to compose — including which
    # unpinned regions survive (#1048's contract, unchanged per host).
    assert {r.id for r in record.layout.regions} == {"agent-free"}


# --- Project scopes and durability -------------------------------------------


def test_scope_shape_is_enforced() -> None:
    with pytest.raises(ValueError, match="names its canonical project"):
        CompositionScope(host="project", workspace_id="ws")
    with pytest.raises(ValueError, match="workspace-scoped"):
        CompositionScope(host="home", workspace_id="ws", project_id="p")
    assert _home("ws-x").durable_key() == "ws-x"
    assert _project("ws-x", "p1").durable_key() == "project:ws-x:p1"


def test_two_projects_hold_independent_compositions_in_the_same_store() -> None:
    """Two distinct Projects in one Workspace, one store: each composition is
    its own durable row, and neither leaks into the other or into Home."""
    ws = "ws-two-projects"
    alpha, beta = _project(ws, "proj-alpha"), _project(ws, "proj-beta")
    # Start each Project from an explicitly emptied composition so the
    # assertions read only the instances the test itself added.
    home_layouts.save_composition(alpha, HomeLayout())
    home_layouts.save_composition(beta, HomeLayout())
    home_layouts.add_region(alpha, module="goal-card", resource_type="goal", resource_id="goal-a")
    home_layouts.add_region(
        beta, module="backlog-card", resource_type="backlog_item", resource_id="i1"
    )
    home_layouts.add_region(_home(ws), module="note")

    alpha_ids = {r.module for r in home_layouts.effective_scope(alpha).layout.regions}
    beta_ids = {r.module for r in home_layouts.effective_scope(beta).layout.regions}
    home_modules = {r.module for r in home_layouts.effective_scope(_home(ws)).layout.regions}
    assert alpha_ids == {"goal-card"}
    assert beta_ids == {"backlog-card"}
    assert "note" in home_modules
    assert "goal-card" not in home_modules and "backlog-card" not in home_modules
    # And the rows are distinct keys of the one store.
    keys = set(home_layouts._store().keys())
    assert keys == {alpha.durable_key(), beta.durable_key(), ws}


def test_a_project_composition_survives_a_real_sqlite_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same bar as the #1048 layout: a real `State` on a real SQLite file,
    closed and reopened — a restart, not an assertion."""
    from services.model_store import JsonStore

    from maistro.state import PersistedStore, State

    db = tmp_path / "composition-state.db"
    scope = _project("ws-durable", "proj-durable")

    first = State(db_path=str(db))
    persisted = PersistedStore(first)
    persisted.initialize()
    before = JsonStore("home_layouts", persisted)
    before.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: before)

    home_layouts.add_region(
        scope,
        module="backlog-card",
        config={"show_dependencies": True},
        resource_type="backlog_item",
        resource_id="item-durable",
        pinned=True,
    )
    first.flush()
    first.close()

    second = State(db_path=str(db))
    reopened = PersistedStore(second)
    reopened.initialize()
    after = JsonStore("home_layouts", reopened)
    after.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: after)
    try:
        record = home_layouts.load_scope(scope)
    finally:
        second.close()

    assert record.revision == 1
    region = next(r for r in record.layout.regions if r.module == "backlog-card")
    assert region.pinned is True
    assert region.config == {"show_dependencies": True}
    assert region.resource_id == "item-durable"


# --- Legacy compatibility ------------------------------------------------------


def test_a_kind_only_payload_resolves_to_the_default_module_on_write() -> None:
    record = home_layouts.save_layout(
        "ws-kind-only",
        HomeLayout(
            regions=[_region("r1", "backlog", resource_type="backlog_item", resource_id="i2")]
        ),
    )
    region = record.layout.regions[0]
    assert region.module == "backlog-list"
    assert region.module_version == composition_modules.VERSION
    assert region.representation == "compact"
    # Two kind-only regions may still reference the same resource (#1048).
    record = home_layouts.save_layout(
        "ws-kind-shared",
        HomeLayout(
            regions=[
                _region("spotlight", "backlog", resource_type="backlog_item", resource_id="i9"),
                _region("queue", "backlog", resource_type="backlog_item", resource_id="i9"),
            ]
        ),
    )
    refs = {(r.resource_type, r.resource_id) for r in record.layout.regions}
    assert refs == {("backlog_item", "i9")}


def test_a_stored_pre_module_record_still_loads_and_composes() -> None:
    """A row written before this slice (no module fields) keeps loading, and
    the Agent may still compose over its unpinned space."""
    legacy = {
        "schema_version": 1,
        "revision": 2,
        "updated_at": datetime.now(UTC).isoformat(),
        "layout": {
            "regions": [
                {
                    "id": "old-goals",
                    "kind": "goals",
                    "pinned": False,
                    "resource_type": "none",
                    "resource_id": None,
                    "position": 0,
                    "size": "1",
                    "reason": None,
                }
            ]
        },
    }
    home_layouts._store()["ws-pre-module"] = legacy
    record = home_layouts.load("ws-pre-module")
    assert record.revision == 2
    assert record.layout.regions[0].module is None
    composed = home_layouts.compose_adaptive_scope(
        _home("ws-pre-module"), [_region("agent-new", "runs")]
    )
    # The unpinned space is the Agent's to compose — including dropping what
    # it replaces — so the payload's regions are what survives; the point
    # proven here is that a pre-module row never blocked composition.
    assert {r.id for r in composed.layout.regions} == {"agent-new"}
