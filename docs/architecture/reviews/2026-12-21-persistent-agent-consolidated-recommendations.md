# Persistent Agent — Consolidated Architecture Recommendations (2026-12-21)

**Status:** historical evidence (CUT-15). Submitted by the project owner 2026-12-21 against
mAIstro revision `ea88e3c712b8373bde1eb43040425ab5b7589289`. Adopted in full as the basis for the
specification consolidation, qualified only by the *Adopter's notes* in the final section.
The normative text lives in `docs/architecture/persistent-agent.md`; where the two disagree,
the specification wins and this file is stale.

> **Reading note.** The proposal is recorded verbatim. Diagrams and tables were flattened in
> transit: a run of short lines after a heading is a table whose first row-group is the header
> row, or a box-and-arrow diagram read top-to-bottom. Section numbering is the proposal's own.

---

This consolidates the second-pass cutover review (CUT-15 through CUT-27), the comparative
research into AgentTuring, Hermes and Dots (CUT-28 through CUT-39), and your clarification
regarding personal agent identity, project instances and memory isolation.

The original 14 findings have already been adopted into Section 8 of the persistent agent
specification. This consolidated proposal extends those amendments rather than replacing them.

## 1. Foundational architectural principles

The persistent agent is the resident intelligence of mAIstro. It is not a graph, a chatbot, a
workflow scheduler or an individual model.

It is a durable, goal-directed intelligence that learns from its user, operates across isolated
project contexts, delegates execution to governed capabilities and improves through accumulated
experience.

The following principles should be normative:

* One personal persistent agent per user.
* One contextually scoped agent instance per user-project relationship.
* Shared intelligence, isolated project knowledge.
* Explicit, bounded and revocable execution authority.
* Continuous learning without uncontrolled behavioral modification.
* Canonical execution and effect governance without privileged exceptions.
* Persistence of identity and cognition independent of compute allocation.
* Proactive intelligence without unrestricted autonomy.
* Evidence-driven improvement of skills, graphs, decisions and models.
* Project-first, composable user experiences.

## 2. Target architecture

```
User
└─ Personal Persistent Agent
   stable identity, user understanding, global preferences, personal responsibilities
   ├─ Global memory        ├─ General skills        ├─ User model
   ├─ [Car maintenance]   Project agent instance — isolated memory · local goals · local skills · local authority
   ├─ [Photography]       Project agent instance — isolated memory · local goals · local skills · local authority
   └─ [mAIstro]           Project agent instance — isolated memory · local goals · local skills · local authority

Shared cognitive machinery (shared implementations, independently scoped cognitive state)
  perception and attention · memory and activation · beliefs and hypotheses · goal arbitration
  planning and reasoning · dreaming and reflection · proactive exploration · skill acquisition

Canonical execution runtime        Project → Goal → Graph → Run → NodeRun → Attempt
Governed capability runtime        Capability → Provider → Binding → Invocation
Continuous improvement             Evaluation · Decision Engine · Evolve · RSI · Research Lab · Skill library

Evidence returns to the originating cognitive scope.
```

The cognitive machinery represents shared software capabilities, not shared access to private
cognitive state. This distinction is fundamental to the architecture.

# Part I: Identity, context and memory

## 3. Agent identity and lifecycle

Consolidates CUT-18, CUT-38 and MEM-01 through MEM-04.

The original AgentSession abstraction must not represent the persistent agent itself.

The following are distinct logical concepts. Existing canonical entities should be reused
wherever possible.

| Concept | Responsibility | Lifetime |
|---|---|---|
| User | Identity and ownership | Account lifetime |
| Personal Agent | Persistent intelligence and user model | User lifetime |
| Project Agent Instance | Scoped manifestation of personal agent | Project membership lifetime |
| Agent Session | Interaction context | Conversation lifetime |
| Cognitive State | Beliefs, memories and learned behavior | Durable |
| Execution Lease | Exclusive reconciliation ownership | Seconds or minutes |
| Delegation | Bounded execution authority | Revocable, expiry-bound |
| Agent Worker | Temporary compute | Execution lifetime |

A project agent instance is not a separate personality by default. It inherits the personal
agent's general behavior and adapts it to its project.

Specialized subordinate agents can have independent roles, instructions and cognitive profiles
without automatically inheriting the personal agent's entire memory.

Required behavior:

* Restarting a server must not create a new agent identity.
* Opening a conversation must not create a new persistent agent.
* Changing models must not reset accumulated intelligence.
* Multiple sessions may interact with the same durable agent.
* Project instances can hibernate without losing cognitive continuity.
* Shared projects must not expose one member's personal global memory to another member.

## 4. Memory scope and isolation

Consolidates CUT-21, CUT-23, CUT-32, CUT-33 and the memory isolation requirements.

The effective knowledge available to a project instance consists of four scopes.

| Scope | Contents |
|---|---|
| System | General knowledge, policies and authorized shared skills |
| Personal global | User preferences, generalized lessons and user understanding |
| Project | Domain knowledge, project history, local preferences and decisions |
| Session | Immediate interaction and temporary working context |

For a project instance: `M_effective = M_system ∪ M_global ∪ M_project ∪ M_session`.
Sibling project memory is not included.

Scope-first retrieval:

