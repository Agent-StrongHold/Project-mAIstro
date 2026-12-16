#!/usr/bin/env python3
"""Multi-user concurrency and 4-axis performance load harness.

Measures real async workloads across four runtime performance axes without
synthetic sleeps pretending to be work:

1. Event-loop health: 10 ms background asyncio heartbeat lag while large
   (>= 8 KB) Warden scans, offloaded Argon2id password operations, ASGI
   requests, and concurrent session turns execute.
2. CPU & throughput: real pure-ASGI middleware stack (RequestID, PayloadSize,
   SecurityHeaders, RateLimit, NonSSEGZip) exercised across simulated pods.
3. I/O latency & concurrency: multi-pod SessionWorkingSetManager turns, LRU /
   RAM eviction + close-time idempotent consolidation into a shared durable
   EpisodicStore, LaneGate LIVE vs. saturated BACKGROUND contention, and
   cross-pod RateLimiterBackend enforcement.
4. Wire & memory footprint: raw vs. gzip-compressed JSON response bytes (plus
   proof that text/event-stream stays uncompressed), cross-platform OS RSS,
   tracemalloc peak memory, and MB per active session.

Usage:
    uv run python scripts/bench_concurrent_users.py --users 50 \
        --turns-per-session 5 --pods 2 --backend memory --strict
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import gc
import gzip
import json
import math
import os
import resource
import subprocess
import sys
import tempfile
import time
import tracemalloc
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

_REPO_ROOT = Path(__file__).resolve().parents[1]
for _rel_src in ("packages/maistro-core/src", "packages/maistro-server/src"):
    _src_path = str(_REPO_ROOT / _rel_src)
    if _src_path not in sys.path:
        sys.path.insert(0, _src_path)

import aiosqlite  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402

from maistro.memory.episodic.store import InMemoryEpisodicStore  # noqa: E402
from maistro.memory.exposure import Actor, MemoryExposureMode  # noqa: E402
from maistro.memory.working_graph import (  # noqa: E402
    RehydrateScope,
    SessionWorkingSetManager,
)
from maistro.memory.working_graph.types import (  # noqa: E402
    CanonicalRef,
    NodeKind,
    WorkingGraphNode,
)
from maistro.observability.middleware import RequestIDMiddleware  # noqa: E402
from maistro.persistence import get_pool, release_pool  # noqa: E402
from maistro.persistence.pg_episodic import PgEpisodicStore  # noqa: E402
from maistro.persistence.sqlite_episodic import SqliteEpisodicStore  # noqa: E402
from maistro.security.passwords import hash_password, verify_password  # noqa: E402
from maistro.security.rate_limiter import (  # noqa: E402
    RateLimiterBackend,
    create_rate_limiter_backend,
)
from maistro.security.warden.detector import Warden  # noqa: E402
from maistro.tasks.lanes import Lane, LaneGate  # noqa: E402
from maistro.types.memory import EpisodicMemory, MemoryScope, MemoryTier  # noqa: E402
from maistro_server.api.middleware import (  # noqa: E402
    NonSSEGZipMiddleware,
    PayloadSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)
from maistro_server.api.rate_limit import RateLimitMiddleware  # noqa: E402

BackendKind = Literal["memory", "sqlite", "postgres"]

_HEARTBEAT_INTERVAL_S = 0.010
_BYTES_PER_MIB = 1024.0 * 1024.0
_LARGE_WARDEN_PARAGRAPH = (
    "Engineering design notes covering distributed connection pooling, "
    "idempotent episodic memory consolidation, pure ASGI middleware framing, "
    "backpressure under lane-reserved scheduling, and bounded per-session "
    "working sets across stateless pods. "
)
_LARGE_WARDEN_PAYLOAD = _LARGE_WARDEN_PARAGRAPH * 40  # ~9.6 KB (> 8 KB offload threshold)
_SMALL_WARDEN_PROMPT = "Summarize the open workspace milestones and recent session notes."


@dataclass(frozen=True)
class BenchmarkConfig:
    """Configuration for a multi-user concurrency benchmark run."""

    users: int = 50
    turns_per_session: int = 5
    pods: int = 2
    backend: BackendKind = "memory"
    database_url: str | None = None
    redis_url: str | None = None
    max_active_sessions: int = 64
    max_loop_lag_ms: float = 100.0
    sqlite_path: Path | None = None
    strict: bool = False
    output: Path | None = None


@dataclass
class BenchmarkReport:
    """Complete 4-axis benchmark measurements and correctness invariants."""

    benchmark: str
    backend: str
    users: int
    turns_per_session: int
    pods: int
    max_active_sessions: int
    elapsed_seconds: float

    # Axis 1: Event-loop health
    event_loop_max_lag_ms: float
    event_loop_p99_lag_ms: float
    heartbeat_samples: int
    warden_scans_completed: int
    password_ops_completed: int

    # Axis 2: CPU & throughput
    total_ops: int
    ops_per_sec: float
    middleware_p50_ms: float
    middleware_p95_ms: float
    middleware_p99_ms: float

    # Axis 3: I/O latency & concurrency
    turn_p50_ms: float
    turn_p95_ms: float
    turn_p99_ms: float
    consolidation_p95_ms: float
    live_vs_bg_p95_ms: float
    live_lane_p95_ms: float
    background_lane_p95_ms: float
    rate_limited_429_count: int
    evictions_lru: int
    evictions_ram: int
    consolidations_completed: int
    rehydrations_completed: int

    # Axis 4: Wire & memory footprint
    gzip_compression_ratio: float
    raw_response_bytes: int
    compressed_response_bytes: int
    sse_uncompressed_ok: bool
    peak_rss_mb: float
    current_rss_mb: float
    tracemalloc_peak_mb: float
    mb_per_active_session: float
    peak_active_sessions: int

    # Hard correctness invariants
    zero_cross_user_leakage: bool
    record_conservation_ok: bool
    expected_durable_records: int
    observed_durable_records: int
    duplicate_memory_ids: int
    strict_passed: bool
    strict_failures: list[str] = field(default_factory=list)


@dataclass
class _SessionWorkloadResult:
    turn_latencies_ms: list[float]
    middleware_latencies_ms: list[float]
    raw_response_bytes: int
    compressed_response_bytes: int
    middleware_429_count: int
    in_turn_leakage_detected: bool
    ops_completed: int


@dataclass
class _CpuWorkloadResult:
    warden_scans_completed: int
    password_ops_completed: int


@dataclass
class _LaneWorkloadResult:
    live_latencies_ms: list[float]
    background_latencies_ms: list[float]
    ops_completed: int


@dataclass
class _SharedChecksResult:
    sse_uncompressed_ok: bool
    rate_limited_429_count: int
    ops_completed: int


@dataclass
class _ConservationResult:
    zero_cross_user_leakage: bool
    record_conservation_ok: bool
    expected_durable_records: int
    observed_durable_records: int
    duplicate_memory_ids: int


@dataclass
class _BackendHandles:
    episodic_store: _TimedEpisodicStore
    rate_limiter: RateLimiterBackend
    consolidation_latencies_ms: list[float]


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(pct / 100.0 * len(ordered)) - 1)
    return ordered[max(index, 0)]


def _peak_rss_mb() -> float:
    """Return process peak RSS in MiB across macOS (bytes) and Linux (KiB)."""
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if sys.platform == "darwin":
        return raw / _BYTES_PER_MIB
    return raw / 1024.0


def _current_rss_mb() -> float:
    """Return current process RSS in MiB across Linux (/proc) and macOS (ps)."""
    proc_status = Path("/proc/self/status")
    if proc_status.exists():
        for line in proc_status.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    try:
        # SECURITY-REVIEW: fixed static ps argv with own PID only, no untrusted input.
        completed = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(os.getpid())],
            capture_output=True,
            text=True,
            check=False,
            timeout=2.0,
        )
        rss_text = completed.stdout.strip()
        if completed.returncode == 0 and rss_text:
            return int(rss_text) / 1024.0
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return _peak_rss_mb()


def _validate_config(config: BenchmarkConfig) -> str | None:
    if config.users < 1:
        raise ValueError("users must be >= 1")
    if config.turns_per_session < 1:
        raise ValueError("turns_per_session must be >= 1")
    if config.pods < 1:
        raise ValueError("pods must be >= 1")
    if config.max_active_sessions < 1:
        raise ValueError("max_active_sessions must be >= 1")
    if config.max_loop_lag_ms <= 0:
        raise ValueError("max_loop_lag_ms must be > 0")
    if config.backend != "postgres":
        return None
    dsn = config.database_url or os.getenv("MAISTRO_TEST_PG_DSN") or os.getenv("DATABASE_URL")
    if not dsn or not dsn.strip():
        raise ValueError(
            "postgres backend requires --database-url, MAISTRO_TEST_PG_DSN, or DATABASE_URL"
        )
    return dsn.strip()


class _UpsertingInMemoryEpisodicStore(InMemoryEpisodicStore):
    """In-memory durable store mirroring Pg/SQLite ON CONFLICT upsert semantics."""

    async def store(self, memory: EpisodicMemory, *, actor: Actor = Actor.AGENT) -> str:
        await super().store(memory, actor=actor)
        self._memories = [m for m in self._memories if m.memory_id != memory.memory_id]
        self._memories.append(memory)
        return memory.memory_id

    async def store_batch(
        self,
        memories: Sequence[EpisodicMemory],
        *,
        actor: Actor = Actor.SYSTEM,
    ) -> list[str]:
        ids: list[str] = []
        for mem in memories:
            ids.append(await self.store(mem, actor=actor))
        return ids


class _TimedEpisodicStore:
    """Proxy timing durable consolidation flushes and optionally serializing SQLite."""

    def __init__(
        self,
        inner: Any,
        latencies_ms: list[float],
        *,
        lock: asyncio.Lock | None = None,
    ) -> None:
        self._inner = inner
        self._latencies_ms = latencies_ms
        self._lock = lock

    async def store(self, memory: EpisodicMemory, *, actor: Actor = Actor.SYSTEM) -> str:
        started = time.perf_counter()
        if self._lock is not None:
            async with self._lock:
                memory_id = str(await self._inner.store(memory, actor=actor))
        else:
            memory_id = str(await self._inner.store(memory, actor=actor))
        self._latencies_ms.append((time.perf_counter() - started) * 1000.0)
        return memory_id

    async def store_batch(
        self,
        memories: Sequence[EpisodicMemory],
        *,
        actor: Actor = Actor.SYSTEM,
    ) -> list[str]:
        started = time.perf_counter()
        if self._lock is not None:
            async with self._lock:
                ids = await self._write_inner_batch(memories, actor=actor)
        else:
            ids = await self._write_inner_batch(memories, actor=actor)
        self._latencies_ms.append((time.perf_counter() - started) * 1000.0)
        return ids

    async def _write_inner_batch(
        self,
        memories: Sequence[EpisodicMemory],
        *,
        actor: Actor,
    ) -> list[str]:
        if hasattr(self._inner, "store_batch"):
            return list(await self._inner.store_batch(memories, actor=actor))
        return [str(await self._inner.store(mem, actor=actor)) for mem in memories]

    async def list_by_scope(self, **kwargs: Any) -> list[EpisodicMemory]:
        if self._lock is not None:
            async with self._lock:
                return list(await self._inner.list_by_scope(**kwargs))
        return list(await self._inner.list_by_scope(**kwargs))

    async def retrieve(self, query: str, **kwargs: Any) -> list[EpisodicMemory]:
        if self._lock is not None:
            async with self._lock:
                return list(await self._inner.retrieve(query, **kwargs))
        return list(await self._inner.retrieve(query, **kwargs))


@contextlib.asynccontextmanager
async def _open_backend(
    config: BenchmarkConfig,
    pg_dsn: str | None,
) -> AsyncIterator[_BackendHandles]:
    consolidation_latencies_ms: list[float] = []
    if config.backend == "memory":
        raw_store = _UpsertingInMemoryEpisodicStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        limiter = create_rate_limiter_backend(redis_url=config.redis_url)
        try:
            yield _BackendHandles(
                episodic_store=_TimedEpisodicStore(raw_store, consolidation_latencies_ms),
                rate_limiter=limiter,
                consolidation_latencies_ms=consolidation_latencies_ms,
            )
        finally:
            await _close_rate_limiter(limiter)
        return

    if config.backend == "sqlite":
        async with _open_sqlite_backend(config, consolidation_latencies_ms) as handles:
            yield handles
        return

    assert pg_dsn is not None
    pool = await get_pool(pg_dsn)
    limiter = create_rate_limiter_backend(pool=pool, redis_url=config.redis_url)
    try:
        pg_store = PgEpisodicStore(pool, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        await pg_store.ensure_schema()
        yield _BackendHandles(
            episodic_store=_TimedEpisodicStore(pg_store, consolidation_latencies_ms),
            rate_limiter=limiter,
            consolidation_latencies_ms=consolidation_latencies_ms,
        )
    finally:
        await _close_rate_limiter(limiter)
        await release_pool(pool)


@contextlib.asynccontextmanager
async def _open_sqlite_backend(
    config: BenchmarkConfig,
    consolidation_latencies_ms: list[float],
) -> AsyncIterator[_BackendHandles]:
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    if config.sqlite_path is not None:
        db_path = config.sqlite_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix="maistro-bench-sqlite-")
        db_path = Path(temp_dir.name) / "bench_episodic.db"

    conn = await aiosqlite.connect(str(db_path))
    limiter = create_rate_limiter_backend(redis_url=config.redis_url)
    try:
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA busy_timeout=5000")
        sqlite_store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        await sqlite_store.ensure_schema()
        yield _BackendHandles(
            episodic_store=_TimedEpisodicStore(
                sqlite_store,
                consolidation_latencies_ms,
                lock=asyncio.Lock(),
            ),
            rate_limiter=limiter,
            consolidation_latencies_ms=consolidation_latencies_ms,
        )
    finally:
        await _close_rate_limiter(limiter)
        await conn.close()
        if temp_dir is not None:
            temp_dir.cleanup()


async def _close_rate_limiter(limiter: RateLimiterBackend) -> None:
    aclose = getattr(limiter, "aclose", None)
    if callable(aclose):
        await aclose()


class _EventLoopMonitor:
    """Background 10 ms asyncio heartbeat task measuring event-loop scheduling lag."""

    def __init__(self, interval_s: float = _HEARTBEAT_INTERVAL_S) -> None:
        self._interval_s = interval_s
        self._stop = asyncio.Event()
        self._lags_ms: list[float] = []
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="bench-event-loop-heartbeat")

    async def _run(self) -> None:
        expected = time.perf_counter() + self._interval_s
        while not self._stop.is_set():
            await asyncio.sleep(self._interval_s)
            now = time.perf_counter()
            self._lags_ms.append(max(0.0, (now - expected) * 1000.0))
            expected = now + self._interval_s

    async def stop(self) -> tuple[float, float, int]:
        self._stop.set()
        if self._task is not None:
            await self._task
        max_lag = max(self._lags_ms, default=0.0)
        p99_lag = _percentile(self._lags_ms, 99.0)
        return max_lag, p99_lag, len(self._lags_ms)


def _bench_payload_body(pod_index: int) -> dict[str, Any]:
    return {
        "pod": f"pod-{pod_index}",
        "status": "ok",
        "capabilities": [
            {
                "slot": f"capability.slot.{idx}",
                "provider": "maistro-core",
                "status": "healthy",
                "summary": "Governed runtime capability slot for concurrent workspace sessions.",
            }
            for idx in range(28)
        ],
    }


def _build_pod_asgi_app(pod_index: int, rate_limiter: RateLimiterBackend) -> FastAPI:
    """Build one simulated pod's pure-ASGI middleware stack in production order."""
    app = FastAPI()
    payload = _bench_payload_body(pod_index)

    async def _payload_endpoint() -> JSONResponse:
        return JSONResponse(payload)

    async def _sse_endpoint() -> StreamingResponse:
        async def _events() -> AsyncIterator[bytes]:
            yield (f"event: profile.updated\ndata: {'p' * 700}\n\n").encode()
            yield (f"event: permissions.changed\ndata: {'q' * 700}\n\n").encode()

        return StreamingResponse(_events(), media_type="text/event-stream")

    app.add_api_route("/v1/bench/payload", _payload_endpoint, methods=["GET"])
    app.add_api_route("/v1/bench/events", _sse_endpoint, methods=["GET"])

    # Exact production order (innermost -> outermost).
    app.add_middleware(RateLimitMiddleware, backend=rate_limiter)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(PayloadSizeLimitMiddleware, max_bytes=1_048_576)
    app.add_middleware(NonSSEGZipMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    # Build the middleware stack eagerly (matching uvicorn startup) so the
    # first benchmark request does not include one-time stack construction.
    app.middleware_stack = app.build_middleware_stack()
    return app


async def _asgi_get(
    app: FastAPI,
    path: str,
    *,
    client_ip: str,
    accept_gzip: bool = True,
) -> tuple[int, dict[bytes, bytes], bytes]:
    """Execute one in-process ASGI GET capturing raw wire bytes without auto-decompression."""
    sent: list[dict[str, Any]] = []
    request_sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    async def _send(message: dict[str, Any]) -> None:
        sent.append(message)

    headers: list[tuple[bytes, bytes]] = []
    if accept_gzip:
        headers.append((b"accept-encoding", b"gzip"))

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("latin-1"),
            "query_string": b"",
            "headers": headers,
            "client": (client_ip, 40000),
            "server": ("benchserver", 80),
        },
        _receive,
        _send,
    )
    start = next(m for m in sent if m["type"] == "http.response.start")
    resp_headers = {k.lower(): v for k, v in start["headers"]}
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), resp_headers, body


