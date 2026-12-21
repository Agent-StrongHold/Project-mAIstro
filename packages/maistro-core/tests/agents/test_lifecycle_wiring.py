"""Run-driven learning lifecycle wiring (#2941, ADR-100126-8c2d M4-B).

`Agent._persist_run` drives the M4-B lifecycle from each Run that followed
learnings: success reinforces, failure contradicts, and the decay and
consolidation sweeps ride the Run. These tests pin the wiring against the real
stores — the in-memory twin and, in `TestRunWiringOnTheSqliteTwin`, the durable
SQLite twin — plus the ordering rule that keeps the measured outcome ratio the
last word on a row's confidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
import pytest

from maistro.agents.base import Agent
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.persistence.sqlite_learnings import SqliteLearningStore
from maistro.protocols.memory import LearningLifecycleStore
from maistro.types.agent import AgentIdentity, ReasoningResult
from maistro.types.memory import Learning


@dataclass
class _Verdict:
    clean: bool = True
    flags: tuple[str, ...] = ()


class _FakeWarden:
    async def scan(self, text: str, _surface: str, **kwargs: Any) -> _Verdict:
        del kwargs
        return _Verdict()


class _FakeContextBuilder:
    def __init__(self, learning_ids: list[int] | None = None) -> None:
        self._learning_ids = learning_ids or []

    async def build(
        self, messages: list[dict[str, Any]], _identity: Any, **kwargs: Any
    ) -> tuple[list[dict[str, Any]], list[int]]:
        del kwargs
        return messages, self._learning_ids


class _FakePromptManager:
    async def get(self, _name: str) -> str:
        return ""


class _RecordingStrategy:
    def __init__(self, result: ReasoningResult) -> None:
        self._result = result

    async def reason(
        self,
        _messages: list[dict[str, Any]],
        _model: str,
        _llm: Any,
        **kwargs: Any,
    ) -> ReasoningResult:
        del kwargs
        return self._result


class _Auth:
    user_id = "u1"
    org_id = "org-1"
    team_id = "team-1"


def _make_agent(strategy: Any, **overrides: Any) -> Agent:
    return Agent(
        identity=AgentIdentity(name="tester", model="test-model"),
        strategy=strategy,
        llm=object(),
        context_builder=overrides.pop("context_builder", None) or _FakeContextBuilder(),
        prompt_manager=_FakePromptManager(),
        warden=overrides.pop("warden", None) or _FakeWarden(),
        **overrides,
    )


def _lr(**overrides: object) -> Learning:
    keys = overrides.pop("keys", None)
    kwargs: dict[str, object] = {
        "trigger_keys": keys or ["deploy"],
        "learning": "do X not Y",
        "org_id": "org-1",
    }
    kwargs.update(overrides)
    return Learning(**kwargs)  # type: ignore[arg-type]


def _success() -> ReasoningResult:
    return ReasoningResult(response="done")


def _failure() -> ReasoningResult:
    return ReasoningResult(
        response="done",
        tool_history=[{"tool_name": "x", "result": "Error: failed"}],
    )


class _LifecycleRecorder:
    """A learning store whose lifecycle methods and outcome writes are recorded.

    Implements the whole `LearningLifecycleStore` surface so the runtime
    protocol check passes; every recordable call appends to `events` in the
    order the Run path made it.
    """

    def __init__(self) -> None:
        self.events: list[str] = []

    async def store(self, learning: Any) -> int:
        self.events.append("store")
        return 1

    async def find_relevant(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def mark_used(self, _learning_ids: list[int]) -> None:
        self.events.append("mark_used")

    async def produced_by(self, _run_id: str, *, org_id: str = "") -> list[Any]:
        del org_id
        return []

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        del learning_ids, org_id
        self.events.append("mark_outcome(success)" if success else "mark_outcome(failure)")

    async def check_auto_promotions(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def promote_learning(self, *_a: Any, **_k: Any) -> Any:
        return None

    async def get_promoted(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Any]:
        del org_id, limit
        return []

    async def advance_stage(self, *_a: Any, **_k: Any) -> Any:
        raise AssertionError("not exercised by the Run path")

    async def stage_history(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def get(self, _learning_id: int, *, org_id: str = "") -> Any:
        del org_id
        return None

    async def reinforce(self, _learning_id: int, delta: float = 0.05, *, org_id: str = "") -> Any:
        del delta, org_id
        self.events.append("reinforce")
        return None

    async def contradict(self, _learning_id: int, delta: float = 0.05, *, org_id: str = "") -> Any:
        del delta, org_id
        self.events.append("contradict")
        return None

    async def supersede(
        self, _old_id: int, _replacement: Any, *, org_id: str = "", actor: Any = None
    ) -> int:
        del org_id, actor
        self.events.append("supersede")
        return 1

    async def apply_decay(self, *, now: Any = None, half_life_days: float | None = None) -> int:
        del now, half_life_days
        self.events.append("decay")
        return 0

    async def consolidate(
        self, *, org_id: str = "", tool_name: str | None = None, actor: Any = None
    ) -> list[Any]:
        del org_id, tool_name, actor
        self.events.append("consolidate")
        return []


class _BareLearningStore:
    """A plain LearningStore: outcome counters only, no lifecycle machinery."""

    def __init__(self) -> None:
        self.marked: list[tuple[list[int], bool, str]] = []

    async def store(self, learning: Any) -> int:
        del learning
        return 1

    async def find_relevant(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def mark_used(self, _learning_ids: list[int]) -> None:
        return None

    async def produced_by(self, _run_id: str, *, org_id: str = "") -> list[Any]:
        del org_id
        return []

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        self.marked.append((learning_ids, success, org_id))

    async def check_auto_promotions(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def promote_learning(self, *_a: Any, **_k: Any) -> Any:
        return None

    async def get_promoted(self, *_a: Any, **_k: Any) -> list[Any]:
        return []

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Any]:
        del org_id, limit
        return []

    async def advance_stage(self, *_a: Any, **_k: Any) -> Any:
        raise AssertionError("not exercised by the Run path")

    async def stage_history(self, *_a: Any, **_k: Any) -> list[Any]:
        return []


class TestProtocolMembership:
    def test_recorder_and_in_memory_store_run_the_lifecycle(self) -> None:
        assert isinstance(_LifecycleRecorder(), LearningLifecycleStore)
        assert isinstance(
            InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED),
            LearningLifecycleStore,
        )
        # A plain store stays a plain store: no lifecycle, no drive.
        assert not isinstance(_BareLearningStore(), LearningLifecycleStore)


class TestRunDrivenMoves:
    async def test_successful_run_reinforces_the_learnings_it_followed(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        lid = await store.store(_lr())
        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=store,
            context_builder=_FakeContextBuilder([lid]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        row = await store.get(lid)
        assert row is not None
        # The lifecycle move: a Run confirmed the correction helped.
        assert row.reinforcement_count == 1
        assert row.last_confirmed_at is not None
        # The measurement still landed: the outcome counter moved, and the
        # measured ratio is the row's confidence (see the ordering test).
        assert row.success_after_use == 1
        assert row.confidence == pytest.approx(1.0)

    async def test_failed_run_contradicts_the_learnings_it_followed(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        lid = await store.store(_lr())
        agent = _make_agent(
            _RecordingStrategy(_failure()),
            learning_store=store,
            context_builder=_FakeContextBuilder([lid]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        row = await store.get(lid)
        assert row is not None
        # The lifecycle move: a Run showed the correction wrong. A
        # contradiction is not a confirmation, so the decay anchor is
        # untouched.
        assert row.contradiction_count == 1
        assert row.last_confirmed_at is None
        # The measurement still landed.
        assert row.failure_after_use == 1

    async def test_the_measured_ratio_is_the_last_word_on_confidence(self) -> None:
        # Ordering rule: the lifecycle move lands BEFORE `mark_outcome`, so the
        # measured outcome ratio — the normative confidence (a measurement
        # outranks a report, M4-B3) — is the final value. A reinforcing Run
        # cannot lift an exactly-at-floor evidence base through the promotion
        # gate: the reinforce delta is superseded by the measurement, and the
        # durable effects the Run adds are the counters and the decay anchor.
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        lid = await store.store(_lr())
        row = await store.get(lid)
        assert row is not None
        row.success_after_use = 3
        row.failure_after_use = 3
        row.confidence = 0.5  # 3/6: exactly at the promotion floor — a tie
        row.evidence_run_ids = ["r1"]

        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=store,
            context_builder=_FakeContextBuilder([lid]),
        )
        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        measured = await store.get(lid)
        assert measured is not None
        assert measured.success_after_use == 4
        assert measured.confidence == pytest.approx(4 / 7), (
            "confidence must be the measured ratio 4/7, not the ratio plus the "
            "reinforce delta — a tie must stay a tie after a reinforcing Run"
        )

    async def test_moves_land_before_the_measurement_and_the_sweeps_after(self) -> None:
        recorder = _LifecycleRecorder()
        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=recorder,
            context_builder=_FakeContextBuilder([7]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        assert recorder.events == ["reinforce", "mark_outcome(success)", "decay", "consolidate"]

    async def test_failed_run_contradicts_before_the_measurement(self) -> None:
        recorder = _LifecycleRecorder()
        agent = _make_agent(
            _RecordingStrategy(_failure()),
            learning_store=recorder,
            context_builder=_FakeContextBuilder([7]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        assert recorder.events == ["contradict", "mark_outcome(failure)", "decay", "consolidate"]

    async def test_store_without_the_lifecycle_keeps_its_behavior(self) -> None:
        # A plain store stays a valid one: the lifecycle drive is additional to
        # `mark_outcome`, never a replacement, and never a crash.
        store = _BareLearningStore()
        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=store,
            context_builder=_FakeContextBuilder([7]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        assert store.marked == [([7], True, "org-1")]


class TestRunDrivenSweeps:
    async def test_decay_sweep_rides_the_run(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        # A learning no Run has touched for a half-life: Run activity is the
        # only clock it feels here, so the sweep riding this Run is what moves
        # it.
        aged_id = await store.store(
            _lr(
                keys=["stale"],
                learning="an aging lesson",
                created_at=datetime.now(UTC) - timedelta(days=30),
            )
        )
        fresh_id = await store.store(_lr())
        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=store,
            context_builder=_FakeContextBuilder([fresh_id]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        aged = await store.get(aged_id)
        assert aged is not None
        assert aged.confidence is not None and aged.confidence < 0.5

    async def test_consolidation_sweep_rides_the_run(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        a_id = await store.store(_lr(keys=["deploy"], learning="a"))
        b_id = await store.store(_lr(keys=["rollback"], learning="b"))
        drifted_a = await store.get(a_id)
        drifted_b = await store.get(b_id)
        assert drifted_a is not None and drifted_b is not None
        drifted_a.trigger_keys = ["deploy", "prod"]
        drifted_b.trigger_keys = ["deploy", "prod", "rollback"]

        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=store,
            context_builder=_FakeContextBuilder([a_id]),
        )
        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        absorbed = await store.get(b_id)
        assert absorbed is not None
        assert absorbed.status == "consolidated"

    async def test_sweep_failure_does_not_fail_the_run(self) -> None:
        # Store-wide hygiene, not this Run's evidence: a sweep that fails is
        # logged and skipped, never a failed user turn.
        recorder = _LifecycleRecorder()

        async def _boom(*_a: Any, **_k: Any) -> int:
            raise RuntimeError("sweep boom")

        recorder.apply_decay = _boom  # type: ignore[method-assign]
        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=recorder,
            context_builder=_FakeContextBuilder([7]),
        )

        response = await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        assert response.content == "done"


class TestRunWiringOnTheSqliteTwin:
    """The same Run wiring against the durable SQLite backend (#2941)."""

    @pytest.fixture
    async def store(self) -> Any:
        conn = await aiosqlite.connect(":memory:")
        s = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await s.ensure_schema()
        yield s
        await conn.close()

    async def test_a_successful_run_reinforces_the_durable_row(self, store: Any) -> None:
        lid = await store.store(_lr())
        agent = _make_agent(
            _RecordingStrategy(_success()),
            learning_store=store,
            context_builder=_FakeContextBuilder([lid]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        row = await store.get(lid)
        assert row is not None
        # The lifecycle move is durable: the confirmation counter and the
        # decay anchor are on the row, not in some process-local ledger.
        assert row.reinforcement_count == 1
        assert row.last_confirmed_at is not None
        # The measurement landed on the same row.
        assert row.success_after_use == 1

    async def test_a_failed_run_contradicts_the_durable_row(self, store: Any) -> None:
        lid = await store.store(_lr())
        agent = _make_agent(
            _RecordingStrategy(_failure()),
            learning_store=store,
            context_builder=_FakeContextBuilder([lid]),
        )

        await agent.handle(messages=[{"role": "user", "content": "x"}], auth=_Auth())

        row = await store.get(lid)
        assert row is not None
        assert row.contradiction_count == 1
        assert row.failure_after_use == 1
        assert row.last_confirmed_at is None
