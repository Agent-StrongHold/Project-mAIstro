"""Canonical asynchronous interaction contract (M3-A1, #2705).

One typed value describing an asynchronous interaction: a typed request, its
recipient, the assurance its resolution must carry, the resolution schema
answers are validated against, an absolute deadline, and the continuation
binding that names the waiting NodeRun it settles. Internal Workspace humans,
external humans (no account), and extension seams for agent/system callbacks
all share this one shape.

The contract is a *projection and validation boundary* over canonical durable
execution state — it is deliberately not a second one:

- An interaction exists only while its NodeRun is durably PAUSED on a durable
  human pause (``graph_state.metadata["pauses"][node_id]``, kind ``hitl``).
  There is no interaction store, no interaction lifecycle, and no
  interaction-owned deadline: settlement, timeout and cancellation remain the
  canonical :class:`DurableRunStore` methods (``submit_hitl_answer``,
  ``timeout_hitl``, ``cancel_hitl``, the fence settlement verbs) and the
  absolute persisted pause deadline #737 established.
- ``expire_hitl_pauses`` and the store's cancel method are the only
  timeout/cancel authorities; this module never mutates a record itself.
- The recipient model records *who is asked*. Identity federation (A2),
  assurance enforcement (A3), invitations (A4) and delivery (A7) consume
  these typed fields; they do not get a second contract.

Extension seam: a node kind that pauses with a *new* answer-gated pause
reason first registers that reason in ``nodes.base``'s pause tables (the
existing classification seam), then binds it to an interaction kind and
resolution schema here via :func:`register_callback_reason`. Derivation
refuses an unregistered reason, so an extension interaction cannot silently
masquerade as a canonical one.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HUMAN_ANSWER,
    PAUSE_AWAITING_HUMAN_APPROVAL,
    PAUSE_AWAITING_HUMAN_DECISION,
    PAUSE_AWAITING_HUMAN_REVIEW,
    PAUSE_AWAITING_REMOTE_DELEGATION,
    PAUSE_AWAITING_ROLE_DELEGATE,
    PAUSE_REASON_OWNERS,
    PAUSE_RESUME_CONDITIONS,
    RESUME_ON_ANSWER,
)

from .hitl import (
    HitlAuthorization,
    HitlSettlementError,
    hitl_deadline,
    hitl_pause,
    pending_hitl_node_ids,
    require_hitl_authorization,
)
from .protocol import DurableRunStore
from .types import DurableRunRecord

__all__ = [
    "CANONICAL_RESOLUTIONS",
    "HUMAN_INTERACTION_KINDS",
    "ExtensionCallbackRecipient",
    "ExternalHumanRecipient",
    "InteractionAssurance",
    "InteractionAssuranceFloor",
    "InteractionAudience",
    "InteractionContinuation",
    "InteractionContractError",
    "InteractionKind",
    "InteractionRecipient",
    "InteractionRequest",
    "InteractionResolutionError",
    "InteractionResolutionSchema",
    "InteractionSchemaError",
    "InteractionSettlementRoutingError",
    "InteractionStateError",
    "InternalHumanRecipient",
    "canonical_resolution_for_kind",
    "declare_interaction",
    "interaction_request_from_pause",
    "pause_metadata",
    "pause_reason_for_kind",
    "register_callback_reason",
    "settle_interaction",
]


class InteractionContractError(ValueError):
    """Base class for contract violations the interaction layer detects."""


class InteractionSchemaError(InteractionContractError):
    """A request, recipient, assurance, or resolution schema is not valid."""


class InteractionResolutionError(InteractionContractError):
    """A resolution payload does not satisfy the request's resolution schema."""


class InteractionStateError(InteractionContractError):
    """The referenced NodeRun carries no live waiting interaction."""


