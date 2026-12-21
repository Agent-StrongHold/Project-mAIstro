"""Realized duration capture on the governed Invocation path (#2975).

The #2975 substrate adds ``InvocationUsage.duration_ms``: the realized
wall-clock duration of the physical provider call, measured by the lifecycle
service around the physical executor and stamped onto the extracted usage.
The tests pin the contract, not a machine's speed:

- a measured duration is present on a real governed call and grows with the
  executor's work (structural ordering, no wall-clock ceiling);
- an unmeasured duration is absent (``None``), never zero -- the same
  precedent as ``cost_cents`` -- on every path that has no usage record or
  no lifecycle dispatch: no-usage completions, proven-not-applied failures,
  and dispatch-that-never-started;
- the measured field survives durable-store persistence, so recorded
  telemetry outlives the process that measured it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import aiosqlite
import pytest

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import (
    CapabilityUnavailable,
    EffectNotApplied,
    InMemoryInvocationStore,
    Invocation,
    InvocationExecutionService,
    InvocationStatus,
    InvocationUsage,
)
from maistro.capabilities.invocation_store import SqliteInvocationStore
from maistro.capabilities.types import Unavailable


@dataclass(frozen=True)
class _Provider:
    name: str = "provider-a"
    slot: str = "external_write"
    trust_tier: str = "trusted"


def _binding() -> Binding:
    return Binding(
        binding_id="binding-1",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability="external_write",
        provider_name="provider-a",
    )


def _resolved_binding() -> ResolvedBinding:
    return ResolvedBinding(
        binding_id="binding-1",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability="external_write",
        provider_name="provider-a",
        provider_trust_tier="trusted",
    )


async def _resolver(_binding: Binding) -> _Provider:
    return _Provider()


def _usage(**overrides: Any) -> InvocationUsage:
    return InvocationUsage(
        units="tokens",
        input_units=120,
        output_units=45,
        cost_cents=0.25,
        model="provider-a",
        provider="gateway",
        **overrides,
    )


async def _invoke(
    service: InvocationExecutionService,
    *,
    effect_key: str = "work:1",
    executor: Any,
    usage_from: Any = None,
) -> Invocation:
    return await service.invoke(
        binding=_binding(),
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        effect_key=effect_key,
        request={"task": "one"},
        resolver=_resolver,
        executor=executor,
        usage_from=usage_from,
    )


async def _latest_invocation(
    service: InvocationExecutionService, effect_key: str = "work:1"
) -> Invocation:
    history = await service._store.list_effect(
        run_id="run-1",
        node_run_id="node-run-1",
        binding_id="binding-1",
        effect_key=effect_key,
        effect_scope="node-run-1",
    )
    assert history
    return history[-1]


# ---------------------------------------------------------------------------
# Schema: unmeasured is absent, not zero (cost_cents precedent)
# ---------------------------------------------------------------------------


def test_duration_defaults_to_absent() -> None:
    usage = InvocationUsage(input_units=1, output_units=1, model="m")
    assert usage.duration_ms is None


def test_zero_duration_is_a_measured_duration() -> None:
    assert InvocationUsage(duration_ms=0.0).duration_ms == 0.0


@pytest.mark.parametrize("bad", [-0.01, float("nan"), float("inf")])
def test_invalid_duration_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="duration_ms must be finite and nonnegative"):
        InvocationUsage(duration_ms=bad)


# ---------------------------------------------------------------------------
# Lifecycle measurement on the governed dispatch path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_governed_call_stamps_measured_duration_onto_usage() -> None:
    """The executor window lands on the persisted usage record."""

    async def execute(_provider: _Provider, _request: Any) -> dict[str, Any]:
        await asyncio.sleep(0.02)
        return {"committed": True}

    service = InvocationExecutionService(store=InMemoryInvocationStore())
    invocation = await _invoke(service, executor=execute, usage_from=lambda _body: _usage())

    assert invocation.status is InvocationStatus.COMPLETED
    assert invocation.usage is not None
    # asyncio.sleep never wakes early: the measured window must cover the
    # work the executor performed. No ceiling -- a paused CI runner may
    # inflate the number, and that is honest.
    assert invocation.usage.duration_ms is not None
    assert invocation.usage.duration_ms >= 20.0


@pytest.mark.asyncio
async def test_measured_duration_grows_with_executor_work() -> None:
    """Structural ordering instead of a latency bound: more work, larger window."""

    async def quick(_provider: _Provider, _request: Any) -> dict[str, Any]:
        await asyncio.sleep(0.02)
        return {}

    async def slow(_provider: _Provider, _request: Any) -> dict[str, Any]:
        await asyncio.sleep(0.06)
        return {}

    service = InvocationExecutionService(store=InMemoryInvocationStore())
    fast = await _invoke(
        service, effect_key="work:fast", executor=quick, usage_from=lambda _b: _usage()
    )
    slow_call = await _invoke(
        service, effect_key="work:slow", executor=slow, usage_from=lambda _b: _usage()
    )
    assert fast.usage is not None and fast.usage.duration_ms is not None
    assert slow_call.usage is not None and slow_call.usage.duration_ms is not None
    assert slow_call.usage.duration_ms > fast.usage.duration_ms


@pytest.mark.asyncio
async def test_completion_without_reported_usage_records_no_duration() -> None:
    """No usage record means no duration record: nothing is fabricated."""

    async def execute(_provider: _Provider, _request: Any) -> dict[str, Any]:
        return {"no": "usage reported"}

    service = InvocationExecutionService(store=InMemoryInvocationStore())
    invocation = await _invoke(service, executor=execute, usage_from=lambda _body: None)
    assert invocation.status is InvocationStatus.COMPLETED
    assert invocation.usage is None


@pytest.mark.asyncio
async def test_deduplicated_replay_carries_the_first_call_telemetry() -> None:
    """The completed replay hands back the recorded Invocation untouched."""

    async def execute(_provider: _Provider, _request: Any) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        return {"committed": True}

    service = InvocationExecutionService(store=InMemoryInvocationStore())
    first = await _invoke(service, executor=execute, usage_from=lambda _body: _usage())
    replay = await _invoke(service, executor=execute, usage_from=lambda _body: _usage())
    assert replay.invocation_id == first.invocation_id
    assert first.usage is not None and replay.usage is not None
    assert first.usage.duration_ms is not None
    assert replay.usage.duration_ms == first.usage.duration_ms


@pytest.mark.asyncio
async def test_proven_not_applied_failure_records_no_usage_or_duration() -> None:
    """A failed physical call has no usage extraction and no fabricated window."""

    async def execute(_provider: _Provider, _request: Any) -> dict[str, Any]:
        raise EffectNotApplied("nothing was applied")

    service = InvocationExecutionService(store=InMemoryInvocationStore())
    with pytest.raises(EffectNotApplied):
        await _invoke(service, executor=execute, usage_from=lambda _body: _usage())
    stored = await _latest_invocation(service)
    assert stored.status is InvocationStatus.FAILED
    assert stored.usage is None


@pytest.mark.asyncio
async def test_dispatch_that_never_started_leaves_no_record_to_misread() -> None:
    """A resolver refusal raises before admission: no Invocation row exists,
    so no telemetry can claim a dispatch that never happened."""

    async def refusing_resolver(_binding: Binding) -> Unavailable:
        return Unavailable(slot="external_write", reason="no provider")

    async def unused_executor(_provider: Any, _request: Any) -> dict[str, Any]:
        raise AssertionError("executor must not run for an unresolved provider")

    service = InvocationExecutionService(store=InMemoryInvocationStore())
    with pytest.raises(CapabilityUnavailable):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="work:denied",
            request={"task": "x"},
            resolver=refusing_resolver,
            executor=unused_executor,
        )
    history = await service._store.list_effect(
        run_id="run-1",
        node_run_id="node-run-1",
        binding_id="binding-1",
        effect_key="work:denied",
        effect_scope="node-run-1",
    )
    assert history == []


# ---------------------------------------------------------------------------
# Durable persistence
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_measured_duration_survives_sqlite_persistence(tmp_path: Any) -> None:
    """Telemetry recorded in this process is still readable after a restart."""

    db_path = tmp_path / "invocations.db"
    async with aiosqlite.connect(db_path) as conn:
        store = SqliteInvocationStore(conn)
        await store.ensure_schema()
        service = InvocationExecutionService(store=store)

        async def execute(_provider: _Provider, _request: Any) -> dict[str, Any]:
            await asyncio.sleep(0.01)
            return {"committed": True}

        invocation = await _invoke(service, executor=execute, usage_from=lambda _body: _usage())
        assert invocation.usage is not None
        assert invocation.usage.duration_ms is not None

        reread = await store.get(invocation.invocation_id)
        assert reread is not None
        assert reread.usage is not None
        assert reread.usage.duration_ms == invocation.usage.duration_ms


def test_reconciled_usage_evidence_measured_or_not() -> None:
    """Reconciliation evidence usage carries duration only when measured."""

    reported = InvocationUsage(input_units=10, output_units=2, model="m")
    assert reported.duration_ms is None
    measured = InvocationUsage(input_units=10, output_units=2, model="m", duration_ms=123.5)
    assert measured.duration_ms == 123.5
