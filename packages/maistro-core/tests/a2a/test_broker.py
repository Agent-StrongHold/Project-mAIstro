"""Tests for the ADR-058 A2A broker — budgets, allow-lists, trust tiers (SPEC-182)."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from maistro.a2a import (
    A2ABroker,
    A2ATask,
    DelegationBudget,
    DelegationRefused,
    LocalTransport,
)
from maistro.a2a.broker import AgentInvoker, CardResolver, Transport, _tier_rank
from maistro.agents.catalog import AgentCard, AgentCatalog
from maistro.security.sentinel.authz_types import Principal
from maistro.security.sentinel.delegation import (
    DelegationGrant,
    InMemoryDelegationAuthority,
)


def _budget(**overrides: object) -> DelegationBudget:
    defaults: dict[str, object] = {
        "deadline": datetime.now(UTC) + timedelta(minutes=5),
        "token_budget": 10_000,
        "trace_id": "trace-1",
        "max_depth": 3,
    }
    defaults.update(overrides)
    return DelegationBudget(**defaults)  # type: ignore[arg-type]


def _catalog() -> AgentCatalog:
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
    catalog.register(AgentCard(id="coder", name="coder", trust_tier="t2"))
    catalog.register(AgentCard(id="reviewer", name="reviewer", trust_tier="t2"))
    catalog.register(AgentCard(id="admin", name="admin", trust_tier="t0"))
    catalog.register(
        AgentCard(
            id="open-agent",
            name="open-agent",
            trust_tier="t2",
            delegation_mode="allow_all",
        )
    )
    catalog.register(
        AgentCard(
            id="locked-agent",
            name="locked-agent",
            trust_tier="t2",
            delegation_mode="none",
        )
    )
    return catalog


async def _echo_invoker(task: A2ATask, budget: DelegationBudget) -> str:
    return f"handled:{task.to_agent}:{task.task}"


def _broker() -> A2ABroker:
    return A2ABroker(resolver=_catalog(), local=LocalTransport(_echo_invoker))


def _host_authority(*, artifact: str = "write tests") -> InMemoryDelegationAuthority:
    """A host-owned grant bound to planner -> coder for one exact artifact."""
    return InMemoryDelegationAuthority(
        [
            DelegationGrant(
                grant_ref="grant-1",
                principal_id="planner",
                owner_id="user-1",
                delegating_agent_id="planner",
                target_agent_id="coder",
                goal_id="goal-1",
                run_id="run-1",
                invocation_id="inv-1",
                scope="scope-1",
                action="agent.delegate",
                actions=frozenset(),
                artifact=artifact,
                expires_at=datetime.now(UTC) + timedelta(minutes=5),
                granted_by="host-policy",
                provenance="human-approval:approval-1",
            )
        ]
    )


def _principal() -> Principal:
    return Principal(id="planner", kind="agent", owner="user-1")


@pytest.mark.asyncio
async def test_local_delegate_returns_sub_agent_response() -> None:
    result = await _broker().delegate(
        from_agent="planner", to="coder", task="write tests", budget=_budget()
    )
    assert result.status == "completed"
    assert result.result == "handled:coder:write tests"
    assert result.error is None


@pytest.mark.asyncio
async def test_non_allow_listed_target_refused() -> None:
    with pytest.raises(DelegationRefused, match="may not delegate to 'reviewer'"):
        await _broker().delegate(from_agent="planner", to="reviewer", task="x", budget=_budget())


@pytest.mark.asyncio
async def test_delegation_mode_none_refused() -> None:
    with pytest.raises(DelegationRefused, match="delegation_mode=none"):
        await _broker().delegate(from_agent="locked-agent", to="coder", task="x", budget=_budget())


@pytest.mark.asyncio
async def test_allow_all_mode_permits_any_same_tier_target() -> None:
    result = await _broker().delegate(
        from_agent="open-agent", to="reviewer", task="x", budget=_budget()
    )
    assert result.status == "completed"


@pytest.mark.asyncio
async def test_depth_exhausted_refused() -> None:
    with pytest.raises(DelegationRefused, match="depth exhausted"):
        await _broker().delegate(
            from_agent="planner", to="coder", task="x", budget=_budget(max_depth=0)
        )


@pytest.mark.asyncio
async def test_deadline_passed_refused() -> None:
    past = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(DelegationRefused, match="deadline passed"):
        await _broker().delegate(
            from_agent="planner", to="coder", task="x", budget=_budget(deadline=past)
        )


@pytest.mark.asyncio
async def test_cycle_refused() -> None:
    with pytest.raises(DelegationRefused, match="circular delegation"):
        await _broker().delegate(
            from_agent="planner",
            to="coder",
            task="x",
            budget=_budget(chain=("orchestrator", "coder")),
        )


@pytest.mark.asyncio
async def test_token_budget_exhausted_refused() -> None:
    with pytest.raises(DelegationRefused, match="token budget exhausted"):
        await _broker().delegate(
            from_agent="planner", to="coder", task="x", budget=_budget(token_budget=0)
        )


@pytest.mark.asyncio
async def test_trust_tier_escalation_refused() -> None:
    with pytest.raises(DelegationRefused, match="trust-tier escalation"):
        await _broker().delegate(from_agent="open-agent", to="admin", task="x", budget=_budget())


@pytest.mark.asyncio
async def test_explicit_allow_list_cannot_override_trust_tier() -> None:
    """A manifest request cannot grant a higher-privilege target."""
    catalog = _catalog()
    catalog.register(
        AgentCard(
            id="ops",
            name="ops",
            trust_tier="t2",
            delegation_mode="allow_list",
            sub_agents=("admin",),
        )
    )
    broker = A2ABroker(resolver=catalog, local=LocalTransport(_echo_invoker))
    with pytest.raises(DelegationRefused, match="trust-tier escalation"):
        await broker.delegate(from_agent="ops", to="admin", task="x", budget=_budget())


@pytest.mark.asyncio
async def test_unknown_caller_and_target_refused() -> None:
    with pytest.raises(DelegationRefused, match="unknown calling agent"):
        await _broker().delegate(from_agent="ghost", to="coder", task="x", budget=_budget())
    with pytest.raises(DelegationRefused, match="unknown delegation target"):
        await _broker().delegate(from_agent="planner", to="ghost", task="x", budget=_budget())


@pytest.mark.asyncio
async def test_delegate_under_host_authority_records_the_grant() -> None:
    # When a host authority is wired, delegation is authorized by the grant
    # and the task carries the grant provenance to the transport.
    broker = A2ABroker(
        resolver=_catalog(),
        local=LocalTransport(_echo_invoker),
        delegation_authority=_host_authority(),
    )

    result = await broker.delegate(
        from_agent="planner",
        to="coder",
        task="write tests",
        budget=_budget(),
        user_id="user-1",
        principal=_principal(),
        owner_id="user-1",
        goal_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        scope="scope-1",
        artifact="write tests",
    )

    assert result.status == "completed"


@pytest.mark.asyncio
async def test_delegate_under_host_authority_requires_an_authenticated_principal() -> None:
    broker = A2ABroker(
        resolver=_catalog(),
        local=LocalTransport(_echo_invoker),
        delegation_authority=_host_authority(),
    )

    with pytest.raises(DelegationRefused, match="requires an authenticated agent principal"):
        await broker.delegate(
            from_agent="planner",
            to="coder",
            task="write tests",
            budget=_budget(),
            user_id="user-1",
            owner_id="user-1",
            goal_id="goal-1",
            run_id="run-1",
            invocation_id="inv-1",
            scope="scope-1",
            artifact="write tests",
        )


@pytest.mark.asyncio
async def test_delegate_under_host_authority_is_refused_without_a_matching_grant() -> None:
    broker = A2ABroker(
        resolver=_catalog(),
        local=LocalTransport(_echo_invoker),
        delegation_authority=_host_authority(artifact="a different task"),
    )

    with pytest.raises(DelegationRefused, match="host delegation refused"):
        await broker.delegate(
            from_agent="planner",
            to="coder",
            task="write tests",
            budget=_budget(),
            user_id="user-1",
            principal=_principal(),
            owner_id="user-1",
            goal_id="goal-1",
            run_id="run-1",
            invocation_id="inv-1",
            scope="scope-1",
            artifact="write tests",
        )


@pytest.mark.asyncio
async def test_sub_agent_failure_returns_failed_result() -> None:
    async def _boom(task: A2ATask, budget: DelegationBudget) -> str:
        raise RuntimeError("kaput")

    broker = A2ABroker(resolver=_catalog(), local=LocalTransport(_boom))
    result = await broker.delegate(from_agent="planner", to="coder", task="x", budget=_budget())
    assert result.status == "failed"
    assert result.error == "kaput"


def test_budget_spend_decrements_depth_and_appends_chain() -> None:
    budget = _budget(max_depth=2, chain=("a",))
    hop = budget.spend("b")
    assert hop.max_depth == 1
    assert hop.chain == ("a", "b")
    assert hop.trace_id == budget.trace_id


def _host_grant(
    *, principal_id: str = "planner", actions: frozenset[str] = frozenset({"read_file"})
) -> DelegationGrant:
    from datetime import UTC, datetime, timedelta

    return DelegationGrant(
        grant_ref="grant-broker-1",
        principal_id=principal_id,
        owner_id="owner-1",
        delegating_agent_id="planner",
        target_agent_id="coder",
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


@pytest.mark.asyncio
async def test_broker_host_authority_requires_principal() -> None:
    authority = InMemoryDelegationAuthority([_host_grant()])
    broker = A2ABroker(
        resolver=_catalog(), local=LocalTransport(_echo_invoker), delegation_authority=authority
    )
    with pytest.raises(
        DelegationRefused, match="host delegation requires an authenticated agent principal"
    ):
        await broker.delegate(
            from_agent="planner", to="coder", task="delegate this exact task", budget=_budget()
        )


@pytest.mark.asyncio
async def test_broker_host_authority_refused_without_grant() -> None:
    authority = InMemoryDelegationAuthority()
    broker = A2ABroker(
        resolver=_catalog(), local=LocalTransport(_echo_invoker), delegation_authority=authority
    )
    principal = Principal(id="planner", kind="agent", roles=(), scopes=(), owner="owner-1")
    with pytest.raises(DelegationRefused, match="host delegation refused"):
        await broker.delegate(
            from_agent="planner",
            to="coder",
            task="delegate this exact task",
            budget=_budget(),
            principal=principal,
            owner_id="owner-1",
            goal_id="goal-1",
            run_id="run-1",
            invocation_id="inv-1",
            scope="project-1",
            artifact="delegate this exact task",
        )


@pytest.mark.asyncio
async def test_broker_host_authority_grant_carries_effective_subset() -> None:
    authority = InMemoryDelegationAuthority([_host_grant(actions=frozenset({"read_file"}))])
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
    principal = Principal(id="planner", kind="agent", roles=(), scopes=(), owner="owner-1")
    captured: dict[str, object] = {}

    async def _capturing_invoker(task: A2ATask, budget: DelegationBudget) -> str:
        captured["metadata"] = dict(task.metadata)
        return f"handled:{task.to_agent}:{task.task}"

    broker2 = A2ABroker(
        resolver=catalog, local=LocalTransport(_capturing_invoker), delegation_authority=authority
    )
    result = await broker2.delegate(
        from_agent="planner",
        to="coder",
        task="delegate this exact task",
        budget=_budget(),
        principal=principal,
        owner_id="owner-1",
        goal_id="goal-1",
        run_id="run-1",
        invocation_id="inv-1",
        scope="project-1",
        artifact="delegate this exact task",
    )
    assert result.status == "completed"
    assert captured["metadata"]["delegated_actions"] == ["read_file"]
    assert captured["metadata"]["delegation_grant_ref"] == "grant-broker-1"


@pytest.mark.asyncio
async def test_broker_delegates_through_the_durable_async_authority(tmp_path) -> None:
    """The shipped durable authority decides asynchronously: the broker must

    await the decision and carry its grant, not treat the awaitable itself as
    the decision object (#845; the SQLite twin of the in-memory path).
    """
    import aiosqlite

    from maistro.security.sentinel.delegation_durable import (
        DurableDelegationAuthority,
        SqliteDelegationStore,
    )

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
    principal = Principal(id="planner", kind="agent", roles=(), scopes=(), owner="owner-1")
    captured: dict[str, object] = {}

    async def _capturing_invoker(task: A2ATask, budget: DelegationBudget) -> str:
        captured["metadata"] = dict(task.metadata)
        return f"handled:{task.to_agent}:{task.task}"

    conn = await aiosqlite.connect(tmp_path / "delegation.sqlite")
    try:
        authority = DurableDelegationAuthority(SqliteDelegationStore(conn))
        await authority.ensure_schema()
        await authority.add_host_grant(_host_grant(actions=frozenset({"read_file"})))
        broker = A2ABroker(
            resolver=catalog,
            local=LocalTransport(_capturing_invoker),
            delegation_authority=authority,
        )
        result = await broker.delegate(
            from_agent="planner",
            to="coder",
            task="delegate this exact task",
            budget=_budget(),
            principal=principal,
            owner_id="owner-1",
            goal_id="goal-1",
            run_id="run-1",
            invocation_id="inv-1",
            scope="project-1",
            artifact="delegate this exact task",
        )
    finally:
        await conn.close()

    assert result.status == "completed"
    assert captured["metadata"]["delegated_actions"] == ["read_file"]
    assert captured["metadata"]["delegation_grant_ref"] == "grant-broker-1"
    assert captured["metadata"]["delegation_granted_by"] == "host-policy"


@pytest.mark.asyncio
async def test_broker_durable_authority_refusal_names_the_host_reason(tmp_path) -> None:
    """An async refusal from the durable authority still refuses the hop, with

    the host's own reason surfaced — not a silent pass-through.
    """
    import aiosqlite

    from maistro.security.sentinel.delegation_durable import (
        DurableDelegationAuthority,
        SqliteDelegationStore,
    )

    principal = Principal(id="planner", kind="agent", roles=(), scopes=(), owner="owner-1")
    conn = await aiosqlite.connect(tmp_path / "delegation.sqlite")
    try:
        authority = DurableDelegationAuthority(SqliteDelegationStore(conn))
        await authority.ensure_schema()
        broker = A2ABroker(
            resolver=_catalog(), local=LocalTransport(_echo_invoker), delegation_authority=authority
        )
        with pytest.raises(DelegationRefused, match="no host grant matches this delegation"):
            await broker.delegate(
                from_agent="planner",
                to="coder",
                task="delegate this exact task",
                budget=_budget(),
                principal=principal,
                owner_id="owner-1",
                goal_id="goal-1",
                run_id="run-1",
                invocation_id="inv-1",
                scope="project-1",
                artifact="delegate this exact task",
            )
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_broker_budget_tier_protocol_and_policy_boundaries() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    budget = DelegationBudget(deadline=now + timedelta(minutes=5), token_budget=1, trace_id="tr-1")
    # Default max_depth == 3, frozen=True, spend decrements by 1 (3 -> 2, not 3 >> 1 == 1)
    assert budget.max_depth == 3
    with pytest.raises(FrozenInstanceError):
        budget.max_depth = 1  # type: ignore[misc]
    assert budget.spend("worker").max_depth == 2

    # Exact boundaries: max_depth=1 & token_budget=1 pass; negative values & exact deadline fail
    budget_one = DelegationBudget(
        deadline=now + timedelta(seconds=1), token_budget=1, trace_id="tr-1", max_depth=1
    )
    budget_one.check("worker", now=now)
    with pytest.raises(DelegationRefused, match="depth exhausted"):
        DelegationBudget(
            deadline=now + timedelta(minutes=1), token_budget=10, trace_id="tr-1", max_depth=-1
        ).check("worker", now=now)
    with pytest.raises(DelegationRefused, match="deadline passed"):
        DelegationBudget(deadline=now, token_budget=10, trace_id="tr-1", max_depth=2).check(
            "worker", now=now
        )
    with pytest.raises(DelegationRefused, match="token budget exhausted"):
        DelegationBudget(
            deadline=now + timedelta(minutes=1), token_budget=-1, trace_id="tr-1", max_depth=2
        ).check("worker", now=now)

    # Keyword-only API boundaries
    assert (
        inspect.signature(DelegationBudget.check).parameters["now"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(A2ABroker.__init__).parameters["resolver"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(A2ABroker.delegate).parameters["from_agent"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # @runtime_checkable protocols
    assert isinstance(AgentCatalog(), CardResolver)
    assert isinstance(_echo_invoker, AgentInvoker)
    assert isinstance(LocalTransport(_echo_invoker), Transport)

    # Unknown trust tier parses to rank 99
    assert _tier_rank("not-a-tier") == 99

    # Policy: unknown delegation_mode > "none" raises "unknown delegation_mode" (kills == -> >=)
    bad_caller = AgentCard(id="c", name="c", trust_tier="t1", delegation_mode="zzz_unknown")
    less_priv_target = AgentCard(id="t", name="t", trust_tier="t2")
    with pytest.raises(DelegationRefused, match="unknown delegation_mode"):
        A2ABroker._enforce_policy(bad_caller, less_priv_target)

    # Policy: delegating from MORE privileged (t1) to LESS privileged (t2) is allowed (kills < -> !=/is not)
    more_priv_caller = AgentCard(
        id="c",
        name="c",
        trust_tier="t1",
        delegation_mode="allow_all",
        tools=("shared", "caller_only"),
    )
    target_with_tools = AgentCard(
        id="t", name="t", trust_tier="t2", tools=("shared", "target_only")
    )
    A2ABroker._enforce_policy(more_priv_caller, target_with_tools)

    # Tool intersection (& not |, ^, -) and artifact fallback (artifact="" -> task)
    catalog = AgentCatalog()
    catalog.register(more_priv_caller)
    catalog.register(target_with_tools)
    captured_meta: dict[str, object] = {}
    captured_req: list[object] = []

    async def _cap_invoker(task: A2ATask, b: DelegationBudget) -> str:
        captured_meta.update(task.metadata)
        return "ok"

    class _AllowAuthority:
        def authorize(self, request, *, now=None):
            captured_req.append(request)

            class _Decision:
                allowed = True
                reason = ""
                effective_actions = frozenset({"shared"})
                grant_ref = "g-1"
                granted_by = "host"

            return _Decision()

    # Without authority: metadata carries caller.tools & target.tools == ["shared"]
    plain_broker = A2ABroker(resolver=catalog, local=LocalTransport(_cap_invoker))
    await plain_broker.delegate(from_agent="c", to="t", task="run-work", budget=_budget())
    assert captured_meta["delegated_actions"] == ["shared"]

    # With authority and empty artifact: request.artifact falls back to task ("run-work")
    auth_broker = A2ABroker(
        resolver=catalog,
        local=LocalTransport(_cap_invoker),
        delegation_authority=_AllowAuthority(),
    )
    await auth_broker.delegate(
        from_agent="c",
        to="t",
        task="run-work",
        budget=_budget(),
        principal=Principal(id="c", kind="agent", roles=(), scopes=(), owner="owner-1"),
        artifact="",
    )
    assert captured_req[0].artifact == "run-work"
