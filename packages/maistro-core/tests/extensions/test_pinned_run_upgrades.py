"""Staged upgrades, rollback and emergency revocation for pinned Runs (#3140).

The issue's acceptance criteria, pinned on reachable production behavior of
the governed lifecycle owner (:class:`ExtensionInstallService`) — no second
scheduler, store, or authorization path:

* preview changed permissions and schema before staging, from manifest bytes;
* stage per Workspace, refuse activation without authorization, switch *new*
  admissions atomically, and retain the prior digest for active Runs;
* "pause on v1, activate v2, resume v1": a Run bound at admission keeps its
  selection across an upgrade and resolves it unchanged on resume — never
  silently upgraded, never handed a second binding (no fresh idempotency key);
* "revoke a pinned version": revocation overrides every pin — the operator
  pin and the Run bindings — and a stale handle is rejected;
* "then roll back": rollback selects a known compatible version and never a
  revoked one;
* a failed activation keeps the old version available;
* uninstall reports the exact dependents that prevent it.

The "no completed write is replayed" criterion is proven at the seam this
owner controls: the binding identity (derived binding id + verified package
digest + install) is byte-identical across admission → upgrade → resume.
Attempt-level replay protection belongs to the durable-runs spine and is not
re-proven here.
"""

from __future__ import annotations

import json

import pytest

from extensions.test_install_lifecycle import (
    PAYLOAD,
    POLICY,
    SCOPE,
    DeterministicClock,
    RecordingLoader,
    authorize_and_install,
    inspect_default,
    make_service,
)
from maistro.extensions import (
    ExtensionPolicyViolation,
    ExtensionRevoked,
    ExtensionState,
    InMemoryExtensionStore,
    InvalidTransition,
    ManifestRejected,
    RemovalBlocked,
    RollbackRefused,
    UnknownInstall,
    binding_identity,
)
from maistro.extensions.policy import ExtensionPolicyEngine, OrgExtensionPolicy
from maistro.extensions.service import ExtensionInstallService
from maistro.extensions.types import ExtensionPackage, ExtensionScope

V2_PAYLOAD = b"extension-payload-v2"
V3_PAYLOAD = b"extension-payload-v3"
V0_PAYLOAD = b"extension-payload-v0"
EXT = "acme.chart_tools"
OTHER_SCOPE = ExtensionScope(org_id="org-1", workspace_id="ws-2")
READ = ("network.http",)
READ_WRITE = ("network.http", "storage.workspace")