class InteractionSettlementRoutingError(InteractionContractError):
    """A settlement-gated resolution was routed through the plain answer path.

    Fence decisions settle through the canonical fence verbs
    (:func:`maistro.graph.durable_runs.accept_fence` /
    :func:`~.park_fence` / :func:`~.redirect_fence`); ``submit_hitl_answer``
    deliberately records such submissions for audit without consuming the
    pause. The contract refuses up front rather than letting a caller
    believe a decision was recorded.
    """


class InteractionAudience(StrEnum):
    """Who owes the next action on an interaction.

    ``internal_human`` is a provisioned Workspace member; ``external_human``
    is a person with no mAIstro account (identity binding, invitations and
    delivery are downstream A2/A4/A7 work — this contract only types the
    slot). ``agent_callback`` and ``system_callback`` are the extension
    seams: resolutions owed by another agent session or by a registered
    system channel, never by an unregistered ad-hoc caller.
    """

    INTERNAL_HUMAN = "internal_human"
    EXTERNAL_HUMAN = "external_human"
    AGENT_CALLBACK = "agent_callback"
    SYSTEM_CALLBACK = "system_callback"


class InteractionAssuranceFloor(StrEnum):
    """The ordered assurance floors an interaction may demand of its resolver.

    Deliberately closed and monotonic: there is no anonymous floor, so a
    contract that accepts a resolution must always be able to say what
    evidence stood behind it (enforcement is A3's job; typing it is A1's).
    Unknown floors fail construction rather than degrading to a default.
    """

    AUTHENTICATED = "authenticated"
    STEP_UP = "step_up"
    SIGNATURE = "signature"


_FLOOR_RANK: dict[InteractionAssuranceFloor, int] = {
    InteractionAssuranceFloor.AUTHENTICATED: 1,
    InteractionAssuranceFloor.STEP_UP: 2,
    InteractionAssuranceFloor.SIGNATURE: 3,
}


def assurance_floor_at_least(
    floor: InteractionAssuranceFloor,
    minimum: InteractionAssuranceFloor,
) -> bool:
    """Whether ``floor`` satisfies the policy ``minimum`` (monotonic)."""
    return _FLOOR_RANK[floor] >= _FLOOR_RANK[minimum]


class InteractionAssurance(BaseModel):
    """Declarative assurance policy a resolution must carry (A3 enforces)."""

    model_config = ConfigDict(frozen=True)

    floor: InteractionAssuranceFloor


class InternalHumanRecipient(BaseModel):
    """A provisioned Workspace member the interaction is addressed to."""

    model_config = ConfigDict(frozen=True)

    audience: Literal[InteractionAudience.INTERNAL_HUMAN] = InteractionAudience.INTERNAL_HUMAN
    principal: str
    workspace_id: str

    @model_validator(mode="after")
    def _validate_identifiers(self) -> InternalHumanRecipient:
        if not self.principal.strip():
            raise InteractionSchemaError("internal human recipient requires a principal")
        if not self.workspace_id.strip():
            raise InteractionSchemaError("internal human recipient requires a Workspace id")
        return self


class ExternalHumanRecipient(BaseModel):
    """A person with no mAIstro account, referenced opaquely.

    ``subject_ref`` is an opaque external-principal reference — it is not an
    email address, a federation identity, or an invitation token. A2 binds
    the identity, A4 issues the invitation, A7 delivers; none of those may
    be inferred from this field and none of their artifacts belong here.
    """

    model_config = ConfigDict(frozen=True)

    audience: Literal[InteractionAudience.EXTERNAL_HUMAN] = InteractionAudience.EXTERNAL_HUMAN
    subject_ref: str

    @model_validator(mode="after")
    def _validate_identifiers(self) -> ExternalHumanRecipient:
        if not self.subject_ref.strip():
            raise InteractionSchemaError("external human recipient requires a subject reference")
        return self


