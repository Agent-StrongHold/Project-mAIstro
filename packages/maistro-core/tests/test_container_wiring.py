"""create_container() wires the PR #216 subsystems (follow-up wiring pass).

Each subsystem merged as a standalone library module (resilience P1, durable
events, LLM providers, observability replay, identity lifecycle, A2A broker,
harness hierarchy, personas, skill import, OAuth) must be constructed,
connected, and reachable on the container.
"""

from __future__ import annotations

import base64
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.container import Container, create_container
from maistro.persistence.audit_pages import AUDIT_PAGE_INDEXES
from maistro.persistence.decision_evidence import DECISION_COLUMNS
from maistro.providers.errors import ProviderConfigError
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.config import AgentConfig

PERSONA_YAML = Path(__file__).parent / "personas" / "fixtures" / "plant_wellness_local_seller.yaml"


async def _container(**overrides: object) -> Container:
    return await create_container(AgentConfig(router_api_key="test-key", **overrides))  # type: ignore[arg-type]


# --- Exposure ---------------------------------------------------------------


async def _provisioned_root(container, workspace_id: str) -> str:
    """A scratch Workspace provisioned through the canonical authority (#37).

    The container's Project store verifies Workspace existence before minting
    a Root, so test scaffolding provisions the Workspace the same way the
    product does — through `workspace_store.create` — instead of asking the
    scope store to mint scope for an id nothing owns.
    """
    if await container.workspace_store.get(workspace_id) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace_id, workspace_id=workspace_id
        )
    return (await container.project_scope_store.create_root(workspace_id)).project_id


async def test_container_exposes_all_new_subsystems() -> None:
    container = await _container()
    for attr in (
        "resilience_policies",
        "event_bus",
        "canonical_event_publisher",
        "durable_event_log",
        "trigger_store",
        "invocation_store",
        "handler_caller",
        "provider_registry",
        "llm_router",
        "record_store",
        "pii_detector",
        "identity_store",
        "token_store",
        "secret_store",
        "harness_registry",
        "hierarchy",
        "golden_record_store",
        "skill_registry",
        "policy_attachment_store",
        "oauth_state_store",
        "identity_linker",
        "harness_adapters",
        "spawn_harness_node",
        "capability_effects",
        "usage_log",
        "code_registry",
        "code_invoker",
    ):
        assert getattr(container, attr) is not None, f"container.{attr} is not wired"


async def test_sqlite_backend_wires_sqlite_durable_event_stores() -> None:
    from maistro.events.envelope import SqliteEventStore

    container = await _container(database_url="sqlite://")
    assert container.stores_memory_backed is True
    assert type(container.elevation_store).__name__ == "SqliteElevationStore"
    assert type(container.usage_log_persistence).__name__ == "SqliteUsageLog"
    assert type(container.durable_event_log).__name__ == "SqliteEventLog"
    assert type(container.trigger_store).__name__ == "SqliteTriggerStore"
    assert type(container.invocation_store).__name__ == "SqliteInvocationStore"
    assert isinstance(container.capability_effects.event_store, SqliteEventStore)
    event = await container.durable_event_log.append("task.created", source="test")
    assert (await container.durable_event_log.get(event.id)) is not None
    container.usage_log.record("provider:model", input_tokens=7, now=1000.0)
    await container.flush_usage_log()
    restored = await container.usage_log_persistence.restore()
    from maistro.quota.rate_profile import LimitUnit

    assert restored.tokens_since("provider:model", 3600, LimitUnit.INPUT_TOKENS, now=1000.0) == 7


async def test_flush_usage_log_is_a_noop_without_persistence() -> None:
    """`None` persistence is the explicit ephemeral profile (#72).

    Callers own the response boundary and call `flush_usage_log()`
    unconditionally, so an ephemeral container absorbs the call instead of
    making every boundary probe `usage_log_persistence` first — the same
    contract `aclose()` already relies on at shutdown.
    """
    container = await _container()

    assert container.usage_log_persistence is None
    container.usage_log.record("provider:model", input_tokens=3, now=1000.0)
    await container.flush_usage_log()  # must not raise
    assert container.usage_log.events_for("provider:model") != ()


async def test_fresh_container_provisions_the_configured_workspace_and_its_owner() -> None:
    """#1152 review: the Run boundary must never outlive its membership rows.

    A fresh standalone deployment admits Runs into `config.workspace_id`
    through the default admitter path, and the Run read boundary answers on
    Workspace membership. Startup therefore provisions the configured
    Workspace and its owner (the unauthenticated `dev` principal) before the
    boundary is installed — otherwise the very first admitted run_id would
    404 for the only principal the server can name.
    """
    from maistro.workspaces.model import WorkspaceRole
    from maistro.workspaces.wiring import DEFAULT_WORKSPACE_OWNER

    container = await _container()
    workspace = await container.workspace_store.get(container.task_admitter.default_workspace_id)
    assert workspace is not None, "startup did not provision the configured Workspace"
    membership = await container.workspace_store.get_membership(
        workspace.workspace_id, user_id=DEFAULT_WORKSPACE_OWNER
    )
    assert membership is not None and membership.role is WorkspaceRole.OWNER


async def test_provisioning_is_idempotent_across_a_restart() -> None:
    """A restart (or a replica) finds the row and skips the write: one
    Workspace, one OWNER membership, no duplicate-root failure."""
    from maistro.container import _provision_configured_workspace
    from maistro.workspaces.model import WorkspaceRole
    from maistro.workspaces.store import InMemoryWorkspaceStore
    from maistro.workspaces.wiring import DEFAULT_WORKSPACE_OWNER

    store = InMemoryWorkspaceStore()
    await _provision_configured_workspace(store, "default")
    await _provision_configured_workspace(store, "default")

    workspace = await store.get("default")
    assert workspace is not None
    membership = await store.get_membership("default", user_id=DEFAULT_WORKSPACE_OWNER)
    assert membership is not None and membership.role is WorkspaceRole.OWNER


async def test_a_lost_create_race_keeps_provisioning_idempotent() -> None:
    """The replica that lost the concurrent first start must not fail boot:
    its create() loses to the winner's unique constraint, but the row the
    winner wrote is exactly the one the loser was trying to make, so the
    re-check swallows the refusal."""
    from maistro.container import _provision_configured_workspace
    from maistro.workspaces.store import InMemoryWorkspaceStore

    class LostCreateRaceStore(InMemoryWorkspaceStore):
        def __init__(self) -> None:
            super().__init__()
            self.create_attempts = 0

        async def create(self, **kwargs: Any) -> Any:
            self.create_attempts += 1
            await super().create(**kwargs)  # the concurrent winner's row lands
            raise RuntimeError("duplicate key value violates unique constraint")

    store = LostCreateRaceStore()
    await _provision_configured_workspace(store, "default")
    assert store.create_attempts == 1
    assert (await store.get("default")) is not None


async def test_provisioning_fails_loudly_when_the_row_never_lands() -> None:
    """A create() that raises with no visible row afterwards is a real fault,
    not a lost race — the helper must propagate it, not boot half-wired."""
    from maistro.container import _provision_configured_workspace

    class BrokenStore:
        async def get(self, workspace_id: str, *, principal_id: str | None = None) -> None:
            return None

        async def create(self, **kwargs: object) -> None:
            raise RuntimeError("write refused")

    with pytest.raises(RuntimeError, match="write refused"):
        await _provision_configured_workspace(BrokenStore(), "default")  # type: ignore[arg-type]


async def test_context_assembly_uses_the_canonical_scope_store() -> None:
    container = await _container(database_url="sqlite://")

    assert container.project_store is container.project_scope_store
    root_project_id = await _provisioned_root(container, "context-wiring")
    assert await container.context_assembly_policy.layer0(root_project_id) == ""


async def test_aclose_releases_working_memory_projections_but_never_the_log() -> None:
    """The graphs are process-local caches over the durable log (#301).

    Shutdown releases what the container took — the live projections — and
    the observation log they were hydrated from stays exactly where it is.
    """
    container = await _container(database_url="sqlite://")
    manager = container.working_log
    assert manager is not None
    await manager.observe("ws-shutdown", cycle=1, text="durable across shutdown")
    await manager.projection("ws-shutdown")
    assert manager.hot("ws-shutdown") is not None
    # The entry is in the log, not only in the graph.
    assert len(await manager.store.list_entries("ws-shutdown")) == 1

    await container.aclose()

    assert manager.hot("ws-shutdown") is None


async def test_sentinel_decision_reaches_durable_policy_decision_topic() -> None:
    """The product composition root emits ADR-037 `policy.decision` events.

    `create_container` must attach the same durable event log the rest of the
    engine uses, and the event must carry the signature public material the
    audit record carries.
    """
    from maistro.security.sentinel.authz_types import Principal
    from maistro.types.config import SecurityConfig

    container = await _container(
        security=SecurityConfig(permissions={"deploy": frozenset({"admin"})})
    )
    decision = await container.sentinel.authorize(
        "deploy", Principal("owner-1", "human", ("admin",)), args={"change": "42"}
    )
    assert decision.integrity is not None

    events = await container.durable_event_log.query(event_type="policy.decision")
    assert len(events) == 1
    payload = events[0].payload
    assert payload["decision"] == "allowed"
    assert payload["integrity"]["key_id"] == decision.integrity.key_id
    assert payload["integrity"]["signature"] == decision.integrity.signature
    assert payload["integrity"]["public_key"] == decision.integrity.public_key


async def test_container_reloads_stable_sentinel_signing_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A configured signing seed is the same key across container creations."""
    from maistro.types.config import SecurityConfig

    seed = base64.urlsafe_b64encode(b"\x02" * 32).rstrip(b"=").decode("ascii")
    monkeypatch.setenv("MAISTRO_SENTINEL_SIGNING_KEY", seed)
    first = await _container(security=SecurityConfig())
    second = await _container(security=SecurityConfig())

    assert first.sentinel.verification_keyring == second.sentinel.verification_keyring
    assert len(first.sentinel.verification_keyring) == 1


async def test_signed_tool_decisions_survive_container_restart_with_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wired tool-call boundary retains both verdicts and canonical events."""
    from dataclasses import replace

    from maistro.security._types import AuthContext
    from maistro.security.sentinel.integrity import verify_decision
    from maistro.types.config import SecurityConfig

    seed = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
    monkeypatch.setenv("MAISTRO_SENTINEL_SIGNING_KEY", seed)
    monkeypatch.setenv("MAISTRO_AUDIT_SIGNING_KEY", seed)
    config = {
        "database_url": f"sqlite:///{tmp_path / 'signed.db'}",
        "security": SecurityConfig(permissions={"deploy": frozenset({"admin"})}),
    }
    first = await _container(**config)
    try:
        for role, allowed in (("admin", True), ("guest", False)):
            verdict = await first.sentinel.pre_call(
                "deploy",
                {"credential": "must-not-be-retained"},
                AuthContext(user_id=role, org_id="tenant-a", roles=frozenset({role})),
                {},
            )
            assert verdict.allowed is allowed
        pinned = first.sentinel.verification_keyring
    finally:
        await first.aclose()
    second = await _container(**config)
    try:
        rows = await second.audit_log.get_entries(org_id="tenant-a")
        assert {row.verdict for row in rows} == {"allowed", "denied"}
        assert await second.audit_log.get_entries(org_id="tenant-b") == []
        events = await second.durable_event_log.query(event_type="policy.decision")
        assert len(events) == 2
        for row in rows:
            assert verify_decision(row, trusted_keys=pinned)
            assert second.audit_log.verify(row)
            assert not verify_decision(replace(row, org_id="tenant-b"), trusted_keys=pinned)
            assert any(
                event.payload["integrity"]["signature"] == row.integrity.signature
                for event in events
            )
        assert "must-not-be-retained" not in repr(rows) + repr(events)
    finally:
        await second.aclose()


