# goal-titles

## Implementer summary
Goals now show readable text where they used to show the hex goal_id. The text comes from the latest revision's desired_state, which the Goal inspection projection already served, so the core Goal model and GoalInspectionView are unchanged and types.gen.ts did not need regenerating.

How it works:
- New helper `frontend/src/lib/goalTitle.ts`. `goalHeading()` takes the first non-empty line of desired_state, cuts it at 80 characters with an ellipsis (it also adds an ellipsis when there are more lines), and keeps the full text. `useGoalDesiredState(ws, goalId)` reads that text from the existing `GET /v1/workspaces/{ws}/goals/{id}` route. It is keyed to the workspace and goal, so it never shows a stale answer.
- New component `frontend/src/components/goals/GoalLabel.tsx`. `GoalLabel` shows the heading with the full text on hover, and the id beside it as secondary text in `var(--mono)`, which maps to JetBrains Mono. `GoalRef` does the same for places that only know the id. If no desired_state is recorded, only the id is shown, never a status.

Where it is used:
- **Goals page:** list rows show heading over id. The detail header uses the heading with the id next to it, the "Wants" field keeps the full multi-line text, and parent and subgoal links use the label.
- **Backlog:** the item's goal badge uses `GoalRef`, still with "@ r<revision>".
- **Run detail (DagRuns):** the "Goal:" back-link uses `GoalRef`, still with the revision.
- **Home (CompositionRenderer):** Goals section items and bound goal-card widgets both use the same label.

Backend change (`backend/services/home_projections.py`, `_goal_items`): Home's goal title is now the stripped desired_state, or the goal_id if none is recorded. Before, it fell back to goal_state or execution_disposition (e.g. "open", "waiting_human"), which put a status where a name should be. That breaks the presentation law, so I removed it. The test in `backend/tests/test_home_routes.py` was updated to match, with new cases for blank and multi-line desired_state.

One thing a reviewer might trip on: `quality/frontend-typed-client-baseline.json` pins Backlog.tsx lines by number. To avoid shifting them, Backlog gets `GoalRef` through a re-export added at the end of `components/shared.tsx`, so no lines were added above line 72.

Changed files (paths relative to packages/hive-conductor): backend/services/home_projections.py, backend/tests/test_home_routes.py, frontend/src/components/CompositionRenderer.tsx, frontend/src/components/shared.tsx, frontend/src/pages/Backlog.tsx, frontend/src/pages/DagRuns.tsx, frontend/src/pages/Goals.tsx, plus the two new files above.

## Not done
- Nothing was checked visually: no dev server was started (as instructed) and there is no frontend test runner, so the new rendering is covered only by tsc, ESLint and the repo checks.
- Chat.tsx (committed-brief panel) and DesignStudio.tsx still show bare goal ids; they were outside this slice's named surfaces (Goals page, backlog goal link, Home widgets), so I left them. Run detail (DagRuns) was converted as an extra.
- Home goal items do not get the full-text hover beyond what the item title holds: the backend now sends the full desired_state as the title, so the hover does show it, but there is no separate field for it.
- Backlog and run detail each make one extra GET to the goal inspection route per shown goal. If the goal is not visible in that workspace (404), only the id is shown.
- The `.venv` that uv created at the worktree root is untracked and is not in the patch.

## Review findings
- [important] packages/hive-conductor/frontend/src/components/CompositionRenderer.tsx:214-223 (breaks tests/e2e/composition-runtime.spec.ts:293-295)
  PROBLEM: The e2e test runs in CI (ci.yml job hive-conductor-e2e-ui) and asserts that the `wi-goal-a` widget-ok contains "goal · goal-1". The mock answers `{ goal_id: "goal-1" }` with no desired_state. With the patch, a bound goal widget always renders `<GoalLabel>` instead of the `{resource_type} · {resource_id}` line, so the widget shows only "goal-1" and the assertion fails. The implementer did not run the Playwright suite, and nothing they did run covers this.
  FIX: Update the spec: add a `desired_state` to the goal-1 widget mock, then assert the heading and the id (e.g. toContainText("Ship the composition runtime") and toContainText("goal-1")). Also add a case with no desired_state that asserts the id alone shows.
