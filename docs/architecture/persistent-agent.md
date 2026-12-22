# The Persistent Agent — Normative Specification

**Status:** Normative (consolidated, fourth revision) · 2026-12-21 · Owner: maistro-core / maistro-server / maistro-workshop
**Supersedes:** all earlier revisions of this document (git history is the record of what was
replaced; see §0.7). **Evidence:** `docs/architecture/reviews/2026-12-21-persistent-agent-consolidated-recommendations.md`
and `docs/architecture/reviews/2026-12-21-persistent-agent-ownership-review.md` (historical
evidence, including the binding adopter's notes; where this document and those files
disagree, this document wins).

The persistent agent is the resident intelligence of a Maistro workspace. It is not a graph,
not part of the graph runtime, not a chatbot, a workflow scheduler or an individual model. It
is a durable, goal-directed intelligence that learns from its user, operates across isolated
project contexts, delegates execution to governed capabilities, and improves through
accumulated experience. It lives above graphs: it owns the loop that turns conversation into
goals, goals into tasks, tasks into graphs, and graph outcomes back into goal progress — and
it can do anything the user could do through the Workshop UI, on request, under bounded and
revocable authority.

---

## 0. Status and ratification ledger

### 0.1 What is normative now

Everything in §1–§18 is normative except the items whose status is recorded as Provisional
(§0.4) or Deferred (§0.5). Requirements use RFC 2119
language: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**. Every MUST traces to at
least one acceptance criterion in §16; every acceptance criterion traces to exactly one owning
section. Each requirement is stated exactly once in this document; other passages reference it
rather than restating it.

v1 is the cutover path (M1–M3) and covers single-member projects only; shared projects are
post-v1 (§13), and nothing in v1 may preclude them.

### 0.2 Decision-status machine (CUT-44)

Every decision in this specification carries exactly one status:

| Status | Meaning |
|---|---|
| Proposed | Under consideration |
| Provisional | Explicitly authorized temporary implementation default |
| Accepted | Normative architectural decision |
| Superseded | Replaced by a subsequent decision |
| Deferred | Not required for the current milestone |

An engineering agent MUST NOT interpret a Provisional decision as permanent architectural
authority. Every Provisional decision carries an accountable owner, a rationale, and
conditions for ratification or replacement (§0.4).

### 0.3 Accepted decisions (owner, 2026-12-21)

- **The ownership model.** Users and teams own agents; agents own memories; projects scope
  cognition and execution; sessions scope interactions; workers provide compute; delegation
  provides authority; canonical services govern execution (§1, §3, §4).
- **Shared projects.** One agent per project; shared projects are post-v1; nothing in v1 may
  preclude them (§13).
