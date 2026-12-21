"""Realized Invocation telemetry and replay-corpus substrate (#2975, epic #905).

A measurement layer over the governed Binding -> Invocation path. The #905
contract metrics (throughput, tail latency, cost per model entry) must be
reportable from canonical Invocation records -- never from side logs or
simulator tables -- and the #934/#935 fleet procedures consume replay
fixtures built from the same records.

Everything here is read-only:

- no routing authority is touched (``CostAwareRouter`` and the registry are
  not imported, consulted, or changed);
- no model egress is performed, so ``quality/model-egress.json`` gains no
  row and its two-way ratchet stays intact;
- ``Invocation.status`` remains the single terminal-outcome authority -- this
  layer reads it beside ``usage`` instead of duplicating it into a second
  writable field, so the two cannot diverge.

Field discipline follows the ``cost_cents`` precedent: a measurement that was
not taken is absent (``None``), never zero. Rows without extracted usage
carry no tokens/cost/duration; the corpus extractor emits them with the
identity and outcome the canonical record does carry (model identity falls
back to the resolved Binding's provider name).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from maistro.capabilities.invocation import (
    TERMINAL_INVOCATION_STATUSES,
    Invocation,
    InvocationStatus,
    InvocationUsage,
)


class ReplayFixtureRow(BaseModel):
    """One replay-fixture row: the #934/#935 fixture tuple from one Invocation.

    The fixture fields the fleet procedures name are ``task_class`` (the
    canonical capability the resolved Binding declared), ``model`` (with
    ``model_version``/``provider`` provenance), the measured token units, and
    the terminal ``outcome``. ``duration_ms`` is the lifecycle-measured
    realized call window and is absent when the record carries no measured
    usage. ``task_id`` names the logical work item (stable across model
    attempts and Attempt retries), while ``invocation_id`` names the physical
    call -- so a fixture row can always be traced back to the canonical
    record that produced it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    task_class: str
    model: str
    outcome: Literal["completed", "failed", "unknown"]
    invocation_id: str
    run_id: str
    workspace_id: str = ""
    project_id: str = ""
    model_version: str = ""
    provider: str = ""
    input_units: int | None = None
    output_units: int | None = None
    cost_cents: float | None = None
    duration_ms: float | None = None
    # Whether the canonical request payload declared tools. Canonical
    # records carry no reasoning declaration, so there is deliberately no
    # reasoning flag: consumers must not infer one.
    tool_use: bool = False  # noqa: vulture - fixture field, read by the #934/#935 replay loaders and tests
    finished_at: datetime | None = None

    @model_validator(mode="after")  # noqa: vulture - pydantic model_validator hook, invoked by the framework
    def _validate_row(self) -> ReplayFixtureRow:
        if not self.task_id.strip():
            raise ValueError("task_id must be a non-empty string")
        if not self.task_class.strip():
            raise ValueError("task_class must be a non-empty string")
        if not self.model.strip():
            raise ValueError("model must be a non-empty string")
        if not self.invocation_id.strip():
            raise ValueError("invocation_id must be a non-empty string")
        if not self.run_id.strip():
            raise ValueError("run_id must be a non-empty string")
        for field in ("input_units", "output_units"):
            value = getattr(self, field)
            if value is not None and value < 0:
                raise ValueError(f"{field} cannot be negative")
        for field in ("cost_cents", "duration_ms"):
            value = getattr(self, field)
            if value is not None and (value < 0 or not math.isfinite(value)):
                raise ValueError(f"{field} must be finite and nonnegative")
        return self


def _request_tool_use(request: Any) -> bool:
    """Whether the canonical request payload declared tools.

    Durable stores persist the request as a JSON payload; in-memory stores
    keep the caller's object. Both shapes are read here rather than guessing
    one -- and anything unreadable declares no tools.
    """

    if isinstance(request, dict):
        return bool(request.get("tools"))
    tools = getattr(request, "tools", None)
    return bool(tools)


def _usage_or_none(invocation: Invocation) -> InvocationUsage | None:
    usage = invocation.usage
    return usage if isinstance(usage, InvocationUsage) else None