class ExtensionCallbackRecipient(BaseModel):
    """A resolution owed by a registered agent or system channel.

    ``seam`` names the registered extension channel; ``callback_ref`` is the
    opaque address within that seam. The contract does not look either up —
    seam registration is extension wiring's job — so an unregistered name
    fails at delivery time, not by silently resolving to nothing here.
    """

    model_config = ConfigDict(frozen=True)

    audience: Literal[InteractionAudience.AGENT_CALLBACK, InteractionAudience.SYSTEM_CALLBACK]
    seam: str
    callback_ref: str

    @model_validator(mode="after")
    def _validate_identifiers(self) -> ExtensionCallbackRecipient:
        if not self.seam.strip():
            raise InteractionSchemaError("callback recipient requires an extension seam")
        if not self.callback_ref.strip():
            raise InteractionSchemaError("callback recipient requires a callback reference")
        return self


InteractionRecipient = Annotated[
    InternalHumanRecipient | ExternalHumanRecipient | ExtensionCallbackRecipient,
    Field(discriminator="audience"),
]

_RECIPIENT_ADAPTER: TypeAdapter[InteractionRecipient] = TypeAdapter(InteractionRecipient)


def parse_interaction_recipient(value: object) -> InteractionRecipient:
    """Validate an untyped recipient value against the discriminated union."""
    return _RECIPIENT_ADAPTER.validate_python(value)


class InteractionKind(StrEnum):
    """The typed request semantics of an interaction.

    The five human kinds mirror the canonical human node kinds; the two
    callback kinds are the extension seams. ``SYSTEM_CALLBACK`` has no
    canonical pause reason — an extension must register one.
    """

    QUESTION = "question"
    APPROVAL = "approval"
    REVIEW = "review"
    DECISION = "decision"
    ROLE_DELEGATION = "role_delegation"
    AGENT_CALLBACK = "agent_callback"
    SYSTEM_CALLBACK = "system_callback"


#: The kinds a human — internal or external — can resolve. Callback kinds
#: are excluded: an agent or system channel must not approve, review, or
#: decide a fence; those verbs stay with people (delegation of the *work*
#: is a node's concern, not the contract's).
HUMAN_INTERACTION_KINDS = frozenset(
    {
        InteractionKind.QUESTION,
        InteractionKind.APPROVAL,
        InteractionKind.REVIEW,
        InteractionKind.DECISION,
        InteractionKind.ROLE_DELEGATION,
    }
)

_CALLBACK_KINDS = frozenset({InteractionKind.AGENT_CALLBACK, InteractionKind.SYSTEM_CALLBACK})


