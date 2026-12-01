# EPIC M9-I decomposition: extension usage, cost, quotas, health, operational evidence

Decomposition of [#946](https://github.com/Agent-StrongHold/Project-mAIstro/issues/946)
into implementable slices. Planning document only — it changes no product code.
Ownership, priority and acceptance authority remain with the issue owners.

- Epic: #946 (`[EPIC M9-I]`), parent initiative #937, milestone M9.
- Baseline inspected: `develop@4cbbf425fa36dfc3851068a1eac7032f9e19872b`.
- Child issues: #976 (M9-I1, **open**), #977 (M9-I2, closed), #978 (M9-I3, closed).
- The epic was reopened on 2026-10-24 by the closeout audit: its acceptance
  criteria verified and lane merged, but the child chain is not closed (#976 is
  open). The epic closes only when its children close.

## Evidence basis (what is already landed at the baseline)

Verified against the tree, not assumed from issue state:

- **M9-I1 (partial)** — the extension-attribution carrier
  `maistro.capabilities.providers.extension_attribution` (versioned
  `extension-attribution:v1`, closed key set, fail-closed decode, re-exported by
  `maistro.extensions.attribution`) exists and is wired into the
  **provider-adapter path** (`governed_invocation.py`, `provider_adapters.py`,
  `llm_gateway.py`, `credential_routing.py`, `binding.py`).
- **M9-I2 (landed, PR #2018)** — `maistro.extensions.metering`:
  attribution rows keyed by canonical `invocation_id` with
  `UNIQUE(invocation_id)` no-double-count semantics, nested
  `parent/root_invocation_id` lineage, atomic `BEGIN IMMEDIATE` reservations
  with commit/release/correct (monotonic revisions), org/Workspace/
  extension/publisher/capability-scoped quota policies, fixed-window rate
  limits. The ledger is SQLite-only (`_SqliteLedger`); the docstring documents
  the shared-file multi-worker limitation explicitly.
- **M9-I3 (landed with a recorded gap, PR #2021)** —
  `maistro.extensions.health` (operational status projection from canonical
  evidence only, readiness-vs-liveness, error taxonomy with dependency
  provenance, per-version usage digests and SLO inputs),
  `sqlite_health_store.SqliteExtensionHealthStore` (append-only, `BEGIN
  IMMEDIATE` sequence allocation, retention `indefinite_by_decision`), the
  container selector `_wire_extension_health_store` (SQLite when `db_pool` is
  present, else in-memory), and operator HTTP views in
  `maistro_server/api/extensions.py`. **The issue body's 2026-10-10 PostgreSQL
  restart-durability clarification states the original restart-survival
  acceptance remains open**: at this baseline the selector still has no
  PostgreSQL branch, so a PG deployment (which populates `pg_pool` and leaves
  `db_pool=None`) receives `InMemoryExtensionHealthStore` — the success-shaped
  ephemeral fallback the clarification forbids.
- **Epic-level proof (landed, PR #2151)** —
  `packages/maistro-core/tests/extensions/test_epic_m9i_attribution_proof.py`
  exercises composition of attribution, metering and health against the merged
  modules; it does not close #976's open seams.

## Slices (dependency order)

### Slice 1 — `m9i1-extension-attribution-seams` (P0) — issue #976

**Why first:** the only open child; the epic cannot close until it does. The
attribution carrier already exists, so this slice is propagation and proof
work, not a new format.

**Scope**

- Carry the existing `extension-attribution:v1` payload through the extension
  seams that record canonical evidence but not yet extension identity:
  tool/Skill execution (`maistro/extensions/tool_skill/execution.py` and its
  `Capability -> Provider -> Binding -> Invocation` seam), connector-mediated
  calls, and external-Agent/protocol delegation hops (asynchronous hops and
  provider hand-offs must retain exact extension/version/publisher).
- Keep attribution beside canonical identifiers (`EventEnvelope.provenance`,
  Binding snapshots, structured log fields); never in the correlation
  namespace. No extension-defined universal correlation ID.
- Historical decodability: decoding consults no store or registry; old
  evidence stays readable after upgrade, disable, or removal.
- Secret-free by default: the closed field set stays closed; envelope
  `provenance` redaction stays in force.
- Package/manifest digest provenance from the canonical install record.

**Acceptance** (from #976, each verifiable)

1. Any extension error/effect is traceable to exact
   extension/version/publisher and canonical caller/Workspace.
2. Extension metadata survives asynchronous delegation and external
   Agent/provider hops.
3. No extension-defined universal correlation ID replaces canonical
   Event/Run/Invocation IDs.
4. Historical evidence remains readable when the active installed version
   changes.
5. Telemetry contains no extension secrets by default.
6. A reference extension demonstrates end-to-end correlation.

### Slice 2 — `m9i3-extension-health-postgres-durability` (P1) — issue #978 clarification

**Dependency:** independent of Slice 1 (different seam); ordered second
because it is the explicitly documented open acceptance inside a closed
child, and the epic's child-chain closure requires it to be actually met.

**Scope**

- A durable PostgreSQL extension health store under
  `maistro.extensions`, preserving ADR-082226-5104 §§1 and 9 (PostgreSQL is
  the canonical durable profile; no second SQLite canonical authority).
- Backend selection: both URL-created and caller-supplied PostgreSQL pools
  select the durable implementation in `_wire_extension_health_store`; the
  in-memory store remains only for the deliberate, truthfully identified
  ephemeral configuration and tests.
- Restart survival: a fresh process on the same PostgreSQL database retains
  disable/quarantine decisions with actor/reason provenance, observations,
  classified errors, usage evidence, and historical version attribution.
- Held extensions stay non-ready after restart while canonical installation
  evidence is retained or restored; transient dependency failures remain
  distinguishable from operator holds.
- PostgreSQL unavailability or wiring failure cannot silently substitute a
  success-shaped in-memory health view.
- Align durability documentation and implementation claims with the backend
  actually wired.

**Acceptance** (from the #978 body clarification)

1. PG backend-selection coverage and **real** PostgreSQL restart-survival
   tests exist alongside store conformance tests; any unexecuted PG
   verification is explicitly identified (SQLite-only restart tests are
   insufficient).
2. All other completion criteria in the #978 clarification section hold.

### Slice 3 — `m9i2-extension-metering-postgres-parity` (P2) — issue #977 residual

**Dependency:** after Slice 2 conceptually (same durable-profile discipline);
not a hard code dependency.

**Scope**

- A PostgreSQL backend for the extension usage/quota ledger so server-side
  quota and rate-limit enforcement does not require all replicas to share one
  SQLite file, matching the canonical Invocation quota
  (`maistro.quota.pg_invocation_quota`) pattern.
- Preserve the landed semantics under PG concurrency: `UNIQUE(invocation_id)`
  no-double-count, atomic reservations, release/refund, monotonic provider
  corrections, nested lineage as groupings of physical rows.
- Keep aggregation by Workspace, extension, publisher, capability and time
  window working on both backends.

**Acceptance**

1. Quota/rate-limit enforcement under multi-worker concurrency holds on the
   PG backend (concurrency tests, not just selection tests).
2. No canonical provider call is double-counted through an extension on
   either backend.
3. Owner records the reconciliation with #977's closed acceptance (parity
   hardening, not a reopen by default).

### Slice 4 — `m9i-epic-closeout-proof` (P1) — issue #946

**Dependency:** after Slices 1–3; it is the final gate.

**Scope**

- Extend/refresh `test_epic_m9i_attribution_proof.py` (merged via PR #2151)
  so the epic acceptance is exercised over the completed seams: attribution
  through tool/connector/Agent paths, PG-durable health, and the composed
  availability projection.
- Re-verify epic acceptance end to end: top extension cost/error/latency
  contributors are rankable; usage/cost aggregates by extension and tenant
  without double counting; unhealthy/disabled/incompatible extensions cannot
  report success-shaped availability; historical evidence stays interpretable
  after upgrade or removal.
- Confirm the child chain (#976, then #977/#978 residuals) is closed so the
  epic tracker can close per the closeout-audit rule.

**Acceptance**

1. Every #946 acceptance bullet has current, exact-baseline evidence.
2. Child chain closed; no open child remains under the epic.

## Priorities

| Slice | Priority | Rationale |
|---|---|---|
| `m9i1-extension-attribution-seams` | P0 | Open child; sole blocker of epic closure |
| `m9i3-extension-health-postgres-durability` | P1 | Explicitly recorded open acceptance (success-shaped health risk) |
| `m9i-epic-closeout-proof` | P1 | Final composition proof and child-chain closure |
| `m9i2-extension-metering-postgres-parity` | P2 | Durable-profile parity; #977 acceptance currently met on SQLite |

Machine-readable seed: `docs/planning/epic-946-slices.json`.
