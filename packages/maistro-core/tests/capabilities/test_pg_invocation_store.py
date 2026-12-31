"""Coverage for the PostgreSQL capability Invocation store the container
actually wires: `maistro.capabilities.pg_invocation_store.PgInvocationStore`
(#1079 Finding 3).

Exercised against a fake asyncpg-shaped pool whose query/row shapes mirror
this store's real SQL -- `payload` (JSONB) and `created_at` (a float),
matching Alembic revision 035's actual DDL. `test_invocation_store.py` used
to carry an equivalent suite against a *different*, unwired `PgInvocationStore`
defined in `maistro.capabilities.invocation_store`; that class wrote columns
(`payload_json`, a `datetime` timestamp) that never matched migration 035 and
nothing in production wired it, so it was removed rather than fixed, and this
file exists so the store the container actually uses keeps direct coverage.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.effect_context import new_postgres_effect_context
from maistro.capabilities.invocation import (
    Invocation,
    InvocationExecutionService,
    InvocationStatus,
    StaleInvocationUpdate,
    UnsafeEffectRetry,
)
from maistro.capabilities.pg_invocation_store import PgInvocationStore


class _Provider:
    name = "provider-a"
    slot = "external_write"
    trust_tier = "trusted"


def _finished_at() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


def _resolved_binding(binding_id: str = "binding-1") -> ResolvedBinding:
    binding = Binding(
        binding_id=binding_id,
        workspace_id="ws-1",
        project_id="project-1",
        capability="external_write",
    )
    return ResolvedBinding.from_provider(binding, _Provider())


def _invocation(**overrides: Any) -> Invocation:
    defaults: dict[str, Any] = {
        "invocation_id": "inv-1",
        "run_id": "run-1",
        "node_run_id": "node-run-1",
        "attempt_id": "attempt-1",
        "binding": _resolved_binding(),
        "effect_key": "test:pg-store",
    }
    defaults.update(overrides)
    return Invocation(**defaults)


class _Row(dict):
    """asyncpg rows are mapping-like; a plain dict subclass is enough here."""


class _FakePgInvocationPool:
    """Records the exact INSERT/UPDATE/SELECT shape `PgInvocationStore`
    issues against `payload`/`created_at`, matching migration 035's DDL --
    standing in for a live asyncpg pool the way `_FakePgBindingPool` does for
    `PgBindingStore` in `test_binding_invocation.py`."""

    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}

    async def fetchrow(self, query: str, *args: Any) -> _Row | None:
        if "INSERT INTO" in query:
            invocation_id = args[0]
            if invocation_id in self._rows:
                return None
            row = {
                "invocation_id": invocation_id,
                "run_id": args[1],
                "node_run_id": args[2],
                "attempt_id": args[3],
                "binding_id": args[4],
                "effect_key": args[5],
                "effect_scope": args[6],
                "status": args[7],
                "revision": args[8],
                "created_at": args[9],
                "payload": args[10],
                "scope_kind": args[11],
            }
            if self._claim_conflicts(row):
                # Emulates migration 035's partial unique index
                # uq_capability_invocation_active_effect on
                # (run_id, effect_scope, binding_id, effect_key): the store's
                # INSERT binds the normalized logical scope, so a concurrent
                # NodeRun visit of the same stable effect collides here and
                # `ON CONFLICT DO NOTHING` returns no row.
                return None
            self._rows[invocation_id] = row
            return _Row(invocation_id=invocation_id)
        if "ORDER BY created_at DESC" in query:
            # `_find_effect`: latest row for this run/logical-scope/binding/effect_key.
            run_id, effect_scope, binding_id, effect_key = args
            matches = [
                row
                for row in self._rows.values()
                if row["run_id"] == run_id
                and row["effect_scope"] == effect_scope
                and row["binding_id"] == binding_id
                and row["effect_key"] == effect_key
            ]
            return (
                _Row(payload=matches[-1]["payload"], scope_kind=matches[-1]["scope_kind"])
                if matches
                else None
            )
        if (
            "SELECT payload, scope_kind FROM capability_invocations WHERE invocation_id" in query
            or "SELECT payload FROM capability_invocations WHERE invocation_id" in query
        ):
            row = self._rows.get(args[0])
            return (
                _Row(payload=row["payload"], scope_kind=row["scope_kind"])
                if row is not None
                else None
            )
        raise AssertionError(f"unexpected query: {query!r}")

    _CLAIM_STATUSES = frozenset({"created", "running", "completed", "unknown"})

    def _claim_conflicts(self, candidate: dict[str, Any]) -> bool:
        """Emulates migration 035's partial unique index: every non-FAILED
        status occupies the claim, so only a proven-FAILED record admits a
        new physical dispatch under the same logical identity."""

        if candidate["status"] not in self._CLAIM_STATUSES:
            return False
        return any(
            row["status"] in self._CLAIM_STATUSES
            and row["run_id"] == candidate["run_id"]
            and row["effect_scope"] == candidate["effect_scope"]
            and row["binding_id"] == candidate["binding_id"]
            and row["effect_key"] == candidate["effect_key"]
            for row in self._rows.values()
        )

    async def execute(self, query: str, *args: Any) -> str:
        if "UPDATE capability_invocations" in query:
            invocation_id, revision, scope_kind = args[9], args[10], args[11]
            existing = self._rows.get(invocation_id)
            if existing is None or existing["revision"] != revision:
                return "UPDATE 0"
            # The real UPDATE does not touch the effect_scope column; the
            # fake must preserve it the same way or the emulated claim index
            # would lose the scope after any terminal write.
            self._rows[invocation_id] = {
                "invocation_id": invocation_id,
                "run_id": args[0],
                "node_run_id": args[1],
                "attempt_id": args[2],
                "binding_id": args[3],
                "effect_key": args[4],
                "effect_scope": existing["effect_scope"],
                "status": args[5],
                "revision": args[6],
                "created_at": args[7],
                "payload": args[8],
                "scope_kind": scope_kind,
            }
            return "UPDATE 1"
        raise AssertionError(f"unexpected query: {query!r}")

    async def fetch(self, query: str, *args: Any) -> list[_Row]:
        if "WHERE status IN ($1,$2,$3)" in query:
            allowed = set(args)
            matches = [row for row in self._rows.values() if row["status"] in allowed]
            return [_Row(payload=row["payload"], scope_kind=row["scope_kind"]) for row in matches]
        # list_for_run binds only the run id. list_effect queries also start
        # with WHERE run_id=$1 and the same ORDER BY, so the match must reject
        # any extra predicate or those history reads return the whole run.
        normalized = " ".join(query.split())
        if normalized.endswith("WHERE run_id=$1 ORDER BY created_at ASC, invocation_id ASC"):
            matches = [row for row in self._rows.values() if row["run_id"] == args[0]]
            matches.sort(key=lambda row: (row["created_at"], row["invocation_id"]))
            return [_Row(payload=row["payload"], scope_kind=row["scope_kind"]) for row in matches]
        if "effect_scope=$2" in query:
            run_id, scope_value, binding_id, effect_key = args
            scope_field = "effect_scope"
        elif "binding_id=$2 AND effect_key=$3" in query:
            # The node_run_id=None audit read: the discriminator is dropped
            # from the SQL entirely (binding it to NULL would match no row),
            # so three bound params select every node run under the run.
            run_id, binding_id, effect_key = args
            matches = [
                row
                for row in self._rows.values()
                if row["run_id"] == run_id
                and row["binding_id"] == binding_id
                and row["effect_key"] == effect_key
            ]
            # Insertion order stands in for the real query's `ORDER BY created_at`.
            return [_Row(payload=row["payload"], scope_kind=row["scope_kind"]) for row in matches]
        else:
            run_id, scope_value, binding_id, effect_key = args
            scope_field = "node_run_id"
        matches = [
            row
            for row in self._rows.values()
            if row["run_id"] == run_id
            and row[scope_field] == scope_value
            and row["binding_id"] == binding_id
            and row["effect_key"] == effect_key
        ]
        # Insertion order stands in for the real query's `ORDER BY created_at`.
        return [_Row(payload=row["payload"], scope_kind=row["scope_kind"]) for row in matches]

    def seed(self, invocation: Invocation) -> None:
        self._rows[invocation.invocation_id] = {
            "invocation_id": invocation.invocation_id,
            "run_id": invocation.run_id,
            "node_run_id": invocation.node_run_id,
            "attempt_id": invocation.attempt_id,
            "binding_id": invocation.binding.binding_id,
            "effect_key": invocation.effect_key,
            "effect_scope": invocation.effect_scope or invocation.node_run_id,
            "status": invocation.status.value,
            "revision": invocation.revision,
            "created_at": invocation.created_at.timestamp(),
            "payload": invocation.model_dump_json(),
            "scope_kind": invocation.scope_kind,
        }


async def test_pg_invocation_store_create_persists_and_get_round_trips() -> None:
    store = PgInvocationStore(_FakePgInvocationPool())
    invocation = _invocation()

    created = await store.create(invocation)

    assert created.invocation_id == invocation.invocation_id
    fetched = await store.get(invocation.invocation_id)
    assert fetched is not None
    assert fetched.invocation_id == invocation.invocation_id
    assert fetched.effect_key == invocation.effect_key
    assert await store.get("inv-absent") is None


async def test_pg_invocation_store_create_active_effect_conflict_raises_unsafe_retry() -> None:
    """`ON CONFLICT DO NOTHING` has no explicit target, so it also catches the
    partial-unique-index collision on an already-active effect; `_find_effect`
    then finds the matching row and this is reported as an unsafe retry, not a
    generic already-exists error."""

    pool = _FakePgInvocationPool()
    pool.seed(_invocation())
    store = PgInvocationStore(pool)

    from maistro.capabilities.invocation import UnsafeEffectRetry

    with pytest.raises(UnsafeEffectRetry, match="active or completed"):
        await store.create(_invocation())


async def test_pg_invocation_store_create_id_collision_without_a_matching_effect_raises_value_error() -> (
    None
):
    """A bare `invocation_id` collision that does not share the new row's
    run/node/binding/effect_key -- so `_find_effect` finds nothing -- is a
    generic already-exists error, the defensive fallback for a primary-key
    collision unrelated to the effect-uniqueness guarantee."""

    pool = _FakePgInvocationPool()
    pool.seed(
        _invocation(run_id="run-other", node_run_id="node-run-other", effect_key="test:elsewhere")
    )
    store = PgInvocationStore(pool)

    with pytest.raises(ValueError, match="already exists"):
        await store.create(_invocation())


async def test_pg_invocation_store_save_updates_and_returns_copy() -> None:
    pool = _FakePgInvocationPool()
    store = PgInvocationStore(pool)
    await store.create(_invocation())

    updated = await store.save(_invocation(status=InvocationStatus.RUNNING))

    assert updated.status is InvocationStatus.RUNNING
    persisted = await store.get("inv-1")
    assert persisted is not None
    assert persisted.status is InvocationStatus.RUNNING


async def test_pg_invocation_store_save_of_missing_invocation_raises_key_error() -> None:
    store = PgInvocationStore(_FakePgInvocationPool())

    with pytest.raises(KeyError, match="does not exist"):
        await store.save(_invocation())


async def test_pg_invocation_store_list_effect_filters_and_orders_rows() -> None:
    pool = _FakePgInvocationPool()
    store = PgInvocationStore(pool)
    await store.create(_invocation(invocation_id="inv-1", effect_key="test:pg-store"))
    await store.create(
        _invocation(
            invocation_id="inv-2",
            binding=_resolved_binding("binding-2"),
            effect_key="test:other-effect",
        )
    )

    history = await store.list_effect(
        run_id="run-1",
        node_run_id="node-run-1",
        binding_id="binding-1",
        effect_key="test:pg-store",
    )

    assert [item.invocation_id for item in history] == ["inv-1"]


async def test_pg_invocation_store_list_effect_without_a_node_run_spans_node_runs() -> None:
    """The pg twin of the develop contract: ``node_run_id=None`` spans every
    node run under the run for the binding+effect_key pair. The store must
    drop the discriminator from the SQL rather than bind NULL (an
    ``= NULL`` comparison matches no row), mirroring the SQLite store."""

    pool = _FakePgInvocationPool()
    store = PgInvocationStore(pool)
    # Only a proven-FAILED prior admits a second claim under the same logical
    # identity (the emulated migration-035 partial unique index), so the
    # first visit is a recorded failure and the retry lands under a new node
    # run -- exactly the history the audit read must span.
    await store.create(
        _invocation(
            invocation_id="inv-1",
            effect_key="test:pg-store",
            status=InvocationStatus.FAILED,
            error="EffectNotApplied: the provider proved nothing was applied",
            finished_at=_finished_at(),
        )
    )
    await store.create(
        _invocation(
            invocation_id="inv-2",
            node_run_id="node-run-2",
            effect_key="test:pg-store",
        )
    )
    await store.create(
        _invocation(invocation_id="inv-3", effect_key="test:other-effect"),
    )

    spanned = await store.list_effect(
        run_id="run-1",
        node_run_id=None,
        binding_id="binding-1",
        effect_key="test:pg-store",
    )

    assert [item.invocation_id for item in spanned] == ["inv-1", "inv-2"]


async def test_pg_invocation_store_rejects_cross_node_run_active_effect_claim() -> None:
    """The durable claim index is keyed by the logical effect identity
    (``effect_scope or node_run_id``, migration 035), so a second NodeRun
    visit of the same stable effect cannot create its own Invocation while
    the first visit's outcome is still active (#42, #1194). The conflicting
    row is reported as an unsafe retry -- the effect-contract error -- and
    not as a generic id collision."""

    pool = _FakePgInvocationPool()
    store = PgInvocationStore(pool)
    await store.create(
        _invocation(
            invocation_id="inv-1",
            effect_scope="run-1:charge:order-42",
            status=InvocationStatus.RUNNING,
        )
    )

    with pytest.raises(UnsafeEffectRetry, match="active or completed"):
        await store.create(
            _invocation(
                invocation_id="inv-2",
                node_run_id="node-run-2",
                attempt_id="attempt-2",
                effect_scope="run-1:charge:order-42",
            )
        )


async def test_pg_invocation_store_completed_claim_refuses_later_cross_node_visit() -> None:
    """The claim predicate covers every non-FAILED status, so a visit that
    arrives after the first visit terminalized cannot slip a second physical
    dispatch past the index: the insert collides and the outcome surfaces as
    the effect-contract error (``InvocationExecutionService`` re-reads the
    scoped history on this error and returns the completed result)."""

    pool = _FakePgInvocationPool()
    store = PgInvocationStore(pool)
    await store.create(
        _invocation(
            invocation_id="inv-1",
            effect_scope="run-1:charge:order-42",
            status=InvocationStatus.COMPLETED,
            finished_at=_finished_at(),
        )
    )

    with pytest.raises(UnsafeEffectRetry, match="active or completed"):
        await store.create(
            _invocation(
                invocation_id="inv-2",
                node_run_id="node-run-2",
                attempt_id="attempt-2",
                effect_scope="run-1:charge:order-42",
            )
        )

    # A proven-FAILED record keeps the retry door open for a new visit.
    failed = _invocation(
        invocation_id="inv-3",
        node_run_id="node-run-3",
        attempt_id="attempt-3",
        effect_scope="run-1:charge:order-42",
        status=InvocationStatus.FAILED,
        finished_at=_finished_at(),
        error="provider proved effect not applied",
    )
    await store.create(failed)
    assert failed.invocation_id == "inv-3"


async def test_pg_service_deduplicates_logical_effect_across_node_run_visits() -> None:
    """The durable PostgreSQL counterpart of the in-memory contract: a
    completed prior Invocation for the same logical effect is returned to a
    later NodeRun visit through the scoped history read, without another
    provider call, and the persisted record keeps the dispatching visit's
    identities."""

    class _Provider:
        name = "provider-a"
        slot = "external_write"
        trust_tier = "trusted"

    async def resolver(_binding: Binding) -> _Provider:
        return _Provider()

    calls = 0

    async def execute(_provider: _Provider, request: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"committed": request}

    binding = Binding(
        binding_id="binding-1",
        workspace_id="ws-1",
        project_id="project-1",
        capability="external_write",
    )
    service = InvocationExecutionService(store=PgInvocationStore(_FakePgInvocationPool()))

    async def visit(node_run_id: str, attempt_id: str) -> Invocation:
        return await service.invoke(
            binding=binding,
            run_id="run-1",
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            effect_key="charge:order-42",
            effect_scope="run-1:charge:order-42",
            request={"order": 42},
            resolver=resolver,
            executor=execute,
        )

    first = await visit("node-run-1", "attempt-1")
    replay = await visit("node-run-2", "attempt-2")

    assert calls == 1
    assert replay.invocation_id == first.invocation_id
    assert replay.node_run_id == "node-run-1"
    assert replay.attempt_id == "attempt-1"


def _event_schema_catalogue_rows(query: str) -> list[dict[str, Any]]:
    """Catalogue answers for the composition fixture's migrated Event table."""
    if "FROM pg_attribute a" in query:
        return [{"attname": "event_id", "data_type": "text", "can_insert": True}]
    return [{"columns": ["event_id"]}, {"columns": ["stream_id", "sequence"]}]


