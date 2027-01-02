"""Replay-corpus extraction and per-model-entry metrics (#2975).

The corpus extractor turns terminal canonical Invocations into the fixture
rows the #934/#935 fleet procedures consume. The tests pin what a replay
study may assume:

- determinism: the same records regenerate the same corpus, byte-identical
  through the JSONL round-trip;
- absent-not-zero: a row without measured usage carries no tokens, cost, or
  duration -- never fabricated zeros;
- terminal-only: a CREATED/RUNNING record has no realized outcome yet;
- identity fallback: a failed attempt that reported no usage still selected
  a model, and the resolved Binding names it;
- per-model-entry metrics aggregate only measured durations, key on the
  (provider, model) registry-entry identity, and report an absent
  throughput rather than an infinite or zero one on a degenerate window.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.capabilities.binding import ResolvedBinding
from maistro.capabilities.invocation import Invocation, InvocationStatus, InvocationUsage
from maistro.capabilities.invocation_telemetry import (
    ModelEntryMetrics,
    ReplayFixtureRow,
    extract_replay_corpus,
    percentile,
    read_corpus,
    report_per_model_entry,
    write_corpus,
)


def _resolved(
    *,
    capability: str = "model-chat",
    provider_name: str = "gpt-4o-mini",
    binding_id: str = "binding-1",
) -> ResolvedBinding:
    return ResolvedBinding(
        binding_id=binding_id,
        workspace_id="ws-1",
        project_id="project-1",
        capability=capability,
        provider_name=provider_name,
        provider_trust_tier="trusted",
    )


def _invocation(
    *,
    invocation_id: str = "aaa",
    status: InvocationStatus = InvocationStatus.COMPLETED,
    usage: InvocationUsage | None = None,
    request: Any = None,
    capability: str = "model-chat",
    provider_name: str = "gpt-4o-mini",
    binding_id: str = "binding-1",
    effect_key: str = "effect:1",
    node_run_id: str = "node-run-1",
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> Invocation:
    terminal = status in (
        InvocationStatus.COMPLETED,
        InvocationStatus.FAILED,
        InvocationStatus.UNKNOWN,
    )
    return Invocation(
        invocation_id=invocation_id,
        run_id="run-1",
        node_run_id=node_run_id,
        attempt_id="attempt-1",
        workspace_id="ws-1",
        project_id="project-1",
        binding=_resolved(
            capability=capability, provider_name=provider_name, binding_id=binding_id
        ),
        effect_key=effect_key,
        status=status,
        request=request,
        usage=usage,
        started_at=started_at,
        finished_at=finished_at
        if finished_at is not None
        else (datetime.now(UTC) if terminal else None),
    )


def _usage(**overrides: Any) -> InvocationUsage:
    return InvocationUsage(
        units="tokens",
        input_units=500,
        output_units=120,
        cost_cents=0.4,
        duration_ms=812.5,
        model="gpt-4o-mini",
        model_version="gpt-4o-mini-2024-07-18",
        provider="openai",
        **overrides,
    )


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def test_terminal_invocations_become_fixture_rows() -> None:
    row = extract_replay_corpus([_invocation(usage=_usage())])[0]
    assert row.task_id == "task-run-1:node-run-1:effect:1"
    assert row.task_class == "model-chat"
    assert row.model == "gpt-4o-mini"
    assert row.model_version == "gpt-4o-mini-2024-07-18"
    assert row.provider == "openai"
    assert row.outcome == "completed"
    assert row.input_units == 500
    assert row.output_units == 120
    assert row.cost_cents == 0.4
    assert row.duration_ms == 812.5


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (InvocationStatus.FAILED, "failed"),
        (InvocationStatus.UNKNOWN, "unknown"),
        (InvocationStatus.COMPLETED, "completed"),
    ],
)
def test_terminal_outcomes_map_verbatim(status: InvocationStatus, outcome: str) -> None:
    assert extract_replay_corpus([_invocation(status=status)])[0].outcome == outcome


@pytest.mark.parametrize("status", [InvocationStatus.CREATED, InvocationStatus.RUNNING])
def test_non_terminal_invocations_are_skipped(status: InvocationStatus) -> None:
    assert extract_replay_corpus([_invocation(status=status)]) == []


def test_row_without_usage_is_absent_not_zero() -> None:
    """A failed attempt bills nothing measurable: no fabricated zeros."""

    row = extract_replay_corpus([_invocation(status=InvocationStatus.FAILED)])[0]
    assert row.input_units is None
    assert row.output_units is None
    assert row.cost_cents is None
    assert row.duration_ms is None
    assert row.model_version == ""
    assert row.provider == ""
    # The model identity is still known: the resolved Binding names it.
    assert row.model == "gpt-4o-mini"
    assert row.outcome == "failed"


def test_usage_model_wins_over_binding_fallback() -> None:
    usage = _usage().model_copy(update={"model": "gpt-3.5-turbo"})
    row = extract_replay_corpus([_invocation(usage=usage)])[0]
    assert row.model == "gpt-3.5-turbo"


def test_tool_use_reads_dict_and_object_request_payloads() -> None:
    as_dict = extract_replay_corpus([_invocation(request={"tools": [{"type": "function"}]})])[0]
    assert as_dict.tool_use is True
    plain = extract_replay_corpus([_invocation(request={"messages": []})])[0]
    assert plain.tool_use is False

    class _Request:
        tools = ("function-call",)  # truthy sequence, immutable

    as_object = extract_replay_corpus([_invocation(request=_Request())])[0]
    assert as_object.tool_use is True


def test_extraction_is_deterministic_and_sorted() -> None:
    invocations = [
        _invocation(invocation_id="ccc", provider_name="b-model"),
        _invocation(invocation_id="bbb", provider_name="z-model"),
        _invocation(invocation_id="aaa", provider_name="z-model"),
    ]
    first = extract_replay_corpus(invocations)
    second = extract_replay_corpus(reversed(invocations))
    assert [r.task_id for r in first] == [r.task_id for r in second]
    assert [r.task_id for r in first] == sorted(r.task_id for r in first)


def test_one_logical_task_groups_its_model_attempts() -> None:
    """Fallback across models keeps one logical task identity: the cross
    product a fleet experiment produces regenerates as one task's rows."""

    invocations = [
        _invocation(
            invocation_id=f"call-{model}",
            binding_id=f"binding-{model}",
            provider_name=model,
            usage=_usage().model_copy(update={"model": model, "provider": "gateway"}),
        )
        for model in ("gpt-4o-mini", "local-llama", "claude-3-opus")
    ]
    rows = extract_replay_corpus(invocations)
    assert {row.task_id for row in rows} == {"task-run-1:node-run-1:effect:1"}
    assert {row.model for row in rows} == {"gpt-4o-mini", "local-llama", "claude-3-opus"}
    assert {row.invocation_id for row in rows} == {
        "call-gpt-4o-mini",
        "call-local-llama",
        "call-claude-3-opus",
    }


