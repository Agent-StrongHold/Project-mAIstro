# M8-J research plan — human-agent interaction, generative UI, and mixed-initiative control

Epic: #909. Initiative: #879.

## Hypothesis

Interaction patterns — generative/A2UI surfaces, mixed-initiative planning
and editing, progressive disclosure of reasoning/evidence, approval and fence
interactions, live Graph/Run visualization, interruption/redirect/resume UX,
confidence presentation, collaborative artifact editing, and attention
policies for long-running Goals — can lower supervision burden and intercept
more Agent mistakes *without* client UI state becoming a second
execution/control authority. The null hypothesis the epic guards against: any
pattern whose value depends on the client inventing or holding state the
canonical stores do not hold.

## The projection rule (epic contract, operationalized)

Every M8-J experiment projects canonical state; none produces it. The shipped
tree already enforces this from both sides:

- **Server side.** The durable store is the only lifecycle authority (#48's
  fifth criterion, restated in the `hive-conductor` HITL door header,
  `packages/hive-conductor/backend/routes/hitl.py`): the route translates
  store refusals into status codes and re-decides nothing. The durable graph
  store is the canonical projection (ADR-082826-d9f5), and the one canonical
  Event envelope is persisted before compatibility consumers see it
  (`maistro.events.publisher`, #61) — delivery is at-most-once and never a
  second ordering authority. The Workspace Attention projection
  (`packages/hive-conductor/backend/services/attention.py`, #1049) is the
  pattern in miniature: computed at read time from the owners that already
  hold the state, persisted nowhere, and its items link back to the canonical
  settle route rather than offering a parallel one.
- **Client side.** The visual-artifact trust boundary (#768) owns every place
  model/persisted markup reaches the browser, and the Design Studio page
  states browser storage is never the system of record for loop state
  (`packages/hive-conductor/frontend/src/pages/DesignStudio.tsx`). That claim
  holds for loop state but not yet for edited artifact content: the fixed-page
  editor persists its sanitized markup only to browser localStorage
  (`hive_design_studio_fixed_page_artifacts`) and `saveProject` sends only the
  brief/discovery payload, so after a reload the browser copy is the only
  source for the edited fixed-page artifact. A boundary that needs
  enforcement, not evidence that it already holds — which is exactly the kind
  of gap an M8-J leaf must surface rather than paper over.

A UI experiment that fails this rule is not an M8-J result, however good its
numbers.

## Canonical seams (verified against the shipped tree)

| Interaction surface | Canonical state it must project | Shipped seam |
|---|---|---|
| Human pauses (question/approval/review) | Run + NodeRun pause records, durable deadlines | `human.ask_question` / `human.approve_draft` / `human.review_and_edit` / `human.delegate_to_role` nodes (`packages/maistro-core/src/maistro/graph/nodes/`); `RunStatus.PAUSED`; settle authority `DurableRunStore.submit_hitl_answer` |
| Human work discovery + settlement | pending pauses across Runs | HITL door: `GET /pending`, `GET /{run_id}/{node_id}`, `POST /{run_id}/{node_id}/answer|cancel`, `POST /expire` (`routes/hitl.py`); effective-principal `HitlAuthorization` with membership re-checked at settle time (`maistro.graph.durable_runs.hitl`) |
| Attention / triage | read-time classification of the above | `GET /{workspace_id}/attention` (`routes/attention.py`), deterministic classes, deadline horizon `time_sensitive` |
| Run observation | `Goal -> Graph -> Run -> NodeRun -> Attempt` records | `maistro.runs.model`; `GET /runs/{run_id}`, `GET /runs/{run_id}/node-runs` with attempt summaries, `POST /runs/{run_id}/cancel` (`maistro_server/api/runs.py`); append-only `RunEvalScore` evidence naming run/node_run/attempt + Goal/Rubric revisions |
| Live progress | canonical Events + task progress | run-scoped SSE with replay + resync already ships: `GET /v1/dag-runs/{run_id}/events` consumed by `DagRuns.tsx` via `EventSource`; only the run *list* polls (10 s); task-scoped WebSocket (`maistro_server/api/ws.py`) and canonical Event envelope store (#61) alongside |
| Interruption / resume | Attempt terminal states with cause | `CancellationCause.REQUESTED` vs `RECOVERED` (#230, `maistro.runs.model`); parked-run resume (SPEC-082926-a44e); HITL timeout/cancel (SPEC-083026-73c1); state-history epochs (`durable_runs/time_travel.py`) |
| Generated UI artifacts | sanitized artifact trees, not client truth | `maistro-design` code outputs (`REACT_TSX`/`HTML`/`SVG`) under ADR-062326-702b artifacts; render-side sanitizers (#768: `visualArtifactRenderer.tsx`, `deckSanitizer.ts`) |
| Declarative agent-driven UI | designed, not implemented | ADR-070426-3a1f (A2UI v0.10 adoption) and SPEC-277 are **Proposed**; SPEC-277's own finding: "no code, no route, no catalog registry" |
| Human notifications | push feed, no state | `maistro.protocols.notification` (`Notification`/`NotificationClient`, ntfy); machine-readable `maistro.tasks.progress_webhook` |

## Candidate research directions

Status against the shipped tree: **exists**, **partial**, or **absent**. Each
becomes a leaf ending GRADUATE / INCUBATE / REJECT / WATCH. Baselines are the
shipped behavior; every metric below is one of the epic's six (task
completion, supervision burden, error interception, comprehension,
interaction cost, recovery from mistaken Agent actions).

- **A. Generative / A2UI interfaces — partial.** Generative UI ships today as
  *code artifacts*: an LLM writes React/HTML/SVG, the artifact tree stores it,
  and the #768 boundary sanitizes it at render. The data-driven alternative —
  A2UI declarative messages over a trust-reviewed component catalog, so the
  agent sends *data* the client renders inside a fixed safe component set —
  is adopted on paper (ADR-070426-3a1f, SPEC-277) with zero implementation.
  Leaf question: at equal task completion, do data-driven surfaces beat
  generated-code artifacts on error interception (hostile-component refusal
  before render vs sanitize-after) and interaction cost, without a client
  surface state that outlives its server-side `A2uiSurface` record?
  Baseline: *not shipped as a product flow*. `POST /v1/design/projects` only
  prepares and persists a prompt stack (no LLM, no renderer), and
  `/projects/{id}/render` returns 501 until the canonical Canvas rendering
  seam exists (`routes/design.py`). The generate-then-sanitize primitives
  exist in the library (`maistro-design` code outputs; `visualArtifactRenderer`/
  `deckSanitizer`) and sanitize the inline fixed-page artifact path, so a
  comparing leaf must first stand the generate-then-sanitize pipeline up as
  its declared baseline — or compare against the inline-artifact path that
  does ship today.
- **B. Mixed-initiative planning and editing — exists.** The human is a *node
  kind* in the canonical DAG (`human.*` pauses are checkpointed, durable, and
  resumable like any other node), and humans edit graphs pre-execution in
  DagBuilder. Initiative mixing is therefore already server-authoritative by
  construction. Leaf question: when does *asking* (`human.ask_question`
  mid-Graph) beat *deciding then explaining* on comprehension and recovery,
  at matched task completion? Baseline: the fully autonomous alternative —
  no human node, or the durable deadline paths where an unanswered pause is
  settled terminally: `settle_hitl_record` transitions the paused NodeRun and
  the entire Run directly to `RunStatus.TIMED_OUT` and records a
  `hitl_settlements` outcome — no node output and no downstream verdict
  branch (`human.approve_draft`, `human.review_and_edit`;
  `human.ask_question`'s timeout contract for the question form).
- **C. Progressive disclosure of reasoning/evidence — partial.** The record
  chain exists (NodeRun → Attempts with summaries, append-only `RunEvalScore`
  bound to Goal/Rubric revisions), and the runs API exposes one drill-down
  level (`/runs/{run_id}/node-runs`). There is no depth-tiered UI. Leaf
  question: does attempt-level evidence drill-down improve recovery from
  mistaken Agent actions (time-to-correct-cause-identification) without
  raising interaction cost for users who never expand it? Baseline: the
  status-only run list.
- **D. Approval / fence interaction patterns — exists.** Verdicts via
  answers (`human.approve_draft`: approved/rejected/modified — expiry never
  produces the Literal's `timed_out` verdict; it settles terminally at the
  store), structured
  redlines (`human.review_and_edit`), durable deadlines with `POST /expire`,
  and the same doctrine in governance: promotion fences read `human:<id>`
  author provenance and fail closed on self-approval
  (`maistro.governance.promotion`). Leaf question: does batch approval of
  multiple pending pauses raise mistaken-approval rate (error interception)
  relative to per-pause settlement, at what supervision-burden saving?
  Baseline: today's one-pause-one-answer door.
- **E. Live Graph/Run visualization — partial.** Push already exists at the
  run level: `DagRuns.tsx` opens an `EventSource` on
  `/v1/dag-runs/{run_id}/events` (replay + resync, scoping checked before
  subscription, `routes/dag_runs.py`); what polls is the run *list* (10 s).
  Nothing may be built as a second event
  authority — a run-stream leaf must consume the canonical Event envelope
  store (#61) as a projection. Leaf question: does goal/run-list-level push
  (projected from the
  canonical event log) reduce time-to-notice of stalls/failures (supervision
  burden) versus the 10 s list poll, at what server cost? Baseline: the
  shipped split — live SSE for the selected run, 10 s polling for the list —
  on identical Runs.
- **F. Interruption, redirect, and resume UX — exists (mechanism), absent
  (UX).** Cancel with cause (#230), parked-run resume without repeating
  effects (SPEC-082926-a44e), HITL answer/cancel/expire, and time-travel
  state epochs are shipped and tested. What does not exist is a *redirect*
  interaction — edit future state mid-Run and resume from an epoch. Leaf
  question: does mid-Run redirect beat cancel-and-replan on recovery cost
  (wall-clock and wasted Attempts) and task completion? Baseline: cancel +
  fresh Run on the same Goal.
- **G. Confidence/uncertainty presentation — absent at the human surface.**
  Internal predictors exist (RLPHD's point-estimate approval probability,
  request-analysis confidence), but nothing exposes uncertainty to a user,
  and the internal M8-E uncertainty/calibration leaf owns the measurement
  side. Any presentation leaf must consume calibrated, recorded confidence —
  not re-derive it client-side — or it violates the projection rule.
  Leaf question: does presenting calibrated uncertainty on approval requests
  change interception quality (reject/modify rate on would-be mistakes)
  without habituation (approval rate drifting back)?
- **H. Collaborative artifact editing with Agents — partial.** The
  server-side model of co-editing already exists and is good:
  `human.review_and_edit` carries field-level edits (dotted path, old/new,
  note) as *structured data* the Run records. Caveat: this holds for the
  structured redline path, not for the fixed-page editor, whose edited
  markup persists only in browser localStorage — after a reload the browser
  copy is the only source for that artifact (see the projection-rule
  section). A co-editing leaf must first make the fixed-page artifact
  durable server-side, or scope its claim to the structured redline path.
  No multi-user
  presence/OT/CRDT layer exists anywhere in the tree. Leaf question: do
  structured redlines outperform free-form replacement on comprehension of
  *what changed* and on recovery when an edit was itself mistaken, at equal
  interaction cost? Baseline: flat replacement blob
  (`human.approve_draft`'s modify verdict).
- **I. Notification/attention policies for long-running Goals — partial.**
  Attention is a deterministic read-time projection (#1049) with a 24 h
  deadline horizon; only `time_sensitive` and `queued` have producers today;
  the `severity`/`blocking`/`follow_up`/`proactive` classes are named but
  producer-less by design. Push exists (`Notification`/ntfy) but is not
  policy-wired to Runs. Leaf questions: which horizon and class ladder
  minimizes time-to-settle on time-sensitive pauses without inflating
  notifications per settled item (interaction cost)? Evidence is fully
  canonical: pause deadlines, settle timestamps, `hitl_settlements` outcomes
  with terminal `RunStatus.TIMED_OUT` transitions are all persisted.

## Measurement contract

Leaves report all six epic metrics, and each names its canonical source up
front: task completion → terminal `RunStatus` + append-only `RunEvalScore`;
supervision burden → human-pause count and time-to-settle from durable Run
records; error interception → rejected/modified answer-verdict counts,
`hitl_settlements` timed-out/cancelled outcomes, and promotion refusals
against realized mistakes; interaction cost → settlement
actions per pause and per completed Run (audit-log rows, HITL door calls).
Recovery from mistaken Agent actions is *not* a `CancellationCause`
comparison: `REQUESTED` marks a user-requested stop with no retry and
`RECOVERED` marks crash reconciliation opening a fresh Attempt
(`maistro.runs.model`) — neither says whether the *work* was redone after a
mistake. A leaf measuring recovery must define both persisted endpoints in
itself — e.g. from mistake evidence (terminal NodeRun status +
`RunEvalScore`) to corrective settlement (edited/rejected verdict on a later
pause, a fresh Run on the same Goal, or epoch appends after redirect) — or
drop the claim.
Comprehension has no canonical store today; a leaf that claims it must
define the instrument (a scored rubric over recorded Runs, evaluated by
humans under a fixed protocol) in the leaf itself, or drop the claim. A
metric with no named source is not reportable.

## Reproducible artifacts

Every measurement above reads records that already persist: durable Run
records with pause metadata, deadlines, and `hitl_settlements`
(`graph_state.metadata`), append-only eval scores, audit-log rows from the
HITL door, attention read projections, and `CancellationCause` on Attempts.
No experiment this note reports, so no new artifact is added; per-leaf
procedures must reuse these stores rather than side logs, or they are not
M8-J leaves. The durable stores do not record UI-only observations — which
UI treatment a user was assigned, whether they expanded evidence, or when
they noticed an update — so a leaf whose comparison needs those must declare
the instrument (for example, treatment assignment and client events
persisted to an auditable sink) up front in the leaf, with canonical stores
still the only lifecycle authority, or drop the claim.

## Record

No interaction pattern has been measured against a canonical MAIstro seam
under the epic's six metrics with a real human/agent corpus; what exists —
the `human.*` node family, the HITL door, attention projection, runs API,
sanitizing renderers — is prior substrate that defines the baselines. A2UI
remains unimplemented as product (ADR-070426-3a1f and SPEC-277 are Proposed).
This change adds no product code, no flag, and no client surface.

One deterministic instrument now exists (slice 5, issue #2998,
`m8j-generative-ui-a2ui-prototype-comparison`): the comparison leaf in
`packages/maistro-core/tests/interactions/test_m8j_a2ui_prototype_comparison_research.py`
stands the generate-then-sanitize baseline up as a measurable flow (a Python
model of the shipped #768 `sanitizeVisualArtifactMarkup` contract, cited in
the leaf) and prototypes the data-driven flow per SPEC-277's design, riding
the shipped `maistro.extensions.ui` governed-action machinery. Measured on
its deterministic workload (machinery validation, not real-agent evidence):
all 7 hostile cases are refused before render on the data path with nothing
persisted or rendered; the code path catches script tags, event handlers,
dangerous URL schemes, and hostile CSS only after generation into the
artifact tree, and lets `eval(...)` text through (inert in the HTML sink,
live under a compiled TSX sink) — the sink-scope asymmetry the leaf records;
interaction cost at matched task completion: 3 client→server messages and
one patch on the data path vs 5 messages and two full markup deliveries on
the code path. These numbers evidence the instrument, not a direction
outcome; comprehension, supervision burden, and recovery remain unmeasured
(no human corpus).

## Direction dispositions

Every candidate direction A–I above carries exactly one terminal disposition.
No direction has a measured real-corpus experiment, so none graduates, none
is rejected, and none is INCUBATE (INCUBATE would imply a kept product
prototype with measured advantage; the one existing prototype — direction
A's comparison leaf — is an evidence-only test instrument, not product and
not advantaged); the shipped interaction machinery is real and tested, so
each is dispositioned WATCH with the next required evidence named.

| Direction (leaf of #909) | Seam it must ride | Disposition |
|---|---|---|
| A. Generative / A2UI interfaces | A2UI declarative messages over a trust-reviewed component catalog vs the generate-then-sanitize artifact path (`maistro-design` outputs, `visualArtifactRenderer`/`deckSanitizer`; `routes/design.py` render returns 501) | **WATCH** — the comparing leaf (#2998) has stood the generate-then-sanitize baseline up as a deterministic instrument and prototyped the data-path posture (refuse-before-render, server-side surface records, governed action re-entry), measuring the sink-scope asymmetry (`eval` text passes the HTML sink) and the interaction-cost proxy (3 messages + patch vs 5 messages + two full deliveries at matched completion); A2UI still has zero product implementation (ADR-070426-3a1f and SPEC-277 remain Proposed) and no human-corpus measurement exists. Trigger for reassessment: SPEC-277 implementation landing, or a real-corpus run of the leaf instrument |
| B. Mixed-initiative planning and editing | `human.*` node family (durable pauses) + DagBuilder pre-execution editing | **WATCH** — initiative mixing is already server-authoritative by construction; when asking beats deciding-then-explaining on comprehension and recovery at matched task completion is unmeasured |
| C. Progressive disclosure of reasoning/evidence | NodeRun → Attempts record chain + `/runs/{run_id}/node-runs` drill-down | **WATCH** — one drill-down level ships; attempt-level drill-down's effect on recovery from mistaken actions without raising interaction cost for users who never expand it is unmeasured |
| D. Approval / fence interaction patterns | answers door + structured redlines + durable deadlines + promotion fences (`maistro.governance.promotion`) | **WATCH** — approval machinery ships; whether batch approval raises mistaken-approval rate relative to per-pause settlement, and at what supervision-burden saving, is unmeasured |
| E. Live Graph/Run visualization | `EventSource` on `/v1/dag-runs/{run_id}/events` (run level) vs 10 s list poll; must project the canonical event store (#61) | **WATCH** — run-level push ships; goal/run-list-level push projected from the canonical event log, its time-to-notice gain and server cost, are unmeasured |
| F. Interruption, redirect, and resume UX | cancel with cause + parked-run resume + time-travel epochs (shipped); mid-Run redirect (absent) | **WATCH** — the mechanism exists and is tested; whether mid-Run redirect beats cancel-and-replan on recovery cost and task completion is unmeasured |
| G. Confidence/uncertainty presentation | recorded, calibrated confidence owned by the M8-E uncertainty family (#904) | **WATCH** — nothing exposes uncertainty to a user today and no presentation leaf may re-derive it client-side (projection rule); its effect on interception quality and approval-rate habituation is unmeasured |
| H. Collaborative artifact editing with Agents | structured redlines (`human.review_and_edit`) vs flat replacement (`human.approve_draft` modify); fixed-page editor durability caveat | **WATCH** — the structured path ships; whether redlines outperform free-form replacement on comprehension of what changed and on mistaken-edit recovery at equal interaction cost is unmeasured, and the fixed-page artifact must first become durable server-side or the leaf scopes to the redline path |
| I. Notification/attention policies for long-running Goals | attention read projection (#1049) + `Notification`/ntfy push (not policy-wired to Runs) | **WATCH** — the projection ships with producer-less classes by design; which horizon and class ladder minimizes time-to-settle without inflating notifications per settled item is unmeasured |

WATCH, not REJECT: the durable stores and interaction machinery are real and
tested, so a leaf can be evidenced without new product scaffolding. WATCH,
not INCUBATE: the only prototype kept is direction A's evidence-only test
instrument, nothing has been measured on real users or agents, and nothing
outperformed anything yet. The likely first leaves are D and E, because their
instrumentation (verdict counts, event-log projection) already ships and only
the measurement over real Runs is missing.

## Disposition

WATCH at epic level, with every candidate direction A–I carrying its own
documented WATCH disposition in the table above. Any GRADUATE result routes
product changes to Design Studio/product/HITL owners and ADR acceptance per
the epic's exit contract; it can never authorize a client-side execution
authority, because the projection rule is the thing being tested *and* the
boundary the result
must respect.
