"""Workspace Home layout service (#1048) — durability, revisions, authority split.

The contract under test is the one the issue makes non-negotiable:

- the layout is keyed by the canonical Workspace, is durable, and a write
  that did not land is not a success (same bar as the dashboard's #340);
- saves are revision-checked, so two editors cannot silently overwrite;
- the Agent's compose path can write only unpinned space — a user who pins
  any region, up to 100% of Home, has removed it from the Agent's reach;
- a region is a presentation instance holding a *reference*; saving never
  mints, copies or forks the referenced resource identity.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import stores
from services import home_layouts
from services.home_layouts import (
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


def _pinned_record(workspace: str = "ws-a") -> HomeLayout:
    """Two pinned regions plus the one unpinned region the user left the
    Agent — i.e. pin 'some', not 100%."""
    return HomeLayout(
        regions=[
            _region("r-goals", "goals", pinned=True, position=0),
            _region("r-backlog", "backlog", pinned=True, position=1),
            _region("r-runs", "runs", pinned=False, position=2),
        ]
    )


# --- Workspace scoping -------------------------------------------------------


def test_layouts_are_keyed_per_workspace_not_per_principal() -> None:
    """Two Workspaces never share a Home layout: the key is the Workspace id."""
    home_layouts.save_layout("ws-a", HomeLayout(regions=[_region("only-a")]))
    home_layouts.save_layout("ws-b", HomeLayout(regions=[_region("only-b")]))

    assert [r.id for r in home_layouts.load("ws-a").layout.regions] == ["only-a"]
    assert [r.id for r in home_layouts.load("ws-b").layout.regions] == ["only-b"]


def test_effective_defaults_to_unpinned_and_is_not_persisted_by_a_read() -> None:
    """A Workspace that never saved is offered the default (nothing pinned) —
    offered, not written: a GET must not fabricate durable state."""
    record = home_layouts.effective("ws-default")
    assert record.revision == 0
    assert record.layout.regions
    assert all(r.pinned is False for r in record.layout.regions)
    assert home_layouts.load("ws-default").revision == 0


def test_the_default_layout_references_kinds_not_resources() -> None:
    """The default composes section kinds; it does not invent resource ids."""
    for region in home_layouts.default_layout().regions:
        assert region.resource_type == "none"
        assert region.resource_id is None


# --- Durability --------------------------------------------------------------


# No `ac` marker: this is issue-level acceptance (#1048), not a SPEC-NNN
# criterion; the durability claim is the test itself.
def test_a_saved_layout_survives_the_store_being_closed_and_reopened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The definition of done, run rather than asserted: a real `State` on a
    real SQLite file, closed and reopened. Against a fake, a restart proves
    nothing."""
    from services.model_store import JsonStore

    from maistro.state import PersistedStore, State

    db = tmp_path / "home-state.db"

    first = State(db_path=str(db))
    persisted = PersistedStore(first)
    persisted.initialize()
    before = JsonStore("home_layouts", persisted)
    before.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: before)

    saved = home_layouts.save_layout(
        "ws-durable", HomeLayout(regions=[_region("keep-me", "backlog", pinned=True)])
    )
    assert saved.revision == 1
    first.flush()
    first.close()

    second = State(db_path=str(db))
    reopened = PersistedStore(second)
    reopened.initialize()
    after = JsonStore("home_layouts", reopened)
    after.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: after)
    try:
        record = home_layouts.load("ws-durable")
    finally:
        second.close()

    assert record.revision == 1
    regions = {r.id: r for r in record.layout.regions}
    assert regions["keep-me"].pinned is True
    assert regions["keep-me"].kind == "backlog"


