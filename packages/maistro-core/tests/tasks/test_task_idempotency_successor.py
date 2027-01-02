"""A stale claimant cannot adopt a successor's admission (#3349)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite
import pytest

from maistro.tasks.idempotency import (
    DEFAULT_REPLAY_WINDOW,
    PENDING_LEASE,
    AdmissionRecord,
    Claimed,
    SqliteTaskIdempotencyStore,
    admission_scope_key,
)
from maistro.tasks.queue import TaskQueue, _reread_refused

_NOW = datetime(2026, 9, 9, 12, 0, 0, tzinfo=UTC)
_EXPIRED = _NOW + DEFAULT_REPLAY_WINDOW + timedelta(seconds=1)


def _scope(key: str) -> str:
    return admission_scope_key(principal="u", workspace_id="w", action="tasks.submit", key=key)


def _record(**kw: object) -> AdmissionRecord:
    base = {
        "claim_token": "own",
        "fingerprint": "fp",
        "request": "{}",
        "task_id": "t-successor",
        "run_id": "r-successor",
        "completed_at_us": 1,
        "created_at_us": 1,
        "expires_at_us": 2,
        "lease_expires_at_us": 2,
    }
    base.update(kw)
    return AdmissionRecord(**base)  # type: ignore[arg-type]


def test_reread_refuses_a_successors_admitted_row() -> None:
    successor = _record(claim_token="successor")
    assert successor.admitted
    assert _reread_refused(successor, "own", atomic=None) is True
    assert _reread_refused(successor, "own", atomic=(object(), object())) is True  # type: ignore[arg-type]
    assert _reread_refused(_record(claim_token="own"), "own", atomic=None) is False


@pytest.mark.asyncio
async def test_takeover_does_not_replace_a_successors_new_fingerprint(tmp_path: Path) -> None:
    conn = await aiosqlite.connect(tmp_path / "idempotency.db")
    store = SqliteTaskIdempotencyStore(conn)
    await store.ensure_schema()
    scope = _scope("race")
    first = await store.claim(scope, fingerprint="fp-old", request="{}", now=_NOW)
    assert isinstance(first, Claimed)
    observed = await store.get(scope)
    assert observed is not None
    successor = await store.claim(scope, fingerprint="fp-new", request='{"n":1}', now=_EXPIRED)
    assert isinstance(successor, Claimed)
    # The successor's lease has lapsed, and its replay window is still open.
    # A stale takeover classified against the previous generation must not
    # become the owner of the successor's row.
    late = _EXPIRED + PENDING_LEASE + timedelta(seconds=1)
    stale = AdmissionRecord(
        claim_token="stale-token",
        fingerprint="fp-old",
        request="{}",
        task_id=None,
        run_id=None,
        completed_at_us=0,
        created_at_us=int(late.timestamp() * 1_000_000),
        expires_at_us=int((late + DEFAULT_REPLAY_WINDOW).timestamp() * 1_000_000),
        lease_expires_at_us=int((late + PENDING_LEASE).timestamp() * 1_000_000),
    )
    took = await store._take_over(
        scope, stale, int(late.timestamp() * 1_000_000), expected=observed
    )
    row = await store.get(scope)
    await conn.close()
    assert took is False
    assert row is not None
    assert row.claim_token == successor.token
    assert row.fingerprint == "fp-new"


@pytest.mark.asyncio
async def test_shared_cancel_refuses_when_the_admitter_cannot_cancel_a_run() -> None:
    class _NoCancel:
        async def lookup_run(self, run_id: str) -> None:
            return None

    queue = TaskQueue(admitter=_NoCancel())  # type: ignore[arg-type]
    receipt = type("Receipt", (), {"status": "queued", "run_id": "run-1"})()

    async def _shared(task_id: str, user_id: str | None = None) -> object:
        return receipt

    queue.get = lambda task_id, user_id=None: None  # type: ignore[method-assign]
    queue._shared_receipt = _shared  # type: ignore[method-assign]
    assert await queue.cancel_shared("task-1") is False