def _digest(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


async def activate(
    service: ExtensionInstallService,
    *,
    version: str,
    payload: bytes,
    permissions: tuple[str, ...] = READ,
    extension_id: str = EXT,
    actor: str = "operator-1",
    scope: ExtensionScope = SCOPE,
    **manifest_kwargs: object,
) -> object:
    """Inspect → authorize → install one candidate; returns the ACTIVE record."""
    record = await inspect_default(
        service,
        extension_id=extension_id,
        version=version,
        permissions=permissions,
        payload=payload,
        scope=scope,
        actor=actor,
        **manifest_kwargs,
    )
    return await authorize_and_install(service, record, payload=payload, actor=actor)


def manifest_document(
    *,
    version: str,
    payload: bytes,
    permissions: tuple[str, ...] = READ,
    api_version: str = "1.0.0",
    entry_points: tuple[dict[str, str], ...] = (
        {"name": "main", "module": "acme_chart.main", "attribute": "activate"},
    ),
    dependencies: tuple[dict[str, str], ...] = (),
    ui: dict[str, list[dict[str, str]]] | None = None,
    extension_id: str = EXT,
) -> bytes:
    document: dict[str, object] = {
        "manifest_version": 1,
        "id": extension_id,
        "name": "Chart Tools",
        "version": version,
        "publisher": "acme",
        "api_version": api_version,
        "permissions": list(permissions),
        "entry_points": [dict(point) for point in entry_points],
        "artifact": {"sha256": _digest(payload), "size": len(payload)},
        "dependencies": [dict(dep) for dep in dependencies],
    }
    if ui is not None:
        document["ui"] = ui
    return json.dumps(document).encode("utf-8")


def package(version: str, payload: bytes, **manifest_kwargs: object) -> ExtensionPackage:
    return ExtensionPackage(
        manifest_bytes=manifest_document(version=version, payload=payload, **manifest_kwargs),  # type: ignore[arg-type]
        payload=payload,
    )


# --------------------------------------------------------------------------
# Preview changed permissions and schema
# --------------------------------------------------------------------------


class TestUpgradePreview:
    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_preview_shows_new_permission_and_every_schema_move(self) -> None:
        service, _store, _loader, _clock = make_service()
        await activate(service, version="1.0.0", payload=PAYLOAD)

        preview = await service.preview_upgrade(
            scope=SCOPE,
            package=package(
                "2.0.0",
                V2_PAYLOAD,
                permissions=READ_WRITE,
                api_version="2.0.0",
                entry_points=(
                    {"name": "main", "module": "acme_chart.main", "attribute": "run"},
                    {"name": "extra", "module": "acme_chart.extra", "attribute": "go"},
                ),
                dependencies=({"id": "acme.lib", "range": "^1.0.0"},),
                ui={"widgets": [{"id": "panel", "host": "home", "title": "Panel"}]},
            ),
        )

        assert preview.current_version == "1.0.0"
        assert preview.candidate_version == "2.0.0"
        assert preview.permissions.new == ("storage.workspace",)
        assert preview.permissions.retained == ("network.http",)
        assert preview.requires_authorization is True
        assert preview.schema.api_version == ("1.0.0", "2.0.0")
        assert preview.schema.entry_points.changed == ("main",)
        assert preview.schema.entry_points.added == ("extra",)
        assert preview.schema.dependencies_added[0].extension_id == "acme.lib"
        assert preview.schema.widgets_added == ("panel",)
        assert preview.schema.artifact_changed is True
        text = preview.describe()
        assert "1.0.0 -> 2.0.0" in text
        assert "storage.workspace" in text and "contract 1.0.0 -> 2.0.0" in text
        assert "entry points retargeted: main" in text and "widgets added: panel" in text

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_preview_of_an_identical_contract_adds_no_authority(self) -> None:
        service, _store, _loader, _clock = make_service()
        await activate(service, version="1.0.0", payload=PAYLOAD)

        preview = await service.preview_upgrade(scope=SCOPE, package=package("1.0.1", V2_PAYLOAD))

        assert preview.permissions.new == ()
        assert preview.requires_authorization is False
        assert preview.schema.changed is True  # the artifact digest moved: a new build
        assert preview.schema.entry_points == preview.schema.entry_points.__class__()
        assert preview.schema.describe() == "artifact digest changed"

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_preview_against_no_active_version_is_a_first_install(self) -> None:
        service, _store, _loader, _clock = make_service()
        preview = await service.preview_upgrade(scope=SCOPE, package=package("1.0.0", PAYLOAD))
        assert preview.current_version is None
        assert preview.current_source_sha256 is None
        assert preview.permissions.new == READ
        assert "first install" in preview.describe()

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_preview_fails_closed_on_a_payload_that_is_not_the_artifact(self) -> None:
        service, _store, _loader, _clock = make_service()
        with pytest.raises(ManifestRejected, match="artifact digest mismatch"):
            await service.preview_upgrade(
                scope=SCOPE,
                package=ExtensionPackage(
                    manifest_bytes=manifest_document(version="2.0.0", payload=V2_PAYLOAD),
                    payload=b"some other bytes entirely",
                ),
            )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_preview_records_nothing_and_runs_nothing(self) -> None:
        service, store, loader, _clock = make_service()
        await activate(service, version="1.0.0", payload=PAYLOAD)
        records_before = {record.install_id for record in await store.records_in_scope(SCOPE)}
        trail_before = len(await store.transitions_for(next(iter(records_before))))

        await service.preview_upgrade(
            scope=SCOPE, package=package("2.0.0", V2_PAYLOAD, permissions=READ_WRITE)
        )

        assert {
            record.install_id for record in await store.records_in_scope(SCOPE)
        } == records_before
        assert len(await store.transitions_for(next(iter(records_before)))) == trail_before
        assert len(loader.calls) == 1  # only the original activation


# --------------------------------------------------------------------------
# Stage per Workspace; refuse activation without authorization;
# a failed activation keeps the old version available
# --------------------------------------------------------------------------


class TestStagedUpgrade:
    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_broader_v2_cannot_activate_without_authorization(self) -> None:
        """AC-3: stage v2 with a broader permission; refuse activation."""
        service, _store, loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        run = await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")

        staged = await inspect_default(
            service, version="2.0.0", permissions=READ_WRITE, payload=V2_PAYLOAD
        )
        assert staged.state is ExtensionState.AWAITING_AUTHORIZATION
        assert staged.authority_delta == ("storage.workspace",)
        with pytest.raises(InvalidTransition, match="awaiting_authorization"):
            await service.install(
                staged.install_id, actor="operator-1", scope=SCOPE, payload=V2_PAYLOAD
            )
        assert len(loader.calls) == 1
        # v1 keeps serving: new admissions and the bound Run both resolve it.
        assert (await service.active(SCOPE, EXT)).install_id == v1.install_id  # type: ignore[union-attr]
        assert (
            await service.bind_run(SCOPE, EXT, run_id="run-2", actor="agent-1")
        ).install_id == v1.install_id  # type: ignore[union-attr]
        assert (await service.resolve_run(SCOPE, EXT, run_id="run-1")) == run

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_failed_activation_keeps_the_old_version_available(self) -> None:
        service, _store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        run = await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")

        # The host loader starts failing for the next activation.
        service._loader = RecordingLoader(fail=True)  # type: ignore[assignment]
        staged = await inspect_default(service, version="2.0.0", payload=V2_PAYLOAD)
        await service.authorize(
            staged.install_id, actor="operator-1", scope=SCOPE, approve=True, reason="go"
        )
        with pytest.raises(Exception, match="recorded FAILED"):
            await service.install(
                staged.install_id, actor="operator-1", scope=SCOPE, payload=V2_PAYLOAD
            )
        failed = await service.get(staged.install_id, scope=SCOPE)
        assert failed.state is ExtensionState.FAILED
        assert "simulated activation crash" in (failed.failure_reason or "")

        active = await service.active(SCOPE, EXT)
        assert active is not None and active.install_id == v1.install_id  # type: ignore[union-attr]
        assert active.state is ExtensionState.ACTIVE
        assert (await service.resolve_run(SCOPE, EXT, run_id="run-1")) == run
        assert (
            await service.bind_run(SCOPE, EXT, run_id="run-2", actor="agent-1")
        ).version == "1.0.0"

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_staging_is_per_workspace(self) -> None:
        service, _store, _loader, _clock = make_service()
        await activate(service, version="1.0.0", payload=PAYLOAD, scope=SCOPE)
        await activate(service, version="1.0.0", payload=PAYLOAD, scope=OTHER_SCOPE)

        staged = await inspect_default(
            service, version="2.0.0", permissions=READ_WRITE, payload=V2_PAYLOAD, scope=SCOPE
        )
        await authorize_and_install(service, staged, payload=V2_PAYLOAD)

        assert (await service.active(SCOPE, EXT)).version == "2.0.0"  # type: ignore[union-attr]
        assert (await service.active(OTHER_SCOPE, EXT)).version == "1.0.0"  # type: ignore[union-attr]
        preview = await service.preview_upgrade(
            scope=OTHER_SCOPE, package=package("2.0.0", V2_PAYLOAD, permissions=READ_WRITE)
        )
        assert preview.current_version == "1.0.0"


# --------------------------------------------------------------------------
# Pause on v1, activate v2, resume v1 — pinned Runs
# --------------------------------------------------------------------------


class TestPinnedRunUpgrades:
    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_new_admissions_switch_and_the_paused_run_keeps_v1(self) -> None:
        """AC-3: with approval, direct new work to v2 and resume v1."""
        service, _store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        paused = await service.bind_run(SCOPE, EXT, run_id="run-paused", actor="agent-1")
        assert paused.install_id == v1.install_id
        assert paused.artifact_sha256 == _digest(PAYLOAD)
        assert paused.contract_version == "1.0.0"
        assert paused.binding_id == binding_identity(SCOPE, EXT, "run-paused", v1.install_id)

        v2 = await activate(service, version="2.0.0", payload=V2_PAYLOAD)
        # New admissions go to v2, atomically: the pointer moved once.
        fresh = await service.bind_run(SCOPE, EXT, run_id="run-fresh", actor="agent-1")
        assert fresh.install_id == v2.install_id
        assert fresh.artifact_sha256 == _digest(V2_PAYLOAD)
        assert fresh.binding_id != paused.binding_id
        # The paused Run resumes on exactly its prior selection.
        resumed = await service.resolve_run(SCOPE, EXT, run_id="run-paused")
        assert resumed == paused
        assert resumed.version == "1.0.0"
        assert (await service.get(v1.install_id, scope=SCOPE)).state is ExtensionState.SUPERSEDED
        assert (await service.active(SCOPE, EXT)).install_id == v2.install_id  # type: ignore[union-attr]

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_no_completed_write_is_replayed_the_binding_identity_never_changes(
        self,
    ) -> None:
        """The idempotency handle a Run's completed writes carry is stable."""
        store = InMemoryExtensionStore()
        service, store, _loader, _clock = make_service(store=store)
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        admitted = await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")

        # Re-admitting the same Run returns the same binding — never a second
        # one, never a fresh key.
        again = await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")
        assert again == admitted
        rows = await store.bindings_for_record(SCOPE, EXT, v1.install_id)
        assert [row.run_id for row in rows] == ["run-1"]
        binds = [
            t
            for t in await service.transitions(v1.install_id, scope=SCOPE)
            if "bound to" in t.reason
        ]
        assert len(binds) == 1 and binds[0].actor == "agent-1"

        await activate(service, version="2.0.0", payload=V2_PAYLOAD)
        # A restart over the same store (new service instance) resolves the
        # identical selection: the binding is durable evidence, not memory.
        restarted = ExtensionInstallService(
            store,
            loader=RecordingLoader(),
            trust_policy=POLICY,
            platform_api_version="1.0.0",
            clock=DeterministicClock(),
        )
        resumed = await restarted.resolve_run(SCOPE, EXT, run_id="run-1")
        assert resumed == admitted
        assert resumed.binding_id == admitted.binding_id
        assert resumed.artifact_sha256 == _digest(PAYLOAD)
        assert resumed.install_id == v1.install_id
        assert await restarted.resolve_run(SCOPE, EXT, run_id="run-1") == resumed
        assert await restarted.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1") == admitted

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_binding_needs_an_active_version_and_an_accountable_actor(self) -> None:
        service, _store, _loader, _clock = make_service()
        with pytest.raises(UnknownInstall, match="no active extension"):
            await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")
        await activate(service, version="1.0.0", payload=PAYLOAD)
        with pytest.raises(ValueError, match="actor"):
            await service.bind_run(SCOPE, EXT, run_id="run-1", actor="  ")
        with pytest.raises(ValueError, match="run_id"):
            await service.bind_run(SCOPE, EXT, run_id=" ", actor="agent-1")
        with pytest.raises(UnknownInstall):
            await service.resolve_run(SCOPE, EXT, run_id="never-bound")

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_resolution_is_scope_checked_and_policy_checked(self) -> None:
        service, _store, _loader, _clock = make_service()
        await activate(service, version="1.0.0", payload=PAYLOAD)
        await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")
        with pytest.raises(UnknownInstall):
            await service.resolve_run(OTHER_SCOPE, EXT, run_id="run-1")

        # A fresh security check on every resolution: a policy that now denies
        # the extension refuses the resume, and the decision is on the
        # policy audit trail under the Run's actor.
        engine = ExtensionPolicyEngine()
        service._policy = engine  # type: ignore[assignment]
        await engine.set_org_policy(
            OrgExtensionPolicy(org_id="org-1", denied_extensions=frozenset({EXT})),
            actor="operator-2",
        )
        with pytest.raises(ExtensionPolicyViolation, match="deny"):
            await service.resolve_run(SCOPE, EXT, run_id="run-1")
        decisions = [e for e in engine.audit_events("org-1") if e.actor == "run:run-1"]
        assert decisions and decisions[-1].detail.startswith(f"{EXT}@1.0.0")

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_a_suspended_version_resolves_nothing_until_resumed_same_binding(
        self,
    ) -> None:
        service, _store, _loader, _clock = make_service()
        await activate(service, version="1.0.0", payload=PAYLOAD)
        admitted = await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")

        disabled = await service.disable(SCOPE, EXT, actor="operator-1", reason="pause on v1")
        assert disabled.state is ExtensionState.DISABLED
        with pytest.raises(InvalidTransition, match="disabled; resume"):
            await service.resolve_run(SCOPE, EXT, run_id="run-1")

        await service.resume(
            disabled.install_id,
            actor="operator-1",
            scope=SCOPE,
            payload=PAYLOAD,
            reason="audit hold lifted",
        )
        assert await service.resolve_run(SCOPE, EXT, run_id="run-1") == admitted

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_release_ends_the_binding_and_is_audited(self) -> None:
        service, _store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")

        released = await service.release_run(
            SCOPE, EXT, run_id="run-1", actor="agent-1", reason="run completed"
        )
        assert released is not None and released.released_at is not None and not released.live
        assert (
            await service.release_run(SCOPE, EXT, run_id="run-1", actor="a", reason="again")
            == released
        )
        assert await service.release_run(SCOPE, EXT, run_id="nobody", actor="a", reason="x") is None
        with pytest.raises(UnknownInstall):
            await service.resolve_run(SCOPE, EXT, run_id="run-1")
        trail = await service.transitions(v1.install_id, scope=SCOPE)
        assert sum(1 for t in trail if "released" in t.reason) == 1
        assert (await service.dependents(v1.install_id, scope=SCOPE)).empty


# --------------------------------------------------------------------------
# Revoke a pinned version — revocation overrides every pin
# --------------------------------------------------------------------------


class TestRevocation:
    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_revoking_the_version_a_run_is_pinned_to_rejects_the_stale_handle(
        self,
    ) -> None:
        """AC-3: revoke v1 and reject a stale handle."""
        service, store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")
        await activate(service, version="2.0.0", payload=V2_PAYLOAD)
        assert (await service.resolve_run(SCOPE, EXT, run_id="run-1")).version == "1.0.0"

        revoked = await service.revoke(
            v1.install_id, actor="operator-9", scope=SCOPE, reason="CVE-2099-0001 in 1.0.0"
        )

        assert revoked.state is ExtensionState.REVOKED
        with pytest.raises(ExtensionRevoked, match="stale handle"):
            await service.resolve_run(SCOPE, EXT, run_id="run-1")
        # Re-binding the Run is not a silent way around it either.
        with pytest.raises(ExtensionRevoked, match="void"):
            await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")
        rows = await store.bindings_for_record(SCOPE, EXT, v1.install_id)
        assert [row.voided for row in rows] == [True]
        trail = await service.transitions(v1.install_id, scope=SCOPE)
        last = trail[-1]
        assert last.to_state is ExtensionState.REVOKED and last.actor == "operator-9"
        assert "CVE-2099-0001" in last.reason
        assert "1 run binding(s) overridden: run-1" in last.reason
        # The active v2 and its admissions are untouched.
        assert (await service.active(SCOPE, EXT)).version == "2.0.0"  # type: ignore[union-attr]
        assert (
            await service.bind_run(SCOPE, EXT, run_id="run-3", actor="agent-1")
        ).version == "2.0.0"

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_revocation_overrides_the_operator_pin_and_the_active_pointer(self) -> None:
        service, _store, loader, _clock = make_service()
        v2 = await activate(service, version="2.0.0", payload=V2_PAYLOAD)
        pinned = await service.pin(v2.install_id, actor="op", scope=SCOPE, reason="freeze")
        assert pinned.pinned is True

        revoked = await service.revoke(v2.install_id, actor="op", scope=SCOPE, reason="emergency")

        assert revoked.pinned is False and revoked.pinned_by is None
        assert await service.pinned_record(SCOPE, EXT) is None
        assert await service.active(SCOPE, EXT) is None
        trail = await service.transitions(v2.install_id, scope=SCOPE)
        assert "operator pin overridden" in trail[-1].reason
        with pytest.raises(UnknownInstall, match="no active extension"):
            await service.bind_run(SCOPE, EXT, run_id="run-1", actor="agent-1")
        # No entry point revives it, and rollback never names it.
        with pytest.raises(InvalidTransition, match="REVOKED"):
            await service.resume(
                v2.install_id, actor="op", scope=SCOPE, payload=V2_PAYLOAD, reason="try"
            )
        assert len(loader.calls) == 1

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_revoked_version_is_no_rollback_destination(self) -> None:
        service, _store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        await activate(service, version="2.0.0", payload=V2_PAYLOAD)
        await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason="bad")
        with pytest.raises(InvalidTransition, match=r"REVOKED.*known compatible version"):
            await service.rollback(
                SCOPE, EXT, actor="op", payload=PAYLOAD, reason="back", to_install_id=v1.install_id
            )
        assert (await service.active(SCOPE, EXT)).version == "2.0.0"  # type: ignore[union-attr]

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_revocation_is_never_refused_by_dependents_but_uninstall_is(self) -> None:
        service, _store, _loader, _clock = make_service()
        lib = await activate(service, extension_id="acme.lib", version="1.0.0", payload=PAYLOAD)
        app = await activate(
            service,
            version="1.0.0",
            payload=V2_PAYLOAD,
            dependencies=({"id": "acme.lib", "range": "^1.0.0"},),
        )
        assert app is not None

        revoked = await service.revoke(
            lib.install_id, actor="op", scope=SCOPE, reason="library compromised"
        )
        assert revoked.state is ExtensionState.REVOKED
        # The saved definition still requires it, so removal stays refused —
        # the emergency stops execution; cleanup respects dependencies.
        with pytest.raises(RemovalBlocked, match=r"acme\.chart_tools 1\.0\.0"):
            await service.remove(lib.install_id, actor="op", scope=SCOPE, reason="cleanup")
        listing = await service.dependents(lib.install_id, scope=SCOPE)
        assert [record.extension_id for record in listing.saved] == [EXT]
        assert listing.active_runs == ()

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_revocation_discipline_idempotence_and_refusals(self) -> None:
        service, _store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        staged = await inspect_default(service, version="2.0.0", payload=V2_PAYLOAD)
        denied = await inspect_default(service, version="3.0.0", payload=V3_PAYLOAD)
        await service.authorize(
            denied.install_id, actor="op", scope=SCOPE, approve=False, reason="no"
        )

        with pytest.raises(ValueError, match="actor"):
            await service.revoke(v1.install_id, actor=" ", scope=SCOPE, reason="x")
        with pytest.raises(ValueError, match="reason"):
            await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason=" ")
        with pytest.raises(InvalidTransition, match=r"holds or held authority"):
            await service.revoke(staged.install_id, actor="op", scope=SCOPE, reason="x")
        with pytest.raises(InvalidTransition):
            await service.revoke(denied.install_id, actor="op", scope=SCOPE, reason="x")
        with pytest.raises(UnknownInstall):
            await service.revoke(v1.install_id, actor="op", scope=OTHER_SCOPE, reason="x")

        first = await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason="x")
        trail = await service.transitions(v1.install_id, scope=SCOPE)
        again = await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason="again")
        assert again == first
        assert len(await service.transitions(v1.install_id, scope=SCOPE)) == len(trail)
        with pytest.raises(InvalidTransition):
            await service.revoke(
                (
                    await service.remove(v1.install_id, actor="op", scope=SCOPE, reason="now")
                ).install_id,
                actor="op",
                scope=SCOPE,
                reason="after removal",
            )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_revoked_record_still_uninstalls_through_the_janitor(self) -> None:
        class Spy:
            def __init__(self) -> None:
                self.purged: list[str] = []

            async def purge(self, record: object) -> tuple[str, ...]:
                self.purged.append(record.install_id)  # type: ignore[attr-defined]
                return ("owned:cache",)

        spy = Spy()
        service, _store, _loader, _clock = make_service()
        service._janitor = spy  # type: ignore[assignment]
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason="bad")
        removed = await service.remove(v1.install_id, actor="op", scope=SCOPE, reason="cleanup")
        assert removed.state is ExtensionState.REMOVED
        assert spy.purged == [v1.install_id]
        assert "owned:cache" in (await service.transitions(v1.install_id, scope=SCOPE))[-1].reason


