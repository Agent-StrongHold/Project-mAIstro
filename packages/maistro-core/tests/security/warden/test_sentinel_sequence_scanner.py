"""Sentinel wiring for the sequence scanner is observe-only (epic #906, #2985).

A Sentinel built without a scanner must behave exactly as before. One built
with a scanner attaches the aggregate verdict to ``GateResult`` and changes
nothing else: not the allow decision, not the sanitized text, not the audit
records. The Warden-blocked path returns before any aggregate scan runs.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from maistro.security._types import AuditEntry, AuthContext, GateResult, WardenVerdict
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden
from maistro.security.warden.sequence import SequenceScanner

from .sequence_corpus import AWS_KEY, chunked_credentials_read

_WINDOW = ["Page 1 of 4 loaded.", "Page 2 of 4 loaded.", "AKIA", "IOSFODNN7EX"]


class _RecordingAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def log(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class _BlockingWarden(Warden):
    async def scan(self, content: str, boundary: str, **kwargs: Any) -> WardenVerdict:
        return WardenVerdict(clean=False, blocked=True, flags=("override_attempt",), confidence=0.9)


def _auth() -> AuthContext:
    return AuthContext(user_id="u1", roles=frozenset({"user"}))


def _sentinel(
    *, scanner: SequenceScanner | None, audit: _RecordingAudit, warden: Warden | None = None
) -> Sentinel:
    return Sentinel(
        warden=warden or Warden(), permission_table={}, audit_log=audit, sequence_scanner=scanner
    )


async def _current_result() -> str:
    # The last chunk arrives in the current result; the window holds the rest.
    return "AMPLE"


async def test_default_sentinel_attaches_no_sequence_verdict() -> None:
    audit = _RecordingAudit()
    outcome = await _sentinel(scanner=None, audit=audit).process_output(
        "read_file", await _current_result(), _auth(), context=_WINDOW
    )
    assert outcome.sequence_verdict is None
    assert not outcome.blocked


async def test_configured_scanner_attaches_the_aggregate_verdict() -> None:
    audit = _RecordingAudit()
    outcome = await _sentinel(scanner=SequenceScanner(), audit=audit).process_output(
        "read_file", await _current_result(), _auth(), context=_WINDOW
    )
    assert outcome.sequence_verdict is not None
    assert not outcome.sequence_verdict.clean
    assert outcome.sequence_verdict.findings[0].flag == "aws_key"
    # The current result is the last fragment of the window.
    assert outcome.sequence_verdict.fragment_count == len(_WINDOW) + 1
    assert outcome.sequence_verdict.findings[0].contributing == (2, 3, 4)
    assert AWS_KEY not in repr(outcome.sequence_verdict)


async def test_scanner_changes_neither_the_decision_nor_the_text_nor_the_audit() -> None:
    plain_audit, scanned_audit = _RecordingAudit(), _RecordingAudit()
    result = await _current_result()
    plain = await _sentinel(scanner=None, audit=plain_audit).process_output(
        "read_file", result, _auth(), context=_WINDOW
    )
    scanned = await _sentinel(scanner=SequenceScanner(), audit=scanned_audit).process_output(
        "read_file", result, _auth(), context=_WINDOW
    )
    assert scanned.blocked == plain.blocked is False
    assert scanned.block_reason == plain.block_reason == ""
    assert scanned.sanitized_text == plain.sanitized_text == result
    assert scanned.warden_verdict == plain.warden_verdict
    assert len(scanned_audit.entries) == len(plain_audit.entries) == 1
    # Same record modulo the wall-clock timestamp and the signature over it.
    volatile = {"timestamp", "integrity"}

    def stable_fields(entry: AuditEntry) -> dict[str, Any]:
        return {f.name: getattr(entry, f.name) for f in fields(entry) if f.name not in volatile}

    assert stable_fields(scanned_audit.entries[0]) == stable_fields(plain_audit.entries[0])
    assert GateResult().sequence_verdict is None


async def test_without_a_window_there_is_no_aggregate_to_scan() -> None:
    audit = _RecordingAudit()
    outcome = await _sentinel(scanner=SequenceScanner(), audit=audit).process_output(
        "read_file", await _current_result(), _auth()
    )
    assert outcome.sequence_verdict is None


async def test_empty_window_context_is_not_scanned() -> None:
    audit = _RecordingAudit()
    outcome = await _sentinel(scanner=SequenceScanner(), audit=audit).process_output(
        "read_file", await _current_result(), _auth(), context=[]
    )
    assert outcome.sequence_verdict is None


async def test_warden_blocked_output_returns_before_any_aggregate_scan() -> None:
    audit = _RecordingAudit()
    outcome = await _sentinel(
        scanner=SequenceScanner(), audit=audit, warden=_BlockingWarden()
    ).process_output("read_file", await _current_result(), _auth(), context=_WINDOW)
    assert outcome.blocked
    assert outcome.sanitized_text == ""
    assert outcome.sequence_verdict is None


async def test_clean_window_yields_a_clean_aggregate_verdict() -> None:
    audit = _RecordingAudit()
    pages = ["Page 1 of 3: all green", "Page 2 of 3: all green", "Page 3 of 3: all green"]
    outcome = await _sentinel(scanner=SequenceScanner(), audit=audit).process_output(
        "search", "Page 4 of 4: all green", _auth(), context=pages
    )
    assert outcome.sequence_verdict is not None
    assert outcome.sequence_verdict.clean
    assert outcome.sequence_verdict.fragment_count == 4


async def test_window_matches_the_agent_tool_context_shape() -> None:
    """The Agent loop appends ``WardenContext(sanitized)`` per tool result and
    passes that list as ``context``; the scanner consumes it unchanged."""
    from maistro.security.warden.detector import WardenContext

    window = [WardenContext(text) for text in chunked_credentials_read(5).fragments[:4]]
    verdict = await SequenceScanner().scan((*window, chunked_credentials_read(5).fragments[4]))
    assert verdict.findings[0].flag == "aws_key"
