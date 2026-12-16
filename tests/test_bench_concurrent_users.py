"""Unit and smoke tests for scripts/bench_concurrent_users.py (4-axis load harness)."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "bench_concurrent_users.py"


def _load_bench_module() -> Any:
    spec = importlib.util.spec_from_file_location("_bench_concurrent_users", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench_module()

_REQUIRED_REPORT_KEYS = {
    "benchmark",
    "backend",
    "users",
    "turns_per_session",
    "pods",
    "max_active_sessions",
    "elapsed_seconds",
    "event_loop_max_lag_ms",
    "event_loop_p99_lag_ms",
    "heartbeat_samples",
    "warden_scans_completed",
    "password_ops_completed",
    "total_ops",
    "ops_per_sec",
    "middleware_p50_ms",
    "middleware_p95_ms",
    "middleware_p99_ms",
    "turn_p50_ms",
    "turn_p95_ms",
    "turn_p99_ms",
    "consolidation_p95_ms",
    "live_vs_bg_p95_ms",
    "live_lane_p95_ms",
    "background_lane_p95_ms",
    "rate_limited_429_count",
    "evictions_lru",
    "evictions_ram",
    "consolidations_completed",
    "rehydrations_completed",
    "gzip_compression_ratio",
    "raw_response_bytes",
    "compressed_response_bytes",
    "sse_uncompressed_ok",
    "peak_rss_mb",
    "current_rss_mb",
    "tracemalloc_peak_mb",
    "mb_per_active_session",
    "peak_active_sessions",
    "zero_cross_user_leakage",
    "record_conservation_ok",
    "expected_durable_records",
    "observed_durable_records",
    "duplicate_memory_ids",
    "strict_passed",
    "strict_failures",
}


def _assert_four_axis_report(report: Any, *, expected_records: int) -> None:
    # Hard correctness invariants
    assert report.zero_cross_user_leakage is True
    assert report.record_conservation_ok is True
    assert report.expected_durable_records == expected_records
    assert report.observed_durable_records == expected_records
    assert report.duplicate_memory_ids == 0

    # Axis 1: Event-loop health
    assert report.event_loop_max_lag_ms >= 0.0
    assert report.event_loop_max_lag_ms < 250.0
    assert report.event_loop_p99_lag_ms >= 0.0
    assert report.heartbeat_samples > 0
    assert report.warden_scans_completed >= 4
    assert report.password_ops_completed >= 4

    # Axis 2: CPU & throughput
    assert report.total_ops > 0
    assert report.ops_per_sec > 0.0
    assert 0.0 <= report.middleware_p50_ms <= report.middleware_p95_ms <= report.middleware_p99_ms

    # Axis 3: I/O latency & concurrency
    assert 0.0 <= report.turn_p50_ms <= report.turn_p95_ms <= report.turn_p99_ms
    assert report.consolidation_p95_ms >= 0.0
    assert report.live_vs_bg_p95_ms >= 0.0
    assert report.background_lane_p95_ms > 0.0
    assert report.rate_limited_429_count >= 1
    assert report.evictions_lru > 0
    assert report.consolidations_completed > 0
    assert report.rehydrations_completed > 0

    # Axis 4: Wire & memory footprint
    assert 0.0 < report.gzip_compression_ratio < 0.5
    assert report.raw_response_bytes > report.compressed_response_bytes > 0
    assert report.sse_uncompressed_ok is True
    assert report.peak_rss_mb > 0.0
    assert report.current_rss_mb > 0.0
    assert report.tracemalloc_peak_mb > 0.0
    assert report.mb_per_active_session >= 0.0
    assert report.peak_active_sessions > 0


async def test_run_benchmark_memory_backend_four_axes() -> None:
    config = bench.BenchmarkConfig(
        users=12,
        turns_per_session=3,
        pods=2,
        max_active_sessions=6,
        backend="memory",
        max_loop_lag_ms=250.0,
    )
    report = await bench.run_benchmark(config)
    _assert_four_axis_report(report, expected_records=36)
    assert report.backend == "memory"
    assert report.strict_passed is True
    assert report.strict_failures == []

    summary = bench.format_summary_table(report)
    assert "1. EventLoop:" in summary
    assert "2. CPU/ASGI :" in summary
    assert "3. I/O/Lane :" in summary
    assert "4. Wire/Mem :" in summary
    assert "zero_cross_user_leakage=True" in summary
    assert "record_conservation_ok=True" in summary


async def test_run_benchmark_sqlite_backend_persists_conserved_records(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent_bench.db"
    config = bench.BenchmarkConfig(
        users=12,
        turns_per_session=3,
        pods=2,
        max_active_sessions=6,
        backend="sqlite",
        sqlite_path=db_path,
        max_loop_lag_ms=250.0,
    )
    report = await bench.run_benchmark(config)
    _assert_four_axis_report(report, expected_records=36)
    assert report.backend == "sqlite"
    assert report.strict_passed is True
    assert db_path.exists()

    # Independently inspect the durable SQLite table for exact record conservation.
    with sqlite3.connect(str(db_path)) as conn:
        total_rows = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT memory_id) FROM episodic_memories WHERE deleted = 0"
        ).fetchone()
    assert total_rows == (36, 36)


async def test_cli_output_json_and_strict_exit_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output_path = tmp_path / "bench-report.json"
    exit_code = await bench.main(
        [
            "--users",
            "12",
            "--turns-per-session",
            "3",
            "--pods",
            "2",
            "--max-active-sessions",
            "6",
            "--backend",
            "memory",
            "--max-loop-lag-ms",
            "250",
            "--output",
            str(output_path),
            "--strict",
        ]
    )
    assert exit_code == 0
    assert output_path.exists()

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert _REQUIRED_REPORT_KEYS.issubset(payload.keys())
    assert payload["zero_cross_user_leakage"] is True
    assert payload["record_conservation_ok"] is True
    assert payload["gzip_compression_ratio"] < 0.5
    assert payload["event_loop_max_lag_ms"] < 250.0
    assert payload["mb_per_active_session"] >= 0.0
    assert payload["ops_per_sec"] > 0.0
    assert payload["strict_passed"] is True

    stdout = capsys.readouterr().out
    assert "Multi-User 4-Axis Concurrency Benchmark" in stdout
    assert f"wrote {output_path}" in stdout


async def test_strict_mode_exits_nonzero_when_lag_threshold_is_violated(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = await bench.main(
        [
            "--users",
            "6",
            "--turns-per-session",
            "2",
            "--pods",
            "2",
            "--max-active-sessions",
            "4",
            "--backend",
            "memory",
            "--max-loop-lag-ms",
            "0.0001",
            "--strict",
        ]
    )
    assert exit_code == 1
    stderr = capsys.readouterr().err
    assert "STRICT FAILURE:" in stderr
    assert "event_loop_max_lag_ms" in stderr


def test_evaluate_strict_invariants_catches_every_hard_failure() -> None:
    clean = bench.BenchmarkReport(
        benchmark="concurrent-users-4-axis",
        backend="memory",
        users=10,
        turns_per_session=2,
        pods=2,
        max_active_sessions=4,
        elapsed_seconds=1.0,
        event_loop_max_lag_ms=12.0,
        event_loop_p99_lag_ms=10.0,
        heartbeat_samples=50,
        warden_scans_completed=4,
        password_ops_completed=4,
        total_ops=100,
        ops_per_sec=100.0,
        middleware_p50_ms=0.2,
        middleware_p95_ms=0.5,
        middleware_p99_ms=1.0,
        turn_p50_ms=0.3,
        turn_p95_ms=0.6,
        turn_p99_ms=1.2,
        consolidation_p95_ms=0.4,
        live_vs_bg_p95_ms=5.0,
        live_lane_p95_ms=5.0,
        background_lane_p95_ms=80.0,
        rate_limited_429_count=4,
        evictions_lru=6,
        evictions_ram=0,
        consolidations_completed=10,
        rehydrations_completed=6,
        gzip_compression_ratio=0.1,
        raw_response_bytes=10000,
        compressed_response_bytes=1000,
        sse_uncompressed_ok=True,
        peak_rss_mb=100.0,
        current_rss_mb=95.0,
        tracemalloc_peak_mb=0.5,
        mb_per_active_session=0.05,
        peak_active_sessions=4,
        zero_cross_user_leakage=True,
        record_conservation_ok=True,
        expected_durable_records=20,
        observed_durable_records=20,
        duplicate_memory_ids=0,
        strict_passed=True,
    )
    assert bench.evaluate_strict_invariants(clean, max_loop_lag_ms=100.0) == []

    broken = dataclasses.replace(
        clean,
        zero_cross_user_leakage=False,
        record_conservation_ok=False,
        sse_uncompressed_ok=False,
        event_loop_max_lag_ms=150.0,
    )
    failures = bench.evaluate_strict_invariants(broken, max_loop_lag_ms=100.0)
    assert len(failures) == 4
    assert any("zero_cross_user_leakage" in f for f in failures)
    assert any("record_conservation_ok" in f for f in failures)
    assert any("sse_uncompressed_ok" in f for f in failures)
    assert any("event_loop_max_lag_ms" in f for f in failures)


def test_validate_config_rejects_invalid_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAISTRO_TEST_PG_DSN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(ValueError, match="users"):
        bench._validate_config(bench.BenchmarkConfig(users=0))
    with pytest.raises(ValueError, match="turns_per_session"):
        bench._validate_config(bench.BenchmarkConfig(turns_per_session=0))
    with pytest.raises(ValueError, match="pods"):
        bench._validate_config(bench.BenchmarkConfig(pods=0))
    with pytest.raises(ValueError, match="max_active_sessions"):
        bench._validate_config(bench.BenchmarkConfig(max_active_sessions=0))
    with pytest.raises(ValueError, match="postgres backend requires"):
        bench._validate_config(bench.BenchmarkConfig(backend="postgres"))
