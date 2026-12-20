"""Types for the governed extension registry and its install lifecycle (#939).

Two layers of the M9-B epic share this vocabulary:

- **M9-B1 registry records (issue #952)**: immutable facts about *what was
  installed* — publisher identity pinned at first registration, package and
  manifest digests, signatures, catalog provenance, and the durable
  :class:`TrustEvidence` minted when a signature verified. Nothing in the
  record model can be rewritten by later catalog or publisher changes.
- **M9-B2 activation machine (issue #953)**: the governed install *state
  machine* — candidate packages inspected from manifest bytes alone, evaluated
  for compatibility and trust, held for explicit operator/organization
  authorization, and installed only through the host-supplied code loader.
  :mod:`maistro.extensions.service` owns its transitions.

B2's operator-asserted input to trust evaluation is :class:`TrustClaim`;
:class:`TrustEvidence` is the verification *output* the B1 store records. The
names are deliberately distinct: a claim is what the pipeline asserts before
verification, evidence is what the registry proves and persists.

Design constraints taken from the epic (#939) and the issue acceptance
criteria:

- Inspection and authorization never import or execute extension code. The
  only seam that can run extension code is the host-supplied
  ``ExtensionCodeLoader``, and the service touches it in exactly one place:
  the install phase, after authorization.
- The manifest an operator authorizes is the manifest that installs: parsed
  once from raw bytes, anchored by a SHA-256 digest, and re-verified whenever
  its permissions are displayed or its grant is frozen.
- Install records are keyed by (org, workspace, extension id, version) and
  immutable: every state change produces a new record via ``dataclasses.replace``
  plus an audited transition carrying actor, scope, version and reason.
- Two packages that share a semantic version but differ in digest are
  *different identities*; the registry refuses to let the second one silently
  masquerade as the first.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

# --------------------------------------------------------------------------
# M9-B1: registry record model (issue #952)
# --------------------------------------------------------------------------

#: The one digest algorithm install records use. Pinned by name so a record
#: can always state what its hex digests are digests *of*.
DIGEST_ALGORITHM = "sha256"


class ExtensionRegistryError(RuntimeError):
    """Base class for extension registry/install-record failures."""


class UnknownPublisher(ExtensionRegistryError):
    """An install names a publisher the registry has no identity record for."""


class PublisherKeyConflict(ExtensionRegistryError):
    """A publisher identity would be re-registered under a different key.

    A publisher's signing key is pinned at first registration. Re-registering
    the same publisher id under a different key is exactly the move a registry
    compromise would make, so it fails closed; key rotation is a lifecycle
    concern with its own auditable flow, not a silent overwrite.
    """


class PackageDigestMismatch(ExtensionRegistryError):
    """The bytes in hand do not digest to the identity's declared digest."""


class PackageSignatureInvalid(ExtensionRegistryError):
    """The signature does not verify against the registered publisher key."""


class ExtensionIdentityConflict(ExtensionRegistryError):
    """A package reuses an installed (name, version) under different bytes."""


def sha256_hex(data: bytes) -> str:
    """Hex sha256 of ``data`` — the digest form every record field uses."""
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class PublisherIdentity:
    """Who published an extension, pinned at first registration.

    ``signing_public_key`` is the raw Ed25519 public key, hex-encoded; it is
    the trust root install-time verification runs against.
    ``signing_key_fingerprint`` is the digest of that key, the short form
    records and operators compare.
    """

    publisher_id: str
    display_name: str
    signing_key_fingerprint: str
    signing_public_key: str
    registered_at: datetime


@dataclass(frozen=True)
class PackageIdentity:
    """The immutable identity of one installed extension version.

    A semantic version alone does not name a package: the same
    ``(extension_name, semantic_version)`` must always carry the same package
    and manifest digests. Anything else is a different identity, and the
    stores treat it as a conflict rather than a replacement.
    """

    extension_name: str
    semantic_version: str
    package_sha256: str
    manifest_sha256: str


@dataclass(frozen=True)
class ManifestSnapshot:
    """The exact manifest bytes an install was made from."""

    body: str
    sha256: str


def manifest_snapshot(body: str) -> ManifestSnapshot:
    """Snapshot manifest ``body``, digesting it at snapshot time."""
    return ManifestSnapshot(body=body, sha256=sha256_hex(body.encode()))


