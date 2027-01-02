"""I30: Memory scope isolation under the agent-ownership rule.

W1 (#3231) answers an episodic read for one resolved ``MemoryAccess``.
Visibility is owner AND scope: the record's ``agent_id`` must match, and the
scope must be the owner's global or system memory, or the same project. A
missing access context matches nothing. Org, user, and team ids are not
access keys.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from maistro.memory.scopes import MemoryAccess, matches_scope
from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryScopeRef


def _memory(
    *,
    agent_id: str,
    scope: MemoryScope = MemoryScope.GLOBAL,
    project_id: str | None = None,
) -> EpisodicMemory:
    if scope == MemoryScope.PROJECT:
        ref = MemoryScopeRef(type=MemoryScope.PROJECT, project_id=project_id or "proj-a")
    else:
        ref = MemoryScopeRef(type=scope)
    return EpisodicMemory(agent_id=agent_id, scope=ref, content="scoped")


def _access(agent_id: str, project_id: str | None = None) -> MemoryAccess:
    return MemoryAccess(agent_id=agent_id, principal_id=agent_id, project_id=project_id)


class ScopeIsolationMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.global_mem = _memory(agent_id="agent1")
        self.project_mem = _memory(agent_id="agent1", scope=MemoryScope.PROJECT, project_id="proj-a")
        self.system_mem = _memory(agent_id="agent1", scope=MemoryScope.SYSTEM)
        self.foreign_mem = _memory(agent_id="agent2")

    @rule(agent_id=st.sampled_from(["agent1", "agent2"]))
    def check_owner_sees_own_global(self, agent_id: str) -> None:
        access = _access(agent_id)
        if agent_id == "agent1":
            assert matches_scope(self.global_mem, access)
        else:
            assert not matches_scope(self.global_mem, access)

    @rule(project_id=st.sampled_from(["proj-a", "proj-b"]))
    def check_project_requires_the_same_project(self, project_id: str) -> None:
        access = _access("agent1", project_id)
        if project_id == "proj-a":
            assert matches_scope(self.project_mem, access)
        else:
            assert not matches_scope(self.project_mem, access)

    @rule(agent_id=st.sampled_from(["agent1", "agent2"]))
    def check_system_memory_stays_with_its_owner(self, agent_id: str) -> None:
        access = _access(agent_id)
        if agent_id == "agent1":
            assert matches_scope(self.system_mem, access)
        else:
            assert not matches_scope(self.system_mem, access)

    @invariant()
    def missing_access_matches_nothing(self) -> None:
        assert not matches_scope(self.global_mem, None)
        assert not matches_scope(self.project_mem, None)
        assert not matches_scope(self.foreign_mem, _access(""))

    @invariant()
    def project_memory_is_hidden_without_a_project(self) -> None:
        assert not matches_scope(self.project_mem, _access("agent1"))


TestScopeIsolationMachine = ScopeIsolationMachine.TestCase


def test_owner_sees_own_global_memory() -> None:
    mem = _memory(agent_id="agent1")
    assert matches_scope(mem, _access("agent1"))


def test_other_agent_cannot_see_global_memory() -> None:
    mem = _memory(agent_id="agent1")
    assert not matches_scope(mem, _access("agent2"))


def test_project_memory_requires_matching_project() -> None:
    mem = _memory(agent_id="agent1", scope=MemoryScope.PROJECT, project_id="proj-a")
    assert matches_scope(mem, _access("agent1", "proj-a"))
    assert not matches_scope(mem, _access("agent1", "proj-b"))
    assert not matches_scope(mem, _access("agent1"))


def test_unresolved_access_fails_closed() -> None:
    mem = _memory(agent_id="agent1")
    assert not matches_scope(mem, None)
    assert not matches_scope(mem, MemoryAccess(agent_id="agent1", principal_id=""))


def test_ownerless_memory_is_invisible() -> None:
    mem = EpisodicMemory(content="unowned", scope=MemoryScopeRef(type=MemoryScope.GLOBAL))
    assert not matches_scope(mem, _access("agent1"))


def test_org_id_is_not_an_access_key() -> None:
    mem = EpisodicMemory(
        agent_id="agent1",
        org_id="org1",
        scope=MemoryScopeRef(type=MemoryScope.GLOBAL),
        content="owned",
    )
    assert matches_scope(mem, _access("agent1"))
    assert not matches_scope(mem, _access("agent2"))


@given(
    owner=st.text(min_size=1, max_size=12).filter(str.strip),
    reader=st.text(min_size=1, max_size=12).filter(str.strip),
    project=st.one_of(st.none(), st.text(min_size=1, max_size=12).filter(str.strip)),
)
@settings(max_examples=40)
def test_visibility_is_owner_and_scope(owner: str, reader: str, project: str | None) -> None:
    global_mem = _memory(agent_id=owner)
    project_mem = _memory(agent_id=owner, scope=MemoryScope.PROJECT, project_id="proj-a")
    access = _access(reader, project)
    assert matches_scope(global_mem, access) is (reader == owner)
    expected_project = reader == owner and project == "proj-a"
    assert matches_scope(project_mem, access) is expected_project
