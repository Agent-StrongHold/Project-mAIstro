"""Job-header-segmented CI failure fingerprinting and trunk-incident triage.

Implements Slice 2D of the Fleet & Factory Builders integration
(ADR-121626-c306 / SPEC-121626-52fd @AC-13):

- :func:`ci_failure_signature`: segments CI findings by ``CI LOG [<job>]``
  headers and extracts normalized ``pip-audit``, ``npm-audit``, ``ledger``,
  and ``test`` failure signatures. Enforces the critical attribution guard so
  advisory tokens (``GHSA-...`` / ``PYSEC-...`` / ``CVE-...``) are extracted
  ONLY from headerless non-test findings or segments whose header matches
  ``pip-audit|supply chain|audit`` — preventing a unit test quoting a CVE in
  an assertion from misclassifying as a dependency advisory.
- :class:`CiFailureClass`, :class:`ObservedCiFailure`,
  :class:`TrunkIncidentVerdict`, :func:`classify_cross_lane_failure`:
  distinguishes trunk incidents (verified dependency advisories or shared
  failure signatures across ``>= shared_lane_threshold`` distinct runs/lanes
  within ``lookback_s``) from PR-specific failures and emits structured
  ``ci.trunk_incident`` Workshop SSE payloads.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

_JOB_HEADER_RE = re.compile(r"^\s*CI\s+LOG\s*\[(?P<header>[^\]]+)\]", re.IGNORECASE)
_PIP_AUDIT_HEADER_RE = re.compile(
    r"(?:\bpip[-_\s]?audit\b|\bsupply[-_\s]?chain\b|\baudit\b)",
    re.IGNORECASE,
)
_NPM_AUDIT_HEADER_RE = re.compile(r"\bnpm[-_\s]?audit\b", re.IGNORECASE)

_ADVISORY_TOKEN_RE = re.compile(
    r"\b(?:GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d{4,})\b",
    re.IGNORECASE,
)
_NPM_AUDIT_TEXT_RE = re.compile(r"\bnpm[-_\s]+audit\b", re.IGNORECASE)
_PYTEST_FAILED_RE = re.compile(r"\bFAILED\s+(?P<nodeid>tests/[^\s:]+(?:::[^\s]+)*)")
_LEDGER_RE = re.compile(
    r"(?P<marker>ratchet:\s*[A-Za-z0-9_./:-]+|unbaselined(?:\s+[A-Za-z0-9_./:-]+)?)",
    re.IGNORECASE,
)


def _segment_findings(findings: Sequence[str]) -> list[tuple[str | None, list[str]]]:
    segments: list[tuple[str | None, list[str]]] = []
    current_header: str | None = None
    current_lines: list[str] = []

    for raw_entry in findings:
        for line in raw_entry.splitlines():
            header_match = _JOB_HEADER_RE.match(line)
            if header_match is not None:
                if current_lines or current_header is not None:
                    segments.append((current_header, current_lines))
                current_header = header_match.group("header").strip()
                current_lines = []
                continue
            stripped = line.strip()
            if stripped:
                current_lines.append(stripped)

    if current_lines or current_header is not None:
        segments.append((current_header, current_lines))
    return segments


def _normalize_advisory_token(token: str) -> str:
    upper = token.upper()
    if upper.startswith("GHSA-"):
        return "GHSA-" + token[5:].lower()
    return upper


def _extract_advisories_from_lines(lines: Sequence[str], *, skip_pytest_lines: bool) -> list[str]:
    found: set[str] = set()
    for line in lines:
        if skip_pytest_lines and _PYTEST_FAILED_RE.search(line):
            continue
        for match in _ADVISORY_TOKEN_RE.finditer(line):
            found.add(_normalize_advisory_token(match.group(0)))
    return sorted(found)


def _collect_headerless_advisories(
    lines: Sequence[str],
    *,
    pip_advisories: set[str],
    npm_advisories: set[str],
) -> None:
    for line in lines:
        if _NPM_AUDIT_TEXT_RE.search(line):
            tokens = _extract_advisories_from_lines([line], skip_pytest_lines=True)
            npm_advisories.update(tokens or ["advisory"])
        elif not _PYTEST_FAILED_RE.search(line):
            pip_advisories.update(_extract_advisories_from_lines([line], skip_pytest_lines=True))


def _collect_line_hits(
    lines: Sequence[str],
    *,
    ledger_hits: set[str],
    test_hits: set[str],
) -> None:
    for line in lines:
        for ledger_match in _LEDGER_RE.finditer(line):
            normalized = re.sub(r"\s+", "-", ledger_match.group("marker").strip().lower())
            ledger_hits.add(normalized)
        for test_match in _PYTEST_FAILED_RE.finditer(line):
            test_hits.add(test_match.group("nodeid").rstrip(".,;"))


def _collect_segment_signals(
    header: str | None,
    lines: Sequence[str],
    *,
    pip_advisories: set[str],
    npm_advisories: set[str],
    ledger_hits: set[str],
    test_hits: set[str],
) -> None:
    is_npm_header = header is not None and bool(_NPM_AUDIT_HEADER_RE.search(header))
    is_pip_audit_header = (
        header is not None and not is_npm_header and bool(_PIP_AUDIT_HEADER_RE.search(header))
    )

    if is_npm_header:
        tokens = _extract_advisories_from_lines(lines, skip_pytest_lines=False)
        npm_advisories.update(tokens or ["advisory"])
    elif is_pip_audit_header:
        pip_advisories.update(_extract_advisories_from_lines(lines, skip_pytest_lines=False))
    elif header is None:
        _collect_headerless_advisories(
            lines,
            pip_advisories=pip_advisories,
            npm_advisories=npm_advisories,
        )

    _collect_line_hits(lines, ledger_hits=ledger_hits, test_hits=test_hits)


def ci_failure_signature(findings: Sequence[str]) -> str | None:
    """Compute a deterministic cross-lane CI failure signature from *findings*.

    Segments *findings* on ``CI LOG [<job header>]`` lines. Dependency advisory
    tokens (``GHSA-...``, ``PYSEC-...``, ``CVE-...``) are attributed to
    ``pip-audit:`` ONLY inside headerless non-test findings or segments whose
    job header matches ``pip-audit|supply chain|audit``.
    """
    segments = _segment_findings(findings)
    if not segments:
        return None

    pip_advisories: set[str] = set()
    npm_advisories: set[str] = set()
    ledger_hits: set[str] = set()
    test_hits: set[str] = set()

    for header, lines in segments:
        _collect_segment_signals(
            header,
            lines,
            pip_advisories=pip_advisories,
            npm_advisories=npm_advisories,
            ledger_hits=ledger_hits,
            test_hits=test_hits,
        )

    if pip_advisories:
        return f"pip-audit:{','.join(sorted(pip_advisories))}"
    if npm_advisories:
        return f"npm-audit:{','.join(sorted(npm_advisories))}"
    if ledger_hits:
        return f"ledger:{','.join(sorted(ledger_hits))}"
    if test_hits:
        return f"test:{','.join(sorted(test_hits))}"
    return None


class CiFailureClass(StrEnum):
    """Cross-lane attribution for a CI failure signature."""

    TRUNK_INCIDENT = "trunk_incident"
    PR_SPECIFIC = "pr_specific"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ObservedCiFailure:
    """One timestamped CI failure observed on a Builders Run or lane."""

    run_id: str
    signature: str
    observed_at: datetime
    lane: str = ""


@dataclass(frozen=True)
class TrunkIncidentVerdict:
    """Structured triage decision with optional ``ci.trunk_incident`` SSE payload."""

    classification: CiFailureClass
    signature: str | None
    affected_lanes: tuple[str, ...]
    reason: str
    stream_event: dict[str, Any] | None = None


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _clean_nonempty_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_observed_timestamp(raw_ts: Any) -> datetime | None:
    if isinstance(raw_ts, datetime):
        return _ensure_utc(raw_ts)
    if not isinstance(raw_ts, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw_ts.strip())
    except ValueError:
        return None
    return _ensure_utc(parsed)


def _coerce_failure(entry: ObservedCiFailure | Mapping[str, Any]) -> ObservedCiFailure | None:
    if isinstance(entry, ObservedCiFailure):
        return entry
    signature = _clean_nonempty_str(entry.get("signature"))
    run_id = _clean_nonempty_str(entry.get("run_id") or entry.get("lane"))
    ts = _parse_observed_timestamp(entry.get("observed_at"))
    if signature is None or run_id is None or ts is None:
        return None
    raw_lane = entry.get("lane")
    lane = raw_lane.strip() if isinstance(raw_lane, str) else ""
    return ObservedCiFailure(
        run_id=run_id,
        signature=signature,
        observed_at=ts,
        lane=lane,
    )


def _collect_matching_lanes(
    recent_failures: Sequence[ObservedCiFailure | Mapping[str, Any]],
    clean_sig: str,
    *,
    cutoff: datetime,
    effective_now: datetime,
) -> tuple[str, ...]:
    matching_lanes: set[str] = set()
    for raw_entry in recent_failures:
        obs = _coerce_failure(raw_entry)
        if obs is None or obs.signature != clean_sig:
            continue
        obs_ts = _ensure_utc(obs.observed_at)
        if cutoff <= obs_ts <= effective_now:
            matching_lanes.add(obs.lane or obs.run_id)
    return tuple(sorted(matching_lanes))


def _build_trunk_incident_verdict(
    clean_sig: str,
    affected: tuple[str, ...],
    *,
    is_advisory: bool,
    lookback_s: float,
    shared_lane_threshold: int,
    effective_now: datetime,
) -> TrunkIncidentVerdict:
    reason = (
        f"Verified dependency advisory signature '{clean_sig}' indicates trunk incident"
        if is_advisory
        else (
            f"Signature '{clean_sig}' shared across {len(affected)} distinct lane(s) "
            f"within {int(lookback_s)}s (threshold={shared_lane_threshold})"
        )
    )
    return TrunkIncidentVerdict(
        classification=CiFailureClass.TRUNK_INCIDENT,
        signature=clean_sig,
        affected_lanes=affected,
        reason=reason,
        stream_event={
            "event": "ci.trunk_incident",
            "signature": clean_sig,
            "affected_lanes": list(affected),
            "lane_count": len(affected),
            "is_dependency_advisory": is_advisory,
            "reason": reason,
            "detected_at": effective_now.isoformat(),
        },
    )


def classify_cross_lane_failure(
    signature: str | None,
    recent_failures: Sequence[ObservedCiFailure | Mapping[str, Any]],
    *,
    lookback_s: float = 3600.0,
    shared_lane_threshold: int = 2,
    now: datetime | None = None,
) -> TrunkIncidentVerdict:
    """Classify *signature* as ``TRUNK_INCIDENT``, ``PR_SPECIFIC``, or ``UNKNOWN``.

    Classifies as :attr:`CiFailureClass.TRUNK_INCIDENT` when:
    1. *signature* carries a verified dependency advisory (``pip-audit:`` or
       ``npm-audit:``), OR
    2. At least ``shared_lane_threshold`` distinct runs/lanes hit the same
       *signature* within ``lookback_s`` seconds of *now*.
    """
    if lookback_s <= 0:
        raise ValueError("lookback_s must be positive")
    if shared_lane_threshold < 1:
        raise ValueError("shared_lane_threshold must be >= 1")

    clean_sig = _clean_nonempty_str(signature)
    if clean_sig is None:
        return TrunkIncidentVerdict(
            classification=CiFailureClass.UNKNOWN,
            signature=None,
            affected_lanes=(),
            reason="No recognizable CI failure signature could be extracted",
        )

    effective_now = now if now is not None else datetime.now(UTC)
    cutoff = effective_now - timedelta(seconds=lookback_s)
    affected = _collect_matching_lanes(
        recent_failures,
        clean_sig,
        cutoff=cutoff,
        effective_now=effective_now,
    )
    is_advisory = clean_sig.startswith(("pip-audit:", "npm-audit:"))

    if is_advisory or len(affected) >= shared_lane_threshold:
        return _build_trunk_incident_verdict(
            clean_sig,
            affected,
            is_advisory=is_advisory,
            lookback_s=lookback_s,
            shared_lane_threshold=shared_lane_threshold,
            effective_now=effective_now,
        )

    return TrunkIncidentVerdict(
        classification=CiFailureClass.PR_SPECIFIC,
        signature=clean_sig,
        affected_lanes=affected,
        reason=(
            f"Signature '{clean_sig}' observed on {len(affected)} lane(s) "
            f"(below trunk threshold {shared_lane_threshold})"
        ),
        stream_event=None,
    )


__all__ = [
    "CiFailureClass",
    "ObservedCiFailure",
    "TrunkIncidentVerdict",
    "ci_failure_signature",
    "classify_cross_lane_failure",
]
