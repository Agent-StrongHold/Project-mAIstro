---
id: ADR-122926-d99a
title: "One Agent for the user, Subagents in graphs, and Task as a planned step"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #3379, #3380, #3382, #3383 and #3384; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-018
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-082326-c126
  - maistro-engine#ADR-092326-7ed7
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Agents
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-d99a: One Agent for the user, Subagents in graphs, and Task as a planned step

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #3379, #3380, #3382, #3383, #3384 and #3337.

## Context

The older product kept a roster of named agents, a Workspace Agent, and a task queue whose "tasks" were execution jobs. The rebuild introduces a user-owned persistent agent.

## Decision

### Vocabulary

| Term | Meaning |
|---|---|
| Agent | The user's persistent agent and the only agent the user interacts with |
| Subagent | A narrowly scoped, model-driven step in a graph |
| Team | A graph of Subagents, possibly nested inside another |
| System worker | A deterministic maintenance job (ADR-122926-901d) |
| Goal | What the Agent is trying to accomplish |
| Task | A step planned toward a Goal. The word has no other product meaning. |
| Run | One execution of a graph |

The chain is Goal, Task, Run, NodeRun, Attempt, Invocation. A Task may have several Runs.

### Subagents and Teams

- A Subagent has typed inputs and outputs and a reusable definition. The Agent orchestrates Subagents like tools.
- Authority and budget narrow at each level. Authority comes from the attached record in #3372, where the type is called `task`.
- A Subagent serves the work it was created for. Its definition persists, and it keeps no independent memory.
- Improvements to a Subagent or Team use the shared evaluation and promotion path.
- M1 builds the general Subagent node. Nested Teams follow with planning, and M1 leaves room for them.

### Identity

The Workspace Agent of ADR-092326-7ed7 and the user-owned persistent agent are one durable Agent, with an instance for each context. IDs and delegation follow #3372 and #3373. #2882 is superseded: its grant record is recreated on the stable agent ID and authority record, and its admission, revocation, resumption and audit criteria are recreated on #3373. Narrowing or revoking authority stops later effects in a running job (#3374).

### Delegation

- Handing part of a job to another agent inside the installation runs as an ordinary child Run on the regular queue. The child inherits the parent's project, never exceeds its authority or budget, and has a deadline (#3337).
- Delegation across installations waits for v1.2 with the agent economy (#2889, #2890). Until then the inbound endpoint is unavailable.
- v1 leaves room for that economy: attributable agent identities, chains of grants each narrower than its parent, nested budgets with extensible units, child Runs that record their parent, and governed calls for outside agents.

### Execution and planning

- The execution task queue is retired. Idempotent admission belongs to Runs.
- A Task belongs to a Goal, may be assigned to the user or the Agent, has order and priority, and links to its Runs. It arrives in M3, reusing durable backlog or goal storage where it fits.
- Useful wave planning moves onto graph nodes and the separate wave executor is deleted.

### Milestone split

M1 delivers the Agent foundation, durable turn admission, the conversation loop that answers and starts graphs, and graph execution on `maistro-server`, proven by an API client. In M1 the Agent may answer and start a graph only when the user asked for that work; anything beyond that asks. The earned-autonomy learning ladder stays after M1.
<!-- ac-state: decision-unproven ADR-122926-d99a - the M1 starting-autonomy amendment is recorded ahead of #3380; the Agent loop criteria stay unproven until that issue lands --> Contracts and isolation for whatever M1 stores come first. Workshop screens, Goal creation by the Agent, confirmations and planning follow in M3.

## Relationship to earlier decisions

- [ADR-092326-7ed7](ADR-092326-7ed7-workspace-agent-identity.md): replaced by the user-owned Agent model when #3379 lands, coordinated with #3281.
- [ADR-018](ADR-018-task-record-persistence.md): retired with the execution queue.
- [ADR-082326-c126](ADR-082326-c126-chat-turn-run-granularity-and-retention.md): one Run per turn carries over to the new conversation path.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: A durable Agent and its scoped instances back conversation. (#3379)
<!-- ac-state: unproven AC-1 - implementation tracked in #3379 -->
- [ ] **AC-2**: Turns reach the Agent loop and recover without duplicates. (#3380)
<!-- ac-state: unproven AC-2 - implementation tracked in #3380 -->
- [ ] **AC-3**: A Subagent node runs within its contract, authority and budget. (#3382)
<!-- ac-state: unproven AC-3 - implementation tracked in #3382 -->
- [ ] **AC-4**: Execution no longer uses a task queue. (#3383)
<!-- ac-state: unproven AC-4 - implementation tracked in #3383 -->
- [ ] **AC-5**: The wave executor has no lifecycle of its own. (#3384)
<!-- ac-state: unproven AC-5 - implementation tracked in #3384 -->
- [ ] **AC-6**: In-installation handoff runs as a child Run, and cross-installation delegation stays unavailable. (#3337)
<!-- ac-state: unproven AC-6 - implementation tracked in #3337 -->

## Alternatives considered

- **Keep a general roster.** Two agent systems would compete.
- **Keep tasks as receipts.** One word would mean both a plan and an execution.

## Consequences

### Positive

- User-facing and internal concepts have one name each.

### Negative / Trade-offs

- M1 now depends on Agent identity and delegation.
