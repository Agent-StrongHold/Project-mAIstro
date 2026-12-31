"""Schedules stay inside one Workspace and recheck authority on every firing (#3344).

`ScheduleRunAdmitter` used to resolve `graph_template_id` by id alone, so a
schedule in one Workspace could instantiate another Workspace's template.
The fire tick also kept going after the actor lost membership or was demoted.
These tests pin the four acceptance criteria: Workspace isolation, shared
read-only templates, a per-firing recheck of membership, role, project access
and budget, and a visible pause when that access is gone.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.container import _schedule_agent_budget_check
from maistro.graph.definitions import GraphTemplate, Node
from maistro.graph.seeds.shared import bundled_shared_template, ensure_bundled_seed
from maistro.graph.templates import GraphTemplateConflict, InMemoryGraphTemplateStore
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.store import InMemoryRunStore
from maistro.scheduling.admission import ManualFireRefused, ScheduleRunAdmitter
from maistro.scheduling.authority import (
    ScheduleAccessPaused,
    require_schedule_firing,
    schedule_actor_user_id,
)
from maistro.scheduling.model import Schedule
from maistro.scheduling.store import InMemoryScheduleStore
from maistro.workspaces.agent_delegation.identity import AgentId
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore

NOON = datetime(2026, 8, 21, 12, 0, tzinfo=UTC)
TEMPLATE_ID = "daily-status"
ACTOR = "alice"


def _template(
    *,
    workspace_id: str,
    template_id: str = TEMPLATE_ID,
    shared: bool = False,
    node_name: str = "a",
) -> GraphTemplate:
    return GraphTemplate(
        template_id=template_id,
        workspace_id=workspace_id,
        version=1,
        name="daily status",
        shared=shared,
        nodes=[Node(node_id="n1", node_type="agent", name=node_name)],
    )


async def _harness(*, actor_role: WorkspaceRole = WorkspaceRole.CONTRIBUTOR):
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    await workspaces.create(
        creator_user_id="owner",
        name="One",
        workspace_id="w1",
        initial_memberships={ACTOR: actor_role},
    )
    await workspaces.create(
        creator_user_id="other-owner",
        name="Two",
        workspace_id="w2",
    )
    root = await projects.root_for_workspace("w1")
    project = await projects.create(
        workspace_id="w1", parent_project_id=root.project_id, name="Scheduled"
    )
    foreign_root = await projects.root_for_workspace("w2")
    foreign = await projects.create(
        workspace_id="w2", parent_project_id=foreign_root.project_id, name="Foreign"
    )
    runs = InMemoryRunStore(project_store=projects)
    templates = InMemoryGraphTemplateStore()
    await templates.put(_template(workspace_id="w1"))
    schedules = InMemoryScheduleStore()
    admitter = ScheduleRunAdmitter(
        runs,
        templates,
        schedules,
        workspace_store=workspaces,
        project_store=projects,
    )
    return admitter, runs, templates, schedules, workspaces, projects, project, foreign


async def _schedule(schedules, project_id: str, **overrides: object) -> Schedule:
    defaults: dict[str, object] = {
        "workspace_id": "w1",
        "project_id": project_id,
        "name": "hourly",
        "cron": "0 * * * *",
        "graph_template_id": TEMPLATE_ID,
        "actor_principal_id": ACTOR,
        "created_at": NOON - timedelta(days=30),
        "last_fired_at": NOON - timedelta(hours=1),
    }
    return await schedules.put(Schedule(**{**defaults, **overrides}))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_schedule_cannot_fire_another_workspaces_template() -> None:
    admitter, _runs, templates, schedules, *_rest, project, _foreign = await _harness()
    await templates.put(_template(workspace_id="w2", template_id="foreign-template"))
    schedule = await _schedule(schedules, project.project_id, graph_template_id="foreign-template")

    result = await admitter.admit_due(schedule, now=NOON)

    assert result.run_ids == ()
    stored = await schedules.get(schedule.schedule_id)
    assert stored is not None
    assert stored.enabled is False
    assert stored.pause_reason
    assert "Workspace" in stored.pause_reason


@pytest.mark.asyncio
async def test_a_manual_fire_cannot_use_another_workspaces_template() -> None:
    admitter, _runs, templates, schedules, *_rest, project, _foreign = await _harness()
    await templates.put(_template(workspace_id="w2", template_id="foreign-template"))
    schedule = await _schedule(schedules, project.project_id, graph_template_id="foreign-template")

    with pytest.raises(ManualFireRefused, match="Workspace"):
        await admitter.admit_due(schedule, now=NOON, manual=True, fire_id="manual-1")

    stored = await schedules.get(schedule.schedule_id)
    assert stored is not None
    assert stored.enabled is False
    assert stored.pause_reason


@pytest.mark.asyncio
async def test_a_shared_template_fires_in_every_workspace() -> None:
    admitter, runs, templates, schedules, *_rest, project, _foreign = await _harness()
    await templates.put(_template(workspace_id="w2", template_id="builtin-status", shared=True))
    schedule = await _schedule(schedules, project.project_id, graph_template_id="builtin-status")

    result = await admitter.admit_due(schedule, now=NOON)

    assert len(result.run_ids) == 1
    run = await runs.get_run(result.run_ids[0])
    assert run is not None
    listed = await templates.list_for_workspace("w1")
    assert any(item.template_id == "builtin-status" and item.shared for item in listed)


@pytest.mark.asyncio
async def test_a_shared_template_is_read_only() -> None:
    templates = InMemoryGraphTemplateStore()
    await templates.put(_template(workspace_id="w1", template_id="builtin-status", shared=True))

    with pytest.raises(GraphTemplateConflict, match="read-only"):
        await templates.put(
            _template(
                workspace_id="w1",
                template_id="builtin-status",
                shared=True,
                node_name="edited",
            )
        )
    with pytest.raises(GraphTemplateConflict, match="read-only"):
        await templates.put(
            GraphTemplate(
                template_id="builtin-status",
                workspace_id="w1",
                version=2,
                name="daily status",
                shared=True,
                nodes=[Node(node_id="n1", node_type="agent", name="edited")],
            )
        )
    with pytest.raises(GraphTemplateConflict, match="read-only"):
        await templates.set_lifecycle("builtin-status", 1, "retired")


@pytest.mark.asyncio
async def test_lost_membership_pauses_the_schedule_with_a_reason() -> None:
    (
        admitter,
        _runs,
        _templates,
        schedules,
        workspaces,
        _projects,
        project,
        _foreign,
    ) = await _harness()
    schedule = await _schedule(schedules, project.project_id)
    first = await admitter.admit_due(schedule, now=NOON)
    assert len(first.run_ids) == 1

    await workspaces.remove_membership("w1", user_id=ACTOR)
    later = await schedules.get(schedule.schedule_id)
    assert later is not None
    result = await admitter.admit_due(later, now=NOON + timedelta(hours=1))

    assert result.run_ids == ()
    paused = await schedules.get(schedule.schedule_id)
    assert paused is not None
    assert paused.enabled is False
    assert paused.pause_reason
    assert "membership" in paused.pause_reason.lower()


@pytest.mark.asyncio
async def test_a_demoted_member_cannot_keep_firing() -> None:
    (
        admitter,
        _runs,
        _templates,
        schedules,
        workspaces,
        _projects,
        project,
        _foreign,
    ) = await _harness()
    schedule = await _schedule(schedules, project.project_id)
    await workspaces.set_membership("w1", user_id=ACTOR, role=WorkspaceRole.MEMBER)
    result = await admitter.admit_due(schedule, now=NOON)

    assert result.run_ids == ()
    paused = await schedules.get(schedule.schedule_id)
    assert paused is not None
    assert paused.enabled is False
    assert paused.pause_reason
    assert "role" in paused.pause_reason.lower()


@pytest.mark.asyncio
async def test_a_schedule_cannot_fire_into_another_workspaces_project() -> None:
    (
        admitter,
        _runs,
        _templates,
        schedules,
        _workspaces,
        _projects,
        _project,
        foreign,
    ) = await _harness()
    schedule = await _schedule(schedules, foreign.project_id)
    result = await admitter.admit_due(schedule, now=NOON)

    assert result.run_ids == ()
    paused = await schedules.get(schedule.schedule_id)
    assert paused is not None
    assert paused.enabled is False
    assert paused.pause_reason
    assert "project" in paused.pause_reason.lower()


@pytest.mark.asyncio
async def test_an_exhausted_budget_pauses_the_schedule() -> None:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    await workspaces.create(
        creator_user_id="owner",
        name="One",
        workspace_id="w1",
        initial_memberships={ACTOR: WorkspaceRole.CONTRIBUTOR},
    )
    root = await projects.root_for_workspace("w1")
    project = await projects.create(
        workspace_id="w1", parent_project_id=root.project_id, name="Scheduled"
    )
    runs = InMemoryRunStore(project_store=projects)
    templates = InMemoryGraphTemplateStore()
    await templates.put(_template(workspace_id="w1"))
    schedules = InMemoryScheduleStore()

    async def budget_exhausted(schedule: Schedule) -> str | None:
        del schedule
        return "budget exhausted"

    admitter = ScheduleRunAdmitter(
        runs,
        templates,
        schedules,
        workspace_store=workspaces,
        project_store=projects,
        budget_check=budget_exhausted,
    )
    schedule = await _schedule(schedules, project.project_id)
    result = await admitter.admit_due(schedule, now=NOON)

    assert result.run_ids == ()
    paused = await schedules.get(schedule.schedule_id)
    assert paused is not None
    assert paused.enabled is False
    assert paused.pause_reason == "budget exhausted"


@pytest.mark.asyncio
async def test_a_contributor_still_fires_a_workspace_template() -> None:
    (
        admitter,
        runs,
        _templates,
        schedules,
        _workspaces,
        _projects,
        project,
        _foreign,
    ) = await _harness()
    schedule = await _schedule(schedules, project.project_id)
    result = await admitter.admit_due(schedule, now=NOON)

    assert len(result.run_ids) == 1
    run = await runs.get_run(result.run_ids[0])
    assert run is not None
    stored = await schedules.get(schedule.schedule_id)
    assert stored is not None
    assert stored.enabled is True
    assert stored.pause_reason is None


@pytest.mark.asyncio
async def test_a_definition_refresh_keeps_the_pause_reason_until_reenabled() -> None:
    (
        admitter,
        _runs,
        _templates,
        schedules,
        workspaces,
        _projects,
        project,
        _foreign,
    ) = await _harness()
    schedule = await _schedule(schedules, project.project_id)
    await workspaces.set_membership("w1", user_id=ACTOR, role=WorkspaceRole.MEMBER)
    await admitter.admit_due(schedule, now=NOON)
    paused = await schedules.get(schedule.schedule_id)
    assert paused is not None and paused.pause_reason

    refreshed = await schedules.put(
        paused.model_copy(update={"name": "renamed", "pause_reason": None})
    )
    assert refreshed.enabled is False
    assert refreshed.pause_reason == paused.pause_reason

    reenabled = await schedules.put(refreshed.model_copy(update={"enabled": True}))
    assert reenabled.enabled is True
    assert reenabled.pause_reason is None


def test_schedule_actor_user_id_reads_people_agents_and_blank_actors() -> None:
    agent = str(AgentId.mint("alice", "w1", "task"))
    assert schedule_actor_user_id(None) is None
    assert schedule_actor_user_id("  ") is None
    assert schedule_actor_user_id("workspace-agent:w1") is None
    assert schedule_actor_user_id(agent) == "alice"
    assert schedule_actor_user_id("maistro-agent:broken") == "maistro-agent:broken"
    assert schedule_actor_user_id("alice") == "alice"


@pytest.mark.asyncio
async def test_a_shared_template_accepts_an_identical_reregistration() -> None:
    templates = InMemoryGraphTemplateStore()
    original = _template(workspace_id="w1", template_id="builtin-status", shared=True)
    await templates.put(original)
    again = await templates.put(original)
    assert again.content_hash == original.content_hash
    await templates.put(_template(workspace_id="w1", template_id="daily-status", shared=False))
    with pytest.raises(GraphTemplateConflict, match="read-only"):
        await templates.put(
            GraphTemplate(
                template_id="daily-status",
                workspace_id="w1",
                version=1,
                name="daily status",
                shared=True,
                nodes=[Node(node_id="n1", node_type="agent", name="a")],
            )
        )


@pytest.mark.asyncio
async def test_firing_rechecks_workspace_agent_actor_and_missing_project() -> None:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    await workspaces.create(creator_user_id="owner", name="One", workspace_id="w1")
    root = await projects.root_for_workspace("w1")
    template = _template(workspace_id="w1")
    foreign_agent = Schedule(
        workspace_id="w1",
        project_id=root.project_id,
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id="workspace-agent:w2",
    )
    with pytest.raises(ScheduleAccessPaused, match="another Workspace"):
        await require_schedule_firing(
            foreign_agent,
            template,
            workspace_store=workspaces,
            project_store=projects,
            budget_check=None,
        )

    missing_workspace = Schedule(
        workspace_id="gone",
        project_id=root.project_id,
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id="workspace-agent:gone",
    )
    with pytest.raises(ScheduleAccessPaused, match="no longer exists"):
        await require_schedule_firing(
            missing_workspace,
            _template(workspace_id="gone"),
            workspace_store=workspaces,
            project_store=None,
            budget_check=None,
        )

    no_actor = Schedule(
        workspace_id="w1",
        project_id=root.project_id,
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id=None,
    )
    with pytest.raises(ScheduleAccessPaused, match="no actor"):
        await require_schedule_firing(
            no_actor,
            template,
            workspace_store=workspaces,
            project_store=None,
            budget_check=None,
        )

    class _MissingProject:
        async def get(self, project_id: str, *, principal_id: str | None) -> None:
            del project_id, principal_id
            return None

    missing_project = Schedule(
        workspace_id="w1",
        project_id="missing",
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id="owner",
    )
    with pytest.raises(ScheduleAccessPaused, match="project access lost"):
        await require_schedule_firing(
            missing_project,
            template,
            workspace_store=None,
            project_store=_MissingProject(),  # type: ignore[arg-type]
            budget_check=None,
        )

    same_workspace_agent = Schedule(
        workspace_id="w1",
        project_id=root.project_id,
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id="workspace-agent:w1",
    )
    await require_schedule_firing(
        same_workspace_agent,
        template,
        workspace_store=workspaces,
        project_store=None,
        budget_check=None,
    )

    class _ForeignWorkspaceProject:
        async def get(self, project_id: str, *, principal_id: str | None) -> object:
            del principal_id
            return type("Project", (), {"project_id": project_id, "workspace_id": "w2"})()

    foreign_project = Schedule(
        workspace_id="w1",
        project_id=root.project_id,
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id="owner",
    )
    with pytest.raises(ScheduleAccessPaused, match="belongs to another Workspace"):
        await require_schedule_firing(
            foreign_project,
            template,
            workspace_store=None,
            project_store=_ForeignWorkspaceProject(),  # type: ignore[arg-type]
            budget_check=None,
        )


@pytest.mark.asyncio
async def test_agent_budget_check_pauses_only_a_spent_agent() -> None:
    agent = str(AgentId.mint("alice", "w1", "task"))

    class _Gate:
        def __init__(self, remaining: int | None) -> None:
            self.remaining = remaining

        async def remaining_model_cents(self, actor: str) -> int | None:
            del actor
            return self.remaining

    spent = Schedule(
        workspace_id="w1",
        project_id="p1",
        cron="0 * * * *",
        graph_template_id=TEMPLATE_ID,
        actor_principal_id=agent,
    )
    person = spent.model_copy(update={"actor_principal_id": "alice"})
    assert await _schedule_agent_budget_check(_Gate(0))(spent) == "budget exhausted"
    assert await _schedule_agent_budget_check(_Gate(4))(spent) is None
    assert await _schedule_agent_budget_check(_Gate(0))(person) is None
    assert await _schedule_agent_budget_check(_Gate(None))(spent) is None


async def _foreign_admitter():
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    await workspaces.create(
        creator_user_id="owner",
        name="One",
        workspace_id="w1",
        initial_memberships={ACTOR: WorkspaceRole.CONTRIBUTOR},
    )
    await workspaces.create(
        creator_user_id="other-owner",
        name="Two",
        workspace_id="w2",
        initial_memberships={ACTOR: WorkspaceRole.CONTRIBUTOR},
    )
    root = await projects.root_for_workspace("w2")
    project = await projects.create(
        workspace_id="w2", parent_project_id=root.project_id, name="Scheduled"
    )
    runs = InMemoryRunStore(project_store=projects)
    templates = InMemoryGraphTemplateStore()
    schedules = InMemoryScheduleStore()
    admitter = ScheduleRunAdmitter(
        runs,
        templates,
        schedules,
        workspace_store=workspaces,
        project_store=projects,
    )
    return admitter, runs, templates, schedules, project


@pytest.mark.asyncio
async def test_a_missing_bundled_seed_is_registered_shared_and_fires_elsewhere() -> None:
    admitter, runs, templates, schedules, project = await _foreign_admitter()
    schedule = await _schedule(
        schedules,
        project.project_id,
        workspace_id="w2",
        graph_template_id="daily-status",
    )

    result = await admitter.admit_due(schedule, now=NOON)

    assert len(result.run_ids) == 1
    stored = await templates.get("daily-status")
    assert stored is not None and stored.shared is True
    run = await runs.get_run(result.run_ids[0])
    assert run is not None
    assert run.workspace_id == "w2"


@pytest.mark.asyncio
async def test_a_legacy_unshared_seed_is_promoted_before_a_foreign_fire() -> None:
    admitter, runs, templates, schedules, project = await _foreign_admitter()
    seed = bundled_shared_template("daily-status", "w1")
    assert seed is not None
    await templates.put(seed.model_copy(update={"shared": False}))
    schedule = await _schedule(
        schedules,
        project.project_id,
        workspace_id="w2",
        graph_template_id="daily-status",
    )

    result = await admitter.admit_due(schedule, now=NOON)

    assert len(result.run_ids) == 1
    stored = await templates.get("daily-status")
    assert stored is not None and stored.shared is True
    run = await runs.get_run(result.run_ids[0])
    assert run is not None and run.workspace_id == "w2"


@pytest.mark.asyncio
async def test_a_private_template_that_reuses_a_seed_id_stays_private() -> None:
    admitter, _runs, templates, schedules, project = await _foreign_admitter()
    await templates.put(_template(workspace_id="w1", template_id="daily-status"))
    schedule = await _schedule(
        schedules,
        project.project_id,
        workspace_id="w2",
        graph_template_id="daily-status",
    )

    result = await admitter.admit_due(schedule, now=NOON)

    assert result.run_ids == ()
    stored = await templates.get("daily-status")
    assert stored is not None and stored.shared is False
    paused = await schedules.get(schedule.schedule_id)
    assert paused is not None and paused.enabled is False
    assert paused.pause_reason


@pytest.mark.asyncio
async def test_ensure_bundled_seed_leaves_unknown_and_pinned_versions_alone() -> None:
    templates = InMemoryGraphTemplateStore()
    await ensure_bundled_seed(templates, "not-a-seed", workspace_id="w1")
    assert await templates.get("not-a-seed") is None
    await ensure_bundled_seed(templates, "daily-status", workspace_id="w1", version=9)
    assert await templates.get("daily-status") is None
    seed = bundled_shared_template("fusion", "w1")
    assert seed is not None
    await templates.put(seed)
    await ensure_bundled_seed(templates, "fusion", workspace_id="w2")
    stored = await templates.get("fusion")
    assert stored is not None and stored.shared is True
