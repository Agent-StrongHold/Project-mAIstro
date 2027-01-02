---
id: SPEC-122926-caf2
title: "Workshop cutover acceptance — core, server and a new UI, with Hive Conductor absent"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
substrate:
  - maistro-engine#ADR-019
  - maistro-engine#SPEC-100126-c041
implements:
  - maistro-engine#ADR-122926-bda0
related:
  - maistro-engine#ADR-122926-d99a
  - maistro-engine#ADR-122926-9d21
  - maistro-engine#ADR-122926-901d
  - maistro-engine#ADR-122926-d90d
  - maistro-engine#ADR-122926-7d6f
supersedes: []
blocks: []
blocked-by: []
contracts: []        # kinds declared here once the cutover checks land their marked tests
tests: []
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-122926-caf2: Workshop cutover acceptance

- **Date:** 2026-12-29
- **Decision:** [ADR-122926-bda0](../adr/ADR-122926-bda0-core-server-workshop-cutover.md)
- **Direction:** [CORE-SERVER-WORKSHOP.md](../architecture/CORE-SERVER-WORKSHOP.md)
- **Owner decisions:** [OWNER-DECISIONS.md](../architecture/OWNER-DECISIONS.md)
- **Issues:** #3220, #3229, #3230, #3231, #3232, #3234, #3378, #3379, #3380, #3332, #3333, #3336, #3339, #3345, #3374
- **Technical area:** product layers, cutover, Workshop UI, persistent Agent

## Context

The owner direction says what to build. A builder still needs a pass or fail
condition for each piece. SPEC-100126-c041 measures Phase 0 seams, and several
of those criteria name Hive Conductor. Issue #3230 lists certification
scenarios. Owner decision 23 drops the Hive data migration that #3230 AC-11
still describes.

This spec registers the cutover criteria with stable ids. None is proven by
this document. The pull request that proves a criterion marks the test with
`@pytest.mark.ac("SPEC-122926-caf2/AC-N")` and removes that criterion's
unproven marker.

M1 proves the API, the Agent, model setup, durability and recovery.
M3 proves the Workshop screens and the Hive-absent certification.
Cutover requires every criterion below.

## Goals

- Give each cutover criterion a stable `SPEC-122926-caf2/AC-N` id.
- State the observation that passes and the observation that fails.
- Accept the rebuilt stack only when certification runs with Hive Conductor
  absent.

## Non-goals

- Implementing Workshop, the Agent loop, or the missing stores in this
  document.
- Migrating Hive Conductor data, routes or frontend sources.
- Earned-autonomy growth, randomized action reviews, team-owned agents, and
  shared projects. Those stay after v1.0.
- Replacing SPEC-100126-c041. Phase 0 seam contracts still apply, on the new
  stack.

## Decision

Build the product in `maistro-core`, `maistro-server` and
`packages/maistro-workshop`. Use Hive Conductor only as the checklist.
Prove each criterion with a behavioral test against the new stack.

A skipped test does not satisfy a criterion. PostgreSQL and multi-process
scenarios have to execute.

## Build map

| Criterion | Stage | Layer that must change | Owning work |
|---|---|---|---|
| AC-1 | M3 | Workshop | #3234, #3225 |
| AC-2 | M1 | core and server | #3220, #3229 |
| AC-3 | M3 | checklist record | #3220, #3234 |
| AC-4 | M1 | server drivers | #3234 |
| AC-5 | M1, then M3 | core operation, server, Workshop | #3230, #3378 |
| AC-6 | M1 | core Binding, server setup | #3332, #3333 |
| AC-7 | M1 | setup | owner decision 17 |
| AC-8 | M1 | durable stores | #3345 |
| AC-9 | M1 | Agent and memory | #3379, #3380 |
| AC-10 | M1 | Run recovery | #3336 |
| AC-11 | M3 | Workshop screens | #3225, #3232 |
| AC-12 | M3 | certification | #3230 |
| AC-13 | M1 | Agent policy and budget | #3374, #3339 |
| AC-14 | M1 | memory | owner decisions 6–8 |
| AC-15 | M3 | Workshop setup | owner decision 23 |
| AC-16 | M1 | server transports | owner decision 21, #3378 |

