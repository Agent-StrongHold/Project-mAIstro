# Owner decisions

**Owner decisions, 2026-12-28 and 2026-12-29.** Each entry records a decision the
owner made and the open work it changes. Where an older document, issue or ADR
says otherwise, the decision below takes precedence until that record is updated.

Product layers are described in [CORE-SERVER-WORKSHOP.md](CORE-SERVER-WORKSHOP.md).
The cutover acceptance criteria are
[SPEC-122926-caf2](../specs/SPEC-122926-caf2-workshop-cutover-acceptance.md).
The persistent-agent specification, `docs/architecture/persistent-agent.md`, is on
[PR #3196](https://github.com/Agent-StrongHold/Project-mAIstro/pull/3196) and is
not on `develop` yet. References to its sections use the symbol §.

## Agent identity

1. **One Agent per user.** The Workspace agent of
   [ADR-092326-7ed7](../adr/ADR-092326-7ed7-workspace-agent-identity.md) and the
   user-owned persistent agent are one durable Agent with continuity across
   projects, chats and Runs.
2. **Instances per context.** Each context, such as a Workspace, project, chat or
   Run, gets an instance of that Agent with its own scope, memories, context,
   role, behavior and permissions.
3. **Agent identifiers.** An agent ID is a stable, system-issued combination of
   user, Workspace, agent type (for example persistent or task) and UUID.
   Permissions, budget, expiry, tools and task details attach to that ID and are
   checked against a stored record. The existing `workspace-agent:{workspace_id}`
   grant identity stays valid as the Workspace instance's ID until it is
   reconciled.
4. **Only the Agent talks to the user.** Other agents are narrowly scoped
   subagents that act as nodes in the graphs the Agent orchestrates and improves.
   The vocabulary is **Agent**, **Subagents**, **Teams** (possibly nested graphs
   of subagents) and deterministic **System workers**.
5. **Goals, tasks and Runs.** A Goal is what the Agent is trying to accomplish. A
   Task is only a step planned toward a Goal. Execution is a Run, which keeps its
   canonical meaning.

Changes: [#3281](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3281)
reconciles ADR-092326-7ed7 with this model.

## Memory and learning

6. **Local by default.** Memories stay where they were learned and move only when
   needed.
7. **Ask before generalizing.** When the Agent judges a memory broadly
   applicable, it asks the user's permission to generalize it. The same lesson
   learned in several scenarios makes that request more likely.
8. **User-initiated generalization.** The user can ask to make something a general
   rule, or say "remember that".
9. **Learning from every decision.** Decision scoring and preference learning
   cover every user decision, including widget replacements, widget locks and
   edits that regenerate an Agent response. User actions are recorded and attune
   the Agent to the user.

Changes: §6.1 to §6.5, AC-31 and AC-33 make promotion local and user-reviewed,
with no silent promotion; decisions 7 and 8 add agent-initiated requests, the
repeated-lesson signal and user-initiated requests. §15.3 schedules the promotion
implementation after cutover.

## Autonomy and delegation

10. **On by default.** The Agent may act autonomously by default in every
    Workspace the user owns, and the user can turn this off.
11. **Growing autonomy.** Autonomy starts with direct, low-risk requests and
    grows with positive feedback and few redirections. When redirections rise,
    autonomy drops one level until the decision engine predicts the user better,
    then settles at the autonomy the user would approve.
12. **Autonomy per action kind.** Autonomy levels are tracked per kind of action
    in each Workspace, starting from a shared level that carries over.
13. **Always ask.** At any autonomy level the Agent needs user approval to grant
    permissions, change access or raise its own limits; to read or change
    credentials and secrets; to permanently delete data or a Workspace; and to
    spend more real money than the user budgeted for the goal, project or task.
14. **Signing keys.** The server holds each user's delegation signing key.
    Device-held keys are a possible later option.
15. **Renewal and review.** The Agent's signed permissions renew automatically. At
    random intervals the user is asked to review a random sample of autonomous
    actions taken on their behalf. Repeatedly dismissed or ignored reviews
    escalate to a popup over the UI.

## Setup, accounts and spending

16. **Model access.** A new install boots without a model. Model access is
    authorized when the owner approves it during setup, which creates a durable,
    revocable model binding.
17. **Accounts.** Setup creates one regular user account and one admin identity.
    The admin identity has no interactive login and is used only for just-in-time
    privileged elevation.
18. **Spending limit.** Setup offers an optional overall spending limit. When the
    owner skips it, model spending stays unlimited. Budgets the user sets on a
    goal, project or task still apply.

Changes: [#3332](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3332),
[#3333](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3333) and
[#3339](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3339).

## Execution

19. **Interrupted Runs.** A Run interrupted by a crash or restart is retried a
    limited number of times when retrying is safe. When an outside effect may
    already have happened, the runtime checks with the provider or asks the user.
    An abandoned interactive chat is marked interrupted. This lifts the earlier
    v1.0 deferral of Run retry recorded in
    [#2279](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2279) and
    settles [#3336](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3336).

## Durability and transport

20. **State survives restarts.** All product state, including conversation
    history, provider and user settings, and created assets, survives reboots and
    rolling pod restarts. Postgres is not required for every store.
21. **Transport per operation.** On `maistro-server`, use the transport that fits
    each operation: RPC for latency-sensitive calls, REST where appropriate,
    streaming WebSockets for chat and voice, and parallel WebSocket connections
    when appropriate and necessary.

## Release and cutover

22. **v1.0 scope.** v1.0 includes the persistent Agent, its memory, and only the
    M2 security work the Agent depends on. This overrides the older `AGENTS.md`
    placement of that work in v1.1.
23. **Fresh start.** mAIstro's Workshop starts fresh, with no data migration from
    Hive Conductor. Hive Conductor remains only the checklist of capabilities.

Changes: the cutover path in §14 and
[#3286](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3286) calls
for a live migration of active Runs, approvals, sessions, identities and
layouts. Decision 23 drops that migration; the inventory and replacement steps
remain as the checklist.
