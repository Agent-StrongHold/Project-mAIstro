"""Durable approval request persistence for resumable human-in-the-loop execution.

The existing Approval provider protocol may still offer a synchronous-awaiting
experience to callers. Canonical Run execution needs a lower-level primitive:
issue a request, persist it, release the worker, and resolve it later from a
UI/CLI/API before a new Attempt resumes the logical NodeRun.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from maistro.capabilities.authority import (
    ApprovalEvidence,
    Assurance,
    approval_signing_secret,
    assurance_satisfies,
    parse_assurance,
    verify_approval_evidence,
)
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.security.secret_policy import is_secret_key_name
from maistro.sqlite_schema import serialized_schema_upgrade

_REDACTED = "[REDACTED]"


def approval_request_digest(request: Any) -> str:
    """Return a stable digest that binds approval to the exact requested effect payload."""

    payload = json.dumps(
        request,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def redact_approval_value(value: Any) -> Any:
    """Recursively redact likely credentials before approval context is persisted.

    Field names are classified by the canonical segment policy
    (:func:`maistro.security.secret_policy.is_secret_key_name`), shared with the
    general redactor and the Sentinel PII filter, so ``private_key``,
    ``ssh_key``, ``signing_key``, a bare ``key``, and camelCase ``apiKey``
    cannot bypass merely because a different helper produced the evidence
    (#1159). Identifier-valued fields (``aws_access_key_id``, ``key_arn``)
    survive: an access key ID is an identifier, not a reusable credential.
    Nested mappings, lists, and tuples are walked with the same policy before
    anything reaches durable approval storage.
    """

    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for raw_key, item in value.items():
            key = str(raw_key)
            if is_secret_key_name(key):
                redacted[key] = _REDACTED
            else:
                redacted[key] = redact_approval_value(item)
        return redacted
    if isinstance(value, list):
        return [redact_approval_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_approval_value(item) for item in value]
    return value


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"


#: How long a settled human decision may authorize its effect (#2712 AC-1
#: "freshness"). A durable record by itself is not a safety property: #329 said
#: so explicitly — without a window, a stale approval survives restarts forever.
#: An admission may shorten it per verdict, never extend it past this ceiling.
APPROVAL_DECISION_WINDOW = timedelta(hours=24)

#: The longest window a policy may ask for. A verdict that asks for a year is a
#: misconfiguration, not a policy, and must not outlive the operator's intent.
MAX_APPROVAL_DECISION_WINDOW = timedelta(days=7)

#: Default and ceiling for one ``ApprovalStore.history`` read: a bounded page,
#: never an unbounded scan of every decision a Workspace ever made.
APPROVAL_HISTORY_LIMIT = 500


class ApprovalPolicyViolation(ValueError):
    """A durable approval cannot carry the authority it is being used for.

    Subclasses ``ValueError`` so every existing caller's refusal handling (the
    HITL door maps store refusals to a client error) keeps working: a decision
    that cannot be honored is a bad request, not a new failure class.
    """


class ApprovalAlreadyConsumed(ApprovalPolicyViolation):
    """A revoke arrived after the governed effect already claimed the decision.

    Consumption is the linearization point between "withdraw this decision" and
    "release the effect": both take the same store lock, so exactly one wins. A
    revoke that loses must say so rather than record a withdrawal that cannot
    stop anything (undo v0 — no compensator runs).
    """


#: The correlation fields an approval is looked up by; none may be blank.
_IDENTITY_FIELDS = (
    "workspace_id",
    "project_id",
    "run_id",
    "node_run_id",
    "attempt_id",
    "binding_id",
    "effect_key",
)


class DurableApproval(BaseModel):
    """Persisted human decision request correlated to canonical execution IDs."""

    model_config = ConfigDict(extra="forbid")

    request: ApprovalRequest
    workspace_id: str
    project_id: str
    run_id: str
    node_run_id: str
    attempt_id: str
    binding_id: str
    effect_key: str
    effect_scope: str = ""
    request_digest: str = ""
    status: ApprovalStatus = ApprovalStatus.PENDING
    actor: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    resolved_at: datetime | None = None
    # --- interaction assurance policy (#2712) --------------------------------
    #: The floor the demanding policy recorded at admission. "" means it
    #: required a named, distinct human decision but no step-up class.
    required_assurance: str = ""
    #: The executor may not be the approver (separation of duties, #329).
    require_distinct_approver: bool = False
    #: Hard freshness deadline for acting on this decision.
    expires_at: datetime | None = None
    #: How the decision was authenticated, evidenced and server-verified when
    #: it was recorded. All three halves together or none of them.
    assurance: str = ""
    evidence_id: str = ""
    evidence_signature: str = ""
    #: Withdrawal: a settled decision that no longer authorizes the effect.
    revoked_at: datetime | None = None
    revoked_by: str = ""
    #: When the governed effect claimed this approved decision for execution.
    #: Set atomically with the revocation check; after it, revoke is refused.
    consumed_at: datetime | None = None

    @model_validator(mode="after")
    def _validate_state(self) -> DurableApproval:
        self._require_identity()
        if not self.request_digest:
            self.request_digest = self._derived_digest()
        self._require_resolution_consistency()
        self._require_assurance_shape()
        self._require_revocation_consistency()
        return self

    def _require_identity(self) -> None:
        """Every correlation field an approval is found by must be present.

        A blank one does not narrow a lookup, so the row would answer for a
        different effect than the one it authorizes.
        """

        for field in _IDENTITY_FIELDS:
            if not str(getattr(self, field)).strip():
                raise ValueError(f"{field} must be a non-empty string")

    def _derived_digest(self) -> str:
        """The request digest carried on the params, or computed from them."""

        carried = str(self.request.params.get("request_digest") or "")
        if carried:
            return carried
        legacy_payload = self.request.params.get("request", self.request.params)
        return approval_request_digest(legacy_payload)

    def _require_resolution_consistency(self) -> None:
        """A resolved approval names who resolved it and when; a pending one
        names neither. Either half alone is a row nobody can audit."""

        terminal = self.status in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}
        if terminal and not self.actor.strip():
            raise ValueError("resolved approval requires a non-empty actor")
        if terminal and self.resolved_at is None:
            raise ValueError("resolved approval requires resolved_at")
        if not terminal and self.resolved_at is not None:
            raise ValueError("pending approval cannot have resolved_at")

    def _require_assurance_shape(self) -> None:
        """An assurance claim is either complete and named, or it is refused.

        A floor nobody can rank (``required_assurance="email"``) would be
        silently unsatisfiable, and a half-recorded claim (a level with no
        signature, a signature with no level) proves nothing about anyone, so
        both are rejected at the model boundary rather than decided by whoever
        reads the row first (#2712 AC-3).
        """

        if self.required_assurance and parse_assurance(self.required_assurance) is None:
            raise ValueError("required_assurance must name a known assurance level")
        if self.assurance and parse_assurance(self.assurance) is None:
            raise ValueError("assurance must name a known assurance level")
        claimed = (
            bool(self.assurance),
            bool(self.evidence_id.strip()),
            bool(self.evidence_signature.strip()),
        )
        if any(claimed) and not all(claimed):
            raise ValueError("assurance evidence requires a level, an evidence id and a signature")

    def _require_revocation_consistency(self) -> None:
        """A withdrawal names who withdrew it; an anonymous one is unfalsifiable."""

        if (self.revoked_at is None) != (not self.revoked_by.strip()):
            raise ValueError("revocation requires both revoked_at and the revoking principal")
        if self.consumed_at is not None and self.status is not ApprovalStatus.APPROVED:
            raise ValueError("only an approved decision can be consumed by its effect")

    @property
    def effect_identity(self) -> tuple[str, str, str, str]:
        return (
            self.run_id,
            self.effect_scope or self.node_run_id,
            self.binding_id,
            self.effect_key,
        )

    @property
    def decision_window(self) -> timedelta:
        """How long a decision recorded on this row stays spendable.

        The admission deadline is a *length*, and settlement re-bases it on the
        decision (see :func:`_decision_deadline`): a human who answers late must
        not inherit a clock nobody could meet, and a row that was admitted with no
        deadline still gets the canonical window instead of an immortal one. A
        non-positive or absent deadline is preserved as-is, so a zero-length window
        stays expired rather than silently resetting to the default.
        """

        if self.expires_at is None:
            return APPROVAL_DECISION_WINDOW
        span = _aware(self.expires_at) - _aware(self.created_at)
        return min(span, MAX_APPROVAL_DECISION_WINDOW)

    @property
    def decision_window_ends_at(self) -> datetime:
        """The freshness deadline this record will be honored until.

        Records admitted without an explicit deadline fall back to the canonical
        window measured from admission, so an approval can never be immortal
        merely because nothing thought about it (#329's durable-storage warning).
        """

        if self.expires_at is not None:
            return _aware(self.expires_at)
        return _aware(self.created_at) + APPROVAL_DECISION_WINDOW

    def assurance_evidence(self) -> ApprovalEvidence:
        """The recorded assurance claim, reconstructed for verification.

        The digest and request id come from *this* row, so a claim minted for
        another payload or another approval does not verify here even if it is
        otherwise authentic.
        """

        return ApprovalEvidence(
            principal=self.actor,
            assurance=self.assurance,
            request_id=self.request.request_id,
            request_digest=self.request_digest,
            evidence_id=self.evidence_id,
            signature=self.evidence_signature,
        )


@runtime_checkable
class ApprovalStore(Protocol):
    async def create(self, approval: DurableApproval) -> DurableApproval: ...

    async def get(self, request_id: str) -> DurableApproval | None: ...

    async def find_effect(
        self,
        *,
        run_id: str,
        node_run_id: str,
        binding_id: str,
        effect_key: str,
        effect_scope: str | None = None,
    ) -> DurableApproval | None: ...

    async def resolve(
        self,
        request_id: str,
        *,
        approved: bool,
        # No default (#329 / ADR-090726-9a4e): resolving an approval is a
        # human decision, and a caller who cannot name the verified principal
        # that made it must not be able to settle one silently. Every caller
        # threads the actor explicitly.
        actor: str,
        assurance: str = "",
        evidence_id: str = "",
        evidence_signature: str = "",
    ) -> DurableApproval: ...

    async def revoke(
        self,
        request_id: str,
        *,
        actor: str,
    ) -> DurableApproval: ...

    async def consume(self, request_id: str) -> DurableApproval: ...

    async def history(
        self,
        *,
        workspace_id: str,
        limit: int = APPROVAL_HISTORY_LIMIT,
    ) -> list[DurableApproval]:
        """Settled decisions in one Workspace, most recently resolved first.

        Pending rows are excluded: history is what humans *decided*. Revoked
        decisions are included with their withdrawal pair, so a consumer that
        reads history (the standing-approval projection) can count a withdrawal
        against the decision instead of never seeing it.
        """
        ...


def _history_bounds(workspace_id: str, limit: int) -> int:
    """Validate a history read; a blank Workspace would answer for every tenant."""
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        raise ValueError("workspace_id must be a non-empty string")
    return max(0, min(int(limit), APPROVAL_HISTORY_LIMIT))


def _settled_newest_first(rows: Any, limit: int) -> list[DurableApproval]:
    """Order settled rows by resolution time (newest first), request id as tiebreak."""
    settled = [row for row in rows if row.status is not ApprovalStatus.PENDING]
    settled.sort(
        key=lambda row: (
            _aware(row.resolved_at) if row.resolved_at is not None else _aware(row.created_at),
            row.request.request_id,
        ),
        reverse=True,
    )
    return settled[:limit]


def _require_actor(actor: str) -> None:
    """Reject decisions that cannot be attributed to a verified principal."""
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("actor must be a non-empty verified principal")


def _aware(moment: datetime) -> datetime:
    """Treat a naive timestamp as UTC instead of raising on comparison.

    A persisted row can come back without an offset from a backend that stored it
    naively. Comparing naive with aware datetimes raises, and an exception in a
    freshness check would be an availability bug nobody reads as a refusal, so
    both sides are normalized here and the gate stays total.
    """

    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def approval_policy_violation(
    approval: DurableApproval,
    *,
    request_digest: str,
    invoking_actor: str = "",
    required_assurance: str = "",
    require_distinct_approver: bool = False,
    now: datetime | None = None,
    secret: str | None = None,
) -> str | None:
    """Why this durable approval may not authorize the effect, or ``None``.

    The single canonical reading of the assurance policy (#2712), evaluated where
    the effect is about to be released rather than only where the decision was
    written, because state moves between those two moments:

    1. **revocation** — a withdrawn decision stays withdrawn;
    2. **exact payload** — the stored digest must equal the live request digest,
       so an approval for one effect can never release another;
    3. **freshness** — a settled decision's window must still be open;
    4. **separation of duties** — see :func:`_duty_violation`, which an
       unattributed ``invoking_actor`` cannot satisfy once policy demanded a
       distinct approver;
    5. **authority** — see :func:`_authority_violation`, judged against the
       stricter of the recorded floor and the live ``required_assurance`` the
       policy now demands, so a raised floor binds the next spend of an approval
       that was admitted under a weaker one.

    There is no permissive branch: an unknown level, a missing signature, a
    malformed floor or an unverifiable claim each returns a reason, so weak and
    unknown claims fail closed by construction (#2712 AC-3).

    Only a settled approval is judged past the digest: a pending row still has
    a decision ahead of it, and refusing it here would make a wait permanent
    rather than unanswered.
    """

    moment = _aware(now) if now is not None else datetime.now(UTC)
    if approval.revoked_at is not None:
        return f"was revoked by {approval.revoked_by!r}"
    if not request_digest or approval.request_digest != request_digest:
        return "does not match the current request"
    if approval.status is not ApprovalStatus.APPROVED:
        # A pending request has no decision to spend and a denial is its caller's
        # branch to raise; refusing either here would turn "still waiting" into a
        # permanent denial the next Attempt could never clear.
        return None
    if moment >= approval.decision_window_ends_at:
        return "has passed its decision window"
    duty = _duty_violation(
        approval,
        approver=approval.actor.strip(),
        invoking_actor=invoking_actor,
        # A policy that has since started demanding a distinct approver binds
        # the next spend of an approval admitted under a laxer one (#2712):
        # enforce whichever demand is stricter, mirroring the assurance floor.
        require_distinct_approver=approval.require_distinct_approver or require_distinct_approver,
    )
    if duty is not None:
        return duty
    key = approval_signing_secret() if secret is None else secret
    return _authority_violation(
        approval,
        floor=_stricter_floor(approval.required_assurance, required_assurance),
        secret=key,
    )


def _stricter_floor(recorded: str, live: str) -> str:
    """The stronger of two assurance floors (#2712).

    A policy that has since been tightened must not be defeated by the floor
    recorded at admission: the resume gate enforces whichever demand is higher,
    so raising a floor takes effect on the next spend of an older approval. An
    unrankable name is passed through untouched, where
    :func:`~maistro.capabilities.authority.assurance_satisfies` refuses it rather
    than ranking it as zero.
    """

    if not live:
        return recorded
    if not recorded:
        return live
    was = parse_assurance(recorded)
    demands = parse_assurance(live)
    if was is None or demands is None:
        return live if was is None else recorded
    return live if demands.rank > was.rank else recorded


def _duty_violation(
    approval: DurableApproval,
    *,
    approver: str,
    invoking_actor: str,
    require_distinct_approver: bool,
) -> str | None:
    """Separation of duties for a settled decision (#2712 AC-1).

    Three collapses matter and are ruled out separately: a requester that answers
    its own ask makes the approval a formality; where policy demanded a distinct
    approver, the principal executing the effect cannot be the principal that
    authorized it; and that same demand cannot be met by an invocation that
    cannot say who is executing it.

    The third case is the one a caller reaches by *not* threading ``actor_id``.
    A distinct-approver demand is only checkable against a named executor, so an
    unattributed invocation context is an unknown rather than a pass: treating it
    as a pass made the control opt-out-by-omission, since any caller could
    self-approve simply by declining to say who it was (#2712 AC-3 — unknown
    claims fail closed). Rows that policy did not ask a distinct approver for are
    unaffected, so this refuses strictly more than before.
    """

    executing = invoking_actor.strip()
    if approver and approver == approval.request.requester.strip():
        return f"was decided by {approver!r}, the requester it was asked of (separation of duties)"
    if require_distinct_approver and approver:
        if not executing:
            return (
                "requires a distinct approver but the effect was invoked with no attributable "
                "executing principal (separation of duties is unproven)"
            )
        if approver == executing:
            return (
                f"was decided by the executing principal {approver!r} "
                "(a distinct approver is required)"
            )
    return None


def _authority_violation(approval: DurableApproval, *, floor: str, secret: str) -> str | None:
    """Assurance evidence against the effective floor (#2712 AC-1/AC-3).

    A floor demands a level that both ranks at or above it and verifies
    cryptographically over this row's principal, request id and payload digest.
    A level recorded where no floor was demanded is verified too: an
    unverifiable claim in an audit record is a false record, not a harmless one.
    """

    if floor and not assurance_satisfies(approval.assurance, floor):
        return (
            f"carries {approval.assurance!r} assurance where policy requires {floor!r} or stronger"
        )
    if approval.assurance or floor:
        valid, reason = verify_approval_evidence(approval.assurance_evidence(), secret)
        if not valid:
            return f"records unverifiable assurance evidence ({reason})"
    return None


def _claim_level(assurance: str, evidence_id: str, evidence_signature: str) -> Assurance | None:
    """Normalize a (level, evidence id, signature) triple, refusing a partial one.

    ``None`` means "no claim was made", which is legal only where no floor was
    demanded. A claim missing any leg — the shape of "the user replied by email",
    or of a UI that recorded a tier nobody authenticated — is refused rather than
    downgraded to a weaker claim (#2712 AC-3).
    """

    claimed = (
        bool(assurance),
        bool(evidence_id.strip()),
        bool(evidence_signature.strip()),
    )
    if any(claimed) and not all(claimed):
        raise ApprovalPolicyViolation(
            "approval assurance evidence requires a level, an evidence id and a signature"
        )
    if not assurance:
        return None
    level = parse_assurance(assurance)
    if level is None:
        raise ApprovalPolicyViolation(f"unknown approval assurance level {assurance!r}")
    return level


def _require_claim_verifies(
    approval: DurableApproval,
    *,
    actor: str,
    level: Assurance,
    evidence_id: str,
    evidence_signature: str,
    secret: str,
) -> None:
    """Bind a claimed level to this row: this principal, this request, this digest.

    Verification is against the record, not against the caller's words, which is
    what makes the claim non-forgeable: evidence minted for another approval,
    another principal, another payload digest, or a weaker level than policy
    demanded each refuses here (#2712 AC-4 — wrong actor and changed payload
    cannot approve).
    """

    evidence = ApprovalEvidence(
        principal=actor,
        assurance=level.value,
        request_id=approval.request.request_id,
        request_digest=approval.request_digest,
        evidence_id=evidence_id,
        signature=evidence_signature,
    )
    valid, reason = verify_approval_evidence(evidence, secret)
    if not valid:
        raise ApprovalPolicyViolation(f"approval assurance evidence is not verifiable: {reason}")
    if approval.required_assurance and not assurance_satisfies(
        level.value, approval.required_assurance
    ):
        raise ApprovalPolicyViolation(
            f"approval assurance {level.value!r} is below the required "
            f"{approval.required_assurance!r} floor"
        )


def _assurance_update(
    approval: DurableApproval,
    *,
    actor: str,
    approved: bool,
    assurance: str,
    evidence_id: str,
    evidence_signature: str,
    now: datetime,
    secret: str | None = None,
) -> dict[str, Any]:
    """Validate an incoming assurance claim and return the persisted update.

    Every production store calls this on the settle path, so the checks cannot be
    avoided by choosing a different backend, and a decision that could never
    authorize the effect is refused when it is made instead of eight hours later.
    Settling with no claim remains allowed where no floor was demanded; the record
    then carries no assurance, which the resume gate reads as unknown.
    """

    level = _claim_level(assurance, evidence_id, evidence_signature)
    requester = approval.request.requester.strip()
    if requester and actor.strip() == requester:
        raise ApprovalPolicyViolation(
            f"approval was requested by {requester!r}; separation of duties requires "
            "a different approver"
        )
    update: dict[str, Any] = {
        "status": ApprovalStatus.APPROVED if approved else ApprovalStatus.DENIED,
        "actor": actor,
        "resolved_at": now,
        "expires_at": _decision_deadline(approval, now=now),
    }
    key = approval_signing_secret() if secret is None else secret
    if level is None:
        if approval.required_assurance:
            raise ApprovalPolicyViolation(
                f"approval requires {approval.required_assurance!r} assurance; "
                "an unauthenticated decision cannot settle it"
            )
        return update
    _require_claim_verifies(
        approval,
        actor=actor,
        level=level,
        evidence_id=evidence_id,
        evidence_signature=evidence_signature,
        secret=key,
    )
    update["assurance"] = level.value
    update["evidence_id"] = evidence_id
    update["evidence_signature"] = evidence_signature
    return update


def _decision_deadline(approval: DurableApproval, *, now: datetime) -> datetime:
    """The deadline this settlement writes: the window, measured from the decision.

    Freshness answers a question about the *decision* — "is the human's promise
    still live?" — so its clock starts when the promise was made, not when the
    effect was parked (#2712 AC-1). The length is whatever admission recorded,
    clamped by :attr:`DurableApproval.decision_window`; nothing here can extend a
    window a policy set shorter.
    """

    return now + approval.decision_window


def _revocation_update(*, actor: str, now: datetime) -> dict[str, Any]:
    """Withdraw a decision, keeping the approver it already named intact.

    Only the withdrawal pair changes: the record must still show who decided and
    when, plus who withdrew it, or an operator's revocation erases the audit
    trail it was meant to correct.
    """
    return {"revoked_at": now, "revoked_by": actor}


def _refuse_revoke_after_consumption(existing: DurableApproval) -> None:
    """A decision the effect already claimed cannot be withdrawn (undo v0)."""

    if existing.consumed_at is not None:
        raise ApprovalAlreadyConsumed(
            f"approval {existing.request.request_id!r} was already claimed by its effect "
            "and cannot be revoked"
        )


def _consumption_update(existing: DurableApproval, *, now: datetime) -> dict[str, Any] | None:
    """The claim an executing effect writes, or ``None`` when nothing changes.

    A revoked, unapproved or already-claimed row is returned untouched: the
    caller reads ``revoked_at``/``status`` off the result and refuses, and a
    retried Attempt re-claims idempotently.
    """

    if existing.revoked_at is not None:
        return None
    if existing.status is not ApprovalStatus.APPROVED or existing.consumed_at is not None:
        return None
    return {"consumed_at": now}


class InMemoryApprovalStore:
    def __init__(self) -> None:
        self._items: dict[str, DurableApproval] = {}
        self._lock = asyncio.Lock()

    async def create(self, approval: DurableApproval) -> DurableApproval:
        async with self._lock:
            request_id = approval.request.request_id
            if request_id in self._items:
                raise ValueError(f"approval request {request_id!r} already exists")
            for existing in self._items.values():
                if existing.effect_identity == approval.effect_identity:
                    return existing.model_copy(deep=True)
            persisted = approval.model_copy(deep=True)
            self._items[request_id] = persisted
            return persisted.model_copy(deep=True)

    async def get(self, request_id: str) -> DurableApproval | None:
        approval = self._items.get(request_id)
        return approval.model_copy(deep=True) if approval is not None else None

    async def find_effect(
        self,
        *,
        run_id: str,
        node_run_id: str,
        binding_id: str,
        effect_key: str,
        effect_scope: str | None = None,
    ) -> DurableApproval | None:
        identity = (run_id, effect_scope or node_run_id, binding_id, effect_key)
        for approval in self._items.values():
            if approval.effect_identity == identity:
                return approval.model_copy(deep=True)
        return None

    async def resolve(
        self,
        request_id: str,
        *,
        approved: bool,
        # Required, never defaulted (#329 / ADR-090726-9a4e) — matches the
        # ApprovalStore protocol.
        actor: str,
        assurance: str = "",
        evidence_id: str = "",
        evidence_signature: str = "",
    ) -> DurableApproval:
        _require_actor(actor)
        async with self._lock:
            existing = self._items.get(request_id)
            if existing is None:
                raise KeyError(f"approval request {request_id!r} does not exist")
            if existing.status is not ApprovalStatus.PENDING:
                return existing.model_copy(deep=True)
            resolved = existing.model_copy(
                update=_assurance_update(
                    existing,
                    approved=approved,
                    actor=actor,
                    assurance=assurance,
                    evidence_id=evidence_id,
                    evidence_signature=evidence_signature,
                    now=datetime.now(UTC),
                )
            )
            self._items[request_id] = resolved
            return resolved.model_copy(deep=True)

    async def revoke(self, request_id: str, *, actor: str) -> DurableApproval:
        _require_actor(actor)
        async with self._lock:
            existing = self._items.get(request_id)
            if existing is None:
                raise KeyError(f"approval request {request_id!r} does not exist")
            if existing.revoked_at is not None:
                return existing.model_copy(deep=True)
            _refuse_revoke_after_consumption(existing)
            revoked = existing.model_copy(
                update=_revocation_update(actor=actor, now=datetime.now(UTC))
            )
            self._items[request_id] = revoked
            return revoked.model_copy(deep=True)

    async def consume(self, request_id: str) -> DurableApproval:
        async with self._lock:
            existing = self._items.get(request_id)
            if existing is None:
                raise KeyError(f"approval request {request_id!r} does not exist")
            update = _consumption_update(existing, now=datetime.now(UTC))
            if update is None:
                return existing.model_copy(deep=True)
            consumed = existing.model_copy(update=update)
            self._items[request_id] = consumed
            return consumed.model_copy(deep=True)

    async def history(
        self, *, workspace_id: str, limit: int = APPROVAL_HISTORY_LIMIT
    ) -> list[DurableApproval]:
        bound = _history_bounds(workspace_id, limit)
        rows = [
            approval.model_copy(deep=True)
            for approval in self._items.values()
            if approval.workspace_id == workspace_id
        ]
        return _settled_newest_first(rows, bound)


class SqliteApprovalStore:
    """SQLite persistence for approval requests that survive process restart."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        # Constant DDL literal, inlined at its single use: no identifier, no
        # interpolation, nothing user-controlled. Every data-bearing statement
        # in this file is parameterized (? placeholders with bound params).
        async with serialized_schema_upgrade(self._conn):
            await self._conn.execute("""
CREATE TABLE IF NOT EXISTS capability_approvals (
    request_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_run_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    effect_key TEXT NOT NULL,
    effect_scope TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL,
    UNIQUE(run_id, effect_scope, binding_id, effect_key)
)
""")
            cursor = await self._conn.execute("PRAGMA table_info(capability_approvals)")
            columns = {str(row[1]) for row in await cursor.fetchall()}
            if "effect_scope" not in columns:
                await self._conn.execute(
                    "ALTER TABLE capability_approvals ADD COLUMN effect_scope TEXT NOT NULL DEFAULT ''"
                )

    async def create(self, approval: DurableApproval) -> DurableApproval:
        existing = await self.find_effect(
            run_id=approval.run_id,
            node_run_id=approval.node_run_id,
            binding_id=approval.binding_id,
            effect_key=approval.effect_key,
            effect_scope=approval.effect_scope or None,
        )
        if existing is not None:
            return existing
        async with self._lock:
            try:
                await self._conn.execute(
                    """INSERT INTO capability_approvals
                       (request_id, run_id, node_run_id, binding_id, effect_key, effect_scope, payload)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        approval.request.request_id,
                        approval.run_id,
                        approval.node_run_id,
                        approval.binding_id,
                        approval.effect_key,
                        approval.effect_scope,
                        approval.model_dump_json(),
                    ),
                )
                await self._conn.commit()
            except Exception:
                await self._conn.rollback()
                raced = await self.find_effect(
                    run_id=approval.run_id,
                    node_run_id=approval.node_run_id,
                    binding_id=approval.binding_id,
                    effect_key=approval.effect_key,
                    effect_scope=approval.effect_scope or None,
                )
                if raced is not None:
                    return raced
                raise
        return approval.model_copy(deep=True)

    async def get(self, request_id: str) -> DurableApproval | None:
        cursor = await self._conn.execute(
            "SELECT payload FROM capability_approvals WHERE request_id = ?",
            (request_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return DurableApproval.model_validate_json(str(row[0]))

    async def find_effect(
        self,
        *,
        run_id: str,
        node_run_id: str,
        binding_id: str,
        effect_key: str,
        effect_scope: str | None = None,
    ) -> DurableApproval | None:
        if effect_scope is None:
            query = """SELECT payload FROM capability_approvals
               WHERE run_id = ? AND node_run_id = ? AND binding_id = ? AND effect_key = ?"""
            params = (run_id, node_run_id, binding_id, effect_key)
        else:
            query = """SELECT payload FROM capability_approvals
               WHERE run_id = ? AND effect_scope = ? AND binding_id = ? AND effect_key = ?"""
            params = (run_id, effect_scope, binding_id, effect_key)
        cursor = await self._conn.execute(query, params)
        row = await cursor.fetchone()
        if row is None:
            return None
        return DurableApproval.model_validate_json(str(row[0]))

    async def resolve(
        self,
        request_id: str,
        *,
        approved: bool,
        # Required, never defaulted (#329 / ADR-090726-9a4e) — matches the
        # ApprovalStore protocol.
        actor: str,
        assurance: str = "",
        evidence_id: str = "",
        evidence_signature: str = "",
    ) -> DurableApproval:
        _require_actor(actor)
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self._conn.execute(
                    "SELECT payload FROM capability_approvals WHERE request_id = ?",
                    (request_id,),
                )
                row = await cursor.fetchone()
                if row is None:
                    raise KeyError(f"approval request {request_id!r} does not exist")
                existing = DurableApproval.model_validate_json(str(row[0]))
                if existing.status is not ApprovalStatus.PENDING:
                    await self._conn.commit()
                    return existing
                resolved = existing.model_copy(
                    update=_assurance_update(
                        existing,
                        approved=approved,
                        actor=actor,
                        assurance=assurance,
                        evidence_id=evidence_id,
                        evidence_signature=evidence_signature,
                        now=datetime.now(UTC),
                    )
                )
                await self._conn.execute(
                    "UPDATE capability_approvals SET payload = ? WHERE request_id = ?",
                    (resolved.model_dump_json(), request_id),
                )
                await self._conn.commit()
                return resolved
            except BaseException:
                await self._conn.rollback()
                raise

    async def revoke(self, request_id: str, *, actor: str) -> DurableApproval:
        """Withdraw a stored decision inside the same write lock as resolution.

        The row is re-read under ``BEGIN IMMEDIATE`` rather than trusted from a
        caller's copy, so a revoke racing the human's answer settles against the
        state that actually won (#2712 AC-2).
        """

        _require_actor(actor)
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self._conn.execute(
                    "SELECT payload FROM capability_approvals WHERE request_id = ?",
                    (request_id,),
                )
                row = await cursor.fetchone()
                if row is None:
                    raise KeyError(f"approval request {request_id!r} does not exist")
                existing = DurableApproval.model_validate_json(str(row[0]))
                if existing.revoked_at is not None:
                    await self._conn.commit()
                    return existing
                _refuse_revoke_after_consumption(existing)
                revoked = existing.model_copy(
                    update=_revocation_update(actor=actor, now=datetime.now(UTC))
                )
                await self._conn.execute(
                    "UPDATE capability_approvals SET payload = ? WHERE request_id = ?",
                    (revoked.model_dump_json(), request_id),
                )
                await self._conn.commit()
                return revoked
            except BaseException:
                await self._conn.rollback()
                raise

    async def consume(self, request_id: str) -> DurableApproval:
        """Claim an approved decision for execution under the revoke write lock."""

        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self._conn.execute(
                    "SELECT payload FROM capability_approvals WHERE request_id = ?",
                    (request_id,),
                )
                row = await cursor.fetchone()
                if row is None:
                    raise KeyError(f"approval request {request_id!r} does not exist")
                existing = DurableApproval.model_validate_json(str(row[0]))
                update = _consumption_update(existing, now=datetime.now(UTC))
                if update is None:
                    await self._conn.commit()
                    return existing
                consumed = existing.model_copy(update=update)
                await self._conn.execute(
                    "UPDATE capability_approvals SET payload = ? WHERE request_id = ?",
                    (consumed.model_dump_json(), request_id),
                )
                await self._conn.commit()
                return consumed
            except BaseException:
                await self._conn.rollback()
                raise

    async def history(
        self, *, workspace_id: str, limit: int = APPROVAL_HISTORY_LIMIT
    ) -> list[DurableApproval]:
        # The table keys effect identity, not Workspace, so the Workspace and
        # status filters read the JSON payload (JSON1 ships with SQLite). The
        # ordering is applied after decoding: resolved_at is an ISO string whose
        # fractional-second width varies, so a lexical ORDER BY would misorder.
        bound = _history_bounds(workspace_id, limit)
        cursor = await self._conn.execute(
            """SELECT payload FROM capability_approvals
               WHERE json_extract(payload, '$.workspace_id') = ?
                 AND json_extract(payload, '$.status') != ?""",
            (workspace_id, ApprovalStatus.PENDING.value),
        )
        rows = [DurableApproval.model_validate_json(str(row[0])) for row in await cursor.fetchall()]
        return _settled_newest_first(rows, bound)


class PgApprovalStore:
    """PostgreSQL approval persistence with database-enforced effect identity."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        from maistro.capabilities.durable_schema import ensure_capability_schema

        await ensure_capability_schema(self._pool)

    async def create(self, approval: DurableApproval) -> DurableApproval:
        row = await self._pool.fetchrow(
            """INSERT INTO capability_approvals
               (request_id, run_id, node_run_id, binding_id, effect_key, effect_scope, payload)
               VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb)
               ON CONFLICT (run_id, effect_scope, binding_id, effect_key) DO NOTHING
               RETURNING payload""",
            approval.request.request_id,
            approval.run_id,
            approval.node_run_id,
            approval.binding_id,
            approval.effect_key,
            approval.effect_scope,
            approval.model_dump_json(),
        )
        if row is not None:
            return approval.model_copy(deep=True)
        existing = await self.find_effect(
            run_id=approval.run_id,
            node_run_id=approval.node_run_id,
            binding_id=approval.binding_id,
            effect_key=approval.effect_key,
            effect_scope=approval.effect_scope or None,
        )
        if existing is not None:
            return existing
        raise ValueError(f"approval request {approval.request.request_id!r} already exists")

    async def get(self, request_id: str) -> DurableApproval | None:
        row = await self._pool.fetchrow(
            "SELECT payload FROM capability_approvals WHERE request_id=$1", request_id
        )
        return _approval_from_payload(row["payload"]) if row is not None else None

    async def find_effect(
        self,
        *,
        run_id: str,
        node_run_id: str,
        binding_id: str,
        effect_key: str,
        effect_scope: str | None = None,
    ) -> DurableApproval | None:
        # Same contract as the SQLite store: a scope-less read is the physical
        # visit; a scoped read is the logical effect identity the #1194 replay
        # contract admits across NodeRuns.
        if effect_scope is None:
            row = await self._pool.fetchrow(
                """SELECT payload FROM capability_approvals
                   WHERE run_id=$1 AND node_run_id=$2 AND binding_id=$3 AND effect_key=$4""",
                run_id,
                node_run_id,
                binding_id,
                effect_key,
            )
        else:
            row = await self._pool.fetchrow(
                """SELECT payload FROM capability_approvals
                   WHERE run_id=$1 AND effect_scope=$2 AND binding_id=$3 AND effect_key=$4""",
                run_id,
                effect_scope,
                binding_id,
                effect_key,
            )
        return _approval_from_payload(row["payload"]) if row is not None else None

    async def resolve(
        self,
        request_id: str,
        *,
        approved: bool,
        actor: str,
        assurance: str = "",
        evidence_id: str = "",
        evidence_signature: str = "",
    ) -> DurableApproval:
        _require_actor(actor)
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM capability_approvals WHERE request_id=$1 FOR UPDATE",
                request_id,
            )
            if row is None:
                raise KeyError(f"approval request {request_id!r} does not exist")
            existing = _approval_from_payload(row["payload"])
            if existing.status is not ApprovalStatus.PENDING:
                return existing
            resolved = existing.model_copy(
                update=_assurance_update(
                    existing,
                    approved=approved,
                    actor=actor,
                    assurance=assurance,
                    evidence_id=evidence_id,
                    evidence_signature=evidence_signature,
                    now=datetime.now(UTC),
                )
            )
            await conn.execute(
                "UPDATE capability_approvals SET payload=$1::jsonb WHERE request_id=$2",
                resolved.model_dump_json(),
                request_id,
            )
            return resolved

    async def revoke(self, request_id: str, *, actor: str) -> DurableApproval:
        """Withdraw a decision under the same row lock the resume path reads."""

        _require_actor(actor)
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM capability_approvals WHERE request_id=$1 FOR UPDATE",
                request_id,
            )
            if row is None:
                raise KeyError(f"approval request {request_id!r} does not exist")
            existing = _approval_from_payload(row["payload"])
            if existing.revoked_at is not None:
                return existing
            _refuse_revoke_after_consumption(existing)
            revoked = existing.model_copy(
                update=_revocation_update(actor=actor, now=datetime.now(UTC))
            )
            await conn.execute(
                "UPDATE capability_approvals SET payload=$1::jsonb WHERE request_id=$2",
                revoked.model_dump_json(),
                request_id,
            )
            return revoked

    async def consume(self, request_id: str) -> DurableApproval:
        """Claim an approved decision under the same row lock revoke takes."""

        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT payload FROM capability_approvals WHERE request_id=$1 FOR UPDATE",
                request_id,
            )
            if row is None:
                raise KeyError(f"approval request {request_id!r} does not exist")
            existing = _approval_from_payload(row["payload"])
            update = _consumption_update(existing, now=datetime.now(UTC))
            if update is None:
                return existing
            consumed = existing.model_copy(update=update)
            await conn.execute(
                "UPDATE capability_approvals SET payload=$1::jsonb WHERE request_id=$2",
                consumed.model_dump_json(),
                request_id,
            )
            return consumed

    async def history(
        self, *, workspace_id: str, limit: int = APPROVAL_HISTORY_LIMIT
    ) -> list[DurableApproval]:
        bound = _history_bounds(workspace_id, limit)
        rows = await self._pool.fetch(
            """SELECT payload FROM capability_approvals
               WHERE payload->>'workspace_id' = $1 AND payload->>'status' <> $2
               ORDER BY (payload->>'resolved_at')::timestamptz DESC NULLS LAST, request_id DESC
               LIMIT $3""",
            workspace_id,
            ApprovalStatus.PENDING.value,
            bound,
        )
        return _settled_newest_first(
            [_approval_from_payload(row["payload"]) for row in rows], bound
        )


def _approval_from_payload(payload: Any) -> DurableApproval:
    if isinstance(payload, str):
        return DurableApproval.model_validate_json(payload)
    return DurableApproval.model_validate(json.loads(json.dumps(payload)))


__all__ = [
    "APPROVAL_DECISION_WINDOW",
    "APPROVAL_HISTORY_LIMIT",
    "MAX_APPROVAL_DECISION_WINDOW",
    "ApprovalAlreadyConsumed",
    "ApprovalPolicyViolation",
    "ApprovalStatus",
    "ApprovalStore",
    "DurableApproval",
    "InMemoryApprovalStore",
    "PgApprovalStore",
    "SqliteApprovalStore",
    "approval_policy_violation",
    "approval_request_digest",
    "redact_approval_value",
]
