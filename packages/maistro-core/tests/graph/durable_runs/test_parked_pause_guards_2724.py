"""#2724 AC1: the parked-frontier predicates fail safe on unreadable pause rows.

The progressing-park contract (#2724 AC1) re-derives "who is still parked" from
durable graph-state metadata (``pauses``) instead of trusting in-flight objects,
so the walk survives process loss — and so the predicates run against data a
recovered row can carry in any shape: a legacy row written before the entry
contract existed, a hand-edited row, or a partially written row. The guard
lines CI could not execute (Coverage gate run 48647160516 at ``6ecaf21140``:
``executor.py`` changed lines 551, 560, 563, 564, 577, 627) are exactly those
unreachable-from-happy-path shapes, and each guard promises a specific fail-safe
answer rather than merely "no crash":

- a pause entry that is not a mapping, a non-string ``resume_at``, an
  unparseable timestamp, and a naive timestamp are **not wakeable** — the
  member parks forever instead of being re-dispatched on garbage evidence;
- ``pauses`` metadata that is not a mapping contributes **no wakeup** and
  marks **no member timer-due** — an unreadable ledger is never read as an
  elapsed poll, because a poll re-entry re-runs the node body.

These tests pin both halves. The end-to-end legs drive a real park through
``run_durable_graph``, corrupt one persisted pause entry behind it, and resume
after the original wakeup: the Run must re-park WAITING — not complete, which
would mean the walker forgot a person-owed pause, and not fail, which would
mean one corrupt row downed the whole Run — without re-entering the parked
node's body, and the corrupt row itself must survive unconsumed. The
direct-seam legs exercise the two guards that no in-repo caller can reach
(``_parked_wakeup_at``/``_timer_due_pause`` with unreadable ``pauses``:
``_parked_frontier_members`` already returned empty on the same metadata, so
both functions are entered only by a caller holding parked members from other
evidence), using the same canonical ``durable_record`` fixture shape as the
neighbouring mutant-sensitivity suites.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    RunStatus,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.executor import (
    _parked_wakeup_at,
    _timer_due_pause,
)
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HARNESS,
    now_utc,
    pause_until,
    resumed_pause,
)

from .._canonical_helpers import durable_record, graph_from_dag

_POLL_ID = "poll"


class _In(BaseModel):
    pass


class _Out(BaseModel):
    text: str = "polled"


class _TimedPoll(BaseNode[_In, _Out]):
    """Parks WAITING on a timer-resumable pause with a future wakeup."""

    kind: ClassVar[str] = "test.park_guards.timed_poll"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    def __init__(self) -> None:
        self.calls = 0
        self.wakeup_at = now_utc()

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        self.calls += 1
        if resumed_pause(ctx):
            return _Out(text="polled")
        self.wakeup_at = now_utc() + timedelta(seconds=60)
        pause_until(
            PAUSE_AWAITING_HARNESS,
            resume_at=self.wakeup_at,
            metadata={"poll": "timed"},
        )


def _dag() -> dict[str, object]:
    return {
        "id": "park-guards-poll",
        "entry_node": _POLL_ID,
        "nodes": [{"id": _POLL_ID, "kind": _TimedPoll.kind}],
        "edges": [],
    }


async def _parked_poll_record(
    store: InMemoryDurableRunStore,
) -> tuple[str, _TimedPoll, datetime]:
    """Run the one-poll graph to its park and return (run_id, node, wakeup)."""
    poll = _TimedPoll()
    nodes: dict[str, BaseNode[_In, _Out]] = {_POLL_ID: poll}
    record = await run_durable_graph(
        graph_from_dag(_dag(), project_id="test-project"),
        store=store,
        node_resolver=lambda node_id, _graph: nodes[node_id],
        actor_principal_id="test-actor",
    )
    assert record.run.status is RunStatus.WAITING
    assert record.graph_state.active_node_ids == (_POLL_ID,)
    assert poll.calls == 1
    return record.run_id, poll, poll.wakeup_at


async def _corrupt_pause_entry(store: InMemoryDurableRunStore, run_id: str, entry: object) -> None:
    """Overwrite the persisted pause entry for the poll member with `entry`.

    Goes through the store's own optimistic-concurrency update so the corrupted
    row is exactly what the next walk loads — the shape a recovered legacy or
    partially written row can carry.
    """
    record = await store.get(run_id)
    assert record is not None
    # GraphExecutionState is frozen and its metadata a read-only mapping; the
    # persisted-shape mutation is a new state, not an in-place edit.
    state = record.graph_state.model_copy(
        update={"metadata": {**record.graph_state.metadata, "pauses": {_POLL_ID: entry}}}
    )
    updated = record.model_copy(update={"graph_state": state, "version": record.version + 1})
    await store.update(updated)


async def _resume_after_wakeup(
    store: InMemoryDurableRunStore, run_id: str, poll: _TimedPoll, wakeup_at: datetime
) -> object:
    return await resume_durable_graph(
        run_id,
        store=store,
        node_resolver=lambda node_id, _graph: {_POLL_ID: poll}[node_id],
        now=wakeup_at + timedelta(seconds=1),
    )


_CORRUPT_ENTRIES = (
    pytest.param("a legacy row's string body", id="entry-not-a-mapping"),
    pytest.param(
        {
            "kind": "wait",
            "metadata": {"paused_reason": PAUSE_AWAITING_HARNESS},
            "resume_at": 12345,
        },
        id="resume-at-not-a-string",
    ),
    pytest.param(
        {
            "kind": "wait",
            "metadata": {"paused_reason": PAUSE_AWAITING_HARNESS},
            "resume_at": "not a timestamp",
        },
        id="resume-at-unparseable",
    ),
    pytest.param(
        {
            "kind": "wait",
            "metadata": {"paused_reason": PAUSE_AWAITING_HARNESS},
            "resume_at": "2026-12-10T12:00:00",
        },
        id="resume-at-naive",
    ),
)


@pytest.mark.parametrize(("entry",), _CORRUPT_ENTRIES)
@pytest.mark.asyncio
async def test_resume_parks_fail_safe_on_an_unreadable_pause_entry(entry: object) -> None:
    """A corrupt pause row parks the Run forever; it never re-dispatches the poll.

    Every unreadable shape must answer "not wakeable" (the docstring's "parks
    forever"), so the resume after the original wakeup re-parks WAITING with no
    wakeup, never re-enters the node body, keeps the member parked on the
    corrupt row, and consumes nothing. Completion would mean the walker forgot
    a pause; a raised error would mean one corrupt row downed the Run.
    """
    store = InMemoryDurableRunStore()
    run_id, poll, wakeup_at = await _parked_poll_record(store)
    await _corrupt_pause_entry(store, run_id, entry)

    resumed = await _resume_after_wakeup(store, run_id, poll, wakeup_at)

    assert resumed.run.status is RunStatus.WAITING
    assert poll.calls == 1, "a corrupt pause row must never re-dispatch the parked node"
    assert resumed.resume_at is None
    assert resumed.graph_state.active_node_ids == (_POLL_ID,)
    assert resumed.graph_state.metadata["pauses"] == {_POLL_ID: entry}
    commit = resumed.traversal_commits[-1]
    assert commit.resulting_frontier == (_POLL_ID,)


@pytest.mark.asyncio
async def test_reparked_wakeup_is_none_while_the_corrupt_row_parks() -> None:
    """The re-park derives no wakeup from an entry it cannot read."""
    store = InMemoryDurableRunStore()
    run_id, poll, wakeup_at = await _parked_poll_record(store)
    await _corrupt_pause_entry(store, run_id, "a legacy row's string body")

    resumed = await _resume_after_wakeup(store, run_id, poll, wakeup_at)

    assert resumed.resume_at is None
    assert resumed.run.status is RunStatus.WAITING


def _probe_record(pauses: object) -> object:
    """A canonical parked record whose ``pauses`` metadata is `pauses`."""
    record = durable_record(
        {
            "id": "park-guards-seam",
            "entry_node": _POLL_ID,
            "nodes": [{"id": _POLL_ID, "kind": "trust.wait"}],
            "edges": [],
        },
        run_id="park-guards-seam-run",
        active_node_id=_POLL_ID,
    )
    if pauses is None:
        metadata = {k: v for k, v in record.graph_state.metadata.items() if k != "pauses"}
    else:
        metadata = {**record.graph_state.metadata, "pauses": pauses}
    state = record.graph_state.model_copy(update={"metadata": metadata})
    return record.model_copy(update={"graph_state": state})


def test_parked_wakeup_is_none_when_pause_metadata_is_unreadable() -> None:
    """``_parked_wakeup_at`` answers None, never a crash, on unreadable pauses.

    No in-repo caller reaches this shape (``_parked_frontier_members`` returned
    empty on the same metadata), so the guard is pinned at the direct seam the
    predicate module owns.
    """
    for pauses in ({}, [_POLL_ID], _POLL_ID, None):
        assert _parked_wakeup_at(_probe_record(pauses), (_POLL_ID,)) is None


def test_timer_due_pause_is_false_when_pause_metadata_is_unreadable() -> None:
    """``_timer_due_pause`` answers False — an unreadable ledger is not a due poll.

    A poll re-entry re-runs the node body, so treating an unreadable pauses
    ledger as an elapsed poll would repeat effects on garbage evidence.
    """
    moment = datetime.now(UTC)
    for pauses in ({}, [_POLL_ID], _POLL_ID, None):
        assert _timer_due_pause(_probe_record(pauses), _POLL_ID, moment) is False
