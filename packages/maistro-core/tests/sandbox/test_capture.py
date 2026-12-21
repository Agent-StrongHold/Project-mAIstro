"""Bounded-capture edge contracts for `maistro.sandbox.capture` (#1197).

The sandbox backends drive `capture_process` through real workloads, which
exercises the overflow, timeout and cancellation arms. The arcs pinned here
are the ones a passing workload cannot reach on its own: the defensive
guards that keep a broken child (or a broken caller) from wedging the
executor, the exact-boundary retention semantics at the limit, and the
host-policy refusal of negative capture bounds.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import time
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from maistro.sandbox import capture as capture_mod
from maistro.sandbox.capture import (
    _READ_CHUNK_BYTES,
    _TERMINATION_WAIT_S,
    CapturedOutput,
    _cancel_capture_tasks,
    _close_transport,
    _collect_streams,
    _dispose_overflow,
    _race_termination,
    _read_stream,
    _reap_process,
    _StreamCapture,
    _terminate,
    capture_process,
)
from maistro.sandbox.protocol import SandboxConfig, output_capture_limits

_LIMIT = 16


class _StubProcess:
    """Just the asyncio-process surface the capture helpers touch."""

    def __init__(
        self,
        *,
        pid: int | None = None,
        transport: object | None = None,
        wait_hangs: bool = False,
    ) -> None:
        self.pid = pid
        self.stdout = None
        self.stderr = None
        self.kill_calls = 0
        if transport is not None:
            self._transport = transport
        self._hang = asyncio.Event() if wait_hangs else None

    def kill(self) -> None:
        self.kill_calls += 1

    async def wait(self) -> int:
        if self._hang is not None:
            await self._hang.wait()
        return 0


class _ClosingTransport:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _unused_group_pid() -> int:
    """A pid whose process group provably does not exist."""
    for candidate in range(2**22, 2**23):
        try:
            os.killpg(candidate, 0)
        except ProcessLookupError:
            return candidate
        except PermissionError:
            continue
    raise AssertionError("no free process group found")  # pragma: no cover


async def _feed(reader: asyncio.StreamReader, data: bytes) -> None:
    reader.feed_data(data)
    await asyncio.sleep(0)


async def _finished_capture() -> _StreamCapture:
    return _StreamCapture(b"out", False)


@pytest.mark.asyncio
async def test_read_stream_retains_the_exact_prefix_when_one_read_overshoots() -> None:
    reader = asyncio.StreamReader()
    overflow = asyncio.Event()
    task = asyncio.create_task(_read_stream(reader, _LIMIT, overflow))
    await _feed(reader, b"x" * (_LIMIT + 5))

    capture = await asyncio.wait_for(task, timeout=5)

    assert capture.data == b"x" * _LIMIT
    assert capture.truncated is True
    assert overflow.is_set()


@pytest.mark.asyncio
async def test_read_stream_detects_overflow_after_an_exact_fill() -> None:
    """A child that fills the bound exactly, then keeps writing, is truncated
    by the *next* read of one byte -- still never retaining more than the
    policy allows."""
    reader = asyncio.StreamReader()
    overflow = asyncio.Event()
    task = asyncio.create_task(_read_stream(reader, _LIMIT, overflow))
    await _feed(reader, b"x" * _LIMIT)
    assert not overflow.is_set()  # an exact fill is retention, not overflow
    await _feed(reader, b"!")

    capture = await asyncio.wait_for(task, timeout=5)

    assert capture.data == b"x" * _LIMIT
    assert capture.truncated is True
    assert overflow.is_set()


@pytest.mark.asyncio
async def test_read_stream_returns_everything_when_the_child_stays_under_the_bound() -> None:
    reader = asyncio.StreamReader()
    overflow = asyncio.Event()
    task = asyncio.create_task(_read_stream(reader, _LIMIT, overflow))
    await _feed(reader, b"short")
    reader.feed_eof()

    capture = await asyncio.wait_for(task, timeout=5)

    assert capture.data == b"short"
    assert capture.truncated is False
    assert not overflow.is_set()


@pytest.mark.asyncio
async def test_capture_process_requires_both_output_pipes() -> None:
    process = _StubProcess()  # stdout/stderr are None
    with pytest.raises(ValueError, match="requires stdout and stderr pipes"):
        await capture_process(process, timeout_s=1)


@pytest.mark.asyncio
async def test_close_transport_closes_when_present_and_tolerates_absence() -> None:
    with_transport = _StubProcess(transport=_ClosingTransport())
    _close_transport(with_transport)
    assert with_transport._transport.closed is True

    without_transport = _StubProcess()
    _close_transport(without_transport)


@pytest.mark.asyncio
async def test_terminate_skips_the_group_kill_for_a_pidless_process() -> None:
    process = _StubProcess(pid=None)
    await asyncio.wait_for(_terminate(process), timeout=5)
    assert process.kill_calls == 1


@pytest.mark.asyncio
async def test_terminate_bounds_the_reap_of_an_unkillable_process() -> None:
    """A child whose wait() never settles cannot hold termination open: the
    reap gets one bounded slice, then gives up."""
    process = _StubProcess(pid=_unused_group_pid(), wait_hangs=True)
    started = time.monotonic()
    await asyncio.wait_for(_terminate(process), timeout=10)
    elapsed = time.monotonic() - started
    assert process.kill_calls == 1
    assert elapsed >= 1.0  # the bounded reap ran its full slice
    assert elapsed < 10.0  # ...and returned instead of wedging


@pytest.mark.asyncio
async def test_collect_streams_bounds_a_pipe_held_by_a_detached_descendant() -> None:
    """After the group kill a descendant that escaped the group can keep a
    pipe write-end open. Collection is bounded: the finished stream is kept,
    the unfinished one degrades to an empty capture, and the executor
    regains control."""
    finished = asyncio.create_task(_finished_capture())
    held = asyncio.create_task(asyncio.Event().wait())

    started = time.monotonic()
    stdout, stderr = await asyncio.wait_for(_collect_streams(finished, held), timeout=10)
    elapsed = time.monotonic() - started

    assert stdout.data == b"out"
    assert stdout.truncated is False
    assert stderr.data == b""
    assert stderr.truncated is False
    assert held.cancelled()
    assert 1.0 <= elapsed < 10.0


def test_capture_limits_refuse_negative_requests() -> None:
    """Negative bounds are a caller bug, not a smaller policy: refuse them
    instead of silently producing a zero-or-negative retained allowance."""
    with pytest.raises(ValueError, match="cannot be negative"):
        output_capture_limits(-1, 0)
    with pytest.raises(ValueError, match="cannot be negative"):
        output_capture_limits(0, -1)
    with pytest.raises(ValueError, match="cannot be negative"):
        SandboxConfig(max_stdout_bytes=-1, max_stderr_bytes=-1)


async def _assert_capture_cancel_overflow_and_process(
    term_calls: list[object],
    orig_wait: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L182/L183/L185/L190/L192 _cancel_capture_tasks & _dispose_overflow cancel pending, skip done, absorb exceptions
    async def _boom() -> None:
        raise RuntimeError("boom")

    async def _forever() -> None:
        await asyncio.Event().wait()

    t_err = asyncio.create_task(_boom())
    await asyncio.gather(t_err, return_exceptions=True)
    t_pend = asyncio.create_task(_forever())
    done_cancel_flag = False
    orig_done_cancel = t_err.cancel

    def _forbid_cancel() -> bool:
        nonlocal done_cancel_flag
        done_cancel_flag = True
        return orig_done_cancel()

    monkeypatch.setattr(t_err, "cancel", _forbid_cancel)
    await _cancel_capture_tasks(t_err, t_pend)
    assert not done_cancel_flag and t_pend.cancelled()

    ov_err = asyncio.create_task(_boom())
    await asyncio.gather(ov_err, return_exceptions=True)
    ov_done_cancel = False

    def _forbid_ov_cancel() -> bool:
        nonlocal ov_done_cancel
        ov_done_cancel = True
        return False

    monkeypatch.setattr(ov_err, "cancel", _forbid_ov_cancel)
    await _dispose_overflow(ov_err)  # type: ignore[arg-type]
    assert not ov_done_cancel

    ov_pend = asyncio.create_task(_forever())
    await _dispose_overflow(ov_pend)  # type: ignore[arg-type]
    assert ov_pend.cancelled()

    # L209 capture_process refuses missing stdout OR missing stderr
    p_no_out = SimpleNamespace(stdout=None, stderr=asyncio.StreamReader())
    p_no_err = SimpleNamespace(stdout=asyncio.StreamReader(), stderr=None)
    with pytest.raises(ValueError, match="stdout and stderr pipes"):
        await capture_process(p_no_out, timeout_s=1.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="stdout and stderr pipes"):
        await capture_process(p_no_err, timeout_s=1.0)  # type: ignore[arg-type]

    # L232 capture_process cancellation catches CancelledError, terminates, and re-raises
    monkeypatch.setattr(capture_mod.asyncio, "wait", orig_wait)
    p_cancel = _StubProcess()
    p_cancel.stdout = asyncio.StreamReader()  # type: ignore[attr-defined]
    p_cancel.stderr = asyncio.StreamReader()  # type: ignore[attr-defined]
    prev_terms = len(term_calls)
    cap_task = asyncio.create_task(capture_process(p_cancel, timeout_s=10.0))  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    cap_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cap_task
    assert len(term_calls) == prev_terms + 1

    # L246 output_limit_exceeded derives from stdout_capture.truncated OR stderr_capture.truncated
    async def _no_race(*a: object, **k: object) -> tuple[bool, bool]:
        return False, False

    async def _no_reap(*a: object, **k: object) -> tuple[bool, bool]:
        return False, False

    monkeypatch.setattr(capture_mod, "_race_termination", _no_race)
    monkeypatch.setattr(capture_mod, "_reap_process", _no_reap)

    for s_tr, e_tr in ((True, False), (False, True)):

        async def _fake_collect(
            _o: object, _e: object, _s: bool = s_tr, _er: bool = e_tr
        ) -> tuple[_StreamCapture, _StreamCapture]:
            return _StreamCapture(b"a", _s), _StreamCapture(b"b", _er)

        monkeypatch.setattr(capture_mod, "_collect_streams", _fake_collect)
        p_tr = _StubProcess()
        p_tr.stdout = asyncio.StreamReader()  # type: ignore[attr-defined]
        p_tr.stderr = asyncio.StreamReader()  # type: ignore[attr-defined]
        p_tr.stdout.feed_eof()  # type: ignore[attr-defined]
        p_tr.stderr.feed_eof()  # type: ignore[attr-defined]
        out_tr = await capture_process(p_tr, timeout_s=5.0)  # type: ignore[arg-type]
        assert out_tr.output_limit_exceeded is True


async def _assert_capture_reap_and_process_contracts(
    proc: _StubProcess,
    term_calls: list[object],
    orig_wait: object,
    orig_wait_for: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L167/L171/L174/L175 _reap_process exact remaining=max(timeout_s - (now - started), 0)
    reap_timeouts: list[float | None] = []
    reap_raise = {"on": False}

    async def _spy_reap_wait_for(coro: object, *, timeout: float | None = None) -> object:
        reap_timeouts.append(timeout)
        if hasattr(coro, "close"):
            coro.close()  # type: ignore[union-attr]
        if reap_raise["on"]:
            raise TimeoutError()
        return 0

    monkeypatch.setattr(capture_mod.asyncio, "wait_for", _spy_reap_wait_for)
    # timed_out=True alone OR output_limit_exceeded=True alone uses _TERMINATION_WAIT_S
    await _reap_process(
        proc,
        started=0.0,
        timeout_s=12.0,
        timed_out=True,
        output_limit_exceeded=False,  # type: ignore[arg-type]
    )
    assert reap_timeouts[-1] == _TERMINATION_WAIT_S
    await _reap_process(
        proc,
        started=0.0,
        timeout_s=12.0,
        timed_out=False,
        output_limit_exceeded=True,  # type: ignore[arg-type]
    )
    assert reap_timeouts[-1] == _TERMINATION_WAIT_S

    # Normal path: timeout_s=12.0, started=3.0, now=6.0 -> remaining == 9.0 (distinct from ALL 22 binop mutants!)
    loop = asyncio.get_running_loop()
    orig_loop_time = loop.time
    clock_now = {"t": 6.0}
    monkeypatch.setattr(loop, "time", lambda: clock_now["t"])
    r_to, r_ole = await _reap_process(
        proc,
        started=3.0,
        timeout_s=12.0,
        timed_out=False,
        output_limit_exceeded=False,  # type: ignore[arg-type]
    )
    assert reap_timeouts[-1] == pytest.approx(9.0)
    assert (r_to, r_ole) == (False, False)

    # Elapsed > timeout_s -> remaining clamped to exact 0
    clock_now["t"] = 20.0
    await _reap_process(
        proc,
        started=3.0,
        timeout_s=12.0,
        timed_out=False,
        output_limit_exceeded=False,  # type: ignore[arg-type]
    )
    assert reap_timeouts[-1] == 0

    # TimeoutError during wait -> timed_out=True and _terminate called
    reap_raise["on"] = True
    prev_terms = len(term_calls)
    r_to2, _ = await _reap_process(
        proc,
        started=3.0,
        timeout_s=12.0,
        timed_out=False,
        output_limit_exceeded=False,  # type: ignore[arg-type]
    )
    assert r_to2 is True and len(term_calls) == prev_terms + 1
    monkeypatch.setattr(loop, "time", orig_loop_time)
    monkeypatch.setattr(capture_mod.asyncio, "wait_for", orig_wait_for)
    await _assert_capture_cancel_overflow_and_process(term_calls, orig_wait, monkeypatch)


class _FakeCollectTask:
    def __init__(self, *, done_flag: bool, counts: dict[str, int]) -> None:
        self._done = done_flag
        self._counts = counts

    def done(self) -> bool:
        return self._done

    def cancelled(self) -> bool:
        return not self._done

    def exception(self) -> BaseException | None:
        return None

    def result(self) -> _StreamCapture:
        return _StreamCapture(b"ok", False)

    def cancel(self) -> bool:
        key = "done" if self._done else "pend"
        self._counts[key] += 1
        return True


async def _assert_capture_collect_streams(
    orig_wait_for: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L109/L110 _collect_streams cancels ONLY non-done task on TimeoutError
    counts = {"done": 0, "pend": 0}
    orig_gather = asyncio.gather

    async def _timeout_wait_for(coro: object, *, timeout: float | None = None) -> object:
        if hasattr(coro, "close"):
            coro.close()  # type: ignore[union-attr]
        raise TimeoutError()

    async def _noop_gather(*args: object, return_exceptions: bool = False) -> list[object]:
        return []

    monkeypatch.setattr(capture_mod.asyncio, "wait_for", _timeout_wait_for)
    monkeypatch.setattr(capture_mod.asyncio, "gather", _noop_gather)
    c_out, c_err = await _collect_streams(
        _FakeCollectTask(done_flag=True, counts=counts),  # type: ignore[arg-type]
        _FakeCollectTask(done_flag=False, counts=counts),  # type: ignore[arg-type]
    )
    assert counts["done"] == 0 and counts["pend"] == 1
    assert c_out.data == b"ok" and c_err.data == b""
    monkeypatch.setattr(capture_mod.asyncio, "wait_for", orig_wait_for)
    monkeypatch.setattr(capture_mod.asyncio, "gather", orig_gather)


@pytest.mark.asyncio
async def test_capture_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L20/L23 constants + L26/L37/L40/L43 frozen dataclasses & truncated property
    assert _READ_CHUNK_BYTES == 65536
    assert _TERMINATION_WAIT_S == 1.0

    co_out = CapturedOutput(b"", b"", True, False, False, False)
    assert co_out.truncated is True
    co_err = CapturedOutput(b"", b"", False, True, False, False)
    assert co_err.truncated is True
    co_none = CapturedOutput(b"", b"", False, False, False, False)
    assert co_none.truncated is False
    with pytest.raises(FrozenInstanceError):
        co_out.timed_out = True  # type: ignore[misc]

    sc = _StreamCapture(b"x", False)
    with pytest.raises(FrozenInstanceError):
        sc.truncated = True  # type: ignore[misc]

    # L130/L155/L197 keyword-only parameter enforcement
    assert (
        inspect.signature(_race_termination).parameters["timeout_s"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(_reap_process).parameters["started"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(capture_process).parameters["timeout_s"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # L57/L60/L64 _read_stream exact remaining = limit - len(retained) and read(min(..., remaining + 1))
    # limit=5, first read returns 2 bytes -> remaining=3 (5-2=3 vs 5^2=7, 5>>2=1); read arg=4 (3+1=4 vs 3+2=5, 3|1=3, 3^1=2)
    read_sizes: list[int] = []
    chunks = iter([b"aa", b"bbb", b""])

    class _SpyReader:
        async def read(self, n: int) -> bytes:
            read_sizes.append(n)
            return next(chunks)

    ev = asyncio.Event()
    cap5 = await _read_stream(_SpyReader(), 5, ev)  # type: ignore[arg-type]
    assert read_sizes[:2] == [6, 4]
    assert cap5.data == b"aabbb" and cap5.truncated is False

    # limit=1, chunk=b"xy" -> remaining=1 > 0 retains b"x" (kills remaining > 1)
    chunks1 = iter([b"xy"])

    class _SpyReader1:
        async def read(self, n: int) -> bytes:
            return next(chunks1)

    ev1 = asyncio.Event()
    cap1 = await _read_stream(_SpyReader1(), 1, ev1)  # type: ignore[arg-type]
    assert cap1.data == b"x" and cap1.truncated is True and ev1.is_set()

    orig_wait_for = asyncio.wait_for
    await _assert_capture_collect_streams(orig_wait_for, monkeypatch)

    # L143/L147/L148 _race_termination: timeout=max(timeout_s, 0), timed_out vs output_limit_exceeded, _terminate calls
    term_calls: list[object] = []

    async def _rec_term(proc: object) -> None:
        term_calls.append(proc)

    monkeypatch.setattr(capture_mod, "_terminate", _rec_term)

    wait_timeouts: list[float | None] = []
    race_done: set[object] = set()

    async def _fake_wait(
        aws: object, *, timeout: float | None = None, return_when: object = None
    ) -> tuple[set[object], set[object]]:
        wait_timeouts.append(timeout)
        return set(race_done), set()

    orig_wait = asyncio.wait
    monkeypatch.setattr(capture_mod.asyncio, "wait", _fake_wait)
    proc = _StubProcess()
    s_tok, o_tok = object(), object()

    # Negative timeout_s clamped to exact 0 (kills max(..., 1) and max(..., -1)); neither done -> timed_out=True
    race_done = set()
    to, ole = await _race_termination(proc, s_tok, o_tok, timeout_s=-5.0)  # type: ignore[arg-type]
    assert wait_timeouts[-1] == 0
    assert (to, ole) == (True, False)
    assert len(term_calls) == 1

    # Both done -> overflow wins: timed_out=False, output_limit_exceeded=True, terminates
    race_done = {s_tok, o_tok}
    to, ole = await _race_termination(proc, s_tok, o_tok, timeout_s=5.0)  # type: ignore[arg-type]
    assert (to, ole) == (False, True)
    assert len(term_calls) == 2

    # Only streams_done -> timed_out=False, output_limit_exceeded=False, does NOT terminate
    race_done = {s_tok}
    to, ole = await _race_termination(proc, s_tok, o_tok, timeout_s=5.0)  # type: ignore[arg-type]
    assert (to, ole) == (False, False)
    assert len(term_calls) == 2
    await _assert_capture_reap_and_process_contracts(
        proc, term_calls, orig_wait, orig_wait_for, monkeypatch
    )
