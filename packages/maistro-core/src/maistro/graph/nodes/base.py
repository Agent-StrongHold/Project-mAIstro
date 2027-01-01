"""Node contract for the DAG-first self-improving fleet.

Every node in a user DAG implements this contract: typed input + output
Pydantic schemas plus an async `run()` method. Node *kinds* differ in their
execution semantics — sync LLM, sync tool, sync pure transform, wait (durable
async), hitl (paused on user input), composite (sub-DAG), negative_signal
(emits a cost into the blackboard).

This module defines the shape; concrete kinds (jira.poll, llm.summarize,
human.ask_question, ...) live in sibling modules and self-register via
``register_node`` from :mod:`maistro.graph.nodes`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from collections.abc import Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar, Generic, Literal, NoReturn, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SerializeAsAny

InputT = TypeVar("InputT", bound=BaseModel)
OutputT = TypeVar("OutputT", bound=BaseModel)

# Categorical taxonomy. The optimizer + UI reason about category, not just
# kind. e.g. "wait" + "hitl" categories trigger durable run-state checkpoints;
# "sync.*" categories never pause.
KindCategory = Literal[
    "sync.llm",
    "sync.tool",
    "sync.transform",
    "wait",
    "hitl",
    "composite",
    "negative_signal",
]


class ReplaySemantics(StrEnum):
    """Executable replay contract for one node kind.

    ``EFFECT_KEY`` is retryable only because the node binds its durable or
    external effect to :func:`replay_effect_key`; it is not a claim that the
    underlying operation is intrinsically idempotent.
    """

    PURE = "pure"
    IDEMPOTENT = "idempotent"
    EFFECT_KEY = "retryable_with_effect_key"
    NON_RETRYABLE = "non_retryable"

    @property
    def retryable(self) -> bool:
        return self is not ReplaySemantics.NON_RETRYABLE

    @property
    def idempotent(self) -> bool:
        return self in {ReplaySemantics.PURE, ReplaySemantics.IDEMPOTENT}


class NodeContext(BaseModel):
    """Per-execution context handed to every node's :meth:`Node.run`.

    Carries logical Run/Node identity plus the canonical NodeRun/Attempt IDs
    once physical execution begins, so nested capability Invocations can be
    correlated to the real execution spine. The GraphBlackboard lets the node
    read upstream signals and write annotations downstream nodes will see.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    run_id: str
    dag_id: str
    node_id: str
    node_run_id: str = ""
    attempt_id: str = ""
    user_id: str | None = None
    workspace_id: str | None = None
    project_id: str | None = None
    #: Host context for starting autonomy. Node inputs cannot set this.
    user_requested: bool = False
    # blackboard kept as Any so we don't force a circular import on
    # maistro.graph.types; in practice this is GraphBlackboard.
    blackboard: Any = None
    # Caller-provided budget hint; nodes may decline to run if exceeded.
    deadline_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    #: Self-reported result metadata (epic M4-I). A node's ``_execute`` may
    #: write here -- ``quality`` for the executor's escalation gate, an
    #: explicit ``result_state`` for plan supervision -- and ``BaseNode.run``
    #: merges it into the *successful* NodeResult's metadata after
    #: ``_execute`` returns. This is per-visit context: the executor builds a
    #: fresh ``NodeContext`` for every dispatch, so a report written here
    #: cannot leak into another visit. It is a report *about* an output, not a
    #: side channel for outcomes: failure metadata still travels on the
    #: raised exception (``result_metadata`` attribute) and pause metadata on
    #: ``pause_until``.
    result_metadata: dict[str, Any] = Field(default_factory=dict)