def _user_identity(run_id: str, user_index: int) -> dict[str, str]:
    return {
        "org_id": f"{run_id}-org-{user_index}",
        "team_id": f"{run_id}-team-{user_index % 8}",
        "user_id": f"{run_id}-user-{user_index}",
        "agent_id": f"{run_id}-agent-{user_index}",
        "workspace_id": f"{run_id}-ws-{user_index}",
        "session_id": f"{run_id}-sess-{user_index}",
        "project_id": f"{run_id}-proj-{user_index}",
        "client_ip": f"10.{(user_index >> 16) & 255}.{(user_index >> 8) & 255}.{user_index & 255}",
    }


def _make_turn_episode(
    run_id: str,
    user_index: int,
    turn_index: int,
    ident: dict[str, str],
) -> EpisodicMemory:
    now = datetime.now(UTC)
    content = (
        f"user{user_index} turn{turn_index} "
        f"alpha{user_index}x{turn_index} "
        f"beta{turn_index * 17 + user_index} "
        f"gamma{user_index * 31 + turn_index} "
        f"delta{turn_index} epsilon{user_index}"
    )
    return EpisodicMemory(
        memory_id=f"{run_id}-u{user_index}-t{turn_index}",
        tier=MemoryTier.LESSON,
        content=content,
        weight=0.55 + (turn_index % 4) * 0.05,
        org_id=ident["org_id"],
        team_id=ident["team_id"],
        agent_id=ident["agent_id"],
        user_id=ident["user_id"],
        scope=MemoryScope.USER,
        project_id=ident["project_id"],
        source="bench_concurrent_users",
        context={
            "workspace_id": ident["workspace_id"],
            "session_id": ident["session_id"],
            "turn_index": turn_index,
        },
        created_at=now,
        last_accessed_at=now,
    )


