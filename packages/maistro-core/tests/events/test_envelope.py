"""Contract tests for the canonical event envelope and persistence stores."""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import aiosqlite
import pytest

import maistro.events.envelope as envelope_mod
from maistro.events.envelope import (
    MAX_EVENT_FIELD_BYTES,
    MAX_EVENT_FIELD_DEPTH,
    EventAppendDispositionStore,
    EventEnvelope,
    EventPayloadTooLarge,
    EventStore,
    InMemoryEventStore,
    SqliteEventStore,
    _structural_depth,
    correlated,
    reconstruct_persisted_event,
)
from maistro.security.redact import REDACTED_FIELD

#: Assembled from segments so no source line carries a contiguous `xoxb-`
#: literal for a secret scanner to flag on a fresh clone.
_SLACK_BOT_TOKEN = "-".join(["xoxb", "123456789012", "1234567890123", "abcdefghijklmnopqrstuvwx"])


def _encoded_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _payload_of_exact_size(n_bytes: int) -> dict:
    """Build a JSON-compact payload whose encoded size is exactly `n_bytes`.

    Computed directly from the empty-filler overhead rather than growing the
    filler one character at a time, which would re-serialize the whole string
    on every step -- quadratic, and unusably slow at a 256 KiB target.
    """
    overhead = _encoded_size({"d": ""})
    filler_len = n_bytes - overhead
    assert filler_len >= 0, f"{n_bytes} bytes is smaller than the empty-filler overhead {overhead}"
    payload = {"d": "x" * filler_len}
    assert _encoded_size(payload) == n_bytes, "target size unreachable with this filler"
    return payload


def _nested_dict(depth: int) -> dict:
    """Build a dict nesting exactly `depth` levels deep (a bare `{}` is depth 1)."""
    value: dict = {}
    for _ in range(depth - 1):
        value = {"inner": value}
    return value


@pytest.fixture(params=["memory", "sqlite"])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[EventStore]:
    if request.param == "memory":
        yield InMemoryEventStore()
        return

    conn = await aiosqlite.connect(":memory:")
    sqlite_store = SqliteEventStore(conn)
    await sqlite_store.ensure_schema()
    yield sqlite_store
    await conn.close()


def test_envelope_preserves_canonical_correlation_fields() -> None:
    event = EventEnvelope(
        type="attempt.completed",
        payload={"result": {"ok": True}},
        workspace_id="ws-1",
        project_id="project-1",
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-2",
        invocation_id="inv-3",
        session_id="session-1",
        correlation_id="corr-1",
        causation_id="event-parent",
        source="execution-runtime",
        actor_id="agent-1",
        provenance={"provider": "local"},
    )

    serialized = event.to_dict()
    assert serialized["type"] == "attempt.completed"
    assert serialized["payload"] == {"result": {"ok": True}}
    assert serialized["workspace_id"] == "ws-1"
    assert serialized["project_id"] == "project-1"
    assert serialized["run_id"] == "run-1"
    assert serialized["node_run_id"] == "node-run-1"
    assert serialized["attempt_id"] == "attempt-2"
    assert serialized["invocation_id"] == "inv-3"
    assert serialized["session_id"] == "session-1"
    assert serialized["correlation_id"] == "corr-1"
    assert serialized["causation_id"] == "event-parent"
    assert serialized["source"] == "execution-runtime"
    assert serialized["actor_id"] == "agent-1"
    assert serialized["provenance"] == {"provider": "local"}
    assert event.sequence is None


def test_workspace_defines_canonical_stream() -> None:
    event = EventEnvelope(type="x", workspace_id="w1", run_id="r1")
    assert event.stream_id == "workspace:w1"


def test_non_workspace_event_requires_explicit_scope() -> None:
    with pytest.raises(ValueError, match="stream_scope"):
        EventEnvelope(type="x")

    event = EventEnvelope(type="system.health", stream_scope="system")
    assert event.stream_id == "scope:system"


def test_workspace_event_rejects_competing_scope() -> None:
    with pytest.raises(ValueError, match="competing"):
        EventEnvelope(type="x", workspace_id="w1", stream_scope="system")


