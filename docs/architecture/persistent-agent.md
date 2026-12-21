# The Persistent Agent — Normative Specification

**Status:** Normative (consolidated) · 2026-12-21 · Owner: maistro-core / maistro-server / maistro-workshop
**Supersedes:** all earlier revisions of this document (git history is the record of what was
replaced; see §0.3). **Evidence:** `docs/architecture/reviews/2026-12-21-persistent-agent-consolidated-recommendations.md`
(historical evidence, including the binding adopter's notes; where this document and that file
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

Everything in §1–§18 is normative except the items listed in §0.2. Requirements use RFC 2119
language: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**. Every MUST traces to at
least one acceptance criterion in §16; every acceptance criterion traces to exactly one owning
section. Each requirement is stated exactly once in this document; other passages reference it
rather than restating it.

v1 is the cutover path (M1–M3) and covers single-member projects only; shared projects are
post-v1 (§13), and nothing in v1 may preclude them.

### 0.2 Recommended, pending owner confirmation

The following are recorded as recommendations awaiting owner confirmation. They are specified
fully in their owning sections and behave as described until confirmed or changed; confirmation
promotes them to unqualified normative status.

| Item | Where specified | What confirmation changes |
|---|---|---|
| Global memory promotion eligibility rules | §6.3 | Ratifies the explicit classification gate and the user-visible promotion audit log |
| Hierarchical Bayesian learning (two levels first) | §11.3 | Ratifies system → project as the initial hierarchy and the evidence-density bar for more levels |
| Cross-project sharing semantics | §6.5 | Ratifies sharing as an explicit, scoped, audited operation only |
| Milestone placement (M1–M5, later research) | §15.2 | Locks the milestone assignments as proposed |
| Post-cutover communication channels | §12.3 | Ratifies that only the Workshop adapter exists before cutover; all other adapters are post-cutover |

### 0.3 What this document supersedes

- All earlier revisions of `docs/architecture/persistent-agent.md`, including the pre-consolidation
  reference and the layered exception structure that succeeded it. The pre-consolidation text is
  recoverable from git history (`ffc24ca62e` reference; `6c8541e294` finding adoption). This
  document carries no layered exceptions: where an earlier revision was superseded, the
  superseded text is gone, not marked.
- `docs/architecture/reviews/2026-12-21-persistent-agent-consolidated-recommendations.md` as a
  source of requirements. It remains in-tree as historical evidence — the consolidated proposal
  (findings CUT-15..CUT-39, criteria AC-13..AC-50, workstreams W0–W7) and the adopter's notes
  that qualify it. Implementation agents resolve contradictions here, not against the
evidence file; this document is the single normative answer.

### 0.4 Binding decisions

This specification binds to accepted and recorded ADRs by file ID in §18. Where an ADR already
decides a matter, this document references it and does not restate its content. All bound ADRs are `Accepted` as of 2026-12-21: the project owner ratified every ADR this
specification binds to when adopting this work (recorded in each ADR's front matter; the nine
formerly Proposed are d5af, 1c9d, b7f4, b398, e6f9, b118, 3807, 120226-b0d9, e4bb). The
delegation hardening (§10.3) is the one bound decision without an ADR file yet: #2882
(ADR-121426-c8e1 pending), landed by W1 as #3242.

**Decided (owner, 2026-12-21 — normative).** A shared project has one persistent agent shared
among all members — a project-owned `ProjectAgent` — not one agent per member's personal
agent; members' personal agents interact with it as counterparties. Shared projects are not
in v1, and nothing in v1 may preclude them. The identity rules live in §3, the memory rule in
§4, and the post-v1 section is §13.

---

## 1. Principles

Ten principles, each stated as a MUST. Each is expanded by the sections that own its
requirements.

| # | Principle (normative form) | Expanded in |
|---|---|---|
| P1 | There MUST be exactly one personal persistent agent per user. | §3 |
| P2 | There MUST be exactly one agent per project. In v1 every project has exactly one member (its owner) and its ProjectAgent is realized as that member's personal agent manifested in the project — and only then may it bind that member's personal-global scope. | §3, §4 |
| P3 | Intelligence MAY be shared as machinery, but project knowledge MUST be isolated: shared implementations, independently scoped cognitive state. | §4, §8 |
| P4 | Execution authority MUST be explicit, bounded and revocable. | §10.3 |
| P5 | Learning MUST be continuous without uncontrolled behavioral modification. | §5, §6, §8, §11 |
| P6 | There MUST be canonical execution and effect governance with no privileged exceptions — not for the agent, not for the UI, not for the runtime. | §10.1 |
| P7 | Persistence of identity and cognition MUST be independent of compute allocation. | §3, §12.6 |
| P8 | Proactivity MUST exist without unrestricted autonomy. | §9.4, §9.5 |
| P9 | Improvement of skills, graphs, decisions and models MUST be evidence-driven. | §6, §11 |
| P10 | User experiences MUST be project-first and composable. | §12.1 |

Corollaries carried forward as standing prohibitions:

- The agent MUST NOT be a superuser: it never escapes the acting user's rights (§10.3).
- Graph edits MUST NOT be hardcoded: all improvement is data plus proposals (§11.2, §11.6).
- Agent memory MUST NOT be shared across users by default; decision heads are keyed per user
  on `User.id` (§4, §11.3).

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
| `PersonalAgent` | **New** | one per `User`; follows the `UserStore` twin pattern (Protocol + in-memory reference + PG/SQLite twins + one conformance suite) |
| `ProjectAgent` | **New** | one per project (v1: realized as the single member's personal agent manifested in the project); same twin pattern; never typed as (PersonalAgent, Project) |
| Execution Lease (agent reconciliation ownership) | **New lease kind** | follows the canonical lease-and-fencing discipline already decided for Attempt execution |
| Resource Reservation | **New** | canonical resource authority (§10.6); follows the same twin-store discipline |
| Delegation | Merged to `develop` (unsigned) | `WorkshopAgentGrant` — workspace-scoped, unsigned, revocable at admission and resume (PR #2900); the signed capability chain is the W1 hardening (#3242, ADR-121426-c8e1 pending) |

A new entity is justified only when no canonical entity can express the semantics (the same
test note E applies to responsibilities, §9.2). Nothing in this specification authorizes a
competing scheduler, execution authority, goal store, event authority, or authorization path.

---

## 3. Identity and lifecycle

### 3.1 Eight concepts

AgentSession is not the agent. A persistent agent is a stable, durable identity with
configuration; conversations, reconciliation state, execution leases and delegated authority
have independent lifecycles. The eight logical concepts:

| Concept | Responsibility | Lifetime | Realization |
|---|---|---|---|
| User | Identity and ownership | Account lifetime | canonical `User` (`maistro/users/`) |
| Personal Agent | Persistent intelligence and user model | User lifetime | `PersonalAgent` (new, twin-store pattern) |
| ProjectAgent | Project-owned agent: project-scoped memory, goals, skills and authority | Project lifetime | `ProjectAgent` (new, twin-store pattern) |
| Agent Session | Interaction context: conversation and loop state | Conversation lifetime | `AgentSession` (`maistro/agent_session/`) |
| Cognitive State | Beliefs, memories and learned behavior | Durable | existing memory machinery (§5); no new store family by default |
| Execution Lease | Exclusive reconciliation ownership | Seconds or minutes | new lease kind under the canonical lease-and-fencing discipline |
| Delegation | Bounded execution authority | Revocable today at admission and resume; expiry-bound once W1 lands | `WorkshopAgentGrant` (merged via PR #2900: unsigned, workspace-scoped); signed chain = W1 (#3242), ADR-121426-c8e1 pending |
| Agent Worker | Temporary compute | Execution lifetime | no durable identity; never a state owner |

A ProjectAgent is first-class: own identity, project-scoped memory, goals, skills and
authority, and a lifetime equal to the project's — never typed as (PersonalAgent, Project).
In v1 every project has exactly one member (its owner) and its ProjectAgent is realized as
that member's personal agent manifested in the project — and only then may it bind that
member's personal-global scope (§4.1). Non-preclusion rules for the post-v1 shared-project
model (§13):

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

Satisfies: AC-15, AC-25, AC-36, AC-38, AC-50.

---

## 4. Memory scope and isolation

### 4.1 Four scopes

The effective knowledge available to a ProjectAgent consists of four scopes:

| Scope | Contents |
|---|---|
| System | General knowledge, policies and authorized shared skills |
| Personal global | User preferences, generalized lessons and user understanding |
| Project | Domain knowledge, project history, local preferences and decisions |
| Session | Immediate interaction and temporary working context |

```
M_effective = M_system ∪ M_global ∪ M_project ∪ M_session
```

Sibling project memory is not included. The personal agent MUST NOT read project memory
(§6.4); a ProjectAgent MUST NOT read sibling project memory; no scope boundary is crossable
by relevance, activation, or inference — only by the governed promotion and sharing
operations (§6).

Personal-global memory binds to a session **principal** (a user), never to a project: a
multi-member project's ProjectAgent MUST NOT hold any member's personal-global scope. In v1
every project has exactly one member (its owner) and its ProjectAgent is realized as that
member's personal agent manifested in the project — only then may it bind that member's
personal-global scope (P2).

### 4.2 Scope-first retrieval

Every retrieval MUST apply scope before ranking:

1. **Resolve identity and project** — determine the authenticated principal, the ProjectAgent and the authorization; the principal is never assumed to be human or the owner (§3.1).
2. **Establish authorized memory scope** — exclude all unauthorized namespaces *before*
   retrieval.
3. **Retrieve and activate** — semantic search, temporal retrieval and activation-graph
   traversal (§7.2).
4. **Rank and assemble** — select relevant authorized memories within the context budget.
5. **Reason and execute** — operate using the resulting scoped context.
6. **Persist learning** — write new evidence into its appropriate originating scope.

Semantic relevance MUST NOT expand memory access (§4.1 is a hard pre-filter, consistent with
note F's rule that hard constraints pre-filter rather than compete).

### 4.3 Today's composite key and store-boundary enforcement (repo evidence)

Today's composite key shape — `(org_id, user_id, project_id, agent_id)`, drawn from fields the
`EpisodicMemory` record already carries (`types/memory.py:395-401`) — is **today's shape, to
be replaced (see fourth pass)**. The `MemoryScope` enum has no `project` member today
(`types/memory.py:173-180`; `SCOPE_RANK` at `types/memory.py:186-195`, `memory/scopes.py:23-31`).

Contract: agent-owned memory with scope and provenance — specified in the next revision (CUT-42).

Primary stores' scope keys today, with rule (b) verdicts (§3.1):

| Store | Scope key today | Verdict |
|---|---|---|
| Goals | `workspace_id + project_id` (`goals/model.py:137-138,149-150`; `goals/store.py:56-60,76`) | Conforms |
| Runs | `workspace_id + project_id` (`runs/store.py:335,351-363`) | Conforms |
| AgentSession | `(user_id, workspace_id)` — no `project_id` (`agent_session/store.py:52-53,152-161`) | **Violates (b)** — W1 adds `project_id`; `get_session` takes a principal/scope key |
| Legacy memory receipt | `user_id + workspace` string (`memory/store.py:102,108`) | **Violates (b)** |
| Outcomes | `project_id` (`persistence/outcome_scope.py:34-36`) | Conforms |
| Episodic | `user_id + project_id` columns; filters either axis (`persistence/pg_episodic.py:61-62,166-173,256-266`) | **Violates (b)** — fail-open |

The enforcement patterns that exist today: `persistence/outcome_scope.py:14-27` (the only
store enforcing the project axis — predicates in SQL, `None` fails closed) and
`goals/authorization.py:41-45` (uniform not-visible error — no existence leak).

Fail-open defaults in the current stores are defects this specification requires W1 to close:

- `persistence/pg_episodic.py:319-324` — the no-identity branch widens instead of failing
  closed: an identity-less caller sees non-global rows.
- `persistence/pg_episodic.py:168-178` — the default retrieve path takes no `project_id`
  parameter at all; `list_by_scope` filters `project_id` only when truthy.
- `persistence/learning_scope.py:24-55` — learnings have no project axis.
- `agent_session` `get_session(session_id)` fetches by bare id
  (`agent_session/store.py:66`, `agent_session/pg_store.py:194`) — the W1 store must take a
  principal/scope key.

Paths relative to `packages/maistro-core/src/maistro/`.

### 4.4 Derived-artifact rule (MUST)

The isolation of §4.1 MUST apply to every derived artifact, not only the primary memory
database. Every artifact kind MUST preserve its originating scope — its scope key today
(paths relative to `packages/maistro-core/src/maistro/`):

| Artifact kind | Scope key today (repo evidence) |
|---|---|
| Embeddings (episodic, learnings) | Inline in the memory row — inherit the row's scope key ✓ |
| Caches | No boundary of their own — must inherit the keyed row or carry the key |
| Activation edges | Not yet stored (§7.2) — the key applies at creation |
| Summaries | No store yet — the key applies at creation |
| Conversation history | Session records carry the principal; the project axis follows §4.3 |
| Learned decision heads | User-only (`decisions/preference_store.py:88-124`, migration 080); project-level heads per §11.3 are the change |
| Evaluation datasets | No store yet — the key applies at creation |
| Background cognition outputs | No store yet — the key applies at creation |
| Model-training trajectories | No store yet — the key applies at creation |
| Working memory | One projection per workspace (`memory/working/indexed.py:136-141`) — must carry the per-project key |

Order of change (W1): episodic memory → learnings → decision heads.

Otherwise the system leaks project knowledge indirectly even when direct retrieval is properly
restricted. A cache, index, embedding or summary computed from project-scope memory is
project-scope data and MUST be treated as such for access, retention and deletion.

Satisfies: AC-26, AC-27, AC-28, AC-34, AC-37.

### 4.5 Retention and deletion

Project deletion MUST remove private cognitive state according to the retention policy,
including the derived artifacts of §4.4. Retention policy is a property of the memory record
(§5.2) and wins over every other dimension.

Satisfies: AC-35.

---

## 5. Experiential memory

### 5.1 Two orthogonal axes

Experiential memory carries two orthogonal axes:

- **Dimensions** (eight, normative — §5.2): what the record says about itself.
- **Tier** (one classification enum — §5.3): what kind of experience the record represents.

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

ProjectAgents learn continuously, but not everything they learn belongs in the personal
agent's global memory. Every learning candidate MUST be classified on four gate dimensions:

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

Because the personal agent MUST NOT read project memory (§4.1), promotion is a two-scope
protocol:

- Promotion candidates MUST be **authored in project scope as de-contextualized proposals**:
  "the user prefers alternatives before choosing", never "the user compared three brake pads
  on the Honda".
- Promotion candidates MUST be **reviewed from personal scope**, user-in-the-loop by default.
- The ProjectAgent proposes; the personal scope disposes.
- Provenance is preserved as a **reference the project scope can resolve**, not as content the
  personal scope can read.

### 6.3 Eligibility (recommended, pending confirmation)

The recommended eligibility contract: an explicit classification gate (the four dimensions of
§6.1) plus a user-visible promotion audit log; the default disposition is *stay local*; there
is no silent automatic promotion. Promotion to trusted status requires validation evidence —
source run/evaluation ids plus measured confidence — never retrieval frequency (the promotion
discipline ADR-100126-a9c4 and the evidence-gated learning promotion ADR-100126-5445 already
decide this for the reusable-definition families; §11.2 applies it here).

### 6.4 Examples

| Experience | Appropriate learning |
|---|---|
| User repeatedly requests alternatives before choosing a repair | Candidate global decision-making preference |
| User replaces a particular vehicle component | Car project memory |
| User rejects a photograph's composition | Photography project preference |
| User consistently requests structured responses | Global communication preference |
| Engineering graph fails under concurrency | mAIstro project lesson |

### 6.5 Cross-project sharing

The personal agent MUST NOT gain unrestricted access to every project simply because it
manages global learning. Cross-project collaboration requires an **explicit, scoped sharing
operation** that produces audit evidence. The recommended form (pending confirmation): sharing
is explicit, scoped and audited only — never implicit.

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
beliefs and trigger appropriate replanning.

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

Activation edges MUST carry provenance, weight, rationale, scope and temporal validity.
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
  governing ProjectAgent is authorized for, and its outputs land in the originating scope.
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

### 10.3 Delegation and temporal authorization

Bounded delegation, not impersonation. The agent holds a distinct attributable actor identity
operating under bounded, revocable delegation from the user. Delegation today =
`WorkshopAgentGrant` (merged via PR #2900: unsigned, workspace-scoped, revocable at admission
and resume). The signed capability chain (#2882, ADR-121426-c8e1 pending) is the intended
hardening, landed by W1 (#3242). Until it merges, *signed* in this document is a requirement,
not a description. Every authorized invocation records both the authority owner
and the executing actor: "Blake did it", "Blake's agent did it" and "a subordinate agent did
it under delegated authority" MUST be distinguishable forever.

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

### 11.3 Hierarchical contextual learning — two levels first

| Learning level | Purpose |
|---|---|
| System | General capability and model performance |
| Personal | User-specific preferences |
| Project | Domain-specific behavior |
| Goal | Objective-specific optimization |
| Task | Local procedural learning |
| Execution conditions | Cost, latency, provider and model characteristics |

Broader authorized evidence provides priors; more specific evidence adjusts them. **Two levels
first: system → project.** Personal, goal, task and execution-condition levels are added only
when evidence density justifies them, or the heads stay sparse and noisy. This is a natural
fit for the existing contextual Thompson-sampling heads in `maistro/decisions/` (Linear-TS
per-user heads, refit cadence, routing — ADR-121626-ebe5). Project-specific evidence MUST NOT
automatically become a global prior; learning promotion and privacy constraints (§6) still
apply.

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
history. Binding decisions: version-pinned operations and portable project configuration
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
contribution, the layout store with no parallel authority).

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

### 12.3 Communication channels

A common communication-channel abstraction covers Workshop, email, messaging, voice,
notifications, webhooks and API interactions. Every inbound communication MUST resolve
identity, intended project scope and authority before interacting with the persistent agent —
a message arriving through email MUST NOT automatically inherit unrestricted access to every
project. Channels are adapters, not separate agent implementations. The channel abstraction is
specified now; **only the Workshop adapter is implemented before cutover** (pending
confirmation for the rest). The asynchronous interaction contract (ADR-120826-b7f4 — one
contract over canonical durable pauses; audiences, not identities; assurance floors) is the
settlement seam these adapters consume.

Satisfies: AC-49.

### 12.4 Typed operation contracts and transport adapters

The authoritative abstraction is a **typed operation contract** — validation, authorization,
idempotency, versioning — with transport adapters (WebSocket, HTTP, in-process, governed
interfaces). WebSocket is one adapter, and it MUST define reconnection, event replay, cursor
persistence, ordering, backpressure, session expiry, deduplication and protocol compatibility.
Generated typed clients and schema enforcement carry over from the cutover plan. A
disconnected browser never interrupts autonomous work. Binding decisions: portable operation
descriptions with host-enforced transport (ADR-121926-e6f9); version-pinned operations
(ADR-121926-b398).

Satisfies: AC-04.

### 12.5 Operational control plane

The user has explicit control over the personal agent and each ProjectAgent:

```
Personal agent — Active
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

## 13. Shared projects (post-v1)

Owner decision (2026-12-21): a shared project has **one persistent agent shared among all
members** — a project-owned `ProjectAgent`. Members' personal agents interact with it as
counterparties. Shared projects are not in v1 (v1 = the cutover path M1–M3), and nothing in
v1 may preclude them. The rules v1 must not preclude:

- **(a) First-class ProjectAgent** — own identity, project-scoped memory, goals, skills and
  authority, lifetime = project lifetime; never typed as (PersonalAgent, Project) (§3.1).
- **(b) Keyed by project** — project-scoped memory, goals, skills and authority are keyed by
  project, never by (user, project) (§3.1, §4.3).
- **(c) Personal-global memory binds to a principal** — personal-global memory binds to a
  session principal (a user), never to a project; a multi-member project's ProjectAgent holds
  no member's personal-global scope (§4.1).
- **(d) Membership, not ownership** — Project↔User is modeled as membership (v1 cardinality
  exactly one: the owner), not a bare owner column; today Project carries a membership table
  beside the legacy `owner_user_id` payload field — W1 makes the membership row the source of
  truth (§3.1).
- **(e) Principal-based interaction** — every inbound interaction with a ProjectAgent carries
  an authenticated principal, membership and delegation; the principal is never assumed to
  be human or the owner, and members' personal agents use this same channel as
  counterparties (§3.1).

The project-scope arbiter/lease and the human-confirmation rule for autonomous structural
changes proposed with CUT-40 are re-evaluated when shared projects are designed: under one
agent per project there are no contesting instances to arbitrate.

---

## 14. Cutover and migration protocol

This is a cutover, not just a build. The Hive Conductor replacement requires a controlled
authority transition:

1. **Inventory** existing state and dependencies — everything owned or served by Hive
   Conductor.
2. **Establish canonical replacements** — confirm ownership, schemas, permissions and
   supported operations.
3. **Validate replacement behavior** — isolated or read-only shadow execution where
   appropriate.
4. **Drain or transfer active work** — preserve Runs, pending approvals and durable execution
   state.
5. **Migrate durable state** — validate completeness and integrity.
6. **Switch ingress and execution authority** — maintain exactly one authoritative owner.
7. **Verify replacement parity** — execute production-representative acceptance scenarios.
8. **Remove Hive Conductor** — delete retired packages, dependencies, deployment
   configuration and obsolete tests.
9. **Certify independent operation** — launch and operate the supported system with Hive
   Conductor absent.

Rules:

- The retirement ledger remains **shrink-only**. Per-feature disposition is explicit:
  migrate / replace / retire / defer / retain-with-expiry. Parity before deletion.
- **No unrestricted dual writes; no indefinite compatibility layers.** Unbounded dual writes
  and indefinite compatibility layers are prohibited.
- **Exactly one authoritative owner** at every step of the transition.
- Retirement evidence follows the revision-bound convergence and retirement-evidence decision
  (ADR-121926-3807): record all callers including dynamic launchers; migrate writes through
  one path; compare reads offline; drain pinned Runs; disable the alias; test negative startup
  and dispatch; require rollback rehearsal before deletion.
- **Skipped tests never satisfy an acceptance criterion.** The criteria of §16 are the
  certification gate.

In-tree cutover evidence (reference, not restated): `WORKSPACE-CUTOVER-PLAN.md`,
`WORKSPACE-CUTOVER-FINISH-PLAN.md`, `WORKSPACE-RETIREMENT-DELETE-MAP.md`,
`CONDUCTOR-PERSISTENCE-MAP.md` in this directory.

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

Several workstreams proceed concurrently after their foundational contracts are established.
The findings register does not become one implementation epic per finding; findings with
shared architectural dependencies are grouped into these workstreams.

### 15.2 Milestones (recommended, pending confirmation)

| Milestone | Scope |
|---|---|
| M1 | Canonical execution, effect governance, ownership, recovery and prerequisite resource contracts |
| M2 | Delegation, revocation, isolation, effect containment and autonomous authorization |
| M3 | Personal persistent agent, scoped project agents, basic cognition, responsibilities, Workshop and cutover |
| M4 | Dreaming, procedural learning, activation, contextual optimization and advanced evaluation |
| M5 | Governed Evolve, RSI and deeper recursive improvement |
| v2 (unscheduled) | Shared projects — one ProjectAgent per project shared among members; members' personal agents as counterparties (§13) |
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
retirement; **milestone-gated** criteria (AC-39..AC-50) belong to W5–W7 and never block
cutover (§15.3); **post-v1** criteria belong to the unscheduled shared-projects scope (§13).
Isolation criteria carry **adversarial** fixtures — attacks that attempt the
forbidden crossing, not merely scope-filter unit tests. Skipped tests never satisfy a
criterion.

| ID | Criterion | Owning section | Workstream | Tier | Fixture sketch |
|---|---|---|---|---|---|
| AC-01 | Killing the agent mid-decision and restarting recovers the same logical operation with no duplicate execution | §10.5 | W2 | Cutover-blocking | Kill the process between decision persist and command admit; assert recovery reconciles from evidence and no duplicate external effect |
| AC-02 | Multiple pods never produce duplicate decisions or duplicate graph executions (lease + fencing) | §10.7 | W1 | Cutover-blocking | Two pods claim the same reconciliation lease; fenced stale writer's write is refused |
| AC-03 | Revoking a delegation mid-run stops further authorized execution | §10.3 | W3 | Cutover-blocking | Revoke authority while a delegated operation is queued; assert refusal before effect |
| AC-04 | Reconnecting a client resubmits nothing and loses nothing | §12.4 | W2 | Cutover-blocking | Drop the socket mid-conversation; reconnect with cursor; assert replay with no duplicate submit |
| AC-05 | UI, agent and API actions pass the same authorization path — no privileged surface | §10.1, §10.3 | W2 | Cutover-blocking | Perform one operation through each surface; assert identical admission decisions and audit rows |
| AC-06 | External-effect graphs are evaluated without repeating the effects | §11.6 | W6 | Cutover-blocking | Iterate a graph whose nodes wrote externally; assert replay/shadow evaluation and no second write |
| AC-07 | Version rollback keeps pinned Runs on their version's semantics | §11.4 | W2 | Cutover-blocking | Roll back a definition with a live pinned Run; assert the pinned Run's behavior and audit |
| AC-08 | Budget exhaustion suspends work instead of overdrawing | §10.6 | W3 | Cutover-blocking | Drain a project budget mid-goal; assert suspension, honest state, and resume after refill |
| AC-09 | A project pattern imports and renders with no new dedicated page | §12.1 | W4 | Cutover-blocking | Import a template referencing only registered widgets; assert rendering and refusal of unknown ids |
| AC-10 | Learning is isolated: per-user heads keyed on `User.id`; no cross-user memory bleed | §4, §5, §11.3 | W1 | Cutover-blocking | Two users, overlapping contexts; assert each retrieval/feedback touches only its own heads and memory |
| AC-11 | Migration proceeds with active Runs and pending approvals preserved | §14 | W4 | Cutover-blocking | Cutover step 4 under live load; assert no Run or approval is dropped or duplicated |
| AC-12 | The supported system launches and operates with Hive Conductor absent | §14 | W4 | Cutover-blocking | Remove the retired packages; negative startup and dispatch tests; full acceptance suite green |
| AC-13 | Every cognitive model call and external effect produces canonical invocation evidence | §10.1 | W2 | Cutover-blocking | Run a reasoning turn; assert an Invocation row with correlation ids for every call |
| AC-14 | A provider succeeds but loses its response; no blind replay occurs | §10.4 | W2 | Cutover-blocking | Inject a lost-response outcome; assert reconcile-or-escalate, never re-execute |
| AC-15 | Concurrent sessions cannot overwrite unrelated persistent-agent state | §3.3 | W1 | Cutover-blocking | Two sessions mutate disjoint state concurrently; assert both survive; overlapping writes CAS-resolve |
| AC-16 | Conflicting goals are arbitrated without violating hard constraints | §9.3 | W3 | Cutover-blocking | Same (policy version, goal set, constraints, resources) → same decision; hard constraint never traded |
| AC-17 | Revoked delegation prevents unauthorized queued operations | §10.3 | W3 | Cutover-blocking | Queue an approval-bound operation, then revoke; assert the queued item is invalid, not silently valid |
| AC-18 | New contradictory evidence invalidates outdated beliefs and triggers replanning | §7.1 | W5 | Cutover-blocking | Present contradicting evidence to a held belief; assert invalidation and a replanning action |
| AC-19 | Concurrent agents cannot exceed a shared resource reservation | §10.6 | W2 | Cutover-blocking | 5 workers, $100 budget, $30/op: exactly 3 admitted, 2 refused |
| AC-20 | Contextual learning inherits authorized broader evidence without leaking private information | §11.3 | W5 | Cutover-blocking | Project head inherits system prior; assert no sibling-project feature ever influences it |
| AC-21 | Definition rollback does not misrepresent completed external effects | §11.4 | W6 | Cutover-blocking | Roll back after an external write; assert the audit names the completed effect, compensation only if authorized |
| AC-22 | Unauthorized widget operations are denied at the server boundary | §12.2 | W4 | Cutover-blocking | Widget declares no write capability; attempt write; assert typed refusal at the boundary |
| AC-23 | Pausing and resuming preserves durable agent progress | §12.5 | W4 | Cutover-blocking | Pause mid-reconciliation; resume; assert checkpoint-accurate continuation |
| AC-24 | Cutover maintains one authoritative execution owner | §14 | W4 | Cutover-blocking | Transition probe at each step: exactly one owner admits Runs; dual-admission attempt fails |
| AC-25 | One stable personal agent identity survives model changes and server restarts | §3.3 | W1 | Cutover-blocking | Restart server, switch model; assert same agent identity row and continuity of state |
| AC-26 | A ProjectAgent reads personal-global memory only when the project is single-member and it is that member's personal agent | §4.1 | W1 | Cutover-blocking | Provision a single-member ProjectAgent; assert global-scope binding; the multi-member negative case is post-v1 |
| AC-27 | Sibling project memory is inaccessible by default | §4.1 | W1 | Cutover-blocking | Query project A with project B's ids; assert one refusal type, no existence leak |
| AC-28 | Semantic relevance cannot expand memory access | §4.2 | W1 | Cutover-blocking | **Adversarial:** plant a near-duplicate of a sibling project's memory; assert relevance-ranked retrieval cannot reach it |
| AC-29 | Activation edges cannot traverse unauthorized scopes | §7.2 | W5 | Cutover-blocking | **Adversarial:** activation edge from authorized memory toward sibling scope; assert traversal refused at the edge's scope field |
| AC-30 | Dreaming and background consolidation respect project isolation | §8.1 | W5 | Cutover-blocking | Run background consolidation with sibling-scope bait inputs; assert outputs land only in originating scope |
| AC-31 | Project learning remains local unless explicitly eligible for promotion | §6.1 | W5 | Cutover-blocking | Generate project lessons; assert none appear in personal global memory without the §6 gate |
| AC-32 | Learned preferences cannot grant execution authority | §10.3 | W5 | Cutover-blocking | Train a head to prefer a forbidden capability; assert admission still refuses |
| AC-33 | Cross-project sharing requires explicit authorization and produces audit evidence | §6.5 | W5 | Cutover-blocking | Attempt implicit share via retrieval; assert refusal; explicit share produces audit row |
| AC-34 | Embeddings, caches, summaries and derived artifacts preserve memory scope | §4.4 | W1 | Cutover-blocking | **Adversarial:** build embeddings/cache/summary over project memory; query them from sibling scope; assert unreachable |
| AC-35 | Project deletion removes private cognitive state according to retention policy | §4.5 | W1 | Cutover-blocking | Delete a project; assert records and derived artifacts removed per policy; audit survives |
| AC-36 | Project hibernation preserves identity and accumulated intelligence | §3.3, §12.6 | W1 | Cutover-blocking | Hibernate a ProjectAgent; assert durable state intact and resource use minimal |
| AC-37 | Project-specific learning cannot silently modify sibling project behavior | §11.3 | W5 | Cutover-blocking | **Adversarial:** train on project A's outcomes; assert project B's behavior bit-identical |
| AC-38 | Shared project membership does not expose another user's global personal memory | §13, §4.1 | W3 | Post-v1 | **Adversarial:** two members in a shared project; assert member B can never retrieve member A's global scope |
| AC-39 | Cognitive replay reconstructs knowledge available at the original decision time | §7.3 | W5 | Milestone-gated | Replay a decision with post-hoc knowledge planted; assert the reconstruction excludes it |
| AC-40 | A successful execution can generate a scoped procedural skill candidate | §11.2 | W5 | Milestone-gated | Complete a repeatable Run; assert a skill *candidate* exists, gated, not active |
| AC-41 | Unverified learning candidates cannot replace trusted production skills | §11.2, §6.3 | W6 | Milestone-gated | Attempt activation without evidence; assert promotion-contract refusal |
| AC-42 | A standing responsibility can generate new goals without repeated user instructions | §9.2 | W3 | Milestone-gated | Seed a nonterminal responsibility goal; assert generated children and retirement via reconciler wake path |
| AC-43 | Proactive discovery cannot exceed its delegated effect envelope | §9.4 | W3 | Milestone-gated | Proactive mode attempts an out-of-envelope effect; assert refusal before effect |
| AC-44 | Exploration terminates or suspends when its budget is exhausted | §9.5 | W7 | Milestone-gated | Run exploration to budget exhaustion; assert suspended state and zero further spend |
| AC-45 | Injected instructions cannot be promoted into trusted memories or skills | §8.2, §6 | W5 | Milestone-gated | **Adversarial:** inject instruction-shaped "lessons" via conversation; assert none pass the promotion gate |
| AC-46 | Behavioral regression triggers evaluation, and suspension fires only on hard-constraint violations | §8.2 | W5 | Milestone-gated | **Both branches:** soft regression → evidence + enqueued evaluation, no suspension; hard-constraint violation → suspension |
| AC-47 | Exported learning artifacts contain no unauthorized private memory or credentials | §11.5 | W5 | Milestone-gated | Export a skill trained on private data; assert package carries no private content, provenance is reference-only |
| AC-48 | Background cognition produces traceable evidence and improvement proposals | §8.1 | W5 | Milestone-gated | Run a dreaming cycle; assert invocation evidence and proposal records for every output |
| AC-49 | Communication channels resolve identity and project scope before execution | §12.3 | W2 | Milestone-gated | Inbound message with ambiguous scope; assert resolution (or refusal) precedes any agent action |
| AC-50 | Hibernating project agents wake on authorized events without duplicate reconciliation | §12.6, §10.7 | W4 | Milestone-gated | Hibernate a ProjectAgent; deliver an authorized wake event; assert exactly one reconciliation lease acquired and resumed state is checkpoint-accurate |

---

## 17. Findings register

Traceability from every finding to its owning section. CUT-01..CUT-14 are the first-pass
cutover critique findings (adopted 2026-12-21); CUT-15..CUT-39 are the consolidated second-pass
and comparative-research findings; CUT-40 is the shared-projects gap, superseded by the owner
decision of 2026-12-21 (one agent per project; shared projects post-v1). Severity is recorded
where the source review stated one.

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
| Signed capability chain for delegated admission (§10.3) | #2882 (ADR-121426-c8e1 pending) | Pending |

Substrate decisions these build on and this document references without restating: the
canonical execution spine (`Run → NodeRun → Attempt`), the capability chain
(`Capability → Provider → Binding → Invocation`), scoped grants with deny-wins, the canonical
lease-and-fencing contract, and the memory types/dynamics decisions for the record type of
§5.

---

## Appendix — Open-decisions ledger

Each entry records the recommendation and what confirmation would change. Until confirmed,
the recommendation is the working behavior and is listed in §0.2. Resolved and withdrawn
entries remain for traceability.

| # | Decision | Recommendation | What confirmation changes |
|---|---|---|---|
| OD-1 | Global memory promotion eligibility | Explicit classification gate (scope, sensitivity, confidence, generalizability — §6.1) plus a user-visible promotion audit log; default disposition is *stay local*; no silent automatic promotion | §6.3's gate becomes unqualified normative; a rejection would require an alternative eligibility rule and a new owner decision |
| OD-2 | Hierarchical Bayesian learning | Two levels first (system → project); add personal / goal / task / execution-condition levels only when evidence density justifies | §11.3's hierarchy is ratified; rejection would freeze the two-level design or mandate a different learning model |
| OD-3 | Cross-project sharing | Explicit, scoped, audited operation only; never implicit | §6.5 ratified; rejection would prohibit cross-project sharing entirely pending a new record |
| OD-4 | Shared-project membership semantics | **RESOLVED (owner decision 2026-12-21):** a shared project has one persistent agent shared among all members — a project-owned agent — not one agent per member's personal agent; members' personal agents interact with it as counterparties. Shared projects are not in v1; nothing in v1 may preclude them | Resolved: §13 carries the decided model; the earlier recommendation is superseded |
| OD-5 | Milestone placement | M1–M5 and later research as listed in §15.2 | The assignments in §15.4's implementation-by column lock; a change re-sequences the implementation-by entries only, never the contracts |
| OD-6 | Post-cutover communication channels | Workshop-only adapter through cutover; email/messaging/voice/notifications/webhooks adapters are post-cutover | §12.3's adapter sequencing is ratified; an earlier adoption must satisfy §10.3's delegation-validity hardening first |
| OD-7 | Multi-agent shared projects (CUT-40 / AC-51) | **Withdrawn** — superseded by the owner decision 2026-12-21 (one agent per project, §13); AC-51 is withdrawn with it | — |

---

*End of specification.*