class _SchemaConnection:
    """Every read the composition preflight issues, answered without a server."""

    def __init__(self, executed: list[str]) -> None:
        self._executed = executed

    async def execute(self, query: str, *args: Any) -> str:
        # The live path ensures all three effect schemas, not only the
        # ledger's, so asserting that every statement names
        # `capability_invocations` was a property of the helper this test
        # used to call rather than of the composition it stands for.
        self._executed.append(query)
        return "OK"

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self._executed.append(query)
        return _event_schema_catalogue_rows(query)

    async def fetchval(self, query: str, *args: Any) -> Any:
        # The readiness preflight asks the watermark (075) privilege
        # questions through fetchval; the double answers granted. The
        # approval schema reconciliation (#2405) reads the live constraint
        # catalog through the same method -- this double answers "not the
        # legacy shape" so the wiring test stays about wiring, not about
        # DDL state.
        if "has_table_privilege" in query:
            return True
        return None

    def transaction(self) -> Any:
        class _Transaction:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, *args: Any) -> None:
                return None

        return _Transaction()


async def test_container_selects_the_pg_invocation_ledger_when_a_pool_is_wired() -> None:
    """The container's durable-backend precedence picks the canonical ledger.

    With a PostgreSQL pool wired, capability Invocations must live in
    ``PgInvocationStore`` (schema ensured), not the SQLite or in-memory
    fallback -- the ledger the replay contract reconciles against.
    """
    executed: list[str] = []

    class _Acquire:
        def __init__(self) -> None:
            self._conn = _SchemaConnection(executed)

        async def __aenter__(self) -> _SchemaConnection:
            return self._conn

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _SchemaPool(_FakePgInvocationPool):
        def acquire(self) -> _Acquire:
            return _Acquire()

    # Through the live composition path, not a helper only this test called.
    # `_wire_capability_invocations` selected the ledger on its own until the
    # effect context took that job over; keeping the test pointed at it left
    # a production function whose only caller was this line (vulture, #1195).
    context = await new_postgres_effect_context(_SchemaPool())

    assert isinstance(context.invocation_store, PgInvocationStore)
    assert any("capability_invocations" in q for q in executed), (
        "the ledger's schema was never ensured on the wired pool"
    )
    assert await context.invocation_store.get("inv-absent") is None