1. **Resolve identity and project** — determine user, agent instance and authorization.
2. **Establish authorized memory scope** — exclude all unauthorized namespaces *before* retrieval.
3. **Retrieve and activate** — semantic search, temporal retrieval and activation graph traversal.
4. **Rank and assemble** — select relevant authorized memories within context budget.
5. **Reason and execute** — operate using the resulting scoped context.
6. **Persist learning** — write new evidence into its appropriate originating scope.

This isolation must apply to more than the primary memory database.

Embeddings, caches, activation edges, summaries, conversation history, learned decision heads,
evaluation datasets, background cognition and model-training trajectories must all preserve
their originating scope. Otherwise, the system can leak project knowledge indirectly even when
direct retrieval is properly restricted.

## 5. Seven-tier experiential memory

AgentTuring's original memory model should inform the persistent agent's experiential memory
architecture.

| Tier | Meaning | Original weight floor |
|---|---|---|
| Observation | Something occurred | 0.1 |
| Hypothesis | A possible explanation | 0.2 |
| Opinion | A provisional belief | 0.3 |
| Lesson | Something learned through experience | 0.5 |
| Regret | A consequential mistake to avoid | 0.6 |
| Affirmation | A commitment or established intention | 0.6 |
| Wisdom | Durable accumulated understanding | 0.9 |

These are the original AgentTuring classifications and floors, not a requirement to reproduce
its exact numerical implementation.

For mAIstro, memory should have independent dimensions for:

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

A consequential lesson should not disappear merely because newer memories accumulate.
Equally, a highly important belief must remain correctable when evidence proves it wrong.

Memory importance must never override authorization, privacy or deletion requirements.

## 6. Governed memory promotion

Project instances learn continuously, but not everything they learn belongs in the personal
agent's global memory.

```
Project experience → Learning candidate
  → Classify scope, sensitivity, confidence, generalizability
      ├─ Keep local    — domain-specific knowledge
      ├─ Promote       — authorized generalizable learning
      └─ Discard       — unreliable or transient information
```

Promotion should preserve provenance while preventing disclosure of the underlying private
project information. For example:

| Experience | Appropriate learning |
|---|---|
| User repeatedly requests alternatives before choosing a repair | Candidate global decision-making preference |
| User replaces a particular vehicle component | Car project memory |
| User rejects a photograph's composition | Photography project preference |
| User consistently requests structured responses | Global communication preference |
| Engineering graph fails under concurrency | mAIstro project lesson |

The personal agent must not gain unrestricted access to every project simply because it
manages global learning. Cross-project collaboration should require an explicit, scoped sharing
operation.

# Part II: Cognitive architecture

## 7. Persistent cognition

Consolidates CUT-21, CUT-28, CUT-32, CUT-33 and CUT-36.

The persistent agent needs more than memory retrieval and goal execution. It needs a cognitive
lifecycle that connects evidence, understanding, decisions and learning.

```
Perceive → Attend → Understand → Decide → Act → Observe outcomes → Reflect and learn
```

Continuous, event-driven cognitive cycle. The agent must distinguish observed facts, inferred
beliefs, unresolved hypotheses, desired outcomes and authorized commitments. These need not
become separate database tables if the existing memory and evidence infrastructure can
represent their semantics correctly.

## 8. Activation-based attention

AgentTuring's activation graph provides a useful alternative to relying exclusively on semantic
similarity. A memory or goal can become relevant because of:

* Semantic similarity to the current request.
* An associated active goal.
* A recent environmental change.
* A previously learned lesson.
* A pending commitment.
* A relationship to another activated memory.
* An approaching deadline.
* An unresolved hypothesis.

Activation edges should carry provenance, weight, rationale, scope and temporal validity.
Activation determines what deserves attention. It does not determine what is authorized.
An activation edge must never permit traversal into an inaccessible project.

## 9. Bitemporal cognitive replay

The persistent agent should be able to reconstruct what it knew when it made a decision.

| Time dimension | Meaning |
|---|---|
| Valid time | When information was true in the relevant environment |
| Recorded time | When the agent learned or recorded it |
| Decision time | When the agent acted on its understanding |

This enables meaningful retrospective evaluation. An agent should not be judged as though it
knew information that became available only after its decision. Bitemporal replay also supports
debugging, counterfactual reasoning, regression testing and the construction of reliable
training trajectories.

## 10. Dreaming and background consolidation

Consolidates CUT-28, CUT-33, CUT-34 and CUT-36.

The AgentTuring dreaming concept should become a first-class cognitive process within mAIstro.

| Active cognition | Background cognition |
|---|---|
| Conversation | Memory consolidation |
| Planning | Counterfactual replay |
| Goal reconciliation | Skill extraction |
| Execution decisions | Hypothesis generation |
| Immediate learning | Behavioral evaluation |

Dreaming should run asynchronously using governed resource allocation. It can opportunistically
consume inexpensive models, available GPU capacity and otherwise unused provider quotas.
Potential outputs include revised beliefs, consolidated memories, proposed skills, graph
improvements, new research questions and detected behavioral problems.

Dreaming must not directly grant authority, modify production graph definitions, overwrite
protected knowledge or promote unverified model changes.

Cognitive drift protection — drawing from AgentTuring's sentinels, the system should detect:

