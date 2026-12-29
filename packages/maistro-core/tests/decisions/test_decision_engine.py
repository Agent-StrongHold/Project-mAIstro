"""Learning from user responses across decision families (ADR-122826-b70a)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.decisions.engine import DecisionEngine
from maistro.decisions.learning import (
    DecisionNotFound,
    DecisionOption,
    DecisionRejected,
    DecisionRequest,
    FamilyPolicy,
    encode,
    training_signals,
)
from maistro.decisions.learning_store import LearningStore, sqlite_learning_store
from maistro.decisions.ridge import Example, fit_ridge, predict, weighted_loss

pytestmark = [pytest.mark.contract("behavioral")]

WIDGETS = FamilyPolicy("work.widget", custom_responses={"stare": (1.0, 0.5)})
STYLE = FamilyPolicy("work.style")
A, B = DecisionOption("a"), DecisionOption("b")


class Fixed:
    def __init__(self, scores: dict[str, float]) -> None:
        self.scores = scores
        self.seen: list[DecisionRequest] = []

    async def score_options(self, request: DecisionRequest) -> dict[str, float]:
        self.seen.append(request)
        return self.scores


class World:
    def __init__(self, store: LearningStore | None = None, **kw: Any) -> None:
        self.now = datetime(2026, 12, 1, tzinfo=UTC)
        self.store = store or LearningStore()
        kw.setdefault("scorers", {"work.widget": Fixed({"a": 0.52, "b": 0.48})})
        self.engine = DecisionEngine(self.store, [WIDGETS, STYLE], clock=lambda: self.now, **kw)

    async def decide(self, owner: str = "ann", family: str = "work.widget") -> str:
        record = await self.engine.decide(
            owner, DecisionRequest(family, "q", (A, B)), permitted=lambda o: True
        )
        return record.decision_id

    async def reject_many(self, n: int = 6) -> None:
        for i in range(n):
            await self.engine.respond("ann", await self.decide(), "reject", action_id=str(i))

    async def signals(self, policy: FamilyPolicy = WIDGETS) -> list[Any]:
        d, r = await self.store.history("ann", family=policy.family)
        return training_signals(policy, d, r, now=self.now)


@pytest.mark.ac("ADR-122826-b70a/AC-1")
async def test_decision_survives_a_restart(tmp_path: Path) -> None:
    async with aiosqlite.connect(tmp_path / "d.db") as conn:
        world = World(sqlite_learning_store(conn))
        record = await world.engine.decide(
            "ann",
            DecisionRequest("work.widget", "q", (B, A)),
            permitted=lambda o: True,
            context_ref="run-1",
            workspace_id="w",
            project_id="p",
        )
    async with aiosqlite.connect(tmp_path / "d.db") as conn:
        loaded = await World(sqlite_learning_store(conn)).engine.get("ann", record.decision_id)
    assert loaded == record
    assert [o.option_id for o in loaded.options] == ["a", "b"]
    assert (loaded.chosen_id, loaded.propensity, loaded.reasons) == ("a", 1.0, ("scorer",))


@pytest.mark.ac("ADR-122826-b70a/AC-2")
@pytest.mark.parametrize(
    ("kind", "reward"),
    [("accept", 1.0), ("lock", 1.0), ("reject", -1.0), ("regenerate", -1.0), ("stare", 1.0)],
)
async def test_response_signs(kind: str, reward: float) -> None:
    world = World()
    await world.engine.respond("ann", await world.decide(), kind, action_id="1")
    (signal,) = await world.signals()
    assert (signal.option_id, signal.kind, signal.example.reward) == ("a", kind, reward)
    assert signal.example.weight == (0.5 if kind == "stare" else 1.0)


@pytest.mark.ac("ADR-122826-b70a/AC-2")
async def test_replace_teaches_both_sides_once_per_action() -> None:
    world = World()
    did = await world.decide()
    first = await world.engine.respond("ann", did, "replace", action_id="1", replacement=B)
    world.now += timedelta(minutes=1)
    assert await world.engine.respond("ann", did, "replace", action_id="1", replacement=B) == first
    pairs = [(s.option_id, s.example.reward) for s in await world.signals()]
    assert pairs == [("a", -1.0), ("b", 1.0)]
    outside = DecisionOption("c", tags=("compact",))
    stored = await world.engine.respond("ann", did, "replace", action_id="2", replacement=outside)
    assert stored.replacement == ("c", ("compact",))


@pytest.mark.parametrize(
    ("kind", "action", "replacement"),
    [
        ("shrug", "1", None),
        ("accept", " ", None),
        ("replace", "1", None),
        ("accept", "1", B),
        ("replace", "1", A),
        ("replace", "1", DecisionOption("")),
    ],
)
async def test_invalid_responses(kind: str, action: str, replacement: Any) -> None:
    world = World()
    did = await world.decide()
    with pytest.raises(DecisionRejected):
        await world.engine.respond("ann", did, kind, action_id=action, replacement=replacement)


@pytest.mark.ac("ADR-122826-b70a/AC-3")
async def test_training_set_holds_the_full_history() -> None:
    world = World()
    for i in range(520):
        kind = "accept" if i < 400 else "reject"
        await world.engine.respond("ann", await world.decide(), kind, action_id="1")
        world.now += timedelta(seconds=1)
    signals = await world.signals()
    assert len(signals) == 520
    assert [s.example.reward for s in signals[-120:]] == [-1.0] * 120
    bounded = await world.signals(FamilyPolicy("work.widget", history_limit=10))
    assert len(bounded) == 10
    assert sum(s.example.reward > 0 for s in signals) == 400


@pytest.mark.ac("ADR-122826-b70a/AC-3")
async def test_refit_records_its_bound() -> None:
    bounded = FamilyPolicy("work.widget", history_limit=4)
    engine = DecisionEngine(LearningStore(), [bounded])
    for _ in range(6):
        r = await engine.decide("ann", DecisionRequest("work.widget", "", (A, B)), permitted=bool)
        await engine.respond("ann", r.decision_id, "accept", action_id="1")
    assert (await engine.refit("ann", "work.widget")).promoted
    head = (await engine.store.heads("ann"))[0]["work.widget"]
    assert (head.examples, head.history_limit) == (4, 4)


@pytest.mark.ac("ADR-122826-b70a/AC-3")
async def test_training_accumulates_day_by_day() -> None:
    world = World()
    for _ in range(2):
        await world.engine.mark_shown("ann", await world.decide())
    world.now += timedelta(days=2)
    await world.engine.mark_shown("ann", await world.decide())
    world.now += timedelta(days=2)
    assert [s.kind for s in await world.signals()] == ["silence"] * 3
    assert (await world.engine.refit("ann", "work.widget")).promoted
    await world.engine.respond("ann", await world.decide(), "reject", action_id="1")
    assert [s.kind for s in await world.signals()] == ["silence"] * 3 + ["reject"]


@pytest.mark.ac("ADR-122826-b70a/AC-4")
async def test_silence_is_weak_approval_of_seen_choices_only() -> None:
    world = World()
    await world.decide()  # never shown
    quiet = await world.decide()
    answered = await world.decide()
    for did in (quiet, answered):
        await world.engine.mark_shown("ann", did)
    world.now += timedelta(hours=1)
    shown = await world.engine.mark_shown("ann", quiet)
    assert shown.shown_at == world.now - timedelta(hours=1)
    await world.engine.respond("ann", answered, "reject", action_id="1")
    assert [s.kind for s in await world.signals()] == ["reject"]
    world.now += timedelta(hours=23)
    signals = {s.kind: s.example for s in await world.signals()}
    assert len(await world.signals()) == 2
    assert (signals["silence"].reward, signals["silence"].weight) == (1.0, 0.2)
    # A later answer adds to the history without erasing the settled silence.
    world.now += timedelta(seconds=1)
    await world.engine.respond("ann", quiet, "lock", action_id="1")
    await world.engine.respond("ann", quiet, "accept", action_id="2")
    assert len(await world.signals()) == 4


@pytest.mark.ac("ADR-122826-b70a/AC-5")
async def test_learning_stays_with_its_owner_and_family() -> None:
    world = World()
    await world.reject_many()
    assert await world.engine.refit_all() == 1
    mine = await world.engine.get("ann", await world.decide())
    assert (mine.chosen_id, mine.reasons) == ("b", ("scorer", "personalized"))
    assert (await world.engine.get("bob", await world.decide("bob"))).chosen_id == "a"
    other = await world.engine.get("ann", await world.decide(family="work.style"))
    assert (other.chosen_id, other.reasons) == ("a", ("default",))
    with pytest.raises(DecisionNotFound):
        await world.engine.get("bob", mine.decision_id)
    (summary,) = await world.engine.summarize("ann")
    assert (summary.family, summary.examples, summary.disliked, summary.liked) == (
        "work.widget",
        6,
        ("a",),
        (),
    )
    assert summary.fitted_at == world.now


async def test_summary_before_any_refit() -> None:
    world = World()
    await world.engine.respond("ann", await world.decide(), "lock", action_id="1")
    (summary,) = await world.engine.summarize("ann")
    assert (summary.liked, summary.fitted_at) == (("a",), None)
    assert await world.engine.summarize("bob") == []


@pytest.mark.ac("ADR-122826-b70a/AC-6")
async def test_reset_forgets_the_owner() -> None:
    world = World()
    await world.reject_many()
    await world.engine.refit("ann", "work.widget")
    await world.engine.reset("ann")
    assert await world.store.history("ann") == ([], [])
    assert (await world.engine.get("ann", await world.decide())).chosen_id == "a"


@pytest.mark.ac("ADR-122826-b70a/AC-8")
async def test_policy_filters_before_scoring() -> None:
    scorer = Fixed({"a": 0.5, "b": 0.5})
    world = World(scorers={"work.widget": scorer})
    await world.reject_many()
    await world.engine.refit("ann", "work.widget")
    request = DecisionRequest("work.widget", "q", (A, B))
    record = await world.engine.decide("ann", request, permitted=lambda o: o == A)
    assert record.chosen_id == "a"
    assert scorer.seen[-1].options == (A,)
    with pytest.raises(DecisionRejected, match="permitted"):
        await world.engine.decide(
            "ann", request, permitted=lambda o: o == A, present=lambda r: ("b", True)
        )


@pytest.mark.parametrize(
    ("family", "options"), [("no.such", (A,)), ("work.widget", ()), ("work.widget", (A, A))]
)
async def test_invalid_requests(family: str, options: Any) -> None:
    with pytest.raises(DecisionRejected):
        await World().engine.decide("ann", DecisionRequest(family, "", options), permitted=bool)


class Slow:
    async def score_options(self, request: DecisionRequest) -> dict[str, float]:
        await asyncio.sleep(5)
        return {}


@pytest.mark.parametrize(
    ("scorer", "why"), [(Slow(), "TimeoutError"), (Fixed({"a": -1}), "ValueError")]
)
async def test_failed_scorer_falls_back(scorer: Any, why: str) -> None:
    policy = FamilyPolicy("work.widget", timeout_s=0.01)
    engine = DecisionEngine(LearningStore(), [policy], scorers={"work.widget": scorer})
    request = DecisionRequest("work.widget", "", (A, B))
    record = await engine.decide("ann", request, permitted=bool, fallback=Fixed({"b": 1}))
    assert (record.chosen_id, record.reasons) == ("b", (f"fallback:{why}",))


async def test_refit_refusals(monkeypatch: pytest.MonkeyPatch) -> None:
    world = World()
    assert not (await world.engine.refit("ann", "work.widget")).promoted
    await world.reject_many(6)
    for _ in range(2):
        r = await world.engine.decide(
            "ann", DecisionRequest("work.widget", "", (A, B)), permitted=lambda o: o == A
        )
        await world.engine.respond("ann", r.decision_id, "accept", action_id="1")
    verdict = await world.engine.refit("ann", "work.widget")
    assert not verdict.promoted and "exceeds" in verdict.reason

    fresh = World()
    await fresh.reject_many()

    async def lost(*args: Any, **kw: Any) -> bool:
        return False

    monkeypatch.setattr(fresh.store, "save_heads", lost)
    assert "changed" in (await fresh.engine.refit("ann", "work.widget")).reason
    assert await DecisionEngine(fresh.store, [STYLE]).refit_all() == 0


async def test_response_raced_by_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    world = World()
    did = await world.decide()

    async def wiped(*args: Any) -> bool:
        await world.store.reset("ann")
        return False

    monkeypatch.setattr(world.store, "add_response", wiped)
    with pytest.raises(DecisionNotFound):
        await world.engine.respond("ann", did, "accept", action_id="1")


@pytest.mark.parametrize(
    "kw",
    [
        {"family": "flat"},
        {"silence_weight": 1.0},
        {"custom_responses": {"lock": (1, 1)}},
        {"custom_responses": {"x": (0.0, 1)}},
        {"decay_per_day": -1},
        {"history_limit": 1},
    ],
)
def test_invalid_policies(kw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        FamilyPolicy(**{"family": "a.b", **kw})


def test_shared_tags_generalize() -> None:
    theta, precision = fit_ridge([Example(encode("one", ("compact",)), 1.0, 1.0)], dim=64)
    assert predict(theta, encode("two", ("compact",))) > 0.2
    assert theta and min(precision) >= 1.0
    assert weighted_loss(theta, []) == 0.0