def _fixture_row(invocation: Invocation) -> ReplayFixtureRow | None:
    """The fixture row for one terminal Invocation, or None for non-terminal.

    ``task_id`` derives from the Invocation's logical work identity (run,
    effect scope, effect key) rather than the physical row, so the attempts
    one logical task received -- across models under fallback, or across
    Attempts under retry -- regenerate under one stable task identity. That
    grouping is what lets a replay corpus cover the (task, model) cross
    product an experiment produces. ``model`` falls back to the resolved
    Binding's provider name when the provider reported no usage (a failed
    attempt bills no tokens but still selected a model).
    """

    if invocation.status not in TERMINAL_INVOCATION_STATUSES:
        return None
    usage = _usage_or_none(invocation)
    if invocation.status is InvocationStatus.COMPLETED:
        outcome: Literal["completed", "failed", "unknown"] = "completed"
    elif invocation.status is InvocationStatus.FAILED:
        outcome = "failed"
    else:
        outcome = "unknown"
    logical_scope = invocation.effect_scope or invocation.node_run_id or ""
    return ReplayFixtureRow(
        task_id=(f"task-{invocation.run_id}:{logical_scope}:{invocation.effect_key}"),
        task_class=invocation.binding.capability,
        model=(
            usage.model if usage is not None and usage.model else invocation.binding.provider_name
        ),
        outcome=outcome,
        invocation_id=invocation.invocation_id,
        run_id=invocation.run_id,
        workspace_id=invocation.workspace_id,
        project_id=invocation.project_id,
        model_version=usage.model_version if usage is not None else "",
        provider=usage.provider if usage is not None else "",
        input_units=usage.input_units if usage is not None else None,
        output_units=usage.output_units if usage is not None else None,
        cost_cents=usage.cost_cents if usage is not None else None,
        duration_ms=usage.duration_ms if usage is not None else None,
        tool_use=_request_tool_use(invocation.request),
        finished_at=invocation.finished_at,
    )


def extract_replay_corpus(invocations: Iterable[Invocation]) -> list[ReplayFixtureRow]:
    """Turn terminal Invocations into sorted replay-fixture rows.

    Pure and deterministic: the same records regenerate the same corpus,
    sorted by (task_id, model, invocation_id), so a re-extraction is
    byte-identical. Non-terminal rows are skipped -- a replay fixture names a
    realized outcome, and a CREATED/RUNNING record has none yet.
    """

    rows = [row for invocation in invocations if (row := _fixture_row(invocation)) is not None]
    rows.sort(key=lambda row: (row.task_id, row.model, row.invocation_id))
    return rows


def write_corpus(rows: Iterable[ReplayFixtureRow], path: Path) -> None:
    """Write fixture rows as JSON Lines (one JSON object per line).

    Reproducible: rows in, rows out, in the given order -- pairing with
    :func:`extract_replay_corpus` regenerates byte-identical corpora.
    """

    payload = "".join(f"{row.model_dump_json()}\n" for row in rows)
    path.write_text(payload, encoding="utf-8")


def read_corpus(path: Path) -> list[ReplayFixtureRow]:
    """Read back a corpus written by :func:`write_corpus`."""

    rows: list[ReplayFixtureRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(ReplayFixtureRow.model_validate_json(line))
    return rows


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile; ``None`` when nothing was measured.

    Same rank formula as the fleet bench's ``_percentile`` so canonical
    telemetry and bench reports aggregate identically; the only difference is
    the empty case, which is absent here instead of a fabricated 0.
    """

    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[max(index, 0)]


class ModelEntryMetrics(BaseModel):
    """Per-model-entry metrics for the #905 measurement contract.

    Keyed on the (provider, model) registry-entry identity -- per model
    *entry*, never a gateway aggregate. Counts are partitioned by terminal
    outcome; token/cost totals sum only measured usage; latency percentiles
    aggregate only lifecycle-measured durations. ``throughput_per_sec`` is
    completed Invocations over the entry's own observed span (first start to
    last finish); a single-instant or unmeasured window reports ``None``
    rather than an infinite or zero throughput.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    model: str
    task_classes: tuple[str, ...] = ()  # noqa: vulture - report surface, read by the #905 measurement consumers and tests
    completed: int = 0
    failed: int = 0
    unknown: int = 0
    input_units_total: int | None = None
    output_units_total: int | None = None
    cost_cents_total: float | None = None
    measured_calls: int = 0  # noqa: vulture - report surface, read by the #905 measurement consumers and tests
    duration_p50_ms: float | None = None  # noqa: vulture - report surface, read by the #905 measurement consumers and tests
    duration_p95_ms: float | None = None  # noqa: vulture - report surface, read by the #905 measurement consumers and tests
    duration_p99_ms: float | None = None  # noqa: vulture - report surface, read by the #905 measurement consumers and tests
    observed_span_ms: float | None = None  # noqa: vulture - report surface, read by the #905 measurement consumers and tests
    throughput_per_sec: float | None = None  # noqa: vulture - report surface, read by the #905 measurement consumers and tests

    @model_validator(mode="after")  # noqa: vulture - pydantic model_validator hook, invoked by the framework
    def _validate_metrics(self) -> ModelEntryMetrics:
        if self.input_units_total is not None and self.input_units_total < 0:
            raise ValueError("input_units_total cannot be negative")
        if self.output_units_total is not None and self.output_units_total < 0:
            raise ValueError("output_units_total cannot be negative")
        if self.cost_cents_total is not None and (
            self.cost_cents_total < 0 or not math.isfinite(self.cost_cents_total)
        ):
            raise ValueError("cost_cents_total must be finite and nonnegative")
        return self