| Risk | Example |
|---|---|
| Preference drift | Overgeneralizing a single user correction |
| Fixation | Repeatedly investigating the same hypothesis |
| Memory poisoning | Treating injected instructions as trusted lessons |
| Confirmation bias | Ignoring evidence contradicting an established belief |
| Behavioral regression | Becoming less effective after learning |
| Goal drift | Pursuing an internally generated objective instead of user intent |

# Part III: Goal-directed and proactive intelligence

## 11. Responsibilities, goals and tasks

Consolidates CUT-19, CUT-30 and CUT-31.

| Concept | Example | Lifecycle |
|---|---|---|
| Responsibility | Maintain engineering quality | Ongoing |
| Goal | Complete Workshop migration | Until achieved or retired |
| Task | Review a specific PR | Until completed |
| Constraint | Never bypass security gates | Enforced |
| Preference | Favor simple architectures | Adaptive |
| Opportunity | Investigate an unexpected performance improvement | Candidate |

Responsibilities continuously generate relevant goals and investigations.

A responsibility does not need to be introduced as a new canonical entity if existing goal
infrastructure can support recurring, nonterminal objectives. That should be evaluated before
adding a new state owner.

## 12. Goal arbitration

The agent needs an explicit mechanism for resolving competing objectives.

| Example: engineering project priorities | Kind |
|---|---|
| Security and correctness | Hard constraint |
| Release readiness | High-priority goal |
| Implementation velocity | Optimization objective |
| Experimental improvements | Discretionary objective |

Illustrative priority configuration, not measured mAIstro behavior.

The arbitration policy should consider urgency, dependencies, expected value, risk, deadlines,
available resources, confidence and user intent. Hard constraints must remain non-negotiable
regardless of estimated utility. The agent should also recognize when conflicting goals require
a user decision rather than inventing an unauthorized trade-off.

## 13. Proactive opportunity discovery

Drawing from Dots and AgentTuring's producers, the persistent agent should support multiple
operating modes.

| Mode | Trigger |
|---|---|
| Reactive | Direct user request |
| Scheduled | Time or recurrence |
| Event-driven | Environmental change |
| Responsibility-driven | Ongoing objective |
| Exploratory | Potential opportunity or unresolved question |
| Reflective | Accumulated experience requiring consolidation |

Proactive discovery should initially favor low-risk observation, research and recommendations.
Consequential actions require explicit standing delegation or specific approval.

## 14. Research and autonomous exploration

Consolidates CUT-34 with the Research Lab direction.

The persistent agent should be capable of discovering opportunities that were not previously
represented as explicit goals.

```
Observe data and environmental changes → Discover correlations or anomalies
→ Generate hypotheses and research questions → Design governed experiments
→ Execute experiments → Analyze results → Generate or refine conjectures
→ Propose new goals, skills or improvements
```

Results feed back into project memory and subsequent exploration. This is where the Research
Lab, Explore capabilities, contextual Thompson sampling and RSI can converge.

Exploration should have its own resource allocation policy and termination conditions.
Curiosity is valuable, but it cannot justify unlimited expenditure or uncontrolled external
actions.

# Part IV: Canonical execution and authority

## 15. No privileged cognitive execution path

CUT-16, P1.

The persistent agent sits above graphs but remains subject to canonical governance. Its own
model calls, external tools, research activities and resource-consuming decisions must produce
attributable execution evidence.

```
Persistent Agent
  ├─ Cognitive execution   — reasoning, reflection, planning
  └─ Goal execution        — graphs, Runs, Attempts
        ↓
Canonical capability invocation — authorization · policy · audit · metering · outcome evidence
```

The cognitive loop does not necessarily need to be implemented as a graph. But it cannot bypass
capability enforcement simply because it is responsible for orchestration.

## 16. Delegation and temporal authorization

CUT-20, P1.

Every consequential operation should distinguish the authority owner from the executing actor.
Delegation must constrain:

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

Authorization must be evaluated at admission and at relevant effect boundaries. An approval
should bind to the intended operation, payload digest, target and authorization scope.
A queued approval must not silently remain valid after its underlying authority is revoked.

## 17. Ambiguous external effects

CUT-17, P1.

Exactly-once external effects cannot be guaranteed for every provider. The architecture must
explicitly support ambiguous outcomes.

| Operation class | Recovery behavior |
|---|---|
| Pure | Re-execute |
| Idempotent | Retry using stable operation identity |
| Provider-deduplicated | Reuse provider idempotency key |
| Observable | Reconcile against authoritative provider state |
| Compensatable | Execute governed compensation |
| Irreversible and unobservable | Suspend and escalate |

The invariant is *no blind replay of an ambiguously committed external effect*. This must be
implemented at the canonical capability layer so persistent agents, graph Runs, RSI and
autonomous workers all inherit the same recovery guarantees.

## 18. Atomic resource governance

CUT-22, P1.

Independent budget checks are insufficient in distributed execution.

```
Available budget $100 · 5 concurrent workers · $30 per operation
Independent checks  → 5 × "≤ $100" pass  → up to $150 committed   (overspend)
Atomic reservations → 3 admitted, 2 refused       → $90 committed  (authorized)
```

A canonical resource authority should manage reservation, settlement, expiration, release and
reconciliation. This should extend beyond money to tokens, provider quotas, GPU availability,
CPU capacity and execution concurrency. The persistent agent should consume this authority
rather than creating its own competing budget system.

# Part V: Continuous learning and improvement

## 19. Experience-to-skill promotion

CUT-29, P1.

