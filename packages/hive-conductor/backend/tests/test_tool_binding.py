"""services/tool_binding.py — Persona/Workspace system, Phase E."""

from __future__ import annotations

from datetime import UTC, datetime

from models.workspace import AgentToolBinding, Workspace, WorkspacePresentation
from services.tool_binding import (
    binding_prompt_fragment,
    binding_tools_override,
    resolve_agent_prompt_fragment,
    resolve_agent_tools,
)
from services.workspace_authority import presentation_store

from maistro.personas.schema import PersonaTemplate, SpawnSpec


def _workspace(**overrides: object) -> Workspace:
    t = datetime.now(UTC)
    defaults: dict[str, object] = {
        "id": "ws-1",
        "persona_template_id": "pm_fleet",
        "name": "PM Fleet",
        "created_at": t,
        "updated_at": t,
    }
    defaults.update(overrides)
    return Workspace(**defaults)


def _persona_with_spawn(agent: str, tools: list[str]):

    return PersonaTemplate(id="pm_fleet", spawns=[SpawnSpec(agent=agent, tools=tools)])


def test_resolve_tools_falls_back_to_persona_spawn_when_no_binding() -> None:
    workspace = _workspace(tool_bindings=[])
    persona = _persona_with_spawn("intake", ["create_epic", "poll_jira"])
    assert resolve_agent_tools(workspace, persona, "intake") == ["create_epic", "poll_jira"]


def test_resolve_tools_binding_overrides_persona_defaults() -> None:
    workspace = _workspace(
        tool_bindings=[AgentToolBinding(agent_id="intake", tools=["custom_tool"])]
    )
    persona = _persona_with_spawn("intake", ["create_epic", "poll_jira"])
    assert resolve_agent_tools(workspace, persona, "intake") == ["custom_tool"]


def test_resolve_tools_explicit_empty_binding_narrows_to_zero_tools() -> None:
    """An explicit `tools: []` binding is a deliberate narrowing, not "unset"."""
    workspace = _workspace(tool_bindings=[AgentToolBinding(agent_id="intake", tools=[])])
    persona = _persona_with_spawn("intake", ["create_epic", "poll_jira"])
    assert resolve_agent_tools(workspace, persona, "intake") == []


def test_resolve_tools_is_empty_when_agent_unknown_to_both() -> None:
    workspace = _workspace(tool_bindings=[])
    persona = _persona_with_spawn("intake", ["create_epic"])
    assert resolve_agent_tools(workspace, persona, "some_other_agent") == []


def test_resolve_tools_is_empty_when_no_persona_and_no_binding() -> None:
    workspace = _workspace(tool_bindings=[])
    assert resolve_agent_tools(workspace, None, "intake") == []


def test_resolve_prompt_fragment_empty_when_no_binding() -> None:
    workspace = _workspace(tool_bindings=[])
    assert resolve_agent_prompt_fragment(workspace, "intake") == ""


def test_resolve_prompt_fragment_uses_bindings_fragment() -> None:
    workspace = _workspace(
        tool_bindings=[
            AgentToolBinding(agent_id="intake", prompt_fragment="Always ask for a ticket number.")
        ]
    )
    assert resolve_agent_prompt_fragment(workspace, "intake") == "Always ask for a ticket number."


def test_two_workspaces_on_same_persona_resolve_different_tools() -> None:
    """Phase E's acceptance bar (backend slice): distinct bindings per workspace
    produce distinct resolved tool sets for the same agent/persona."""
    persona = _persona_with_spawn("intake", ["create_epic"])
    ws_a = _workspace(id="ws-a", tool_bindings=[])
    ws_b = _workspace(
        id="ws-b", tool_bindings=[AgentToolBinding(agent_id="intake", tools=["custom_tool"])]
    )
    assert resolve_agent_tools(ws_a, persona, "intake") == ["create_epic"]
    assert resolve_agent_tools(ws_b, persona, "intake") == ["custom_tool"]