@dataclass(frozen=True)
class RegistryProvenance:
    """Where the installed package was discovered and fetched from.

    Recorded once, at install time: if the catalog later rewrites or deletes
    the entry, the record still says what the registry source claimed when the
    bytes were pulled.
    """

    catalog_url: str
    catalog_snapshot_sha256: str
    retrieved_at: datetime


@dataclass(frozen=True)
class TrustEvidence:
    """The durable result of signature/trust verification.

    Minted by the store when an install is recorded and stored with it. Reads
    never re-verify: the evidence is the audit trail of the check that already
    happened, so it stays queryable even when the signing key or catalog that
    produced it is long gone.
    """

    verified: bool
    verifier_key_fingerprint: str
    policy: str
    subject_sha256: str
    verified_at: datetime


@dataclass(frozen=True)
class InstallRequest:
    """Everything the caller supplies to record one install.

    ``package_bytes`` is passed to :meth:`record_install` separately (it is
    the bytes being verified, not record metadata). The signature is over
    :func:`canonical_install_payload` — the canonical identity string — made
    with the registered publisher's key.
    """

    identity: PackageIdentity
    publisher_id: str
    signature: str
    manifest_body: str
    provenance: RegistryProvenance


@dataclass(frozen=True)
class InstallRecord:
    """One immutable installed-version record, and the whole audit trail."""

    install_id: str
    identity: PackageIdentity
    publisher: PublisherIdentity
    signature: str
    manifest: ManifestSnapshot
    provenance: RegistryProvenance
    evidence: TrustEvidence
    installed_at: datetime


def canonical_install_payload(identity: PackageIdentity) -> bytes:
    """The exact bytes a publisher signs for one package identity.

    Version-tagged and newline-delimited so fields cannot run together and an
    old signature can never be replayed as a new format.
    """
    return "\n".join(
        (
            "maistro-extension-install:v1",
            identity.extension_name,
            identity.semantic_version,
            identity.package_sha256,
            identity.manifest_sha256,
        )
    ).encode()


def identity_key(identity: PackageIdentity) -> tuple[str, str, str, str]:
    """Hashable key for the full installed-version identity."""
    return (
        identity.extension_name,
        identity.semantic_version,
        identity.package_sha256,
        identity.manifest_sha256,
    )


def _payload_object(record: InstallRecord) -> dict[str, Any]:
    """JSON-safe dict of one record, with datetimes as ISO-8601 strings."""
    payload = asdict(record)
    payload["publisher"]["registered_at"] = record.publisher.registered_at.isoformat()
    payload["provenance"]["retrieved_at"] = record.provenance.retrieved_at.isoformat()
    payload["evidence"]["verified_at"] = record.evidence.verified_at.isoformat()
    payload["installed_at"] = record.installed_at.isoformat()
    return payload