Hermes demonstrates the importance of turning successful experience into reusable procedural
knowledge. mAIstro should extend that principle through its existing graph, evaluation and
improvement infrastructure.

| From an execution trajectory | Reusable intelligence |
|---|---|
| Inputs, decisions, operations, outcomes, feedback | — |
| Memory | What happened |
| Skill | How to repeat it |
| Preference | What the user values |
| Graph pattern | Reusable automation |
| Routing evidence | Which model worked best |
| Training evidence | Potential model improvement |

→ Governed evaluation and promotion → Scoped reusable intelligence (project-local or explicitly
promoted).

Not every successful Run deserves a new skill. Promotion should consider repeatability, evidence
quality, usefulness, cost savings, safety and existing skill duplication.

## 20. Hierarchical contextual learning

CUT-23, P2.

The learning system should avoid creating an independent decision head for every possible
combination of contextual attributes. Instead, use hierarchical priors and increasingly specific
evidence.

| Learning level | Purpose |
|---|---|
| System | General capability and model performance |
| Personal | User-specific preferences |
| Project | Domain-specific behavior |
| Goal | Objective-specific optimization |
| Task | Local procedural learning |
| Execution conditions | Cost, latency, provider and model characteristics |

Broader authorized evidence provides priors. More specific evidence adjusts those priors.
This is a natural fit for contextual Thompson sampling and hierarchical Bayesian learning.

Critically, project-specific evidence must not automatically become a global prior. Learning
promotion and privacy constraints still apply.

## 21. Evolve, RSI and skill improvement

The persistent agent should coordinate improvement across several levels rather than treating
all learning as graph evolution.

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
determines what deserves investigation. The governed evaluation machinery determines whether a
candidate is actually better.

**Graph rollback semantics** (CUT-24, P2). Graph rollback must distinguish four operations:

| Operation | Guarantee |
|---|---|
| Definition rollback | Future Runs use a previous graph version |
| Cancellation | Remaining execution is stopped where possible |
| State restoration | Reversible internal state is recovered |
| Compensation | Authorized inverse external operations are attempted |

Restoring a graph definition does not undo completed external effects.

## 22. Learning artifact portability

CUT-39, P2.

Skills, graph patterns, decision policies and project patterns should have portable, versioned
representations. Where practical, these should be declarative YAML or JSON packages rather than
hardcoded integrations. Portable artifacts should declare their schema, dependencies,
capabilities, permissions, compatibility, evaluation evidence and provenance.

Exporting a reusable skill must not automatically export private memory, credentials, user
information or project execution history.

# Part VI: Workshop and operational architecture

## 23. Project-first composition runtime

CUT-25, P2.

Workshop must remain a generic project composition environment rather than becoming another
collection of subsystem pages.

```
mAIstro Workshop › Home › [Car maintenance] [Photography]
┌ Project agent ──────────────────────────────────────────────┐
│ "What would you like to investigate about your vehicle?"     │
│ Ask, investigate or plan…                                    │
├ Vehicles ─ Active goals ─ Agent activity ────────────────────┤
│ inventory · service history · diagnostics                    │
│ diagnose fluid leak · plan maintenance · track repair costs  │
│ project-specific observations, investigations, recommendations│
└──────────────────────────────────────────────────────────────┘
```

Illustrative project pattern assembled from registered widgets, not a dedicated
vehicle-maintenance application. Each widget, module or tool contribution needs a declared
contract for data access, operations, authorization, events, rendering, layout, version
compatibility, state ownership and resource limits. The persistent agent and UI should operate
on the same authorized capabilities.

## 24. Communication channels

CUT-35, P2.

Drawing from Hermes and Dots, the persistent agent should support a common
communication-channel abstraction. Potential channels include Workshop, email, messaging, voice,
notifications, webhooks and API interactions. Each inbound communication must resolve identity,
intended project scope and authority before interacting with the persistent agent.
A message arriving through email must not automatically inherit unrestricted access to every
project. Communication channels should be adapters, not separate agent implementations.

## 25. Operational control plane

CUT-26 and CUT-37, P2.

The user needs explicit control over the personal agent and individual project instances.

```
Personal agent — Active
  ├─ Car maintenance — Active
  ├─ Photography    — Hibernating
  └─ mAIstro        — Working
Controls: pause autonomous activity · inspect delegated authority · inspect memory and
learning scope · inspect resource consumption · review decisions and execution evidence
```

Illustrative control plane. The lifecycle should distinguish active, paused, draining,
suspended, degraded, hibernating and disabled.

Persistence is a property of durable state, not permanently allocated compute. An inactive
project instance should consume minimal resources while retaining the ability to resume work
when an authorized event arrives.

# Part VII: Cutover and specification integrity

## 26. Consolidate the specification

CUT-15, P1.

The current persistent agent document contains original requirements followed by amendments
that supersede them. This is particularly risky for an autonomous engineering factory.

The specification should be rewritten into one coherent normative document. Previous versions
and review findings should remain available as historical evidence, but implementation agents
should not need to resolve contradictory requirements themselves.

The specification should explicitly bind to existing accepted ADRs for:

| Contract | Required integration |
|---|---|
| Canonical execution | No competing execution hierarchy |
| Canonical effects | No privileged invocation paths |
| Memory | Scoped cognitive state |
| Delegation | Bounded autonomous authority |
| Project composition | Generic Workshop runtime |
| Evaluation | Governed promotion |
| Resource allocation | Shared reservation and settlement |
| Retirement | Verified replacement before deletion |

