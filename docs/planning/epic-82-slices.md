# EPIC M3-C (#82) decomposition — slice plan

Epic: [#82](https://github.com/Agent-StrongHold/Project-mAIstro/issues/82) —
"[EPIC M3-C] Workspace backlog database, Conductor UI, and authority cutover"
(milestone M3, priority P1, areas backlog/ui, parent initiative #449, tracker #7).

This plan was produced at base `47fe63e702` and re-verified after syncing
with `origin/develop` (`444e6f4a5d`, identical product code) by reading the
epic, its six direct children (#98/#99/#100/#101/#102/#103 — all closed on
GitHub, but the epic is still open), the prior WIP epic PR #1702 (closed
unmerged), and the reachable code at that head. It does not implement the
epic; it decomposes the epic's exit conditions into sequenced slices the
backlog can carry.
GitHub closure markers are evidence only: several children closed before all
of their acceptance items are satisfiable in the current tree (the explicit
cutover of #102 has not been performed, and #100/#103 have no Conductor
surface), so the slices below are stated against reachable code, not against
the closed checkmarks.

## State at the decomposition base (evidence, not assumptions)

What exists and what does not, at `47fe63e702`:

- **The root work-source service is landed and tested.**
  `packages/maistro-core/src/maistro/backlog/` (model with claims/leases,
  closure records, event kinds and optimistic versioning; `store.py` 726
  lines; SQLite **and** PostgreSQL stores; `markdown_io.py` deterministic
  Markdown import/export; `cutover.py` recorded, reversible authority flips;
  `agent_surface.py` fail-closed authorized agent list/select/claim/write/
  release/close). The agent surface has a real consumer:
  `packages/maistro-rsi/src/maistro_rsi/work_source.py`. The scoped suites
  pass at this head: `uv run pytest packages/maistro-core/tests/backlog
  packages/maistro-core/tests/workspaces -q` → **595 passed, 85 skipped**.
- **The Workspace-scoped backlog + claims exist, but SQLite-only.**
  `maistro.workspaces.backlog` (model, store with `claim`/`renew_claim`/
  `release_claim`, SQLite store, wiring) implements the #98/#100 semantics.
  Its wiring (`workspaces/backlog/wiring.py:28-35`) says it outright: a
  Postgres deployment gets `InMemoryBacklogItemStore` and a warning that
  items "are in-process and lost on restart (#98)" — "the PostgreSQL store
  is a later #98 slice".
- **History/provenance recording is landed, SQLite-only.**
  `maistro.workspaces.backlog_history` (model, recording, SQLite store,
  wiring) implements #101's evidence references; `backlog_history/wiring.py:34-41`
  falls back to `InMemoryBacklogHistoryStore()` on Postgres.
- **Campaigns/eligibility/selection are landed, SQLite-only.**
  `maistro.workspaces.campaigns` (records, `policy.py`, `select_next`,
  `campaign-selection-rule-v1`) implements #103's records and selection rule;
  `campaigns/wiring.py:1-10` states "PostgreSQL campaign tables are not part
  of the schema yet — a Postgres deployment gets the in-memory store and a
  warning naming the cost".
- **The Conductor UI is real but rides a second BacklogItem identity.**
  `packages/hive-conductor/frontend/src/pages/Backlog.tsx` (862 lines) and
  `backend/routes/backlog.py` (list/detail/create/update/reorder/block/
  unblock/flag/decompose) go through `backend/services/backlog.py`, which
  persists to its own `stores.backlog_items` ModelStore
  (`backend/stores.py:100-103`) — a different model family from
  `maistro.workspaces.backlog`. Conductor authorization and optimistic
  version conflicts are real and tested (`test_backlog_routes.py`), but the
  UI writes neither to the canonical work-source DB nor to the same service
  the agent surface exposes, and the routes expose **no claim endpoints**
  (grep for claim/campaign in `routes/backlog.py` and `Backlog.tsx`: zero
  hits).
- **The cutover machinery is complete; the cutover itself has not run.**
  Migration `059_backlog_work_source` (work-source + `backlog_claims` +
  `backlog_events` tables) and `060_backlog_authority_cutover` (append-only
  authority ledger + token streams for byte-deterministic export) exist, as
  do the `maistro backlog` CLI (`maistro/cli/_backlog.py`), the gate
  `scripts/check-backlog-consistency.py`, and the flip test
  (`backend/tests/test_backlog_authority_flip.py`). But the committed marker
  `quality/backlog-authority.json` still reads `"authority": "markdown",
  "revision": 0` — root `BACKLOG.md` remains canonical, which is correct
  until #102's explicit, evidenced flip is performed.
- **#100/#103 acceptance items that name the UI are unmet.** #100 requires
  "UI shows current claimant/lease/fence state"; #103 requires the UI to
  pin/pause/exclude/mark human-only under campaign policy with auditable
  selection. Neither exists in Conductor; only the core contracts do.

## Ordering constraints carried into this plan

- The explicit authority cutover (#102) is **last among functional slices**:
  it must be preceded by the one-service unification and durable stores, and
  by the claim/campaign/history surfaces whose pre-cutover proof #99/#102
  require ("Demonstrate these operations on the migration-validation dataset
  before #102").
- Durability before surfaces: claim/campaign controls that die with the
  process would violate #103's "controls survive restart" if surfaced on the
  in-memory fallbacks first.
- No slice may introduce a second execution lifecycle: backlog claims
  reference `Goal -> Graph -> Run -> NodeRun -> Attempt`; they never own it
  (ADR-092626-c1e7; the models already encode this — `goal_id`/`goal_revision`
  are references only).
- M5 #50 must consume the public contract; nothing here may import or depend
  on RSI internals (`maistro.backlog.agent_surface` is the seam — already
  consumed by `maistro_rsi.work_source`).

## Slices

### Slice 1 — `unify-backlog-work-source` (P0)

**One backend-independent generic work-source service behind every client.**
Make the Conductor backlog routes/UI clients of the canonical
`maistro.workspaces.backlog` service (or reconcile the two BacklogItem
identities into one write path), preserving Conductor's fail-closed
authorization (owner/workspace/viewer 403 semantics) and recoverable
optimistic-version conflicts. Retire or explicitly subordinate the parallel
`stores.backlog_items` write path; document the layering so "one service"
(#98 exit condition) is true by construction, not by comment.

Acceptance:
- a single write path persists Conductor backlog mutations; no second
  BacklogItem store accepts writes;
- existing Conductor route tests pass against the canonical service with the
  same fail-closed behavior (unauthenticated 401, viewer edit 403,
  not-found-for-outsiders);
- a two-editor version conflict is visible and recoverable through the UI;
- the service remains usable without importing RSI.

### Slice 2 — `workspace-backlog-pg-durability` (P0)

**PostgreSQL stores for Workspace backlog, claims, history, and campaigns.**
Close the three explicit in-memory fallbacks (`workspaces/backlog/wiring.py`,
`backlog_history/wiring.py`, `campaigns/wiring.py`) with guarded Postgres
DDL matching the SQLite twins' schemas, following migration 059's discipline.
A Postgres deployment must stop being warned that operator controls and work
state die with the process.

Acceptance:
- BacklogItems, claims, history events, and campaign/policy/park records all
  survive a process restart on a Postgres deployment;
- store-conformance suites run green for both backends (SQLite and
  PostgreSQL) with one conformance definition;
- wiring no longer emits the "lost on restart" warnings on Postgres;
  misconfiguration still fails loudly instead of silently choosing a backend.

### Slice 3 — `conductor-claim-lease-surface` (P1) — depends on Slice 1

**Expose atomic claim/lease semantics through Conductor.** Add claim/
renew/release to the Conductor HTTP surface and show claimant/lease state in
the board/detail UI, backed by the canonical claim service. A claim never
touches `goal_ref` and never reassigns Goal ownership.

Acceptance (#100's items, against the shipped surface):
- claim is atomic under concurrency (two actors race; exactly one wins) and
  records claimant and lease expiry;
- lease expiry/renewal/release are explicit; a stale claimant's write or
  close after losing the fence is refused;
- abandoned work becomes claimable again only through deterministic policy;
- the UI shows current claimant/lease state per item;
- humans and agents use the same claim service (agent surface and HTTP
  surface share one store and one vocabulary).

### Slice 4 — `campaign-controls-and-selection` (P1) — depends on Slices 1–2

**Campaigns, eligibility policy, and auditable selection through Conductor.**
Surface campaign records and the operator controls (pin-next, pause,
exclude, human-only, budgets/protected areas) in Conductor, and make the
agent-facing selection path honor `campaign-selection-rule-v1` with explicit
human priority kept separate from the system selection score.

Acceptance (#103's items, against the shipped surface):
- campaigns constrain scopes/tags/milestones/budgets and protected areas;
  per-item modes support autonomous / autonomous-with-promotion-approval /
  human-review-required / human-only;
- UI pin-next/pause/exclude/human-only survive restart (durable store, Slice 2);
- selection decisions are auditable and attributable to actor + policy
  version; user priority is never silently rewritten by selection;
- selecting/claiming through a campaign cannot widen authorization or change
  Goal ownership; stalled work can be parked with evidence while another
  eligible item is selected.

### Slice 5 — `closure-evidence-history-ui` (P1) — depends on Slice 1

**Inspect full item history and closure evidence in Conductor.** Surface
`backlog_history` (provenance, claim history, Goal/Run references,
decomposition and closure evidence) in the item detail view; closure stays
evidence-driven against acceptance, never `latest_run == completed`.

Acceptance (#101's items, against the shipped surface):
- every mutation's provenance (actor, action, when) is inspectable in the UI;
- decomposition into children preserves parent acceptance criteria and
  stable IDs; partial progress never falsely closes a parent;
- linked Goal identity/revision remain references to canonical #458 state;
  closure records the evidence used, not model assertion;
- discovered prerequisites/defects enter proposed work instead of silently
  expanding scope.

### Slice 6 — `backlog-authority-cutover` (P1) — depends on Slices 1–5

**Perform the one explicit authority cutover of #102.** Import/reconcile the
root Markdown backlog by stable ID with a missing/duplicated/conflicting/
unparseable-rows report, record the cutover revision/event, verify the
rollback procedure, then flip `quality/backlog-authority.json` to `db` via
the shipped CLI — and only then make generated Markdown non-authoritative.

Acceptance (#102's items):
- source and imported records compared by stable ID; the reconciliation
  report shows zero missing/duplicated/conflicting rows (or a recorded,
  reviewed disposition);
- the cutover event/version is recorded in the append-only authority ledger
  and is reversible during migration validation (revert appends, never
  deletes);
- post-cutover exports are byte-deterministic and reflect DB changes; a
  direct edit of generated `BACKLOG.md` fails `scripts/check-backlog-consistency.py`
  instead of silently diverging;
- completed/historical records and acceptance identifiers survive the import.

### Slice 7 — `m3c-epic-certification` (P2) — depends on Slices 1–6

**Certify the epic's exit conditions end-to-end.** One certification pass
over the assembled surface: restart durability E2E, claims/conflicts/history
E2E on the migration-validation dataset, deterministic export, and the
consumer contract — the persistent Workspace Agent path (#804) consumes
`agent_surface` (list/select/claim/write) and #50's contract is satisfied
with no RSI-private backlog/claim/campaign system reintroduced.

Acceptance:
- an authorized agent can list/select/claim/write/release against the same
  DB-backed service the UI uses, without a second authority;
- no RSI-private backlog/claim/campaign implementation exists under
  `packages/maistro-rsi` (it consumes the public surface only);
- the epic's seven exit conditions map to recorded evidence; #82 can be
  closed against that record by the owner.
