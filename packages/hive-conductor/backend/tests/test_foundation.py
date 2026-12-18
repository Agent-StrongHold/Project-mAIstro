"""Boy Scout coverage: services/foundation.py (was 28%).

Covers:
- get_foundation: raises when not started, returns when started
- start/stop singleton lifecycle
- Foundation.__init__: every flag starts False, every ref starts None
- _init_vault: success path + exception swallowed → vault_available=False
- _init_state: success path with PersistedStore + flush
- _init_state: exception fails closed without binding in-memory stores
- _init_privilege: skipped when admin_public_key empty
- _init_privilege: success path
- _init_privilege: exception swallowed
- _init_reactor: success path
- _init_reactor: exception swallowed → reactor_available=False
- stop: cleans up reactor + state when available
- stop: skips when not available (defensive)
"""

from __future__ import annotations

import pathlib
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


@pytest.fixture(autouse=True)
def _reset_singleton():
    import services.foundation as f
    import stores
    from services import (
        interaction_invitations,
        profile_store,
        registration_policy,
        settings_store,
    )

    prev = f._singleton
    f._singleton = None
    # Snapshot the stores singleton state so foundation tests don't leak
    # their stub PersistedStore into the rest of the suite.
    prev_persisted = stores._persisted
    prev_users = stores.users
    prev_initialize_stores = stores.initialize_stores
    # Snapshot user data so we don't wipe the conftest's seeded testuser
    user_snapshot = dict(stores.users._data)
    # Foundation also configures these service-level singletons. Reset both
    # boundaries so a later setup/policy test cannot inherit a test double.
    settings_store.reset()
    profile_store.reset()
    registration_policy.reset()
    interaction_invitations.reset()
    yield
    f._singleton = prev
    # Restore persistence binding so subsequent tests see in-memory stores.
    stores._persisted = prev_persisted
    for store in stores._all_model_stores:
        store._persisted = prev_persisted
    for store in stores._all_json_stores:
        store._persisted = prev_persisted
    # Restore seeded users (foundation init may have reset the dict).
    stores.users = prev_users
    stores.initialize_stores = prev_initialize_stores
    stores.users._data.clear()
    stores.users._data.update(user_snapshot)
    settings_store.reset()
    profile_store.reset()
    registration_policy.reset()
    interaction_invitations.reset()


# --- singleton lifecycle -------------------------------------------------


def test_get_foundation_raises_when_not_started() -> None:
    from services.foundation import get_foundation

    with pytest.raises(RuntimeError, match="not started"):
        get_foundation()


async def test_start_then_get_returns_instance(tmp_path: Path) -> None:
    from services.foundation import Foundation, get_foundation, start_foundation

    settings = _StubSettings(tmp_path)
    inst = await start_foundation(settings)
    assert isinstance(inst, Foundation)
    assert get_foundation() is inst


async def test_stop_clears_singleton(tmp_path: Path) -> None:
    import services.foundation as f
    from services.foundation import start_foundation, stop_foundation

    await start_foundation(_StubSettings(tmp_path))
    assert f._singleton is not None
    await stop_foundation()
    assert f._singleton is None


async def test_stop_when_not_started_is_noop() -> None:
    import services.foundation as f
    from services.foundation import stop_foundation

    assert f._singleton is None
    await stop_foundation()
    assert f._singleton is None


# --- Foundation.__init__ -----------------------------------------------


def test_foundation_init_zero_state() -> None:
    from services.foundation import Foundation

    fnd = Foundation()
    assert fnd.vault is None
    assert fnd.state is None
    assert fnd.privilege is None
    assert fnd.reactor is None
    assert fnd.vault_available is False
    assert fnd.state_available is False
    assert fnd.privilege_available is False
    assert fnd.reactor_available is False


# --- _init_vault --------------------------------------------------------