class TestPayloadStructuralBounds:
    """#1164: payload/provenance are bounded before any backend sees them."""

    def test_a_payload_at_exactly_the_byte_ceiling_is_accepted(self) -> None:
        payload = _payload_of_exact_size(MAX_EVENT_FIELD_BYTES)
        event = EventEnvelope(type="x", workspace_id="w1", payload=payload)
        assert event.payload == payload

    def test_a_payload_one_byte_over_the_ceiling_is_rejected(self) -> None:
        payload = _payload_of_exact_size(MAX_EVENT_FIELD_BYTES + 1)
        with pytest.raises(EventPayloadTooLarge, match="payload") as excinfo:
            EventEnvelope(type="x", workspace_id="w1", payload=payload)
        assert excinfo.value.field == "payload"

    def test_a_large_string_value_counts_toward_the_byte_ceiling(self) -> None:
        payload = {"blob": "x" * (MAX_EVENT_FIELD_BYTES + 1)}
        with pytest.raises(EventPayloadTooLarge):
            EventEnvelope(type="x", workspace_id="w1", payload=payload)

    def test_a_large_array_counts_toward_the_byte_ceiling(self) -> None:
        payload = {"items": list(range(MAX_EVENT_FIELD_BYTES))}
        with pytest.raises(EventPayloadTooLarge):
            EventEnvelope(type="x", workspace_id="w1", payload=payload)

    def test_provenance_is_bounded_the_same_way_as_payload(self) -> None:
        provenance = _payload_of_exact_size(MAX_EVENT_FIELD_BYTES + 1)
        with pytest.raises(EventPayloadTooLarge, match="provenance") as excinfo:
            EventEnvelope(type="x", workspace_id="w1", provenance=provenance)
        assert excinfo.value.field == "provenance"

    def test_nesting_at_exactly_the_depth_ceiling_is_accepted(self) -> None:
        payload = _nested_dict(MAX_EVENT_FIELD_DEPTH)
        event = EventEnvelope(type="x", workspace_id="w1", payload=payload)
        assert event.payload == payload

    def test_nesting_one_level_past_the_depth_ceiling_is_rejected(self) -> None:
        payload = _nested_dict(MAX_EVENT_FIELD_DEPTH + 1)
        with pytest.raises(EventPayloadTooLarge, match="nests"):
            EventEnvelope(type="x", workspace_id="w1", payload=payload)

    def test_a_deeply_nested_payload_is_rejected_without_a_stack_overflow(self) -> None:
        """The depth check must be iterative: a pathological payload must fail
        cleanly rather than exhaust the interpreter's recursion limit first."""
        payload = _nested_dict(5000)
        with pytest.raises(EventPayloadTooLarge, match="nests"):
            EventEnvelope(type="x", workspace_id="w1", payload=payload)

    def test_a_non_json_encodable_payload_is_rejected_before_any_backend_sees_it(self) -> None:
        with pytest.raises(EventPayloadTooLarge, match="not JSON-encodable"):
            EventEnvelope(type="x", workspace_id="w1", payload={"bad": object()})


