"""Operator controls envelope (#27 slice): activation, budget, sandbox, reversibility.

The acceptance line under test: Turing's autonomous layer — the proactive
producers and the self-modification expansion — runs only under an explicit,
recorded operator activation; what it runs is bounded (per-activation budget
and sandbox) and reversible (the expansion uninstalls back to the base
envelope on the same gate instance, autonomy stops when the activation ends,
and every admitted run lands in a bounded audit journal).

Everything here is fail-closed by construction: a refusal must cost nothing
(no charge, no journal entry, no write reaching the wrapped store), so each
refusal test asserts on the seams *behind* the control, not just the
exception.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.agents.self_edit import (
    BASE_MAX_GRAPH_OPS,
    PromptSelfEdit,
    SelfEditDomain,
    SelfEditGate,
    SelfEditRefused,
    ToolSelfEdit,
    base_envelope,
)
from maistro.graph.editing import GraphEditor, InMemoryGraphVersionStore
from maistro_turing.controls import (
    CANONICAL_PRODUCERS,
    AutonomousProducerCycle,
    AutonomyRefused,
    BudgetedMemoryBridge,
    BudgetExhaustedError,
    BudgetLedger,
    ProducerRunJournal,
    ProducerRunRecord,
    SandboxedProvider,
    SandboxRefused,
    TuringActivation,
    TuringBudget,
    TuringSandbox,
    activate,
)
from maistro_turing.producers import BlogProducer
from maistro_turing.self_edit import (
    TURING_MAX_GRAPH_OPS,
    TuringCapability,
    install_turing_self_edit,
    uninstall_turing_self_edit,
)
from maistro_turing.self_model import Mood

T0 = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)

SECTIONS = frozenset({"instructions.style"})
BINDINGS = frozenset({"bind-search"})
STRATEGIES = frozenset({"hybrid"})
EXPANDED_SECTION = "instructions.reflection"
EXTRA_BINDING = "bind-turing-extra"


class Clock:
    """Deterministic clock; tests advance it explicitly, never sleep."""

    def __init__(self, start: datetime = T0) -> None:
        self._now = start

    def __call__(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> None:
        self._now = self._now + timedelta(**kwargs)


def _mood(valence: float = 0.0) -> Mood:
    return Mood(
        self_id="self-1",
        valence=valence,
        arousal=0.0,
        focus=0.0,
        last_tick_at=T0,
    )


class RecordingMemory:
    """Fake TuringMemory seam: records episodic writes, delegates reads."""

    def __init__(self, *, fail_after: int | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._fail_after = fail_after
        self._writes = 0

    async def store_episode(self, *, content: str, tier: str, **kwargs: Any) -> str:
        self._writes += 1
        if self._fail_after is not None and self._writes > self._fail_after:
            raise AssertionError("store reached the wrapped seam past its bound")
        self.calls.append({"content": content, "tier": tier, **kwargs})
        return f"mem-{self._writes}"

    async def retrieve_episodes(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        return [{"query": query, "limit": limit}]

    async def store_learning(
        self, *, category: str, trigger_keys: list[str], learning: str, tool_name: str = ""
    ) -> int:
        return 0


class RecordingProvider:
    """Fake TuringProvider seam: records the max_tokens each call carried."""

    def __init__(self, reply: str = "a reply") -> None:
        self._reply = reply
        self.calls: list[dict[str, Any]] = []

    def complete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str:
        self.calls.append({"prompt": prompt, "max_tokens": max_tokens, "pool": pool})
        return self._reply

    async def acomplete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str:
        return self.complete(prompt, max_tokens=max_tokens, pool=pool)


class AllowingSecurity:
    async def scan_self_write(self, content: str, *, kind: str = "") -> dict[str, Any]:
        return {"verdict": "allowed", "flags": []}


async def _produce(text: str | None, log: list[str]) -> str | None:
    """A produce() thunk that records whether it actually ran."""
    log.append("ran")
    return text


# ------------------------------------------------------------ activation ------


class TestActivation:
    def test_requires_operator_and_reason(self) -> None:
        with pytest.raises(ValueError, match="operator"):
            activate(activated_by="  ", reason="because")
        with pytest.raises(ValueError, match="why"):
            activate(activated_by="op-1", reason="   ")

    def test_rejects_naive_datetimes(self) -> None:
        naive = datetime(2026, 12, 21, 12, 0, 0)
        with pytest.raises(ValueError, match="timezone-aware"):
            activate(activated_by="op-1", reason="r", at=naive)
        with pytest.raises(ValueError, match="timezone-aware"):
            activate(
                activated_by="op-1",
                reason="r",
                at=T0,
                expires_at=datetime(2026, 12, 22, 12, 0, 0),
            )

    def test_rejects_expiry_at_or_before_start(self) -> None:
        with pytest.raises(ValueError, match="strictly after"):
            activate(activated_by="op-1", reason="r", at=T0, expires_at=T0)
        with pytest.raises(ValueError, match="strictly after"):
            activate(activated_by="op-1", reason="r", at=T0, expires_at=T0 - timedelta(hours=1))

    def test_covers_window_boundaries(self) -> None:
        activation = activate(
            activated_by="op-1",
            reason="r",
            at=T0,
            expires_at=T0 + timedelta(hours=1),
        )
        assert not activation.covers(T0 - timedelta(seconds=1))  # before start
        assert activation.covers(T0)  # at start
        assert activation.covers(T0 + timedelta(minutes=59))
        assert not activation.covers(T0 + timedelta(hours=1))  # expiry instant is closed
        assert not activation.covers(T0 + timedelta(hours=2))

    def test_activation_without_expiry_never_expires(self) -> None:
        activation = activate(activated_by="op-1", reason="r", at=T0)
        assert activation.covers(T0 + timedelta(days=365))

    def test_id_is_generated_but_pinnable(self) -> None:
        generated = activate(activated_by="op-1", reason="r", at=T0)
        assert generated.activation_id
        pinned = activate(activated_by="op-1", reason="r", at=T0, activation_id="fixed")
        assert pinned.activation_id == "fixed"
        # Two recorded activations are distinct decisions, never conflated.
        assert generated.activation_id != pinned.activation_id


# ----------------------------------------------------------------- budget -----


class TestBudget:
    def test_rejects_negative_bounds(self) -> None:
        with pytest.raises(ValueError, match="max_producer_runs"):
            TuringBudget(max_producer_runs=-1, max_memory_writes=0)
        with pytest.raises(ValueError, match="max_memory_writes"):
            TuringBudget(max_producer_runs=0, max_memory_writes=-1)

    def test_zero_bounds_are_a_valid_fail_closed_posture(self) -> None:
        budget = TuringBudget(max_producer_runs=0, max_memory_writes=0)
        ledger = BudgetLedger(budget, activation_id="a-1")
        with pytest.raises(BudgetExhaustedError, match="producer-runs"):
            ledger.charge_producer_run(at=T0)
        with pytest.raises(BudgetExhaustedError, match="memory-writes"):
            ledger.charge_memory_write(at=T0)

    def test_rejects_naive_deadline(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            TuringBudget(max_producer_runs=1, max_memory_writes=1, deadline=datetime(2026, 12, 22))

    def test_ledger_charges_and_counts(self) -> None:
        ledger = BudgetLedger(
            TuringBudget(max_producer_runs=3, max_memory_writes=2), activation_id="a-1"
        )
        ledger.charge_producer_run(at=T0)
        ledger.charge_producer_run(at=T0)
        ledger.charge_memory_write(at=T0)
        assert ledger.producer_runs_charged == 2
        assert ledger.memory_writes_charged == 1
        assert ledger.remaining_producer_runs == 1
        assert ledger.remaining_memory_writes == 1

    def test_refusal_at_producer_run_bound_spends_nothing(self) -> None:
        ledger = BudgetLedger(TuringBudget(max_producer_runs=1, max_memory_writes=1))
        ledger.charge_producer_run(at=T0)
        with pytest.raises(BudgetExhaustedError) as exc:
            ledger.charge_producer_run(at=T0)
        assert exc.value.bound == "producer-runs"
        # The refused charge left the counts exactly where they were.
        assert ledger.producer_runs_charged == 1

    def test_refusal_at_memory_write_bound_spends_nothing(self) -> None:
        ledger = BudgetLedger(TuringBudget(max_producer_runs=5, max_memory_writes=1))
        ledger.charge_memory_write(at=T0)
        with pytest.raises(BudgetExhaustedError) as exc:
            ledger.charge_memory_write(at=T0)
        assert exc.value.bound == "memory-writes"
        assert ledger.memory_writes_charged == 1

    def test_deadline_closes_the_ledger(self) -> None:
        deadline = T0 + timedelta(minutes=10)
        ledger = BudgetLedger(
            TuringBudget(max_producer_runs=10, max_memory_writes=10, deadline=deadline)
        )
        ledger.charge_producer_run(at=T0)
        with pytest.raises(BudgetExhaustedError) as exc:
            ledger.charge_producer_run(at=deadline)  # the deadline instant is closed
        assert exc.value.bound == "deadline"
        assert ledger.producer_runs_charged == 1

    def test_refuses_naive_charge_timestamps(self) -> None:
        ledger = BudgetLedger(TuringBudget(max_producer_runs=1, max_memory_writes=1))
        naive = datetime(2026, 12, 21, 12, 0, 0)
        with pytest.raises(ValueError, match="timezone-aware"):
            ledger.charge_producer_run(at=naive)
        with pytest.raises(ValueError, match="timezone-aware"):
            ledger.charge_memory_write(at=naive)

    def test_refusal_message_reports_what_the_activation_already_spent(self) -> None:
        ledger = BudgetLedger(TuringBudget(max_producer_runs=2, max_memory_writes=3))
        ledger.charge_producer_run(at=T0)
        ledger.charge_producer_run(at=T0)
        with pytest.raises(BudgetExhaustedError) as exc:
            ledger.charge_producer_run(at=T0)
        assert exc.value.bound == "producer-runs"
        # The refusal is the audit fact the operator acts on: it says what the
        # activation had already charged when the bound refused.
        assert "2 of 2" in str(exc.value)
        for _ in range(3):
            ledger.charge_memory_write(at=T0)
        with pytest.raises(BudgetExhaustedError) as exc:
            ledger.charge_memory_write(at=T0)
        assert exc.value.bound == "memory-writes"
        assert "3 of 3" in str(exc.value)


# ---------------------------------------------------------------- sandbox -----


class TestSandbox:
    def test_rejects_unknown_producer_names(self) -> None:
        with pytest.raises(ValueError, match="unknown producers"):
            TuringSandbox(
                allowed_producers=frozenset({"blog", "shell-exec"}), max_output_tokens=100
            )

    def test_rejects_nonpositive_token_ceiling(self) -> None:
        with pytest.raises(ValueError, match="max_output_tokens"):
            TuringSandbox(allowed_producers=frozenset({"blog"}), max_output_tokens=0)
        with pytest.raises(ValueError, match="max_output_tokens"):
            TuringSandbox(allowed_producers=frozenset({"blog"}), max_output_tokens=-5)

    def test_empty_allowlist_is_valid_and_admits_nothing(self) -> None:
        sandbox = TuringSandbox(allowed_producers=frozenset(), max_output_tokens=10)
        for producer in sorted(CANONICAL_PRODUCERS):
            with pytest.raises(SandboxRefused):
                sandbox.require_allowed(producer)

    def test_allowlist_refusal_names_the_producer(self) -> None:
        sandbox = TuringSandbox(allowed_producers=frozenset({"blog"}), max_output_tokens=10)
        with pytest.raises(SandboxRefused, match="curiosity"):
            sandbox.require_allowed("curiosity")
        sandbox.require_allowed("blog")  # must not raise

    def test_output_token_clamp(self) -> None:
        sandbox = TuringSandbox(allowed_producers=CANONICAL_PRODUCERS, max_output_tokens=300)
        assert sandbox.clamp_output_tokens(None) == 300  # unbounded request -> ceiling
        assert sandbox.clamp_output_tokens(5000) == 300  # above ceiling -> clamped
        assert sandbox.clamp_output_tokens(100) == 100  # under ceiling -> untouched
        with pytest.raises(ValueError, match="max_tokens"):
            sandbox.clamp_output_tokens(0)

    async def test_sandboxed_provider_clamps_every_call(self) -> None:
        provider = RecordingProvider()
        sandbox = TuringSandbox(allowed_producers=CANONICAL_PRODUCERS, max_output_tokens=256)
        sandboxed = SandboxedProvider(provider, sandbox)  # type: ignore[arg-type]
        await sandboxed.acomplete("p1", max_tokens=2000)
        await sandboxed.acomplete("p2")  # unbounded request
        sandboxed.complete("p3", max_tokens=64)
        assert [c["max_tokens"] for c in provider.calls] == [256, 256, 64]
        assert sandboxed.calls == 3


# ------------------------------------------------------- budgeted memory ------


class TestBudgetedMemoryBridge:
    async def test_write_under_bound_delegates(self) -> None:
        memory = RecordingMemory()
        ledger = BudgetLedger(TuringBudget(max_producer_runs=1, max_memory_writes=3))
        budgeted = BudgetedMemoryBridge(memory, ledger, clock=Clock())  # type: ignore[arg-type]
        memory_id = await budgeted.store_episode(content="c", tier="observation", weight=0.2)
        assert memory_id == "mem-1"
        assert len(memory.calls) == 1
        assert ledger.memory_writes_charged == 1

    async def test_write_at_bound_refused_before_delegation(self) -> None:
        memory = RecordingMemory()
        ledger = BudgetLedger(TuringBudget(max_producer_runs=1, max_memory_writes=1))
        budgeted = BudgetedMemoryBridge(memory, ledger, clock=Clock())  # type: ignore[arg-type]
        await budgeted.store_episode(content="first", tier="observation")
        with pytest.raises(BudgetExhaustedError, match="memory-writes"):
            await budgeted.store_episode(content="second", tier="observation")
        # Fail-closed: the refused write never reached the wrapped store.
        assert [c["content"] for c in memory.calls] == ["first"]

    async def test_reads_delegate_and_charge_nothing(self) -> None:
        memory = RecordingMemory()
        ledger = BudgetLedger(TuringBudget(max_producer_runs=0, max_memory_writes=0))
        budgeted = BudgetedMemoryBridge(memory, ledger, clock=Clock())  # type: ignore[arg-type]
        results = await budgeted.retrieve_episodes("q", limit=2)
        assert results == [{"query": "q", "limit": 2}]
        assert ledger.memory_writes_charged == 0


# ------------------------------------------------------------------ journal ---


class TestJournal:
    def test_capacity_is_validated(self) -> None:
        with pytest.raises(ValueError, match="capacity"):
            ProducerRunJournal(capacity=0)

    def test_records_and_trims_oldest_first(self) -> None:
        journal = ProducerRunJournal(capacity=2)
        clock = Clock()
        for name in ("blog", "curiosity", "emotion"):
            clock.advance(minutes=1)
            journal.record(
                ProducerRunRecord(
                    activation_id="a-1",
                    producer=name,
                    ran_at=clock(),
                    output_chars=1,
                    output_head="x",
                )
            )
        assert len(journal) == 2
        # Bounded state (#859): the oldest record fell off, never unbounded growth.
        assert [e.producer for e in journal.entries()] == ["curiosity", "emotion"]

    def test_refuses_ambiguous_or_malformed_audit_records(self) -> None:
        # The journal is the audit trail an operator reads; a record whose
        # timestamp is naive, whose excerpt breaks the journal's memory bound,
        # or whose excerpt contradicts the claimed output size would corrupt
        # exactly that reading.
        with pytest.raises(ValueError, match="timezone-aware"):
            ProducerRunRecord(
                activation_id="a-1",
                producer="blog",
                ran_at=datetime(2026, 12, 21, 12, 0, 0),
                output_chars=3,
                output_head="abc",
            )
        with pytest.raises(ValueError, match="bound"):
            ProducerRunRecord(
                activation_id="a-1",
                producer="blog",
                ran_at=T0,
                output_chars=300,
                output_head="x" * (200 + 1),
            )
        with pytest.raises(ValueError, match="longer"):
            ProducerRunRecord(
                activation_id="a-1",
                producer="blog",
                ran_at=T0,
                output_chars=2,
                output_head="abc",
            )


# ------------------------------------------------------------------ cycle -----


def _cycle(
    *,
    activation: TuringActivation | None = None,
    budget: TuringBudget | None = None,
    sandbox: TuringSandbox | None = None,
    journal: ProducerRunJournal | None = None,
    clock: Clock | None = None,
) -> AutonomousProducerCycle:
    return AutonomousProducerCycle(
        activation=activation
        or activate(activated_by="op-1", reason="approved research window", at=T0),
        budget=budget or TuringBudget(max_producer_runs=10, max_memory_writes=10),
        sandbox=sandbox
        or TuringSandbox(allowed_producers=CANONICAL_PRODUCERS, max_output_tokens=512),
        journal=journal,
        clock=clock or Clock(),
    )


class TestAutonomousProducerCycle:
    async def test_refuses_expired_activation_and_spends_nothing(self) -> None:
        clock = Clock()
        journal = ProducerRunJournal()
        expired = activate(
            activated_by="op-1", reason="r", at=T0, expires_at=T0 + timedelta(hours=1)
        )
        cycle = AutonomousProducerCycle(
            activation=expired,
            budget=TuringBudget(max_producer_runs=5, max_memory_writes=5),
            sandbox=TuringSandbox(allowed_producers=CANONICAL_PRODUCERS, max_output_tokens=10),
            journal=journal,
            clock=clock,
        )
        clock.advance(days=2)  # past the activation's expiry
        log: list[str] = []
        with pytest.raises(AutonomyRefused, match="no live activation"):
            await cycle.run("blog", lambda: _produce("x", log))
        assert log == []  # the producer body never ran
        assert cycle.ledger.producer_runs_charged == 0
        assert len(journal) == 0

    async def test_refusal_order_activation_before_sandbox_before_budget(self) -> None:
        """Each control refuses before the next spends anything."""
        log: list[str] = []

        # 1. Expired activation: refused before the sandbox or budget is consulted.
        clock = Clock()
        expired = activate(
            activated_by="op-1", reason="r", at=T0, expires_at=T0 + timedelta(hours=1)
        )
        cycle = AutonomousProducerCycle(
            activation=expired,
            budget=TuringBudget(max_producer_runs=5, max_memory_writes=5),
            sandbox=TuringSandbox(allowed_producers=CANONICAL_PRODUCERS, max_output_tokens=10),
            clock=clock,
        )
        clock.advance(days=2)
        with pytest.raises(AutonomyRefused):
            await cycle.run("blog", lambda: _produce("x", log))
        assert cycle.ledger.producer_runs_charged == 0

        # 2. Live activation, non-allowlisted producer: sandbox refusal, no charge.
        cycle = _cycle(
            sandbox=TuringSandbox(allowed_producers=frozenset({"blog"}), max_output_tokens=10)
        )
        with pytest.raises(SandboxRefused):
            await cycle.run("curiosity", lambda: _produce("x", log))
        assert cycle.ledger.producer_runs_charged == 0

        # 3. Live activation, allowlisted producer, zero budget: budget refusal,
        #    and the produce() body still never ran.
        cycle = _cycle(
            budget=TuringBudget(max_producer_runs=0, max_memory_writes=0),
        )
        with pytest.raises(BudgetExhaustedError, match="producer-runs"):
            await cycle.run("blog", lambda: _produce("x", log))
        assert log == []

    async def test_happy_path_charges_and_journals(self) -> None:
        clock = Clock()
        journal = ProducerRunJournal()
        cycle = _cycle(clock=clock, journal=journal)
        activation = cycle.activation
        log: list[str] = []
        output = await cycle.run("blog", lambda: _produce("hello", log))
        assert output == "hello"
        assert log == ["ran"]
        assert cycle.ledger.producer_runs_charged == 1
        (entry,) = journal.entries()
        assert entry.activation_id == activation.activation_id
        assert entry.producer == "blog"
        assert entry.ran_at == T0
        assert entry.output_chars == 5
        assert entry.output_head == "hello"

    async def test_declined_producer_is_charged_and_journaled(self) -> None:
        journal = ProducerRunJournal()
        cycle = _cycle(journal=journal)
        output = await cycle.run("emotion", lambda: _produce(None, []))
        assert output is None
        # An admitted attempt spent the budget even though nothing was produced.
        assert cycle.ledger.producer_runs_charged == 1
        (entry,) = journal.entries()
        assert entry.output_chars == 0
        assert entry.output_head == ""

    async def test_budget_exhaustion_stops_further_runs(self) -> None:
        cycle = _cycle(budget=TuringBudget(max_producer_runs=1, max_memory_writes=1))
        await cycle.run("blog", lambda: _produce("one", []))
        with pytest.raises(BudgetExhaustedError, match="producer-runs"):
            await cycle.run("blog", lambda: _produce("two", []))

    async def test_cycle_seams_enforce_the_envelope_end_to_end(self) -> None:
        """The integration proof: a real producer inside the envelope.

        The BlogProducer runs through the cycle's budgeted memory and
        sandboxed provider seams; the provider call is clamped to the sandbox
        ceiling, the memory write is charged, and the journal records the run.
        """
        clock = Clock()
        memory = RecordingMemory()
        provider = RecordingProvider(reply="TITLE: Morning\nBody line.")
        journal = ProducerRunJournal()
        cycle = _cycle(clock=clock, journal=journal)
        producer = BlogProducer(
            memory=BudgetedMemoryBridge(memory, cycle.ledger, clock=clock),  # type: ignore[arg-type]
            provider=SandboxedProvider(provider, cycle.sandbox),  # type: ignore[arg-type]
            security=AllowingSecurity(),  # type: ignore[arg-type]
            self_id="self-1",
            facet_scores={"creativity": 5.0},
        )
        output = await cycle.run(
            "blog",
            lambda: producer.produce(_mood(valence=1.0)),
        )
        assert output is not None and output.startswith("# Morning")
        # The sandbox ceiling (512) clamped the producer's request (2000).
        assert provider.calls[0]["max_tokens"] == 512
        # The write went through the wrapped seam and was charged.
        assert memory.calls[0]["tier"] == "accomplishment"
        assert cycle.ledger.memory_writes_charged == 1
        (entry,) = journal.entries()
        assert entry.producer == "blog" and entry.output_chars == len(output or "")

    async def test_memory_write_bound_stops_a_producer_mid_flight(self) -> None:
        clock = Clock()
        memory = RecordingMemory()
        provider = RecordingProvider(reply="TITLE: T\nBody.")
        cycle = _cycle(
            budget=TuringBudget(max_producer_runs=5, max_memory_writes=0),
            clock=clock,
        )
        producer = BlogProducer(
            memory=BudgetedMemoryBridge(memory, cycle.ledger, clock=clock),  # type: ignore[arg-type]
            provider=SandboxedProvider(provider, cycle.sandbox),  # type: ignore[arg-type]
            security=AllowingSecurity(),  # type: ignore[arg-type]
            self_id="self-1",
            facet_scores={"creativity": 5.0},
        )
        # The producer runs, but its memory write is refused at the bound.
        # The refusal is fail-loud: it surfaces out of the run instead of
        # being swallowed into a silent no-write, and nothing reached the store.
        with pytest.raises(BudgetExhaustedError, match="memory-writes"):
            await cycle.run("blog", lambda: producer.produce(_mood(valence=1.0)))
        assert memory.calls == []
        # The admitted attempt itself was still charged.
        assert cycle.ledger.producer_runs_charged == 1


# ------------------------------------------------------- reversibility --------


class TestSelfEditUninstall:
    def _installed(self) -> tuple[Any, SelfEditGate, GraphEditor]:
        gate = SelfEditGate(
            base_envelope(
                editable_prompt_sections=SECTIONS,
                authorized_binding_ids=BINDINGS,
                memory_retrieval_strategies=STRATEGIES,
            )
        )
        editor = GraphEditor(InMemoryGraphVersionStore(), max_direct_ops=BASE_MAX_GRAPH_OPS)
        install = install_turing_self_edit(
            gate.envelope,
            capabilities=frozenset(
                {TuringCapability.REFLECTION, TuringCapability.SELF_MODIFICATION_EXPANSION}
            ),
            graph_editor=editor,
            gate=gate,
            expanded_prompt_sections=frozenset({EXPANDED_SECTION}),
            additional_authorized_binding_ids=frozenset({EXTRA_BINDING}),
        )
        return install, gate, editor

    def test_requires_operator_facts(self) -> None:
        install, _, _ = self._installed()
        with pytest.raises(ValueError, match="operator"):
            install.uninstall(uninstalled_by="  ", reason="r")
        with pytest.raises(ValueError, match="reason"):
            install.uninstall(uninstalled_by="op-1", reason=" ")

    def test_uninstall_restores_base_envelope_on_the_same_gate(self) -> None:
        install, gate, _ = self._installed()
        # Sanity: the expansion is live before the reversal.
        assert EXPANDED_SECTION in gate.envelope.editable_prompt_sections
        assert gate.envelope.max_graph_ops == TURING_MAX_GRAPH_OPS

        record = install.uninstall(uninstalled_by="op-1", reason="window closed")

        # Same gate object, base policy: object identity is the proof that no
        # second gate was minted and the root Agent's own gate is reverted.
        assert record.install is install
        assert gate is install.gate
        assert gate.envelope is install.base
        assert gate.envelope.max_graph_ops == BASE_MAX_GRAPH_OPS
        assert EXPANDED_SECTION not in gate.envelope.editable_prompt_sections

    def test_uninstalled_gate_refuses_expanded_section_but_keeps_base(self) -> None:
        install, gate, _ = self._installed()
        install.uninstall(uninstalled_by="op-1", reason="r")
        with pytest.raises(SelfEditRefused, match="prompt-section"):
            gate.check_prompt(PromptSelfEdit(section=EXPANDED_SECTION, content="expanded text"))
        # The base envelope still works exactly as before Turing.
        checked = gate.check_prompt(PromptSelfEdit(section="instructions.style", content="ok"))
        assert checked.section == "instructions.style"

    def test_uninstall_closes_operator_granted_bindings(self) -> None:
        install, gate, _ = self._installed()
        assert EXTRA_BINDING in gate.envelope.effective_authorized_binding_ids
        install.uninstall(uninstalled_by="op-1", reason="r")
        assert EXTRA_BINDING not in gate.envelope.effective_authorized_binding_ids
        with pytest.raises(SelfEditRefused, match="tool-authorization"):
            gate.check_tool(ToolSelfEdit(binding_ids=(EXTRA_BINDING,)))

    def test_persona_stays_confirmation_gated_after_uninstall(self) -> None:
        install, gate, _ = self._installed()
        install.uninstall(uninstalled_by="op-1", reason="r")
        # Reversal never *opens* anything: Persona was never an envelope domain
        # in any tier, before or after.
        assert SelfEditDomain.PERSONA not in gate.envelope.domains

    def test_uninstall_record_carries_operator_facts(self) -> None:
        install, _, _ = self._installed()
        at = datetime(2026, 12, 21, 18, 0, 0, tzinfo=UTC)
        record = install.uninstall(uninstalled_by="op-1", reason="window closed", at=at)
        assert record.uninstalled_by == "op-1"
        assert record.reason == "window closed"
        assert record.uninstalled_at == at
        assert record.install is install

    def test_uninstall_is_idempotent_at_policy_level(self) -> None:
        install, gate, _ = self._installed()
        first = install.uninstall(uninstalled_by="op-1", reason="r", at=T0)
        second = install.uninstall(uninstalled_by="op-1", reason="r again", at=T0)
        assert gate.envelope is install.base
        assert first.uninstalled_at == second.uninstalled_at == T0

    def test_rejects_naive_uninstall_timestamp(self) -> None:
        install, _, _ = self._installed()
        # The uninstall record is audit data: a naive timestamp cannot
        # round-trip its instant across timezones.
        with pytest.raises(ValueError, match="timezone-aware"):
            install.uninstall(
                uninstalled_by="op-1",
                reason="r",
                at=datetime(2026, 12, 21, 18, 0, 0),
            )

    def test_module_level_reversal_matches_the_install_seam(self) -> None:
        install, gate, _ = self._installed()
        record = uninstall_turing_self_edit(
            install, uninstalled_by="op-1", reason="window closed", at=T0
        )
        assert gate.envelope is install.base
        assert record.install is install
        assert record.uninstalled_by == "op-1"
        assert record.reason == "window closed"
        assert record.uninstalled_at == T0