## Acceptance criteria

Each id is stable for `@pytest.mark.ac` marking. The proving test names the
fixture, the action, and the observation below.

<!-- ac-state: unproven AC-1 - proven when packages/maistro-workshop starts against maistro-server and imports no Hive Conductor module (#3234, #3225) -->
- **AC-1** (#3234, #3225): `packages/maistro-workshop` is the product UI.
  Starting it against `maistro-server` serves the Workshop shell. The
  package's production import graph contains no `hive-conductor` module.
  A missing package, a UI that calls Hive Conductor, or a Hive import fails
  the criterion.

<!-- ac-state: unproven AC-2 - proven by a package-boundary check on core, server and Workshop -->
- **AC-2** (#3220, #3229): an operation a CLI or API can use is implemented
  in `maistro-core`. The matching `maistro-server` route calls that
  operation and returns its result. Workshop stores presentation state
  only: tab layout, selection and view preferences. A second copy of the
  domain rule in the server or the UI fails the criterion.

<!-- ac-state: unproven AC-3 - proven by a disposition for every Hive capability the cutover keeps or drops -->
- **AC-3** (#3220, #3234): every capability named by the checklist sources
  in CORE-SERVER-WORKSHOP.md has one disposition: reimplemented in core,
  server or Workshop, or dropped with a written reason. Hive Conductor can
  be removed only when no capability is blank. A rename or a code move
  recorded as reimplementation fails the criterion.

<!-- ac-state: unproven AC-4 - proven by running the product drivers with Hive Conductor absent -->
- **AC-4** (#3234): a deployment whose process list does not include Hive
  Conductor starts graph execution, goal reconciliation and admitted-Run
  execution from `maistro-server`. One admitted Run reaches a terminal
  state. A driver that starts only inside Hive Conductor fails the
  criterion.

<!-- ac-state: unproven AC-5 - proven by one operation through API, Agent and Workshop -->
- **AC-5** (#3230, #3378): one named operation invoked through the API, the
  Agent and Workshop applies the same authorization decision and writes the
  same canonical record. M1 proves the API and the Agent. Cutover also
  proves Workshop. A caller that skips the shared core operation fails the
  criterion.

<!-- ac-state: unproven AC-6 - proven by M1 setup against a test gateway (#3332, #3333) -->
- **AC-6** (#3332, #3333): a fresh install starts with no model access and
  answers that a provider needs to be connected. After the user approves a
  provider, a model call uses that Binding. Revoking the Binding makes the
  next call fail with the same provider-needed answer. A restart leaves the
  revoked Binding revoked and creates no new Binding.

<!-- ac-state: unproven AC-7 - proven by setup creating the two identities -->
- **AC-7**: setup creates one regular user account and one admin identity.
  The admin identity has no interactive login. A privileged action succeeds
  only after just-in-time elevation, and the elevation ends. An admin
  password login, or a second regular user created by setup, fails the
  criterion.

<!-- ac-state: unproven AC-8 - proven by restart of a durable deployment (#3345) -->
- **AC-8** (#3345): conversation history, provider and user settings,
  created assets, backlog, campaigns and Goal reconciliation survive a
  process restart and a rolling restart. Production startup fails when a
  required product store would be kept only in memory. Owner decision 20
  allows a durable store other than PostgreSQL. A store that forgets the
  record after restart fails the criterion.

<!-- ac-state: unproven AC-9 - proven by an Agent conversation against maistro-server (#3379, #3380) -->
- **AC-9** (#3379, #3380): one durable Agent exists per user, with one
  instance per context. A conversation turn through `maistro-server`
  reaches that Agent and returns an answer. The Agent starts a graph only
  when the user asked for that work. A read of that conversation or its
  memory by another user, or from another project, fails.

<!-- ac-state: unproven AC-10 - proven by the interrupted-Run recovery scenarios on develop (#3336) -->
- **AC-10** (#3336): a safely retryable interrupted Run is retried at most
  the configured limit. An unclear outside effect asks the user or checks
  with the provider before repeating. An abandoned chat is marked
  interrupted and is not replayed from session history. An unanswered
  recovery question expires and does not approve a repeat.

<!-- ac-state: unproven AC-11 - proven by the Workshop walking skeleton (#3232, #3225) -->
- **AC-11** (#3225, #3232): Workshop shows the Agent conversation, goals,
  approvals and audit from `maistro-server`. After disconnect and
  reconnect, those views show the server state and Workshop does not
  resubmit the earlier command. M1 may prove the same reads through the
  API. Cutover requires the screens.

<!-- ac-state: unproven AC-12 - proven by the certification gate with Hive Conductor absent (#3230) -->
- **AC-12** (#3230): certification runs against `maistro-core`,
  `maistro-server` and `packages/maistro-workshop` with Hive Conductor
  absent. Each scenario below executes:
  - kill the Agent during a decision, restart, and observe one logical
    operation;
  - run two server processes and observe that only the fenced owner
    advances a reconciliation decision;
  - revoke delegation during a Run and observe that the next unauthorized
    effect is refused;
  - evaluate a graph that writes externally, in replay, simulation, shadow
    or sandbox, and observe that the production effect is not repeated;
  - exhaust a goal budget and observe that autonomous work suspends and
    recorded progress remains;
  - read memory across two users and two projects and observe isolation;
  - promote a graph version, roll it back, and observe that older Runs stay
    pinned to their original version;
  - import a project pattern and compose its widgets with no dedicated
    frontend page added for that pattern;
  - launch the supported system and observe that Hive Conductor is absent.
  Certification does not migrate a Hive Conductor installation. A skipped
  scenario fails the criterion.

<!-- ac-state: unproven AC-13 - proven by the always-ask and budget checks (#3374, #3339) -->
- **AC-13** (#3374, #3339): the Agent cannot grant itself a permission,
  read or change a secret, permanently delete data, or spend more real
  money than the user budgeted. A missing real-money budget counts as zero
  and asks. Model spending stays unlimited until the user sets a limit.
  A set limit is enforced before the provider call. Autonomous action is
  allowed by default in a Workspace the user owns, and stops when the user
  turns it off.

<!-- ac-state: unproven AC-14 - proven by local memory and a permission prompt before generalization -->
- **AC-14**: a memory stays in the context where it was learned. The Agent
  asks before generalizing it. The user can ask to remember a fact or to
  make a lesson general. A silent promotion into another project or into
  the user's general memory fails the criterion.

<!-- ac-state: unproven AC-15 - proven by Workshop setup with a Hive installation present and unused -->
- **AC-15**: Workshop setup starts from an empty product state. Active
  Runs, approvals, sessions, identities and layouts from a Hive Conductor
  installation are left untouched and unread. Recovery of the new stack's
  own active Runs and approvals still survives restart, under AC-8 and
  AC-10.

<!-- ac-state: unproven AC-16 - proven by the transport declared for each server operation -->
- **AC-16** (#3378): each `maistro-server` operation uses the transport
  declared for it. Chat streams. A latency-sensitive call uses the
  operation's request transport. A Workshop or Agent caller of that
  operation uses the same transport contract. A chat turn delivered only
  as a single buffered response fails the criterion.

## Testing

Each criterion is proven by a behavioral test marked
`@pytest.mark.ac("SPEC-122926-caf2/AC-N")`. The proving pull request removes
that criterion's unproven marker. A unit test that never starts
`maistro-server` does not prove AC-4, AC-6, AC-8, AC-9, AC-10 or AC-16. A
certification run that still imports or starts Hive Conductor does not prove
AC-1, AC-4, AC-12 or AC-15.

## Open questions

- The persistent-agent specification is still only on PR #3196. When it
  lands, its acceptance ids should point at these criteria or replace them
  explicitly.

## References

- [ADR-122926-bda0](../adr/ADR-122926-bda0-core-server-workshop-cutover.md)
- [CORE-SERVER-WORKSHOP.md](../architecture/CORE-SERVER-WORKSHOP.md)
- [OWNER-DECISIONS.md](../architecture/OWNER-DECISIONS.md)
- [SPEC-100126-c041](SPEC-100126-c041-workspace-cutover-phase-0-contract.md)
- [#3230](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3230)
