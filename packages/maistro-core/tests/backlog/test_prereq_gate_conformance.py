"""One suite over all three prerequisite wait/wake registries (#3104).

The in-memory reference defines the contract; the SQLite and PostgreSQL legs
run the same bodies against the durable twins — because "the same protocol"
being a docstring is how durable twins drift. The PostgreSQL leg needs a real
*migrated* server (run `alembic upgrade head` against it) and skips without
one; ``MAISTRO_REQUIRE_PG_LEGS`` turns that skip into a failure in the jobs
that own a server.

What the suite pins is #3104's acceptance surface, on the real claim/lease
substrate: simultaneous requests for one scoped prerequisite resolve to one
item and one claim (#82/#100 atomic claims), every requester's wait is
durable, one landing wakes all waiters with the *same* verified evidence,
stale actors and superseded Goal updates are fenced, and death before
admission, after claim, and before wake delivery loses no coordination state.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.backlog.model import BacklogClaimError
from maistro.backlog.prereq_gate import (
    InMemoryPrereqGate,
    PrereqWait,
    PrereqWaitError,
    StaleWaiterRefused,
    SupersededGoalFenced,
    WakeAlreadyDelivered,
)
from maistro.backlog.prereq_gate_sqlite import SqlitePrereqGate
from maistro.backlog.prerequisites import (
    PrerequisiteCoordinator,
    PrerequisiteDedupeError,
    PrerequisiteRequest,
    prerequisite_tag,
)
from maistro.backlog.store import InMemoryBacklogStore
from maistro.testing.postgres import postgres_dsn

WS = "ws-prereq"
GOAL = "goal-shared"
#: The clock anchor for every test that must reason about lease expiry. It is
#: the real current time, not a fixed date: a fixed "now" drifts into the past
#: of the real clock and makes live-lease assertions order-dependent on the
#: wall clock instead of on the offsets each test actually controls.
T0 = datetime.now(UTC)


def request(
    requester: str,
    *,
    subject: str = "verify the corpus digest",
    input_revision: str = "rev-1",
    verifier_contract: str = "digest-v1",
    replication: bool = False,
    goal_revision: int = 7,
) -> PrerequisiteRequest:
    return PrerequisiteRequest(
        workspace_id=WS,
        goal_id=GOAL,
        goal_revision=goal_revision,
        subject=subject,
        input_revision=input_revision,
        verifier_contract=verifier_contract,
        replication=replication,
        requester=requester,
    )


@dataclass
class Harness:
    backlog: Any
    gate: Any
    #: Re-opens both stores on the same substrate (durable twins only); the
    #: previous connection/pool is closed so a "restart" really is one.
    reopen: Any = None

    async def coordinator(self) -> PrerequisiteCoordinator:
        return PrerequisiteCoordinator(self.backlog, self.gate)


async def _sqlite_harness(tmp_path: Any) -> Any:
    """Two store twins over one SQLite file, with a real reopen between."""
    import aiosqlite

    from maistro.backlog.sqlite_store import SqliteBacklogStore

    db_path = tmp_path / "prereq.db"

    async def _open() -> Any:
        conn = await aiosqlite.connect(db_path)
        backlog = SqliteBacklogStore(conn)
        gate = SqlitePrereqGate(conn, write_lock=backlog._write_lock)
        await backlog.ensure_schema()
        await gate.ensure_schema()
        return conn, backlog, gate

    conn, backlog, gate = await _open()
    holder: dict[str, Any] = {"conn": conn}

    async def _reopen() -> Any:
        previous = holder["conn"]
        if previous is not None:
            await previous.close()
        opened = await _open()
        holder["conn"] = opened[0]
        return opened

    return (
        Harness(backlog=backlog, gate=gate, reopen=_reopen),
        holder,
    )


async def _postgres_harness(dsn: str) -> Any:
    """Two store twins over one migrated PostgreSQL pool, with a real reopen."""
    asyncpg = pytest.importorskip("asyncpg")
    from maistro.backlog.pg_store import PgBacklogStore
    from maistro.backlog.prereq_gate_pg import PgPrereqGate

    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    backlog = PgBacklogStore(pool)
    gate = PgPrereqGate(pool)
    await gate.ensure_schema()
    holder: dict[str, Any] = {"pool": pool}

    async def _reopen() -> Any:
        previous = holder["pool"]
        if previous is not None:
            await previous.close()
        fresh = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
        holder["pool"] = fresh
        return None, PgBacklogStore(fresh), PgPrereqGate(fresh)

    return (
        Harness(backlog=backlog, gate=gate, reopen=_reopen),
        holder,
    )


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def harness(request, tmp_path):
    if request.param == "memory":
        yield Harness(backlog=InMemoryBacklogStore(), gate=InMemoryPrereqGate())
        return

    if request.param == "sqlite":
        made, holder = await _sqlite_harness(tmp_path)
        yield made
        active = holder["conn"]
        if active is not None:
            await active.close()
        return

    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError(
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL prerequisite-gate leg cannot run and must not be "
                "silently skipped"
            )
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    made, holder = await _postgres_harness(dsn)
    yield made
    active = holder["pool"]
    if active is not None:
        await active.close()


def _unique_workspace() -> str:
    return f"ws-{uuid.uuid4().hex[:10]}"


async def _fresh_workspace(h: Harness) -> str:
    """A unique workspace so PG legs never collide with a previous run."""
    ws = _unique_workspace()
    return ws


def _unique_item() -> str:
    """A per-test item id: durable legs share one migrated database across runs."""
    return f"item-{uuid.uuid4().hex[:10]}"


class TestGateContract:
    async def test_declare_wait_is_open_and_readable(self, harness: Harness) -> None:
        item = _unique_item()
        wait = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="verify the corpus digest",
        )
        assert wait.status == "open"
        assert wait.evidence_refs == ()
        assert (await harness.gate.wait(wait.wait_id)) is not None
        assert (await harness.gate.pending_wait(item, "lane-a")) is not None

    async def test_declare_twice_is_one_open_wait(self, harness: Harness) -> None:
        """A waiter re-declaring is idempotent, never a fork."""
        item = _unique_item()
        first = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        second = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        assert first.wait_id == second.wait_id
        assert len(await harness.gate.waits_for_item(item)) == 1

    async def test_redeclare_under_a_different_contract_forks_refused(
        self, harness: Harness
    ) -> None:
        item = _unique_item()
        await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        with pytest.raises(PrereqWaitError, match="fork"):
            await harness.gate.declare_wait(
                workspace_id=WS,
                item_id=item,
                waiter="lane-a",
                goal_id=GOAL,
                goal_revision=8,
                subject="s",
            )

    async def test_one_wake_delivers_the_same_evidence_to_every_waiter(
        self, harness: Harness
    ) -> None:
        """Two wakes referencing the same verified evidence — one landing."""
        item = _unique_item()
        for waiter in ("lane-a", "lane-b"):
            await harness.gate.declare_wait(
                workspace_id=WS,
                item_id=item,
                waiter=waiter,
                goal_id=GOAL,
                goal_revision=7,
                subject="s",
            )
        evidence = ("run-9/node-1/artifact",)
        fanout = await harness.gate.wake_item(
            item, evidence_refs=evidence, goal_revision=7, actor="lane-leader"
        )
        waits = await harness.gate.waits_for_item(item)
        assert sorted(fanout.woken) == sorted(w.wait_id for w in waits)
        assert all(w.status == "woken" for w in waits)
        assert all(w.evidence_refs == evidence for w in waits)
        assert len({w.evidence_refs for w in waits}) == 1, (
            "every wake cites the same verified evidence, not per-lane copies"
        )
        assert len({w.woken_at for w in waits}) == 1

    async def test_wake_without_evidence_refused(self, harness: Harness) -> None:
        item = _unique_item()
        await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        with pytest.raises(PrereqWaitError, match="evidence"):
            await harness.gate.wake_item(
                item, evidence_refs=(), goal_revision=7, actor="lane-leader"
            )

    async def test_stale_actor_cannot_consume_someone_elses_wake(self, harness: Harness) -> None:
        item = _unique_item()
        wait = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        await harness.gate.wake_item(
            item, evidence_refs=("e-1",), goal_revision=7, actor="lane-leader"
        )
        with pytest.raises(StaleWaiterRefused):
            await harness.gate.consume_wake(wait.wait_id, waiter="lane-stale")
        consumed = await harness.gate.consume_wake(wait.wait_id, waiter="lane-a")
        assert consumed.status == "consumed"
        assert consumed.evidence_refs == ("e-1",)

    async def test_consuming_an_open_or_fenced_wait_refused(self, harness: Harness) -> None:
        item = _unique_item()
        wait = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        with pytest.raises(PrereqWaitError, match="open"):
            await harness.gate.consume_wake(wait.wait_id, waiter="lane-a")

    async def test_superseded_goal_update_fences_every_wait(self, harness: Harness) -> None:
        """A landing under a revision nobody declared under fences, never wakes."""
        item = _unique_item()
        for waiter in ("lane-a", "lane-b"):
            await harness.gate.declare_wait(
                workspace_id=WS,
                item_id=item,
                waiter=waiter,
                goal_id=GOAL,
                goal_revision=7,
                subject="s",
            )
        with pytest.raises(SupersededGoalFenced):
            await harness.gate.wake_item(
                item, evidence_refs=("e-1",), goal_revision=6, actor="lane-leader"
            )
        waits = await harness.gate.waits_for_item(item)
        assert all(w.status == "fenced" for w in waits)
        assert all(w.evidence_refs == () for w in waits)

    async def test_mixed_fanout_wakes_matching_and_fences_stale(self, harness: Harness) -> None:
        item = _unique_item()
        await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-fresh",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-stale",
            goal_id=GOAL,
            goal_revision=6,
            subject="s",
        )
        fanout = await harness.gate.wake_item(
            item, evidence_refs=("e-1",), goal_revision=7, actor="lane-leader"
        )
        assert len(fanout.woken) == 1 and len(fanout.fenced) == 1
        by_waiter = {w.waiter: w for w in await harness.gate.waits_for_item(item)}
        assert by_waiter["lane-fresh"].status == "woken"
        assert by_waiter["lane-stale"].status == "fenced"

    async def test_redeclaring_while_a_wake_is_pending_returns_that_wake(
        self, harness: Harness
    ) -> None:
        """A woken-but-unconsumed wake is still pending: no second wait, no fork."""
        item = _unique_item()
        wait = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        await harness.gate.wake_item(
            item, evidence_refs=("e-1",), goal_revision=7, actor="lane-leader"
        )
        again = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        assert again.wait_id == wait.wait_id
        assert again.status == "woken"
        assert again.evidence_refs == ("e-1",)

    async def test_redeclare_after_consumption_starts_a_new_wait(self, harness: Harness) -> None:
        """A consumed wake no longer pends: re-declaring is fresh work worth waiting on."""
        item = _unique_item()
        wait = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        await harness.gate.wake_item(
            item, evidence_refs=("e-1",), goal_revision=7, actor="lane-leader"
        )
        await harness.gate.consume_wake(wait.wait_id, waiter="lane-a")
        fresh = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        assert fresh.wait_id != wait.wait_id
        assert fresh.status == "open"

    async def test_rewake_after_delivery_refused_first_landing_authoritative(
        self, harness: Harness
    ) -> None:
        item = _unique_item()
        wait = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        await harness.gate.wake_item(
            item, evidence_refs=("e-1",), goal_revision=7, actor="lane-leader"
        )
        with pytest.raises(WakeAlreadyDelivered):
            await harness.gate.wake_item(
                item, evidence_refs=("e-2",), goal_revision=7, actor="lane-leader"
            )
        # The waiter still holds exactly the first landing's evidence.
        found = await harness.gate.wait(wait.wait_id)
        assert found is not None and found.evidence_refs == ("e-1",)


class TestDurableSurvival:
    async def test_waits_wakes_and_consumption_survive_reopen(self, harness: Harness) -> None:
        """Death before wake delivery loses the wait, not the wake."""
        if harness.reopen is None:
            pytest.skip("the reference has no substrate to reopen")
        item = _unique_item()
        wait_a = await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-a",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        await harness.gate.declare_wait(
            workspace_id=WS,
            item_id=item,
            waiter="lane-b",
            goal_id=GOAL,
            goal_revision=7,
            subject="s",
        )
        conn, _backlog, gate = await harness.reopen()
        try:
            waits = await gate.waits_for_item(item)
            assert {w.waiter for w in waits} == {"lane-a", "lane-b"}
            await gate.wake_item(item, evidence_refs=("e-1",), goal_revision=7, actor="lane-leader")
            conn2, _backlog2, gate2 = await harness.reopen()
            try:
                consumed = await gate2.consume_wake(wait_a.wait_id, waiter="lane-a")
                assert consumed.status == "consumed"
                assert consumed.evidence_refs == ("e-1",)
            finally:
                if conn2 is not None:
                    await conn2.close()
        finally:
            if conn is not None:
                await conn.close()


class TestCoordinatorOnCanonicalStores:
    async def test_two_simultaneous_requests_one_item_one_claim_two_waits(
        self, harness: Harness
    ) -> None:
        """The #3104 headline: one claim, one admission target, two waits."""
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        first = await coordinator.ensure(request("lane-a").model_copy(update={"workspace_id": ws}))
        second = await coordinator.ensure(request("lane-b").model_copy(update={"workspace_id": ws}))
        assert first.item_id == second.item_id
        assert first.wait_id != second.wait_id
        leaders = [o for o in (first, second) if o.leader]
        assert len(leaders) == 1, "exactly one requester holds the claim"
        assert leaders[0].claim_id is not None
        waits = await harness.gate.waits_for_item(first.item_id)
        assert {w.waiter for w in waits} == {"lane-a", "lane-b"}
        items = await harness.backlog.list_items(ws, tag=prerequisite_tag(first.scope_key))
        assert [i.item_id for i in items] == [first.item_id], "one item per scope key"

    async def test_no_overspend_under_concurrent_requests(self, harness: Harness) -> None:
        """Five simultaneous requests spend one admission, not five."""
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        outcomes = await asyncio.gather(
            *(
                coordinator.ensure(request(f"lane-{i}").model_copy(update={"workspace_id": ws}))
                for i in range(5)
            )
        )
        assert len({o.item_id for o in outcomes}) == 1
        assert sum(1 for o in outcomes if o.leader) == 1
        waits = await harness.gate.waits_for_item(outcomes[0].item_id)
        assert len(waits) == 5
        items = await harness.backlog.list_items(ws, tag=prerequisite_tag(outcomes[0].scope_key))
        assert len(items) == 1

    async def test_different_contracts_stay_separate_lanes(self, harness: Harness) -> None:
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        first = await coordinator.ensure(
            request("lane-a", verifier_contract="digest-v1").model_copy(update={"workspace_id": ws})
        )
        second = await coordinator.ensure(
            request("lane-b", verifier_contract="digest-v2").model_copy(update={"workspace_id": ws})
        )
        assert first.item_id != second.item_id
        assert first.leader and second.leader, "separate lanes each hold their own claim"
        assert first.scope_key != second.scope_key

    async def test_goal_linkage_is_the_shared_goal(self, harness: Harness) -> None:
        item = "item-test_goal_linkage_is_the_shared_goal"
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        outcome = await coordinator.ensure(
            request("lane-a").model_copy(update={"workspace_id": ws})
        )
        item = await harness.backlog.get_item(outcome.item_id)
        assert item is not None
        assert item.goal_id == GOAL and item.goal_revision == 7
        wait = await harness.gate.wait(outcome.wait_id)
        assert wait is not None
        assert wait.goal_id == GOAL and wait.goal_revision == 7

    async def test_leader_lands_and_every_wake_references_the_same_evidence(
        self, harness: Harness
    ) -> None:
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        leader = await coordinator.ensure(request("lane-a").model_copy(update={"workspace_id": ws}))
        follower = await coordinator.ensure(
            request("lane-b").model_copy(update={"workspace_id": ws})
        )
        assert leader.leader is True and follower.leader is False
        item = await harness.backlog.get_item(leader.item_id)
        assert item is not None
        evidence = ("run-9/node-1/artifact",)
        woken = await coordinator.landed(
            leader,
            actor="lane-a",
            evidence_refs=evidence,
            expected_version=item.version,
            goal_revision=7,
        )
        assert woken == 2, "both requesters are woken by one landing"
        waits = await harness.gate.waits_for_item(leader.item_id)
        assert {w.status for w in waits} == {"woken"}
        assert {w.evidence_refs for w in waits} == {evidence}
        closed = await harness.backlog.get_item(leader.item_id)
        assert closed is not None and closed.closure is not None
        assert tuple(closed.closure.evidence_refs) == evidence
        consumed = await coordinator.consume(follower.wait_id, waiter="lane-b")
        assert consumed.evidence_refs == evidence

    async def test_landing_requires_holding_the_claim(self, harness: Harness) -> None:
        item = "item-test_landing_requires_holding_the_claim"
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        leader = await coordinator.ensure(request("lane-a").model_copy(update={"workspace_id": ws}))
        item = await harness.backlog.get_item(leader.item_id)
        assert item is not None
        with pytest.raises(PrerequisiteDedupeError, match="does not hold the active claim"):
            await coordinator.landed(
                leader,
                actor="lane-stale",
                evidence_refs=("e-1",),
                expected_version=item.version,
                goal_revision=7,
            )

    async def test_landing_without_evidence_refused(self, harness: Harness) -> None:
        item = "item-test_landing_without_evidence_refused"
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        leader = await coordinator.ensure(request("lane-a").model_copy(update={"workspace_id": ws}))
        item = await harness.backlog.get_item(leader.item_id)
        assert item is not None
        with pytest.raises(PrerequisiteDedupeError, match="evidence refs"):
            await coordinator.landed(
                leader,
                actor="lane-a",
                evidence_refs=(),
                expected_version=item.version,
                goal_revision=7,
            )

    async def test_superseded_goal_landing_closes_but_fences_all_waits(
        self, harness: Harness
    ) -> None:
        """A landing under a superseded revision delivers nothing and fails loudly."""
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        leader = await coordinator.ensure(request("lane-a").model_copy(update={"workspace_id": ws}))
        item = await harness.backlog.get_item(leader.item_id)
        assert item is not None
        with pytest.raises(SupersededGoalFenced):
            await coordinator.landed(
                leader,
                actor="lane-a",
                evidence_refs=("e-1",),
                expected_version=item.version,
                goal_revision=6,
            )
        waits = await harness.gate.waits_for_item(leader.item_id)
        assert all(w.status == "fenced" for w in waits)
        closed = await harness.backlog.get_item(leader.item_id)
        assert closed is not None and closed.closure is not None

    async def test_death_before_admission_frees_the_claim_to_the_next_requester(
        self, harness: Harness
    ) -> None:
        """A lapsed lease is reclaimable; the dead requester still holds its wait."""
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        dead = await coordinator.ensure(
            request("lane-a").model_copy(update={"workspace_id": ws}),
            lease_seconds=100,
            at=T0,
        )
        assert dead.leader is True
        next_at = T0 + timedelta(seconds=101)
        follower = await coordinator.ensure(
            request("lane-b").model_copy(update={"workspace_id": ws}), at=next_at
        )
        assert follower.leader is True, "the lapsed lease is reclaimed by the next requester"
        assert follower.item_id == dead.item_id
        waits = await harness.gate.waits_for_item(dead.item_id)
        assert {w.waiter for w in waits} == {"lane-a", "lane-b"}

    async def test_death_after_claim_before_wake_delivery_loses_nothing(
        self, harness: Harness
    ) -> None:
        """The claimed item, the wait, and the later wake all survive the crash."""
        if harness.reopen is None:
            pytest.skip("the reference has no substrate to reopen")
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        dead_leader = await coordinator.ensure(
            request("lane-a").model_copy(update={"workspace_id": ws})
        )
        await coordinator.ensure(request("lane-b").model_copy(update={"workspace_id": ws}))
        conn, backlog, gate = await harness.reopen()
        try:
            item = await backlog.get_item(dead_leader.item_id)
            assert item is not None and item.closure is None, "the item is still open work"
            waits = await gate.waits_for_item(dead_leader.item_id)
            assert {w.waiter for w in waits} == {"lane-a", "lane-b"}
            coordinator_after = PrerequisiteCoordinator(backlog, gate)
            # The leader died holding the claim; once its lease lapses, the
            # waiting follower re-claims the same item and lands the work.
            reclaimed = await coordinator_after.ensure(
                request("lane-b").model_copy(update={"workspace_id": ws}),
                at=T0 + timedelta(seconds=1000),
            )
            assert reclaimed.leader is True, "the lapsed lease of the dead leader is reclaimed"
            evidence = ("run-9/node-1/artifact",)
            woken = await coordinator_after.landed(
                reclaimed,
                actor="lane-b",
                evidence_refs=evidence,
                expected_version=item.version,
                goal_revision=7,
            )
            assert woken == 2
            conn2, _backlog2, gate2 = await harness.reopen()
            try:
                # The dead leader resumes after restart: its wake was woken
                # while it was down, and consuming it delivers the shared
                # verified evidence.
                consumed = await gate2.consume_wake(dead_leader.wait_id, waiter="lane-a")
                assert consumed.status == "consumed"
                assert consumed.evidence_refs == evidence, (
                    "the requester that died before wake delivery still resumes from the "
                    "shared verified evidence after restart"
                )
            finally:
                if conn2 is not None:
                    await conn2.close()
        finally:
            if conn is not None:
                await conn.close()

    async def test_stale_outcome_cannot_land_after_claim_moved(self, harness: Harness) -> None:
        item = "item-test_stale_outcome_cannot_land_after_claim_moved"
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        stale = await coordinator.ensure(
            request("lane-a").model_copy(update={"workspace_id": ws}),
            lease_seconds=1,
            at=T0,
        )
        successor = await coordinator.ensure(
            request("lane-b").model_copy(update={"workspace_id": ws}),
            at=T0 + timedelta(seconds=2),
        )
        assert successor.leader is True
        item = await harness.backlog.get_item(stale.item_id)
        assert item is not None
        with pytest.raises(PrerequisiteDedupeError, match="does not hold the active claim"):
            await coordinator.landed(
                stale,
                actor="lane-a",
                evidence_refs=("e-1",),
                expected_version=item.version,
                goal_revision=7,
            )

    async def test_claim_refusal_surfaces_for_a_second_active_claim_attempt(
        self, harness: Harness
    ) -> None:
        """The store's own atomic-claim rule is the dedupe's teeth."""
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        first = await coordinator.ensure(
            request("lane-a").model_copy(update={"workspace_id": ws}), at=T0
        )
        assert first.leader is True
        with pytest.raises(BacklogClaimError):
            await harness.backlog.claim_item(
                first.item_id, claimed_by="lane-b", at=T0 + timedelta(seconds=10)
            )

    async def test_pending_wait_finds_the_woken_wake_a_dead_worker_comes_back_to(
        self, harness: Harness
    ) -> None:
        """The restart resume point: open while waiting, woken once landed, gone once consumed."""
        ws = await _fresh_workspace(harness)
        coordinator = await harness.coordinator()
        leader = await coordinator.ensure(request("lane-a").model_copy(update={"workspace_id": ws}))
        follower = await coordinator.ensure(
            request("lane-b").model_copy(update={"workspace_id": ws})
        )
        waiting = await coordinator.pending_wait(leader.item_id, "lane-b")
        assert waiting is not None and waiting.status == "open"
        assert await coordinator.pending_wait(leader.item_id, "nobody") is None
        item = await harness.backlog.get_item(leader.item_id)
        assert item is not None
        await coordinator.landed(
            leader,
            actor="lane-a",
            evidence_refs=("e-1",),
            expected_version=item.version,
            goal_revision=7,
        )
        woken = await coordinator.pending_wait(leader.item_id, "lane-b")
        assert woken is not None and woken.status == "woken"
        assert woken.wait_id == follower.wait_id and woken.evidence_refs == ("e-1",)
        await coordinator.consume(follower.wait_id, waiter="lane-b")
        assert await coordinator.pending_wait(leader.item_id, "lane-b") is None


