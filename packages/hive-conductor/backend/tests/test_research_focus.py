"""Agent-composed Focus with expanded chat fallback for the Research Lab (#3098).

Covers the three acceptance criteria against the real layout service, routes
and chat tool:

- AC1 `compare_runs` opens a compatible chart in Focus carrying exactly the
  Run ids asked for; `plan_next_trial` opens the experiment planner; when no
  hosted widget is compatible (today's registry, or everything compatible
  dismissed) Focus falls back to the existing chat, which keeps its session
  and draft — a decision that writes nothing.
- AC2 A suggested widget lands through the one layout service
  (`home_layouts.place_adaptive_scope`) as a temporary adaptive panel the user
  can lock; the Agent cannot replace a locked or fixed panel (403), and a
  panel with unsaved edits is never displaced — a full rail answers with the
  switch choices, and naming an unlocked, unedited panel switches without
  discarding the edit.
- AC3 Resolving or applying Focus never creates a Run, never changes the
  context scope and never triggers an external effect: the intent is closed
  (no scope/pin/slot field), the scope is always the caller's, the engine is
  never consulted, and Run ids stay references. Unavailable widgets are
  refused by the layout service, and user override (lock, dismiss, replace,
  undo) is honoured.

Compatibility is derived from the hosted module registry, so the tests
register Research Lab-shaped widgets (`run-compare`, `experiment-planner`)
the way #3100 will: binding `run` and declaring the capability's config key
as an array in a closed config schema.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from main import app
from pydantic import BaseModel, ConfigDict, Field
from services import (
    chat_completion,
    chat_gate,
    composition_modules,
    home_layouts,
    project_composition,
)
from services import research_focus as rf
from services.composition_modules import ModuleSpec
from services.home_layouts import (
    AdaptiveSlotsFullError,
    CompositionScope,
    DirtyRegionConflictError,
    HomeLayout,
    HomeRegion,
    LayoutError,
    PinnedRegionWriteError,
)

pytestmark = pytest.mark.usefixtures("chat_run_spine")


class RunCompareConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_ids: list[str] = Field(min_length=2, max_length=8)
    metric: str = "score"


class ExperimentPlannerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_run_ids: list[str] = Field(default_factory=list, max_length=8)


class RunsOnlyConfig(BaseModel):
    """A Runs widget that cannot carry several Run ids — not a comparison."""

    model_config = ConfigDict(extra="forbid")

    limit: int = 6


COMPARE_CHART = ModuleSpec(
    module_id="run-compare",
    version="1.0.0",
    title="Run comparison",
    kind="runs",
    resource_types=frozenset({"run"}),
    config_model=RunCompareConfig,
)
PLANNER = ModuleSpec(
    module_id="experiment-planner",
    version="1.0.0",
    title="Experiment planner",
    kind="runs",
    resource_types=frozenset({"run"}),
    config_model=ExperimentPlannerConfig,
)
RUNS_ONLY = ModuleSpec(
    module_id="run-list",
    version="1.0.0",
    title="Runs",
    kind="runs",
    resource_types=frozenset({"run"}),
    config_model=RunsOnlyConfig,
)
LAB_WIDGETS = [RUNS_ONLY, COMPARE_CHART, PLANNER]


@pytest.fixture(autouse=True)
def _clean_state():
    for store in (home_layouts.layout_store, project_composition.preference_store):
        for key in list(store.keys()):
            store.pop(key, None)
    yield
    for store in (home_layouts.layout_store, project_composition.preference_store):
        for key in list(store.keys()):
            store.pop(key, None)


@pytest.fixture()
def lab_registry(monkeypatch: pytest.MonkeyPatch):
    """The Research Lab widgets as #3100 will register them, in the live table."""
    for spec in LAB_WIDGETS:
        monkeypatch.setitem(composition_modules._MODULES, spec.module_id, spec)
    yield
    for spec in (COMPARE_CHART, PLANNER):
        composition_modules._MODULES.pop(spec.module_id, None)


