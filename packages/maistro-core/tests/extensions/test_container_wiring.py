"""Container wiring for the extension install service (#953, M9-B2).

The service must be reachable from the composition root, cached per
container, and wired with the fail-closed default loader — so a deployment
without an activation substrate can inspect and decide but can never
improvise code execution at install time.

The private organizational extension catalog (#979, M9-J1) wires under the
same contract, minus the loader: the catalog is read-side discovery and
inspection only, so there is no execution path to fail closed — the wiring
contract is laziness, caching, and that a pre-wired store is kept so
callers bypassing the service see the same snapshot the API serves.
"""

from __future__ import annotations

import pytest

from maistro.container import Container, create_container
from maistro.extensions.catalog_service import InMemoryCatalogStore
from maistro.extensions.health import InMemoryExtensionHealthStore
from maistro.extensions.service import ExtensionInstallService, UnwiredExtensionLoader
from maistro.extensions.sqlite_catalog_store import SqliteCatalogStore
from maistro.extensions.sqlite_health_store import SqliteExtensionHealthStore
from maistro.extensions.store import InMemoryExtensionStore
from maistro.types.config import AgentConfig


def _bare_container() -> Container:
    return Container(
        config=None,
        router=None,
        classifier=None,
        quota_tracker=None,
        learning_store=None,
        learning_extractor=None,
        outcome_store=None,
        session_store=None,
        warden=None,
        gate=None,
        sentinel=None,
        context_builder=None,
        intent_registry=None,
    )


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
class TestContainerWiring:
    def test_service_is_lazily_built_and_cached(self) -> None:
        container = _bare_container()
        assert container.extension_install_service is None
        service = container.ensure_extension_install_service()
        assert service is container.ensure_extension_install_service()
        assert container.extension_install_service is service

    def test_default_wiring_uses_in_memory_store_and_unwired_loader(self) -> None:
        container = _bare_container()
        service = container.ensure_extension_install_service()
        assert isinstance(service._store, InMemoryExtensionStore)
        assert isinstance(service._loader, UnwiredExtensionLoader)

    def test_pre_wired_store_is_kept(self) -> None:
        store = InMemoryExtensionStore()
        container = _bare_container()
        container.extension_install_store = store
        service = container.ensure_extension_install_service()
        assert service._store is store

    def test_health_service_shares_the_install_store(self) -> None:
        """The operational-view facade (#978) reads lifecycle evidence from
        the SAME store instance the install service owns — never a copy that
        could drift from the canonical record of activation."""
        container = _bare_container()
        assert container.extension_health_service is None
        install = container.ensure_extension_install_service()
        health = container.ensure_extension_health_service()
        assert health is container.ensure_extension_health_service()
        assert health._install_store is install._store
        assert isinstance(health._install_store, InMemoryExtensionStore)

    def test_pre_wired_service_backfills_store_and_health_reads_it(self) -> None:
        """A host following the documented extension point may prewire the
        install service over its own loader and store without mirroring the
        store onto ``extension_install_store``. The container must
        synchronize the field from the supplied service and project health
        from that service's store — never from a freshly forked empty one
        that would disagree with the canonical install lifecycle."""
        store = InMemoryExtensionStore()
        container = _bare_container()
        prewired = ExtensionInstallService(store, loader=UnwiredExtensionLoader())
        container.extension_install_service = prewired

        assert container.ensure_extension_install_service() is prewired
        assert container.extension_install_store is store

        health = container.ensure_extension_health_service()
        assert health._install_store is store


# --- #978: the composition root selects the health store from the backend ---


async def test_create_container_wires_the_sqlite_health_twin(tmp_path: object) -> None:
    """Health evidence and operator decisions are durable-admission state:
    when the container owns a SQLite connection, ``create_container`` must
    wire the SQLite twin — otherwise an operator quarantine/disable recorded
    through the API would vanish on restart and the held extension would
    flip back to ready on the first health request after one."""
    config = AgentConfig(router_api_key="test-key", database_url=f"sqlite:///{tmp_path}/health.db")
    container = await create_container(config)
    try:
        assert container.db_pool is not None
        assert isinstance(container.extension_health_store, SqliteExtensionHealthStore)
        health = container.ensure_extension_health_service()
        assert health._health_store is container.extension_health_store
    finally:
        await container.aclose()


