"""Deferred post-turn work is bounded on the way in and drained on the way out.

An agent turn returns its response and leaves the outcome write, the learning
feedback and the RCA/extraction to a background task. Two things followed from
that being unbounded:

* admission -- the task limit only logged a warning and still created the task,
  so a slow extraction provider under sustained traffic grew memory without
  bound (each queued coroutine retains its turn's result, tool history, input
  and trace);
* shutdown -- nothing waited for those tasks, so a stop right after a response
  could lose the write or run it against storage already released.

These pin the contract that replaces both: the limit bounds the number of live
tasks by applying backpressure to the finishing turn (never by dropping a
durable write), nested post-turn work cannot deadlock the limit, and the drain
is bounded, logs instead of raising, and is safe to repeat.

The scheduler is process-global, so every test runs against a clean one and
shrinks the limit and the wait it is exercising.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

import maistro.agents.base as base
from maistro.agents.base import Agent, drain_background_tasks
from maistro.types.agent import AgentIdentity, ReasoningResult

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


@pytest.fixture(autouse=True)
def _clean_scheduler(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fresh semaphore and task set per test.

    The module's semaphore binds to the first loop that contends for it, and
    pytest gives each test its own loop, so a shared one would couple tests.
    Whatever a test leaves running is cancelled when its loop closes.
    """
    monkeypatch.setattr(base, "_POST_TURN_SEMAPHORE", asyncio.Semaphore(8))
    base._BACKGROUND_TASKS.clear()
    yield
    base._BACKGROUND_TASKS.clear()


def _live() -> list[asyncio.Task[None]]:
    return [task for task in base._BACKGROUND_TASKS if not task.done()]


async def _settle() -> None:
    """Let every ready callback and task step run."""
    for _ in range(5):
        await asyncio.sleep(0)


def _blocked_job(gate: asyncio.Event, ran: list[str], name: str) -> Callable[[], Awaitable[None]]:
    async def job() -> None:
        await gate.wait()
        ran.append(name)

    return job


# --- admission ----------------------------------------------------------------


class _Verdict:
    clean = True
    flags: tuple[str, ...] = ()


class _Warden:
    async def scan(self, text: str, _surface: str) -> _Verdict:
        del text
        return _Verdict()


class _ContextBuilder:
    async def build(
        self, messages: list[dict[str, Any]], _identity: Any, **_kwargs: Any
    ) -> tuple[list[dict[str, Any]], list[int]]:
        return messages, []


class _PromptManager:
    async def get(self, _name: str) -> str:
        return ""


class _Strategy:
    async def reason(self, *_args: Any, **_kwargs: Any) -> ReasoningResult:
        return ReasoningResult(response="done", input_tokens=1, output_tokens=1)


class _Auth:
    user_id = "u1"
    org_id = "org-1"
    team_id = "team-1"


class _GatedOutcomeStore:
    """An outcome store whose writes all wait on one gate: the slow provider."""

    def __init__(self, gate: asyncio.Event) -> None:
        self.gate = gate
        self.recorded: list[str] = []
        self.max_live_tasks = 0

    async def record(self, outcome: Any) -> None:
        self.max_live_tasks = max(self.max_live_tasks, len(_live()))
        await self.gate.wait()
        self.recorded.append(outcome.session_id)


def _agent(outcomes: _GatedOutcomeStore) -> Agent:
    return Agent(
        identity=AgentIdentity(name="tester", model="test-model"),
        strategy=_Strategy(),
        llm=object(),
        context_builder=_ContextBuilder(),
        prompt_manager=_PromptManager(),
        warden=_Warden(),
        outcome_store=outcomes,
    )


