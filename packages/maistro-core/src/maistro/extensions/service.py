"""The governed extension lifecycle: inspect → authorize → install (#953, M9-B2)
and the post-install lifecycle — pin, upgrade, rollback, disable, remove
(#954, M9-B3).

One service owns every transition. The contract, in order:

1. ``inspect`` parses the manifest bytes, verifies the payload against the
   manifest's own artifact claim, resolves compatibility and trust, computes
   the authority delta, and parks the candidate in
   ``AWAITING_AUTHORIZATION``. No extension code is imported or executed at
   any point — the loader is structurally unreachable from this phase.
2. ``authorize`` applies an explicit operator/organization decision. Denial
   (or expiry) is terminal and leaves nothing active; approval freezes the
   granted permission set to exactly what the immutable snapshot declares.
   When the deployment supplies :class:`ExtensionAuthorityInputs` (#969),
   the freeze is instead the effective authority — the intersection of
   manifest, publisher trust, host policy, caller delegation and Workspace
   policy — and an empty intersection denies despite operator approval.
3. ``install`` re-verifies the presented payload against the digest bound at
   inspection, runs the host loader — the only code-execution seam, reachable
   only after authorization — and swaps the scope's active pointer once, after
   every check has passed. Failure is recorded truthfully (``FAILED`` with the
   reason) and the same bound artifact can be presented again to recover.
   Retries never duplicate install records and never widen the grant. Task
   cancellation during the loader is recorded as ``FAILED`` before propagating
   cancellation; it does not strand the record in ``INSTALLING``.
4. The post-install lifecycle (#954) operates on live records without ever
   re-granting authority by side door:

   - ``pin`` holds the active version in place; activation of any other
     version is refused until the pin is lifted, so no update moves a pinned
     extension silently.
   - ``resume`` returns a disabled record to service by re-running the loader
     with the same bound artifact — restored code crosses the code-execution
     seam, it does not resurrect by decree.
   - ``rollback`` returns a superseded version to service through the same
     loader seam, and only when its frozen grant declares no authority the
     current active grant does not hold and its manifest still evaluates
     compatible. Otherwise it refuses before touching the current state.
   - ``disable`` clears the active pointer immediately — new use stops
     structurally, because the resolution seam returns nothing — and keeps
     every record and transition queryable.
   - ``remove`` runs the host's owned-resource janitor *before* any
     transition (a janitor failure leaves the record untouched), then makes
     the record ``REMOVED`` — terminal for authority, preserved as evidence.
     It is refused, naming every one of them, while saved definitions (other
     extensions whose manifest declares a dependency this version satisfies)
     or active Run bindings still require the record (#3140).

   The pinned-Run upgrade model (#3140, ADR-121926-b398) rides on the same
   machine without a second authority:

   - ``preview_upgrade`` shows the permission and schema deltas of a candidate
     against the active version from manifest bytes alone, before staging.
   - ``bind_run`` binds a Run's admission to the active record — verified
     package digest, contract version and a derived binding identity — and
     ``resolve_run`` returns exactly that selection on resume, while the
     version is ACTIVE or SUPERSEDED. An upgrade therefore switches only
     *new* admissions; a paused Run is never silently upgraded, and a Run
     that is already bound is returned its existing binding, never a second
     one (no fresh idempotency key).
   - ``revoke`` is emergency revocation: the one transition that overrides
     every pin — it voids the Run bindings holding the version, clears the
     operator pin, and is never refused by dependents. A revoked version is
     terminal for authority; a binding to it is a stale handle that
     ``resolve_run`` rejects.

   A version displaced by a newer activation becomes ``SUPERSEDED``: out of
   service, but rollback-eligible with its original grant frozen — and still
   resolvable by the Runs bound to it.

Extension modules: :mod:`maistro.extensions.policy` (organization/Workspace
policy, pinning and audit, #971) and :mod:`maistro.extensions.tenancy`
(tenant-scoped runtime state, #971) compose with this machine: inspection,
authorization and activation each consult the policy engine, and the
authorization/activation critical sections hold the engine's per-org
enforcement window so a pin change can never split check from act.

Every transition is appended to the store's audit trail with actor, org /
workspace scope, extension id and version, and a reason. Pin and unpin do not
change state, but they are lifecycle decisions, so they land on the same
trail as state-shaped events.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from maistro.extensions.attribution import (
    attribution_from_governed_install,
    log_fields_suffix,
)
from maistro.extensions.authority import AuthorityBaseline, compute_authority_delta
from maistro.extensions.compatibility import (
    CompatibilityPolicy,
    evaluate_compatibility,
    range_satisfied,
)
from maistro.extensions.effective_authority import (
    ExtensionAuthorityInputs,
    compute_effective_authority,
    resolve_publisher_trust,
)
from maistro.extensions.manifest import (
    assert_snapshot_intact,
    inspect_manifest,
    sha256_hex,
    verify_package_payload,
)
from maistro.extensions.policy import ExtensionCandidate, ExtensionPolicyEngine, PolicyDecision
from maistro.extensions.store import ExtensionStore
from maistro.extensions.tenancy import ScopeBoundExtensionState, TenantScopedExtensionState
from maistro.extensions.trust import TrustPolicy, evaluate_trust
from maistro.extensions.types import (
    LIVE_STATES,
    REMOVABLE_STATES,
    TERMINAL_STATES,
    TRANSITIONS,
    ArtifactMismatch,
    ExtensionDependents,
    ExtensionInstallRecord,
    ExtensionLifecycleError,
    ExtensionManifest,
    ExtensionPackage,
    ExtensionPinned,
    ExtensionRevoked,
    ExtensionScope,
    ExtensionState,
    ExtensionTransition,
    InspectionConflict,
    InvalidTransition,
    RemovalBlocked,
    RollbackRefused,
    RunExtensionBinding,
    TrustClaim,
    UnknownInstall,
    binding_identity,
)
from maistro.extensions.upgrade import UpgradePreview, preview_upgrade

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _drop_pin(record: ExtensionInstallRecord) -> ExtensionInstallRecord:
    """Clear the operator pin on a record leaving live service (#954/#3140).

    Removal clears it with the record; revocation overrides it — either way no
    ghost pin outlives the version it held.
    """
    return replace(record, pinned=False, pinned_by=None, pinned_at=None)


def _overridden_pins_detail(record: ExtensionInstallRecord, held: list[RunExtensionBinding]) -> str:
    """The trail suffix naming every pin a revocation overrode."""
    overridden: list[str] = []
    if record.pinned:
        overridden.append("operator pin overridden")
    if held:
        overridden.append(
            f"{len(held)} run binding(s) overridden: "
            + ", ".join(binding.run_id for binding in held)
        )
    return f"; {'; '.join(overridden)}" if overridden else ""


class ExtensionPolicyViolation(ExtensionLifecycleError):
    """Extension policy refused an activation; nothing was activated.

    Raised at the install boundary while the record keeps its AUTHORIZED
    state: the operator's approval stands, but the current
    organization/Workspace policy (deny-list, pin, enablement, ceiling)
    refuses to let the artifact activate. The decision itself is on the
    policy audit trail; re-deciding under the current policy — or changing
    the policy — is the way forward.
    """


#: States whose records must carry the reason on the record itself, so the
#: durable answer to "why is this not active" survives next to the state.
_FAILURE_STATES = frozenset(
    {
        ExtensionState.REJECTED,
        ExtensionState.DENIED,
        ExtensionState.ABANDONED,
        ExtensionState.FAILED,
    }
)


class LoadedExtension:
    """What a host loader produced for an activated install.

    A plain class rather than a frozen dataclass on purpose: hosts subclass or
    replace it with richer runtime handles; the service only reads the
    identity fields to verify the loader loaded *this* extension.
    """

    def __init__(self, extension_id: str, version: str) -> None:
        self.extension_id = extension_id
        self.version = version


class ExtensionCodeLoader(Protocol):
    """Host-implemented seam for the only code-execution step.

    The service calls :meth:`load` in exactly one place — the install phase,
    after authorization — and never during inspection or authorization.
    """

    async def load(self, record: ExtensionInstallRecord, payload: bytes) -> LoadedExtension: ...


class LoaderNotWiredError(ExtensionLifecycleError):
    """The host did not wire any activation loader — the only code-execution seam.

    Raised by :class:`UnwiredExtensionLoader`, which is the fail-closed default
    installed when a deployment has no activation substrate. The service records
    the install as ``FAILED`` and wraps this error as its cause inside an
    :class:`~maistro.extensions.types.ExtensionLifecycleError` on the call site,
    but callers that inspect the inner exception will see this typed marker
    instead of a generic ``NotImplementedError``.

    A platform that cannot activate extensions must say so at the activation
    step, never improvise an import at authorization time.
    """


class UnwiredExtensionLoader(ExtensionCodeLoader):
    """Fail-closed default loader for deployments without an activation substrate.

    Installing through it always fails, after the record has truthfully moved
    to ``FAILED``: a platform that cannot activate extensions must say so at
    the activation step, not improvise an import at authorization time.
    """

    async def load(self, record: ExtensionInstallRecord, payload: bytes) -> LoadedExtension:
        raise LoaderNotWiredError(
            f"no activation loader is wired for {record.extension_id} "
            f"{record.version}; extension code cannot run without one"
        )


class OwnedResourceJanitor(Protocol):
    """Host-implemented cleanup policy for resources an extension owns (#954).

    Removal consults the janitor *before* the record leaves its live state:
    a janitor that raises aborts the removal with the record untouched, so a
    half-removed extension cannot exist. What the janitor cleaned is recorded
    on the removal transition; the install record itself — manifest snapshot,
    digest, grant, trust evidence, transition trail — is never deleted.
    """

    async def purge(self, record: ExtensionInstallRecord) -> tuple[str, ...]:
        """Purge the record's owned resources; return their identifiers."""
        ...


class RetainAllJanitor:
    """The default cleanup policy: preserve everything.

    The epic requires removal to preserve historical evidence, so retaining
    every owned resource is the policy until a deployment explicitly opts
    into purging something.
    """

    async def purge(self, record: ExtensionInstallRecord) -> tuple[str, ...]:
        return ()


#: The live states each activation entry point accepts, keyed by the verb the
#: audit reasons use. ``installed`` covers first install and the FAILED retry
#: recovery path — where the rollback gates are re-proven against the
#: currently active version first (:meth:`_reactivation_gates`); ``resumed``
#: brings a disabled record back; ``rolled back`` restores a superseded one.
#: Each return path re-crosses the loader seam.
_ACTIVATION_SOURCES: dict[str, frozenset[ExtensionState]] = {
    "installed": frozenset({ExtensionState.AUTHORIZED, ExtensionState.FAILED}),
    "resumed": frozenset({ExtensionState.DISABLED}),
    "rolled back": frozenset({ExtensionState.SUPERSEDED}),
}


class ExtensionInstallService:
    """Governed extension installation: inspect → authorize → install."""

    def __init__(
        self,
        store: ExtensionStore,
        *,
        loader: ExtensionCodeLoader,
        trust_policy: TrustPolicy | None = None,
        platform_api_version: str = "1.0.0",
        pre_approved_permissions: frozenset[str] = frozenset(),
        authorization_ttl: timedelta = timedelta(minutes=15),
        authority_inputs: ExtensionAuthorityInputs | None = None,
        janitor: OwnedResourceJanitor | None = None,
        clock: Callable[[], datetime] = _utc_now,
        install_id_factory: Callable[[], str] | None = None,
        policy_engine: ExtensionPolicyEngine | None = None,
        runtime_state: TenantScopedExtensionState | None = None,
    ) -> None:
        self._store = store
        self._loader = loader
        self._trust_policy = trust_policy or TrustPolicy()
        self._platform_api_version = platform_api_version
        self._pre_approved = pre_approved_permissions
        self._ttl = authorization_ttl
        self._authority_inputs = authority_inputs
        self._janitor = janitor or RetainAllJanitor()
        self._clock = clock
        self._install_id_factory = install_id_factory or (lambda: uuid.uuid4().hex)
        self._policy = policy_engine
        self._runtime = runtime_state if runtime_state is not None else TenantScopedExtensionState()
        self._locks: dict[str, asyncio.Lock] = {}
        self._extension_locks: dict[tuple[str, str, str], asyncio.Lock] = {}

    @property
    def store(self) -> ExtensionStore:
        """The canonical lifecycle store this service was built over.

        Read-only by design: composition roots that need to share the store
        (e.g. the health projection facade) must take it from the service,
        never hold a second reference that could drift from it.
        """
        return self._store

    # -- reads ------------------------------------------------------------

    async def get(self, install_id: str, *, scope: ExtensionScope) -> ExtensionInstallRecord:
        """Return one install record, refusing ids outside ``scope``."""
        return await self._require(install_id, scope)

    async def active(
        self, scope: ExtensionScope, extension_id: str
    ) -> ExtensionInstallRecord | None:
        """The currently active record for an extension in the scope, if any.

        This is the new-use resolution seam: only a record in ``ACTIVE``
        state is served. Disable removes the pointer outright and every
        other lifecycle state leaves the pointer unset or replaced, so a
        suspended or uninstalled extension cannot be resolved for use even
        if a stale pointer raced a lifecycle operation.
        """
        record = await self._store.active_record(scope, extension_id)
        if record is None or record.state is not ExtensionState.ACTIVE:
            return None
        return record

    async def transitions(
        self, install_id: str, *, scope: ExtensionScope
    ) -> tuple[ExtensionTransition, ...]:
        """The audited transition trail for one install (scope-checked)."""
        await self._require(install_id, scope)
        return await self._store.transitions_for(install_id)

    async def permissions_in_snapshot(self, record: ExtensionInstallRecord) -> tuple[str, ...]:
        """Display the requested permissions from the immutable snapshot.

        The snapshot's bytes are re-verified against the digest anchored at
        inspection before anything is shown: a corrupted or swapped snapshot
        fails loudly instead of displaying permissions nobody approved.
        """
        assert_snapshot_intact(record.manifest)
        return record.requested_permissions

    async def extension_state(
        self, scope: ExtensionScope, extension_id: str
    ) -> ScopeBoundExtensionState:
        """A tenant-bound state handle for one active extension (#971).

        Configuration, caches and checkpoints are keyed by the full tenant
        triple, so whatever happens through this handle can never reach — or
        be reached by — another scope's state. The handle is refused unless
        the extension is ACTIVE in exactly this scope: a Workspace cannot
        obtain a state handle for an extension it has not activated, so a
        foreign Workspace cannot even probe another's extension ids through
        this seam (the error is the scope-blind ``UnknownInstall``).
        """
        installed = await self._store.installed_versions(scope)
        if extension_id not in installed:
            raise UnknownInstall(f"no active extension {extension_id!r} in {scope.describe}")
        return self._runtime.bind(scope, extension_id)

    async def preview_upgrade(
        self, *, scope: ExtensionScope, package: ExtensionPackage
    ) -> UpgradePreview:
        """Preview a candidate's permission and schema deltas before staging.

        Derived from the manifest bytes alone, exactly as inspection will
        see them: the payload is verified against the manifest's own artifact
        claim first, so the preview describes the bytes that would be
        inspected and never a manifest whose artifact does not exist. The
        permission delta is the authority owner's, against the scope's
        currently active grant — the same baseline ``inspect`` uses — so a
        preview that says "nothing new" is a staging that will not ask for
        broader rights. Nothing is recorded and no code runs.
        """
        manifest = inspect_manifest(package.manifest_bytes)
        verify_package_payload(manifest, package.payload)
        active = await self._store.active_record(scope, manifest.extension_id)
        current = active if active is not None and active.state is ExtensionState.ACTIVE else None
        return preview_upgrade(current, manifest, pre_approved=self._pre_approved)

    def _policy_decision(
        self, scope: ExtensionScope, manifest: ExtensionManifest, *, actor: str
    ) -> PolicyDecision | None:
        """The policy decision for this candidate, or ``None`` when unwired."""
        if self._policy is None:
            return None
        return self._policy.evaluate(
            ExtensionCandidate(
                extension_id=manifest.extension_id,
                version=manifest.version,
                publisher=manifest.publisher,
                permissions=manifest.permissions,
            ),
            scope,
            actor=actor,
        )

    def _policy_window(self, org_id: str) -> AbstractAsyncContextManager[None]:
        """The enforcement window for one org (no-op when policy is unwired)."""
        if self._policy is None:
            return nullcontext()
        return self._policy.enforcement_window(org_id)

    # -- phase 1: inspect ---------------------------------------------------

    async def _reinspection_outcome(
        self,
        scope: ExtensionScope,
        manifest: ExtensionManifest,
        existing: ExtensionInstallRecord | None,
    ) -> ExtensionInstallRecord | None:
        """Reconcile a re-inspection against an open record, if any.

        Returns the existing record when the candidate bytes are identical
        (idempotent re-inspection), raises ``InspectionConflict`` when the
        candidate changed under an open authorization request, and returns
        ``None`` when there is nothing to reconcile (no record, or a terminal
        one that no longer gates a new request).
        """
        if existing is None or existing.state in TERMINAL_STATES:
            return None
        same_manifest = existing.manifest.source_sha256 == manifest.source_sha256
        same_artifact = existing.artifact_sha256 == manifest.artifact_sha256
        if same_manifest and same_artifact:
            # Idempotent re-inspection: one authorization track per
            # (scope, extension, version), never a fork.
            return existing
        raise InspectionConflict(
            f"an install record for {manifest.extension_id} {manifest.version} "
            f"is already {existing.state} in {scope.describe} with different bytes; "
            "a candidate may not change under an open authorization request"
        )

    async def inspect(
        self,
        *,
        actor: str,
        scope: ExtensionScope,
        package: ExtensionPackage,
        trust_evidence: TrustClaim,
    ) -> ExtensionInstallRecord:
        """Inspect a candidate and park it for explicit authorization.

        Parsing the manifest is pure byte handling. Compat, trust and
        authority are pure evaluations. Nothing here can import or execute
        extension code — the loader is not reachable from this method.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")

        manifest = inspect_manifest(package.manifest_bytes)
        policy_decision = self._policy_decision(scope, manifest, actor=actor)
        existing = await self._store.latest_record(scope, manifest.extension_id, manifest.version)
        reinspection = await self._reinspection_outcome(scope, manifest, existing)
        if reinspection is not None:
            return reinspection

        now = self._clock()
        record = ExtensionInstallRecord(
            install_id=self._install_id_factory(),
            org_id=scope.org_id,
            workspace_id=scope.workspace_id,
            extension_id=manifest.extension_id,
            version=manifest.version,
            manifest=manifest,
            state=ExtensionState.INSPECTING,
            requested_permissions=manifest.permissions,
            artifact_sha256=manifest.artifact_sha256,
            requested_by=actor,
            trust_evidence=trust_evidence,
            created_at=now,
            updated_at=now,
        )

        if policy_decision is not None and not policy_decision.allowed:
            # The org/Workspace policy layer fails the candidate at the door:
            # a denied extension never reaches AWAITING_AUTHORIZATION, no
            # matter what a Workspace request asks for.
            return await self._transition(
                record,
                ExtensionState.REJECTED,
                actor=actor,
                reason=f"denied by extension policy: {policy_decision.explanation}",
                now=now,
            )

        try:
            verify_package_payload(manifest, package.payload)
        except ExtensionLifecycleError as exc:
            return await self._transition(
                record,
                ExtensionState.REJECTED,
                actor=actor,
                reason=f"rejected at inspection: {exc}",
                now=now,
            )

        compatibility = evaluate_compatibility(
            manifest,
            CompatibilityPolicy(
                platform_api_version=self._platform_api_version,
                installed_versions=await self._store.installed_versions(scope),
            ),
        )
        trust = evaluate_trust(manifest, trust_evidence, self._trust_policy)
        failures = (*compatibility.failures, *trust.failures)
        if not (compatibility.compatible and trust.trusted):
            return await self._transition(
                record,
                ExtensionState.REJECTED,
                actor=actor,
                reason="rejected at inspection: " + "; ".join(failures),
                now=now,
            )

        active = await self._store.active_record(scope, manifest.extension_id)
        baseline = AuthorityBaseline(
            previously_granted=frozenset(active.granted_permissions) if active else frozenset(),
            pre_approved=self._pre_approved,
        )
        delta = compute_authority_delta(manifest.permissions, baseline)
        record = replace(record, authority_delta=delta.new)

        return await self._transition(
            record,
            ExtensionState.AWAITING_AUTHORIZATION,
            actor=actor,
            reason=(
                f"inspection passed for {manifest.extension_id} {manifest.version}; "
                f"authority delta: {len(delta.new)} new permission(s), "
                f"{len(delta.retained)} retained; "
                + (
                    "delta requests authority beyond the baseline"
                    if delta.requires_authorization
                    else "delta adds nothing beyond the baseline; explicit decision still required"
                )
            ),
            now=now,
            mutate=lambda r: replace(r, expires_at=now + self._ttl),
        )

    # -- phase 2: authorize -------------------------------------------------

    async def authorize(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        approve: bool,
        reason: str,
    ) -> ExtensionInstallRecord:
        """Apply an explicit operator/organization authorization decision.

        Only a record sitting in ``AWAITING_AUTHORIZATION`` can be decided. An
        expired request becomes ``ABANDONED`` instead — a late approval is not
        an approval. Denial is terminal and leaves no active extension.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: an authorization decision without a "
                "recorded reason is not auditable evidence"
            )

        record = await self._require(install_id, scope)
        now = self._clock()

        if record.state is ExtensionState.AWAITING_AUTHORIZATION:
            expires_at = record.expires_at
            if expires_at is not None and now >= expires_at:
                await self._transition(
                    record,
                    ExtensionState.ABANDONED,
                    actor=actor,
                    reason=f"authorization window elapsed at {expires_at.isoformat()}; "
                    "late decision not applied",
                    now=now,
                )
                raise InvalidTransition(
                    f"authorization request {install_id} expired; record is ABANDONED"
                )

        if record.state is not ExtensionState.AWAITING_AUTHORIZATION:
            raise InvalidTransition(
                f"install {install_id} is {record.state}; only "
                f"{ExtensionState.AWAITING_AUTHORIZATION} records can be decided"
            )

        if not approve:
            return await self._transition(
                record,
                ExtensionState.DENIED,
                actor=actor,
                reason=f"denied: {reason}",
                now=now,
            )

        # The grant is frozen from the immutable snapshot, never from a
        # mutable copy: verify the bytes still hash to the inspected digest.
        assert_snapshot_intact(record.manifest)

        # The whole decision — policy re-check and grant — sits inside the
        # org's enforcement window, so a policy change cannot land between
        # "policy allowed it" and "the grant was recorded" (and a deny that
        # lands first wins: org policy overrides a Workspace enable request).
        async with self._policy_window(scope.org_id):
            return await self._grant_within_policy_window(
                record, actor=actor, scope=scope, reason=reason, now=now
            )

    async def _grant_within_policy_window(
        self,
        record: ExtensionInstallRecord,
        *,
        actor: str,
        scope: ExtensionScope,
        reason: str,
        now: datetime,
    ) -> ExtensionInstallRecord:
        """Grant — or policy-refuse — one approved request inside the window.

        The #971 org/Workspace policy decides first: a deny is terminal and
        overrides any Workspace enablement. When the policy allows and the
        deployment supplies #969 authority inputs, the grant is frozen to the
        effective authority — the intersection of manifest, publisher trust,
        host policy, caller delegation and Workspace policy — never to the
        request alone.
        """
        decision = self._policy_decision(scope, record.manifest, actor=actor)
        if decision is not None and not decision.allowed:
            return await self._transition(
                record,
                ExtensionState.DENIED,
                actor=actor,
                reason=f"denied: extension policy overrides this enablement: "
                f"{decision.explanation}",
                now=now,
            )

        if self._authority_inputs is not None:
            return await self._authorize_with_effective_authority(
                record, actor=actor, reason=reason, now=now
            )

        return await self._transition(
            record,
            ExtensionState.AUTHORIZED,
            actor=actor,
            reason=f"authorized: {reason}",
            now=now,
            mutate=lambda r: replace(
                r,
                granted_permissions=r.requested_permissions,
                authorized_by=actor,
            ),
        )

    async def _authorize_with_effective_authority(
        self,
        record: ExtensionInstallRecord,
        *,
        actor: str,
        reason: str,
        now: datetime,
    ) -> ExtensionInstallRecord:
        """Freeze the grant to the #969 effective-authority intersection.

        Operator approval cannot create authority the ceilings disallow: an
        empty intersection is a denial, and a partial one grants only the
        admitted subset, with every refusal explained on the transition
        trail alongside the decision digest.
        """
        inputs = self._authority_inputs
        assert inputs is not None  # the only caller checks this
        # The Workspace layer is only applicable to its own scope. A service
        # may hold records from several orgs/Workspaces; applying one scope's
        # enablement and ceiling to another's record would authorize an
        # extension in a scope whose policy never admitted it. A policy that
        # does not cover the record's scope is not an applicable ceiling, so
        # the request is denied before any authority is computed.
        record_scope = ExtensionScope(org_id=record.org_id, workspace_id=record.workspace_id)
        if inputs.workspace.scope != record_scope:
            return await self._transition(
                record,
                ExtensionState.DENIED,
                actor=actor,
                reason="denied: no Workspace extension policy covers "
                f"{record_scope.describe}; the wired policy is scoped to "
                f"{inputs.workspace.scope.describe} and a mismatched policy "
                "cannot authorize this record",
                now=now,
            )
        # Authorization re-evaluates trust against the evidence that admitted
        # *this* record at inspection, not the service-wide claim: when the
        # service handles packages from several publishers, each install must
        # stand on its own evidence. Records created before evidence was
        # persisted fall back to the deployment-wide claim.
        evidence = (
            record.trust_evidence if record.trust_evidence is not None else inputs.trust_claim
        )
        publisher_trust = resolve_publisher_trust(
            record.manifest,
            evidence,
            self._trust_policy,
            tier_of=inputs.tier_of,
            default_tier=inputs.default_tier,
        )
        authority = compute_effective_authority(
            record.manifest,
            trust=publisher_trust,
            host=inputs.host,
            caller=inputs.caller,
            workspace=inputs.workspace,
        )
        detail = (
            f"manifest {authority.manifest_sha256[:12]}…; decision "
            f"{authority.decision_digest[:12]}…"
        )
        # A package-level blocker (untrusted publisher; not enabled in the
        # Workspace) denies outright — including the degenerate manifest that
        # requests no permissions at all, where there are no per-permission
        # denials to explain but the extension still must not be authorized.
        if authority.granted_none:
            # Blockers alone cannot explain a trusted, enabled package that a
            # host/caller ceiling empties out: surface the per-permission
            # denials too, so the trail always says why authorization failed.
            denial_summary = "; ".join(
                f"{denial.permission} ({'; '.join(denial.reasons)})" for denial in authority.denials
            )
            return await self._transition(
                record,
                ExtensionState.DENIED,
                actor=actor,
                reason="denied: effective authority is empty; operator approval cannot "
                f"create authority policy disallows ({detail}; blockers: "
                f"{'; '.join(authority.blockers)}; denials: {denial_summary})",
                now=now,
                mutate=lambda r: replace(r, decision_digest=authority.decision_digest),
            )
        outcome = (
            "authorized with effective authority: granted "
            f"{len(authority.effective)} of {len(authority.requested)} requested "
            f"permission(s), reason: {reason} ({detail})"
        )
        if not authority.granted_all:
            denial_summary = "; ".join(
                f"{denial.permission} ({'; '.join(denial.reasons)})" for denial in authority.denials
            )
            outcome += f"; denied: {denial_summary}"
        return await self._transition(
            record,
            ExtensionState.AUTHORIZED,
            actor=actor,
            reason=outcome,
            now=now,
            mutate=lambda r: replace(
                r,
                granted_permissions=authority.effective,
                authorized_by=actor,
                decision_digest=authority.decision_digest,
            ),
        )

    # -- phase 3: install + activate -----------------------------------------

    async def install(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        payload: bytes,
    ) -> ExtensionInstallRecord:
        """Install the authorized artifact and activate it.

        Returns only truthful terminal answers: ``ACTIVE`` (activated, active
        pointer swapped once) or ``FAILED`` (recorded with the reason; nothing
        active). Raises ``ArtifactMismatch`` without recording a transition
        when the presented payload is not the inspected artifact — a payload
        that fails the digest check never happened to the machine — and
        ``ExtensionPolicyViolation`` (record unchanged) when the current
        organization/Workspace policy refuses activation, so a policy that
        denies the identity never happened to the machine either. When the
        scope already had a different active version, that record is retired
        to ``SUPERSEDED`` — rollback-eligible, grant frozen — as part of the
        same locked swap. Activation of a different version while the
        extension is pinned raises ``ExtensionPinned``. Reactivating a
        ``FAILED`` record re-proves the rollback gates against the currently
        active version first, so a failed activation cannot bypass them by
        re-entering through the install endpoint.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        record = await self._require(install_id, scope)
        # Lock ordering: extension lock first, install-id lock second.
        async with self._extension_lock(scope, record.extension_id), self._lock(install_id):
            return await self._activate(
                install_id, actor=actor, scope=scope, payload=payload, why="installed"
            )

    async def _active_retry_guard(
        self, record: ExtensionInstallRecord, payload_digest: str, install_id: str
    ) -> ExtensionInstallRecord | None:
        """Resolve activation of a record that is already ``ACTIVE``.

        Returns the record untouched when the presented payload is its bound
        artifact (idempotent retry: no duplicate record, no new activation,
        no authority change) and raises :class:`ArtifactMismatch` otherwise —
        a live version is never silently swapped for different bytes.
        Returns ``None`` for any other state so the caller proceeds.
        """
        if record.state is not ExtensionState.ACTIVE:
            return None
        if record.artifact_sha256 == payload_digest:
            return record
        raise ArtifactMismatch(
            f"install {install_id} is ACTIVE with artifact "
            f"{record.artifact_sha256}; refusing to swap in {payload_digest}"
        )

    async def _reactivation_gates(
        self, record: ExtensionInstallRecord, *, scope: ExtensionScope
    ) -> None:
        """Re-prove the rollback gates before a FAILED record is reactivated.

        A FAILED record's grant was frozen at its own authorization. If a
        different version has since become active, letting the ordinary
        install entry point revive the failed activation would displace that
        version with authority it may not hold — the same side door a failed
        rollback would otherwise leave open. The retry therefore re-runs the
        checks a rollback would: the record's frozen grant must declare no
        authority the current active grant does not hold, and its manifest
        must still evaluate compatible. Broadened authority keeps requiring
        a fresh inspect → authorize pass.
        """
        current = await self._store.active_record(scope, record.extension_id)
        if current is None or current.state is not ExtensionState.ACTIVE:
            return
        broadened = sorted(set(record.granted_permissions) - set(current.granted_permissions))
        if broadened:
            raise RollbackRefused(
                f"install {record.install_id} refused: reactivating this FAILED record "
                f"would displace {current.version} with authority the active grant does "
                f"not hold ({', '.join(broadened)}); broadened authority requires a "
                "fresh inspect and explicit re-authorization"
            )
        compatibility = evaluate_compatibility(
            record.manifest,
            CompatibilityPolicy(
                platform_api_version=self._platform_api_version,
                installed_versions=await self._store.installed_versions(scope),
            ),
        )
        if not compatibility.compatible:
            raise RollbackRefused(
                f"install {record.install_id} refused: this FAILED retry no longer "
                "evaluates compatible: " + "; ".join(compatibility.failures)
            )

    async def _activation_refusal(
        self,
        record: ExtensionInstallRecord,
        *,
        install_id: str,
        payload_digest: str,
        why: str,
        scope: ExtensionScope,
    ) -> ExtensionInstallRecord | None:
        """Run every pre-load guard one activation must pass, in order.

        Returns the record untouched on the idempotent-retry path (already
        ``ACTIVE`` with the same artifact bound) and ``None`` when activation
        may proceed. Every refusal raises, in the order a record meets them:
        an unaccepted source state, a pin holding a different version, a
        FAILED record whose reactivation gates no longer hold, and a payload
        that does not match the artifact bound at inspection. Nothing here
        transitions the record — refusals leave it exactly as it was.
        """
        retry = await self._active_retry_guard(record, payload_digest, install_id)
        if retry is not None:
            return retry

        if record.state is ExtensionState.REVOKED:
            # Revocation is terminal for authority: no entry point revives a
            # revoked version, and the refusal says what the way forward is.
            raise InvalidTransition(
                f"{why} {install_id} refused: {record.extension_id} {record.version} "
                "is REVOKED; revocation overrides every pin and is terminal — a "
                "fixed version requires a fresh inspect and explicit authorization"
            )

        sources = _ACTIVATION_SOURCES[why]
        if record.state not in sources:
            raise InvalidTransition(
                f"{why} {install_id} refused: record is {record.state}; this "
                f"entry point accepts {' or '.join(sorted(s.name for s in sources))}"
            )

        pinned = await self.pinned_record(scope, record.extension_id)
        if pinned is not None and pinned.install_id != record.install_id:
            raise ExtensionPinned(
                f"{record.extension_id} is pinned to {pinned.version} (install "
                f"{pinned.install_id}); lift the pin before activating "
                f"{record.version} — a pinned version does not move silently"
            )

        if record.state is ExtensionState.FAILED:
            await self._reactivation_gates(record, scope=scope)

        if record.artifact_sha256 != payload_digest:
            raise ArtifactMismatch(
                f"payload digest {payload_digest} does not match the artifact bound at "
                f"inspection ({record.artifact_sha256}); authorization does not transfer"
            )
        return None

    async def _activate(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        payload: bytes,
        why: str,
        reason: str = "",
    ) -> ExtensionInstallRecord:
        """Run one activation under the caller's extension lock.

        ``why`` names the lifecycle verb (installed / resumed / rolled back)
        for the audit reasons and selects the source states the entry point
        accepts. ``reason`` carries the operator-supplied rationale that
        resume and rollback require; it is quoted verbatim in the transition
        evidence so the trail records not just that the artifact moved but
        why. Shared by install, resume and rollback: every path back to
        running code digests the payload, re-crosses the loader, and swaps
        the active pointer under the same discipline.
        """
        detail = f"{why}: {reason}" if reason else why
        record = await self._require(install_id, scope)
        now = self._clock()
        payload_digest = sha256_hex(payload)

        retry = await self._activation_refusal(
            record,
            install_id=install_id,
            payload_digest=payload_digest,
            why=why,
            scope=scope,
        )
        if retry is not None:
            return retry

        # Activation holds the org's enforcement window end to end: the
        # policy re-check, the INSTALLING transition, the loader — the only
        # code-execution seam — and the active-pointer swap. A pin or deny
        # that lands concurrently is therefore ordered entirely before this
        # activation (which then never starts) or entirely after it; a
        # non-pinned version can never activate *across* a pin change.
        async with self._policy_window(scope.org_id):
            return await self._activate_locked(
                record,
                actor=actor,
                scope=scope,
                payload=payload,
                payload_digest=payload_digest,
                install_id=install_id,
                now=now,
                why=why,
                detail=detail,
            )

    async def _activate_locked(
        self,
        record: ExtensionInstallRecord,
        *,
        actor: str,
        scope: ExtensionScope,
        payload: bytes,
        payload_digest: str,
        install_id: str,
        now: datetime,
        why: str,
        detail: str,
    ) -> ExtensionInstallRecord:
        """Run the activation sequence; the caller holds both locks.

        The org's enforcement window is held by the caller, so the policy
        refusal below is ordered against concurrent policy changes: a deny
        that lands first wins and no activation ever starts.
        """
        decision = self._policy_decision(scope, record.manifest, actor=actor)
        if decision is not None and not decision.allowed:
            raise ExtensionPolicyViolation(
                f"extension policy refuses activation of {record.extension_id} "
                f"{record.version} in {scope.describe}: {decision.explanation}"
            )

        record = await self._transition(
            record,
            ExtensionState.INSTALLING,
            actor=actor,
            reason=f"{detail} artifact {payload_digest}",
            now=now,
            mutate=lambda r: replace(
                r, install_attempts=r.install_attempts + 1, installed_by=actor
            ),
        )

        try:
            loaded = await self._loader.load(record, payload)
        except asyncio.CancelledError:
            # Cancellation belongs to the caller's task/runtime. Record the
            # interrupted activation without swallowing that delivery or
            # changing the prior active pointer; the same grant can be retried.
            await self._transition(
                record,
                ExtensionState.FAILED,
                actor=actor,
                reason="activation cancelled during loading",
                now=self._clock(),
            )
            raise
        except Exception as exc:
            await self._transition(
                record,
                ExtensionState.FAILED,
                actor=actor,
                reason=f"activation failed: {exc}",
                now=self._clock(),
            )
            raise ExtensionLifecycleError(
                f"{why} {install_id} failed during activation and is recorded FAILED"
            ) from exc

        if loaded.extension_id != record.extension_id or loaded.version != record.version:
            await self._transition(
                record,
                ExtensionState.FAILED,
                actor=actor,
                reason=(
                    f"activation failed: loader returned {loaded.extension_id} "
                    f"{loaded.version} instead of {record.extension_id} {record.version}"
                ),
                now=self._clock(),
            )
            raise ExtensionLifecycleError(
                f"{why} {install_id} failed: loader identity mismatch; recorded FAILED"
            )

        record = await self._transition(
            record,
            ExtensionState.ACTIVE,
            actor=actor,
            reason=f"activated {record.extension_id} {record.version} ({detail})",
            now=self._clock(),
        )
        await self._retire_displaced_active(record, actor=actor, scope=scope, detail=detail)
        await self._store.set_active(record)
        # M9-I1 (#976): the one log line per activation names the exact package
        # (version, publisher, both digests) and the canonical install/scope
        # linkage, so every effect of this extension is traceable to the
        # identity that produced it — including after upgrade or removal.
        attribution = attribution_from_governed_install(record)
        # Rendered into the message, not only ``extra``: the configured stdlib
        # formatter emits ``%(message)s``, so an ``extra`` field alone never
        # reaches the line — describe() names only part of the identity, and
        # the digests and install/scope linkage must be on it too.
        fields = attribution.to_log_fields()
        logger.info(
            "extension active: %s %s",
            attribution.describe(),
            log_fields_suffix(fields),
            extra=fields,
        )
        return record

    async def _retire_displaced_active(
        self,
        activated: ExtensionInstallRecord,
        *,
        actor: str,
        scope: ExtensionScope,
        detail: str,
    ) -> None:
        """Mark a previously active version SUPERSEDED after a new activation.

        Called before the pointer swap so the scope never has two ACTIVE
        records for one extension: the displaced version keeps its frozen
        grant and manifest snapshot, rollback-eligible, with the retirement
        reason on the trail. A displaced record that is no longer ACTIVE (a
        concurrent disable won the race) is left as it is — its pointer slot
        is being replaced either way.
        """
        previous = await self._store.active_record(scope, activated.extension_id)
        if previous is None or previous.install_id == activated.install_id:
            return
        if previous.state is not ExtensionState.ACTIVE:
            return
        await self._transition(
            previous,
            ExtensionState.SUPERSEDED,
            actor=actor,
            reason=(
                f"superseded by {activated.extension_id} {activated.version} "
                f"(install {activated.install_id}, {detail})"
            ),
            now=self._clock(),
        )

    # -- post-install lifecycle (#954, M9-B3) ------------------------------

    async def pinned_record(
        self, scope: ExtensionScope, extension_id: str
    ) -> ExtensionInstallRecord | None:
        """The pinned record for an extension in the scope, if one exists.

        The pin lives on the record it holds in place, so "which version is
        pinned" is readable from the durable records themselves — no second
        authority to drift. Removal clears the flag with the record, so a
        removed version can never keep a ghost pin alive.
        """
        records = await self._store.records_for_extension(scope, extension_id)
        for record in records:
            if record.pinned and record.state is not ExtensionState.REMOVED:
                return record
        return None

    async def pin(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        reason: str,
    ) -> ExtensionInstallRecord:
        """Pin the active version so no other version can be activated silently.

        Pinning is a lifecycle decision even though it is not a state change:
        the audit trail carries who pinned, when, and why. Re-pinning the
        already-pinned record is an idempotent no-op. Only the ACTIVE record
        can be pinned — a pin names the version currently in service.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError("reason is required: a pin without a recorded reason is not auditable")
        record = await self._require(install_id, scope)
        async with self._extension_lock(scope, record.extension_id):
            record = await self._require(install_id, scope)
            if record.state is not ExtensionState.ACTIVE:
                raise InvalidTransition(
                    f"install {install_id} is {record.state}; a pin holds the "
                    f"{ExtensionState.ACTIVE} version in place"
                )
            if record.pinned:
                return record
            existing = await self.pinned_record(scope, record.extension_id)
            if existing is not None:
                raise ExtensionPinned(
                    f"{record.extension_id} is already pinned to {existing.version} "
                    f"(install {existing.install_id}); a scope holds at most one pin"
                )
            await self._audit_mutation(
                record,
                actor=actor,
                reason=(
                    f"pinned {record.extension_id} {record.version} to install "
                    f"{record.install_id}: {reason}"
                ),
                now=self._clock(),
                mutate=lambda r: replace(r, pinned=True, pinned_by=actor, pinned_at=self._clock()),
            )
        return await self._require(install_id, scope)

    async def unpin(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        reason: str,
    ) -> ExtensionInstallRecord:
        """Lift the pin so version changes become possible again.

        Unpinning an unpinned record is an idempotent no-op; the lift is
        audited so a following upgrade never looks like it moved a pinned
        version by itself.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: an unpin without a recorded reason is not auditable"
            )
        record = await self._require(install_id, scope)
        async with self._extension_lock(scope, record.extension_id):
            record = await self._require(install_id, scope)
            if not record.pinned:
                return record
            await self._audit_mutation(
                record,
                actor=actor,
                reason=(
                    f"unpinned {record.extension_id} {record.version} (install "
                    f"{record.install_id}): {reason}"
                ),
                now=self._clock(),
                mutate=lambda r: replace(r, pinned=False, pinned_by=None, pinned_at=None),
            )
        return await self._require(install_id, scope)

    async def disable(
        self,
        scope: ExtensionScope,
        extension_id: str,
        *,
        actor: str,
        reason: str,
    ) -> ExtensionInstallRecord:
        """Suspend an extension: new use stops immediately, history is kept.

        The active pointer is cleared as part of the transition, so resolution
        through :meth:`active` returns nothing from that point on — stopping
        use is structural, not a convention callers must remember. The record
        keeps its grant, manifest snapshot and trail; resume brings it back
        through the loader seam with the same bound artifact.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: a disable without a recorded reason is not auditable"
            )
        async with self._extension_lock(scope, extension_id):
            record = await self._store.active_record(scope, extension_id)
            if record is None:
                suspended = await self._suspended_record(scope, extension_id)
                if suspended is not None:
                    return suspended
                raise UnknownInstall(
                    f"no active or suspended install for {extension_id!r} in {scope.describe}"
                )
            if record.state is ExtensionState.DISABLED:
                return record
            if record.state is not ExtensionState.ACTIVE:
                raise InvalidTransition(
                    f"extension {extension_id!r} resolves to a record in "
                    f"{record.state}; only an ACTIVE extension can be disabled"
                )
            updated = await self._transition(
                record,
                ExtensionState.DISABLED,
                actor=actor,
                reason=f"disabled: {reason}",
                now=self._clock(),
            )
            await self._store.clear_active(scope, extension_id)
            return updated

    async def resume(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        payload: bytes,
        reason: str,
    ) -> ExtensionInstallRecord:
        """Return a disabled record to service by re-crossing the loader seam.

        The same bound artifact must be presented and digests again; the
        loader — the only code-execution seam — runs once more, and the
        pointer is re-set only after the identity check passes. The grant is
        not re-decided: it was frozen at authorization and resume is a
        governed return of exactly that authorization.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: a resume without a recorded reason is not auditable"
            )
        record = await self._require(install_id, scope)
        async with self._extension_lock(scope, record.extension_id):
            return await self._activate(
                install_id,
                actor=actor,
                scope=scope,
                payload=payload,
                why="resumed",
                reason=reason,
            )

    async def _rollback_to_current(
        self,
        current: ExtensionInstallRecord,
        *,
        to_install_id: str | None,
        payload: bytes,
    ) -> ExtensionInstallRecord | None:
        """Resolve a rollback whose named target is the current active record.

        Retrying the rollback that already happened is an idempotent no-op
        when the payload is the active artifact's bytes; presenting different
        bytes for a live version is refused. Returns ``None`` when the target
        is a different record so the caller proceeds with the superseded one.
        """
        if to_install_id is None or to_install_id != current.install_id:
            return None
        if current.artifact_sha256 == sha256_hex(payload):
            return current
        raise ArtifactMismatch(
            f"rollback target {to_install_id} is already ACTIVE; the "
            "presented payload does not match its bound artifact"
        )

    async def rollback(
        self,
        scope: ExtensionScope,
        extension_id: str,
        *,
        actor: str,
        payload: bytes,
        reason: str,
        to_install_id: str | None = None,
    ) -> ExtensionInstallRecord:
        """Restore a superseded version through the loader seam.

        The target's frozen grant must declare no authority the current
        active grant does not hold, and its manifest must still evaluate
        compatible with this platform; otherwise the rollback is refused
        before the current state is touched — a broader authority needs a
        fresh inspect → authorize pass, never a rollback side door. The
        target's artifact bytes must be presented and digest-verified, like
        every activation. Retrying a completed rollback with the same bytes
        is an idempotent no-op.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: a rollback without a recorded reason is not auditable"
            )
        async with self._extension_lock(scope, extension_id):
            current = await self._store.active_record(scope, extension_id)
            if current is None or current.state is not ExtensionState.ACTIVE:
                raise InvalidTransition(
                    f"extension {extension_id!r} has no ACTIVE record in "
                    f"{scope.describe}; rollback restores a superseded version "
                    "and there is nothing active to roll back from"
                )
            retry = await self._rollback_to_current(
                current, to_install_id=to_install_id, payload=payload
            )
            if retry is not None:
                return retry
            if current.pinned:
                raise ExtensionPinned(
                    f"{extension_id} is pinned to {current.version}; lift the pin "
                    "before rolling back — a pinned version does not move silently"
                )
            target = await self._rollback_target(scope, extension_id, to_install_id)
            broadened = sorted(set(target.granted_permissions) - set(current.granted_permissions))
            if broadened:
                raise RollbackRefused(
                    f"rollback to {target.extension_id} {target.version} refused: its "
                    f"frozen grant declares authority the active grant does not hold "
                    f"({', '.join(broadened)}); broadened authority requires a fresh "
                    "inspect and explicit re-authorization"
                )
            compatibility = evaluate_compatibility(
                target.manifest,
                CompatibilityPolicy(
                    platform_api_version=self._platform_api_version,
                    installed_versions=await self._store.installed_versions(scope),
                ),
            )
            if not compatibility.compatible:
                raise RollbackRefused(
                    f"rollback to {target.extension_id} {target.version} refused: "
                    + "; ".join(compatibility.failures)
                )
            return await self._activate(
                target.install_id,
                actor=actor,
                scope=scope,
                payload=payload,
                why="rolled back",
                reason=reason,
            )

    async def _rollback_target(
        self,
        scope: ExtensionScope,
        extension_id: str,
        to_install_id: str | None,
    ) -> ExtensionInstallRecord:
        """Resolve the rollback target: the named record, or newest superseded."""
        if to_install_id is None:
            superseded = [
                record
                for record in await self._store.records_for_extension(scope, extension_id)
                if record.state is ExtensionState.SUPERSEDED
            ]
            if not superseded:
                raise InvalidTransition(
                    f"extension {extension_id!r} has no SUPERSEDED record to roll back "
                    f"to in {scope.describe}; name to_install_id or install a version "
                    "through the governed flow first"
                )
            return superseded[-1]
        target = await self._require(to_install_id, scope)
        if target.extension_id != extension_id:
            raise UnknownInstall(f"install {to_install_id} is not a record of {extension_id!r}")
        if target.state is ExtensionState.REVOKED:
            # A revoked version is never a rollback destination: the operator
            # must select a known compatible version instead.
            raise InvalidTransition(
                f"rollback target {to_install_id} is REVOKED; revocation overrides every "
                f"pin and is terminal — roll back to a known compatible version of "
                f"{extension_id!r} (one in {ExtensionState.SUPERSEDED}) or install a fixed one"
            )
        if target.state is not ExtensionState.SUPERSEDED:
            raise InvalidTransition(
                f"rollback target {to_install_id} is {target.state}; only a "
                f"{ExtensionState.SUPERSEDED} record can be rolled back to"
            )
        return target

    async def remove(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        reason: str,
        janitor: OwnedResourceJanitor | None = None,
    ) -> ExtensionInstallRecord:
        """Uninstall one record: terminal for authority, preserved as evidence.

        Refused — with the exact list — while saved definitions or active
        Runs still require the record (#3140): other extensions' live records
        whose manifest declares a dependency this version satisfies, and Run
        bindings still holding it. The refusal touches nothing. Otherwise
        the janitor runs before any transition — a purge failure aborts the
        removal with the record untouched — and what it cleaned is recorded
        on the trail. The record itself, its manifest snapshot, digest,
        frozen grant, trust evidence and full transition history remain
        queryable: removal never deletes canonical historical evidence. The
        active pointer and any pin die with the record. Removing an already
        removed record is an idempotent no-op.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: a removal without a recorded reason is not auditable"
            )
        record = await self._require(install_id, scope)
        async with self._extension_lock(scope, record.extension_id):
            record = await self._require(install_id, scope)
            if record.state is ExtensionState.REMOVED:
                return record
            if record.state not in REMOVABLE_STATES:
                raise InvalidTransition(
                    f"install {install_id} is {record.state}; records in "
                    "pre-decision or in-flight states are denied, abandoned or "
                    "completed through their own paths, not removed"
                )
            blocking = await self.dependents(install_id, scope=scope)
            if not blocking.empty:
                raise RemovalBlocked(
                    f"removal of {record.extension_id} {record.version} refused: "
                    f"{len(blocking.saved) + len(blocking.active_runs)} dependent(s) "
                    f"require it ({blocking.describe()}); remove or revoke the "
                    "dependent extensions, or let the bound Runs finish, first",
                    dependents=blocking,
                )
            cleaner = janitor or self._janitor
            purged = await cleaner.purge(record)
            detail = ", ".join(purged) if purged else "owned resources retained (default policy)"
            updated = await self._transition(
                record,
                ExtensionState.REMOVED,
                actor=actor,
                reason=f"removed: {reason}; owned resources: {detail}",
                now=self._clock(),
                mutate=_drop_pin,
            )
            await self._clear_pointer_if_active(scope, record.extension_id, record.install_id)
            return updated

    # -- pinned Runs: admissions, resolution, revocation, dependents (#3140) --

    async def dependents(self, install_id: str, *, scope: ExtensionScope) -> ExtensionDependents:
        """Exactly which saved definitions and active Runs require a record.

        Saved definitions are the *other* extensions' live records in the
        scope (``LIVE_STATES`` — a revoked or denied dependent holds nothing
        and requires nothing) whose immutable manifest declares a dependency
        on this extension that this record's version satisfies, under the
        compatibility gate's own range grammar. Active Runs are the live
        bindings to this exact record. Pure read; nothing is recorded.
        """
        record = await self._require(install_id, scope)
        saved = [
            other
            for other in await self._store.records_in_scope(scope)
            if other.extension_id != record.extension_id
            and other.state in LIVE_STATES
            and any(
                dependency.extension_id == record.extension_id
                and range_satisfied(dependency.range_spec, record.version)
                for dependency in other.manifest.dependencies
            )
        ]
        saved.sort(key=lambda other: (other.extension_id, other.version, other.install_id))
        active_runs = tuple(
            binding
            for binding in await self._store.bindings_for_record(
                scope, record.extension_id, record.install_id
            )
            if binding.live
        )
        return ExtensionDependents(
            install_id=record.install_id,
            extension_id=record.extension_id,
            version=record.version,
            saved=tuple(saved),
            active_runs=active_runs,
        )

    async def bind_run(
        self,
        scope: ExtensionScope,
        extension_id: str,
        *,
        run_id: str,
        actor: str,
    ) -> RunExtensionBinding:
        """Bind one Run's admission to the extension's active version.

        This is the new-admission switch point: a Run binds, before first
        use, to the record that is ``ACTIVE`` at admission — its verified
        package digest, contract version and a binding identity derived from
        (scope, extension, run, install) — and that selection is what the
        Run keeps on resume. A Run that is already bound gets its existing
        binding back unchanged, never a second one; a binding voided by
        revocation is a stale handle and is refused, never silently re-bound
        (release it explicitly and admit again to move the Run). Nothing
        active means nothing to bind to. The decision lands on the record's
        trail like every other lifecycle decision.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not run_id.strip():
            raise ValueError("run_id is required: a binding names the Run it holds")
        async with self._extension_lock(scope, extension_id):
            existing = await self._store.get_binding(scope, extension_id, run_id)
            if existing is not None:
                if existing.voided:
                    raise ExtensionRevoked(
                        f"run {run_id} is bound to {extension_id} {existing.version} "
                        f"(install {existing.install_id}), which is REVOKED; the binding is "
                        "void — release it and admit again under the active version"
                    )
                return existing
            record = await self._store.active_record(scope, extension_id)
            if record is None or record.state is not ExtensionState.ACTIVE:
                raise UnknownInstall(f"no active extension {extension_id!r} in {scope.describe}")
            decision = self._policy_decision(scope, record.manifest, actor=actor)
            if decision is not None and not decision.allowed:
                raise ExtensionPolicyViolation(
                    f"extension policy refuses binding run {run_id} to {extension_id} "
                    f"{record.version} in {scope.describe}: {decision.explanation}"
                )
            now = self._clock()
            binding = RunExtensionBinding(
                org_id=scope.org_id,
                workspace_id=scope.workspace_id,
                extension_id=extension_id,
                run_id=run_id,
                install_id=record.install_id,
                version=record.version,
                artifact_sha256=record.artifact_sha256 or record.manifest.artifact_sha256,
                contract_version=record.manifest.api_version,
                binding_id=binding_identity(scope, extension_id, run_id, record.install_id),
                bound_at=now,
            )
            await self._store.save_binding(binding)
            await self._append_binding_event(
                record,
                actor=actor,
                reason=(
                    f"run {run_id} bound to {extension_id} {record.version} "
                    f"(install {record.install_id}, binding {binding.binding_id[:12]}…): "
                    "admission selected the active version"
                ),
                now=now,
            )
            return binding

    async def resolve_run(
        self,
        scope: ExtensionScope,
        extension_id: str,
        *,
        run_id: str,
        actor: str | None = None,
    ) -> RunExtensionBinding:
        """The selection a Run must use on resume — its admission binding.

        Returned unchanged while the bound version is ``ACTIVE`` or
        ``SUPERSEDED``: an upgrade that moved new admissions to a newer
        version never moves a paused Run. Every resolution is a fresh
        security check — the record's manifest snapshot must still hash to
        its anchored digest, and the current organization/Workspace policy
        must still admit the bound version (the decision is on the policy
        audit trail, actor ``run:<id>`` unless the caller names one). A
        binding voided by revocation, or one whose version is ``REVOKED``,
        is a stale handle: :class:`ExtensionRevoked`. A suspended
        (``DISABLED``) version resolves nothing until it is resumed — the
        binding is kept, so the same Run continues on the same selection
        afterwards. A released binding resolves nothing: the Run no longer
        holds a version.
        """
        binding = await self._store.get_binding(scope, extension_id, run_id)
        if binding is None or binding.released_at is not None:
            raise UnknownInstall(
                f"run {run_id} is not bound to {extension_id!r} in {scope.describe}"
            )
        record = await self._require(binding.install_id, scope)
        if binding.voided or record.state is ExtensionState.REVOKED:
            raise ExtensionRevoked(
                f"run {run_id} holds a stale handle: {extension_id} {binding.version} "
                f"(install {binding.install_id}) is REVOKED; revocation overrides every pin"
            )
        if record.state is ExtensionState.DISABLED:
            raise InvalidTransition(
                f"run {run_id} is bound to {extension_id} {record.version}, which is "
                f"{ExtensionState.DISABLED}; resume the extension to continue on this "
                "binding"
            )
        if record.state not in (ExtensionState.ACTIVE, ExtensionState.SUPERSEDED):
            raise InvalidTransition(
                f"run {run_id} is bound to {extension_id} {record.version} in state "
                f"{record.state}; a binding resolves only an ACTIVE or SUPERSEDED version"
            )
        assert_snapshot_intact(record.manifest)
        decision = self._policy_decision(scope, record.manifest, actor=actor or f"run:{run_id}")
        if decision is not None and not decision.allowed:
            raise ExtensionPolicyViolation(
                f"extension policy refuses run {run_id} resuming on {extension_id} "
                f"{record.version} in {scope.describe}: {decision.explanation}"
            )
        return binding

    async def release_run(
        self,
        scope: ExtensionScope,
        extension_id: str,
        *,
        run_id: str,
        actor: str,
        reason: str,
    ) -> RunExtensionBinding | None:
        """Release a finished Run's binding so it no longer blocks uninstall.

        The binding row stays as evidence, marked released; it stops counting
        as an active dependent and stops resolving. Releasing an unbound Run
        is ``None``; releasing twice is idempotent.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: releasing a Run binding without a recorded reason "
                "is not auditable"
            )
        async with self._extension_lock(scope, extension_id):
            binding = await self._store.get_binding(scope, extension_id, run_id)
            if binding is None or binding.released_at is not None:
                return binding
            now = self._clock()
            released = replace(binding, released_at=now)
            await self._store.save_binding(released)
            record = await self._require(binding.install_id, scope)
            await self._append_binding_event(
                record,
                actor=actor,
                reason=(
                    f"run {run_id} released {extension_id} {binding.version} "
                    f"(install {binding.install_id}): {reason}"
                ),
                now=now,
            )
            return released

    async def revoke(
        self,
        install_id: str,
        *,
        actor: str,
        scope: ExtensionScope,
        reason: str,
    ) -> ExtensionInstallRecord:
        """Emergency revocation: terminal for authority, overriding every pin.

        Unlike removal, revocation is never refused by dependents — that is
        the point of an emergency. It voids every live Run binding holding
        the version (each stale handle is refused on resolution from now
        on), clears the operator pin on the record, clears the active
        pointer if the version was active, and records all of it on the
        trail: who, why, which pins were overridden. A revoked version can
        be neither resumed, rolled back to, nor re-activated; a fixed one
        needs a fresh inspect → authorize → install. The record and its
        evidence stay queryable, and an eventual ``remove`` still runs the
        janitor. Revoking an already revoked record is an idempotent no-op;
        records that never held authority, or are already removed, are
        refused.
        """
        if not actor.strip():
            raise ValueError("actor is required: every transition needs an accountable actor")
        if not reason.strip():
            raise ValueError(
                "reason is required: a revocation without a recorded reason is not auditable"
            )
        record = await self._require(install_id, scope)
        async with self._extension_lock(scope, record.extension_id):
            record = await self._require(install_id, scope)
            if record.state is ExtensionState.REVOKED:
                return record
            if record.state not in REMOVABLE_STATES:
                raise InvalidTransition(
                    f"install {install_id} is {record.state}; only a record that holds "
                    "or held authority can be revoked — pre-decision records are denied "
                    "or abandoned through their own paths"
                )
            now = self._clock()
            held = await self._void_run_bindings(record, scope=scope, now=now)
            detail = _overridden_pins_detail(record, held)
            updated = await self._transition(
                record,
                ExtensionState.REVOKED,
                actor=actor,
                reason=f"revoked: {reason}{detail}",
                now=now,
                mutate=_drop_pin,
            )
            await self._clear_pointer_if_active(scope, record.extension_id, record.install_id)
            return updated

    async def _void_run_bindings(
        self, record: ExtensionInstallRecord, *, scope: ExtensionScope, now: datetime
    ) -> list[RunExtensionBinding]:
        """Void every live Run binding holding ``record``; return them, oldest first.

        The rows stay as evidence, marked voided; from here on each is a stale
        handle that :meth:`resolve_run` and :meth:`bind_run` refuse.
        """
        held = [
            binding
            for binding in await self._store.bindings_for_record(
                scope, record.extension_id, record.install_id
            )
            if binding.live
        ]
        for binding in held:
            await self._store.save_binding(replace(binding, voided_at=now))
        return held

    async def _clear_pointer_if_active(
        self, scope: ExtensionScope, extension_id: str, install_id: str
    ) -> None:
        """Drop the scope's active pointer when it still names ``install_id``."""
        pointed = await self._store.active_record(scope, extension_id)
        if pointed is not None and pointed.install_id == install_id:
            await self._store.clear_active(scope, extension_id)

    async def _append_binding_event(
        self, record: ExtensionInstallRecord, *, actor: str, reason: str, now: datetime
    ) -> None:
        """Land a Run-binding decision on the record's trail (no state edge)."""
        await self._store.append_transition(
            ExtensionTransition(
                seq=await self._store.next_seq(),
                at=now,
                install_id=record.install_id,
                org_id=record.org_id,
                workspace_id=record.workspace_id,
                extension_id=record.extension_id,
                version=record.version,
                actor=actor,
                from_state=record.state,
                to_state=record.state,
                reason=reason,
            )
        )

    async def _suspended_record(
        self, scope: ExtensionScope, extension_id: str
    ) -> ExtensionInstallRecord | None:
        """The most recently disabled record for an extension, if one exists.

        A scope can hold several DISABLED records (disable one version,
        install and disable another), and ``records_for_extension`` is
        oldest-first — so the idempotent-retry path must pick the newest,
        the same convention ``_rollback_target`` uses for SUPERSEDED.
        """
        suspended = [
            record
            for record in await self._store.records_for_extension(scope, extension_id)
            if record.state is ExtensionState.DISABLED
        ]
        return suspended[-1] if suspended else None

    async def _audit_mutation(
        self,
        record: ExtensionInstallRecord,
        *,
        actor: str,
        reason: str,
        now: datetime,
        mutate: Callable[[ExtensionInstallRecord], ExtensionInstallRecord],
    ) -> None:
        """Persist a record mutation and its audit event without a state edge.

        Pin and unpin are lifecycle decisions that change no state, so they
        bypass the transition table but land on the same trail: same actor,
        scope, version and reason discipline as every state-shaped event.
        """
        updated = mutate(record)
        updated = replace(updated, updated_at=now)
        await self._store.save_record(updated)
        await self._store.append_transition(
            ExtensionTransition(
                seq=await self._store.next_seq(),
                at=now,
                install_id=updated.install_id,
                org_id=updated.org_id,
                workspace_id=updated.workspace_id,
                extension_id=updated.extension_id,
                version=updated.version,
                actor=actor,
                from_state=updated.state,
                to_state=updated.state,
                reason=reason,
            )
        )

    # -- maintenance ---------------------------------------------------------

    async def expire_abandoned(self, *, now: datetime | None = None) -> int:
        """Move every expired authorization request to ``ABANDONED``.

        The lazy check in :meth:`authorize` is defense in depth; this sweep is
        the durable guarantee that abandoned requests do not linger
        authorized-adjacent. Denied or abandoned records never reach ACTIVE.
        """
        moment = now or self._clock()
        expired = 0
        for record in await self._store.records_in_state(ExtensionState.AWAITING_AUTHORIZATION):
            if record.expires_at is not None and moment >= record.expires_at:
                await self._transition(
                    record,
                    ExtensionState.ABANDONED,
                    actor="system:expiry-sweep",
                    reason=f"authorization window elapsed at {record.expires_at.isoformat()}",
                    now=moment,
                )
                expired += 1
        return expired

    # -- internals -----------------------------------------------------------

    def _lock(self, install_id: str) -> asyncio.Lock:
        # No await between the check and the set, so lazy creation is safe
        # under a single event loop.
        lock = self._locks.get(install_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[install_id] = lock
        return lock

    def _extension_lock(self, scope: ExtensionScope, extension_id: str) -> asyncio.Lock:
        """Serialize lifecycle operations per (scope, extension).

        Activation, disable, rollback, removal and pin changes for one
        extension must not interleave: each one reads the active pointer and
        the record states, and a concurrent writer between the read and the
        write would retire or resurrect a record twice. Lock ordering is
        always extension lock first, install-id lock second.
        """
        key = (scope.org_id, scope.workspace_id, extension_id)
        lock = self._extension_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._extension_locks[key] = lock
        return lock

    async def _require(self, install_id: str, scope: ExtensionScope) -> ExtensionInstallRecord:
        record = await self._store.get_record(install_id)
        if (
            record is None
            or record.org_id != scope.org_id
            or record.workspace_id != scope.workspace_id
        ):
            raise UnknownInstall(f"no install record {install_id!r} in {scope.describe}")
        return record

    async def _transition(
        self,
        record: ExtensionInstallRecord,
        to_state: ExtensionState,
        *,
        actor: str,
        reason: str,
        now: datetime,
        mutate: Callable[[ExtensionInstallRecord], ExtensionInstallRecord] | None = None,
    ) -> ExtensionInstallRecord:
        if to_state not in TRANSITIONS[record.state]:
            raise InvalidTransition(
                f"illegal transition {record.state} -> {to_state} for "
                f"{record.extension_id} {record.version}"
            )
        updated = (mutate or (lambda r: r))(record)
        # Failure-shaped states carry their reason on the record itself, so
        # the durable answer to "why is this not active" survives next to the
        # state, not only in the audit trail.
        failure_reason = reason if to_state in _FAILURE_STATES else record.failure_reason
        updated = replace(updated, state=to_state, updated_at=now, failure_reason=failure_reason)
        await self._store.save_record(updated)
        await self._store.append_transition(
            ExtensionTransition(
                seq=await self._store.next_seq(),
                at=now,
                install_id=updated.install_id,
                org_id=updated.org_id,
                workspace_id=updated.workspace_id,
                extension_id=updated.extension_id,
                version=updated.version,
                actor=actor,
                from_state=record.state,
                to_state=to_state,
                reason=reason,
            )
        )
        return updated
