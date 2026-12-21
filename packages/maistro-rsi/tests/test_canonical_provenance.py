"""RSI cycles on the canonical Run -> NodeRun -> Attempt spine (#50 / epic #552).

Every test here answers the same question against the real canonical
substrate (the same ``InMemoryRunStore`` spine conformance holds to): when
an RSI campaign runs with provenance wired, which canonical Run did each
cycle execute under, and where is its evidence durable?
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from maistro.graph.definitions import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.lifecycle import (
    InvalidLifecycleTransition,
    StaleLeaseRenewal,
    transition_path,
)
from maistro.runs.model import (
    AcceptedNodeOutcome,
    AttemptResult,
    AttemptStatus,
    CancellationCause,
    RunStatus,
)
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.runs.store import InMemoryRunStore, StaleExecutionFence
from maistro_rsi.canonical_provenance import (
    RSI_ADMISSION_SOURCE,
    RSI_BUDGET_KEY,
    RSI_CAMPAIGN_ID_KEY,
    RSI_CYCLE_EXECUTOR_ID,
    RSI_CYCLE_ID_KEY,
    RSI_WORK_ITEM_ID_KEY,
    CanonicalCycleRecord,
    RsiCycleProvenance,
    RsiProvenanceError,
    executor_result,
)
from maistro_rsi.coordinator import ExecutionReport
from maistro_rsi.htr import HypothesisEvidence

WORKSPACE = "rsi-provenance-test"


async def _provenance() -> tuple[RsiCycleProvenance, InMemoryRunStore, str]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(WORKSPACE)
    runs = InMemoryRunStore(project_store=projects)
    return (
        RsiCycleProvenance(runs, workspace_id=WORKSPACE, project_id=root.project_id),
        runs,
        root.project_id,
    )


class TestAdmitCycle:
    async def test_admit_files_one_canonical_run_with_rsi_provenance(self):
        provenance, _, project_id = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="improve the router",
            actor_principal_id="human:op-1",
            budget={"max_cycles": 3},
            work_item_id="eng-001",
        )
        assert run.status is RunStatus.CREATED
        assert run.workspace_id == WORKSPACE
        assert run.project_id == project_id
        assert run.provenance[ADMISSION_SOURCE] == RSI_ADMISSION_SOURCE
        assert run.provenance[RSI_CAMPAIGN_ID_KEY] == "camp-1"
        assert run.provenance[RSI_CYCLE_ID_KEY] == "cycle-1"
        assert run.provenance[RSI_BUDGET_KEY] == {"max_cycles": 3}
        assert run.provenance[RSI_WORK_ITEM_ID_KEY] == "eng-001"
        # The immutable Graph snapshot alone states what the cycle was asked
        # to do: the objective rides the node definition, not a private log.
        node = run.graph.materialize().nodes[0]
        assert node.parameters["objective"] == "improve the router"

    async def test_admit_is_idempotent_per_cycle_id(self):
        provenance, runs, _ = await _provenance()
        first = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        again = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        assert first.run_id == again.run_id
        all_runs = [
            run
            for status in RunStatus
            for run in await runs.list_by_status(status, limit=100, project_id=first.project_id)
        ]
        assert len({r.run_id for r in all_runs}) == 1

    async def test_goal_binding_is_carried_through_and_both_or_neither(self):
        provenance, _, _ = await _provenance()
        bound = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-goal",
            objective="o",
            actor_principal_id="human:op-1",
            goal_id="goal-7",
            goal_revision=3,
        )
        assert bound.goal_id == "goal-7"
        assert bound.goal_revision == 3
        with pytest.raises(RsiProvenanceError, match="both-or-neither"):
            await provenance.admit_cycle(
                campaign_id="camp-1",
                cycle_id="cycle-half",
                objective="o",
                actor_principal_id="human:op-1",
                goal_id="goal-7",
            )

    async def test_admit_requires_attribution_and_non_empty_ids(self):
        provenance, _, _ = await _provenance()
        with pytest.raises(RsiProvenanceError, match="actor_principal_id"):
            await provenance.admit_cycle(
                campaign_id="c", cycle_id="cy", objective="o", actor_principal_id="  "
            )
        with pytest.raises(RsiProvenanceError, match="cycle_id"):
            await provenance.admit_cycle(
                campaign_id="c", cycle_id="", objective="o", actor_principal_id="a"
            )


class TestRunCycle:
    async def test_cycle_executes_as_one_attempt_with_durable_result(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="objective text",
            actor_principal_id="human:op-1",
        )
        record = await provenance.run_cycle(run, lambda: _return_value({"score": 0.9}))

        assert isinstance(record, CanonicalCycleRecord)
        assert record.run_id == run.run_id
        assert record.run_status == RunStatus.COMPLETED.value
        assert record.node_run_status == RunStatus.COMPLETED.value
        assert record.attempt_status == AttemptStatus.COMPLETED.value
        # The Attempt is the record: the report is durable in the RunStore.
        attempt = (await runs.list_attempts(record.node_run_id))[-1]
        assert attempt.result == {"score": 0.9}

    async def test_cycle_failure_is_durable_and_propagates(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-fail",
            objective="objective",
            actor_principal_id="human:op-1",
        )

        async def _boom() -> None:
            raise RuntimeError("cycle exploded")

        with pytest.raises(RuntimeError, match="cycle exploded"):
            await provenance.run_cycle(run, _boom)
        stored = await runs.get_run(run.run_id)
        assert stored is not None and stored.status is RunStatus.FAILED
        node_runs = await runs.list_node_runs(run.run_id)
        assert node_runs[0].status is RunStatus.FAILED

    async def test_run_cycle_refuses_a_terminal_run(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        await runs.transition_run(run.run_id, RunStatus.CANCELLED)
        with pytest.raises(RsiProvenanceError, match="already terminal"):
            await provenance.run_cycle(run, lambda: _return_value(None))


async def _return_value(value: object) -> object:
    return value


class TestRecordCompletedCycle:
    async def test_observed_outcome_becomes_canonical_evidence(self):
        provenance, runs, _ = await _provenance()
        record = await provenance.record_completed_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-observed",
            objective="observed objective",
            actor_principal_id="human:op-1",
            outcome={"index": 1, "changed": True, "tests_passed": True},
        )
        assert record.completed
        attempt = (await runs.list_attempts(record.node_run_id))[-1]
        assert attempt.result == {"index": 1, "changed": True, "tests_passed": True}

    async def test_failed_cycle_records_failure_never_success(self):
        provenance, _, _ = await _provenance()
        record = await provenance.record_completed_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-bad",
            objective="o",
            actor_principal_id="human:op-1",
            outcome={},
            failed=True,
            error="tests failed",
        )
        assert not record.completed
        assert record.run_status == RunStatus.FAILED.value
        assert record.attempt_status == AttemptStatus.FAILED.value

    async def test_sync_facade_refuses_a_live_event_loop(self):
        provenance, _, _ = await _provenance()
        with pytest.raises(RsiProvenanceError, match="live event loop"):
            provenance.record_completed_cycle_sync(
                campaign_id="c",
                cycle_id="cy",
                objective="o",
                actor_principal_id="a",
                outcome={},
            )


class TestWrapExecutor:
    async def test_sqlite_backend_returns_the_executor_report_object(self, tmp_path):
        """The durable Attempt is JSON, the caller's report is not (#552).

        SqliteRunStore (and PgRunStore) round-trip the Attempt result through
        `evidence_json`, so a read-back is a plain dict — `HtrCoordinator.run`
        would then trip on `report.evidence` after the first executed cycle.
        The wrap must return the executor's own report object while the spine
        still persists the payload.
        """
        aiosqlite = pytest.importorskip("aiosqlite")
        from maistro.runs.sqlite_store import SqliteRunStore

        projects = InMemoryProjectScopeStore()
        root = await projects.create_root(WORKSPACE)
        conn = await aiosqlite.connect(tmp_path / "runs.db")
        runs = SqliteRunStore(conn, project_store=projects)
        await runs.ensure_schema()
        try:
            provenance = RsiCycleProvenance(
                runs, workspace_id=WORKSPACE, project_id=root.project_id
            )
            report = ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=True, benchmarks_won=1, battles=2, improved=True
                ),
                diff="diff --git a/x b/x",
            )

            async def executor(context):
                return report

            wrapped = provenance.wrap_executor(
                executor,
                campaign_id="camp-1",
                actor_principal_id="human:op-1",
            )
            from maistro_rsi.coordinator import HtrContext
            from maistro_rsi.htr import HypothesisTree

            tree = HypothesisTree("root idea")
            returned = await wrapped(
                HtrContext(node=tree.nodes[tree.root_id], insights=[], tree=tree)
            )
            # The executor's own object, attribute access intact: exactly what
            # `HtrCoordinator.run` consumes (`report.evidence`, `report.diff`).
            assert returned is report
            assert returned.evidence.improved is True
            assert returned.diff == "diff --git a/x b/x"
            # The durable Attempt still carries the payload (dict after the
            # JSON round-trip), so provenance loses nothing.
            run = await provenance.find_cycle("camp-1", tree.root_id)
            assert run is not None
            node_runs = await runs.list_node_runs(run.run_id)
            attempt = (await runs.list_attempts(node_runs[0].node_run_id))[-1]
            payload = attempt.result
            assert isinstance(payload, dict)
            assert payload["evidence"]["improved"] is True
            assert payload["diff"] == "diff --git a/x b/x"
        finally:
            await conn.close()

    async def test_every_executor_call_is_one_canonical_cycle(self):
        provenance, runs, _ = await _provenance()
        records: list[CanonicalCycleRecord] = []
        calls: list[str] = []

        async def executor(context):
            calls.append(context.node.hypothesis)
            return {"report": context.node.id}

        wrapped = provenance.wrap_executor(
            executor,
            campaign_id="camp-1",
            actor_principal_id="human:op-1",
            records=records,
        )
        # Two contexts = two cycles, each its own Run.
        from maistro_rsi.coordinator import HtrContext
        from maistro_rsi.htr import HypothesisTree

        tree = HypothesisTree("root idea")
        node_a = tree.expand(tree.root_id, "refine alpha")
        report_a = await wrapped(HtrContext(node=tree.nodes[tree.root_id], insights=[], tree=tree))
        node_b_id = node_a.id
        report_b = await wrapped(HtrContext(node=tree.nodes[node_b_id], insights=[], tree=tree))

        assert report_a == {"report": tree.root_id}
        assert report_b == {"report": node_b_id}
        assert calls == ["root idea", "refine alpha"]
        assert len(records) == 2
        assert {r.cycle_id for r in records} == {tree.root_id, node_b_id}
        assert all(r.completed for r in records)
        # Distinct canonical Runs, one per cycle.
        assert len({r.run_id for r in records}) == 2
        # The report is read back from the durable Attempt, not a side channel.
        attempt = (await runs.list_attempts(records[0].node_run_id))[-1]
        assert attempt.result == {"report": tree.root_id}


class TestFindCycle:
    async def test_find_cycle_resolves_only_the_named_cycle(self):
        provenance, _, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-2",
            objective="o",
            actor_principal_id="human:op-1",
        )
        found = await provenance.find_cycle("camp-1", "cycle-1")
        assert found is not None and found.run_id == run.run_id
        assert await provenance.find_cycle("camp-1", "cycle-missing") is None
        assert await provenance.find_cycle("other-campaign", "cycle-1") is None


class TestDurableFencing:
    """Fencing composed on the durable SQLite spine (#2952).

    The in-memory fixtures prove the seam's behavior; these tests prove it
    against the store a durable profile actually runs on: a writer that lost
    its lease — or never held it — can neither complete the Attempt nor renew
    its way back in, and RSI's own receipt path carries exactly the token the
    fence accepts.
    """

    async def _durable(self, tmp_path):
        aiosqlite = pytest.importorskip("aiosqlite")
        from maistro.runs.sqlite_store import SqliteRunStore

        projects = InMemoryProjectScopeStore()
        root = await projects.create_root(WORKSPACE)
        conn = await aiosqlite.connect(str(tmp_path / "runs.db"))
        runs = SqliteRunStore(conn, project_store=projects)
        await runs.ensure_schema()
        provenance = RsiCycleProvenance(runs, workspace_id=WORKSPACE, project_id=root.project_id)
        return provenance, runs, conn

    async def _launched_attempt(self, provenance, runs, *, holder: str, ttl_seconds: int | None):
        """One RSI cycle admitted and driven to a RUNNING, leased Attempt."""
        run = await provenance.admit_cycle(
            campaign_id="camp-fence",
            cycle_id=f"cy-{holder}",
            objective="fenced cycle",
            actor_principal_id="human:op-1",
        )
        node_id = run.graph.materialize().nodes[0].node_id
        await provenance._resume_for_execution(run)
        node_run = await runs.create_node_run(run.run_id, node_id=node_id)
        for status in transition_path(node_run.status, RunStatus.RUNNING):
            node_run = await runs.transition_node_run(node_run.node_run_id, status)
        kwargs: dict[str, object] = {"executor_id": RSI_CYCLE_EXECUTOR_ID, "lease_holder": holder}
        if ttl_seconds is not None:
            kwargs["lease_ttl"] = timedelta(seconds=ttl_seconds)
        attempt = await runs.create_attempt(node_run.node_run_id, **kwargs)  # type: ignore[arg-type]
        lease = attempt.execution_lease
        assert lease is not None
        token = lease.fencing_token
        await runs.transition_attempt(
            attempt.attempt_id, AttemptStatus.RUNNING, fencing_token=token
        )
        return run, node_run, attempt, token

    async def test_a_non_holder_cannot_complete_the_attempt(self, tmp_path):
        provenance, runs, conn = await self._durable(tmp_path)
        try:
            _run, node_run, attempt, token = await self._launched_attempt(
                provenance, runs, holder="holder-a", ttl_seconds=None
            )
            with pytest.raises(StaleExecutionFence, match="execution fence"):
                await runs.transition_attempt(
                    attempt.attempt_id,
                    AttemptStatus.COMPLETED,
                    result={"stolen": True},
                    fencing_token="not-the-holder",
                )
            # Refused, and unchanged: the Attempt is still the holder's RUNNING work.
            stored = (await runs.list_attempts(node_run.node_run_id))[0]
            assert stored.status is AttemptStatus.RUNNING
            assert stored.result is None
            # The rightful holder completes it with the token the lease minted.
            done = await runs.transition_attempt(
                attempt.attempt_id,
                AttemptStatus.COMPLETED,
                result={"ok": True},
                fencing_token=token,
            )
            assert done.status is AttemptStatus.COMPLETED
        finally:
            await conn.close()

    async def test_lease_loss_fences_the_lost_holder_from_the_replacement(self, tmp_path):
        """A lapsed lease is reclaimed, the node re-executes under a new
        holder — and the lost holder's completion write is fenced out."""
        provenance, runs, conn = await self._durable(tmp_path)
        try:
            _run, node_run, attempt_a, token_a = await self._launched_attempt(
                provenance, runs, holder="holder-a", ttl_seconds=30
            )
            # The lease lapses; the recovery sweep settles the lost Attempt.
            reclaimed = await runs.reclaim_expired_attempt(
                attempt_a.attempt_id,
                now=datetime.now(UTC) + timedelta(seconds=60),
            )
            assert reclaimed is not None
            assert reclaimed.status is AttemptStatus.CANCELLED
            assert reclaimed.cancellation_cause is CancellationCause.RECOVERED
            # The lost holder cannot complete what it lost, even with its own
            # still-valid-looking token: the Attempt is settled by recovery.
            with pytest.raises(InvalidLifecycleTransition, match="illegal transition"):
                await runs.transition_attempt(
                    attempt_a.attempt_id,
                    AttemptStatus.COMPLETED,
                    result={"late": True},
                    fencing_token=token_a,
                )
            # The node re-executes under a replacement Attempt with a new token.
            attempt_b = await runs.create_attempt(
                node_run.node_run_id,
                executor_id=RSI_CYCLE_EXECUTOR_ID,
                lease_holder="holder-b",
            )
            token_b = attempt_b.execution_lease.fencing_token
            assert token_b != token_a
            await runs.transition_attempt(
                attempt_b.attempt_id, AttemptStatus.RUNNING, fencing_token=token_b
            )
            # holder-a presents its OLD token against the replacement: fenced.
            with pytest.raises(StaleExecutionFence, match="execution fence"):
                await runs.transition_attempt(
                    attempt_b.attempt_id,
                    AttemptStatus.COMPLETED,
                    result={"stale holder": True},
                    fencing_token=token_a,
                )
            # The current holder completes with its own token.
            done = await runs.transition_attempt(
                attempt_b.attempt_id,
                AttemptStatus.COMPLETED,
                result={"ok": True},
                fencing_token=token_b,
            )
            assert done.status is AttemptStatus.COMPLETED
        finally:
            await conn.close()

    async def test_a_lapsed_lease_cannot_be_renewed_back_into_existence(self, tmp_path):
        provenance, runs, conn = await self._durable(tmp_path)
        try:
            _run, _node_run, attempt, token = await self._launched_attempt(
                provenance, runs, holder="holder-a", ttl_seconds=30
            )
            # A renewal presented by a writer that is not the holder is refused.
            with pytest.raises(StaleLeaseRenewal):
                await runs.renew_lease(
                    attempt.attempt_id,
                    fencing_token="not-the-holder",
                    ttl=timedelta(seconds=30),
                )
            # And once the lease has lapsed, even its own token cannot
            # resurrect it: keepalive proves liveness, it never re-claims.
            with pytest.raises(InvalidLifecycleTransition, match="expired lease"):
                await runs.renew_lease(
                    attempt.attempt_id,
                    fencing_token=token,
                    ttl=timedelta(seconds=30),
                    at=datetime.now(UTC) + timedelta(seconds=60),
                )
        finally:
            await conn.close()

    async def test_the_recorded_receipt_carries_the_token_the_fence_accepts(self, tmp_path):
        """RSI's receipt path mints the Attempt's lease and completes under its
        own token; a foreign token cannot rewrite the durable evidence."""
        provenance, runs, conn = await self._durable(tmp_path)
        try:
            record = await provenance.record_completed_cycle(
                campaign_id="camp-fence",
                cycle_id="cy-receipt",
                objective="recorded",
                actor_principal_id="human:op-1",
                outcome={"ok": True},
            )
            attempts = await runs.list_attempts(record.node_run_id)
            assert attempts[-1].execution_lease is not None
            assert attempts[-1].execution_lease.holder == RSI_CYCLE_EXECUTOR_ID
            with pytest.raises(StaleExecutionFence, match="execution fence"):
                await runs.transition_attempt(
                    record.attempt_id,
                    AttemptStatus.COMPLETED,
                    result={"rewrite": True},
                    fencing_token="foreign-token",
                )
            stored = (await runs.list_attempts(record.node_run_id))[-1]
            assert stored.result == {"ok": True}
        finally:
            await conn.close()


class _VanishingRunStore:
    """An ``InMemoryRunStore`` whose point lookups can be made to lose a record.

    The seam's defensive branches answer one question: what happens when a run
    or NodeRun that admission just filed disappears from the store before the
    seam reads it back. Rather than reconstruct every store failure mode, the
    tests flip a flag and the lookup returns ``None`` — the same answer a
    concurrent purge or a retention sweep would produce.
    """

    def __init__(self, inner: InMemoryRunStore) -> None:
        self._inner = inner
        self.drop_get_run = False
        self.drop_get_node_run = False

    async def get_run(self, run_id: str, **kwargs: object):
        if self.drop_get_run:
            return None
        return await self._inner.get_run(run_id)  # type: ignore[arg-type]

    async def get_node_run(self, node_run_id: str, **kwargs: object):
        if self.drop_get_node_run:
            return None
        return await self._inner.get_node_run(node_run_id)  # type: ignore[arg-type]

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


class TestDegenerateCanonicalPaths:
    """White-box pins for the seam's defensive branches.

    These branches are the seam's answer to a store that changes under it —
    a run that went terminal between two reads, a NodeRun a reconciliation
    sweep removed, an Attempt that never landed. Each one must fail loudly
    (or settle quietly, where settling is the correct disposition) instead of
    inventing canonical evidence (#552).
    """

    async def test_fail_run_settles_quietly_when_the_run_is_already_terminal(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        for status in transition_path(run.status, RunStatus.FAILED):
            run = await runs.transition_run(run.run_id, status)
        # Already FAILED: the projection must not walk it again (a terminal
        # status has no legal outgoing transition, so doing so would raise).
        await provenance._fail_run(run.run_id, error="late failure")
        settled = await runs.get_run(run.run_id)
        assert settled is not None and settled.status is RunStatus.FAILED

    async def test_fail_run_skips_terminal_node_runs_and_fails_the_rest(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        node_id = run.graph.materialize().nodes[0].node_id
        for status in transition_path(run.status, RunStatus.RUNNING):
            run = await runs.transition_run(run.run_id, status)
        settled = await runs.create_node_run(run.run_id, node_id=node_id)
        # A NodeRun only reaches COMPLETED through a completed Attempt's
        # accepted outcome — walk the spine's own sequence, exactly as
        # execute_node does, so the terminal state is a legal one.
        for status in transition_path(settled.status, RunStatus.RUNNING):
            settled = await runs.transition_node_run(settled.node_run_id, status)
        attempt = await runs.create_attempt(settled.node_run_id, executor_id="rsi-cycle")
        token = (
            attempt.execution_lease.fencing_token if attempt.execution_lease is not None else None
        )
        await runs.transition_attempt(
            attempt.attempt_id, AttemptStatus.RUNNING, fencing_token=token
        )
        attempt = await runs.transition_attempt(
            attempt.attempt_id, AttemptStatus.COMPLETED, result={"ok": True}, fencing_token=token
        )
        settled = await runs.transition_node_run(
            settled.node_run_id,
            RunStatus.COMPLETED,
            result={"ok": True},
            accepted_outcome=AcceptedNodeOutcome(
                node_run_id=settled.node_run_id,
                attempt_result=AttemptResult(
                    attempt_id=attempt.attempt_id,
                    node_run_id=settled.node_run_id,
                    ordinal=attempt.ordinal,
                    status=AttemptStatus.COMPLETED,
                    result={"ok": True},
                    finished_at=attempt.finished_at,
                ),
                logical_status=RunStatus.COMPLETED,
                result={"ok": True},
            ),
        )
        pending = await runs.create_node_run(run.run_id, node_id=node_id)
        await provenance._fail_run(run.run_id, error="boom")
        still = await runs.get_node_run(settled.node_run_id)
        assert still is not None and still.status is RunStatus.COMPLETED
        failed = await runs.get_node_run(pending.node_run_id)
        assert failed is not None and failed.status is RunStatus.FAILED

    async def test_resume_refuses_a_run_that_lost_its_record(self):
        projects = InMemoryProjectScopeStore()
        inner = InMemoryRunStore(project_store=projects)
        root = await projects.create_root(WORKSPACE)
        store = _VanishingRunStore(inner)
        provenance = RsiCycleProvenance(store, workspace_id=WORKSPACE, project_id=root.project_id)
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        store.drop_get_run = True
        with pytest.raises(RsiProvenanceError, match="disappeared"):
            await provenance.run_cycle(run, lambda: _return_value(None))

    async def test_resume_accepts_a_run_already_queued(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        for status in transition_path(run.status, RunStatus.QUEUED):
            run = await runs.transition_run(run.run_id, status)
        record = await provenance.run_cycle(run, lambda: _return_value({"ok": True}))
        assert record.completed

    async def test_resume_accepts_a_run_already_running(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        for status in transition_path(run.status, RunStatus.RUNNING):
            run = await runs.transition_run(run.run_id, status)
        record = await provenance.run_cycle(run, lambda: _return_value({"ok": True}))
        assert record.completed

    async def test_close_refuses_a_run_that_lost_its_record(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        record = await provenance.run_cycle(run, lambda: _return_value({"ok": True}))
        store = _VanishingRunStore(runs)
        store.drop_get_run = True
        provenance2 = RsiCycleProvenance(store, workspace_id=WORKSPACE, project_id=run.project_id)
        with pytest.raises(RsiProvenanceError, match="disappeared"):
            await provenance2._close_run_from_node(run.run_id, record.node_run_id)

    async def test_close_refuses_a_node_run_that_lost_its_record(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        record = await provenance.run_cycle(run, lambda: _return_value({"ok": True}))
        store = _VanishingRunStore(runs)
        store.drop_get_node_run = True
        provenance2 = RsiCycleProvenance(store, workspace_id=WORKSPACE, project_id=run.project_id)
        with pytest.raises(RsiProvenanceError, match="disappeared"):
            await provenance2._close_run_from_node(run.run_id, record.node_run_id)

    async def test_close_refuses_a_node_run_without_an_attempt(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        node_id = run.graph.materialize().nodes[0].node_id
        for status in transition_path(run.status, RunStatus.RUNNING):
            run = await runs.transition_run(run.run_id, status)
        node_run = await runs.create_node_run(run.run_id, node_id=node_id)
        with pytest.raises(RsiProvenanceError, match="no Attempt"):
            await provenance._close_run_from_node(run.run_id, node_run.node_run_id)

    async def test_close_is_quiet_when_the_run_is_already_terminal(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        record = await provenance.run_cycle(run, lambda: _return_value({"ok": True}))
        # The run settled COMPLETED on the first close; reading the same
        # NodeRun again must return the same record, not re-transition it.
        again = await provenance._close_run_from_node(run.run_id, record.node_run_id)
        assert again.run_id == record.run_id
        assert again.attempt_id == record.attempt_id
        settled = await runs.get_run(run.run_id)
        assert settled is not None and settled.status is RunStatus.COMPLETED

    async def test_close_leaves_a_nonterminal_run_open_while_its_node_is_running(self):
        provenance, runs, _ = await _provenance()
        run = await provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cycle-1",
            objective="o",
            actor_principal_id="human:op-1",
        )
        node_id = run.graph.materialize().nodes[0].node_id
        for status in transition_path(run.status, RunStatus.RUNNING):
            run = await runs.transition_run(run.run_id, status)
        node_run = await runs.create_node_run(run.run_id, node_id=node_id)
        for status in transition_path(node_run.status, RunStatus.RUNNING):
            node_run = await runs.transition_node_run(node_run.node_run_id, status)
        await runs.create_attempt(node_run.node_run_id, executor_id="rsi-cycle")
        # The NodeRun has physical evidence but no observed disposition yet:
        # closing now would invent an outcome, so the Run stays RUNNING.
        record = await provenance._close_run_from_node(run.run_id, node_run.node_run_id)
        assert record.run_status == RunStatus.RUNNING.value
        assert record.node_run_status == RunStatus.RUNNING.value
        live = await runs.get_run(run.run_id)
        assert live is not None and live.status is RunStatus.RUNNING

    async def test_cycle_objective_falls_back_when_the_hypothesis_is_not_usable(self):
        provenance, _, _ = await _provenance()

        async def executor(context):
            return {"seen": context.node.id}

        wrapped = provenance.wrap_executor(
            executor,
            campaign_id="camp-1",
            actor_principal_id="human:op-1",
        )
        # A context whose node carries no usable hypothesis (not a string):
        # the cycle still runs, and the objective degrades to the neutral
        # "RSI cycle" instead of failing admission.
        report = await wrapped(SimpleNamespace(node=SimpleNamespace(id="anon-node", hypothesis=42)))
        assert report == {"seen": "anon-node"}
        run = await provenance.find_cycle("camp-1", "anon-node")
        assert run is not None
        objective = run.graph.materialize().nodes[0].parameters["objective"]
        assert objective == "RSI cycle"


def test_canonical_provenance_sync_facade_outside_loop() -> None:
    # L414 record_completed_cycle_sync catches RuntimeError when no event loop is running
    async def _mk():
        return await _provenance()

    provenance, _runs, _ = asyncio.run(_mk())
    rec = provenance.record_completed_cycle_sync(
        campaign_id="camp-sync",
        cycle_id="c-sync",
        objective="sync obj",
        actor_principal_id="human:op-1",
        outcome={"ok": True},
    )
    assert rec.completed is True


async def test_canonical_provenance_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L79/L94 CanonicalCycleRecord frozen & completed property (non-interned str + < "completed")
    rec_ok = CanonicalCycleRecord(
        campaign_id="c",
        cycle_id="1",
        run_id="r",
        node_run_id="nr",
        attempt_id="a",
        run_status="".join(["comp", "leted"]),
        node_run_status="completed",
        attempt_status="completed",
    )
    assert rec_ok.completed is True
    with pytest.raises(FrozenInstanceError):
        rec_ok.run_status = "failed"  # type: ignore[misc]
    rec_cancelled = CanonicalCycleRecord(
        campaign_id="c",
        cycle_id="1",
        run_id="r",
        node_run_id="nr",
        attempt_id="a",
        run_status="cancelled",
        node_run_status="cancelled",
        attempt_status="failed",
    )
    assert rec_cancelled.completed is False

    # L148/L194/L256/L300/L323/L390/L424 keyword-only seams
    for fn, param in (
        (RsiCycleProvenance.__init__, "workspace_id"),
        (RsiCycleProvenance.admit_cycle, "campaign_id"),
        (RsiCycleProvenance.run_cycle, "timeout_s"),
        (RsiCycleProvenance._fail_run, "error"),
        (RsiCycleProvenance.record_completed_cycle, "campaign_id"),
        (RsiCycleProvenance._fail_recorded_cycle, "error"),
        (RsiCycleProvenance.wrap_executor, "campaign_id"),
    ):
        assert inspect.signature(fn).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

    provenance, runs, project_id = await _provenance()

    # L163/L167 @property workspace_id and project_id
    assert provenance.workspace_id == WORKSPACE
    assert provenance.project_id == project_id

    # L180/L186 find_cycle passes limit=10_000 and exact campaign_id (kills >=)
    seen_limits: list[int] = []
    real_list = runs.list_by_status

    async def _spy_list(status: RunStatus, **kwargs: object):
        seen_limits.append(int(kwargs["limit"]))  # type: ignore[arg-type]
        return await real_list(status, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(runs, "list_by_status", _spy_list)
    await provenance.admit_cycle(
        campaign_id="camp-z",
        cycle_id="cyc-1",
        objective="o",
        actor_principal_id="human:op-1",
    )
    assert await provenance.find_cycle("camp-a", "cyc-1") is None
    assert all(lim == 10_000 for lim in seen_limits) and len(seen_limits) > 0
    monkeypatch.setattr(runs, "list_by_status", real_list)

    # L240 goal_id=None with goal_revision=1 raises (kills != -> <)
    with pytest.raises(RsiProvenanceError, match="both-or-neither"):
        await provenance.admit_cycle(
            campaign_id="camp-goal",
            cycle_id="cyc-goal",
            objective="o",
            actor_principal_id="human:op-1",
            goal_id=None,
            goal_revision=1,
        )

    # L268/L349 nodes[0] vs nodes[-1] on 2-node graphs
    two_node_graph = Graph(
        graph_id="g-two-run",
        workspace_id=WORKSPACE,
        project_id=project_id,
        name="two",
        nodes=[
            Node(node_id="first-node", node_type="rsi.cycle"),
            Node(node_id="second-node", node_type="rsi.cycle"),
        ],
        edges=[],
    )
    run_two = await runs.create_run(
        two_node_graph,
        actor_principal_id="human:op-1",
        provenance={
            ADMISSION_SOURCE: RSI_ADMISSION_SOURCE,
            RSI_CAMPAIGN_ID_KEY: "camp-two-run",
            RSI_CYCLE_ID_KEY: "c1",
        },
    )
    rec_two = await provenance.run_cycle(run_two, lambda: _return_value({"n": 1}))
    nr_two = await runs.get_node_run(rec_two.node_run_id)
    assert nr_two is not None and nr_two.node_id == "first-node"

    two_node_rec_graph = Graph(
        graph_id="g-two-rec",
        workspace_id=WORKSPACE,
        project_id=project_id,
        name="two-rec",
        nodes=[
            Node(node_id="first-rec", node_type="rsi.cycle"),
            Node(node_id="second-rec", node_type="rsi.cycle"),
        ],
        edges=[],
    )
    await runs.create_run(
        two_node_rec_graph,
        actor_principal_id="human:op-1",
        provenance={
            ADMISSION_SOURCE: RSI_ADMISSION_SOURCE,
            RSI_CAMPAIGN_ID_KEY: "camp-two-rec",
            RSI_CYCLE_ID_KEY: "c2",
        },
    )
    rec_two2 = await provenance.record_completed_cycle(
        campaign_id="camp-two-rec",
        cycle_id="c2",
        objective="o",
        actor_principal_id="human:op-1",
        outcome={"ok": True},
    )
    nr_two2 = await runs.get_node_run(rec_two2.node_run_id)
    assert nr_two2 is not None and nr_two2.node_id == "first-rec"

    # L313/L318 _fail_run & L394/L398/L401/L403 _fail_recorded_cycle:
    # Start in CREATED so transition_path yields [QUEUED, RUNNING, FAILED];
    # record (status, error) for every transition and assert error is passed ONLY on FAILED!
    nr_transitions: list[tuple[RunStatus, str | None]] = []
    run_transitions: list[tuple[RunStatus, str | None]] = []
    real_tnr = runs.transition_node_run
    real_tr = runs.transition_run

    async def _spy_tnr(node_run_id: str, status: RunStatus, **kwargs: object):
        nr_transitions.append((status, kwargs.get("error")))  # type: ignore[arg-type]
        return await real_tnr(node_run_id, status, **kwargs)  # type: ignore[arg-type]

    async def _spy_tr(run_id: str, status: RunStatus, **kwargs: object):
        run_transitions.append((status, kwargs.get("error")))  # type: ignore[arg-type]
        return await real_tr(run_id, status, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(runs, "transition_node_run", _spy_tnr)
    monkeypatch.setattr(runs, "transition_run", _spy_tr)

    run_f1 = await provenance.admit_cycle(
        campaign_id="camp-f1", cycle_id="c1", objective="o", actor_principal_id="human:op-1"
    )
    await runs.create_node_run(run_f1.run_id, node_id=run_f1.graph.materialize().nodes[0].node_id)
    nr_transitions.clear()
    run_transitions.clear()
    await provenance._fail_run(run_f1.run_id, error="fail-msg-1")
    assert nr_transitions == [
        (RunStatus.QUEUED, None),
        (RunStatus.RUNNING, None),
        (RunStatus.FAILED, "fail-msg-1"),
    ]
    assert run_transitions == [
        (RunStatus.QUEUED, None),
        (RunStatus.RUNNING, None),
        (RunStatus.FAILED, "fail-msg-1"),
    ]

    run_f2 = await provenance.admit_cycle(
        campaign_id="camp-f2", cycle_id="c2", objective="o", actor_principal_id="human:op-1"
    )
    nr_f2 = await runs.create_node_run(
        run_f2.run_id, node_id=run_f2.graph.materialize().nodes[0].node_id
    )
    nr_transitions.clear()
    run_transitions.clear()
    await provenance._fail_recorded_cycle(run_f2, nr_f2, error="fail-msg-2")
    assert nr_transitions == [
        (RunStatus.QUEUED, None),
        (RunStatus.RUNNING, None),
        (RunStatus.FAILED, "fail-msg-2"),
    ]
    assert run_transitions == [
        (RunStatus.QUEUED, None),
        (RunStatus.RUNNING, None),
        (RunStatus.FAILED, "fail-msg-2"),
    ]
    monkeypatch.setattr(runs, "transition_node_run", real_tnr)
    monkeypatch.setattr(runs, "transition_run", real_tr)

    # L506/L511/L513/L516/L557 _close_run_from_node & executor_result:
    # 1) 3 attempts -> picks attempts[-1] (kills -0, -2, 1, ~1, not 1, +1); 0 attempts -> executor_result None
    run_att = await provenance.admit_cycle(
        campaign_id="camp-att", cycle_id="c1", objective="o", actor_principal_id="human:op-1"
    )
    await provenance._resume_for_execution(run_att)
    nr_att = await runs.create_node_run(
        run_att.run_id, node_id=run_att.graph.materialize().nodes[0].node_id
    )
    for st in transition_path(nr_att.status, RunStatus.RUNNING):
        nr_att = await runs.transition_node_run(nr_att.node_run_id, st)
    empty_rec = CanonicalCycleRecord(
        "c", "1", run_att.run_id, nr_att.node_run_id, "none", "running", "running", "created"
    )
    assert await executor_result(runs, empty_rec) is None

    att_ids: list[str] = []
    last_att = None
    for idx in range(3):
        att = await runs.create_attempt(
            nr_att.node_run_id, executor_id="rsi-cycle", lease_holder="rsi-cycle"
        )
        tok = att.execution_lease.fencing_token if att.execution_lease else None
        await runs.transition_attempt(att.attempt_id, AttemptStatus.RUNNING, fencing_token=tok)
        last_att = await runs.transition_attempt(
            att.attempt_id, AttemptStatus.COMPLETED, result={"idx": idx}, fencing_token=tok
        )
        att_ids.append(att.attempt_id)
    assert last_att is not None
    await runs.transition_node_run(
        nr_att.node_run_id,
        RunStatus.COMPLETED,
        result={"idx": 2},
        accepted_outcome=AcceptedNodeOutcome(
            node_run_id=nr_att.node_run_id,
            attempt_result=AttemptResult.from_attempt(last_att),
            logical_status=RunStatus.COMPLETED,
        ),
    )
    closed_att = await provenance._close_run_from_node(run_att.run_id, nr_att.node_run_id)
    assert closed_att.attempt_id == att_ids[-1]
    assert closed_att.run_status == RunStatus.COMPLETED.value  # kills L516 target > RUNNING
    assert await executor_result(runs, closed_att) == {"idx": 2}

    # 2) L511/L513 node_run.status == CANCELLED (< COMPLETED and < FAILED) leaves Run RUNNING!
    run_can = await provenance.admit_cycle(
        campaign_id="camp-can", cycle_id="c1", objective="o", actor_principal_id="human:op-1"
    )
    await provenance._resume_for_execution(run_can)
    nr_can = await runs.create_node_run(
        run_can.run_id, node_id=run_can.graph.materialize().nodes[0].node_id
    )
    await runs.create_attempt(nr_can.node_run_id, executor_id="rsi-cycle")
    for st in transition_path(nr_can.status, RunStatus.CANCELLED):
        nr_can = await runs.transition_node_run(nr_can.node_run_id, st)
    rec_can = await provenance._close_run_from_node(run_can.run_id, nr_can.node_run_id)
    assert rec_can.run_status == RunStatus.RUNNING.value