def _other_scope() -> CompositionScope:
    """A sibling view the Focus write must not touch (AC3: scope is the caller's)."""
    return _scope().model_copy(update={"view_id": "wv-other"})


def _scope() -> CompositionScope:
    return CompositionScope(
        host="project",
        workspace_id="ws-focus",
        project_id="proj-lab",
        view_id="wv-lab",
        owner_scope="personal",
        owner_id="admin",
    )


def _adaptive(region_id: str, *, pinned: bool = False, slot: int = 0) -> HomeRegion:
    return HomeRegion(
        id=region_id,
        kind="note",
        module="note",
        pinned=pinned,
        position=slot,
        slot_role="adaptive",
        adaptive_slot=slot,
        temporary=not pinned,
    )


def _seed(*regions: HomeRegion) -> None:
    home_layouts.save_layout(_scope().durable_key(), HomeLayout(regions=list(regions)))


# ---------------------------------------------------------------------------
# AC1 — resolution: compatible chart, planner, chat fallback
# ---------------------------------------------------------------------------


def test_compare_runs_opens_a_compatible_chart_with_the_run_ids() -> None:
    decision = rf.resolve_focus(
        rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b", "run-a"]),
        modules=LAB_WIDGETS,
    )
    assert decision.outcome == "widget"
    assert decision.module == "run-compare"
    assert decision.module_version == "1.0.0"
    assert decision.representation == "expanded"
    # Exactly the Runs asked for, deduplicated, in a typed closed config field.
    assert decision.config == {"run_ids": ["run-a", "run-b"], "metric": "score"}
    assert decision.resource_type == "run" and decision.resource_id == "run-a"
    assert decision.reason == "Compare the Runs you asked about"
    assert decision.candidates_considered == ["run-compare"]
    assert decision.fallback is None


def test_plan_next_trial_opens_the_planner_and_binds_nothing_without_runs() -> None:
    with_runs = rf.resolve_focus(
        rf.FocusIntent(kind="plan_next_trial", run_ids=["run-1"], reason="pick the next trial"),
        modules=LAB_WIDGETS,
    )
    assert with_runs.outcome == "widget"
    assert with_runs.module == "experiment-planner"
    assert with_runs.config == {"candidate_run_ids": ["run-1"]}
    assert with_runs.resource_id == "run-1"
    assert with_runs.reason == "pick the next trial"

    bare = rf.resolve_focus(rf.FocusIntent(kind="plan_next_trial"), modules=LAB_WIDGETS)
    assert bare.outcome == "widget"
    assert bare.config == {"candidate_run_ids": []}
    assert bare.resource_type == "none" and bare.resource_id is None


def test_no_compatible_widget_falls_back_to_chat_which_keeps_session_and_draft() -> None:
    # Today's hosted registry binds Runs but no widget declares a Run-id array.
    live = rf.resolve_focus(rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b"]))
    assert live.outcome == "chat"
    assert live.module is None and live.config == {}
    assert live.candidates_considered == []
    assert live.fallback == {
        "mode": "chat",
        "retain_session": True,
        "retain_draft": True,
        "reason": live.fallback["reason"],
    }
    # Compatibility is derived, not guessed from a title: a Runs list that
    # cannot carry several Run ids is not a comparison chart.
    assert rf.compatible_modules("compare_runs", modules=[RUNS_ONLY]) == []
    assert [m.module_id for m in rf.compatible_modules("plan_next_trial", modules=LAB_WIDGETS)] == [
        "experiment-planner"
    ]


def test_a_dismissed_widget_is_not_suggested_again() -> None:
    dismissed = {"run-compare": {"preference": "dismiss"}}
    decision = rf.resolve_focus(
        rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b"]),
        modules=LAB_WIDGETS,
        preferences=dismissed,
    )
    assert decision.outcome == "chat"
    assert decision.candidates_considered == ["run-compare"]
    assert decision.dismissed == ["run-compare"]
    # "more"/"less" are not dismissals.
    kept = rf.resolve_focus(
        rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b"]),
        modules=LAB_WIDGETS,
        preferences={"run-compare": {"preference": "less"}},
    )
    assert kept.outcome == "widget" and kept.module == "run-compare"


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"kind": "run_the_thing"}, "not a Focus exchange"),
        ({"kind": "compare_runs", "run_ids": ["only-one"]}, "needs at least 2 Run ids"),
        ({"kind": "compare_runs", "run_ids": ["a", "b"], "view_id": "wv-other"}, "Extra inputs"),
        ({"kind": "compare_runs", "run_ids": ["a", "b"], "pinned": True}, "Extra inputs"),
        ({"kind": "compare_runs", "run_ids": ["ws:run"]}, "without ':'"),
    ],
)
def test_intent_refuses_what_focus_cannot_answer(payload: dict[str, Any], message: str) -> None:
    # Shape refusals (pydantic) and exchange refusals (FocusIntentError) are
    # both ValueErrors raised before any layout is read; nothing is coerced.
    with pytest.raises(ValueError, match=message):
        rf.resolve_focus(rf.FocusIntent.model_validate(payload), modules=LAB_WIDGETS)