def test_jsonl_round_trip_is_byte_identical(tmp_path) -> None:
    """Same records -> same corpus -> same bytes, including a re-write."""

    invocations = [
        _invocation(invocation_id="aaa"),
        _invocation(invocation_id="bbb", status=InvocationStatus.FAILED),
        _invocation(invocation_id="ccc", usage=_usage()),
    ]
    rows = extract_replay_corpus(invocations)
    path = tmp_path / "corpus.jsonl"
    write_corpus(rows, path)
    reread = read_corpus(path)
    assert reread == rows
    rewritten = tmp_path / "corpus-2.jsonl"
    write_corpus(reread, rewritten)
    assert path.read_text() == rewritten.read_text()


# ---------------------------------------------------------------------------
# Row validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["task_id", "task_class", "model", "invocation_id", "run_id"])
def test_blank_identity_fields_rejected(field: str) -> None:
    kwargs: dict[str, str] = {
        "task_id": "t",
        "task_class": "c",
        "model": "m",
        "invocation_id": "i",
        "run_id": "r",
    }
    kwargs[field] = "  "
    with pytest.raises(ValueError):
        ReplayFixtureRow(outcome="completed", **kwargs)


@pytest.mark.parametrize("field", ["input_units", "output_units"])
def test_negative_tokens_rejected(field: str) -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        ReplayFixtureRow(
            task_id="t",
            task_class="c",
            model="m",
            outcome="completed",
            invocation_id="i",
            run_id="r",
            **{field: -1},
        )


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_invalid_duration_or_cost_rejected(bad: float) -> None:
    with pytest.raises(ValueError):
        ReplayFixtureRow(
            task_id="t",
            task_class="c",
            model="m",
            outcome="completed",
            invocation_id="i",
            run_id="r",
            duration_ms=bad,
        )
    with pytest.raises(ValueError):
        ReplayFixtureRow(
            task_id="t",
            task_class="c",
            model="m",
            outcome="completed",
            invocation_id="i",
            run_id="r",
            cost_cents=bad,
        )


# ---------------------------------------------------------------------------
# Percentiles and per-model-entry metrics
# ---------------------------------------------------------------------------


def test_percentile_nearest_rank_matches_the_bench_formula() -> None:
    values = [float(n) for n in range(1, 101)]
    assert percentile(values, 50) == 50.0
    assert percentile(values, 95) == 95.0
    assert percentile(values, 99) == 99.0
    assert percentile([7.5], 95) == 7.5
    assert percentile([], 50) is None


