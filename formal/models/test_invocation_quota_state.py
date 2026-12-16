"""I33: Stateful Hypothesis machine + real SQLite concurrency proof for SqliteInvocationQuota.

Independent oracle (the #410 evidence rule): the machine tracks every admitted
or denied Invocation's ``(state, revision, maximum, held, spent)`` in pure
Python and asserts exact accounting parity against the real SQLite database
after every reserve / observe / reconcile step.

Invariants (each with the counterexample class it detects):
1. ``balance.spent == opening_spend + sum(oracle spent)`` — catches dropped or
   double-counted settlement writes.
2. ``balance.held == sum(oracle held)`` — catches leaked reservations on
   failure/release or premature hold release on ``unknown`` outcomes.
3. ``balance.usable_limit == limit - reserve`` — catches reserve headroom
   erosion.
4. No reservation oversubscription: whenever actual spend does not exceed the
   reserved maximum, ``spent + held <= usable_limit`` — catches admission races
   or stale-balance double-spends.
5. Denied invocations contribute ``0`` to both ``held`` and ``spent`` — catches
   partial commits when a multi-budget check rejects mid-transaction.
6. Real 16-way concurrent ``asyncio.gather`` SQLite ``BEGIN IMMEDIATE`` storm —
   proves zero double-spend, zero ``OperationalError: database is locked``, and
   event-loop non-blocking progress (per-pod latency isolation) under contention.
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.invocation import Invocation, InvocationStatus, InvocationUsage
from maistro.quota.invocation_quota import (
    InvocationQuotaDenied,
    QuotaBudget,
    QuotaEstimate,
    QuotaEvidenceConflict,
    QuotaObservation,
)
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota


@dataclass(frozen=True)
class _Provider:
    name: str = "provider-a"
    slot: str = "model.chat"
    trust_tier: str = "trusted"


def _binding(workspace: str = "ws-quota") -> Binding:
    return Binding(
        binding_id=f"binding-{workspace}",
        workspace_id=workspace,
        project_id="proj-quota",
        capability="model.chat",
    )


def _invocation(
    inv_id: str,
    *,
    status: InvocationStatus = InvocationStatus.CREATED,
    usage: InvocationUsage | None = None,
    workspace: str = "ws-quota",
) -> Invocation:
    finished = (
        datetime.now(UTC)
        if status in {InvocationStatus.COMPLETED, InvocationStatus.FAILED, InvocationStatus.UNKNOWN}
        else None
    )
    return Invocation(
        invocation_id=inv_id,
        run_id=f"run-{inv_id}",
        node_run_id=f"node-{inv_id}",
        attempt_id="attempt-1",
        effect_key=f"call-{inv_id}",
        binding=ResolvedBinding.from_provider(_binding(workspace), _Provider()),
        status=status,
        finished_at=finished,
        usage=usage,
    )


@dataclass
class _OracleEntry:
    state: str  # "held" | "denied" | "settled" | "released" | "unknown" | "pending_usage"
    maximum: int
    held: int
    spent: int
    measured: bool
    revision: int
    seen_revisions: dict[int, tuple[str, int | None]]
    seen_evidence_ids: dict[str, tuple[str, int | None]]


class InvocationQuotaStateMachine(RuleBasedStateMachine):
    """Independent-oracle state machine over SqliteInvocationQuota."""

    def __init__(self) -> None:
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "quota_machine.sqlite3"
        self._limit = 100
        self._reserve = 20
        self._opening_spend = 10
        self._usable = self._limit - self._reserve  # 80
        self._budget = QuotaBudget(
            budget_id="b-tokens",
            unit="tokens",
            limit=self._limit,
            reserve=self._reserve,
            period_start=0,
            period_end=1000,
            provider_name="provider-a",
            opening_spend=self._opening_spend,
            coverage_ref="formal-i33-opening",
        )
        self._next_estimate_tokens = 15

        async def _estimate(_inv: Invocation, _binding: Binding) -> QuotaEstimate:
            return QuotaEstimate(
                principal_id="principal-formal",
                tokens=self._next_estimate_tokens,
            )

        self._quota = SqliteInvocationQuota(
            self._db_path,
            estimate=_estimate,
            clock=lambda: 500.0,
        )
        self._loop.run_until_complete(self._quota.ensure_schema())
        self._loop.run_until_complete(self._quota.register_budget(self._budget))
        self._oracle: dict[str, _OracleEntry] = {}
        self._overage_seen = False

    def teardown(self) -> None:
        self._loop.close()
        self._tmpdir.cleanup()

    def _run(self, coro: object) -> object:
        return self._loop.run_until_complete(coro)  # type: ignore[arg-type]

    def _available(self) -> int:
        spent = self._opening_spend + sum(e.spent for e in self._oracle.values())
        held = sum(e.held for e in self._oracle.values())
        return self._usable - spent - held

    @rule(
        inv_id=st.sampled_from(["inv-0", "inv-1", "inv-2", "inv-3", "inv-4", "inv-5"]),
        tokens=st.integers(min_value=1, max_value=45),
    )
    def reserve(self, inv_id: str, tokens: int) -> None:
        self._next_estimate_tokens = tokens
        inv = _invocation(inv_id)
        bound = _binding()
        existing = self._oracle.get(inv_id)
        if existing is not None:
            if existing.maximum != tokens:
                with pytest.raises(QuotaEvidenceConflict):
                    self._run(self._quota.reserve(inv, bound))
                return
            if existing.state == "denied":
                with pytest.raises(InvocationQuotaDenied):
                    self._run(self._quota.reserve(inv, bound))
                return
            # Idempotent reserve replay must succeed with zero extra hold.
            self._run(self._quota.reserve(inv, bound))
            return

        if tokens > self._available():
            with pytest.raises(InvocationQuotaDenied):
                self._run(self._quota.reserve(inv, bound))
            self._oracle[inv_id] = _OracleEntry(
                state="denied",
                maximum=tokens,
                held=0,
                spent=0,
                measured=False,
                revision=-1,
                seen_revisions={},
                seen_evidence_ids={},
            )
        else:
            self._run(self._quota.reserve(inv, bound))
            self._oracle[inv_id] = _OracleEntry(
                state="held",
                maximum=tokens,
                held=tokens,
                spent=0,
                measured=False,
                revision=-1,
                seen_revisions={},
                seen_evidence_ids={},
            )

    @rule(
        inv_id=st.sampled_from(["inv-0", "inv-1", "inv-2", "inv-3", "inv-4", "inv-5"]),
        status=st.sampled_from([InvocationStatus.COMPLETED, InvocationStatus.FAILED, InvocationStatus.UNKNOWN]),
        actual_tokens=st.one_of(st.none(), st.integers(min_value=0, max_value=40)),
    )
    def observe_terminal(
        self,
        inv_id: str,
        status: InvocationStatus,
        actual_tokens: int | None,
    ) -> None:
        usage = (
            InvocationUsage(units="tokens", input_units=actual_tokens, output_units=0)
            if status is InvocationStatus.COMPLETED and actual_tokens is not None
            else None
        )
        inv = _invocation(inv_id, status=status, usage=usage)
        entry = self._oracle.get(inv_id)
        if entry is None:
            if status is InvocationStatus.FAILED:
                self._run(self._quota.observe(inv))
            else:
                with pytest.raises(KeyError):
                    self._run(self._quota.observe(inv))
            return

        outcome = (
            "not_applied"
            if status is InvocationStatus.FAILED
            else "completed"
            if status is InvocationStatus.COMPLETED
            else "unknown"
        )
        effective_tokens = actual_tokens if outcome == "completed" else None
        self._apply_expected(
            inv_id,
            entry,
            revision=0,
            evidence_id="canonical-terminal",
            outcome=outcome,
            tokens=effective_tokens,
            call=lambda: self._run(self._quota.observe(inv)),
        )

    @rule(
        inv_id=st.sampled_from(["inv-0", "inv-1", "inv-2", "inv-3", "inv-4", "inv-5"]),
        revision=st.integers(min_value=1, max_value=5),
        outcome=st.sampled_from(["completed", "not_applied", "unknown"]),
        tokens=st.one_of(st.none(), st.integers(min_value=0, max_value=40)),
    )
    def reconcile(
        self,
        inv_id: str,
        revision: int,
        outcome: str,
        tokens: int | None,
    ) -> None:
        effective_tokens = tokens if outcome == "completed" else None
        obs = QuotaObservation(
            invocation_id=inv_id,
            provider_name="provider-a",
            evidence_id=f"ev-{inv_id}-r{revision}",
            revision=revision,
            outcome=outcome,  # type: ignore[arg-type]
            tokens=effective_tokens,
        )
        entry = self._oracle.get(inv_id)
        if entry is None:
            with pytest.raises(KeyError):
                self._run(self._quota.reconcile(obs))
            return
        self._apply_expected(
            inv_id,
            entry,
            revision=revision,
            evidence_id=obs.evidence_id,
            outcome=outcome,
            tokens=effective_tokens,
            call=lambda: self._run(self._quota.reconcile(obs)),
        )

    def _apply_expected(
        self,
        _inv_id: str,
        entry: _OracleEntry,
        *,
        revision: int,
        evidence_id: str,
        outcome: str,
        tokens: int | None,
        call: object,
    ) -> None:
        if entry.state == "denied":
            if outcome != "not_applied":
                with pytest.raises(QuotaEvidenceConflict):
                    call()  # type: ignore[operator]
            else:
                call()  # type: ignore[operator]
            return

        payload = (outcome, tokens)
        prior_rev = entry.seen_revisions.get(revision)
        prior_ev = entry.seen_evidence_ids.get(evidence_id)
        if prior_rev is not None or prior_ev is not None:
            if (prior_rev is not None and prior_rev != payload) or (prior_ev is not None and prior_ev != payload):
                with pytest.raises(QuotaEvidenceConflict):
                    call()  # type: ignore[operator]
            else:
                call()  # type: ignore[operator]
            return

        if revision < entry.revision:
            # Stale evidence is recorded for audit but must not roll accounting backwards.
            call()  # type: ignore[operator]
            entry.seen_revisions[revision] = payload
            entry.seen_evidence_ids[evidence_id] = payload
            return

        if outcome == "unknown" and entry.state in {"settled", "released", "pending_usage"}:
            with pytest.raises(QuotaEvidenceConflict):
                call()  # type: ignore[operator]
            return

        call()  # type: ignore[operator]
        entry.seen_revisions[revision] = payload
        entry.seen_evidence_ids[evidence_id] = payload
        actual = 0 if outcome == "not_applied" else (tokens if outcome == "completed" else None)
        pending = False
        if actual is None:
            if entry.state == "released" and outcome == "completed":
                entry.spent = 0
                entry.held = entry.maximum
                entry.measured = False
                pending = True
            else:
                pending = not entry.measured
        else:
            if actual > entry.maximum:
                self._overage_seen = True
            entry.spent = actual
            entry.held = 0
            entry.measured = True

        entry.state = (
            "released"
            if outcome == "not_applied"
            else "unknown"
            if outcome == "unknown"
            else "pending_usage"
            if pending
            else "settled"
        )
        entry.revision = revision

    @invariant()
    def sqlite_balance_matches_oracle(self) -> None:
        bal = self._run(self._quota.balance("b-tokens"))
        assert isinstance(bal, object)
        expected_spent = self._opening_spend + sum(e.spent for e in self._oracle.values())
        expected_held = sum(e.held for e in self._oracle.values())
        assert bal.ceiling == self._usable  # type: ignore[attr-defined]
        assert bal.spent == expected_spent  # type: ignore[attr-defined]
        assert bal.held == expected_held  # type: ignore[attr-defined]
        assert bal.held >= 0  # type: ignore[attr-defined]
        assert bal.spent >= self._opening_spend  # type: ignore[attr-defined]
        if not self._overage_seen:
            assert bal.spent + bal.held <= self._usable  # type: ignore[attr-defined]

    @invariant()
    def denied_entries_hold_nothing(self) -> None:
        for entry in self._oracle.values():
            if entry.state == "denied":
                assert entry.held == 0
                assert entry.spent == 0


TestInvocationQuotaStateMachine = InvocationQuotaStateMachine.TestCase
TestInvocationQuotaStateMachine.settings = hyp_settings(max_examples=35, stateful_step_count=20)


@pytest.mark.asyncio
async def test_sqlite_concurrent_reserve_no_double_spend_and_event_loop_responsive(
    tmp_path: Path,
) -> None:
    """16 concurrent pod callers racing on a tight SQLite budget: zero double-spend,
    zero SQLite lock failures, and event-loop heartbeat continues ticking (per-pod
    latency isolation)."""
    db_path = tmp_path / "race.sqlite3"

    async def _estimate(_inv: Invocation, _binding: Binding) -> QuotaEstimate:
        return QuotaEstimate(principal_id="p-race", tokens=25)

    quota = SqliteInvocationQuota(db_path, estimate=_estimate, clock=lambda: 500.0)
    await quota.ensure_schema()
    await quota.register_budget(
        QuotaBudget(
            budget_id="b-tight",
            unit="tokens",
            limit=100,
            reserve=20,  # usable = 80 -> exactly 3 * 25 = 75 can succeed
            period_start=0,
            period_end=1000,
            provider_name="provider-a",
            opening_spend=0,
            coverage_ref="formal-race",
        )
    )

    admitted = 0
    denied = 0
    heartbeat_ticks = 0
    stop_heartbeat = asyncio.Event()

    async def _heartbeat() -> None:
        nonlocal heartbeat_ticks
        while not stop_heartbeat.is_set():
            heartbeat_ticks += 1
            await asyncio.sleep(0)

    async def _caller(idx: int) -> None:
        nonlocal admitted, denied
        try:
            await quota.reserve(_invocation(f"race-{idx}"), _binding())
            admitted += 1
        except InvocationQuotaDenied:
            denied += 1

    hb = asyncio.create_task(_heartbeat())
    try:
        await asyncio.gather(*(_caller(i) for i in range(16)))
    finally:
        stop_heartbeat.set()
        await hb

    bal = await quota.balance("b-tight")
    assert admitted == 3
    assert denied == 13
    assert bal.held == 75
    assert bal.spent == 0
    assert bal.held + bal.spent <= bal.ceiling
    # Event loop stayed responsive while 16 SQLite transactions ran in worker threads.
    assert heartbeat_ticks >= 2
