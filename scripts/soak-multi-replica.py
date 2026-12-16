#!/usr/bin/env python3
"""M3-A #860 — representative multi-replica load, concurrency, and failover soak driver.

This driver executes and evaluates the #860 release-candidate multi-replica soak
against the supported production topology (``deploy/docker-compose.prod.yml``:
nginx LB -> 2+ stateless ``maistro-server`` replicas -> PostgreSQL + Redis) and
emits the exact Schema-1 ``soak-evidence.json`` artifact required by
``scripts/promote_release.py adopt-digests`` (#89).

This is a falsification harness, not a throughput benchmark. Every promotion
gate fails closed: a run shorter than ``PROMOTION_MIN_SUSTAIN_SECONDS`` (4 h),
a single-replica run, a run missing immutable RC artifact hashes, any duplicate
admitted task or schedule occurrence, any replica that bypasses rate limiting,
any leaked ``/metrics`` response, or any stalled non-terminal Run after settle
fails promotion.

Subcommands
-----------
- ``run``: execute live multi-replica soak phases against a running deployment
  and emit raw evidence JSON + Markdown summary.
- ``evaluate``: evaluate a raw soak record against hard/soft thresholds and
  emit verdict JSON + optional Markdown report.
- ``build-promotion-evidence``: bind an evaluated soak record, companion release
  checks, and soaked config hash to ``release-evidence.json`` and emit a
  ``scripts/promote_release.py``-validated Schema-1 ``soak-evidence.json``.

Exit codes: ``0`` all gates pass, ``1`` gate failure or invalid input,
``77`` target deployment unreachable (only when ``--skip-if-unavailable``).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import math
import subprocess
import sys
import time
import uuid
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from maistro.http import shared_client

ROOT = Path(__file__).resolve().parents[1]
PROMOTE_SCRIPT = ROOT / "scripts" / "promote_release.py"
DEFAULT_CONFIG_PATH = ROOT / "deploy" / "docker-compose.prod.yml"

#: Minimum sustained load duration for a promotion-signing RC soak (4 hours).
PROMOTION_MIN_SUSTAIN_SECONDS = 14_400
#: Hard admission availability floor outside the failover window.
MIN_ADMISSION_AVAILABILITY = 0.99
#: Soft resource & latency thresholds from docs/testing/soak/m3a-load-profile.md.
MAX_RSS_GROWTH_PCT = 20.0
MAX_FD_GROWTH_RATIO = 1.25
MAX_PG_PROBE_P95_MS = 50.0
MAX_READY_P95_MS = 250.0

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_SKIP = 77

REQUEST_MIX: tuple[tuple[str, float], ...] = (
    ("health_ready", 0.45),
    ("health_live", 0.25),
    ("task_submit", 0.15),
    ("task_receipt", 0.10),
    ("metrics_gate", 0.05),
)

VALID_IDEMPOTENT_STATUSES = frozenset({200, 202, 409})
UNAUTHORIZED_STATUSES = frozenset({401, 403})


@dataclass(frozen=True)
class SoakProfile:
    """Representative RC load profile parameters."""

    lb_url: str
    replica_urls: tuple[str, ...]
    sustain_seconds: float = float(PROMOTION_MIN_SUSTAIN_SECONDS)
    workers: int = 6
    rps: float = 8.0
    exactly_once_concurrency: int = 12
    rate_limit_burst_requests: int = 800
    restart_delay_seconds: float = 12.0
    settle_seconds: float = 120.0
    workspace_path: str = "/tmp/maistro-workspace/soak"  # nosec B108 — API contract value


@dataclass
class PhaseCounters:
    """Mutable counters collected during the sustained load window."""

    requests_total: int = 0
    requests_not_sent: int = 0
    kind_status_codes: dict[str, Counter[int]] = field(
        default_factory=lambda: {kind: Counter() for kind, _ in REQUEST_MIX}
    )
    ready_latencies_ms: list[float] = field(default_factory=list)
    backpressure_429_with_retry_after: int = 0
    kill_window_errors: int = 0


def sha256_bytes(data: bytes) -> str:
    """Return lowercase 64-hex SHA-256 digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def compute_config_digest(paths: list[Path]) -> tuple[str, str]:
    """Hash one or more soaked configuration files deterministically.

    Returns ``(config_digest_64hex, human_reference)``.
    """
    if not paths:
        raise ValueError("at least one configuration file path is required")
    digest = hashlib.sha256()
    labels: list[str] = []
    for path in sorted(paths):
        if not path.is_file():
            raise FileNotFoundError(f"soaked config file does not exist: {path}")
        rel = _relative_label(path)
        labels.append(rel)
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    hex_digest = digest.hexdigest()
    return hex_digest, f"{'+'.join(labels)}@{hex_digest[:12]}"


def _relative_label(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def percentile(values: list[float], pct: float) -> float | None:
    """Compute nearest-rank percentile in milliseconds, or None if empty."""
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[index], 3)


def _select_request_kind(seq: int) -> str:
    """Deterministic interleaved weighted selector matching ``REQUEST_MIX``.

    Multiplying by 37 (coprime to 100) preserves exact per-100-request shares
    while interleaving all five load classes across short windows.
    """
    bucket = ((seq * 37) % 100) / 100.0
    cursor = 0.0
    for kind, weight in REQUEST_MIX:
        cursor += weight
        if bucket < cursor:
            return kind
    return REQUEST_MIX[-1][0]