async def test_container_refuses_malformed_sentinel_signing_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Falling back to an ephemeral key would silently break pinned verification."""
    from maistro.types.config import AgentConfig
    from maistro.types.errors import ConfigError

    monkeypatch.setenv("MAISTRO_SENTINEL_SIGNING_KEY", "not-a-key")
    with pytest.raises(ConfigError, match="MAISTRO_SENTINEL_SIGNING_KEY"):
        await create_container(AgentConfig(router_api_key="test-key"))


# --- Resilience (ADR-066) ----------------------------------------------------


async def test_resilience_policy_store_has_operator_defaults() -> None:
    container = await _container()
    policy = await container.resilience_policies.get("any-agent", "tools", "rate_limit")
    assert policy.max_p1_retries == 5
    refusal = await container.resilience_policies.get("any-agent", "agents", "llm_refusal")
    assert refusal.decide(1, "llm_refusal") == "escalate"


# --- Durable events (ADR-086) -------------------------------------------------


async def test_bus_events_are_bridged_into_the_durable_log() -> None:
    from maistro.events.bus import Event

    container = await _container()
    await container.event_bus.emit(Event(event_type="agent.created", source="test"))
    logged = await container.durable_event_log.query(event_type="agent.created")
    assert len(logged) == 1
    assert logged[0].source == "test"


async def test_process_durable_events_delivers_to_matching_trigger() -> None:
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    container = await _container()
    delivered = []

    async def _caller(trigger: object, event: object) -> None:
        delivered.append((trigger, event))

    container.handler_caller = _caller
    await container.trigger_store.add(
        TriggerDefinition(
            trigger_id="t1",
            name="on-agent",
            event_pattern="agent.*",
            handler_url="http://handlers.invalid/agent",
            replay_safety=ReplaySafety.IDEMPOTENT,
            contract_ref="contract-v1",
        )
    )
    await container.durable_event_log.append("agent.created")
    cursor = await container.process_durable_events()
    assert len(delivered) == 1
    assert cursor == container.durable_event_cursor > 0

    triggers = await container.list_durable_triggers()
    assert [t.trigger_id for t in triggers] == ["t1"]
    await container.set_durable_trigger_enabled("t1", False)
    assert not (await container.trigger_store.get("t1")).enabled  # type: ignore[union-attr]


async def test_durable_bridge_failure_is_explicit() -> None:
    from maistro.events.bus import Event, EventSubscriberFailure

    container = await _container()

    async def fail_append(**_kwargs: object) -> None:
        raise OSError("event store unavailable")

    container.durable_event_log.append = fail_append  # type: ignore[method-assign]
    with pytest.raises(EventSubscriberFailure, match="event store unavailable"):
        await container.event_bus.emit(Event(event_type="agent.created"))
    assert container.event_bus.get_history() == []


def _record_ids_caller(sink: list[int]):
    async def _caller(trigger: object, event: Any) -> None:
        sink.append(event.id)

    return _caller


async def test_durable_event_cursor_survives_a_restart(tmp_path: Path) -> None:
    """#1163: a restart used to replay `durable_event_log` from zero every
    time, because the cursor lived only as a plain `int` on the `Container`.
    A fresh `Container` sharing the same durable SQLite database must instead
    resume from the position the first container's tick durably committed.
    """
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    db_url = f"sqlite:///{tmp_path / 'events.db'}"
    delivered_first: list[int] = []

    container1 = await _container(database_url=db_url)
    try:
        container1.handler_caller = _record_ids_caller(delivered_first)  # type: ignore[assignment]
        await container1.trigger_store.add(
            TriggerDefinition(
                trigger_id="t1",
                event_pattern="agent.*",
                handler_url="http://handlers.invalid/agent",
                replay_safety=ReplaySafety.IDEMPOTENT,
                contract_ref="contract-v1",
            )
        )
        await container1.durable_event_log.append("agent.created")
        await container1.durable_event_log.append("agent.created")
        cursor1 = await container1.process_durable_events()
        assert cursor1 == 2
        assert delivered_first == [1, 2]
        # Simulate the old process being gone: its lease is renewed to an
        # already-expired one rather than left at the normal 300s, standing
        # in for however long a real restart takes to notice and wait out.
        await container1.consumer_cursor_store.claim(
            LEGACY_BRIDGE_CONSUMER_ID,
            holder=container1._durable_events_holder,
            lease_seconds=-1.0,
        )
    finally:
        if container1.db_pool is not None:
            await container1.db_pool.close()

    delivered_second: list[int] = []
    container2 = await _container(database_url=db_url)
    try:
        # "Restart": a fresh Container/process (a different holder id), same
        # underlying database, no tick performed yet. The durable position
        # must already read back as 2, not 0 -- proving it is the store, not
        # an in-process default, that answers the claim.
        lease = await container2.consumer_cursor_store.claim(
            LEGACY_BRIDGE_CONSUMER_ID, holder=container2._durable_events_holder
        )
        assert lease is not None
        assert lease.position == 2

        container2.handler_caller = _record_ids_caller(delivered_second)  # type: ignore[assignment]
        await container2.trigger_store.add(
            TriggerDefinition(
                trigger_id="t1",
                event_pattern="agent.*",
                handler_url="http://handlers.invalid/agent",
                replay_safety=ReplaySafety.IDEMPOTENT,
                contract_ref="contract-v1",
            )
        )
        await container2.durable_event_log.append("agent.created")  # id 3
        cursor2 = await container2.process_durable_events()

        # Only the new event is redelivered -- restart did not replay ids 1-2.
        assert cursor2 == 3
        assert delivered_second == [3]
    finally:
        if container2.db_pool is not None:
            await container2.db_pool.close()


async def test_a_held_tick_lease_stops_a_second_replica_from_reticking() -> None:
    """#1163: of several replicas that might tick the bridge at once, only
    the lease holder should re-scan/redispatch this round -- ticking under a
    live lease held by someone else must not repeat that work."""
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID

    container = await _container()

    other_replica_lease = await container.consumer_cursor_store.claim(
        LEGACY_BRIDGE_CONSUMER_ID, holder="other-replica"
    )
    assert other_replica_lease is not None

    cursor = await container.process_durable_events()

    assert cursor == container.durable_event_cursor == 0


async def test_a_tick_with_nothing_new_does_not_advance_the_stored_cursor() -> None:
    """#1163: `process_durable_events` must not write to the cursor store at
    all when nothing new settled this round (`new_cursor == lease.position`)
    -- only a real advance is worth a write."""
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID

    container = await _container()

    cursor = await container.process_durable_events()
    assert cursor == container.durable_event_cursor == 0

    # A second claim (a different holder, after this container's own lease
    # would need to have been renewed/expired) proves the store's own
    # position is still untouched, not just the in-process cache.
    lease = await container.consumer_cursor_store.claim(
        LEGACY_BRIDGE_CONSUMER_ID, holder=container._durable_events_holder
    )
    assert lease is not None
    assert lease.position == 0


class TestReplayAcknowledgementOnTheLog:
    """#836: `process_durable_events` must also acknowledge the settled
    position on the durable log itself (`EventLogStore.acknowledge_replay`).
    The `event_replay_cursors` table ships beside `event_log` on every
    backend and revision 065 manages it in PostgreSQL; a bridge tick that
    never wrote it left the log's replay acknowledgement dead in production
    and the table permanently empty.
    """

    async def test_a_settled_tick_acknowledges_the_log_and_an_empty_tick_does_not(self) -> None:
        container = await _container()
        from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID

        # Nothing settled yet: neither cursor store is written.
        assert await container.process_durable_events() == 0
        assert await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 0

        await container.durable_event_log.append("agent.created")
        cursor = await container.process_durable_events()

        # The settled position is acknowledged on the log, under the same
        # consumer identity the cursor store uses.
        assert cursor > 0
        assert (
            await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == cursor
        )

    async def test_the_acknowledgement_holds_below_a_hole_and_agrees_with_the_cursor_store(
        self,
    ) -> None:
        from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
        from maistro.events.trigger_store import TriggerDefinition

        container = await _container()
        delivered: list[int] = []
        container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
        await container.trigger_store.add(
            TriggerDefinition(trigger_id="t1", event_pattern="agent.*")
        )
        log = _HidingLog(container.durable_event_log, hidden={2})
        container.durable_event_log = log  # type: ignore[assignment]
        for _ in range(3):
            await log.append("agent.created")

        cursor = await container.process_durable_events()

        # The log acknowledgement stops at the same gap-safe position the
        # cursor store persists: id 2 is not settled, so neither store may
        # claim past it.
        assert cursor == 1
        assert await _durable_position(container) == 1
        assert await log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 1

        log.hidden.clear()
        cursor = await container.process_durable_events()

        assert cursor == 3
        assert await log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 3


class TestFencedReplayAcknowledgement:
    """#2511: the log's `event_replay_cursors` row has no fencing token of
    its own, so `process_durable_events` must fence it through the
    primary cursor: a rejected `advance` (the tick's lease was taken
    over mid-flight) acknowledges nothing and claims no progress, and an
    accepted advance acknowledges the authoritative cursor re-read from
    the store — never the tick's own possibly-stale view.
    """

    async def test_a_rejected_advance_acknowledges_nothing_and_reports_the_authoritative_cursor(
        self,
    ) -> None:
        from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
        from maistro.events.invocations import ReplaySafety
        from maistro.events.trigger_store import TriggerDefinition

        container = await _container()
        delivered: list[int] = []
        state = {"taken_over": False}

        async def caller(trigger: object, event: Any) -> None:
            delivered.append(event.id)
            if event.id == 1 and not state["taken_over"]:
                # Mid-batch, this holder's lease lapses and "worker-b"
                # takes the cursor over — the exact window in which a
                # paused replica resumes and still tries to advance.
                await container.consumer_cursor_store.claim(
                    LEGACY_BRIDGE_CONSUMER_ID,
                    holder=container._durable_events_holder,
                    lease_seconds=-1.0,
                )
                assert (
                    await container.consumer_cursor_store.claim(
                        LEGACY_BRIDGE_CONSUMER_ID, holder="worker-b"
                    )
                    is not None
                )
                state["taken_over"] = True

        container.handler_caller = caller  # type: ignore[assignment]
        await container.trigger_store.add(
            TriggerDefinition(
                trigger_id="t1",
                event_pattern="agent.*",
                handler_url="http://handlers.invalid/agent",
                replay_safety=ReplaySafety.IDEMPOTENT,
                contract_ref="contract-v1",
            )
        )
        for _ in range(3):
            await container.durable_event_log.append("agent.created")

        cursor = await container.process_durable_events()

        # The tick settled all three events — the InvocationStore claims
        # are untouched — but its cursor write was refused: it must not
        # acknowledge the rejected position on the log, report it, or
        # mirror it, even though it processed further than the new
        # holder has.
        assert delivered == [1, 2, 3]
        assert state["taken_over"]
        assert cursor == container.durable_event_cursor == 0
        assert (
            await container.consumer_cursor_store.current_position(LEGACY_BRIDGE_CONSUMER_ID) == 0
        )
        assert await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 0

        # Once worker-b's lease lapses, this container takes the cursor
        # back and re-derives the same settlement idempotently: the
        # already-settled receipts dedupe, the accepted advance carries
        # the acknowledgement, and primary cursor, log acknowledgement
        # and local mirror agree.
        await container.consumer_cursor_store.claim(
            LEGACY_BRIDGE_CONSUMER_ID, holder="worker-b", lease_seconds=-1.0
        )
        cursor = await container.process_durable_events()

        assert delivered == [1, 2, 3]
        assert cursor == container.durable_event_cursor == 3
        assert (
            await container.consumer_cursor_store.current_position(LEGACY_BRIDGE_CONSUMER_ID) == 3
        )
        assert await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 3

    async def test_a_takeover_between_the_advance_and_the_acknowledgement_publishes_the_authoritative_position(
        self,
    ) -> None:
        from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
        from maistro.events.invocations import ReplaySafety
        from maistro.events.trigger_store import TriggerDefinition

        container = await _container()
        delivered: list[int] = []
        store = container.consumer_cursor_store
        holder = container._durable_events_holder

        async def handover() -> None:
            """Run after an accepted advance, before the tick's next
            statement: worker-b takes the lease over and advances the
            authoritative cursor further (its own settled tick)."""
            await store.claim(LEGACY_BRIDGE_CONSUMER_ID, holder=holder, lease_seconds=-1.0)
            lease = await store.claim(LEGACY_BRIDGE_CONSUMER_ID, holder="worker-b")
            assert lease is not None
            assert await store.advance(
                LEGACY_BRIDGE_CONSUMER_ID, fencing_token=lease.fencing_token, position=9
            )

        container.consumer_cursor_store = _HandoverAfterAdvance(store, handover)  # type: ignore[assignment]
        container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
        await container.trigger_store.add(
            TriggerDefinition(
                trigger_id="t1",
                event_pattern="agent.*",
                handler_url="http://handlers.invalid/agent",
                replay_safety=ReplaySafety.IDEMPOTENT,
                contract_ref="contract-v1",
            )
        )
        await container.durable_event_log.append("agent.created")
        await container.durable_event_log.append("agent.created")

        cursor = await container.process_durable_events()

        # This tick's advance to 2 was accepted, but worker-b has since
        # moved the authoritative cursor to 9. The acknowledgement on the
        # log is derived from the authoritative cursor — 9, which the
        # primary explicitly accepted — not from this tick's own stale
        # view, and the tick reports the same truthful position.
        assert delivered == [1, 2]
        assert cursor == container.durable_event_cursor == 9
        assert await store.current_position(LEGACY_BRIDGE_CONSUMER_ID) == 9
        assert await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 9

    async def test_a_kill_between_the_cursor_write_and_the_acknowledgement_leaves_no_contradiction(
        self,
        tmp_path: Path,
    ) -> None:
        from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
        from maistro.events.invocations import ReplaySafety
        from maistro.events.trigger_store import TriggerDefinition

        db_url = f"sqlite:///{tmp_path / 'events.db'}"
        container1 = await _container(database_url=db_url)
        try:
            delivered: list[int] = []
            container1.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
            await container1.trigger_store.add(
                TriggerDefinition(
                    trigger_id="t1",
                    event_pattern="agent.*",
                    handler_url="http://handlers.invalid/agent",
                    replay_safety=ReplaySafety.IDEMPOTENT,
                    contract_ref="contract-v1",
                )
            )
            for _ in range(3):
                await container1.durable_event_log.append("agent.created")

            async def die_before_ack(consumer_id: str, event_id: int) -> int:
                raise OSError("killed between the cursor write and the acknowledgement")

            container1.durable_event_log.acknowledge_replay = die_before_ack  # type: ignore[method-assign]
            with pytest.raises(OSError):
                await container1.process_durable_events()
            assert delivered == [1, 2, 3]
            # Simulate the old process being gone: its lease is renewed to
            # an already-expired one rather than left at the normal 300 s,
            # standing in for however long a real restart takes to notice
            # and wait out.
            await container1.consumer_cursor_store.claim(
                LEGACY_BRIDGE_CONSUMER_ID,
                holder=container1._durable_events_holder,
                lease_seconds=-1.0,
            )
        finally:
            if container1.db_pool is not None:
                await container1.db_pool.close()

        # "Restart": a fresh Container, same durable database. The primary
        # cursor write survived the kill; the log acknowledgement never
        # happened. The checkpoint is conservative, not contradictory:
        # the authoritative cursor leads and the log's view lags behind —
        # never ahead of what the primary accepted.
        container2 = await _container(database_url=db_url)
        try:
            lease = await container2.consumer_cursor_store.claim(
                LEGACY_BRIDGE_CONSUMER_ID, holder=container2._durable_events_holder
            )
            assert lease is not None
            assert lease.position == 3
            assert (
                await container2.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 0
            )

            # A later tick reconciles using only the existing authority:
            # the next settled advance carries the acknowledgement with
            # it, and primary cursor, acknowledgement and local mirror
            # agree again — replayed nothing, skipped nothing.
            await container2.durable_event_log.append("agent.created")  # id 4
            delivered2: list[int] = []
            container2.handler_caller = _record_ids_caller(delivered2)  # type: ignore[assignment]
            cursor = await container2.process_durable_events()

            assert delivered2 == [4]
            assert cursor == container2.durable_event_cursor == 4
            assert (
                await container2.consumer_cursor_store.current_position(LEGACY_BRIDGE_CONSUMER_ID)
                == 4
            )
            assert (
                await container2.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 4
            )
        finally:
            if container2.db_pool is not None:
                await container2.db_pool.close()


class _HandoverAfterAdvance:
    """A cursor store that runs a test-controlled handover right after an
    accepted `advance` returns — the window between the primary cursor write
    and the log acknowledgement the tick performs next. Everything else
    forwards to `inner`."""

    def __init__(self, inner: Any, handover: Any) -> None:
        self._inner = inner
        self._handover = handover

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def advance(self, consumer_id: str, *, fencing_token: str, position: int) -> bool:
        accepted = await self._inner.advance(
            consumer_id, fencing_token=fencing_token, position=position
        )
        if accepted:
            await self._handover()
        return accepted


class _HidingLog:
    """A durable log whose reads skip chosen ids -- PostgreSQL between a
    `BIGSERIAL` allocation and that append's commit."""

    def __init__(self, inner: Any, hidden: set[int]) -> None:
        self._inner = inner
        self.hidden = hidden

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def query(self, **kwargs: Any) -> Any:
        return [e for e in await self._inner.query(**kwargs) if e.id not in self.hidden]