class InteractionResolutionSchema(BaseModel):
    """Typed expected answer shape for one interaction.

    ``required_keys`` names the keys a resolution must carry; when
    ``choice_key``/``choice_values`` are set, that key must be a non-blank
    string naming exactly one of the values (the closed verdict vocabulary
    the canonical nodes read back). ``settlement_gated`` marks resolutions
    only the canonical settlement methods may write — the plain answer path
    records them for audit without consuming the pause, so routing one
    through :func:`settle_interaction` is refused up front.
    """

    model_config = ConfigDict(frozen=True)

    required_keys: tuple[str, ...]
    choice_key: str | None = None
    choice_values: tuple[str, ...] | None = None
    settlement_gated: bool = False
    description: str = ""

    @staticmethod
    def _require_usable_keys(required_keys: tuple[str, ...]) -> None:
        """The key list itself must be non-empty, distinct, and non-blank."""
        if not required_keys:
            raise InteractionSchemaError("a resolution schema requires at least one key")
        if any(not key.strip() for key in required_keys):
            raise InteractionSchemaError("resolution schema keys cannot be blank")
        if len(set(required_keys)) != len(required_keys):
            raise InteractionSchemaError("resolution schema keys cannot repeat")

    @staticmethod
    def _require_coherent_choice(
        choice_key: str | None,
        choice_values: tuple[str, ...] | None,
        required_keys: tuple[str, ...],
    ) -> None:
        """The choice vocabulary, when declared, must be complete and required."""
        if (choice_key is None) != (choice_values is None):
            raise InteractionSchemaError(
                "resolution schema choice key and values must be declared together"
            )
        if choice_key is None or choice_values is None:
            return
        if not choice_key.strip():
            raise InteractionSchemaError("resolution schema choice key cannot be blank")
        if not choice_values:
            raise InteractionSchemaError("resolution schema choice values cannot be empty")
        if any(not value.strip() for value in choice_values):
            raise InteractionSchemaError("resolution schema choice values cannot be blank")
        if choice_key not in required_keys:
            raise InteractionSchemaError(
                f"resolution schema choice key {choice_key!r} must be a required key"
            )

    @model_validator(mode="after")
    def _validate_schema(self) -> InteractionResolutionSchema:
        self._require_usable_keys(self.required_keys)
        self._require_coherent_choice(self.choice_key, self.choice_values, self.required_keys)
        return self

    def validate_resolution(self, resolution: Mapping[str, Any]) -> None:
        """Raise :class:`InteractionResolutionError` unless the payload settles."""
        if not isinstance(resolution, Mapping):
            raise InteractionResolutionError(
                f"interaction resolution must be a JSON object, got {type(resolution).__name__}"
            )
        missing = [key for key in self.required_keys if key not in resolution]
        if missing:
            raise InteractionResolutionError(
                f"interaction resolution is missing required keys: {missing!r}"
            )
        if self.choice_key is not None and self.choice_values is not None:
            raw = resolution.get(self.choice_key)
            if not isinstance(raw, str) or not raw.strip():
                raise InteractionResolutionError(
                    f"interaction resolution key {self.choice_key!r} must be a non-blank string"
                )
            if raw not in self.choice_values:
                raise InteractionResolutionError(
                    f"interaction resolution {self.choice_key!r}={raw!r} is not one of "
                    f"{list(self.choice_values)!r}"
                )


#: The resolution schemas the canonical human node kinds read back on resume.
#: These are derived from the nodes' own resume branches (the store's verdict
#: guard makes a blank verdict unresumable; the fence requires a settlement
#: stamp), so they are the round-trip contract, not an additional one.
#: ``agent_delegate_remote``'s status vocabulary is spelled here rather than
#: imported to keep this module out of the node-package import graph.
CANONICAL_RESOLUTIONS: Mapping[InteractionKind, InteractionResolutionSchema] = {
    InteractionKind.QUESTION: InteractionResolutionSchema(
        required_keys=("answer",),
        description="human.ask_question: the answer, any JSON value",
    ),
    InteractionKind.APPROVAL: InteractionResolutionSchema(
        required_keys=("verdict",),
        choice_key="verdict",
        choice_values=("approved", "rejected", "modified"),
        description="human.approve_draft: the reviewer's verdict",
    ),
    InteractionKind.REVIEW: InteractionResolutionSchema(
        required_keys=("verdict",),
        choice_key="verdict",
        choice_values=("approved", "rejected", "edited"),
        description="human.review_and_edit: the reviewer's verdict",
    ),
    InteractionKind.ROLE_DELEGATION: InteractionResolutionSchema(
        required_keys=("verdict",),
        choice_key="verdict",
        choice_values=("approved", "rejected", "modified"),
        description="human.delegate_to_role: the role holder's verdict",
    ),
    InteractionKind.DECISION: InteractionResolutionSchema(
        required_keys=("decision",),
        choice_key="decision",
        choice_values=("park", "redirect", "accept"),
        settlement_gated=True,
        description=("human.fence_decision: settle only through the canonical fence verbs"),
    ),
    InteractionKind.AGENT_CALLBACK: InteractionResolutionSchema(
        required_keys=("status",),
        choice_key="status",
        choice_values=("completed", "failed", "rejected", "timed_out", "uncertain"),
        description="agent.delegate_remote: the peer session's delegation outcome",
    ),
}


