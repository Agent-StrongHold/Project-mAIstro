# EPIC M9-I decomposition — extension usage, cost, quotas, health, operational evidence

Status: plan (dispatch lane `auto-946-946-decomposition`, head `47fe63e702`). This document
decomposes the *remaining* work of [EPIC M9-I](https://github.com/Agent-StrongHold/Project-mAIstro/issues/946)
into six seedable slices. It implements nothing; the only diff it introduces is this file and
`epic-946-slices.json`. Ownership, priority and acceptance authority remain with the issue owners.

Re-verified at head `06cc8c99df` (develop tip `321354779f` merged): product code between
`47fe63e702` and that head is byte-identical (`git diff 47fe63e702 HEAD -- packages/ scripts/
alembic/ .github/ docs/adr docs/specs quality/` is empty), so the evidence below was re-executed
against the current tree: all 56 unique `path:line` citations resolve with lines in bounds; the
7 M9-I pytest suites re-ran `156 passed`; `_wire_extension_health_store(db_pool=None)` still
selects `InMemoryExtensionHealthStore`; and the production-caller grep still finds no constructor
of `ExtensionMeter`/`ExtensionQuotaLedger`/`ExtensionUsageEvent` and no `record_observation`
caller outside tests.

Companion machine-readable plan: [`epic-946-slices.json`](epic-946-slices.json)
(array items are exactly `{"slug","title","p"}` with `p` ∈ `P0|P1|P2|P3`).

Path convention for evidence references: a `dir/x.py` reference is relative to
`packages/maistro-core/src/maistro/` (so `extensions/health.py`,
`capabilities/invocation.py`, `container.py`, `a2a/delegate.py`); `maistro_server/…` is
under `packages/maistro-server/src/`; a bare `test_*.py` is under
`packages/maistro-core/tests/extensions/`.

This supersedes the plan landed by PR #2576 (baseline `4cbbf425fa`):

- its Slice 1 `m9i1-extension-attribution-seams` **landed** as PR #2593 (`d621e0ab1f0`, tool/Skill
  seam) on top of PR #2297 (`8f38fff6c1`, provider-adapter seam), and child #976 closed on
  2026-12-01 — it is dropped from the seed;
- its other three slices were never picked up (no open PR's title or branch names them at capture
  time) and keep their slugs;
- two P0 gaps that plan did not name are added. Both were found by inspecting reachable
  production behavior, not scanner output: **nothing in production writes extension health or
  usage evidence**, and **nothing in production enforces an extension quota**. The M9-I2 and M9-I3
  modules are tested libraries without a host caller.

## 1. State of the epic at decomposition time

- Epic: #946 (`[EPIC M9-I]`), parent initiative #937, milestone M9.
- Children: #976 (M9-I1, closed 2026-12-01), #977 (M9-I2, closed 2026-10-23), #978 (M9-I3,
  closed 2026-10-23). The child chain is closed; the tracker was reopened on 2026-10-24 by the
  closeout audit and is closable by that rule. The slices below are the acceptance gaps the
  closed children did not fully discharge against the epic's own six acceptance bullets.

### Landed (verified against the tree, not assumed from issue state)