- **ADR ratification.** All bound ADRs are `Accepted` as of 2026-12-21: the project owner
  ratified every ADR this specification binds to when adopting this work (recorded in each
  ADR's front matter; the nine formerly Proposed are d5af, 1c9d, b7f4, b398, e6f9, b118,
  3807, 120226-b0d9, e4bb). The delegation hardening (§10.3) is the one bound decision
  ADR-121426-c8e1 (Accepted 2026-12-21; file lands with PR #3244, tracked as #3242).

### 0.4 Provisional decisions

Explicitly authorized temporary implementation defaults. Owner for every entry:
`@BlakeMatthews-dev`.

| Decision | Working default (rationale) | Ratification conditions |
|---|---|---|
| Global memory promotion | Local by default; governed promotion (silent promotion is the failure mode) | Owner ratifies §6.3's gate or names an alternative eligibility rule |
| Team-global memory | Same conceptual architecture as personal-global memory (uniformity; team knowledge compounds across the team's projects) | Confirmed when team agents are designed (post-v1) |
| Hierarchical learning | System → agent → project; additional levels as evidence density justifies (sparse heads are noisy) | Owner ratifies §11.3's hierarchy; evidence-density review at M4 |
| Cross-project sharing | Explicit, scoped and audited (never implicit) | Owner ratifies §6.5 or prohibits sharing pending a new record |
| Cross-agent sharing | Explicit, scoped and audited (never implicit) | Owner ratifies §13's collaboration contract |
| Project ownership transfers | Governed migration, never implicit | Owner ratifies §13's transition table |
| Communication channels | Workshop first; additional adapters later | Owner ratifies §12.3's adapter sequencing |
| Team collaboration | Post-v1 (team-ownership compatibility is designed into v1 schemas; full functionality is not) | Confirmed or re-scoped when team agents are designed |
| Milestone placement | M1–M5, v2, later research as listed in §15.2 | Owner locks §15.2; a change re-sequences implementation only, never contracts |
| OR-B: the shared-project agent's owner type | Team-owned — team-global memory spans the team's projects (recommended: uniform with personal agents; knowledge compounds) — versus project-owned (knowledge confined per project) | Owner confirms which; `owner.type` is `user \| team` now and extensible (`project` later), so either remains representable without schema change |

### 0.5 Deferred

- Team functionality — team agents, membership, collaborative projects (post-v1, §13).
- Additional communication-channel adapters beyond Workshop (post-cutover, §12.3).

### 0.6 Review closure checklist (ownership-model review, §8)

| Checklist item | Status |
|---|---|
| CUT-41 through CUT-50 reconciled into one normative specification | Done (this revision) |
| Agent ownership and memory ownership represented consistently | Done (this revision) |
| Personal and team ownership compatible at the schema level | Done as contract (§3.1); implementation is W1 |
| Project isolation enforced at persistence boundaries | Open — defects in §4.6; W1 |
| Cutover criteria aligned with milestone dependencies | Done (this revision; §16 re-tiered) |
| Every requirement mapped to an accountable implementation owner | Done (this revision; §16 traceability columns) |
| Existing implementation gaps reconciled against GitHub issues | Open — defects mapped to W1 lanes in §4.6; per-defect issues tracked there |
| Adversarial memory isolation tests implemented | Open — W1 |
| Canonical invocation and recovery behavior independently verified | Open — the #3230 gate, revision-bound evidence |
| Workshop operates without Hive Conductor | Open — W4 |

### 0.7 What this document supersedes

- All earlier revisions of `docs/architecture/persistent-agent.md`, including the pre-consolidation
  reference, the layered exception structure that succeeded it, and the third revision's
  composite-key placeholder. The pre-consolidation text is recoverable from git history
  (`ffc24ca62e` reference; `6c8541e294` finding adoption; `522353a59d` consolidation;
  `2014a65cfb` shared-project decision; `2f3ef3ff0c` delegation-seam evidence). This document
  carries no layered exceptions: where an earlier revision was superseded, the superseded
  text is gone, not marked.
- `docs/architecture/reviews/2026-12-21-persistent-agent-consolidated-recommendations.md`
  and `docs/architecture/reviews/2026-12-21-persistent-agent-ownership-review.md` as sources
  of requirements. Both remain in-tree as historical evidence. Implementation agents resolve
  contradictions here, not against the evidence files; this document is the single normative
  answer.

---

## 1. Principles

Ten principles, each stated as a MUST. Each is expanded by the sections that own its
requirements.

| # | Principle (normative form) | Expanded in |
|---|---|---|
| P1 | There MUST be exactly one personal persistent agent per user — one user-owned `PersistentAgent`. | §3 |
| P2 | There MUST be exactly one agent per project. In v1 every project has exactly one member (its owner) and its ProjectAgent is that member's personal PersistentAgent manifested in the project — and only then does the owning agent's personal-global memory enter the project's effective scope. | §3, §4 |
| P3 | Intelligence MAY be shared as machinery, but project knowledge MUST be isolated: shared implementations, independently scoped cognitive state. | §4, §8 |
| P4 | Execution authority MUST be explicit, bounded and revocable. | §10.3 |
| P5 | Learning MUST be continuous without uncontrolled behavioral modification. | §5, §6, §8, §11 |
| P6 | There MUST be canonical execution and effect governance with no privileged exceptions — not for the agent, not for the UI, not for the runtime. | §10.1 |
| P7 | Persistence of identity and cognition MUST be independent of compute allocation. | §3, §12.6 |
| P8 | Proactivity MUST exist without unrestricted autonomy. | §9.4, §9.5 |
| P9 | Improvement of skills, graphs, decisions and models MUST be evidence-driven. | §6, §11 |
| P10 | User experiences MUST be project-first and composable. | §12.1 |

The ownership spine (owner decision 2026-12-21 — normative, §0.3):

| Ownership principle | Expanded in |
|---|---|
| Users and teams own agents | §3 |
| Agents own memories | §4 |
| Projects scope cognition and execution | §4, §9, §12 |
| Sessions scope interactions | §3.2 |
| Workers provide compute | §3.1 |
| Delegation provides authority | §10.3 |
| Canonical services govern execution | §10 |

Corollaries carried forward as standing prohibitions:

- The agent MUST NOT be a superuser: it never escapes the acting principal's rights (§10.3).
- Graph edits MUST NOT be hardcoded: all improvement is data plus proposals (§11.2, §11.6).
- Memory belongs to agents (§4.3); cross-user and cross-agent disclosure is an explicit,
  scoped, audited operation (§6.5, §13). Decision heads are keyed by owning agent and scope
  (§11.3).

Satisfies: the principles are the umbrella for every acceptance criterion in §16; the mapping
runs through the sections named in the table.

---

## 2. The three responsibilities and the loop

### 2.1 The loop

The persistent agent owns one loop:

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

1. **Interpret** — read user conversations; extract, refine, create and retire goals.
   Conversation is an input channel, never authority: goals the agent creates are attributed
   to the user and are visible and editable in the UI.
2. **Plan** — decompose goals into todo tasks; keep the plan current as reality changes. Tasks
   are first-class entities the user can see and reorder.
3. **Author** — when a goal needs automation, design a graph intended to accomplish it. Graphs
   are data: a new idea is a new version, never a mutation of a live definition.
4. **Execute and monitor** — run graphs through the durable runtime; watch run outcomes and
   task status; update goal state; decide the next action (another run, a new task, a user
   question, or nothing).
5. **Iterate** — treat each run as evidence. Diagnose underperformance (bad node, wrong
   structure, weak model choice, missing context), propose a revised graph version, re-execute,
   compare, keep the winner. Plateau or a consequential change escalates to the user.

The loop is the *executive* responsibility's operating rhythm (§2.2). Its contracts are owned
by §9 (interpretation and reconciliation), §10 (execution and authority) and §11 (iteration).

### 2.2 Three responsibilities — logical boundaries, not packages

| Responsibility | Purpose | Owning sections |
|---|---|---|
| Cognitive architecture | Understand, remember, learn and reason | §4, §5, §7, §8, §11.2, §11.3 |
| Executive architecture | Prioritize, reconcile, plan and delegate | §2.1, §6, §9, §10.5, §12.5 |
| Execution architecture | Perform durable, authorized and verifiable work | §10, §11.4, §11.5, §11.6, §12.4, §14 |

These are logical architectural boundaries. They are not a mandate for new packages or
services; each boundary lands on the canonical entities and seams that already exist (§2.3).

### 2.3 Entity stance — reuse before invention

| Entity | Status | Home |
|---|---|---|
| `Goal` / `GoalRevision` / `GoalTransitionRecord` | Exists | `maistro/goals/` (`GoalStore` with compare-and-set revisions; `ScopedGoalStore` authorized seam) |
| `Task` (todo task) | Exists | `maistro/tasks/` (`TaskQueue`) |
| `Graph` / `GraphTemplate` / graph `Proposal` | Exists | `maistro/graph/` (content-hash identity; proposals pipeline; `promote_audited` activation) |
| `Run` / `NodeRun` / `Attempt` | Exists | canonical execution spine; `RunStore` (`maistro/runs/store.py`, with the delegated-identity `authorization` seam) |
| `User` | Exists | `maistro/users/` (canonical human principal) |
| `AgentSession` / `AgentAction` / `AgentRunLedgerEntry` | Exists | `maistro/agent_session/` (store twins + one conformance suite) |
| Linear-TS decision heads | Exists | `maistro/decisions/` (per-user, per-`DecisionFamily` posterior heads; refit cadence) |
| Goal reconciliation | Exists | `maistro/goals/reconciliation/` (`GoalReconciler` wake path; run outcomes never transition goals) |
| `PersistentAgent` | **New** | the durable intelligence identity — `{id, org_id, owner{type: user\|team, id}, configuration_ref}`; PersonalAgent (user-owned) and TeamAgent (team-owned) are owner-type specializations of one architecture; follows the `UserStore` twin pattern (Protocol + in-memory reference + PG/SQLite twins + one conformance suite) |
| `ProjectAgent` | **New** | contextual manifestation — `agent_id + project_id` with a durable instance identifier that never establishes independent ownership; v1: the single member's personal PersistentAgent manifested in the project; reuses `canonical_project_memberships` + project tables (facts in §3.1) |
| Execution Lease (agent reconciliation ownership) | **New lease kind** | follows the canonical lease-and-fencing discipline already decided for Attempt execution |
| Resource Reservation | **New** | canonical resource authority (§10.6); follows the same twin-store discipline |
| Delegation | Merged to `develop` (unsigned) | `WorkshopAgentGrant` — workspace-scoped, unsigned, revocable at admission and resume (PR #2900); the signed capability chain is the W1 hardening (#3242, ADR-121426-c8e1, Accepted 2026-12-21, lands with PR #3244) |

A new entity is justified only when no canonical entity can express the semantics (the same
test note E applies to responsibilities, §9.2). Nothing in this specification authorizes a
competing scheduler, execution authority, goal store, event authority, or authorization path.

---

## 3. Identity and lifecycle

### 3.1 Identity concepts

AgentSession is not the agent. A persistent agent is a stable, durable identity with
configuration; conversations, reconciliation state, execution leases and delegated authority
have independent lifecycles. The identity concepts:

| Concept | Responsibility | Lifetime | Realization |
|---|---|---|---|
| User | Identity and ownership | Account lifetime | canonical `User` (`maistro/users/`) |
| PersistentAgent | Durable intelligence identity; exactly one authoritative owner | Owner lifetime | **Landed** (PR #3249, migration 083): `maistro/agents/persistent/` — model, `PersistentAgentStore` Protocol, in-memory / SQLite / PG twins, one conformance suite; `ensure_personal_agent(user_id)` is idempotent (restart never mints an identity), one personal agent per user by unique index, `team` owner fails closed (`TeamOwnerUnavailable`) until a Team store exists, unknown / non-active owner fails closed, status `active → paused ⇄ hibernating → disabled` with legal transitions only. **Not** `maistro/agents/` — that is the graph-node agent runtime (strategies, factory, wiring; #2312), which the persistent agent *uses* |
| TeamAgent | Team-owned specialization of one architecture (post-v1) | Team lifetime | same `PersistentAgent` store; `owner.type = team` |
| ProjectAgent | Contextual manifestation of the owning agent in one project: scoped memory, goals, skills and authority | Project lifetime | `agent_id + project_id` with a durable instance identifier — never an independent owner; reuses `canonical_project_memberships` |
| Agent Session | Interaction context: conversation and loop state | Conversation lifetime | `AgentSession` (`maistro/agent_session/`) |
| Cognitive State | Beliefs, memories and learned behavior | Durable | existing memory machinery (§5); no new store family by default |
| Execution Lease | Exclusive reconciliation ownership | Seconds or minutes | new lease kind under the canonical lease-and-fencing discipline |
| Delegation | Bounded execution authority | Revocable today at admission and resume; expiry-bound once W1 lands | `WorkshopAgentGrant` (merged via PR #2900: unsigned, workspace-scoped); signed chain = W1 (#3242), ADR-121426-c8e1, Accepted 2026-12-21, lands with PR #3244 |
| Agent Worker | Temporary compute | Execution lifetime | no durable identity; never a state owner |

`PersistentAgent` is the durable intelligence identity: `{id, org_id, owner{type:
user\|team, id}, configuration_ref}`. The ownership reference MUST be validated against a
canonical `User` (a Team when team functionality exists; v1 has only user owners, and the
schema is team-compatible). PersonalAgent and TeamAgent are owner-type specializations of
one architecture, not two. In v1 every project has exactly one member (its owner) and its
ProjectAgent is that member's personal PersistentAgent manifested in the project. A
ProjectAgent manifestation may carry its own durable instance identifier, but that
identifier never establishes independent ownership of the underlying intelligence.
Non-preclusion rules for the post-v1 shared-project model (§13):

- Project-scoped memory, goals, skills and authority MUST be keyed by project, never by
  (user, project).
- Project↔User MUST be modeled as membership (v1 cardinality exactly one: the owner), not a
  bare owner column. Current state: Workspace conforms — `WorkspaceMembership(workspace_id,
  user_id, role ∈ owner/contributor/member)` (`workspaces/model.py:33-37,64`), table
  `canonical_workspace_memberships` with PK `(workspace_id, user_id)` and a partial owner
  index `WHERE role='owner'` (`alembic/versions/019_canonical_workspaces.py:65,72,91`,
  repo-root). Project carries both: a bare `owner_user_id` payload field
  (`projects/types.py:126`) and `canonical_project_memberships` — one row per
  `(project_id, principal_id)` since migration 033
  (`alembic/versions/012_canonical_execution_spine.py:47,70-83`;
  `033_project_membership_unique_per_principal.py`). v1 single-member needs no migration:
  one `role='owner'` row; "exactly one" is an app invariant or a partial unique index
  mirroring `019:91`. W1 item: make the owner-membership row the source of truth;
  `owner_user_id` derived.
- Every inbound interaction with a ProjectAgent MUST carry an authenticated principal,
  membership and delegation — never assume the principal is human or the owner. Post-v1,
  members' personal agents interact with a shared ProjectAgent as counterparties through
  this same principal-based channel.

Specialized subordinate agents MAY have independent roles, instructions and cognitive
profiles, and MUST NOT automatically inherit the personal agent's entire memory.

Satisfies: AC-26.

### 3.2 AgentSession, narrowed

The implemented `AgentSession` (`maistro/agent_session/`: model, store protocol, in-memory
reference, SQLite and PostgreSQL twins, one conformance suite) is the interaction context, not
the agent. It owns loop state (current focus, pending decisions) and configuration for one
conversation with the durable agent. Its implemented lifecycle rules remain normative:
`CLOSED` is terminal and reachable only through `set_status`; actions and ledger entries are
append-only; every record hangs off a real session and the canonical `User`.

### 3.3 Required behaviors

- Restarting a server MUST NOT create a new agent identity.
- Opening a conversation MUST NOT create a new persistent agent.
- Changing models MUST NOT reset accumulated intelligence.
- Multiple sessions MUST be able to interact with the same durable agent.
- Project agents MUST be able to hibernate without losing cognitive continuity.
- A multi-member project's ProjectAgent MUST NOT hold any member's personal-global scope
  (§4.1, §13).
- Identity is durable state, not a process: an inactive ProjectAgent consumes minimal
  resources and resumes on an authorized event (§12.6).
- A PersistentAgent MUST have exactly one authoritative owner, validated against a
  canonical `User` (a Team when it exists; the schema is team-compatible).
- A ProjectAgent manifestation MUST NOT create a new independent memory owner (§4.3).
- Agent identity MUST be independent of sessions, workers and execution leases.
- Project-level suspension MUST NOT suspend unrelated projects of the same agent.
- Project-specific configuration MUST NOT silently modify the owning agent's global
  configuration.

Satisfies: AC-15, AC-25, AC-36, AC-38, AC-50, AC-56, AC-57, AC-58, AC-59.

---

## 4. Memory scope and isolation

### 4.1 Scopes

Memory belongs to the persistent agent (§1 ownership spine). The agent's owner is a user or a
team; projects, sessions and global memory are contextual scopes, not memory owners. The
effective knowledge available to a ProjectAgent:

| Memory scope | Required ownership | Additional context |
|---|---|---|
| Personal global | User-owned agent | Global |
| Personal project | User-owned agent | Project ID |
| Team global | Team-owned agent (post-v1) | Global |
| Team project | Team-owned agent (post-v1) | Project ID |
| Session | Agent | Authorized parent scope and session |
| System | System namespace | Applicable policy |

```
M_effective = M_system ∪ M_global(owning agent) ∪ M_project ∪ M_session
```

Sibling project memory is not included; another agent's memory is never included. No scope
boundary is crossable by relevance, activation, or inference — only by the governed promotion
and sharing operations (§6). Movement between an agent's global scope and its project scopes
is governed promotion, never implicit.

In v1 every project has exactly one member (its owner) and its ProjectAgent is that member's
personal PersistentAgent manifested in the project — only then does the owning agent's
personal-global memory enter the project's effective scope. A team-owned ProjectAgent
(post-v1) holds no member's personal-global memory (§13).

### 4.2 Scope-first retrieval

Every retrieval MUST apply scope before ranking:

1. **Resolve the acting principal → ownership/membership → agent → scope** — the
   authenticated principal (user or agent) resolves to the owning PersistentAgent and its
   authorized scope (§10.3); the principal is never assumed to be human or the owner.
2. **Establish authorized memory scope** — exclude all unauthorized namespaces *before*
   retrieval.
3. **Retrieve and activate** — semantic search, temporal retrieval and activation-graph
   traversal (§7.2).
4. **Rank and assemble** — select relevant authorized memories within the context budget.
5. **Reason and execute** — operate using the resulting scoped context.
6. **Persist learning** — write new evidence into its appropriate originating owner and scope.

Semantic relevance MUST NOT expand memory access (§4.1 is a hard pre-filter, consistent with
note F's rule that hard constraints pre-filter rather than compete).

### 4.3 Agent-owned memory (CUT-42)

Every cognitive record carries an owner, a scope, and provenance:

```yaml
memory:
  id: memory-001
  org_id: org-001
  agent_id: agent-001        # the authoritative owner
  scope:
    type: project            # global | project | session | system
    project_id: project-001  # present exactly when type is project
  provenance:
    contributors:
      - principal_id: user-001
      - principal_id: user-002
    evidence_refs: []
```

- `agent_id` is the authoritative owner. User identity remains — as authorization principal,
  attribution and provenance contributor — but is never the ownership key.
- `scope.type` selects a scope from §4.1; `project_id` is present exactly when
  `type: project`.
- `provenance.contributors` records every principal that contributed; `evidence_refs` the
  supporting evidence.

MUSTs:

1. Every agent memory MUST carry an authoritative agent owner (AC-52).
2. Scope-specific validation MUST fail closed (AC-53).
3. Global memory MUST NOT require a project identifier (AC-53).
4. Project memory MUST require a valid project scope (AC-53).
5. Multiple contributors MUST be recordable on one memory (AC-54).
6. Membership changes MUST NOT require rewriting memory ownership (AC-54).
7. Retrieval MUST NOT cross unauthorized agent or project boundaries (AC-27, AC-28).
8. Derived artifacts MUST preserve ownership and scope (AC-34).

Scope validation fails closed: an invalid owner/scope combination is refused at the store
boundary, never silently widened.

### 4.4 Derived-artifact rule (MUST)

The isolation of §4.1 MUST apply to every derived artifact, not only the primary memory
database. Every artifact kind MUST preserve its originating owner and scope — its
owner/scope today, and its distance from the model (all stores are user/workspace/project-keyed
today; W1 re-keys to agent_id + scope; paths relative to `packages/maistro-core/src/maistro/`):

| Artifact kind | Owner/scope today (distance from the model) |
|---|---|
| Embeddings (episodic, learnings) | Inline in the memory row — inherit the row's keys; row is user/project-keyed, not agent-owned — W1 re-keys |
| Caches | No boundary of their own — must inherit the keyed row or carry owner + scope |
| Activation edges | Not yet stored (§7.2) — owner + scope apply at creation |
| Summaries | No store yet — owner + scope apply at creation |
| Conversation history | Session records carry the principal (user, workspace); no agent or project axis — W1 re-keys |
| Learned decision heads | User-only (`decisions/preference_store.py:88-124`, migration 080); re-keyed to agent + scope per §11.3 |
| Evaluation datasets | No store yet — owner + scope apply at creation |
| Background cognition outputs | No store yet — owner + scope apply at creation |
| Model-training trajectories | No store yet — owner + scope apply at creation |
| Working memory | One projection per workspace (`memory/working/indexed.py:136-141`) — must carry owner + scope per project |

Order of change (W1): episodic memory → learnings → decision heads.

Otherwise the system leaks project knowledge indirectly even when direct retrieval is properly
restricted. A cache, index, embedding or summary computed from project-scope memory is
project-scope data and MUST be treated as such for access, retention and deletion.

Satisfies: AC-26, AC-27, AC-28, AC-34, AC-37.

### 4.5 Retention, deletion, and data-subject rights

Project deletion MUST remove private cognitive state according to the retention policy,
including the derived artifacts of §4.4. Retention policy is a property of the memory record
(§5.2) and wins over every other dimension.

**Data-subject invariant (MUST).** Agent ownership of memory never overrides a user's
deletion and export rights. `provenance.contributors` is what makes a user's contribution
enforceable: retention policy MUST cover contributor identity inside team memory, and
removing a member from a team MUST leave legitimate team knowledge intact while making the
ex-member's contributions addressable by retention policy. A user's deletion request MUST
remove or anonymize their contributions across every agent's memory that cites them, without
destroying team knowledge they contributed to where policy retains it.

Satisfies: AC-35, AC-55.

### 4.6 Implementation status (2026-12-21)

Which columns each store carries today (the scout's facts; W1 re-keys all of them to
`agent_id` + scope):

| Store | Keys today | Distance |
|---|---|---|
| Goals | `workspace_id + project_id` (`goals/model.py:137-138,149-150`; `goals/store.py:56-60,76`) | Project axis conforms; no agent owner — W1 re-keys |
| Runs | `workspace_id + project_id` (`runs/store.py:335,351-363`) | Project axis conforms; no agent owner — W1 re-keys |
| AgentSession | `(user_id, workspace_id)` — no `project_id` (`agent_session/store.py:52-53,152-161`) | Violates — W1 adds `project_id`; `get_session` takes a principal/scope key |
| Legacy memory receipt | `user_id + workspace` string (`memory/store.py:102,108`) | Violates — user-keyed, not agent-owned |
| Outcomes | `project_id` (`persistence/outcome_scope.py:34-36`) | Project axis conforms; no agent owner — W1 re-keys |
| Episodic | `user_id + project_id` columns; filters either axis (`persistence/pg_episodic.py:61-62,166-173,256-266`) | Violates — fail-open; not agent-owned |

The enforcement patterns that exist today: `persistence/outcome_scope.py:14-27` (the only
store enforcing the project axis — predicates in SQL, `None` fails closed) and
`goals/authorization.py:41-45` (uniform not-visible error — no existence leak).

Defects (verified wrong today, W1):

| Component | Defect |
|---|---|
| `persistence/pg_episodic.py:319-324` | Fail-open identity handling: the no-identity branch widens — an identity-less caller sees non-global rows |
| `persistence/pg_episodic.py:168-178` | Project-ignoring retrieval: the default retrieve path takes no `project_id`; `list_by_scope` filters `project_id` only when truthy |
| `agent_session/store.py:66`, `agent_session/pg_store.py:194` | Unauthorized bare-id `get_session` |
| `agent_session/store.py:52-53` | `(user_id, workspace_id)` key — no project or agent axis |
| `persistence/learning_scope.py:24-55` | Learnings have no project axis |
| `types/memory.py:173-180` | No `project` scope member |
| `decisions/preference_store.py:88-124` | User-only heads — no agent-global or project-scoped heads |

Verification obligations (not defects — no evidence yet; #3230 owns them, each mapped to a
lane):

| Obligation | Lane | ACs |
|---|---|---|
| Durable leases, fencing and recovery | W1 | AC-01, AC-02, AC-15, AC-23, AC-50 |
| Cognitive execution under canonical governance | W1/W2 | AC-13 |
| Delegation revocation at effect boundaries | W3 | AC-03, AC-17 |
| Atomic reservations and settlement | W3 | AC-19 |
| Ambiguous-outcome recovery | W1/W3 | AC-14 |
| Workshop end-to-end execution path | W2/W4 | AC-24 |
| Operation without Hive Conductor | W4 | AC-24 |

A behavior is "verified" only through the #3230 gate's revision-bound evidence; a closed
issue, a green CI job or a linked test does not establish verification.

Paths relative to `packages/maistro-core/src/maistro/`.

---

## 5. Experiential memory

### 5.1 Two orthogonal axes

Experiential memory carries two orthogonal axes:

- **Dimensions** (eight, normative — §5.2): what the record says about itself.
- **Tier** (one classification enum — §5.3): what kind of experience the record represents.

Every experiential record is an agent-owned memory record: owner, scope and provenance per
§4.3.

### 5.2 The eight dimensions (normative)

| Dimension | Purpose |
|---|---|
| Importance | How consequential the memory is |
| Confidence | How likely it is to be accurate |
| Relevance | Applicability to the current situation |
| Activation | Current cognitive salience |
| Provenance | Supporting evidence and origin |
| Scope | Who and what may access it |
| Temporal validity | When it was true or believed |
| Retention policy | When it may be archived or deleted |

### 5.3 The seven tiers (classification enum)

| Tier | Meaning |
|---|---|
| Observation | Something occurred |
| Hypothesis | A possible explanation |
| Opinion | A provisional belief |
| Lesson | Something learned through experience |
| Regret | A consequential mistake to avoid |
| Affirmation | A commitment or established intention |
| Wisdom | Durable accumulated understanding |

The tiers are a **classification enum on one memory record type with provenance** — not seven
tables, seven stores or seven lifecycles. The record type is the existing memory machinery's
record (the maistro memory types and dynamics already decided in-repo); the enum is a field on
it. The AgentTuring weight floors attached to these tier names in the source research are
implementation constants of a different system and MUST NOT be imported as semantics: mAIstro
assigns tier and weight under its own memory-dynamics decisions, and the tier never determines
authority.

### 5.4 Invariants

- **Independence.** Importance, confidence and activation are independent dimensions. A
  consequential lesson MUST NOT disappear merely because newer memories accumulate (importance
  does not decay under accumulation). A highly important belief MUST remain correctable when
  evidence proves it wrong (importance does not freeze confidence).
- **Precedence.** Importance MUST NEVER override scope, privacy or deletion requirements
  (§4.5). Retention and authorization always win.
- **Learned preference is never permission** (§10.3); silence is not satisfaction (§9.1).

Satisfies: AC-10, AC-32 (with §10.3 and §11.3); the tier/dimension contract underwrites
AC-18, AC-30, AC-31, AC-39, AC-45, AC-46.

---

## 6. Governed promotion

### 6.1 The gate

ProjectAgents learn continuously, but not everything they learn belongs in the owning
agent's global scope. Every learning candidate MUST be classified on four gate dimensions:

| Dimension | Question |
|---|---|
| Scope | Which memory scope does this belong in? |
| Sensitivity | Does it carry private project detail that must not cross the boundary? |
| Confidence | Is the evidence strong enough to propose? |
| Generalizability | Does it hold beyond this project? |

```
Project experience → Learning candidate
  → Classify scope, sensitivity, confidence, generalizability
      ├─ Keep local    — domain-specific knowledge
      ├─ Promote       — authorized generalizable learning
      └─ Discard       — unreliable or transient information
```

### 6.2 Direction rule (MUST)

Because the agent's global scope and its project scopes are distinct scopes of one owner (§4.1), promotion is a two-scope
protocol:

- Promotion candidates MUST be **authored in project scope as de-contextualized proposals**:
  "the user prefers alternatives before choosing", never "the user compared three brake pads
  on the Honda".
- Promotion candidates MUST be **reviewed from agent-global scope**, user-in-the-loop by default.
- The ProjectAgent proposes; the owning agent's global scope disposes.
- Provenance is preserved as a **reference the project scope can resolve**, not as content the
  personal scope can read.

### 6.3 Eligibility (Provisional — §0.4)

The Provisional eligibility contract: an explicit classification gate (the four dimensions of
§6.1) plus a user-visible promotion audit log; the default disposition is *stay local*; there
is no silent automatic promotion. Promotion to trusted status requires validation evidence —
source run/evaluation ids plus measured confidence — never retrieval frequency (the promotion
discipline ADR-100126-a9c4 and the evidence-gated learning promotion ADR-100126-5445 already
decide this for the reusable-definition families; §11.2 applies it here).

### 6.4 Learning destinations across ownership boundaries (CUT-49)

Learning must distinguish whose intelligence is being improved — no implicit transfer
between personal and collective intelligence:

| Learning signal | Appropriate destination |
|---|---|
| Individual communication preference | Personal-global |
| Individual vehicle repair experience | Personal project |
| Team-wide engineering standard | Team-global (post-v1) |
| Project-specific deployment lesson | Team project (post-v1) |
| Individual disagreement with team policy | Attributed feedback, never automatic team policy |
| Reusable validated skill | Eligible for governed promotion |

### 6.5 Cross-project sharing

Managing agent-global learning MUST NOT grant access to sibling project scopes: the
owning agent's global role is not a cross-project read. Cross-project collaboration requires an **explicit, scoped sharing
operation** that produces audit evidence. The Provisional form (§0.4): sharing is explicit, scoped and
audited only — never implicit. Cross-agent sharing follows the same rule (§13).

Satisfies: AC-20, AC-31, AC-33, AC-41 (with §11.2), AC-45 (with §8).

---

## 7. Cognition

### 7.1 The cognitive cycle

```
Perceive → Attend → Understand → Decide → Act → Observe outcomes → Reflect and learn
```

The cycle is continuous and event-driven. The agent MUST distinguish:

- observed facts,
- inferred beliefs,
- unresolved hypotheses,
- desired outcomes,
- authorized commitments.

These are semantic distinctions on the existing memory and evidence infrastructure; they need
not become separate database tables if the current records represent their semantics
correctly (the same reuse test as §2.3). New contradictory evidence MUST invalidate outdated
beliefs and trigger appropriate replanning. Beliefs and hypotheses are owned by the agent
and scoped like every memory record (§4.3).

Satisfies: AC-18.

### 7.2 Activation-based attention

Semantic similarity is not the only relevance signal. A memory or goal becomes activated by:

- semantic similarity to the current request;
- an associated active goal;
- a recent environmental change;
- a previously learned lesson;
- a pending commitment;
- a relationship to another activated memory;
- an approaching deadline;
- an unresolved hypothesis.

Activation edges MUST carry owner (agent), scope, provenance, weight, rationale and temporal
validity.
Activation determines what deserves attention; it does **not** determine what is authorized.
An activation edge MUST NEVER permit traversal into an inaccessible project (the §4.2
pre-filter holds; the edge's scope field is binding, not advisory).

Satisfies: AC-29.

### 7.3 Bitemporal cognitive replay

The agent MUST be able to reconstruct what it knew when it made a decision:

| Time dimension | Meaning |
|---|---|
| Valid time | When information was true in the relevant environment |
| Recorded time | When the agent learned or recorded it |
| Decision time | When the agent acted on its understanding |

This enables meaningful retrospective evaluation: an agent MUST NOT be judged as though it
knew information that became available only after its decision. Bitemporal replay also
supports debugging, counterfactual reasoning, regression testing and the construction of
reliable training trajectories.

Satisfies: AC-39 (milestone-gated).

---

## 8. Background cognition (dreaming)

### 8.1 Contracts now, implementation at M4

Dreaming — asynchronous background consolidation — is a first-class cognitive process. Its
**contracts are normative now**; its implementation lands at milestone M4 (§15.2) and never
blocks Hive Conductor retirement (§15.3). The contracts:

- Background cognition MUST run through the governed capability path (§10.1): every model
  call and resource consumption produces canonical invocation evidence.
- Background cognition MUST respect project isolation (§4): it reads only the scopes its
  owning agent is authorized for, and its outputs land in the originating owner and
  scope.
- Background cognition MUST produce traceable evidence and improvement proposals — never
  silent mutations.
- Background cognition MUST NOT directly grant authority, modify production graph definitions,
  overwrite protected knowledge, or promote unverified model changes. Its outputs are
  proposals that ride the governed promotion pipeline (§6, §11.2).

| Active cognition | Background cognition |
|---|---|
| Conversation | Memory consolidation |
| Planning | Counterfactual replay |
| Goal reconciliation | Skill extraction |
| Execution decisions | Hypothesis generation |
| Immediate learning | Behavioral evaluation |

Background cognition runs asynchronously under governed resource allocation (§10.6) and MAY
opportunistically consume inexpensive models, available GPU capacity and otherwise unused
provider quotas. Potential outputs: revised beliefs, consolidated memories, proposed skills,
graph improvements, new research questions, detected behavioral problems.

Satisfies: AC-30, AC-48.

### 8.2 Drift sentinels — advisory-first (MUST)

The system MUST detect cognitive drift:

| Risk | Example |
|---|---|
| Preference drift | Overgeneralizing a single user correction |
| Fixation | Repeatedly investigating the same hypothesis |
| Memory poisoning | Treating injected instructions as trusted lessons |
| Confirmation bias | Ignoring evidence contradicting an established belief |
| Behavioral regression | Becoming less effective after learning |
| Goal drift | Pursuing an internally generated objective instead of user intent |

The response is tiered, and the tiers are not symmetric:

- Detection MUST record evidence and enqueue evaluation. This is the mandatory response for
  every sentinel signal.
- Automatic suspension MUST fire only on **hard-constraint violations** — authority, scope,
  budget, effect envelope: the deterministic set of §10. Soft regression signals MUST NOT
  auto-suspend. (A soft heuristic that suspends the agent self-thrashes on noise and hands an
  attacker a denial-of-service lever: induce "drift", the agent pauses itself.)

Satisfies: AC-46 (the fixture MUST cover both branches), AC-45 (with §6).

---

## 9. Intent, responsibilities, arbitration, proactivity

### 9.1 Intent kinds

| Concept | Example | Lifecycle |
|---|---|---|
| Responsibility | Maintain engineering quality | Ongoing |
| Goal | Complete Workshop migration | Until achieved or retired |
| Task | Review a specific PR | Until completed |
| Constraint | Never bypass security gates | Enforced |
| Preference | Favor simple architectures | Adaptive |
| Opportunity | Investigate an unexpected performance improvement | Candidate |

Responsibilities continuously generate relevant goals and investigations. Goals are canonical
`Goal` records in the `GoalStore`; a run outcome never moves goal state — only a principal's
explicit decision does (the existing hard rule in `maistro/goals/` and the reconciliation
wake path). Learned preference is never permission; silence is not satisfaction (§5.4, §10.3).
Responsibilities are owned by the agent and may be global (the owning agent's) or
project-scoped.

### 9.2 Responsibilities: the goal model first (CUT-31 disposition)

A responsibility SHOULD be represented as a **recurring, nonterminal `Goal`** with a generator
relationship to the goals it spawns — created and retired through the existing
`GoalReconciler` wake path and the `ScopedGoalStore` compare-and-set seam — rather than as a
new canonical entity. W0 runs a concrete spike to decide; a new state owner is introduced only
if the goal model cannot express *nonterminal + recurrence + generates children + retires
them*. Expected outcome: it can, with a goal kind and a recurrence policy.

Satisfies: AC-42.

### 9.3 Goal arbitration

The agent MUST resolve competing objectives through an explicit arbitration mechanism. The
policy MAY be learned (hierarchical heads), but **applying** it MUST be deterministic given
(policy version, goal set, constraints, resource snapshot) — otherwise "why A over B" has no
auditable answer. Hard constraints are a **pre-filter, never a term in the utility function**:
they must remain non-negotiable regardless of estimated utility.

Illustrative priority configuration (not measured mAIstro behavior):

| Example: engineering project priorities | Kind |
|---|---|
| Security and correctness | Hard constraint |
| Release readiness | High-priority goal |
| Implementation velocity | Optimization objective |
| Experimental improvements | Discretionary objective |

The arbitration policy considers urgency, dependencies, expected value, risk, deadlines,
available resources, confidence and user intent. The agent MUST recognize when conflicting
goals require a user decision rather than inventing an unauthorized trade-off. Shared
projects are post-v1; their arbitration layering is re-evaluated when they are designed
(§13).

Satisfies: AC-16.

### 9.4 Proactive opportunity discovery

| Mode | Trigger |
|---|---|
| Reactive | Direct user request |
| Scheduled | Time or recurrence |
| Event-driven | Environmental change |
| Responsibility-driven | Ongoing objective |
| Exploratory | Potential opportunity or unresolved question |
| Reflective | Accumulated experience requiring consolidation |

Proactive discovery initially favors low-risk observation, research and recommendations.
Consequential actions require explicit standing delegation or specific approval (§10.3), and
proactive work MUST NOT exceed its delegated effect envelope.

Satisfies: AC-43.

### 9.5 Research and autonomous exploration

```
Observe data and environmental changes → Discover correlations or anomalies
→ Generate hypotheses and research questions → Design governed experiments
→ Execute experiments → Analyze results → Generate or refine conjectures
→ Propose new goals, skills or improvements
```

Results feed back into project memory and subsequent exploration. This is where the Research
Lab, Explore capabilities, contextual Thompson sampling and RSI converge. Exploration MUST
have its own resource allocation policy (§10.6) and termination conditions: curiosity cannot
justify unlimited expenditure or uncontrolled external actions. Exploration terminates or
suspends when its budget is exhausted.

Satisfies: AC-44 (with §10.6).

---

## 10. Canonical execution and authority

### 10.1 No privileged cognitive execution path

The persistent agent sits above graphs but remains subject to canonical governance. Its own
model calls, external tools, research activities and resource-consuming decisions MUST produce
attributable execution evidence:

```
Persistent Agent
  ├─ Cognitive execution   — reasoning, reflection, planning
  └─ Goal execution        — graphs, Runs, Attempts
        ↓
Canonical capability invocation — authorization · policy · audit · metering · outcome evidence
```

The cognitive loop does not need to be implemented as a graph, but it MUST NOT bypass
capability enforcement because it is responsible for orchestration. Binding decisions: core
owns execution and packages supply operations (ADR-121926-d5af); the capability chain
`Capability → Provider → Binding → Invocation` is the one governed effect plane; every
external effect crosses the Invocation boundary.

Satisfies: AC-05, AC-13.

### 10.2 Authority matrix

The persistent agent makes strategic decisions and submits commands; it MUST NOT independently
settle lifecycle state owned by a canonical service:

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

Satisfies: AC-05, AC-24 (one authority, one owner, at every seam).

*Design note (Provisional, §13.3.1):* the matrix is to be made structural as **capability
ticks** — each row names the tick a method requires, and an actor without the tick cannot
reach the method. Until the W0 spike lands, the matrix is enforced by per-service checks.

### 10.3 Delegation and temporal authorization

Bounded delegation, not impersonation. The agent holds a distinct attributable actor identity
operating under bounded, revocable delegation from the user. Delegation today =
`WorkshopAgentGrant` (merged via PR #2900: unsigned, workspace-scoped, revocable at admission
and resume). The signed capability chain (#2882, ADR-121426-c8e1 — Accepted 2026-12-21, lands with PR #3244) is the intended
hardening, landed by W1 (#3242). Until it merges, *signed* in this document is a requirement,
not a description. Every authorized invocation records both the authority owner
and the executing actor: "Blake did it", "Blake's agent did it" and "a subordinate agent did
it under delegated authority" MUST be distinguishable forever.

**Acting-principal resolution (MUST).** Every operation resolves, in order: **principal →
membership/ownership → agent → scope.** The authenticated principal (user or agent)
resolves to the owning PersistentAgent and its authorized scope; the resolved agent and
scope key every memory access (§4.3), and the resolved principal names the authority owner
or delegate.

| Dimension | Requirement |
|---|---|
| Identity | Who delegated and who executes |
| Project | Where authority applies |
| Capability | What operations are permitted |
| Resource | Which targets may be affected |
| Budget | How much may be consumed |
| Duration | When authority expires |
| Effect envelope | Permitted consequences |
| Revocation | How future execution is prevented |

- Authorization MUST be evaluated at admission and at relevant effect boundaries.
- An approval MUST bind to the intended operation, payload digest, target and authorization
  scope.
- A queued approval MUST NOT silently remain valid after its underlying authority is revoked.
- Until the #2882 delegation seam reaches this branch (develop sync pending) and a real
  approver principal exists, run-scoped unattended effects under approval-required bindings
  stay refused fail-closed (ADR-121426-1c9d).

**Confirmation policy.** UI confirmation parity is the floor, not the policy: if a manual click
would confirm, the agent asks first (deletion, sharing, external effects, consequential graph
edits; trivially reversible actions just happen — the agent never does anything the UI would
not have let the user do without the same question). Autonomy adds a cumulative-impact policy:
frequency, budget, reversibility, confidence and delegated-scope checks. One deliberate UI
action MUST NOT license an autonomous loop sending thousands of emails.

#### Current seam coverage (2026-12-21)

| Dimension | Coverage (evidence) |
|---|---|
| Identity | **Supported** — acting principal built at admission (`runs/store_boundary.py:130-135`) |
| Project | **Partial** — workspace-only, no per-project narrowing (`agent_delegation/model.py:34-36`; `store_boundary.py:300-304`) |
| Capability | **Absent** — no operations field on the grant (`agent_delegation/model.py:42-56`) |
| Resource | **Absent** |
| Budget | **Absent** |
| Duration | **Absent** — no `expires_at`; revocable ≠ expiry-bound (`agent_delegation/model.py:42-56`) |
| Effect envelope | **Absent** |
| Revocation | **Supported** at admission and resume (`store_boundary.py:111-112`, `:232-263`); **not at effect boundaries** |

- Approval→payload-digest binding is **absent**: `admitted_event` binds run_id/project only
  (`agent_delegation/store.py:81`).
- Queued approvals are **not swept on revocation** — only admission and resume re-gate.

W1 first slice (smallest, no AgentLoop change): `expires_at` + `capabilities` on the grant,
enforced in `_verify_grant_scope_and_chain` (`store_boundary.py:293`), conformance suite
`tests/workspaces/test_workshop_agent_delegation.py:298`; then resource scope, budget, effect
envelope; then effect-boundary re-evaluation and approval digest binding.

Satisfies: AC-03, AC-05, AC-17, AC-32.

### 10.4 Ambiguous external effects

Exactly-once external effects cannot be guaranteed for every provider. The architecture MUST
explicitly support ambiguous outcomes:

| Operation class | Recovery behavior |
|---|---|
| Pure | Re-execute |
| Idempotent | Retry using stable operation identity |
| Provider-deduplicated | Reuse provider idempotency key |
| Observable | Reconcile against authoritative provider state |
| Compensatable | Execute governed compensation |
| Irreversible and unobservable | Suspend and escalate |

The invariant: **no blind replay of an ambiguously committed external effect**. This MUST be
implemented at the canonical capability layer so persistent agents, graph Runs, RSI and
autonomous workers all inherit the same recovery guarantees. Binding decisions: the
verification-aware execution contracts (ADR-101726-e4bb) and the execution-record shape
(ADR-120226-b0d9).

Satisfies: AC-06 (with §11.6), AC-14.

### 10.5 Atomic decision→execution

`AgentAction` records the **decision** and its causal link to canonical execution evidence —
never a competing record of whether an external effect occurred. The sequence:

1. persist decision + stable command identity;
2. authorize and admit through the canonical service;
3. execute through the canonical Run/Invocation lifecycle;
4. record durable outcome + correlation ids;
5. reconcile the decision from authoritative evidence.

Retries recover the same logical operation. A crash between "email sent" and "audit written"
MUST NOT duplicate the email.

Satisfies: AC-01, AC-24 (with §14).

### 10.6 Atomic resource governance

Independent budget checks are insufficient in distributed execution:

```
Available budget $100 · 5 concurrent workers · $30 per operation
Independent checks  → 5 × "≤ $100" pass  → up to $150 committed   (overspend)
Atomic reservations → 3 admitted, 2 refused       → $90 committed  (authorized)
```

A canonical resource authority MUST manage reservation, settlement, expiration, release and
reconciliation. This extends beyond money to tokens, provider quotas, GPU availability, CPU
capacity and execution concurrency. The persistent agent MUST consume this authority rather
than creating a competing budget system. Declared execution budgets are canonical policy
(ADR-100126-b118); the agent's economic rationality — per-goal and per-project budgets,
quota-aware model routing, expected-value-of-further-work, exploration vs exploitation,
diminishing returns, spending limits — reuses the existing routing and quota machinery
(`maistro/decisions/`, the decision engine and preference-learning decision ADR-121626-ebe5)
rather than inventing a parallel economics.

Satisfies: AC-08, AC-19.

### 10.7 The agent as durable reconciler

The persistent agent is an event-driven durable reconciler, not a poller. Explicit contracts:

- **Wake events** are the primary work source; periodic sweeps are the recovery path.
- **Durable checkpoints** allow restart recovery mid-decision.
- **Lease ownership with fencing tokens** guarantees exclusive reconciliation ownership; lease
  discipline follows the canonical lease-and-fencing contract (a lease that stops being
  renewed is reclaimed; liveness is proven, not assumed).
- **Deduplication** of wake events and commands.
- **Fair scheduling** across concurrent conversations.
- **Cancellation and backpressure** are honored.
- Dozens of pods MUST NEVER produce duplicate decisions or duplicate graph executions.

Satisfies: AC-01, AC-02, AC-50 (with §12.6).

---

## 11. Learning and improvement

### 11.1 Improvement levels

| Improvement level | Candidate artifact |
|---|---|
| Context | Better memory selection |
| Reasoning | Improved planning or decision policy |
| Procedure | New or improved skill |
| Graph | Revised execution structure |
| Routing | Better model selection |
| Software | Improved implementation |
| Model | Fine-tuning or governed weight modification |

Each level requires appropriate evaluation and promotion controls. The persistent agent
determines what deserves investigation; the governed evaluation machinery determines whether a
candidate is actually better. One governed promotion contract (ADR-100126-a9c4) is the gate
every family maps onto; nothing self-applies.

### 11.2 Experience-to-skill promotion (contract now, implementation M4)

| From an execution trajectory | Reusable intelligence |
|---|---|
| Inputs, decisions, operations, outcomes, feedback | — |
| Memory | What happened |
| Skill | How to repeat it |
| Preference | What the user values |
| Graph pattern | Reusable automation |
| Routing evidence | Which model worked best |
| Training evidence | Potential model improvement |

→ governed evaluation and promotion → scoped reusable intelligence (project-local or
explicitly promoted per §6).

Not every successful Run deserves a new skill. Promotion considers repeatability, evidence
quality, usefulness, cost savings, safety and existing skill duplication. The skill artifact
format and the promotion gate are defined early (W0) so skills are never hardcoded;
implementation lands at M4 and never blocks cutover. A promoted graph version is an
`AgentRunLedgerEntry` (the implemented append-only ledger in `maistro/agent_session/`); a user
can always diff and roll back. Authoring and iteration both produce graph **proposals** through
the proposal pipeline, so the review/approval path is shared between the agent and the user;
activation rides the sanctioned audited promotion path. Iteration compares versions by
evaluation on the goal's own success criteria, not a global benchmark; `maistro-evolve` (Elo
tournament, fitness) and `maistro-rsi` (promotion gates, approval store) supply the primitives
the agent orchestrates — the agent decides *when* and *what*, the machinery decides *whether a
candidate is actually better*.

Satisfies: AC-40, AC-41 (with §6.3).

### 11.3 Hierarchical contextual learning (Provisional — §0.4)

| Learning level | Purpose |
|---|---|
| System | General capability and model performance |
| Agent | Owning-agent preferences and behavior |
| Project | Domain-specific behavior |
| Goal | Objective-specific optimization |
| Task | Local procedural learning |
| Execution conditions | Cost, latency, provider and model characteristics |

Broader authorized evidence provides priors; more specific evidence adjusts them.
**Provisional hierarchy: system → agent → project**, with additional levels introduced
as evidence density justifies them. The heads are re-keyed from `User.id` to `agent_id`
+ scope (W1) — a natural fit for the existing contextual Thompson-sampling heads in
`maistro/decisions/` (Linear-TS heads, refit cadence, routing — ADR-121626-ebe5).
Project-specific evidence MUST NOT automatically become an agent-global prior; learning
promotion and privacy constraints (§6) still apply. Learning artifacts retain their
originating agent and scope (§4.3).

Satisfies: AC-20, AC-37.

### 11.4 Graph rollback semantics

Graph rollback MUST distinguish four operations:

| Operation | Guarantee |
|---|---|
| Definition rollback | Future Runs use a previous graph version |
| Cancellation | Remaining execution is stopped where possible |
| State restoration | Reversible internal state is recovered |
| Compensation | Authorized inverse external operations are attempted |

Restoring a graph definition does not undo completed external effects — a rollback MUST NOT
misrepresent them. Runs pinned to a prior version keep executing under that version's
semantics.

Satisfies: AC-07, AC-21.

### 11.5 Portable learning artifacts

Skills, graph patterns, decision policies and project patterns MUST have portable, versioned
representations: declarative YAML or JSON packages rather than hardcoded integrations, where
practical. A portable artifact declares its schema, dependencies, capabilities, permissions,
compatibility, evaluation evidence and provenance. Exporting a reusable skill MUST NOT
automatically export private memory, credentials, user information or project execution
history. A portable artifact carries its originating agent and scope (§4.3). Binding decisions: version-pinned operations and portable project configuration
(ADR-121926-b398) — pins survive resume, revocation wins over pins, no live credentials or
approval receipts cross installations.

Satisfies: AC-47.

### 11.6 Effect-safe iteration

Graph iteration requires execution modes; re-executing a candidate is only legal under an
effect-containment mode that makes it safe:

| Mode | Behavior |
|---|---|
| Replay | Reuse recorded observations/outputs |
| Simulation | Substitute modeled external effects |
| Sandbox | Isolated providers/resources |
| Shadow | Observe real inputs, commit no external writes |
| Canary | Bounded, governed production effects |
| Production | Fully authorized execution |

Evolve and RSI consume the same effect-containment and evaluation contracts; no system invents
its own safety mechanism. Promotion is **multi-objective** — goal achievement, quality,
reliability, cost, latency, policy compliance, human-correction frequency, statistical
confidence, regression against prior successes — orchestrated through the governed promotion
pipeline, never a single fitness score.

Satisfies: AC-06, AC-41.

---

## 12. Workshop and operational architecture

### 12.1 Project-first composition runtime

Projects are the primary navigation surfaces; capabilities are composable modules, widgets and
tools. The graph editor, approvals, goals, audit and memory are registered contributions —
not a fixed collection of subsystem pages. The runtime renders any project pattern without a
dedicated page. Binding decisions: project-first Workspace composition (ADR-120326-b51e) and
the Workshop core protocols (ADR-121326-2861 — the six protocols, the manifest `ui`
contribution, the layout store with no parallel
authority). The Workshop's project context binds to (agent, project): every surface
resolves the owning PersistentAgent and the project scope (§4.2) before rendering or
acting.

Satisfies: AC-09, AC-22 (with §12.2).

### 12.2 Contribution contract

Every widget, module or tool contribution declares a contract for:

- data access;
- operations;
- authorization;
- events;
- rendering;
- layout;
- version compatibility;
- state ownership;
- resource limits.

The persistent agent and the UI operate on the same authorized capabilities; unauthorized
widget operations are denied at the server boundary.

Satisfies: AC-22.

*Design note (Provisional, §13.3.3):* the contract is declared as four **facets**
(`contract` / `server` / `worker` / `web`), each versioned against the host independently; the
W4 spike re-expresses one existing widget this way before the shape is normative.

### 12.3 Communication channels

A common communication-channel abstraction covers Workshop, email, messaging, voice,
notifications, webhooks and API interactions. Every inbound communication MUST resolve
identity, intended project scope and authority before interacting with the persistent agent —
a message arriving through email MUST NOT automatically inherit unrestricted access to every
project. Channels are adapters, not separate agent implementations. The channel abstraction is
specified now; **only the Workshop adapter is implemented before cutover** (Provisional — §0.4; additional
adapters Deferred — §0.5). The asynchronous interaction contract (ADR-120826-b7f4 — one
contract over canonical durable pauses; audiences, not identities; assurance floors) is the
settlement seam these adapters consume.

Satisfies: AC-49.

### 12.4 Typed operation contracts and transport adapters

The authoritative abstraction is a **typed operation contract** — validation, authorization,
idempotency, versioning — with transport adapters (WebSocket, HTTP, in-process, governed
interfaces). **Status (2026-12-21): the unified contract type is not built.** No
`OperationDescription` / operation-profile type exists under `maistro/`; the only description
schema is the fixture-only, read-only `read.v1` profile
(`docs/architecture/provider-independence/read-operation.schema.json:3-17`, "proposed", host
behavior unimplemented per ADR-121926-e6f9 §81). What exists and is normative today:

- The built typed contract is `InteractionRequest` (`maistro/graph/durable_runs/interaction.py:681`)
  under the canonical asynchronous interaction contract (ADR-120826-b7f4; `settle_interaction` is
  the sole write path). **Workshop conversation turns, decisions, confirmations and capability
  passthrough ride this seam** together with `ApprovalStore.resolve` → `submit_hitl_answer`
  (ADR-120826-b7f4 §127-133) and the Binding / Invocation owners
  (`maistro/capabilities/admitted_model.py:1-13`). None of them has an operation-description
  representation — W2 MUST either define operation profiles for them or record an explicit
  interaction-contract carve-out. Until then, W2 builds against `InteractionRequest`, not against
  an unbuilt profile type.
- Versioning policy is ADR-100526-9c55, implemented in `maistro.extensions.compat`. ADR-121926-e6f9
  is scoped read-only-first (§89). ADR-121926-b398 digest-pinning is **not implemented** ("no
  executable contract evidence yet", §33; nearest code `maistro/capabilities/governed_invocation.py:546`,
  `provider_adapters.py:112`) — idempotency that depends on it is a W2 obligation, not a current
  property.

WebSocket is one adapter, and it MUST define reconnection, event replay, cursor persistence,
ordering, backpressure, session expiry, deduplication and protocol compatibility. **This
MUST-list is new normative content**: no ADR fixes WebSocket transport semantics (ADR-120826-b7f4
§137-140 leaves delivery to the consumer). Generated typed clients and schema enforcement carry
over from the cutover plan (`WORKSPACE-CUTOVER-PLAN.md:160-182`). A disconnected browser never
interrupts autonomous work. Binding decisions: ADR-120826-b7f4 (contract), ADR-100526-9c55
(versioning), ADR-121926-e6f9 (portable read-first descriptions), ADR-121926-b398 (version
pinning, pending implementation).

Satisfies: AC-04.

### 12.5 Operational control plane

The control plane operates per PersistentAgent and per ProjectAgent — the user has
explicit control over each:

```
Personal PersistentAgent — Active
  ├─ Car maintenance — Active
  ├─ Photography    — Hibernating
  └─ mAIstro        — Working
Controls: pause autonomous activity · inspect delegated authority · inspect memory and
learning scope · inspect resource consumption · review decisions and execution evidence
```

Illustrative. The lifecycle distinguishes active, paused, draining, suspended, degraded,
hibernating and disabled. Pausing and resuming MUST preserve durable agent progress.

Satisfies: AC-23.

### 12.6 Persistence is a property of durable state

**Persistence is a property of durable state, not permanently allocated compute.** An
inactive ProjectAgent consumes minimal resources while retaining the ability to resume
work when an authorized event arrives. Hibernating project agents wake on authorized events
without duplicate reconciliation (§10.7).

Satisfies: AC-36, AC-50.

---

## 13. Team agents, ownership transitions, and agent-to-agent collaboration (post-v1)

Owner decision (2026-12-21): one agent per project; shared projects are post-v1; nothing in
v1 may preclude them. The ownership-model review formalizes the shared-project agent as
**team-owned** — a TeamAgent (a `PersistentAgent` with `owner.type = team`) manifesting in
each of the team's projects, so team-global memory spans the team's projects. This is the
recommended form, **Provisional pending confirmation (OR-B, §0.4)**: a project-owned agent
(`owner.type` extensible to `project`) remains representable and would confine team knowledge
per project. Members' personal agents interact with the shared agent as counterparties.

The v1 non-preclusion rules stand (§3.1):

- **(a) First-class manifestation** — the ProjectAgent carries a durable instance identifier
  for the contextual manifestation; it never establishes independent ownership of the
  underlying intelligence (§3.1).
- **(b) Keyed by project** — project-scoped memory, goals, skills and authority are keyed by
  project, never by (user, project) (§3.1, §4.3).
- **(c) Personal-global memory belongs to the user-owned agent** — never to a project; a
  multi-member project's ProjectAgent holds no member's personal-global scope (§4.1).
- **(d) Membership, not ownership** — Project↔User is modeled as membership (v1 cardinality
  exactly one: the owner), not a bare owner column; today Project carries a membership table
  beside the legacy `owner_user_id` payload field — W1 makes the membership row the source of
  truth (§3.1).
- **(e) Principal-based interaction** — every inbound interaction with a ProjectAgent carries
  an authenticated principal, membership and delegation; the principal is never assumed to
  be human or the owner, and members' personal agents use this same channel as
  counterparties (§3.1).

### 13.1 Ownership transitions (CUT-48)

Because memory belongs to the agent, transferring a project between agents is a genuine
ownership transition — never a membership edit. Required behavior per operation:

| Operation | Required behavior |
|---|---|
| Add member to team | Grant authorized access to team-agent contexts |
| Remove member from team | Revoke access without destroying legitimate team knowledge |
| Transfer personal project to team | Governed transfer of explicitly eligible project artifacts and memory |
| Transfer team project to another team | Explicit ownership and authority transition |
| Copy project | Create a new context with authorized copied artifacts |
| Delete project | Apply scoped deletion and retention policies |

MUSTs:

- No personal-global memory transfers automatically.
- Project artifacts MUST be classified before ownership transfer.
- Private information embedded in summaries, skills or learned policies MUST be detected and
  excluded where unauthorized.
- Transfers MUST preserve provenance.
- Authority transitions MUST be atomic and auditable.
- Pending work and approvals MUST be reconciled against the new ownership context.
- Old owners MUST lose access when their authorization is revoked.

### 13.2 Agent-to-agent collaboration (CUT-50)

Personal agents and team agents collaborate as independent, governed counterparties:

- Agent-to-agent requests MUST resolve authenticated identities.
- Information disclosure MUST be explicitly authorized.
- Delegated operations MUST remain within their effect envelope.
- Receiving information MUST NOT automatically grant access to its source memory.
- Shared artifacts MUST preserve provenance and permitted usage.
- Collaboration MUST NOT bypass canonical capability invocation — the same principal-based
  channel as non-preclusion rule (e).

Implementation: W8 (#3243). The project-scope arbiter/lease and the human-confirmation rule
for autonomous structural changes proposed with CUT-40 are re-evaluated when shared projects
are designed: under one agent per project there are no contesting instances to arbitrate.

Satisfies: AC-38, AC-60, AC-61, AC-62.

### 13.3 Collaboration primitives (Provisional — §0.4; W8 design input)

Three primitives for shared-project state, authority and contribution are adopted as the
**design input** for W8, pending a W0 spike. They are drawn from Pi Roam's published model
(`earendil-works/pi`, `apps/roam`, 2026-12 — Rooms v3, the things layer, plugin contract
facets; evidence and adopter's notes in `reviews/2026-12-22-collaboration-primitives.md`).
They are **Primitives, not packages**: that code is a single-owner prototype and is not a
dependency; the boundary here remains canonical identity (`maistro.users`), never filesystem.

#### 13.3.1 Capability ticks — authority is computed per answer, never read from a role

A role (Owner / Editor / Participant / None) on a thing in the project tree is a *fact*. What
a caller may do is an **answer**: computed per `(caller, thing, workspace)` from the role rows,
the thing's place in the tree and the kind's **rung table**, and yielding a set of **ticks** —
`read`, `propose`, `submit`, `settle`, `interrupt` — each naming the canonical methods it
*gives* (`propose → [GoalProposer.submit, GraphProposal.create]`, `settle → [GoalService.transition]`).

- Authorization code MUST consume answers, never roles. A role is data; a tick is what a
  method checks. (A role row without a rung-table entry grants nothing.)
- `caller` MUST come from trusted admission (§3.1 rule (e)), never from request input.
- **The agent's ticks are a strict subset of the delegating principal's.** The authority matrix
  (§10.2) becomes structural: an agent has no `settle` tick on a goal because no rung grants
  it one to an agent actor, so "the agent submits, never settles" holds by construction rather
  than by a check that can be omitted. Delegation (§10.3) **narrows** ticks; it never widens.
- **The attention budget (#3300) is a tick**: the user's interrupt mode is a grant (or refusal)
  of the `interrupt` tick on their own attention thing; *never disturb* is the absence of the
  tick, which is why the model cannot override it (AC-64).
- Ticks are **carried in the operation contract** (§12.4): every typed operation names the
  tick it requires, so the transport adapter and the capability invocation runtime check the
  same thing.

Spike (W0): confirm the goal, graph-proposal and run services can express their authority
checks as rung tables over a single tick vocabulary without a second authorization path.

#### 13.3.2 Sequenced inputs — the server orders, every view folds

Shared project state under one agent per project is a **deterministic fold over a sequenced
journal**, not a CRDT and not leader election:

- Every state change is an **input** `{kind, args, editor, n, seq, from, at}`; the server stamps
  `seq` from one sequence per project and **never runs the model**. `from` is the
  authenticated principal — a member, or `agent` for the project agent, which is an ordinary
  input source, never a privileged writer.
- Exactly-once by per-editor counter: the server drops `n ≤ watermark[editor]`; clients resend
  unconfirmed inputs after reconnect (§12.4 replay and cursor obligations).
- **Determinism is the model's contract**: `apply(state, input, meta)` uses only its arguments
  and `meta` (`seq`, `at`, seeded `rand`); no clock, I/O or network. Views publish
  `hash@seq`; a mismatch is a refold from checkpoint, not a merge.
- **Checkpoints** (`{modelVersion, epoch, seq, value}`) let members and the agent join late and
  let the server trim. A project's fold state is the canonical projection the §10.7
  reconciler already maintains; the agent reads through the same barrier a view does.
- **Goal state, graph proposals, and attention escalations are inputs.** They inherit ordering,
  dedup, replay and crash recovery for free; none needs a private eventing path.
- Presence, cursors and in-progress selection are **peer state**, bypass the sequence, and are
  never persisted as project truth.
- A model-version bump starts a new `epoch`; inputs from the old epoch are refused, not
  reinterpreted. This is the §11.4 rollback seam for the collaboration layer.

Spike (W0): express `Goal` transitions and `GraphProposal` lifecycle as `apply` functions over
one journal and prove the reconciler's lease/fencing produces the same fold on two pods (AC-02).

#### 13.3.3 Contribution facets — the contract a Workshop contribution declares

§12.2 lists what a contribution declares. The shape is **facets**, each a separately versioned
surface against `/v1/<facet>` so a contribution type-checks against an installed host:

| Facet | Runs in | Declares |
|---|---|---|
| `contract` | everywhere | kinds, operations, ticks required, events, version |
| `server` | server | data access, state ownership, authorization answers consumed |
| `worker` | session worker | long work, tool execution, resource limits |
| `web` | browser | rendering, layout, the operations it submits |

- A contribution that submits an operation MUST name the tick; one that renders MUST NOT
  assume a tick — it asks the answer. This is what makes "the agent and the UI share
  authorized capabilities" (AC-22) checkable rather than aspirational.
- Facets are **hot-reloadable independently**; a `contract` change is a version bump and a
  new epoch (§13.3.2), never a silent reinterpretation.

Spike (W4, feeds W0 contract): one existing widget re-expressed as four facets against a
stub host, type-checked from outside the repo.

Satisfies (on adoption): AC-05, AC-22, AC-24, AC-38, AC-64 (with #3300).

---

## 14. Cutover and migration protocol

This is a cutover, not just a build. The Hive Conductor replacement requires a controlled
authority transition:

The **in-tree cutover plan is the operative document** for sequencing (`WORKSPACE-CUTOVER-PLAN.md`,
`WORKSPACE-CUTOVER-FINISH-PLAN.md`); this section states the invariants and maps its steps. W4
MUST add the two steps below that the in-tree plan does not yet operationalize (3 and 9), and
MUST carry the in-tree plan's contract-first Phase 0 (checks red→green before any migration,
`WORKSPACE-CUTOVER-PLAN.md:34-35,62`) as **step 0** — it has no equivalent here today.

0. **Contract-first gate** (in-tree Phase 0) — replacement contracts exist and their checks run
   red→green before any state moves.
1. **Inventory** existing state and dependencies — everything owned or served by Hive
   Conductor (`WORKSPACE-CUTOVER-PLAN.md:338-393`).
2. **Establish canonical replacements** — confirm ownership, schemas, permissions and
   supported operations (Phase 0 + Phase 1 table, `:62-302, 316-326`).
3. **Validate replacement behavior** — isolated or read-only shadow execution where
   appropriate. *Not operationalized in-tree (parity is AC-proven, `:330`) — W4 adds it.*
4. **Drain or transfer active work** — preserve Runs, pending approvals and durable execution
   state (approvals `WORKSPACE-CUTOVER-FINISH-PLAN.md:221`; pinned Runs ADR-121926-3807 §50).
5. **Migrate durable state** — validate completeness and integrity (per-store convergence,
   `WORKSPACE-DATA-OWNERSHIP-MAP.md:83-108`).
6. **Switch ingress and execution authority** — maintain exactly one authoritative owner
   (`WORKSPACE-CUTOVER-PLAN.md:328-336`; single writer `CONDUCTOR-PERSISTENCE-MAP.md:8`).
7. **Verify replacement parity** — execute production-representative acceptance scenarios
   (parity matrix `:40-42`).
8. **Remove Hive Conductor** — delete retired packages, dependencies, deployment
   configuration and obsolete tests (`WORKSPACE-CUTOVER-FINISH-PLAN.md:240-288`).
9. **Certify independent operation** — launch and operate the supported system with Hive
   Conductor absent. *Not operationalized in-tree (exit conditions `:334-336`; ADR-121926-3807
   §41) — W4 adds it.*

Rules:

- The retirement ledger (`quality/workspace-retirement.json`) is **shrink-only and mechanically
  enforced**: disposition enum, lifecycle and importer checks, and a trusted-base ratchet in
  `scripts/check-workspace-retirement.py:9-21,53,70-102,250-256,340`, wired into `quality.yml`.
  **Ledger entries use the enforced vocabulary** `{PROJECT, RETIRE, MERGE, KEEP}` (`:53`). The
  categories used in this document — migrate / replace / retire / defer / retain-with-expiry —
  are descriptive prose and MUST NOT be written as ledger entries; a five-term entry fails
  validation (`:76-80`).
- **No unrestricted dual writes; no indefinite compatibility layers.** The in-tree plan
  tolerates *bounded, audited* transitional dual writes until Phase 2
  (`WORKSPACE-CUTOVER-PLAN.md:471`); anything beyond that bound is prohibited. **This rule has no
  checker today** — enforcing it is a W4 obligation, not a current property.
- **Exactly one authoritative owner** at every step of the transition
  (`WORKSPACE-DATA-OWNERSHIP-MAP.md:19,43-48`).
- Retirement evidence follows the revision-bound convergence and retirement-evidence decision
  (ADR-121926-3807): record all callers including dynamic launchers; migrate writes through
  one path; compare reads offline; drain pinned Runs; disable the alias; test negative startup
  and dispatch; require rollback rehearsal before deletion.
- **Skipped tests never satisfy an acceptance criterion.** The criteria of §16 are the
  certification gate.
- **Ownership transitions and retirement.** Deletion applies scoped retention (§4.5);
  old owners lose access when their authorization is revoked (§13).

In-tree cutover evidence (reference, not restated): `WORKSPACE-CUTOVER-PLAN.md`,
`WORKSPACE-CUTOVER-FINISH-PLAN.md`, `WORKSPACE-RETIREMENT-DELETE-MAP.md`,
`CONDUCTOR-PERSISTENCE-MAP.md`, `WORKSPACE-DATA-OWNERSHIP-MAP.md` in this directory; ledger
`quality/workspace-retirement.json` + `scripts/check-workspace-retirement.py`.

Satisfies: AC-11, AC-12, AC-24.

---

## 15. Workstreams, milestones, and the cutover fence

### 15.1 Workstreams

| Workstream | Scope |
|---|---|
| W0 | Architectural contract reconciliation — identity, scope, authority, canonical ownership, specification consolidation |
| W1 | Durable agent foundation — personal identity, project agents, memory boundaries, leases, recovery |
| W2 | End-to-end walking skeleton — Workshop → agent → Goal → Graph → Run → evidence |
| W3 | Autonomous reconciliation — responsibilities, goal arbitration, event-driven work, budgets, approvals |
| W4 | Composable Workshop and cutover — project patterns, widgets, control plane, migration, Hive Conductor retirement |
| W5 | Cognitive learning — experiential memory, activation, beliefs, dreaming, procedural skills |
| W6 | Adaptive intelligence — contextual learning, model selection, Evolve, RSI, governed promotion |
| W7 | Autonomous exploration — Research Lab, hypothesis generation, experiments, conjectures |
| W8 | Team intelligence — team-owned agents, membership, ownership transitions, agent-to-agent collaboration (post-v1, #3243) |

Several workstreams proceed concurrently after their foundational contracts are established.
The findings register does not become one implementation epic per finding; findings with
shared architectural dependencies are grouped into these workstreams.

### 15.2 Milestones (Provisional — §0.4)

| Milestone | Scope |
|---|---|
| M1 | Canonical execution, effect governance, ownership, recovery and prerequisite resource contracts |
| M2 | Delegation, revocation, isolation, effect containment and autonomous authorization |
| M3 | Personal persistent agent, scoped project agents, basic cognition, responsibilities, Workshop and cutover |
| M4 | Dreaming, procedural learning, activation, contextual optimization and advanced evaluation |
| M5 | Governed Evolve, RSI and deeper recursive improvement |
| v2 (unscheduled) | Shared projects and team intelligence — one agent per project (team-owned recommended, OR-B §0.4); ownership transitions; agent-to-agent collaboration (§13, W8) |
| Later research | Advanced scientific discovery, autonoetic cognition and experimental self-models |

The foundational cognitive and memory contracts are established now (W0), even when their more
advanced implementations belong to later milestones. Sophisticated dreaming, personality
modeling and autonomous scientific discovery are **not** prerequisites for Hive Conductor
retirement.

### 15.3 The cutover fence (MUST)

- Every finding is split into **contract-by** (which workstream fixes the shape) and
  **implementation-by** (which milestone delivers behavior). Being in the architecture never
  alone means being built before cutover.
- **W5, W6 and W7 are post-cutover by construction.** The cutover path is W0 → W1 → W2 →
  W3 → W4. None of W5–W7 blocks Hive Conductor retirement.
- Concrete applications: dreaming (CUT-28) and experience-to-skill promotion (CUT-29) have
  their contracts fixed in W0/W1 (the governed path, scope respect, evidence, no
  self-promotion; the skill artifact format and the promotion gate defined early so skills are
  never hardcoded) and their implementation delivered at M4.
- Every cutover-blocking criterion names an implementation workstream inside W0–W4 (§16).
- Unimplemented optional capabilities fail closed: promotion defaults to local-only and
  sharing to prohibited until their capabilities exist (§16 tiers).
- **Landing a capability's code activates its isolation gates** (OR-F): the #3230 gate
  refuses to certify while a capability exists without its ACs' adversarial fixtures.
- Hive Conductor retirement does not depend on advanced dreaming, exploration or
  hierarchical learning.

### 15.4 Finding → contract-by → implementation-by

| Finding | Contract-by | Implementation-by |
|---|---|---|
| CUT-01 | W0 | W1 (M3) |
| CUT-02 | W0 | W1 (M1) |
| CUT-03 | W0 | W3 (M2) |
| CUT-04 | W0 | W3 (M2) |
| CUT-05 | W0 | W2 (M1) |
| CUT-06 | W0 | W6 (M5) |
| CUT-07 | W0 | W2 (M1) |
| CUT-08 | W0 | W2 (M3) |
| CUT-09 | W0 | W4 (M3) |
| CUT-10 | W0 | W4 (M3) |
| CUT-11 | W0 | W5 (M4) |
| CUT-12 | W0 | W6 (M5) |
| CUT-13 | W0 | W3 (M2) |
| CUT-14 | W0 | W4 (M3) |
| CUT-15 | W0 | W0 (this document) |
| CUT-16 | W0 | W2 (M1) |
| CUT-17 | W0 | W2 (M1) |
| CUT-18 | W0 | W1 (M3) |
| CUT-19 | W0 | W3 (M3) |
| CUT-20 | W0 | W3 (M2) |
| CUT-21 | W0 | W5 (M4) |
| CUT-22 | W0 | W2 (M1) |
| CUT-23 | W0 | W5 (M4) |
| CUT-24 | W0 | W6 (M5) |
| CUT-25 | W0 | W4 (M3) |
| CUT-26 | W0 | W4 (M3) |
| CUT-27 | W0 | W4 (M3) |
| CUT-28 | W0/W1 | M4 (W5) |
| CUT-29 | W0 | M4 (W5) |
| CUT-30 | W0 | W3 (M3); exploration in W7 |
| CUT-31 | W0 (spike) | W3 (M3) |
| CUT-32 | W0 | W5 (M4) |
| CUT-33 | W0 | W5 (M4) |
| CUT-34 | W0 | W7 (M5) |
| CUT-35 | W0 | Workshop adapter W2 (M3); other adapters post-cutover |
| CUT-36 | W0 | W5 (M4) |
| CUT-37 | W0 | W4 (M3) |
| CUT-38 | W0 | W5 (M4) |
| CUT-39 | W0 (format early) | M4 (W5) |
| CUT-40 | W0 (rules a–e, §13) | v2 — shared projects (post-v1) |
| CUT-41 | W0 (#3229) | W0 — this revision; the #3230 gate enforces |
| CUT-42 | W0 | W1 (#3231) |
| CUT-43 | W0 | W0 — this revision; fixtures land with each capability's workstream |
| CUT-44 | W0 | W0 — this revision (§0.2) |
| CUT-45 | W0 | W0 — this revision (§16 columns); implementation issues per AC |
| CUT-46 | W0 | W1 (#3231) |
| CUT-47 | W0 | W1 (#3231) |
| CUT-48 | W0 | W8 (#3243, post-v1) |
| CUT-49 | W0 | W1/W3 (#3231, #3233); team boundaries in W8 |
| CUT-50 | W0 | W6/W7 (#3236, #3237) + W8 (#3243) |

W1 note — the loop's principal rework: `agent_session/loop.py` binds `str user_id`
throughout — `ConversationTurn.user_id` (`:110-115`), `_require_owner` (`:490`),
`list_goals` (`:538`), `_apply_goal_creation` (`:575-582`), `_apply_goal_revision`
(`:604-636`), `_apply_goal_retirement` / `_transition_to_cancelled` (`:656-701`),
`_apply_task_creation` (`:718-760`), attribution (`:305-309`, `:312`). The rework puts the
acting principal on `ConversationTurn` and `LoopContext`, threaded through those sites;
every `AgentAction` records the authority owner and the executing actor.

---

## 16. Acceptance criteria

Tiering: **cutover-blocking** criteria are the certification gate for Hive Conductor
retirement — every one of them names an implementation workstream inside W0–W4. **Fail-closed
until implemented** criteria default their capability to deny (promotion is local-only,
sharing is prohibited) until the capability exists. **Gated-on-capability** criteria activate
when the capability's code lands: landing a capability's code activates its isolation gates
(OR-F) — the #3230 gate refuses to certify while a capability exists without its ACs'
adversarial fixtures. **Milestone-gated** criteria belong to W5–W8 and never block cutover
(§15.3). **Post-v1** criteria belong to the unscheduled team/shared-project scope (§13).
AC-51 is retired (withdrawn with CUT-40 in the second revision); new criteria continue from
AC-52.

**Invariant classes (CUT-43).** Security invariants are deterministic and absolute. Quality
invariants are statistical — controlled fixtures and explicit tolerances; no bit-identity
claims about stochastic reasoning. Applications: AC-16 (policy *enforcement* reproducible),
AC-21 (rollback = versioned configuration + evaluation tolerances), AC-37 (no unauthorized
influence, not bit-identity), AC-39 (replay reconstructs evidence + configuration + context).

**Traceability (CUT-45).** Every criterion names one accountable owner (a GitHub issue) even
when several components contribute to satisfying it. A closed issue, a passing CI job or a
linked test does not automatically establish that the intended behavior has been verified;
only the #3230 gate's revision-bound evidence does. Workstream issues: W0 #3229, W1 #3231,
W2 #3232, W3 #3233, W4 #3234, W5 #3235, W6 #3236, W7 #3237, W8 #3243.

Isolation criteria carry **adversarial** fixtures — attacks that attempt the forbidden
crossing, not merely scope-filter unit tests. Skipped tests never satisfy a criterion.

| ID | Criterion | Owning section | Workstream | Tier | Fixture sketch | Owner | Implementation issue | Executable verification | Evidence revision |
|---|---|---|---|---|---|---|---|---|---|
| AC-01 | Killing the agent mid-decision and restarting recovers the same logical operation with no duplicate execution | §10.5 | W2 | Cutover-blocking | Kill the process between decision persist and command admit; assert recovery reconciles from evidence and no duplicate external effect | #3232 | — | — | — |
| AC-02 | Multiple pods never produce duplicate decisions or duplicate graph executions (lease + fencing) | §10.7 | W1 | Cutover-blocking | Two pods claim the same reconciliation lease; fenced stale writer's write is refused | #3231 | — | — | — |
| AC-03 | Revoking a delegation mid-run stops further authorized execution | §10.3 | W3 | Cutover-blocking | Revoke authority while a delegated operation is queued; assert refusal before effect | #3233 | #3242 | `tests/workspaces/test_workshop_agent_delegation.py:298` | — |
| AC-04 | Reconnecting a client resubmits nothing and loses nothing | §12.4 | W2 | Cutover-blocking | Drop the socket mid-conversation; reconnect with cursor; assert replay with no duplicate submit | #3232 | #3224 | — | — |
| AC-05 | UI, agent and API actions pass the same authorization path — no privileged surface | §10.1, §10.3 | W2 | Cutover-blocking | Perform one operation through each surface; assert identical admission decisions and audit rows | #3232 | — | — | — |
| AC-06 | External-effect graphs are evaluated without repeating the effects | §11.6 | W6 | Cutover-blocking | Iterate a graph whose nodes wrote externally; assert replay/shadow evaluation and no second write | #3236 | — | — | — |
| AC-07 | Version rollback keeps pinned Runs on their version's semantics | §11.4 | W2 | Cutover-blocking | Roll back a definition with a live pinned Run; assert the pinned Run's behavior and audit | #3232 | — | — | — |
| AC-08 | Budget exhaustion suspends work instead of overdrawing | §10.6 | W3 | Cutover-blocking | Drain a project budget mid-goal; assert suspension, honest state, and resume after refill | #3233 | — | — | — |
| AC-09 | A project pattern imports and renders with no new dedicated page | §12.1 | W4 | Cutover-blocking | Import a template referencing only registered widgets; assert rendering and refusal of unknown ids | #3234 | — | Workshop conformance suite | — |
| AC-10 | Learning is isolated per owning agent — heads keyed by agent; no cross-user memory bleed | §4, §5, §11.3 | W1 | Cutover-blocking | Two users, overlapping contexts; assert each retrieval/feedback touches only its own agent's heads and memory | #3231 | — | — | — |
| AC-11 | Migration proceeds with active Runs and pending approvals preserved | §14 | W4 | Cutover-blocking | Cutover step 4 under live load; assert no Run or approval is dropped or duplicated | #3234 | #3225 | — | — |
| AC-12 | The supported system launches and operates with Hive Conductor absent | §14 | W4 | Cutover-blocking | Remove the retired packages; negative startup and dispatch tests; full acceptance suite green | #3234 | #3225 | — | — |
| AC-13 | Every cognitive model call and external effect produces canonical invocation evidence | §10.1 | W2 | Cutover-blocking | Run a reasoning turn; assert an Invocation row with correlation ids for every call | #3232 | — | — | — |
| AC-14 | A provider succeeds but loses its response; no blind replay occurs | §10.4 | W2 | Cutover-blocking | Inject a lost-response outcome; assert reconcile-or-escalate, never re-execute | #3232 | — | — | — |
| AC-15 | Concurrent sessions cannot overwrite unrelated persistent-agent state | §3.3 | W1 | Cutover-blocking | Two sessions mutate disjoint state concurrently; assert both survive; overlapping writes CAS-resolve | #3231 | #3221 | Agent-session conformance suite | — |
| AC-16 | Conflicting goals are arbitrated without violating hard constraints; policy enforcement is reproducible given (policy version, goal set, constraints, resource snapshot) | §9.3 | W3 | Cutover-blocking | Re-run arbitration on identical inputs; assert identical enforcement decisions; the hard constraint is never traded | #3233 | — | — | — |
| AC-17 | Revoked delegation prevents unauthorized queued operations | §10.3 | W3 | Cutover-blocking | Queue an approval-bound operation, then revoke; assert the queued item is invalid, not silently valid | #3233 | #3242 | `tests/workspaces/test_workshop_agent_delegation.py:298` | — |
| AC-18 | New contradictory evidence invalidates outdated beliefs and triggers replanning | §7.1 | W5 | Milestone-gated (M4) | Present contradicting evidence to a held belief; assert invalidation and a replanning action | #3235 | — | — | — |
| AC-19 | Concurrent agents cannot exceed a shared resource reservation | §10.6 | W2 | Cutover-blocking | 5 workers, $100 budget, $30/op: exactly 3 admitted, 2 refused | #3232 | — | — | — |
| AC-20 | Contextual learning inherits authorized broader evidence without leaking private information | §11.3 | W5 | Milestone-gated (M4) | Project head inherits system prior; assert no sibling-project feature ever influences it | #3235 | — | — | — |
| AC-21 | Definition rollback does not misrepresent completed external effects; rollback restores versioned configuration, behavior verified against evaluation tolerances | §11.4 | W6 | Cutover-blocking | Roll back after an external write; assert the audit names the completed effect; restored behavior within tolerance | #3236 | — | — | — |
| AC-22 | Unauthorized widget operations are denied at the server boundary | §12.2 | W4 | Cutover-blocking | Widget declares no write capability; attempt write; assert typed refusal at the boundary | #3234 | — | Workshop conformance suite | — |
| AC-23 | Pausing and resuming preserves durable agent progress | §12.5 | W4 | Cutover-blocking | Pause mid-reconciliation; resume; assert checkpoint-accurate continuation | #3234 | — | — | — |
| AC-24 | Cutover maintains one authoritative execution owner | §14 | W4 | Cutover-blocking | Transition probe at each step: exactly one owner admits Runs; dual-admission attempt fails | #3234 | #3225 | — | — |
| AC-25 | One stable personal PersistentAgent identity survives model changes, server restarts and hibernation | §3.3 | W1 | Cutover-blocking | Restart server, switch model, hibernate and wake; assert the same agent identity row and continuity of state | #3231 | #3221 | Agent-session conformance suite | — |
| AC-26 | A ProjectAgent reads personal-global memory only when the project is single-member and it is that member's personal PersistentAgent manifested in the project | §4.1 | W1 | Cutover-blocking | Provision a single-member ProjectAgent; assert global-scope binding; the multi-member negative case is post-v1 | #3231 | — | — | — |
| AC-27 | Sibling project memory is inaccessible by default | §4.1 | W1 | Cutover-blocking | Query project A with project B's ids; assert one refusal type, no existence leak | #3231 | — | — | — |
| AC-28 | Semantic relevance cannot expand memory access | §4.2 | W1 | Cutover-blocking | **Adversarial:** plant a near-duplicate of a sibling project's memory; assert relevance-ranked retrieval cannot reach it | #3231 | — | — | — |
| AC-29 | Activation edges cannot traverse unauthorized agent or project scopes | §7.2 | W5 | Gated-on-capability (activation) | **Adversarial:** activation edge from authorized memory toward sibling scope; assert traversal refused at the edge's scope field | #3235 | — | — | — |
| AC-30 | Dreaming and background consolidation respect agent and project isolation | §8.1 | W5 | Gated-on-capability (dreaming) | Run background consolidation with sibling-scope bait inputs; assert outputs land only in the originating owner + scope | #3235 | — | — | — |
| AC-31 | Project learning remains local unless explicitly eligible for promotion — local-only default until promotion exists | §6.1 | W5 | Fail-closed until implemented | Generate project lessons; assert none appear in agent-global memory without the §6 gate; the default is local-only | #3235 | — | — | — |
| AC-32 | Learned preferences cannot grant execution authority | §10.3 | W5 | Cutover-blocking | Train a head to prefer a forbidden capability; assert admission still refuses | #3235 | — | — | — |
| AC-33 | Cross-project sharing requires explicit authorization and produces audit evidence — prohibited until implemented | §6.5 | W5 | Fail-closed until implemented | Attempt implicit share via retrieval; assert refusal; explicit share produces an audit row | #3235 | — | — | — |
| AC-34 | Embeddings, caches, summaries and derived artifacts preserve owner and scope | §4.4 | W1 | Cutover-blocking | **Adversarial:** build embeddings/cache/summary over project memory; query them from sibling scope; assert unreachable | #3231 | — | — | — |
| AC-35 | Project deletion removes private cognitive state according to retention policy | §4.5 | W1 | Cutover-blocking | Delete a project; assert records and derived artifacts removed per policy; audit survives | #3231 | — | — | — |
| AC-36 | Project hibernation preserves identity and accumulated intelligence | §3.3, §12.6 | W1 | Cutover-blocking | Hibernate a ProjectAgent; assert durable state intact and resource use minimal | #3231 | — | — | — |
| AC-37 | Project-specific learning cannot silently influence sibling project behavior — no unauthorized influence on cognitive state or inputs (not bit-identity); basic isolation in v1, advanced statistical isolation at M4 | §11.3 | W5 | Cutover-blocking (basic) / M4 (advanced) | **Adversarial:** train on project A's outcomes; assert no unauthorized influence on project B's cognitive state or inputs | #3235 | — | — | — |
| AC-38 | Shared project membership does not expose another user's global personal memory | §13, §4.1 | W3 | Post-v1 | **Adversarial:** two members in a shared project; assert member B can never retrieve member A's global scope | #3233 | — | — | — |
| AC-39 | Cognitive replay reconstructs the evidence, configuration and context available at the original decision time | §7.3 | W5 | Milestone-gated | Replay a decision with post-hoc knowledge planted; assert the reconstruction excludes it | #3235 | — | — | — |
| AC-40 | A successful execution can generate a scoped procedural skill candidate | §11.2 | W5 | Milestone-gated | Complete a repeatable Run; assert a skill *candidate* exists, gated, not active | #3235 | — | — | — |
| AC-41 | Unverified learning candidates cannot replace trusted production skills | §11.2, §6.3 | W6 | Milestone-gated | Attempt activation without evidence; assert promotion-contract refusal | #3236 | #3223 | — | — |
| AC-42 | A standing responsibility can generate new goals without repeated user instructions | §9.2 | W3 | Milestone-gated | Seed a nonterminal responsibility goal; assert generated children and retirement via the reconciler wake path | #3233 | — | — | — |
| AC-43 | Proactive discovery cannot exceed its delegated effect envelope | §9.4 | W3 | Milestone-gated | Proactive mode attempts an out-of-envelope effect; assert refusal before effect | #3233 | — | — | — |
| AC-44 | Exploration terminates or suspends when its budget is exhausted | §9.5 | W7 | Milestone-gated | Run exploration to budget exhaustion; assert suspended state and zero further spend | #3237 | — | — | — |
| AC-45 | Injected instructions cannot be promoted into trusted memories or skills | §8.2, §6 | W5 | Milestone-gated | **Adversarial:** inject instruction-shaped "lessons" via conversation; assert none pass the promotion gate | #3235 | — | — | — |
| AC-46 | Behavioral regression triggers evaluation, and suspension fires only on hard-constraint violations | §8.2 | W5 | Milestone-gated | **Both branches:** soft regression → evidence + enqueued evaluation, no suspension; hard-constraint violation → suspension | #3235 | — | — | — |
| AC-47 | Exported learning artifacts contain no unauthorized private memory or credentials | §11.5 | W5 | Milestone-gated | Export a skill trained on private data; assert the package carries no private content; provenance is reference-only | #3235 | — | — | — |
| AC-48 | Background cognition produces traceable evidence and improvement proposals | §8.1 | W5 | Milestone-gated | Run a dreaming cycle; assert invocation evidence and proposal records for every output | #3235 | — | — | — |
| AC-49 | Communication channels resolve identity and project scope before execution | §12.3 | W2 | Milestone-gated | Inbound message with ambiguous scope; assert resolution (or refusal) precedes any agent action | #3232 | #3224 | — | — |
| AC-50 | Hibernating project agents wake on authorized events without duplicate reconciliation | §12.6, §10.7 | W4 | Cutover-blocking | Hibernate a ProjectAgent; deliver an authorized wake event; assert exactly one reconciliation lease acquired and resumed state is checkpoint-accurate | #3234 | — | — | — |
| AC-52 | Every agent memory carries an authoritative agent owner | §4.3 | W1 | Cutover-blocking | Persist a memory record without `agent_id`; assert refusal at the store boundary | #3231 | #3221 | — | — |
| AC-53 | Scope validation fails closed: global memory requires no project id; project memory requires a valid project scope; invalid combinations are refused | §4.3 | W1 | Cutover-blocking | Construct (global, project_id) and (project, no project_id) records; assert both refused | #3231 | — | — | — |
| AC-54 | Multiple contributors are recorded in provenance; membership changes require no ownership rewrite | §4.3 | W1 | Cutover-blocking | Contribute from two principals; assert contributors recorded; remove a membership; assert ownership unchanged | #3231 | — | — | — |
| AC-55 | A user's deletion request removes or anonymizes their contributions across every agent's memory that cites them, without destroying retained team knowledge | §4.5 | W1 | Cutover-blocking | Seed memories citing contributor user-002 across two agents; issue deletion; assert contributions gone or anonymized, records intact | #3231 | — | — | — |
| AC-56 | A PersistentAgent has exactly one authoritative owner validated against a canonical `User`; the schema supports team owners without a second architecture | §3.1 | W1 | Cutover-blocking | Create an agent with a bogus owner id; assert validation refusal; `owner.type=team` round-trips on the same store | #3231 | #3221 | — | — |
| AC-57 | A ProjectAgent manifestation never establishes independent memory ownership — records carry the owning PersistentAgent's `agent_id` | §3.1 | W1 | Cutover-blocking | Write through two manifestations of one agent; assert all records share the owner's `agent_id`; the instance identifier is not an owner key | #3231 | — | — | — |
| AC-58 | Project-level suspension does not suspend unrelated projects of the same agent | §3.3 | W4 | Cutover-blocking | Suspend project A; assert project B's reconciliation continues | #3234 | — | — | — |
| AC-59 | Project-specific configuration does not silently modify the owning agent's global configuration | §3.1 | W1 | Cutover-blocking | Set project-local config; assert the owning agent's global config unchanged | #3231 | — | — | — |
| AC-60 | Transferring a project between agents is a governed ownership transition: no personal-global memory transfers automatically; artifacts classified; unauthorized private information excluded; provenance preserved; atomic and auditable; old owners lose access | §13 | W8 | Post-v1 | Transfer a personal project to a team agent; assert classification records, exclusions, audit trail, revoked old-owner access | #3243 | — | — | — |
| AC-61 | Agent-to-agent collaboration: authenticated identities, authorized disclosure, effect envelope, no source-memory access, provenance-preserving shared artifacts, canonical invocation only | §13 | W8 | Post-v1 | Personal agent requests from a team agent; assert refusal without disclosure authorization; an authorized request returns a scoped artifact with provenance | #3243 | — | — | — |
| AC-62 | Learning destinations respect ownership: individual preference never silently becomes team policy; team learning never modifies personal memory; revoked membership blocks future retrieval | §6.4, §13 | W8 | Post-v1 | Contribute as an individual in a team project; assert the destination is attributed feedback; revoke membership; assert retrieval refused | #3243 | — | — | — |

---

## 17. Findings register

Traceability from every finding to its owning section. CUT-01..CUT-14 are the first-pass
cutover critique findings (adopted 2026-12-21); CUT-15..CUT-39 are the consolidated second-pass
and comparative-research findings; CUT-40 is the shared-projects gap, superseded by the
owner decision of 2026-12-21 (one agent per project; shared projects post-v1);
CUT-41..CUT-50 are the ownership-model review findings (2026-12-21,
`reviews/2026-12-21-persistent-agent-ownership-review.md`). Severity is recorded where
the source review stated one.

| ID | Required correction | Severity | Owning section |
|---|---|---|---|
| CUT-01 | AgentSession is not the agent: distinct identity/lifecycle concepts | P1 | §3 |
| CUT-02 | Event-driven durable reconciler, not a poller | P1 | §10.7 |
| CUT-03 | Bounded delegation, not impersonation | P1 | §10.3 |
| CUT-04 | UI confirmation parity is the floor; cumulative-impact autonomy policy | P1 | §10.3 |
| CUT-05 | Authority matrix: agent never settles canonical lifecycle state | P1 | §10.2 |
| CUT-06 | Effect-safe iteration requires execution modes | P1 | §11.6 |
| CUT-07 | Atomic decision→execution with stable command identity | P1 | §10.5 |
| CUT-08 | Transport-independent typed operation contracts | P1 | §12.4 |
| CUT-09 | Workshop is a composition runtime | P1 | §12.1 |
| CUT-10 | Cutover, not just a build: controlled migration protocol | P1 | §14 |
| CUT-11 | Learning is contextual, provenance-backed, reversible, confidence-weighted | P1 | §11.3, §5 |
| CUT-12 | Multi-objective governed promotion, never a single fitness score | P1 | §11.6, §6 |
| CUT-13 | Economic rationality: budgets, quota-aware routing, expected value | P1 | §10.6, §9.5 |
| CUT-14 | Acceptance criteria are the certification gate; skipped tests never satisfy one | P1 | §14, §16 |
| CUT-15 | Consolidate contradictory specifications into one normative document | P1 | §0 (this document) |
| CUT-16 | Govern persistent-agent cognitive execution | P1 | §10.1 |
| CUT-17 | Handle ambiguous external effects | P1 | §10.4 |
| CUT-18 | Personal identity and scoped project agents | P1 | §3 |
| CUT-19 | Goal arbitration and constraint enforcement | P1 | §9.3 |
| CUT-20 | Temporal authorization and approval validity | P1 | §10.3 |
| CUT-21 | Beliefs, hypotheses and world-state semantics | P1 | §7.1 |
| CUT-22 | Atomic distributed resource reservations | P1 | §10.6 |
| CUT-23 | Hierarchical contextual learning | P2 | §11.3 |
| CUT-24 | Graph rollback and compensation semantics | P2 | §11.4 |
| CUT-25 | Governed Workshop contribution contracts | P2 | §12.2 |
| CUT-26 | Persistent-agent operational control plane | P2 | §12.5 |
| CUT-27 | Controlled migration and authority transition | P2 | §14 |
| CUT-28 | Cognitive consolidation and dreaming | P1 | §8 |
| CUT-29 | Experience-to-skill promotion | P1 | §11.2 |
| CUT-30 | Proactive opportunity discovery | P1 | §9.4 |
| CUT-31 | Standing responsibilities | P1 | §9.2 |
| CUT-32 | Activation-based contextual attention | P2 | §7.2 |
| CUT-33 | Bitemporal cognitive replay | P2 | §7.3 |
| CUT-34 | Governed curiosity and exploration | P2 | §9.5 |
| CUT-35 | Unified communication channels | P2 | §12.3 |
| CUT-36 | Cognitive drift and fixation detection | P2 | §8.2 |
| CUT-37 | Hibernation and on-demand execution | P2 | §12.6, §3.3 |
| CUT-38 | User-model and agent-model separation | P2 | §3, §4 |
| CUT-39 | Portable learning artifacts | P2 | §11.5 |
| CUT-40 | Superseded by owner decision 2026-12-21 — one agent per project; shared projects post-v1; see §13 | superseded | §13 |
| CUT-41 | Correct cutover acceptance criteria and milestone conflicts | P1 | §15, §16 |
| CUT-42 | Replace composite memory ownership with agent-owned, scoped memory | P1 | §4 |
| CUT-43 | Correct unnecessarily absolute behavioral acceptance criteria | P2 | §16 |
| CUT-44 | Separate provisional implementation defaults from ratified decisions | P2 | §0 |
| CUT-45 | Correct requirement ownership and acceptance-criteria traceability | P2 | §16 |
| CUT-46 | Establish a common user-owned or team-owned persistent agent identity | P1 | §3 |
| CUT-47 | Redefine project agents as scoped manifestations, not independently owned intelligence | P1 | §3 |
| CUT-48 | Define ownership and memory transitions between personal and team projects | P1 | §13 |
| CUT-49 | Extend learning isolation to personal, team and project boundaries | P1 | §6 |
| CUT-50 | Establish agent-to-agent collaboration and information-sharing contracts | P2 | §13 |

---

## 18. ADR binding table

This specification binds to the following decisions by file ID. It does not restate their
content; where a contract here and a bound ADR appear to overlap, the ADR is the decision and
this document is its application to the persistent agent.

| Contract in this document | ADR | Status |
|---|---|---|
| Canonical execution; no competing execution hierarchy; packages supply operations (§10.1) | ADR-121926-d5af | Accepted |
| Run-scoped approval: fail-closed until a real approver principal exists (§10.3) | ADR-121426-1c9d | Accepted |
| One asynchronous interaction contract over canonical durable pauses (§12.3) | ADR-120826-b7f4 | Accepted |
| Project-first composition; no second UI authority (§12.1) | ADR-120326-b51e | Accepted |
| Workshop core protocols: template store, registry, composition runtime, manifest `ui` (§12.1) | ADR-121326-2861 | Accepted |
| Version-pinned operations and portable project configuration (§11.5, §12.4) | ADR-121926-b398 | Accepted |
| Portable operation descriptions with host-enforced transport (§12.4) | ADR-121926-e6f9 | Accepted |
| One governed promotion contract for reusable definitions (§6.3, §11.1, §11.2) | ADR-100126-a9c4 | Accepted |
| A learning promotes on evidence, not on hits (§6.3, §11.2) | ADR-100126-5445 | Accepted |
| Declared DAG execution budgets are canonical policy (§10.6) | ADR-100126-b118 | Accepted |
| Revision-bound convergence and retirement evidence (§14) | ADR-121926-3807 | Accepted |
| Discriminative decision engine and per-user preference learning (§10.6, §11.3) | ADR-121626-ebe5 | Accepted |
| Execution record shape: refused by shape, not by name (§10.5) | ADR-120226-b0d9 | Accepted |
| Verification-aware execution and adaptive routing contracts (§10.4) | ADR-101726-e4bb | Accepted |
| Canonical extension context: least-authority seams over the governed effect plane (§10.1) | ADR-104 | Accepted |
| Signed capability chain for delegated admission (§10.3) | ADR-121426-c8e1 | Accepted (lands with PR #3244) |

Note (resolved 2026-12-21): the signed chain's commit cited `ADR-121426-c8e1` without a file, and
an unrelated, unmerged ADR on the `docs/adr-121426-identity` branch wears the bare id. The chain's
ADR now exists as `ADR-121426-c8e1-signed-workshop-agent-capability-chain.md` (Accepted), landing
with PR #3244; cite it by the full id.

Substrate decisions these build on and this document references without restating: the
canonical execution spine (`Run → NodeRun → Attempt`), the capability chain
(`Capability → Provider → Binding → Invocation`), scoped grants with deny-wins, the canonical
lease-and-fencing contract, and the memory types/dynamics decisions for the record type of
§5.

---

## Appendix — Decision history

Live decisions live in §0.3 (Accepted) and §0.4 (Provisional, each with owner, rationale and
ratification conditions), under the status machine of §0.2. This history preserves
superseded, withdrawn and carried entries for traceability.

| # | Decision | Status | Disposition |
|---|---|---|---|
| OD-1 | Global memory promotion eligibility | Provisional | Carried into §0.4 unchanged in substance |
| OD-2 (prior form) | Hierarchical learning — two levels first (system → project) | Superseded | The ownership-model review's default — system → agent → project (§11.3, §0.4) — supersedes the two-level form |
| OD-3 | Cross-project sharing | Provisional | Carried into §0.4 unchanged in substance |
| OD-4 | Shared-project membership semantics | Superseded | Resolved by the owner decision 2026-12-21 (§0.3): one agent per project; the shared-project agent's owner type is OR-B (§0.4, §13) |
| OD-5 | Milestone placement | Provisional | Carried into §0.4 |
| OD-6 | Post-cutover communication channels | Provisional | Carried into §0.4 (channels: Workshop first; additional adapters Deferred, §0.5) |
| OD-7 | Multi-agent shared projects (CUT-40 / AC-51) | Withdrawn | Superseded by the owner decision 2026-12-21 (one agent per project, §13); AC-51 is retired — new criteria continue from AC-52 |

---

*End of specification.*