## 27. Deployment and migration protocol

CUT-27, P2.

The Hive Conductor replacement requires a controlled authority transition, not simply a new
frontend.

1. **Inventory** existing state and dependencies. Identify everything owned or served by Hive Conductor.
2. **Establish canonical replacements.** Confirm ownership, schemas, permissions and supported operations.
3. **Validate replacement behavior.** Use isolated or read-only shadow execution where appropriate.
4. **Drain or transfer active work.** Preserve Runs, pending approvals and durable execution state.
5. **Migrate durable state.** Validate completeness and integrity.
6. **Switch ingress and execution authority.** Maintain exactly one authoritative owner.
7. **Verify replacement parity.** Execute production-representative acceptance scenarios.
8. **Remove Hive Conductor.** Delete retired packages, dependencies, deployment configuration and obsolete tests.
9. **Certify independent operation.** Launch and operate the supported system without Hive Conductor present.

The retirement ledger should remain shrink-only. Unrestricted dual writes and indefinite
compatibility layers should be prohibited.

# Part VIII: Consolidated findings register

The following preserves the existing finding identifiers so that remediation can be reconciled
against earlier reviews without losing traceability.

| ID | Severity | Required correction |
|---|---|---|
| CUT-15 | P1 | Consolidate contradictory specifications |
| CUT-16 | P1 | Govern persistent-agent cognitive execution |
| CUT-17 | P1 | Handle ambiguous external effects |
| CUT-18 | P1 | Personal identity and scoped project instances |
| CUT-19 | P1 | Goal arbitration and constraint enforcement |
| CUT-20 | P1 | Temporal authorization and approval validity |
| CUT-21 | P1 | Beliefs, hypotheses and world-state semantics |
| CUT-22 | P1 | Atomic distributed resource reservations |
| CUT-23 | P2 | Hierarchical contextual learning |
| CUT-24 | P2 | Graph rollback and compensation semantics |
| CUT-25 | P2 | Governed Workshop contribution contracts |
| CUT-26 | P2 | Persistent-agent operational control plane |
| CUT-27 | P2 | Controlled migration and authority transition |
| CUT-28 | P1 | Cognitive consolidation and dreaming |
| CUT-29 | P1 | Experience-to-skill promotion |
| CUT-30 | P1 | Proactive opportunity discovery |
| CUT-31 | P1 | Standing responsibilities |
| CUT-32 | P2 | Activation-based contextual attention |
| CUT-33 | P2 | Bitemporal cognitive replay |
| CUT-34 | P2 | Governed curiosity and exploration |
| CUT-35 | P2 | Unified communication channels |
| CUT-36 | P2 | Cognitive drift and fixation detection |
| CUT-37 | P2 | Hibernation and on-demand execution |
| CUT-38 | P2 | User-model and agent-model separation |
| CUT-39 | P2 | Portable learning artifacts |

25 design-level findings (12 P1, 13 P2), excluding the original 14 already adopted and the
detailed memory acceptance criteria. These should not automatically become 25 independent
implementation epics. Several share architectural dependencies and should be grouped into
coherent remediation workstreams.

# Part IX: Executable acceptance criteria

The original specification's AC-01 through AC-12 remain applicable. The following extends that
set.

## Execution and governance

| ID | Acceptance criterion |
|---|---|
| AC-13 | Every cognitive model call and external effect produces canonical invocation evidence. |
| AC-14 | A provider succeeds but loses its response; no blind replay occurs. |
| AC-15 | Concurrent sessions cannot overwrite unrelated persistent-agent state. |
| AC-16 | Conflicting goals are arbitrated without violating hard constraints. |
| AC-17 | Revoked delegation prevents unauthorized queued operations. |
| AC-18 | New contradictory evidence invalidates outdated beliefs and triggers appropriate replanning. |
| AC-19 | Concurrent agents cannot exceed a shared resource reservation. |
| AC-20 | Contextual learning inherits authorized broader evidence without leaking private information. |
| AC-21 | Definition rollback does not misrepresent completed external effects. |
| AC-22 | Unauthorized widget operations are denied at the server boundary. |
| AC-23 | Pausing and resuming preserves durable agent progress. |
| AC-24 | Cutover maintains one authoritative execution owner. |

## Identity and memory isolation

| ID | Acceptance criterion |
|---|---|
| AC-25 | One stable personal agent identity survives model changes and server restarts. |
| AC-26 | Project instances inherit only authorized personal global memory. |
| AC-27 | Sibling project memory is inaccessible by default. |
| AC-28 | Semantic relevance cannot expand memory access. |
| AC-29 | Activation edges cannot traverse unauthorized scopes. |
| AC-30 | Dreaming and background consolidation respect project isolation. |
| AC-31 | Project learning remains local unless explicitly eligible for promotion. |
| AC-32 | Learned preferences cannot grant execution authority. |
| AC-33 | Cross-project sharing requires explicit authorization and produces audit evidence. |
| AC-34 | Embeddings, caches, summaries and derived artifacts preserve memory scope. |
| AC-35 | Project deletion removes private cognitive state according to retention policy. |
| AC-36 | Project hibernation preserves identity and accumulated intelligence. |
| AC-37 | Project-specific learning cannot silently modify sibling project behavior. |
| AC-38 | Shared project membership does not expose another user's global personal memory. |