| Concern | Landed as | Reachable from production? |
|---|---|---|
| Attribution carrier `extension-attribution:v1` | `capabilities/providers/extension_attribution.py:57,128-151`; re-exported with install-record constructors by `extensions/attribution.py:60,86` | Yes |
| Provider-adapter seam | declared identity stamped into the Binding snapshot (`capabilities/provider_adapters.py:1218-1229`, `capabilities/binding.py:135-139`) and left as terminal-event provenance (`capabilities/governed_invocation.py:47-70,743-790`) — PR #2297 | Yes |
| Tool/Skill seam | `extensions/tool_skill/registration.py:289-290`, `extensions/tool_skill/execution.py:275-276,598-615` — PR #2593 | Yes |
| Usage metering + quota ledger | `extensions/metering.py:555,791` (PR #2018) | **No** — no production constructor or caller |
| Health projection, error taxonomy, ranking, SLO | `extensions/health.py:1263` (PR #2021); operator views `maistro_server/api/extensions.py:1239-1372` | Views yes; **evidence no** — nothing records observations |
| Health store durability | `extensions/sqlite_health_store.py:227` (SQLite twin), selector `container.py:3769-3789` | SQLite only; PostgreSQL deployments get the in-memory store |
| Epic-level composition proof | `test_epic_m9i_attribution_proof.py` (PR #2151) | Test only; drives the libraries directly |

### Executed evidence for this state (this lane, local run at `47fe63e702`)

- `uv run pytest` over `test_attribution.py`, `test_tool_skill_attribution.py`,
  `test_epic_m9i_attribution_proof.py`, `test_metering.py`, `test_health.py`,
  `test_health_store_conformance.py`, `test_container_wiring.py` → **156 passed** in 9.05s.
  The landed modules hold; the gaps are about reachability, not correctness.
- Probe of the real selector: `await _wire_extension_health_store(db_pool=None)` returns
  `InMemoryExtensionHealthStore`. The signature is `(*, db_pool: Any)`: there is no `pg_pool`
  parameter, and the PostgreSQL branch of `_wire_backend_stores` (`container.py:2841-2854`)
  populates only `pg_pool`. The call site passes only `db_pool` (`container.py:3178`).
- `git grep` over `packages/*/src` (excluding `_vulture_whitelist.py` and the defining modules):
  no production code constructs `ExtensionMeter(`, `ExtensionQuotaLedger(` or
  `ExtensionUsageEvent(`, and nothing calls `ExtensionHealthService.record_observation`
  (`extensions/health.py:1288`) outside tests. `ExtensionObservation` / `ExtensionErrorRecord`
  objects are built only by the SQLite row decoders (`extensions/sqlite_health_store.py:154,179`).
- The container holds `extension_health_store` / `extension_health_service`
  (`container.py:641-642`) but no metering or quota-ledger field at all.

### Consequence

The server module's own contract comment — "observations enter through the host's invocation
seam only" (`maistro_server/api/extensions.py:1018-1021`) — describes a seam that does not exist
yet. `/extensions/health`, `/extensions/usage` and `/extensions/telemetry/export` are truthful
about the store they read, and production never writes to that store — so an operator sees no
usage for traffic that happened. That is the success-shaped reading the epic forbids.

## 2. Epic acceptance criteria → current coverage

| #946 acceptance | Coverage at `47fe63e702` |
|---|---|
| Every extension invocation attributable to extension, version, publisher, caller, Workspace | **Partial.** Provider and tool/Skill calls yes, end to end. A2A outbound delegation carries no host-stamped attribution (`a2a/` has zero references to the carrier; `DelegationContext`, `a2a/delegation_context.py:96`, has no extension identity field), and connector sync runs (`connectors/sync.py:174-215`, CLI-only callers) leave no attributed evidence. |
| Usage/cost aggregable by extension and tenant without double counting canonical provider cost | **Not reachable.** Ledger and `UNIQUE(invocation_id)` semantics exist and are tested; no production path records a row. |
| Quotas/rate limits server-side, enforced under concurrency | **Not reachable.** `ExtensionQuotaLedger.reserve` (`extensions/metering.py:953`) has no caller; the container never builds the ledger. |
| Unhealthy/disabled/incompatible extensions cannot report success-shaped availability | **Partial.** Projection over install/policy/compatibility plus durable operator decisions is reachable (`/extensions/health*`, operator route `maistro_server/api/extensions.py:1338-1372`). "Unhealthy" depends on observations nothing records, and on PostgreSQL deployments operator holds are ephemeral (the recorded #978 clarification). |
| Operators can identify top cost/error/latency contributors | **Not reachable.** `/extensions/usage` (`maistro_server/api/extensions.py:1296-1313`) ranks an unwritten store. |
| Historical Run/Invocation evidence interpretable after upgrade or removal | **Met** for attribution (self-contained payload, fail-closed decode; `test_attribution.py` AC-4, `test_tool_skill_attribution.py:382-434`). Health evidence is restart-durable only on the SQLite twin (`test_health_store_conformance.py:214`). |

## 3. Slices (dependency order)

### 1. `m9i-host-evidence-seam` (P0)

**Closes:** the two "not reachable" rows caused by missing evidence (usage aggregation, top
contributors) and the evidence half of truthful availability.

**Depends on:** nothing (the attribution carrier and both libraries are landed).

**Scope**

- One host-side recorder composed at the sole physical Invocation boundary where provider-adapter
  and tool/Skill calls already converge: the terminal transition that appends
  `capability.invocation.<status>` (`capabilities/governed_invocation.py:743-790`), beside the
  canonical quota collaborator hook (`InvocationQuota.observe`,
  `capabilities/invocation.py:501-511,681-689`).
- For every terminal Invocation whose **resolved snapshot** carries `extension_attribution`
  (decoded with `attribution_from_payload`; the snapshot — not the live registration — is the
  truth, the rule `extensions/tool_skill/execution.py:598-615` already applies):
  - append one `ExtensionObservation` to the health store — `latency_ms` from
    `started_at`/`finished_at`, `outcome` from `Invocation.status`, `cost_units` from
    `usage.cost_cents` when measured — and, on failure, one `ExtensionErrorRecord` classified
    into the existing `ExtensionErrorKind` taxonomy with dependency provenance;
  - append exactly one `ExtensionUsageEvent` keyed by the canonical `invocation_id`, with
    tokens/cost copied from `Invocation.usage` and `caller_id` from `actor_id`. No lineage
    field is fabricated: `parent/root_invocation_id` stay unset unless the host knows the
    causal parent.
- Container wiring by contract, the way the effect context names its backends
  (`container.py:4517-4545`): SQLite twins where the container owns a SQLite database; the
  PostgreSQL implementations once slices 3 and 5 land; otherwise an explicit `unwired`
  disposition reported by the operator views (precedent: `stores_memory_backed`,
  `container.py:2821`).
- Fail-soft for the effect, fail-loud for the operator: a recorder failure never changes the
  Invocation status, the terminal event, or canonical quota accounting (the rule
  `_extension_provenance` already follows, `capabilities/governed_invocation.py:62-70`), and is
  logged and counted.
- Attribution rows remain attribution only: the recorder never writes the canonical provider
  usage recorder (`extensions/metering.py:1-10`).

**Acceptance**

1. A governed invocation through an attributed tool/Skill or provider adapter — driven through
   the container-wired seam, not a hand-built service — produces one observation in
   `container.extension_health_store` and one usage row whose `invocation_id` equals the
   Invocation's; replaying the terminal event writes nothing more.
2. The usage row's token and cost amounts equal `Invocation.usage`; the canonical quota ledger
   is unchanged by the recorder.
3. An unattributed invocation produces no extension evidence.
4. A failed invocation files a classified error carrying extension/version/dependency
   provenance; a refusal before dispatch leaves no success-shaped observation.
5. `/extensions/health/{id}`, `/extensions/usage` and `/extensions/telemetry/export` reflect
   rows produced by real invocations (rank by cost, error and latency).
6. An injected store-write failure leaves Invocation status, terminal event and canonical
   quota byte-identical, and is visible in logs and in an operator-visible disposition.
7. On a PostgreSQL-profile container the disposition reads `unwired` for metering and `ephemeral`
   for health evidence until slices 3 and 5 land — asserted by test, never silent.

### 2. `m9i-quota-admission-seam` (P0)

**Closes:** "quotas/rate limits are server-side and enforced under concurrency"; the epic's
"noisy-neighbor and runaway-cost protections".

**Depends on:** slice 1 (the wired ledger and the attributed-snapshot identity it resolves).

**Scope**

- Compose at the same door as the canonical `InvocationQuota.reserve` before dispatch
  (`capabilities/invocation.py:920-921`) — never a second door — for bindings whose resolved
  snapshot carries attribution: `ExtensionQuotaLedger.reserve`, with the fixed-window rate check
  inside the same admission transaction.
- Refusal refuses the Invocation **before any provider call**, records refusal evidence, and
  charges no budget. On terminal: `commit` with measured amounts from `Invocation.usage`;
  `release` when nothing executed (cancelled or policy-denied after reservation); `correct`
  when a provider-reported revision arrives through the existing reconciliation path
  (`reconciliation_history`).
- Unconfigured admission mirrors the canonical quota (`extensions/metering.py:44-47`): no
  registered policy admits; a populated policy set that covers nothing applicable refuses as a
  policy gap.
- Policy scope stays org/Workspace/extension/publisher/capability/provider — never caller or
  Agent — and is evaluated against the resolved snapshot's identity, so a retry, a new Agent, or
  an alternate extension alias for the same package cannot get past an exhausted budget.
- Quota policy is server-side canonical state (registration route beside the existing
  `/extensions/policy/...` surface or an explicit host step), not per-call client input and not UI
  configuration truth (#937 platform rules).

**Acceptance**

1. Exhausted budget: the Invocation is refused before dispatch; the provider handler is not
   called; a refusal evidence row exists; allocations are unchanged.
2. One provider call through an extension charges the canonical quota exactly once (unchanged
   behavior) and the extension ledger exactly once; both totals reconcile to `Invocation.usage`.
3. Concurrency: N concurrent invocations from multiple service instances sharing one SQLite file
   against budget B admit at most B and refuse the remainder with evidence; the rate window holds
   under the same race.
4. Cancellation or policy denial after reservation and before dispatch releases the hold; no
   budget is consumed.
5. A provider-reported absolute correction applies with a monotonic revision; a stale revision
   never rolls accounting backwards.
6. Bypass attempts — new `invocation_id`, different actor/Agent, alternate alias for the same
   extension/publisher — are all refused once the budget is exhausted.
7. No policy admits; an uncovered populated policy set refuses; both proven through the real seam.

### 3. `m9i3-extension-health-postgres-durability` (P1)

**Closes:** the restart-survival acceptance recorded open in the #978 body (2026-10-10), and the
"unhealthy … cannot report success-shaped availability" row on PostgreSQL deployments.

**Depends on:** nothing in code (different seam from slices 1–2; may run in parallel).

**Scope**

- A durable PostgreSQL extension health store under `maistro.extensions`, on the canonical
  Invocation-quota pattern (`quota/pg_invocation_quota.py:27-43` runtime DDL with
  `ensure_schema`, `:118,:205` advisory transaction locks for sequence allocation, `:372`
  `FOR UPDATE`), preserving ADR-082226-5104 §§1 and 9: PostgreSQL is the durable system of
  record and SQLite is not a canonical datastore — no second SQLite authority.
- Backend selection in `_wire_extension_health_store`: both URL-created and caller-supplied
  PostgreSQL pools select the durable implementation; the in-memory store remains only for the
  deliberate, truthfully identified ephemeral configuration and tests. PostgreSQL unavailability
  or a wiring failure raises rather than substituting an in-memory view.
- Restart survival: a fresh process on the same database retains disable/quarantine decisions with
  actor/reason provenance, observations, classified errors, usage evidence and historical version
  attribution; held extensions stay non-ready while canonical installation evidence is retained
  or restored; transient dependency failures remain distinguishable from operator holds.
- New tables receive `quality/durable-table-retention.json` entries (the
  `scripts/check-durable-table-inventory.py` gate; the SQLite twins' tables are already listed,
  e.g. `extension_health_events`).
- Align durability documentation and implementation claims with the backend actually wired.

**Acceptance**

1. A `postgresql://` container and a container handed a caller-supplied pool both hold a
   PostgreSQL health store; the SQLite and ephemeral branches are unchanged
   (`test_container_wiring.py:103-127` extended).
2. A real restart-survival test against PostgreSQL exists: fresh store instance, same database,
   decisions/observations/errors/usage/version attribution retained, holds still non-ready.
3. PostgreSQL legs run under `MAISTRO_TEST_DATABASE_URL` with `MAISTRO_REQUIRE_PG_LEGS`
   turning a skip into a failure (the
   `packages/maistro-core/tests/capabilities/test_backend_effect_context.py:17,64-70`
   convention), so
   unexecuted PostgreSQL verification is explicit; SQLite-only restart tests
   (`test_health_store_conformance.py:214`, `test_epic_m9i_attribution_proof.py:1012-1030`) are
   no longer the only durability evidence.
4. Store conformance becomes three-way (in-memory, SQLite, PostgreSQL) over the existing twin
   cases.
5. With the pool unreachable, container wiring fails loudly; no in-memory health view is served.

### 4. `m9i-attribution-remaining-hops` (P2)

**Closes:** the partial row "every extension invocation is attributable …" for the two
extension execution paths that carry no host-stamped identity.

**Depends on:** nothing in code. Ordered after slice 3 because #976 is closed and its spec is
accepted; this is a residual seam, not a reopen by default (see ambiguity A2).

**Scope**

- A2A outbound delegation: when the delegating hop is performed through an extension package,
  the **host** stamps the exact `extension-attribution:v1` payload (from the install record) onto
  the delegation evidence — `DelegationContext` / the outbound task (`a2a/delegate.py:105-154`
  today passes only caller-supplied `metadata`) — and the receiving admission side files it as
  inbound provenance that decodes cold with no registry.
- Connector sync runs (`connectors/sync.py:174-215`) leave one attributable evidence record per
  run (Workspace, caller, package identity) through the canonical Event store. This slice does
  not make connector calls governed Invocations; that belongs to M9-E (#942).
- Attribution stays provenance beside the canonical ids (ADR-083026-1cb1); no correlation field
  changes.

**Acceptance**

1. A delegation test in which the caller passes **no** attribution in metadata still yields
   host-stamped extension identity on the delegated evidence, decodable on the receiving side
   with no registry or installed extension (replacing the round-trip-only proof at
   `test_attribution.py:419-441`).
2. A connector run for an installed connector leaves an evidence record naming extension,
   version, publisher, caller and Workspace.
3. Every canonical correlation field on the affected evidence is unchanged; a delegation with no
   extension in the path claims no extension identity.

### 5. `m9i2-extension-metering-postgres-parity` (P2)

**Closes:** server-side quota enforcement without the shared-SQLite-file requirement
(`extensions/metering.py:27-31` documents that limitation) on the canonical durable profile.

**Depends on:** slices 1 and 2 — parity must be proven through the real host seam, not only by
driving the library.

**Scope**

- PostgreSQL twins of `ExtensionMeter` and `ExtensionQuotaLedger` on the
  `PgInvocationQuota` pattern: `UNIQUE(invocation_id)` no-double-count, advisory-lock admission,
  reservations/allocations/evidence, release/refund and monotonic corrections, nested lineage as
  groupings of physical rows.
- Aggregation by Workspace, extension, publisher, capability and time window on both backends.
- Contract-based selection in the container: PostgreSQL → PostgreSQL ledger; SQLite → file
  ledger; no replica needs a shared file on PostgreSQL.
- New tables entered in `quality/durable-table-retention.json`.

**Acceptance**

1. Slice 2's concurrency, release/refund and correction acceptance hold on a PostgreSQL container
   with multiple workers and no shared file.
2. One provider call routed through an extension is charged once in canonical totals and once in
   extension attribution on both backends, through the real seam.
3. Ledger conformance runs three-way (file SQLite, in-memory semantics where applicable,
   PostgreSQL) and PostgreSQL legs are required, not skipped, under `MAISTRO_REQUIRE_PG_LEGS`.

### 6. `m9i-epic-closeout-proof` (P1)

**Closes:** the epic tracker with current evidence.

**Depends on:** slices 1–5. Final gate.

**Scope**

- Rework `test_epic_m9i_attribution_proof.py` to drive the container-wired seam rather than
  hand-constructed services, and to include the PostgreSQL restart leg.
- Re-prove each of the six #946 acceptance bullets end to end (cross-map in §2), including
  "top extension cost/error/latency contributors" and "aggregates by extension and tenant without
  double counting" over evidence produced by real invocations.
- Reconcile documentation claims with the wired backends (the
  `maistro_server/api/extensions.py:1018-1021` contract comment, durability docs, #978's
  alignment clause).

**Acceptance**

1. Every #946 acceptance bullet has an executed test at the then-current baseline, named by
   bullet, and none reads "no usage" while attributed traffic exists.
2. Doc claims match the selected backends for SQLite, PostgreSQL and ephemeral profiles.
3. The child chain remains closed and no slice acceptance is left UNVERIFIED.

## 4. Dependency graph

```
1 host-evidence-seam (P0) ─► 2 quota-admission-seam (P0) ─► 5 metering-postgres-parity (P2) ─┐
3 health-postgres-durability (P1)  [independent] ───────────────────────────────────────────┼─► 6 epic-closeout-proof (P1)
4 attribution-remaining-hops (P2)  [independent] ───────────────────────────────────────────┘
```

Slices 3 and 4 have no code dependency on 1–2 and may run in parallel with them.

## 5. Priority rationale

| Slice | Priority | Rationale |
|---|---|---|
| `m9i-host-evidence-seam` | P0 | Two epic acceptance bullets are unreachable in production today; every operator view reads an unwritten store |
| `m9i-quota-admission-seam` | P0 | "Enforced under concurrency" is an epic bullet with no enforcing seam; runaway-cost exposure |
| `m9i3-extension-health-postgres-durability` | P1 | Explicitly recorded open acceptance; success-shaped health on the canonical durable profile |
| `m9i-epic-closeout-proof` | P1 | Final composition proof and tracker closure |
| `m9i-attribution-remaining-hops` | P2 | Residual seams behind a closed, accepted child |
| `m9i2-extension-metering-postgres-parity` | P2 | Durable-profile parity; SQLite enforcement already correct once slice 2 lands |

## 6. Not sliced here (recorded, with trigger)

- **CPU/memory/network metering.** The usage schema carries optional `cpu_ms`, `memory_bytes`,
  `network_bytes` (`extensions/metering.py`, `ExtensionUsageEvent`), but no production host measures them:
  `ExtensionSandboxRunner` is exported only (`extensions/__init__.py:718`). Trigger: when M9-G
  puts the sandbox runner on a production path, feed host-measured amounts into the slice-1
  recorder.
- **Durable install-store wiring.** `extension_install_store` defaults to
  `InMemoryExtensionStore()` (`container.py:2582-2583`). Slice 3's "installation evidence
  retained or restored" clause depends on it; the work belongs to M9-B (epic #939,
  `durable-lifecycle-state-store`).
- **Dashboard UI.** The epic's operator outcome is proven on the exportable API views; a
  dedicated dashboard is not an acceptance bullet.

## 7. Assumptions and ambiguities (recorded, not hidden)

- **A1.** The 2026-10-23 closeout comment records "acceptance 1/1 criteria VERIFIED" for this
  epic on the strength of PR #2151, which added one proof test and one inventory note. This plan
  evaluates the epic's six acceptance bullets as written and assumes none of that audit's claims.
- **A2.** Slice 4 touches seams owned by closed #976 (accepted SPEC-102426-976a, AC-2) and by
  M9-D/M9-E. It is recorded here as a P2 residual; whether it reopens #976 or is tracked under
  this epic is the owner's decision. This plan does not reopen anything.
- **A3.** Connector runs are not governed Invocations today (assumed, from `connectors/` having
  only CLI callers). Slice 4 records evidence and deliberately does not create an execution
  authority; if #942 makes connector calls governed Invocations, slice 1's seam covers them
  automatically and slice 4's second half shrinks to a test.
- **A4.** Unimplemented slugs from the PR #2576 plan are kept verbatim so any already-seeded
  backlog items stay valid; `m9i1-extension-attribution-seams` is dropped because it landed.
- **A5.** Slice 3 assumes install evidence is "retained or restored" exactly as the #978
  clarification phrases it; it does not make the install store durable itself (see §6).