def canonical_resolution_for_kind(kind: InteractionKind) -> InteractionResolutionSchema:
    """The resolution schema for a kind, refusing kinds without one.

    ``SYSTEM_CALLBACK`` has no canonical schema by design: an extension
    registers its own when it binds a reason (:func:`register_callback_reason`),
    so a system seam can never inherit a human verdict vocabulary.
    """
    resolution = CANONICAL_RESOLUTIONS.get(kind)
    if resolution is None:
        raise InteractionSchemaError(
            f"interaction kind {kind.value!r} has no canonical resolution schema; "
            "register the callback reason to bind one"
        )
    return resolution


_INTERACTION_KIND_FOR_REASON: dict[str, InteractionKind] = {
    PAUSE_AWAITING_HUMAN_ANSWER: InteractionKind.QUESTION,
    PAUSE_AWAITING_HUMAN_APPROVAL: InteractionKind.APPROVAL,
    PAUSE_AWAITING_HUMAN_REVIEW: InteractionKind.REVIEW,
    PAUSE_AWAITING_HUMAN_DECISION: InteractionKind.DECISION,
    PAUSE_AWAITING_ROLE_DELEGATE: InteractionKind.ROLE_DELEGATION,
    PAUSE_AWAITING_REMOTE_DELEGATION: InteractionKind.AGENT_CALLBACK,
}

#: Frozen at import so a registration can never mistake its own addition for
#: a canonical reason to shadow.
_CANONICAL_PAUSE_REASONS = frozenset(_INTERACTION_KIND_FOR_REASON)

_PAUSE_REASON_FOR_KIND: dict[InteractionKind, str] = {
    kind: reason for reason, kind in _INTERACTION_KIND_FOR_REASON.items()
}

#: Extension-registered callback reasons: reason -> (kind, resolution).
_REGISTERED_CALLBACK_REASONS: dict[str, tuple[InteractionKind, InteractionResolutionSchema]] = {}

#: Keys a pause payload may not carry because the runtime owns them: the
#: wrapper stamps ``paused_reason`` over the node metadata and re-derives
#: ``resume_at`` on resume; ``_pause`` is the store's server-authored stamp.
_RESERVED_PAUSE_PAYLOAD_KEYS = frozenset({"paused_reason", "resume_at", "_pause"})


def register_callback_reason(
    reason: str,
    *,
    kind: InteractionKind,
    resolution: InteractionResolutionSchema,
) -> None:
    """Bind an extension's answer-gated pause reason to a callback interaction.

    The seam is intentionally narrow. A reason must already be classified in
    ``nodes.base``'s pause tables as *human-owned* (so the durable pause is
    kind ``hitl`` and the Run parks PAUSED, which is the only state
    ``submit_hitl_answer`` can settle) and *answer-gated* (a poll pause
    re-enters on its timer; pretending it takes resolutions would let a
    late submission appear to settle a poll). Canonical reasons refuse
    shadowing, human kinds refuse registration, and a duplicate registration
    is a composition bug rather than an update.

    This registry maps derivation only — it grants no lifecycle authority
    and touches no store.
    """
    if not reason.strip():
        raise InteractionSchemaError("callback reason cannot be blank")
    if kind not in _CALLBACK_KINDS:
        raise InteractionSchemaError(
            f"only callback kinds may register an extension reason, got {kind.value!r}"
        )
    if reason in _REGISTERED_CALLBACK_REASONS:
        raise InteractionSchemaError(f"pause reason {reason!r} is already registered")
    if reason in _CANONICAL_PAUSE_REASONS:
        raise InteractionSchemaError(
            f"pause reason {reason!r} is canonical and cannot be re-registered"
        )
    if PAUSE_REASON_OWNERS.get(reason) != "human":
        raise InteractionSchemaError(
            f"pause reason {reason!r} is not classified human-owned in nodes.base; "
            "register it in the pause tables first so the durable pause is a human pause"
        )
    if PAUSE_RESUME_CONDITIONS.get(reason) != RESUME_ON_ANSWER:
        raise InteractionSchemaError(
            f"pause reason {reason!r} is not answer-gated in nodes.base; a poll pause "
            "cannot be settled by an interaction resolution"
        )
    if resolution.settlement_gated:
        raise InteractionSchemaError(
            "extension callbacks settle through the plain answer path; a "
            "settlement-gated resolution has no canonical settlement verb"
        )
    _REGISTERED_CALLBACK_REASONS[reason] = (kind, resolution)
    _INTERACTION_KIND_FOR_REASON[reason] = kind
    _PAUSE_REASON_FOR_KIND[kind] = reason