def _StubSettings(tmp_path: Path) -> Any:
    return SimpleNamespace(
        conductor_data_dir=str(tmp_path),
        conductor_vault_path="",
        conductor_identity_path="",
        conductor_state_db="",
        conductor_admin_public_key="",
        conductor_user_public_key="",
        session_cookie_secure=True,
        allow_insecure_transport=False,
    )


def test_init_vault_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from services.foundation import Foundation

    class _Vault:
        def __init__(self, **kw: Any) -> None:
            self.kw = kw

    vault_mod = types.ModuleType("maistro.vault")
    vault_mod.Vault = _Vault  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.vault", vault_mod)

    fnd = Foundation()
    fnd._init_vault(_StubSettings(tmp_path), tmp_path)
    assert fnd.vault_available is True
    assert isinstance(fnd.vault, _Vault)


def test_init_vault_exception_swallowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If Vault import fails and no vault file was ever provisioned, degrade quietly."""
    import types

    from services.foundation import Foundation

    broken = types.ModuleType("maistro.vault")

    def _broken_attr(name: str) -> Any:
        raise ImportError(f"synthetic no {name}")

    broken.__getattr__ = _broken_attr  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.vault", broken)

    fnd = Foundation()
    fnd._init_vault(_StubSettings(tmp_path), tmp_path)
    assert fnd.vault_available is False
    assert fnd.vault is None


def test_init_vault_provisioned_but_unopenable_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC-003: a provisioned vault that fails to open must not silently fall
    back to env-var secrets — it fails closed (SystemExit), not a swallowed warning."""
    import types

    from services.foundation import Foundation

    vault_path = tmp_path / "secrets.age"
    vault_path.write_bytes(b"age-encrypted-blob")

    broken = types.ModuleType("maistro.vault")

    def _broken_attr(name: str) -> Any:
        raise ImportError(f"synthetic no {name}")

    broken.__getattr__ = _broken_attr  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.vault", broken)

    fnd = Foundation()
    settings = _StubSettings(tmp_path)
    settings.conductor_vault_path = str(vault_path)
    with pytest.raises(SystemExit, match="SECRET_MISSING"):
        fnd._init_vault(settings, tmp_path)


# --- _init_state -------------------------------------------------------


_state_flush_count = [0]


class _StubState:
    def __init__(self, **kw: Any) -> None:
        pass

    def flush(self) -> None:
        _state_flush_count[0] += 1

    def close(self) -> None:
        pass


class _StubPersist:
    def __init__(self, *a: Any) -> None:
        pass

    def initialize(self) -> None:
        pass

    def list_all(self, store_name: str, model_class: Any) -> list[Any]:
        return []

    def list_all_raw(self, store_name: str) -> list[Any]:
        return []

    def put(self, *a: Any, **kw: Any) -> None:
        pass

    def put_raw(self, *a: Any, **kw: Any) -> None:
        pass

    def delete(self, *a: Any, **kw: Any) -> None:
        pass


def test_init_state_success_wires_persisted_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from services.foundation import Foundation

    _state_flush_count[0] = 0

    state_mod = types.ModuleType("maistro.state")
    state_mod.State = _StubState  # type: ignore[attr-defined]
    state_mod.PersistedStore = _StubPersist  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.state", state_mod)

    fnd = Foundation()
    fnd._init_state(_StubSettings(tmp_path), tmp_path)
    assert fnd.state_available is True
    assert _state_flush_count[0] == 1
    # #2713: the one-time invitation ledger rides this same acknowledged-write
    # backend, so a completed initialization must have wired it. A "single-use"
    # token that only lived in process memory would leave the feature silently
    # undone.
    from services import interaction_invitations

    assert interaction_invitations.durable() is True
    assert isinstance(
        interaction_invitations._store,
        interaction_invitations.PersistedInvitationRecordStore,
    )


