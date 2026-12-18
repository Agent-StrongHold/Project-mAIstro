"""`Container.aclose()` lets deferred post-turn writes land before storage is released.

An agent turn returns its response and leaves the outcome write to a background
task. `aclose` releases the pool and closes the SQLite connections those writes
go through, and it did not wait for them, so a shutdown right after a response
lost the write or ran it against closed storage.

These drive a real `Agent.handle` against a real `Container` and record the
order of events on a fake connection, because the contract is an ordering: the
write must land before the connection closes, not merely "eventually".
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from typing import Any

import pytest

import maistro.agents.base as base
import maistro.container as container_module
from maistro.agents.base import Agent
from maistro.container import Container, create_container
from maistro.types.agent import AgentIdentity, ReasoningResult
from maistro.types.config import AgentConfig

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


@pytest.fixture(autouse=True)
def _clean_scheduler(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(base, "_POST_TURN_SEMAPHORE", asyncio.Semaphore(8))
    base._BACKGROUND_TASKS.clear()
    yield
    base._BACKGROUND_TASKS.clear()


class _Connection:
    """The storage a post-turn write goes through; remembers when it was closed."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.closed = False

    async def close(self) -> None:
        self.closed = True
        self.events.append("storage_closed")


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


class _OutcomeStore:
    """Writes through `connection` after a delay; a write that finds it closed says so."""

    def __init__(
        self, connection: _Connection, events: list[str], *, delay: float | None = 0.05
    ) -> None:
        self.connection = connection
        self.events = events
        self.delay = delay

    async def record(self, outcome: Any) -> None:
        del outcome
        try:
            if self.delay is None:
                await asyncio.Event().wait()
            else:
                await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.events.append("write_cancelled")
            raise
        self.events.append(
            "write_on_closed_storage" if self.connection.closed else "outcome_written"
        )


def _agent(outcomes: _OutcomeStore) -> Agent:
    return Agent(
        identity=AgentIdentity(name="tester", model="test-model"),
        strategy=_Strategy(),
        llm=object(),
        context_builder=_ContextBuilder(),
        prompt_manager=_PromptManager(),
        warden=_Warden(),
        outcome_store=outcomes,
    )


async def _container_over(connection: _Connection) -> Container:
    """A real container that holds `connection` as its SQLite connection.

    `aclose` is about ownership and ordering, not about which database, so a
    `memory://` container with a recording connection assigned is the cheapest
    real one (the same construction `test_container_pool_ownership.py` uses).
    """
    container = await create_container(
        AgentConfig(router_api_key="test-key", database_url="memory://")
    )
    container.db_pool = connection
    container.holds_db_pool = True
    return container


async def _respond(agent: Agent) -> None:
    await agent.handle(messages=[{"role": "user", "content": "hi"}], auth=_Auth(), session_id="s1")


async def test_aclose_lets_the_deferred_outcome_write_land_before_storage_closes() -> None:
    events: list[str] = []
    connection = _Connection(events)
    container = await _container_over(connection)
    agent = _agent(_OutcomeStore(connection, events))

    await _respond(agent)
    assert events == [], "the write is deferred past the response"
    await container.aclose()

    assert events == ["outcome_written", "storage_closed"]


async def test_the_drain_is_bounded_and_the_release_still_happens(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A write that will not finish is cancelled at the bound, never run against closed storage."""
    monkeypatch.setattr(container_module, "_POST_TURN_DRAIN_TIMEOUT_S", 0.05)
    events: list[str] = []
    connection = _Connection(events)
    container = await _container_over(connection)
    agent = _agent(_OutcomeStore(connection, events, delay=None))

    await _respond(agent)
    await asyncio.sleep(0)
    with caplog.at_level(logging.WARNING, logger="maistro.agent"):
        await asyncio.wait_for(container.aclose(), timeout=5)

    assert events == ["write_cancelled", "storage_closed"]
    assert any("post_turn_drain_timeout" in r.getMessage() for r in caplog.records)


async def test_closing_twice_writes_once_and_releases_once() -> None:
    events: list[str] = []
    connection = _Connection(events)
    container = await _container_over(connection)
    agent = _agent(_OutcomeStore(connection, events))

    await _respond(agent)
    await container.aclose()
    await container.aclose()

    assert events == ["outcome_written", "storage_closed"]


async def test_a_drain_that_fails_does_not_stop_the_release(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def _broken_drain(*, timeout: float | None = None) -> None:
        del timeout
        raise RuntimeError("drain exploded")

    monkeypatch.setattr(base, "drain_background_tasks", _broken_drain)
    events: list[str] = []
    connection = _Connection(events)
    container = await _container_over(connection)

    with caplog.at_level(logging.ERROR, logger="maistro.container"):
        await container.aclose()

    assert events == ["storage_closed"]
    assert any("did not drain cleanly" in r.getMessage() for r in caplog.records)
