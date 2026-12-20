"""Tests for HarnessSessionManager — the harness_runner glue layer (SPEC-208)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.agents.spec.agent_spec import AgentRole, AgentSpec
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import InMemoryBindingStore
from maistro.capabilities.bootstrap import default_capability_registry
from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationDenied,
)
from maistro.capabilities.harness_manager import HarnessSessionManager, _Session
from maistro.capabilities.invocation import (
    CapabilityUnavailable,
    InMemoryInvocationStore,
    InvocationExecutionService,
)
from maistro.capabilities.slots.harness_runner import SLOT_NAME, HarnessInputBlocked
from maistro.capabilities.types import ProviderHealth, Unavailable
from maistro.events.envelope import InMemoryEventStore
from maistro.policy import AfterCountRule, SequencePolicyEngine
from maistro.policy.types import Decision, PolicyVerdict
from maistro.security._types import WardenVerdict


def _spec() -> AgentSpec:
    return AgentSpec(role=AgentRole.CODER, task_id="t", subtask_id="s", description="d")


class _StubWarden:
    def __init__(self, block_on: str | None = None) -> None:
        self.block_on = block_on

    async def scan(self, content: str, boundary: str) -> WardenVerdict:
        if self.block_on is not None and self.block_on in content:
            return WardenVerdict(clean=False, blocked=True, flags=("injection",))
        return WardenVerdict(clean=True)


class _FakeHarness:
    """A minimal healthy HarnessRunner whose send() echoes canned actions."""

    def __init__(
        self, *, healthy: bool = True, actions: list[dict[str, Any]] | None = None
    ) -> None:
        self._healthy = healthy
        self._actions = actions or []
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.streamed: list[str] = []
        self.sent: list[list[dict[str, Any]]] = []

    @property
    def name(self) -> str:
        return "fake"

    @property
    def slot(self) -> str:
        return SLOT_NAME

    @property
    def trust_tier(self) -> str:
        return "t2"

    def requires(self) -> tuple[str, ...]:
        return ()

    async def healthcheck(self):
        from maistro.capabilities.types import ProviderHealth

        return ProviderHealth(healthy=self._healthy)

    async def start_session(self, agent_spec: AgentSpec, *, workdir: str) -> str:
        sid = f"sess-{len(self.started)}"
        self.started.append(workdir)
        return sid

    async def send(self, session_id: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
        self.sent.append(messages)
        return {"role": "assistant", "content": "ok", "actions": list(self._actions)}

    async def stream(self, session_id: str) -> AsyncIterator[dict[str, Any]]:
        self.streamed.append(session_id)
        yield {"type": "token", "text": "x"}

    async def stop(self, session_id: str) -> None:
        self.stopped.append(session_id)


def _registry_with(harness: _FakeHarness):
    reg = default_capability_registry(entry_points=[])
    reg.register(harness)
    reg.activate(SLOT_NAME, "fake")
    return reg


def _governed_manager(
    harness: _FakeHarness,
    *,
    warden: Any,
    policy: SequencePolicyEngine | None = None,
) -> HarnessSessionManager:
    effects = new_effect_context(policy_evaluator=binding_scope_policy)
    binding = Binding(
        binding_id=f"test-harness-{id(harness)}",
        workspace_id="default",
        project_id="default",
        capability=SLOT_NAME,
        provider_name="fake",
    )
    effects.bindings.register(binding)
    return HarnessSessionManager(
        _registry_with(harness),
        warden=warden,
        policy=policy or SequencePolicyEngine([]),
        invocation_service=effects.invocations,
        invocation_binding=binding,
    )


async def test_start_returns_unavailable_when_no_provider():
    reg = default_capability_registry(entry_points=[])
    mgr = HarnessSessionManager(reg, warden=_StubWarden())
    result = await mgr.start(_spec(), workdir="/w")
    assert isinstance(result, Unavailable) and result.slot == SLOT_NAME


async def test_start_returns_unavailable_when_unhealthy():
    harness = _FakeHarness(healthy=False)
    mgr = _governed_manager(harness, warden=_StubWarden())
    assert isinstance(await mgr.start(_spec(), workdir="/w"), Unavailable)


async def test_missing_invocation_dependencies_fail_closed_without_provider_call():
    harness = _FakeHarness()
    mgr = HarnessSessionManager(_registry_with(harness), warden=_StubWarden())

    result = await mgr.start(_spec(), workdir="/w")

    assert isinstance(result, Unavailable)
    assert harness.started == []


async def test_policy_dependency_failure_denies_harness_start_without_provider_call():
    harness = _FakeHarness()

    async def broken_policy(_binding: Binding, _request: Any, _context: Any) -> PolicyVerdict:
        raise RuntimeError("policy store unavailable")

    effects = new_effect_context(policy_evaluator=broken_policy)
    binding = Binding(
        binding_id="binding-harness-policy-failure",
        workspace_id="default",
        project_id="default",
        capability=SLOT_NAME,
        provider_name="fake",
    )
    mgr = HarnessSessionManager(
        _registry_with(harness),
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
        invocation_service=effects.invocations,
        invocation_binding=binding,
    )

    result = await mgr.start(_spec(), workdir="/w")

    assert isinstance(result, Unavailable)
    assert harness.started == []


async def test_full_session_lifecycle_with_safety():
    harness = _FakeHarness()
    mgr = _governed_manager(harness, warden=_StubWarden(block_on="EVIL"))

    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)
    assert mgr.active_sessions() == [sid]
    assert harness.started == ["/w"]

    resp = await mgr.send(sid, [{"role": "user", "content": "hello"}])
    assert not isinstance(resp, Unavailable) and resp["content"] == "ok"

    with pytest.raises(HarnessInputBlocked):
        await mgr.send(sid, [{"role": "user", "content": "do EVIL"}])

    events = [e async for e in mgr.stream(sid)]
    assert events and events[0]["type"] == "token"

    await mgr.stop(sid)
    assert harness.stopped == [sid] and mgr.active_sessions() == []


async def test_send_and_stream_unknown_session():
    harness = _FakeHarness()
    mgr = _governed_manager(harness, warden=_StubWarden())
    assert isinstance(await mgr.send("nope", []), Unavailable)
    assert [e async for e in mgr.stream("nope")] == []


async def test_disable_after_start_re_resolves_without_provider_call():
    harness = _FakeHarness()
    registry = _registry_with(harness)
    effects = new_effect_context(policy_evaluator=binding_scope_policy)
    binding = Binding(
        binding_id="binding-harness-disable",
        workspace_id="default",
        project_id="default",
        capability=SLOT_NAME,
        provider_name="fake",
    )
    effects.bindings.register(binding)
    mgr = HarnessSessionManager(
        registry,
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
        invocation_service=effects.invocations,
        invocation_binding=binding,
        binding_store=effects.bindings,
    )
    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)
    registry.set_enabled(SLOT_NAME, False)

    result = await mgr.send(sid, [{"role": "user", "content": "later"}])

    assert isinstance(result, Unavailable)
    assert harness.sent == []


async def test_live_invocation_policy_change_denies_existing_session():
    harness = _FakeHarness()
    registry = _registry_with(harness)
    policy_state = {"allow": True}

    async def live_policy(_binding: Binding, _request: Any, _context: Any) -> PolicyVerdict:
        if policy_state["allow"]:
            return PolicyVerdict(Decision.ALLOW, reason="live policy allows", rule="test.live")
        return PolicyVerdict(Decision.DENY, reason="live policy revoked", rule="test.live")

    effects = new_effect_context(policy_evaluator=live_policy)
    binding = Binding(
        binding_id="binding-harness-live-policy",
        workspace_id="default",
        project_id="default",
        capability=SLOT_NAME,
        provider_name="fake",
    )
    effects.bindings.register(binding)
    mgr = HarnessSessionManager(
        registry,
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
        invocation_service=effects.invocations,
        invocation_binding=binding,
        binding_store=effects.bindings,
    )

    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)
    policy_state["allow"] = False

    result = await mgr.send(sid, [{"role": "user", "content": "later"}])

    assert isinstance(result, Unavailable)
    assert "live policy revoked" in result.reason
    assert harness.sent == []


class _BrokenGate:
    async def allow(self, action: dict[str, Any]) -> bool:
        raise RuntimeError("policy store unavailable")


async def test_policy_failure_denies_actions_without_allow_all_fallback():
    from maistro.capabilities.providers.harness_safety import SafeHarnessRunner

    harness = _FakeHarness(actions=[{"tool": "write"}])
    safe = SafeHarnessRunner(harness, warden=_StubWarden(), gate=_BrokenGate())
    response = await safe.send("s", [{"role": "user", "content": "clean"}])

    assert response["actions"] == []


async def test_policy_engine_gates_actions_per_session():
    harness = _FakeHarness(actions=[{"tool": "rm"}, {"tool": "ls"}])
    policy = SequencePolicyEngine([AfterCountRule("rm", threshold=0)])
    mgr = _governed_manager(harness, warden=_StubWarden(), policy=policy)

    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)
    resp = await mgr.send(sid, [{"role": "user", "content": "clean"}])
    assert not isinstance(resp, Unavailable)
    tools = [a["tool"] for a in resp["actions"]]
    assert tools == ["ls"]


async def test_revoked_binding_after_start_denies_stream_without_provider_call():
    harness = _FakeHarness()
    registry = _registry_with(harness)
    bindings = InMemoryBindingStore()
    binding = Binding(
        binding_id="binding-harness-stream",
        workspace_id="ws-1",
        project_id="project-1",
        capability=SLOT_NAME,
        provider_name="fake",
    )
    bindings.register(binding)

    async def allow(_binding: Binding, _request: Any, _context: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="harness-stream")

    governed = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=InMemoryEventStore(),
        policy_evaluator=allow,
    )
    mgr = HarnessSessionManager(
        registry,
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
        invocation_service=governed,
        invocation_binding=binding,
        binding_store=bindings,
    )

    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)
    await bindings.revoke(binding.binding_id)

    assert [event async for event in mgr.stream(sid)] == []
    assert harness.streamed == []
    events = await governed._events.list_stream("workspace:ws-1")
    assert events[-1].type == "capability.invocation.policy_decision"


async def test_send_invocation_preserves_safety_and_canonical_correlation():
    harness = _FakeHarness()
    mgr = _governed_manager(harness, warden=_StubWarden(block_on="EVIL"))
    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)

    event_store = InMemoryEventStore()

    async def allow(_binding: Binding, _request: Any, _context: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="harness-turn")

    governed = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=event_store,
        policy_evaluator=allow,
    )
    binding = Binding(
        binding_id="binding-harness",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability=SLOT_NAME,
        provider_name="fake",
        policy_refs=("harness-turn",),
    )

    response = await mgr.send_invocation(
        sid,
        [{"role": "user", "content": "hello"}],
        binding=binding,
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        effect_key="harness:turn:1",
        invocation_service=governed,
    )

    assert not isinstance(response, Unavailable)
    assert response["content"] == "ok"
    assert harness.sent == [[{"role": "user", "content": "hello"}]]
    events = await event_store.list_stream("workspace:ws-1")
    assert [event.type for event in events] == [
        "capability.invocation.policy_decision",
        "capability.invocation.completed",
    ]
    assert events[1].run_id == "run-1"
    assert events[1].node_run_id == "node-run-1"
    assert events[1].attempt_id == "attempt-1"
    assert events[1].invocation_id


async def test_cached_invocation_does_not_reemit_previously_gated_actions():
    harness = _FakeHarness(actions=[{"tool": "write", "path": "result.txt"}])
    mgr = _governed_manager(
        harness,
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
    )
    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)

    async def allow(_binding: Binding, _request: Any, _context: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="harness-turn")

    governed = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=InMemoryEventStore(),
        policy_evaluator=allow,
    )
    binding = Binding(
        binding_id="binding-harness-replay",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability=SLOT_NAME,
        provider_name="fake",
        policy_refs=("harness-turn",),
    )
    messages = [{"role": "user", "content": "write the result"}]

    first = await mgr.send_invocation(
        sid,
        messages,
        binding=binding,
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        effect_key="harness:turn:replay",
        invocation_service=governed,
    )
    replay = await mgr.send_invocation(
        sid,
        messages,
        binding=binding,
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-2",
        effect_key="harness:turn:replay",
        invocation_service=governed,
    )

    assert not isinstance(first, Unavailable)
    assert not isinstance(replay, Unavailable)
    assert first["actions"] == [{"tool": "write", "path": "result.txt"}]
    assert replay["content"] == "ok"
    assert replay["actions"] == []
    assert harness.sent == [messages]


async def _assert_harness_provider_and_stop_contracts(
    mgr: HarnessSessionManager, reg: Any, sid: str, binding: Binding
) -> None:
    # L309: candidate.provider_name and candidate.provider_name != safe.name
    # Empty provider_name allowed (kills AddNot); "aaa" < "fake" < "zzz" + non-interned "fake"
    assert not isinstance(
        await mgr._resolve_invocation_provider(
            sid, binding.model_copy(update={"provider_name": ""})
        ),
        Unavailable,
    )
    assert isinstance(
        await mgr._resolve_invocation_provider(
            sid, binding.model_copy(update={"provider_name": "aaa"})
        ),
        Unavailable,
    )
    assert isinstance(
        await mgr._resolve_invocation_provider(
            sid, binding.model_copy(update={"provider_name": "zzz"})
        ),
        Unavailable,
    )
    assert not isinstance(
        await mgr._resolve_invocation_provider(
            sid, binding.model_copy(update={"provider_name": "".join(["fa", "ke"])})
        ),
        Unavailable,
    )

    # L319: health.detail or "provider unhealthy" returns custom detail when present
    class _DetailUnhealthyHarness(_FakeHarness):
        def __init__(self) -> None:
            super().__init__()
            self._checks = 0

        async def healthcheck(self):
            self._checks += 1
            if self._checks == 1:
                return ProviderHealth(healthy=True)
            return ProviderHealth(healthy=False, detail="custom-health-detail")

    bad_h = _DetailUnhealthyHarness()
    bad_h_mgr = _governed_manager(bad_h, warden=_StubWarden(), policy=SequencePolicyEngine([]))
    bad_h_mgr._sessions["s-u"] = _Session(provider_name="fake")
    unhealthy_res = await bad_h_mgr._resolve_invocation_provider("s-u", binding)
    assert isinstance(unhealthy_res, Unavailable)
    assert unhealthy_res.reason == "custom-health-detail"

    # L428: stop() catches BOTH CapabilityUnavailable and InvocationDenied -> Unavailable
    for exc in (CapabilityUnavailable("cap-down"), InvocationDenied("denied")):

        class _RaisingService:
            def __init__(self, err: Exception) -> None:
                self._err = err

            async def invoke(self, **_kwargs: Any) -> Any:
                raise self._err

        stop_mgr = HarnessSessionManager(
            reg,
            warden=_StubWarden(),
            policy=SequencePolicyEngine([]),
            invocation_service=_RaisingService(exc),  # type: ignore[arg-type]
            invocation_binding=binding,
        )
        stop_mgr._sessions["s-stop"] = _Session(provider_name="fake")
        stop_res = await stop_mgr.stop("s-stop")
        assert isinstance(stop_res, Unavailable)
        assert str(exc) in stop_res.reason


async def test_harness_manager_mutation_contracts():
    # L46: _Session is frozen
    sess = _Session(provider_name="fake")
    with pytest.raises(FrozenInstanceError):
        sess.provider_name = "other"  # type: ignore[misc]

    # L57, L136, L150, L239: keyword-only separators (*,)
    harness = _FakeHarness(actions=[{"tool": "write"}])
    reg = _registry_with(harness)
    with pytest.raises(TypeError):
        HarnessSessionManager(reg, _StubWarden())  # type: ignore[misc]

    mgr = _governed_manager(harness, warden=_StubWarden(), policy=SequencePolicyEngine([]))
    with pytest.raises(TypeError):
        await mgr.start(_spec(), "/w")  # type: ignore[misc]
    binding = Binding(
        binding_id="b-kw",
        workspace_id="ws-1",
        project_id="p-1",
        node_id="n-1",
        capability=SLOT_NAME,
        provider_name="fake",
        policy_refs=("harness-turn",),
    )
    with pytest.raises(TypeError):
        await mgr._start_invocation(_spec(), "/w", binding)  # type: ignore[misc]
    with pytest.raises(TypeError):
        await mgr.send_invocation(
            "s",
            [],
            binding,
            "r",
            "nr",
            "a",
            "ek",
            mgr._invocation_service,  # type: ignore[misc,arg-type]
        )

    # L92: invocation_service set without invocation_binding -> Unavailable
    half_mgr = HarnessSessionManager(
        reg,
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
        invocation_service=mgr._invocation_service,
        invocation_binding=None,
    )
    assert isinstance(half_mgr._admission_unavailable(), Unavailable)

    # L360 & L405: direct calls to _stream_invocation / _stop_invocation fail assertion when one is None
    with pytest.raises(AssertionError):
        await half_mgr._stream_invocation("s")
    with pytest.raises(AssertionError):
        await half_mgr._stop_invocation("s")

    # L97 & L254: policy=None with gate_factory provided is ALLOWED (not refused)
    class _AllowGate:
        async def allow(self, _action: dict[str, Any]) -> bool:
            return True

    gf_mgr = HarnessSessionManager(
        reg,
        warden=_StubWarden(),
        policy=None,
        gate_factory=lambda _sid: _AllowGate(),
        invocation_service=mgr._invocation_service,
        invocation_binding=mgr._invocation_binding,
    )
    assert gf_mgr._admission_unavailable() is None
    sid_gf = await gf_mgr.start(_spec(), workdir="/w")
    assert isinstance(sid_gf, str)
    res_gf = await gf_mgr.send(sid_gf, [{"role": "user", "content": "hi"}])
    assert not isinstance(res_gf, Unavailable)

    # L111: _safe_for_session provider.name != session.provider_name (<, >, and non-interned ==)
    mgr._sessions["s-low"] = _Session(provider_name="aaa")  # "fake" > "aaa"
    assert isinstance(await mgr._safe_for_session("s-low"), Unavailable)
    mgr._sessions["s-high"] = _Session(provider_name="zzz")  # "fake" < "zzz"
    assert isinstance(await mgr._safe_for_session("s-high"), Unavailable)
    mgr._sessions["s-eq"] = _Session(provider_name="".join(["fa", "ke"]))
    assert not isinstance(await mgr._safe_for_session("s-eq"), Unavailable)

    # L189: non-str invocation.result returns Unavailable even when selected_name is set
    class _BadResultService:
        async def invoke(self, **kwargs: Any) -> Any:
            await kwargs["resolver"](kwargs["binding"])
            return SimpleNamespace(result=123, attempt_id=kwargs["attempt_id"])

    bad_res_mgr = HarnessSessionManager(
        reg,
        warden=_StubWarden(),
        policy=SequencePolicyEngine([]),
        invocation_service=_BadResultService(),  # type: ignore[arg-type]
        invocation_binding=binding,
    )
    assert isinstance(await bad_res_mgr.start(_spec(), workdir="/w"), Unavailable)

    # L220 (binding.capability != SLOT_NAME: <, >, non-interned ==) & L225 (config without creds)
    sid = await mgr.start(_spec(), workdir="/w")
    assert isinstance(sid, str)
    assert isinstance(
        mgr._bound_session(sid, binding.model_copy(update={"capability": "aaa"})), Unavailable
    )
    assert isinstance(
        mgr._bound_session(sid, binding.model_copy(update={"capability": "zzz"})), Unavailable
    )
    assert not isinstance(
        mgr._bound_session(
            sid, binding.model_copy(update={"capability": "".join(["harness", "_runner"])})
        ),
        Unavailable,
    )
    assert isinstance(
        mgr._bound_session(
            sid, binding.model_copy(update={"config": {"k": "v"}, "credential_refs": ()})
        ),
        Unavailable,
    )

    # L288: invocation.attempt_id == attempt_id (replay with stored > current kills Eq_GtE;
    # fresh with non-interned equal strings kills Eq_Is)
    async def allow(_binding: Binding, _request: Any, _context: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="allow")

    governed = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=InMemoryEventStore(),
        policy_evaluator=allow,
    )
    non_interned_att = "".join(["z_att", "_first"])
    first_z = await mgr.send_invocation(
        sid,
        [{"role": "user", "content": "go"}],
        binding=binding,
        run_id="r",
        node_run_id="nr",
        attempt_id=non_interned_att,
        effect_key="ek-cmp",
        invocation_service=governed,
    )
    assert not isinstance(first_z, Unavailable)
    assert first_z["actions"] == [{"tool": "write"}]

    replay_a = await mgr.send_invocation(
        sid,
        [{"role": "user", "content": "go"}],
        binding=binding,
        run_id="r",
        node_run_id="nr",
        attempt_id="a_second",  # "z_att_first" > "a_second" -> kills Eq_GtE
        effect_key="ek-cmp",
        invocation_service=governed,
    )
    assert not isinstance(replay_a, Unavailable)
    assert replay_a["actions"] == []

    # L288 Eq_Is: distinct equal attempt_id strings must still be treated as executed
    class _DistinctAttemptIdService:
        async def invoke(self, **kwargs: Any) -> Any:
            return SimpleNamespace(
                attempt_id="".join(["att", "_copy"]),
                result={"content": "ok", "actions": [{"tool": "write"}]},
            )

    copy_res = await mgr.send_invocation(
        sid,
        [{"role": "user", "content": "go"}],
        binding=binding,
        run_id="r",
        node_run_id="nr",
        attempt_id="".join(["att", "_copy"]),
        effect_key="ek-copy",
        invocation_service=_DistinctAttemptIdService(),  # type: ignore[arg-type]
    )
    assert not isinstance(copy_res, Unavailable)
    assert copy_res["actions"] == [{"tool": "write"}]
    await _assert_harness_provider_and_stop_contracts(mgr, reg, sid, binding)