def _metric_rows() -> list[Invocation]:
    base = datetime(2026, 12, 20, tzinfo=UTC)
    durations = [100.0 + 10.0 * i for i in range(10)]
    invocations = []
    for index, duration in enumerate(durations):
        invocations.append(
            _invocation(
                invocation_id=f"m{index:03d}",
                usage=_usage().model_copy(update={"duration_ms": duration, "cost_cents": 0.1}),
                started_at=base + timedelta(milliseconds=1000 * index),
                finished_at=base + timedelta(milliseconds=1000 * index + duration),
            )
        )
    invocations.append(
        _invocation(
            invocation_id="mfailed",
            status=InvocationStatus.FAILED,
            usage=_usage().model_copy(update={"model": "local-llama", "provider": "local"}),
            started_at=base,
            finished_at=base + timedelta(milliseconds=50),
        )
    )
    invocations.append(
        _invocation(
            invocation_id="munknown",
            status=InvocationStatus.UNKNOWN,
            started_at=base,
            finished_at=base + timedelta(milliseconds=10),
        )
    )
    return invocations


def test_per_model_entry_metrics_aggregate_measured_values() -> None:
    report = report_per_model_entry(_metric_rows())
    # The UNKNOWN row reports no usage, so its identity falls back to the
    # resolved Binding: a separate entry from the measured openai traffic.
    assert [(entry.provider, entry.model) for entry in report] == [
        ("", "gpt-4o-mini"),
        ("local", "local-llama"),
        ("openai", "gpt-4o-mini"),
    ]

    hosted = report[2]
    assert hosted.completed == 10
    assert hosted.failed == 0
    assert hosted.unknown == 0
    assert hosted.measured_calls == 10
    assert hosted.input_units_total == 500 * 10
    assert hosted.output_units_total == 120 * 10
    assert hosted.cost_cents_total == pytest.approx(1.0)
    durations = sorted(100.0 + 10.0 * i for i in range(10))
    assert hosted.duration_p50_ms == pytest.approx(durations[4])
    assert hosted.duration_p95_ms == pytest.approx(durations[9])
    assert hosted.duration_p99_ms == pytest.approx(durations[9])
    # 10 completed calls over the 9.19 s observed window (first start to
    # last finish: 9 x 1000 ms staggering plus the 190 ms final duration).
    assert hosted.throughput_per_sec == pytest.approx(10 / 9.19)
    assert hosted.task_classes == ("model-chat",)

    local = report[1]
    assert local.provider == "local"
    assert local.completed == 0
    assert local.failed == 1
    assert local.task_classes == ("model-chat",)

    unattributed = report[0]
    assert unattributed.provider == ""
    assert unattributed.unknown == 1
    assert unattributed.measured_calls == 0


def test_unknown_outcome_partitioned_not_dropped() -> None:
    report = report_per_model_entry(
        [_invocation(invocation_id="u1", status=InvocationStatus.UNKNOWN)]
    )
    assert len(report) == 1
    assert report[0].unknown == 1
    assert report[0].completed == 0


def test_degenerate_window_reports_absent_throughput() -> None:
    """One instant: no span to divide -- absent, never infinite or zero."""

    moment = datetime(2026, 12, 20, tzinfo=UTC)
    report = report_per_model_entry(
        [_invocation(invocation_id="s1", started_at=moment, finished_at=moment)]
    )
    assert report[0].observed_span_ms == 0.0
    assert report[0].throughput_per_sec is None


def test_non_terminal_rows_contribute_nothing_to_reports() -> None:
    """A RUNNING record has no realized outcome yet: absent, not partial."""

    report = report_per_model_entry(
        [
            _invocation(
                invocation_id="live-1",
                status=InvocationStatus.RUNNING,
                usage=_usage(),
                started_at=datetime(2026, 12, 20, tzinfo=UTC),
                finished_at=None,
            )
        ]
    )
    assert report == []


def test_unmeasured_calls_do_not_contribute_percentiles() -> None:
    report = report_per_model_entry(
        [_invocation(invocation_id="n1", status=InvocationStatus.FAILED)]
    )
    assert report[0].measured_calls == 0
    assert report[0].duration_p50_ms is None
    assert report[0].duration_p95_ms is None
    assert report[0].duration_p99_ms is None


def test_metrics_validation_rejects_impossible_totals() -> None:
    with pytest.raises(ValueError, match="cost_cents_total"):
        ModelEntryMetrics(provider="p", model="m", cost_cents_total=-1.0)
    with pytest.raises(ValueError, match="input_units_total"):
        ModelEntryMetrics(provider="p", model="m", input_units_total=-5)
    with pytest.raises(ValueError, match="output_units_total"):
        ModelEntryMetrics(provider="p", model="m", output_units_total=-7)