def test_binding_tools_override_reads_presentation_store() -> None:

    store = presentation_store()
    store["ws-override"] = WorkspacePresentation(
        workspace_id="ws-override",
        persona_template_id="pm_fleet",
        tool_bindings=[AgentToolBinding(agent_id="intake", tools=["only_this"])],
        updated_at=datetime.now(UTC),
    )
    assert binding_tools_override("ws-override", "intake") == ["only_this"]
    assert binding_tools_override("ws-override", "other") is None
    assert binding_tools_override(None, "intake") is None
    assert binding_tools_override("ws-missing", "intake") is None
    assert binding_prompt_fragment("ws-missing", "intake") == ""


def test_binding_prompt_fragment_reads_presentation_store() -> None:

    store = presentation_store()
    store["ws-frag"] = WorkspacePresentation(
        workspace_id="ws-frag",
        persona_template_id="pm_fleet",
        tool_bindings=[
            AgentToolBinding(
                agent_id="intake",
                tools=["poll_jira"],
                prompt_fragment="Always ask for a ticket number.",
            )
        ],
        updated_at=datetime.now(UTC),
    )
    assert binding_prompt_fragment("ws-frag", "intake") == "Always ask for a ticket number."
    assert binding_prompt_fragment("ws-frag", "other") == ""
    assert binding_prompt_fragment(None, "intake") == ""


def test_agent_id_matching_is_exact_value_equality() -> None:
    """Kills == -> >= / <= / is on agent_id in all four resolvers (L24, L45, L60, L80)."""
    # Put "zzz" before "aaa" and query a middle non-interned id "mmm", plus non-interned "aaa"/"zzz".
    bindings = [
        AgentToolBinding(agent_id="zzz", tools=["t_z"], prompt_fragment="frag_z"),
        AgentToolBinding(agent_id="aaa", tools=["t_a"], prompt_fragment="frag_a"),
    ]
    ws = _workspace(id="ws-cmp", tool_bindings=bindings)
    persona = PersonaTemplate(
        id="pm_fleet",
        spawns=[
            SpawnSpec(agent="zzz", tools=["p_z"]),
            SpawnSpec(agent="aaa", tools=["p_a"]),
        ],
    )
    mid = "".join(["m", "m", "m"])
    aaa_fresh = "".join(["a", "a", "a"])
    zzz_fresh = "".join(["z", "z", "z"])

    # L24 (_binding_for_agent via resolve_agent_tools / resolve_agent_prompt_fragment)
    assert resolve_agent_tools(ws, None, mid) == []
    assert resolve_agent_prompt_fragment(ws, mid) == ""
    assert resolve_agent_tools(ws, None, aaa_fresh) == ["t_a"]
    assert resolve_agent_prompt_fragment(ws, zzz_fresh) == "frag_z"

    # L80 (persona spawns fallback)
    ws_empty = _workspace(id="ws-cmp-empty", tool_bindings=[])
    assert resolve_agent_tools(ws_empty, persona, mid) == []
    assert resolve_agent_tools(ws_empty, persona, aaa_fresh) == ["p_a"]
    assert resolve_agent_tools(ws_empty, persona, zzz_fresh) == ["p_z"]

    # L45 & L60 (presentation store binding_tools_override & binding_prompt_fragment)
    store = presentation_store()
    store["ws-cmp-store"] = WorkspacePresentation(
        workspace_id="ws-cmp-store",
        persona_template_id="pm_fleet",
        tool_bindings=bindings,
        updated_at=datetime.now(UTC),
    )
    assert binding_tools_override("ws-cmp-store", mid) is None
    assert binding_tools_override("ws-cmp-store", aaa_fresh) == ["t_a"]
    assert binding_tools_override("ws-cmp-store", zzz_fresh) == ["t_z"]
    assert binding_prompt_fragment("ws-cmp-store", mid) == ""
    assert binding_prompt_fragment("ws-cmp-store", aaa_fresh) == "frag_a"
    assert binding_prompt_fragment("ws-cmp-store", zzz_fresh) == "frag_z"
