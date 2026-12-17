"""Behavioral tests for Builders named-ops turn discipline (SPEC-121526-2cb5)."""

from __future__ import annotations

import json

import pytest

from maistro.builders.named_ops import (
    IDENTICAL_CALL_LIMIT,
    IdenticalToolCallLoopError,
    NamedOp,
    TurnOpJournal,
    decode_tool_arguments,
    execute_tool_with_journal,
)


@pytest.mark.ac("SPEC-121526-2cb5/AC-1")
def test_tool_intent_is_logged_before_execute_runs_dispatch() -> None:
    journal = TurnOpJournal(attempt_id="att-1")
    calls: list[tuple[str, dict]] = []

    def dispatch(name: str, args: dict) -> str:
        calls.append((name, args))
        return "ok"

    execute_tool_with_journal(journal, "read_file", {"path": "a.py"}, dispatch)

    intent_idx, execute_idx = journal.intent_before_execute_indices()
    assert intent_idx is not None and execute_idx is not None
    assert intent_idx < execute_idx
    assert journal.events[intent_idx].op is NamedOp.TOOL_INTENT_LOG
    assert journal.events[execute_idx].op is NamedOp.TOOL_EXECUTE
    assert journal.events[intent_idx].payload["args_digest"]
    assert calls == [("read_file", {"path": "a.py"})]


@pytest.mark.ac("SPEC-121526-2cb5/AC-1")
def test_intent_timestamp_ordering_is_strict() -> None:
    journal = TurnOpJournal(attempt_id="att-2")

    def dispatch(_name: str, _args: dict) -> str:
        return "ok"

    execute_tool_with_journal(journal, "read_file", {"path": "b.py"}, dispatch)
    intent_ns = next(e.monotonic_ns for e in journal.events if e.op is NamedOp.TOOL_INTENT_LOG)
    execute_ns = next(e.monotonic_ns for e in journal.events if e.op is NamedOp.TOOL_EXECUTE)
    assert intent_ns <= execute_ns


@pytest.mark.ac("SPEC-121526-2cb5/AC-2")
def test_malformed_json_never_invokes_dispatch() -> None:
    journal = TurnOpJournal(attempt_id="att-3")
    invoked = False

    def dispatch(_name: str, _args: dict) -> str:
        nonlocal invoked
        invoked = True
        return "ok"

    out = execute_tool_with_journal(journal, "write_file", "{not-json", dispatch)
    assert not invoked
    assert "invalid_json" in out
    assert not any(e.op is NamedOp.TOOL_EXECUTE for e in journal.events)


@pytest.mark.ac("SPEC-121526-2cb5/AC-2")
def test_decode_rejects_empty_string_as_truncated_not_empty_dict() -> None:
    result = decode_tool_arguments("")
    assert not result.ok
    assert result.args is None
    assert result.error_code == "truncated"


@pytest.mark.ac("SPEC-121526-2cb5/AC-2")
def test_decode_regression_empty_dict_fallback_would_fail_ac2() -> None:
    """If decode were changed to return ok=True with {}, this test fails."""
    bad = decode_tool_arguments("{not-json")
    assert bad.ok is False
    assert bad.args != {}


@pytest.mark.ac("SPEC-121526-2cb5/AC-3")
def test_identical_tool_call_loop_fails_on_fourth_repeat() -> None:
    journal = TurnOpJournal(attempt_id="att-4")
    args = {"path": "same.py", "content": "x"}

    for _ in range(IDENTICAL_CALL_LIMIT):
        journal.note_tool_call("write_file", args)
    with pytest.raises(IdenticalToolCallLoopError):
        journal.note_tool_call("write_file", args)


@pytest.mark.ac("SPEC-121526-2cb5/AC-3")
def test_different_args_reset_identical_streak() -> None:
    journal = TurnOpJournal(attempt_id="att-5")
    for _ in range(IDENTICAL_CALL_LIMIT + 2):
        journal.note_tool_call("write_file", {"path": "f.py", "content": json.dumps(_)})


@pytest.mark.contract("behavioral")
def test_decode_accepts_only_object_json() -> None:
    assert decode_tool_arguments('["list"]').ok is False
    assert decode_tool_arguments('{"a": 1}').ok is True
