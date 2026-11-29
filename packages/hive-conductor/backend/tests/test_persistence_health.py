"""#333: health reports what persistence actually is, and a failed or
partially-failed durable-state foundation never leaves mixed authorities
behind.

Two contracts are pinned here, both on top of the acknowledged-write
semantics already proven in `test_state_commit_acknowledgement.py`:

- **Outcome visibility** — `/health` must report, per state family, the
  actual storage backend, the last initialization/write failure (as an
  outcome record: exception class and time, never refusal text — /health is
  unauthenticated and refusal text can echo payloads), and whether the
  family has recovered since. A mode label alone can go stale: a family
  whose acknowledged write just failed must not keep presenting itself as
  healthy, and one that recovered must not stay branded failed forever.
- **No mixed authorities** — foundation startup binds stores before it loads
  them, so a failure part-way must leave behind exactly what it found: every
  state family back on its one explicit pre-init backend. Initialization
  failures of every forcing class (unwritable path, bad migration, import
  failure, partial binding failure) fail closed with the bindings restored,
  and health afterwards claims no durability for anything.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from models.schemas import Mission
from services import (
    persistence_health,
    profile_store,
    registration_policy,
    settings_store,
)

from maistro.state import PersistedStore, State

pytestmark = [pytest.mark.contract("behavioral")]


# The tests below drive the process-global store caches. Snapshot everything
# the foundation (and the acknowledged writes) touch, and restore on teardown,
# so no later test inherits this file's bindings or its tmp databases.
_SNAPSHOT_STORES = (*stores._all_model_stores, *stores._all_json_stores)


@pytest.fixture()
def clean_health_state():
    persistence_health.reset_for_tests()
    yield
    persistence_health.reset_for_tests()


@pytest.fixture()
def snapshot_stores():
    saved_data = {store: dict(store._data) for store in _SNAPSHOT_STORES}
    saved_attrs = {store: store._persisted for store in _SNAPSHOT_STORES}
    saved_persisted = stores._persisted
    yield
    for store, data in saved_data.items():
        # Restore INTO the existing mapping, never rebind it: `audit_log`'s
        # `_data` is audit_query's indexed `_AuditRows` mapper, not a plain
        # dict, and rebinding it to the snapshot dict would downgrade every
        # later indexed audit read (`page_rows` -> `.select`) to a dict with
        # no `.select` — poisoning the rest of the suite, not just this file.
        store._data.clear()
        store._data.update(data)
    for store, attr in saved_attrs.items():
        store._persisted = attr
    stores._persisted = saved_persisted


@pytest.fixture()
def sqlite_persistence(tmp_path: Path, snapshot_stores: None):
    """Real State + PersistedStore wired into every Conductor store family."""
    db = tmp_path / "state.db"
    state = State(db_path=str(db))
    persisted = PersistedStore(state)
    persisted.initialize()
    stores.configure_persistence(persisted, {"engine": "sqlite", "path": str(db)})
    settings_store.reset(store=settings_store.PersistedSettingsRecordStore(persisted))
    profile_store.reset(store=profile_store.PersistedProfileRecordStore(persisted))
    registration_policy.reset(store=registration_policy.PersistedRegistrationRecordStore(persisted))
    yield state, persisted, db
    settings_store.reset()
    profile_store.reset()
    registration_policy.reset()
    stores.configure_persistence(None)
    state.close()


class _CommitFailingConnection:
    """Delegates to a real connection; ``commit()`` fails for one store.

    Same isolation trick as `test_state_commit_acknowledgement.py`: the
    failure is scoped to transactions that wrote the given store, so an
    unrelated acknowledged write (the auth middleware's session refresh)
    still commits and the write under test really reaches its route.
    """

    def __init__(self, real: sqlite3.Connection, store_name: str) -> None:
        self._real = real
        self._store_name = store_name
        self._touches_store = False

    def execute(self, sql: str, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        for parameters in (*args, *kwargs.values()):
            values = parameters.values() if isinstance(parameters, dict) else parameters
            if any(value == self._store_name for value in values if isinstance(value, str)):
                self._touches_store = True
        return self._real.execute(sql, *args, **kwargs)

    def rollback(self) -> None:
        self._touches_store = False
        self._real.rollback()

    def commit(self) -> None:
        if self._touches_store:
            self._touches_store = False
            raise sqlite3.OperationalError("simulated commit failure")
        self._real.commit()


def _mission(key: str) -> Mission:
    moment = datetime.now(UTC)
    return Mission(
        id=key,
        user_id="system",
        name=f"health probe {key}",
        description="persistence-health probe",
        status="running",
        priority="medium",
        created_at=moment,
        updated_at=moment,
        progress=0.0,
        steps_total=1,
        steps_completed=0,
        assigned_agents=[],
        tags=[],
        metadata={},
    )


def _settings_for(tmp_path: Path, db_path: str) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        conductor_data_dir=str(tmp_path),
        conductor_vault_path="",
        conductor_identity_path="",
        conductor_state_db=db_path,
        conductor_admin_public_key="",
        conductor_user_public_key="",
        session_cookie_secure=True,
        allow_insecure_transport=False,
    )


class TestHealthReportsTheActualBackend:
    def test_the_store_snapshot_fixture_runs_to_completion(self, snapshot_stores: None) -> None:
        """Runs snapshot_stores through its full teardown; the invariant its
        restore must preserve is pinned by the test that follows this one."""

    def test_the_audit_mapper_survives_the_store_snapshot(self) -> None:
        """snapshot_stores must restore `audit_log._data` as audit_query's
        indexed `_AuditRows` mapper — rebinding it to the snapshot dict would
        downgrade every later indexed audit read (`page_rows` -> `.select`)
        to a dict with no `.select`, poisoning the rest of the suite."""
        from services.audit_query import IndexedAuditStore, _AuditRows

        assert isinstance(stores.audit_log, IndexedAuditStore)
        assert isinstance(stores.audit_log._data, _AuditRows)

    def test_a_configured_backend_is_described_not_inferred(
        self, sqlite_persistence: tuple[State, PersistedStore, Path], clean_health_state: None
    ) -> None:
        """`backend` names the engine the live State rides — derived from the
        store itself, never from configuration (a store bound to one file must
        not be described as riding another)."""
        _state, _persisted, db = sqlite_persistence
        client = TestClient(app)

        persistence = client.get("/health").json()["persistence"]

        assert persistence["backend"] == {"engine": "sqlite", "path": str(db)}
        assert persistence["ack"] == "state-commit"

    def test_memory_mode_reports_no_backend_and_never_a_durable_one(
        self, clean_health_state: None
    ) -> None:
        stores.configure_persistence(None)
        settings_store.reset()
        profile_store.reset()
        registration_policy.reset()
        client = TestClient(app)

        persistence = client.get("/health").json()["persistence"]

        assert persistence["backend"] is None
        assert persistence["ack"] == "process-memory"

    def test_the_descriptor_is_the_wired_file_even_when_configuration_names_another(
        self, tmp_path: Path, clean_health_state: None, snapshot_stores: None, monkeypatch: Any
    ) -> None:
        """The descriptor is recorded at the wiring seam from the db_path the
        live State was constructed with (#333) — configuration naming another
        file cannot make /health describe the store as riding it."""
        import routes.health as health_module

        wired = tmp_path / "wired.db"
        decoy = tmp_path / "configured.db"
        state = State(db_path=str(wired))
        persisted = PersistedStore(state)
        persisted.initialize()
        stores.configure_persistence(persisted, {"engine": "sqlite", "path": str(wired)})
        configured_settings = health_module.get_settings().model_copy(
            update={"conductor_state_db": str(decoy)}
        )
        monkeypatch.setattr(health_module, "get_settings", lambda: configured_settings)
        try:
            client = TestClient(app)

            persistence = client.get("/health").json()["persistence"]
        finally:
            state.close()

        assert persistence["backend"] == {"engine": "sqlite", "path": str(wired)}
        assert decoy.name not in str(persistence["backend"])


class TestHealthReportsWriteErrorsAndRecovery:
    def test_a_failed_acknowledged_write_is_recorded_and_visible(
        self, sqlite_persistence: tuple[State, PersistedStore, Path], clean_health_state: None
    ) -> None:
        """A commit that breaks must reach /health as this family's write
        failure — the durable-ack mode label alone would keep claiming the
        family is fine."""
        state, _, _ = sqlite_persistence
        refused = _mission("m-health-refused")

        real = state._writer
        assert real is not None
        state._writer = _CommitFailingConnection(real, "missions")  # type: ignore[assignment]
        try:
            with pytest.raises(sqlite3.OperationalError, match="simulated commit failure"):
                stores.missions[refused.id] = refused
        finally:
            state._writer = real

        assert stores.missions.get(refused.id) is None, "memory adopted a refused write"

        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]

        entries = persistence["errors"]["model_json_stores"]
        assert entries[-1]["error_class"] == "OperationalError"
        assert entries[-1]["phase"] == "write"
        assert persistence["recovery"]["model_json_stores"] == "write-failed"
        # The family still reports its configured mode truthfully; what changed
        # is the recorded outcome, not the acknowledgement contract.
        assert persistence["families"]["model_json_stores"] == "durable-ack"

    def test_a_successful_write_after_a_failure_reports_recovered(
        self, sqlite_persistence: tuple[State, PersistedStore, Path], clean_health_state: None
    ) -> None:
        """Recovery is defined by outcomes: one acknowledged write after a
        failure flips the family to `recovered` — and the last error stays
        visible as history, not as the current state."""
        state, _, _ = sqlite_persistence
        refused, landed = _mission("m-still-refused"), _mission("m-recovered")

        real = state._writer
        assert real is not None
        state._writer = _CommitFailingConnection(real, "missions")  # type: ignore[assignment]
        try:
            with pytest.raises(sqlite3.OperationalError):
                stores.missions[refused.id] = refused
        finally:
            state._writer = real

        stores.missions[landed.id] = landed  # acknowledged: durable on return

        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]

        assert persistence["recovery"]["model_json_stores"] == "recovered"
        assert persistence["errors"]["model_json_stores"][-1]["error_class"] == "OperationalError"

    def test_a_settings_write_failure_is_recorded_against_its_family(
        self, sqlite_persistence: tuple[State, PersistedStore, Path], clean_health_state: None
    ) -> None:
        """Each record-store family reports its own failures: a refused
        settings write (typed `SettingsPersistenceError` to the caller) is
        visible under `settings`, without touching the other families."""
        from models.schemas import SettingsModel
        from services.settings_store import SettingsPersistenceError

        _state, _, _ = sqlite_persistence

        class _RefusingStore:
            durable = True

            def read(self) -> str | None:
                return None

            def write(self, document: str) -> None:
                raise sqlite3.OperationalError("settings store refusal")

        settings_store.reset(store=_RefusingStore())  # type: ignore[arg-type]
        try:
            with pytest.raises(SettingsPersistenceError):
                settings_store.save(SettingsModel(default_model="refused-model"))
        finally:
            settings_store.reset()

        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]

        # The witness wraps the store seam, so the class it records is the
        # typed error the caller actually receives.
        assert persistence["errors"]["settings"][-1]["error_class"] == "SettingsPersistenceError"
        assert persistence["recovery"]["settings"] == "write-failed"
        # The other families are untouched witnesses of their own outcomes.
        assert persistence["recovery"]["profiles"] == "ok"
        assert persistence["recovery"]["registration_policy"] == "ok"

    def test_a_profile_delete_the_store_refuses_is_recorded_against_its_family(
        self, clean_health_state: None
    ) -> None:
        """A delete whose store refuses outright is a failed durable write,
        not a silent downgrade: the caller gets the typed
        `ProfilePersistenceError` (the store's own refusal as its cause) and
        health records the failure under `profiles` — the profile stays
        stored, and no surface may report it gone."""

        class _RefusingDeleteStore:
            durable = True

            def read(self, user_id: str) -> str | None:
                return None

            def write(self, user_id: str, document: str) -> None:
                raise sqlite3.OperationalError("profile store refusal")

            def remove(self, user_id: str) -> None:
                raise sqlite3.OperationalError("profile store refusal")

        profile_store.reset(store=_RefusingDeleteStore())  # type: ignore[arg-type]
        try:
            with pytest.raises(profile_store.ProfilePersistenceError) as excinfo:
                profile_store.delete("u-1")
        finally:
            profile_store.reset()

        # The typed error wraps the store's own refusal, not a replacement of it.
        assert isinstance(excinfo.value.__cause__, sqlite3.OperationalError)

        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]

        assert persistence["errors"]["profiles"][-1]["error_class"] == "ProfilePersistenceError"
        assert persistence["recovery"]["profiles"] == "write-failed"
        # Witness scoping: the other families saw nothing.
        assert persistence["recovery"]["settings"] == "ok"
        assert persistence["recovery"]["registration_policy"] == "ok"

    def test_a_registration_policy_write_that_is_not_observed_is_recorded(
        self, clean_health_state: None
    ) -> None:
        """The acknowledgement spans the write AND its read-back (#333): a
        store that acknowledges but keeps a torn document makes `set_mode`
        raise the typed `RegistrationPolicyError`, and health records the
        family failed — an admin sees an error, never a mode that was not
        stored."""

        class _TornWriteStore:
            durable = True

            def __init__(self) -> None:
                self._document: str | None = None

            def read(self) -> str | None:
                return self._document

            def write(self, document: str) -> None:
                # Acknowledge the write, then keep only its first bytes: the
                # read-back observes a torn document, not the one that was
                # sent.
                self._document = document[:32]

        registration_policy.reset(store=_TornWriteStore())  # type: ignore[arg-type]
        try:
            with pytest.raises(
                registration_policy.RegistrationPolicyError, match="was not observed"
            ):
                registration_policy.set_mode("open", actor="test:lost-write")
        finally:
            registration_policy.reset()

        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]

        assert (
            persistence["errors"]["registration_policy"][-1]["error_class"]
            == "RegistrationPolicyError"
        )
        assert persistence["recovery"]["registration_policy"] == "write-failed"
        assert persistence["recovery"]["profiles"] == "ok"
        assert persistence["recovery"]["settings"] == "ok"

    def test_a_recording_never_carries_the_error_text(self, clean_health_state: None) -> None:
        """/health is unauthenticated and refusal text can echo payloads, so
        the witness records the exception class and time — never the message."""
        persistence_health.record_write_failure(
            persistence_health.FAMILY_SETTINGS, RuntimeError("SECRET-HOLDING REFUSAL TEXT")
        )

        report = persistence_health.error_report()
        assert "SECRET-HOLDING REFUSAL TEXT" not in str(report)
        assert report["settings"][-1]["error_class"] == "RuntimeError"


class TestPartialInitializationLeavesNoMixedAuthorities:
    def test_a_failure_after_binding_restores_the_prior_authorities(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        snapshot_stores: None,
        clean_health_state: None,
    ) -> None:
        """Foundation binds stores to the backend before it loads them. A
        failure part-way (here: the profile record store refusing to build
        after settings were already re-bound) must fail closed AND undo every
        binding it made — health afterwards claims no durability for any
        family, and no family reports a different effective backend from
        another."""
        from services.foundation import Foundation
        from services.profile_store import PersistedProfileRecordStore

        class _BrokenProfileStore(PersistedProfileRecordStore):
            def __init__(self, persisted: Any) -> None:
                super().__init__(persisted)
                raise RuntimeError("profile record store failed to build")

        monkeypatch.setattr(
            "services.profile_store.PersistedProfileRecordStore", _BrokenProfileStore
        )

        fnd = Foundation()
        settings = _settings_for(tmp_path, str(tmp_path / "partial.db"))
        with pytest.raises(RuntimeError, match="STATE_UNAVAILABLE"):
            fnd._init_state(settings, tmp_path)

        assert fnd.state is None
        assert fnd.state_available is False
        # Every binding the method made is undone: one explicit pre-init
        # (ephemeral) backend per family, not a durable/ephemeral mix.
        assert stores._persisted is None
        for store in _SNAPSHOT_STORES:
            assert store._persisted is None, f"{store._store_name} stayed bound"
        assert settings_store.durable() is False
        assert profile_store.durable() is False
        assert registration_policy.durable() is False
        from services.dag_run_store import get_dag_run_store

        assert get_dag_run_store().is_durable is False

        # And health — the surface an operator actually reads — claims none
        # of it is durable, while recording why initialization failed.
        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]
        assert persistence["ack"] == "process-memory"
        assert persistence["backend"] is None
        # #1178 (merged from develop) adds the Reactor's own family: with no
        # State bound it reads `unavailable` — a refusal to claim durability,
        # not a durability mode. No family may wear a durable label.
        assert set(persistence["families"].values()) == {
            "memory",
            "ephemeral",
            "unavailable",
        }
        assert not any(str(mode).startswith("durable") for mode in persistence["families"].values())
        assert persistence["errors"]["initialization"][-1]["error_class"] == "RuntimeError"
        assert set(persistence["recovery"].values()) == {"init-failed"}

    def test_a_failing_migration_fails_closed_and_is_recorded(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        clean_health_state: None,
    ) -> None:
        """A bad migration is an initialization failure like any other: the
        foundation raises STATE_UNAVAILABLE (no memory fallback) and the
        migration's typed error is what health reports."""
        from services.foundation import Foundation

        from maistro.state import MigrationFailedError

        def broken_migrations(self: Any, name: str, up: str) -> None:
            raise MigrationFailedError(f"MIGRATION_FAILED: {name}: forced")

        monkeypatch.setattr(State, "run_migration", broken_migrations)

        fnd = Foundation()
        with pytest.raises(RuntimeError, match=r"STATE_UNAVAILABLE.*MIGRATION_FAILED"):
            fnd._init_state(_settings_for(tmp_path, str(tmp_path / "mig.db")), tmp_path)

        assert fnd.state_available is False
        assert stores._persisted is None
        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]
        assert persistence["errors"]["initialization"][-1]["error_class"] == "MigrationFailedError"

    def test_an_import_failure_cannot_enter_memory_mode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        clean_health_state: None,
    ) -> None:
        """A missing `maistro.state` import is an unexpected exception — the
        exact thing ephemeral mode must never be entered by. The foundation
        fails closed instead, and the import's absence is what health shows."""

        def _broken_attr(name: str) -> Any:
            raise ImportError(f"synthetic no {name}")

        broken = type(sys)("maistro.state")
        broken.__getattr__ = _broken_attr  # type: ignore[method-assign]
        monkeypatch.setitem(sys.modules, "maistro.state", broken)

        from services.foundation import Foundation

        fnd = Foundation()
        with pytest.raises(RuntimeError, match="STATE_UNAVAILABLE"):
            fnd._init_state(_settings_for(tmp_path, str(tmp_path / "state.db")), tmp_path)

        assert fnd.state is None
        assert fnd.state_available is False
        assert stores._persisted is None
        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]
        assert persistence["ack"] == "process-memory"
        assert persistence["errors"]["initialization"][-1]["error_class"] == "ImportError"

    @pytest.mark.skipif(
        hasattr(os, "geteuid") and os.geteuid() == 0,
        reason="root ignores directory permissions, so the path cannot be made unwritable",
    )
    def test_an_unwritable_data_dir_fails_closed(
        self,
        tmp_path: Path,
        snapshot_stores: None,
        clean_health_state: None,
    ) -> None:
        """The canonical forcing class for 'required durable-store
        initialization failure': a state file the process cannot create.
        Startup refuses, no in-memory registry is substituted, and health
        records the OS-level refusal."""
        from services.foundation import Foundation

        readonly = tmp_path / "ro"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            fnd = Foundation()
            settings = _settings_for(tmp_path, str(readonly / "state.db"))
            with pytest.raises(RuntimeError, match="STATE_UNAVAILABLE"):
                fnd._init_state(settings, readonly)
        finally:
            readonly.chmod(0o700)

        client = TestClient(app)
        persistence = client.get("/health").json()["persistence"]
        assert persistence["errors"]["initialization"][-1]["error_class"] == "OperationalError"


class TestRecoveryStatesOfTheRecorder:
    def test_init_success_clears_a_prior_init_failure(self, clean_health_state: None) -> None:
        """A retry that succeeds is the current state: init-failed must not
        outlive the successful initialization that replaced it."""
        persistence_health.record_init_failure(RuntimeError("first boot failed"))
        assert persistence_health.recovery_report()["settings"] == "init-failed"

        persistence_health.record_init_success()

        assert persistence_health.recovery_report() == dict.fromkeys(
            persistence_health.ALL_FAMILIES, "ok"
        )
        assert "initialization" not in persistence_health.error_report()

    def test_unbroken_success_stays_ok_not_recovered(self, clean_health_state: None) -> None:
        """`recovered` means there was a failure to recover from; a family
        that never failed must not wear one."""
        with persistence_health.writing(persistence_health.FAMILY_PROFILES):
            pass
        assert persistence_health.recovery_report()["profiles"] == "ok"

    def test_a_failure_inside_the_witness_is_reraised_not_replaced(
        self, clean_health_state: None
    ) -> None:
        """Recording is a witness, not a gate: the caller's typed failure
        crosses untouched, with the outcome recorded on the way."""
        with (
            pytest.raises(ValueError, match="typed refusal"),
            persistence_health.writing(persistence_health.FAMILY_REGISTRATION_POLICY),
        ):
            raise ValueError("typed refusal")

        assert persistence_health.recovery_report()["registration_policy"] == "write-failed"
