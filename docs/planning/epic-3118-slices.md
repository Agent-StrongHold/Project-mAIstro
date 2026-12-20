# Epic #3118 slice plan — replace hardcoded integrations with package contributions

Decomposition of [EPIC M3 PI-4](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3118)
(“Replace hardcoded integrations with package contributions”) into seeding-ready slices.
Companion JSON: [`epic-3118-slices.json`](epic-3118-slices.json).

Issue text is evidence, not instruction: nothing in this lane created, edited, closed or
re-parented any GitHub object, and no product code changed. This file only plans.

Grounding: every anchor below was re-verified at develop `7673804638` (branch head after the
develop sync). Product code is unchanged since `0857318467`; the later develop commits are
dependency bumps only. Counts and line numbers are from that revision, not from the issue text.

## Where the epic sits

- Parent initiative: **#3114** (provider independence and integration convergence). Epic #3118 is
  the fourth of eight workstreams in the delivery map of
  `docs/architecture/provider-independence/README.md` (rows #3115–#3122; #3118's listed
  dependencies are #3117, #2861, #2864), decided by
  [ADR-121926-d5af](../adr/ADR-121926-d5af-core-owns-execution-and-packages-supply-operations.md)
  whose migration section starts with the read-only package (#3128/#3129) and inventories
  consumers under #3133.
- Governing spec: **SPEC-121926-f807** (first-party integration migration and fulfillment
  identity). Its AC-1…AC-4 map 1:1 onto the four direct children.
- Hard dependencies outside this epic: **#3117** (declarative operation packages and host policy —
  #3128/#3129/#3130), **#3116** (effect dispatch convergence across chat/widgets/canvas —
  #3126/#3127), **#2861** (widget registry / `ExtensionManifest.ui` protocols), **#2864**
  (commerce authority, for the fulfillment slice). These supply the seams; they are not slices here.
- Preserved constraints: the closed **#1195** migration ledger and the recorded **#55** deferral
  exception stay visible until actual retirement; saved identities are kept until migration
  evidence exists; existing state, authorization and effect owners are reused, never forked.

## Verified code anchors (develop `7673804638`)

| Surface | Anchor | Coupling observed |
| --- | --- | --- |
| Graph reads | `packages/maistro-core/src/maistro/capabilities/providers/pm_polling.py:155`, `:200` | `execute_jira` / `execute_airtable` issue vendor-shaped HTTP through `shared_client` (`:187`, `:217`) |
| Saved vendor nodes | `packages/maistro-core/src/maistro/graph/nodes/jira_wait_for_subtasks.py:103`, `:121`, `:146` | vendor poll-until with pause/resume (`resumed_pause` → `poll_number`, `_wait_again_or_time_out`); siblings `jira_poll.py`, `airtable_poll.py` |
| Chat dispatch | `packages/hive-conductor/backend/services/chat_completion.py:2529` (literal, `:2529-2574`) plus post-hoc assignments at `:2579-2580`, `:3542-3544`, `:3709-3710`, `:3753` | hardcoded `_TOOL_HANDLERS` with alias rows (`fetch_program_state`→`poll_jira`, `get_jira_issue`→`get_issue`, `detect_blockers`/`scan_risks`→`check_blockers`); the eight Jira-family rows are wrapped by `_with_jira_credential` (`:2518`, from #3149) |
| Widgets / caches | `packages/hive-conductor/backend/services/airtable_cache.py:9` | imports `shared_client` directly; consumed by `routes/widgets.py` (`dashboard_safety`) and chat tools; scoped token-derived cache keys that must flush on revocation |
| Print fulfillment | `packages/maistro-canvas/frontend/server.js:246` → `server/lulu/service.py:163` → `server/lulu/client.py:126-127` | Express `POST /api/print/order` proxies the FastAPI `POST /order`; `PrintOrder` (`service.py:61`) has no intent field, `create_order` never passes `external_id`, so the client falls back to `external_id = f"mcp-{int(time.time())}"` — second-resolution IDs collide and cannot survive restart |

Census recount (AST walk of `_TOOL_HANDLERS`, last assignment wins): **46 assignment rows →
44 effective names / 40 distinct effective handler expressions** — the same 44/40 as the
#3133 audit baseline at develop `0c2de7f5`. The only delta since that revision is the
`_with_jira_credential(...)` wrapper on the eight Jira-family rows (#3149, `ac4f17c943`), which
does not change either count. `memory_add`/`memory_delete` are assigned twice (literal
`_tool_memory_*`, then `_pg_memory_*` at `:3709-3710`). A dict-literal-only read under-counts
(38 rows) and must not be reported as drift; the census slice recounts with one stated method
against its own candidate and accounts for every delta from 44 names.

## Slices, in dependency order

### S1 — `pi4-pm-reads-into-packages` (existing issue **#3131**, reconciles)

Move Jira search + subtasks and Airtable records + bases + tables reads and saved queries into
data-only operation packages per the read-operation profile
([`read-operation.schema.json`](../architecture/provider-independence/read-operation.schema.json)),
converting the graph reads (`jira_poll`, `airtable_poll`), the chat query family
(`poll_jira`/`search_jira`/`get_issue`, `airtable_query`/`airtable_describe`…) and the widget
reads behind `dashboard_safety` / `airtable_cache`. Preserve input/output schemas, encoding,
paging, scoped caching and server/cloud profiles; keep secrets in local Bindings; flush caches on
revocation. Reuses the #3117 package host and the #3116 dispatch boundary.

Acceptance: SPEC f807 **AC-1** (equal field mapping, pagination and error handling across each
retained surface; cache keys include authorized resource and binding scope; revoke-and-repeat
serves nothing stale) plus #3131's own criteria — recorded provider fixtures compared across
graph, chat and widget; one Invocation per physical read; zero vendor-specific HTTP in migrated
consumers; package-removal proof with unrelated operations intact; revision/entrypoint/test/exclusion
evidence. Does not close the parent.

### S2 — `pi4-vendor-nodes-generic-waits` (existing issue **#3132**, reconciles)

Depends on S1 (vendor read parity) and #3117. Represent vendor names as versioned aliases; model
poll-until through the existing graph pause machinery (`resumed_pause` / park-resume) instead of
vendor-specific nodes; preserve empty-parent completion, timing, attempt ancestry and output
field shapes. Historical snapshots including `graph/seeds/daily_status.py` stay preserved.

Acceptance: SPEC f807 **AC-2** — load an old daily-status graph and resume a pre-upgrade parked
Run without repeating the previous effect; empty, partial, complete, timeout and cancellation
paths match historical behavior; aliases retire only after saved references migrate and pinned
Runs drain; evidence recorded per #3132's criteria.

### S3 — `pi4-chat-tool-census-and-migration` (existing issue **#3133**, reconciles)

The machine-readable census (callable handlers, policy metadata, visible schemas) is the
unblocking deliverable and can start immediately — it gates S1's chat-consumer half and the
closeout slice's parity proof. The migration half dispositions every handler and alias as
host-service wrapper, declarative package, composed skill, isolated adapter or retired, starting
with Confluence, browser/search and workflow helpers; authoritative memory and project services
keep their owners (#2861/#2862 own shell and registry integration).

Acceptance: SPEC f807 **AC-3** — census matches registered aliases, policy metadata and exposed
tools with every delta from the audit baseline accounted for; no retired alias has consumers;
removing any optional package cannot break unrelated services; a new third-party tool requires
zero host code changes; evidence recorded per #3133's criteria.

### S4 — `pi4-order-intent-print-fulfillment` (existing issue **#3143**, reconciles)

Independent of the package host; coordinates with #2864's commerce authority before
implementing and adds no separate order store. Replace the second-based generated ID
(`lulu/client.py:127`) with a durable order intent reference carrying provider correlation and
request fingerprint through the Express route and service; use governed fulfillment and reconcile
uncertain submissions.

Acceptance: SPEC f807 **AC-4** — two different orders in the same second get distinct
references; a retry after process restart preserves the ID; a changed body cannot reuse it; lost
responses never trigger blind resubmission; fixtures use a fake fulfillment endpoint, never a
paid order; evidence recorded per #3143's criteria.

### S5 — `pi4-parity-evidence-and-closeout` (new — no existing issue)

The only slice without an owning issue. Rolls the four migrations up into the epic's three
acceptance criteria: (1) chat, widgets and graph nodes discover the **same** installed operations
through the #3130 unified discovery, with a first-party package removable without breaking
unrelated work; (2) the candidate revision, supported entrypoints, executed tests and remaining
exclusions are linked — a passing unit suite alone cannot certify production wiring; (3) the
implementation issues are reconciled with their existing owners before closure, with the #1195
ledger and #55 deferral disposition recorded. Resolves SPEC f807's four `ac-state: unproven`
markers with revision-bound evidence (or hands unresolved ones to #3122's CI gate).

## Seeding reconciliation (read before creating issues)

| Slice | Existing issue | Seed action |
| --- | --- | --- |
| S1 `pi4-pm-reads-into-packages` | **#3131** (open, P2) | **Do not create a duplicate** — track against the existing issue |
| S2 `pi4-vendor-nodes-generic-waits` | **#3132** (open, P2) | **Do not create a duplicate** |
| S3 `pi4-chat-tool-census-and-migration` | **#3133** (open, P2) | **Do not create a duplicate** |
| S4 `pi4-order-intent-print-fulfillment` | **#3143** (open, P1) | **Do not create a duplicate** |
| S5 `pi4-parity-evidence-and-closeout` | none | **Seed a new issue** with this slug/title/priority |

The JSON array carries all five slices in dependency order so the plan stays machine-checkable;
only S5 is net-new backlog work. Following the merged #3115 precedent (#3155), the JSON titles of
S1–S4 carry `(reconciles #31xx)` so a seeder that reads only the JSON can see the mapping and
skip or link instead of duplicating. Priorities mirror the owning issues' `priority:*` labels
where one exists (S1–S3 P2, S4 P1); S5 lands at P3 because it is the terminal roll-up and
everything else outranks bookkeeping. Dependency order (S1→S2; S3 census-first; S4 parallel;
S5 last) is ordering, not priority.

## Out of scope for every slice

- Building or changing the package host, dispatch gate or discovery itself (#3117, #3116 own them).
- Forge/VCS bindings (#3119), commerce authority decisions (#2864), widget registry protocols
  (#2861), CI evidence gates (#3122).
- Ledger or grant edits, issue closure, and any weakening of quality gates. The #55 deferral and
  #1195 ledger are preserved until a slice's own retirement evidence exists.