def _datetime_value(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def record_to_json(record: InstallRecord) -> str:
    """Serialize one install record for the durable payload column."""
    return json.dumps(_payload_object(record), sort_keys=True)


def publisher_to_json(publisher: PublisherIdentity) -> str:
    """Serialize a publisher identity for the durable payload column."""
    payload = asdict(publisher)
    payload["registered_at"] = publisher.registered_at.isoformat()
    return json.dumps(payload, sort_keys=True)


def publisher_from_json(raw: str) -> PublisherIdentity:
    """Rebuild a publisher identity from its durable payload."""
    payload = json.loads(raw)
    payload["registered_at"] = _datetime_value(payload["registered_at"])
    return PublisherIdentity(**payload)


def record_from_json(raw: str) -> InstallRecord:
    """Rebuild a record from its durable payload.

    Datetimes are restored timezone-aware (naive values are read as UTC), so
    a record round-trips equal to what was written.
    """

    def build(value: dict[str, Any], cls: type) -> Any:
        fields = dict(value)
        if cls is PublisherIdentity:
            fields["registered_at"] = _datetime_value(fields["registered_at"])
        elif cls is RegistryProvenance:
            fields["retrieved_at"] = _datetime_value(fields["retrieved_at"])
        elif cls is TrustEvidence:
            fields["verified_at"] = _datetime_value(fields["verified_at"])
        return cls(**fields)

    payload = json.loads(raw)
    return InstallRecord(
        install_id=str(payload["install_id"]),
        identity=PackageIdentity(**payload["identity"]),
        publisher=build(payload["publisher"], PublisherIdentity),
        signature=str(payload["signature"]),
        manifest=ManifestSnapshot(**payload["manifest"]),
        provenance=build(payload["provenance"], RegistryProvenance),
        evidence=build(payload["evidence"], TrustEvidence),
        installed_at=_datetime_value(payload["installed_at"]),
    )


# --------------------------------------------------------------------------
# M9-B2: activation state machine (issue #953)
# --------------------------------------------------------------------------


class ExtensionState(StrEnum):
    """Durable states of one extension install record.

    The happy path is ``INSPECTING -> AWAITING_AUTHORIZATION -> AUTHORIZED ->
    INSTALLING -> ACTIVE``. ``DENIED``, ``REJECTED`` and ``ABANDONED`` are the
    fail-closed terminals: none of them can reach ``ACTIVE`` without a fresh
    inspection, so a denied or abandoned request never leaves an active
    extension behind. ``FAILED`` is the recoverable post-authorization state —
    the grant stands, the artifact bound at inspection may be presented again.

    The post-install lifecycle (#954, M9-B3) adds three states. ``DISABLED``
    is an operator suspension: the scope's active pointer is cleared, so new
    use stops immediately, while the record keeps its grant and evidence for
    history; resume re-enters ``INSTALLING`` so restored code crosses the
    loader seam again. ``SUPERSEDED`` retires a version that a newer one
    replaced while keeping it rollback-eligible; rollback also re-enters
    ``INSTALLING``. ``REMOVED`` uninstalls: terminal for the record's
    authority, but the record and its trail stay queryable — removal is
    evidence-preserving by design.

    ``REVOKED`` (#3140, ADR-121926-b398) is emergency revocation: terminal
    for execution authority, and the one lifecycle outcome that overrides
    every pin — the operator pin on the record and the Run bindings holding
    the version in place for active Runs. A revoked record is never
    resumable or rollback-eligible, and a Run holding a binding to it is
    refused on resolution rather than silently re-bound to another version.
    The record and its trail stay queryable; eventual ``REMOVED`` still
    runs the host janitor, so owned resources are cleaned without the
    emergency having to wait on it.
    """

    INSPECTING = "inspecting"
    AWAITING_AUTHORIZATION = "awaiting_authorization"
    AUTHORIZED = "authorized"
    INSTALLING = "installing"
    ACTIVE = "active"
    DISABLED = "disabled"
    SUPERSEDED = "superseded"
    REMOVED = "removed"
    REVOKED = "revoked"
    DENIED = "denied"
    REJECTED = "rejected"
    ABANDONED = "abandoned"
    FAILED = "failed"


#: The legal transition table. Every state is named here so an unfamiliar
#: edge fails loudly at lookup instead of silently widening the machine.
#: The ACTIVE/DISABLED/SUPERSEDED edges are #954's post-install lifecycle:
#: resume and rollback deliberately re-enter ``INSTALLING`` rather than
#: jumping to ``ACTIVE``, so restored extension code crosses the host loader
#: — the only code-execution seam — every single time.
TRANSITIONS: dict[ExtensionState, frozenset[ExtensionState]] = {
    ExtensionState.INSPECTING: frozenset(
        {ExtensionState.AWAITING_AUTHORIZATION, ExtensionState.REJECTED}
    ),
    ExtensionState.AWAITING_AUTHORIZATION: frozenset(
        {
            ExtensionState.AUTHORIZED,
            ExtensionState.DENIED,
            ExtensionState.ABANDONED,
        }
    ),
    # An authorized install may be withdrawn before it ever runs; a failed
    # activation is retried with the same bound artifact (re-entering
    # INSTALLING is the recovery path, not a new authority grant) or removed.
    # REVOKED is reachable from every live state (#3140): emergency
    # revocation is the one move that overrides pins, so no live state is
    # protected from it. INSTALLING is included for crash honesty — the
    # extension lock serializes revoke against a running activation, so the
    # edge is only ever taken for a record a restart left mid-activation.
    ExtensionState.AUTHORIZED: frozenset(
        {ExtensionState.INSTALLING, ExtensionState.REMOVED, ExtensionState.REVOKED}
    ),
    ExtensionState.INSTALLING: frozenset(
        {ExtensionState.ACTIVE, ExtensionState.FAILED, ExtensionState.REVOKED}
    ),
    ExtensionState.FAILED: frozenset(
        {ExtensionState.INSTALLING, ExtensionState.REMOVED, ExtensionState.REVOKED}
    ),
    # The post-install lifecycle. DISABLED suspends new use immediately;
    # SUPERSEDED retires a replaced version while keeping it rollback-eligible;
    # both come back only through INSTALLING (loader seam) or leave via
    # REMOVED. REMOVED is terminal. REVOKED is terminal for authority and
    # leaves only through the eventual, janitor-running REMOVED.
    ExtensionState.ACTIVE: frozenset(
        {
            ExtensionState.DISABLED,
            ExtensionState.SUPERSEDED,
            ExtensionState.REMOVED,
            ExtensionState.REVOKED,
        }
    ),
    ExtensionState.DISABLED: frozenset(
        {ExtensionState.INSTALLING, ExtensionState.REMOVED, ExtensionState.REVOKED}
    ),
    ExtensionState.SUPERSEDED: frozenset(
        {ExtensionState.INSTALLING, ExtensionState.REMOVED, ExtensionState.REVOKED}
    ),
    ExtensionState.REMOVED: frozenset(),
    ExtensionState.REVOKED: frozenset({ExtensionState.REMOVED}),
    ExtensionState.DENIED: frozenset(),
    ExtensionState.REJECTED: frozenset(),
    ExtensionState.ABANDONED: frozenset(),
}

#: States that can never reach ``ACTIVE`` without a brand-new inspection.
#: ``REMOVED`` belongs here: an uninstalled record's authorization does not
#: survive removal, so reuse requires a fresh inspect → authorize → install
#: cycle. ``REVOKED`` belongs here for the same reason, more strongly — a
#: revoked version's authority is void, never suspended. ``DISABLED`` and
#: ``SUPERSEDED`` deliberately do *not* belong — resume and rollback are
#: governed returns of already-authorized versions.
TERMINAL_STATES: frozenset[ExtensionState] = frozenset(
    {
        ExtensionState.DENIED,
        ExtensionState.REJECTED,
        ExtensionState.ABANDONED,
        ExtensionState.REMOVED,
        ExtensionState.REVOKED,
    }
)

#: States a live (not yet removed, not decided-against) install record can sit
#: in. ``remove`` operates on exactly these; the terminal refusal states and
#: the pre-decision states have their own exits (deny/abandon) and never held
#: anything to uninstall. ``REVOKED`` is removable so an eventual uninstall
#: can run the janitor after the emergency.
REMOVABLE_STATES: frozenset[ExtensionState] = frozenset(
    {
        ExtensionState.AUTHORIZED,
        ExtensionState.FAILED,
        ExtensionState.ACTIVE,
        ExtensionState.DISABLED,
        ExtensionState.SUPERSEDED,
        ExtensionState.REVOKED,
    }
)

#: The states in which a record still *holds* authority — the ones that count
#: as a live dependent when another extension's version is being uninstalled,
#: and the only states a Run binding can resolve. ``REVOKED`` is removable but
#: holds nothing: a revoked dependent no longer requires anything.
LIVE_STATES: frozenset[ExtensionState] = frozenset(REMOVABLE_STATES) - {ExtensionState.REVOKED}


class ExtensionLifecycleError(Exception):
    """Base class for governed-install failures surfaced to callers."""


class ManifestRejected(ExtensionLifecycleError):
    """The manifest bytes are not a valid manifest for this platform.

    Raised only from parsing — a manifest that cannot be parsed has no
    extension identity to key an install record with, so it is refused at the
    door rather than recorded.
    """


class InspectionConflict(ExtensionLifecycleError):
    """An inspection contradicts the record already open for its key.

    Same (scope, extension, version) with different manifest or artifact bytes
    means the candidate changed under an open authorization request; the
    service refuses to fork a second authorization track for one version.
    """


class InvalidTransition(ExtensionLifecycleError):
    """A lifecycle operation was attempted from a state that forbids it."""


class UnknownInstall(ExtensionLifecycleError):
    """No install record exists for the given id *in the given scope*.

    Deliberately one error for a missing id and a foreign-scope id, so
    probing another scope's install ids discloses nothing.
    """


class ArtifactMismatch(ExtensionLifecycleError):
    """The artifact bytes presented at install differ from the inspected ones.

    No transition is recorded: the record keeps its state, because a payload
    that fails the digest check never happened to the machine.
    """


class ExtensionPinned(ExtensionLifecycleError):
    """A lifecycle change is refused because the extension is pinned.

    A pin holds one version as the scope's active identity: activation of a
    different version, or a rollback away from the pinned version, is not a
    silent operation. The pin must be lifted explicitly first, and both the
    lift and the follow-up move land on the audit trail.
    """


class RollbackRefused(ExtensionLifecycleError):
    """A rollback was refused before the current state was touched.

    Raised when the rollback target's frozen grant declares authority the
    current active grant does not hold, or when the target's manifest no
    longer evaluates compatible with this platform. Either way the currently
    active version is left exactly as it was: rollback either succeeds with
    proven-compatible state or fails before corrupting it.
    """


class ExtensionRevoked(ExtensionLifecycleError):
    """A Run binding names a version that has been revoked (#3140).

    Revocation overrides every pin, so a binding to a revoked version is a
    stale handle: resolving it is refused, never silently re-bound to another
    version. The Run owner decides what happens next — fail, or explicitly
    release the binding and admit again under the current active version.
    """


class RemovalBlocked(ExtensionLifecycleError):
    """Uninstall refused: saved definitions or active Runs still require the
    record (#3140, SPEC-121926-0ee9 AC-4).

    Carries the exact dependents on :attr:`dependents` so an operator can act
    on each one — remove or revoke the dependent extension, or let the bound
    Runs finish — before retrying. The record is untouched.
    """

    def __init__(self, message: str, *, dependents: ExtensionDependents) -> None:
        super().__init__(message)
        self.dependents = dependents


@dataclass(frozen=True)
class ExtensionScope:
    """Where an extension install lives.

    ``org_id`` is the authorization authority (the operator/organization that
    decides); ``workspace_id`` optionally narrows the install to one canonical
    Workspace. Blank ``org_id`` is refused — an install nobody is the
    authority for must not be recordable.
    """

    org_id: str
    workspace_id: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.org_id, str) or not self.org_id.strip():
            raise ValueError("org_id is required: an install must name its authorizing scope")

    @property
    def describe(self) -> str:
        """Human-readable scope for audit lines and failure reasons."""
        if self.workspace_id:
            return f"org:{self.org_id}/workspace:{self.workspace_id}"
        return f"org:{self.org_id}"


