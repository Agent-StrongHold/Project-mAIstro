# Persistent Agent — Ownership Model Review (2026-12-21)

**Status:** historical evidence (CUT-15 convention). Submitted by the project owner 2026-12-21 against
mAIstro revision `94c9c8fe96d` (PR #3196). Adopted in full as the basis for the fourth revision of
`docs/architecture/persistent-agent.md`, qualified only by the *Adopter's notes* at the end. Where the
specification and this file disagree, the specification wins and this file is stale.

> **Reading note.** Recorded verbatim; tables restored from flattened rows, diagrams as fenced ASCII.
> CUT-41..45 continue the second-pass register; CUT-46..50 are new identifiers proposed by this review.

---

The previous 39 findings have been incorporated into the consolidated specification. We do not need to
reopen the entire architectural review.

However, the clarification that **agents own memories, users or teams own agents, and projects provide
contextual boundaries** changes several foundational assumptions in the revised specification.

The remaining work falls into three categories: architectural corrections, specification corrections
and implementation verification.

## 1. Remaining architectural and specification findings

| ID | Severity | Required change |
|---|---|---|
| CUT-41 | P1 | Correct cutover acceptance criteria and milestone conflicts. |
| CUT-42 | P1 | Replace the composite memory ownership model with agent-owned, scoped memory. |
| CUT-43 | P2 | Correct unnecessarily absolute behavioral acceptance criteria. |
| CUT-44 | P2 | Separate provisional implementation defaults from ratified decisions. |
| CUT-45 | P2 | Correct requirement ownership and acceptance criteria traceability. |
| CUT-46 | P1 | Establish a common user-owned or team-owned persistent agent identity. |
| CUT-47 | P1 | Redefine project agents as scoped manifestations rather than independently owned intelligence. |
| CUT-48 | P1 | Define ownership and memory transitions between personal and team projects. |
| CUT-49 | P1 | Extend learning isolation to personal, team and project boundaries. |
| CUT-50 | P2 | Establish agent-to-agent collaboration and information-sharing contracts. |

## 2. Detailed architectural corrections

### CUT-41: Correct milestone and cutover dependencies — P1, immediate specification correction

The current specification incorrectly makes several advanced cognitive capabilities prerequisites for
Hive Conductor retirement.

| AC | Capability | Correction |
|---|---|---|
| AC-18 | Belief revision and replanning | M4 implementation |
| AC-20 | Hierarchical contextual learning | M4 implementation |
| AC-29 | Activation graph isolation | Enforce when activation is introduced |
| AC-30 | Dreaming isolation | Enforce when dreaming is introduced |
| AC-31 | Memory promotion | Default to local-only until promotion exists |
| AC-33 | Cross-project sharing | Default to prohibited until implemented |
| AC-37 | Learning isolation | Basic isolation in v1; advanced learning tests in M4 |

The distinction must be between establishing a contract and implementing the capability that consumes
it. Acceptance criteria:

- Every cutover-blocking criterion has an implementation workstream within the cutover milestones.
- Unimplemented optional capabilities fail closed.
- Introducing an advanced capability activates its corresponding security and behavioral gates.
- Hive Conductor retirement does not depend on advanced dreaming, exploration or hierarchical learning.

### CUT-42: Agent-owned memory — P1, v1 foundational architecture

Memory belongs to the persistent agent. The agent's owner is either a user or a team. Projects,
sessions and global memory are contextual scopes, not independent memory owners.

The existing proposed key `MemoryScopeKey(org_id, user_id, project_id, agent_id)` should be replaced
with a scope-aware representation that distinguishes ownership from access and provenance:

```yaml
memory:
  id: memory-001
  org_id: org-001
  agent_id: agent-001
  scope:
    type: project
    project_id: project-001
  provenance:
    contributors:
      - principal_id: user-001
      - principal_id: user-002
    evidence_refs: []
```

| Memory scope | Required ownership | Additional context |
|---|---|---|
| Personal global | User-owned agent | Global |
| Personal project | User-owned agent | Project ID |
| Team global | Team-owned agent | Global |
| Team project | Team-owned agent | Project ID |
| Session | Agent | Authorized parent scope and session |
| System knowledge | System namespace | Applicable policy |

User identity remains important for authorization, attribution and provenance, but it is not the
primary memory ownership key. Acceptance criteria:

- Every agent memory has an authoritative agent owner.
- Scope-specific validation fails closed.
- Global memory does not require a project identifier.
- Project memory requires a valid project scope.
- Multiple contributors can contribute to the same memory.
- Membership changes do not require rewriting memory ownership.
- Retrieval cannot cross unauthorized agent or project boundaries.
- Derived artifacts preserve ownership and scope.

### CUT-43: Correct behavioral verification requirements — P2, immediate specification correction

The specification currently requires some stochastic agent behavior to remain bit-identical. That is
not the appropriate invariant.

| Existing requirement | Corrected requirement |
|---|---|
| Project B behavior remains bit-identical after project A learns | Unauthorized project A evidence cannot influence project B's cognitive state or inputs. |
| Identical inputs always produce identical agent decisions | Deterministic policy enforcement; stochastic reasoning remains within permitted constraints. |
| Cognitive replay reconstructs identical reasoning | Reconstruct the evidence, configuration and context available at decision time. |
| Rollback restores previous behavior | Restore the versioned configuration and verify behavior against defined evaluation tolerances. |

Acceptance: security invariants are deterministic and absolute; model-quality invariants use
statistical evaluation, controlled fixtures and explicit tolerances.

### CUT-44: Ratification and provisional defaults — P2, immediate specification correction

| Decision status | Meaning |
|---|---|
| Proposed | Under consideration |
| Provisional | Explicitly authorized temporary implementation default |
| Accepted | Normative architectural decision |
| Superseded | Replaced by a subsequent decision |
| Deferred | Not required for the current milestone |

An engineering agent should not interpret an unratified recommendation as permanent architectural
authority. Every provisional decision should have an accountable owner, rationale and conditions for
ratification or replacement.

### CUT-45: Acceptance criteria traceability — P2, immediate specification correction

Each acceptance criterion needs one accountable owner, even when several architectural components
contribute to satisfying it. Recommended traceability chain:

Accepted ADR → Normative requirement → Owning specification → Acceptance criterion → Implementation
issue → Executable verification → Revision-bound evidence.

Supporting specifications and dependencies are recorded separately. A closed issue, passing CI job or
linked test must not automatically establish that the intended behavior has been verified.

### CUT-46: Common persistent agent identity — P1, v1 schema; team functionality post-v1

Replace the assumption that personal agents and project-owned agents are fundamentally different
intelligence entities.

```yaml
persistent_agent:
  id: agent-001
  org_id: org-001
  owner:
    type: user   # or team
    id: owner-001
  configuration_ref: config-001
```

The ownership reference must be validated against a canonical user or team identity.

| Concept | Responsibility |
|---|---|
| PersistentAgent | Durable intelligence identity |
| PersonalAgent | User-owned persistent agent |
| TeamAgent | Team-owned persistent agent |
| ProjectAgentInstance | Contextually scoped manifestation |
| AgentSession | Conversation and interaction state |
| AgentWorker | Temporary execution resource |

Acceptance criteria:

- Every user has one stable personal persistent agent.
- The model supports team-owned persistent agents without requiring a separate intelligence architecture.
- An agent has exactly one authoritative owner.
- Model changes, restarts and hibernation preserve agent identity.
- A project instance does not create a new independent memory owner.
- Agent identity is independent of sessions, workers and execution leases.

### CUT-47: Project instances and contextual isolation — P1, v1

Projects are contextual environments in which an owning agent manifests. They have their own memory
scope, goals, responsibilities, procedures, configuration and operational state.

```
Personal Agent (A-001) ── personal-global memory
  ├─ Car maintenance P-001 ── agent A-001 · local memory · local goals · local authority
  ├─ Photography     P-002 ── agent A-001 · local memory · local goals · local authority
  └─ Gardening       P-003 ── agent A-001 · local memory · local goals · local authority
Same persistent intelligence identity. Different durable cognitive contexts.
```

A project manifestation may have its own durable instance identifier, but that identifier does not
establish independent ownership of the underlying intelligence. The same architecture applies to a
team agent operating across team projects. Acceptance criteria:

- Project instances inherit only authorized global memory belonging to their owning agent.
- Project instances cannot access sibling project memory by default.
- Relevance, inference and activation cannot expand memory permissions.
- Each project maintains independently scoped cognitive state.
- Project-level suspension does not suspend unrelated projects.
- Project-specific configuration does not silently modify the owning agent's global configuration.

### CUT-48: Personal and team ownership transitions — P1, contract in v1; implementation post-v1

Moving a personal project into a team environment must not silently transfer the user's private
knowledge to the team. There is an important distinction between adding a member to an existing team
and transferring a project between different agent owners.

| Operation | Required behavior |
|---|---|
| Add member to team | Grant authorized access to team-agent contexts. |
| Remove member from team | Revoke access without destroying legitimate team knowledge. |
| Transfer personal project to team | Governed transfer of explicitly eligible project artifacts and memory. |
| Transfer team project to another team | Explicit ownership and authority transition. |
| Copy project | Create a new context with authorized copied artifacts. |
| Delete project | Apply scoped deletion and retention policies. |

Because memory belongs to the agent, transferring a project between agents is a genuine ownership
transition. It cannot be treated as merely updating a membership list. Acceptance criteria:

- No personal-global memory transfers automatically.
- Project artifacts are classified before ownership transfer.
- Private information embedded in summaries, skills or learned policies is detected and excluded where unauthorized.
- Transfers preserve provenance.
- Authority transitions are atomic and auditable.
- Pending work and approvals are reconciled against the new ownership context.
- Old owners lose access when their authorization is revoked.

### CUT-49: Personal, team and project learning isolation — P1, foundational boundaries in v1; advanced learning in M4

Learning must distinguish whose intelligence is being improved. No implicit transfer between personal
and collective intelligence. Team agents should not learn collective preferences simply by treating
every individual interaction as an equally authoritative team decision.

| Learning signal | Appropriate destination |
|---|---|
| Individual communication preference | Personal-global |
| Individual vehicle repair experience | Personal project |
| Team-wide engineering standard | Team-global |
| Project-specific deployment lesson | Team project |
| Individual disagreement with team policy | Attributed feedback, not automatic team policy |
| Reusable validated skill | Eligible for governed promotion |

Acceptance criteria:

- Learning artifacts retain their originating agent and scope.
- Individual preferences cannot silently become team policies.
- Project-local learning cannot silently become agent-global learning.
- Team learning cannot modify personal-agent memory.
- Global learning promotion is provenance-backed, scoped and auditable.
- Decision heads, embeddings, activation graphs and training trajectories respect these boundaries.
- Learned preferences never grant authority.
- Revoked membership prevents future unauthorized retrieval.

### CUT-50: Agent-to-agent collaboration — P2, contract in v1; implementation post-v1

Personal agents and team agents should eventually collaborate as independent, governed counterparties.
A personal agent could request information from a team agent without gaining unrestricted access to
its memory store; a team agent could ask a member's personal agent for assistance without inheriting
that user's private history. Acceptance criteria:

- Agent-to-agent requests resolve authenticated identities.
- Information disclosure is explicitly authorized.
- Delegated operations remain within their effect envelope.
- Receiving information does not automatically grant access to its source memory.
- Shared artifacts preserve provenance and permitted usage.
- Collaboration cannot bypass canonical capability invocation.

## 3. Required specification revisions

| Section | Required revision |
|---|---|
| §0 | Ratification ledger and ownership decisions |
| §1 | User-or-team agent ownership principles |
| §2.3 | Canonical entity model and reuse strategy |
| §3 | Common persistent agent identity and project manifestations |
| §4 | Agent-owned memory and scope-specific authorization |
| §5 | Experiential memory ownership and provenance |
| §6 | Personal, team and project learning promotion |
| §7 | Scoped beliefs, activation and cognitive replay |
| §8 | Agent-scoped dreaming and consolidation |
| §9 | Global and project responsibility boundaries |
| §10 | Agent ownership, delegation and acting-principal resolution |
| §11 | Scoped decision heads and learning artifacts |
| §12 | Workshop context binding and agent control plane |
| §13 | Team-owned agents and collaborative projects |
| §14 | Ownership migration and retirement requirements |
| §15 | Corrected milestone assignments |
| §16 | Revised acceptance criteria and verification tiers |
| §17 | Findings register |
| §18 | ADR bindings and architectural consistency |

This should be another consolidation of the normative specification, not an additional layer of
exceptions.

## 4. Existing implementation defects still requiring remediation

The specification rewrite does not itself resolve the underlying code defects.

| Priority | Component | Required remediation |
|---|---|---|
| P1 | pg_episodic.py | Eliminate fail-open identity handling. |
| P1 | pg_episodic.py | Enforce authorized project scope during retrieval. |
| P1 | learning_scope.py | Introduce agent and project learning boundaries. |
| P1 | agent_session/store.py | Eliminate unauthorized bare-ID session retrieval. |
| P1 | agent_session/pg_store.py | Enforce scope at persistence boundaries. |
| P1 | types/memory.py | Support project-scoped memory. |
| P1 | memory/scopes.py | Implement scope-aware authorization semantics. |
| P1 | decisions/preference_store.py | Support agent-global and project-scoped decision heads. |
| P1 | Agent reconciliation | Verify durable leases, fencing and recovery. |
| P1 | Capability invocation | Verify cognitive execution uses canonical governance. |
| P1 | Delegation | Verify revocation at consequential effect boundaries. |
| P1 | Resource authority | Verify atomic reservations and settlement. |
| P1 | External effects | Verify ambiguous-outcome recovery. |
| P1 | Workshop | Verify the production end-to-end execution path. |
| P1 | Migration | Verify operation without Hive Conductor. |

These are not all newly discovered defects. Some are previously identified implementation gaps and
others are verification obligations. Their current implementation status must be independently
checked.

## 5. Final target architecture

```
Organization — administrative and security boundary
  User ── Personal Agent ── personal-global memory
       ├─ Project A ── scoped instance · local memory
       └─ Project B ── scoped instance · local memory
  Team ── Team Agent ── team-global memory
       ├─ Project A ── scoped instance · local memory
       └─ Project B ── scoped instance · local memory

Shared cognitive machinery (shared implementations, isolated cognitive state)
  memory and attention · beliefs and hypotheses · goal arbitration · planning and reasoning
  dreaming and reflection · proactive discovery · skill acquisition · adaptive learning

Canonical execution     Workspace / Project → Goal → Graph → Run → NodeRun → Attempt
Canonical effects       Capability → Provider → Binding → Invocation
Governed improvement    Evaluation · Decision Engine · Evolve · RSI · Research Lab · Skills

Learning returns to the originating authorized agent and scope.
```

## 6. Prioritized implementation sequence

| Order | Workstream | Required outcome |
|---|---|---|
| 1 | Specification reconciliation | Resolve CUT-41 through CUT-50. |
| 2 | Identity foundation | Common persistent agent ownership model. |
| 3 | Memory foundation | Agent-owned memory and scope-first retrieval. |
| 4 | Security enforcement | Authorization, delegation, isolation and resource controls. |
| 5 | Durable execution | Recovery, fencing, invocation and effect reconciliation. |
| 6 | Walking skeleton | Workshop through persistent agent to canonical execution. |
| 7 | Cutover | Retire Hive Conductor with verified replacement parity. |
| 8 | Cognitive learning | Dreaming, activation, procedural learning and contextual optimization. |
| 9 | Team intelligence | Team-owned agents, membership and collaborative projects. |
| 10 | Advanced autonomy | Agent collaboration, exploration, Evolve and RSI. |

Team ownership compatibility should be designed into the foundational schemas now. Full team
functionality should not block v1.

## 7. Remaining decisions

Agent ownership, memory ownership and project isolation are treated as decided architectural
principles. The following implementation decisions still need ratification.

| Decision | Recommended default |
|---|---|
| Global memory promotion | Local by default; governed promotion |
| Team-global memory | Same conceptual architecture as personal-global memory |
| Hierarchical learning | System → agent → project, with additional levels introduced as justified |
| Cross-project sharing | Explicit, scoped and audited |
| Cross-agent sharing | Explicit, scoped and audited |
| Project ownership transfers | Governed migration, never implicit |
| Communication channels | Workshop first; additional adapters later |
| Team collaboration | Post-v1 |

## 8. Definition of done for this architecture review

- [ ] CUT-41 through CUT-50 reconciled into one normative specification
- [ ] Agent ownership and memory ownership represented consistently
- [ ] Personal and team ownership compatible at the schema level
- [ ] Project isolation enforced at persistence boundaries
- [ ] Cutover criteria aligned with milestone dependencies
- [ ] Every requirement mapped to an accountable implementation owner
- [ ] Existing implementation gaps reconciled against GitHub issues
- [ ] Adversarial memory isolation tests implemented
- [ ] Canonical invocation and recovery behavior independently verified
- [ ] Workshop operates without Hive Conductor

Final assessment: the most consequential remaining change is not another cognitive capability. It is
getting the ownership model correct before the engineering factory builds too much on top of it. The
architecture should consistently express: users and teams own agents; agents own memories; projects
scope cognition and execution; sessions scope interactions; workers provide compute; delegation
provides authority; canonical services govern execution.

Verification status (as submitted): PR #3196 open at `94c9c8fe96d`; the specification still contained
the earlier composite memory scope key. CUT-46..50 are newly proposed; the logical schemas above are
recommendations, not mandates for new database tables.

---

# Adopter's notes (orchestrator, 2026--21)

Adopted in full. These notes qualify sequencing and record one point that needs the owner's word.

## OR-A. Verdict

The ownership correction is right and lands before the factory builds on the composite key: separating
*owner* (agent) from *scope* (global / project / session) from *provenance* (contributors) is what makes
teams, project transfers and contributor rights representable without special cases. CUT-48 is the
most valuable catch: under user-keyed memory a project moving from a personal agent to a team agent
would have been a membership edit — a silent transfer of private knowledge. The specification's §4.3
"composite key" line is superseded; the scout's *facts* (which columns each store carries today) stand.

## OR-B. Consistency with the owner's shared-project decision — one confirmation **[confirm]**

The owner decided (2026-12-21): a shared project has one persistent agent shared by all members, not
one instance per member; not in v1; contracts must not preclude. This review formalizes that agent as
**team-owned**, manifesting in each of the team's projects, so *team-global memory spans the team's
projects*. The owner's words were "project-owned". Both satisfy *one agent per project*; they differ
in whether team knowledge compounds across projects. **Recommendation:** team-owned (uniform with
personal agents; knowledge compounds). `owner.type` is `user | team` now and extensible (`project`
later) so a project-owned agent remains representable without reshaping anything. Post-v1 either way;
no v1 impact.

## OR-C. Naming

The review's `ProjectAgentInstance` is the specification's `ProjectAgent`: a durable *identifier* for a
contextual manifestation of a `PersistentAgent` (`agent_id` + `project_id`). It never establishes
independent ownership of the intelligence. Keep the specification's name; adopt the review's semantics
and fix any §3 wording ("own identity") that could be read as independent ownership.

## OR-D. Addition — data-subject invariant (normative MUST)

Agent ownership of memory never overrides a **user's** deletion and export rights. A user's
contribution to a team-agent memory (`provenance.contributors[]`) is what makes that enforceable;
retention policy MUST cover contributor identity inside team memory, and "remove member from team"
MUST leave legitimate team knowledge intact while making the ex-member's contributions addressable by
retention policy. AC: a user's deletion request removes or anonymizes their contributions across every
agent's memory that cites them, without destroying team knowledge they contributed to where policy
retains it.

## OR-E. §4 table — defects vs. verification obligations

*Defects (verified wrong today, W1):* `persistence/pg_episodic.py` fail-open identity handling and
project-ignoring retrieval; `agent_session/store.py` + `pg_store.py` bare-id `get_session` and
`(user_id, workspace_id)` key with no `project_id`; `persistence/learning_scope.py` no project axis;
`types/memory.py` no `project` scope member; `decisions/preference_store.py` user-only heads.
*Verification obligations (not defects — no evidence yet; #3230 owns them, each mapped to a lane):*
leases/fencing/recovery (W1, AC-01/02/15/23/50), cognitive execution under canonical governance (W1/W2,
AC-13), delegation revocation at effect boundaries (W3, AC-03/17), atomic reservations (W3, AC-19),
ambiguous-outcome recovery (W1/W3, AC-14), Workshop end-to-end path (W2/W4, AC-24), operation without
Hive Conductor (W4, AC-24). "Independently checked" = the #3230 gate, never a closed issue or green CI.

## OR-F. CUT-41 mechanism

Becomes a rule on the AC gate (#3230): **landing a capability's code activates its isolation gates.**
The gate refuses to certify while a capability exists without its ACs' adversarial fixtures. Re-tiering
as listed (AC-18/20/29/30/31/33/37); the cutover-blocking set is AC-13..17, 19, 21–28, 32, 34–36, 38
(post-v1 fixture), 50 (wake without duplicate reconciliation). Each cutover-blocking AC MUST name an
implementation workstream inside W0–W4.

## OR-G. CUT-43 application

Security invariants deterministic and absolute; quality invariants statistical with explicit
tolerances. Touches: AC-16 (policy *enforcement* reproducible — not reasoning), AC-37 (no unauthorized
influence, not bit-identity), AC-39 (replay reconstructs evidence + configuration + context, not
"identical reasoning"), AC-21 (rollback = versioned configuration + evaluation tolerances).

## OR-H. CUT-44 application

Decision status machine `Proposed | Provisional | Accepted | Superseded | Deferred` in §0. The eight §7
defaults are **Provisional**, owner `@BlakeMatthews-dev`, each with rationale and ratification
conditions. Agent ownership, memory ownership, project isolation are **Accepted** (owner decision
2026-12-21). The open-decisions ledger is restructured around this status machine; nothing
"Recommended-pending" remains as a status.

## OR-I. CUT-45 application

§16 gains columns: accountable owner | implementation issue | executable verification | evidence
revision. One owner per AC even when several components contribute. Rule: closed issue / green CI /
linked test ≠ verified; only the #3230 gate's revision-bound evidence counts.

## OR-J. Workstream mapping for §6

1 → W0 (#3229) · 2 → W1 (#3231) · 3 → W1 (#3231) · 4 → W1/W3 (#3231, #3233) · 5 → W1/W2 (#3231,
#3232) · 6 → W2 (#3232) · 7 → W4 (#3234) · 8 → W5 (#3235) · 9 → **W8 Team intelligence (new,
post-v1)** · 10 → W6/W7 (#3236, #3237) + W8 for agent-to-agent collaboration (CUT-50).

## OR-K. W0 cross-checks (2026-12-21) — §12.4 and §14 against the tree

*§12.4:* the unified typed-operation-contract type is **not built**; the built contract is
`InteractionRequest` (`maistro/graph/durable_runs/interaction.py:681`, ADR-120826-b7f4); Workshop
interactions ride that seam + `ApprovalStore.resolve → submit_hitl_answer`; no operation-description
representation exists for turns/decisions/confirmations/passthrough (e6f9 profiles are fixture-only,
read-only, "proposed"). Versioning = ADR-100526-9c55 (`maistro.extensions.compat`). b398
digest-pinning unimplemented. The WebSocket MUST-list is new normative content (no ADR fixes WS
semantics). → spec §12.4 rewritten with status + cites; W2 obligation: profiles or an explicit
interaction-contract carve-out.

*§14:* **shrink-only is mechanically enforced** (`quality/workspace-retirement.json`,
`scripts/check-workspace-retirement.py`, `quality.yml`) — but the ledger's vocabulary is
`{PROJECT, RETIRE, MERGE, KEEP}`; the spec's five prose categories fail validation if written as
entries. **No-dual-writes is prose only**; bounded, audited transitional dual writes are tolerated
until Phase 2 (`WORKSPACE-CUTOVER-PLAN.md:471`). Steps 3 (shadow validation) and 9 (certify absent)
are not operationalized in-tree; the in-tree contract-first Phase 0 has no spec step. §14 omitted
`WORKSPACE-DATA-OWNERSHIP-MAP.md`. → spec §14 rewritten: in-tree plan operative; step 0 added;
steps 3/9 marked as W4 additions; ledger vocabulary deferred to the enforced schema; dual-write
checker recorded as a W4 obligation.
