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

Both compositions also carry the canonical settlement continuation (#2724):
a settle-able door must forward every settlement to the durable store's
``submit_hitl_answer`` — without it, a verifier-composed deployment records
settlement rows the graph never reads, the parallel-record defect the
certification rounds pinned. The composition is asserted here because a
missing continuation fails silently: settlements succeed and nothing resumes.
"""

from __future__ import annotations

from typing import Any

from maistro.interactions import (
    ExternalCanonicalSettlement,
    ExternalInteractionGateway,
    InMemoryInteractionInviteStore,
)
from maistro.interactions.pg_store import PgInteractionInviteStore
from maistro_server.main import _compose_interaction_gateway


class _GraphRunStoreShaped:
    """Durable-store-shaped stand-in proving composition wiring, not SQL."""

    async def get(self, run_id: str) -> None:  # pragma: no cover - never called here
        raise AssertionError("composition must not touch the durable store")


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
    gateway = _compose_interaction_gateway(_shaped_pool(), _GraphRunStoreShaped())
    store = gateway._store
    assert isinstance(store, PgInteractionInviteStore)


def test_no_database_composes_the_process_local_reference() -> None:
    gateway = _compose_interaction_gateway(None, _GraphRunStoreShaped())
    store = gateway._store
    assert isinstance(store, InMemoryInteractionInviteStore)


def test_gateway_is_the_single_authority_type() -> None:
    """Both compositions answer through the one gateway type the routes use."""
    assert isinstance(
        _compose_interaction_gateway(None, _GraphRunStoreShaped()), ExternalInteractionGateway
    )
    assert isinstance(
        _compose_interaction_gateway(_shaped_pool(), _GraphRunStoreShaped()),
        ExternalInteractionGateway,
    )


def test_both_compositions_carry_the_canonical_settlement_continuation() -> None:
    """A settle-able door always forwards settlements to the durable store.

    The continuation is the #2724 repair: without it, settlements are
    recorded while the waiting NodeRun stays parked forever — a parallel
    record beside the canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt``
    spine. Composition is where that must be impossible to forget, so the
    gateway this function builds is asserted to hold the adapter bound to
    the durable store the process owns.
    """
    durable = _GraphRunStoreShaped()
    for gateway in (
        _compose_interaction_gateway(None, durable),
        _compose_interaction_gateway(_shaped_pool(), durable),
    ):
        continuation = gateway._canonical
        assert isinstance(continuation, ExternalCanonicalSettlement)
        assert continuation._store is durable


def test_no_durable_store_composes_without_a_continuation() -> None:
    """A container without a durable graph store cannot continue settlements.

    The adapter would dereference ``None`` on the first settlement, so the
    composition leaves the gateway uncomposed-canonical rather than wiring a
    lookalike store that raises ``AttributeError`` mid-settle.
    """
    gateway = _compose_interaction_gateway(None, None)
    assert gateway._canonical is None
