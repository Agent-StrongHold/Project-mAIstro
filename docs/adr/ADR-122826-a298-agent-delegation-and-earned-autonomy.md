---
id: ADR-122826-a298
title: "Agent delegation and earned autonomy — stable agent IDs, server-held keys, default-on access and feedback-calibrated autonomy"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-28
history:
  - status: Proposed
    date: 2026-12-28
    reason: owner decisions recorded ahead of implementation in #3372-#3376; the registry status moves to Accepted with the implementing work
substrate:
  - maistro-engine#ADR-121426-c8e1
  - maistro-engine#ADR-068
  - maistro-engine#ADR-121626-ebe5
implements: []
related:
  - maistro-engine#ADR-021
  - maistro-engine#ADR-050
  - maistro-engine#ADR-051
  - maistro-engine#ADR-054
  - maistro-engine#ADR-092326-7ed7
  - maistro-engine#ADR-122826-b452
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122826-a298: Agent delegation and earned autonomy

The rules in the Decision section are the project owner's direction from 2026-12-28. The
numbers and defaults under *Tunable defaults* are starting proposals. This record keeps the
registry's initial status until implementation lands, because accepting a decision with no
proven criteria lowers the floored design-coverage measure.

## Context

[ADR-121426-c8e1](ADR-121426-c8e1-signed-workshop-agent-capability-chain.md) made delegated
Run admission require a signed, expiring capability chain. Four gaps keep it from serving a
real persistent agent:

- Production has no trusted user-root resolver, so every delegated admission is refused.
- The delegate is named `workspace-agent:{workspace_id}`. That name says nothing about whose
  agent it is or what kind, and comes from the roster identity in ADR-092326-7ed7.
- The `run` capability admits any Graph in the Workspace. There are no per-action permissions,
  resources or budgets on the chain.
- Access is off until an owner grants it, and nothing renews an expiring chain.

Two earlier decisions already cover learning what a user would approve.
[ADR-068](ADR-068-unified-authorization-and-elevation.md) §E defines RLPHD, a glass-box
predictor per principal and action class, implemented in
`maistro.security.sentinel.rlphd`. [ADR-121626-ebe5](ADR-121626-ebe5-discriminative-decision-engine-and-preference-learning.md)
defines per-user preference learning in `maistro.decisions`. This record builds on both.

## Decision

Behavior lives in `maistro-core`, its API in `maistro-server`, and its user interface in
`packages/maistro-workshop`. All state below is durable across restarts and replica changes.

### 1. A stable agent ID with an attached authority record

An agent ID combines **user, Workspace, agent type and a UUID**. The system issues it, the
namespace is reserved, and the Workspace part may be empty for the persistent agent above all
Workspaces. The first types are `persistent` and `task`.

Everything that can change is kept in an authority record attached to the ID: the task, the
parent agent, whether the agent may delegate, permissions, resources, tools, memory access,
budget, approval rules and expiry. Changing any of these leaves the ID alone. The runtime reads
authority from the record, so the text of an ID or of a graph node grants nothing.

### 2. The server holds the signing keys

The server holds one signing key per user and one per delegated agent. Keys are ordinary
standalone Ed25519 keys, following the baseline in
[ADR-021](ADR-021-conductor-seed.md). Deriving them from the Conductor Seed remains an opt-in on
a dedicated path, since `m/44'/9000'/0'` and `/1'` are already assigned. Device-held user keys
may be added later behind `TrustedUserRoots`.

Private keys are encrypted at rest in durable shared storage, under deployment key material kept
outside that storage. Only the runtime can use them, through a fixed signing interface. Without
deployment key material, delegation stays refused.

### 3. Short-lived chains renew automatically

A persistent agent's chain is short-lived and the server renews it while access remains on. A
Run paused past its original expiry may continue under a renewed chain from the same grant.
Expiry bounds the permission. It does not end the persistent agent. A task agent's authority
ends with its task or at a fixed deadline.

### 4. Access is on by default

The persistent agent may act on the user's behalf in every Workspace the user owns, and the
user can turn this off. An opt-out is durable. Default-on access says that the agent may act.
How far it may act is set by section 6.

### 5. Limits that always need approval

However much autonomy an agent has earned, the user must approve:

1. granting permissions, changing access, or raising the agent's own limits;
2. reading or changing credentials and secrets;
3. permanently deleting data or a Workspace;
4. spending more real money than the user budgeted for the goal, project or task.

Spending inside that budget needs no separate approval. A governed invocation may still attach
a credential without exposing it to the agent. ADR-068's hard limits continue to apply.

### 6. Autonomy is earned and self-calibrating

In the owner's words:

> Starting with extremely direct request with little to no risk, as the agent receives positive
> feedback and/or little to no redirection autonomy slowly increases until redirection begins to
> go up. Then autonomy moves back one level until the decision engine can learn to better
> predict the users preferences. Then it becomes self calibrating. It is allowed as much
> autonomy as it is able to do what the user would approve.

- A level belongs to one action kind in one Workspace for one user. A new pair starts from a
  shared level the agent carries over.
- Positive feedback and the absence of redirection raise a level gradually.
- When redirection rises, the level drops by one and stays there until prediction improves.
  The system then self-calibrates, acting where it expects the user's approval and asking
  elsewhere.