def _make_turn_node(
    run_id: str,
    user_index: int,
    turn_index: int,
    ident: dict[str, str],
) -> WorkingGraphNode:
    node_id = f"{run_id}:u{user_index}:t{turn_index}"
    return WorkingGraphNode(
        node_id=node_id,
        kind=NodeKind.MEMORY,
        label=f"user{user_index} turn{turn_index}",
        content=f"graph node for user{user_index} turn{turn_index}",
        workspace_id=ident["workspace_id"],
        ref=CanonicalRef(workspace_id=ident["workspace_id"], memory_id=node_id),
    )


def _episode_belongs_to_user(ep: EpisodicMemory, ident: dict[str, str]) -> bool:
    return (
        ep.user_id == ident["user_id"]
        and ep.org_id == ident["org_id"]
        and ep.context.get("workspace_id") == ident["workspace_id"]
        and ep.context.get("session_id") == ident["session_id"]
    )


async def _run_one_user_session(
    *,
    run_id: str,
    user_index: int,
    turns_per_session: int,
    manager: SessionWorkingSetManager,
    app: FastAPI,
    semaphore: asyncio.Semaphore,
) -> _SessionWorkloadResult:
    ident = _user_identity(run_id, user_index)
    scope = RehydrateScope(
        org_id=ident["org_id"],
        team_id=ident["team_id"],
        user_id=ident["user_id"],
        agent_id=ident["agent_id"],
        project_id=ident["project_id"],
        limit=max(200, turns_per_session + 50),
    )
    turn_latencies_ms: list[float] = []
    middleware_latencies_ms: list[float] = []
    raw_bytes = 0
    compressed_bytes = 0
    middleware_429 = 0
    leakage = False
    ops = 0

    for turn in range(turns_per_session):
        async with semaphore:
            ep = _make_turn_episode(run_id, user_index, turn, ident)
            node = _make_turn_node(run_id, user_index, turn, ident)

            turn_start = time.perf_counter()
            await manager.record_episode(
                ident["workspace_id"],
                ident["session_id"],
                ep,
                rehydrate_scope=scope,
            )
            await manager.upsert_node(
                ident["workspace_id"],
                ident["session_id"],
                node,
                rehydrate_scope=scope,
            )
            recalled = await manager.retrieve_episodes(
                ident["workspace_id"],
                ident["session_id"],
                f"user{user_index} turn{turn}",
                org_id=ident["org_id"],
                user_id=ident["user_id"],
                agent_id=ident["agent_id"],
                limit=turns_per_session + 5,
                rehydrate_scope=scope,
            )
            graph_hits = await manager.search_graph(
                ident["workspace_id"],
                ident["session_id"],
                f"user{user_index}",
                limit=turns_per_session + 5,
                rehydrate_scope=scope,
            )
            turn_latencies_ms.append((time.perf_counter() - turn_start) * 1000.0)
            ops += 1

            if any(not _episode_belongs_to_user(item, ident) for item in recalled):
                leakage = True
            if any(
                hit.workspace_id != ident["workspace_id"]
                or not hit.node_id.startswith(f"{run_id}:u{user_index}:")
                for hit in graph_hits
            ):
                leakage = True

            mw_start = time.perf_counter()
            status, headers, body = await _asgi_get(
                app,
                "/v1/bench/payload",
                client_ip=ident["client_ip"],
                accept_gzip=True,
            )
            middleware_latencies_ms.append((time.perf_counter() - mw_start) * 1000.0)
            ops += 1

            if status == 429:
                middleware_429 += 1
            elif status == 200 and headers.get(b"content-encoding") == b"gzip":
                compressed_bytes += len(body)
                raw_bytes += len(gzip.decompress(body))
            else:
                compressed_bytes += len(body)
                raw_bytes += len(body)

            # Yield while still holding the turn permit so zero-I/O in-memory
            # backends bound work per event-loop tick (preventing all N users
            # from running back-to-back in one tick before timers fire).
            await asyncio.sleep(0)

        # Yield after releasing the permit so waiting users interleave across
        # the LRU working-set cap and exercise real rehydration.
        await asyncio.sleep(0)

    return _SessionWorkloadResult(
        turn_latencies_ms=turn_latencies_ms,
        middleware_latencies_ms=middleware_latencies_ms,
        raw_response_bytes=raw_bytes,
        compressed_response_bytes=compressed_bytes,
        middleware_429_count=middleware_429,
        in_turn_leakage_detected=leakage,
        ops_completed=ops,
    )