async def test_postgres_effect_context_reuses_already_selected_stores() -> None:
    """#1133 AC-8, the PostgreSQL leg of the injection contract covered above
    for SQLite: if the Container already selected durable Invocation/Event/
    Approval stores on this pool, the builder must thread those exact
    instances through rather than opening a second store behind them -- two
    objects reading and writing the same tables without knowing about each
    other.
    """
    from maistro.capabilities.approval_store import PgApprovalStore
    from maistro.events.pg_envelope import PgEventStore

    class _Transaction:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _SchemaConnection:
        async def execute(self, query: str, *args: Any) -> str:
            return "OK"

        def transaction(self) -> _Transaction:
            return _Transaction()

    class _Acquire:
        def __init__(self) -> None:
            self._conn = _SchemaConnection()

        async def __aenter__(self) -> _SchemaConnection:
            return self._conn

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _SchemaPool(_FakePgInvocationPool):
        def acquire(self) -> _Acquire:
            return _Acquire()

    pool = _SchemaPool()
    invocation_store = PgInvocationStore(pool)
    event_store = PgEventStore(pool)
    approvals = PgApprovalStore(pool)

    context = await new_postgres_effect_context(
        pool,
        invocation_store=invocation_store,
        event_store=event_store,
        approvals=approvals,
    )

    assert context.invocation_store is invocation_store
    assert context.event_store is event_store
    assert context.approval_store is approvals