# --------------------------------------------------------------------------
# Then roll back — selecting a known compatible version
# --------------------------------------------------------------------------


class TestRollbackAfterRevocation:
    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_rollback_skips_the_revoked_version_and_lands_on_a_compatible_one(
        self,
    ) -> None:
        """AC-4: roll back new admissions to a compatible version."""
        service, _store, loader, _clock = make_service()
        v0 = await activate(service, version="1.0.0", payload=V0_PAYLOAD)
        v1 = await activate(service, version="1.1.0", payload=PAYLOAD)
        await service.bind_run(SCOPE, EXT, run_id="run-on-v1", actor="agent-1")
        v2 = await activate(service, version="1.2.0", payload=V2_PAYLOAD)
        await service.bind_run(SCOPE, EXT, run_id="run-on-v2", actor="agent-1")
        await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason="bad build")
        loader.calls.clear()

        rolled = await service.rollback(
            SCOPE, EXT, actor="op", payload=V0_PAYLOAD, reason="leave 1.2.0"
        )

        assert rolled.install_id == v0.install_id and rolled.state is ExtensionState.ACTIVE
        assert [call[0] for call in loader.calls] == [v0.install_id]  # v1 never loaded
        assert (await service.get(v2.install_id, scope=SCOPE)).state is ExtensionState.SUPERSEDED
        # Subsequent admissions go to the compatible version.
        assert (
            await service.bind_run(SCOPE, EXT, run_id="run-new", actor="agent-1")
        ).version == "1.0.0"
        with pytest.raises(ExtensionRevoked):
            await service.resolve_run(SCOPE, EXT, run_id="run-on-v1")
        # A Run on the just-superseded v2 keeps its selection: no silent move.
        assert (
            await service.resolve_run(SCOPE, EXT, run_id="run-on-v2")
        ).install_id == v2.install_id

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_rollback_with_only_a_revoked_candidate_refuses_and_touches_nothing(
        self,
    ) -> None:
        service, _store, loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        v2 = await activate(service, version="2.0.0", payload=V2_PAYLOAD)
        await service.revoke(v1.install_id, actor="op", scope=SCOPE, reason="bad")
        trail_before = len(await service.transitions(v2.install_id, scope=SCOPE))
        loader.calls.clear()

        with pytest.raises(InvalidTransition, match="no SUPERSEDED record"):
            await service.rollback(SCOPE, EXT, actor="op", payload=PAYLOAD, reason="back")
        active = await service.active(SCOPE, EXT)
        assert active is not None and active.install_id == v2.install_id
        assert len(await service.transitions(v2.install_id, scope=SCOPE)) == trail_before
        assert loader.calls == []

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_rollback_gates_still_apply_to_the_selected_version(self) -> None:
        service, _store, _loader, _clock = make_service()
        narrow = await activate(service, version="1.0.0", payload=V0_PAYLOAD)
        wide = await activate(service, version="1.1.0", payload=PAYLOAD, permissions=READ_WRITE)
        await activate(service, version="1.2.0", payload=V2_PAYLOAD)
        await service.revoke(wide.install_id, actor="op", scope=SCOPE, reason="over-broad")
        # Only the narrow 1.0.0 is left as a candidate: it passes the gates.
        assert (
            await service.rollback(SCOPE, EXT, actor="op", payload=V0_PAYLOAD, reason="x")
        ).install_id == narrow.install_id
        # A named, superseded target that broadens authority is still refused.
        wide_again = await activate(
            service, version="1.3.0", payload=V3_PAYLOAD, permissions=READ_WRITE
        )
        await activate(service, version="1.4.0", payload=V0_PAYLOAD)
        assert (
            await service.get(wide_again.install_id, scope=SCOPE)
        ).state is ExtensionState.SUPERSEDED
        with pytest.raises(RollbackRefused, match=r"storage\.workspace"):
            await service.rollback(
                SCOPE,
                EXT,
                actor="op",
                payload=V3_PAYLOAD,
                reason="x",
                to_install_id=wide_again.install_id,
            )
        assert wide is not None


