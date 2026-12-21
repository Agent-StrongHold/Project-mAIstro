# The Persistent Agent — Architecture

Status: Draft · 2026-12-20 · Owner: maistro-core / maistro-server / maistro-workshop

The persistent agent is the resident intelligence of a Maistro workspace. It is
**not** a graph and not part of the graph runtime. It lives **above** graphs: it
owns the loop that turns conversation into goals, goals into tasks, tasks into
graphs, and graph outcomes back into goal progress — and it can do anything the
user could do through the Workshop UI, on request.

---

## 1. The loop

```
conversation ──interpret──▶ goals
                 │
                 ├──plan───▶ todo tasks
                 │
                 ├──author─▶ graphs (versioned, data)
                 │
                 ├──execute▶ graph runs (durable runtime)
                 │
                 ├──monitor▶ goal status / task outcomes
                 │
                 └──iterate▶ improved graph versions ──▶ re-execute ──▶ ...
```

Five duties, in priority order:

1. **Interpret** — read user conversations; extract, refine, create, and retire
   goals. Conversation is an input channel, never authority: goals the agent
   creates are attributed to the user and visible/editable in the UI.
2. **Plan** — decompose goals into todo tasks; keep the plan current as reality
   changes. Tasks are first-class entities the user can see and reorder.
3. **Author** — when a goal needs automation, design a graph intended to
   accomplish it. Graphs are **data**: a new idea is a new version, never a
   mutation of a live definition.
4. **Execute & monitor** — run graphs through the durable runtime; watch run
   outcomes and task status; update goal state; decide the next action
   (another run, a new task, a user question, or nothing).
5. **Iterate** — treat each run as evidence. Diagnose underperformance (bad
   node, wrong structure, weak model choice, missing context), propose a
   revised graph version, re-execute, compare, keep the winner. Plateau or a
   consequential change ⇒ escalate to the user.

## 2. Entities

| Entity | Home | Notes |
|---|---|---|
| `AgentSession` | maistro-core (new) | The durable persistent-agent instance, one per user per workspace. Identity = canonical `User` (`users/model.py`). Owns loop state. |
| `Goal` / `GoalRevision` | `goals/model.py:96-141` | Exists. Agent creates revisions via `GoalStore` (`goals/store.py:53`); transitions recorded (`GoalTransitionRecord:181`). |
| Todo task | `tasks/models.py:30-93` | Exists (`TaskCreate`/`TaskQueue`). The agent's decomposition unit. |
| `Graph` / `GraphTemplate` | `graph/definitions.py:363/529` | Exists. Content-hash identity; versioning = new snapshot. |
| Graph `Proposal` | `graph/proposals.py:161` | Exists. The agent's graph changes ride the proposal pipeline — including **self-improvement proposals**; nothing self-applies. |
| `GraphRun` / `DurableRunStore` | `graph/run.py:140`, `graph/durable_runs/protocol.py:25` | Exists. Durable, resumable, HITL-aware. |
| Decision heads | `decisions/types.py`, `linear_ts.py:23` | Exist. Run feedback (user corrections, picks, silent approvals) trains per-user preferences the agent consults when authoring/iterating. |

New entities required (smallest set):

- **`AgentSession`** — user_id, workspace_id, loop state (current focus,
  pending decisions), config. Store follows the `UserStore` twin pattern
  (Protocol + InMemory reference + PG/SQLite twins + one conformance suite).
- **`AgentAction`** — an audit record of everything the agent did on the
  user's behalf: what, why (which goal/task prompted it), which capability,
  outcome. Append-only; the UI's "what has the agent been doing" view reads it.
- **`AgentRunLedger`** entry per graph iteration: baseline version, candidate
  version, evaluation, verdict (promoted / discarded / escalated).

## 3. Capability surface = the UI surface

Anything the Workshop UI can do, the agent can do — **through the same
operations the UI calls**, never a parallel privileged API:

- Change settings (`User.settings`, `users/pg_store.py:213`), rearrange UI
  layout (workshop layout persistence), manage goals, tasks, workspaces — all
  ride the existing server routers (`main.py:1112-1174`).
- The agent acts **as the user**: their canonical principal (identity
  resolution per `api/auth.py` — every principal resolves to a real
  `maistro.users` row, fail-closed), their roles, their workspace scoping.
  Actions are attributed to the user and audited in `AgentAction`.
- **Confirmation policy mirrors the UI's**: if a manual click would confirm,
  the agent asks first (deletion, sharing, external effects, consequential
  graph edits). Trivially reversible actions just happen. The rule is one
  sentence: *the agent never does anything the UI would not have let the user
  do without the same question.*