def pause_reason_for_kind(kind: InteractionKind) -> str:
    """The pause reason a node hands to ``pause_until`` for this interaction."""
    reason = _PAUSE_REASON_FOR_KIND.get(kind)
    if reason is None:
        raise InteractionSchemaError(
            f"interaction kind {kind.value!r} has no bound pause reason; "
            "register a callback reason first"
        )
    return reason


def pause_metadata(request: InteractionRequest) -> dict[str, Any]:
    """The pause payload a node hands to ``pause_until(metadata=...)``.

    The declaration half of the round-trip: a node declares the interaction,
    pauses with this payload plus :func:`pause_reason_for_kind`, and any
    reader can derive the request back from the durable pause. Runtime-owned
    keys cannot appear here — the request validator refuses them at
    construction, and the model is frozen thereafter.
    """
    return dict(request.payload)


class InteractionContinuation(BaseModel):
    """The waiting NodeRun an interaction settles — read-only reference.

    The contract holds canonical identities, never execution state: it does
    not carry a status, a deadline of its own, or a way to advance the
    frontier. Resolution, timeout and cancellation all go through the
    canonical store methods with these ids.
    """

    model_config = ConfigDict(frozen=True)

    run_id: str
    node_id: str

    @model_validator(mode="after")
    def _validate_identifiers(self) -> InteractionContinuation:
        if not self.run_id.strip():
            raise InteractionSchemaError("interaction continuation requires a run id")
        if not self.node_id.strip():
            raise InteractionSchemaError("interaction continuation requires a node id")
        return self


class InteractionRequest(BaseModel):
    """The canonical asynchronous interaction contract (one waiting NodeRun).

    Frozen and store-free: deriving or constructing one never touches
    execution state, and settling one is :func:`settle_interaction` — a
    validated delegation to the canonical ``submit_hitl_answer``. There is
    no interaction status anywhere on this model on purpose: the NodeRun's
    PAUSED status *is* the interaction's liveness.
    """

    model_config = ConfigDict(frozen=True)

    kind: InteractionKind
    payload: dict[str, Any]
    recipient: InteractionRecipient
    assurance: InteractionAssurance
    resolution: InteractionResolutionSchema
    deadline: datetime | None = None
    continuation: InteractionContinuation

    @property
    def interaction_id(self) -> str:
        """Deterministic identity: the waiting NodeRun it settles."""
        return f"{self.continuation.run_id}:{self.continuation.node_id}"

    @property
    def audience(self) -> InteractionAudience:
        return self.recipient.audience

    @staticmethod
    def _require_settlementable_addressing(request: InteractionRequest) -> None:
        """A kind's recipient audience and settlement routing must agree."""
        if request.kind in HUMAN_INTERACTION_KINDS and request.audience not in (
            InteractionAudience.INTERNAL_HUMAN,
            InteractionAudience.EXTERNAL_HUMAN,
        ):
            raise InteractionSchemaError(
                f"interaction kind {request.kind.value!r} must be addressed to a human "
                f"recipient, got {request.audience.value!r}"
            )
        if request.kind in _CALLBACK_KINDS and request.audience.value != request.kind.value:
            raise InteractionSchemaError(
                f"interaction kind {request.kind.value!r} must be addressed to a "
                f"{request.kind.value!r} recipient, got {request.audience.value!r}"
            )
        gated = request.resolution.settlement_gated
        if gated and request.kind is not InteractionKind.DECISION:
            raise InteractionSchemaError(
                "only the canonical fence decision kind settles through the settlement verbs"
            )
        if request.kind is InteractionKind.DECISION and not gated:
            raise InteractionSchemaError(
                "a fence decision interaction settles only through the canonical "
                "fence verbs, so its resolution must be settlement-gated"
            )

    @staticmethod
    def _require_payloadable_deadline(
        deadline: datetime | None, payload: Mapping[str, Any]
    ) -> None:
        """The deadline is tz-aware and the payload owns none of the runtime keys."""
        if deadline is not None and deadline.tzinfo is None:
            raise InteractionSchemaError("interaction deadline must include a timezone")
        collisions = set(payload) & _RESERVED_PAUSE_PAYLOAD_KEYS
        if collisions:
            raise InteractionSchemaError(
                f"interaction payload carries runtime-owned keys {sorted(collisions)!r}"
            )

    @model_validator(mode="after")
    def _validate_contract(self) -> InteractionRequest:
        self._require_payloadable_deadline(self.deadline, self.payload)
        self._require_settlementable_addressing(self)
        return self


