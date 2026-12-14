"""A cancelled receipt write still checks its connection back in (#2876).

``TaskQueue._write_record`` is fire-and-forget (ADR-018): the loop-teardown
sweep and the persistence drain both cancel writes. A write cancelled
mid-statement whose session close does not finish abandons the pooled
connection mid-query, and that abandonment is what the garbage collector
terminates — spawning asyncpg's ``Connection._cancel`` on the write's own
(now closed) loop, whose unstarted coroutine is the RuntimeWarning #2876
reports.

``SQLAlchemy``'s ``AsyncSession.__aexit__`` already shields its close task,
but a cancellation arriving while it awaits the shield leaves that close
task running unawaited for the next sweep to cancel mid-close. The pins
here hold the unwind itself to its contract, against a stub session (no
database, no garbage collection, no timing): ``close()`` must run to
completion even when the write is cancelled again while the close is in
flight, on cancellation and on failure alike.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest

from maistro.tasks.queue import _write_record


class _StubSession:
    """Session stand-in whose merge and close are gates the test controls."""

    def __init__(self) -> None:
        self.merge_started = asyncio.Event()
        self.release_merge = asyncio.Event()
        self.close_started = asyncio.Event()
        self.release_close = asyncio.Event()
        self.merge_error: BaseException | None = None
        self.closed = False

    async def merge(self, record: object) -> None:
        self.merge_started.set()
        await self.release_merge.wait()
        if self.merge_error is not None:
            raise self.merge_error

    async def commit(self) -> None:
        return None

    async def close(self) -> None:
        self.close_started.set()
        await self.release_close.wait()
        self.closed = True


class _StubSessionCM:
    """The ``async with factory()`` shape ``_write_record`` drives."""

    def __init__(self, session: _StubSession) -> None:
        self._session = session

    async def __aenter__(self) -> _StubSession:
        return self._session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> None:
        await self._session.close()


@pytest.mark.asyncio
async def test_a_recancelled_write_still_checks_its_connection_back_in() -> None:
    """Re-cancel during the unwind must not abandon the pooled connection."""
    session = _StubSession()

    def factory() -> _StubSessionCM:
        return _StubSessionCM(session)

    task = asyncio.create_task(_write_record(factory, {"id": "task-1"}))

    await session.merge_started.wait()
    task.cancel()  # the first cancel: a teardown sweep / drain cancellation
    await session.close_started.wait()  # the unwind began; close in flight
    task.cancel()  # the re-cancel: lands while the close task is awaited
    session.release_close.set()  # the close finishes
    with contextlib.suppress(asyncio.CancelledError):
        await task

    assert task.cancelled()
    assert session.closed, "the close ran to completion across the re-cancel"


@pytest.mark.asyncio
async def test_a_failed_write_checks_its_connection_back_in() -> None:
    """A non-cancellation failure must not skip the session unwind either."""
    session = _StubSession()
    session.merge_error = RuntimeError("statement failed")

    def factory() -> _StubSessionCM:
        return _StubSessionCM(session)

    task = asyncio.create_task(_write_record(factory, {"id": "task-2"}))
    await session.merge_started.wait()
    session.release_merge.set()
    await session.close_started.wait()
    session.release_close.set()
    await task

    assert session.closed
    assert not task.cancelled()


@pytest.mark.asyncio
async def test_a_successful_write_closes_its_session() -> None:
    """The happy path closes the session exactly once, as ``async with`` did."""
    session = _StubSession()

    def factory() -> _StubSessionCM:
        return _StubSessionCM(session)

    task = asyncio.create_task(_write_record(factory, {"id": "task-3"}))
    await session.merge_started.wait()
    session.release_merge.set()
    await session.close_started.wait()
    session.release_close.set()
    await asyncio.wait_for(task, timeout=5)

    assert session.closed
    assert not task.cancelled()