@dataclass(frozen=True)
class ExtensionEntryPoint:
    """A *declared* entry point. Inspection records names; it never resolves
    modules — resolving/importing happens only inside the host loader, during
    install, after authorization."""

    name: str
    module: str
    attribute: str


@dataclass(frozen=True)
class ExtensionDependency:
    """A declared dependency on another extension, with a version range.

    ``range_spec`` is one of: an exact semver (``1.2.3``), a caret range
    (``^1.2.0`` — same major, at or above the floor), or ``*`` (any installed
    version). Anything else fails compatibility closed.
    """

    extension_id: str
    range_spec: str


#: Surfaces a manifest ``ui`` widget or view may require. Closed on purpose —
#: a declared surface nothing renders is an honest refusal, not a guessing
#: game. The first-party module registry hosts representations on the same
#: vocabulary (``services.module_registry.HOSTS``), and tests pin the two
#: sides equal so neither can drift from the hosting contract (#2551).
WIDGET_HOST_SURFACES: tuple[str, ...] = ("home", "project", "inspector", "dialog", "editor")


@dataclass(frozen=True)
class ManifestWidget:
    """A widget a package's manifest declares: what it is and where it may
    render.

    Inspection is the only authority here: a widget is data derived from the
    manifest bytes, never a constructor the host runs. The host's widget
    registry admits these as registrations once the package actually mounts.
    """

    id: str
    host: str
    title: str


