---
id: ADR-121626-1bd9
title: "Per-session pure-Python working sets and deferred LadybugDB adoption (amends ADR-082226-5104 §5)"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
  - status: Accepted
    date: 2026-12-16
substrate:
  - maistro-engine#ADR-082226-5104
  - maistro-engine#ADR-080
  - maistro-engine#ADR-057
  - maistro-engine#ADR-083026-a322
implements: []
related:
  - maistro-engine#ADR-039
  - maistro-engine#ADR-091
  - maistro-engine#SPEC-241
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/memory/working_graph/test_session_manager.py
  - formal/models/test_session_memory_consolidation.py
ac-modules:
  AC-1: maistro.memory.working_graph.session_manager
  AC-2: maistro.memory.working_graph.session_manager
  AC-3: maistro.memory.working_graph.session_manager
  AC-4: maistro.memory.working_graph.session_manager
layer: Memory
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121626-1bd9: Per-session pure-Python working sets and deferred LadybugDB adoption (amends ADR-082226-5104 §5)

## Context

[ADR-082226-5104](ADR-082226-5104-storage-architecture-postgres-durable-ladybug-working-memory.md)
established PostgreSQL + pgvector as the single durable system of record and proposed
LadybugDB as an embedded, `:memory:` per-Workspace working memory (§5–§6).

Scaling Workspaces to hundreds or thousands of concurrent users across stateless multi-pod
replicas exposes two concrete gaps in §5 as originally written:

1. **One scope cannot serve both shared read projections and hot-turn per-session writes.**
   `WorkspaceWorkingMemoryManager` builds a read-only, disposable projection of durable
   records for a Workspace. Concurrent user sessions inside the same Workspace still generate
   hot-turn episodic observations and session-local graph associations; writing every turn
   directly to PostgreSQL introduces cross-session write contention and unnecessary row churn
   for speculative turn state that should be consolidated before becoming durable memory.
2. **An embedded native graph engine is the wrong default for high-density multi-user pods.**
   `ladybugdb` remains unavailable under our [ADR-039](ADR-039-external-library-adoption-policy.md)
   packaging checks, and native embedded engines reserve per-instance C++ buffer pools that
   multiply across hundreds of active sessions per pod while introducing a process-wide native
   crash (segfault) blast radius shared by every concurrent user on that pod.

Meanwhile, the engine's pure-Python working-graph and indexed-projection primitives
(`EmbeddedGraphBackend`, `WorkspaceWorkingMemoryProjection`, `InMemoryEpisodicStore`) already
deliver microsecond-scale lexical/BM25 and bounded adjacency traversal at roughly 0.5–2 MiB
per active session with zero native dependencies.

## Decision

This ADR amends **§5** of
[ADR-082226-5104](ADR-082226-5104-storage-architecture-postgres-durable-ladybug-working-memory.md)
while keeping §1–§4 and §6–§11 intact (PostgreSQL remains the sole durable system of record).

### 1. Formalize two working-memory scopes

| Scope | Manager | Mutability | Lifetime & Durability |
|---|---|---|---|
| **Per-Workspace** | `WorkspaceWorkingMemoryManager` | Read-only projection | Lazy, LRU-evictable, disposable; hydrates from durable stores (`EpisodicStore`, `ProjectScopeStore`, `RunStore`). Never writes durable state. |
| **Per-Session** | `SessionWorkingSetManager` | Read/write ephemeral working set | Keyed by `(workspace_id, session_id)` with its own isolated graph + `InMemoryEpisodicStore` + per-session `asyncio.Lock`. Consolidates idempotently to PostgreSQL on session close, idle/LRU/RAM eviction, periodic turn checkpoint, or pod shutdown. |

Per-session working sets never contend on a global lock during hot turns: concurrent writes
across distinct `(workspace_id, session_id)` keys run with strict per-session isolation and
zero cross-session durable write amplification.

### 2. Pure-Python indexed working set is the default per-session engine

The default engine for `SessionWorkingSetManager` is pure Python (`EmbeddedGraphBackend`
plus `InMemoryEpisodicStore`), giving:

- **~0.5–2 MiB** typical footprint per active session,
- **zero native runtime dependencies**, and
- **zero native crash blast radius** across concurrent users sharing a pod.

### 3. Three hard pod safety bounds

Every `SessionWorkingSetManager` enforces three bounded-memory controls so no workload can
exhaust pod RAM:

1. **LRU session cap (`max_active_sessions`, default `256`):** evicts least-recently-used
   sessions (consolidating dirty state first) before admitting new sessions past the cap.
2. **Idle TTL reaper (`idle_ttl_seconds`, default `900.0`):** background and on-demand
   `reap_idle()` consolidation + eviction of inactive sessions; a subsequent turn lazily
   rehydrates from the durable `EpisodicStore`.
3. **RAM high-water mark (`max_total_bytes`, default `256 MiB`) and per-session cap
   (`max_session_bytes`, default `4 MiB`):** tracks estimated working-set bytes per session
   and consolidates/evicts oldest sessions before admitting writes that would breach the pod
   budget, while capping any single runaway session.

### 4. Batched, crash-retry idempotent consolidation (I38)

On `close_session`, LRU/idle/RAM eviction, periodic `checkpoint_every_n_turns` (default `10`,
`0` disables), or graceful pod shutdown (`Container.aclose()` -> `close_all()`):

- Run ADR-080 / [SPEC-241](../specs/SPEC-241-memory-consolidation.md) consolidation
  (`consolidate`, `apply_merge`, `apply_contradiction`) over the session's working episodes.
- Batch-upsert surviving and soft-deleted rows into the durable `EpisodicStore` as
  `Actor.SYSTEM` (using `PgEpisodicStore.store_batch(...)` for a single transactional
  `executemany` round-trip when PostgreSQL is active, falling back cleanly to `store(...)`
  for stores without `store_batch`).
- Preserve strict idempotency under crash/retry and duplicate closes (`ON CONFLICT (memory_id)
  DO UPDATE`) and serialize concurrent close vs. new-turn rehydration via per-key
  `asyncio.Lock` so no records are lost.

### 5. Defer LadybugDB behind `register_backend(...)`

LadybugDB is **deferred**, not banned. The `WorkingGraphBackend` port and
`register_backend(...)` registration seam remain the sole graph extension point. Adopting
LadybugDB as a supported backend requires both:

1. Reproducible large-Workspace (**>10,000 nodes**, multi-hop Cypher) benchmarks proving
   pure-Python traversal is a measurable latency bottleneck, and
2. Measured per-instance native buffer-pool memory fitting multi-pod concurrency budgets
   alongside [ADR-039](ADR-039-external-library-adoption-policy.md) supply-chain approval.

## Acceptance Criteria

- **AC-1** (Isolation): Distinct `(workspace_id, session_id)` working sets never leak
  episodes or graph nodes across sessions or Workspaces, and concurrent hot-turn writes do
  not serialize on a global lock.
- **AC-2** (Pod bounds): `max_active_sessions`, `idle_ttl_seconds`, `max_total_bytes`, and
  `max_session_bytes` enforce consolidation-before-eviction without losing dirty episodes.
- **AC-3** (Idempotent consolidation & shutdown): Close, eviction, periodic checkpoint,
  crash-retry duplicate closes, and `Container.aclose()` shutdown flushes uphold I38
  conservation, soft-delete audit preservation, and ADR-057 `Actor.SYSTEM` write authority.
- **AC-4** (Concurrent close + rehydration safety): Racing `close_session` against a new turn
  on the same `(workspace_id, session_id)` preserves every written record without duplication
  or loss.

## Consequences

### Positive

- Multi-pod deployments scale cleanly to hundreds of concurrent active sessions per pod
  with predictable, bounded Python heap usage and zero native segfault risk.
- Hot turns incur zero per-turn PostgreSQL write contention; close-time consolidation lands
  in one batched transaction (`PgEpisodicStore.store_batch`).
- Preserves the `WorkingGraphBackend` / `register_backend(...)` seam so LadybugDB or another
  native backend can plug in later without changing callers.

### Negative / Trade-offs

- Estimated byte accounting (`max_total_bytes` / `max_session_bytes`) is an approximation of
  Python object overhead rather than an exact OS RSS measurement; thresholds must leave
  headroom for allocator fragmentation.
- Uncheckpointed episodes inside an active session live only in pod RAM until the next
  `checkpoint_every_n_turns` tick, idle eviction, session close, or graceful shutdown; sudden
  SIGKILL loses at most the episodes since the last checkpoint.

### Neutral

- `WorkspaceWorkingMemoryManager` continues to serve shared read-only Workspace projections
  unchanged.
- PostgreSQL + pgvector remains the sole authoritative durable store per ADR-082226-5104 §1.
