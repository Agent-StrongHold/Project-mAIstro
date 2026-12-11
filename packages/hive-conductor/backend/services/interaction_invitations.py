"""One-time external interaction invitations (#2713, epic #2703 A4).

An invitation is a *credential to reach one waiting interaction*, never an
identity proof and never a decision. It names the canonical Graph interaction
it belongs to — Run, HITL node, the paused NodeRun, and the version of the
request that was paused — plus the tenant (Workspace/Project) and the external
recipient it was issued to. Redeeming it only spends the token; settling the
NodeRun stays `DurableRunStore.submit_hitl_answer`'s job (routes/hitl.py), so
this module introduces no second lifecycle, store authority or approval path.

Why this lives in hive-conductor rather than maistro-core: it needs a live
`DurableRunStore` to bind to and revalidate the waiting NodeRun, and nothing
wires one outside this package (the same forced reason `routes/hitl.py`
records). Everything it reads from the canonical spine is read-only; every
write it performs is to its own one-namespace invitation ledger.

Design notes the acceptance criteria depend on
----------------------------------------------
* **Opaque, hashed at rest.** Tokens are ``secrets.token_urlsafe(32)`` and are
  stored only as SHA-256 digests, which are also the record keys. The durable
  rows cannot be read back out as usable invitations, and nothing here ever
  logs a token: audit entries name the derived ``invitation_id`` instead.
  Tokens travel in a request header/body, never in a URL path or query, so
  they cannot leak through access logs or ``Referer`` headers at this layer.
* **Reading never spends.** ``inspect_invitation`` is a pure read: no marker,
  no regeneration, no state write. A mail scanner, a link preview, or any
  number of GETs leaves the invitation exactly as redeemable as it was.
* **Redemption is one conflict-safe insert.** The store's
  ``put_if_absent`` decides single use (SQLite primary key in production,
  a lock in the in-memory store), so concurrent presentations of one token
  produce exactly one redemption record.
* **Identity is verified before anything is spent.** Redemption requires the
  caller's *verified* stable identity (issuer-scoped provider + subject, as
  resolved by the canonical OIDC identity links); email is a delivery
  contact and carries no authority. A mismatch is refused *without*
  consuming the token, so forwarding a link cannot burn or reuse it.
* **Version, expiry, revocation and reissue all fail closed.** The stored
  ``request_version`` is a digest of the live pause receipt (node run,
  pause reason, request digest/approval receipt, and — when the canonical
  interaction contract provides them — ``interaction_id``/``request_version``
  metadata). Re-pausing the node, answering it, reissuing the interaction, or
  a deadline elapse changes that digest, and every outstanding invitation for
  the old request stops resolving. Revocation is a durable marker; reissue
  revokes the predecessor before minting a successor.
* **A store refusal is never a silent success.** ``/health`` names this ledger
  as one of its persistence families, and every durable write runs inside the
  ``persistence_health.writing`` witness: a refused write is recorded (class
  name only — ``/health`` is a public probe) and surfaces as
  ``InvitationStateConflict``, rather than as a token reported issued that no
  restart can honour.

The single exception to "no state write on a read" is intentional and
documented in `redeem_invitation`: the *same* verified recipient retrying a
redemption that already landed receives the same receipt back (safe retry
after a lost response). It creates no second redemption, extends nothing and
grants nothing the first call did not already grant.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maistro.graph.durable_runs.hitl import HitlSettlementError, hitl_deadline, hitl_pause
from maistro.runs.model import RunStatus
from services.persistence_health import FAMILY_INTERACTION_INVITATIONS, writing

logger = logging.getLogger("hive.interaction_invitations")

#: One namespace in the canonical ``kv_store``; every key is prefixed below so
#: the record kinds stay distinguishable inside it.
STORE_NAME = "interaction_invitations"

INVITATION_KEY_PREFIX = "inv:"
REDEMPTION_KEY_PREFIX = "used:"
REVOCATION_KEY_PREFIX = "revoked:"
INDEX_KEY_PREFIX = "id:"

#: The envelope shape this build writes and is willing to read. A record at
#: any other shape is unreadable, and unreadable reads as unavailable.
SCHEMA_VERSION = 1

#: ``secrets.token_urlsafe(32)`` is 43 chars. The bound exists so a
#: cookie-sized blob is rejected before it reaches the hash.
_TOKEN_BYTES = 32
_TOKEN_MAX_LENGTH = 128
_TOKEN_ALPHABET = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")

#: Invitations are shorter-lived than registration invitations: they point at
#: a live interaction whose own deadline usually arrives first.
DEFAULT_INVITATION_TTL_SECONDS = 24 * 3600
MIN_INVITATION_TTL_SECONDS = 300
MAX_INVITATION_TTL_SECONDS = 30 * 24 * 3600

_INVITATION_ID_LENGTH = 16
_CONTACT_MAX_LENGTH = 320
_PROVIDER_MAX_LENGTH = 64
_SUBJECT_MAX_LENGTH = 512

#: Bounded, non-secret reasons a revocation marker may carry.
REVOKE_REASON_EXPLICIT = "revoked"
REVOKE_REASON_REISSUED = "reissued"
REVOKE_REASONS = frozenset({REVOKE_REASON_EXPLICIT, REVOKE_REASON_REISSUED})


# --- Errors ----------------------------------------------------------------


class InvitationError(ValueError):
    """Base class; every refusal carries a machine-readable ``reason``."""

    reason = "invitation_error"


class InvitationUnavailable(InvitationError):
    """The token, invite, or interaction cannot be resolved any more.

    Missing, corrupt, expired, revoked, superseded by a new request version,
    elapsed pause deadline, and never-issued all collapse into this one
    refusal on purpose: the HTTP surface answers one status for all of them,
    so it cannot become an existence/version oracle.
    """

    reason = "unavailable"


class InvitationBindingMismatch(InvitationError):
    """A verified identity that is not the invitation's recipient.

    Refused *before* anything is spent: a forwarded link must not be able to
    burn the real recipient's invitation either.
    """

    reason = "recipient_mismatch"


class InvitationReplayRefused(InvitationError):
    """A spent invitation presented by anyone but the identity that spent it."""

    reason = "replay_refused"


class InvitationStateConflict(InvitationError):
    """The requested lifecycle step contradicts the stored record."""

    reason = "state_conflict"


# --- Records ---------------------------------------------------------------


def _now() -> datetime:
    """The module clock. A seam, so expiry is testable without sleeping."""
    return datetime.now(UTC)


def _require_aware(moment: datetime, *, name: str) -> datetime:
    if moment.tzinfo is None:
        raise ValueError(f"{name} must include a timezone")
    return moment.astimezone(UTC)


class RecipientIdentity(BaseModel):
    """A *verified* external identity: issuer-scoped provider + stable subject.

    ``provider`` names the configured OIDC provider (an Entra tenant or a
    Google issuer, per epic A2); ``subject`` is that provider's stable subject
    claim. No email, display name, or other mutable contact appears here —
    the identity key must survive a rename.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str = Field(min_length=1, max_length=_PROVIDER_MAX_LENGTH)
    subject: str = Field(min_length=1, max_length=_SUBJECT_MAX_LENGTH)

    @property
    def binding(self) -> str:
        """Canonical comparable form. Injective because of the length prefix."""
        return f"{len(self.provider)}:{self.provider}:{self.subject}"