def declare_interaction(**fields: Any) -> InteractionRequest:
    """Construct an interaction request, surfacing violations as contract errors.

    Declaration seam for nodes and product adapters: a schema violation
    (runtime-owned payload key, naive deadline, kind/audience mismatch) comes
    back as :class:`InteractionSchemaError` — the typed refusal the contract
    documents — rather than a bare pydantic ``ValidationError``.
    """
    try:
        return InteractionRequest(**fields)
    except ValidationError as exc:
        raise InteractionSchemaError(str(exc)) from exc


def _live_pause_or_error(record: DurableRunRecord, node_id: str) -> dict[str, object]:
    """The durable human pause entry, refusing anything not live right now."""
    try:
        pause = hitl_pause(record, node_id)
    except HitlSettlementError as exc:
        raise InteractionStateError(
            f"run {record.run_id!r} has no durable human pause for node {node_id!r}"
        ) from exc
    if node_id not in pending_hitl_node_ids(record):
        raise InteractionStateError(
            f"run {record.run_id!r} node {node_id!r} is not a pending human pause; "
            "the interaction is already settled or consumed"
        )
    return pause


def _pause_carried_payload(
    pause: Mapping[str, object], record: DurableRunRecord, node_id: str
) -> tuple[InteractionKind, dict[str, Any], str]:
    """The interaction kind, request payload, and pause reason a durable pause carries."""
    pause_metadata_raw = pause.get("metadata")
    carried: dict[str, Any] = (
        dict(pause_metadata_raw) if isinstance(pause_metadata_raw, Mapping) else {}
    )
    reason = str(carried.get("paused_reason") or "")
    kind = _INTERACTION_KIND_FOR_REASON.get(reason)
    if kind is None:
        raise InteractionSchemaError(
            f"run {record.run_id!r} node {node_id!r} paused for reason {reason!r}, "
            "which is not bound to an interaction kind; register extension reasons "
            "via register_callback_reason"
        )
    payload = {key: value for key, value in carried.items() if key != "paused_reason"}
    return kind, payload, reason


def _resolution_for_reason(reason_kind: tuple[str, InteractionKind]) -> InteractionResolutionSchema:
    """A registered extension reason resolves through its bound schema."""
    reason, kind = reason_kind
    registered = _REGISTERED_CALLBACK_REASONS.get(reason)
    if registered is not None:
        return registered[1]
    return canonical_resolution_for_kind(kind)


def _assurance_or_default(
    recipient: InteractionRecipient,
    record: DurableRunRecord,
    assurance: InteractionAssurance | None,
) -> InteractionAssurance:
    """Workspace members default to authenticated; nobody else gets a default."""
    if not isinstance(recipient, InternalHumanRecipient):
        if assurance is None:
            raise InteractionSchemaError(
                f"a {recipient.audience.value!r} interaction must declare its assurance "
                "floor explicitly; nothing may default one into existence"
            )
        return assurance
    if assurance is None:
        assurance = InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED)
    if recipient.workspace_id != record.run.workspace_id:
        raise InteractionSchemaError(
            f"internal recipient is bound to Workspace {recipient.workspace_id!r} "
            f"but the waiting Run lives in {record.run.workspace_id!r}"
        )
    return assurance


