"""Operator controls envelope for Turing's autonomous layer (#27 slice).

Slice ``turing-activation-budget-sandbox-controls``: explicit operator
activation, budget, sandbox and reversibility envelope for Turing.

The autonomous layer — the proactive producers (blog, self-reflection,
curiosity, emotion) and the self-modification expansion — is exactly the part
of Turing that acts *unprompted*. This module is the envelope around it. Four
controls, all explicit and fail-closed:

* **Activation** (:class:`TuringActivation`, :class:`AutonomousProducerCycle`):
  autonomous runs are admitted only under a live activation an operator
  recorded — who switched it on, why, when, and (optionally) until when.
  Nothing is default-on: an envelope with no activation refuses every run,
  and one whose expiry passed refuses every further run.
* **Budget** (:class:`TuringBudget`, :class:`BudgetLedger`): per-activation
  bounds on producer runs, episodic memory writes, and a wall-clock deadline.
  The ledger charges before acting and refuses the action that would cross a
  bound — it never silently drops work. A zero bound is a valid fail-closed
  posture: an activation that may not produce anything.
* **Sandbox** (:class:`TuringSandbox`, :class:`SandboxedProvider`): the world
  the autonomous layer may touch. The producer allowlist is a closed
  vocabulary (unknown names are refused, not ignored), and every model call
  leaving the layer carries the sandbox's output-token ceiling — no unbounded
  generation through a ``None`` max_tokens, and a requested ceiling above the
  sandbox's is clamped at the provider seam.
* **Reversibility**: the envelope stops deterministically. When the
  activation ends — expiry, or the operator simply withholding it — nothing
  autonomous runs, and no state carries over: each activation binds a fresh
  ledger and journal, so there is no process-global cognitive authority
  (#859). The self-edit expansion gains an operator-invoked
  :meth:`TuringSelfEditInstall.uninstall` (in ``maistro_turing.self_edit``)
  that restores the base envelope on the *same* gate instance. Every admitted
  run is recorded in a bounded :class:`ProducerRunJournal` — the audit trail
  an operator needs to act on what Turing did. The journal is a record, not a
  fake undo: episodic memory exposes no delete seam, so reversal of a memory
  write goes through the canonical memory surface, never a Turing-owned one.

Authority discipline: this module composes the canonical seams (the memory
bridge's validated write seam, the provider bridge, the self-edit gate). It
owns no store, no scheduler, no identity, and no activation path with a
built-in credential — the operator facts on an activation are the point. It
does not reopen what #54 dormancy closes: the backend route seam stays
fail-closed while dormant, and this envelope governs the autonomous layer
*inside* an already-enabled surface.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from maistro_turing.bridge import TuringMemory, TuringProvider

#: The closed vocabulary of producers the sandbox can admit. A name outside
#: this set is a configuration error, not an unknown risk to wave through:
#: the autonomous layer's surface is these four producers, and the sandbox
#: knows exactly that surface.
CANONICAL_PRODUCERS: frozenset[str] = frozenset({"blog", "curiosity", "emotion", "self-reflection"})

#: Journal capacity default: one hundred admitted runs. Bounded state (#859):
#: a long-lived activation cannot grow process memory without limit; the
#: oldest records fall off first.
DEFAULT_JOURNAL_CAPACITY = 100

#: How much of one run's output the journal keeps. The durable trace of an
#: autonomous action is the episodic memory the producer wrote through the
#: validated seam; the journal keeps enough to identify the run, not a
#: second copy of everything it said.
OUTPUT_HEAD_CHARS = 200


def _require_aware(value: datetime, what: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware, got a naive datetime")


def _utc_now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------- activation -----


@dataclass(frozen=True)
class TuringActivation:
    """One explicit operator decision that Turing's autonomous layer may run.

    Recorded, not inferred: the operator principal and the reason are the
    record — an activation without them is not constructed. ``expires_at``
    bounds the decision in time; an expired activation admits nothing, and
    renewing means recording a new activation, not stretching the old one.
    """

    activation_id: str
    activated_by: str
    reason: str
    activated_at: datetime
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.activated_by.strip():
            raise ValueError("an activation must name the operator who made it")
        if not self.reason.strip():
            raise ValueError("an activation must record why it was made")
        _require_aware(self.activated_at, "activated_at")
        if self.expires_at is not None:
            _require_aware(self.expires_at, "expires_at")
            if self.expires_at <= self.activated_at:
                raise ValueError("expires_at must be strictly after activated_at")

    def covers(self, at: datetime) -> bool:
        """Whether this activation is live at ``at`` (started, not expired)."""
        if at < self.activated_at:
            return False
        return self.expires_at is None or at < self.expires_at


def activate(
    *,
    activated_by: str,
    reason: str,
    at: datetime | None = None,
    expires_at: datetime | None = None,
    activation_id: str | None = None,
) -> TuringActivation:
    """Record one operator activation; the one way to make one.

    ``at`` defaults to now (UTC). ``activation_id`` defaults to a generated
    identifier; tests and audit tooling may pin one explicitly.
    """
    return TuringActivation(
        activation_id=activation_id if activation_id is not None else uuid.uuid4().hex,
        activated_by=activated_by,
        reason=reason,
        activated_at=at if at is not None else _utc_now(),
        expires_at=expires_at,
    )


# ------------------------------------------------------------------ budget ----


@dataclass(frozen=True)
class TuringBudget:
    """The per-activation bounds on autonomous work.

    A zero bound is valid and means exactly what it says: this activation
    admits no producer runs (or no memory writes) at all. Negative bounds are
    refused — a budget that means "less than nothing" is a bug, not a limit.
    """

    max_producer_runs: int
    max_memory_writes: int
    #: When the budget closes, regardless of counts. ``None`` = no deadline.
    deadline: datetime | None = None

    def __post_init__(self) -> None:
        if self.max_producer_runs < 0:
            raise ValueError("max_producer_runs must be >= 0")
        if self.max_memory_writes < 0:
            raise ValueError("max_memory_writes must be >= 0")
        if self.deadline is not None:
            _require_aware(self.deadline, "deadline")


class BudgetExhaustedError(RuntimeError):
    """A bound was crossed; the action was refused before it happened.

    ``bound`` names which one: ``"producer-runs"``, ``"memory-writes"``, or
    ``"deadline"``.
    """

    def __init__(self, bound: str, detail: str = "") -> None:
        self.bound = bound
        message = f"Turing budget exhausted: {bound}"
        if detail:
            message = f"{message} ({detail})"
        super().__init__(message)


class BudgetLedger:
    """Charges autonomous work against a budget; refuses what would cross it.

    Charging happens *before* the work: a refused charge leaves the counts
    untouched and the caller holding an exception, never a silently dropped
    write or a half-run producer. The ledger is bound to one activation's
    envelope — a new activation means a new ledger, so budget never carries
    over between activations.
    """

    def __init__(self, budget: TuringBudget, *, activation_id: str = "") -> None:
        self._budget = budget
        self._activation_id = activation_id
        self._producer_runs = 0
        self._memory_writes = 0

    @property
    def budget(self) -> TuringBudget:
        return self._budget

    @property
    def activation_id(self) -> str:
        return self._activation_id

    @property
    def producer_runs_charged(self) -> int:
        return self._producer_runs

    @property
    def memory_writes_charged(self) -> int:
        return self._memory_writes

    @property
    def remaining_producer_runs(self) -> int:
        return self._budget.max_producer_runs - self._producer_runs

    @property
    def remaining_memory_writes(self) -> int:
        return self._budget.max_memory_writes - self._memory_writes

    def charge_producer_run(self, *, at: datetime) -> None:
        """Admit one producer run, or refuse it at a bound."""
        _require_aware(at, "at")
        self._require_open(at)
        if self.remaining_producer_runs < 1:
            # The refusal names what the activation had already spent: the
            # error is the audit fact the operator acts on.
            raise BudgetExhaustedError(
                "producer-runs",
                f"{self.producer_runs_charged} of {self._budget.max_producer_runs} "
                "charged this activation",
            )
        self._producer_runs += 1

    def charge_memory_write(self, *, at: datetime) -> None:
        """Admit one episodic memory write, or refuse it at a bound."""
        _require_aware(at, "at")
        self._require_open(at)
        if self.remaining_memory_writes < 1:
            raise BudgetExhaustedError(
                "memory-writes",
                f"{self.memory_writes_charged} of {self._budget.max_memory_writes} "
                "charged this activation",
            )
        self._memory_writes += 1

    def _require_open(self, at: datetime) -> None:
        if self._budget.deadline is not None and at >= self._budget.deadline:
            raise BudgetExhaustedError("deadline")


# ----------------------------------------------------------------- sandbox ----


class SandboxRefused(RuntimeError):
    """The requested producer is outside the sandbox allowlist."""


@dataclass(frozen=True)
class TuringSandbox:
    """What the autonomous layer may touch, declared once and checked twice.

    ``allowed_producers`` must be a subset of :data:`CANONICAL_PRODUCERS` —
    a name the sandbox has never heard of is refused at construction, not
    carried around as a latent capability. An empty allowlist is valid and
    fail-closed: the layer is switched on but may run nothing.

    ``max_output_tokens`` is the ceiling every model call leaving the layer
    carries, whatever the producer asked for.
    """

    allowed_producers: frozenset[str]
    max_output_tokens: int

    def __post_init__(self) -> None:
        unknown = sorted(set(self.allowed_producers) - CANONICAL_PRODUCERS)
        if unknown:
            raise ValueError(
                "sandbox allowlist names unknown producers: "
                f"{', '.join(unknown)}; the autonomous surface is "
                f"{', '.join(sorted(CANONICAL_PRODUCERS))}"
            )
        if self.max_output_tokens < 1:
            raise ValueError("max_output_tokens must be >= 1")

    def require_allowed(self, producer: str) -> None:
        """Refuse any producer outside the allowlist."""
        if producer not in self.allowed_producers:
            raise SandboxRefused(
                f"producer {producer!r} is outside the sandbox allowlist "
                f"({', '.join(sorted(self.allowed_producers)) or 'empty'})"
            )

    def clamp_output_tokens(self, requested: int | None) -> int:
        """The token ceiling a model call may carry: the sandbox's, not more.

        ``None`` (an unbounded request) becomes the ceiling. A request above
        the ceiling is clamped to it. A non-positive request is malformed and
        refused rather than passed through.
        """
        if requested is None:
            return self.max_output_tokens
        requested_int = int(requested)
        if requested_int < 1:
            raise ValueError(f"max_tokens must be >= 1 when given, got {requested!r}")
        return min(requested_int, self.max_output_tokens)


class SandboxedProvider:
    """Wraps a provider bridge so every model call carries the sandbox ceiling.

    Implements the same seam (:class:`TuringProvider`) producers already
    call, so it drops in at construction: the producer cannot bypass the
    ceiling because it cannot reach the wrapped provider at all.
    """

    def __init__(self, provider: TuringProvider, sandbox: TuringSandbox) -> None:
        self._provider = provider
        self._sandbox = sandbox
        #: How many model calls left the sandbox — audit/observation only.
        self.calls = 0

    def complete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str:
        self.calls += 1
        return self._provider.complete(
            prompt, max_tokens=self._sandbox.clamp_output_tokens(max_tokens), pool=pool
        )

    async def acomplete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str:
        self.calls += 1
        return await self._provider.acomplete(
            prompt, max_tokens=self._sandbox.clamp_output_tokens(max_tokens), pool=pool
        )


# ------------------------------------------------------- budgeted memory ------


class BudgetedMemoryBridge:
    """Wraps a memory seam so episodic writes charge the ledger first.

    Implements the same seam (:class:`TuringMemory`) producers already take,
    so the write bound is enforced where the writes actually happen — a
    producer constructed with this bridge cannot write past the budget,
    because this is the only memory seam it holds. A refused write raises
    *before* delegation: the wrapped store never sees it.
    """

    def __init__(
        self,
        memory: TuringMemory,
        ledger: BudgetLedger,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._memory = memory
        self._ledger = ledger
        self._clock = clock or _utc_now

    async def store_episode(
        self,
        *,
        content: str,
        tier: str,
        source: str = "i_did",
        weight: float = 0.3,
        intent: str = "",
        context: dict[str, Any] | None = None,
    ) -> str:
        self._ledger.charge_memory_write(at=self._clock())
        return await self._memory.store_episode(
            content=content,
            tier=tier,
            source=source,
            weight=weight,
            intent=intent,
            context=context,
        )

    async def retrieve_episodes(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        # Reads are not budgeted work: they consume nothing and are refused
        # nowhere. The bound governs what the layer *changes*.
        return await self._memory.retrieve_episodes(query, limit=limit)

    async def store_learning(
        self,
        *,
        category: str,
        trigger_keys: list[str],
        learning: str,
        tool_name: str = "",
    ) -> int:
        return await self._memory.store_learning(
            category=category,
            trigger_keys=trigger_keys,
            learning=learning,
            tool_name=tool_name,
        )


# ------------------------------------------------------------------ journal ---


@dataclass(frozen=True)
class ProducerRunRecord:
    """One admitted autonomous run, as the journal holds it."""

    activation_id: str
    producer: str
    ran_at: datetime
    output_chars: int
    output_head: str

    def __post_init__(self) -> None:
        # The journal is the audit trail an operator reads; a record whose
        # timestamp is ambiguous, whose excerpt breaks the journal's memory
        # bound, or whose excerpt contradicts the output size it claims would
        # corrupt exactly that reading.
        _require_aware(self.ran_at, "ran_at")
        if len(self.output_head) > OUTPUT_HEAD_CHARS:
            raise ValueError(
                f"output_head must stay within the journal's {OUTPUT_HEAD_CHARS}-character bound"
            )
        if self.output_chars < len(self.output_head):
            raise ValueError("output_head cannot be longer than the output_chars it excerpts")


class ProducerRunJournal:
    """Bounded audit trail of admitted autonomous runs.

    Capacity-bounded (#859): at capacity the oldest record falls off first.
    This is a record, not an undo: the canonical memory surface owns what
    happened to each write, and this journal says what to look for there.
    """

    def __init__(self, *, capacity: int = DEFAULT_JOURNAL_CAPACITY) -> None:
        if capacity < 1:
            raise ValueError("journal capacity must be >= 1")
        self._entries: deque[ProducerRunRecord] = deque(maxlen=capacity)

    def record(self, entry: ProducerRunRecord) -> None:
        self._entries.append(entry)

    def entries(self) -> tuple[ProducerRunRecord, ...]:
        return tuple(self._entries)

    def __len__(self) -> int:
        return len(self._entries)


# -------------------------------------------------------------- the cycle -----


class AutonomyRefused(RuntimeError):
    """Autonomous work was refused: no live activation covers the request."""


class AutonomousProducerCycle:
    """Admits one producer run through the full controls envelope.

    The composition point for the autonomous layer: construct it with the
    recorded activation, budget, and sandbox, build the producers on the
    canonical seams it governs — :class:`BudgetedMemoryBridge` over
    :attr:`ledger` and :class:`SandboxedProvider` over :attr:`sandbox` — and
    run them only through :meth:`run`. Refusal order is deliberate and
    fail-closed: activation first (nothing runs without one), then the
    sandbox (nothing runs outside the allowlist), then the budget (nothing
    runs past a bound) — so a refused run spends nothing and journal
    nothing.
    """

    def __init__(
        self,
        *,
        activation: TuringActivation,
        budget: TuringBudget,
        sandbox: TuringSandbox,
        journal: ProducerRunJournal | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._activation = activation
        self._ledger = BudgetLedger(budget, activation_id=activation.activation_id)
        self._sandbox = sandbox
        self._journal = journal
        self._clock = clock or _utc_now

    @property
    def activation(self) -> TuringActivation:
        return self._activation

    @property
    def sandbox(self) -> TuringSandbox:
        return self._sandbox

    @property
    def ledger(self) -> BudgetLedger:
        return self._ledger

    async def run(
        self,
        producer: str,
        produce: Callable[[], Awaitable[str | None]],
    ) -> str | None:
        """Run one producer under the envelope, or refuse it before it starts.

        An admitted attempt is charged to the budget even when the producer
        then declines its own drive gate and returns ``None``: the cycle's
        bound governs autonomous *attempts*, and a decline still spent one.
        The journal records every admitted attempt, declines included
        (``output_chars == 0``), so the audit trail matches the charges.
        """
        at = self._clock()
        if not self._activation.covers(at):
            raise AutonomyRefused(
                f"no live activation at {at.isoformat()} "
                f"(activation {self._activation.activation_id} by "
                f"{self._activation.activated_by!r})"
            )
        self._sandbox.require_allowed(producer)
        self._ledger.charge_producer_run(at=at)
        output = await produce()
        if self._journal is not None:
            text = output or ""
            self._journal.record(
                ProducerRunRecord(
                    activation_id=self._activation.activation_id,
                    producer=producer,
                    ran_at=at,
                    output_chars=len(text),
                    output_head=text[:OUTPUT_HEAD_CHARS],
                )
            )
        return output


__all__ = [
    "CANONICAL_PRODUCERS",
    "DEFAULT_JOURNAL_CAPACITY",
    "OUTPUT_HEAD_CHARS",
    "AutonomousProducerCycle",
    "AutonomyRefused",
    "BudgetExhaustedError",
    "BudgetLedger",
    "BudgetedMemoryBridge",
    "ProducerRunJournal",
    "ProducerRunRecord",
    "SandboxRefused",
    "SandboxedProvider",
    "TuringActivation",
    "TuringBudget",
    "TuringSandbox",
    "activate",
]
