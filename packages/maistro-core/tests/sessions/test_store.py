"""Tests for maistro.sessions.store.InMemorySessionStore."""

from __future__ import annotations

import time

import pytest

from maistro.observability.correlation import bind_execution_context
from maistro.sessions.store import InMemorySessionStore
from maistro.sessions.turns import SessionNotOwned
from maistro.types.session import SessionConfig


class TestGetHistory:
    async def test_empty_session_returns_empty_list(self) -> None:
        store = InMemorySessionStore()
        assert await store.get_history("missing") == []

    async def test_returns_appended_messages_in_order(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1",
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
            ],
        )

        history = await store.get_history("s1")

        assert history == [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ]

    async def test_respects_max_messages_override(self) -> None:
        store = InMemorySessionStore()
        for i in range(5):
            await store.append_messages("s1", [{"role": "user", "content": str(i)}])

        history = await store.get_history("s1", max_messages=2)

        assert [m["content"] for m in history] == ["3", "4"]

    async def test_uses_config_max_messages_when_not_overridden(self) -> None:
        store = InMemorySessionStore(SessionConfig(max_messages=1))
        await store.append_messages(
            "s1", [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]
        )

        history = await store.get_history("s1")

        assert [m["content"] for m in history] == ["b"]

    async def test_expired_messages_pruned_by_ttl(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages("s1", [{"role": "user", "content": "old"}])
        store._sessions["s1"][0] = (
            store._sessions["s1"][0][0],
            "user",
            "old",
            time.time() - 1000,
        )

        history = await store.get_history("s1", ttl_seconds=10)

        assert history == []

    async def test_uses_config_ttl_when_not_overridden(self) -> None:
        store = InMemorySessionStore(SessionConfig(ttl_seconds=5))
        await store.append_messages("s1", [{"role": "user", "content": "old"}])
        store._sessions["s1"][0] = (
            store._sessions["s1"][0][0],
            "user",
            "old",
            time.time() - 1000,
        )

        history = await store.get_history("s1")

        assert history == []


class TestTranscript:
    async def test_returns_full_retained_transcript_beyond_context_window(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1",
            [
                {"role": "user", "content": "target"},
                *({"role": "assistant", "content": f"filler {i}"} for i in range(20)),
            ],
        )

        transcript = await store.transcript("s1")

        assert [m["content"] for m in transcript] == [
            "target",
            *(f"filler {i}" for i in range(20)),
        ]

    async def test_prunes_expired_by_ttl(self) -> None:
        store = InMemorySessionStore(SessionConfig(ttl_seconds=5))
        await store.append_messages("s1", [{"role": "user", "content": "old"}])
        store._sessions["s1"][0] = (
            store._sessions["s1"][0][0],
            "user",
            "old",
            time.time() - 1000,
        )

        assert await store.transcript("s1") == []

    async def test_ignores_config_max_messages(self) -> None:
        store = InMemorySessionStore(SessionConfig(max_messages=1))
        await store.append_messages(
            "s1", [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]
        )

        assert len(await store.transcript("s1")) == 2

    async def test_missing_session_returns_empty_list(self) -> None:
        store = InMemorySessionStore()
        assert await store.transcript("missing") == []


class TestAppendMessages:
    async def test_skips_messages_with_invalid_role(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1",
            [
                {"role": "system", "content": "ignored"},
                {"role": "user", "content": "kept"},
            ],
        )

        history = await store.get_history("s1")

        assert history == [{"role": "user", "content": "kept"}]

    async def test_skips_messages_with_non_string_content(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1",
            [
                # pi-lens-ignore: reportArgumentType
                {"role": "user", "content": 123},
                {"role": "user", "content": "ok"},
            ],
        )

        history = await store.get_history("s1")

        assert history == [{"role": "user", "content": "ok"}]

    async def test_missing_role_and_content_default_to_empty(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages("s1", [{}])

        history = await store.get_history("s1")

        assert history == []

    async def test_appended_messages_prune_expired_entries(self) -> None:
        store = InMemorySessionStore(SessionConfig(ttl_seconds=1000))
        await store.append_messages("s1", [{"role": "user", "content": "old"}])
        store._sessions["s1"][0] = (
            store._sessions["s1"][0][0],
            "user",
            "old",
            time.time() - 2000,
        )

        await store.append_messages("s1", [{"role": "user", "content": "new"}])

        history = await store.get_history("s1")

        assert history == [{"role": "user", "content": "new"}]


class TestDeleteSession:
    async def test_delete_removes_session_data(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages("s1", [{"role": "user", "content": "hi"}])

        await store.delete_session("s1")

        assert await store.get_history("s1") == []
        assert "s1" not in store._sessions
        assert "s1" not in store._next_seq

    async def test_delete_nonexistent_session_is_noop(self) -> None:
        store = InMemorySessionStore()
        await store.delete_session("missing")

        assert store._sessions == {}
        assert store._next_seq == {}


class TestSessionOwnership:
    """A session is owned: bound on first write to the (owner, workspace) pair,
    readable only under that pair, and never re-bound.

    Before 2026-12-20 ``get_history(session_id)`` took no caller and a client-
    supplied id read anyone's retained conversation (the IDOR in
    ``docs/architecture/DATA-OWNERSHIP-AND-LINKAGE.md`` §3). These cases are
    what holds every twin to the fix.
    """

    async def test_owner_reads_own_history(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1", [{"role": "user", "content": "mine"}], owner_id="alice", workspace_id="ws"
        )

        history = await store.get_history("s1", owner_id="alice", workspace_id="ws")

        assert history == [{"role": "user", "content": "mine"}]

    async def test_foreign_owner_reads_nothing(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1", [{"role": "user", "content": "alice's secret"}], owner_id="alice"
        )

        # A different principal under the same id answers exactly like a
        # missing session: empty, never an error, never a hint it exists.
        assert await store.get_history("s1", owner_id="mallory") == []
        assert await store.transcript("s1", owner_id="mallory") == []
        assert await store.produced_runs("s1", owner_id="mallory") == []

    async def test_same_owner_different_workspace_reads_nothing(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1", [{"role": "user", "content": "ws-a"}], owner_id="alice", workspace_id="ws-a"
        )

        # Owner decision 3B: a session belongs to a principal *in a Workspace*,
        # so switching Workspaces never leaks a conversation across the line.
        assert await store.get_history("s1", owner_id="alice", workspace_id="ws-b") == []

    async def test_anonymous_cannot_read_a_named_owner(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages("s1", [{"role": "user", "content": "x"}], owner_id="alice")

        assert await store.get_history("s1") == []
        assert await store.get_history("s1", owner_id=None, workspace_id=None) == []

    async def test_write_under_a_different_owner_is_refused(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1", [{"role": "user", "content": "alice"}], owner_id="alice"
        )

        with pytest.raises(SessionNotOwned):
            await store.append_messages(
                "s1", [{"role": "user", "content": "injected"}], owner_id="mallory"
            )

        # Nothing was written and the binding did not move.
        history = await store.get_history("s1", owner_id="alice")
        assert [m["content"] for m in history] == ["alice"]
        assert store._owners["s1"][0] == "alice"

    async def test_refused_write_leaves_turn_marker_unspent(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages(
            "s1", [{"role": "user", "content": "alice"}], "turn-1", owner_id="alice"
        )

        with pytest.raises(SessionNotOwned):
            await store.append_messages(
                "s1", [{"role": "user", "content": "x"}], "turn-2", owner_id="mallory"
            )

        # The refused turn's identity was never recorded, so the real owner can
        # still use it: the refusal happened before the marker was spent.
        await store.append_messages(
            "s1", [{"role": "user", "content": "second"}], "turn-2", owner_id="alice"
        )
        history = await store.get_history("s1", owner_id="alice")
        assert [m["content"] for m in history] == ["alice", "second"]

    async def test_none_and_empty_owner_are_one_anonymous_owner(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages("s1", [{"role": "user", "content": "anon"}])

        # ``None`` and ``""`` normalize to the same key; a store that treated them
        # as two owners would make an anonymous session unreadable to the very
        # caller that wrote it depending on which spelling the caller used.
        assert await store.get_history("s1", owner_id=None) == [{"role": "user", "content": "anon"}]
        assert await store.get_history("s1", owner_id="", workspace_id="") == [
            {"role": "user", "content": "anon"}
        ]

    async def test_delete_is_owner_scoped_and_releases_binding(self) -> None:
        store = InMemorySessionStore()
        await store.append_messages("s1", [{"role": "user", "content": "x"}], owner_id="alice")

        # A foreign delete is a no-op: nothing removed, nothing learned.
        await store.delete_session("s1", owner_id="mallory")
        assert await store.get_history("s1", owner_id="alice") != []

        # The owner's delete removes the data and the binding, so the id is free.
        await store.delete_session("s1", owner_id="alice")
        assert await store.get_history("s1", owner_id="alice") == []
        assert "s1" not in store._owners
        await store.append_messages("s1", [{"role": "user", "content": "new"}], owner_id="bob")
        assert await store.get_history("s1", owner_id="bob") == [{"role": "user", "content": "new"}]


class TestSessionTurnsPurgeAndProvenance:
    async def test_seq_ordering_and_monotonic_increment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Decreasing timestamps with increasing seq: sorting by seq (x[0]) preserves
        # insertion order, whereas sorting by ts (x[-1]) reverses it.
        timestamps = iter([1000.0, 999.0, 998.0, 997.0, 996.0, 1005.0, 1005.0])
        monkeypatch.setattr(time, "time", lambda: next(timestamps))
        store = InMemorySessionStore(SessionConfig(ttl_seconds=100))
        for i in range(5):
            await store.append_messages("s1", [{"role": "user", "content": f"m{i}"}])

        assert store._next_seq["s1"] == 5
        assert [e[0] for e in store._sessions["s1"]] == [0, 1, 2, 3, 4]
        assert [m["content"] for m in await store.get_history("s1")] == [
            "m0",
            "m1",
            "m2",
            "m3",
            "m4",
        ]
        assert [m["content"] for m in await store.transcript("s1")] == [
            "m0",
            "m1",
            "m2",
            "m3",
            "m4",
        ]

    async def test_exact_cutoff_boundaries_and_turn_id_dedup_on_append(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = 1000.0
        monkeypatch.setattr(time, "time", lambda: now)
        store = InMemorySessionStore(SessionConfig(ttl_seconds=100))

        # Entry at t=500 (expires when now=1000, cutoff=900; catches now / ttl, //, %)
        now = 500.0
        await store.append_messages("s1", [{"role": "user", "content": "ancient"}], turn_id="t0")

        # Entry at t=1000 (exact boundary when now=1100, cutoff=1000)
        now = 1000.0
        await store.append_messages("s1", [{"role": "user", "content": "boundary"}], turn_id="t1")
        # Duplicate turn_id is a no-op
        await store.append_messages("s1", [{"role": "user", "content": "dup"}], turn_id="t1")
        assert [m["content"] for m in await store.get_history("s1")] == ["boundary"]
        assert store.turn_provenance("s1", "t0") is None
        assert store.turn_provenance("s1", "t1") is not None

        # At now=1100, cutoff=1000: ts == cutoff MUST be retained in get_history, transcript,
        # and append_messages (both messages and turn markers)
        now = 1100.0
        assert [m["content"] for m in await store.get_history("s1")] == ["boundary"]
        assert [m["content"] for m in await store.transcript("s1")] == ["boundary"]

        await store.append_messages("s1", [{"role": "user", "content": "fresh"}], turn_id="t2")
        assert [m["content"] for m in await store.get_history("s1")] == ["boundary", "fresh"]
        assert store.turn_provenance("s1", "t1") is not None
        assert store.turn_provenance("s1", "t2") is not None

        # Entry at t=1099.0 is strictly below cutoff=1100.0 when now=1200.0 -> pruned
        now = 1200.0
        await store.append_messages("s1", [{"role": "user", "content": "newest"}], turn_id="t3")
        assert [m["content"] for m in await store.get_history("s1")] == ["fresh", "newest"]
        assert store.turn_provenance("s1", "t1") is None
        assert store.turn_provenance("s1", "t2") is not None

    async def test_purge_expired_exact_boundary_counts_and_zero_ttl(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = 1000.0
        monkeypatch.setattr(time, "time", lambda: now)
        store = InMemorySessionStore(SessionConfig(ttl_seconds=100))

        # 5 messages in s1: 2 older (< cutoff), 1 at exact cutoff (purged because > cutoff), 2 newer
        now = 950.0
        await store.append_messages(
            "s1",
            [{"role": "user", "content": "old1"}, {"role": "user", "content": "old2"}],
            turn_id="t_old",
        )
        now = 1000.0
        await store.append_messages("s1", [{"role": "user", "content": "at_cut"}], turn_id="t_cut")
        now = 1001.0
        await store.append_messages(
            "s1",
            [{"role": "user", "content": "new1"}, {"role": "user", "content": "new2"}],
            turn_id="t_new",
        )

        # Purge using default config ttl=100 at now=1100 -> cutoff=1000
        # 5 entries - 2 kept == 3 removed (distinct from +, &, |, ^, //, <<, %, *, **, >>)
        now = 1100.0
        removed = await store.purge_expired()
        assert removed == 3
        assert [m["content"] for m in await store.get_history("s1")] == ["new1", "new2"]
        assert store.turn_provenance("s1", "t_old") is None
        assert store.turn_provenance("s1", "t_cut") is None
        assert store.turn_provenance("s1", "t_new") is not None

        # Second purge at same instant removes 0 (kills removed = 1 / -1)
        assert await store.purge_expired() == 0

        # Explicit ttl_seconds=0 must NOT fall back to config TTL (kills ttl_seconds is None)
        assert await store.purge_expired(ttl_seconds=0) == 2
        assert await store.get_history("s1") == []
        assert store.turn_provenance("s1", "t_new") is None

        # Append prunes already-expired entries in-place so a later purge_expired(0) only sees live ones
        now = 2000.0
        await store.append_messages("s2", [{"role": "user", "content": "stale"}], turn_id="ts1")
        now = 2200.0
        await store.append_messages("s2", [{"role": "user", "content": "fresh"}], turn_id="ts2")
        assert await store.purge_expired(ttl_seconds=0) == 1

    async def test_produced_runs_ordering_filtering_and_delete_session_turn_isolation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = 200.0
        monkeypatch.setattr(time, "time", lambda: now)
        store = InMemorySessionStore(SessionConfig(ttl_seconds=1000))

        # Insert sess-b runs out of timestamp order + duplicate + blank run_id + sibling sessions
        with bind_execution_context(run_id="run-2"):
            now = 200.0
            await store.append_messages("sess-b", [{"role": "user", "content": "b2"}], turn_id="t2")
        with bind_execution_context(run_id="run-1"):
            now = 100.0
            await store.append_messages("sess-b", [{"role": "user", "content": "b1"}], turn_id="t1")
            now = 250.0
            await store.append_messages(
                "sess-b", [{"role": "user", "content": "b1-dup"}], turn_id="t1b"
            )
        # Blank provenance on sess-b (must be skipped by produced_runs)
        now = 300.0
        await store.append_messages("sess-b", [{"role": "user", "content": "no-run"}], turn_id="t3")

        with bind_execution_context(run_id="run-a"):
            now = 150.0
            # turn_id == "sess-b" on sess-a catches key[0] -> key[1] / key[-1] in delete_session
            await store.append_messages(
                "sess-a", [{"role": "user", "content": "a1"}], turn_id="sess-b"
            )
        with bind_execution_context(run_id="run-c"):
            now = 160.0
            await store.append_messages("sess-c", [{"role": "user", "content": "c1"}], turn_id="tc")

        # Non-interned session_id kills == -> is / >= / <= / < / > / !=
        fresh_b = "".join(["sess-", "b"])
        assert await store.produced_runs(fresh_b) == ["run-1", "run-2"]

        prov = store.turn_provenance("sess-b", "t1")
        assert prov is not None
        assert prov.run_id == "run-1"
        assert store.turn_provenance("sess-b", "missing") is None

        # delete_session removes ONLY sess-b turns, leaving sess-a (with turn_id="sess-b") & sess-c
        await store.delete_session("".join(["sess-", "b"]))
        assert store.turn_provenance("sess-b", "t1") is None
        assert store.turn_provenance("sess-a", "sess-b") is not None
        assert store.turn_provenance("sess-c", "tc") is not None
