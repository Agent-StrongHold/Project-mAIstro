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
