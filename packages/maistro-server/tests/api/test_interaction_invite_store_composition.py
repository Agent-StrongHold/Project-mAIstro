"""The startup composition picks the invite store the deployment can honor.

``_compose_interaction_gateway`` is where #2724/#2721's durable seam is
plugged: with a canonical-spine pool the gateway owns the PostgreSQL-backed
``InteractionInviteStore`` (outstanding tokens survive restart and are
visible to every replica), without one it owns the process-local reference
(#2719's single-process scope). Composing the wrong one for the deployment
either loses every token on restart that did not have to be lost, or fails
a pool-less process at startup — so the choice itself is asserted, not just
the stores' behavior (which the real-PG leg in
``packages/maistro-core/tests/interactions/test_pg_invite_store.py`` owns).
"""

from __future__ import annotations

from typing import Any

from maistro.interactions import ExternalInteractionGateway, InMemoryInteractionInviteStore
from maistro.interactions.pg_store import PgInteractionInviteStore
from maistro_server.main import _compose_interaction_gateway


def _shaped_pool() -> Any:
    """An object shaped enough for store construction, without a database.

    ``PgInteractionInviteStore`` stores the pool reference at construction;
    every query goes through ``pool.acquire()`` only when called. A minimal
    stand-in proves the composition wiring, not the SQL — the SQL is proven
    against real PostgreSQL by the module named in this docstring.
    """

    class _PoolShaped:
        def acquire(self) -> None:  # pragma: no cover - never called here
            raise AssertionError("composition must not touch the pool")

    return _PoolShaped()


def test_database_composes_the_durable_invite_store() -> None:
    gateway = _compose_interaction_gateway(_shaped_pool())
    store = gateway._store
    assert isinstance(store, PgInteractionInviteStore)


def test_no_database_composes_the_process_local_reference() -> None:
    gateway = _compose_interaction_gateway(None)
    store = gateway._store
    assert isinstance(store, InMemoryInteractionInviteStore)


def test_gateway_is_the_single_authority_type() -> None:
    """Both compositions answer through the one gateway type the routes use."""
    assert isinstance(_compose_interaction_gateway(None), ExternalInteractionGateway)
    assert isinstance(_compose_interaction_gateway(_shaped_pool()), ExternalInteractionGateway)