class NodeResult(BaseModel):
    """Uniform result envelope from every node, regardless of kind.

    `output` is the node's typed output (matching the class's
    ``output_schema``); the surrounding fields are the telemetry the
    optimizer + observability layer rely on.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    success: bool
    #: ``SerializeAsAny`` because the union member is bare ``BaseModel``, which
    #: declares no fields. Without it Pydantic serializes a typed output through
    #: that empty declared schema and the node's own fields are dropped -- so a
    #: persisted Attempt said the node produced nothing (#566). Duck-typed
    #: serialization writes the runtime model's real fields instead.
    #:
    #: ``JsonValue`` *beside* ``dict[str, Any]``, not instead of it. The write
    #: side accepts every ``BaseModel``, and a ``RootModel`` serializes to its
    #: root -- a list, or a bare scalar -- which a dict-only branch could not
    #: read back. But ``JsonValue`` alone narrows the write side: a mapping
    #: Pydantic can serialize without it already being JSON, say
    #: ``{"created_at": datetime.now(UTC)}``, then falls past both branches into
    #: the model one and raises from Pydantic's internals. The dict branch keeps
    #: those callers; ``JsonValue`` adds the shapes a serialized root model
    #: takes. Order matters: dict first, so a mapping never reaches the rest.
    #:
    #: Reading a record back gives the JSON value, not the original class: the
    #: envelope never recorded which model it was, and inventing one would be a
    #: guess.
    output: dict[str, Any] | JsonValue | SerializeAsAny[BaseModel] | None = None
    latency_ms: int = 0
    error_code: str | None = None  # http status / exception class / "timeout"
    error_message: str | None = None
    tokens_used: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    model_used: str | None = None
    cost_usd: float = 0.0
    # For wait/hitl: when the node has paused, set status = "paused" and
    # carry the resume metadata. Runtime checkpoints before persisting.
    status: Literal["completed", "paused", "failed"] = "completed"
    resume_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class Node(Protocol):
    """Structural protocol every node kind implements.

    Subclasses are expected to be Pydantic-compatible (or at least set the
    ``ClassVar`` schemas as ``type[BaseModel]``). The runtime executor reads
    the class-level metadata to decide checkpoint behavior, palette display,
    and optimizer hints.
    """

    kind: ClassVar[str]
    kind_category: ClassVar[KindCategory]
    input_schema: ClassVar[type[BaseModel]]
    output_schema: ClassVar[type[BaseModel]]
    cost_hint: ClassVar[float]  # 0.0 = free; 10.0 = very expensive
    replay_semantics: ClassVar[ReplaySemantics]
    external_io: ClassVar[bool]
    display_name: ClassVar[str]
    description: ClassVar[str]

    async def run(self, inputs: BaseModel, ctx: NodeContext) -> NodeResult: ...

    def logical_effect_key(self, inputs: BaseModel, ctx: NodeContext) -> str | None: ...


class BaseNode(Generic[InputT, OutputT]):
    """Concrete base class for node kinds — handles the boilerplate of
    timing, schema enforcement, and result envelope construction so subclasses
    only define :meth:`_execute`.

    Generic over the input/output Pydantic models so subclasses can declare:

        class JiraPollNode(BaseNode[JiraPollIn, JiraPollOut]):
            ...
            async def _execute(self, inputs: JiraPollIn, ctx: NodeContext) -> JiraPollOut: ...

    Pyright + mypy then enforce the input/output shapes for the subclass
    without LSP variance errors (the override narrows correctly because the
    parameter is typed at the Generic parameter, not at `BaseModel`).
    """

    kind: ClassVar[str] = ""
    kind_category: ClassVar[KindCategory] = "sync.transform"
    input_schema: ClassVar[type[BaseModel]]
    output_schema: ClassVar[type[BaseModel]]
    cost_hint: ClassVar[float] = 1.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.PURE
    external_io: ClassVar[bool] = False
    display_name: ClassVar[str] = ""
    description: ClassVar[str] = ""

    #: Container-owned authorities this node cannot do its work without, as
    #: ``{constructor keyword: authority name}`` (#1193, #1082). The production
    #: resolver reads this declaration and refuses to construct the node when
    #: one is missing — a node that declares ``run_store`` here can never be
    #: built with ``run_store=None`` and then report success for work it did
    #: not do. The constructor default stays permissive for direct, in-test
    #: construction; the declaration is what production composition obeys.
    required_authorities: ClassVar[Mapping[str, str]] = {}
    #: Authorities the node uses when the resolver has them and degrades
    #: truthfully without — the delegate node fails its NodeResult with "no
    #: a2a_delegator configured", the effect nodes keep a context that
    #: authorizes nothing. Same shape as ``required_authorities``.
    optional_authorities: ClassVar[Mapping[str, str]] = {}

    async def run(
        self, inputs: InputT | BaseModel | dict[str, Any], ctx: NodeContext
    ) -> NodeResult:
        # Validate inputs against the declared schema (defense in depth — the
        # caller should already have done this, but a misconfigured DAG could
        # skip it).
        if not isinstance(inputs, self.input_schema):
            validated: InputT = self.input_schema.model_validate(inputs)  # type: ignore[assignment]
        else:
            validated = inputs  # type: ignore[assignment]
        start = time.perf_counter()
        try:
            output = await self._execute(validated, ctx)
            latency_ms = int((time.perf_counter() - start) * 1000)
            # Self-reported result metadata first (epic M4-I): a node may
            # declare where its result leaves the world (e.g. the delegation
            # taxonomy's ACTIONABLE state). The executor owns the logical
            # effect key, so a node cannot spoof the reconciliation boundary
            # from its report.
            metadata = dict(ctx.result_metadata or {})
            return NodeResult(
                success=True,
                output=output,
                latency_ms=latency_ms,
                status="completed",
                metadata=metadata,
            )
        except _NodePaused as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            return NodeResult(
                success=True,
                output=None,
                latency_ms=latency_ms,
                status="paused",
                resume_at=exc.resume_at,
                # The runtime's classification is stamped last, over the node's
                # own metadata, not under it. ``paused_reason`` decides whether
                # the NodeRun parks PAUSED (a person owes an answer) or WAITING
                # (the system owes a retry) and which waker may re-enter it, so
                # a key the node carried -- including a ``resumed_pause`` dict
                # re-emitted verbatim on a second pause -- must not be able to
                # relabel the pause it is inside. The capability adapter already
                # refuses these keys for exactly this reason.
                metadata={**exc.metadata, "paused_reason": exc.reason},
            )
        except Exception as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            return NodeResult(
                success=False,
                output=None,
                latency_ms=latency_ms,
                status="failed",
                error_code=type(exc).__name__,
                error_message=str(exc)[:512],
                metadata=_failure_metadata(exc),
            )

    def logical_effect_key(self, inputs: InputT, ctx: NodeContext) -> str | None:
        """Return the stable key that makes an EFFECT_KEY replay safe.

        Nodes that do not expose a key fail closed in the graph retry fold;
        merely labeling a node retryable must not authorize a second effect.
        """
        del inputs, ctx
        return None

    async def _execute(self, inputs: InputT, ctx: NodeContext) -> OutputT:
        """Subclasses implement this. Return the typed output (or raise)."""
        raise NotImplementedError(f"{type(self).__name__}._execute not implemented")


def _failure_metadata(exc: Exception) -> dict[str, Any]:
    """Metadata a raising node attaches to its failed NodeResult, if a mapping."""
    carried = getattr(exc, "result_metadata", None)
    return dict(carried) if isinstance(carried, Mapping) else {}


class NodeCompositionError(RuntimeError):
    """A node was asked for without an authority it declares as required.

    Raised by the production resolver before construction (#1193), and by a
    node that was constructed directly without one and then asked to run: the
    node's own answer to "do the work" is this, never a success-shaped output
    saying nothing happened.
    """

    def __init__(self, kind: str, *, missing: Sequence[str]) -> None:
        self.kind = kind
        self.missing = tuple(missing)
        super().__init__(
            f"node kind {kind!r} requires {', '.join(self.missing)} and none was supplied; "
            "a node cannot be composed without an authority it declares as required"
        )


class _NodePaused(Exception):
    """Internal signal a wait/HITL node raises to surface a durable pause.

    Use :func:`pause_until` from the node ``_execute`` body rather than
    raising this directly.
    """

    def __init__(
        self,
        reason: str,
        *,
        resume_at: datetime | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.reason = reason
        self.resume_at = resume_at
        self.metadata = metadata or {}
        super().__init__(reason)


#: Every ``paused_reason`` a node in this package passes to :func:`pause_until`,
#: mapped to who is owed the next action.
#:
#: A pause reason is a cross-module contract, not a node-local string: the node
#: writes it and two *other* modules read it back to decide whether a person or
#: the system is waited on. One table here, beside the function that carries
#: the reason, is what lets those readers agree by construction instead of by
#: both being edited on the same day.
#:
#: They previously held two hand-written allowlists which agreed on two reasons
#: and omitted the rest, so `human.review_and_edit` and `human.delegate_to_role`
#: parked as "the system will retry" on both paths: a prompt nobody can see,
#: indistinguishable from a provider being down. A second literal set is a
#: second thing to forget, and the reason it got forgotten is that nothing
#: failed when it was.
#:
#: A reason absent from this table is not a new feature but an unclassified
#: one -- the readers fall back to WAITING and nothing says whether that was
#: the intent. A structural test over the node package's calls is what turns
#: that silent default into a failing one.
PAUSE_AWAITING_HUMAN_ANSWER = "awaiting_human_answer"
PAUSE_AWAITING_HUMAN_APPROVAL = "awaiting_human_approval"
PAUSE_AWAITING_HUMAN_REVIEW = "awaiting_human_review"
PAUSE_AWAITING_HUMAN_DECISION = "awaiting_human_decision"
PAUSE_AWAITING_ROLE_DELEGATE = "awaiting_role_delegate"
PAUSE_AWAITING_REMOTE_DELEGATION = "awaiting_remote_delegation"
PAUSE_AWAITING_HARNESS = "awaiting_harness"
PAUSE_WAITING_ON_JIRA_SUBTASKS = "waiting_on_jira_subtasks"
PAUSE_AWAITING_DELEGATION_RECONCILIATION = "awaiting_delegation_reconciliation"

#: Who each pause waits on. "human" means an external answer is owed and the
#: NodeRun parks PAUSED; "system" means a retry or poll is owed and it parks
#: WAITING. A remote delegation is answer-gated too: its responder is another
#: agent, but it must use the same durable answer/resume path as other
#: externally answered nodes. Every reason states its own answer, so adding a
#: pausing node is a question a reviewer sees rather than a default nobody chose.
PAUSE_REASON_OWNERS: dict[str, str] = {
    PAUSE_AWAITING_HUMAN_ANSWER: "human",
    PAUSE_AWAITING_HUMAN_APPROVAL: "human",
    PAUSE_AWAITING_HUMAN_REVIEW: "human",
    PAUSE_AWAITING_HUMAN_DECISION: "human",
    PAUSE_AWAITING_ROLE_DELEGATE: "human",
    PAUSE_AWAITING_REMOTE_DELEGATION: "human",
    PAUSE_AWAITING_HARNESS: "system",
    PAUSE_WAITING_ON_JIRA_SUBTASKS: "system",
    PAUSE_AWAITING_DELEGATION_RECONCILIATION: "system",
}


class _ClassifiedPauseReasons(AbstractSet[str]):
    """A read-only set view over a pause table, computed when it is read.

    Deliberately not a ``frozenset`` snapshot taken at import time. The tables
    above are the single classification authority, and an extension that adds a
    pausing node classifies its reason at *registration* time -- which is after
    this module has already been imported by every reader. A snapshot is a
    second copy of the answer, and the way a second copy fails is quietly: the
    executor keeps reading ``WAITING`` for a reason the table already calls
    human-owned, and nothing says so. Reading the table is what makes the two
    unable to disagree, which is the promise this comment has always made.
    """

    __slots__ = ("_expected", "_label", "_table")

    def __init__(self, table: dict[str, str], expected: str, label: str) -> None:
        self._table = table
        self._expected = expected
        self._label = label

    def __contains__(self, reason: object) -> bool:
        return self._table.get(str(reason)) == self._expected

    def __iter__(self) -> Iterator[str]:
        return iter(sorted(key for key, value in self._table.items() if value == self._expected))

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def __repr__(self) -> str:
        return f"<{self._label} pause reasons: {sorted(self)!r}>"


#: The reasons a *person* is owed an action, derived from the table above so
#: the two can never disagree. Both readers -- the durable graph executor's
#: `_is_human_pause` and the schedule consumer's yield disposition -- import
#: this rather than spelling the set themselves. It is a view over the table
#: rather than a copy of it so `register_pause_reason` below takes effect for
#: those readers the moment it is called.
HUMAN_PAUSE_REASONS: AbstractSet[str] = _ClassifiedPauseReasons(
    PAUSE_REASON_OWNERS, "human", "human-owned"
)

#: The two things that can make a pause resumable, named rather than inferred.
#:
#: ANSWER: the node dispatched something and is waiting to be told the outcome.
#: Re-entering it without that answer takes the *dispatch* branch again, so an
#: elapsed timer would repeat whatever the node already did -- for
#: `agent.delegate_remote`, a second delegation.
#:
#: ELAPSED: the node polls. Re-entering it re-reads the world, which is the
#: intended behaviour and is idempotent by construction.
RESUME_ON_ANSWER = "answer"
RESUME_ON_ELAPSED = "elapsed"

#: What each pause is waiting *for*, which is a different question from
#: `PAUSE_REASON_OWNERS`' "who owes the next action" and cannot be derived from
#: it: `awaiting_remote_delegation` is owed by the system and is still
#: answer-gated, because the system that owes it is another agent session.
#:
#: One table, beside the owners, for the same reason that one exists: a reader
#: that decides "may I run this node again?" from the reason string is making a
#: safety judgement, and a judgement spelled out per reason is one a reviewer
#: sees. A reason absent here is unclassified, not resumable -- the pause stays
#: parked and visible, which is the honest answer for a condition nobody stated.
PAUSE_RESUME_CONDITIONS: dict[str, str] = {
    PAUSE_AWAITING_HUMAN_ANSWER: RESUME_ON_ANSWER,
    PAUSE_AWAITING_HUMAN_APPROVAL: RESUME_ON_ANSWER,
    PAUSE_AWAITING_HUMAN_REVIEW: RESUME_ON_ANSWER,
    # The design-loop fence (#794) re-enters only when a redirect or accept
    # decision was recorded on the durable pause; a park never answers, so the
    # gate stays parked until one of those decisions (or timeout) settles it.
    PAUSE_AWAITING_HUMAN_DECISION: RESUME_ON_ANSWER,
    PAUSE_AWAITING_ROLE_DELEGATE: RESUME_ON_ANSWER,
    PAUSE_AWAITING_REMOTE_DELEGATION: RESUME_ON_ANSWER,
    # The node checkpoints a canonical dispatch receipt and observation ordinal
    # before polling. Timer re-entry observes that same effect; it never repeats
    # the dispatch or manufactures a human/system answer (#1192).
    PAUSE_AWAITING_HARNESS: RESUME_ON_ELAPSED,
    PAUSE_WAITING_ON_JIRA_SUBTASKS: RESUME_ON_ELAPSED,
    # Reconciliation is the polling half of a delegation whose transport
    # acceptance is unknown: re-entering re-reads the receipt sources (the
    # local task map, the peer's reconciliation endpoint) instead of
    # re-dispatching, which is the elapsed-timer contract, not the answer
    # contract. It is a distinct reason from `awaiting_remote_delegation`
    # precisely because that one re-dispatches on re-entry and this one must
    # not.
    PAUSE_AWAITING_DELEGATION_RECONCILIATION: RESUME_ON_ELAPSED,
}

#: The reasons a timer alone may re-enter, derived so the two cannot disagree.
#: The same live view, for the same reason: a reason classified after import
#: must be woken the way the table now says, not the way a snapshot taken
#: before the registration said.
TIMER_RESUMABLE_PAUSE_REASONS: AbstractSet[str] = _ClassifiedPauseReasons(
    PAUSE_RESUME_CONDITIONS, RESUME_ON_ELAPSED, "timer-resumable"
)


def register_pause_reason(
    reason: str,
    *,
    owner: Literal["human", "system"],
    resume_condition: Literal["answer", "elapsed"],
) -> None:
    """Classify a new pause reason in the tables every reader consults.

    This is the seam a pausing extension node uses instead of writing into the
    module dicts by hand: one call states who owes the next action and what
    wakes the pause, and both derived views -- the human-pause decision that
    parks a NodeRun PAUSED rather than WAITING, and the timer-waker decision --
    read the same tables the durable executor reads, immediately.

    Guarded rather than permissive, because a wrong entry fails silently: an
    unclassified reason parks as a system wait nobody can answer. Blanks refuse,
    an already-classified reason refuses to be reclassified (that is a
    migration over persisted records, not a registration), and a human-owned
    poll refuses outright -- re-entering a pause a person owes without their
    answer repeats whatever the node already dispatched.
    """
    if not reason.strip():
        raise ValueError("a pause reason cannot be blank")
    if owner not in ("human", "system"):
        raise ValueError(f"pause reason owner must be 'human' or 'system', got {owner!r}")
    if resume_condition not in (RESUME_ON_ANSWER, RESUME_ON_ELAPSED):
        raise ValueError(
            f"pause reason {reason!r} must name a waker, got resume condition {resume_condition!r}"
        )
    if reason in PAUSE_REASON_OWNERS or reason in PAUSE_RESUME_CONDITIONS:
        raise ValueError(
            f"pause reason {reason!r} is already classified; reclassifying it would change "
            "what an existing durable pause means, which is a migration rather than a "
            "registration"
        )
    if owner == "human" and resume_condition == RESUME_ON_ELAPSED:
        raise ValueError(
            f"pause reason {reason!r} cannot be both human-owned and timer-resumable: a "
            "person owes it an answer, and a timer re-entering without that answer "
            "repeats whatever the node already dispatched"
        )
    PAUSE_REASON_OWNERS[reason] = owner
    PAUSE_RESUME_CONDITIONS[reason] = resume_condition


#: Where a resumed execution finds what its own previous pause recorded.
#:
#: A node that pauses to poll needs its first-reach timestamp back, or its
#: overall timeout can never expire and the poll runs forever -- which is the
#: unbounded loop a resume tick would otherwise create. Carrying the pause
#: metadata verbatim keeps the transport generic: the consumer copies a dict it
#: does not read, and each node reads the keys it wrote.
RESUMED_PAUSE_KEY = "resumed_pause"


def resumed_pause(ctx: NodeContext) -> dict[str, Any]:
    """What this node's previous pause recorded, or ``{}`` on a first reach.

    Read through here rather than off `ctx.metadata` directly so that a node
    asking "have I been here before?" and the consumer answering it name the
    same key -- the failure mode being a key written by one and read by
    neither, which is what `wait_first_seen:` was.
    """
    carried = (ctx.metadata or {}).get(RESUMED_PAUSE_KEY)
    return dict(carried) if isinstance(carried, Mapping) else {}


def hitl_resume_at(
    ctx: NodeContext,
    timeout_seconds: int,
    *,
    resumed: Mapping[str, Any] | None = None,
) -> datetime | None:
    """Return the authoritative HITL deadline for this reach.

    A first reach admits a deadline from the node clock. A resumed reach must
    reuse the deadline carried from the durable pause; it must never derive a
    new one from wall-clock time after an answer arrives. The executor's
    ``resumed_pause`` transport is authoritative when present; the canonical
    answer record's ``_pause`` evidence is the fallback for resumed answers
    produced by the durable stores.
    """
    metadata = ctx.metadata or {}
    if RESUMED_PAUSE_KEY in metadata:
        carried = resumed_pause(ctx)
        raw = carried.get("resume_at")
        if not isinstance(raw, str):
            return None
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(UTC)
    if resumed is not None:
        return preserved_hitl_deadline(dict(resumed), timeout_seconds=timeout_seconds)
    return now_utc() + timedelta(seconds=timeout_seconds)


def pause_until(
    reason: str,
    *,
    resume_at: datetime | None = None,
    metadata: dict[str, Any] | None = None,
) -> NoReturn:
    """Signal that the current node should pause and the run should checkpoint.

    Wait/HITL node `_execute` bodies call this to suspend execution. The
    runtime catches the signal, persists the run state, and resumes later
    (when the polled condition becomes true or the user supplies input).

    Typed `NoReturn` rather than `None` because it never returns -- the raise
    is unconditional -- and a caller that parks on it is entitled to have the
    type checker know its own code after the call is unreachable.
    """
    raise _NodePaused(reason, resume_at=resume_at, metadata=metadata)


def now_utc() -> datetime:
    """Single source of truth for "now" so tests can monkeypatch."""
    return datetime.now(UTC)


def replay_effect_key(ctx: NodeContext, operation: str, identity: Any = None) -> str:
    """Derive one logical effect key across physical Attempt retries.

    A retry gets a new Attempt (and may get a new NodeRun visit), so neither is
    sufficient as the effect identity. Run + graph node is the logical scope;
    the input digest distinguishes explicit new work at the same node.
    """
    payload = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{operation}:{ctx.run_id}:{ctx.node_id}:{digest}"


def preserved_hitl_deadline(resumed: dict[str, Any] | None, *, timeout_seconds: int) -> datetime:
    """The durable deadline a malformed HITL re-pause must not silently reset (#1097).

    `DurableRunStore.answer_record` stamps a node's own previous pause
    verbatim onto every resumed answer under ``_pause`` -- valid or not --
    before the node ever runs again, because it is the only server-side
    record of what that pause was actually waiting for (see
    `graph/durable_runs/stores.py::answer_record`). A verdict node that falls
    through to a fresh pause because the answer was missing, blank, or not a
    string reads that stamped evidence back so its deadline stays the one
    admitted at the *original* pause, not `now + timeout_seconds` recomputed
    on every malformed answer -- which would let repeated bad answers extend
    a canonical HITL window indefinitely.

    Falls back to the caller's configured timeout only when no ``_pause``
    evidence is present at all, which means there is no earlier admitted
    deadline to preserve -- the node's very first pause.
    """
    pause = (resumed or {}).get("_pause")
    # `Mapping`, not `dict`: `GraphExecutionState` freezes its metadata, so a
    # value read back through `NodeContext.metadata` is an immutable mapping
    # rather than the plain dict `answer_record` wrote it as.
    if isinstance(pause, Mapping):
        raw = pause.get("resume_at")
        if isinstance(raw, str):
            with contextlib.suppress(ValueError):
                parsed = datetime.fromisoformat(raw)
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return now_utc() + timedelta(seconds=timeout_seconds)