# ---------------------------------------------------------------------------
# AC2 — placement through the one layout service; locks, edits, switch
# ---------------------------------------------------------------------------


def test_apply_focus_places_a_temporary_adaptive_panel_without_starting_work(
    monkeypatch: pytest.MonkeyPatch, lab_registry: None
) -> None:
    # AC3: Focus takes no engine and starts no work. Any attempt to reach the
    # engine, create a Run or open an outbound client is a failure.
    import services.engine as engine

    def _boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("Focus must not start work or reach the engine")

    monkeypatch.setattr(engine, "get_engine", _boom)

    decision = rf.resolve_focus(
        rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b"]), modules=LAB_WIDGETS
    )
    outcome = rf.apply_focus(_scope(), decision, actor_id="admin", request_id="req-1")
    assert outcome.outcome == "widget"
    assert outcome.placement is not None and outcome.placement.outcome == "placed"
    region = outcome.placement.placed_region
    assert region is not None
    assert region.module == "run-compare"
    assert region.config == {"run_ids": ["run-a", "run-b"], "metric": "score"}
    assert region.resource_type == "run" and region.resource_id == "run-a"
    assert region.slot_role == "adaptive" and region.adaptive_slot == 0
    assert region.temporary is True and region.pinned is False
    assert outcome.placement.provenance["actorId"] == "admin"
    assert outcome.placement.undo is not None
    # The row landed in the caller's scope and nowhere else.
    stored = home_layouts.load_scope(_scope())
    assert stored.revision == 1 and [r.id for r in stored.layout.regions] == [region.id]
    assert _scope().durable_key() in home_layouts.layout_store
    assert home_layouts.load_scope(_other_scope()).revision == 0
    # A second identical compare focuses the open panel instead of duplicating it.
    again = rf.apply_focus(_scope(), decision)
    assert again.placement is not None and again.placement.outcome == "focused_existing"
    assert again.record.revision == 1


