"""I34: Stateful Hypothesis machine + async version-fencing & HITL race proof
for InMemoryDurableRunStore + HitlAuthorization + attempt_executor.

Independent oracle (#410 evidence rule): maintains an independent model of a
HITL-paused durable run's ``(status, version, answered, hitl_settled)`` and
membership revocation flag, asserting exact parity against the real durable
store across randomized sequences of answers, timeouts, cancellations,
membership revocations, wrong-workspace attempts, and claim-fenced resumes.

Invariants (each with the counterexample class it detects):
1. ``stored.version`` equals the oracle's strictly monotonic version counter
   and rejects any stale ``version <= stored`` write — catches lost updates.
2. Terminal runs (``COMPLETED``, ``FAILED``, ``CANCELLED``) NEVER revert to
   non-terminal and NEVER accept subsequent HITL settlements — catches zombie
   resurrections from out-of-order human webhooks.
3. Revoked Workspace membership or foreign Workspace scope NEVER settles a
   paused run — catches TOCTOU authorization bypasses.
4. Concurrent optimistic-version storm (12 parallel updaters on the same
   version) admits **EXACTLY ONE** winner; concurrent HITL answer vs cancel vs
   timeout storm settles **EXACTLY ONCE** with zero corrupted state.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from pydantic import BaseModel

from maistro.graph import Graph, Node
from maistro.graph.durable_runs import (
    DurableRunRecord,
    InMemoryDurableRunStore,
    RunStatus,
    attempt_executor,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.hitl import HitlAuthorization
from maistro.graph.nodes import BaseNode, NodeContext, NodeResult, ReplaySemantics
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_ANSWER
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_T0 = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
_WS = "ws-formal-hitl"
_FOREIGN_WS = "ws-foreign-hitl"


class _Empty(BaseModel):
    pass


class _HitlPauseNode(BaseNode[_Empty, _Empty]):
    """Pauses awaiting human answer on first attempt; completes once answered."""

    kind: ClassVar[str] = "formal.hitl.ask"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Empty
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.IDEMPOTENT

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Empty:
        del inputs, ctx
        return _Empty()

    async def run(self, inputs: dict[str, Any], ctx: NodeContext | None = None) -> NodeResult:
        del inputs
        answers = (ctx.metadata if ctx is not None else {}).get("hitl_answers", {})
        if isinstance(answers, dict) and "ask" in answers:
            return NodeResult(success=True, status="completed", output={"done": True})
        return NodeResult(
            success=True,
            status="paused",
            resume_at=_T0 + timedelta(hours=1),
            metadata={"paused_reason": PAUSE_AWAITING_HUMAN_ANSWER},
        )


def _hitl_graph() -> Graph:
    return Graph(
        workspace_id=_WS,
        project_id="proj-formal-hitl",
        name="formal-hitl-graph",
        nodes=[Node(node_id="ask", node_type=_HitlPauseNode.kind)],
    )


def _resolver(_node_id: str, _graph: Graph) -> BaseNode[Any, Any]:
    return _HitlPauseNode()


class DurableHitlStateMachine(RuleBasedStateMachine):
    """Independent-oracle state machine over HITL durable run settlement & resume."""

    def __init__(self) -> None:
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._store = InMemoryDurableRunStore()
        self._member_active = True
        self._lock = asyncio.Lock()

        record = self._loop.run_until_complete(
            run_durable_graph(
                _hitl_graph(),
                store=self._store,
                node_resolver=_resolver,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            )
        )
        assert record.status is RunStatus.PAUSED
        self._run_id = record.run_id
        # Oracle state evolves strictly from rules, never re-read from the store.
        self._oracle_status: RunStatus = RunStatus.PAUSED
        self._oracle_version: int = record.version
        self._answered: bool = False
        self._settled_terminal: bool = False

    def teardown(self) -> None:
        self._loop.close()

    def _run(self, coro: Any) -> Any:
        return self._loop.run_until_complete(coro)

    def _auth(self, *, workspace_id: str = _WS) -> HitlAuthorization:
        async def _check(_principal: str, ws: str) -> bool:
            return self._member_active and ws == workspace_id

        return HitlAuthorization(
            effective_principal="formal-operator",
            workspace_ids=frozenset({workspace_id}),
            membership_check=_check,
            membership_mutation_lock=self._lock,
        )

    @rule(active=st.booleans())
    def set_membership(self, active: bool) -> None:
        self._member_active = active

    @rule(
        choice=st.sampled_from(["approve", "reject", "revise"]),
        foreign=st.booleans(),
    )
    def submit_answer(self, choice: str, foreign: bool) -> None:
        ws = _FOREIGN_WS if foreign else _WS
        auth = self._auth(workspace_id=ws)
        if foreign or not self._member_active:
            with pytest.raises(KeyError):
                self._run(
                    self._store.submit_hitl_answer(
                        self._run_id,
                        "ask",
                        {"choice": choice},
                        authorization=auth,
                        at=_T0 + timedelta(minutes=1),
                        workspace_id=ws,
                    )
                )
            return

        if self._oracle_status is not RunStatus.PAUSED:
            with pytest.raises(ValueError):
                self._run(
                    self._store.submit_hitl_answer(
                        self._run_id,
                        "ask",
                        {"choice": choice},
                        authorization=auth,
                        at=_T0 + timedelta(minutes=1),
                        workspace_id=_WS,
                    )
                )
            return

        updated = self._run(
            self._store.submit_hitl_answer(
                self._run_id,
                "ask",
                {"choice": choice},
                authorization=auth,
                at=_T0 + timedelta(minutes=1),
                workspace_id=_WS,
            )
        )
        self._oracle_status = RunStatus.QUEUED
        self._oracle_version += 1
        self._answered = True
        assert updated.version == self._oracle_version
        assert updated.status is RunStatus.QUEUED

    @rule(
        kind=st.sampled_from(["timeout", "cancel"]),
        after_deadline=st.booleans(),
        foreign=st.booleans(),
    )
    def settle_hitl(self, kind: str, after_deadline: bool, foreign: bool) -> None:
        ws = _FOREIGN_WS if foreign else _WS
        auth = self._auth(workspace_id=ws)
        fn = self._store.timeout_hitl if kind == "timeout" else self._store.cancel_hitl
        at_ts = _T0 + (timedelta(hours=2) if after_deadline else timedelta(minutes=30))
        if foreign or not self._member_active:
            with pytest.raises(KeyError):
                self._run(
                    fn(
                        self._run_id,
                        "ask",
                        authorization=auth,
                        at=at_ts,
                        workspace_id=ws,
                    )
                )
            return

        if self._oracle_status is not RunStatus.PAUSED:
            with pytest.raises(ValueError):
                self._run(
                    fn(
                        self._run_id,
                        "ask",
                        authorization=auth,
                        at=at_ts,
                        workspace_id=_WS,
                    )
                )
            return

        if kind == "timeout" and not after_deadline:
            # Premature timeout before deadline must be refused without mutating state.
            with pytest.raises(ValueError):
                self._run(
                    fn(
                        self._run_id,
                        "ask",
                        authorization=auth,
                        at=at_ts,
                        workspace_id=_WS,
                    )
                )
            return

        updated = self._run(
            fn(
                self._run_id,
                "ask",
                authorization=auth,
                at=at_ts,
                workspace_id=_WS,
            )
        )
        # Domain invariant: past the HITL deadline, timeout wins even over a late cancel.
        self._oracle_status = RunStatus.TIMED_OUT if (kind == "timeout" or after_deadline) else RunStatus.CANCELLED
        self._oracle_version += 1
        self._settled_terminal = True
        assert updated.status is self._oracle_status
        assert updated.version == self._oracle_version

    @rule()
    def try_resume(self) -> None:
        if self._oracle_status is not RunStatus.QUEUED:
            with pytest.raises(ValueError):
                self._run(
                    resume_durable_graph(
                        self._run_id,
                        store=self._store,
                        node_resolver=_resolver,
                        now=_T0 + timedelta(minutes=2),
                    )
                )
            return

        resumed = self._run(
            resume_durable_graph(
                self._run_id,
                store=self._store,
                node_resolver=_resolver,
                now=_T0 + timedelta(minutes=2),
            )
        )
        assert resumed.status is RunStatus.COMPLETED
        assert resumed.version > self._oracle_version
        self._oracle_status = RunStatus.COMPLETED
        self._oracle_version = resumed.version
        self._settled_terminal = True

    @rule()
    def stale_version_write_rejected(self) -> None:
        current = self._run(self._store.get(self._run_id))
        assert current is not None
        stale = current.model_copy(update={"version": self._oracle_version})
        with pytest.raises(ValueError, match="version regression"):
            self._run(self._store.update(stale))

    @invariant()
    def store_matches_independent_oracle(self) -> None:
        stored = self._run(self._store.get(self._run_id))
        assert stored is not None
        assert stored.status is self._oracle_status
        assert stored.version == self._oracle_version
        if self._settled_terminal:
            assert stored.status in {
                RunStatus.COMPLETED,
                RunStatus.FAILED,
                RunStatus.CANCELLED,
                RunStatus.TIMED_OUT,
            }
        if self._answered:
            assert "ask" in stored.hitl_answers


TestDurableHitlStateMachine = DurableHitlStateMachine.TestCase
TestDurableHitlStateMachine.settings = hyp_settings(max_examples=30, stateful_step_count=15)


@pytest.mark.asyncio
async def test_concurrent_optimistic_version_storm_admits_exactly_one_winner() -> None:
    """12 concurrent updaters racing on version N+1: strictly 1 wins, 11 fail with
    version regression, zero lost updates."""
    store = InMemoryDurableRunStore()
    initial = await run_durable_graph(
        _hitl_graph(),
        store=store,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    target_version = initial.version + 1
    winners: list[int] = []
    conflicts = 0

    async def _attempt_update(worker_id: int) -> None:
        nonlocal conflicts
        candidate = initial.model_copy(
            update={
                "version": target_version,
                "graph_state": initial.graph_state.model_copy(update={"metadata": {"winner": worker_id}}),
            }
        )
        try:
            await store.update(candidate)
            winners.append(worker_id)
        except ValueError:
            conflicts += 1

    await asyncio.gather(*(_attempt_update(i) for i in range(12)))
    assert len(winners) == 1
    assert conflicts == 11
    final = await store.get(initial.run_id)
    assert final is not None
    assert final.version == target_version
    assert final.graph_state.metadata["winner"] == winners[0]


@pytest.mark.asyncio
async def test_concurrent_hitl_answer_vs_cancel_vs_timeout_race_settles_once() -> None:
    """Simultaneous human answer, cancel, and timeout on one paused run: strictly
    one settlement wins cleanly under the store lock; the losers fail with ValueError."""
    store = InMemoryDurableRunStore()
    paused = await run_durable_graph(
        _hitl_graph(),
        store=store,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    lock = asyncio.Lock()

    async def _allow(_principal: str, ws: str) -> bool:
        await asyncio.sleep(0)
        return ws == _WS

    auth = HitlAuthorization(
        effective_principal="race-operator",
        workspace_ids=frozenset({_WS}),
        membership_check=_allow,
        membership_mutation_lock=lock,
    )

    outcomes: list[tuple[str, RunStatus]] = []
    rejected = 0

    async def _call(label: str, coro: Any) -> None:
        nonlocal rejected
        try:
            rec: DurableRunRecord = await coro
            outcomes.append((label, rec.status))
        except ValueError:
            rejected += 1

    await asyncio.gather(
        _call(
            "answer",
            store.submit_hitl_answer(
                paused.run_id,
                "ask",
                {"choice": "approve"},
                authorization=auth,
                at=_T0 + timedelta(minutes=1),
                workspace_id=_WS,
            ),
        ),
        _call(
            "cancel",
            store.cancel_hitl(
                paused.run_id,
                "ask",
                authorization=auth,
                at=_T0 + timedelta(minutes=1),
                workspace_id=_WS,
            ),
        ),
        _call(
            "timeout",
            store.timeout_hitl(
                paused.run_id,
                "ask",
                authorization=auth,
                at=_T0 + timedelta(hours=2),
                workspace_id=_WS,
            ),
        ),
    )

    assert len(outcomes) == 1
    assert rejected == 2
    final = await store.get(paused.run_id)
    assert final is not None
    assert final.status is outcomes[0][1]
    assert final.version == paused.version + 1


@pytest.mark.asyncio
async def test_live_recovery_claim_fences_concurrent_resume() -> None:
    """An active recovery claim blocks concurrent resume with LiveAttemptOwned."""
    store = InMemoryDurableRunStore()
    paused = await run_durable_graph(
        _hitl_graph(),
        store=store,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    claim_until = _T0 + timedelta(minutes=5)
    claimed = paused.model_copy(
        update={
            "run": paused.run.model_copy(update={"status": RunStatus.WAITING}),
            "resume_at": claim_until,
            "version": paused.version + 1,
            "graph_state": paused.graph_state.model_copy(
                update={"metadata": {attempt_executor.RECOVERY_CLAIM_UNTIL_KEY: claim_until.isoformat()}}
            ),
        }
    )
    await store.update(claimed)
    with pytest.raises(attempt_executor.LiveAttemptOwned):
        await resume_durable_graph(
            paused.run_id,
            store=store,
            node_resolver=_resolver,
            now=_T0 + timedelta(minutes=1),
        )