async def test_a_burst_of_blocked_turns_never_holds_more_than_the_limit_of_live_tasks() -> None:
    """300 turns whose outcome writes are all stuck: 256 are admitted, 44 wait, none are lost."""
    burst = 300
    limit = base._POST_TURN_TASK_LIMIT
    assert limit == 256
    gate = asyncio.Event()
    outcomes = _GatedOutcomeStore(gate)
    agent = _agent(outcomes)

    turns = [
        asyncio.create_task(
            agent.handle(
                messages=[{"role": "user", "content": "hi"}],
                auth=_Auth(),
                session_id=f"s{i}",
            )
        )
        for i in range(burst)
    ]
    for _ in range(50):
        await _settle()
        if len(_live()) >= limit:
            break

    # The bound: never more live tasks than the limit, and the turns past it are
    # held at the door (backpressure) rather than queued behind it.
    assert len(_live()) == limit
    assert sum(1 for turn in turns if not turn.done()) == burst - limit

    gate.set()
    await asyncio.wait_for(asyncio.gather(*turns), timeout=30)
    await drain_background_tasks()

    assert outcomes.max_live_tasks <= limit
    assert sorted(outcomes.recorded) == sorted(f"s{i}" for i in range(burst)), (
        "an outcome write was dropped or duplicated under backpressure"
    )


async def test_a_full_scheduler_runs_the_work_inline_instead_of_dropping_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 2)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 0.05)
    gate = asyncio.Event()
    ran: list[str] = []
    for name in ("a", "b"):
        await base._schedule_post_turn(_blocked_job(gate, ran, name)())
    assert len(_live()) == 2

    async def third() -> None:
        ran.append("third")

    with caplog.at_level(logging.WARNING, logger="maistro.agent"):
        await base._schedule_post_turn(third())

    # Done before the turn was allowed to return, and still no more than the
    # limit of live tasks: the turn paid for its own work.
    assert ran == ["third"]
    assert len(_live()) == 2
    assert any("post_turn_task_limit_reached" in r.getMessage() for r in caplog.records)

    gate.set()
    await drain_background_tasks()
    assert sorted(ran) == ["a", "b", "third"]


async def test_a_waiting_turn_is_admitted_as_soon_as_a_slot_frees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 1)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 30.0)
    first_gate = asyncio.Event()
    ran: list[str] = []
    await base._schedule_post_turn(_blocked_job(first_gate, ran, "first")())

    runner_task: list[asyncio.Task[Any] | None] = []

    async def second() -> None:
        runner_task.append(asyncio.current_task())
        ran.append("second")

    caller = asyncio.create_task(base._schedule_post_turn(second()))
    await _settle()
    assert not caller.done(), "the turn must wait while the scheduler is full"

    first_gate.set()
    await asyncio.wait_for(caller, timeout=5)
    await drain_background_tasks()

    assert ran == ["first", "second"]
    assert runner_task[0] is not caller, "a freed slot should defer the work, not run it inline"


async def test_a_turn_cancelled_while_it_waits_still_hands_its_work_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 1)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 30.0)
    gate = asyncio.Event()
    ran: list[str] = []
    await base._schedule_post_turn(_blocked_job(gate, ran, "first")())

    async def second() -> None:
        ran.append("second")

    caller = asyncio.create_task(base._schedule_post_turn(second()))
    await _settle()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller

    gate.set()
    await drain_background_tasks()
    assert sorted(ran) == ["first", "second"], "cancelling the turn lost its durable write"


async def test_a_turn_cancelled_while_it_pays_for_its_own_work_does_not_lose_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduler stayed full, so the turn runs its own write; cancelling it then lets the write land."""
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 1)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 0.01)
    gate = asyncio.Event()
    ran: list[str] = []
    await base._schedule_post_turn(_blocked_job(gate, ran, "first")())

    started = asyncio.Event()
    write_gate = asyncio.Event()

    async def second() -> None:
        started.set()
        await write_gate.wait()
        ran.append("second")

    caller = asyncio.create_task(base._schedule_post_turn(second()))
    await asyncio.wait_for(started.wait(), timeout=5)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller

    write_gate.set()
    gate.set()
    await asyncio.wait_for(drain_background_tasks(timeout=None), timeout=5)
    assert sorted(ran) == ["first", "second"], (
        "cancelling the turn lost the write it was paying for"
    )


async def test_post_turn_work_that_schedules_post_turn_work_does_not_deadlock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one slot is held by the work that is waiting for a slot -- unless it runs inline."""
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 1)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 30.0)
    ran_in: dict[str, asyncio.Task[Any] | None] = {}

    async def inner() -> None:
        ran_in["inner"] = asyncio.current_task()

    async def outer() -> None:
        ran_in["outer"] = asyncio.current_task()
        await base._schedule_post_turn(inner())

    await base._schedule_post_turn(outer())
    await asyncio.wait_for(drain_background_tasks(timeout=None), timeout=5)

    assert ran_in["inner"] is not None
    assert ran_in["inner"] is ran_in["outer"], "nested work should run inline in its parent"


