"""Project composition (#2556) — the Agent's Project-widget authority.

The contract under test is the one the issue makes non-negotiable:

- composition is keyed by (Workspace, Project); one Project's layout,
  preferences and context never leak another Project's state;
- the Agent's compose path can write only unpinned space, pins are honored,
  revision conflicts are explicit and recoverable, and a payload naming an
  unknown module (a hostile or hallucinated one) is refused;
- module preferences (dismiss/more/less) are durable, attributed, and read
  back into the context the Agent composes from — with the why recorded;
- the chat tools are bound to the turn's Project context, never to a model
  argument, and re-authorize: a foreign Project fails closed;
- the durable layout survives a store close/reopen, so composition resumes
  after a restart.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from services import home_layouts, project_composition
from services.home_layouts import (
    HomeLayout,
    HomeRegion,
    LayoutConflictError,
    LayoutError,
    PinnedRegionWriteError,
)

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore


@pytest.fixture(autouse=True)
def _clean_stores():
    project_composition.reset_for_tests()
    yield
    project_composition.reset_for_tests()


@pytest.fixture()
def scoped_projects(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    """A canonical Workspace/Project pair wired under this process's authority.

    `project_composition._project_store()` resolves the Container's store
    first and the canonical fallback second; tests without a running engine
    get the fallback, so the pair is monkeypatched in exactly where the
    fallback looks.
    """
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    import services.workspace_authority as wa

    monkeypatch.setattr(wa, "_fallback_store", workspaces)
    return workspaces, projects


def _run(coro: Any) -> Any:
    """Await `coro` from sync or async test bodies.

    `asyncio.run` refuses a running loop, and pytest-asyncio's auto mode runs
    this file's async tests on one — so the helper detects the loop and, only
    then, evaluates the coroutine on a throwaway thread's loop. The in-memory
    canonical stores are plain dicts, so the detour is safe for tests; product
    code never does this.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def _workspace(
    owner: str,
    name: str,
    extra_members: dict[str, str] | None = None,
) -> str:
    """A Workspace through the Hive authority — presentation included.

    Authorization reads `visible_view`, which needs the canonical row *and*
    the Hive presentation; a bare `InMemoryWorkspaceStore.create` leaves the
    latter absent, so tests that mean to exercise authorization must create
    Workspaces the way the product does.
    """
    from services import workspace_authority as wa

    view = await wa.create_workspace(
        creator_user_id=owner,
        name=name,
        persona_template_id="pm_fleet",
        checklist=[],
        theme_id="dark",
        voice_tone_override=None,
    )
    workspace_id = view.id
    for user_id, role in (extra_members or {}).items():
        # `set_member` takes the Hive role vocabulary ("viewer"/"editor"/
        # "owner") and maps it onto the canonical roles itself.
        await wa.set_member(workspace_id, user_id=user_id, role=role)
    return workspace_id


def _root(projects: Any, workspace_id: str) -> str:
    return _run(projects.create_root(workspace_id)).project_id


def _child(projects: Any, workspace_id: str, parent: str, name: str = "child") -> str:
    return _run(
        projects.create(workspace_id=workspace_id, parent_project_id=parent, name=name)
    ).project_id