class _ProvingLog:
    """A durable log whose `prove_holes_absent` answers from a set the test
    controls -- the durable evidence a PostgreSQL log returns once no live
    append can still commit a hole. Everything else forwards to `inner`."""

    def __init__(self, inner: Any, proven: set[int]) -> None:
        self._inner = inner
        self.proven = proven

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def prove_holes_absent(self, hole_ids: tuple[int, ...]) -> frozenset[int]:
        return frozenset(self.proven) & frozenset(hole_ids)


async def _durable_position(container: Container) -> int:
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID

    lease = await container.consumer_cursor_store.claim(
        LEGACY_BRIDGE_CONSUMER_ID, holder=container._durable_events_holder
    )
    assert lease is not None
    return lease.position


async def test_the_durable_cursor_waits_below_an_id_the_log_has_not_committed() -> None:
    """#1163 review: PostgreSQL allocates `BIGSERIAL` ids before commit, so id 3
    can be readable while id 2 is still in an open transaction. Persisting 3
    would exclude 2 from every later ``id > cursor`` read, restart included.
    The durable position must stop at 1 until 2 appears, while the work on 3
    itself is not delayed."""
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    container = await _container()
    delivered: list[int] = []
    container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
    await container.trigger_store.add(
        TriggerDefinition(
            trigger_id="t1",
            event_pattern="agent.*",
            handler_url="http://handlers.invalid/agent",
            replay_safety=ReplaySafety.IDEMPOTENT,
            contract_ref="contract-v1",
        )
    )
    log = _HidingLog(container.durable_event_log, hidden={2})
    container.durable_event_log = log  # type: ignore[assignment]
    for _ in range(3):
        await log.append("agent.created")

    cursor = await container.process_durable_events()

    assert delivered == [1, 3]
    assert cursor == container.durable_event_cursor == 1
    assert await _durable_position(container) == 1

    # The append commits: id 2 becomes readable. The next tick resumes from
    # below it, delivers it, dedupes 3 (already settled), and only now persists 3.
    log.hidden.clear()
    cursor = await container.process_durable_events()

    assert delivered == [1, 3, 2]
    assert cursor == container.durable_event_cursor == 3
    assert await _durable_position(container) == 3