def test_chat_fallback_writes_nothing() -> None:
    _seed(_adaptive("user-note"))
    before = home_layouts.load_scope(_scope())
    decision = rf.resolve_focus(rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b"]))
    outcome = rf.apply_focus(_scope(), decision, replace_region_id="user-note")
    assert outcome.outcome == "chat" and outcome.placement is None
    assert outcome.record == before
    assert home_layouts.load_scope(_scope()).revision == before.revision == 1


def test_locked_panels_are_refused_and_an_edited_panel_is_offered_a_switch(
    lab_registry: None,
) -> None:
    _seed(_adaptive("locked", pinned=True, slot=0), _adaptive("editing", slot=1))
    decision = rf.resolve_focus(
        rf.FocusIntent(kind="compare_runs", run_ids=["run-a", "run-b"]), modules=LAB_WIDGETS
    )

    # Rail full (the browser reports the edit): the lock is not replaceable
    # and the edit is not silently discarded.
    with pytest.raises(AdaptiveSlotsFullError) as full:
        rf.apply_focus(_scope(), decision, dirty_region_ids={"editing"})
    assert full.value.replaceable == []
    assert full.value.dirty_blocked == ["editing"]
    assert full.value.locked_count == 1

    # The Agent cannot switch out the user's locked panel.
    with pytest.raises(PinnedRegionWriteError):
        rf.apply_focus(_scope(), decision, replace_region_id="locked")
    # ... nor displace the one being edited.
    with pytest.raises(DirtyRegionConflictError) as dirty:
        rf.apply_focus(
            _scope(), decision, replace_region_id="editing", dirty_region_ids={"editing"}
        )
    assert dirty.value.region_id == "editing"
    assert [r.id for r in home_layouts.load_scope(_scope()).layout.regions] == ["locked", "editing"]

    # The user finished the edit: the switch now happens, the lock untouched.
    switched = rf.apply_focus(_scope(), decision, replace_region_id="editing")
    assert switched.placement is not None and switched.placement.outcome == "replaced"
    regions = {r.id: r for r in switched.record.layout.regions}
    assert regions["locked"].pinned is True
    assert switched.placement.replaced_region is not None
    assert switched.placement.replaced_region.id == "editing"


def test_user_lock_then_blocks_the_agent_and_undo_restores_the_switch(lab_registry: None) -> None:
    decision = rf.resolve_focus(
        rf.FocusIntent(kind="plan_next_trial", run_ids=["run-1"]), modules=LAB_WIDGETS
    )
    placed = rf.apply_focus(_scope(), decision)
    region_id = placed.placement.placed_region.id  # type: ignore[union-attr]
    # User override: lock the suggestion; it is theirs now.
    locked = home_layouts.set_region_pinned_scope(_scope(), region_id, pinned=True)
    assert locked.layout.regions[0].pinned is True
    home_layouts.save_layout(
        _scope().durable_key(),
        HomeLayout(regions=[*locked.layout.regions, _adaptive("other", slot=1)]),
    )
    # The Agent's placement door cannot switch out the locked panel...
    with pytest.raises(PinnedRegionWriteError):
        home_layouts.place_adaptive_scope(_scope(), module="note", replace_region_id=region_id)
    # ...and undo of the original placement refuses after the user locked it.
    assert placed.placement is not None and placed.placement.undo is not None
    with pytest.raises(PinnedRegionWriteError):
        home_layouts.undo_adaptive_placement_scope(
            _scope(), undo_token=placed.placement.undo["token"]
        )


def test_an_unavailable_widget_in_a_decision_is_refused_by_the_layout_service() -> None:
    gone = rf.FocusDecision(
        kind="compare_runs",
        outcome="widget",
        reason="stale",
        run_ids=["run-a", "run-b"],
        module="run-compare",
        module_version="1.0.0",
        representation="expanded",
        config={"run_ids": ["run-a", "run-b"]},
        resource_type="run",
        resource_id="run-a",
    )
    with pytest.raises(LayoutError, match="not hosted"):
        rf.apply_focus(_scope(), gone)
    assert home_layouts.load_scope(_scope()).revision == 0


# ---------------------------------------------------------------------------
# Route + chat tool: the same door, fail closed
# ---------------------------------------------------------------------------


def _create_workspace(admin_client: TestClient, name: str) -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _create_project(workspace_id: str, name: str) -> str:
    from services.engine import get_engine

    store = get_engine().project_scope_store
    assert store is not None

    async def _make() -> str:
        root = await store.create_root(workspace_id)
        child = await store.create(
            workspace_id=workspace_id, parent_project_id=root.project_id, name=name
        )
        return child.project_id

    return asyncio.run(_make())


def _base(ws: str, project: str) -> str:
    return f"/v1/workspaces/{ws}/projects/{project}/composition/views/wv-overview"


def _intent_body(**extra: Any) -> dict[str, Any]:
    return {"intent": {"kind": "compare_runs", "run_ids": ["run-a", "run-b"]}, **extra}


def test_focus_route_fail_closed_authorization(
    admin_client: TestClient, authed_client: TestClient, lab_registry: None
) -> None:
    ws = _create_workspace(admin_client, "Focus auth WS")
    other = _create_workspace(admin_client, "Focus foreign WS")
    project = _create_project(ws, "Lab")
    foreign = _create_project(other, "Foreign lab")
    base = _base(ws, project)
    assert admin_client.get(base).status_code == 200

    assert TestClient(app).post(f"{base}/focus", json=_intent_body()).status_code == 401
    assert authed_client.post(f"{base}/focus", json=_intent_body()).status_code == 404
    assert admin_client.post(f"{_base(ws, foreign)}/focus", json=_intent_body()).status_code == 404
    admin_client.post(f"/v1/workspaces/{ws}/members", json={"user_id": "user", "role": "viewer"})
    assert authed_client.post(f"{base}/focus", json=_intent_body()).status_code == 403
    # Unknown view -> the same explicit recovery the other view routes give.
    missing = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project}/composition/views/wv-nope/focus",
        json=_intent_body(),
    )
    assert (
        missing.status_code == 404
        and missing.json()["detail"]["recovery"] == "select_available_view"
    )
    # An intent Focus cannot answer is 422, not a silent chat fallback.
    bad = admin_client.post(
        f"{base}/focus", json={"intent": {"kind": "compare_runs", "run_ids": ["one"]}}
    )
    assert bad.status_code == 422 and "needs at least 2" in bad.json()["detail"]
    aimed = admin_client.post(
        f"{base}/focus", json={"intent": {"kind": "plan_next_trial", "project_id": "victim"}}
    )
    assert aimed.status_code == 422


