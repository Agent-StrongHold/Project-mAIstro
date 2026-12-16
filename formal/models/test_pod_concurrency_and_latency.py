"""I35: Per-pod concurrency ceilings, latency isolation, anti-starvation & async store races.

Verifies the structural invariants that keep a single Python/asyncio pod
responsive and free of cross-session corruption under high concurrent load:

1. ``LaneGate`` concurrency ceilings & permit conservation: across Hypothesis-
   generated randomized schedules of ``LIVE``/``BACKGROUND`` callers, exceptions,
   and mid-flight ``CancelledError`` (both while queued and while holding), peak
   total in-flight NEVER exceeds ``total``, neither lane ever encroaches on the
   other's reserved floor, and zero permits leak after drain.
2. Structural per-pod latency isolation (zero head-of-line blocking): when
   ``BACKGROUND`` batch work saturates 100% of its capacity and queues 30
   waiters behind a held barrier, ``LIVE`` interactive requests enter AND
   complete strictly BEFORE the ``BACKGROUND`` barrier releases. Symmetric
   reverse proof ensures sustained ``LIVE`` traffic never starves the
   ``BACKGROUND`` floor.
3. Strict ``(tier_rank, FIFO)`` wakeup ordering on the shared pool.
4. ``RunConcurrencyLimits`` (``per_principal``, ``per_workspace``, ``system``)
   under concurrent ``InMemoryRunStore`` bursts: noisy principals/workspaces
   cannot starve unrelated tenants, and parked ``WAITING``/``PAUSED`` runs
   release their admission slots.
5. Per-session isolation & async store conservation: concurrent
   ``InMemorySessionStore``, ``InMemoryQuotaTracker``, and
   ``CanonicalInvocationUsageRecorder`` bursts maintain zero cross-session
   leakage, exact token/request conservation, and exact-once invocation charging.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import Invocation, InvocationStatus, InvocationUsage
from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.quota.billing import cycle_key
from maistro.quota.recorder import CanonicalInvocationUsageRecorder
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro.quota.usage_log import InMemoryUsageLog
from maistro.runs import InMemoryRunStore, RunStatus
from maistro.runs.concurrency import RunConcurrencyExceeded, RunConcurrencyLimits
from maistro.sessions.store import InMemorySessionStore
from maistro.tasks.lanes import Lane, LaneGate
from maistro.types.session import SessionConfig


@given(
    total=st.integers(min_value=3, max_value=8),
    live_res=st.integers(min_value=1, max_value=3),
    bg_res=st.integers(min_value=1, max_value=2),
    ops=st.lists(
        st.tuples(
            st.sampled_from([Lane.LIVE, Lane.BACKGROUND]),
            st.sampled_from(["P0", "P1", "P2", "P5"]),
            st.sampled_from(["ok", "raise", "cancel"]),
        ),
        min_size=6,
        max_size=24,
    ),
)
@settings(max_examples=35)
def test_lane_gate_preserves_ceilings_floors_and_never_leaks_permits(
    total: int,
    live_res: int,
    bg_res: int,
    ops: list[tuple[Lane, str, str]],
) -> None:
    if live_res + bg_res > total:
        bg_res = max(0, total - live_res)
    if live_res == 0 and total - live_res - bg_res == 0:
        return
    if bg_res == 0 and total - live_res - bg_res == 0:
        return

    async def _exercise() -> None:
        gate = LaneGate(total, live_reserved=live_res, background_reserved=bg_res)
        peak_total = 0
        peak_live = 0
        peak_bg = 0

        async def _worker(lane: Lane, tier: str, mode: str) -> None:
            nonlocal peak_total, peak_live, peak_bg
            async with gate.hold(lane, tier):
                live_now = gate.held(Lane.LIVE)
                bg_now = gate.held(Lane.BACKGROUND)
                peak_live = max(peak_live, live_now)
                peak_bg = max(peak_bg, bg_now)
                peak_total = max(peak_total, live_now + bg_now)
                # Structural invariants checked at every admitted point.
                assert live_now + bg_now <= total
                assert live_now <= total - bg_res
                assert bg_now <= total - live_res
                await asyncio.sleep(0)
                if mode == "raise":
                    raise RuntimeError("simulated worker failure")

        tasks = [asyncio.create_task(_worker(lane, tier, mode)) for lane, tier, mode in ops]
        # Let initial admissions happen, then cancel any tasks marked "cancel".
        await asyncio.sleep(0)
        for task, (_, _, mode) in zip(tasks, ops, strict=True):
            if mode == "cancel" and not task.done():
                task.cancel()

        results = await asyncio.gather(*tasks, return_exceptions=True)
        for res, (_, _, mode) in zip(results, ops, strict=True):
            if mode == "ok":
                assert res is None
            elif mode == "raise":
                assert isinstance(res, RuntimeError)
            else:
                assert res is None or isinstance(res, asyncio.CancelledError)

        # Zero leaked permits and zero dangling waiters after drain.
        assert gate.held(Lane.LIVE) == 0
        assert gate.held(Lane.BACKGROUND) == 0
        assert gate.stats()["waiting"] == 0
        assert peak_total <= total
        assert peak_live <= total - bg_res
        assert peak_bg <= total - live_res

    asyncio.run(_exercise())


@pytest.mark.asyncio
async def test_lane_gate_structural_live_latency_isolation_under_background_saturation() -> None:
    """Structural anti-starvation & per-pod latency isolation proof (no wall-clock flakes):

    Saturate 100% of BACKGROUND capacity (total - live_reserved) and queue 30
    additional BACKGROUND P5 waiters behind a held barrier. LIVE requests MUST
    acquire the reserved LIVE floor and complete strictly BEFORE the BACKGROUND
    barrier is released.
    """
    gate = LaneGate(total=6, live_reserved=2, background_reserved=1)
    bg_barrier = asyncio.Event()
    bg_admitted = asyncio.Event()
    bg_in_flight = 0
    bg_completed_before_barrier = 0

    async def _bg_job() -> None:
        nonlocal bg_in_flight, bg_completed_before_barrier
        async with gate.hold(Lane.BACKGROUND, "P5"):
            bg_in_flight += 1
            if bg_in_flight == 4:  # total(6) - live_reserved(2) == 4
                bg_admitted.set()
            await bg_barrier.wait()
            bg_completed_before_barrier += 1

    # 4 running BACKGROUND jobs + 30 queued BACKGROUND waiters = 34 total.
    bg_tasks = [asyncio.create_task(_bg_job()) for _ in range(34)]
    await bg_admitted.wait()
    await asyncio.sleep(0)
    assert gate.held(Lane.BACKGROUND) == 4
    assert gate.stats()["waiting"] == 30

    # Now fire 6 sequential batches of 2 LIVE interactive requests while BACKGROUND is frozen.
    live_completed = 0

    async def _live_request() -> None:
        nonlocal live_completed
        async with gate.hold(Lane.LIVE, "P0"):
            assert gate.held(Lane.LIVE) <= 2
            await asyncio.sleep(0)
            live_completed += 1

    for _ in range(6):
        await asyncio.gather(_live_request(), _live_request())

    # Every single LIVE request completed while 34 BACKGROUND jobs were saturated & blocked!
    assert live_completed == 12
    assert bg_completed_before_barrier == 0

    bg_barrier.set()
    await asyncio.gather(*bg_tasks)
    assert gate.held(Lane.LIVE) == 0
    assert gate.held(Lane.BACKGROUND) == 0


@pytest.mark.asyncio
async def test_lane_gate_symmetric_background_anti_starvation_under_live_saturation() -> None:
    """Symmetric proof: sustained LIVE saturation cannot starve background_reserved."""
    gate = LaneGate(total=5, live_reserved=2, background_reserved=1)
    live_barrier = asyncio.Event()
    live_admitted = asyncio.Event()
    live_in_flight = 0

    async def _live_hog() -> None:
        nonlocal live_in_flight
        async with gate.hold(Lane.LIVE, "P0"):
            live_in_flight += 1
            if live_in_flight == 4:  # total(5) - background_reserved(1) == 4
                live_admitted.set()
            await live_barrier.wait()

    live_tasks = [asyncio.create_task(_live_hog()) for _ in range(10)]
    await live_admitted.wait()
    await asyncio.sleep(0)
    assert gate.held(Lane.LIVE) == 4

    bg_done = False

    async def _bg_worker() -> None:
        nonlocal bg_done
        async with gate.hold(Lane.BACKGROUND, "P5"):
            bg_done = True

    await _bg_worker()
    assert bg_done is True

    live_barrier.set()
    await asyncio.gather(*live_tasks)
    assert gate.held(Lane.LIVE) == 0
    assert gate.held(Lane.BACKGROUND) == 0


@pytest.mark.asyncio
async def test_lane_gate_shared_pool_strict_tier_then_fifo_wakeup_order() -> None:
    """Queued waiters on the shared pool wake strictly by (tier_rank, FIFO)."""
    gate = LaneGate(total=3, live_reserved=1, background_reserved=1)
    release = asyncio.Event()
    holders_ready = asyncio.Event()
    held_count = 0

    async def _holder() -> None:
        nonlocal held_count
        async with gate.hold(Lane.BACKGROUND, "P2"):
            held_count += 1
            if held_count == 2:  # bg_reserved(1) + shared(1) = 2
                holders_ready.set()
            await release.wait()

    holders = [asyncio.create_task(_holder()) for _ in range(2)]
    await holders_ready.wait()

    wake_order: list[str] = []

    async def _waiter(label: str, tier: str) -> None:
        async with gate.hold(Lane.BACKGROUND, tier):
            wake_order.append(label)

    # Enqueue in deliberately scrambled priority order with ties within P1 and P2.
    waiters = []
    for label, tier in (
        ("p5-first", "P5"),
        ("p2-a", "P2"),
        ("p1-a", "P1"),
        ("p0-only", "P0"),
        ("p2-b", "P2"),
        ("p1-b", "P1"),
    ):
        waiters.append(asyncio.create_task(_waiter(label, tier)))
        await asyncio.sleep(0)

    release.set()
    await asyncio.gather(*holders, *waiters)
    assert wake_order == ["p0-only", "p1-a", "p1-b", "p2-a", "p2-b", "p5-first"]


@pytest.mark.asyncio
async def test_run_concurrency_limits_isolate_principals_workspaces_and_parked_runs() -> None:
    """Per-pod RunConcurrencyLimits enforce per_principal, per_workspace, and system
    caps under concurrent bursts without cross-tenant starvation."""
    projects = InMemoryProjectScopeStore()
    r1 = await projects.create_root("ws-alpha")
    p1 = await projects.create(workspace_id="ws-alpha", parent_project_id=r1.project_id, name="p1")
    r2 = await projects.create_root("ws-beta")
    p2 = await projects.create(workspace_id="ws-beta", parent_project_id=r2.project_id, name="p2")

    limits = RunConcurrencyLimits(per_principal=2, per_workspace=3, system=5)
    store = InMemoryRunStore(project_store=projects, concurrency_limits=limits)

    def _graph(ws: str, proj: str, idx: int) -> Graph:
        return Graph(
            workspace_id=ws,
            project_id=proj,
            name=f"g-{ws}-{idx}",
            nodes=[Node(node_id="n1", node_type="noop")],
        )

    async def _try_admit(ws: str, proj: str, principal: str, idx: int) -> str | None:
        try:
            run = await store.create_run(
                _graph(ws, proj, idx),
                initial_status=RunStatus.QUEUED,
                actor_principal_id=principal,
            )
            return run.run_id
        except RunConcurrencyExceeded:
            return None

    # Noisy principal-1 fires 6 concurrent runs in ws-alpha -> capped at per_principal=2.
    p1_ids = [
        rid
        for rid in await asyncio.gather(*(_try_admit("ws-alpha", p1.project_id, "principal-1", i) for i in range(6)))
        if rid is not None
    ]
    assert len(p1_ids) == 2

    # Principal-2 in the SAME workspace still gets admitted up to per_workspace=3 (1 slot left).
    p2_ids = [
        rid
        for rid in await asyncio.gather(*(_try_admit("ws-alpha", p1.project_id, "principal-2", i) for i in range(4)))
        if rid is not None
    ]
    assert len(p2_ids) == 1

    # Unrelated ws-beta is NOT blocked by saturated ws-alpha -> gets 2 slots up to system=5.
    beta_ids = [
        rid
        for rid in await asyncio.gather(*(_try_admit("ws-beta", p2.project_id, "principal-3", i) for i in range(4)))
        if rid is not None
    ]
    assert len(beta_ids) == 2

    # Parking one run in ws-alpha (QUEUED -> RUNNING -> PAUSED) releases its slot immediately!
    parked_id = p1_ids[0]
    await store.transition_run(parked_id, RunStatus.RUNNING)
    await store.transition_run(parked_id, RunStatus.PAUSED)
    replacement = await _try_admit("ws-alpha", p1.project_id, "principal-1", 99)
    assert replacement is not None


@given(
    session_batches=st.lists(
        st.tuples(
            st.sampled_from(["sess-a", "sess-b", "sess-c", "sess-d"]),
            st.sampled_from(["user", "assistant"]),
            st.text(min_size=1, max_size=24, alphabet=st.characters(min_codepoint=97, max_codepoint=122)),
        ),
        min_size=8,
        max_size=40,
    )
)
@settings(max_examples=30)
def test_concurrent_per_session_store_isolation_and_conservation(
    session_batches: list[tuple[str, str, str]],
) -> None:
    """Concurrent multi-session appends with jitter maintain strict per-session
    isolation (zero cross-session message leakage) and exact capacity bounds."""

    async def _exercise() -> None:
        store = InMemorySessionStore(config=SessionConfig(max_messages=100, ttl_seconds=3600))
        expected_by_session: dict[str, list[tuple[str, str]]] = {}
        for idx, (sid, role, body) in enumerate(session_batches):
            tagged = f"{sid}:{idx}:{body}"
            expected_by_session.setdefault(sid, []).append((role, tagged))

        async def _writer(sid: str, role: str, tagged: str) -> None:
            await asyncio.sleep(0)
            await store.append_messages(sid, [{"role": role, "content": tagged}])

        await asyncio.gather(
            *(_writer(sid, role, tagged) for sid, entries in expected_by_session.items() for role, tagged in entries)
        )

        for sid, expected_entries in expected_by_session.items():
            history = await store.get_history(sid)
            assert len(history) == len(expected_entries)
            for msg in history:
                assert msg["role"] in ("user", "assistant")
                assert msg["content"].startswith(f"{sid}:"), "cross-session leakage detected"
            assert sorted((m["role"], m["content"]) for m in history) == sorted(expected_entries)

    asyncio.run(_exercise())


@given(
    recordings=st.lists(
        st.tuples(
            st.sampled_from(["prov-a", "prov-b"]),
            st.sampled_from(["daily", "monthly"]),
            st.integers(min_value=0, max_value=500),
            st.integers(min_value=0, max_value=500),
        ),
        min_size=5,
        max_size=30,
    )
)
@settings(max_examples=30)
def test_concurrent_quota_tracker_exact_conservation(
    recordings: list[tuple[str, str, int, int]],
) -> None:
    """Concurrent record_usage bursts match sequential totals with zero lost updates."""

    async def _exercise() -> None:
        tracker = InMemoryQuotaTracker()

        async def _rec(prov: str, cycle: str, inp: int, out: int) -> None:
            await asyncio.sleep(0)
            await tracker.record_usage(prov, cycle, inp, out)

        await asyncio.gather(*(_rec(*r) for r in recordings))

        expected: dict[tuple[str, str], tuple[int, int, int]] = {}
        for prov, cycle, inp, out in recordings:
            ck = cycle_key(cycle)
            ei, eo, ec = expected.get((prov, ck), (0, 0, 0))
            expected[(prov, ck)] = (ei + inp, eo + out, ec + 1)

        usage = await tracker.get_all_usage()
        assert len(usage) == len(expected)
        for row in usage:
            key = (row["provider"], row["cycle_key"])
            ei, eo, ec = expected[key]
            assert row["input_tokens"] == ei
            assert row["output_tokens"] == eo
            assert row["total_tokens"] == ei + eo
            assert row["request_count"] == ec

    asyncio.run(_exercise())


@pytest.mark.asyncio
async def test_concurrent_duplicate_invocation_recording_charges_exactly_once() -> None:
    """20 concurrent duplicate terminalizations of the same Invocation charge once."""

    @dataclass(frozen=True)
    class _Prov:
        name: str = "prov-dedup"
        slot: str = "model.chat"
        trust_tier: str = "trusted"

    binding = Binding(
        binding_id="b-dedup",
        workspace_id="ws-dedup",
        project_id="proj-dedup",
        capability="model.chat",
    )
    inv = Invocation(
        invocation_id="inv-once-1",
        run_id="run-once",
        node_run_id="nr-once",
        attempt_id="att-once",
        effect_key="eff-once",
        binding=ResolvedBinding.from_provider(binding, _Prov()),
        status=InvocationStatus.COMPLETED,
        finished_at=datetime.now(UTC),
        usage=InvocationUsage(units="tokens", input_units=120, output_units=80),
    )

    log = InMemoryUsageLog()
    tracker = InMemoryQuotaTracker()
    recorder = CanonicalInvocationUsageRecorder(log, tracker, billing_cycle="monthly")

    await asyncio.gather(*(recorder.record(inv) for _ in range(20)))

    usage = await tracker.get_all_usage()
    assert len(usage) == 1
    assert usage[0]["input_tokens"] == 120
    assert usage[0]["output_tokens"] == 80
    assert usage[0]["total_tokens"] == 200
    assert usage[0]["request_count"] == 1
