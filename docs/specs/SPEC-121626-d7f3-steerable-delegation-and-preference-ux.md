---
id: SPEC-121626-d7f3
title: "Steerable delegation card and preference transparency UX"
repo: maistro-engine
kind: spec
status: AC Defined
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
  - status: AC Defined
    date: 2026-12-16
substrate:
  - maistro-engine#ADR-068
  - maistro-engine#ADR-074
  - maistro-engine#ADR-092326-7ed7
implements:
  - maistro-engine#ADR-121626-ebe5
related:
  - maistro-engine#SPEC-121626-6522
  - maistro-engine#SPEC-121626-c4b4
  - maistro-engine#ADR-121626-c306
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
  - boundary
tests:
  - packages/hive-conductor/backend/tests/test_decision_routing_routes.py
ac-modules:
  AC-4: '@flat/hive-conductor/routes.decision_routing'
  AC-5: '@flat/hive-conductor/routes.decision_routing'
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-121626-d7f3: Steerable delegation card and preference transparency UX

## Context

Users must see staged coordinator choices, override models and briefs, and inspect or reset learned
preferences without breaking Policy Gate or pinned hard rules.

## Goals

- HTTP routes: staging snapshot, preference feedback, inspect/reset learned weights.
- Workshop Agent dock: staged model badge + switcher, dashed Subagent Delegation Card, Pin/Not this.
- OpenAPI → `types.gen.ts`; `quality/shipped-surface-truth.json` entries.

## Non-goals

- Full persona authoring or Builders UI (separate specs).

## Decision

### API (hive-conductor)

- `GET /v1/workspaces/{id}/decision/staging` — model, reason, propensity snapshot. Candidates are the
  models the configured gateway serves, discovered as `GET /v1/settings/models` does; when discovery
  fails or is empty the answer is `available: false` with a reason and no model id, never an invented one.
  With no gateway configured (`not_configured`) the message says so and that the agent uses the default
  model saved in Settings. The gateway reports no tiers, so a choice the scorer explains only by the
  default tier gives the reason `no_tier_metadata`.
- `POST /v1/workspaces/{id}/decision/feedback` — override, pin, not-this, silent approval. A not-this
  counts against the option: its reward defaults to -1.0 (1.0 for the other kinds), and a not-this
  reward of zero or more is refused. Feedback on a family other than `coordinator_tier` is recorded
  but does not move the head staging reads, because heads are not yet kept per family.
- `GET /v1/profile/decision-preferences` / `POST .../reset` — inspect + reset user head.

### UI grammar

- Thread bar shows coordinator model + reason; click opens gateway model list.
- Delegation card: subagent model badge, editable brief textarea, context chips with weights.
- `Inspect learned preferences` modal; `Reset` calls reset endpoint (user scope only).

### Attribution

Actor labels follow Workshop grammar: `You` / `Agent` / `Gate` / `System`.

## Acceptance criteria

AC-1 to AC-3 are not proven yet. The HTTP routes exist and are tested; the
Workshop surfaces those criteria describe do not, and each says what is missing.
AC-4 and AC-5 are the route contracts themselves, proven by the route tests.

<!-- ac-state: unproven AC-1 - the staging route returns model, reason and propensity (tested), but the dock shows a badge only: no delegation card and no model switcher -->
- [ ] **AC-1** (Visible staging): Badge and card show model, reason, live switcher from
  `GET /v1/settings/models`.
<!-- ac-state: unproven AC-2 - the feedback route records structured feedback (tested), but no editable brief or context chips exist to emit it -->
- [ ] **AC-2** (Editable brief & chips): Edits emit structured feedback before dispatch; Assist
  respects confirm steps.
<!-- ac-state: unproven AC-3 - the inspect and reset routes work and reset clears only the caller's head (tested), but there is no Inspect view in the Workshop -->
- [ ] **AC-3** (Transparency & reset): Inspect shows summary; reset clears personal head only.
- [x] **AC-4** (Gateway-discovered staging): The staging route offers only models the configured
  gateway serves, discovered as `GET /v1/settings/models` does. When discovery fails, raises or
  returns nothing, or no gateway is configured, it answers `available: false` with a reason and no
  model id. A choice explained only by the default tier gives the reason `no_tier_metadata`.
- [x] **AC-5** (Feedback counts by kind): A not-this counts against the option: its reward
  defaults to -1.0 (1.0 for the other kinds), and a not-this reward of zero or more is refused
  before anything is recorded. Feedback on a family other than `coordinator_tier` does not move
  the head staging reads.

## Testing

- Backend route tests with auth lanes and request-body validation.
- Frontend unit tests for the dock's staged-model badge (`frontend/tests/decisionStagingBadge.test.ts`).
- Not yet written: frontend unit tests for the rest of the dock, and a cross-package OpenAPI
  contract test against the `maistro-core` decision types.

## Open questions

- Delegation card placement when dock is collapsed on phone viewport.

## References

- `WorkspaceAgentDock.tsx`, `ADR-121626-ebe5`, shipped-surface checklist scripts