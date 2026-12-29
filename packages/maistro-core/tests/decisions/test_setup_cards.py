"""Shared setup card selection (ADR-122826-b70a)."""

from __future__ import annotations

import pytest

from maistro.decisions.engine import DecisionEngine
from maistro.decisions.learning import DecisionRequest
from maistro.decisions.learning_store import LearningStore
from maistro.decisions.setup_cards import MENU_CARD, SETUP_CARDS, SETUP_FAMILY, SetupGuide

pytestmark = [pytest.mark.contract("behavioral")]

SECRET = "sk-live-0123456789abcdef"  # pragma: allowlist secret


def _guide(scores: dict[str, float] | None = None) -> SetupGuide:
    class Model:
        async def score_options(self, request: DecisionRequest) -> dict[str, float]:
            assert scores is not None and request.text
            return scores

    scorers = {} if scores is None else {SETUP_FAMILY.family: Model()}
    return SetupGuide(DecisionEngine(LearningStore(), [SETUP_FAMILY], scorers=scorers))


@pytest.mark.ac("ADR-122826-b70a/AC-7")
async def test_every_user_gets_the_same_cards_and_no_text_is_kept() -> None:
    guide = _guide()
    for owner in ("ann", "bob"):
        pick = await guide.select(owner, f"connect a model with {SECRET}")
        assert (pick.mode, [c.card_id for c in pick.cards]) == ("card", ["setup.models"])
        record = await guide.engine.get(owner, pick.decision_id)
        assert record.decisive and record.chosen_id == "setup.models"
        assert SECRET not in repr(await guide.engine.store.history(owner))


@pytest.mark.ac("ADR-122826-b70a/AC-7")
async def test_unknown_questions_get_the_menu() -> None:
    guide = _guide()
    pick = await guide.select("ann", "what is for lunch")
    assert (pick.mode, pick.cards) == ("menu", SETUP_CARDS)
    record = await guide.engine.get("ann", pick.decision_id)
    assert (record.chosen_id, record.decisive) == (MENU_CARD, False)


async def test_close_cards_become_a_shortlist() -> None:
    guide = _guide()
    pick = await guide.select("ann", "model project")
    assert pick.mode == "choices"
    assert {c.card_id for c in pick.cards} == {"setup.models", "setup.workspaces"}
    assert not (await guide.engine.get("ann", pick.decision_id)).decisive


async def test_a_decision_model_outranks_search() -> None:
    pick = await _guide({"setup.improvement": 0.9, "made.up": 5.0}).select("ann", "model")
    assert [c.card_id for c in pick.cards] == ["setup.improvement"]
    refused = await _guide({"setup.improvement": 0.4, "none": 0.6}).select("ann", "model")
    assert refused.mode == "menu"


def test_catalog_needs_a_menu() -> None:
    with pytest.raises(ValueError):
        SetupGuide(_guide().engine, SETUP_CARDS[1:])