def _region(id: str, kind: str = "goals", **kw: Any) -> HomeRegion:
    return HomeRegion(id=id, kind=kind, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Scope: (Workspace, Project) keying, no cross-Project leakage
# ---------------------------------------------------------------------------


def test_two_projects_in_one_workspace_never_share_a_layout() -> None:
    ws = "ws-1"
    projects = InMemoryProjectScopeStore()
    a = _root(projects, ws)
    b = _child(projects, ws, a, "second")

    project_composition.save_layout(
        ws, a, HomeLayout(regions=[_region("a-goals", "goals", module="goal-tracker")])
    )
    project_composition.save_layout(
        ws, b, HomeLayout(regions=[_region("b-design", "design", module="creative-studio")])
    )

    assert [r.id for r in project_composition.load(ws, a).layout.regions] == ["a-goals"]
    assert [r.id for r in project_composition.load(ws, b).layout.regions] == ["b-design"]


def test_a_project_tab_starts_empty_and_a_read_persists_nothing() -> None:
    record = project_composition.effective("ws-2", "proj-2")
    assert record.revision == 0
    assert record.layout.regions == []
    assert project_composition.load("ws-2", "proj-2").revision == 0


def test_the_same_project_id_in_two_workspaces_is_two_compositions() -> None:
    """Project ids are globally unique in the canonical store, but the layout
    key still carries the Workspace: a stale or forged (ws, project) pair can
    never resolve into another Workspace's row."""
    projects = InMemoryProjectScopeStore()
    _root(projects, "ws-a")
    project_composition.save_layout("ws-a", "p", HomeLayout(regions=[_region("only-a")]))

    assert project_composition.load("ws-b", "p").layout.regions == []
    assert project_composition.load("ws-a", "p").layout.regions != []


# ---------------------------------------------------------------------------
# Revision conflicts: explicit and recoverable
# ---------------------------------------------------------------------------


def test_a_stale_revision_is_refused_with_the_stored_state_and_is_recoverable() -> None:
    ws, project = "ws-3", "proj-3"
    first = project_composition.save_layout(ws, project, HomeLayout(regions=[_region("r1")]))
    project_composition.save_layout(ws, project, HomeLayout(regions=[_region("r1b")]))
    with pytest.raises(LayoutConflictError) as excinfo:
        project_composition.save_layout(
            ws,
            project,
            HomeLayout(regions=[_region("r2")]),
            expected_revision=first.revision,  # stale: the store is at +1
        )
    stored = excinfo.value.stored
    assert stored.revision == first.revision + 1
    # Recovery: retry against the revision the conflict reported.
    recovered = project_composition.save_layout(
        ws,
        project,
        HomeLayout(regions=[_region("r2")]),
        expected_revision=stored.revision,
    )
    assert [r.id for r in recovered.layout.regions] == ["r2"]


def test_agent_compose_reports_the_moved_revision_instead_of_overwriting() -> None:
    ws, project = "ws-3", "proj-compose"
    project_composition.save_layout(ws, project, HomeLayout(regions=[_region("r1")]))
    with pytest.raises(LayoutConflictError) as excinfo:
        project_composition.compose_adaptive(
            ws, project, [_region("a1", "runs")], expected_revision=0
        )
    assert excinfo.value.stored.revision == 1


# ---------------------------------------------------------------------------
# Pinning: the Agent composes only unpinned space
# ---------------------------------------------------------------------------


def _partially_pinned(ws: str, project: str) -> None:
    project_composition.save_layout(
        ws,
        project,
        HomeLayout(
            regions=[
                _region("r-goals", "goals", pinned=True, module="goal-tracker", position=0),
                _region("r-backlog", "backlog", pinned=True, position=1),
                _region("r-runs", "runs", pinned=False, position=2),
            ]
        ),
    )


def test_compose_refuses_a_pinned_payload_before_touching_anything() -> None:
    ws, project = "ws-pin", "proj-pin"
    _partially_pinned(ws, project)
    before = project_composition.load(ws, project)
    with pytest.raises(PinnedRegionWriteError):
        project_composition.compose_adaptive(ws, project, [_region("new", pinned=True)])
    assert project_composition.load(ws, project) == before


def test_compose_refuses_a_payload_that_rewrites_stored_pinned_regions() -> None:
    ws, project = "ws-pin2", "proj-pin2"
    _partially_pinned(ws, project)
    with pytest.raises(PinnedRegionWriteError):
        project_composition.compose_adaptive(ws, project, [_region("r-goals", "goals")])


def test_compose_on_a_fully_pinned_project_is_refused() -> None:
    ws, project = "ws-pin3", "proj-pin3"
    project_composition.save_layout(
        ws,
        project,
        HomeLayout(regions=[_region("r-goals", "goals", pinned=True)]),
    )
    with pytest.raises(PinnedRegionWriteError):
        project_composition.compose_adaptive(ws, project, [_region("new", "runs")])


def test_compose_keeps_pinned_space_and_owns_the_unpinned_composition() -> None:
    ws, project = "ws-pin4", "proj-pin4"
    _partially_pinned(ws, project)
    record = project_composition.compose_adaptive(
        ws, project, [_region("a-lens", "attention", module="attention", position=0)]
    )
    by_id = {r.id: r for r in record.layout.regions}
    assert by_id["r-goals"].pinned is True
    assert by_id["r-backlog"].pinned is True
    # The unpinned region the user left is gone: the Agent owns that space.
    assert "r-runs" not in by_id
    assert by_id["a-lens"].module == "attention"


# ---------------------------------------------------------------------------
# Module manifest: unknown modules are refused; modules carry the widget
# ---------------------------------------------------------------------------


def test_an_unknown_module_is_refused_by_save_and_compose() -> None:
    ws, project = "ws-mod", "proj-mod"
    with pytest.raises(LayoutError):
        project_composition.save_layout(
            ws, project, HomeLayout(regions=[_region("r1", module="marketplace-pro")])
        )
    with pytest.raises(LayoutError):
        project_composition.compose_adaptive(
            ws, project, [_region("r2", module="self-updating-shell")]
        )


def test_the_manifest_is_bounded_and_first_party() -> None:
    """The modules the Agent can name are exactly the published ones, each
    bound to a region kind the composition vocabulary already validates."""
    assert set(project_composition.PROJECT_MODULES) == {
        "goal-tracker",
        "backlog-board",
        "approval-queue",
        "creative-studio",
        "run-lens",
        "conversation",
        "attention",
        "note",
    }
    for module in project_composition.PROJECT_MODULES.values():
        assert module["kind"] in home_layouts.REGION_KINDS
        assert module["representations"]
        assert module["description"]


# ---------------------------------------------------------------------------
# Durability: composition resumes after a restart
# ---------------------------------------------------------------------------


def test_a_saved_composition_survives_the_store_being_closed_and_reopened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The definition of done, run rather than asserted: a real `State` on a
    real SQLite file, closed and reopened. Against a fake, a restart proves
    nothing."""
    from services.model_store import JsonStore

    from maistro.state import PersistedStore, State

    db = tmp_path / "project-state.db"

    first = State(db_path=str(db))
    persisted = PersistedStore(first)
    persisted.initialize()
    before = JsonStore("project_layouts", persisted)
    before.initialize()
    monkeypatch.setattr(project_composition, "_store", lambda: before)

    saved = project_composition.save_layout(
        "ws-durable",
        "proj-durable",
        HomeLayout(regions=[_region("keep-me", "goals", module="goal-tracker", pinned=True)]),
    )
    assert saved.revision == 1
    first.flush()
    first.close()

    second = State(db_path=str(db))
    reopened = PersistedStore(second)
    reopened.initialize()
    after = JsonStore("project_layouts", reopened)
    after.initialize()
    monkeypatch.setattr(project_composition, "_store", lambda: after)
    try:
        record = project_composition.load("ws-durable", "proj-durable")
    finally:
        second.close()

    assert record.revision == 1
    regions = {r.id: r for r in record.layout.regions}
    assert regions["keep-me"].pinned is True
    assert regions["keep-me"].module == "goal-tracker"


# ---------------------------------------------------------------------------
# Module preferences: durable, attributed, per-Project
# ---------------------------------------------------------------------------


def test_preferences_validate_module_and_direction() -> None:
    with pytest.raises(project_composition.ModulePreferenceError):
        project_composition.record_module_preference("ws", "p", "crypto-widget", "more", actor="u")
    with pytest.raises(project_composition.ModulePreferenceError):
        project_composition.record_module_preference("ws", "p", "goal-tracker", "always", actor="u")


def test_preferences_are_per_project_and_count_repetitions() -> None:
    projects = InMemoryProjectScopeStore()
    _root(projects, "ws-pref")
    _root(projects, "ws-pref2")

    project_composition.record_module_preference(
        "ws-pref", "p1", "backlog-board", "less", actor="user-9", reason="not our workflow"
    )
    project_composition.record_module_preference(
        "ws-pref", "p1", "backlog-board", "less", actor="u"
    )
    project_composition.record_module_preference("ws-pref", "p2", "goal-tracker", "more", actor="u")

    p1 = project_composition.module_preferences("ws-pref", "p1")
    assert p1["backlog-board"]["preference"] == "less"
    assert p1["backlog-board"]["count"] == 2
    assert p1["backlog-board"]["reason"] == "not our workflow"
    assert p1["backlog-board"]["last_at"]
    # The other Project in the same Workspace is untouched.
    assert "goal-tracker" in project_composition.module_preferences("ws-pref", "p2")
    assert "backlog-board" not in project_composition.module_preferences("ws-pref", "p2")
    # Another Workspace is untouched.
    assert project_composition.module_preferences("ws-pref2", "p1") == {}


# ---------------------------------------------------------------------------
# Authorization: fail closed, no existence oracle
# ---------------------------------------------------------------------------


async def test_authorization_denies_strangers_missing_and_foreign_projects(
    scoped_projects: tuple[Any, Any],
) -> None:
    _workspaces, projects = scoped_projects
    ws = await _workspace("owner-1", "auth")
    root = _root(projects, ws)

    # Stranger: not a member of the Workspace at all.
    from services.workspace_authority import member_role

    assert await member_role("stranger", ws) is None
    with pytest.raises(project_composition.ProjectCompositionDenied):
        await project_composition.authorize_composition("stranger", ws, root)

    # Missing Project and foreign Project are the same denial.
    foreign_ws = await _workspace("owner-2", "auth-2")
    foreign_root = _root(projects, foreign_ws)
    for bad in ("proj-that-does-not-exist", foreign_root):
        with pytest.raises(project_composition.ProjectCompositionDenied):
            await project_composition.authorize_composition("owner-1", ws, bad)

    # A member who is only a viewer reads but cannot write.
    await _workspace("owner-3", "unused-viewer-ws")  # keep the store non-trivial
    member_ws = await _workspace("owner-4", "viewer-ws", extra_members={"viewer-1": "viewer"})
    member_root = _root(projects, member_ws)
    project, can_write = await project_composition.authorize_composition(
        "viewer-1", member_ws, member_root
    )
    assert project.project_id == member_root
    assert can_write is False


# ---------------------------------------------------------------------------
# The composition context: authorized Project state and nothing else
# ---------------------------------------------------------------------------


async def test_context_carries_this_project_only(scoped_projects: tuple[Any, Any]) -> None:
    _workspaces, projects = scoped_projects
    ws = await _workspace("owner-1", "ctx")
    root = _root(projects, ws)
    other = _child(projects, ws, root, "sibling")

    project_composition.save_layout(
        ws, root, HomeLayout(regions=[_region("root-goals", "goals", module="goal-tracker")])
    )
    project_composition.save_layout(
        ws, other, HomeLayout(regions=[_region("other-design", "design", pinned=True)])
    )
    project_composition.record_module_preference(ws, root, "goal-tracker", "more", actor="owner-1")

    context = await project_composition.composition_context("owner-1", ws, root)
    assert context.project_id == root
    assert context.is_root is True
    assert [r["id"] for r in context.regions] == ["root-goals"]
    assert context.preferences["goal-tracker"]["preference"] == "more"
    assert context.revision == 1
    # The manifest is present, so the Agent can choose what it can name.
    assert {m["module_id"] for m in context.modules} == set(project_composition.PROJECT_MODULES)
    # The sibling Project's layout and preferences are absent — not empty, absent.
    assert "other-design" not in {r["id"] for r in context.regions}
    assert "creative-studio" not in context.preferences


async def test_context_refuses_what_authorization_refuses(
    scoped_projects: tuple[Any, Any],
) -> None:
    _workspaces, projects = scoped_projects
    ws = await _workspace("owner-1", "ctx2")
    _root(projects, ws)
    with pytest.raises(project_composition.ProjectCompositionDenied):
        await project_composition.composition_context("stranger", ws, "nope")


# ---------------------------------------------------------------------------
# Chat tools: the turn's binding, never a model argument
# ---------------------------------------------------------------------------


@pytest.fixture()
async def bound_turn(
    monkeypatch: pytest.MonkeyPatch, scoped_projects: tuple[Any, Any]
) -> tuple[str, str]:
    from services import chat_completion

    _workspaces, projects = scoped_projects
    ws = await _workspace("owner-1", "tool")
    root = _root(projects, ws)
    monkeypatch.setattr(chat_completion, "_chat_workspace_id", chat_completion._chat_workspace_id)
    chat_completion._chat_workspace_id.set(ws)
    chat_completion._chat_project_id.set(root)
    return ws, root


async def test_tools_refuse_without_a_turn_binding(
    scoped_projects: tuple[Any, Any],
) -> None:
    from services import chat_completion

    chat_completion._chat_workspace_id.set(None)
    chat_completion._chat_project_id.set(None)
    context = await chat_completion._tool_project_composition_context({}, "owner-1", None)
    assert context["ok"] is False
    compose = await chat_completion._tool_compose_project_adaptive({"regions": []}, "owner-1", None)
    assert compose["composed"] is False
    # A model trying to aim the tool by argument gets the same refusal: the
    # args are unread by contract, and no binding means no composition.
    aimed = await chat_completion._tool_compose_project_adaptive(
        {"regions": [{"id": "x", "kind": "goals"}], "project_id": "victim", "workspace_id": "ws"},
        "owner-1",
        None,
    )
    assert aimed["composed"] is False


async def test_compose_tool_and_route_land_in_the_same_durable_row(
    bound_turn: tuple[str, str],
) -> None:
    ws, root = bound_turn
    from services import chat_completion

    result = await chat_completion._tool_compose_project_adaptive(
        {
            "regions": [
                {
                    "id": "goal-widget",
                    "kind": "goals",
                    "module": "goal-tracker",
                    "position": 0,
                    "reason": "three active Goals give it evidence",
                },
                {
                    "id": "approval-widget",
                    "kind": "runs",
                    "module": "approval-queue",
                    "position": 1,
                    "reason": "a Run is paused awaiting settlement",
                },
            ]
        },
        "owner-1",
        None,
    )
    assert result["composed"] is True
    assert result["project_id"] == root

    # Parity: the HTTP route's service sees exactly what the tool wrote.
    record = project_composition.load(ws, root)
    assert [r.id for r in record.layout.regions] == ["goal-widget", "approval-widget"]
    assert record.layout.regions[0].reason == "three active Goals give it evidence"


async def test_compose_tool_refuses_a_pinned_payload_and_reports_conflicts(
    bound_turn: tuple[str, str],
) -> None:
    from services import chat_completion

    ws, root = bound_turn
    project_composition.save_layout(
        ws, root, HomeLayout(regions=[_region("user-pin", "goals", pinned=True)])
    )
    pinned_attempt = await chat_completion._tool_compose_project_adaptive(
        {"regions": [{"id": "user-pin", "kind": "goals", "pinned": True}]}, "owner-1", None
    )
    assert pinned_attempt["composed"] is False
    assert "pinned" in pinned_attempt["error"]

    # A stale expected_revision is a recoverable refusal carrying the revision.
    conflict = await chat_completion._tool_compose_project_adaptive(
        {"regions": [{"id": "w", "kind": "runs"}], "expected_revision": 0}, "owner-1", None
    )
    assert conflict["composed"] is False
    assert conflict["revision"] == 1


async def test_context_tool_reports_the_composable_state(bound_turn: tuple[str, str]) -> None:
    _ws, root = bound_turn
    from services import chat_completion

    context = await chat_completion._tool_project_composition_context({}, "owner-1", None)
    assert context["ok"] is True
    assert context["project_id"] == root
    assert context["revision"] == 0
    assert {m["module_id"] for m in context["modules"]} == set(project_composition.PROJECT_MODULES)


async def test_preference_tool_records_through_the_canonical_service(
    bound_turn: tuple[str, str],
) -> None:
    ws, root = bound_turn
    from services import chat_completion

    result = await chat_completion._tool_record_project_module_preference(
        {"module": "backlog-board", "preference": "less", "reason": "team tracks work in Runs"},
        "owner-1",
        None,
    )
    assert result["recorded"] is True
    stored = project_composition.module_preferences(ws, root)
    assert stored["backlog-board"]["preference"] == "less"
    assert stored["backlog-board"]["reason"] == "team tracks work in Runs"

    bad = await chat_completion._tool_record_project_module_preference(
        {"module": "backlog-board", "preference": "ban"}, "owner-1", None
    )
    assert bad["recorded"] is False


async def test_tools_fail_closed_for_a_foreign_project(
    monkeypatch: pytest.MonkeyPatch, scoped_projects: tuple[Any, Any]
) -> None:
    """The turn binds a Project from another Workspace: the tool refuses with
    the same answer a missing Project gets, and writes nothing."""
    from services import chat_completion

    _workspaces, projects = scoped_projects
    ws_a = await _workspace("owner-1", "tool-a")
    _root(projects, ws_a)
    ws_b = await _workspace("owner-2", "tool-b")
    foreign = _root(projects, ws_b)

    chat_completion._chat_workspace_id.set(ws_a)
    chat_completion._chat_project_id.set(foreign)
    compose = await chat_completion._tool_compose_project_adaptive(
        {"regions": [{"id": "x", "kind": "goals"}]}, "owner-1", None
    )
    assert compose["composed"] is False
    assert compose["error"] == "project not found"


async def test_a_viewer_turn_cannot_compose(
    monkeypatch: pytest.MonkeyPatch, scoped_projects: tuple[Any, Any]
) -> None:
    from services import chat_completion

    _workspaces, projects = scoped_projects
    ws = await _workspace("owner-1", "viewer-ws-tool", extra_members={"viewer-2": "viewer"})
    root = _root(projects, ws)
    chat_completion._chat_workspace_id.set(ws)
    chat_completion._chat_project_id.set(root)
    result = await chat_completion._tool_compose_project_adaptive(
        {"regions": [{"id": "x", "kind": "goals"}]}, "viewer-2", None
    )
    assert result["composed"] is False
