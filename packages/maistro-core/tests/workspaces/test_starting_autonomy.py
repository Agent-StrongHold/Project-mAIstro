"""M1 starting autonomy for a delegated Agent (#3375)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from maistro.events.envelope import InMemoryEventStore
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces.agent_delegation import wire_workshop_agent_grant_store
from maistro.workspaces.agent_delegation.enforcement import AgentEffectGate
from maistro.workspaces.agent_delegation.identity import DelegationLimits
from maistro.workspaces.store import InMemoryWorkspaceStore

pytestmark = pytest.mark.contract("behavioral")


def _limits(**changes: Any) -> DelegationLimits:
    base: dict[str, Any] = {
        "permissions": (
            "run",
            "answer",
            "tool.invoke",
            "memory.read",
            "spend.money",
            "spend.model",
            "data.delete",
            "permission.grant",
        ),
        "tools": ("git",),
        "resources": ("repo/a",),
        "memory_read": ("project",),
        "may_delegate": True,
    }
    return DelegationLimits(**{**base, **changes})


class Scene:
    def __init__(self) -> None:
        self.user = f"user:{uuid4().hex[:8]}"
        self.events = InMemoryEventStore()
        self.gate: AgentEffectGate
        self.agents: Any
        self.ws = ""

    async def start(self) -> Scene:
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        self.ws = (await workspaces.create(creator_user_id=self.user, name="W")).workspace_id
        store = await wire_workshop_agent_grant_store(
            None, workspace_store=workspaces, event_store=self.events
        )
        self.agents = store.agents
        self.gate = AgentEffectGate(self.agents, self.events)
        return self

    async def agent(self, **changes: Any) -> Any:
        created = await self.agents.ensure_persistent(self.user, self.ws)
        if not changes:
            return created
        return await self.agents.update(
            self.user, created.agent_id, _limits(**changes), expected_revision=created.revision
        )


@pytest.fixture
async def scene() -> Scene:
    return await Scene().start()


async def test_a_new_user_starts_at_the_lowest_autonomy_level(scene: Scene) -> None:
    agent = await scene.agents.ensure_persistent(scene.user, scene.ws)
    root = await scene.agents.ensure_persistent(scene.user)
    assert agent.limits.autonomy_level == 0
    assert root.limits.autonomy_level == 0


async def test_the_agent_answers_only_when_the_user_asked(scene: Scene) -> None:
    agent = await scene.agents.ensure_persistent(scene.user, scene.ws)
    asked = await scene.gate.decide(
        agent.agent_id,
        effect_key="answer",
        request={"action": "answer"},
        user_requested=True,
    )
    unsolicited = await scene.gate.decide(
        agent.agent_id,
        effect_key="answer",
        request={"action": "answer", "user_requested": True},
    )
    assert asked.outcome == "allow"
    assert unsolicited.outcome == "ask"


async def test_the_agent_starts_a_graph_only_when_the_user_asked(scene: Scene) -> None:
    agent = await scene.agent(permissions=("run", "answer"))
    asked = await scene.gate.decide(
        agent.agent_id,
        effect_key="run",
        request={"action": "run"},
        user_requested=True,
    )
    unsolicited = await scene.gate.decide(
        agent.agent_id, effect_key="run", request={"action": "run"}
    )
    assert asked.outcome == "allow"
    assert unsolicited.outcome == "ask"


async def test_any_other_autonomous_action_asks(scene: Scene) -> None:
    agent = await scene.agent(
        permissions=(
            "run",
            "answer",
            "tool.invoke",
            "memory.read",
            "spend.money",
            "spend.model",
        )
    )
    tool = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "git", "resource": "repo/a"},
    )
    memory = await scene.gate.decide(
        agent.agent_id,
        effect_key="read",
        request={"action": "memory.read", "memory": "project"},
    )
    money = await scene.gate.decide(
        agent.agent_id,
        effect_key="pay",
        request={"action": "spend.money", "amount_minor": 1, "currency": "USD"},
    )
    model = await scene.gate.decide(
        agent.agent_id,
        effect_key="model",
        request={"action": "spend.model", "model_cost_cents": 1},
    )
    requested_tool = await scene.gate.decide(
        agent.agent_id,
        effect_key="write",
        request={"action": "tool.invoke", "tool": "git", "resource": "repo/a"},
        user_requested=True,
    )
    assert tool.outcome == "ask"
    assert memory.outcome == "ask"
    assert money.outcome == "ask"
    assert model.outcome == "ask"
    assert requested_tool.outcome == "allow"


async def test_delegated_admission_starts_a_graph_only_when_the_user_asked() -> None:
    from maistro.graph import Graph, Node
    from maistro.runs.store import InMemoryRunStore
    from maistro.runs.store_boundary import RunStoreBoundary
    from maistro.workspaces.agent_delegation import AgentAuthorityRefused
    from maistro.workspaces.agent_delegation.custody import wire_delegation_custody

    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    events = InMemoryEventStore()
    user = f"user:{uuid4().hex[:8]}"
    workspace = await workspaces.create(creator_user_id=user, name="W")
    project = await projects.root_for_workspace(workspace.workspace_id)
    grants = await wire_workshop_agent_grant_store(
        None, workspace_store=workspaces, event_store=events
    )
    custody = await wire_delegation_custody(
        None,
        grant_store=grants,
        workspace_store=workspaces,
        event_store=events,
        deployment_key=Fernet.generate_key(),
    )
    agent = await grants.agents.ensure_persistent(user, workspace.workspace_id)
    grant = await grants.grant(
        workspace_id=workspace.workspace_id,
        agent_principal_id=agent.agent_id,
        principal_id=user,
    )
    runs = InMemoryRunStore(project_store=projects, workspace_store=workspaces)
    boundary = RunStoreBoundary(
        runs,
        workspaces,
        projects,
        grant_store=grants,
        trusted_user_roots=custody,
        delegation_custody=custody,
    )
    graph = Graph(
        workspace_id=workspace.workspace_id,
        project_id=project.project_id,
        name="asked",
        nodes=[Node(node_id="step-1", node_type="agent")],
    )
    with pytest.raises(AgentAuthorityRefused, match="user to ask"):
        await boundary.create_run(graph, delegated_agent_principal_id=grant.agent_principal_id)
    admitted = await boundary.create_run(
        graph,
        delegated_agent_principal_id=grant.agent_principal_id,
        user_requested=True,
    )
    assert admitted.actor_principal_id == agent.agent_id


async def test_no_autonomy_level_clears_always_ask_actions(scene: Scene) -> None:
    reserved = (
        "permission.grant",
        "access.change",
        "limits.raise",
        "credential.read",
        "credential.change",
        "data.delete",
        "workspace.delete",
    )
    agent = await scene.agent(autonomy_level=4, permissions=reserved)
    for action in reserved:
        decision = await scene.gate.decide(
            agent.agent_id,
            effect_key=action,
            request={"action": action},
            user_requested=True,
        )
        assert decision.outcome == "ask", action