class TestPayloadSecretScrubbing:
    """#1164's remaining scrub item: credential material is removed from
    payload/provenance at construction, so no backend can persist it.

    Scrubbing lives beside the bounds check in `__post_init__` for the same
    reason the bound does -- it is the one place memory, SQLite, PostgreSQL and
    the outbox all go through, so none of them needs (or can forget) its own
    copy. The policy itself is #1159's, reached through
    `maistro.security.redact.redact_structure`; these tests pin the *wiring*,
    not the detector vocabulary, which `tests/security/test_redact.py` owns.
    """

    def test_a_secret_named_payload_field_is_scrubbed(self) -> None:
        event = EventEnvelope(type="x", workspace_id="w1", payload={"api_key": "live-value"})
        assert event.payload["api_key"] == REDACTED_FIELD

    def test_provenance_is_scrubbed_the_same_way_as_payload(self) -> None:
        event = EventEnvelope(type="x", workspace_id="w1", provenance={"password": "hunter2"})
        assert event.provenance["password"] == REDACTED_FIELD

    def test_a_secret_shaped_value_under_an_innocent_name_is_scrubbed(self) -> None:
        """Name-based classification alone would persist this: `message` is not
        a credential name, but the token pasted into its value is."""
        event = EventEnvelope(
            type="x", workspace_id="w1", payload={"message": f"deployed with {_SLACK_BOT_TOKEN}"}
        )
        assert _SLACK_BOT_TOKEN not in event.payload["message"]
        assert "deployed with" in event.payload["message"]

    def test_nested_credentials_are_scrubbed(self) -> None:
        event = EventEnvelope(
            type="x",
            workspace_id="w1",
            payload={"request": {"headers": {"authorization": "Bearer live"}}},
        )
        assert event.payload["request"]["headers"]["authorization"] == REDACTED_FIELD

    def test_ordinary_payload_content_survives(self) -> None:
        """False-positive control at the envelope seam: digests, ids and prose
        are what real event payloads are mostly made of."""
        payload = {"digest": "a" * 64, "attempt": 2, "note": "node finished in 41ms"}
        event = EventEnvelope(type="x", workspace_id="w1", payload=payload)
        assert event.payload == payload

    def test_a_credential_used_as_a_mapping_key_is_scrubbed(self) -> None:
        """A token-indexed payload carries the credential in the key, not the
        value; the walker scans keys too (#1164 review)."""
        event = EventEnvelope(
            type="x", workspace_id="w1", payload={"indexed": {_SLACK_BOT_TOKEN: {"owner": "u"}}}
        )
        assert _SLACK_BOT_TOKEN not in event.payload["indexed"]
        assert list(event.payload["indexed"].values()) == [{"owner": "u"}]

    def test_a_capability_effect_key_survives_the_scrub(self) -> None:
        """`effect_key` is the idempotency identifier every canonical capability
        event carries so audit and replay consumers can join them; it is an
        identifier, not a credential, and must reach the store intact."""
        event = EventEnvelope(
            type="capability.invocation.policy_decision",
            workspace_id="w1",
            payload={"effect_key": "ticket:create:123", "decision": "allow"},
        )
        assert event.payload["effect_key"] == "ticket:create:123"

    def test_a_payload_the_scrub_grows_past_the_ceiling_is_rejected(self) -> None:
        """Redaction can enlarge a field: an empty value under a secret name
        becomes `[REDACTED]`. A payload that passes the pre-scrub bound near
        the ceiling must still be held to the advertised ceiling after it."""
        payload = {f"key_{n}": "" for n in range(15_000)}
        # Under the ceiling as submitted -- this is the case the pre-scrub
        # check alone would have admitted.
        assert len(json.dumps(payload, separators=(",", ":"))) < MAX_EVENT_FIELD_BYTES
        with pytest.raises(EventPayloadTooLarge) as excinfo:
            EventEnvelope(type="x", workspace_id="w1", payload=payload)
        assert excinfo.value.field == "payload"

    async def test_no_backend_can_persist_a_credential(self, store: EventStore) -> None:
        """The durable read-back is the real assertion: whatever the store wrote,
        reading it out again must not yield the credential."""
        stored = await store.append(
            EventEnvelope(
                type="x",
                workspace_id="w1",
                payload={"api_key": "live-value", "msg": f"tok {_SLACK_BOT_TOKEN}"},
            )
        )
        read_back = await store.get(stored.event_id)
        assert read_back is not None
        assert read_back.payload["api_key"] == REDACTED_FIELD
        assert _SLACK_BOT_TOKEN not in read_back.payload["msg"]

    def test_the_byte_bound_is_enforced_before_the_scrub_runs(self) -> None:
        """Order matters, and this payload proves it: scrubbing would collapse a
        256 KiB value to `[REDACTED]` and let an oversize event through. Rejecting
        resource abuse must not require first running the redactor over it."""
        payload = {"api_key": "x" * (MAX_EVENT_FIELD_BYTES + 1)}
        with pytest.raises(EventPayloadTooLarge):
            EventEnvelope(type="x", workspace_id="w1", payload=payload)

    def test_rescrubbing_an_envelope_does_not_double_redact(self) -> None:
        """`replace()` re-runs `__post_init__` on an already-scrubbed payload --
        the outbox stages events exactly that way -- so the scrub must be
        idempotent or the stored evidence would drift on every revalidation."""
        event = EventEnvelope(
            type="x",
            workspace_id="w1",
            payload={"api_key": "v", "msg": f"tok {_SLACK_BOT_TOKEN}", "keep": "plain"},
        )
        assert replace(event).payload == event.payload

    def test_reading_a_persisted_row_back_does_not_re_scrub_it(self) -> None:
        """`reconstruct_persisted_event` deliberately skips the bound so a
        historical row stays readable; it must skip the scrub for the same
        reason. A row written before this change is evidence as it was recorded,
        and re-running a detector over it on every read would be both wasted
        work and a silent rewrite of durable history."""
        historical = reconstruct_persisted_event(
            type="x",
            payload={"api_key": "written-before-the-scrub-existed"},
            provenance={},
            event_id="e1",
            sequence=1,
            timestamp=0.0,
            workspace_id="w1",
            stream_scope="",
            project_id="",
            run_id="",
            node_run_id="",
            attempt_id="",
            invocation_id="",
            session_id="",
            correlation_id="",
            causation_id="",
            source="",
            actor_id="",
        )
        assert historical.payload["api_key"] == "written-before-the-scrub-existed"

    def test_a_lone_surrogate_is_rejected_cleanly_rather_than_crashing_raw(self) -> None:
        """`json.dumps` can succeed on an unpaired surrogate; only the later
        UTF-8 `.encode()` fails. That encode must happen inside the same
        guarded step so the caller sees `EventPayloadTooLarge`, not a raw
        `UnicodeEncodeError` escaping the constructor."""
        with pytest.raises(EventPayloadTooLarge, match="not JSON-encodable"):
            EventEnvelope(type="x", workspace_id="w1", payload={"bad": "\ud800"})

    def test_nesting_through_tuples_counts_toward_the_depth_ceiling(self) -> None:
        """`json` serializes tuples as arrays, so tuple nesting must count the
        same as list nesting -- otherwise a tuple-nested payload sails past
        the depth ceiling the dict/list check enforces."""
        value: object = "leaf"
        for _ in range(MAX_EVENT_FIELD_DEPTH + 5):
            value = (value,)
        payload = {"t": value}
        with pytest.raises(EventPayloadTooLarge, match="nests"):
            EventEnvelope(type="x", workspace_id="w1", payload=payload)

    def test_the_byte_bound_is_checked_incrementally(self) -> None:
        """The check must reject a payload many times over the ceiling
        quickly, without first materializing the whole encoded string
        (#1164 finding: unbounded `json.dumps` before the length check)."""
        huge = _payload_of_exact_size(MAX_EVENT_FIELD_BYTES * 20)
        start = time.monotonic()
        with pytest.raises(EventPayloadTooLarge):
            EventEnvelope(type="x", workspace_id="w1", payload=huge)
        assert time.monotonic() - start < 2.0

    async def test_the_bound_is_enforced_before_a_store_ever_receives_the_event(
        self, store: EventStore
    ) -> None:
        oversized = _payload_of_exact_size(MAX_EVENT_FIELD_BYTES + 1)
        with pytest.raises(EventPayloadTooLarge):
            await store.append(EventEnvelope(type="x", workspace_id="w1", payload=oversized))

    async def test_a_legacy_oversized_row_can_still_be_read_back(self) -> None:
        """A row written before #1164 tightened the bound must stay readable:
        `SqliteEventStore` reconstructs rows via `reconstruct_persisted_event`,
        which skips the (retroactively tunable) size ceiling rather than
        raising on every read of pre-existing data."""
        conn = await aiosqlite.connect(":memory:")
        try:
            legacy_store = SqliteEventStore(conn)
            await legacy_store.ensure_schema()
            oversized_payload = _payload_of_exact_size(MAX_EVENT_FIELD_BYTES + 1)
            await conn.execute(
                """INSERT INTO canonical_event_log (
                    event_id, stream_id, sequence, type, timestamp,
                    workspace_id, stream_scope, project_id, run_id, node_run_id,
                    attempt_id, invocation_id, session_id, correlation_id, causation_id,
                    source, actor_id, payload, provenance
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "legacy-1",
                    "workspace:w1",
                    1,
                    "x",
                    0.0,
                    "w1",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    json.dumps(oversized_payload),
                    "{}",
                ),
            )
            await conn.commit()

            loaded = await legacy_store.get("legacy-1")

            assert loaded is not None
            assert loaded.payload == oversized_payload
        finally:
            await conn.close()


class TestEventStoreContract:
    async def test_assigns_sequence_across_runs_in_workspace(self, store: EventStore) -> None:
        first = await store.append(
            EventEnvelope(type="run.started", workspace_id="ws-1", run_id="run-1")
        )
        second = await store.append(
            EventEnvelope(type="run.started", workspace_id="ws-1", run_id="run-2")
        )
        third = await store.append(
            EventEnvelope(type="node.started", workspace_id="ws-1", run_id="run-1")
        )

        assert first.sequence == 1
        assert second.sequence == 2
        assert third.sequence == 3

    async def test_workspace_sequences_are_independent(self, store: EventStore) -> None:
        workspace_a = await store.append(EventEnvelope(type="x", workspace_id="a"))
        workspace_b = await store.append(EventEnvelope(type="x", workspace_id="b"))
        workspace_a_2 = await store.append(EventEnvelope(type="y", workspace_id="a"))

        assert workspace_a.sequence == 1
        assert workspace_b.sequence == 1
        assert workspace_a_2.sequence == 2

    async def test_append_is_idempotent(self, store: EventStore) -> None:
        event = EventEnvelope(
            type="node.completed",
            workspace_id="ws-1",
            run_id="r1",
            event_id="stable",
        )
        first = await store.append(event)
        duplicate = await store.append(event)
        history = await store.list_stream("workspace:ws-1")

        assert duplicate == first
        assert [item.event_id for item in history] == ["stable"]

    async def test_rejects_caller_sequence(self, store: EventStore) -> None:
        event = EventEnvelope(type="x", workspace_id="ws-1", sequence=99)
        with pytest.raises(ValueError, match="store-assigned"):
            await store.append(event)

    async def test_round_trips_payload(self, store: EventStore) -> None:
        event = EventEnvelope(
            type="invocation.completed",
            workspace_id="ws-1",
            run_id="r1",
            attempt_id="a1",
            payload={"nested": [1, {"ok": True}]},
            provenance={"model": "example"},
        )
        persisted = await store.append(event)
        loaded = await store.get(persisted.event_id)

        assert loaded == persisted

    async def test_stream_cursor_supports_reconnect(self, store: EventStore) -> None:
        for index in range(5):
            event = EventEnvelope(type=f"event.{index}", workspace_id="ws-1", run_id="r1")
            await store.append(event)

        page = await store.list_stream("workspace:ws-1", after_sequence=2, limit=2)
        assert [event.sequence for event in page] == [3, 4]
        assert [event.type for event in page] == ["event.2", "event.3"]
        assert await store.list_stream("workspace:ws-1", limit=0) == []

    async def test_concurrent_producers_share_workspace_sequence(self, store: EventStore) -> None:
        events = [
            EventEnvelope(
                type="node.progress",
                workspace_id="ws-1",
                run_id=f"run-{index % 4}",
            )
            for index in range(25)
        ]
        persisted = await asyncio.gather(*(store.append(event) for event in events))
        sequences = [event.sequence for event in persisted]

        assert all(sequence is not None for sequence in sequences)
        assert sorted(sequence for sequence in sequences if sequence is not None) == list(
            range(1, 26)
        )

    async def test_retries_share_workspace_history(self, store: EventStore) -> None:
        first_attempt = EventEnvelope(
            type="attempt.failed",
            workspace_id="ws-1",
            run_id="r1",
            attempt_id="attempt-1",
        )
        second_attempt = EventEnvelope(
            type="attempt.started",
            workspace_id="ws-1",
            run_id="r1",
            attempt_id="attempt-2",
        )
        failed = await store.append(first_attempt)
        retried = await store.append(second_attempt)
        history = await store.list_stream("workspace:ws-1")

        assert failed.sequence == 1
        assert retried.sequence == 2
        assert [event.attempt_id for event in history] == ["attempt-1", "attempt-2"]


async def test_a_sqlite_purge_publishes_the_event_log_stored_volume(
    store: EventStore,
) -> None:
    """Run retention preserves the canonical event log on purpose, and this
    store's own bounded purge is what bounds it instead — the stored level is
    the signal that says that bound is actually being driven (#325)."""
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import (
        retention_oldest_record_timestamp,
        retention_table_rows,
    )

    if not isinstance(store, SqliteEventStore):
        pytest.skip("the probe rides the SQLite store's purge; the PG leg is in the PG suite")

    def _series(metric: Any) -> list[float]:
        return [
            float(s["value"])
            for s in metric.collect()
            if s.get("labels", {}) == {"table": "canonical_event_log", "backend": "sqlite"}
        ]

    retention_health._LAST_PROBE.clear()
    old = time.time() - 10_000
    fresh = time.time()
    await store.append(
        EventEnvelope(type="x", workspace_id="w1", run_id="r1", attempt_id="a1", timestamp=old)
    )
    await store.append(
        EventEnvelope(type="x", workspace_id="w1", run_id="r2", attempt_id="a2", timestamp=fresh)
    )

    assert await store.purge_expired(before=time.time() - 1) == 1

    assert _series(retention_table_rows) == [1.0]
    assert _series(retention_oldest_record_timestamp) == [pytest.approx(fresh)]

    # Draining the log removes the oldest-record series rather than leaving
    # the last value to stand in for history that no longer exists.
    retention_health._LAST_PROBE.clear()
    await store.purge_expired(before=time.time() + 1)
    assert _series(retention_table_rows) == [0.0]
    assert _series(retention_oldest_record_timestamp) == []


async def test_a_postgres_purge_publishes_the_event_log_stored_volume(
    pg_pool: Any,
) -> None:
    """The PG leg of the probe: same series, plus the per-table size only
    PostgreSQL can measure. `canonical_event_log` is shared across this
    process's PG tests, so the row assertion is a delta between two probes
    of this test's own appends."""
    from maistro.events.pg_envelope import PgEventStore
    from maistro.observability import metrics as retention_health
    from maistro.observability.metrics import (
        retention_oldest_record_timestamp,
        retention_table_bytes,
        retention_table_rows,
    )

    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    store = PgEventStore(pg_pool)
    await store.ensure_schema()
    # canonical_event_log is shared across this process's PG tests and is not
    # in the fixture's truncate list: clear it so the published levels are
    # this test's own rows, not a mixture (same isolation rule the
    # cursor_store fixture applies with TRUNCATE).
    await pg_pool.execute("DELETE FROM canonical_event_log")
    retention_health._LAST_PROBE.clear()

    def _rows() -> float:
        return sum(
            float(s["value"])
            for s in retention_table_rows.collect()
            if s.get("labels", {}) == {"table": "canonical_event_log", "backend": "postgres"}
        )

    await store.purge_expired(before=time.time() + 1, limit=1)  # publish the level
    assert _rows() == 0.0

    old = time.time() - 10_000
    fresh = time.time()
    await store.append(
        EventEnvelope(
            type="x", workspace_id="ws-health", run_id="r1", attempt_id="a1", timestamp=old
        )
    )
    await store.append(
        EventEnvelope(
            type="x", workspace_id="ws-health", run_id="r2", attempt_id="a2", timestamp=fresh
        )
    )
    retention_health._LAST_PROBE.clear()
    assert await store.purge_expired(before=time.time() - 1) == 1

    assert _rows() == 1.0
    samples = [
        float(s["value"])
        for s in retention_oldest_record_timestamp.collect()
        if s.get("labels", {}) == {"table": "canonical_event_log", "backend": "postgres"}
    ]
    assert samples and samples[-1] <= fresh
    sizes = [
        float(s["value"])
        for s in retention_table_bytes.collect()
        if s.get("labels", {}) == {"table": "canonical_event_log", "backend": "postgres"}
    ]
    assert sizes and sizes[-1] > 0


async def test_a_postgres_purge_rejects_a_nonpositive_limit(pg_pool: Any) -> None:
    """The PG leg of the bounded-batch guard: a nonpositive limit is a broken
    sweep loop, refused before any pool I/O and before any row is touched —
    the same contract the SQLite store enforces."""
    from uuid import uuid4

    from maistro.events.pg_envelope import PgEventStore

    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    store = PgEventStore(pg_pool)
    await store.ensure_schema()
    workspace = f"ws-pg-guard-{uuid4().hex}"
    stream = f"workspace:{workspace}"
    try:
        await store.append(
            EventEnvelope(
                type="x",
                workspace_id=workspace,
                run_id="r-guard",
                attempt_id="a-guard",
                timestamp=time.time() - 10_000,
            )
        )
        with pytest.raises(ValueError, match="limit must be positive"):
            await store.purge_expired(before=time.time() + 1, limit=0)
        # The refusal is a guard, not a purge of everything else: the expired
        # row is still there for a correctly-bounded sweep.
        assert [event.workspace_id for event in await store.list_stream(stream)] == [workspace]
    finally:
        await pg_pool.execute("DELETE FROM canonical_event_log WHERE stream_id = $1", stream)


async def test_a_postgres_purge_honors_legal_hold_workspaces(pg_pool: Any) -> None:
    """The PG leg of the deletion-authority contract (#325): rows in a held
    Workspace survive a purge that removes their equally expired neighbors,
    through the `workspace_id <> ALL($2::text[])` predicate — the branch that
    binds the hold list parameter and the `$3` limit marker."""
    from uuid import uuid4

    from maistro.events.pg_envelope import PgEventStore

    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    store = PgEventStore(pg_pool)
    await store.ensure_schema()
    # canonical_event_log is shared across this process's PG tests and is not
    # in the fixture's truncate list: clear it so the purge's returned count
    # is this test's own rows, not a mixture (same isolation rule the
    # stored-volume probe test below applies with its DELETE).
    await pg_pool.execute("DELETE FROM canonical_event_log")
    held = f"ws-pg-held-{uuid4().hex}"
    free = f"ws-pg-free-{uuid4().hex}"
    old = time.time() - 10_000
    try:
        await store.append(
            EventEnvelope(
                type="e.held",
                workspace_id=held,
                run_id="r-held",
                attempt_id="a-held",
                timestamp=old,
            )
        )
        await store.append(
            EventEnvelope(
                type="e.free",
                workspace_id=free,
                run_id="r-free",
                attempt_id="a-free",
                timestamp=old,
            )
        )

        removed = await store.purge_expired(
            before=time.time() + 1,
            limit=10,
            legal_hold_workspace_ids=(held,),
        )

        assert removed == 1
        assert [event.workspace_id for event in await store.list_stream(f"workspace:{held}")] == [
            held
        ]
        assert await store.list_stream(f"workspace:{free}") == []
    finally:
        await pg_pool.execute(
            "DELETE FROM canonical_event_log WHERE stream_id = ANY($1::text[])",
            [f"workspace:{held}", f"workspace:{free}"],
        )


async def test_a_postgres_purge_throttles_the_stored_volume_probe(
    pg_pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The PG leg of the probe throttle (#325): two purges inside one probe
    interval sample PostgreSQL once. The throttle consult happens before any
    connection is acquired, so the second purge's health probe early-returns
    instead of paying the per-table scan again."""
    from uuid import uuid4

    import maistro.events.pg_envelope as pg_envelope_module
    from maistro.events.pg_envelope import PgEventStore
    from maistro.observability import metrics as retention_health

    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    retention_health._LAST_PROBE.clear()
    samples: list[str] = []
    real_sample = pg_envelope_module.postgres_table_sample

    async def counting_sample(fetchrow: Any, table: str, *args: Any, **kwargs: Any) -> Any:
        samples.append(table)
        return await real_sample(fetchrow, table, *args, **kwargs)

    monkeypatch.setattr(pg_envelope_module, "postgres_table_sample", counting_sample)

    store = PgEventStore(pg_pool)
    await store.ensure_schema()
    # Same shared-table isolation rule as the legal-hold test: the returned
    # purge counts must belong to this test's rows alone.
    await pg_pool.execute("DELETE FROM canonical_event_log")
    workspace = f"ws-pg-probe-{uuid4().hex}"
    stream = f"workspace:{workspace}"
    try:
        # First purge: the probe is due, the sample runs.
        assert await store.purge_expired(before=time.time() + 1) == 0
        assert samples == ["canonical_event_log"]

        # Second purge inside the interval: the sweep still runs (the expired
        # row is deleted), the probe does not.
        await store.append(
            EventEnvelope(
                type="x",
                workspace_id=workspace,
                run_id="r-probe",
                attempt_id="a-probe",
                timestamp=time.time() - 10_000,
            )
        )
        assert await store.purge_expired(before=time.time() + 1) == 1
        assert samples == ["canonical_event_log"]
        assert await store.list_stream(stream) == []
    finally:
        monkeypatch.undo()
        retention_health._LAST_PROBE.clear()
        await pg_pool.execute("DELETE FROM canonical_event_log WHERE stream_id = $1", stream)


async def test_sequence_continues_after_a_purge_empties_the_stream(store: EventStore) -> None:
    """Retention deletes event rows (#325); the stream cursor must not rewind.

    Sequence allocation that read only the surviving MAX(sequence) restarts an
    emptied stream at 1: a reader resuming from `after_sequence=N` silently
    misses every new event until the reused numbers pass N. The durable
    per-stream high-water mark is the allocation floor, so the next event
    continues the sequence the deleted rows already handed out.
    """
    if not isinstance(store, SqliteEventStore):
        pytest.skip("the memory store has no purge; the PG leg is in the PG suite")

    for index in range(2):
        await store.append(
            EventEnvelope(type=f"e.{index}", workspace_id="ws-purged", timestamp=1_000.0 + index)
        )
    assert await store.purge_expired(before=5_000.0) == 2
    assert await store.list_stream("workspace:ws-purged") == []

    resumed = await store.append(EventEnvelope(type="after.purge", workspace_id="ws-purged"))

    assert resumed.sequence == 3
    page = await store.list_stream("workspace:ws-purged", after_sequence=2)
    assert [event.sequence for event in page] == [3]


async def test_sequence_continues_after_a_purge_removes_the_highest_sequence(
    store: EventStore,
) -> None:
    """Timestamps need not follow append order, so a purge can remove the
    highest sequence while a lower-numbered row survives; MAX() over the
    survivors would reuse the deleted number, and a reader parked at that
    number would never see the new event."""
    if not isinstance(store, SqliteEventStore):
        pytest.skip("the memory store has no purge; the PG leg is in the PG suite")

    # Appended second but stamped older: retention removes sequence 2, the
    # stream's high-water mark, and leaves sequence 1 behind.
    await store.append(EventEnvelope(type="e.1", workspace_id="ws-suffix", timestamp=2_000.0))
    await store.append(EventEnvelope(type="e.2", workspace_id="ws-suffix", timestamp=1_000.0))

    assert await store.purge_expired(before=1_500.0) == 1
    assert [event.sequence for event in await store.list_stream("workspace:ws-suffix")] == [1]

    next_event = await store.append(EventEnvelope(type="after.purge", workspace_id="ws-suffix"))

    assert next_event.sequence == 3
    page = await store.list_stream("workspace:ws-suffix", after_sequence=2)
    assert [event.sequence for event in page] == [3]


async def test_sqlite_purge_rejects_a_nonpositive_limit() -> None:
    """The bounded batch is bounded: a nonpositive limit is a broken sweep
    loop, and the guard must refuse it before touching the table."""
    conn = await aiosqlite.connect(":memory:")
    try:
        store = SqliteEventStore(conn)
        await store.ensure_schema()
        await store.append(EventEnvelope(type="e.1", workspace_id="ws-guard"))
        with pytest.raises(ValueError, match="limit must be positive"):
            await store.purge_expired(before=time.time() + 1, limit=0)
        assert len(await store.list_stream("workspace:ws-guard")) == 1
    finally:
        await conn.close()


async def test_sqlite_purge_honors_legal_hold_workspaces() -> None:
    """A legal hold is a deletion authority: rows in a held Workspace stay
    through a purge that removes their equally expired neighbors (#325)."""
    conn = await aiosqlite.connect(":memory:")
    try:
        store = SqliteEventStore(conn)
        await store.ensure_schema()
        old = time.time() - 10_000
        await store.append(EventEnvelope(type="e.held", workspace_id="ws-held", timestamp=old))
        await store.append(EventEnvelope(type="e.free", workspace_id="ws-free", timestamp=old))

        removed = await store.purge_expired(
            before=time.time() + 1,
            limit=10,
            legal_hold_workspace_ids=("ws-held",),
        )

        assert removed == 1
        assert [event.workspace_id for event in await store.list_stream("workspace:ws-held")] == [
            "ws-held"
        ]
        assert await store.list_stream("workspace:ws-free") == []
    finally:
        await conn.close()


async def test_a_failed_sqlite_purge_commits_nothing_and_leaves_the_store_usable() -> None:
    """A purge that blows up mid-transaction must raise, leave every row in
    place, and roll back — the connection is not left inside the aborted
    BEGIN IMMEDIATE, so the next statement on the store works. This is the
    no-partial-delete half of the #325 purge contract."""

    class FailingDeleteConnection:
        """Delegates everything except the purge DELETE, which fails."""

        def __init__(self, inner: aiosqlite.Connection) -> None:
            self._inner = inner

        async def execute(self, sql: str, *args: Any) -> Any:
            if "DELETE FROM canonical_event_log" in sql:
                raise RuntimeError("disk I/O error")
            return await self._inner.execute(sql, *args)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    conn = await aiosqlite.connect(":memory:")
    try:
        store = SqliteEventStore(conn)
        await store.ensure_schema()
        await store.append(EventEnvelope(type="e.1", workspace_id="ws-fail"))
        await store.append(EventEnvelope(type="e.2", workspace_id="ws-fail"))

        failing = SqliteEventStore(FailingDeleteConnection(conn))  # type: ignore[arg-type]
        with pytest.raises(RuntimeError, match="disk I/O error"):
            await failing.purge_expired(before=time.time() + 1)

        # Nothing was deleted, and the rolled-back connection still serves
        # queries and accepts a later append.
        assert len(await store.list_stream("workspace:ws-fail")) == 2
        assert await store.append(EventEnvelope(type="e.3", workspace_id="ws-fail"))
    finally:
        await conn.close()


async def _assert_sqlite_envelope_fake_conn_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Fake conn: rowcount == -1 -> purge_expired returns 0 (kills max(rowcount, -1))
    class _NegRowcountCursor:
        rowcount = -1

    class _NegRowcountConn:
        async def execute(self, *_a: Any, **_kw: Any) -> _NegRowcountCursor:
            return _NegRowcountCursor()

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    monkeypatch.setattr(envelope_mod, "retention_health_probe_due", lambda _k: False)
    assert await SqliteEventStore(_NegRowcountConn()).purge_expired(before=1.0, limit=1) == 0  # type: ignore[arg-type]

    # Fake conn: append_with_disposition rolls back on Exception (L569) AND assigns sequence=1 when fetchone is None (L519)
    class _NoneSeqCursor:
        async def fetchone(self) -> None:
            return None

    class _NoneSeqConn:
        def __init__(self, *, fail_insert: bool = False) -> None:
            self.fail_insert = fail_insert
            self.rolled_back = False

        async def execute(self, sql: str, *_a: Any, **_kw: Any) -> _NoneSeqCursor:
            if self.fail_insert and "INSERT INTO canonical_event_log" in sql:
                raise RuntimeError("insert boom")
            return _NoneSeqCursor()

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            self.rolled_back = True

    ok_none_conn = _NoneSeqConn(fail_insert=False)
    res_none = await SqliteEventStore(ok_none_conn).append_with_disposition(  # type: ignore[arg-type]
        EventEnvelope(type="e.seq1", workspace_id="ws-seq1")
    )
    assert res_none.event.sequence == 1

    fail_conn = _NoneSeqConn(fail_insert=True)
    with pytest.raises(RuntimeError, match="insert boom"):
        await SqliteEventStore(fail_conn).append_with_disposition(  # type: ignore[arg-type]
            EventEnvelope(type="e.fail", workspace_id="ws-fail2")
        )
    assert fail_conn.rolled_back is True
    assert isinstance(InMemoryEventStore(), EventStore)
    assert isinstance(InMemoryEventStore(), EventAppendDispositionStore)


@pytest.mark.asyncio
async def test_event_envelope_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact contracts for bounds constants, signatures, correlation, list_stream, purge, and row decoding."""
    assert MAX_EVENT_FIELD_BYTES == 262_144
    assert MAX_EVENT_FIELD_DEPTH == 32
    kw = inspect.Parameter.KEYWORD_ONLY
    assert inspect.signature(EventPayloadTooLarge.__init__).parameters["field"].kind is kw
    assert inspect.signature(_structural_depth).parameters["stop_after"].kind is kw

    for cls in (EventStore, InMemoryEventStore, SqliteEventStore):
        sig = inspect.signature(cls.list_stream)
        assert sig.parameters["after_sequence"].kind is kw
        assert sig.parameters["after_sequence"].default == 0
        assert sig.parameters["limit"].default == 100

    sig_purge = inspect.signature(SqliteEventStore.purge_expired)
    assert sig_purge.parameters["before"].kind is kw
    assert sig_purge.parameters["limit"].default == 1_000

    # @runtime_checkable protocols
    mem = InMemoryEventStore()
    assert isinstance(mem, EventStore)
    assert isinstance(mem, EventAppendDispositionStore)

    # _structural_depth on scalar returns exact 0 (not 1/-1)
    assert _structural_depth("scalar", stop_after=5) == 0

    # sequence=0 rejected (kills sequence < 0)
    with pytest.raises(ValueError, match="sequence must be positive"):
        EventEnvelope(type="t", workspace_id="ws", sequence=0)

    # correlated() exact rules: no context, already-populated, partial fill, correlation_id fallback
    ev_base = EventEnvelope(type="t", workspace_id="ws")
    monkeypatch.setattr(envelope_mod, "current_execution_context", lambda: None)
    assert correlated(ev_base) is ev_base

    empty_ctx = SimpleNamespace(
        project_id="",
        run_id="",
        node_run_id="",
        attempt_id="",
        invocation_id="",
        session_id="",
    )
    monkeypatch.setattr(envelope_mod, "current_execution_context", lambda: empty_ctx)
    assert correlated(ev_base) is ev_base

    full_ctx = SimpleNamespace(
        project_id="ctx-proj",
        run_id="ctx-run",
        node_run_id="ctx-nr",
        attempt_id="ctx-att",
        invocation_id="ctx-inv",
        session_id="ctx-sess",
    )
    monkeypatch.setattr(envelope_mod, "current_execution_context", lambda: full_ctx)
    ev_with_corr = EventEnvelope(type="t", workspace_id="ws", correlation_id="own-corr")
    filled = correlated(ev_with_corr)
    assert filled.run_id == "ctx-run"
    assert filled.session_id == "ctx-sess"
    assert filled.correlation_id == "own-corr"

    ev_with_own_run = EventEnvelope(
        type="t",
        workspace_id="ws",
        project_id="p",
        run_id="own-run",
        node_run_id="nr",
        attempt_id="at",
        invocation_id="in",
        session_id="se",
        correlation_id="",
    )
    filled_corr = correlated(ev_with_own_run)
    assert filled_corr.correlation_id == "own-run"

    ev_all_set = replace(ev_with_own_run, correlation_id="keep")
    assert correlated(ev_all_set) is ev_all_set

    monkeypatch.setattr(envelope_mod, "current_execution_context", lambda: None)

    # list_stream limit boundaries (0 -> [], 1 -> [1 item]) on InMemoryEventStore & SqliteEventStore
    await mem.append(EventEnvelope(type="e.1", workspace_id="ws-lim"))
    await mem.append(EventEnvelope(type="e.2", workspace_id="ws-lim"))
    assert await mem.list_stream("workspace:ws-lim", limit=0) == []
    assert len(await mem.list_stream("workspace:ws-lim", limit=1)) == 1

    conn = await aiosqlite.connect(":memory:")
    try:
        sql_store = SqliteEventStore(conn)
        await sql_store.ensure_schema()

        # Append with DISTINCT values for every column to verify _row_to_event indices L609-619
        ev_distinct = EventEnvelope(
            type="e.full",
            stream_scope="scope-val",
            project_id="proj-val",
            run_id="run-val",
            node_run_id="nr-val",
            attempt_id="att-val",
            invocation_id="inv-val",
            session_id="sess-val",
            correlation_id="corr-val",
            causation_id="caus-val",
            source="src-val",
            actor_id="act-val",
            payload={"k": "v"},
            provenance={"p": "q"},
        )
        await sql_store.append(ev_distinct)
        await sql_store.append(EventEnvelope(type="e.two", stream_scope="scope-val"))

        assert await sql_store.list_stream("scope:scope-val", limit=0) == []
        one_item = await sql_store.list_stream("scope:scope-val", limit=1)
        assert len(one_item) == 1
        loaded = one_item[0]
        assert loaded.stream_scope == "scope-val"
        assert loaded.project_id == "proj-val"
        assert loaded.run_id == "run-val"
        assert loaded.node_run_id == "nr-val"
        assert loaded.attempt_id == "att-val"
        assert loaded.invocation_id == "inv-val"
        assert loaded.session_id == "sess-val"
        assert loaded.correlation_id == "corr-val"
        assert loaded.causation_id == "caus-val"
        assert loaded.source == "src-val"
        assert loaded.actor_id == "act-val"

        # purge_expired limit=1 succeeds, deleting 0 rows returns 0 (kills limit<=1 and max(rowcount, 1))
        assert await sql_store.purge_expired(before=0.0, limit=1) == 0

        # _publish_table_health passes min_interval_s == 0.0
        intervals: list[float] = []
        monkeypatch.setattr(envelope_mod, "retention_health_probe_due", lambda _k: True)

        async def _fake_sample(*_a: Any, **_kw: Any) -> object:
            return object()

        monkeypatch.setattr(envelope_mod, "sqlite_table_sample", _fake_sample)
        monkeypatch.setattr(
            envelope_mod,
            "publish_retention_table_health",
            lambda _k, _b, _s, *, min_interval_s: intervals.append(min_interval_s),
        )
        await sql_store._publish_table_health()
        assert intervals == [0.0]
    finally:
        await conn.close()
    await _assert_sqlite_envelope_fake_conn_contracts(monkeypatch)
