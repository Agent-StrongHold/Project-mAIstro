"""Cheap-tier speculative prefill buffer (Trigger 2)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum


class SpeculativeOutcome(StrEnum):
    COMMIT = "commit"
    ABORT_ESCALATE = "abort_escalate"
    TIMEOUT_COMMIT = "timeout_commit"


@dataclass
class SpeculativeBuffer:
    """Buffers speculative tokens/tool intents until decision settles."""

    buffer_ms: float = 50.0
    _tokens: list[str] = field(default_factory=list)
    _tool_calls: list[str] = field(default_factory=list)
    _flushed: bool = False
    _aborted: bool = False
    _started_at: float = field(default_factory=time.monotonic)

    def push_token(self, token: str) -> None:
        if self._aborted or self._flushed:
            return
        self._tokens.append(token)

    def queue_tool(self, tool_name: str) -> None:
        if self._aborted or self._flushed:
            return
        self._tool_calls.append(tool_name)

    def elapsed_ms(self) -> float:
        return (time.monotonic() - self._started_at) * 1000.0

    def abort(self) -> tuple[list[str], list[str]]:
        """Discard everything buffered. Nothing is released, now or later."""
        self._aborted = True
        self._tokens.clear()
        self._tool_calls.clear()
        return [], []

    def flush(self) -> tuple[list[str], list[str]]:
        """Release what was buffered, unless the speculation was aborted."""
        if self._aborted:
            return [], []
        self._flushed = True
        return list(self._tokens), list(self._tool_calls)

    def resolve(self, escalate: bool) -> SpeculativeOutcome:
        if escalate:
            self.abort()
            return SpeculativeOutcome.ABORT_ESCALATE
        if self.elapsed_ms() >= self.buffer_ms:
            self.flush()
            return SpeculativeOutcome.TIMEOUT_COMMIT
        self.flush()
        return SpeculativeOutcome.COMMIT