def test_init_state_database_open_failure_fails_closed_without_memory_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    import stores
    from models.schemas import HiveAccount
    from services.foundation import Foundation
    from services.model_store import ModelStore

    from maistro import state as state_mod

    state_path = tmp_path / "state.db"
    state_path.mkdir()
    settings = _StubSettings(tmp_path)
    settings.conductor_state_db = str(state_path)

    def fail_close(_state: Any) -> None:
        raise RuntimeError("close failed")

    monkeypatch.setattr(state_mod.State, "close", fail_close)
    monkeypatch.setattr(stores, "_persisted", None)
    monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))

    initialize_calls: list[None] = []
    monkeypatch.setattr(stores, "initialize_stores", lambda: initialize_calls.append(None))

    fnd = Foundation()
    with pytest.raises(RuntimeError, match="STATE_UNAVAILABLE: persistence initialization failed"):
        fnd._init_state(settings, tmp_path)

    assert fnd.state is None
    assert fnd.state_available is False
    assert stores._persisted is None
    assert len(stores.users) == 0
    assert initialize_calls == []
    assert any(
        record.levelno == logging.ERROR
        and "failed to close state (close failed)" in record.getMessage()
        for record in caplog.records
    )


def test_init_state_constructor_failure_fails_closed_without_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stores
    from models.schemas import HiveAccount
    from services.foundation import Foundation
    from services.model_store import ModelStore

    from maistro import state as state_mod

    class _FailingState:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("state constructor failed")

    settings = _StubSettings(tmp_path)
    monkeypatch.setattr(state_mod, "State", _FailingState)
    monkeypatch.setattr(stores, "_persisted", None)
    monkeypatch.setattr(stores, "users", ModelStore("users", HiveAccount))

    initialize_calls: list[None] = []
    monkeypatch.setattr(stores, "initialize_stores", lambda: initialize_calls.append(None))

    fnd = Foundation()
    with pytest.raises(
        RuntimeError,
        match=r"STATE_UNAVAILABLE: persistence initialization failed \(state constructor failed\)",
    ):
        fnd._init_state(settings, tmp_path)

    assert fnd.state is None
    assert fnd.state_available is False
    assert stores._persisted is None
    assert len(stores.users) == 0
    assert initialize_calls == []
    # The failed initialization rolled the invitation ledger back too (#2713):
    # a store left bound to a State that never came up would report a durability
    # it does not have.
    from services import interaction_invitations

    assert interaction_invitations.durable() is False


async def test_lifespan_does_not_replace_failed_state_with_memory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import main as main_mod
    import stores

    settings = _StubSettings(tmp_path)
    initialize_calls: list[None] = []

    def fail_start(settings: Any) -> None:
        raise RuntimeError(
            "STATE_UNAVAILABLE: persistence initialization failed (database unavailable)"
        )

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(main_mod, "get_settings", lambda: settings)
    monkeypatch.setattr(main_mod, "_seed_outbound_policy", lambda *_args: None)
    monkeypatch.setattr("settings_defaults.apply_default_settings_if_needed", lambda: None)
    monkeypatch.setattr(main_mod.foundation_service, "start_foundation", fail_start)
    monkeypatch.setattr(main_mod.engine_service, "start_engine", noop)
    monkeypatch.setattr(main_mod.engine_service, "stop_engine", noop)
    monkeypatch.setattr(stores, "initialize_stores", lambda: initialize_calls.append(None))

    with pytest.raises(
        RuntimeError,
        match=r"STATE_UNAVAILABLE: persistence initialization failed \(database unavailable\)",
    ):
        await main_mod.lifespan(main_mod.app).__aenter__()

    assert initialize_calls == []


# --- _init_privilege ---------------------------------------------------


def test_init_privilege_skipped_without_admin_key(tmp_path: Path) -> None:
    from services.foundation import Foundation

    fnd = Foundation()
    settings = _StubSettings(tmp_path)
    settings.conductor_admin_public_key = ""
    fnd._init_privilege(settings, tmp_path)
    assert fnd.privilege_available is False