async def _run_all_user_sessions(
    *,
    run_id: str,
    config: BenchmarkConfig,
    pod_managers: Sequence[SessionWorkingSetManager],
    pod_apps: Sequence[FastAPI],
) -> _SessionWorkloadResult:
    # Keep zero-I/O in-memory coroutine bursts bounded per event-loop tick
    # while preserving real multi-user interleaving across pods.
    concurrency = asyncio.Semaphore(min(config.users, max(4, config.pods * 2)))
    per_user = await asyncio.gather(
        *(
            _run_one_user_session(
                run_id=run_id,
                user_index=u,
                turns_per_session=config.turns_per_session,
                manager=pod_managers[u % config.pods],
                app=pod_apps[u % config.pods],
                semaphore=concurrency,
            )
            for u in range(config.users)
        )
    )
    return _SessionWorkloadResult(
        turn_latencies_ms=[t for r in per_user for t in r.turn_latencies_ms],
        middleware_latencies_ms=[m for r in per_user for m in r.middleware_latencies_ms],
        raw_response_bytes=sum(r.raw_response_bytes for r in per_user),
        compressed_response_bytes=sum(r.compressed_response_bytes for r in per_user),
        middleware_429_count=sum(r.middleware_429_count for r in per_user),
        in_turn_leakage_detected=any(r.in_turn_leakage_detected for r in per_user),
        ops_completed=sum(r.ops_completed for r in per_user),
    )