async def test_ephemeral_container_falls_back_to_in_memory_health_store() -> None:
    """``memory://`` owns no SQLite connection, so the deliberate ephemeral
    configuration gets the in-memory twin — the fallback exists for tests
    and explicitly ephemeral containers, not for deployments with a backend."""
    config = AgentConfig(router_api_key="test-key", database_url="memory://")
    container = await create_container(config)
    try:
        assert isinstance(container.extension_health_store, InMemoryExtensionHealthStore)
    finally:
        await container.aclose()


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
class TestCatalogContainerWiring:
    def test_catalog_service_is_lazily_built_and_cached(self) -> None:
        container = _bare_container()
        assert container.catalog_service is None
        service = container.ensure_catalog_service()
        assert service is container.ensure_catalog_service()
        assert container.catalog_service is service

    def test_default_catalog_wiring_uses_in_memory_store_cached_back(self) -> None:
        container = _bare_container()
        service = container.ensure_catalog_service()
        assert isinstance(service._store, InMemoryCatalogStore)
        # The store is cached back onto the container, so a caller that
        # publishes through the store directly and a caller that reads
        # through the service see one snapshot, not two.
        assert container.catalog_store is service._store

    def test_pre_wired_catalog_store_is_kept(self) -> None:
        store = InMemoryCatalogStore()
        container = _bare_container()
        container.catalog_store = store
        service = container.ensure_catalog_service()
        assert service._store is store
        assert container.catalog_store is store

    def test_catalog_opt_in_is_resolved_from_the_organization_policy_layer(self) -> None:
        """The public catalog seam (#3022) reads opt-in from policy state.

        The service's opt-in resolver is the container's policy-backed one: an
        org with no policy record is never opted in (fail closed), and opting
        in happens through the same organization layer the policy routes set —
        audited with the rest of the layer, never UI configuration truth.
        """

        container = _bare_container()
        service = container.ensure_catalog_service()
        # The resolver is the container's policy-backed one (bound method),
        # not a copy that could drift from it.
        assert service._opt_in.__self__ is container
        assert service._opt_in.__func__ is Container._public_catalog_opt_in
        assert container._public_catalog_opt_in("org-x") is False
        # A different org's opt-in does not leak across organizations.
        assert container._public_catalog_opt_in("org-y") is False


async def test_catalog_opt_in_follows_an_audited_policy_change() -> None:
    from maistro.extensions.policy import OrgExtensionPolicy

    container = _bare_container()
    engine = container.ensure_extension_policy_engine()
    await engine.set_org_policy(
        OrgExtensionPolicy(org_id="org-x", public_catalog_opt_in=True),
        actor="org-admin",
    )
    assert container._public_catalog_opt_in("org-x") is True
    assert container._public_catalog_opt_in("org-y") is False


async def test_create_container_wires_the_sqlite_catalog_twin(tmp_path: object) -> None:
    """Published snapshots are discovery state an install decision was made
    from (#3022): when the container owns a SQLite connection, the catalog
    store must be the durable twin — otherwise every published snapshot,
    private and public, vanishes on restart while installed extensions keep
    invoking."""
    config = AgentConfig(router_api_key="test-key", database_url=f"sqlite:///{tmp_path}/catalog.db")
    container = await create_container(config)
    try:
        assert container.db_pool is not None
        assert isinstance(container.catalog_store, SqliteCatalogStore)
        service = container.ensure_catalog_service()
        # One store object backs both catalog seams.
        assert service._store is container.catalog_store
        assert service._public is container.catalog_store
    finally:
        await container.aclose()


async def test_ephemeral_container_catalog_stays_in_memory() -> None:
    """``memory://`` owns no SQLite connection, so the deliberate ephemeral
    configuration gets the process-lifetime store — the fallback exists for
    tests and explicitly ephemeral containers, not for deployments."""
    config = AgentConfig(router_api_key="test-key", database_url="memory://")
    container = await create_container(config)
    try:
        # No relational backend, so the container owns no durable catalog
        # store; the lazily-built service runs on the in-memory store.
        assert container.catalog_store is None
        assert isinstance(container.ensure_catalog_service()._store, InMemoryCatalogStore)
    finally:
        await container.aclose()