def test_the_home_stores_are_service_owned_but_registered_for_persistence() -> None:
    """Durable Home state lives beside the only code that writes it, but it
    must still be reachable by the central persistence wiring: a `JsonStore`
    that `configure_persistence` never reaches is a dict, and a store the
    retirement ledger cannot see being written is exactly the leak #1046
    freezes out (#1048, #334 precedent).
    """
    from services import home_layouts, home_projections

    assert home_layouts.layout_store in stores._all_json_stores
    assert home_projections.dismissal_store in stores._all_json_stores
    # And the names are gone from `stores` itself, so the ledger's
    # every-store scan has nothing unledgered to demand a row for.
    assert not hasattr(stores, "home_layouts")
    assert not hasattr(stores, "home_adaptive_dismissals")


def test_a_second_registration_is_a_no_op_and_late_registration_wires_persistence() -> None:
    """`register_json_store` is the one seam: idempotent, and after
    `configure_persistence` it wires and initializes immediately — a store
    registered late must not silently miss the configured backend."""
    from services.model_store import JsonStore

    late = stores.register_json_store(JsonStore("home_layouts_test_late"))
    try:
        assert late in stores._all_json_stores
        assert stores.register_json_store(late) is late
        assert stores._all_json_stores.count(late) == 1

        backend = _RefusingStore()
        stores.configure_persistence(backend)
        assert late._persisted is backend
    finally:
        stores._all_json_stores.remove(late)
        stores.configure_persistence(None)