class InteractionInvitation(BaseModel):
    """The durable invitation record. The token digest is the key, not a field."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SCHEMA_VERSION
    invitation_id: str
    workspace_id: str
    project_id: str
    run_id: str
    node_id: str
    node_run_id: str
    request_version: str
    recipient: RecipientIdentity
    #: Delivery-only contact (an email address). Never consulted for
    #: authorization — the binder is `recipient`.
    delivery_contact: str | None = None
    issued_at: datetime
    expires_at: datetime
    issued_by: str


class InvitationRedemptionRecord(BaseModel):
    """The single-use marker. Its conflict-safe insert is the redemption."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SCHEMA_VERSION
    invitation_id: str
    run_id: str
    node_id: str
    node_run_id: str
    request_version: str
    recipient: RecipientIdentity
    redeemed_at: datetime
    receipt_id: str


class InvitationRevocation(BaseModel):
    """A durable revocation marker."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SCHEMA_VERSION
    invitation_id: str
    revoked_at: datetime
    revoked_by: str
    reason: str


@dataclass(frozen=True)
class IssuedInvitation:
    """The one response that ever carries a usable token."""

    token: str
    invitation_id: str
    run_id: str
    node_id: str
    expires_at: datetime
    issued_at: datetime
    request_version: str


@dataclass(frozen=True)
class InvitationPreview:
    """What a non-consuming inspection may say.

    ``status`` is a closed vocabulary. Everything that cannot be redeemed
    reads ``unavailable``; the preview never discloses the tenant, the
    recipient, the delivery contact, or the paused payload.
    """

    status: str  # "pending" | "redeemed" | "unavailable"
    invitation_id: str | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class RedemptionResult:
    """A landed (or idempotently retried) redemption."""

    invitation_id: str
    receipt_id: str
    run_id: str
    node_id: str
    request_version: str
    redeemed_at: datetime
    replayed: bool


@dataclass(frozen=True)
class InvitationView:
    """Admin listing row: statuses and metadata, never tokens or digests."""

    invitation_id: str
    run_id: str
    node_id: str
    workspace_id: str
    project_id: str
    recipient: RecipientIdentity
    delivery_contact: str | None
    status: str  # "pending" | "redeemed" | "expired" | "revoked"
    issued_at: datetime
    expires_at: datetime
    issued_by: str


# --- The durability seam ---------------------------------------------------


class InvitationRecordStore(Protocol):
    """The raw-string store this ledger needs.

    ``put_if_absent`` is the whole single-use guarantee: it must be decided by
    the backend (a primary key or an equivalent compare-and-set), never by a
    process-local read followed by an overwriting write.

    There is deliberately no unconditional ``put``. An invitation ledger whose
    records can be rewritten is one whose spent tokens, revocations and expiry
    can be edited after the fact — by a bug if not by an attacker — so the
    seam offers insert-if-absent and nothing else. Making overwrite
    structurally unavailable is cheaper than holding it out of bounds by
    convention.
    """

    @property
    def durable(self) -> bool:
        """Whether a completed write is expected to survive this process."""

    def get(self, key: str) -> str | None: ...

    def put_if_absent(self, key: str, document: str) -> bool: ...

    def iter_keys(self) -> Iterable[str]: ...


class EphemeralInvitationRecordStore:
    """In-process store, labelled as such.

    Tests and ``memory://`` runs go through the identical write/read path; the
    API says ``durable is False`` rather than letting an in-memory write wear
    the shape of a durable one. The lock mirrors ``JsonStore.put_if_absent``
    (#1126): without a backend primary key, this lock is the only thing that
    stops two threads from both observing a key absent.
    """

    def __init__(self) -> None:
        self._records: dict[str, str] = {}
        self._lock = threading.Lock()

    @property
    def durable(self) -> bool:
        return False

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._records.get(key)

    def put_if_absent(self, key: str, document: str) -> bool:
        with self._lock:
            if key in self._records:
                return False
            self._records[key] = document
            return True

    def iter_keys(self) -> Iterable[str]:
        with self._lock:
            return tuple(self._records)


class PersistedInvitationRecordStore:
    """Record store over the canonical State writer's acknowledged writes.

    ``put_raw_if_absent`` returns only after the State writer commits and
    raises the writer's failure instead of queueing silently (#1238), so a
    successful issuance or redemption is durable without a per-store flush to
    remember. It is the only write this ledger makes: no record here is ever
    overwritten, which is what lets a spent token stay spent.

    Every write is additionally witnessed by the persistence-health family
    this module declares (#333): ``/health`` calls this ledger
    ``durable-ack``, so a refused write must not be invisible to it. A failure
    is recorded (exception class only — ``/health`` is a public probe) and
    re-raised as the typed ``InvitationStateConflict`` the routes map to a 503.
    A store that failed silently while minting a "single-use" token is the
    exact failure this lifecycle exists to make impossible.
    """

    def __init__(self, persisted: Any) -> None:
        self._persisted = persisted

    @property
    def durable(self) -> bool:
        return True

    def get(self, key: str) -> str | None:
        raw = self._persisted.get_raw(STORE_NAME, key)
        return str(raw) if raw is not None else None

    def put_if_absent(self, key: str, document: str) -> bool:
        with writing(FAMILY_INTERACTION_INVITATIONS):
            try:
                return bool(self._persisted.put_raw_if_absent(STORE_NAME, key, document))
            except Exception as exc:
                raise InvitationStateConflict("invitation could not be persisted") from exc

    def iter_keys(self) -> Iterable[str]:
        return [key for key, _raw in self._persisted.list_all_raw(STORE_NAME)]


def _initial_store() -> InvitationRecordStore:
    return EphemeralInvitationRecordStore()


_store: InvitationRecordStore = _initial_store()


def configure(store: InvitationRecordStore) -> None:
    """Install the record store. Called once, at startup."""
    global _store
    _store = store


def reset(*, store: InvitationRecordStore | None = None) -> None:
    """Return the module to a fresh state. For tests and re-initialisation."""
    global _store
    _store = store if store is not None else _initial_store()


def durable() -> bool:
    """Whether the configured store is expected to outlive the process."""
    return _store.durable


# --- Tokens ----------------------------------------------------------------


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _token_wellformed(token: str) -> bool:
    if not token or len(token) > _TOKEN_MAX_LENGTH:
        return False
    return all(char in _TOKEN_ALPHABET for char in token)


def _normalize_token(token: str | None) -> str:
    trimmed = (token or "").strip()
    if not _token_wellformed(trimmed):
        # Indistinguishable from a token that never existed: a malformed token
        # is not a cheaper oracle than a well-formed wrong one.
        raise InvitationUnavailable("invitation is unavailable")
    return trimmed


# --- Canonical interaction binding -----------------------------------------


def _paused_node_run_id(record: Any, node_id: str) -> str:
    matches = [
        node_run.node_run_id
        for node_run in record.node_runs
        if node_run.node_id == node_id and node_run.status is RunStatus.PAUSED
    ]
    if len(matches) != 1:
        raise InvitationUnavailable(
            f"run {record.run_id!r} is not paused on exactly one NodeRun for node {node_id!r}"
        )
    return str(matches[0])


def interaction_version(record: Any, node_id: str) -> str:
    """Digest of the *live* request receipt for one paused HITL node.

    This is the version an invitation is bound to. It changes exactly when the
    paused request changes: a new NodeRun (a re-issued/re-paused interaction),
    a different pause reason, a new approval request receipt or request digest,
    and — once the canonical interaction contract (epic A1, #2705) records
    them — the interaction id and request version. Unrelated progress on other
    branches of the same Run does not change it, so an independent branch
    advancing cannot silently expire an invitation.
    """
    try:
        pause = hitl_pause(record, node_id)
    except HitlSettlementError as exc:
        raise InvitationUnavailable(str(exc)) from exc
    metadata_raw = pause.get("metadata")
    metadata: Mapping[str, Any] = metadata_raw if isinstance(metadata_raw, Mapping) else {}
    node_run_id = _paused_node_run_id(record, node_id)
    material = {
        "run_id": record.run_id,
        "node_id": node_id,
        "node_run_id": node_run_id,
        "paused_reason": metadata.get("paused_reason"),
        "request_digest": metadata.get("request_digest"),
        "approval_request_id": metadata.get("approval_request_id"),
        "interaction_id": metadata.get("interaction_id"),
        "request_version": metadata.get("request_version"),
    }
    encoded = json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def _live_binding(
    run_store: Any,
    run_id: str,
    node_id: str,
    *,
    at: datetime,
) -> tuple[Any, str]:
    """Resolve the canonical record and refuse unless the node is answerable.

    Reads only. ``run_store`` is the canonical `DurableRunStore`;
    ``await run_store.get(run_id)`` is the same call the HITL door makes.
    """
    record = await run_store.get(run_id)
    if record is None:
        raise InvitationUnavailable("interaction is unavailable")
    if record.run.status is not RunStatus.PAUSED:
        raise InvitationUnavailable("interaction is unavailable")
    if node_id not in record.graph_state.active_node_ids:
        raise InvitationUnavailable("interaction is unavailable")
    try:
        deadline = hitl_deadline(record, node_id)
    except HitlSettlementError as exc:
        raise InvitationUnavailable("interaction is unavailable") from exc
    if deadline is not None and at >= deadline:
        raise InvitationUnavailable("interaction is unavailable")
    return record, interaction_version(record, node_id)


# --- Encoding --------------------------------------------------------------


def _encode(model: BaseModel) -> str:
    return model.model_dump_json()


def _decode_invitation(document: str | None) -> InteractionInvitation | None:
    if document is None:
        return None
    try:
        record = InteractionInvitation.model_validate_json(document)
    except (ValidationError, ValueError, TypeError):
        logger.warning("interaction invitation record is unreadable; treating it as unavailable")
        return None
    if record.schema_version != SCHEMA_VERSION:
        logger.warning("interaction invitation record has an unknown schema version")
        return None
    return record


def _decode_redemption(document: str | None) -> InvitationRedemptionRecord | None:
    if document is None:
        return None
    try:
        record = InvitationRedemptionRecord.model_validate_json(document)
    except (ValidationError, ValueError, TypeError):
        logger.warning("interaction invitation redemption is unreadable")
        return None
    if record.schema_version != SCHEMA_VERSION:
        return None
    return record


def _decode_revocation(document: str | None) -> InvitationRevocation | None:
    if document is None:
        return None
    try:
        record = InvitationRevocation.model_validate_json(document)
    except (ValidationError, ValueError, TypeError):
        logger.warning("interaction invitation revocation is unreadable")
        return None
    if record.schema_version != SCHEMA_VERSION:
        return None
    return record


def _invitation_for_token(token: str) -> InteractionInvitation:
    record = _decode_invitation(_store.get(INVITATION_KEY_PREFIX + _token_digest(token)))
    if record is None:
        raise InvitationUnavailable("invitation is unavailable")
    return record


def _invitation_by_id(invitation_id: str) -> InteractionInvitation:
    digest = _store.get(INDEX_KEY_PREFIX + invitation_id)
    if not isinstance(digest, str) or not digest:
        raise InvitationUnavailable("invitation is unavailable")
    record = _decode_invitation(_store.get(INVITATION_KEY_PREFIX + digest))
    if record is None or record.invitation_id != invitation_id:
        raise InvitationUnavailable("invitation is unavailable")
    return record


def _revocation(record: InteractionInvitation) -> InvitationRevocation | None:
    """The revocation marker, or None when there genuinely is none.

    A present-but-unreadable marker raises rather than reading as "not
    revoked": an operator's revocation that a damaged row silently un-did
    would leave the invitation redeemable, which is the one direction this
    ledger must never fail.
    """
    digest = _store.get(INDEX_KEY_PREFIX + record.invitation_id)
    if not isinstance(digest, str) or not digest:
        return None
    document = _store.get(REVOCATION_KEY_PREFIX + digest)
    if document is None:
        return None
    marker = _decode_revocation(document)
    if marker is None:
        raise InvitationUnavailable("invitation is unavailable")
    return marker


def _redemption(record: InteractionInvitation) -> InvitationRedemptionRecord | None:
    """The spend marker, or None when the invitation was never redeemed.

    As with revocation: an unreadable marker means "this token may already be
    spent", and treating that as unspent would hand out a second redemption.
    """
    digest = _store.get(INDEX_KEY_PREFIX + record.invitation_id)
    if not isinstance(digest, str) or not digest:
        return None
    document = _store.get(REDEMPTION_KEY_PREFIX + digest)
    if document is None:
        return None
    marker = _decode_redemption(document)
    if marker is None:
        raise InvitationStateConflict("invitation redemption record is unreadable")
    return marker


def _dead(record: InteractionInvitation, at: datetime) -> bool:
    """Whether the invitation is expired or provably no longer granted.

    An unreadable revocation marker counts as revoked: a revocation a damaged
    row silently un-did must not leave the invitation redeemable.
    """
    if _is_expired(record, at):
        return True
    try:
        return _revocation(record) is not None
    except InvitationError:
        return True


def _is_expired(record: InteractionInvitation, at: datetime) -> bool:
    expires_at = record.expires_at
    if expires_at.tzinfo is None:
        return True
    return at >= expires_at.astimezone(UTC)


# --- Issuance --------------------------------------------------------------


def _bounded_ttl(ttl_seconds: int | None) -> int:
    if ttl_seconds is None:
        return DEFAULT_INVITATION_TTL_SECONDS
    if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool):
        raise ValueError("ttl_seconds must be an integer number of seconds")
    if not MIN_INVITATION_TTL_SECONDS <= ttl_seconds <= MAX_INVITATION_TTL_SECONDS:
        raise ValueError(
            f"ttl_seconds must be between {MIN_INVITATION_TTL_SECONDS} and "
            f"{MAX_INVITATION_TTL_SECONDS}"
        )
    return ttl_seconds


def _normalized_contact(delivery_contact: str | None) -> str | None:
    if delivery_contact is None:
        return None
    contact = delivery_contact.strip()
    if not contact:
        return None
    if len(contact) > _CONTACT_MAX_LENGTH or any(ord(char) < 32 for char in contact):
        raise ValueError(f"delivery_contact must be at most {_CONTACT_MAX_LENGTH} characters")
    return contact


async def issue_invitation(
    run_store: Any,
    *,
    run_id: str,
    node_id: str,
    recipient: RecipientIdentity,
    issued_by: str,
    delivery_contact: str | None = None,
    ttl_seconds: int | None = None,
    at: datetime | None = None,
) -> IssuedInvitation:
    """Mint one single-use invitation for the interaction `(run_id, node_id)`.

    Fails closed when the node is not a live, answerable HITL pause: an
    invitation to nothing would be a token that only looks like access. The
    token is returned exactly once and stored only as its digest.
    """
    moment = _require_aware(at, name="at") if at is not None else _now()
    if not issued_by.strip():
        raise ValueError("issued_by is required")
    ttl = _bounded_ttl(ttl_seconds)
    contact = _normalized_contact(delivery_contact)

    record, version = await _live_binding(run_store, run_id, node_id, at=moment)
    run = record.run
    expires_at = moment + timedelta(seconds=ttl)

    for _ in range(5):
        token = secrets.token_urlsafe(_TOKEN_BYTES)
        digest = _token_digest(token)
        invitation_id = digest[:_INVITATION_ID_LENGTH]
        invitation = InteractionInvitation(
            invitation_id=invitation_id,
            workspace_id=str(run.workspace_id),
            project_id=str(run.project_id),
            run_id=str(run_id),
            node_id=str(node_id),
            node_run_id=_paused_node_run_id(record, node_id),
            request_version=version,
            recipient=recipient,
            delivery_contact=contact,
            issued_at=moment,
            expires_at=expires_at,
            issued_by=issued_by,
        )
        # The index insert decides the invitation id: a digest-prefix collision
        # (or a duplicate token, 256 bits) regenerates rather than overwrites.
        if not _store.put_if_absent(INDEX_KEY_PREFIX + invitation_id, digest):
            continue
        if _store.put_if_absent(INVITATION_KEY_PREFIX + digest, _encode(invitation)):
            return IssuedInvitation(
                token=token,
                invitation_id=invitation_id,
                run_id=str(run_id),
                node_id=str(node_id),
                expires_at=expires_at,
                issued_at=moment,
                request_version=version,
            )
        # The invitation record lost a race for a digest whose index we just
        # created; that index names nothing usable, so retry with a new token.
    raise InvitationStateConflict("could not allocate a unique invitation id")


def revoke_invitation(
    invitation_id: str,
    *,
    revoked_by: str,
    reason: str = REVOKE_REASON_EXPLICIT,
    at: datetime | None = None,
) -> InvitationRevocation:
    """Write the durable revocation marker for one invitation.

    Idempotent: the first revocation is authoritative, because a later caller
    must not be able to rewrite (and thereby un-expire by re-stamping) when
    the access ended.
    """
    if reason not in REVOKE_REASONS:
        raise ValueError(f"unknown revocation reason {reason!r}")
    if not revoked_by.strip():
        raise ValueError("revoked_by is required")
    moment = _require_aware(at, name="at") if at is not None else _now()
    record = _invitation_by_id(invitation_id)
    digest = _store.get(INDEX_KEY_PREFIX + record.invitation_id)
    if not isinstance(digest, str) or not digest:
        raise InvitationUnavailable("invitation is unavailable")
    marker = InvitationRevocation(
        invitation_id=record.invitation_id,
        revoked_at=moment,
        revoked_by=revoked_by,
        reason=reason,
    )
    key = REVOCATION_KEY_PREFIX + digest
    if _store.put_if_absent(key, _encode(marker)):
        return marker
    existing = _decode_revocation(_store.get(key))
    if existing is None:
        raise InvitationStateConflict("invitation revocation marker is unreadable")
    return existing


async def reissue_invitation(
    run_store: Any,
    invitation_id: str,
    *,
    issued_by: str,
    delivery_contact: str | None = None,
    ttl_seconds: int | None = None,
    at: datetime | None = None,
) -> IssuedInvitation:
    """Revoke `invitation_id` and mint a successor for the same recipient.

    The predecessor is revoked *first*: if issuance then fails (the interaction
    moved on, the store refused), the old token is already dead rather than
    briefly duplicated alongside its successor.

    Input validation happens before that first revocation. A typo in
    `ttl_seconds` is the caller's mistake, and a reissue that revoked the
    outstanding invitation and then refused to mint would have punished the
    recipient for it.
    """
    moment = _require_aware(at, name="at") if at is not None else _now()
    ttl = _bounded_ttl(ttl_seconds)
    contact = None if delivery_contact is None else _normalized_contact(delivery_contact)
    previous = _invitation_by_id(invitation_id)
    revoke_invitation(
        previous.invitation_id,
        revoked_by=issued_by,
        reason=REVOKE_REASON_REISSUED,
        at=moment,
    )
    return await issue_invitation(
        run_store,
        run_id=previous.run_id,
        node_id=previous.node_id,
        recipient=previous.recipient,
        issued_by=issued_by,
        delivery_contact=contact if delivery_contact is not None else previous.delivery_contact,
        ttl_seconds=ttl,
        at=moment,
    )


# --- Non-consuming inspection ---------------------------------------------


async def inspect_invitation(
    run_store: Any,
    token: str | None,
    *,
    recipient_bindings: Sequence[RecipientIdentity] = (),
    at: datetime | None = None,
) -> InvitationPreview:
    """Read-only preview. Never consumes, approves, revokes or regenerates.

    * ``recipient_bindings`` are the caller's own verified identities. They are
      used only to decide whether an already-spent invitation may report
      ``redeemed`` back to the identity that spent it (safe retry); omitting
      them yields ``pending``/``unavailable``, never a disclosure of someone
      else's redemption.
    * Anything unresolvable — expired, revoked, superseded, answered, unknown —
      reads ``unavailable``.
    """
    moment = _require_aware(at, name="at") if at is not None else _now()
    try:
        normalized = _normalize_token(token)
    except InvitationUnavailable:
        return InvitationPreview(status="unavailable")
    record = _decode_invitation(_store.get(INVITATION_KEY_PREFIX + _token_digest(normalized)))
    if record is None:
        return InvitationPreview(status="unavailable")
    if _dead(record, moment):
        # Expired, revoked, or a revocation row nobody can read: one answer.
        return InvitationPreview(status="unavailable")
    bindings = tuple(recipient_bindings)
    if bindings and not _matching_binding(record, bindings):
        # A forwarded link learns nothing a dead token would not tell it;
        # redemption makes the same refusal explicit.
        return InvitationPreview(status="unavailable")
    try:
        redemption = _redemption(record)
    except InvitationError:
        return InvitationPreview(status="unavailable")
    if redemption is not None:
        allowed = {binding.binding for binding in bindings}
        if redemption.recipient.binding in allowed:
            return InvitationPreview(
                status="redeemed",
                invitation_id=record.invitation_id,
                expires_at=record.expires_at,
            )
        return InvitationPreview(status="unavailable")
    try:
        _record, version = await _live_binding(run_store, record.run_id, record.node_id, at=moment)
    except InvitationUnavailable:
        return InvitationPreview(status="unavailable")
    if version != record.request_version:
        return InvitationPreview(status="unavailable")
    return InvitationPreview(
        status="pending",
        invitation_id=record.invitation_id,
        expires_at=record.expires_at,
    )


# --- Redemption ------------------------------------------------------------


def _matching_binding(
    invitation: InteractionInvitation,
    bindings: Sequence[RecipientIdentity],
) -> bool:
    return any(binding.binding == invitation.recipient.binding for binding in bindings)


def _retry(
    redemption: InvitationRedemptionRecord,
    invitation: InteractionInvitation,
    bindings: Sequence[RecipientIdentity],
) -> RedemptionResult:
    """Same verified recipient, same request version: hand back the receipt."""
    if not _matching_binding(invitation, bindings):
        raise InvitationReplayRefused("invitation was redeemed by another recipient")
    if redemption.recipient.binding != invitation.recipient.binding:
        raise InvitationReplayRefused("invitation was redeemed by another recipient")
    if redemption.request_version != invitation.request_version:
        raise InvitationReplayRefused("invitation was redeemed for another request version")
    return RedemptionResult(
        invitation_id=redemption.invitation_id,
        receipt_id=redemption.receipt_id,
        run_id=redemption.run_id,
        node_id=redemption.node_id,
        request_version=redemption.request_version,
        redeemed_at=redemption.redeemed_at,
        replayed=True,
    )


async def redeem_invitation(
    run_store: Any,
    *,
    token: str | None,
    recipient_bindings: Sequence[RecipientIdentity],
    at: datetime | None = None,
) -> RedemptionResult:
    """Spend `token` for one verified recipient. True exactly once per token.

    Order matters and is the security property:

    1. Resolve the invitation (unavailable for absent/corrupt).
    2. Require one of the caller's *verified* identity bindings to equal the
       invitation's recipient. Mismatch refuses here — before any write — so a
       forwarded link cannot spend, burn, or reuse the invitation.
    3. Revalidate the live canonical interaction and its request version.
    4. Refuse expired/revoked invitations and elapsed pause deadlines.
    5. Insert the single-use marker with `put_if_absent`. The winner returns a
       receipt; a loser re-reads the stored winner and is either an idempotent
       retry by the same recipient or a refused replay.

    The token is never echoed, logged, or persisted.
    """
    moment = _require_aware(at, name="at") if at is not None else _now()
    normalized = _normalize_token(token)
    digest = _token_digest(normalized)
    record = _decode_invitation(_store.get(INVITATION_KEY_PREFIX + digest))
    if record is None:
        raise InvitationUnavailable("invitation is unavailable")

    bindings = tuple(recipient_bindings)
    if not bindings or not _matching_binding(record, bindings):
        raise InvitationBindingMismatch("verified identity does not match the invitation recipient")

    if _revocation(record) is not None:
        raise InvitationUnavailable("invitation is unavailable")
    if _is_expired(record, moment):
        raise InvitationUnavailable("invitation is unavailable")

    existing = _redemption(record)
    if existing is not None:
        return _retry(existing, record, bindings)

    _live, version = await _live_binding(run_store, record.run_id, record.node_id, at=moment)
    if version != record.request_version:
        raise InvitationUnavailable("interaction request changed since the invitation was issued")

    marker = InvitationRedemptionRecord(
        invitation_id=record.invitation_id,
        run_id=record.run_id,
        node_id=record.node_id,
        node_run_id=record.node_run_id,
        request_version=record.request_version,
        recipient=record.recipient,
        redeemed_at=moment,
        receipt_id=secrets.token_urlsafe(16),
    )
    if not _store.put_if_absent(REDEMPTION_KEY_PREFIX + digest, _encode(marker)):
        winner = _decode_redemption(_store.get(REDEMPTION_KEY_PREFIX + digest))
        if winner is None:
            raise InvitationStateConflict("invitation redemption record is unreadable")
        return _retry(winner, record, bindings)
    return RedemptionResult(
        invitation_id=marker.invitation_id,
        receipt_id=marker.receipt_id,
        run_id=marker.run_id,
        node_id=marker.node_id,
        request_version=marker.request_version,
        redeemed_at=marker.redeemed_at,
        replayed=False,
    )


# --- Listing ---------------------------------------------------------------


def _view(record: InteractionInvitation, at: datetime) -> InvitationView:
    # An unreadable marker cannot make an invitation look outstanding: the
    # listing reports it as ended, which is the only safe reading (#2713).
    # Expiration is checked before revocation so ordinary TTL expiry is not
    # misreported as an explicit revocation (#2713).
    if _is_expired(record, at):
        status = "expired"
    elif _dead(record, at):
        status = "revoked"
    else:
        try:
            spent = _redemption(record) is not None
        except InvitationError:
            spent = True
        status = "redeemed" if spent else "pending"
    return InvitationView(
        invitation_id=record.invitation_id,
        run_id=record.run_id,
        node_id=record.node_id,
        workspace_id=record.workspace_id,
        project_id=record.project_id,
        recipient=record.recipient,
        delivery_contact=record.delivery_contact,
        status=status,
        issued_at=record.issued_at,
        expires_at=record.expires_at,
        issued_by=record.issued_by,
    )


def list_invitations(
    *,
    run_id: str | None = None,
    workspace_id: str | None = None,
    at: datetime | None = None,
) -> list[InvitationView]:
    """The admin listing: statuses and metadata, never tokens or digests.

    Newest-first. Callers narrow it to the scopes they are authorized for; the
    listing itself is not an authorization decision — `routes/hitl.py` requires
    answer authority over a specific Run before it forwards any of this.

    Known bound: this walks every key in the one invitation namespace. Rows are
    small and a Run-scoped listing is what ships, but retention for spent and
    expired rows is not this module's call to make (it belongs to the durable
    retention work the epic's management slice tracks), so the scan grows with
    lifetime issuance rather than with outstanding invitations.
    """
    moment = _require_aware(at, name="at") if at is not None else _now()
    views: list[InvitationView] = []
    for key in _store.iter_keys():
        if not key.startswith(INVITATION_KEY_PREFIX):
            continue
        record = _decode_invitation(_store.get(key))
        if record is None:
            continue
        if run_id is not None and record.run_id != run_id:
            continue
        if workspace_id is not None and record.workspace_id != workspace_id:
            continue
        views.append(_view(record, moment))
    views.sort(key=lambda view: view.issued_at, reverse=True)
    return views


def resolve_invitation(invitation_id: str) -> InteractionInvitation:
    """Public read of the bound interaction an invitation names.

    Used by the HTTP layer to authorize a revoke/reissue against the canonical
    Run before mutating invitation state. Raises `InvitationUnavailable`.
    """
    return _invitation_by_id(invitation_id)