@dataclass(frozen=True)
class ManifestView:
    """A view a package's manifest declares: a whole surface (not a widget)
    requiring one host surface."""

    id: str
    host: str
    title: str


@dataclass(frozen=True)
class ManifestUi:
    """The ``ui`` contribution of one manifest: declared widgets, declared
    views, each naming the host surface it requires.

    Like every manifest field this is inspectable without importing package
    code — it rides the same bytes-only pipeline, and the snapshot digest
    anchors whatever an operator was shown.
    """

    widgets: tuple[ManifestWidget, ...]
    views: tuple[ManifestView, ...]


@dataclass(frozen=True)
class ExtensionManifest:
    """The immutable snapshot of one inspected extension manifest.

    ``raw`` is the exact bytes the operator's decision will be about and
    ``source_sha256`` anchors them; :func:`maistro.extensions.manifest.
    assert_snapshot_intact` re-verifies the pair so displayed permissions can
    never drift from what was inspected.
    """

    manifest_version: int
    extension_id: str
    name: str
    version: str
    publisher: str
    api_version: str
    permissions: tuple[str, ...]
    entry_points: tuple[ExtensionEntryPoint, ...]
    dependencies: tuple[ExtensionDependency, ...]
    artifact_sha256: str
    artifact_size: int
    source_sha256: str
    raw: bytes = field(repr=False, compare=False)
    #: The optional ``ui`` contribution (widgets, views, required host
    #: surfaces), when the manifest declares one. Data derived from the same
    #: inspected bytes — the host populates its widget registry from this,
    #: before any layout renders (#2861).
    ui: ManifestUi | None = None