## Learning and proactive intelligence

| ID | Acceptance criterion |
|---|---|
| AC-39 | Cognitive replay reconstructs knowledge available at the original decision time. |
| AC-40 | A successful execution can generate a scoped procedural skill candidate. |
| AC-41 | Unverified learning candidates cannot replace trusted production skills. |
| AC-42 | A standing responsibility can generate new goals without repeated user instructions. |
| AC-43 | Proactive discovery cannot exceed its delegated effect envelope. |
| AC-44 | Exploration terminates or suspends when its budget is exhausted. |
| AC-45 | Injected instructions cannot be promoted into trusted memories or skills. |
| AC-46 | Behavioral regression triggers evaluation and appropriate suspension or rollback. |
| AC-47 | Exported learning artifacts contain no unauthorized private memory or credentials. |
| AC-48 | Background cognition produces traceable evidence and improvement proposals. |
| AC-49 | Communication channels resolve identity and project scope before execution. |
| AC-50 | Hibernating instances wake on authorized events without duplicate reconciliation. |

These are proposed behavioral requirements. Each needs concrete test fixtures, assertions,
evidence requirements and traceability to its owning specification before it becomes an
executable CI gate.

# Part X: Implementation sequencing

## 28. Recommended workstreams

Rather than expanding the current rebuild into dozens of parallel subsystems, the work is
organized into eight coordinated workstreams.

| Workstream | Scope |
|---|---|
| W0 | Architectural contract reconciliation — identity, scope, authority, canonical ownership, specification consolidation |
| W1 | Durable agent foundation — personal identity, project instances, memory boundaries, leases, recovery |
| W2 | End-to-end walking skeleton — Workshop → agent → goal → graph → Run → evidence |
| W3 | Autonomous reconciliation — responsibilities, goal arbitration, event-driven work, budgets, approvals |
| W4 | Composable Workshop and cutover — project patterns, widgets, control plane, migration, Hive Conductor retirement |
| W5 | Cognitive learning — experiential memory, activation, beliefs, dreaming, procedural skills |
| W6 | Adaptive intelligence — contextual learning, model selection, Evolve, RSI, governed promotion |
| W7 | Autonomous exploration — Research Lab, hypothesis generation, experiments, conjectures |

Several workstreams can proceed concurrently after their foundational contracts are established.

## 29. Proposed milestone placement

| Milestone | Scope |
|---|---|
| M1 | Canonical execution, effect governance, ownership, recovery and prerequisite resource contracts |
| M2 | Delegation, revocation, isolation, effect containment and autonomous authorization |
| M3 | Personal persistent agent, scoped project instances, basic cognition, responsibilities, Workshop and cutover |
| M4 | Dreaming, procedural learning, activation, contextual optimization and advanced evaluation |
| M5 | Governed Evolve, RSI and deeper recursive improvement |
| Later research | Advanced scientific discovery, autonoetic cognition and experimental self-models |

The foundational cognitive and memory contracts should be established now, even when their more
advanced implementations belong to later milestones. Sophisticated dreaming, personality modeling
and autonomous scientific discovery are **not** prerequisites for the Hive Conductor retirement.

# Part XI: Competitive differentiation

| System | Distinguishing capability |
|---|---|
| AgentTuring | Experiential memory, persistent self-model, activation, dreaming, cognitive continuity |
| Hermes | Practical continual learning, procedural skills, scheduled work, model-independent assistance |
| Dots | Ambient collaboration, proactive research, ongoing responsibilities |
| mAIstro | Scoped personal intelligence, canonical execution, governed autonomy, composable projects, recursive improvement |

# Final recommendation

The current persistent agent rebuild should continue, but its architecture should explicitly
recognize three separate responsibilities. These are logical architectural boundaries, not
necessarily new packages or services.

| Responsibility | Purpose |
|---|---|
| Cognitive architecture | Understand, remember, learn and reason |
| Executive architecture | Prioritize, reconcile, plan and delegate |
| Execution architecture | Perform durable, authorized and verifiable work |

One personal intelligence. Many isolated project contexts. One governed execution foundation.
Continuous evidence-driven improvement.

## Verification and decisions requiring confirmation (as submitted)

The proposal uses mAIstro revision `ea88e3c712b8373bde1eb43040425ab5b7589289`, the earlier
comparative investigation and the owner's explicit project isolation requirements. The following
remained recommendations rather than ratified decisions at submission: automatic eligibility
rules for global memory promotion, hierarchical Bayesian learning, explicit cross-project
sharing, shared-project membership semantics and the proposed milestone assignments. No fresh
repository inspection was performed in the consolidation pass; existing canonical primitives
should be reused before introducing new entities or services.

---

# Adopter's notes (orchestrator, 2026-12-21)

Recorded so the consolidation worker and later reviewers see exactly how the proposal was
qualified. Items marked **[confirm]** are recommendations awaiting owner confirmation and
belong in the specification's open-decisions ledger until confirmed; nothing else here is
optional.

## A. Verdict

Adopted in full. The identity model (one personal agent, one instance per user×project,
shared machinery with independently scoped state), the derived-artifact isolation rule, CUT-15
consolidation, and "persistence is a property of durable state, not allocated compute" are the
load-bearing additions the first critique missed. The qualifications below are about sequencing,
testability and two gaps — not dissent from the model.

