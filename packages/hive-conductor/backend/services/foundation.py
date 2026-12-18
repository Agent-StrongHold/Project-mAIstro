"""Foundation — initializes vault, state, privilege, and reactor subsystems.

Provides a single ``Foundation`` singleton that the FastAPI lifespan
starts/stops. All routes access subsystems through ``get_foundation()``.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import stores
from routes import auth as auth_routes

from maistro.security.rate_limiter import create_rate_limiter_backend
from services import interaction_invitations, profile_store, registration_policy, settings_store
from services import user_credentials as cred_svc
from services.conductor_persistence import (
    ConductorStateBackend,
    PostgresConductorBackend,
    SqliteConductorBackend,
    resolve_conductor_database_url,
    resolve_redis_url,
)
from services.dag_run_store import configure_dag_run_store
from services.data_dir_guard import DataDirRefused, verify_durable_data_dir
from services.event_fanout import (
    EventFanout,
    InProcessFanout,
    bind_event_fanout_loop,
    create_event_fanout,
    set_event_fanout,
)
from services.node_metrics_store import configure_store as configure_metrics_store
from services.node_metrics_store import get_store as get_metrics_store
from services.node_metrics_store import node_metrics
from services.node_metrics_store import set_store as set_metrics_store

if TYPE_CHECKING:
    from config import Settings

logger = logging.getLogger("hive.foundation")


def _warn_if_postgrest_profiles_are_being_left_behind() -> None:
    """Say once, loudly, that a configured PostgREST is no longer read.

    Profiles used to be mirrored to a `user_profiles` table over PostgREST.
    Nothing in this repository creates that table -- no migration, no model, no
    DDL -- so no deployment it provisions can hold a row there, and the mirror
    was a silent no-op in every one of them (#699). An operator who created the
    table by hand against their own PostgREST is the one case where rows could
    exist, and this is for them.

    Nothing is imported automatically. The table has no schema this repository
    defines, so its column shapes and types are whatever that operator chose;
    reading it back would be guessing, and guessing wrong would write the guess
    into the durable record. Saying so is the honest half (Codex, #699).
    """

    if os.environ.get("DEPLOY_TARGET_POSTGREST_URL") or os.environ.get("POSTGREST_URL"):
        logger.warning(
            "PROFILE_STORE_CUTOVER: PostgREST is configured, and user profiles no longer "
            "read or write its `user_profiles` table -- they are held in the Conductor's "
            "own state database (#699). Any rows you created there by hand are not "
            "imported; copy them in through PUT /v1/profile if you need them."
        )


class Foundation:
    """Holds references to all initialised subsystems."""

    def __init__(self) -> None:
        self.vault: object | None = None
        self.state: object | None = None
        self.state_backend: ConductorStateBackend | None = None
        self.rate_limiter: Any | None = None
        self.event_fanout: EventFanout | None = None
        self.privilege: object | None = None
        self.reactor: object | None = None
        self.vault_available = False
        self.state_available = False
        self.privilege_available = False
        self.reactor_available = False

    async def start(self, settings: Settings) -> None:
        # Before the vault, state, privilege, or reactor touch a single file:
        # refuse a data directory that cannot hold this deployment's durable
        # state (unwritable, or — inside a container — sitting on the
        # container's own root filesystem, i.e. silently ephemeral across
        # recreate). #331. A refusal here propagates out of the lifespan,
        # which stops the process (uvicorn refuses to serve after a failed
        # startup): the alternative to refusing is a Conductor that
        # provisions accounts and accepts vault entries into storage it is
        # about to throw away.

        try:
            data_dir = verify_durable_data_dir(Path(settings.conductor_data_dir))
        except DataDirRefused as exc:
            logger.error("%s", exc)
            raise

        self._init_vault(settings, data_dir)
        self._init_credentials(data_dir)
        pg_url = resolve_conductor_database_url()
        if pg_url is not None:
            await self._init_postgres_state(pg_url)
        else:
            self._init_state(settings, data_dir)
        await self._init_event_fanout(pg_url)
        self._init_privilege(settings, data_dir)
        await self._init_reactor()

    async def _init_event_fanout(self, pg_url: str | None) -> None:
        """Start the deployment-tier SSE event fanout backend."""
        bind_event_fanout_loop(asyncio.get_running_loop())
        pool = (
            self.state_backend.pool
            if isinstance(self.state_backend, PostgresConductorBackend)
            else None
        )
        fanout = create_event_fanout(
            database_url=pg_url,
            pool=pool,
            redis_url=resolve_redis_url(),
        )
        from services.session_principal_cache import (
            get_session_principal_cache,
            wire_session_principal_cache,
        )

        try:
            await fanout.start()
        except Exception as exc:
            # In-process fanout keeps this pod working, but it cannot hear
            # another pod's sign-out or permission change, so the short-lived
            # principal cache would serve those revocations until each entry
            # ages out. Reading the database on every request instead makes a
            # revocation take effect at once, at the cost of two joined session
            # reads per request (one to authorize, one to record activity), for
            # the life of the process. That is why it says so at ERROR rather
            # than quietly degrading. It covers revocations that arrive here;
            # one made on this pod still reaches the others only when their
            # own cache entries age out.
            logger.error(
                "Event fanout (%s) failed to start (%s); falling back to in-process "
                "fanout and turning the session principal cache off so revocations "
                "made on other pods still take effect",
                type(fanout).__name__,
                exc,
            )
            fanout = InProcessFanout()
            await fanout.start()
            get_session_principal_cache().configure_ttl(0.0)
        self.event_fanout = fanout
        set_event_fanout(fanout)

        wire_session_principal_cache()
        logger.info("Event fanout started (%s)", type(fanout).__name__)

    def _wire_record_stores(self, persisted: Any) -> None:
        """Bind stores and single-document record services to ``persisted``."""
        stores.configure_persistence(persisted)
        settings_store.configure(settings_store.PersistedSettingsRecordStore(persisted))
        profile_store.configure(profile_store.PersistedProfileRecordStore(persisted))
        registration_policy.configure(
            registration_policy.PersistedRegistrationRecordStore(persisted)
        )
        interaction_invitations.configure(
            interaction_invitations.PersistedInvitationRecordStore(persisted)
        )

    async def _init_postgres_state(self, database_url: str) -> None:
        """Initialize multi-pod PostgreSQL durable state and shared rate limiting."""
        from services.persistence_health import record_init_failure, record_init_success

        backend: PostgresConductorBackend | None = None
        # What this method rebinds, as it found it. A failure after the stores
        # are wired must leave exactly that behind (the SQLite path does the
        # same): stores still pointing at an adapter whose pool has been handed
        # back are a mixed authority, and /health would not say init failed.
        previous_persisted = stores._persisted
        previous_descriptor = stores.persistence_backend_descriptor()
        previous_settings_store = settings_store._store
        previous_profiles_store = profile_store._store
        previous_registration_store = registration_policy._store
        previous_invitation_store = interaction_invitations._store
        previous_metrics_store = get_metrics_store()
        try:
            backend = PostgresConductorBackend(database_url=database_url)
            await backend.initialize()
            sync_adapter = backend.as_sync_store(loop=asyncio.get_running_loop())
            self._wire_record_stores(sync_adapter)
            await asyncio.to_thread(stores.initialize_stores)
            await asyncio.to_thread(configure_dag_run_store, stores.dag_runs)
            await asyncio.to_thread(configure_metrics_store, node_metrics)
            _warn_if_postgrest_profiles_are_being_left_behind()

            redis_url = resolve_redis_url()
            self.rate_limiter = create_rate_limiter_backend(
                pool=backend.pool,
                redis_url=redis_url,
            )
            auth_routes.configure_auth_rate_limiter(self.rate_limiter)

            self.state_backend = backend
            self.state_available = True
            record_init_success()
            logger.info(
                "Stores wired to PostgreSQL persistence (rate_limiter=%s)",
                type(self.rate_limiter).__name__,
            )
        except Exception as exc:
            logger.error("STATE_UNAVAILABLE: PostgreSQL persistence failed (%s)", exc)
            if backend is not None:
                try:
                    await backend.aclose()
                except Exception as close_exc:
                    logger.error(
                        "STATE_UNAVAILABLE: failed to close PostgreSQL backend (%s)",
                        close_exc,
                    )
            stores.configure_persistence(previous_persisted, previous_descriptor)
            settings_store.reset(store=previous_settings_store)
            profile_store.reset(store=previous_profiles_store)
            registration_policy.reset(store=previous_registration_store)
            interaction_invitations.reset(store=previous_invitation_store)
            configure_dag_run_store(None)
            set_metrics_store(previous_metrics_store)
            record_init_failure(exc)
            raise RuntimeError(
                f"STATE_UNAVAILABLE: persistence initialization failed ({exc})"
            ) from exc

    def _init_vault(self, settings: Settings, data_dir: Path) -> None:
        vault_path = settings.conductor_vault_path or str(data_dir / "secrets.age")
        identity_path = settings.conductor_identity_path or str(data_dir / "admin.key")
        # A vault file already on disk means secrets were provisioned into it;
        # failing to open it must fail closed (SPEC-003), not silently degrade
        # to env-var secrets. A fresh install with no vault file yet is fine —
        # SPEC-011's vault is optional by default until `vault.add()` is used.
        vault_provisioned = Path(vault_path).exists()
        try:
            from maistro.vault import Vault

            self.vault = Vault(
                vault_path=vault_path,
                identity_path=identity_path,
            )
            self.vault_available = True
            logger.info("Vault initialised: %s", vault_path)
        except Exception as exc:
            if vault_provisioned:
                # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure -- logs the vault file path and exception, never secret values
                logger.error("SECRET_MISSING: vault at %s failed to open (%s)", vault_path, exc)
                raise SystemExit(f"SECRET_MISSING: vault unavailable ({exc})") from exc
            logger.info(
                "No vault provisioned yet (%s) — secrets resolve from config/env until "
                "vault.add() is used",
                exc,
            )

    def _init_credentials(self, data_dir: Path) -> None:

        cred_svc.init_credential_store(data_dir)

    def _init_state(self, settings: Settings, data_dir: Path) -> None:
        db_path = settings.conductor_state_db or str(data_dir / "state.db")
        state: Any | None = None

        # Partial initialization must not leave mixed authorities behind (#333):
        # stores are bound to the backend before they are loaded, so a failure
        # between `configure_persistence` and a completed `initialize_stores`
        # would otherwise leave model/JSON stores attached to a half-started
        # State while the record-store singletons also claim durability. This
        # method fails closed (the raise below stops startup), but what it
        # leaves behind must be exactly what it found — each state family back
        # on its one explicit pre-init backend, never a durable/ephemeral mix.
        from services.persistence_health import record_init_failure, record_init_success

        previous_persisted = stores._persisted
        previous_descriptor = stores.persistence_backend_descriptor()
        previous_settings_store = settings_store._store
        previous_profiles_store = profile_store._store
        previous_registration_store = registration_policy._store
        previous_invitation_store = interaction_invitations._store

        try:
            # Dynamic import required so unit tests can stub sys.modules["maistro.state"].
            from maistro.state import PersistedStore, State

            state = State(db_path=db_path)
            logger.info("State initialised: %s", db_path)

            persisted = PersistedStore(state)
            persisted.initialize()

            stores.configure_persistence(
                persisted,
                # The descriptor travels with the binding (#333): derived here
                # from the same db_path this method handed the live State one
                # statement ago, never re-read from settings, so a store bound
                # to one file cannot be described as riding another.
                {"engine": "sqlite", "path": db_path},
            )
            stores.initialize_stores()
            # Settings, profiles, and registration policy ride the same
            # acknowledgement rule as every other store (#333, #1179): their
            # put_raw/delete do not return until the State writer commits and
            # raise its failure, so no caller is told a write is durable
            # because it entered the writer queue.
            settings_store.configure(settings_store.PersistedSettingsRecordStore(persisted))

            # After `initialize_stores()`, which is what fills `stores.dag_runs`
            # from SQLite. Building the run store before that would rehydrate
            # from an empty registry and then never look again, so a restart
            # would still show no history -- durable rows, invisible (#697).
            configure_dag_run_store(stores.dag_runs)

            # Metrics are a query projection of the canonical Run spine. They
            # share this state database for restart and replica reads; they do
            # not become a second execution authority. The durable JsonStore is
            # owned by the service module, not `stores.py`: new durable state is
            # not a row in the cutover retirement ledger, which only grows by
            # declaring stores.py surfaces (#1046).
            configure_metrics_store(node_metrics)

            profile_store.configure(profile_store.PersistedProfileRecordStore(persisted))
            _warn_if_postgrest_profiles_are_being_left_behind()

            # The registration policy record rides the same acknowledgement
            # rule as settings and profiles (#313, #1179): the write returns
            # only after the State commit, or an admin's "open" could be
            # acknowledged and then lost.
            registration_policy.configure(
                registration_policy.PersistedRegistrationRecordStore(persisted)
            )

            # Interaction invitations (#2713) ride the same acknowledged-write
            # rule: a token whose redemption marker was acknowledged but not
            # committed would be reportable as single-use and then be usable
            # again after a restart.
            from services.interaction_invitations import (
                PersistedInvitationRecordStore,
            )
            from services.interaction_invitations import configure as configure_invitations

            configure_invitations(PersistedInvitationRecordStore(persisted))

            state.flush()
            self.state = state
            self.state_backend = SqliteConductorBackend(state=state, persisted=persisted)
            self.state_available = True
            # From here the process's durable state is healthy: a prior init
            # failure inside this method (or a retry after one) must not keep
            # /health reporting init-failed for families that are now wired
            # and loaded (#333).
            record_init_success()
            logger.info("Stores wired to SQLite persistence")
        except Exception as exc:
            # State holds accounts, sessions, settings, and registration policy.
            # Serving an empty registry would turn a storage outage into a
            # public first-run window, so startup must fail closed (ADR-072).
            logger.error("STATE_UNAVAILABLE: persistence initialization failed (%s)", exc)
            if state is not None:
                try:
                    state.close()
                except Exception as close_exc:
                    logger.error("STATE_UNAVAILABLE: failed to close state (%s)", close_exc)
            # Undo every binding this method made, however far it got (#333):
            # a half-wired foundation must not survive as a mixed authority.
            stores.configure_persistence(previous_persisted, previous_descriptor)
            settings_store.reset(store=previous_settings_store)
            profile_store.reset(store=previous_profiles_store)
            registration_policy.reset(store=previous_registration_store)
            interaction_invitations.reset(store=previous_invitation_store)
            configure_dag_run_store(None)
            record_init_failure(exc)
            raise RuntimeError(
                f"STATE_UNAVAILABLE: persistence initialization failed ({exc})"
            ) from exc

    def _init_privilege(self, settings: Settings, data_dir: Path) -> None:
        if not settings.conductor_admin_public_key:
            logger.info("Privilege skipped — no admin key configured")
            return
        try:
            from maistro.privilege import PrivilegeGuard

            self.privilege = PrivilegeGuard(data_dir=str(data_dir))
            self.privilege.initialize(
                admin_public_key=settings.conductor_admin_public_key,
                user_public_key=settings.conductor_user_public_key or "",
            )
            self.privilege_available = True
            logger.info("Privilege initialised")
        except Exception as exc:
            logger.warning("Privilege unavailable (%s)", exc)

    async def _init_reactor(self) -> None:
        try:
            from maistro.reactor import Reactor

            self.reactor = Reactor(state=self.state if self.state_available else None)
            await self.reactor.start()
            self.reactor_available = True
            logger.info("Reactor started")
        except Exception as exc:
            logger.warning("Reactor unavailable (%s) — event loop disabled", exc)

    async def stop(self) -> None:
        if self.reactor_available and self.reactor is not None:
            await self.reactor.stop()
        if self.event_fanout is not None:
            try:
                await self.event_fanout.stop()
            except Exception as exc:
                logger.warning("Event fanout stop failed (%s)", exc)
            self.event_fanout = None
        set_event_fanout(None)
        bind_event_fanout_loop(None)
        auth_routes.configure_auth_rate_limiter(None)
        if self.rate_limiter is not None and hasattr(self.rate_limiter, "aclose"):
            await self.rate_limiter.aclose()
            self.rate_limiter = None
        if self.state_available and self.state is not None:
            self.state.close()
        if isinstance(self.state_backend, PostgresConductorBackend):
            await self.state_backend.aclose()
            self.state_backend = None


_singleton: Foundation | None = None


def get_foundation() -> Foundation:
    if _singleton is None:
        raise RuntimeError("Foundation not started")
    return _singleton


async def start_foundation(settings: Settings) -> Foundation:
    global _singleton
    _singleton = Foundation()
    await _singleton.start(settings)
    return _singleton


async def stop_foundation() -> None:
    global _singleton
    if _singleton is not None:
        await _singleton.stop()
        _singleton = None