@dataclass(frozen=True)
class ExtensionPackage:
    """A candidate extension: manifest bytes plus the payload artifact."""

    manifest_bytes: bytes
    payload: bytes


@dataclass(frozen=True)
class TrustClaim:
    """Publisher/package evidence consumed by the trust evaluation.

    Until the B1 signing substrate (#952) lands, this evidence is asserted by
    the operator pipeline that fetched the package; the evaluation still fails
    closed on absence, publisher mismatch, or a policy that requires
    signatures none were presented for.
    """

    publisher_id: str
    signature_present: bool = False
    signer_key_id: str | None = None
    package_sha256: str = ""


@dataclass(frozen=True)
class ExtensionInstallRecord:
    """One governed install: identity, immutable manifest snapshot, state."""

    install_id: str
    org_id: str
    workspace_id: str
    extension_id: str
    version: str
    manifest: ExtensionManifest
    state: ExtensionState
    #: Permissions exactly as the immutable snapshot declares them. Display
    #: goes through the snapshot check, never through a mutable copy.
    requested_permissions: tuple[str, ...]
    #: Frozen at authorization to the snapshot's requested set. Retries and
    #: re-installs cannot widen it; #954's upgrade flow re-authorizes instead.
    granted_permissions: tuple[str, ...] = ()
    #: Permissions the authority delta flags as new against the scope baseline
    #: (already-active grants for this extension plus platform pre-approvals).
    authority_delta: tuple[str, ...] = ()
    artifact_sha256: str | None = None
    #: The trust evidence that admitted this record at inspection. Kept on the
    #: record (not shared service-wide) so authorization re-evaluates trust
    #: against exactly the claim that passed inspection for this publisher.
    trust_evidence: TrustClaim | None = None
    #: The full SHA-256 ``decision_digest`` of the effective-authority decision
    #: that froze the grant (or produced the denial) — the durable join key
    #: audit trails reference, re-derivable from the recorded policy inputs.
    decision_digest: str | None = None
    failure_reason: str | None = None
    requested_by: str = ""
    authorized_by: str | None = None
    installed_by: str | None = None
    install_attempts: int = 0
    #: Set by the #954 pin operation on the ACTIVE record it holds in place.
    #: At most one record per (scope, extension_id) carries ``pinned`` — the
    #: active one — so "which version is pinned" is readable off the records
    #: themselves and removal clears it with the record.
    pinned: bool = False
    pinned_by: str | None = None
    pinned_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    #: Decision deadline for the AWAITING_AUTHORIZATION state. Expired
    #: requests become ABANDONED — lazily on touch and via the sweep.
    expires_at: datetime | None = None


