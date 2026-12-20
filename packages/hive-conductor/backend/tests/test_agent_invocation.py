"""services/agent_invocation.py -- resolution against a workspace's own roster.

Replaces the historical PM POC tests, which pinned a fixed fleet and resolved
against the hardcoded `maistro.agents.pm_fleet.PM_FLEET` tuple. Both are gone
with #129: a workspace runs a persona, and what it can be asked to do is
whatever that persona's template declared, so the thing worth pinning is that
resolution reads the materialized roster and refuses everything outside it.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import stores
from models.schemas import Agent
from services.agent_invocation import pulse_roster, resolve_agent, resolve_agent_task


@pytest.fixture(autouse=True)
def _clear_agents():
    for key in list(stores.agents.keys()):
        stores.agents.pop(key, None)
    yield
    for key in list(stores.agents.keys()):
        stores.agents.pop(key, None)


def _materialized(workspace_id: str, spawn: str, *, skills: list[str]) -> Agent:
    """An Agent shaped exactly as `materialize_workspace_agents` writes one.

    Built by hand rather than by expanding a real template so the test says
    which shape it depends on: the scoped `<workspace>.<spawn>` id, the dotted
    `<persona>.<spawn>` name, and capabilities landing in `skills` while
    `capabilities` (a spawn's `tools`) stays empty -- which is how
    `pm_fleet.yaml` and every template like it actually expand.
    """
    t = datetime.now(UTC)
    agent = Agent(
        id=f"{workspace_id}.{spawn}",
        workspace_id=workspace_id,
        name=f"pm_fleet.{spawn}",
        description="",
        model="x",
        status="idle",
        capabilities=[],
        skills=skills,
        created_at=t,
    )
    stores.agents[agent.id] = agent
    return agent


def _global(agent_id: str, *, skills: list[str]) -> Agent:
    t = datetime.now(UTC)
    agent = Agent(
        id=agent_id,
        workspace_id=None,
        name=agent_id,
        description="",
        model="x",
        status="idle",
        skills=skills,
        created_at=t,
    )
    stores.agents[agent_id] = agent
    return agent


class TestResolveAgent:
    def test_a_bare_spawn_name_finds_the_workspaces_own_agent(self) -> None:
        """The producers of an agent id -- `agent_for_work_item()`,
        `autonomous_pulse_candidates()` -- name a spawn, never a scoped id."""
        _materialized("ws-1", "delivery", skills=["poll_jira"])
        found = resolve_agent("delivery", workspace_id="ws-1")
        assert found is not None
        assert found.id == "ws-1.delivery"

    def test_the_workspaces_agent_wins_over_a_global_one_of_the_same_name(self) -> None:
        """Otherwise a global agent someone happened to name `delivery` would
        answer for every workspace that materialized its own."""
        _global("delivery", skills=["poll_jira"])
        _materialized("ws-1", "delivery", skills=["poll_jira"])
        found = resolve_agent("delivery", workspace_id="ws-1")
        assert found is not None
        assert found.workspace_id == "ws-1"

    def test_a_global_agent_still_resolves_when_no_workspace_holds_the_name(self) -> None:
        _global("scribe", skills=["draft"])
        found = resolve_agent("scribe", workspace_id="ws-1")
        assert found is not None
        assert found.workspace_id is None

    def test_an_agent_no_roster_holds_resolves_to_nothing(self) -> None:
        assert resolve_agent("delivery", workspace_id="ws-1") is None


class TestResolveAgentTask:
    def test_the_task_type_is_the_agents_own_name(self) -> None:
        """Not a separate label. The retired PM routing record diverged from
        the agent name for two entries and nothing on the queue path read it."""
        _materialized("ws-1", "program_manager", skills=["fetch_program_state"])
        task_type, _, agent_id = resolve_agent_task(
            "program_manager", "fetch_program_state", {}, workspace_id="ws-1"
        )
        assert task_type == "program_manager"
        # Reusable identity stays the spawn name; Workspace ownership travels
        # separately on submit_task(workspace_id=...), where Run scope belongs.
        assert agent_id == "program_manager"

    def test_the_description_keeps_the_shape_three_surfaces_display(self) -> None:
        _materialized("ws-1", "intake", skills=["create_initiative"])
        _, description, _ = resolve_agent_task(
            "intake", "create_initiative", {"title": "Q3 Platform"}, workspace_id="ws-1"
        )
        assert description == "[intake] create_initiative: Q3 Platform"

    def test_a_summary_and_a_reason_are_both_appended(self) -> None:
        _materialized("ws-1", "risk_dependency", skills=["scan_risks"])
        _, description, _ = resolve_agent_task(
            "risk_dependency",
            "scan_risks",
            {"title": "RAID", "summary": "weekly", "hyperagent_reason": "pulse"},
            workspace_id="ws-1",
        )
        assert description == "[risk_dependency] scan_risks: RAID — weekly (why: pulse)"

    def test_an_agent_this_workspace_does_not_have_is_refused(self) -> None:
        """The refusal POC mode could not make: with a global fleet synthesised
        per request, every caller had all six agents whatever workspace they
        were in."""
        _materialized("ws-1", "delivery", skills=["poll_jira"])
        with pytest.raises(ValueError, match="Unknown agent"):
            resolve_agent_task("reporting", "generate_exec_summary", {}, workspace_id="ws-1")

    def test_a_capability_the_agent_does_not_declare_is_refused(self) -> None:
        _materialized("ws-1", "delivery", skills=["poll_jira"])
        with pytest.raises(ValueError, match="not valid for"):
            resolve_agent_task("delivery", "generate_exec_summary", {}, workspace_id="ws-1")

    def test_a_capability_declared_as_a_tool_is_accepted_too(self) -> None:
        """`materialize_workspace_agents` maps a spawn's `tools` to
        `capabilities` and its `skills` to `skills`. A caller naming a
        capability does not know which side of that split it landed on."""
        t = datetime.now(UTC)
        stores.agents["ws-1.builder"] = Agent(
            id="ws-1.builder",
            workspace_id="ws-1",
            name="engineering.builder",
            description="",
            model="x",
            status="idle",
            capabilities=["run_build"],
            skills=[],
            created_at=t,
        )
        task_type, _, _ = resolve_agent_task("builder", "run_build", {}, workspace_id="ws-1")
        assert task_type == "builder"


class TestPulseRoster:
    """What the autonomous pulse is allowed to propose (#221).

    Before this the pulse proposed PM Fleet's six names to every workspace,
    and a workspace running any other persona got a list of actions none of
    its agents could serve.
    """

    def test_a_non_pm_workspace_gets_its_own_agents(self) -> None:
        """The defect, stated positively. `content_creator` has no
        `program_manager`, and until now that was all the pulse could offer
        it."""
        _materialized("ws-1", "editor", skills=["scan_risks"])

        roster = pulse_roster("ws-1")

        assert [(a.name, sorted(a.capabilities)) for a in roster] == [
            ("editor", ["scan_risks"]),
        ]

    def test_the_name_is_the_spawn_name_the_next_layer_takes(self) -> None:
        """`resolve_agent_task` takes `delivery`, not `ws-1.delivery` and not
        `pm_fleet.delivery`. A proposed action carrying anything else would be
        a name the next layer has to undo."""
        _materialized("ws-1", "delivery", skills=["poll_jira"])

        assert [a.name for a in pulse_roster("ws-1")] == ["delivery"]

    def test_capabilities_come_from_both_fields(self) -> None:
        """The two rosters fill them differently, and a pulse candidate does
        not know which side of that split its capability landed on."""
        t = datetime.now(UTC)
        stores.agents["ws-1.mixed"] = Agent(
            id="ws-1.mixed",
            workspace_id="ws-1",
            name="persona.mixed",
            description="",
            model="x",
            status="idle",
            capabilities=["poll_jira"],
            skills=["scan_risks"],
            created_at=t,
        )

        roster = pulse_roster("ws-1")

        assert sorted(roster[0].capabilities) == ["poll_jira", "scan_risks"]

    def test_the_workspaces_own_agent_is_preferred_over_a_global_one(self) -> None:
        """The pulse takes the first declarer, so this ordering is what gives
        a workspace's own agent the same precedence `resolve_agent` gives it
        one step later."""
        _global("shared", skills=["scan_risks"])
        _materialized("ws-1", "own", skills=["scan_risks"])

        assert [a.name for a in pulse_roster("ws-1")] == ["own", "shared"]

    def test_another_workspaces_agents_are_not_in_this_roster(self) -> None:
        _materialized("ws-1", "mine", skills=["scan_risks"])
        _materialized("ws-2", "theirs", skills=["scan_risks"])

        assert [a.name for a in pulse_roster("ws-1")] == ["mine"]

    def test_no_workspace_sees_only_the_global_agents(self) -> None:
        """A pulse asked for without a workspace still has the workspace-less
        records `stores.agents` holds, which is what `resolve_agent` falls
        back to."""
        _global("shared", skills=["scan_risks"])
        _materialized("ws-1", "own", skills=["scan_risks"])

        assert [a.name for a in pulse_roster()] == ["shared"]

    def test_an_unknown_workspace_has_an_empty_roster(self) -> None:
        """And an empty roster proposes nothing, which is the honest answer
        rather than a list of actions that cannot run."""
        assert pulse_roster("ws-nobody") == []


class TestDispatchWithManifestRowsPresent:
    """Slice 3 fills the global tail with real manifest-roster rows
    (`materialize_manifest_roster`); the ordering invariants the pulse and
    task resolution depend on must hold with them in the store -- a workspace's
    own agent still wins, and a capability is still matched to the first
    declarer (#840)."""

    def test_a_manifest_row_keeps_the_global_tail_without_shadowing_a_workspace(
        self,
    ) -> None:
        from types import SimpleNamespace

        from services.agent_materialization import materialize_manifest_roster

        materialize_manifest_roster(
            {
                "delivery": SimpleNamespace(
                    identity=SimpleNamespace(
                        name="delivery",
                        description="",
                        model="auto",
                        tools=("poll_jira",),
                        skills=(),
                    )
                )
            }
        )
        _materialized("ws-1", "delivery", skills=["poll_jira"])

        # Scoped-first: the workspace's own materialized agent answers.
        found = resolve_agent("delivery", workspace_id="ws-1")
        assert found is not None and found.id == "ws-1.delivery"

        # And the pulse still orders the workspace's own agent before the
        # global manifest row -- first-declarer-wins is what makes that
        # precedence, so the ordering itself is the assertion.
        roster = pulse_roster("ws-1")
        assert [a.name for a in roster] == ["delivery", "delivery"]
        assert "poll_jira" in roster[0].capabilities

    def test_a_manifest_row_resolves_globally_by_its_name(self) -> None:
        from types import SimpleNamespace

        from services.agent_materialization import materialize_manifest_roster

        materialize_manifest_roster(
            {
                "reporting": SimpleNamespace(
                    identity=SimpleNamespace(
                        name="reporting",
                        description="",
                        model="auto",
                        tools=("generate_exec_summary",),
                        skills=(),
                    )
                )
            }
        )

        found = resolve_agent("reporting")
        assert found is not None and found.id == "reporting" and found.workspace_id is None
        task_type, _description, resolved = resolve_agent_task(
            "reporting", "generate_exec_summary", {}
        )
        assert task_type == "reporting" and resolved == "reporting"

    def test_a_manifest_row_capability_the_agent_does_not_declare_is_refused(self) -> None:
        from types import SimpleNamespace

        from services.agent_materialization import materialize_manifest_roster

        materialize_manifest_roster(
            {
                "intake": SimpleNamespace(
                    identity=SimpleNamespace(
                        name="intake", description="", model="auto", tools=(), skills=()
                    )
                )
            }
        )

        with pytest.raises(ValueError, match="not valid for"):
            resolve_agent_task("intake", "poll_jira", {})


def _set_binding(workspace_id: str, agent_id: str, tools: list[str], *, fragment: str = "") -> None:
    """Sticky presentation binding — same store UI/API writes (#2276)."""
    from models.workspace import AgentToolBinding, WorkspacePresentation
    from services.workspace_authority import presentation_store

    store = presentation_store()
    store[workspace_id] = WorkspacePresentation(
        workspace_id=workspace_id,
        persona_template_id="pm_fleet",
        tool_bindings=[AgentToolBinding(agent_id=agent_id, tools=tools, prompt_fragment=fragment)],
        updated_at=datetime.now(UTC),
    )


class TestToolBindingAtDispatch:
    """#2276 — Workspace tool_bindings apply at the agent gate."""

    def test_binding_removing_a_tool_refuses_invoke(self) -> None:
        t = datetime.now(UTC)
        stores.agents["ws-1.builder"] = Agent(
            id="ws-1.builder",
            workspace_id="ws-1",
            name="engineering.builder",
            description="",
            model="x",
            status="idle",
            capabilities=["run_build", "deploy"],
            skills=[],
            created_at=t,
        )
        _set_binding("ws-1", "builder", ["run_build"])
        resolve_agent_task("builder", "run_build", {}, workspace_id="ws-1")
        with pytest.raises(ValueError, match="not valid for"):
            resolve_agent_task("builder", "deploy", {}, workspace_id="ws-1")

    def test_explicit_empty_tools_binding_narrows_to_zero_tools(self) -> None:
        t = datetime.now(UTC)
        stores.agents["ws-1.builder"] = Agent(
            id="ws-1.builder",
            workspace_id="ws-1",
            name="engineering.builder",
            description="",
            model="x",
            status="idle",
            capabilities=["run_build"],
            skills=[],
            created_at=t,
        )
        _set_binding("ws-1", "builder", [])
        with pytest.raises(ValueError, match="not valid for"):
            resolve_agent_task("builder", "run_build", {}, workspace_id="ws-1")
        roster = pulse_roster("ws-1")
        assert roster[0].capabilities == frozenset()

    def test_foreign_workspace_binding_does_not_affect_this_roster(self) -> None:
        t = datetime.now(UTC)
        for ws in ("ws-a", "ws-b"):
            stores.agents[f"{ws}.builder"] = Agent(
                id=f"{ws}.builder",
                workspace_id=ws,
                name="engineering.builder",
                description="",
                model="x",
                status="idle",
                capabilities=["run_build"],
                skills=[],
                created_at=t,
            )
        _set_binding("ws-b", "builder", [])
        resolve_agent_task("builder", "run_build", {}, workspace_id="ws-a")
        with pytest.raises(ValueError, match="not valid for"):
            resolve_agent_task("builder", "run_build", {}, workspace_id="ws-b")

    def test_persona_fallback_when_no_binding(self) -> None:
        t = datetime.now(UTC)
        stores.agents["ws-1.builder"] = Agent(
            id="ws-1.builder",
            workspace_id="ws-1",
            name="engineering.builder",
            description="",
            model="x",
            status="idle",
            capabilities=["run_build"],
            skills=[],
            created_at=t,
        )
        resolve_agent_task("builder", "run_build", {}, workspace_id="ws-1")


class TestAgentInvocationBoundaries:
    """Pin overlapping skills/tools union, keyword-only args & program title fallback."""

    def test_overlapping_skills_and_capabilities_are_unioned_not_xored(self) -> None:
        t = datetime.now(UTC)
        stores.agents["ws-1.builder"] = Agent(
            id="ws-1.builder",
            workspace_id="ws-1",
            name="engineering.builder",
            description="",
            model="x",
            status="idle",
            capabilities=["run_build", "deploy"],
            skills=["run_build"],
            created_at=t,
        )
        # Without binding: skills | capabilities keeps shared "run_build" (kills L62 | -> ^)
        resolve_agent_task("builder", "run_build", {}, workspace_id="ws-1")

        # With binding overlapping skills: skills | override keeps "run_build" (kills L61 | -> ^)
        _set_binding("ws-1", "builder", ["run_build"])
        resolve_agent_task("builder", "run_build", {}, workspace_id="ws-1")

    def test_workspace_id_is_keyword_only(self) -> None:
        with pytest.raises(TypeError):
            resolve_agent("builder", "ws-1")  # type: ignore[misc]
        with pytest.raises(TypeError):
            resolve_agent_task("builder", "run_build", {}, "ws-1")  # type: ignore[misc]

    def test_describe_uses_program_name_only_when_title_is_empty(self) -> None:
        t = datetime.now(UTC)
        stores.agents["ws-1.builder"] = Agent(
            id="ws-1.builder",
            workspace_id="ws-1",
            name="engineering.builder",
            description="",
            model="x",
            status="idle",
            capabilities=["run_build"],
            skills=[],
            created_at=t,
        )
        _, desc_fallback, _ = resolve_agent_task(
            "builder",
            "run_build",
            {"title": "", "program": {"program_name": "Apollo"}},
            workspace_id="ws-1",
        )
        assert desc_fallback == "[builder] run_build: Apollo"

        _, desc_explicit, _ = resolve_agent_task(
            "builder",
            "run_build",
            {"title": "Explicit", "program": {"program_name": "Apollo"}},
            workspace_id="ws-1",
        )
        assert desc_explicit == "[builder] run_build: Explicit"

        _, desc_non_dict, _ = resolve_agent_task(
            "builder",
            "run_build",
            {"title": "", "program": "not-a-dict"},
            workspace_id="ws-1",
        )
        assert desc_non_dict == "[builder] run_build: "