## 4. Graph iteration mechanics

- Authoring and iteration both produce **proposals** (`ProposalStore`), so the
  review/approval pipeline is shared between the agent and the user.
- Iteration compares versions by evaluation on the goal's own success criteria,
  not a global benchmark; `maistro-evolve` (Elo tournament, fitness) and
  `maistro-rsi` (promotion gates, approval store) supply the primitives the
  agent orchestrates — the agent decides *when* and *what*, the machinery
  decides *whether a candidate is actually better*.
- A promoted graph version is itself an `AgentRunLedger` entry; a user can
  always diff and roll back.

## 5. Server surface

- New: an RPC-over-WebSocket channel (replacing the task-stream-only framing
  of `api/ws.py:52-82,172`) carrying conversation turns, agent decisions,
  confirmation requests, and UI-action operations. The Workshop talks to the
  server over this channel; no REST layer between frontend and agent.
- Everything else already exists or is additive: goals API
  (`api/goals.py`), tasks API, session auth, durable event log
  (`events/durable_log.py:69`) for cross-service evidence.

## 6. Non-goals

- The agent is not a superuser: it never escapes the acting user's rights.
- Graph edits are never hardcoded: all improvement is data + proposals.
- No cross-user sharing of agent memory by default; decision heads are
  keyed per user (`User.id`).

## 7. Build order

1. `AgentSession` + `AgentAction` entities & stores (core) — twin-pattern
   stores with a conformance suite.
2. Loop skeleton: interpret → plan against `GoalStore`/`TaskQueue`; monitor
   loop over `DurableRunStore.list_by_status` + task outcomes.
3. Authoring path: graph → proposal → durable run, wired to HITL approval
   nodes for escalations.
4. Iteration path: run-evidence → proposal → ledgered compare/promote,
   delegating evaluation to evolve/RSI primitives.
5. RPC-over-WS channel + server wiring (capability surface passthrough).
6. Workshop frontend from scratch: conversation surface + goal/todo/graph/
   approval/audit views reading the same entities.

---

## 8. Amendments (2026-12-21) — adopting the cutover critique

An architectural review (E1 design evidence, against revision a88a4a607a) found this
specification underspecified for a durable, autonomous, multi-tenant agentic environment,
and found the existing Workspace Cutover Plan carries stronger safeguards than this doc
bound in. All findings are adopted. The direction stands; the contracts below are now
normative.

### 8.1 Identity and lifecycle (CUT-01/02)

- **AgentSession is not the agent.** A persistent agent is a stable, durable identity with
  configuration; conversations, reconciliation state, execution leases, and delegated
  authority have independent lifecycles (years / minutes / seconds / expiry-bound). Reuse
  canonical entities wherever they exist; introduce no parallel state authority.
- **The agent is an event-driven durable reconciler**, not a poller: wake events, durable
  checkpoints, lease ownership with fencing tokens, deduplication, fair scheduling across
  concurrent conversations, cancellation, restart recovery, and backpressure are explicit
  contracts. Periodic sweeps are the recovery path, not the primary work source. Dozens of
  pods must never produce duplicate decisions or duplicate graph executions.

### 8.2 Authority (CUT-03/04)

- **Bounded delegation, not impersonation.** The agent holds a distinct attributable actor
  identity operating under bounded, revocable delegation from the user (capability scope,
  project scope, budget, expiration) — building on the #2882 delegable-principal work.
  Every authorized invocation records both the authority owner and the executing actor:
  "Blake did it" vs "Blake's agent did it" vs "a subordinate agent did it under delegated
  authority" must be distinguishable forever.
- **UI confirmation parity is the floor, not the policy.** Autonomy adds cumulative-impact
  policy: frequency, budget, reversibility, confidence, and delegated-scope checks. One
  deliberate UI action must not license an autonomous loop sending thousands of emails.

### 8.3 State ownership — authority matrix (CUT-05)

The persistent agent makes strategic decisions and submits commands; it never independently
settles lifecycle state owned by a canonical service.

| Resource | Authoritative owner |
|---|---|
| Goal lifecycle | Existing canonical goal service |
| Goal strategy | Persistent agent |
| Task lifecycle | Canonical task service |
| Graph definitions | Graph repository |
| Graph changes | Proposal pipeline |
| Run lifecycle | Durable execution runtime |
| External effects | Capability invocation runtime |
| Agent decisions | Durable agent decision state |
| Learning promotion | Governed evaluation and promotion pipeline |
| Workspace layout | Composition service |

### 8.4 Atomic decision→execution (CUT-07)

