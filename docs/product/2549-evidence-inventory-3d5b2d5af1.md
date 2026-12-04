# #2549 evidence inventory, re-verified at `origin/develop` @ `3d5b2d5af1` (2026-12-04)

The original evidence inventory in [#2549] is labelled *"develop 14acce617c"*
(2026-11-28). That commit is the same stale commit the staging stack was built
from ([#2673]: 110 commits behind the tip; UAT ran against a tree without the
Workspace route), so the inventory described code that no longer exists as
shipped. The owner-side re-verification was posted to #2549 on 2026-12-04;
this page is the durable, re-labelled record of the same sweep, independently
re-checked at the tip by the #2673 implementation lane. Every line reference
below was read from the tree at `3d5b2d5af1f092369d92e49889a31545d1369f2b`.

Dispositions are **located, not judged**: what is still present is listed with
its current location; whether a given survivor is an allowed "explicitly
opted-in integration" is #2549's owner ruling (its AC-1), not a grep verdict.

## 1. Onboarding copy framed the product as a PM demo — RESOLVED at this tip

`packages/hive-conductor/frontend/src/components/Onboarding.tsx`

- The first-run `STEPS` (line 9) now opens with *"Your persistent Workspace
  Agent is ready. Setup takes under a minute — after that, most work starts
  with a conversation."* The old "AI-powered project management assistant" /
  "Jira, Confluence" copy is gone.
- Lines 5–8 carry a `#2549` guard comment: first-run copy "carries no
  project-management demo heritage (no PM, Jira, or Confluence anywhere in
  first-run copy)".

Related remediation on the tip:

- `packages/hive-conductor/frontend/src/pages/DagRuns.tsx:188` — `#2549`
  comment; default run copy "carries no PM-demo heritage".
- `packages/hive-conductor/frontend/src/api/types.gen.ts:4925` — `#2549`
  comment; workspace-dialog listing excludes `pm_fleet` templates gated by the
  disabled `pm_tooling` optional module, "so the standard first-run workspace
  dialog never advertises the PM-demo preset".
- `packages/hive-conductor/frontend/src/pages/Setup.tsx:22` — "Program
  Tooling" persona preset, explicitly *"Off by default — the standard product
  carries no project-management demo surfaces"*.

## 2. PM-demo preset first-class in workspace creation — NARROWED; survivors listed

No longer at this tip:

- The Chat workspace dialog no longer offers the "PM Fleet — Program
  hyperagent" preset: no `pmCapabilities` / "PM Fleet" reference remains in
  `pages/Chat.tsx`.
- `tests/PM-WALKTHROUGH.md` does not exist at this tip.

Still present (locations, not rulings):

| Site | Evidence at `3d5b2d5af1` |
|---|---|
| `frontend/src/lib/pmCapabilities.ts:12` | `create_jira_ticket` in the capability list |
| `frontend/src/components/WorkItemDraftModal.tsx` | imports `pmCapabilities` (line 3); `Jira`/`Confluence` at 120, 183, 295 |
| `frontend/src/pages/WorkItems.tsx` | imports `pmCapabilities` (line 5); route `work-items` mounted at `App.tsx:225` |
| `frontend/src/pages/Credentials.tsx`, `pages/Settings.tsx`, `pages/Setup.tsx` | `Jira`/`Confluence` references |
| `docker-compose.pm-poc.yml` | repo root, still shipped |
| `backend/settings_defaults.py`, `backend/stores.py`, `backend/services/agent_materialization.py`, `backend/services/chat_completion.py` | pm wiring files all present |
| `packages/maistro-core/src/maistro/personas/templates/pm_fleet.yaml:68` | `create_jira_ticket` in the persona template skill list |
| `packages/maistro-core/src/maistro/agents/pm_capabilities.py:37` | `create_jira_ticket` in pm capabilities |
| `packages/maistro-core/src/maistro/graph/types.py:392` | references `create_jira_ticket` in a tool-gating message |

Per-file context: `Jira|Confluence` appears in exactly **7 files** under
`packages/hive-conductor/frontend/src` at this tip (`api/types.gen.ts`,
`components/Onboarding.tsx` — guard comment only, line 7,
`components/WorkItemDraftModal.tsx`, `pages/Credentials.tsx`,
`pages/Settings.tsx`, `pages/Setup.tsx`, `pages/WorkItems.tsx`). AC-1 permits
explicitly opted-in integrations as governed modules; each survivor needs a
per-file ruling rather than removal by grep.

## 3. Persistent Workspace Agent not the shell-level primary surface — component present; shell integration tracked by #2549

`frontend/src/components/WorkspaceAgentPersona.tsx` and
`frontend/src/lib/workspaceAgent.ts` exist at this tip. Whether the persistent
agent is now the primary surface in the page shell is the remaining #2549 AC
work and is not re-adjudicated here.

## Context: the Workspace route the stale tree lacked (#2673 headline)

`packages/hive-conductor/frontend/src/App.tsx:269` mounts
`w/:workspaceId/p/:projectId` → `pages/ProjectHost.tsx` (route table comment
`#2553`, line 49); `pages/Home.tsx` is present. The frontend has **31 page
modules** at this tip — the stale `14acce617c` tree had 30, and its `App.tsx`
had no Workspace route, which is why the Workspace UI could not render at all
during staging UAT.

## Method

- Re-verification sweep: every path above opened and read at
  `3d5b2d5af1f092369d92e49889a31545d1369f2b`; grep counts re-run at the same
  commit (`grep -rln "Jira|Confluence" packages/hive-conductor/frontend/src`).
- The stale-commit label this page replaces: #2549's inventory section
  *"develop 14acce617c"*.

[#2549]: https://github.com/Agent-StrongHold/Project-mAIstro/issues/2549
[#2673]: https://github.com/Agent-StrongHold/Project-mAIstro/issues/2673