def test_init_privilege_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from services.foundation import Foundation

    class _Guard:
        def __init__(self, *, data_dir: str) -> None:
            self.dd = data_dir

        def initialize(self, **kw: Any) -> None:
            pass

    priv_mod = types.ModuleType("maistro.privilege")
    priv_mod.PrivilegeGuard = _Guard  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.privilege", priv_mod)

    fnd = Foundation()
    settings = _StubSettings(tmp_path)
    settings.conductor_admin_public_key = "ssh-ed25519 AAA...admin"
    fnd._init_privilege(settings, tmp_path)
    assert fnd.privilege_available is True


def test_init_privilege_exception_swallowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from services.foundation import Foundation

    broken = types.ModuleType("maistro.privilege")

    def _broken_attr(name: str) -> Any:
        raise ImportError("synthetic")

    broken.__getattr__ = _broken_attr  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.privilege", broken)

    fnd = Foundation()
    settings = _StubSettings(tmp_path)
    settings.conductor_admin_public_key = "ssh-ed25519 AAA"
    fnd._init_privilege(settings, tmp_path)
    assert fnd.privilege_available is False


# --- _init_reactor ----------------------------------------------------


async def test_init_reactor_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from services.foundation import Foundation

    started = [0]
    stopped = [0]

    class _Reactor:
        def __init__(self, **kw: Any) -> None:
            pass

        async def start(self) -> None:
            started[0] += 1

        async def stop(self) -> None:
            stopped[0] += 1

    reactor_mod = types.ModuleType("maistro.reactor")
    reactor_mod.Reactor = _Reactor  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.reactor", reactor_mod)

    fnd = Foundation()
    fnd.state_available = True
    await fnd._init_reactor()
    assert fnd.reactor_available is True
    assert started[0] == 1


async def test_init_reactor_exception_swallowed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types

    from services.foundation import Foundation

    broken = types.ModuleType("maistro.reactor")

    def _broken_attr(name: str) -> Any:
        raise ImportError("synthetic")

    broken.__getattr__ = _broken_attr  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maistro.reactor", broken)

    fnd = Foundation()
    await fnd._init_reactor()
    assert fnd.reactor_available is False


# --- stop ---------------------------------------------------------------


async def test_stop_calls_subsystems_when_available() -> None:
    from services.foundation import Foundation

    closed = [0]
    stopped = [0]

    class _R:
        async def stop(self) -> None:
            stopped[0] += 1

    class _St:
        def close(self) -> None:
            closed[0] += 1

    fnd = Foundation()
    fnd.reactor = _R()
    fnd.reactor_available = True
    fnd.state = _St()
    fnd.state_available = True
    await fnd.stop()
    assert stopped[0] == 1
    assert closed[0] == 1


async def test_stop_skips_unavailable_subsystems() -> None:
    from services.foundation import Foundation

    fnd = Foundation()
    fnd.reactor = None
    fnd.reactor_available = False
    fnd.state = None
    fnd.state_available = False
    await fnd.stop()  # no exception


# --- PostgreSQL durable state --------------------------------------------