async def test_pg_invocation_store_mutation_contracts() -> None:
    # L81, L82, L92, L93: ensure_schema executes every non-empty DDL statement and skips blank ones
    executed: list[str] = []

    class _Tx:
        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _Conn:
        async def execute(self, sql: str, *args: Any) -> str:
            executed.append(sql)
            return "OK"

        def transaction(self) -> _Tx:
            return _Tx()

    class _Acq:
        async def __aenter__(self) -> _Conn:
            return _Conn()

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _SchemaPool(_FakePgInvocationPool):
        def acquire(self) -> _Acq:
            return _Acq()

    pool = _SchemaPool()
    store = PgInvocationStore(pool)
    await store.ensure_schema()
    assert all(q.strip() for q in executed)
    assert any("CREATE TABLE IF NOT EXISTS capability_invocations" in q for q in executed)
    assert any("CREATE INDEX IF NOT EXISTS idx_capability_invocation_effect" in q for q in executed)
    assert any("CREATE UNIQUE INDEX uq_capability_invocation_active_effect" in q for q in executed)
    assert any("UPDATE capability_invocations SET effect_scope" in q for q in executed)

    # L124 (deep=True on create), L134 (revision + 1 from odd revision=3 -> 4!), L162 (deep=True on save)
    inv_in = _invocation(
        invocation_id="inv-deep",
        revision=3,
        request={"nested": ["a"]},
    )
    created = await store.create(inv_in)
    assert created.revision == 3
    created.request["nested"].append("mutated-create")
    assert inv_in.request["nested"] == ["a"]

    saved = await store.save(inv_in)
    assert saved.revision == 4
    saved.request["nested"].append("mutated-save")
    assert inv_in.request["nested"] == ["a"]
    reloaded = await store.get("inv-deep")
    assert reloaded is not None
    assert reloaded.revision == 4

    # L155 (result != "UPDATE 1" -> <): "UPDATE 2" (> "UPDATE 1") must raise StaleInvocationUpdate
    class _OverUpdatePool(_FakePgInvocationPool):
        async def execute(self, query: str, *args: Any) -> str:
            return "UPDATE 2"

    over_pool = _OverUpdatePool()
    over_pool.seed(_invocation(invocation_id="inv-over", revision=1))
    over_store = PgInvocationStore(over_pool)
    with pytest.raises(StaleInvocationUpdate, match="updated concurrently"):
        await over_store.save(_invocation(invocation_id="inv-over", revision=1))

    # L166 & L208: keyword-only params on list_effect and list_ambiguous
    with pytest.raises(TypeError):
        await store.list_effect("run-1", None, "binding-1", "k")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await store.list_ambiguous(datetime(2026, 1, 1, tzinfo=UTC))  # type: ignore[misc]

    # L221-224: list_ambiguous covers UNKNOWN (always included even if fresh!),
    # CREATED/RUNNING with started_at <, ==, > stale_before, and started_at=None falling back to created_at
    amb_pool = _FakePgInvocationPool()
    amb_store = PgInvocationStore(amb_pool)
    cutoff = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    early = cutoff - timedelta(seconds=10)
    late = cutoff + timedelta(seconds=10)

    # 1. UNKNOWN with fresh timestamps -> MUST be included (kills L221 Is_Gt/GtE/Lt/LtE/IsNot/NotEq & L222 OrWithAnd)
    amb_pool.seed(
        _invocation(
            invocation_id="inv-unknown-fresh",
            effect_key="k1",
            status=InvocationStatus.UNKNOWN,
            created_at=late,
            started_at=late,
            finished_at=late,
        )
    )
    # 2. RUNNING with started_at == cutoff -> MUST be included (kills L224 LtE_Lt / LtE_Gt / LtE_Is / LtE_NotEq)
    amb_pool.seed(
        _invocation(
            invocation_id="inv-running-eq",
            effect_key="k2",
            status=InvocationStatus.RUNNING,
            created_at=early,
            started_at=cutoff,
        )
    )
    # 3. RUNNING with started_at < cutoff -> MUST be included (kills L224 LtE_Eq / LtE_GtE / LtE_Is)
    amb_pool.seed(
        _invocation(
            invocation_id="inv-running-lt",
            effect_key="k3",
            status=InvocationStatus.RUNNING,
            created_at=early,
            started_at=early,
        )
    )
    # 4. RUNNING with started_at > cutoff (even though created_at < cutoff!) -> MUST be excluded
    #    (kills L224 LtE_Gt / LtE_GtE / LtE_IsNot / LtE_NotEq / AndWithOr / OrWithAnd!)
    amb_pool.seed(
        _invocation(
            invocation_id="inv-running-gt",
            effect_key="k4",
            status=InvocationStatus.RUNNING,
            created_at=early,
            started_at=late,
        )
    )
    # 5. CREATED with started_at=None and created_at < cutoff -> MUST be included (kills L224 started_at or created_at -> and)
    amb_pool.seed(
        _invocation(
            invocation_id="inv-created-stale",
            effect_key="k5",
            status=InvocationStatus.CREATED,
            created_at=early,
            started_at=None,
        )
    )
    # 6. CREATED with started_at=None and created_at > cutoff -> MUST be excluded
    amb_pool.seed(
        _invocation(
            invocation_id="inv-created-fresh",
            effect_key="k6",
            status=InvocationStatus.CREATED,
            created_at=late,
            started_at=None,
        )
    )
    # 7. COMPLETED with old timestamp -> MUST be excluded
    amb_pool.seed(
        _invocation(
            invocation_id="inv-completed-old",
            effect_key="k7",
            status=InvocationStatus.COMPLETED,
            created_at=early,
            started_at=early,
            finished_at=early,
        )
    )

    ambiguous = await amb_store.list_ambiguous(stale_before=cutoff)
    assert {i.invocation_id for i in ambiguous} == {
        "inv-unknown-fresh",
        "inv-running-eq",
        "inv-running-lt",
        "inv-created-stale",
    }


async def test_pg_invocation_store_list_for_run_returns_only_that_run_in_order() -> None:
    pool = _FakePgInvocationPool()
    store = PgInvocationStore(pool)
    later = datetime(2026, 6, 1, 12, 0, 1, tzinfo=UTC)
    earlier = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
    await store.create(_invocation(invocation_id="inv-b", effect_key="write:b", created_at=later))
    await store.create(_invocation(invocation_id="inv-a", effect_key="write:a", created_at=earlier))
    await store.create(
        _invocation(
            invocation_id="inv-other",
            run_id="run-other",
            node_run_id="node-other",
            effect_key="write:other",
        )
    )

    listed = await store.list_for_run("run-1")
    assert [item.invocation_id for item in listed] == ["inv-a", "inv-b"]
    assert await store.list_for_run("run-missing") == []