def interaction_request_from_pause(
    record: DurableRunRecord,
    node_id: str,
    *,
    recipient: InteractionRecipient,
    assurance: InteractionAssurance | None = None,
) -> InteractionRequest:
    """Project the typed interaction for one live waiting NodeRun.

    Reading direction of the round-trip: the durable human pause the
    executor checkpointed is the only source of kind, payload, and deadline
    (the pause's own absolute ``resume_at`` — never a derived timer). The
    product layer supplies who is asked and the assurance policy, because
    those are interaction-time facts the graph does not own.

    Raises :class:`InteractionStateError` when the node carries no live
    human pause (never paused, already answered, settled, or consumed) and
    :class:`InteractionSchemaError` when the durable evidence does not
    describe a valid interaction — including a pause reason nothing bound
    to an interaction kind.
    """
    pause = _live_pause_or_error(record, node_id)
    kind, payload, reason = _pause_carried_payload(pause, record, node_id)
    # A registered extension reason resolves through the schema bound at
    # registration; canonical kinds resolve through the canonical table.
    resolution = _resolution_for_reason((reason, kind))
    bound_assurance = _assurance_or_default(recipient, record, assurance)

    return InteractionRequest(
        kind=kind,
        payload=payload,
        recipient=recipient,
        assurance=bound_assurance,
        resolution=resolution,
        deadline=hitl_deadline(record, node_id),
        continuation=InteractionContinuation(run_id=record.run_id, node_id=node_id),
    )


async def settle_interaction(
    store: DurableRunStore,
    request: InteractionRequest,
    resolution: Mapping[str, Any],
    *,
    authorization: HitlAuthorization,
    at: datetime | None = None,
    workspace_id: str | None = None,
) -> DurableRunRecord:
    """Validate a typed resolution and delegate settlement to the canonical store.

    This is the contract's entire write path: one call to
    ``DurableRunStore.submit_hitl_answer`` after schema validation. No
    record is built here, no status is chosen here, and canonical store
    refusals (elapsed deadline, already settled, foreign Workspace,
    revoked membership) propagate unchanged — the store remains the single
    lifecycle authority.

    Fence decisions (:class:`InteractionKind.DECISION`) refuse here and
    settle through the canonical fence verbs instead; routing one through
    the plain answer path would only persist an audit row while the pause
    stayed live.
    """
    require_hitl_authorization(authorization)
    if request.resolution.settlement_gated:
        raise InteractionSettlementRoutingError(
            f"interaction {request.interaction_id!r} is settlement-gated "
            f"({request.kind.value!r}); settle through the canonical fence verbs, "
            "not the plain answer path"
        )
    request.resolution.validate_resolution(resolution)
    return await store.submit_hitl_answer(
        request.continuation.run_id,
        request.continuation.node_id,
        {str(key): value for key, value in resolution.items()},
        authorization=authorization,
        at=at,
        workspace_id=workspace_id,
    )


if TYPE_CHECKING:

    def _vulture_pydantic_contract_usage() -> None:
        """Pydantic invokes ``model_validator`` methods by name at runtime.

        Same convention as ``durable_runs/types.py``: naming them here keeps
        the pydantic-contract methods off the per-identity dead-code ledger
        without weakening the scan for anything else.
        """
        _ = InternalHumanRecipient._validate_identifiers
        _ = ExternalHumanRecipient._validate_identifiers
        _ = ExtensionCallbackRecipient._validate_identifiers
        _ = InteractionResolutionSchema._validate_schema
        _ = InteractionContinuation._validate_identifiers
        _ = InteractionRequest._validate_contract