def _wait(**overrides: Any) -> PrereqWait:
    """An open wait, overridden per test into the shape under test."""
    base: dict[str, Any] = {
        "workspace_id": WS,
        "item_id": "item-model",
        "waiter": "lane-a",
        "goal_id": GOAL,
        "goal_revision": 7,
        "subject": "s",
    }
    return PrereqWait(**(base | overrides))


class TestWaitModelInvariants:
    """The status/evidence/timestamp shape a wait may take, on every construction path."""

    def test_open_wait_refuses_evidence(self) -> None:
        with pytest.raises(ValueError, match="carries no evidence"):
            _wait(evidence_refs=("e-1",))

    def test_woken_wait_requires_its_evidence(self) -> None:
        with pytest.raises(ValueError, match="carries the evidence"):
            _wait(status="woken", woken_at=T0)

    def test_open_wait_refuses_a_wake_timestamp(self) -> None:
        with pytest.raises(ValueError, match="has exactly"):
            _wait(woken_at=T0)

    def test_fenced_wait_refuses_evidence_and_timestamps(self) -> None:
        with pytest.raises(ValueError, match="carries no evidence"):
            _wait(status="fenced", evidence_refs=("e-1",))
        with pytest.raises(ValueError, match="has exactly"):
            _wait(status="fenced", woken_at=T0)

    def test_woken_wait_refuses_a_consumption_timestamp(self) -> None:
        with pytest.raises(ValueError, match="has exactly"):
            _wait(status="woken", evidence_refs=("e-1",), woken_at=T0, consumed_at=T0)

    def test_consumed_wait_needs_both_timestamps(self) -> None:
        with pytest.raises(ValueError, match="has exactly"):
            _wait(status="consumed", evidence_refs=("e-1",), woken_at=T0)
        ok = _wait(status="consumed", evidence_refs=("e-1",), woken_at=T0, consumed_at=T0)
        assert ok.status == "consumed"

    def test_naive_timestamps_are_normalized_to_utc_on_every_path(self) -> None:
        naive = T0.replace(tzinfo=None)
        direct = _wait(declared_at=naive)
        validated = PrereqWait.model_validate(_wait(declared_at=naive).model_dump())
        for wait in (direct, validated):
            assert wait.declared_at.tzinfo is UTC
            assert wait.declared_at == T0

    def test_blank_identity_refused(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            _wait(waiter="   ")