class _RefusingStore:
    """Every write raises. A read-only filesystem, a full disk, a lost pool."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def __setitem__(self, key: str, value: Any) -> None:
        raise OSError("no writable backing store")


def test_a_write_that_did_not_land_raises_not_answers_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(home_layouts, "_store", lambda: _RefusingStore())
    from services.home_layouts import LayoutPersistenceError

    with pytest.raises(LayoutPersistenceError):
        home_layouts.save_layout("ws-full", HomeLayout(regions=[_region("r1")]))


# --- Revisions ---------------------------------------------------------------


def test_a_stale_revision_is_refused_and_names_the_stored_one() -> None:
    home_layouts.save_layout("ws-rev", HomeLayout(regions=[_region("r1")]))
    home_layouts.save_layout("ws-rev", HomeLayout(regions=[_region("r1"), _region("r2")]))

    with pytest.raises(LayoutConflictError) as excinfo:
        home_layouts.save_layout(
            "ws-rev",
            HomeLayout(regions=[_region("r3")]),
            expected_revision=1,
        )
    assert excinfo.value.stored.revision == 2


def test_absent_revision_is_last_write_wins_like_the_dashboard() -> None:
    home_layouts.save_layout("ws-lww", HomeLayout(regions=[_region("r1")]))
    record = home_layouts.save_layout("ws-lww", HomeLayout(regions=[_region("r2")]))
    assert record.revision == 2
    assert [r.id for r in record.layout.regions] == ["r2"]


# --- Region shape ------------------------------------------------------------


def test_duplicate_region_ids_are_refused() -> None:
    with pytest.raises(Exception, match="duplicate region id"):
        HomeLayout(regions=[_region("dup"), _region("dup")])


def test_two_regions_may_reference_the_same_resource() -> None:
    """Two presentation instances over one canonical item: a projection, not
    a fork. Saving it must not mint a second resource identity."""
    layout = HomeLayout(
        regions=[
            _region("spotlight", "backlog", resource_type="backlog_item", resource_id="item-9"),
            _region("queue", "backlog", resource_type="backlog_item", resource_id="item-9"),
        ]
    )
    record = home_layouts.save_layout("ws-shared", layout)
    refs = {(r.resource_type, r.resource_id) for r in record.layout.regions}
    assert refs == {("backlog_item", "item-9")}


def test_an_unknown_resource_type_is_refused() -> None:
    with pytest.raises(Exception, match="canonical reference type"):
        HomeLayout(regions=[_region("bad", resource_type="bookmark", resource_id="b1")])


# --- The authority split ------------------------------------------------------


def test_the_agent_may_fill_unpinned_space_and_pinned_space_survives() -> None:
    home_layouts.save_layout("ws-compose", _pinned_record())

    record = home_layouts.compose_adaptive(
        "ws-compose",
        [
            _region(
                "agent-lens",
                "backlog",
                position=9,
                reason="blocked item in this Workspace's backlog",
            )
        ],
    )

    regions = {r.id: r for r in record.layout.regions}
    # Pinned regions survived byte-for-byte.
    assert regions["r-goals"].pinned is True
    assert regions["r-goals"].position == 0
    assert regions["r-backlog"].pinned is True
    # The Agent's region is unpinned, present, and carries its reason.
    assert regions["agent-lens"].pinned is False
    assert regions["agent-lens"].reason == "blocked item in this Workspace's backlog"
    # The unpinned r-runs was the Agent's to drop: composition includes removal.


@pytest.mark.parametrize(
    "payload",
    [
        # Pinning a new region.
        [_region("sneaky", "goals", pinned=True)],
        # Re-using a pinned region's id to rewrite it (flip, move, re-reason).
        [_region("r-goals", "goals", pinned=False, position=5)],
    ],
)
def test_a_compose_payload_touching_pinned_space_is_refused(payload: list[HomeRegion]) -> None:
    home_layouts.save_layout("ws-guard", _pinned_record())
    before = home_layouts.load("ws-guard")

    with pytest.raises(PinnedRegionWriteError):
        home_layouts.compose_adaptive("ws-guard", payload)

    after = home_layouts.load("ws-guard")
    assert after.revision == before.revision
    assert after.layout == before.layout


def test_a_compose_never_moves_a_pinned_position() -> None:
    """A pinned region *behind* unpinned ones keeps its stored position.

    Re-ranking the combined list would drag it toward 0 as the Agent drops or
    fills the unpinned space ahead of it — but the pinned position is the
    user's, not the Agent's to renumber: only the adaptive regions re-rank,
    into the slots the pinned positions leave free.
    """
    home_layouts.save_layout(
        "ws-pinned-pos",
        HomeLayout(
            regions=[
                _region("r-runs", "runs", pinned=False, position=0),
                _region("r-lens", "backlog", pinned=False, position=1),
                _region("r-goals", "goals", pinned=True, position=2),
            ]
        ),
    )

    # Composing into the unpinned space keeps the payload's own visual order
    # and leaves the pinned region exactly where the user put it.
    record = home_layouts.compose_adaptive(
        "ws-pinned-pos",
        [
            _region("agent-second", "backlog", position=9, reason="test pick"),
            _region("agent-first", "runs", position=0, reason="test pick"),
        ],
    )
    assert [(r.id, r.position) for r in record.layout.regions] == [
        ("agent-first", 0),
        ("agent-second", 1),
        ("r-goals", 2),
    ]

    # An empty compose then drops the unpinned space and still must not drag
    # the pinned region toward the front.
    record = home_layouts.compose_adaptive("ws-pinned-pos", [])
    assert [(r.id, r.position) for r in record.layout.regions] == [("r-goals", 2)]


def test_pinning_100_percent_leaves_the_agent_nothing_to_compose() -> None:
    home_layouts.save_layout(
        "ws-full-pin",
        HomeLayout(regions=[_region("r-goals", "goals", pinned=True, position=0)]),
    )

    with pytest.raises(PinnedRegionWriteError):
        home_layouts.compose_adaptive(
            "ws-full-pin", [_region("agent-anything", "runs", position=9)]
        )
    # The refuse-anything is per-region: an empty compose is a legal no-op
    # over pinned space, and changes nothing.
    record = home_layouts.compose_adaptive("ws-full-pin", [])
    assert [r.id for r in record.layout.regions] == ["r-goals"]
    assert record.layout.regions[0].pinned is True


def test_pinning_zero_percent_gives_the_agent_the_whole_surface() -> None:
    home_layouts.save_layout(
        "ws-no-pin",
        HomeLayout(regions=[_region("r-goals", "goals", pinned=False, position=0)]),
    )
    record = home_layouts.compose_adaptive(
        "ws-no-pin", [_region("agent-takeover", "runs", position=9, reason="test pick")]
    )
    ids = {r.id for r in record.layout.regions}
    # The unpinned region was the Agent's to drop: composition includes removal.
    assert ids == {"agent-takeover"}


def test_set_region_pinned_is_presentation_only_and_reaches_an_unsaved_default() -> None:
    """Pinning into a Workspace that never saved persists the default with the
    one pin applied — not an empty layout that would silently drop the rest."""
    record = home_layouts.set_region_pinned("ws-first-pin", "default-goals", pinned=True)
    assert record.revision == 1
    regions = {r.id: r for r in record.layout.regions}
    assert regions["default-goals"].pinned is True
    assert len(record.layout.regions) == len(home_layouts.default_layout().regions)

    stored = home_layouts.load("ws-first-pin")
    assert stored.revision == 1


def test_unpinning_hands_the_region_back_to_the_agent() -> None:
    home_layouts.save_layout("ws-unpin", _pinned_record())
    record = home_layouts.set_region_pinned("ws-unpin", "r-goals", pinned=False)
    regions = {r.id: r for r in record.layout.regions}
    assert regions["r-goals"].pinned is False
    # With r-goals unpinned there is unpinned space again, so the Agent may
    # now rewrite it (and own the composition of the rest).
    home_layouts.compose_adaptive(
        "ws-unpin", [_region("r-goals", "goals", position=4, reason="test pick")]
    )


def test_an_explicitly_emptied_home_leaves_the_agent_nothing_too() -> None:
    """A user who saved an empty layout said 'Home shows nothing': a non-empty
    compose would grow their fixed composition, so it is refused."""
    home_layouts.save_layout("ws-emptied", HomeLayout(regions=[]))
    with pytest.raises(PinnedRegionWriteError, match="no unpinned space"):
        home_layouts.compose_adaptive("ws-emptied", [_region("agent-lens", "runs")])


def test_unknown_region_ids_cannot_be_pinned() -> None:
    home_layouts.save_layout("ws-missing", HomeLayout(regions=[_region("r1")]))
    from services.home_layouts import LayoutError

    with pytest.raises(LayoutError, match="no region"):
        home_layouts.set_region_pinned("ws-missing", "ghost", pinned=True)


# --- Dismissals are a preference, scoped per Workspace -----------------------


def test_dismissals_count_and_are_workspace_scoped() -> None:
    from services import home_projections

    first = home_projections.record_dismissal("ws-d1", "goal", "g1", actor="user")
    assert first["count"] == 1
    second = home_projections.record_dismissal("ws-d1", "goal", "g1", actor="user")
    assert second["count"] == 2

    # Another Workspace's Home is untouched by this dismissal.
    assert home_projections.dismissal_counts("ws-d2") == {}
    assert home_projections.dismissal_counts("ws-d1") == {"goal:g1": 2}


def test_dismissal_refuses_an_empty_identity() -> None:
    from services import home_projections

    with pytest.raises(ValueError):
        home_projections.record_dismissal("ws-x", "goal", "", actor="user")


# --- Region and layout shape rejections ---------------------------------------


def test_a_region_id_that_is_not_a_presentation_instance_id_is_refused() -> None:
    with pytest.raises(Exception, match="presentation-instance id"):
        HomeRegion(id="bad id!", kind="goals")


def test_an_oversized_resource_id_is_refused() -> None:
    with pytest.raises(Exception, match="resource_id"):
        HomeRegion(id="r-long", kind="goals", resource_id="x" * 257)


def test_a_layout_over_the_region_ceiling_is_refused() -> None:
    with pytest.raises(Exception, match="at most"):
        HomeLayout(regions=[HomeRegion(id=f"r{i}", kind="goals") for i in range(49)])


def test_a_note_region_references_no_resource_and_a_typed_region_names_one() -> None:
    """The resource-pair contract: a freeform note carries no canonical
    reference, and a live region that names a type must name the resource it
    references. Both refusals are the service's own `LayoutError`, so every
    caller (route, tool) answers 422/`composed: False`, never a 500."""
    from services.home_layouts import LayoutError

    with pytest.raises(LayoutError, match="note region references no canonical resource"):
        home_layouts.save_layout(
            "ws-shape",
            HomeLayout(
                regions=[
                    HomeRegion(id="r-note", kind="note", resource_type="goal", resource_id="g1")
                ]
            ),
        )
    with pytest.raises(LayoutError, match="without a resource_id"):
        home_layouts.save_layout(
            "ws-shape",
            HomeLayout(regions=[HomeRegion(id="r-typed", kind="goals", resource_type="goal")]),
        )


def test_the_read_back_confirms_the_durable_row_not_a_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A backend that answers a different revision than the one just written is
    a persistence failure: the write is only as landed as what the durable row
    says when it is read back — not what the dict in front of it holds."""
    from services.home_layouts import LayoutPersistenceError

    home_layouts.save_layout("ws-readback", HomeLayout(regions=[_region("r1")]))

    class _LyingBackend:
        def get_raw(self, store_name: str, key: str) -> str:
            return json.dumps(
                {
                    "schema_version": home_layouts.SCHEMA_VERSION,
                    "revision": 99,
                    "updated_at": datetime.now(UTC).isoformat(),
                    "layout": {"regions": []},
                }
            )

    monkeypatch.setattr(home_layouts, "_backend", lambda store: _LyingBackend())
    with pytest.raises(LayoutPersistenceError, match="read back at revision 99"):
        home_layouts.save_layout("ws-readback", HomeLayout(regions=[_region("r2")]))