async def test_an_unproven_hole_holds_the_cursor_no_matter_how_long_it_lingers() -> None:
    """#2509 regression: a hole must never be crossed because it has been
    open a while. Elapsed time is not evidence — a PostgreSQL transaction
    can hold an allocated id past any timeout and commit it afterwards, and
    the old 60 s grace crossed exactly that hole — so until the log proves
    the id terminally absent, every tick keeps the durable position (and
    the replay acknowledgement) just below it.
    """
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    container = await _container()
    delivered: list[int] = []
    container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
    await container.trigger_store.add(
        TriggerDefinition(
            trigger_id="t1",
            event_pattern="agent.*",
            handler_url="http://handlers.invalid/agent",
            replay_safety=ReplaySafety.IDEMPOTENT,
            contract_ref="contract-v1",
        )
    )
    log = _HidingLog(container.durable_event_log, hidden={2})
    container.durable_event_log = log  # type: ignore[assignment]
    for _ in range(3):
        await log.append("agent.created")

    assert await container.process_durable_events() == 1
    assert await _durable_position(container) == 1
    assert delivered == [1, 3]

    # No matter how many ticks pass — which is what the old grace timer
    # treated as an aborted append — the position never crosses the hole,
    # and 3 keeps being redelivered only as the idempotent dedupe replay
    # it already is (no new handler call lands).
    for _ in range(10):
        assert await container.process_durable_events() == 1
        assert await _durable_position(container) == 1
        assert await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 1
    assert delivered == [1, 3]


async def test_the_log_replay_acknowledgement_survives_a_restart(tmp_path: Path) -> None:
    """#836: the log's replay acknowledgement is written to the shared store,
    not to the ticking process. A fresh `Container` over the same database
    must read the previous container's settled position straight off the log
    before it has ticked anything itself.
    """
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
    from maistro.events.trigger_store import TriggerDefinition

    db_url = f"sqlite:///{tmp_path / 'events.db'}"

    container1 = await _container(database_url=db_url)
    try:
        container1.handler_caller = _record_ids_caller([])  # type: ignore[assignment]
        await container1.trigger_store.add(
            TriggerDefinition(trigger_id="t1", event_pattern="agent.*")
        )
        await container1.durable_event_log.append("agent.created")
        await container1.durable_event_log.append("agent.created")
        assert await container1.process_durable_events() == 2
    finally:
        if container1.db_pool is not None:
            await container1.db_pool.close()

    container2 = await _container(database_url=db_url)
    try:
        # Fresh process: the in-process mirror is still zero, but the log
        # itself answers with the settled position.
        assert container2.durable_event_cursor == 0
        assert await container2.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 2
    finally:
        if container2.db_pool is not None:
            await container2.db_pool.close()


async def test_only_durable_evidence_moves_the_cursor_past_a_hole() -> None:
    """The position crosses a hole exactly when the log proves it terminally
    absent, and never past the first hole still lacking proof (#2509)."""
    container = await _container()
    log = _ProvingLog(container.durable_event_log, proven=set())
    container.durable_event_log = log  # type: ignore[assignment]

    # No evidence: pinned below the first hole.
    assert await container._gap_safe_position(6, (2, 5)) == 1
    # Proof that 2's append rolled back: 2 is crossed, the position stops
    # below 5, whose append may still commit.
    log.proven = {2}
    assert await container._gap_safe_position(6, (2, 5)) == 4
    # Both proven: the position reaches the cursor.
    log.proven = {2, 5}
    assert await container._gap_safe_position(6, (2, 5)) == 6
    # A contiguous batch needs no proof at all.
    assert await container._gap_safe_position(6, ()) == 6


async def test_durable_evidence_advances_the_cursor_past_a_rolled_back_append() -> None:
    """An append that will never commit — proven terminally absent by the
    log's durable evidence, never by a timer — must not pin the resume
    point forever: the position moves past it exactly when the evidence
    exists, without redelivering anything the receipts already settled."""
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    container = await _container()
    delivered: list[int] = []
    container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
    await container.trigger_store.add(
        TriggerDefinition(
            trigger_id="t1",
            event_pattern="agent.*",
            handler_url="http://handlers.invalid/agent",
            replay_safety=ReplaySafety.IDEMPOTENT,
            contract_ref="contract-v1",
        )
    )
    inner = _HidingLog(container.durable_event_log, hidden={2})
    log = _ProvingLog(inner, proven=set())
    container.durable_event_log = log  # type: ignore[assignment]
    for _ in range(3):
        await inner.append("agent.created")

    # Before evidence: pinned below the hole.
    assert await container.process_durable_events() == 1
    assert delivered == [1, 3]

    # The log proves id 2's append rolled back: the position moves past it,
    # 3 settles behind it, and nothing is delivered twice.
    log.proven = {2}
    assert await container.process_durable_events() == 3
    assert delivered == [1, 3]
    assert await _durable_position(container) == 3


async def test_proof_of_one_hole_never_crosses_the_unproven_ids_behind_it() -> None:
    """#2509 review: a hole report that collapsed a missing run to its first
    id would let the position cross the rest of the run on that id's proof
    alone. Ids 2 and 3 are both invisible while 4 is readable; only 2's append
    is proven rolled back. 3 may still commit — its id was allocated by a
    live transaction the proof never examined — so the position may pass 2
    (its proof is in hand) but must stop just below 3, never ride 2's proof
    up to 4."""
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    container = await _container()
    delivered: list[int] = []
    container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
    await container.trigger_store.add(
        TriggerDefinition(
            trigger_id="t1",
            event_pattern="agent.*",
            handler_url="http://handlers.invalid/agent",
            replay_safety=ReplaySafety.IDEMPOTENT,
            contract_ref="contract-v1",
        )
    )
    inner = _HidingLog(container.durable_event_log, hidden={2, 3})
    log = _ProvingLog(inner, proven={2})
    container.durable_event_log = log  # type: ignore[assignment]
    for _ in range(4):
        await inner.append("agent.created")

    assert await container.process_durable_events() == 2
    assert delivered == [1, 4]
    assert await _durable_position(container) == 2
    assert await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 2

    # Unproven still: further ticks hold the same line.
    assert await container.process_durable_events() == 2
    assert await _durable_position(container) == 2
    assert delivered == [1, 4]

    # 3's append rolls back too: only now is the run crossed, on evidence
    # for every skipped id, and 4 settles behind them without redelivery.
    log.proven = {2, 3}
    assert await container.process_durable_events() == 4
    assert delivered == [1, 4]
    assert await _durable_position(container) == 4


class _WallClock:
    """The wall clock a consumer module reads, advanced by hand."""

    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


async def test_elapsed_time_never_authorizes_crossing_an_unresolved_hole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2509 oracle 5: the regression this issue names is a position that
    moves past an unresolved hole *because enough time has passed*. Every
    other hole test ticks within milliseconds, so a re-introduced grace —
    ``now - first_seen >= grace`` — clears all of them: executed against the
    pre-fix sources, `..._no_matter_how_long_it_lingers` and the PostgreSQL
    live-append oracle both pass. This test hands the module that owns
    `_gap_safe_position` a wall clock of its own and turns it past any grace
    a timer could plausibly use while the hole stays unproven. The position
    must not move. When the append finally commits, the ordinary tick crosses
    the id — its appearing is what moves the cursor, never the clock.
    """
    import maistro.container as container_module
    from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
    from maistro.events.invocations import ReplaySafety
    from maistro.events.trigger_store import TriggerDefinition

    clock = _WallClock()
    # The module's own `time` binding, not the global module (asyncio's loop
    # clock and the cursor store's lease timestamps keep reading the real
    # one). `raising=False`: a module with no wall clock to replace is the
    # state this test protects — the attribute is added and ignored — while
    # a module that re-grew a grace timer reads this clock instead.
    monkeypatch.setattr(
        container_module, "time", SimpleNamespace(time=clock, monotonic=clock), raising=False
    )

    container = await _container()
    delivered: list[int] = []
    container.handler_caller = _record_ids_caller(delivered)  # type: ignore[assignment]
    await container.trigger_store.add(
        TriggerDefinition(
            trigger_id="t1",
            event_pattern="agent.*",
            handler_url="http://handlers.invalid/agent",
            replay_safety=ReplaySafety.IDEMPOTENT,
            contract_ref="contract-v1",
        )
    )
    log = _HidingLog(container.durable_event_log, hidden={2})
    container.durable_event_log = log  # type: ignore[assignment]
    for _ in range(3):
        await log.append("agent.created")

    # The tick that first sees the hole.
    assert await container.process_durable_events() == 1
    assert delivered == [1, 3]

    # Every later tick happens after that much more time has passed: a
    # second, a minute (the removed grace), exactly 60 s, an hour, a day, a
    # year. Unproven stays unproven at each of them.
    elapsed = 0.0
    for step in (1.0, 58.0, 1.0, 3_539.0, 82_800.0, 31_449_600.0):
        clock.advance(step)
        elapsed += step
        held = f"after {elapsed:g}s with the hole unproven"
        assert await container.process_durable_events() == 1, held
        assert await _durable_position(container) == 1, held
        assert (
            await container.durable_event_log.get_replay_cursor(LEGACY_BRIDGE_CONSUMER_ID) == 1
        ), held
    assert delivered == [1, 3]

    # The append commits: the id is simply there on the next read, and the
    # position crosses it on that alone.
    log.hidden.clear()
    assert await container.process_durable_events() == 3
    assert delivered == [1, 3, 2]
    assert await _durable_position(container) == 3


# --- LLM providers (SPEC-070226-cb8d) -----------------------------------------


async def test_llm_router_routes_over_registered_models() -> None:
    from maistro.providers.errors import NoEligibleModelError
    from maistro.providers.types import ModelMetadata, RoutingTask

    container = await _container()
    task = RoutingTask(description="summarize")
    with pytest.raises(NoEligibleModelError):
        await container.llm_router.select(task)

    container.provider_registry.register_model(
        ModelMetadata(
            name="local-small",
            provider="ollama",
            cost_per_1k_input=0.0,
            cost_per_1k_output=0.0,
            latency_p50_ms=100,
            tier="fast",
        )
    )
    selected = await container.llm_router.select(task)
    assert selected.name == "local-small"


async def test_provider_config_path_loads_yaml_registry(tmp_path: Path) -> None:
    config_file = tmp_path / "providers.yaml"
    config_file.write_text(
        "models:\n"
        "  - name: yaml-model\n"
        "    provider: openai\n"
        "    cost_input: 1.0\n"
        "    cost_output: 2.0\n"
        "    latency_p50_ms: 300\n",
        encoding="utf-8",
    )
    container = await _container(provider_config_path=str(config_file))
    model = await container.provider_registry.get_model("yaml-model")
    assert model.provider == "openai"


async def test_provider_config_path_validates_declared_quota_allocations_at_boot(
    tmp_path: Path,
) -> None:
    """#2614: a malformed ``quota_allocations`` section must stop startup
    with the loader's error -- not surface mid-cycle when a deployment first
    tries to register the budgets."""
    config_file = tmp_path / "providers.yaml"
    config_file.write_text(
        "models: []\n"
        "quota_allocations:\n"
        "  - provider: qwen\n"
        "    plan: token-plan\n"
        "    credits_limit: 45000\n"
        "    discount_window: '2200-0800'\n"
        "    discount_timezone: Asia/Shanghai\n",
        encoding="utf-8",
    )

    with pytest.raises(ProviderConfigError, match="discount_window"):
        await _container(provider_config_path=str(config_file))


async def test_provider_config_path_boots_with_well_formed_quota_allocations(
    tmp_path: Path,
) -> None:
    config_file = tmp_path / "providers.yaml"
    config_file.write_text(
        "models: []\n"
        "quota_allocations:\n"
        "  - provider: qwen\n"
        "    plan: token-plan\n"
        "    credits_limit: 45000\n"
        "    concurrency_cap: 3\n"
        "    discount_window: '22:00-08:00'\n"
        "    discount_timezone: Asia/Shanghai\n",
        encoding="utf-8",
    )

    container = await _container(provider_config_path=str(config_file))

    assert await container.provider_registry.list_models() == []


# --- Observability replay (ADR-055) -------------------------------------------


async def test_record_store_and_replay_session_roundtrip() -> None:
    from maistro.observability.replay import ReplayEvent, canonical_request_hash
    from maistro.observability.tiers import SensitivityTier

    container = await _container()
    args = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    await container.record_store.record(
        ReplayEvent(
            trace_id="trace-1",
            span_id="span-1",
            seq=0,
            kind="llm",
            request_hash=canonical_request_hash(args),
            payload={"request": args, "response": {"content": "hello"}},
            tier=SensitivityTier.NORMAL,
        )
    )
    session = container.replay_session("trace-1")
    assert (await session.next_response("llm", args)) == {"content": "hello"}


async def test_pii_detector_redacts_normal_tier_payloads() -> None:
    container = await _container()
    payload = container.pii_detector.inspect({"text": "reach me at bob@example.com"})
    assert "bob@example.com" not in payload["text"]


# --- Identity lifecycle (ADR-084) ---------------------------------------------


async def test_issue_and_verify_capability_token_via_container() -> None:
    container = await _container()
    identity = await container.create_agent_identity("agent-a")
    assert identity.did.startswith("did:key:z")
    token = await container.issue_capability_token("agent-a", "agent-b", "read")
    assert await container.verify_capability_token(token) is True

    from maistro.identity.lifecycle import TokenRevokedError

    assert container.token_store is not None
    await container.token_store.revoke(token)
    with pytest.raises(TokenRevokedError):
        await container.verify_capability_token(token)


class _BlockBipUtils:
    """Meta-path finder that makes `bip_utils` absent, as on the Python 3.14 Hive image."""

    def find_spec(self, fullname: str, path: object = None, target: object = None) -> None:
        if fullname.split(".")[0] == "bip_utils":
            raise ModuleNotFoundError("No module named 'bip_utils'", name="bip_utils")
        return None


async def test_container_starts_without_the_identity_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#37: the Hive image cannot install the extra, and still needs a Container.

    The stores stay unwired, and asking for an identity still raises the
    ImportError that names the extra instead of failing somewhere quieter.
    """
    import sys

    for name in list(sys.modules):
        if name.split(".")[0] == "bip_utils" or name.startswith("maistro.identity"):
            monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(sys, "meta_path", [_BlockBipUtils(), *sys.meta_path])

    container = await _container()

    assert container.identity_store is None
    assert container.token_store is None
    assert container.secret_store is None
    assert container.workspace_store is not None
    with pytest.raises(ImportError, match=r"maistro-core\[identity\]"):
        await container.create_agent_identity("agent-a")


