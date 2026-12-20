"""Named-ops inventory and turn discipline for Builders (SPEC-121526-2cb5)."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

MAX_STEPS_PER_TURN = 50
IDENTICAL_CALL_LIMIT = 3

#: Key under ``NodeResult.metadata`` / Attempt evidence for persisted op journals.
BUILDERS_NAMED_OPS_METADATA_KEY = "builders_named_ops"

ToolDecodeErrorCode = Literal["truncated", "invalid_json", "schema_mismatch"]


class NamedOp(StrEnum):
    TURN_START = "turn.start"
    USER_INTAKE = "user.intake"
    PACK_RESOLVE = "pack.resolve"
    CONTEXT_COMPACT = "context.compact"
    PROMPT_ASSEMBLE = "prompt.assemble"
    REQUEST_ASSEMBLE = "request.assemble"
    AUTH_ENSURE = "auth.ensure"
    REQUEST_SEND = "request.send"
    STREAM_CONSUME = "stream.consume"
    TOOLCALL_DECODE = "toolcall.decode"
    PERMISSION_CHECK = "permission.check"
    PERMISSION_ASK = "permission.ask"
    TOOL_INTENT_LOG = "tool.intent.log"
    TOOL_EXECUTE = "tool.execute"
    RESULT_SERIALIZE = "result.serialize"
    ERROR_REQUERY = "error.requery"
    SPEND_RECORD = "spend.record"
    TURN_END = "turn.end"


@dataclass(frozen=True)
class ToolCallDecodeResult:
    ok: bool
    args: dict[str, Any] | None = None
    error_code: ToolDecodeErrorCode | None = None


@dataclass
class OpEvent:
    op: NamedOp
    attempt_id: str
    step: int
    monotonic_ns: int
    payload: dict[str, Any] = field(default_factory=dict)


def args_digest(args: dict[str, Any]) -> str:
    """Stable digest for loop-detection and intent logs."""
    normalized = json.dumps(args, sort_keys=True, default=str)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def decode_tool_arguments(raw: str | dict[str, Any] | None) -> ToolCallDecodeResult:
    """Strict tool-call JSON decode — never fabricates ``{}`` on failure."""
    if raw is None:
        return ToolCallDecodeResult(ok=False, error_code="truncated")
    if isinstance(raw, dict):
        return ToolCallDecodeResult(ok=True, args=raw)
    if not isinstance(raw, str):
        return ToolCallDecodeResult(ok=False, error_code="invalid_json")
    text = raw.strip()
    if not text:
        return ToolCallDecodeResult(ok=False, error_code="truncated")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return ToolCallDecodeResult(ok=False, error_code="invalid_json")
    if not isinstance(parsed, dict):
        return ToolCallDecodeResult(ok=False, error_code="schema_mismatch")
    return ToolCallDecodeResult(ok=True, args=parsed)


class IdenticalToolCallLoopError(Exception):
    """Raised when the same tool + args repeat without progress."""


class TurnStepBudgetError(Exception):
    """Raised when a turn exceeds MAX_STEPS_PER_TURN."""


@dataclass
class TurnOpJournal:
    """In-turn op log used to enforce log-before-world and loop caps."""

    attempt_id: str
    events: list[OpEvent] = field(default_factory=list)
    _step: int = 0
    _identical_streak: tuple[str, str] | None = None
    _identical_count: int = 0

    def record(self, op: NamedOp, **payload: Any) -> OpEvent:
        self._step += 1
        event = OpEvent(
            op=op,
            attempt_id=self.attempt_id,
            step=self._step,
            monotonic_ns=time.monotonic_ns(),
            payload=dict(payload),
        )
        self.events.append(event)
        if self._step > MAX_STEPS_PER_TURN:
            raise TurnStepBudgetError(f"turn exceeded {MAX_STEPS_PER_TURN} steps")
        return event

    def note_tool_call(self, tool_name: str, args: dict[str, Any]) -> None:
        key = (tool_name, args_digest(args))
        if key == self._identical_streak:
            self._identical_count += 1
        else:
            self._identical_streak = key
            self._identical_count = 1
        if self._identical_count > IDENTICAL_CALL_LIMIT:
            raise IdenticalToolCallLoopError(
                f"tool {tool_name!r} repeated {self._identical_count} times without state change"
            )

    def intent_before_execute_indices(self) -> tuple[int | None, int | None]:
        """Return (intent_index, execute_index) of the latest tool pair, if any."""
        intent_idx: int | None = None
        execute_idx: int | None = None
        for idx, event in enumerate(self.events):
            if event.op == NamedOp.TOOL_INTENT_LOG:
                intent_idx = idx
                execute_idx = None
            elif event.op == NamedOp.TOOL_EXECUTE:
                execute_idx = idx
        return intent_idx, execute_idx


def execute_tool_with_journal(
    journal: TurnOpJournal,
    tool_name: str,
    raw_args: str | dict[str, Any] | None,
    dispatch: Callable[[str, dict[str, Any]], str],
) -> str:
    """Log intent, decode strictly, then run dispatch — AC-1 / AC-2 seam."""
    decode = decode_tool_arguments(raw_args)
    journal.record(
        NamedOp.TOOLCALL_DECODE,
        tool=tool_name,
        ok=decode.ok,
        error_code=decode.error_code,
    )
    if not decode.ok or decode.args is None:
        journal.record(NamedOp.ERROR_REQUERY, tool=tool_name, error_code=decode.error_code)
        return f"[tool error] could not decode arguments for {tool_name}: {decode.error_code}"
    args = decode.args
    journal.note_tool_call(tool_name, args)
    journal.record(
        NamedOp.TOOL_INTENT_LOG,
        tool=tool_name,
        args_digest=args_digest(args),
    )
    journal.record(NamedOp.TOOL_EXECUTE, tool=tool_name)
    return dispatch(tool_name, args)


def serialize_op_event(event: OpEvent) -> dict[str, Any]:
    """JSON-serializable projection of one op journal entry."""
    return {
        "op": event.op.value,
        "attempt_id": event.attempt_id,
        "step": event.step,
        "monotonic_ns": event.monotonic_ns,
        "payload": event.payload,
    }


def journal_attempt_evidence(journal: TurnOpJournal) -> dict[str, Any]:
    """Evidence fragment for ``NodeContext.result_metadata`` on canonical turns."""
    return {
        BUILDERS_NAMED_OPS_METADATA_KEY: [serialize_op_event(event) for event in journal.events],
    }


def named_ops_from_metadata(metadata: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Read persisted named-op events from node/attempt metadata."""
    if not metadata:
        return []
    raw = metadata.get(BUILDERS_NAMED_OPS_METADATA_KEY)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]