def test_an_unreadable_durable_row_degrades_to_not_saved() -> None:
    """A row a future build wrote (or a past build corrupted) reads as revision
    0 — 'not saved yet' — rather than bricking Home with a parse error."""
    from services.home_layouts import _from_document

    assert _from_document(None, "ws-doc").revision == 0
    garbage = _from_document("{not json", "ws-doc")
    assert garbage.revision == 0
    assert garbage.layout.regions == []


def test_pin_and_compose_refuse_a_stale_revision() -> None:
    """Both single-shot writes carry the same revision contract a full save
    does: a caller who saw revision N cannot silently write over N+1."""
    ws = "ws-stale"
    home_layouts.save_layout(ws, _pinned_record(workspace=ws))
    assert home_layouts.load(ws).revision == 1

    with pytest.raises(LayoutConflictError) as pin_conflict:
        home_layouts.set_region_pinned(ws, "r-goals", pinned=False, expected_revision=0)
    assert pin_conflict.value.stored.revision == 1

    with pytest.raises(LayoutConflictError) as compose_conflict:
        home_layouts.compose_adaptive(ws, [_region("agent-1", "runs")], expected_revision=0)
    assert compose_conflict.value.stored.revision == 1


def test_a_store_registered_after_persistence_is_wired_and_initialized_immediately() -> None:
    """`register_json_store` after `configure_persistence`: the store is wired
    and initialized on the spot, so a service added mid-deployment does not
    silently miss the configured backend and lose its durability."""
    from services.model_store import JsonStore

    class _Backend:
        def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
            return [("seed-key", json.dumps({"seeded": True}))]

    backend = _Backend()
    stores.configure_persistence(backend)
    try:
        late = stores.register_json_store(JsonStore("home_layouts_test_late_wired"))
        assert late._persisted is backend
        # initialize() ran against the backend: the seeded row is loaded.
        assert late["seed-key"] == {"seeded": True}
    finally:
        stores._all_json_stores.remove(late)
        stores.configure_persistence(None)