async def test_identity_calls_on_a_container_without_stores_fail_loudly() -> None:
    container = await _container()
    container.token_store = None

    with pytest.raises(RuntimeError, match="identity lifecycle stores are not wired"):
        await container.issue_capability_token("agent-a", "agent-b", "read")


# --- A2A broker (ADR-058): retired from the Container (#225) -------------------
#
# `Container.a2a_broker` was constructed, stored and read by nothing but this
# file. The refusal it used to assert here — an unknown calling agent, an
# unknown delegation target — is `A2ABroker`'s own behaviour and keeps its test
# in `tests/a2a/test_broker.py::test_unknown_caller_and_target_refused`, run
# against the class directly. What is gone with the wiring is only the claim
# that the Container offers it, which is the claim that was untrue
# (ADR-082426-6201).


@pytest.mark.ac("ADR-082426-6201/AC-4")
async def test_the_container_offers_no_a2a_broker() -> None:
    """Asserting an absence, deliberately. A retired surface that nothing
    checks comes back the next time someone reaches for a broker and finds the
    old wiring in git history — and it comes back the same way it left, as an
    attribute constructed, stored and read by nobody. `A2ABroker` itself stays
    exported from `maistro.a2a` for downstream products (ADR-019); what must
    stay gone is the Container's claim to offer one."""
    container = await _container()

    assert not hasattr(container, "a2a_broker")


# --- Hierarchy (ADR-101) --------------------------------------------------------


async def test_harness_registry_registration_and_lookup() -> None:
    from maistro.orchestrator.hierarchy import HarnessAdvertisement, HarnessUnavailableError

    container = await _container()
    assert await container.harness_registry.list_harnesses() == []
    with pytest.raises(HarnessUnavailableError):
        await container.harness_registry.get_harness("pi-0")
    container.harness_registry.register(  # type: ignore[attr-defined]
        HarnessAdvertisement(harness_id="pi-0", endpoint="https://pi.local:8000")
    )
    found = await container.harness_registry.get_harness("pi-0")
    assert found.endpoint == "https://pi.local:8000"


# --- Personas (SPEC-192) ---------------------------------------------------------


async def test_golden_record_store_versions_via_container() -> None:
    container = await _container()
    first = await container.golden_record_store.save("persona-x", [], [])
    second = await container.golden_record_store.save("persona-x", [], [])
    assert (first.version, second.version) == (1, 2)
    latest = await container.golden_record_store.get_latest("persona-x")
    assert latest is not None and latest.supersedes == 1
    assert await container.golden_record_store.list_versions("persona-x") == [1, 2]


async def test_persona_scorer_falls_back_to_rubric() -> None:
    container = await _container()
    scorer = container.persona_scorer(str(PERSONA_YAML))
    score = await scorer.score("some output", {})
    assert scorer.provider == "rubric"
    assert 0.0 <= score.value <= 1.0


# --- Skills import (ADR-083) ------------------------------------------------------


async def test_skill_payload_verification_via_container() -> None:
    from maistro.skills.import_pipeline import PolicyAttachment

    container = await _container()
    allowed, reasons = container.verify_skill_payload("unbound-skill", "harmless body")
    assert allowed is False
    assert any("no rescan_on_use policy attachment" in r for r in reasons)

    import hashlib

    payload = "harmless body"
    container.policy_attachment_store.attach(
        PolicyAttachment(
            skill_name="bound-skill",
            content_hash=hashlib.sha256(payload.encode()).hexdigest(),
        )
    )
    allowed, reasons = container.verify_skill_payload("bound-skill", payload)
    assert allowed is True and reasons == ()


# --- Code registry execution (ADR-069, #59) -------------------------------------


async def test_invoke_code_refuses_unresolved_ref() -> None:
    from maistro.code_registry.types import CodeRefUnresolved
    from maistro.security.sentinel.authz_types import Principal

    container = await _container()
    principal = Principal(id="test", kind="human")

    with pytest.raises(CodeRefUnresolved):
        await container.invoke_code("nonexistent@1.0.0", {"x": 1}, principal)


async def test_invoke_code_refuses_without_sandbox() -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from maistro.code_registry.types import CodeEntry, CodeKind
    from maistro.code_registry.verify import Ed25519Verifier
    from maistro.security.sentinel.authz_types import Principal
    from maistro.types.config import SecurityConfig

    container = await _container(
        security=SecurityConfig(permissions={"code.invoke.compensator": ["admin"]})
    )
    principal = Principal(id="test", kind="human", roles=("admin",))

    # Register a signed entry
    private_key = Ed25519PrivateKey.generate()
    verifier = Ed25519Verifier(private_key.public_key().public_bytes_raw())
    entry = CodeEntry(
        name="test_compensator",
        version="1.0.0",
        kind=CodeKind.COMPENSATOR,
        code_sha256="abc123",
        signature=private_key.sign(b"test_compensator@1.0.0:compensator:abc123"),
    )
    container.code_registry.register(entry, verifier=verifier)

    # No sandbox configured -> refused
    result = await container.invoke_code("test_compensator@1.0.0", {"x": 1}, principal)
    assert result.ok is False
    assert result.isolation == "refused"
    assert "no sandbox runtime configured" in result.reason


async def test_invoke_code_sandbox_failure_keeps_unknown_isolation() -> None:
    """A sandbox that raises after starting must NOT be labelled ``refused``.

    ``refused`` asserts nothing ran; a post-start failure (timeout kill,
    result-collection error) may have partially executed, so the honest label
    is ``unknown`` (ADR-069 failure table).
    """
    import hashlib

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from maistro.code_registry.execution import CodeInvoker, CodeSandbox
    from maistro.code_registry.types import CodeEntry, CodeKind
    from maistro.code_registry.verify import Ed25519Verifier
    from maistro.security.sentinel.authz_types import Principal
    from maistro.types.config import SecurityConfig

    class _ExplodingSandbox:
        """Sandbox that accepts the invocation, then dies mid-run (timeout-like)."""

        async def execute(self, entry: CodeEntry, payload: dict) -> CodeSandbox:
            raise TimeoutError("microVM over budget: killed")

    container = await _container(
        security=SecurityConfig(permissions={"code.invoke.compensator": ["admin"]})
    )
    principal = Principal(id="test", kind="human", roles=("admin",))

    private_key = Ed25519PrivateKey.generate()
    verifier = Ed25519Verifier(private_key.public_key().public_bytes_raw())
    entry = CodeEntry(
        name="test_compensator",
        version="1.0.0",
        kind=CodeKind.COMPENSATOR,
        code_sha256=hashlib.sha256(b"body").hexdigest(),
        signature=private_key.sign(
            b"test_compensator@1.0.0:compensator:" + hashlib.sha256(b"body").hexdigest().encode()
        ),
    )
    container.code_registry.register(entry, verifier=verifier)

    container.code_invoker = CodeInvoker(  # type: ignore[assignment]
        container.code_registry,
        sentinel=container.code_invoker._sentinel,
        warden_scan=container.code_invoker._warden_scan,
        sandbox=_ExplodingSandbox(),
    )

    result = await container.invoke_code("test_compensator@1.0.0", {"x": 1}, principal)
    assert result.ok is False
    assert result.isolation == "unknown"
    assert "over budget" in result.reason


