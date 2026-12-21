"""Attempt retrospectives and budgeted prior-attempt prompt injection.

Implements Slice 1B of ADR-121626-c306 / SPEC-121626-52fd:

- :class:`AttemptRetro`: frozen structured retrospective stored on canonical
  ``Attempt`` evidence under :data:`ATTEMPT_RETRO_EVIDENCE_KEY`.
- :func:`parse_attempt_retro`: parses agent-authored 4-section markdown
  retrospectives (``What I tried`` / ``What worked`` / ``What didn't`` /
  ``What might work next``).
- :func:`mine_attempt_retro`: deterministic post-mortem fallback when an
  attempt crashes, times out, or emits no agent retrospective, combining
  bounded read-only ``git diff --stat``, bounded event tail, error text, and
  verifier findings.
- :func:`dedupe_retros` + :func:`render_prior_attempts_context`: newest-first
  deduplication, cross-attempt consensus summary, and graceful line-tier
  trimming (``8 -> 4 -> 2 -> 1``) guaranteeing ``len(rendered) <= max_chars``.
- :func:`retro_telemetry_counts`: pure telemetry counts ready to feed
  ``PackRefinery`` once the parallel Builders harness branch merges.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

ATTEMPT_RETRO_EVIDENCE_KEY = "builders_attempt_retro"
DEFAULT_RETRO_MAX_CHARS = 2500
_MAX_EVENT_TAIL = 12
_GIT_DIFF_TIMEOUT_SECONDS = 5.0
_LINE_TIERS: tuple[int, ...] = (8, 4, 2, 1)
_MAX_ITEM_CHARS = 240

_SECTION_ALIASES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("what_tried", re.compile(r"what\s+i\s+tried", re.IGNORECASE)),
    ("what_worked", re.compile(r"what\s+worked", re.IGNORECASE)),
    ("what_didnt", re.compile(r"what\s+didn['\u2019]?t(?:\s+work)?", re.IGNORECASE)),
    (
        "what_next",
        re.compile(r"what\s+(?:might\s+work\s+next|to\s+try\s+next|next)", re.IGNORECASE),
    ),
)
_BULLET_PREFIX = re.compile(r"^(?:[-*+]\s+|\d+[.)]\s+)")
_HEADING_STRIP = re.compile(r"^[#>*\s_`-]+|[*_`:\s-]+$")

_EDIT_FORMAT_RE = re.compile(
    r"\b(?:patch|hunk|diff|edit|replace|whitespace|indent|search[_\s-]?block|apply)\b",
    re.IGNORECASE,
)
_DECODE_SIGNAL_RE = re.compile(
    r"\b(?:json|decode|parse|parser|syntax|maistro_result|malformed|unexpected token)\b",
    re.IGNORECASE,
)
_TIMEOUT_SIGNAL_RE = re.compile(
    r"\b(?:timeout|timed[_\s-]?out|deadline|budget|max_turns|truncated)\b",
    re.IGNORECASE,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _dedupe_strings(values: Sequence[str], *, limit: int | None = None) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        cleaned = " ".join(str(raw).split()).strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        out.append(cleaned)
        if limit is not None and len(out) >= limit:
            break
    return tuple(out)


@dataclass(frozen=True)
class AttemptRetro:
    """Structured retrospective captured for one canonical Attempt."""

    run_id: str
    attempt_id: str
    outcome: str
    source: Literal["agent", "mined"]
    what_tried: tuple[str, ...] = ()
    what_worked: tuple[str, ...] = ()
    what_didnt: tuple[str, ...] = ()
    what_next: tuple[str, ...] = ()
    files_changed: tuple[str, ...] = ()
    created_at: str = field(default_factory=_utc_now_iso)

    def to_evidence_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dictionary for Attempt evidence."""
        return {
            "run_id": self.run_id,
            "attempt_id": self.attempt_id,
            "outcome": self.outcome,
            "source": self.source,
            "what_tried": list(self.what_tried),
            "what_worked": list(self.what_worked),
            "what_didnt": list(self.what_didnt),
            "what_next": list(self.what_next),
            "files_changed": list(self.files_changed),
            "created_at": self.created_at,
        }

    @classmethod
    def from_evidence_dict(cls, data: Mapping[str, Any]) -> AttemptRetro:
        """Deserialize from canonical Attempt evidence dictionary."""
        raw_source = str(data.get("source", "mined"))
        source: Literal["agent", "mined"] = "agent" if raw_source == "agent" else "mined"
        created_raw = data.get("created_at")
        created_at = (
            str(created_raw).strip()
            if isinstance(created_raw, str) and created_raw.strip()
            else _utc_now_iso()
        )
        return cls(
            run_id=str(data.get("run_id", "")),
            attempt_id=str(data.get("attempt_id", "")),
            outcome=str(data.get("outcome", "")),
            source=source,
            what_tried=_dedupe_strings(_as_str_seq(data.get("what_tried"))),
            what_worked=_dedupe_strings(_as_str_seq(data.get("what_worked"))),
            what_didnt=_dedupe_strings(_as_str_seq(data.get("what_didnt"))),
            what_next=_dedupe_strings(_as_str_seq(data.get("what_next"))),
            files_changed=_dedupe_strings(_as_str_seq(data.get("files_changed"))),
            created_at=created_at,
        )


