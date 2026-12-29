"""Decide what a crash-parked Run may do next (#3336).

Recovery parks an interrupted Attempt and does not retry it. This module is
the retry decision: safe work may be tried again a limited number of times,
an unclear outside effect asks, an abandoned chat is marked interrupted, and
silence never approves a repeat.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import sha256

from maistro.graph.nodes.base import ReplaySemantics
from maistro.runs.sources import CHAT_SOURCE

#: Additional automatic Attempts after the interrupted one. The interrupted
#: try already happened, so this is the retry budget, not the total.
MAX_AUTO_RETRIES = 2

#: How long an unanswered recovery question stays open. Expiry terminalizes
#: the Run and does not approve a repeat.
QUESTION_TTL = timedelta(hours=24)

RECOVERY_QUESTION_EVENT = "run.recovery_question"
RECOVERY_ANSWER_EVENT = "run.recovery_answer"

_UNCLEAR_INVOCATIONS = frozenset({"unknown", "created", "running"})
_SAFE_REPLAY = frozenset(
    {ReplaySemantics.PURE, ReplaySemantics.IDEMPOTENT, ReplaySemantics.EFFECT_KEY}
)


class RecoveryAction(StrEnum):
    """What one parked interrupted Run should do on this tick."""

    RETRY = "retry"
    ASK = "ask"
    INTERRUPT_CHAT = "interrupt_chat"
    WAIT = "wait"
    EXPIRE = "expire"
    IGNORE = "ignore"


def recovery_question_id(run_id: str, attempt_id: str) -> str:
    """Stable identity of the recovery question for one interrupted Attempt."""
    return sha256(f"{RECOVERY_QUESTION_EVENT}:{run_id}:{attempt_id}".encode()).hexdigest()


def recovery_answer_id(run_id: str, attempt_id: str) -> str:
    """Stable identity of the user's answer for one interrupted Attempt."""
    return sha256(f"{RECOVERY_ANSWER_EVENT}:{run_id}:{attempt_id}".encode()).hexdigest()


def classify_interrupted_recovery(
    *,
    admission_source: str | None,
    replay: ReplaySemantics,
    recovered_attempts: int,
    invocation_statuses: tuple[str, ...],
    question_deadline: datetime | None,
    answered_retry: bool,
    now: datetime,
) -> RecoveryAction:
    """Return the recovery action for one parked interrupted Run.

    An explicit retry is the user's answer, including for work automatic
    recovery would not repeat. An unclear Invocation still refuses that
    answer: repeating it could apply the outside effect twice.
    """
    unclear = any(status in _UNCLEAR_INVOCATIONS for status in invocation_statuses)
    if answered_retry:
        return RecoveryAction.ASK if unclear else RecoveryAction.RETRY
    if question_deadline is not None:
        return RecoveryAction.EXPIRE if now >= question_deadline else RecoveryAction.WAIT
    if admission_source == CHAT_SOURCE:
        return RecoveryAction.INTERRUPT_CHAT
    if unclear or replay not in _SAFE_REPLAY:
        return RecoveryAction.ASK
    if recovered_attempts > MAX_AUTO_RETRIES:
        return RecoveryAction.ASK
    return RecoveryAction.RETRY