# --- Agent-harness DAG node adapters (ADR-062 spawn_harness) ------------------------


async def test_harness_adapters_default_to_empty() -> None:
    container = await _container()
    assert container.harness_adapters == {}


async def test_spawn_harness_node_has_no_adapters_by_default() -> None:
    from maistro.capabilities.binding import Binding
    from maistro.graph.nodes.agent_spawn_harness import AgentSpawnHarnessNode
    from maistro.graph.nodes.base import NodeContext

    container = await _container()
    await container.capability_effects.bindings.put(
        Binding(
            binding_id="b-rsi-no-adapter",
            workspace_id="ws-rsi",
            project_id="p-rsi",
            node_id="n1",
            capability=AgentSpawnHarnessNode.capability,
            provider_name="rsi_cycle",
        )
    )
    result = await container.spawn_harness_node.run(
        {"harness_type": "rsi_cycle", "task": "x", "binding_id": "b-rsi-no-adapter"},
        NodeContext(
            run_id="r1",
            dag_id="d1",
            node_id="n1",
            node_run_id="nr1",
            attempt_id="a1",
            workspace_id="ws-rsi",
            project_id="p-rsi",
        ),
    )
    # The Binding authorizes the capability, but the container wires no
    # harness adapters by default, so the governed dispatch still fails
    # closed naming the missing provider (#55).
    assert result.success is False
    assert result.error_code == "CapabilityUnavailable"
    assert "rsi_cycle" in (result.error_message or "")


async def test_injected_harness_adapters_reach_the_container_and_the_node() -> None:
    from maistro.capabilities.binding import Binding
    from maistro.graph.harness import HarnessHandle, HarnessRequest, HarnessResult
    from maistro.graph.nodes.agent_spawn_harness import AgentSpawnHarnessNode
    from maistro.graph.nodes.base import NodeContext

    class _FakeAdapter:
        async def dispatch(self, request: HarnessRequest) -> HarnessHandle:
            return HarnessHandle(handle_id="h1", harness_type="rsi_cycle")

        async def poll(self, handle: HarnessHandle) -> HarnessResult | None:
            return HarnessResult(handle_id=handle.handle_id, success=True, output="done")

        async def cancel(self, handle: HarnessHandle) -> None:
            return None

    fake = _FakeAdapter()
    container = await create_container(
        AgentConfig(router_api_key="test-key"), harness_adapters={"rsi_cycle": fake}
    )
    assert container.harness_adapters == {"rsi_cycle": fake}
    await container.capability_effects.bindings.put(
        Binding(
            binding_id="b-rsi-dispatch",
            workspace_id="ws-rsi",
            project_id="p-rsi",
            node_id="n1",
            capability=AgentSpawnHarnessNode.capability,
            provider_name="rsi_cycle",
        )
    )
    result = await container.spawn_harness_node.run(
        {"harness_type": "rsi_cycle", "task": "x", "binding_id": "b-rsi-dispatch"},
        NodeContext(
            run_id="r1",
            dag_id="d1",
            node_id="n1",
            node_run_id="nr1",
            attempt_id="a1",
            workspace_id="ws-rsi",
            project_id="p-rsi",
        ),
    )
    # The adapter dispatch crosses the container's governed Invocation
    # boundary: the pause carries the handle plus the Binding/Invocation ids.
    assert result.status == "paused"
    assert result.metadata["handle_id"] == "h1"
    assert result.metadata["binding_id"] == "b-rsi-dispatch"
    assert result.metadata["invocation_id"]


# --- build_node_resolver (production reachability) --------------------------------


def test_build_node_resolver_resolves_spawn_harness_with_injected_adapters() -> None:
    from maistro.container import build_node_resolver
    from maistro.graph.nodes.agent_spawn_harness import AgentSpawnHarnessNode

    # The node shape-validates its adapter map at construction (#1613), so the
    # identity sentinel must satisfy the HarnessAdapter protocol — unchanged
    # by the wrapping, which is exactly what the equality asserts.
    class _StubHarnessAdapter:
        async def dispatch(self, request: object) -> object: ...

        async def poll(self, handle: object) -> object: ...

        async def cancel(self, handle: object) -> None: ...

    fake_adapter = _StubHarnessAdapter()
    resolver = build_node_resolver(harness_adapters={"rsi_cycle": fake_adapter})

    dag = {"nodes": [{"id": "n1", "kind": "agent.spawn_harness"}]}
    node = resolver("n1", dag)

    assert isinstance(node, AgentSpawnHarnessNode)
    assert node._adapters == {"rsi_cycle": fake_adapter}


def test_build_node_resolver_resolves_quota_pace_trigger_with_injected_usage_log() -> None:
    from maistro.container import build_node_resolver
    from maistro.graph.nodes.rsi_quota_pace_trigger import RsiQuotaPaceTriggerNode
    from maistro.quota.usage_log import InMemoryUsageLog

    log = InMemoryUsageLog()
    resolver = build_node_resolver(usage_log=log)

    dag = {"nodes": [{"id": "n1", "kind": "rsi.quota_pace_trigger"}]}
    node = resolver("n1", dag)

    assert isinstance(node, RsiQuotaPaceTriggerNode)
    assert node._source is log


def test_build_node_resolver_falls_back_to_the_plain_registry_for_other_kinds() -> None:
    from maistro.container import build_node_resolver
    from maistro.graph.nodes.llm_summarize import LlmSummarizeNode

    resolver = build_node_resolver()
    dag = {"nodes": [{"id": "n1", "kind": "llm.summarize"}]}
    node = resolver("n1", dag)

    assert isinstance(node, LlmSummarizeNode)


def test_build_node_resolver_defaults_pick_up_module_level_singletons() -> None:
    from maistro.container import build_node_resolver
    from maistro.graph.nodes.agent_spawn_harness import AgentSpawnHarnessNode
    from maistro.quota.usage_log import get_default_usage_log

    resolver = build_node_resolver()
    dag = {"nodes": [{"id": "n1", "kind": "agent.spawn_harness"}]}
    node = resolver("n1", dag)

    assert isinstance(node, AgentSpawnHarnessNode)
    assert node._adapters == {}

    from maistro.graph.nodes.rsi_quota_pace_trigger import RsiQuotaPaceTriggerNode

    dag2 = {"nodes": [{"id": "n2", "kind": "rsi.quota_pace_trigger"}]}
    node2 = resolver("n2", dag2)
    assert isinstance(node2, RsiQuotaPaceTriggerNode)
    assert node2._source is get_default_usage_log()


def test_build_node_resolver_raises_for_unknown_node_id() -> None:
    from maistro.container import build_node_resolver

    resolver = build_node_resolver()
    with pytest.raises(KeyError):
        resolver("missing", {"nodes": []})


async def test_container_usage_log_reaches_build_node_resolver() -> None:
    from maistro.container import build_node_resolver
    from maistro.graph.nodes.rsi_quota_pace_trigger import RsiQuotaPaceTriggerNode

    container = await _container()
    resolver = build_node_resolver(
        harness_adapters=container.harness_adapters, usage_log=container.usage_log
    )
    dag = {"nodes": [{"id": "n1", "kind": "rsi.quota_pace_trigger"}]}
    node = resolver("n1", dag)

    assert isinstance(node, RsiQuotaPaceTriggerNode)
    assert node._source is container.usage_log


# --- OAuth (ADR-059) ----------------------------------------------------------------


async def test_oauth_state_store_and_identity_linker_wired() -> None:
    from maistro.auth.oauth import OAuthStateEntry

    container = await _container()
    import time

    entry = OAuthStateEntry(
        provider="github",
        code_verifier="v" * 43,
        redirect_uri="http://localhost/cb",
        nonce="nonce-1",
        expires_at=time.monotonic() + 600,
    )
    await container.oauth_state_store.put("state-1", entry)
    consumed = await container.oauth_state_store.consume("state-1")
    assert consumed is not None and consumed.provider == "github"
    # Single-use: a second consume misses.
    assert await container.oauth_state_store.consume("state-1") is None

    from maistro.auth.oauth import OAuthIdentity

    identity = OAuthIdentity(provider="github", sub="123", email="x@example.com")
    assert await container.identity_linker.resolve_user(identity) is None
    await container.identity_linker.link_current_user(identity, "user-9")
    assert await container.identity_linker.resolve_user(identity) == "user-9"


async def test_oauth_client_factory_builds_client() -> None:
    import httpx

    from maistro.auth.oauth import OAuth2Client, OAuthProviderConfig

    container = await _container()
    async with httpx.AsyncClient() as http:
        client = container.oauth_client(
            {
                "github": OAuthProviderConfig(
                    name="github",
                    authorization_url="https://example.com/authorize",
                    token_url="https://example.com/token",
                    client_id="cid",
                )
            },
            http,
            lambda _name: "secret",
        )
        assert isinstance(client, OAuth2Client)
        url, state = await client.authorize_url("github", "http://localhost/cb")
        assert "code_challenge=" in url and state


# --- crash recovery (ADR-082526-b36a / #232) -----------------------------------