def _auth_headers(api_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_token}"} if api_token else {}


def _extract_admitted_id(payload: Any) -> str:
    """Extract canonical run_id or task_id from an admission response body."""
    if not isinstance(payload, dict):
        return ""
    for key in ("run_id", "task_id", "id"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_task_receipt_id(payload: Any) -> str:
    """Extract task receipt ID (preferring ``task_id``) for ``GET /tasks/{id}``."""
    if not isinstance(payload, dict):
        return ""
    for key in ("task_id", "id", "run_id"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


async def _send_one_mixed_request(
    client: httpx.AsyncClient,
    profile: SoakProfile,
    kind: str,
    api_token: str,
    observed_ids: deque[str],
    counters: PhaseCounters,
    *,
    in_kill_window: bool,
) -> None:
    """Execute one request of ``kind`` and record status/latency accurately."""
    base = profile.lb_url.rstrip("/")
    if kind == "task_receipt" and not observed_ids:
        counters.requests_not_sent += 1
        return
    start = time.monotonic()
    status_code, has_retry_after, admitted_id = await _dispatch_kind(
        client, base, kind, api_token, profile.workspace_path, observed_ids
    )
    elapsed_ms = (time.monotonic() - start) * 1000.0
    counters.requests_total += 1
    counters.kind_status_codes[kind][status_code] += 1
    if kind == "health_ready" and status_code > 0:
        counters.ready_latencies_ms.append(elapsed_ms)
    if kind == "task_submit" and status_code == 429 and has_retry_after:
        counters.backpressure_429_with_retry_after += 1
    if kind == "task_submit" and status_code in (200, 202) and admitted_id:
        observed_ids.append(admitted_id)
    if in_kill_window and (status_code == 0 or status_code >= 500):
        counters.kill_window_errors += 1


async def _dispatch_kind(
    client: httpx.AsyncClient,
    base: str,
    kind: str,
    api_token: str,
    workspace_path: str,
    observed_ids: deque[str],
) -> tuple[int, bool, str]:
    """Send the HTTP request for one load class; return (status, retry_after, id)."""
    try:
        resp = await _perform_http_call(client, base, kind, api_token, workspace_path, observed_ids)
    except httpx.HTTPError:
        return 0, False, ""
    has_retry_after = "retry-after" in {k.lower() for k in resp.headers}
    admitted_id = ""
    if kind == "task_submit" and resp.status_code in (200, 202):
        admitted_id = _safe_extract_receipt_id(resp)
    return resp.status_code, has_retry_after, admitted_id


async def _perform_http_call(
    client: httpx.AsyncClient,
    base: str,
    kind: str,
    api_token: str,
    workspace_path: str,
    observed_ids: deque[str],
) -> httpx.Response:
    headers = _auth_headers(api_token)
    if kind == "health_ready":
        return await client.get(f"{base}/health/ready", headers=headers)
    if kind == "health_live":
        return await client.get(f"{base}/health/live")
    if kind == "task_submit":
        submit_headers = {**headers, "Idempotency-Key": f"soak-{uuid.uuid4().hex}"}
        body = {"description": "soak probe task", "workspace": workspace_path}
        return await client.post(f"{base}/tasks", json=body, headers=submit_headers)
    if kind == "task_receipt":
        task_id = observed_ids[-1]
        return await client.get(f"{base}/tasks/{task_id}", headers=headers)
    return await client.get(f"{base}/metrics")


def _safe_extract_id(resp: httpx.Response) -> str:
    try:
        return _extract_admitted_id(resp.json())
    except ValueError:
        return ""


def _safe_extract_receipt_id(resp: httpx.Response) -> str:
    try:
        return _extract_task_receipt_id(resp.json())
    except ValueError:
        return ""


async def phase_exactly_once_tasks(
    client: httpx.AsyncClient,
    lb_url: str,
    api_token: str,
    workspace_path: str,
    concurrency: int = 12,
) -> dict[str, Any]:
    """Race ``concurrency`` identical POST /tasks with one Idempotency-Key."""
    key = f"soak-eo-{uuid.uuid4().hex}"
    headers = {**_auth_headers(api_token), "Idempotency-Key": key}
    payload = {"description": "exactly-once soak probe", "workspace": workspace_path}
    url = f"{lb_url.rstrip('/')}/tasks"

    async def _one() -> tuple[int, str]:
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError:
            return 0, ""
        ident = _safe_extract_id(resp) if resp.status_code in (200, 202) else ""
        return resp.status_code, ident

    results = await asyncio.gather(*(_one() for _ in range(concurrency)))
    statuses = [code for code, _ in results]
    admitted = [ident for code, ident in results if code in (200, 202)]
    distinct_ids = sorted({ident for ident in admitted if ident})
    missing_id_count = sum(1 for ident in admitted if not ident)
    return {
        "submissions": len(results),
        "status_counts": dict(sorted(Counter(statuses).items())),
        "distinct_ids": distinct_ids,
        "missing_id_count": missing_id_count,
    }


async def _burst_one_path(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    burst_requests: int,
) -> dict[str, Any]:
    """Send a concurrent burst and record whether 429 + Retry-After triggered."""

    async def _one() -> tuple[int, bool]:
        try:
            resp = await client.get(url, headers=headers)
        except httpx.HTTPError:
            return 0, False
        has_retry = "retry-after" in {k.lower() for k in resp.headers}
        return resp.status_code, has_retry

    results = await asyncio.gather(*(_one() for _ in range(burst_requests)))
    counts = Counter(code for code, _ in results)
    retry_after_429 = sum(1 for code, has_retry in results if code == 429 and has_retry)
    return {
        "url": url,
        "requests": burst_requests,
        "status_counts": dict(sorted(counts.items())),
        "rate_limited_429": counts.get(429, 0),
        "rate_limited_with_retry_after": retry_after_429,
    }


async def phase_rate_limit_matrix(
    client: httpx.AsyncClient,
    lb_url: str,
    replica_urls: tuple[str, ...],
    api_token: str,
    burst_requests: int = 800,
) -> dict[str, Any]:
    """Verify rate limiting through the LB AND directly against every replica."""
    auth_headers = _auth_headers(api_token)
    lb_endpoint = f"{lb_url.rstrip('/')}/tasks"
    lb_auth = await _burst_one_path(client, lb_endpoint, auth_headers, burst_requests)
    lb_unauth = await _burst_one_path(client, lb_endpoint, {}, burst_requests)
    direct: dict[str, dict[str, Any]] = {}
    for origin in replica_urls:
        endpoint = f"{origin.rstrip('/')}/tasks"
        direct[origin] = {
            "authenticated": await _burst_one_path(client, endpoint, auth_headers, burst_requests),
            "unauthenticated": await _burst_one_path(client, endpoint, {}, burst_requests),
        }
    return {
        "lb": {"authenticated": lb_auth, "unauthenticated": lb_unauth},
        "direct_replicas": direct,
    }


async def run_sustained_load(
    client: httpx.AsyncClient,
    profile: SoakProfile,
    api_token: str,
    *,
    failover_hook: Callable[[], Awaitable[dict[str, Any]]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Drive mixed traffic for ``sustain_seconds`` and optionally trigger failover."""
    counters = PhaseCounters()
    observed_ids: deque[str] = deque(maxlen=500)
    in_kill_window = False
    failover_result: dict[str, Any] = {"executed": False}
    deadline = time.monotonic() + profile.sustain_seconds
    kill_at = time.monotonic() + (profile.sustain_seconds * 0.35)
    seq_counter = 0
    interval = 1.0 / max(profile.rps, 0.1)

    async def _worker() -> None:
        nonlocal seq_counter
        while time.monotonic() < deadline:
            seq = seq_counter
            seq_counter += 1
            kind = _select_request_kind(seq)
            await _send_one_mixed_request(
                client,
                profile,
                kind,
                api_token,
                observed_ids,
                counters,
                in_kill_window=in_kill_window,
            )
            await asyncio.sleep(interval)

    async def _failover_watcher() -> None:
        nonlocal in_kill_window, failover_result
        if failover_hook is None:
            return
        wait = max(0.0, kill_at - time.monotonic())
        await asyncio.sleep(wait)
        in_kill_window = True
        try:
            failover_result = await failover_hook()
        finally:
            in_kill_window = False

    tasks = [asyncio.create_task(_worker()) for _ in range(max(1, profile.workers))]
    watcher = asyncio.create_task(_failover_watcher())
    await asyncio.gather(*tasks, watcher)
    budget = math.ceil((profile.restart_delay_seconds + 15.0) * profile.rps * profile.workers)
    failover_result.setdefault("kill_window_errors", counters.kill_window_errors)
    failover_result.setdefault("kill_window_budget", budget)
    load_summary = {
        "requests_total": counters.requests_total,
        "requests_not_sent": counters.requests_not_sent,
        "kind_status_codes": {
            k: dict(sorted(v.items())) for k, v in counters.kind_status_codes.items()
        },
        "backpressure_429_with_retry_after": counters.backpressure_429_with_retry_after,
        "ready_p50_ms": percentile(counters.ready_latencies_ms, 50.0),
        "ready_p95_ms": percentile(counters.ready_latencies_ms, 95.0),
        "ready_p99_ms": percentile(counters.ready_latencies_ms, 99.0),
    }
    return load_summary, failover_result


def docker_restart_container(container: str, restart_delay_seconds: float) -> dict[str, Any]:
    """Stop and restart a replica container using Docker CLI.

    # SECURITY-REVIEW: invokes fixed docker CLI subcommands with validated container name.
    """
    if not container.strip() or any(ch.isspace() for ch in container):
        raise ValueError(f"invalid container name: {container!r}")
    stop = subprocess.run(
        ["docker", "stop", "-t", "30", container],
        capture_output=True,
        text=True,
        check=False,
    )
    time.sleep(max(0.0, restart_delay_seconds))
    start = subprocess.run(
        ["docker", "start", container],
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "executed": True,
        "replica": container,
        "signal": "SIGTERM",
        "stop_ok": stop.returncode == 0,
        "drained_cleanly": stop.returncode == 0,
        "restart_ok": start.returncode == 0,
    }


async def wait_replica_ready(
    client: httpx.AsyncClient,
    replica_url: str,
    api_token: str,
    timeout_seconds: float = 60.0,
) -> bool:
    """Poll ``/health/live`` until the restarted replica responds 200."""
    deadline = time.monotonic() + timeout_seconds
    url = f"{replica_url.rstrip('/')}/health/live"
    headers = _auth_headers(api_token)
    while time.monotonic() < deadline:
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.5)
    return False


# ────────────────────────── fail-closed threshold gates ──────────────────────


def _gate_exact_rc_artifact(record: dict[str, Any]) -> dict[str, Any]:
    artifact = record.get("artifact")
    if not isinstance(artifact, dict):
        return {"ok": False, "reason": "missing artifact identity block"}
    wheels = artifact.get("wheels_sha256")
    images = artifact.get("image_digests")
    config_digest = artifact.get("config_digest")
    has_wheels = isinstance(wheels, dict) and bool(wheels)
    has_images = (
        isinstance(images, dict)
        and isinstance(images.get("maistro-engine"), str)
        and images["maistro-engine"].startswith("sha256:")
        and isinstance(images.get("hive-conductor"), str)
        and images["hive-conductor"].startswith("sha256:")
    )
    has_config = isinstance(config_digest, str) and len(config_digest) == 64
    is_exact = bool(artifact.get("exact_rc_artifact") is True)
    ok = is_exact and has_wheels and has_images and has_config
    reason = "bound to RC wheels, images, and config digest" if ok else "incomplete RC binding"
    return {"ok": ok, "reason": reason}


def _gate_multi_replica(record: dict[str, Any]) -> dict[str, Any]:
    replicas = record.get("replica_urls")
    distinct = (
        sorted({r for r in replicas if isinstance(r, str) and r.strip()})
        if isinstance(replicas, list)
        else []
    )
    ok = len(distinct) >= 2
    return {
        "ok": ok,
        "replica_count": len(distinct),
        "reason": "multi-replica topology verified" if ok else "fewer than 2 distinct replicas",
    }


def _gate_sustain_duration(record: dict[str, Any]) -> dict[str, Any]:
    raw = record.get("sustain_seconds")
    seconds = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0.0
    ok = seconds >= PROMOTION_MIN_SUSTAIN_SECONDS
    return {
        "ok": ok,
        "sustain_seconds": seconds,
        "required_seconds": PROMOTION_MIN_SUSTAIN_SECONDS,
        "reason": "met >= 4h promotion duration" if ok else "provisional run below 4h minimum",
    }


def _gate_exactly_once_tasks(record: dict[str, Any]) -> dict[str, Any]:
    eo = record.get("exactly_once_tasks")
    if not isinstance(eo, dict):
        return {"ok": False, "reason": "missing exactly_once_tasks probe"}
    submissions = eo.get("submissions", 0)
    distinct = eo.get("distinct_ids", [])
    missing = eo.get("missing_id_count", 1)
    status_counts = eo.get("status_counts", {})
    statuses = {int(k) for k in status_counts} if isinstance(status_counts, dict) else set()
    ok = (
        isinstance(submissions, int)
        and submissions >= 2
        and isinstance(distinct, list)
        and len(distinct) == 1
        and missing == 0
        and bool(statuses)
        and statuses.issubset(VALID_IDEMPOTENT_STATUSES)
    )
    return {
        "ok": ok,
        "submissions": submissions,
        "distinct_count": len(distinct) if isinstance(distinct, list) else 0,
        "reason": "single canonical Run admitted across concurrent retries"
        if ok
        else "idempotency violation",
    }


def _gate_exactly_once_schedule(record: dict[str, Any]) -> dict[str, Any]:
    sched = record.get("exactly_once_schedule")
    if not isinstance(sched, dict):
        return {"ok": False, "reason": "missing exactly_once_schedule probe"}
    created = sched.get("runs_created")
    duplicates = sched.get("duplicate_fires")
    ok = created == 1 and duplicates == 0
    return {
        "ok": ok,
        "runs_created": created,
        "duplicate_fires": duplicates,
        "reason": "exactly one Run claimed across competing processes"
        if ok
        else "schedule claim mismatch",
    }


def _path_rate_limited(probe: Any) -> bool:
    if not isinstance(probe, dict):
        return False
    count = probe.get("rate_limited_with_retry_after")
    return isinstance(count, int) and count >= 1


def _gate_rate_limiting(record: dict[str, Any]) -> dict[str, Any]:
    rl = record.get("rate_limit")
    if not isinstance(rl, dict):
        return {"ok": False, "reason": "missing rate_limit matrix"}
    lb = rl.get("lb", {})
    direct = rl.get("direct_replicas", {})
    if not isinstance(lb, dict) or not isinstance(direct, dict) or len(direct) < 2:
        return {"ok": False, "reason": "rate_limit requires LB plus >= 2 direct replicas"}
    failing: list[str] = []
    for mode in ("authenticated", "unauthenticated"):
        if not _path_rate_limited(lb.get(mode)):
            failing.append(f"lb.{mode}")
    for origin, modes in sorted(direct.items()):
        for mode in ("authenticated", "unauthenticated"):
            entry = modes.get(mode) if isinstance(modes, dict) else None
            if not _path_rate_limited(entry):
                failing.append(f"{origin}.{mode}")
    return {
        "ok": not failing,
        "failing_paths": failing,
        "reason": "429 + Retry-After observed on LB and all replicas"
        if not failing
        else f"bypassed on {failing}",
    }


def _gate_replica_failover(record: dict[str, Any]) -> dict[str, Any]:
    fo = record.get("replica_failover")
    if not isinstance(fo, dict) or fo.get("executed") is not True:
        return {"ok": False, "reason": "replica failover probe not executed"}
    errs = fo.get("kill_window_errors")
    budget = fo.get("kill_window_budget")
    within_budget = isinstance(errs, int) and isinstance(budget, int) and errs <= budget
    ok = (
        fo.get("stop_ok") is True
        and fo.get("drained_cleanly") is True
        and fo.get("restart_ok") is True
        and fo.get("rejoined_ready") is True
        and within_budget
    )
    return {
        "ok": ok,
        "kill_window_errors": errs,
        "kill_window_budget": budget,
        "reason": "replica drained, failed over, and rejoined within budget"
        if ok
        else "failover/drain gate failed",
    }


def _gate_no_silent_stall(record: dict[str, Any]) -> dict[str, Any]:
    stall = record.get("non_terminal_runs_after_settle")
    if stall is None:
        return {
            "ok": False,
            "non_terminal_runs_after_settle": None,
            "reason": "no post-settle non-terminal run observation supplied",
        }
    ok = isinstance(stall, int) and not isinstance(stall, bool) and stall == 0
    return {
        "ok": ok,
        "non_terminal_runs_after_settle": stall,
        "reason": "0 non-terminal runs after settle"
        if ok
        else "non-terminal runs remained after settle",
    }


def _gate_task_admission_availability(record: dict[str, Any]) -> dict[str, Any]:
    load = record.get("load")
    if not isinstance(load, dict):
        return {"ok": False, "reason": "missing load summary"}
    submits = (load.get("kind_status_codes") or {}).get("task_submit", {})
    if not isinstance(submits, dict) or not submits:
        return {"ok": False, "reason": "no task_submit traffic observed"}
    total = sum(int(v) for v in submits.values())
    accepted_202 = int(submits.get(202, submits.get("202", 0)))
    backpressure = int(load.get("backpressure_429_with_retry_after", 0))
    ratio = (accepted_202 + backpressure) / total if total > 0 else 0.0
    ok = accepted_202 >= 1 and ratio >= MIN_ADMISSION_AVAILABILITY
    return {
        "ok": ok,
        "accepted_202": accepted_202,
        "backpressure_429_with_retry_after": backpressure,
        "total": total,
        "availability_ratio": round(ratio, 4),
        "reason": "task admission availability >= 99%"
        if ok
        else "admission availability below threshold",
    }


def _gate_security_metrics(record: dict[str, Any]) -> dict[str, Any]:
    load = record.get("load")
    if not isinstance(load, dict):
        return {"ok": False, "reason": "missing load summary"}
    metrics = (load.get("kind_status_codes") or {}).get("metrics_gate", {})
    if not isinstance(metrics, dict) or not metrics:
        return {"ok": False, "reason": "no metrics_gate traffic observed"}
    unauth = sum(int(v) for k, v in metrics.items() if int(k) in UNAUTHORIZED_STATUSES)
    leaked = int(metrics.get(200, metrics.get("200", 0)))
    ok = unauth >= 1 and leaked == 0
    return {
        "ok": ok,
        "unauthorized_count": unauth,
        "leaked_200_count": leaked,
        "reason": "unauthenticated /metrics remained gated under load"
        if ok
        else "/metrics leaked or unprobed",
    }


def _evaluate_soft_metrics(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    resources = record.get("resources") if isinstance(record.get("resources"), dict) else {}
    load = record.get("load") if isinstance(record.get("load"), dict) else {}
    rss = resources.get("max_rss_growth_pct")
    fd = resources.get("max_fd_growth_ratio")
    pg_sessions = resources.get("pg_max_sessions")
    pg_budget = resources.get("pg_pool_budget")
    pg_locks = resources.get("pg_sustained_waiting_locks")
    pg_p95 = resources.get("pg_probe_p95_ms")
    ready_p95 = load.get("ready_p95_ms")
    return {
        "rss_growth": {
            "ok": isinstance(rss, (int, float)) and rss <= MAX_RSS_GROWTH_PCT,
            "observed": rss,
            "threshold": MAX_RSS_GROWTH_PCT,
        },
        "fd_growth": {
            "ok": isinstance(fd, (int, float)) and fd <= MAX_FD_GROWTH_RATIO,
            "observed": fd,
            "threshold": MAX_FD_GROWTH_RATIO,
        },
        "pg_pool_and_locks": {
            "ok": (
                isinstance(pg_sessions, int)
                and isinstance(pg_budget, int)
                and pg_sessions <= pg_budget
                and pg_locks == 0
            ),
            "pg_max_sessions": pg_sessions,
            "pg_pool_budget": pg_budget,
            "pg_sustained_waiting_locks": pg_locks,
        },
        "pg_probe_p95_ms": {
            "ok": isinstance(pg_p95, (int, float)) and pg_p95 <= MAX_PG_PROBE_P95_MS,
            "observed": pg_p95,
            "threshold": MAX_PG_PROBE_P95_MS,
        },
        "ready_p95_ms": {
            "ok": isinstance(ready_p95, (int, float)) and ready_p95 <= MAX_READY_P95_MS,
            "observed": ready_p95,
            "threshold": MAX_READY_P95_MS,
        },
    }


def evaluate_soak_record(record: dict[str, Any]) -> dict[str, Any]:
    """Evaluate all hard promotion gates and soft stability thresholds."""
    hard = {
        "exact_rc_artifact": _gate_exact_rc_artifact(record),
        "multi_replica_topology": _gate_multi_replica(record),
        "sustain_duration": _gate_sustain_duration(record),
        "exactly_once_tasks": _gate_exactly_once_tasks(record),
        "exactly_once_schedule": _gate_exactly_once_schedule(record),
        "rate_limiting": _gate_rate_limiting(record),
        "replica_failover": _gate_replica_failover(record),
        "no_silent_stall": _gate_no_silent_stall(record),
        "task_admission_availability": _gate_task_admission_availability(record),
        "security_metrics_gate": _gate_security_metrics(record),
    }
    soft = _evaluate_soft_metrics(record)
    failed_hard = [name for name, gate in hard.items() if gate.get("ok") is not True]
    failed_soft = [name for name, gate in soft.items() if gate.get("ok") is not True]
    return {
        "promotion_ready": not failed_hard,
        "failed_hard_gates": failed_hard,
        "failed_soft_metrics": failed_soft,
        "hard_gates": hard,
        "soft_metrics": soft,
    }


def render_markdown_report(record: dict[str, Any], verdict: dict[str, Any]) -> str:
    """Render a human-readable soak report tied to exact artifact hashes."""
    artifact = record.get("artifact") if isinstance(record.get("artifact"), dict) else {}
    status = "PASS (promotion-eligible)" if verdict["promotion_ready"] else "FAIL (blocked)"
    lines = [
        "# M3-A #860 Multi-Replica Soak Report",
        "",
        f"- **Verdict:** {status}",
        f"- **Recorded at:** {record.get('recorded_at', 'unknown')}",
        f"- **Commit:** `{artifact.get('commit', 'unknown')}`",
        f"- **Config:** `{artifact.get('config', 'unknown')}`",
        f"- **Config digest:** `{artifact.get('config_digest', 'unknown')}`",
        "",
        "## Hard Promotion Gates",
        "",
        "| Gate | Result | Reason |",
        "| --- | --- | --- |",
    ]
    for name, gate in verdict["hard_gates"].items():
        mark = "PASS" if gate.get("ok") else "FAIL"
        lines.append(f"| `{name}` | {mark} | {gate.get('reason', '')} |")
    lines.extend(
        [
            "",
            "## Soft Stability Metrics",
            "",
            "| Metric | Result | Observed |",
            "| --- | --- | --- |",
        ]
    )
    for name, metric in verdict["soft_metrics"].items():
        mark = "PASS" if metric.get("ok") else "WARN"
        observed = metric.get("observed", metric.get("pg_max_sessions"))
        lines.append(f"| `{name}` | {mark} | `{observed}` |")
    return "\n".join(lines) + "\n"


# ───────────────── Schema-1 promote_release.py evidence bridge ───────────────


def _load_promote_module() -> Any:
    spec = importlib.util.spec_from_file_location("_promote_release_bridge", PROMOTE_SCRIPT)
    if spec is None or spec.loader is None:  # pragma: no cover - packaging failure
        raise RuntimeError(f"cannot load {PROMOTE_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _verify_soaked_artifact_binding(
    soak_record: dict[str, Any],
    release_evidence: dict[str, Any],
    config_digest: str,
) -> list[str]:
    """Verify the soaked record's recorded artifact matches promotion inputs."""
    artifact = soak_record.get("artifact")
    if not isinstance(artifact, dict):
        return ["soak_record is missing an artifact identity block"]
    errors: list[str] = []
    if artifact.get("wheels_sha256") != release_evidence.get("wheels"):
        errors.append("soak_record artifact wheels_sha256 does not match release_evidence wheels")
    if artifact.get("image_digests") != release_evidence.get("images"):
        errors.append("soak_record artifact image_digests does not match release_evidence images")
    if artifact.get("config_digest") != config_digest:
        errors.append(
            "soak_record artifact config_digest does not match soaked config_paths digest"
        )
    expected_commit = release_evidence.get("commit")
    if (
        isinstance(expected_commit, str)
        and expected_commit
        and artifact.get("commit") != expected_commit
    ):
        errors.append("soak_record artifact commit does not match release_evidence commit")
    return errors


def build_promotion_soak_evidence(
    *,
    release_evidence: dict[str, Any],
    soak_record: dict[str, Any],
    config_paths: list[Path],
    companion_checks: dict[str, dict[str, Any]],
    soak_evidence_refs: list[str],
    findings: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Build and validate Schema-1 ``soak-evidence.json`` for ``promote_release.py``.

    Returns ``(soak_evidence_document, validation_errors)``. Callers must treat
    any non-empty ``validation_errors`` as a hard failure.
    """
    promote = _load_promote_module()
    verdict = evaluate_soak_record(soak_record)
    config_digest, config_ref = compute_config_digest(config_paths)
    binding_errors = _verify_soaked_artifact_binding(soak_record, release_evidence, config_digest)
    artifact = soak_record.get("artifact") if isinstance(soak_record.get("artifact"), dict) else {}
    checks: dict[str, Any] = {}
    for name in promote.REQUIRED_SOAK_CHECKS:
        if name == "multi_replica_soak":
            checks[name] = {
                "status": "pass" if (verdict["promotion_ready"] and not binding_errors) else "fail",
                "evidence": list(soak_evidence_refs),
                "failed_hard_gates": verdict["failed_hard_gates"],
                **({"binding_errors": binding_errors} if binding_errors else {}),
            }
        elif name in companion_checks:
            checks[name] = companion_checks[name]
    doc: dict[str, Any] = {
        "schema": promote.SOAK_SCHEMA,
        "artifact_binding": {
            "wheels_sha256": artifact.get("wheels_sha256"),
            "image_digests": artifact.get("image_digests"),
            "config_digest": artifact.get("config_digest"),
            "config": artifact.get("config") or config_ref,
        },
        "checks": checks,
        "findings": list(findings) if findings is not None else [],
    }
    errors = [*binding_errors, *promote.validate_soak(doc, evidence=release_evidence)]
    return doc, errors


# ─────────────────────────────────── CLI ─────────────────────────────────────


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


async def _restore_rate_limit_headroom(cooldown_seconds: float, *, isolated_token: bool) -> float:
    """Restore rate-limit headroom before the exactly-once race.

    When an isolated principal token is supplied for the idempotency probe, no
    cooldown is required. Otherwise wait ``cooldown_seconds`` so the shared
    principal's per-replica sliding limiter bucket recovers before racing.
    """
    if isolated_token or cooldown_seconds <= 0:
        return 0.0
    await asyncio.sleep(cooldown_seconds)
    return cooldown_seconds


async def _run_live_soak(args: argparse.Namespace) -> int:
    replicas = tuple(u.strip() for u in args.replica_urls.split(",") if u.strip())
    profile = SoakProfile(
        lb_url=args.lb_url,
        replica_urls=replicas,
        sustain_seconds=args.sustain_seconds,
        workers=args.workers,
        rps=args.rps,
        exactly_once_concurrency=args.exactly_once_concurrency,
        rate_limit_burst_requests=args.rate_limit_burst,
        restart_delay_seconds=args.restart_delay_seconds,
    )
    config_paths = [Path(p) for p in args.config]
    config_digest, config_ref = compute_config_digest(config_paths)
    api_token = args.api_token or ""
    eo_token = args.exactly_once_api_token or api_token
    isolated_eo = bool(args.exactly_once_api_token and args.exactly_once_api_token != api_token)
    async with shared_client(timeout=10.0) as client:
        if not await _check_lb_reachable(client, profile.lb_url):
            return EXIT_SKIP if args.skip_if_unavailable else EXIT_FAIL
        failover_hook = _make_failover_hook(args, client, replicas, api_token)
        load_summary, failover = await run_sustained_load(
            client, profile, api_token, failover_hook=failover_hook
        )
        await _restore_rate_limit_headroom(
            args.exactly_once_cooldown_seconds, isolated_token=isolated_eo
        )
        eo_tasks = await phase_exactly_once_tasks(
            client,
            profile.lb_url,
            eo_token,
            profile.workspace_path,
            profile.exactly_once_concurrency,
        )
        rl_matrix = await phase_rate_limit_matrix(
            client, profile.lb_url, replicas, api_token, profile.rate_limit_burst_requests
        )
    artifact = _build_artifact_block(args, config_digest, config_ref)
    record = {
        "recorded_at": datetime.now(UTC).isoformat(),
        "lb_url": profile.lb_url,
        "replica_urls": list(replicas),
        "sustain_seconds": profile.sustain_seconds,
        "artifact": artifact,
        "load": load_summary,
        "replica_failover": failover,
        "exactly_once_tasks": eo_tasks,
        "exactly_once_schedule": _load_json(Path(args.schedule_probe_json))
        if args.schedule_probe_json
        else {"runs_created": 0, "duplicate_fires": 0},
        "rate_limit": rl_matrix,
        "non_terminal_runs_after_settle": args.non_terminal_runs,
        "resources": _load_json(Path(args.resources_json)) if args.resources_json else {},
    }
    verdict = evaluate_soak_record(record)
    out = {"record": record, "verdict": verdict}
    _write_json(Path(args.output), out)
    if args.markdown_out:
        Path(args.markdown_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown_out).write_text(
            render_markdown_report(record, verdict), encoding="utf-8"
        )
    return EXIT_OK if verdict["promotion_ready"] else EXIT_FAIL


async def _check_lb_reachable(client: httpx.AsyncClient, lb_url: str) -> bool:
    try:
        resp = await client.get(f"{lb_url.rstrip('/')}/health/live")
    except httpx.HTTPError:
        return False
    return resp.status_code == 200


def _resolve_restart_replica_url(restart_replica_url: str, replicas: tuple[str, ...]) -> str:
    """Resolve and validate the direct origin URL for the restarted container."""
    target = restart_replica_url.strip().rstrip("/")
    normalized = {u.strip().rstrip("/"): u for u in replicas}
    if not target:
        raise ValueError("--restart-replica-url is required when --restart-container is set")
    if target not in normalized:
        raise ValueError(
            f"--restart-replica-url {restart_replica_url!r} must match one of --replica-urls"
        )
    return normalized[target]


def _make_failover_hook(
    args: argparse.Namespace,
    client: httpx.AsyncClient,
    replicas: tuple[str, ...],
    api_token: str,
) -> Callable[[], Awaitable[dict[str, Any]]] | None:
    if not args.restart_container or len(replicas) < 2:
        return None
    target_url = _resolve_restart_replica_url(args.restart_replica_url, replicas)

    async def _hook() -> dict[str, Any]:
        result = await asyncio.to_thread(
            docker_restart_container, args.restart_container, args.restart_delay_seconds
        )
        result["replica_url"] = target_url
        result["rejoined_ready"] = await wait_replica_ready(client, target_url, api_token)
        return result

    return _hook


def _build_artifact_block(
    args: argparse.Namespace, config_digest: str, config_ref: str
) -> dict[str, Any]:
    if args.release_evidence:
        ev = _load_json(Path(args.release_evidence))
        return {
            "exact_rc_artifact": True,
            "commit": ev.get("commit", ""),
            "wheels_sha256": ev.get("wheels"),
            "image_digests": ev.get("images"),
            "config_digest": config_digest,
            "config": config_ref,
        }
    return {
        "exact_rc_artifact": False,
        "commit": "",
        "config_digest": config_digest,
        "config": config_ref,
    }


def _cmd_evaluate(args: argparse.Namespace) -> int:
    raw = _load_json(Path(args.input))
    record = raw["record"] if isinstance(raw, dict) and "record" in raw else raw
    verdict = evaluate_soak_record(record)
    if args.output:
        _write_json(Path(args.output), verdict)
    if args.markdown_out:
        Path(args.markdown_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown_out).write_text(
            render_markdown_report(record, verdict), encoding="utf-8"
        )
    print(json.dumps(verdict, indent=2, sort_keys=True))
    return EXIT_OK if verdict["promotion_ready"] else EXIT_FAIL


def _cmd_build_promotion_evidence(args: argparse.Namespace) -> int:
    release_evidence = _load_json(Path(args.release_evidence))
    raw_soak = _load_json(Path(args.soak_input))
    record = raw_soak["record"] if isinstance(raw_soak, dict) and "record" in raw_soak else raw_soak
    companion = _load_json(Path(args.companion_checks)) if args.companion_checks else {}
    findings = _load_json(Path(args.findings)) if args.findings else []
    doc, errors = build_promotion_soak_evidence(
        release_evidence=release_evidence,
        soak_record=record,
        config_paths=[Path(p) for p in args.config],
        companion_checks=companion,
        soak_evidence_refs=list(args.evidence_ref),
        findings=findings,
    )
    _write_json(Path(args.output), doc)
    if errors:
        for err in errors:
            print(f"::error::{err}", file=sys.stderr)
        return EXIT_FAIL
    print(f"validated Schema-1 soak-evidence written to {args.output}")
    return EXIT_OK


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="M3-A #860 multi-replica soak driver")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run live multi-replica soak against a deployment")
    run_p.add_argument("--lb-url", required=True)
    run_p.add_argument("--replica-urls", required=True, help="Comma-separated replica origins")
    run_p.add_argument("--api-token", default="")
    run_p.add_argument(
        "--exactly-once-api-token",
        default="",
        help="Optional isolated bearer token for the exactly-once idempotency phase",
    )
    run_p.add_argument(
        "--exactly-once-cooldown-seconds",
        type=float,
        default=65.0,
        help="Cooldown before the exactly-once race when sharing --api-token",
    )
    run_p.add_argument(
        "--sustain-seconds", type=float, default=float(PROMOTION_MIN_SUSTAIN_SECONDS)
    )
    run_p.add_argument("--workers", type=int, default=6)
    run_p.add_argument("--rps", type=float, default=8.0)
    run_p.add_argument("--exactly-once-concurrency", type=int, default=12)
    run_p.add_argument("--rate-limit-burst", type=int, default=800)
    run_p.add_argument("--restart-container", default="")
    run_p.add_argument(
        "--restart-replica-url",
        default="",
        help="Direct origin URL of --restart-container; must be one of --replica-urls",
    )
    run_p.add_argument("--restart-delay-seconds", type=float, default=12.0)
    run_p.add_argument(
        "--non-terminal-runs",
        type=int,
        default=None,
        help="Observed post-settle non-terminal run count (required for promotion; fails closed if omitted)",
    )
    run_p.add_argument("--schedule-probe-json", default="")
    run_p.add_argument("--resources-json", default="")
    run_p.add_argument("--release-evidence", default="")
    run_p.add_argument("--config", action="append", default=[str(DEFAULT_CONFIG_PATH)])
    run_p.add_argument("--output", required=True)
    run_p.add_argument("--markdown-out", default="")
    run_p.add_argument("--skip-if-unavailable", action="store_true")

    eval_p = sub.add_parser("evaluate", help="Evaluate a recorded soak JSON against thresholds")
    eval_p.add_argument("--input", required=True)
    eval_p.add_argument("--output", default="")
    eval_p.add_argument("--markdown-out", default="")

    promo_p = sub.add_parser(
        "build-promotion-evidence",
        help="Emit and validate Schema-1 soak-evidence.json for promote_release.py",
    )
    promo_p.add_argument("--release-evidence", required=True)
    promo_p.add_argument("--soak-input", required=True)
    promo_p.add_argument("--companion-checks", default="")
    promo_p.add_argument("--findings", default="")
    promo_p.add_argument("--config", action="append", required=True)
    promo_p.add_argument("--evidence-ref", action="append", required=True)
    promo_p.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        return asyncio.run(_run_live_soak(args))
    if args.command == "evaluate":
        return _cmd_evaluate(args)
    return _cmd_build_promotion_evidence(args)


if __name__ == "__main__":
    raise SystemExit(main())
