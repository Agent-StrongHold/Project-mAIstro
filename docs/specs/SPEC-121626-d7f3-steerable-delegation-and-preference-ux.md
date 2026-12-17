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
  - cross-service
tests:
  - packages/hive-conductor/backend/tests/test_decision_routing_routes.py
  - packages/hive-conductor/frontend/tests/decisionDock.test.ts
ac-modules:
  AC-1: '@flat/hive-conductor/routes.decision_routing'
  AC-2: '@flat/hive-conductor/frontend.decision_dock'
  AC-3: '@flat/hive-conductor/routes.profile_preferences'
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

- `GET /v1/workspaces/{id}/decision/staging` — model, reason, propensity snapshot.
- `POST /v1/workspaces/{id}/decision/feedback` — override, pin, not-this, silent approval.
- `GET /v1/profile/decision-preferences` / `POST .../reset` — inspect + reset user head.

### UI grammar

- Thread bar shows coordinator model + reason; click opens gateway model list.
- Delegation card: subagent model badge, editable brief textarea, context chips with weights.
- `Inspect learned preferences` modal; `Reset` calls reset endpoint (user scope only).

### Attribution

Actor labels follow Workshop grammar: `You` / `Agent` / `Gate` / `System`.

## Acceptance criteria

- **AC-1 (Visible staging):** Badge and card show model, reason, live switcher from `GET /v1/settings/models`.
- **AC-2 (Editable brief & chips):** Edits emit structured feedback before dispatch; Assist respects confirm steps.
- **AC-3 (Transparency & reset):** Inspect shows summary; reset clears personal head only.

## Testing

- Backend route tests with auth lanes; frontend unit tests for dock components.
- Cross-package OpenAPI contract test vs `maistro-core` decision types.

## Open questions

- Delegation card placement when dock is collapsed on phone viewport.

## References

- `WorkspaceAgentDock.tsx`, `ADR-121626-ebe5`, shipped-surface checklist scripts