def _as_str_seq(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [str(item) for item in value if item is not None]
    return []


def _match_section_heading(line: str) -> tuple[str | None, str]:
    """Identify a retro section header line and any inline text after a colon."""
    stripped = line.strip()
    if not stripped:
        return None, ""
    if _BULLET_PREFIX.match(stripped) and not stripped.startswith("**"):
        return None, ""
    colon_idx = stripped.find(":")
    candidate_head = stripped[:colon_idx] if colon_idx != -1 else stripped
    inline_tail = stripped[colon_idx + 1 :].strip() if colon_idx != -1 else ""
    normalized = _HEADING_STRIP.sub("", candidate_head).strip()
    for field_name, pattern in _SECTION_ALIASES:
        if pattern.fullmatch(normalized):
            return field_name, inline_tail.strip("*_` ")
    return None, ""


def parse_attempt_retro(
    text: str,
    *,
    run_id: str,
    attempt_id: str,
    outcome: str,
    files_changed: Sequence[str] = (),
) -> AttemptRetro | None:
    """Parse a 4-section markdown retrospective emitted by an agent.

    Recognizes ``What I tried``, ``What worked``, ``What didn't``, and
    ``What might work next`` headings in markdown heading, bold, or plain
    label forms. Returns ``None`` if no section items are extracted.
    """
    sections: dict[str, list[str]] = {
        "what_tried": [],
        "what_worked": [],
        "what_didnt": [],
        "what_next": [],
    }
    current: str | None = None

    for raw_line in text.splitlines():
        section, inline_tail = _match_section_heading(raw_line)
        if section is not None:
            current = section
            if inline_tail:
                sections[current].append(inline_tail)
            continue
        if current is None:
            continue
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            current = None
            continue
        item = _BULLET_PREFIX.sub("", stripped).strip()
        if item:
            sections[current].append(item)

    if not any(sections.values()):
        return None

    return AttemptRetro(
        run_id=run_id,
        attempt_id=attempt_id,
        outcome=outcome,
        source="agent",
        what_tried=_dedupe_strings(sections["what_tried"]),
        what_worked=_dedupe_strings(sections["what_worked"]),
        what_didnt=_dedupe_strings(sections["what_didnt"]),
        what_next=_dedupe_strings(sections["what_next"]),
        files_changed=_dedupe_strings(list(files_changed)),
    )


def _parse_git_diff_stat(stdout: str) -> tuple[tuple[str, ...], str]:
    files: list[str] = []
    summary_line = ""
    for line in stdout.splitlines():
        if "|" in line:
            path_part = line.split("|", 1)[0].strip()
            if path_part:
                files.append(path_part)
        elif "changed" in line:
            summary_line = " ".join(line.split())
    return _dedupe_strings(files), summary_line


def _git_diff_stat(worktree: Path | None) -> tuple[tuple[str, ...], str]:
    """Run bounded read-only ``git diff --stat`` safely; swallow git failures."""
    if worktree is None or not worktree.exists() or not worktree.is_dir():
        return (), ""
    # SECURITY-REVIEW: Fixed argv list with shell=False and bounded timeout;
    # executes read-only git diff --stat without user-controlled shell syntax.
    try:
        proc = subprocess.run(
            ["git", "-C", str(worktree), "diff", "--stat", "--no-color"],
            capture_output=True,
            text=True,
            timeout=_GIT_DIFF_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return (), ""

    if proc.returncode != 0 or not proc.stdout.strip():
        return (), ""
    return _parse_git_diff_stat(proc.stdout)


_EVENT_LABEL_KEYS: tuple[str, ...] = ("op", "tool", "stage", "event", "type", "name")
_EVENT_DETAIL_KEYS: tuple[str, ...] = ("detail", "target")
_FAILED_EVENT_STATUSES: frozenset[str] = frozenset({"failed", "error", "timed_out", "blocked"})
_OK_EVENT_STATUSES: frozenset[str] = frozenset({"ok", "passed", "completed", "succeeded"})


def _first_event_field(event: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = event.get(key)
        if value:
            return str(value).strip()
    return ""


def _format_event_entry(label: str, detail: str) -> str:
    if label and detail:
        return f"{label}: {detail}"
    return label or detail


def _format_failed_event(*, label: str, entry: str, err: str, status: str) -> str:
    if label and err:
        return f"{label}: {err}"
    return err or f"{entry} ({status})"


def _classify_event_outcome(
    event: Mapping[str, Any],
    *,
    label: str,
    entry: str,
) -> tuple[str | None, str | None]:
    err = str(event.get("error") or "").strip()
    status = str(event.get("status") or "").strip().lower()
    ok_flag = event.get("ok")
    is_failed = bool(err) or ok_flag is False or status in _FAILED_EVENT_STATUSES
    if is_failed:
        return None, _format_failed_event(label=label, entry=entry, err=err, status=status)
    is_ok = ok_flag is True or status in _OK_EVENT_STATUSES
    if entry and is_ok:
        return entry, None
    return None, None


def _extract_event_signals(
    event_tail: Sequence[Mapping[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    tried: list[str] = []
    worked: list[str] = []
    didnt: list[str] = []
    for event in event_tail[-_MAX_EVENT_TAIL:]:
        label = _first_event_field(event, _EVENT_LABEL_KEYS)
        detail = _first_event_field(event, _EVENT_DETAIL_KEYS)
        entry = _format_event_entry(label, detail)
        if entry:
            tried.append(entry)
        worked_item, didnt_item = _classify_event_outcome(event, label=label, entry=entry)
        if didnt_item is not None:
            didnt.append(didnt_item)
        elif worked_item is not None:
            worked.append(worked_item)
    return tried, worked, didnt


def _derive_mined_next_steps(
    *,
    error: str | None,
    verdict_findings: Sequence[str],
    files_changed: Sequence[str],
) -> list[str]:
    next_steps: list[str] = [
        f"Fix verification finding: {finding.strip()}"
        for finding in verdict_findings[:3]
        if finding.strip()
    ]
    if error and error.strip():
        next_steps.append(f"Resolve failure cause: {error.strip()}")
    if files_changed:
        preview = ", ".join(files_changed[:3])
        next_steps.append(f"Inspect changed files ({preview}) before next retry")
    if not next_steps:
        next_steps.append("Inspect attempt logs and narrow reproduction before retrying")
    return next_steps


def mine_attempt_retro(
    *,
    run_id: str,
    attempt_id: str,
    outcome: str,
    worktree: Path | None = None,
    event_tail: Sequence[Mapping[str, Any]] = (),
    error: str | None = None,
    verdict_findings: Sequence[str] = (),
) -> AttemptRetro:
    """Deterministically mine a post-mortem retrospective when agent retro is absent."""
    files_changed, diff_summary = _git_diff_stat(worktree)
    tried, worked, didnt = _extract_event_signals(event_tail)

    if diff_summary:
        tried.append(f"Modified workspace ({diff_summary})")
    elif files_changed:
        tried.append(f"Modified {len(files_changed)} file(s)")
    elif not tried:
        tried.append(f"Executed attempt {attempt_id} (outcome={outcome})")

    if error and error.strip():
        didnt.append(error.strip())
    didnt.extend(finding.strip() for finding in verdict_findings if finding.strip())

    next_steps = _derive_mined_next_steps(
        error=error,
        verdict_findings=verdict_findings,
        files_changed=files_changed,
    )

    return AttemptRetro(
        run_id=run_id,
        attempt_id=attempt_id,
        outcome=outcome,
        source="mined",
        what_tried=_dedupe_strings(tried, limit=8),
        what_worked=_dedupe_strings(worked, limit=8),
        what_didnt=_dedupe_strings(didnt, limit=8),
        what_next=_dedupe_strings(next_steps, limit=6),
        files_changed=files_changed,
    )


def dedupe_retros(retros: Sequence[AttemptRetro]) -> tuple[AttemptRetro, ...]:
    """Deduplicate by ``(run_id, attempt_id)`` preserving newest-first order."""
    ordered = sorted(retros, key=lambda retro: retro.created_at, reverse=True)
    seen: set[tuple[str, str]] = set()
    unique: list[AttemptRetro] = []
    for retro in ordered:
        key = (retro.run_id, retro.attempt_id)
        if key in seen:
            continue
        seen.add(key)
        unique.append(retro)
    return tuple(unique)


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return f"{text[: limit - 3]}..."


def _consensus_lines(retros: Sequence[AttemptRetro]) -> list[str]:
    didnt_counts: dict[str, tuple[int, str]] = {}
    next_counts: dict[str, tuple[int, str]] = {}

    for retro in retros:
        seen_didnt: set[str] = set()
        for item in retro.what_didnt:
            norm = item.lower()
            if norm not in seen_didnt:
                seen_didnt.add(norm)
                count, label = didnt_counts.get(norm, (0, item))
                didnt_counts[norm] = (count + 1, label)
        seen_next: set[str] = set()
        for item in retro.what_next:
            norm = item.lower()
            if norm not in seen_next:
                seen_next.add(norm)
                count, label = next_counts.get(norm, (0, item))
                next_counts[norm] = (count + 1, label)

    lines: list[str] = []
    for count, label in sorted(didnt_counts.values(), key=lambda pair: (-pair[0], pair[1])):
        if count >= 2:
            lines.append(f"- Repeated blocker ({count}x): {_clip(label, _MAX_ITEM_CHARS)}")
    for count, label in sorted(next_counts.values(), key=lambda pair: (-pair[0], pair[1])):
        if count >= 2:
            lines.append(f"- Repeated next step ({count}x): {_clip(label, _MAX_ITEM_CHARS)}")
    return lines[:6]


def _render_entry(retro: AttemptRetro, *, max_body_lines: int) -> str:
    header = (
        f"### Attempt {retro.attempt_id} "
        f"(run={retro.run_id}, outcome={retro.outcome}, source={retro.source})"
    )
    body: list[str] = []
    for prefix, items in (
        ("Didn't", retro.what_didnt),
        ("Next", retro.what_next),
        ("Worked", retro.what_worked),
        ("Tried", retro.what_tried),
    ):
        for item in items:
            body.append(f"- {prefix}: {_clip(item, _MAX_ITEM_CHARS)}")
    if retro.files_changed:
        body.append(f"- Files: {_clip(', '.join(retro.files_changed), _MAX_ITEM_CHARS)}")
    selected = body[:max_body_lines]
    return "\n".join([header, *selected]) if selected else header


def _assemble_context(
    entries: Sequence[AttemptRetro],
    *,
    tier: int,
    consensus_block: str,
) -> str:
    parts = ["## Prior Attempts Context"]
    if consensus_block:
        parts.append(consensus_block)
    for retro in entries:
        parts.append(_render_entry(retro, max_body_lines=tier))
    return "\n\n".join(parts)


def render_prior_attempts_context(
    retros: Sequence[AttemptRetro],
    *,
    max_chars: int = DEFAULT_RETRO_MAX_CHARS,
) -> str:
    """Render newest-first prior attempts + consensus within ``max_chars``.

    Applies graceful line-tier trimming (``8 -> 4 -> 2 -> 1`` lines per entry)
    before dropping oldest entries, and strictly enforces
    ``len(result) <= max(0, max_chars)``. Returns ``""`` when empty.
    """
    if not retros or max_chars <= 0:
        return ""

    ordered = dedupe_retros(retros)
    consensus_items = _consensus_lines(ordered)
    consensus_block = (
        "\n".join(["### Cross-Attempt Consensus", *consensus_items]) if consensus_items else ""
    )

    for tier in _LINE_TIERS:
        candidate = _assemble_context(ordered, tier=tier, consensus_block=consensus_block)
        if len(candidate) <= max_chars:
            return candidate

    # Drop oldest entries at minimum tier (1 line) until within budget.
    for count in range(len(ordered) - 1, 0, -1):
        candidate = _assemble_context(ordered[:count], tier=1, consensus_block=consensus_block)
        if len(candidate) <= max_chars:
            return candidate

    # If consensus alone pushes the single newest entry over budget, drop consensus first.
    newest_only = _assemble_context(ordered[:1], tier=1, consensus_block="")
    if len(newest_only) <= max_chars:
        return newest_only

    return _clip(newest_only, max_chars)


def _accumulate_retro_telemetry(
    retro: AttemptRetro,
    *,
    didnt_attempt_counts: dict[str, int],
) -> tuple[int, int, int]:
    edit_format_signals = 0
    decode_signals = 0
    timeout_signals = 1 if _TIMEOUT_SIGNAL_RE.search(retro.outcome) else 0
    seen_norm: set[str] = set()
    for item in retro.what_didnt:
        norm = item.lower()
        if norm not in seen_norm:
            seen_norm.add(norm)
            didnt_attempt_counts[norm] = didnt_attempt_counts.get(norm, 0) + 1
        edit_format_signals += int(bool(_EDIT_FORMAT_RE.search(item)))
        decode_signals += int(bool(_DECODE_SIGNAL_RE.search(item)))
        timeout_signals += int(bool(_TIMEOUT_SIGNAL_RE.search(item)))
    return edit_format_signals, decode_signals, timeout_signals


def retro_telemetry_counts(retros: Sequence[AttemptRetro]) -> dict[str, int]:
    """Compute pure telemetry counts over deduplicated retrospectives for PackRefinery."""
    ordered = dedupe_retros(retros)
    agent_count = sum(1 for r in ordered if r.source == "agent")
    mined_count = sum(1 for r in ordered if r.source == "mined")

    didnt_attempt_counts: dict[str, int] = {}
    edit_format_signals = 0
    decode_signals = 0
    timeout_signals = 0

    for retro in ordered:
        edit_delta, decode_delta, timeout_delta = _accumulate_retro_telemetry(
            retro,
            didnt_attempt_counts=didnt_attempt_counts,
        )
        edit_format_signals += edit_delta
        decode_signals += decode_delta
        timeout_signals += timeout_delta

    repeated_error_patterns = sum(1 for count in didnt_attempt_counts.values() if count >= 2)
    return {
        "total_retros": len(ordered),
        "agent_retros": agent_count,
        "mined_retros": mined_count,
        "repeated_error_patterns": repeated_error_patterns,
        "edit_format_signals": edit_format_signals,
        "decode_signals": decode_signals,
        "timeout_signals": timeout_signals,
    }
