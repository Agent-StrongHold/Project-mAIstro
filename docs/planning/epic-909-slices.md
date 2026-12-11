# EPIC M8-J (#909) decomposition — slice plan

Epic: [#909](https://github.com/Agent-StrongHold/Project-mAIstro/issues/909) —
"Explore human-agent interaction, generative UI, and mixed-initiative control"
(milestone M8, epic priority P3, parent initiative #879).

This plan was produced at base `4d549283c66b` by reading the epic, the merged
research note
[`docs/research/909-human-agent-interaction-generative-ui-mixed-initiative.md`](../research/909-human-agent-interaction-generative-ui-mixed-initiative.md)
(landed via PR #1963), and the reachable code at that head. It was then
**re-verified against the implementing head `47fe63e7`** — every seam cited
below was re-read in the tree at that head, not assumed from the note or from
the earlier plan. It decomposes the epic into sequenced research leaves; it is
a planning document only and changes no product code.

Drift between the first base (`4d549283c66b`) and this head that the slices
below account for — all of it *substrate the experiments will run on*, none of
it a new settlement or event authority:

- schema-driven external interaction surfaces (#2720):
  `maistro.interactions.external_surface` renders a script-free page for a
  canonical pause and resolves every submission to the existing answer door;
- one-time invitation lifecycle (#2713) and the scoped non-member gateway
  (#2734) that carries a visitor's form body to that door;
- interaction management (#2722/#2738): store-side pause reassignment
  (`reassign_hitl`), reminder/delivery evidence, and its projection into
  Attention;
- tenant-branding restriction of the pause payload on every door that
  discloses it (#2716);
- a shipped Design Studio loop surface with spine/lineage/scoreboard and
  time-travel inspect-fork (#2615/#2638) over the `state_timeline` read seam
  (#1615).

## What kind of epic this is (scope reconciliation)

M8 is the repository's **research horizon** (#879 contract): leaves run
experiments against real seams and end in exactly one terminal disposition —
GRADUATE / INCUBATE / REJECT / WATCH. Two governance facts shape the slices:

- **The projection rule is the epic's own acceptance gate.** Experiments must
  project canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` / HITL state,
  never invent client-side truth. Any slice whose result depends on a client
  surface holding lifecycle state fails the epic contract regardless of its
  numbers.
- **ADR reconciliation.** ADR-070426-3a1f (A2UI v0.10 adoption) and
  SPEC-277 are both `status: Proposed`, not Accepted. This lane's rule is
  that *accepted* ADRs override issue text; neither is accepted, so the epic
  text governs and the slices below treat the ADR/SPEC as **design inputs for
  a prototype**, not as standing authority. A GRADUATE result from the A2UI
  leaf routes to product owners and ADR acceptance; it cannot self-authorize
  adoption.
- **Correction to the research note (direction F).** The note says a
  *redirect* interaction does not exist. At this head the fence-scoped
  mechanism does: `human.fence_decision` (`human_fence.py`, M7-A5) settles
  park/redirect/accept through the canonical store's `park_hitl` /
  `redirect_hitl` / `accept_hitl`
  (`packages/maistro-core/src/maistro/graph/durable_runs/canonical_store.py:1427-1531`),
  and `redirect_hitl` carries `new_goal_revision` / `new_rubric_revision` /
  `new_brief_version`. The time-travel fork (`fork_from_state`) is a *child*
  Run seeded from a recorded position, not an in-place edit-and-resume, so it
  sits on the cancel-and-replan side of the comparison. What is genuinely
  absent is a redirect *interaction and comparison* beyond fence points
  (general mid-Run edit-future-state + epoch-resume UX) and any measurement
  against cancel-and-replan. Slice 4 (direction F) scopes accordingly.

## Evidence basis (what is landed at the head)

Verified against the tree at `47fe63e7`:

- **Human-in-the-loop is server-authoritative by construction.** Five node
  kinds pause durably (`human_ask_question`, `human_approve_draft`,
  `human_review_and_edit`, `human_delegate_to_role`, `human_fence` under
  `packages/maistro-core/src/maistro/graph/nodes/`); the durable store is the
  only settlement authority (`submit_hitl_answer`, `settle_hitl_record`,
  `park_hitl`, `reassign_hitl`, `redirect_hitl`, `accept_hitl` —
  `packages/maistro-core/src/maistro/graph/durable_runs/canonical_store.py:1427-1531`,
  reassignment at `:1451`); the HITL door
  (`packages/hive-conductor/backend/routes/hitl.py`) translates store
  refusals into status codes and re-decides nothing. The same head ships a
  second *representation* of a pause, not a second authority: the
  script-free schema-driven page at `GET /v1/hitl/{run_id}/{node_id}/surface`
  (`routes/hitl.py:850`), built by
  `maistro.interactions.external_surface.surface_from_pause`
  (`external_surface.py:1063`) from untrusted pause content, with one-time
  invitations (#2713) and a scoped gateway (#2734) as the only ways a
  non-member reaches it. A submission is resolved through the closed
  `GOVERNED_ROUTES` table to the ordinary answer/cancel API
  (`external_surface.py:2140`, `routes/hitl.py:1022,1057`) — the same store
  settlement path the product's own surface uses.
- **Attention is a read-time projection** (#1049,
  `packages/hive-conductor/backend/services/attention.py`) over a deterministic
  ladder `severity > time_sensitive > blocking > queued > follow_up >
  proactive` (`attention.py:58-66`). Producers exist for `severity` (unread
  critical messages), `time_sensitive` (a persisted pause or discovery
  deadline inside the 24 h horizon), `queued` (other human pauses, failed Runs,
  warning messages) and `proactive` (info messages, optimizer proposals,
  discoveries); `blocking` and `follow_up` are named but producer-less. The
  ladder is therefore *partially* populated, not a populated prefix — a
  distinction the I leaf must not paper over. Attention items now also carry
  the pause's reviewer binding and delivery/reminder evidence
  (`services/interactions.py:83-145`), projected read-time from canonical
  pause metadata.
- **Run observation ships.** `maistro.runs.model` records the canonical chain
  with `CancellationCause` and append-only `RunEvalScore`; the runs API
  exposes run + node-run drill-down (`maistro_server/api/runs.py`); run-scoped
  SSE with replay/resync ships (`GET /v1/dag-runs/{id}/events`,
  `routes/dag_runs.py:428`) while the run *list* polls (10 s,
  `DagRuns.tsx:108`). The head also ships a deeper *editor-scoped* evidence
  surface: Design Studio derives spine, rubric panel, scoreboard, fence bar
  and Goal-revision lineage from the canonical APIs
  (`frontend/src/lib/designLoopHost.ts:182-561`) and inspects/fork a loop at
  an event position via `/v1/dag-runs/{id}/time-travel`
  (`canonical_store.py:339`, read-only `state_timeline`, #1615). It is the
  deepest shipped evidence view, but it is one designer flow, not a general
  depth-tiered run UI.
- **A governed declarative-UI seam already exists.** `maistro.extensions.ui`
  (M9-F2, #967) ships `UiProjectionService`: extension packs declare A2UI-style
  component data; rendering is projection-only over a closed canonical field
  allowlist; the manifest shape is deliberately compatible with A2UI surfaces.
  The **agent→UI** flow (SPEC-277: strategy emits `A2uiSurfaceUpdate`, client
  `action` re-enters the Conduit) has no code, no route, no catalog registry.
- **Generative UI today = generated-code artifacts.** `maistro-design` code
  outputs (REACT_TSX/HTML/SVG) render through the #768 sanitizing boundary;
  the design render route still returns 501 until the canonical Canvas
  rendering seam exists (`routes/design.py:470,539` — re-verified at this
  head); the Design Studio **fixed-page editor persists edited markup only to
  browser localStorage** (`hive_design_studio_fixed_page_artifacts`,
  `DesignStudio.tsx:84`, written at `:435-436`) and `saveProject` (`:463`)
  sends only skill/brief/design-system fields — so after reload the browser
  copy is still the only source for that artifact at this head. That is one
  live violation of the epic's own projection contract.
- **Upstream calibration research exists.** M8-E (#904, leaves #930–#933)
  defines variation/disagreement/calibration signals; nothing exposes
  uncertainty to a human yet.

## Slices (dependency order)

### Slice 1 — `m8j-projection-boundary-repair` (P1)

Make the epic's projection contract **enforceable before any experiment
runs**: the fixed-page artifact gap means a UI surface is currently a system
of record, which invalidates any collaborative-editing or generative-UI leaf
built on it.

Scope:

- make the Design Studio fixed-page edited artifact durable server-side
  (persist through a canonical artifact surface instead of
  `hive_design_studio_fixed_page_artifacts` being the only post-reload
  source), or, if the surface is deliberately out of product scope, record
  that scoping decision in the epic and exclude it from all M8-J claims;
- audit the other cited interaction surfaces (HITL door and its external
  surface page, invitation/gateway path, reassignment door, attention, runs
  API, Design Studio loop surface, SSE consumers) for client-held lifecycle
  truth; document the audit result. At this head the external surface,
  invitation and reassignment paths are already projection/store-side by
  construction (`external_surface.py` reads no store and resolves to
  `answer_hitl`; `reassign_hitl` is a store mutation), so there the audit is
  confirmatory and must stay pinned, not repaired;
- pin the rule with a regression test at the repaired boundary (edited
  artifact survives reload from server state; no UI surface stores pause/
  settlement/verdict truth client-side).

Acceptance criteria:

- after the slice, no cited M8-J surface keeps lifecycle truth only in the
  browser; the localStorage-only path is either gone or explicitly
  scope-excluded with the exclusion recorded;
- the regression test fails against the pre-repair behavior it names;
- zero change to canonical store semantics (the store gains no new
  authority; the repair moves client-held state *into* the existing
  artifact surfaces).

Depends on: nothing.

### Slice 2 — `m8j-instrument-contract` (P1)

The measurement rails every leaf shares. "A metric with no named source is
not reportable" (research note): each of the epic's six metrics must map to
canonical records that already persist, and the two missing instruments must
be declared rather than improvised.

Scope:

- a metric-source map: task completion → terminal `RunStatus` +
  `RunEvalScore`; supervision burden → human-pause count and time-to-settle
  from durable Run records; error interception → answer verdicts,
  `hitl_settlements` outcomes, promotion refusals; interaction cost →
  settlement actions per pause/Run from audit rows and HITL door calls;
- the comprehension instrument: a scored rubric over recorded Runs, evaluated
  by humans under a fixed protocol, defined once and reused;
- the UI-observation instrument: how treatment assignment and client events
  (surface expanded, notification seen) reach an auditable sink while
  canonical stores stay the only lifecycle authority;
- the recovery-metric endpoints definition (mistake evidence → corrective
  settlement), explicitly *not* a `CancellationCause` comparison;
- a leaf template enforcing hypothesis / seam / baseline / metrics /
  disposition fields.

Acceptance criteria:

- every epic metric names a canonical source that exists at the implementing
  head, with the named records demonstrably populated by existing tests;
- instruments read canonical stores only — no side log becomes a second
  authority (pinned by test where code lands);
- leaves produced by later slices instantiate the template verbatim.

Depends on: Slice 1 (the audit fixes which surfaces even hold canonical truth
to instrument).

### Slice 3 — `m8j-hitl-interaction-pattern-leaves` (P1)

Directions **B, D, H** — experiments on the shipped HITL machinery, where the
substrate is strongest (`exists` per the research note).

Scope:

- **B (mixed-initiative):** when does `human.ask_question` mid-Graph beat
  decide-then-explain on comprehension and recovery, at matched task
  completion? Baseline: the autonomous alternative and the durable-deadline
  terminal path (`settle_hitl_record` → `RunStatus.TIMED_OUT`).
- **D (approval/fence):** does batch settlement of multiple pending pauses
  raise mistaken-approval rate relative to per-pause settlement, and what
  supervision burden does it save? Baseline: today's one-pause-one-answer
  door — `routes/hitl.py` exposes per-pause `answer`/`cancel`/`reassign` plus
  a bounded `expire`, and no batch settlement endpoint exists at this head.
  The external surface page and its one-time invitations are a second *view*
  of the same single-pause door, not a batch path; reassignment changes who
  holds the decision, not how many pauses one action settles, so it is a
  supervision lever inside the experiment rather than a second baseline.
  Includes the fence variants (`human.fence_decision` park/redirect/accept)
  where the loop places fences.
- **H (collaborative editing):** do structured redlines
  (`human.review_and_edit` field-level edits) beat free-form replacement
  (`human.approve_draft` modify verdict) on change comprehension and recovery
  from a mistaken edit, at equal interaction cost? Baseline: the flat
  replacement blob; the fixed-page path only if Slice 1 repaired or scoped it.

Acceptance criteria:

- three leaves, each instantiated from the Slice 2 template with a
  pre-registered baseline and all six metrics resolvable from canonical
  stores;
- each leaf ends with a recorded disposition; any GRADUATE (e.g. batch
  approval) routes to HITL owners as a proposal, never self-lands;
- experiments introduce no second settlement path — all answers flow through
  the durable store.

Depends on: Slice 2.

### Slice 4 — `m8j-supervision-surface-leaves` (P2)

Directions **C, E, F** — observation and intervention surfaces (`partial` /
`absent-UX` per the research note, with the direction-F correction above).

Scope:

- **C (progressive disclosure):** depth-tiered drill-down over the existing
  runs API (run → node-runs → attempts + `RunEvalScore` evidence): does
  attempt-level evidence improve time-to-correct-cause-identification without
  raising interaction cost for users who never expand? Baseline: the
  status-only run list. The Design Studio loop surface
  (`designLoopHost.ts:182-561`: spine, scoreboard, rubric panel, Goal-revision
  lineage) plus time-travel inspect/fork
  (`/v1/dag-runs/{id}/time-travel`, `state_timeline`) is the deepest shipped
  evidence view and therefore the transparency ceiling to compare against —
  but it is one editor flow, not a general depth-tiered surface.
- **E (live visualization):** goal/run-list-level push projected from the
  canonical Event envelope store (#61) versus the shipped 10 s list poll:
  time-to-notice of stalls/failures at what server cost. The consumer must be
  a projection — no second event authority — and may key rows by the
  read-only `state_timeline` seam (`canonical_store.py:339`) exactly as the
  time-travel surface does.
- **F (redirect vs cancel-and-replan):** using the shipped fence
  park/redirect/accept + revision-bump redirect as the intervention, compare
  recovery cost (wall-clock, wasted Attempts) and completion against cancel +
  fresh Run on the same Goal; a general mid-Run redirect/epoch-resume UX is
  prototyped only if the fence-scoped comparison shows signal, and routes to
  Run/HITL owners on GRADUATE.

Acceptance criteria:

- three leaves with dispositions; the E leaf demonstrably consumes the
  canonical event log (replay/resync semantics preserved);
- the F leaf's baseline (cancel-and-replan) and endpoints are the Slice 2
  recovery definition, not a `CancellationCause` comparison;
- no surface writes Goal/Run/NodeRun truth; redirect decisions arrive only
  via store-stamped settlements (`fence_decision` provenance rule).

Depends on: Slice 2.

### Slice 5 — `m8j-generative-ui-a2ui-prototype-comparison` (P2)

Direction **A** — the one direction requiring a real prototype. The
data-driven alternative (agent sends declarative surface *data* rendered
inside a fixed safe component set) is adopted on paper only; generative UI
ships as generated-code artifacts sanitized after the fact.

Scope:

- stand the generate-then-sanitize baseline up as a measurable flow (or scope
  the comparison to the shipped inline-artifact path, declared in the leaf):
  LLM writes React/HTML/SVG → artifact tree → #768 sanitizing render;
- prototype the agent→UI A2UI flow per SPEC-277's design, reusing
  `maistro.extensions.ui`'s trust posture (component data only, closed field
  allowlist, client renders, server owns truth) so surface records live
  server-side and client `action` events re-enter the Conduit as requests —
  not a side channel;
- run the comparison leaf: error interception (refuse-before-render vs
  sanitize-after against hostile components) and interaction cost at matched
  task completion.

Acceptance criteria:

- hostile-component refusal is proven **before render** on the data-driven
  path and by sanitization on the code path (tests for both);
- A2UI surface records persist server-side; the client holds no surface
  state that outlives its server record (Slice 1's rule, pinned);
- the ADR/SPEC Proposed status is restated in the leaf: a GRADUATE result
  routes to product owners + ADR acceptance, and adoption cannot be claimed
  by the experiment itself.

Depends on: Slices 1 and 2 (boundary repaired; instruments defined).

### Slice 6 — `m8j-confidence-presentation-leaf` (P2)

Direction **G** — absent at the human surface today. Presentation must
consume calibrated, recorded confidence; it never re-derives uncertainty
client-side.

Scope:

- present recorded/calibrated confidence (from M8-E outputs #930–#933 —
  variation, disagreement, calibration signals) on approval requests built in
  Slice 3;
- measure interception quality (reject/modify rate on would-be mistakes)
  and habituation: does approval rate drift back toward baseline as users
  acclimate, read from settlement history?

Acceptance criteria:

- the confidence value shown traces to a persisted calibration record (pinned
  by test: no client-side derivation path exists);
- the habituation metric is computed from canonical `hitl_settlements` /
  verdict records, per the Slice 2 instrument;
- the leaf ends with a disposition; a GRADUATE routes to HITL/product owners.

Depends on: Slice 3 (the approval surface) and M8-E calibration outputs; if
M8-E signals are not yet exposed at a seam, this slice records WATCH with the
dependency named rather than inventing a parallel calibration authority.

### Slice 7 — `m8j-attention-policy-and-epic-closeout` (P2)

Direction **I** plus the epic's own exit: dispositions for every leaf, and a
child chain that can actually close.

Scope:

- **I (notification/attention policies):** which deadline horizon and severity
  ladder minimize time-to-settle on time-sensitive pauses without inflating
  notifications per settled item? Evidence is fully canonical (pause
  deadlines, settle timestamps, `hitl_settlements` terminal transitions);
  reminder/delivery records (`services/interactions.py:132,427`) and the
  reviewer binding/delivery status Attention now discloses are the
  interaction-cost evidence, not a notification authority. Producers for the
  producer-less `blocking`/`follow_up` classes are exercised only as
  experiment configuration, not as new write authorities; the four populated
  classes (`severity`, `time_sensitive`, `queued`, `proactive`) are the
  reachable ladder.
- **Closeout ledger:** a disposition record per direction A–I (leaf issue or
  the research note's Record section); GRADUATE items name their receiving
  product owner (Design Studio / product / HITL) per the epic's exit
  contract; the epic's referenced children are reconciled so the tracker's
  closeout audit passes.

Acceptance criteria:

- every direction A–I carries a terminal disposition; none left open;
- the attention leaf reports both metrics (time-to-settle, notifications per
  settled item) from canonical records;
- the epic tracker's child references resolve to closed/deferred-with-owner
  state, satisfying the closeout-audit rule that reopened this epic.

Depends on: Slices 3–6 (their dispositions feed the ledger).

## Dependency graph

```
S1 projection-boundary-repair → S2 instrument-contract ─┬→ S3 hitl-interaction-pattern-leaves ──┬→ S6 confidence-presentation-leaf ─┐
                                                        ├→ S4 supervision-surface-leaves ────────┤                                   ├→ S7 attention-policy-and-closeout
                                                        └→ S5 generative-ui-a2ui-prototype ──────┘                                   ┘
```

S3, S4, S5 are mutually independent after S2 and may proceed in parallel; S6
needs S3's approval surface (and M8-E's calibration outputs); S7 closes the
epic.

## Exit

Each slice ends its leaves in GRADUATE / INCUBATE / REJECT / WATCH. Product
changes route to Design Studio/product/HITL owners; no experiment may leave
behind a client-side execution/control authority — the projection rule is
both the thing being tested and the boundary every result must respect.
