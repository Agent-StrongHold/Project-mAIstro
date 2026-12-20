# M3-A #860 — Representative Release-Candidate Multi-Replica Soak Profile

This document specifies the release-candidate load profile, pass/fail thresholds,
and Schema-1 promotion evidence contract for `#860` / `#89`. The executable
driver (`scripts/soak-multi-replica.py`, manual workflow
`.github/workflows/soak-multi-replica.yml`) evaluates every threshold
mechanically and fails closed on any unmet gate.

This is a **falsification harness**, not a throughput benchmark. The goal is to
falsify concurrency, fencing, rate-limiting, security, and failover claims under
sustained multi-replica traffic before promoting a release candidate.

## Supported Multi-Replica Topology

`deploy/docker-compose.prod.yml` (SPEC-070226-fbe3 / ADR-081):

- `lb` (`nginx:1.27-alpine`, `deploy/nginx.conf`) -> **2x stateless `maistro-server` replicas**
- PostgreSQL primary + streaming replica (`pgvector/pgvector`)
- Redis (`redis:7-alpine`) + shared file store

### Concurrency Defects Fixed Before Promotion

- **F7 (`packages/maistro-core/src/maistro/persistence/pg_learnings.py`):**
  `PgLearningStore.ensure_schema()` wraps its DDL inside a transaction guarded
  by `SELECT pg_advisory_xact_lock($1)` (`_SCHEMA_LOCK_KEY = 0x6D61_656C`,
  `"mael"`), serializing concurrently booting replicas against
  `CREATE INDEX IF NOT EXISTS` races on `pg_class_relname_nsp_index`.
- **F9 (`packages/maistro-server/src/maistro_server/api/tasks.py`):**
  `RunConcurrencyExceeded` maps to `429 Too Many Requests` with `Retry-After`
  instead of escaping as `500` (regression-tested in
  `packages/maistro-server/tests/api/test_tasks_concurrency_backpressure.py`).
- **F10 (`deploy/nginx.conf`):**
  `proxy_next_upstream` excludes `http_503` so degraded `/health/ready` `503`
  responses (open LLM circuit) do not increment passive-health `max_fails` and
  eject healthy replicas into fleet-wide `502`s.

## Request Mix

Offered through the load balancer (`--workers 6 --rps 8`, deterministic weighted
distribution):

| Class | Share | Endpoint | Purpose |
| --- | --- | --- | --- |
| `health_ready` | 45% | `GET /health/ready` (auth) | Steady-state readiness and DB pool latency |
| `health_live` | 25% | `GET /health/live` (unauth) | Liveness under load |
| `task_submit` | 15% | `POST /tasks` (auth, unique `Idempotency-Key`) | Canonical Run/Attempt admission and backpressure |
| `task_receipt` | 10% | `GET /tasks/{id}` (auth, observed IDs only) | Cross-replica receipt visibility (`TaskQueue.get_shared`) |
| `metrics_gate` | 5% | `GET /metrics` (unauth) | Security gate must remain 401/403 under load |

## Hard Promotion Gates (Fail-Closed)

| Gate | Requirement |
| --- | --- |
| `exact_rc_artifact` | Bound to `release-evidence.json` wheel sha256 map, both container digests (`maistro-engine`, `hive-conductor`), and 64-hex `config_digest` |
| `multi_replica_topology` | At least 2 distinct replica origins exercised |
| `sustain_duration` | `sustain_seconds >= 14400` (4 hours minimum); shorter runs are provisional only |
| `exactly_once_tasks` | `>= 2` concurrent submissions with one `Idempotency-Key` -> exactly 1 distinct non-empty ID, statuses subset of `{200, 202, 409}` |
| `exactly_once_schedule` | Competing cross-process `ScheduleRunAdmitter` race -> `runs_created == 1`, `duplicate_fires == 0` |
| `rate_limiting` | `429` + `Retry-After` observed on LB **and directly on every replica** (authenticated and unauthenticated) |
| `replica_failover` | Mid-load replica stop/restart drains cleanly, rejoins ready, and keeps kill-window errors `<= (restart_delay + 15s) * rps * workers` |
| `no_silent_stall` | `non_terminal_runs_after_settle == 0` |
| `task_admission_availability` | `(accepted_202 + backpressure_429_with_retry_after) / total >= 0.99` and `accepted_202 >= 1` |
| `security_metrics_gate` | Unauthenticated `/metrics` observed `>= 1` `401`/`403` and `0` `200` responses |

## Soft Stability Thresholds

| Metric | Threshold |
| --- | --- |
| `rss_growth` | Per-replica RSS growth `<= 20%` |
| `fd_growth` | Open descriptor ratio `<= 1.25x` baseline |
| `pg_pool_and_locks` | Active PG sessions `<= pool_budget` and `0` sustained waiting locks |
| `pg_probe_p95_ms` | `SELECT 1` p95 `<= 50 ms` |
| `ready_p95_ms` | `/health/ready` p95 `<= 250 ms` |

## Schema-1 Promotion Evidence Contract (`scripts/promote_release.py`)

`scripts/soak-multi-replica.py build-promotion-evidence` assembles the exact
Schema-1 `soak-evidence.json` artifact expected by
`scripts/promote_release.py adopt-digests` and validates it with
`promote_release.validate_soak()` before exiting `0`:

```bash
uv run python scripts/soak-multi-replica.py build-promotion-evidence \
  --release-evidence release-evidence.json \
  --soak-input multi-replica-soak.json \
  --companion-checks companion-checks.json \
  --config deploy/docker-compose.prod.yml \
  --config deploy/nginx.conf \
  --evidence-ref artifacts/multi-replica-soak.json \
  --evidence-ref artifacts/multi-replica-soak.md \
  --output soak-evidence/soak-evidence.json
```

Any code or runtime-config change changes the tree/image/config digest and
invalidates prior soak evidence, forcing a fresh RC soak before final promotion.