# --- Agent picks carry a reason and an honest mark ----------------------------


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_a_compose_region_without_a_reason_refuses_the_whole_compose(reason: Any) -> None:
    """Every Agent pick says why it is there. One reason-less region refuses
    the whole payload and nothing is written — no half-applied compose."""
    home_layouts.save_layout("ws-why", _pinned_record())
    with pytest.raises(LayoutError, match="non-empty reason") as refused:
        home_layouts.compose_adaptive(
            "ws-why",
            [
                _region("agent-ok", "runs", position=0, reason="a run failed here"),
                _region("agent-mute", "backlog", position=1, reason=reason),
            ],
        )
    assert "agent-mute" in str(refused.value)
    assert "agent-ok" not in str(refused.value)
    assert home_layouts.load("ws-why").revision == 1


def test_composed_regions_are_marked_agent_and_keep_their_reason() -> None:
    home_layouts.save_layout("ws-mark", _pinned_record())
    record = home_layouts.compose_adaptive(
        "ws-mark",
        [_region("agent-lens", "backlog", position=9, reason="blocked item in the backlog")],
    )
    by_id = {r.id: r for r in record.layout.regions}
    assert by_id["agent-lens"].origin == "agent"
    assert by_id["agent-lens"].reason == "blocked item in the backlog"
    # The user's pinned regions are not Agent picks and gain no mark.
    assert by_id["r-goals"].origin is None
    assert by_id["r-backlog"].origin is None