async def test_the_container_sweeps_abandoned_attempts() -> None:
    """The production entry point for lease recovery.

    Wired rather than left as a bare store method, because a public surface
    nobody calls is the shape #225 and #244 are both about: it reads as
    supported while nothing exercises it.
    """
    from datetime import UTC, datetime, timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import AttemptStatus, RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery")
    graph = Graph(
        workspace_id="recovery",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-A", lease_ttl=timedelta(seconds=30)
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None

    # Nothing to do while the holder's lease is still live.
    assert await container.recover_abandoned_attempts(now=datetime.now(UTC)) == 0

    swept = await container.recover_abandoned_attempts(now=lease.expires_at + timedelta(seconds=1))

    assert swept == 1
    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None
    assert settled.status is AttemptStatus.CANCELLED
    assert "worker-A" in (settled.error or "")


@pytest.mark.ac("ADR-082826-08f0/AC-5")
async def test_the_sweep_parks_the_reclaimed_attempts_logical_records() -> None:
    """Reclaim completes through the lifecycle seam (#462).

    Before this, the sweep terminalized the Attempt and stopped: the NodeRun
    stayed RUNNING and the Run stayed RUNNING forever — non-terminal, so never
    purgeable either. ADR-082526-b36a promised the RECOVERED park; this proves
    the code keeps the promise, and that a second sweep is a no-op.
    """
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.observability.metrics import registry as metrics_registry
    from maistro.runs.model import AttemptStatus, RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-park")
    graph = Graph(
        workspace_id="recovery-park",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-B", lease_ttl=timedelta(seconds=30)
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None
    after_lapse = lease.expires_at + timedelta(seconds=1)

    assert await container.recover_abandoned_attempts(now=after_lapse) == 1

    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None and settled.status is AttemptStatus.CANCELLED
    parked_node = await store.get_node_run(node_run.node_run_id)
    assert parked_node is not None and parked_node.status is RunStatus.WAITING
    parked_run = await store.get_run(run.run_id)
    assert parked_run is not None and parked_run.status is RunStatus.WAITING

    # Idempotent: the second tick reclaims nothing and rewrites nothing.
    assert await container.recover_abandoned_attempts(now=after_lapse) == 0
    again_node = await store.get_node_run(node_run.node_run_id)
    assert again_node is not None and again_node.status is RunStatus.WAITING
    again_run = await store.get_run(run.run_id)
    assert again_run is not None and again_run.status is RunStatus.WAITING

    # The tick refreshed the recovery-visibility gauges (#338): the parked Run
    # is non-terminal and counted, with a real age.
    collected = metrics_registry.collect_all()
    (open_runs_sample,) = collected["maistro_non_terminal_runs"]
    assert open_runs_sample["value"] >= 1


async def test_parent_only_recovery_progress_consumes_budget() -> None:
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-budget")
    graph = Graph(
        workspace_id="recovery-budget",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id,
        lease_holder="worker-budget",
        lease_ttl=timedelta(seconds=30),
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None
    after_lapse = lease.expires_at + timedelta(seconds=1)
    assert await store.reclaim_expired_attempts(now=after_lapse)

    # The crash point between the heal's two durable writes: the NodeRun is
    # already parked but the Run is still RUNNING. The sweep's only observable
    # progress is the parent Run moving to WAITING — no NodeRun disposition,
    # no accepted outcome — and that parent-only progress must still charge
    # the repair budget instead of returning 0 over a state change it made.
    parked_node = await store.transition_node_run(
        node_run.node_run_id,
        RunStatus.WAITING,
        error=attempt.error,
        expected_current_attempt_id=attempt.attempt_id,
    )
    assert parked_node.status is RunStatus.WAITING
    assert (await store.get_run(run.run_id)).status is RunStatus.RUNNING

    assert await container.recover_abandoned_attempts(now=after_lapse, limit=1) == 1
    settled_node = await store.get_node_run(node_run.node_run_id)
    settled_run = await store.get_run(run.run_id)
    assert settled_node is not None and settled_node.status is RunStatus.WAITING
    assert settled_run is not None and settled_run.status is RunStatus.WAITING

    # The heal is complete: replaying the same unchanged facts charges nothing.
    assert await container.recover_abandoned_attempts(now=after_lapse, limit=1) == 0


async def test_the_sweep_survives_an_attempt_it_cannot_reconcile(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An Attempt the lifecycle seam refuses is logged, not fatal to the tick.

    The state is reachable: a worker claims an Attempt and dies before
    `prepare_execution` moves the NodeRun to RUNNING, leaving a leased Attempt
    under a QUEUED NodeRun. Reclaim settles the physical record; reconciliation
    then refuses to park a NodeRun that never ran — and the sweep must record
    that refusal and finish the tick rather than abort it.
    """
    import logging
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import AttemptStatus, RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-skew")
    graph = Graph(
        workspace_id="recovery-skew",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-C", lease_ttl=timedelta(seconds=30)
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None

    with caplog.at_level(logging.WARNING):
        swept = await container.recover_abandoned_attempts(
            now=lease.expires_at + timedelta(seconds=1)
        )

    assert swept == 1  # the physical Attempt is still reclaimed
    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None and settled.status is AttemptStatus.CANCELLED
    stuck = await store.get_node_run(node_run.node_run_id)
    assert stuck is not None and stuck.status is RunStatus.QUEUED
    assert "could not be reconciled" in caplog.text


async def test_the_sweep_heals_a_reclaim_whose_reconciliation_was_interrupted() -> None:
    """A crash between the sweep's two halves is repaired by the next tick (#1621).

    The reclaim commits first — the Attempt settles ``CANCELLED`` with the
    recovery marker — and the RECOVERED park is a second, separate write. A
    process that died between them stranded CANCELLED Attempt / RUNNING
    NodeRun / RUNNING Run forever: the reclaim never returns a settled
    Attempt again, and the terminal replay only scanned COMPLETED Attempts.
    The replay now includes reclaimed Attempts, so the next tick lands the
    same park the interrupted tick would have — the healing the tick's own
    contract promises.
    """
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import AttemptStatus, RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-heal")
    graph = Graph(
        workspace_id="recovery-heal",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-D", lease_ttl=timedelta(seconds=30)
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None
    after_lapse = lease.expires_at + timedelta(seconds=1)

    # The tick dies at the exact seam: the reclaim commits, then the process
    # is gone before the park. The exception propagates out of the tick — the
    # server cadence logs it and retries; what it retries on is asserted next.
    original = store.reclaim_expired_attempts

    async def reclaim_then_die(**kwargs: Any) -> list[Any]:
        reclaimed = await original(**kwargs)
        assert reclaimed, "the lease has lapsed; the reclaim must settle it"
        raise RuntimeError("process died between the two halves")

    store.reclaim_expired_attempts = reclaim_then_die  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="between the two halves"):
            await container.recover_abandoned_attempts(now=after_lapse)
    finally:
        store.reclaim_expired_attempts = original  # type: ignore[method-assign]

    # The crash's signature: the physical record settled, the logical records
    # still claim the work is in flight.
    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None and settled.status is AttemptStatus.CANCELLED
    assert "worker-D" in (settled.error or "")
    stranded_node = await store.get_node_run(node_run.node_run_id)
    assert stranded_node is not None and stranded_node.status is RunStatus.RUNNING
    stranded_run = await store.get_run(run.run_id)
    assert stranded_run is not None and stranded_run.status is RunStatus.RUNNING

    # The next tick heals it. Parking is not a settlement (#1850): the count
    # stays 0 exactly as the interrupted-reclaim characterization pins, while
    # the logical records land the park the dead tick never wrote.
    healed = await container.recover_abandoned_attempts(now=after_lapse)
    assert healed == 0
    parked_node = await store.get_node_run(node_run.node_run_id)
    assert parked_node is not None and parked_node.status is RunStatus.WAITING
    parked_run = await store.get_run(run.run_id)
    assert parked_run is not None and parked_run.status is RunStatus.WAITING

    # Idempotent: nothing is left to replay.
    assert await container.recover_abandoned_attempts(now=after_lapse) == 0


async def test_replay_selection_answers_none_for_a_purged_node_run() -> None:
    """A NodeRun deleted between the listing and the selection is not a crash.

    `_reconcile_run_terminal_attempts` lists a Run's NodeRuns, then selects the
    replayable Attempt per NodeRun; a retention purge can delete a listed
    NodeRun in between. The selector must answer None — nothing to replay —
    so the tick moves on instead of dying on a row it can no longer read
    (#1621). The caller's `continue` on None is what makes the sweep survive
    the race; raising here would abort the whole tick mid-page.
    """
    from datetime import UTC, datetime

    container = await _container()
    selected = await container._replayable_terminal_attempt(
        "node-run-purged-before-selection",
        moment=datetime.now(UTC),
        allow_stranded_recovered=False,
    )
    assert selected is None


async def test_the_replay_does_not_park_a_requested_cancellation() -> None:
    """`is_reclaimed_attempt` keeps the replay inside recovery's lane (#1621).

    CANCELLED is also what a person's cancellation records, and that
    disposition belongs to the path that took it: replaying it as a RECOVERED
    park would rewrite a record the request produced. Only the sweep's own
    error marker qualifies a CANCELLED Attempt for the terminal replay.
    """
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import AttemptStatus, RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-asked")
    graph = Graph(
        workspace_id="recovery-asked",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-E", lease_ttl=timedelta(seconds=30)
    )
    await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.CANCELLED,
        fencing_token=attempt.execution_lease.fencing_token if attempt.execution_lease else None,
        error="cancelled at the caller's request",
    )
    from maistro.runs.lifecycle import is_reclaimed_attempt, reclaimed_attempt_error

    forged_without_lease = attempt.model_copy(
        update={
            "status": AttemptStatus.CANCELLED,
            "error": reclaimed_attempt_error("worker-E"),
            "execution_lease": None,
        }
    )
    assert not is_reclaimed_attempt(forged_without_lease)
    after_lapse = (
        attempt.execution_lease.expires_at + timedelta(seconds=1)
        if attempt.execution_lease and attempt.execution_lease.expires_at
        else None
    )
    assert after_lapse is not None

    swept = await container.recover_abandoned_attempts(now=after_lapse)

    assert swept == 0
    left_node = await store.get_node_run(node_run.node_run_id)
    assert left_node is not None and left_node.status is RunStatus.RUNNING
    left_run = await store.get_run(run.run_id)
    assert left_run is not None and left_run.status is RunStatus.RUNNING


async def test_the_replay_does_not_park_under_a_live_retry() -> None:
    """A reclaimed Attempt never overwrites a live retry's NodeRun (#1621).

    The newest Attempt after a reclaim is often the retry it triggered: a
    worker that noticed the park and claimed the node again. That Attempt's
    unexpired lease is exactly what ``has_live_execution_lease`` guards with —
    the replay must leave the node to its live holder, reclaimed predecessor
    or not.
    """
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-retry")
    graph = Graph(
        workspace_id="recovery-retry",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)

    # First holder dies: its lease lapses and the sweep reclaims it, parking
    # the logical records exactly as shipped.
    first = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-F1", lease_ttl=timedelta(seconds=30)
    )
    assert first.execution_lease is not None and first.execution_lease.expires_at is not None
    lapsed = first.execution_lease.expires_at + timedelta(seconds=1)
    assert await container.recover_abandoned_attempts(now=lapsed) >= 1
    parked = await store.get_node_run(node_run.node_run_id)
    assert parked is not None and parked.status is RunStatus.WAITING

    # A retry claims the node again with a live lease before the next tick.
    retry = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-F2", lease_ttl=timedelta(seconds=30)
    )
    assert retry.execution_lease is not None and retry.execution_lease.expires_at is not None
    while_retry_live = retry.execution_lease.expires_at - timedelta(seconds=1)

    swept = await container.recover_abandoned_attempts(now=while_retry_live)

    assert swept == 0
    held = await store.get_node_run(node_run.node_run_id)
    assert held is not None and held.status is RunStatus.WAITING


async def test_replay_does_not_park_over_a_retry_committed_after_selection() -> None:
    """A retry appearing after recovery's snapshot supersedes its stale decision."""
    from datetime import timedelta

    from maistro.graph import Graph, Node
    from maistro.runs.model import AttemptStatus, RunStatus

    container = await _container()
    store = container.run_store
    project_id = await _provisioned_root(container, "recovery-race")
    graph = Graph(
        workspace_id="recovery-race",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="n1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    abandoned = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-race-old", lease_ttl=timedelta(seconds=30)
    )
    assert (
        abandoned.execution_lease is not None and abandoned.execution_lease.expires_at is not None
    )
    after_lapse = abandoned.execution_lease.expires_at + timedelta(seconds=1)

    original_reclaim = store.reclaim_expired_attempts

    async def reclaim_then_die(**kwargs: Any) -> list[Any]:
        reclaimed = await original_reclaim(**kwargs)
        assert reclaimed
        raise RuntimeError("interrupted after reclaim")

    store.reclaim_expired_attempts = reclaim_then_die  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="after reclaim"):
            await container.recover_abandoned_attempts(now=after_lapse)
    finally:
        store.reclaim_expired_attempts = original_reclaim  # type: ignore[method-assign]

    # A retry commits after the interrupted reclaim, superseding the reclaimed
    # Attempt. Recovery must observe the newer Attempt and leave the NodeRun and
    # its Run RUNNING instead of parking over the stale disposition.
    retry = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-race-new", lease_ttl=timedelta(hours=1)
    )
    await store.transition_attempt(
        retry.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=(
            retry.execution_lease.fencing_token if retry.execution_lease is not None else None
        ),
    )

    await container.recover_abandoned_attempts(now=after_lapse)

    attempts = await store.list_attempts(node_run.node_run_id)
    assert retry.attempt_id == attempts[-1].attempt_id
    assert attempts[-1].status is AttemptStatus.RUNNING
    current_node = await store.get_node_run(node_run.node_run_id)
    assert current_node is not None and current_node.status is RunStatus.RUNNING
    current_run = await store.get_run(run.run_id)
    assert current_run is not None and current_run.status is RunStatus.RUNNING


# --- #231: the schedule admitter is wired, not left for callers to build ----


async def test_the_container_wires_a_schedule_admitter() -> None:
    """`ScheduleRunAdmitter` had no production caller and no constructor call.

    #251 found it admitting Runs nothing executed; the other half of the same
    gap is that nothing built it, so the live scheduler grew its own
    create-and-advance logic instead (#231). Built here, from the three stores
    the spine already wires, so a producer cannot hold a different idea of
    what admission means.
    """
    from maistro.scheduling.admission import ScheduleRunAdmitter

    container = await _container()

    assert isinstance(container.schedule_admitter, ScheduleRunAdmitter)


def test_a_container_without_a_template_store_has_no_schedule_admitter() -> None:
    """An admitter that cannot resolve a template cannot admit, so None is the
    honest answer rather than one that raises on first use.

    Asserted on the declared default rather than an instance: `Container` takes
    thirteen required arguments, and a Container assembled by hand — the case
    this default exists for — is exactly the one that never runs
    `create_container`'s wiring.
    """
    import dataclasses

    from maistro.container import Container

    defaults = {f.name: f.default for f in dataclasses.fields(Container)}

    assert defaults["template_store"] is None
    assert defaults["schedule_admitter"] is None


async def test_wiring_declines_to_build_an_admitter_with_no_template_store() -> None:
    """The branch behind that default, executed rather than declared.

    An admitter that cannot resolve a template cannot admit, so the wiring
    returns None instead of constructing one that raises on first use.
    """
    from maistro.container import _wire_schedule_admission

    container = await _container()

    assert _wire_schedule_admission(container.run_store, None, container.schedule_store) is None
    assert (
        _wire_schedule_admission(
            container.run_store, container.template_store, container.schedule_store
        )
        is not None
    )


# --- Audit log backend selection (ADR-073, #122) ----------------------------


class _AuditFakeTransaction:
    """Stand-in for ``asyncpg.Connection.transaction()``."""

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _AuditFakeConnection:
    """Minimal asyncpg double: records executed SQL so a wiring test can prove
    `ensure_schema` ran against the selected backend."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def transaction(self) -> _AuditFakeTransaction:
        return _AuditFakeTransaction()

    async def execute(self, query: str, *args: Any) -> str:
        self.statements.append(query)
        return "ALTER TABLE"


class _AuditFakeAcquireCtx:
    def __init__(self, conn: _AuditFakeConnection) -> None:
        self._conn = conn

    async def __aenter__(self) -> _AuditFakeConnection:
        return self._conn

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _AuditFakePool:
    def __init__(self, conn: _AuditFakeConnection) -> None:
        self._conn = conn

    def acquire(self) -> _AuditFakeAcquireCtx:
        return _AuditFakeAcquireCtx(self._conn)


async def test_audit_log_wiring_prefers_postgres_and_upgrades_its_schema() -> None:
    """PostgreSQL is the canonical durable system of record, so it wins when
    both relational backends are configured — and wiring must run the
    pre-proof-column schema upgrade, or a database created before signed audit
    records cannot hold proofs at all (ADR-073)."""
    import aiosqlite

    from maistro.container import _wire_audit_log
    from maistro.persistence.pg_audit import PgAuditLog

    conn = _AuditFakeConnection()
    sqlite_conn = await aiosqlite.connect(":memory:")
    try:
        audit = await _wire_audit_log(pg_pool=_AuditFakePool(conn), db_pool=sqlite_conn)

        assert type(audit) is PgAuditLog
        creates = [s for s in conn.statements if "CREATE TABLE IF NOT EXISTS audit_log" in s]
        assert len(creates) == 1
        assert conn.statements[2:6] == [
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS org_id TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS signature TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS signing_key_id TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS proof_type TEXT NOT NULL DEFAULT ''",
        ]
        # #69: the Sentinel decision-envelope columns ride the same idempotent
        # bootstrap upgrade, before any index DDL.
        decision_alters = [
            f"ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS {name} {definition}"
            for name, definition in DECISION_COLUMNS.items()
        ]
        assert conn.statements[6 : 6 + len(decision_alters)] == decision_alters
        scope_at = 6 + len(decision_alters)
        assert conn.statements[scope_at] == (
            "CREATE INDEX IF NOT EXISTS ix_audit_log_scope ON audit_log (org_id, timestamp)"
        )
        # The page indexes `get_page` needs: wiring is the only thing that can
        # create them on a database the migration chain never touched.
        assert conn.statements[scope_at + 1 :] == [
            f"CREATE INDEX IF NOT EXISTS {name} ON audit_log ({', '.join(fields)})"
            for name, fields in AUDIT_PAGE_INDEXES.items()
        ]
    finally:
        await sqlite_conn.close()


async def test_audit_log_wiring_falls_back_to_sqlite_and_upgrades_its_schema() -> None:
    """Choosing the SQLite backend must not leave the audit log as the one
    relational store that silently resets on restart (#122): the sqlite branch
    wires the durable SQLite store and runs its schema upgrade too."""
    import aiosqlite

    from maistro.container import _wire_audit_log
    from maistro.persistence.sqlite_audit import SqliteAuditLog

    conn = await aiosqlite.connect(":memory:")
    try:
        audit = await _wire_audit_log(pg_pool=None, db_pool=conn)

        assert type(audit) is SqliteAuditLog
        cursor = await conn.execute("PRAGMA table_info(audit_log)")
        columns = [row[1] for row in await cursor.fetchall()]
        assert {"signature", "signing_key_id", "proof_type"} <= set(columns)
    finally:
        await conn.close()


async def test_audit_log_wiring_without_relational_backend_returns_signed_memory_log() -> None:
    """The ephemeral profile still signs every retained decision before it is
    stored (ADR-073): the in-memory fallback carries a signer even where the
    deployment never configured one, so records are verifiable in-process."""
    from maistro.container import _wire_audit_log
    from maistro.security._types import AuditEntry
    from maistro.security.sentinel.audit import InMemoryAuditLog

    audit = await _wire_audit_log(pg_pool=None, db_pool=None)

    assert type(audit) is InMemoryAuditLog
    assert audit.signer is not None
    await audit.log(AuditEntry(boundary="tool_call", user_id="u1"))
    [stored] = await audit.get_entries()
    assert stored.signature
    assert audit.verify(stored)


async def test_sqlite_backend_wires_the_durable_backlog_store(tmp_path: Path) -> None:
    """#98: a `sqlite:` deployment keeps its BacklogItems across restarts, on
    the same connection -- and so in the same transaction -- as the Projects
    they are filed in."""
    from maistro.workspaces.backlog.sqlite_store import SqliteBacklogItemStore

    container = await _container(database_url=f"sqlite:///{tmp_path / 'backlog.db'}")
    try:
        assert isinstance(container.backlog_store, SqliteBacklogItemStore)
        assert container.backlog_store._project_store is container.project_scope_store
    finally:
        if container.db_pool is not None:
            await container.db_pool.close()


async def test_memory_backend_wires_the_in_memory_backlog_reference() -> None:
    from maistro.workspaces.backlog import InMemoryBacklogItemStore

    container = await _container()

    assert isinstance(container.backlog_store, InMemoryBacklogItemStore)


async def test_memory_backend_wires_subagent_definitions_into_the_resolver() -> None:
    from maistro.graph.nodes.agent_subagent import AgentSubagentNode
    from maistro.graph.subagents import InMemorySubagentDefinitions

    container = await _container()
    try:
        assert isinstance(container.subagent_definitions, InMemorySubagentDefinitions)
        node = container.node_resolver()(
            "sub-1", {"nodes": [{"id": "sub-1", "kind": "agent.subagent"}]}
        )
        assert isinstance(node, AgentSubagentNode)
        assert node._definitions is container.subagent_definitions
        assert node._agents is container.workshop_agent_grant_store.agents
    finally:
        await container.aclose()


async def test_sqlite_backend_keeps_a_subagent_definition_across_restart(tmp_path: Path) -> None:
    from maistro.graph.subagents import SqliteSubagentDefinitions, SubagentDefinition

    path = tmp_path / "subagents.db"
    first = await _container(database_url=f"sqlite:///{path}")
    try:
        assert isinstance(first.subagent_definitions, SqliteSubagentDefinitions)
        workspace = await first.workspace_store.create(creator_user_id="alice", name="W")
        await first.subagent_definitions.put(
            SubagentDefinition(
                definition_id="researcher",
                workspace_id=workspace.workspace_id,
                instructions="Answer.",
                model="gemini-3.1-flash-lite",
                input_schema={"type": "object"},
                output_schema={"type": "object"},
            )
        )
    finally:
        await first.aclose()

    second = await _container(database_url=f"sqlite:///{path}")
    try:
        loaded = await second.subagent_definitions.get(workspace.workspace_id, "researcher")
        assert loaded is not None
        assert loaded.instructions == "Answer."
    finally:
        await second.aclose()