async def _run_cpu_offload_workload(
    *,
    users: int,
    warden: Warden,
    warden_sem: asyncio.Semaphore,
    password_sem: asyncio.Semaphore,
) -> _CpuWorkloadResult:
    """Exercise large >= 8 KB Warden scans and offloaded Argon2id password ops."""
    scan_count = max(4, min(users, 16))
    pw_pairs = max(2, min(max(2, users // 10), 4))

    async def _one_warden_scan(idx: int) -> None:
        payload = f"{_LARGE_WARDEN_PAYLOAD} scan-{idx}"
        async with warden_sem:
            verdict = await warden.scan(payload, "user_input")
        if not verdict.clean:
            raise AssertionError(f"Expected clean benchmark Warden payload, got {verdict.flags}")

    async def _one_password_roundtrip(idx: int) -> int:
        # Synthetic ephemeral benchmark input (never a real credential).
        candidate = f"bench-ephemeral-input-{idx}-94a1c3"
        async with password_sem:
            digest = await asyncio.to_thread(hash_password, candidate)
        async with password_sem:
            verified = await asyncio.to_thread(verify_password, candidate, digest)
        if not verified:
            raise AssertionError("Argon2id round-trip verification failed")
        return 2

    scan_tasks = [_one_warden_scan(i) for i in range(scan_count)]
    pw_tasks = [_one_password_roundtrip(i) for i in range(pw_pairs)]
    results = await asyncio.gather(*scan_tasks, *pw_tasks)
    pw_ops = sum(r for r in results if isinstance(r, int))
    return _CpuWorkloadResult(warden_scans_completed=scan_count, password_ops_completed=pw_ops)


async def _run_lane_gate_workload(
    *,
    users: int,
    pods: int,
    warden: Warden,
    pod_apps: Sequence[FastAPI],
    cpu_sem: asyncio.Semaphore,
) -> _LaneWorkloadResult:
    """Run LIVE interactive turns alongside saturated BACKGROUND tasks via LaneGate."""
    gate = LaneGate(
        total=max(4, pods * 2),
        live_reserved=max(2, pods),
        background_reserved=1,
    )
    bg_count = max(8, min(users, 20))
    live_count = max(6, min(users, 16))
    bg_started = asyncio.Event()
    bg_in_flight = 0

    async def _bg_task(idx: int) -> float:
        nonlocal bg_in_flight
        started = time.perf_counter()
        async with gate.hold(Lane.BACKGROUND, "P5"):
            bg_in_flight += 1
            if bg_in_flight >= max(2, pods):
                bg_started.set()
            async with cpu_sem:
                await warden.scan(f"{_LARGE_WARDEN_PAYLOAD} bg-{idx}", "tool_result")
            bg_in_flight -= 1
        return (time.perf_counter() - started) * 1000.0

    async def _live_task(idx: int) -> float:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(bg_started.wait(), timeout=0.5)
        started = time.perf_counter()
        async with gate.hold(Lane.LIVE, "P0"):
            await warden.scan(f"{_SMALL_WARDEN_PROMPT} #{idx}", "user_input")
            await _asgi_get(
                pod_apps[idx % len(pod_apps)],
                "/v1/bench/payload",
                client_ip=f"10.250.0.{(idx % 250) + 1}",
                accept_gzip=True,
            )
            await asyncio.sleep(0)
        return (time.perf_counter() - started) * 1000.0

    bg_tasks = [asyncio.create_task(_bg_task(i)) for i in range(bg_count)]
    live_tasks: list[asyncio.Task[float]] = []
    for i in range(live_count):
        live_tasks.append(asyncio.create_task(_live_task(i)))
        await asyncio.sleep(0)
    bg_latencies = list(await asyncio.gather(*bg_tasks))
    live_latencies = list(await asyncio.gather(*live_tasks))
    return _LaneWorkloadResult(
        live_latencies_ms=live_latencies,
        background_latencies_ms=bg_latencies,
        ops_completed=bg_count + live_count,
    )


async def _run_shared_checks(
    *,
    run_id: str,
    pods: int,
    pod_apps: Sequence[FastAPI],
    rate_limiter: RateLimiterBackend,
) -> _SharedChecksResult:
    """Verify non-SSE gzip exemption and cross-pod shared RateLimiterBackend 429s."""
    sse_ok = True
    ops = 0
    for pod_idx, app in enumerate(pod_apps):
        status, headers, body = await _asgi_get(
            app,
            "/v1/bench/events",
            client_ip=f"10.251.0.{pod_idx + 1}",
            accept_gzip=True,
        )
        ops += 1
        if (
            status != 200
            or b"content-encoding" in headers
            or len(body) < 1024
            or b"event: profile.updated" not in body
        ):
            sse_ok = False

    burst_limit = max(2, pods)
    total_attempts = burst_limit + max(4, pods * 2)
    shared_key = f"{run_id}:cross-pod-burst"

    async def _check_from_pod(_pod_idx: int) -> bool:
        decision = await rate_limiter.check_and_increment(
            shared_key,
            limit=burst_limit,
            window_seconds=60.0,
        )
        return decision.allowed

    outcomes = await asyncio.gather(*(_check_from_pod(i % pods) for i in range(total_attempts)))
    denied = sum(1 for allowed in outcomes if not allowed)
    ops += total_attempts
    return _SharedChecksResult(
        sse_uncompressed_ok=sse_ok,
        rate_limited_429_count=denied,
        ops_completed=ops,
    )


async def _verify_durable_invariants(
    *,
    run_id: str,
    config: BenchmarkConfig,
    episodic_store: _TimedEpisodicStore,
    in_turn_leakage_detected: bool,
) -> _ConservationResult:
    """Verify zero cross-user leakage and exact durable record conservation."""
    zero_leakage = not in_turn_leakage_detected
    conservation_ok = True
    observed_ids: list[str] = []
    expected_total = config.users * config.turns_per_session

    for u in range(config.users):
        ident = _user_identity(run_id, u)
        expected_user_ids = {f"{run_id}-u{u}-t{t}" for t in range(config.turns_per_session)}
        rows = await episodic_store.list_by_scope(
            org_id=ident["org_id"],
            user_id=ident["user_id"],
            agent_id=ident["agent_id"],
            project_id=ident["project_id"],
            limit=config.turns_per_session + 50,
        )
        if any(not _episode_belongs_to_user(row, ident) for row in rows):
            zero_leakage = False
        row_ids = [row.memory_id for row in rows]
        if len(row_ids) != len(set(row_ids)) or set(row_ids) != expected_user_ids:
            conservation_ok = False
        observed_ids.extend(row_ids)

    unique_ids = set(observed_ids)
    duplicate_count = len(observed_ids) - len(unique_ids)
    if duplicate_count != 0 or len(unique_ids) != expected_total:
        conservation_ok = False

    return _ConservationResult(
        zero_cross_user_leakage=zero_leakage,
        record_conservation_ok=conservation_ok,
        expected_durable_records=expected_total,
        observed_durable_records=len(unique_ids),
        duplicate_memory_ids=duplicate_count,
    )


def evaluate_strict_invariants(report: BenchmarkReport, *, max_loop_lag_ms: float) -> list[str]:
    """Return a list of violated hard invariants (empty when all pass)."""
    failures: list[str] = []
    if not report.zero_cross_user_leakage:
        failures.append("zero_cross_user_leakage failed: cross-user data observed")
    if not report.record_conservation_ok:
        failures.append(
            "record_conservation_ok failed: "
            f"expected={report.expected_durable_records} "
            f"observed={report.observed_durable_records} "
            f"duplicates={report.duplicate_memory_ids}"
        )
    if not report.sse_uncompressed_ok:
        failures.append("sse_uncompressed_ok failed: text/event-stream was altered or compressed")
    if report.event_loop_max_lag_ms > max_loop_lag_ms:
        failures.append(
            f"event_loop_max_lag_ms={report.event_loop_max_lag_ms:.2f}ms "
            f"exceeded threshold {max_loop_lag_ms:.2f}ms"
        )
    return failures


def _build_pod_managers(
    config: BenchmarkConfig,
    episodic_store: _TimedEpisodicStore,
) -> list[SessionWorkingSetManager]:
    per_pod_sessions = max(1, config.max_active_sessions // config.pods)
    max_session_bytes = max(64 * 1024, config.turns_per_session * 2048)
    max_total_bytes = max(max_session_bytes * 2, per_pod_sessions * 12 * 1024)
    return [
        SessionWorkingSetManager(
            durable_store=episodic_store,  # type: ignore[arg-type]
            max_active_sessions=per_pod_sessions,
            idle_ttl_seconds=300.0,
            max_total_bytes=max_total_bytes,
            max_session_bytes=max_session_bytes,
            checkpoint_every_n_turns=max(2, config.turns_per_session),
        )
        for _ in range(config.pods)
    ]


def _assemble_report(
    *,
    config: BenchmarkConfig,
    elapsed_seconds: float,
    loop_stats: tuple[float, float, int],
    session_res: _SessionWorkloadResult,
    cpu_res: _CpuWorkloadResult,
    lane_res: _LaneWorkloadResult,
    shared_res: _SharedChecksResult,
    consolidation_latencies_ms: Sequence[float],
    pod_managers: Sequence[SessionWorkingSetManager],
    memory_stats: tuple[float, float, float, float, int],
    conservation: _ConservationResult,
) -> BenchmarkReport:
    max_lag_ms, p99_lag_ms, heartbeat_samples = loop_stats
    peak_rss_mb, current_rss_mb, tracemalloc_peak_mb, mb_per_session, peak_active = memory_stats

    total_ops = (
        session_res.ops_completed
        + cpu_res.warden_scans_completed
        + cpu_res.password_ops_completed
        + lane_res.ops_completed
        + shared_res.ops_completed
    )
    ops_per_sec = total_ops / max(elapsed_seconds, 1e-6)
    compression_ratio = (
        session_res.compressed_response_bytes / session_res.raw_response_bytes
        if session_res.raw_response_bytes > 0
        else 1.0
    )
    live_p95 = _percentile(lane_res.live_latencies_ms, 95.0)
    bg_p95 = _percentile(lane_res.background_latencies_ms, 95.0)
    manager_stats = [m.stats() for m in pod_managers]

    report = BenchmarkReport(
        benchmark="concurrent-users-4-axis",
        backend=config.backend,
        users=config.users,
        turns_per_session=config.turns_per_session,
        pods=config.pods,
        max_active_sessions=config.max_active_sessions,
        elapsed_seconds=round(elapsed_seconds, 4),
        event_loop_max_lag_ms=round(max_lag_ms, 3),
        event_loop_p99_lag_ms=round(p99_lag_ms, 3),
        heartbeat_samples=heartbeat_samples,
        warden_scans_completed=cpu_res.warden_scans_completed,
        password_ops_completed=cpu_res.password_ops_completed,
        total_ops=total_ops,
        ops_per_sec=round(ops_per_sec, 2),
        middleware_p50_ms=round(_percentile(session_res.middleware_latencies_ms, 50.0), 3),
        middleware_p95_ms=round(_percentile(session_res.middleware_latencies_ms, 95.0), 3),
        middleware_p99_ms=round(_percentile(session_res.middleware_latencies_ms, 99.0), 3),
        turn_p50_ms=round(_percentile(session_res.turn_latencies_ms, 50.0), 3),
        turn_p95_ms=round(_percentile(session_res.turn_latencies_ms, 95.0), 3),
        turn_p99_ms=round(_percentile(session_res.turn_latencies_ms, 99.0), 3),
        consolidation_p95_ms=round(_percentile(consolidation_latencies_ms, 95.0), 3),
        live_vs_bg_p95_ms=round(live_p95, 3),
        live_lane_p95_ms=round(live_p95, 3),
        background_lane_p95_ms=round(bg_p95, 3),
        rate_limited_429_count=session_res.middleware_429_count + shared_res.rate_limited_429_count,
        evictions_lru=sum(s.evictions_lru for s in manager_stats),
        evictions_ram=sum(s.evictions_ram for s in manager_stats),
        consolidations_completed=sum(s.consolidations_completed for s in manager_stats),
        rehydrations_completed=sum(s.rehydrations_completed for s in manager_stats),
        gzip_compression_ratio=round(compression_ratio, 4),
        raw_response_bytes=session_res.raw_response_bytes,
        compressed_response_bytes=session_res.compressed_response_bytes,
        sse_uncompressed_ok=shared_res.sse_uncompressed_ok,
        peak_rss_mb=round(peak_rss_mb, 3),
        current_rss_mb=round(current_rss_mb, 3),
        tracemalloc_peak_mb=round(tracemalloc_peak_mb, 3),
        mb_per_active_session=round(mb_per_session, 4),
        peak_active_sessions=peak_active,
        zero_cross_user_leakage=conservation.zero_cross_user_leakage,
        record_conservation_ok=conservation.record_conservation_ok,
        expected_durable_records=conservation.expected_durable_records,
        observed_durable_records=conservation.observed_durable_records,
        duplicate_memory_ids=conservation.duplicate_memory_ids,
        strict_passed=True,
    )
    failures = evaluate_strict_invariants(report, max_loop_lag_ms=config.max_loop_lag_ms)
    report.strict_failures = failures
    report.strict_passed = len(failures) == 0
    return report


async def _measure_working_set_memory(
    config: BenchmarkConfig,
) -> tuple[float, float, int]:
    """Measure isolated Python heap footprint per active SessionWorkingSet via tracemalloc.

    Runs outside the event-loop latency window so CPython's tracemalloc malloc
    hooks do not distort live latency or event-loop lag measurements.
    """
    target_sessions = min(config.users, config.max_active_sessions)
    probe_run_id = f"mem-{uuid.uuid4().hex[:8]}"
    gc.collect()

    started_tracing = not tracemalloc.is_tracing()
    if started_tracing:
        tracemalloc.start()
    else:
        tracemalloc.reset_peak()

    try:
        before_bytes, _ = tracemalloc.get_traced_memory()
        probe_managers = [
            SessionWorkingSetManager(
                max_active_sessions=max(1, math.ceil(target_sessions / config.pods)),
                idle_ttl_seconds=300.0,
                max_total_bytes=max(256 * 1024, target_sessions * 64 * 1024),
                max_session_bytes=max(64 * 1024, config.turns_per_session * 2048),
                checkpoint_every_n_turns=0,
            )
            for _ in range(config.pods)
        ]
        for u in range(target_sessions):
            ident = _user_identity(probe_run_id, u)
            mgr = probe_managers[u % config.pods]
            for turn in range(config.turns_per_session):
                await mgr.record_episode(
                    ident["workspace_id"],
                    ident["session_id"],
                    _make_turn_episode(probe_run_id, u, turn, ident),
                )
                await mgr.upsert_node(
                    ident["workspace_id"],
                    ident["session_id"],
                    _make_turn_node(probe_run_id, u, turn, ident),
                )
        active_sessions = sum(m.stats().active_sessions for m in probe_managers)
        estimated_bytes = sum(m.total_estimated_bytes for m in probe_managers)
        after_bytes, peak_bytes = tracemalloc.get_traced_memory()
        effective_bytes = max(after_bytes - before_bytes, estimated_bytes)
        mb_per_session = effective_bytes / (max(active_sessions, 1) * _BYTES_PER_MIB)
        tracemalloc_peak_mb = peak_bytes / _BYTES_PER_MIB
        await asyncio.gather(*(m.close_all() for m in probe_managers))
        return tracemalloc_peak_mb, mb_per_session, active_sessions
    finally:
        if started_tracing:
            tracemalloc.stop()


async def run_benchmark(config: BenchmarkConfig) -> BenchmarkReport:
    """Execute the full 4-axis multi-user concurrency benchmark."""
    pg_dsn = _validate_config(config)
    run_id = f"bench-{uuid.uuid4().hex[:8]}"

    monitor = _EventLoopMonitor(_HEARTBEAT_INTERVAL_S)
    try:
        async with _open_backend(config, pg_dsn) as handles:
            pod_apps = [_build_pod_asgi_app(p, handles.rate_limiter) for p in range(config.pods)]
            pod_managers = _build_pod_managers(config, handles.episodic_store)
            warden = Warden()
            # Separate GIL-acquiring Python Warden scans (1 worker avoids GIL
            # contention with the event loop) from GIL-releasing native Argon2id
            # (1 worker, since each Argon2id call already spawns parallelism=4
            # native C threads internally).
            warden_sem = asyncio.Semaphore(1)
            password_sem = asyncio.Semaphore(1)

            gc.collect()
            bench_start = time.perf_counter()
            monitor.start()

            session_res, cpu_res, lane_res, shared_res = await asyncio.gather(
                _run_all_user_sessions(
                    run_id=run_id,
                    config=config,
                    pod_managers=pod_managers,
                    pod_apps=pod_apps,
                ),
                _run_cpu_offload_workload(
                    users=config.users,
                    warden=warden,
                    warden_sem=warden_sem,
                    password_sem=password_sem,
                ),
                _run_lane_gate_workload(
                    users=config.users,
                    pods=config.pods,
                    warden=warden,
                    pod_apps=pod_apps,
                    cpu_sem=warden_sem,
                ),
                _run_shared_checks(
                    run_id=run_id,
                    pods=config.pods,
                    pod_apps=pod_apps,
                    rate_limiter=handles.rate_limiter,
                ),
            )

            live_peak_active = sum(m.stats().active_sessions for m in pod_managers)
            await asyncio.gather(*(manager.close_all() for manager in pod_managers))
            elapsed_seconds = time.perf_counter() - bench_start
            loop_stats = await monitor.stop()

            peak_rss_mb = _peak_rss_mb()
            current_rss_mb = _current_rss_mb()
            conservation = await _verify_durable_invariants(
                run_id=run_id,
                config=config,
                episodic_store=handles.episodic_store,
                in_turn_leakage_detected=session_res.in_turn_leakage_detected,
            )
            tracemalloc_peak_mb, mb_per_session, probe_active = await _measure_working_set_memory(
                config
            )
            memory_stats = (
                peak_rss_mb,
                current_rss_mb,
                tracemalloc_peak_mb,
                mb_per_session,
                max(live_peak_active, probe_active),
            )
            return _assemble_report(
                config=config,
                elapsed_seconds=elapsed_seconds,
                loop_stats=loop_stats,
                session_res=session_res,
                cpu_res=cpu_res,
                lane_res=lane_res,
                shared_res=shared_res,
                consolidation_latencies_ms=handles.consolidation_latencies_ms,
                pod_managers=pod_managers,
                memory_stats=memory_stats,
                conservation=conservation,
            )
    finally:
        if monitor._task is not None and not monitor._task.done():
            await monitor.stop()


def format_summary_table(report: BenchmarkReport) -> str:
    """Format a compact human-readable summary covering all 4 axes and invariants."""
    lines = [
        "=== Multi-User 4-Axis Concurrency Benchmark ===",
        (
            f"Config      : backend={report.backend} users={report.users} "
            f"turns={report.turns_per_session} pods={report.pods} "
            f"max_active_sessions={report.max_active_sessions} "
            f"elapsed={report.elapsed_seconds:.3f}s"
        ),
        "---------------------------------------------------------------",
        (
            f"1. EventLoop: max_lag={report.event_loop_max_lag_ms:.2f}ms "
            f"p99_lag={report.event_loop_p99_lag_ms:.2f}ms "
            f"heartbeats={report.heartbeat_samples} "
            f"warden_scans={report.warden_scans_completed} "
            f"pw_ops={report.password_ops_completed}"
        ),
        (
            f"2. CPU/ASGI : ops={report.total_ops} rps={report.ops_per_sec:.1f}/s "
            f"mw p50/p95/p99={report.middleware_p50_ms:.2f}/"
            f"{report.middleware_p95_ms:.2f}/{report.middleware_p99_ms:.2f}ms"
        ),
        (
            f"3. I/O/Lane : turn p50/p95/p99={report.turn_p50_ms:.2f}/"
            f"{report.turn_p95_ms:.2f}/{report.turn_p99_ms:.2f}ms "
            f"consolidate_p95={report.consolidation_p95_ms:.2f}ms "
            f"live_p95={report.live_vs_bg_p95_ms:.2f}ms "
            f"bg_p95={report.background_lane_p95_ms:.2f}ms "
            f"429s={report.rate_limited_429_count}"
        ),
        (
            f"   WorkingSet: evictions(lru/ram)={report.evictions_lru}/{report.evictions_ram} "
            f"consolidations={report.consolidations_completed} "
            f"rehydrations={report.rehydrations_completed}"
        ),
        (
            f"4. Wire/Mem : gzip_ratio={report.gzip_compression_ratio:.3f} "
            f"({report.compressed_response_bytes}/{report.raw_response_bytes}B) "
            f"sse_uncompressed={report.sse_uncompressed_ok} "
            f"peak_rss={report.peak_rss_mb:.1f}MB "
            f"tracemalloc_peak={report.tracemalloc_peak_mb:.2f}MB "
            f"mb_per_session={report.mb_per_active_session:.4f}MB"
        ),
        "---------------------------------------------------------------",
        (
            f"Invariants  : zero_cross_user_leakage={report.zero_cross_user_leakage} "
            f"record_conservation_ok={report.record_conservation_ok} "
            f"({report.observed_durable_records}/{report.expected_durable_records}, "
            f"dups={report.duplicate_memory_ids}) "
            f"strict_passed={report.strict_passed}"
        ),
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for the concurrent-users benchmark."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=50, help="Number of concurrent users")
    parser.add_argument(
        "--turns-per-session",
        type=int,
        default=5,
        help="Turns recorded per user session",
    )
    parser.add_argument(
        "--pods",
        type=int,
        default=2,
        help="Number of simulated pod runtimes sharing one backend",
    )
    parser.add_argument(
        "--backend",
        choices=("memory", "sqlite", "postgres"),
        default="memory",
        help="Durable backend tier to exercise",
    )
    parser.add_argument("--database-url", type=str, default=None, help="PostgreSQL DSN")
    parser.add_argument(
        "--redis-url",
        type=str,
        default=None,
        help="Optional Redis URL to exercise RedisRateLimiter",
    )
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=None,
        help="Optional SQLite DB file path when --backend sqlite is selected",
    )
    parser.add_argument(
        "--max-active-sessions",
        type=int,
        default=64,
        help="Aggregate active-session budget across pods (triggers LRU eviction when users > K)",
    )
    parser.add_argument(
        "--max-loop-lag-ms",
        type=float,
        default=100.0,
        help="Event-loop max lag threshold in milliseconds enforced by --strict",
    )
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report path")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any hard correctness or event-loop lag invariant fails",
    )
    return parser


async def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit status."""
    args = build_parser().parse_args(argv)
    config = BenchmarkConfig(
        users=args.users,
        turns_per_session=args.turns_per_session,
        pods=args.pods,
        backend=args.backend,
        database_url=args.database_url,
        redis_url=args.redis_url,
        max_active_sessions=args.max_active_sessions,
        max_loop_lag_ms=args.max_loop_lag_ms,
        sqlite_path=args.sqlite_path,
        strict=args.strict,
        output=args.output,
    )
    report = await run_benchmark(config)
    print(format_summary_table(report), flush=True)

    if config.output is not None:
        config.output.parent.mkdir(parents=True, exist_ok=True)
        config.output.write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {config.output}", flush=True)

    if config.strict and not report.strict_passed:
        for failure in report.strict_failures:
            print(f"STRICT FAILURE: {failure}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