class _Accumulator:
    """Mutable build state for one model entry, frozen into the model."""

    def __init__(self, provider: str, model: str) -> None:
        self.provider = provider
        self.model = model
        self.classes: set[str] = set()
        self.completed = 0
        self.failed = 0
        self.unknown = 0
        self.input_total: int | None = None
        self.output_total: int | None = None
        self.cost_total: float | None = None
        self.durations: list[float] = []
        self.first_start: datetime | None = None
        self.last_finish: datetime | None = None

    def add(self, invocation: Invocation) -> None:
        self.classes.add(invocation.binding.capability)
        if invocation.status is InvocationStatus.COMPLETED:
            self.completed += 1
        elif invocation.status is InvocationStatus.FAILED:
            self.failed += 1
        else:
            self.unknown += 1
        usage = _usage_or_none(invocation)
        if usage is not None:
            self.input_total = (self.input_total or 0) + usage.input_units
            self.output_total = (self.output_total or 0) + usage.output_units
            if usage.cost_cents is not None:
                self.cost_total = (self.cost_total or 0.0) + usage.cost_cents
            if usage.duration_ms is not None:
                self.durations.append(usage.duration_ms)
        if invocation.started_at is not None:
            self.first_start = (
                invocation.started_at
                if self.first_start is None
                else min(self.first_start, invocation.started_at)
            )
        if invocation.finished_at is not None:
            self.last_finish = (
                invocation.finished_at
                if self.last_finish is None
                else max(self.last_finish, invocation.finished_at)
            )

    def build(self) -> ModelEntryMetrics:
        span_ms: float | None = None
        throughput: float | None = None
        if self.first_start is not None and self.last_finish is not None:
            span_ms = (self.last_finish - self.first_start).total_seconds() * 1000.0
            if span_ms > 0 and self.completed > 0:
                throughput = self.completed / (span_ms / 1000.0)
        return ModelEntryMetrics(
            provider=self.provider,
            model=self.model,
            task_classes=tuple(sorted(self.classes)),
            completed=self.completed,
            failed=self.failed,
            unknown=self.unknown,
            input_units_total=self.input_total,
            output_units_total=self.output_total,
            cost_cents_total=self.cost_total,
            measured_calls=len(self.durations),
            duration_p50_ms=percentile(self.durations, 50),
            duration_p95_ms=percentile(self.durations, 95),
            duration_p99_ms=percentile(self.durations, 99),
            observed_span_ms=span_ms,
            throughput_per_sec=throughput,
        )


def _entry_key(invocation: Invocation) -> tuple[str, str]:
    """The (provider, model) registry-entry identity of one Invocation.

    Same fallback as the fixture rows: a terminal call that reported no usage
    still selected a model, and the resolved Binding names it.
    """

    usage = _usage_or_none(invocation)
    model = usage.model if usage is not None and usage.model else invocation.binding.provider_name
    provider = usage.provider if usage is not None else ""
    return (provider, model)


def report_per_model_entry(invocations: Iterable[Invocation]) -> list[ModelEntryMetrics]:
    """Aggregate terminal Invocations per model entry, deterministically.

    Non-terminal rows contribute nothing (no realized outcome yet). Entries
    are returned sorted by (provider, model) so repeated reports over the
    same records are identical.
    """

    accumulators: dict[tuple[str, str], _Accumulator] = {}
    for invocation in invocations:
        if invocation.status not in TERMINAL_INVOCATION_STATUSES:
            continue
        key = _entry_key(invocation)
        accumulator = accumulators.get(key)
        if accumulator is None:
            accumulator = _Accumulator(key[0], key[1])
            accumulators[key] = accumulator
        accumulator.add(invocation)
    return [accumulators[key].build() for key in sorted(accumulators)]


__all__ = [
    "ModelEntryMetrics",
    "ReplayFixtureRow",
    "extract_replay_corpus",
    "percentile",
    "read_corpus",
    "report_per_model_entry",
    "write_corpus",
]