def test_focus_route_places_the_chart_and_falls_back_to_chat(
    admin_client: TestClient, lab_registry: None
) -> None:
    ws = _create_workspace(admin_client, "Focus route WS")
    project = _create_project(ws, "Lab")
    base = _base(ws, project)
    assert admin_client.get(base).status_code == 200

    placed = admin_client.post(f"{base}/focus", json=_intent_body(expectedRevision=0))
    assert placed.status_code == 200, placed.text
    body = placed.json()
    assert body["ok"] is True and body["outcome"] == "widget"
    assert body["focus"]["module"] == "run-compare"
    assert body["placedRegion"]["config"] == {"run_ids": ["run-a", "run-b"], "metric": "score"}
    assert body["placedRegion"]["resource_id"] == "run-a"
    assert body["placedRegion"]["slot_role"] == "adaptive"
    assert body["placedRegion"]["temporary"] is True
    assert body["revision"] == 1 and body["undo"]["token"]

    # The user dismisses the chart: the next compare falls back to chat, the
    # existing layout untouched, the session/draft retained by contract.
    admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project}/composition/preferences",
        json={"module": "run-compare", "preference": "dismiss"},
    )
    planner = admin_client.post(
        f"{base}/focus", json={"intent": {"kind": "plan_next_trial"}, "expectedRevision": 1}
    )
    assert planner.status_code == 200, planner.text
    assert planner.json()["outcome"] == "widget"
    assert planner.json()["focus"]["module"] == "experiment-planner"
    dismissed = admin_client.post(
        f"{base}/focus", json={"intent": {"kind": "compare_runs", "run_ids": ["x", "y"]}}
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["outcome"] == "chat"
    assert dismissed.json()["focus"]["fallback"]["retain_draft"] is True
    assert dismissed.json()["placedRegion"] is None
    assert dismissed.json()["revision"] == 2

    # A stale revision is the layout service's own recoverable 409.
    stale = admin_client.post(
        f"{base}/focus", json={"intent": {"kind": "plan_next_trial"}, "expectedRevision": 0}
    )
    assert stale.status_code == 409 and stale.json()["detail"]["revision"] == 2


def test_focus_route_offers_a_switch_instead_of_discarding_an_edit(
    admin_client: TestClient, lab_registry: None
) -> None:
    ws = _create_workspace(admin_client, "Focus switch WS")
    project = _create_project(ws, "Lab")
    base = _base(ws, project)
    admin_client.get(base)
    for slot in (0, 1):
        r = admin_client.post(
            f"{base}/adaptive/place",
            json={"module": "note", "config": {"text": f"panel {slot}"}, "forceNewSlot": True},
        )
        assert r.status_code == 200, r.text
    full = admin_client.post(f"{base}/focus", json={"intent": {"kind": "plan_next_trial"}})
    assert full.status_code == 409
    detail = full.json()["detail"]
    assert detail["code"] == "adaptive_slots_full"
    assert detail["choices"] == ["replace", "new_view", "cancel"]
    replaceable = [c["id"] for c in detail["replaceable"]]
    assert len(replaceable) == 2
    # The user is editing the first panel: a switch must not discard it.
    editing = replaceable[0]
    dirty = admin_client.post(
        f"{base}/focus",
        json={
            "intent": {"kind": "plan_next_trial"},
            "replaceRegionId": editing,
            "dirtyRegionIds": [editing],
        },
    )
    assert dirty.status_code == 409 and dirty.json()["detail"]["code"] == "dirty_region_conflict"
    switched = admin_client.post(
        f"{base}/focus",
        json={"intent": {"kind": "plan_next_trial"}, "replaceRegionId": replaceable[1]},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["outcome"] == "widget"
    ids = {r["id"] for r in switched.json()["regions"]}
    assert editing in ids and switched.json()["replacedRegion"]["id"] == replaceable[1]


@pytest.fixture()
def bound_turn(monkeypatch: pytest.MonkeyPatch, admin_client: TestClient, lab_registry: None):
    ws = _create_workspace(admin_client, "Focus tool WS")
    project = _create_project(ws, "Lab")
    scope = home_layouts.CompositionScope(
        host="project",
        workspace_id=ws,
        project_id=project,
        view_id="wv-overview",
        owner_scope="personal",
        owner_id="admin",
    )
    chat_completion._chat_workspace_id.set(ws)
    chat_completion._chat_project_id.set(project)
    chat_completion._chat_view_id.set("wv-overview")
    yield ws, project, scope
    chat_completion._chat_workspace_id.set(None)
    chat_completion._chat_project_id.set(None)
    chat_completion._chat_view_id.set(None)


async def test_focus_tool_requires_the_turn_binding_and_ignores_aimed_args(
    bound_turn,
) -> None:
    ws, _project, _scope = bound_turn
    chat_completion._chat_workspace_id.set(None)
    chat_completion._chat_project_id.set(None)
    chat_completion._chat_view_id.set(None)
    unbound = await chat_completion._tool_research_focus(
        {"kind": "compare_runs", "run_ids": ["a", "b"]}, "admin", None
    )
    assert unbound == {
        "focused": False,
        "error": "no authorized Project context for this turn; Project composition is Project-scoped",
    }
    # A model aiming the tool by argument is not honoured: no binding, no Focus.
    aimed = await chat_completion._tool_research_focus(
        {"kind": "plan_next_trial", "workspace_id": ws, "project_id": _project}, "admin", None
    )
    assert aimed["focused"] is False
    chat_completion._chat_workspace_id.set(ws)
    chat_completion._chat_project_id.set(_project)
    chat_completion._chat_view_id.set(None)
    no_view = await chat_completion._tool_research_focus({"kind": "plan_next_trial"}, "admin", None)
    assert no_view["focused"] is False and "no worksurface view" in no_view["error"]
    # A view the user does not own is refused exactly as the route refuses it.
    chat_completion._chat_view_id.set("wv-foreign")
    foreign = await chat_completion._tool_research_focus({"kind": "plan_next_trial"}, "admin", None)
    assert foreign == {"focused": False, "error": "view not found"}


async def test_focus_tool_and_route_land_in_the_same_row(bound_turn) -> None:
    ws, project, scope = bound_turn
    # A model aiming the tool by argument is refused loudly, not redirected.
    aimed = await chat_completion._tool_research_focus(
        {"kind": "compare_runs", "run_ids": ["a", "b"], "view_id": "wv-other"}, "admin", None
    )
    assert aimed["focused"] is False and "intent rejected" in aimed["error"]

    result = await chat_completion._tool_research_focus(
        {"kind": "compare_runs", "run_ids": ["run-a", "run-b"], "reason": "compare the two trials"},
        "admin",
        None,
    )
    assert result["focused"] is True
    assert result["outcome"] == "widget" and result["focus"]["module"] == "run-compare"
    assert result["placedRegion"]["config"]["run_ids"] == ["run-a", "run-b"]
    assert result["project_id"] == project and result["view_id"] == "wv-overview"
    stored = home_layouts.load_scope(scope)
    assert stored.revision == 1
    assert stored.layout.regions[0].config == {"run_ids": ["run-a", "run-b"], "metric": "score"}
    # The route sees exactly the row the tool wrote.
    client = TestClient(app)
    client.post("/v1/auth/login", json={"username": "testadmin", "password": "adminpass"})
    seen = client.get(f"/v1/workspaces/{ws}/projects/{project}/composition/views/wv-overview")
    assert seen.status_code == 200
    assert [r["id"] for r in seen.json()["regions"]] == [stored.layout.regions[0].id]

    # A refused switch comes back with the layout service's own answer.
    locked = home_layouts.set_region_pinned_scope(scope, stored.layout.regions[0].id, pinned=True)
    home_layouts.save_layout(
        scope.durable_key(),
        HomeLayout(regions=[*locked.layout.regions, _adaptive("other", slot=1)]),
    )
    full = await chat_completion._tool_research_focus({"kind": "plan_next_trial"}, "admin", None)
    assert full["focused"] is False and full["code"] == "adaptive_slots_full"
    assert full["locked_count"] == 1 and [c["id"] for c in full["replaceable"]] == ["other"]
    refused = await chat_completion._tool_research_focus(
        {"kind": "plan_next_trial", "replace_region_id": stored.layout.regions[0].id},
        "admin",
        None,
    )
    assert refused["focused"] is False and "locked" in refused["error"]


def test_focus_tool_is_a_mutating_effect_at_the_dispatch_gate() -> None:
    assert chat_gate.tool_effect("research_focus") == chat_gate.TOOL_EFFECT_MUTATE
    refused = chat_gate.gate_tool_dispatch("research_focus", "user-1")
    assert refused is not None and refused.reason == "approval_required"
    assert [
        t["function"]["name"]
        for t in chat_completion.PM_TOOLS
        if t["function"]["name"] == "research_focus"
    ]
    schema = next(t for t in chat_completion.PM_TOOLS if t["function"]["name"] == "research_focus")
    props = schema["function"]["parameters"]["properties"]
    assert set(props) == {"kind", "run_ids", "goal_id", "reason", "replace_region_id"}
    assert "pinned" not in props and "workspace_id" not in props and "view_id" not in props


def test_view_hint_is_read_from_the_turn_and_shaped_only() -> None:
    from models.schemas import ChatCompletionRequest

    def req(**extra: Any) -> ChatCompletionRequest:
        return ChatCompletionRequest(
            model="m", messages=[{"role": "user", "content": "hi"}], **extra
        )

    assert chat_completion._request_view_id(req(view_id=" wv-a ")) == "wv-a"
    assert (
        chat_completion._request_view_id(
            req(worksurface_context={"view_id": "wv-b", "selection_refs": ["run:1"]})
        )
        == "wv-b"
    )
    assert chat_completion._request_view_id(req(view_id="ws:evil")) is None
    assert chat_completion._request_view_id(req(view_id="x" * 65)) is None
    assert chat_completion._request_view_id(req()) is None