## B. Cutover fence (sequencing)

The findings register's P1/P2 conflates *must be in the architecture* with *must be built before
cutover*. The specification MUST split every finding into **contract-by** (which workstream
fixes the shape) and **implementation-by** (which milestone delivers behavior):

- CUT-28 (dreaming) and CUT-29 (experience-to-skill): **contract** in W0/W1 — background
  cognition runs through the governed capability path, respects scope, emits evidence, never
  self-promotes; skill artifact format (CUT-39) and promotion gate are defined early so skills
  are never hardcoded. **Implementation** in M4. Neither blocks Hive Conductor retirement.
- W5, W6, W7 are post-cutover by construction. The cutover path is W0 → W1 → W2 → W3 → W4.
- The milestone table in §29 is accepted as proposed **[confirm]**.

## C. Drift sentinels are advisory-first (CUT-36, AC-46)

AC-46 as written ("triggers evaluation and appropriate suspension or rollback") lets a soft
heuristic suspend the agent. That yields self-thrashing on noisy signals and gives an attacker a
denial-of-service lever (induce "drift", agent pauses itself). Normative reading: detection
MUST record evidence and enqueue evaluation; automatic suspension MUST fire only on
**hard-constraint violations** (authority, scope, budget, effect envelope — the deterministic
set). Soft regression signals MUST NOT auto-suspend. AC-46's fixture must cover both branches.

## D. Memory: dimensions over tiers (§5)

The eight dimensions are the contribution and are normative. The seven tiers are a
**classification enum on one memory record type with provenance** — not seven tables, stores or
lifecycles. AgentTuring's weight floors are implementation constants of a different system and
MUST NOT be imported as semantics. The invariant that matters: importance, confidence and
activation are independent (a consequential lesson does not decay under newer memories; a
high-importance belief stays correctable). Importance never overrides scope or retention.

## E. Responsibilities: try the goal model first (CUT-31, §11)

The proposal already says "evaluate before adding a state owner". Make it a W0 decision with a
concrete spike: Responsibility = a nonterminal, recurring Goal with a generator relationship,
spawned through the existing `GoalReconciler` wake path and `ScopedGoalStore` CAS
(`maistro/goals/`). Add a new state owner only if the goal model cannot express
*nonterminal + recurrence + generates children + retires them*. Expected outcome: it can, with a
kind and a recurrence policy.

## F. Arbitration must be reproducible (AC-16, §12)

The policy may be learned (hierarchical heads), but **applying** it MUST be deterministic given
(policy version, goal set, constraints, resource snapshot) — otherwise AC-16 is untestable and
"why A over B" has no auditable answer. Hard constraints are a pre-filter, never a term in the
utility function.

## G. Communication channels: Workshop-only through cutover (CUT-35, §24)

An inbound email/message/voice adapter shipped before delegation validity (CUT-20) and
approval binding are hardened is an attack surface: "a message from the user's address" must
not be able to drive the agent. The channel abstraction (identity → project scope → authority
resolution) is specified now; only the Workshop adapter is implemented before cutover. Other
adapters are post-cutover **[confirm]**.

## H. Gap — multi-agent shared projects (proposed CUT-40)

Not in the 25. A shared project with N members has N project instances (one per member's
personal agent) acting on the same project goals and project memory. CUT-19 arbitration is
single-agent. The specification MUST define project-scope coordination: a project-level arbiter
/ lease above per-agent arbitration, and a rule that **autonomous structural changes in shared
projects (goal restructuring, promotion out of project scope, authority changes) require a human
member's confirmation** unless an explicit project delegation says otherwise. Owner: W3
(contracts in W0). AC: proposed AC-51 — two members' instances cannot both restructure the same
goal set; conflicting structural intents escalate to the members.

## I. Promotion direction (§6)

