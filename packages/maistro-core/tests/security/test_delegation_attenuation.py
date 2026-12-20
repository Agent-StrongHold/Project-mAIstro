"""Capability attenuation wrapper over DelegationAuthority (#2982, epic #906).

The slice's acceptance, each pinned by these tests:

- the prototype is a wrapper, not a fork — the shipped ``DelegationAuthority``
  and ``DelegationGrant`` types are unchanged and the wrapper satisfies the
  same protocol seam;
- escalation-refusal is proven by negative tests (a caller holding ``read``
  cannot delegate ``write``), at the unit seam, on the in-process
  ``Agent._delegate`` path, and on the remote ``A2ABroker`` path;
- legitimate delegation survives attenuation enabled, on the same canonical
  workloads the shipped authority already passes;
- no second authorization path — every allow comes from the wrapped authority,
  consulted exactly once per decision; attenuation only narrows.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.a2a import A2ABroker, A2ATask, DelegationBudget, LocalTransport
from maistro.agents.base import Agent
from maistro.security._types import AuthContext, PermissionTable
from maistro.security.sentinel.attenuation import (
    AttenuatingDelegationAuthority,
    permission_table_caller_actions,
)
from maistro.security.sentinel.authz_types import Principal
from maistro.security.sentinel.delegation import (
    DelegationAuthority,
    DelegationDecision,
    DelegationGrant,
    DelegationRequest,
    InMemoryDelegationAuthority,
)
from maistro.security.sentinel.delegation_durable import (
    DurableDelegationAuthority,
    SqliteDelegationStore,
)
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden
from maistro.types.agent import AgentIdentity, ReasoningResult


@dataclass
class _Clean:
    clean: bool = True
    flags: tuple[str, ...] = ()


class _Warden:
    async def scan(self, _text: str, _surface: str) -> _Clean:
        return _Clean()


class _Context:
    async def build(
        self, messages: list[dict[str, Any]], _identity: Any, **_: Any
    ) -> tuple[list[dict[str, Any]], list[int]]:
        return messages, []


class _Prompt:
    async def get(self, _name: str) -> str:
        return ""


class _Result:
    def __init__(self, result: ReasoningResult) -> None:
        self.result = result
        self.auth: Any = None
        self.calls = 0

    async def reason(
        self, _messages: Any, _model: str, _llm: Any, **kwargs: Any
    ) -> ReasoningResult:
        self.calls += 1
        self.auth = kwargs.get("auth")
        return self.result


@dataclass
class _RecordingAuthority:
    """A minimal protocol-conforming authority that records consultations.

    Deliberately *not* a subclass of any shipped authority: the wrapper must
    work over any object satisfying the seam, which is what makes it a wrapper
    rather than a fork.
    """

    decision: DelegationDecision
    consulted: int = 0
    last_request: DelegationRequest | None = None

    def authorize(self, request: DelegationRequest, *, now: datetime) -> DelegationDecision:
        self.consulted += 1
        self.last_request = request
        return self.decision


def _grant(*, actions: frozenset[str]) -> DelegationGrant:
    return DelegationGrant(
        grant_ref="grant-1",
        principal_id="low-agent",
        owner_id="owner-1",
        delegating_agent_id="low-agent",
        target_agent_id="writer",
        goal_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        scope="project-1",
        action="agent.delegate",
        actions=actions,
        artifact="delegate this exact task",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        granted_by="host-policy",
        provenance="human-approval:approval-1",
    )


def _request(*, actions: frozenset[str]) -> DelegationRequest:
    principal = Principal(
        id="low-agent",
        kind="agent",
        owner="owner-1",
        scopes=("project-1", "agent:low-agent"),
    )
    return DelegationRequest(
        principal=principal,
        owner_id="owner-1",
        delegating_agent_id="low-agent",
        target_agent_id="writer",
        goal_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        scope="project-1",
        action="agent.delegate",
        requested_actions=actions,
        artifact="delegate this exact task",
        requested_at=datetime.now(UTC),
    )


def _reader_table() -> PermissionTable:
    return {"read_file": frozenset({"reader"}), "write_file": frozenset({"reader", "writer"})}


def _reader_only_actions(request: DelegationRequest) -> frozenset[str]:
    return frozenset({"read_file"})


# ---------------------------------------------------------------------------
# Wrapper, not a fork
# ---------------------------------------------------------------------------


def test_wrapper_satisfies_the_shipped_delegation_authority_protocol() -> None:
    wrapped = AttenuatingDelegationAuthority(
        _RecordingAuthority(decision=DelegationDecision(False, reason="no")),
        _reader_only_actions,
    )
    assert isinstance(wrapped, DelegationAuthority)


def test_wrapper_works_over_any_protocol_conforming_authority() -> None:
    # The wrapper must not depend on shipped authority internals: a bare stub
    # that merely satisfies the seam is enough.
    inner = _RecordingAuthority(decision=DelegationDecision(True, effective_actions=frozenset()))
    wrapped = AttenuatingDelegationAuthority(inner, _reader_only_actions)

    decision = wrapped.authorize(_request(actions=frozenset()), now=datetime.now(UTC))

    assert decision.allowed is True
    assert inner.consulted == 1


def test_shipped_delegation_types_carry_their_unwrapped_shape() -> None:
    # The slice adds no fields to the shipped types: attenuation travels
    # around the seam (an injected caller-envelope resolver), not through it.
    assert list(DelegationGrant.__dataclass_fields__) == [
        "grant_ref",
        "principal_id",
        "owner_id",
        "delegating_agent_id",
        "target_agent_id",
        "goal_id",
        "run_id",
        "invocation_id",
        "scope",
        "action",
        "actions",
        "artifact",
        "expires_at",
        "granted_by",
        "provenance",
    ]
    assert list(DelegationRequest.__dataclass_fields__) == [
        "principal",
        "owner_id",
        "delegating_agent_id",
        "target_agent_id",
        "goal_id",
        "run_id",
        "invocation_id",
        "scope",
        "action",
        "requested_actions",
        "artifact",
        "requested_at",
    ]


# ---------------------------------------------------------------------------
# No second authorization path
# ---------------------------------------------------------------------------


def test_inner_authority_is_consulted_exactly_once_per_decision() -> None:
    inner = _RecordingAuthority(
        decision=DelegationDecision(True, effective_actions=frozenset({"read_file"}))
    )
    wrapped = AttenuatingDelegationAuthority(inner, _reader_only_actions)

    first = wrapped.authorize(_request(actions=frozenset({"read_file"})), now=datetime.now(UTC))
    wrapped.authorize(_request(actions=frozenset({"read_file"})), now=datetime.now(UTC))

    assert inner.consulted == 2
    assert first.allowed is True


def test_inner_refusal_passes_through_verbatim() -> None:
    # Attenuation never widens: a refusal from the wrapped authority stands,
    # word for word, even though the caller's envelope would allow more.
    inner = _RecordingAuthority(decision=DelegationDecision(False, reason="no host grant matches"))
    wrapped = AttenuatingDelegationAuthority(inner, _reader_only_actions)

    decision = wrapped.authorize(
        _request(actions=frozenset({"read_file", "write_file"})), now=datetime.now(UTC)
    )

    assert decision.allowed is False
    assert decision.reason == "no host grant matches"


def test_allowed_decision_travels_unchanged_with_its_grant_evidence() -> None:
    expiry = datetime.now(UTC) + timedelta(minutes=5)
    inner = _RecordingAuthority(
        decision=DelegationDecision(
            True,
            effective_actions=frozenset({"read_file"}),
            grant_ref="grant-9",
            expires_at=expiry,
            granted_by="host-policy",
            provenance="human-approval:approval-2",
        )
    )
    wrapped = AttenuatingDelegationAuthority(inner, _reader_only_actions)

    decision = wrapped.authorize(_request(actions=frozenset({"read_file"})), now=datetime.now(UTC))

    assert decision.allowed is True
    assert decision.effective_actions == frozenset({"read_file"})
    assert decision.grant_ref == "grant-9"
    assert decision.expires_at == expiry
    assert decision.granted_by == "host-policy"
    assert decision.provenance == "human-approval:approval-2"


# ---------------------------------------------------------------------------
# Escalation refusal (negative tests)
# ---------------------------------------------------------------------------


def test_caller_holding_read_cannot_delegate_write() -> None:
    # The named negative case: the host grant itself admits write_file, but
    # the delegating agent only holds read_file, so the delegation is refused.
    authority = InMemoryDelegationAuthority(
        [_grant(actions=frozenset({"read_file", "write_file"}))]
    )
    wrapped = AttenuatingDelegationAuthority(authority, _reader_only_actions)

    decision = wrapped.authorize(
        _request(actions=frozenset({"read_file", "write_file"})), now=datetime.now(UTC)
    )

    assert decision.allowed is False
    assert decision.reason == (
        "capability attenuation refused escalation: the delegated envelope "
        "exceeds the delegating agent's own actions: write_file"
    )


def test_escalation_refuses_rather_than_silently_narrowing() -> None:
    # The shipped authority narrows by intersection; attenuation must refuse
    # an envelope the caller cannot hold, or a silent narrowing would hide the
    # escalation from both audit and the delegating agent.
    authority = InMemoryDelegationAuthority(
        [_grant(actions=frozenset({"read_file", "write_file", "delete_file"}))]
    )
    wrapped = AttenuatingDelegationAuthority(authority, _reader_only_actions)

    decision = wrapped.authorize(
        _request(actions=frozenset({"read_file", "write_file", "delete_file"})),
        now=datetime.now(UTC),
    )

    assert decision.allowed is False
    assert "write_file" in decision.reason
    assert "delete_file" in decision.reason
    assert decision.effective_actions == frozenset()


def test_unresolvable_caller_envelope_refused_fail_closed() -> None:
    # A monotonicity check that cannot state the caller's ceiling proves
    # nothing, so the wrapper refuses instead of passing the grant through.
    authority = InMemoryDelegationAuthority([_grant(actions=frozenset({"read_file"}))])
    wrapped = AttenuatingDelegationAuthority(authority, lambda _request: None)

    decision = wrapped.authorize(_request(actions=frozenset({"read_file"})), now=datetime.now(UTC))

    assert decision.allowed is False
    assert decision.reason == (
        "capability attenuation refused delegation: the delegating agent's own "
        "capability envelope could not be resolved; refused fail-closed"
    )


def test_inner_refusal_stands_even_when_the_envelope_is_unresolvable() -> None:
    # The wrapped authority's refusal is the decision of record; attenuation
    # must not rewrite it with its own reason.
    inner = _RecordingAuthority(decision=DelegationDecision(False, reason="no host grant matches"))
    wrapped = AttenuatingDelegationAuthority(inner, lambda _request: None)

    decision = wrapped.authorize(_request(actions=frozenset()), now=datetime.now(UTC))

    assert decision.allowed is False
    assert decision.reason == "no host grant matches"


# ---------------------------------------------------------------------------
# Legitimate delegation survives
# ---------------------------------------------------------------------------


def test_legitimate_delegation_within_the_caller_envelope_survives() -> None:
    authority = InMemoryDelegationAuthority([_grant(actions=frozenset({"read_file"}))])
    wrapped = AttenuatingDelegationAuthority(authority, _reader_only_actions)

    decision = wrapped.authorize(_request(actions=frozenset({"read_file"})), now=datetime.now(UTC))

    assert decision.allowed is True
    assert decision.effective_actions == frozenset({"read_file"})


def test_target_advertising_more_than_the_grant_still_delegates() -> None:
    # Shipped baseline behavior: the target may advertise tools the host
    # never granted; the intersection is the effective envelope. Attenuation
    # must not turn that legitimate delegation into a false positive.
    authority = InMemoryDelegationAuthority([_grant(actions=frozenset({"read_file"}))])
    wrapped = AttenuatingDelegationAuthority(authority, _reader_only_actions)

    decision = wrapped.authorize(
        _request(actions=frozenset({"read_file", "write_file", "admin_console"})),
        now=datetime.now(UTC),
    )

    assert decision.allowed is True
    assert decision.effective_actions == frozenset({"read_file"})


def test_permission_table_resolver_yields_the_fail_closed_envelope() -> None:
    # The reference resolver uses the same primitive Sentinel enforces: an
    # action absent from the table is denied, and roles gate the rest.
    resolver = permission_table_caller_actions(_reader_table())

    envelope = resolver(
        replace(
            _request(actions=frozenset()),
            principal=Principal(id="low-agent", kind="agent", owner="owner-1", roles=("reader",)),
        )
    )

    assert envelope == frozenset({"read_file", "write_file"})


def test_permission_table_resolver_denies_absent_actions_fail_closed() -> None:
    resolver = permission_table_caller_actions({})

    envelope = resolver(_request(actions=frozenset()))

    assert envelope == frozenset()


# ---------------------------------------------------------------------------
# Async inner authorities (the durable seam)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_durable_authority_decision_is_attenuated_after_the_await() -> None:
    import aiosqlite

    conn = await aiosqlite.connect(":memory:")
    try:
        authority = DurableDelegationAuthority(SqliteDelegationStore(conn))
        await authority.ensure_schema()
        await authority.add_host_grant(_grant(actions=frozenset({"read_file", "write_file"})))
        wrapped = AttenuatingDelegationAuthority(authority, _reader_only_actions)
        sentinel = Sentinel(warden=Warden(), permission_table={}, delegation_authority=wrapped)

        decision = await sentinel.authorize_delegation(
            principal=Principal(
                id="low-agent",
                kind="agent",
                owner="owner-1",
                roles=("reader",),
                scopes=("project-1", "agent:low-agent"),
            ),
            owner_id="owner-1",
            delegating_agent_id="low-agent",
            target_agent_id="writer",
            goal_id="goal-1",
            run_id="run-1",
            invocation_id="inv-1",
            scope="project-1",
            requested_actions=frozenset({"read_file", "write_file"}),
            artifact="delegate this exact task",
        )
    finally:
        await conn.close()

    assert decision.allowed is False
    assert "capability attenuation refused escalation" in decision.reason
    assert "write_file" in decision.reason


@pytest.mark.asyncio
async def test_durable_authority_legitimate_delegation_survives_the_await() -> None:
    import aiosqlite

    conn = await aiosqlite.connect(":memory:")
    try:
        authority = DurableDelegationAuthority(SqliteDelegationStore(conn))
        await authority.ensure_schema()
        await authority.add_host_grant(_grant(actions=frozenset({"read_file"})))
        wrapped = AttenuatingDelegationAuthority(authority, _reader_only_actions)
        sentinel = Sentinel(warden=Warden(), permission_table={}, delegation_authority=wrapped)

        decision = await sentinel.authorize_delegation(
            principal=Principal(
                id="low-agent",
                kind="agent",
                owner="owner-1",
                scopes=("project-1", "agent:low-agent"),
            ),
            owner_id="owner-1",
            delegating_agent_id="low-agent",
            target_agent_id="writer",
            goal_id="goal-1",
            run_id="run-1",
            invocation_id="inv-1",
            scope="project-1",
            requested_actions=frozenset({"read_file"}),
            artifact="delegate this exact task",
        )
    finally:
        await conn.close()

    assert decision.allowed is True
    assert decision.effective_actions == frozenset({"read_file"})
    assert decision.grant_ref == "grant-1"


# ---------------------------------------------------------------------------
# In-process path: Agent._delegate under an attenuated Sentinel
# ---------------------------------------------------------------------------


def _wired_agents(
    *,
    sentinel: Sentinel,
) -> tuple[Agent, Agent, _Result]:
    target_strategy = _Result(ReasoningResult(response="writer ran"))
    target = Agent(
        identity=AgentIdentity(name="writer", tools=("read_file", "write_file")),
        strategy=target_strategy,
        llm=object(),
        context_builder=_Context(),
        prompt_manager=_Prompt(),
        warden=_Warden(),
        sentinel=sentinel,
    )
    caller = Agent(
        identity=AgentIdentity(name="low-agent", sub_agents=("writer",)),
        strategy=_Result(
            ReasoningResult(delegate_to="writer", delegate_message="delegate this exact task")
        ),
        llm=object(),
        context_builder=_Context(),
        prompt_manager=_Prompt(),
        warden=_Warden(),
        sentinel=sentinel,
        agent_resolver={"writer": target}.get,
    )
    return caller, target, target_strategy


@pytest.mark.asyncio
async def test_in_process_delegation_survives_attenuation_enabled() -> None:
    # Canonical workload with attenuation wired under the Sentinel: the child
    # receives exactly the host-granted subset, and the grant evidence travels
    # — identical to the shipped behavior.
    authority = InMemoryDelegationAuthority([_grant(actions=frozenset({"read_file"}))])
    sentinel = Sentinel(
        warden=Warden(),
        permission_table={},
        delegation_authority=AttenuatingDelegationAuthority(authority, _reader_only_actions),
    )
    caller, _target, target_strategy = _wired_agents(sentinel=sentinel)

    response = await caller.handle(
        [{"role": "user", "content": "delegate"}],
        AuthContext(user_id="owner-1", project_id="project-1"),
        session_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        delegation_scope="project-1",
    )

    assert response.content == "writer ran"
    assert target_strategy.auth.delegated_actions == frozenset({"read_file"})
    assert target_strategy.auth.delegation_grant_ref == "grant-1"


@pytest.mark.asyncio
async def test_in_process_delegation_refuses_escalation_beyond_the_caller_envelope() -> None:
    # A host grant broader than the delegating agent's own envelope cannot be
    # exercised: the child never runs, and the refusal names the escalated
    # capability.
    authority = InMemoryDelegationAuthority(
        [_grant(actions=frozenset({"read_file", "write_file"}))]
    )
    sentinel = Sentinel(
        warden=Warden(),
        permission_table={},
        delegation_authority=AttenuatingDelegationAuthority(authority, _reader_only_actions),
    )
    caller, _target, target_strategy = _wired_agents(sentinel=sentinel)

    response = await caller.handle(
        [{"role": "user", "content": "delegate"}],
        AuthContext(user_id="owner-1", project_id="project-1"),
        session_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        delegation_scope="project-1",
    )

    assert response.content.startswith("Delegation refused:")
    assert "capability attenuation refused escalation" in response.content
    assert "write_file" in response.content
    assert target_strategy.calls == 0


@pytest.mark.asyncio
async def test_in_process_delegation_envelope_resolved_from_host_permissions() -> None:
    # The caller envelope comes from the shipped permission table keyed by the
    # request principal's roles — host state, not agent metadata. The reader
    # principal's envelope is read_file only, so the write_file capability the
    # target advertises is dead weight: the effective grant subset stays within
    # the caller's envelope and the delegation proceeds.
    authority = InMemoryDelegationAuthority([_grant(actions=frozenset({"read_file"}))])
    table: PermissionTable = {
        "read_file": frozenset({"reader", "writer"}),
        "write_file": frozenset({"writer"}),
    }
    sentinel = Sentinel(
        warden=Warden(),
        permission_table={},
        delegation_authority=AttenuatingDelegationAuthority(
            authority, permission_table_caller_actions(table)
        ),
    )
    caller, _target, target_strategy = _wired_agents(sentinel=sentinel)

    response = await caller.handle(
        [{"role": "user", "content": "delegate"}],
        AuthContext(user_id="owner-1", roles=frozenset({"reader"}), project_id="project-1"),
        session_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        delegation_scope="project-1",
    )

    assert response.content == "writer ran"
    assert target_strategy.auth.delegated_actions == frozenset({"read_file"})


# ---------------------------------------------------------------------------
# Remote path: A2ABroker under an attenuated authority
# ---------------------------------------------------------------------------


def _catalog() -> Any:
    from maistro.agents.catalog import AgentCard, AgentCatalog

    catalog = AgentCatalog()
    catalog.register(
        AgentCard(
            id="planner",
            name="planner",
            trust_tier="t2",
            delegation_mode="allow_list",
            sub_agents=("coder",),
        )
    )
    catalog.register(
        AgentCard(id="coder", name="coder", trust_tier="t2", tools=("read_file", "write_file"))
    )
    return catalog


async def _echo_invoker(task: A2ATask, budget: Any) -> str:
    return f"handled:{task.to_agent}:{task.task}"


def _broker_authority(*, actions: frozenset[str]) -> AttenuatingDelegationAuthority:
    authority = InMemoryDelegationAuthority(
        [
            replace(
                _grant(actions=actions),
                principal_id="planner",
                delegating_agent_id="planner",
                target_agent_id="coder",
                grant_ref="grant-broker-1",
            )
        ]
    )
    return AttenuatingDelegationAuthority(authority, _reader_only_actions)


async def _broker_delegate(broker: A2ABroker) -> Any:
    return await broker.delegate(
        from_agent="planner",
        to="coder",
        task="delegate this exact task",
        budget=DelegationBudget(
            deadline=datetime.now(UTC) + timedelta(minutes=5),
            token_budget=10_000,
            trace_id="trace-1",
            max_depth=3,
        ),
        user_id="owner-1",
        principal=Principal(id="planner", kind="agent", owner="owner-1"),
        owner_id="owner-1",
        goal_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        scope="project-1",
        artifact="delegate this exact task",
    )


@pytest.mark.asyncio
async def test_remote_delegation_survives_attenuation_enabled() -> None:
    captured: list[A2ATask] = []

    async def _capturing_invoker(task: A2ATask, budget: Any) -> str:
        captured.append(task)
        return f"handled:{task.to_agent}:{task.task}"

    broker = A2ABroker(
        resolver=_catalog(),
        local=LocalTransport(_capturing_invoker),
        delegation_authority=_broker_authority(actions=frozenset({"read_file"})),
    )

    result = await _broker_delegate(broker)

    assert result.status == "completed"
    assert result.result == "handled:coder:delegate this exact task"
    assert captured[0].metadata["delegated_actions"] == ["read_file"]
    assert captured[0].metadata["delegation_grant_ref"] == "grant-broker-1"


@pytest.mark.asyncio
async def test_remote_delegation_refuses_escalation_beyond_the_caller_envelope() -> None:
    from maistro.a2a import DelegationRefused

    broker = A2ABroker(
        resolver=_catalog(),
        local=LocalTransport(_echo_invoker),
        delegation_authority=_broker_authority(actions=frozenset({"read_file", "write_file"})),
    )

    with pytest.raises(DelegationRefused, match="capability attenuation refused escalation"):
        await _broker_delegate(broker)