def test_seeded_defaults_are_not_agent_picks_and_need_no_reason() -> None:
    record = home_layouts.effective("ws-seeded")
    assert all(r.origin is None and r.reason is None for r in record.layout.regions)
    # A user pin persists the seeded default unmarked, still reason-less.
    pinned = home_layouts.set_region_pinned("ws-seeded", "default-goals", pinned=True)
    assert all(r.origin is None for r in pinned.layout.regions)


def test_a_user_save_cannot_mint_an_agent_pick() -> None:
    """The mark is the Agent's alone: a PUT claiming `origin="agent"` on a region
    the Agent never placed is stored unmarked."""
    record = home_layouts.save_layout(
        "ws-forge",
        HomeLayout(regions=[_region("mine", "runs", origin="agent", reason="I say so")]),
    )
    (region,) = record.layout.regions
    assert region.origin is None
    assert region.reason == "I say so"  # the user's own note survives, unlabelled


def test_user_edits_keep_the_agent_mark_until_the_binding_changes() -> None:
    """Moving, resizing or pinning the Agent's pick keeps it the Agent's pick —
    with the Agent's reason, even when a round-tripping client drops it. Re-
    binding it to other content drops the mark: the reason no longer applies."""
    home_layouts.save_layout(
        "ws-keep", HomeLayout(regions=[_region("r-goals", "goals", pinned=False)])
    )
    home_layouts.compose_adaptive(
        "ws-keep",
        [
            _region(
                "agent-run",
                "runs",
                position=0,
                resource_type="run",
                resource_id="run-1",
                reason="this run failed",
            ),
            _region("agent-goals", "goals", position=1, reason="goals moved today"),
        ],
    )
    scope = home_layouts.CompositionScope(host="home", workspace_id="ws-keep")
    home_layouts.resize_region(scope, "agent-run", size="2")
    home_layouts.move_region(scope, "agent-run", position=1)
    pinned = home_layouts.set_region_pinned("ws-keep", "agent-run", pinned=True)
    run = next(r for r in pinned.layout.regions if r.id == "agent-run")
    assert (run.origin, run.reason, run.pinned, run.size) == ("agent", "this run failed", True, "2")

    # A full save that drops the reason keeps the Agent's; one that re-binds
    # the region to another run drops the mark.
    regions = [r.model_copy() for r in pinned.layout.regions]
    for r in regions:
        r.reason = None
        if r.id == "agent-goals":
            r.resource_type, r.resource_id = "goal", "g-other"
    saved = home_layouts.save_layout("ws-keep", HomeLayout(regions=regions))
    by_id = {r.id: r for r in saved.layout.regions}
    assert by_id["agent-run"].origin == "agent"
    assert by_id["agent-run"].reason == "this run failed"
    assert by_id["agent-goals"].origin is None
    assert by_id["agent-goals"].reason is None