Because the personal agent MUST NOT read project memory, promotion candidates MUST be
**authored in project scope as de-contextualized proposals** ("user prefers alternatives before
choosing", never "user compared three brake pads on the Honda") and **reviewed from personal
scope**, user-in-loop by default. The project instance proposes; the personal scope disposes.
Provenance is preserved as a reference the project scope can resolve, not as content the
personal scope can read.

## J. Hierarchical learning: two levels first (CUT-23, §20)

Start system → project. Add personal / goal / task / execution-condition levels only when
evidence density justifies them, or the heads are sparse and noisy. Fits the existing contextual
Thompson-sampling heads in `maistro/decisions/`. Project evidence never becomes a global prior
except through the promotion gate.

## K. Acceptance-criteria discipline (§Part IX)

Fifty ACs invite "AC theater". Tier them: **AC-13..AC-38 are cutover-blocking**, **AC-39..AC-50
are milestone-gated** (W5–W7). Isolation ACs need adversarial fixtures, not scope-filter unit
tests — e.g. AC-28's fixture places a near-duplicate of a sibling project's memory and asserts
it is unreachable by relevance. Skipped tests never satisfy an AC.

## L. Decisions submitted for confirmation — orchestrator recommendation **[confirm]**

1. **Global promotion eligibility** — explicit classification gate (scope, sensitivity,
   confidence, generalizability) + user-visible promotion audit log; default is *stay local*;
   no silent automatic promotion.
2. **Hierarchical Bayesian learning** — yes, per note J.
3. **Cross-project sharing** — explicit, scoped, audited operation only; never implicit.
4. **Shared-project membership** — project-scoped memory is shared among members; personal
   global memory is never exposed to other members; plus the CUT-40 coordination rule.
5. **Milestone placement** — as proposed in §29.

## M. Repository facts the consolidation must respect

- Specification under consolidation: `docs/architecture/persistent-agent.md` (271 lines; §1–7
  original, §8 amendments CUT-01..14 that supersede parts of §1–7). Git history is the evidence
  of what was superseded; the consolidated text carries no amendment layer.
- ADRs to bind by ID (read `docs/adr/ADR-INDEX.md`): d5af core owns execution; 1c9d run-scoped
  approval decision; b7f4 canonical asynchronous interaction contract; b51e + 2861 project-first
  composition / Workshop core protocols; b398 + e6f9 version-pinned operations and portable
  operation descriptions; a9c4 one governed promotion contract; 5445 learning promotes on
  evidence; b118 execution budget policy; 3807 revision-bound convergence and retirement
  evidence; ebe5 decision engine and preference learning; 120226-b0d9 execution record shape;
  e4bb verification-aware execution contracts; 104 extension least-authority.
- Cutover evidence already in-tree: `WORKSPACE-CUTOVER-PLAN.md`, `WORKSPACE-CUTOVER-FINISH-PLAN.md`,
  `WORKSPACE-RETIREMENT-DELETE-MAP.md`, `CONDUCTOR-PERSISTENCE-MAP.md` in this directory.
- The signed capability/delegation chain from #2882 is **not yet merged** into this branch
  (no `capability.py` under `packages/`); the delegation contract in the specification must name
  it as the intended seam and W0 must track its landing.
- Existing seams to reference rather than reinvent: `maistro/agent_session/` (store twins +
  conformance suite, `loop.py`, `authoring.py`), `maistro/goals/` (`ScopedGoalStore` CAS,
  `reconciliation/`), `maistro/decisions/` (Linear-TS heads, refit, routing), `maistro/users/`
  (canonical `User`), `maistro/runs/store.py` (`RunStore`).

## N. Owner decision 2026-12-21 — shared projects (resolves note L item 4; supersedes note H)

**Decision.** A shared project has **one persistent agent shared among all its members** — a
project-owned agent — not one instance per member's personal agent. Members' personal agents
interact with it as counterparties. **Shared projects are not in v1** (v1 = the cutover path,
M1–M3), but nothing in v1 may preclude them.

**Consequences (normative):**
- The identity invariant is *one agent per project*, named `ProjectAgent`. In v1 every project is
  single-member and its ProjectAgent is realized as the owner's personal agent manifested in the
  project — and only then may it bind that owner's personal-global scope. The proposal's
  principle "one instance per user-project relationship" is revised accordingly.
- Non-preclusion rules for v1 contracts: (a) ProjectAgent is first-class, never typed as
  (PersonalAgent, Project); (b) project-scoped memory/goals/skills/authority are keyed by
  project, never by (user, project); (c) personal-global memory binds to a session principal,
  never to a project — a multi-member ProjectAgent holds no member's personal-global scope;
  (d) Project↔User is membership (v1 cardinality exactly one), not a bare owner column;
  (e) every inbound interaction with a ProjectAgent carries an authenticated principal +
  membership + delegation — never assume human or owner; members' personal agents use this same
  channel post-v1.
- CUT-40 (two members' instances contesting the same goals) cannot occur — superseded.
  Proposed AC-51 withdrawn. AC-26 reworded: a ProjectAgent reads personal-global memory only when
  the project is single-member and it is that member's personal agent. AC-38 stays, tiered
  post-v1. The human-confirmation rule for autonomous structural changes is re-evaluated when
  shared projects are designed.
- W4 scope shrinks: no member-management or sharing UI before cutover.

## O. W0 scope-scout evidence (2026-12-21) — memory scope today

Paths relative to `packages/maistro-core/src/maistro/`. `MemoryScope` has no `project` member
(`types/memory.py:173-180`). `episodic_memories` carries org/team/agent/user/scope columns plus a
`project_id` that is "independent of the scope hierarchy" — the default `retrieve` ignores it
(`persistence/pg_episodic.py:168-178`) and an identity-less caller sees all non-global rows
(`:319-324`). `learnings` have no project axis (`persistence/learning_scope.py:24-55`). Decision
heads are keyed on `user_id` only (`decisions/preference_store.py:88-124`, migration 080).
`outcomes` is the only store that enforces project, fail-closed (`persistence/outcome_scope.py:14-27`).
`agent_session.get_session(session_id)` fetches by bare id (`agent_session/store.py:66`,
`agent_session/pg_store.py:194`). Working memory is one projection per workspace
(`memory/working/indexed.py:136-141`). No stores exist yet for summaries, evaluation datasets or
training trajectories. Recommended contract: frozen `MemoryScopeKey(org_id, user_id, project_id,
agent_id)` from `EpisodicMemory` fields (`types/memory.py:395-401`); add `project` to the enum and
`SCOPE_RANK`; enforce as WHERE predicates at the store protocol boundary, mirroring
`outcome_scope.py` and `goals/authorization.py:41-45`. Order of change (W1): episodic → learnings
→ decision heads.