- The predictor extends RLPHD and the decision engine, and Sentinel enforces the result. This
  creates no second approval path. Feedback counts through the same events as other user
  decisions.

### 7. Randomized reviews

At random intervals the user reviews a random sample of autonomous actions taken for them.
Reviews are how the user oversees delegation in place of manual renewal. A review that is
repeatedly dismissed or ignored appears as a popup over the UI. An unanswered review does not
stop renewal.

## Tunable defaults

These were proposed while drafting and are configuration, open to change during implementation.

### Identity and keys

- Encode IDs as `agent/{user}/{workspace}/{type}/{uuid}` with each part escaped and `-` for no
  Workspace.
- Chains last 24 hours and renew after 12. A rotated user key stays trusted for at most one
  chain lifetime on chains issued before rotation, unless the rotation follows a compromise.

### Authority

- No budget means a budget of zero.
- An action with no classification requires approval.

### Autonomy ladder

| Level | The agent may do without asking |
|---|---|
| 0 | Carry out direct, low-risk requests |
| 1 | Prepare and suggest work on its own |
| 2 | Make low-impact reversible changes |
| 3 | Run multi-step work inside the Workspace |
| 4 | Take external actions and spend within budget |

- Promote one level after at least 20 outcomes over at least 3 days with redirection at or
  below 10%.
- Demote one level when redirection over the last 10 outcomes exceeds 30%.
- Signal weights: explicit approval or denial 1.0, an edit or undo 0.7, silence past the
  correction window 0.2, matching ADR-121626-ebe5.
- Leave recovery once at least 20 later outcomes show calibration within target. Require more
  evidence for each repeated demotion so levels do not oscillate.
- In self-calibrating mode, act when the lower bound of predicted approval clears a threshold
  that rises with impact.
- Start a new pair one level below the median of the user's established levels, and never
  above level 2.
- Predictor inputs come from the runtime. Exploration never goes above the current level.

### Reviews

- Draw the next review 5 to 14 days after the last, for 5 actions or fewer.
- Oversample costly or hard-to-undo actions and correct for the sampling probability in
  learning.
- Keep at most one open review per user. Show the overlay after 3 dismissals or ignored
  showings.
- Reviews are system oversight, outside the agent's attention budget (#3300).

## Relationship to earlier decisions

- **ADR-068 §E.** RLPHD stands in only where the human opted in. For the persistent agent,
  default-on access with an opt-out takes that place. Admin elevation, blocked actions and
  budget vetoes are unchanged. The implementing change amends ADR-068 accordingly.
- **ADR-051.** Its first-run approval and escalation for irreversible actions need reconciling
  with in-budget spending when #3374 lands.
- **ADR-092326-7ed7.** How the new ID relates to the roster ID is settled with #3281 and #3372.
- **ADR-121626-ebe5.** Preference learning sizes the autonomy inside the user's authority. It
  never widens that authority.

## Rollout

Implementation proceeds in order: #3372 (IDs and records), #3373 (keys and renewal), #3374
(permissions and limits), #3375 (adaptive autonomy), #3376 (reviews). Default-on access is
enabled in a deployment only once #3374 and at least the starting level of #3375 are enforced.

## Acceptance Criteria

- [ ] **AC-1**: Agent IDs are stable and system-issued, and authority comes only from the
  attached durable record. (#3372)
<!-- ac-state: unproven AC-1 - implementation tracked in #3372 -->
- [ ] **AC-2**: Server-held keys sign and renew chains in production, and default-on access
  honors a durable opt-out. (#3373)
<!-- ac-state: unproven AC-2 - implementation tracked in #3373 -->
- [ ] **AC-3**: Actions outside scope are refused and the four reserved classes always require
  approval. (#3374)
<!-- ac-state: unproven AC-3 - implementation tracked in #3374 -->
- [ ] **AC-4**: Autonomy rises with good feedback, drops one level when redirection rises, and
  then self-calibrates. (#3375)
<!-- ac-state: unproven AC-4 - implementation tracked in #3375 -->
- [ ] **AC-5**: Randomized reviews sample autonomous actions, feed learning, and escalate to an
  overlay when ignored. (#3376)
<!-- ac-state: unproven AC-5 - implementation tracked in #3376 -->

## Alternatives considered

- **Device-held user keys.** Stronger against a compromised server, but every grant and renewal
  would need that device.
- **Periodic manual renewal.** Catches forgotten access by stopping work. Reviews check the
  agent's actual behavior without that.
- **Pausing the agent when reviews are ignored.** Rejected in favor of escalating the prompt.
- **Fixed permission tiers or one global level.** A fixed tier cannot grow with trust, and one
  level lets trouble in a single area restrict everything.

## Consequences

### Positive

- Delegated work can run in production without per-Workspace setup.
- Users see and correct what their agent really does, and the agent earns room as it improves.

### Negative / Trade-offs

- Whoever controls the running server can sign for any user.
- Default-on access depends on correct action classification and on limits landing first.
- Per-kind levels accumulate evidence slowly, and silence is a weak approval signal.

### Neutral

- Team-owned agents and shared projects remain post-v1 work (#3243).