@dataclass(frozen=True)
class ExtensionTransition:
    """One audited lifecycle transition (canonical evidence, #939/#953)."""

    seq: int
    at: datetime
    install_id: str
    org_id: str
    workspace_id: str
    extension_id: str
    version: str
    actor: str
    from_state: ExtensionState
    to_state: ExtensionState
    reason: str


# --------------------------------------------------------------------------
# Pinned Runs: admission-time bindings, dependents (#3140, ADR-121926-b398)
# --------------------------------------------------------------------------


def binding_identity(scope: ExtensionScope, extension_id: str, run_id: str, install_id: str) -> str:
    """The scoped binding identity of one Run's selection of one version.

    Derived, not minted: the same admission (scope, extension, run, install)
    always names the same identity, so a resumed Run re-derives the key its
    completed writes already carry instead of receiving a fresh one — the
    mechanism behind "never mint a new idempotency key to bypass an unknown
    outcome". Version-tagged and newline-delimited like the install payload
    so fields cannot run together and an old binding can never alias a new
    format.
    """
    return sha256_hex(
        "\n".join(
            (
                "maistro-extension-binding:v1",
                scope.org_id,
                scope.workspace_id,
                extension_id,
                run_id,
                install_id,
            )
        ).encode()
    )


@dataclass(frozen=True)
class RunExtensionBinding:
    """One Run's admission-time selection of one extension version.

    Bound before first use and preserved on resume: the Run keeps resolving
    exactly this package digest, contract version and binding identity while
    the version is ACTIVE or SUPERSEDED, so an upgrade switches only *new*
    admissions. ``voided_at`` is set by emergency revocation, the one event
    that overrides the pin; ``released_at`` by the Run owner once the Run no
    longer needs the version (completion, cancellation), which is what stops
    it counting as an active dependent at uninstall time.
    """

    org_id: str
    workspace_id: str
    extension_id: str
    run_id: str
    install_id: str
    version: str
    #: The verified package digest the Run must keep using.
    artifact_sha256: str
    #: The manifest's declared contract (``api_version``).
    contract_version: str
    #: The scoped binding identity — see :func:`binding_identity`.
    binding_id: str
    bound_at: datetime
    released_at: datetime | None = None
    voided_at: datetime | None = None

    @property
    def scope(self) -> ExtensionScope:
        return ExtensionScope(org_id=self.org_id, workspace_id=self.workspace_id)

    @property
    def live(self) -> bool:
        """Still holding the version: neither released nor voided."""
        return self.released_at is None and self.voided_at is None

    @property
    def voided(self) -> bool:
        return self.voided_at is not None


def _binding_sort_key(binding: RunExtensionBinding) -> tuple[datetime, str]:
    return (binding.bound_at, binding.run_id)


@dataclass(frozen=True)
class ExtensionDependents:
    """Exactly which saved definitions and active Runs require a record.

    ``saved`` holds the live install records of *other* extensions whose
    immutable manifest declares a dependency on this extension that this
    record's version satisfies; ``active_runs`` holds the live Run bindings
    to this exact record. :meth:`describe` renders the list an operator acts
    on — one entry per dependent, nothing elided, nothing aggregated.
    """

    install_id: str
    extension_id: str
    version: str
    saved: tuple[ExtensionInstallRecord, ...] = ()
    active_runs: tuple[RunExtensionBinding, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.saved and not self.active_runs

    def _requiring_range(self, dependent: ExtensionInstallRecord) -> str:
        for dependency in dependent.manifest.dependencies:
            if dependency.extension_id == self.extension_id:
                return dependency.range_spec
        return "*"  # unreachable: a record is only listed when a range matched

    def describe(self) -> str:
        """Every dependent, named exactly, in a stable order."""
        lines = [
            f"{record.extension_id} {record.version} (install {record.install_id}) "
            f"requires {self.extension_id} {self._requiring_range(record)}"
            for record in self.saved
        ]
        lines.extend(
            f"run {binding.run_id} is bound to {self.extension_id} {self.version} "
            f"(install {binding.install_id})"
            for binding in self.active_runs
        )
        return "; ".join(lines)