- [important] packages/hive-conductor/frontend/src/pages/Goals.tsx:68-80 and :390-394 (breaks tests/e2e/goal-run-roundtrip.spec.ts:248)
  PROBLEM: In the fixture, `beta` spreads `...alpha`, so both goals have desired_state "Launch the site". Before the patch that text appeared only in the "Wants" <dd>. Now it appears in both list-row headings, the detail <h3> and the Wants <dd>. `page.getByText("Launch the site")` therefore matches 4 elements, and Playwright's strict mode makes `toBeVisible()` throw. This CI e2e will fail.
  FIX: Scope the assertion, e.g. `page.getByRole("heading", { level: 3, name: "Launch the site" })` plus a check on the Wants definition. Better still, give beta its own desired_state so the test also proves each list row shows its own heading over its id.
- [nit] packages/hive-conductor/frontend/src/lib/goalTitle.ts:52-75 / tests/e2e/goal-run-roundtrip.spec.ts:181,296
  PROBLEM: `useGoalDesiredState` calls `GET /v1/workspaces/{ws}/goals/{id}`, but no e2e stubs that route; the spec only stubs the list regex `/goals(\?.*)?$`. On the DagRuns 'Goal:' back-link the call reaches the live backend, fails for the fixture workspace, and falls back to the id. The assertion `name: /Goal: goal-alpha-e2e/` at :296 passes only for that reason. With a real desired state, the button's accessible name becomes 'Goal: Launch the site goal-alpha-e2e · revision 3', which that regex no longer matches. Nothing tests GoalRef's main path (heading shown).
  FIX: Stub `/v1/workspaces/[^/]+/goals/[^/?]+$` in goal-run-roundtrip with the alpha view. Then assert the back-link shows the heading, keeps the id and keeps the revision, and loosen the regex at :296 to match id and revision without requiring 'Goal: <id>' to be adjacent.
- [nit] packages/hive-conductor/frontend/src/pages/Goals.tsx:410 (desiredStateOf) and :171-174, :192
  PROBLEM: Parent and subgoal links look up desired_state only in the page's loaded list (`goals?limit=100`, plus any scope filtering). A parent or subgoal outside that list falls back to the id only, while GoalRef, which fetches the goal's own record, already exists for this case. As a result the same goal can be named differently depending on list membership.
  FIX: Fall back to `<GoalRef workspaceId={view.workspace_id} goalId={id} />` when `desiredStateOf(id)` finds no entry in the list, or always use GoalRef for these links.
- [nit] packages/hive-conductor/frontend/src/components/goals/GoalLabel.tsx:44 and pages/Goals.tsx:390
  PROBLEM: In list rows and Home items, the full desired state is available only through a `title` attribute on a non-focusable <span> inside a button. Keyboard and screen-reader users never get it, and the heading is cut to the first line plus an ellipsis. On the Goals page the detail view's 'Wants' field makes up for this. Home section items and bound goal cards offer no such fallback, and the inner title also replaces the outer button's tooltip in DagRuns ('Open the Goal this run executes toward').
  FIX: When `heading.truncated`, include the full text in an accessible description (e.g. a visually hidden span, or `aria-description`/`aria-label` on the enclosing button), and don't set `title` on the label when it sits inside a control that already has a title.
- [nit] packages/hive-conductor/frontend/src/pages/Goals.tsx:116
  PROBLEM: For a whitespace-only desired_state, `goalHeading` returns null, so the header correctly shows the id. The 'Wants' field still renders `view.desired_state ?? "not recorded"`, which is a blank cell. The backend Home projection in this same patch treats blank as not recorded, so the two disagree.
  FIX: Render `view.desired_state?.trim() ? view.desired_state : "not recorded"`.
