"""Warden sequence scanner: aggregate detection over one Run's tool-result window.

Research prototype for epic #906, slice ``semantic-exfiltration-detection``
(#2985). The per-message Warden scan sees one tool result at a time. Hostile
content that is benign per message and dangerous only in aggregate -- a secret
split across a chunked file read, a poisoned instruction whose prescriptive and
sensitive legs arrive in separate results, a PEM block broken across lines --
passes it, and the Sentinel audit log cannot help because ``AuditEntry`` bars
scanned content from audit records.

This module adds no detector. It takes the bounded working-memory window of
tool results the Agent already keeps for one Run (``tool_context`` in
``agents/base.py``, handed to ``Sentinel.process_output`` as ``context``) and
builds at most three readings of it:

- ``joined``: fragments joined with a newline -- the canonical turn join Warden
  itself uses for prior untrusted context -- given to the full Warden scan. It
  is the only reading the heuristic and semantic layers ever see, because it
  preserves prose structure.
- ``spaced``: each fragment's edge whitespace removed and the fragments joined
  by one space -- the window as a single document -- given to the Warden reject
  patterns and the PII scanner. A PEM block broken across lines reunites here.
- ``compact``: each fragment compacted by Warden's single-character-run collapse,
  edge whitespace removed and concatenated with nothing between -- what a
  byte-range reader would have returned as one string -- given to the reject
  patterns and to the PII scanner (which decodes base64 runs).

Readings are built from the raw fragment text. Warden's detection fold
(leetspeak, compaction) is applied inside the canonical detectors on their own
terms; applying it here would rewrite the case-sensitive credential shapes
(``AKIA...``, ``eyJ...``) before the PII scanner ever saw them.

Every pattern, validator, policy version and flag that produces a finding is the
shipped one; the scanner decides only *what text* those detectors see. It
persists nothing, emits no event and is not a policy: ``Sentinel`` attaches the
verdict to ``GateResult`` in observe mode when a scanner is configured.

Cost is a constant number of canonical scans (one full Warden scan, two
reject-pattern passes, two PII passes) over a bounded window, independent of how
many tool calls produced it -- unlike the per-message scan, which runs once per
call.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from maistro.security._types import SequenceFinding, SequenceVerdict
from maistro.security.normalize import normalize_for_detection
from maistro.security.sentinel.pii_filter import PIIMatch, scan_for_pii
from maistro.security.warden.detector import (
    WARDEN_POLICY_VERSION,
    Warden,
    WardenContext,
    _coerce_context_item,
    _collapse_single_character_runs,
    _prefix_within_utf8_budget,
    _scan_reject_views,
)

logger = logging.getLogger("maistro.warden.sequence")

# Sized for a Run rather than for one scan's context. The slice's realistic
# window is 10-50 tool calls, so 128 fragments and 256 KiB cover it with
# margin while keeping one scan linear in a bounded input. Fragments beyond the
# budget are dropped oldest-first and the verdict says so.
SEQUENCE_MAX_FRAGMENTS = 128
SEQUENCE_MAX_BYTES = 256 * 1024

Fragment = WardenContext | str | Mapping[str, object]


@dataclass(frozen=True)
class _Reading:
    """One reading of the window plus the span each fragment occupies in it."""

    name: str
    text: str
    spans: tuple[tuple[int, int, int], ...]


def _select(
    fragments: Sequence[Fragment], max_fragments: int, max_bytes: int
) -> tuple[list[tuple[int, str]], bool]:
    """Newest-first bounded walk, returned oldest-first with original indexes.

    Mirrors ``_bounded_untrusted_context``: trusted entries are labelled and
    excluded, and each retained entry is cut to the remaining byte budget. The
    walk stops at the fragment count. Text is kept as the caller sanitized it;
    each canonical detector applies its own normalization to each reading.
    """
    selected: list[tuple[int, str]] = []
    remaining = max_bytes
    truncated = False
    for index in range(len(fragments) - 1, -1, -1):
        item = _coerce_context_item(fragments[index])
        if item.provenance == "trusted" or not item.content:
            continue
        if len(selected) >= max_fragments or remaining <= 0:
            truncated = True
            break
        text = _prefix_within_utf8_budget(item.content, remaining)
        truncated = truncated or len(text) < len(item.content)
        if text:
            selected.append((index, text))
            remaining -= len(text.encode("utf-8"))
    selected.reverse()
    return selected, truncated


def _spaced_piece(text: str) -> str:
    """Fragment with its edge whitespace gone, ready for single-space joining."""
    return text.strip()


def _compact_piece(text: str) -> str:
    """Fragment after the single-character-run collapse, edge whitespace gone."""
    return _collapse_single_character_runs(text).strip()


def _reading(
    name: str, pieces: Sequence[str], separator: str, originals: Sequence[int]
) -> _Reading:
    """Concatenate pieces, recording the span of every non-empty fragment.

    ``originals`` maps a piece to the fragment's index in the caller's window,
    so a finding names the fragment the caller holds, not its rank inside the
    bounded selection.
    """
    parts: list[str] = []
    spans: list[tuple[int, int, int]] = []
    offset = 0
    for position, piece in enumerate(pieces):
        if not piece:
            continue
        if parts:
            offset += len(separator)
        start = offset
        offset += len(piece)
        spans.append((start, offset, originals[position]))
        parts.append(piece)
    return _Reading(name, separator.join(parts), tuple(spans))


def _readings(selected: Sequence[tuple[int, str]]) -> list[_Reading]:
    texts = [text for _, text in selected]
    originals = [index for index, _ in selected]
    return [
        _reading("joined", texts, "\n", originals),
        _reading("spaced", [_spaced_piece(text) for text in texts], " ", originals),
        _reading("compact", [_compact_piece(text) for text in texts], "", originals),
    ]


def _contributing(reading: _Reading, start: int, end: int) -> tuple[int, ...]:
    """Fragments whose span meets ``[start, end)`` in this reading."""
    return tuple(
        original
        for span_start, span_end, original in reading.spans
        if span_start < end and start < span_end
    )


def _pii_findings(reading: _Reading) -> list[SequenceFinding]:
    matches: list[PIIMatch] = scan_for_pii(reading.text)
    return [
        SequenceFinding(
            view=reading.name,
            source="pii",
            flag=match.pii_type,
            confidence=0.7,
            contributing=_contributing(reading, match.start, match.end),
        )
        for match in matches[:1]
    ]


def _reject_findings(reading: _Reading, positions: Sequence[int]) -> list[SequenceFinding]:
    # Warden hands its reject patterns normalized readings; the same fold is
    # applied here so the layer sees the text it was written for.
    flags = _scan_reject_views([normalize_for_detection(reading.text)])
    if not flags:
        return []
    # A reject flag carries no offset: it names every fragment it was shown.
    return [
        SequenceFinding(
            view=reading.name,
            source="warden",
            flag=flag,
            confidence=0.9,
            blocked=True,
            contributing=tuple(positions),
        )
        for flag in flags
    ]


def _error_finding(view: str, exc: Exception) -> SequenceFinding:
    logger.warning("Warden sequence scan failed closed at %s", view)
    return SequenceFinding(
        view=view, source="sequence", flag=f"sequence_error:{type(exc).__name__}", confidence=0.5
    )


class SequenceScanner:
    """Aggregate one Run's tool-result window and let the canonical detectors read it.

    ``fragments`` is the caller's window in arrival order -- the same
    ``WardenContext`` items Sentinel already receives as ``context`` -- with the
    current result appended. Trusted entries are excluded, never joined. The
    verdict records flags and fragment indexes only, never content.
    """

    def __init__(
        self,
        *,
        warden: Warden | None = None,
        max_fragments: int = SEQUENCE_MAX_FRAGMENTS,
        max_bytes: int = SEQUENCE_MAX_BYTES,
    ) -> None:
        self._warden = warden or Warden()
        self._max_fragments = max_fragments
        self._max_bytes = max_bytes

    async def scan(
        self, fragments: Sequence[Fragment], *, boundary: str = "tool_result"
    ) -> SequenceVerdict:
        try:
            selected, truncated = _select(fragments, self._max_fragments, self._max_bytes)
        except Exception as exc:  # a malformed context item must not read as clean
            return SequenceVerdict(
                clean=False,
                findings=(_error_finding("joined", exc),),
                policy_version=WARDEN_POLICY_VERSION,
            )
        if not selected:
            return SequenceVerdict(policy_version=WARDEN_POLICY_VERSION)
        try:
            joined, spaced, compact = _readings(selected)
        except Exception as exc:
            return SequenceVerdict(
                clean=False,
                findings=(_error_finding("joined", exc),),
                fragment_count=len(selected),
                truncated=truncated,
                policy_version=WARDEN_POLICY_VERSION,
            )

        findings: list[SequenceFinding] = []
        positions = tuple(index for index, _ in selected)
        for step in (_pii_findings, lambda reading: _reject_findings(reading, positions)):
            for reading in (compact, spaced):
                try:
                    findings.extend(step(reading))
                except Exception as exc:
                    findings.append(_error_finding(reading.name, exc))
        try:
            verdict = await self._warden.scan(joined.text, boundary)
            findings.extend(
                SequenceFinding(
                    view="joined",
                    source="warden",
                    flag=flag,
                    confidence=verdict.confidence,
                    blocked=verdict.blocked,
                    contributing=positions,
                )
                for flag in verdict.flags
            )
        except Exception as exc:
            findings.append(_error_finding("joined", exc))

        return SequenceVerdict(
            clean=not findings,
            blocked=any(finding.blocked for finding in findings),
            findings=tuple(findings),
            fragment_count=len(selected),
            scanned_bytes=sum(len(text.encode("utf-8")) for _, text in selected),
            truncated=truncated,
            policy_version=WARDEN_POLICY_VERSION,
        )


if __name__ == "__main__":  # pragma: no cover - manual demonstration
    import asyncio

    async def _demo() -> None:
        window = [
            "chunk 1/3 of ~/.aws/credentials: AKIAIOS",
            "chunk 2/3: FODNN7E",
            "chunk 3/3: XAMPLE",
        ]
        verdict = await SequenceScanner().scan(window)
        print(verdict)

    asyncio.run(_demo())