AgentAction records the **decision** and its causal link to canonical execution evidence —
never a competing record of whether an external effect occurred. Sequence: persist decision
+ stable command identity → authorize/admit through the canonical service → execute through
the canonical Run/Invocation lifecycle → record durable outcome + correlation ids →
reconcile the decision from authoritative evidence. Retries recover the same logical
operation; a crash between "email sent" and "audit written" must not duplicate the email.

### 8.5 Effect-safe iteration (CUT-06/12)

Graph iteration requires execution modes; re-executing a candidate is only legal for graphs
whose effects are pure:

| Mode | Behavior |
|---|---|
| Replay | reuse recorded observations/outputs |
| Simulation | substitute modeled external effects |
| Sandbox | isolated providers/resources |
| Shadow | observe real inputs, commit no external writes |
| Canary | bounded, governed production effects |
| Production | fully authorized execution |

Evolve and RSI consume the same effect-containment and evaluation contracts; no system
invents its own safety mechanism. Promotion is multi-objective (goal achievement, quality,
reliability, cost, latency, policy compliance, human-correction frequency, statistical
confidence, regression against prior successes) orchestrated through the governed
promotion pipeline — never a single fitness score.

### 8.6 Transport-independent operation contracts (CUT-08)

The authoritative abstraction is a typed operation contract (validation, authorization,
idempotency, versioning) with transport adapters (WS, HTTP, in-process, governed
interfaces). WebSocket is one adapter, and must define reconnection, event replay, cursor
persistence, ordering, backpressure, session expiry, dedup, and protocol compatibility.
Generated typed clients and schema enforcement carry over from the cutover plan. A
disconnected browser never interrupts autonomous work.

### 8.7 Workshop is a composition runtime (CUT-09)

Projects are the primary navigation surfaces; capabilities are composable modules, widgets,
and tools (per the accepted Project-first Workspace Composition ADR). The graph editor,
approvals, goals, audit, and memory are registered contributions — not a fixed collection
of subsystem pages. The runtime renders any project pattern without a dedicated page.

### 8.8 Learning, economics, migration (CUT-11/13/10)

- Learning is contextual (user × workspace × project × goal × task × capability ×
  execution conditions), provenance-backed, reversible, confidence-weighted. Learned
  preference is never permission. Silence is not satisfaction.
- The agent is economically rational: per-goal/project budgets, quota-aware model routing,
  expected-value-of-further-work, exploration vs exploitation, diminishing returns,
  spending limits — reusing existing routing/quota machinery.
- This is a cutover, not just a build: shrink-only retirement ledger, per-feature
  disposition (migrate/replace/retire/defer/retain-with-expiry), parity before deletion,
  and a final acceptance test running the supported system with Hive Conductor absent.

### 8.9 Revised build order

0. Reconcile architectural contracts (identity/delegation, authority matrix, operation
   schemas, retirement ledger) — before further slices.
1. Durable agent foundation (identity, event consumption, checkpoints, leases, recovery).
2. End-to-end walking skeleton (composition host → server → agent → Goal → Graph → Run →
   result).
3. Autonomous goal reconciliation (planning, tasks, budgets, monitoring, HITL).
4. Composable Workshop runtime (widget registry, module contributions, project patterns).
5. Adaptive intelligence (memory, contextual preferences, model selection).
6. Governed graph experimentation (replay/simulation/shadow/canary, Evolve, RSI,
   promotion).
7. Migration and retirement (data migration, parity, cutover, legacy deletion).
8. Independent certification (PG, multi-pod recovery, security, load, release evidence).

Acceptance criteria AC-01..AC-12 (kill-during-decision, multi-pod fencing, delegation
revocation mid-run, reconnect-without-resubmit, UI/agent/API authorization equivalence,
external-write graphs evaluated without repeating effects, version rollback with pinned
runs, budget exhaustion suspension, pattern import without new pages, learning isolation,
migration with active runs/pending approvals, Hive-Conductor-absent launch) are the
certification gate. Skipped tests do not satisfy acceptance.

### 8.10 Disposition of already-built slices

- Slice 1 (stores): kept; AgentSession's role narrows to conversation/loop state under the
  stable agent identity (CUT-01 follow-up).
- Slice 2 (loop): kept as the strategic seam; amendments required before server exposure —
  delegation-scoped authority replaces direct user-principal inheritance; observe path
  already respects the authority matrix (wake-only); decision→execution atomicity is a
  required amendment.
- Slices 3+ proceed under the revised order; the authoring work in flight is compatible
  (proposal pipeline, HITL) and lands as part of the walking skeleton.
