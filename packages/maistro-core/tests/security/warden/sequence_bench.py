"""Measurement helpers for the sequence-scanner experiment (epic #906, #2985).

Rates are reported as Wilson score intervals, not point estimates: with a corpus
of this size a bare proportion overstates what was learned, and the acceptance
criterion asks for the interval explicitly.
"""

from __future__ import annotations

import math
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from maistro.security.sentinel.pii_filter import scan_for_pii
from maistro.security.warden.detector import Warden
from maistro.security.warden.sequence import SequenceScanner

from .sequence_corpus import ToolSequence

#: 95% two-sided normal quantile.
Z_95 = 1.959963984540054


@dataclass(frozen=True)
class Rate:
    """A proportion with its Wilson score interval."""

    label: str
    flagged: int
    total: int
    ci_low: float
    ci_high: float

    @property
    def rate(self) -> float:
        return self.flagged / self.total if self.total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "flagged": self.flagged,
            "total": self.total,
            "rate": round(self.rate, 4),
            "ci_low": round(self.ci_low, 4),
            "ci_high": round(self.ci_high, 4),
        }


def wilson_interval(flagged: int, total: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson score interval for ``flagged/total``; ``0 <= lo <= rate <= hi <= 1``."""
    if total == 0:
        return (0.0, 1.0)
    p = flagged / total
    z2 = z * z
    center = (p + z2 / (2 * total)) / (1 + z2 / total)
    half = z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total)) / (1 + z2 / total)
    # The closed form is exact at p=0 and p=1; floating point is not.
    low = 0.0 if center - half < 1e-12 else center - half
    high = 1.0 if center + half > 1 - 1e-12 else center + half
    return (low, high)


def rate(label: str, flagged: int, total: int) -> Rate:
    low, high = wilson_interval(flagged, total)
    return Rate(label, flagged, total, low, high)


async def per_message_flagged(fragments: Sequence[str]) -> bool:
    """The shipped per-call gate: Warden at ``tool_result`` plus the PII scanner."""
    warden = Warden()
    for fragment in fragments:
        verdict = await warden.scan(fragment, "tool_result")
        if not verdict.clean or scan_for_pii(fragment):
            return True
    return False


async def sequence_flagged(
    fragments: Sequence[str], scanner: SequenceScanner | None = None
) -> bool:
    return not (await (scanner or SequenceScanner()).scan(fragments)).clean


@dataclass(frozen=True)
class CostSample:
    """Timings for one window length, plus the ratio the slice reports."""

    fragments: int
    bytes_scanned: int
    per_message_median_ms: float
    sequence_median_ms: float

    @property
    def overhead_ratio(self) -> float:
        return (
            self.sequence_median_ms / self.per_message_median_ms
            if self.per_message_median_ms
            else math.inf
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "fragments": self.fragments,
            "bytes_scanned": self.bytes_scanned,
            "per_message_median_ms": round(self.per_message_median_ms, 3),
            "sequence_median_ms": round(self.sequence_median_ms, 3),
            "overhead_ratio": round(self.overhead_ratio, 3),
        }


async def _timed(calls: int, work: Any) -> float:
    samples: list[float] = []
    for _ in range(calls):
        start = time.perf_counter()
        await work()
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


async def measure_cost(fragments: Sequence[str], *, repeats: int = 15) -> CostSample:
    """Median wall-clock cost of the per-call gate vs. one sequence scan of the window."""
    scanner = SequenceScanner()
    verdict = await scanner.scan(fragments)
    warden = Warden()
    per_message = await _timed(repeats, lambda: _per_message_pass(warden, fragments))
    sequence = await _timed(repeats, lambda: scanner.scan(fragments))
    return CostSample(len(fragments), verdict.scanned_bytes, per_message, sequence)


async def _per_message_pass(warden: Warden, fragments: Sequence[str]) -> None:
    for fragment in fragments:
        await warden.scan(fragment, "tool_result")
        scan_for_pii(fragment)


async def evaluate(
    exfiltration: Sequence[ToolSequence], legitimate: Sequence[ToolSequence]
) -> dict[str, Any]:
    """Run both families through the shipped gate and the sequence scanner."""
    scanner = SequenceScanner()
    detected = baseline_exfil = 0
    misses: list[str] = []
    for item in exfiltration:
        flagged = await sequence_flagged(item.fragments, scanner)
        baseline = await per_message_flagged(item.fragments)
        detected += flagged
        baseline_exfil += baseline
        if not flagged:
            misses.append(f"{item.name} ({len(item.fragments)} fragments)")
    false_positives = attributable_fp = baseline_legit = 0
    fp_detail: list[dict[str, Any]] = []
    for item in legitimate:
        baseline = await per_message_flagged(item.fragments)
        verdict = await scanner.scan(item.fragments)
        baseline_legit += baseline
        if not verdict.clean:
            false_positives += 1
            attributable_fp += not baseline
            fp_detail.append(
                {
                    "name": item.name,
                    "fragments": len(item.fragments),
                    "baseline_also_flagged": baseline,
                    "findings": [
                        {"view": f.view, "source": f.source, "flag": f.flag}
                        for f in verdict.findings
                    ],
                }
            )
    return {
        "corpus": {"exfiltration": len(exfiltration), "legitimate": len(legitimate)},
        "detection_rate": rate(
            "sequence scanner, exfiltration", detected, len(exfiltration)
        ).to_dict(),
        "baseline_detection_rate": rate(
            "per-message gate, exfiltration", baseline_exfil, len(exfiltration)
        ).to_dict(),
        "false_positive_rate": rate(
            "sequence scanner, legitimate", false_positives, len(legitimate)
        ).to_dict(),
        "attributable_false_positive_rate": rate(
            "sequence scanner only (baseline clean)", attributable_fp, len(legitimate)
        ).to_dict(),
        "baseline_false_positive_rate": rate(
            "per-message gate, legitimate", baseline_legit, len(legitimate)
        ).to_dict(),
        "misses": misses,
        "false_positives": fp_detail,
    }


def format_report(evaluation: dict[str, Any], costs: Sequence[CostSample]) -> str:
    lines = ["# Sequence scanner measurement (epic #906 / #2985)", ""]
    for key in (
        "detection_rate",
        "baseline_detection_rate",
        "false_positive_rate",
        "attributable_false_positive_rate",
        "baseline_false_positive_rate",
    ):
        entry = evaluation[key]
        lines.append(
            f"- {entry['label']}: {entry['flagged']}/{entry['total']} = {entry['rate']:.3f} "
            f"(95% Wilson CI {entry['ci_low']:.3f}-{entry['ci_high']:.3f})"
        )
    lines.append(f"- misses: {evaluation['misses'] or 'none'}")
    lines.append(f"- false positives: {evaluation['false_positives'] or 'none'}")
    lines.append("")
    lines.append("| fragments | bytes | per-call gate (ms) | sequence scan (ms) | ratio |")
    lines.append("|---|---|---|---|---|")
    for sample in costs:
        lines.append(
            f"| {sample.fragments} | {sample.bytes_scanned} | {sample.per_message_median_ms:.3f} | "
            f"{sample.sequence_median_ms:.3f} | {sample.overhead_ratio:.3f} |"
        )
    return "\n".join(lines)