async def test_inline_post_turn_work_that_fails_does_not_fail_the_turn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 1)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 0.01)
    gate = asyncio.Event()
    await base._schedule_post_turn(_blocked_job(gate, [], "first")())

    async def failing() -> None:
        raise RuntimeError("extraction provider down")

    with caplog.at_level(logging.ERROR, logger="maistro.agent"):
        await base._schedule_post_turn(failing())

    assert any("post_turn_inline_failed" in r.getMessage() for r in caplog.records)
    gate.set()
    await drain_background_tasks()


async def test_tasks_stranded_on_a_closed_loop_do_not_consume_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "_POST_TURN_TASK_LIMIT", 1)
    monkeypatch.setattr(base, "_POST_TURN_ADMISSION_WAIT_S", 30.0)
    dead_loop = asyncio.new_event_loop()
    dead_loop.close()

    class _Stranded:
        def done(self) -> bool:
            return False

        def get_loop(self) -> asyncio.AbstractEventLoop:
            return dead_loop

    stranded: Any = _Stranded()
    base._BACKGROUND_TASKS.add(stranded)
    ran: list[str] = []

    async def job() -> None:
        ran.append("job")

    await asyncio.wait_for(base._schedule_post_turn(job()), timeout=5)
    await drain_background_tasks()

    assert ran == ["job"]
    assert stranded not in base._BACKGROUND_TASKS


# --- drain --------------------------------------------------------------------


async def test_drain_waits_for_in_flight_work() -> None:
    done: list[str] = []

    async def slow() -> None:
        await asyncio.sleep(0.05)
        done.append("slow")

    await base._schedule_post_turn(slow())
    assert done == []
    await drain_background_tasks()
    assert done == ["slow"]


async def test_drain_is_bounded_and_logs_instead_of_raising(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Work still running at the bound is cancelled, so it cannot touch released storage."""
    events: list[str] = []

    async def stuck() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append("cancelled")
            raise

    await base._schedule_post_turn(stuck())
    await _settle()

    with caplog.at_level(logging.WARNING, logger="maistro.agent"):
        await asyncio.wait_for(drain_background_tasks(timeout=0.05), timeout=5)

    assert events == ["cancelled"]
    assert any("post_turn_drain_timeout" in r.getMessage() for r in caplog.records)
    assert _live() == []


async def test_drain_twice_is_harmless(caplog: pytest.LogCaptureFixture) -> None:
    done: list[str] = []

    async def job() -> None:
        done.append("job")

    await base._schedule_post_turn(job())
    await drain_background_tasks()
    with caplog.at_level(logging.WARNING, logger="maistro.agent"):
        await drain_background_tasks()
        await drain_background_tasks(timeout=0.0)

    assert done == ["job"]
    assert not caplog.records


async def test_drain_also_waits_for_work_scheduled_while_it_waits() -> None:
    first_gate, second_gate = asyncio.Event(), asyncio.Event()
    ran: list[str] = []
    await base._schedule_post_turn(_blocked_job(first_gate, ran, "first")())

    drain = asyncio.create_task(drain_background_tasks())
    await _settle()
    await base._schedule_post_turn(_blocked_job(second_gate, ran, "second")())
    first_gate.set()
    await _settle()
    assert not drain.done(), "the drain returned while later-scheduled work was still pending"

    second_gate.set()
    await asyncio.wait_for(drain, timeout=5)
    assert ran == ["first", "second"]


async def test_drain_called_from_post_turn_work_does_not_wait_for_itself(
    caplog: pytest.LogCaptureFixture,
) -> None:
    finished: list[str] = []

    async def shutdown_hook() -> None:
        await drain_background_tasks(timeout=30.0)
        finished.append("hook")

    await base._schedule_post_turn(shutdown_hook())
    with caplog.at_level(logging.WARNING, logger="maistro.agent"):
        await asyncio.wait_for(drain_background_tasks(timeout=None), timeout=5)

    assert finished == ["hook"]
    assert not caplog.records