@pytest.fixture
def _pg_pool(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Serve the PostgreSQL backend's pool requests from an in-memory double.

    The backend asks ``get_pool`` for its pool and hands it back through
    ``release_pool``; both are recorded so a test can tell whether a pool that
    was acquired during a failed start was given back.
    """
    import services.conductor_persistence as cp_mod
    from routes import auth as auth_routes

    tests_dir = str(pathlib.Path(__file__).resolve().parent)
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    from _scaling_pg_double import ScalingPgPool

    pool = ScalingPgPool()
    record = SimpleNamespace(pool=pool, requested=[], released=[], release_error=None)

    async def _get_pool(url: str) -> Any:
        record.requested.append(url)
        return pool

    async def _release_pool(released: Any) -> bool:
        record.released.append(released)
        if record.release_error is not None:
            raise record.release_error
        return True

    monkeypatch.setattr(cp_mod, "get_pool", _get_pool)
    monkeypatch.setattr(cp_mod, "release_pool", _release_pool)
    previous_limiter = auth_routes.get_auth_rate_limiter()
    yield record
    auth_routes.configure_auth_rate_limiter(previous_limiter)


async def test_postgres_state_that_cannot_bootstrap_refuses_to_start_and_returns_its_pool(
    _pg_pool: Any, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    import stores
    from routes import auth as auth_routes
    from services.foundation import Foundation

    _pg_pool.pool.failing_statement = "CREATE TABLE"
    bound_before = stores._persisted
    limiter_before = auth_routes.get_auth_rate_limiter()
    fnd = Foundation()

    with (
        caplog.at_level(logging.ERROR, logger="hive.foundation"),
        pytest.raises(
            RuntimeError,
            match=r"STATE_UNAVAILABLE: persistence initialization failed "
            r"\(connection to PostgreSQL was lost\)",
        ) as raised,
    ):
        await fnd._init_postgres_state("postgresql://hive:pw@db:5432/maistro")

    assert isinstance(raised.value.__cause__, ConnectionError)
    assert _pg_pool.requested == ["postgresql://hive:pw@db:5432/maistro"]
    assert _pg_pool.released == [_pg_pool.pool], "the acquired pool must be handed back"
    # Nothing was left half-wired for a caller to serve from.
    assert fnd.state_available is False
    assert fnd.state_backend is None
    assert fnd.rate_limiter is None
    assert stores._persisted is bound_before
    assert auth_routes.get_auth_rate_limiter() is limiter_before
    assert "STATE_UNAVAILABLE: PostgreSQL persistence failed" in caplog.text


async def test_postgres_start_failure_is_still_reported_when_the_pool_cannot_be_returned(
    _pg_pool: Any, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from services.foundation import Foundation

    _pg_pool.pool.failing_statement = "CREATE TABLE"
    _pg_pool.release_error = OSError("pool already torn down")
    fnd = Foundation()

    with (
        caplog.at_level(logging.ERROR, logger="hive.foundation"),
        pytest.raises(RuntimeError, match="STATE_UNAVAILABLE") as raised,
    ):
        await fnd._init_postgres_state("postgresql://hive:pw@db:5432/maistro")

    # The operator sees the original cause, not the secondary close failure.
    assert "connection to PostgreSQL was lost" in str(raised.value)
    assert isinstance(raised.value.__cause__, ConnectionError)
    assert "failed to close PostgreSQL backend (pool already torn down)" in caplog.text
    assert fnd.state_available is False


async def test_stop_releases_the_shared_rate_limiter_and_survives_a_failing_fanout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    from routes import auth as auth_routes
    from services import event_fanout
    from services.event_fanout import InProcessFanout
    from services.foundation import Foundation

    class _StuckFanout(InProcessFanout):
        async def stop(self) -> None:
            raise ConnectionError("listener connection already closed")

    class _Limiter:
        closed = 0

        async def aclose(self) -> None:
            self.closed += 1

    previous_limiter = auth_routes.get_auth_rate_limiter()
    previous_fanout = event_fanout._fanout
    previous_loop = event_fanout._bound_loop
    fanout = _StuckFanout()
    limiter = _Limiter()
    fnd = Foundation()
    fnd.event_fanout = fanout
    fnd.rate_limiter = limiter
    event_fanout.set_event_fanout(fanout)
    auth_routes.configure_auth_rate_limiter(limiter)  # type: ignore[arg-type]
    try:
        with caplog.at_level(logging.WARNING, logger="hive.foundation"):
            await fnd.stop()

        assert "Event fanout stop failed (listener connection already closed)" in caplog.text
        # Shutdown carried on past the failure: nothing still points at the
        # stopped deployment's fanout or limiter.
        assert fnd.event_fanout is None
        assert event_fanout.get_event_fanout() is not fanout
        assert auth_routes.get_auth_rate_limiter() is None
        assert limiter.closed == 1
        assert fnd.rate_limiter is None
    finally:
        event_fanout._fanout = previous_fanout
        event_fanout._bound_loop = previous_loop
        auth_routes.configure_auth_rate_limiter(previous_limiter)


# --- Failures that leave a half-started deployment behind -------------------


@pytest.fixture
def _clean_persistence_health() -> Any:
    from services import persistence_health

    persistence_health.reset_for_tests()
    yield persistence_health
    persistence_health.reset_for_tests()


@pytest.fixture
def _restore_store_bindings() -> Any:
    """Put the process-wide store bindings back after a test that rebinds them."""
    import stores
    from routes import auth as auth_routes
    from services import (
        dag_run_store,
        interaction_invitations,
        node_metrics_store,
        profile_store,
        registration_policy,
        settings_store,
    )

    saved = (
        stores._persisted,
        stores.persistence_backend_descriptor(),
        settings_store._store,
        profile_store._store,
        registration_policy._store,
        interaction_invitations._store,
        auth_routes.get_auth_rate_limiter(),
        dag_run_store._global_store,
        node_metrics_store._store,
    )
    yield
    stores.configure_persistence(saved[0], saved[1])
    settings_store.reset(store=saved[2])
    profile_store.reset(store=saved[3])
    registration_policy.reset(store=saved[4])
    interaction_invitations.reset(store=saved[5])
    auth_routes.configure_auth_rate_limiter(saved[6])
    dag_run_store._global_store = saved[7]
    node_metrics_store.set_store(saved[8])


@pytest.fixture
def _stores_stay_as_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not let a startup test load the stores for real.

    A real load reads the (empty) database double and replaces the contents of
    the process-wide in-memory stores, including the accounts and sessions the
    rest of the suite's shared client depends on. These tests are about what
    startup binds and reports, not about loading.
    """
    import stores

    monkeypatch.setattr(stores, "initialize_stores", lambda: None)


@pytest.mark.usefixtures("_restore_store_bindings")
@pytest.mark.parametrize(
    "fails_in",
    [
        "loading the stores",
        "wiring the node metrics (after the run history is bound)",
        "creating the rate limiter (after the node metrics are bound)",
    ],
)
async def test_postgres_start_that_fails_after_the_stores_are_wired_puts_them_back(
    _pg_pool: Any,
    _clean_persistence_health: Any,
    monkeypatch: pytest.MonkeyPatch,
    fails_in: str,
) -> None:
    import stores
    from routes import auth as auth_routes
    from services import (
        foundation as foundation_mod,
    )
    from services import (
        interaction_invitations,
        profile_store,
        registration_policy,
        settings_store,
    )
    from services.dag_run_store import get_dag_run_store
    from services.foundation import Foundation
    from services.node_metrics_store import get_store as get_metrics_store

    def _lose_the_database(*_args: Any, **_kwargs: Any) -> None:
        raise ConnectionError(f"connection lost while {fails_in}")

    if fails_in == "loading the stores":
        monkeypatch.setattr(stores, "initialize_stores", _lose_the_database)
    elif fails_in.startswith("wiring the node metrics"):
        monkeypatch.setattr(stores, "initialize_stores", lambda: None)
        monkeypatch.setattr(foundation_mod, "configure_metrics_store", _lose_the_database)
    else:
        monkeypatch.setattr(stores, "initialize_stores", lambda: None)
        monkeypatch.setattr(foundation_mod, "create_rate_limiter_backend", _lose_the_database)
    before = (
        stores._persisted,
        stores.persistence_backend_descriptor(),
        settings_store._store,
        profile_store._store,
        registration_policy._store,
        interaction_invitations._store,
        auth_routes.get_auth_rate_limiter(),
    )
    metrics_before = get_metrics_store()
    fnd = Foundation()

    with pytest.raises(RuntimeError, match="STATE_UNAVAILABLE") as raised:
        await fnd._init_postgres_state("postgresql://hive:pw@db:5432/maistro")

    assert f"connection lost while {fails_in}" in str(raised.value)
    # The pool went back, and nothing is left bound to the adapter that used it.
    assert _pg_pool.released == [_pg_pool.pool]
    assert (
        stores._persisted,
        stores.persistence_backend_descriptor(),
        settings_store._store,
        profile_store._store,
        registration_policy._store,
        interaction_invitations._store,
        auth_routes.get_auth_rate_limiter(),
    ) == before
    assert fnd.state_available is False
    assert fnd.state_backend is None
    # Run history is not left riding the discarded adapter either, and neither
    # is the node-metrics projection.
    assert get_dag_run_store().is_durable is False
    assert get_metrics_store() is metrics_before
    # /health says so: every family reports the failed initialization.
    report = _clean_persistence_health.recovery_report()
    assert set(report.values()) == {_clean_persistence_health.RECOVERY_INIT_FAILED}
    assert _clean_persistence_health.error_report()["initialization"][0]["error_class"] == (
        "ConnectionError"
    )


@pytest.mark.usefixtures("_restore_store_bindings", "_stores_stay_as_they_are")
async def test_a_postgres_start_that_succeeds_clears_an_earlier_failure(
    _pg_pool: Any, _clean_persistence_health: Any
) -> None:
    from services.foundation import Foundation

    _clean_persistence_health.record_init_failure(ConnectionError("an earlier attempt"))
    fnd = Foundation()

    try:
        await fnd._init_postgres_state("postgresql://hive:pw@db:5432/maistro")
        assert fnd.state_available is True
        assert set(_clean_persistence_health.recovery_report().values()) == {
            _clean_persistence_health.RECOVERY_OK
        }
        assert "initialization" not in _clean_persistence_health.error_report()
    finally:
        await fnd.stop()


class _FailingFanout:
    async def start(self) -> None:
        raise ConnectionError("LISTEN connection refused")

    async def stop(self) -> None:
        return None


@pytest.fixture
def _fanout_globals() -> Any:
    """Restore the process-wide fanout and session cache after a startup test."""
    from services import event_fanout
    from services.session_principal_cache import get_session_principal_cache

    cache = get_session_principal_cache()
    saved = (event_fanout._fanout, event_fanout._bound_loop, cache._ttl)
    yield cache
    event_fanout._fanout, event_fanout._bound_loop = saved[0], saved[1]
    cache._ttl = saved[2]


async def test_a_fanout_that_cannot_start_turns_the_principal_cache_off_and_says_so(
    _fanout_globals: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from services import foundation as foundation_mod
    from services.event_fanout import InProcessFanout
    from services.foundation import Foundation

    cache = _fanout_globals
    cache.configure_ttl(8.0)
    monkeypatch.setattr(foundation_mod, "create_event_fanout", lambda **_kw: _FailingFanout())
    fnd = Foundation()

    with caplog.at_level(logging.WARNING, logger="hive.foundation"):
        await fnd._init_event_fanout(None)

    # The pod still serves, on in-process fanout, but it cannot hear other pods'
    # revocations, so it must not keep serving a cached copy of anything.
    assert isinstance(fnd.event_fanout, InProcessFanout)
    assert cache._ttl == 0.0
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errors
    assert "LISTEN connection refused" in errors[0].getMessage()
    assert "principal cache off" in errors[0].getMessage()


async def test_a_fanout_that_starts_leaves_the_principal_cache_alone(
    _fanout_globals: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import foundation as foundation_mod
    from services.event_fanout import InProcessFanout
    from services.foundation import Foundation

    cache = _fanout_globals
    cache.configure_ttl(8.0)
    monkeypatch.setattr(foundation_mod, "create_event_fanout", lambda **_kw: InProcessFanout())
    fnd = Foundation()

    await fnd._init_event_fanout(None)

    assert cache._ttl == 8.0
