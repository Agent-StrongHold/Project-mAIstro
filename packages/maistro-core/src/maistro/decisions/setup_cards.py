"""Shared setup cards and their selection (ADR-122826-b70a).

The user's message is used to rank cards and is never stored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from maistro.decisions.engine import DecisionEngine
from maistro.decisions.learning import (
    DecisionOption,
    DecisionRequest,
    FamilyPolicy,
    ScoredChoice,
)

SETUP_FAMILY = FamilyPolicy("setup.card", settle_after=timedelta(hours=1), timeout_s=3.0)
#: Option a decision model may choose when no card fits.
NONE_OF_THESE = DecisionOption("none", "None of these topics answers the question.")
MENU_CARD = "setup.menu"


@dataclass(frozen=True)
class SetupCard:
    """Authored setup guidance shared by every user."""

    card_id: str
    title: str
    description: str
    body: str
    keywords: tuple[str, ...] = ()

    def option(self) -> DecisionOption:
        """The card as a decision option."""
        return DecisionOption(self.card_id, self.description)


SETUP_CARDS: tuple[SetupCard, ...] = (
    SetupCard(
        MENU_CARD,
        "Getting started",
        "Where to begin with a new installation.",
        "Start by telling me what you want to set up. I can explain how models are "
        "connected, how Workspaces and Projects are organized, and how I learn your "
        "preferences.",
        ("start", "begin", "help", "setup", "started", "new", "first"),
    ),
    SetupCard(
        "setup.models",
        "Connecting a model",
        "How to connect a model provider or gateway and allow its use.",
        "An operator connects models in the deployment configuration. The gateway address "
        "and key come from environment variables, and each entry under model_bindings in "
        "config/maistro.yaml allows one Project to use a model. Keep API keys out of chat.",
        (
            "model",
            "models",
            "provider",
            "gateway",
            "llm",
            "api",
            "key",
            "connect",
            "binding",
            "openai",
            "claude",
            "local",
            "frontier",
        ),
    ),
    SetupCard(
        "setup.workspaces",
        "Workspaces and Projects",
        "How work is organized into Workspaces and Projects and shared with others.",
        "A Workspace holds a group of related Projects. Members of a Workspace get access "
        "to its Projects, so create one for each area or group you want to keep separate.",
        (
            "workspace",
            "workspaces",
            "project",
            "projects",
            "team",
            "share",
            "member",
            "members",
            "invite",
            "organize",
        ),
    ),
    SetupCard(
        "setup.preferences",
        "Learned preferences",
        "How the agent learns from your choices and how to reset what it learned.",
        "When you accept, lock, replace or dismiss something I suggest, I remember it and "
        "adjust future suggestions for you. You can review what I have learned and reset "
        "it at any time.",
        (
            "preference",
            "preferences",
            "learn",
            "learned",
            "reset",
            "forget",
            "privacy",
            "remember",
            "personal",
        ),
    ),
    SetupCard(
        "setup.improvement",
        "Self-improvement",
        "How to let a Workspace evaluate finished runs.",
        "A Workspace owner can turn on self-improvement. Finished runs are then evaluated, "
        "with a score and a suggestion. Evaluation needs an evaluator model binding "
        "declared by an operator.",
        ("improve", "improvement", "evaluate", "evaluation", "self", "score"),
    ),
)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class KeywordCardScorer:
    """Plain keyword search over the cards, used when no decision model answers."""

    def __init__(self, cards: Sequence[SetupCard]) -> None:
        self._keywords = {c.card_id: set(c.keywords) for c in cards}

    async def score_options(self, request: DecisionRequest) -> Mapping[str, float]:
        """Match counts per card; nothing matched selects ``NONE_OF_THESE``."""
        words = _words(request.text)
        hits = {
            o.option_id: float(len(words & self._keywords.get(o.option_id, set())))
            for o in request.options
        }
        if not any(hits.values()):
            hits[NONE_OF_THESE.option_id] = 1.0
        return hits


class SelectionMode(StrEnum):
    """How the selected cards should be presented."""

    CARD = "card"
    CHOICES = "choices"
    MENU = "menu"


@dataclass(frozen=True)
class CardSelection:
    """Cards to show for one question."""

    decision_id: str
    mode: SelectionMode
    cards: tuple[SetupCard, ...]


class SetupGuide:
    """Selects shared setup cards for a user."""

    def __init__(
        self,
        engine: DecisionEngine,
        cards: Sequence[SetupCard] = SETUP_CARDS,
        *,
        min_confidence: float = 0.25,
        clear_lead: float = 0.15,
        max_choices: int = 3,
    ) -> None:
        self.engine = engine
        self.cards = tuple(cards)
        self._by_id = {c.card_id: c for c in self.cards}
        if (
            MENU_CARD not in self._by_id
            or NONE_OF_THESE.option_id in self._by_id
            or len(self._by_id) != len(self.cards)
        ):
            raise ValueError(f"setup cards need unique ids and include {MENU_CARD}")
        self._search = KeywordCardScorer(self.cards)
        self._min = min_confidence
        self._lead = clear_lead
        self._max = max_choices

    def _present(self, ranked: Sequence[ScoredChoice]) -> tuple[SelectionMode, tuple[str, ...]]:
        base = {c.option_id: c.base for c in ranked}
        cards = [c for c in ranked if c.option_id != NONE_OF_THESE.option_id]
        # Confidence is judged before preferences, which must not invent relevance.
        best = max(c.base for c in cards)
        if best < self._min or base[NONE_OF_THESE.option_id] > best:
            return SelectionMode.MENU, tuple(self._by_id)
        close = self._close(cards)
        if len(close) > 1:
            return SelectionMode.CHOICES, close
        return SelectionMode.CARD, (cards[0].option_id,)

    def _close(self, cards: list[ScoredChoice]) -> tuple[str, ...]:
        floor = cards[0].score - self._lead
        return tuple(c.option_id for c in cards if c.base > 0.0 and c.score > floor)[: self._max]

    def _shown(self, ranked: Sequence[ScoredChoice]) -> tuple[str, bool]:
        mode, ids = self._present(ranked)
        if mode is SelectionMode.MENU:
            return MENU_CARD, False
        return ids[0], mode is SelectionMode.CARD

    async def select(self, owner_id: str, message: str) -> CardSelection:
        """Pick the card, shortlist or menu that fits ``message``."""
        request = DecisionRequest(
            SETUP_FAMILY.family, message, (*(c.option() for c in self.cards), NONE_OF_THESE)
        )
        record = await self.engine.decide(
            owner_id,
            request,
            permitted=lambda _o: True,
            fallback=self._search,
            present=self._shown,
        )
        mode, ids = self._present(record.options)
        return CardSelection(record.decision_id, mode, tuple(self._by_id[i] for i in ids))