# --------------------------------------------------------------------------
# Uninstall reports exact dependents
# --------------------------------------------------------------------------


class TestUninstallReportsExactDependents:
    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_remove_lists_every_saved_and_active_dependent_exactly(self) -> None:
        """AC-4: an uninstall lists exactly the dependencies that prevent it."""
        janitor = RecordingJanitor()
        service, _store, _loader, _clock = make_service()
        service._janitor = janitor  # type: ignore[assignment]
        lib = await activate(service, extension_id="acme.lib", version="1.4.0", payload=PAYLOAD)
        reports = await activate(
            service,
            extension_id="acme.reports",
            version="2.0.0",
            payload=V2_PAYLOAD,
            dependencies=({"id": "acme.lib", "range": "^1.0.0"},),
        )
        sheets = await activate(
            service,
            extension_id="acme.sheets",
            version="0.3.0",
            payload=V3_PAYLOAD,
            dependencies=({"id": "acme.lib", "range": "1.4.0"},),
        )
        await service.bind_run(SCOPE, "acme.lib", run_id="run-a", actor="agent-1")
        await service.bind_run(SCOPE, "acme.lib", run_id="run-b", actor="agent-1")
        trail_before = {
            record.install_id: len(await service.transitions(record.install_id, scope=SCOPE))
            for record in (lib, reports, sheets)  # type: ignore[union-attr]
        }

        with pytest.raises(RemovalBlocked) as refused:
            await service.remove(lib.install_id, actor="op", scope=SCOPE, reason="cleanup")

        listing = refused.value.dependents
        assert [(r.extension_id, r.version) for r in listing.saved] == [
            ("acme.reports", "2.0.0"),
            ("acme.sheets", "0.3.0"),
        ]
        assert sorted(b.run_id for b in listing.active_runs) == ["run-a", "run-b"]
        text = str(refused.value)
        assert "4 dependent(s)" in text
        assert f"acme.reports 2.0.0 (install {reports.install_id}) requires acme.lib ^1.0.0" in text  # type: ignore[union-attr]
        assert f"acme.sheets 0.3.0 (install {sheets.install_id}) requires acme.lib 1.4.0" in text  # type: ignore[union-attr]
        assert (
            "run run-a is bound to acme.lib 1.4.0" in text
            and "run run-b is bound to acme.lib 1.4.0" in text
        )
        # Nothing was touched: no transition anywhere, no janitor run.
        for record in (lib, reports, sheets):  # type: ignore[union-attr]
            assert (
                len(await service.transitions(record.install_id, scope=SCOPE))
                == trail_before[record.install_id]
            )
        assert (await service.get(lib.install_id, scope=SCOPE)).state is ExtensionState.ACTIVE
        assert janitor.purged == []

        # Acting on the list, in order, unblocks the removal.
        for dependent in (reports, sheets):  # type: ignore[union-attr]
            await service.remove(dependent.install_id, actor="op", scope=SCOPE, reason="retire")
        for run_id in ("run-a", "run-b"):
            await service.release_run(
                SCOPE, "acme.lib", run_id=run_id, actor="agent-1", reason="done"
            )
        assert (await service.dependents(lib.install_id, scope=SCOPE)).empty
        removed = await service.remove(lib.install_id, actor="op", scope=SCOPE, reason="cleanup")
        assert removed.state is ExtensionState.REMOVED
        # The janitor ran for the two dependents first, then for the lib.
        assert janitor.purged == [reports.install_id, sheets.install_id, lib.install_id]  # type: ignore[list-item, union-attr]

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_only_live_records_whose_range_matches_are_dependents(self) -> None:
        service, _store, _loader, _clock = make_service()
        lib_two = await activate(
            service, extension_id="acme.lib", version="2.0.0", payload=V2_PAYLOAD
        )
        # Depends on the 2.x line only; installed while 2.0.0 was active.
        future = await activate(
            service,
            extension_id="acme.future",
            version="1.0.0",
            payload=V3_PAYLOAD,
            dependencies=({"id": "acme.lib", "range": "^2.0.0"},),
        )
        # A second lib version becomes active: the 2.0.0 record is superseded
        # but still live, and it — not 1.4.0 — is what acme.future requires.
        lib_one_four = await activate(
            service, extension_id="acme.lib", version="1.4.0", payload=PAYLOAD
        )
        assert (await service.get(future.install_id, scope=SCOPE)).state is ExtensionState.ACTIVE  # type: ignore[union-attr]
        # Denied at authorization → holds nothing.
        staged = await inspect_default(
            service,
            extension_id="acme.denied",
            version="1.0.0",
            payload=V0_PAYLOAD,
            dependencies=({"id": "acme.lib", "range": "*"},),
        )
        await service.authorize(
            staged.install_id, actor="op", scope=SCOPE, approve=False, reason="no"
        )
        # Revoked → requires nothing.
        revoked = await activate(
            service,
            extension_id="acme.revoked",
            version="1.0.0",
            payload=V0_PAYLOAD,
            dependencies=({"id": "acme.lib", "range": "*"},),
        )
        await service.revoke(revoked.install_id, actor="op", scope=SCOPE, reason="bad")
        # Another workspace's record never leaks into this scope's list: the
        # dependency is active there too, so that record is live — and still
        # invisible from ws-1's inventory.
        await activate(
            service, extension_id="acme.lib", version="1.4.0", payload=PAYLOAD, scope=OTHER_SCOPE
        )
        await activate(
            service,
            extension_id="acme.elsewhere",
            version="1.0.0",
            payload=PAYLOAD,
            scope=OTHER_SCOPE,
            dependencies=({"id": "acme.lib", "range": "*"},),
        )
        foreign = await service.active(OTHER_SCOPE, "acme.elsewhere")
        assert foreign is not None and foreign.state is ExtensionState.ACTIVE

        listing = await service.dependents(lib_one_four.install_id, scope=SCOPE)
        assert listing.saved == () and listing.active_runs == ()
        assert listing.describe() == ""
        # The version the range *does* admit is held by exactly that dependent.
        two_listing = await service.dependents(lib_two.install_id, scope=SCOPE)  # type: ignore[union-attr]
        assert [record.extension_id for record in two_listing.saved] == ["acme.future"]
        with pytest.raises(UnknownInstall):
            await service.dependents(lib_one_four.install_id, scope=OTHER_SCOPE)

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    async def test_released_or_voided_runs_are_not_active_dependents(self) -> None:
        service, _store, _loader, _clock = make_service()
        v1 = await activate(service, version="1.0.0", payload=PAYLOAD)
        await service.bind_run(SCOPE, EXT, run_id="run-done", actor="agent-1")
        await service.bind_run(SCOPE, EXT, run_id="run-live", actor="agent-1")
        await service.release_run(SCOPE, EXT, run_id="run-done", actor="agent-1", reason="finished")
        listing = await service.dependents(v1.install_id, scope=SCOPE)
        assert [b.run_id for b in listing.active_runs] == ["run-live"]


class RecordingJanitor:
    def __init__(self) -> None:
        self.purged: list[str] = []

    async def purge(self, record: object) -> tuple[str, ...]:
        self.purged.append(record.install_id)  # type: ignore[attr-defined]
        return ()
