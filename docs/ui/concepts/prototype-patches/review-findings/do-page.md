# do-page

## Implementer summary
The read-only Do page is built: a new route at /do, with a "Do" nav entry right after Goals in AppShell's fullNav. The page is at packages/hive-conductor/frontend/src/pages/Do.tsx and has no actions. Approve/deny stays in Attention, edits stay in Backlog, and every pane and row links to the page that owns it.

**Panes and dividers**
- Goals, To-do and Decide open and close like an accordion. A toolbar has a button per pane (aria-expanded, with a count), and the last open pane can't be closed.
- With all three open, Goals and To-do share the top row and Decide spans the second row. With two open they sit side by side; with one it fills the space.
- Each divider drags with the pointer, steps 5% with the arrow keys (Home/End go to the limits, Enter resets), and resets on double-click. Widths are clamped to 20–80% of the row.
- Widths are kept in localStorage under one key, `hive_do_pane_sizes`. I registered it in lib/uiState.ts so it is cleared on sign-out and listed on the Profile page.
- The divider is a focusable `role="separator"` (the standard window-splitter pattern). jsx-a11y flags that, so there are two eslint-disable lines, each with a reason.

**Rows**
- Goals: goal id, the server-computed disposition, run count and desired state. Selecting a goal is kept in the URL as `?goal=`, like the Goals page.
- To-do: the title on line 1. Line 2 has an owner pill (neutral) and an autonomy pill coloured with the actor tokens: human-only is human, autonomous is agent, the two review modes are gate. The backlog status shows as text beside them.
- Decide: the Attention reason, its class, an age and an Inspect link. The age comes only from the timestamp the projection already reports: paused_at for HITL pauses, finished_at for failed runs, created_at for messages. Rows with no timestamp say "age not reported". Optimizer proposals and stacked decisions have none, so they always show that. Ages use `--age-fresh` / `--age-stale` and turn stale after 8h.

**Highlighting (canonical links only)**
- A to-do is highlighted when its own `goal_id` equals the selected goal.
- A decision is highlighted when its run is listed in the Goal view's own runs or blocker. The run comes from the item's source: failed_run, hitl_node_run, or stacked_run_decision plus the stack's node run ids.
- Messages and optimizer proposals have no run, so they are never highlighted. A note shows the linked counts and has a Clear button.

**Workspace scope**
- Goals and Attention are already per Workspace on the server.
- For To-do I use the same full backlog read as the Backlog page and keep only items whose own `workspace_id` is the active Workspace.
- Personal items (no `workspace_id`) can't be placed in any Workspace. The pane footer says how many were left out and links to Backlog. Done and archived items are also left out, and the footer counts the done ones.

**Shared fetch code (nothing duplicated)**
- New lib/backlog.ts holds the BacklogItem types, `fetchBacklogList`, `scopeBacklogToWorkspace` and `autonomyLabel`. Backlog.tsx now uses it in both places it reads the list.
- lib/goalInspection.ts gained `fetchWorkspaceGoals`, `goalRunIds`, and the disposition labels moved out of Goals.tsx. Goals.tsx uses them.
- lib/attention.ts gained `fetchAttention`, `attentionRunId` (now also used by `inspectionHref`) and `attentionWaitingSince`. Attention.tsx uses `fetchAttention`.
- New hooks/usePolledRead.ts polls every 15s; only the newest request can update the view, and a failed refresh keeps the last good data and shows the error beside it. hooks/useTick.ts gained `useNow`.
- New lib/doSurface.ts holds the divider maths, storage and age helpers.

**Repo gates and docs I had to touch**
- Moving the types out of Backlog.tsx would have shifted the line numbers that quality/frontend-typed-client-baseline.json keys its tolerated types by. I padded Backlog.tsx with an explanatory comment and blank lines so the types that stay keep their shipped lines, the same way components/shared.tsx does. I then deleted the four entries the move fixed (now 63 hand-typed, down from 67).
- tests/test_check_frontend_typed_client.py used `BacklogItem` in Backlog.tsx as its fixture, so it now checks `BacklogDetail` instead.
- Added a Do row to tests/e2e/navigation-coverage.spec.ts and to packages/hive-conductor/docs/route-inventory.md (now 22 destinations).
- No backend code or permission changes: the page only uses existing GET endpoints.

## Not done
- The Do page itself has no tests: the frontend has no unit-test runner, and I did not run the Playwright e2e suite (including the new navigation-coverage row) because it needs a running app server, which this task forbids.
- Not checked visually in a browser (no dev server allowed). Drag behaviour, layout at narrow widths and the fixed page height (calc(100vh - 220px), min 420px) are untested.
- Wait ages can only show where the Attention projection already sends a timestamp; optimizer proposals and stacked-decision rows always show 'age not reported'. Adding paused-at and deadline to the projection is a separate step in NEXT-STEPS.md.
- Goals still show their hex id plus desired_state, because there is no goal title field (a separate NEXT-STEPS item).
- Owner pills are neutral: owner_id does not say whether the owner is a human or an agent, so no actor colour is used for it.
- Personal backlog items (no workspace_id) are left out of To-do with a count, not shown. The backlog read itself is still unscoped on the server; filtering happens in the browser on each item's own workspace_id.
- Nothing committed, as instructed. The patch includes the new files.

## Review findings
- [high] packages/hive-conductor/frontend/src/lib/attention.ts:144-155 (attentionWaitingSince), used at pages/Do.tsx:434-454
  PROBLEM: Failed runs never get an age, even though the summary says they do. attentionWaitingSince only accepts a string (`typeof value === "string"`). But failed_run evidence.finished_at is epoch seconds as a number: backend services/dag_run_inspection.py:151 sets `run.finished_at.timestamp()`, dag_run_store.py:158 declares `finished_at: float | None`, and types.gen.ts:7888 / lib/dagRuns.ts:20 type it `number | null`. So every failed_run row shows "age not reported". HITL rows have a separate gap: the durable executor's _pause_entry (maistro-core graph/durable_runs/executor.py:704-710) never writes paused_at, so routes/hitl.py:567 always gives None. In practice only agent_message rows ever show an age.
  FIX: Accept a finite number as epoch seconds (`typeof value === "number" && Number.isFinite(value) ? new Date(value * 1000).toISOString() : …`), or make waitAge take `string | number`. Add an e2e or unit case with a failed run. Correct the summary/comments so they don't claim HITL rows show ages until the pause entry records paused_at.
- [medium] packages/hive-conductor/frontend/src/pages/Do.tsx:311, 428-429 (Decide pane)
  PROBLEM: The Decide pane drops the projection's own completeness flags: summary.hitl_unavailable, summary.truncated and summary.dismissed_count. Attention.tsx:874-886 shows all three. When the graph spine can't supply HITL pauses, Do still says "Nothing needs a decision right now.", which is a definite claim the source doesn't support (presentation-law violation). When the list is capped at 200, the count in the toolbar badge is silently partial.
  FIX: Show the same flags Attention does: a "HITL pauses unavailable" and a "Truncated" warning, plus "Hidden by preference: N". Don't show the "Nothing needs a decision" text when hitl_unavailable is true; say the HITL source is unavailable instead.
- [medium] packages/hive-conductor/frontend/src/hooks/usePolledRead.ts:21-46
  PROBLEM: Each poll increments `generation` before its own request starts, and nothing stops polls from overlapping. If a read takes longer than intervalMs (15s), the next tick bumps the generation and the earlier answer is thrown away when it arrives. With consistently slow reads (for example a large /v1/backlog?include_archived=true, which walks every item and resolves a role per item), no response ever commits: the pane spins forever, and requests pile up, one more every 15s.
  FIX: Keep an in-flight ref and skip a timer tick while a request is still running. Bump the generation only when the scope changes (effect cleanup) or on an explicit reload, not on every poll.
- [low] packages/hive-conductor/frontend/src/pages/Do.tsx:313-317, 568-575 (highlight note)
  PROBLEM: The highlight note can state "0 decisions on its runs" when the real count is unknown. This happens whenever ?goal= is set but selectedGoal is null: goals still loading, the goal is past the limit=100 Goal read, or the param is stale or from another Workspace. linkedDecisionCount is then forced to 0. Meanwhile the To-do rows are still highlighted and dimmed by the raw id. The page reports a number it doesn't know.
  FIX: When selectedGoalId is set and selectedGoal is null, render something like "Goal X is not in this Workspace's Goal view; run links unknown" instead of a 0 decision count, and still show the to-do count.
- [low] packages/hive-conductor/frontend/src/pages/Do.tsx:373-377 with lib/backlog.ts:350-361
  PROBLEM: The footer's "N personal items with no workspace are left out" count includes archived personal items. The read uses include_archived=true and scopeBacklogToWorkspace doesn't filter archived out of `unscoped`. The in-Workspace list and the done count, by contrast, explicitly exclude archived, so the reported number is inflated and inconsistent with the rest of the footer.
  FIX: Count only `!item.archived` items in the unscoped total, or label the number "(including archived)".
- [low] packages/hive-conductor/frontend/src/pages/Do.tsx:540
  PROBLEM: role="toolbar" is used without the keyboard model it implies: a single tab stop with arrow keys moving between items. Every button is its own tab stop, and the container also holds a non-control status span and a Clear button. Screen readers will announce a toolbar that doesn't behave like one.
  FIX: Use role="group" with the same aria-label, or implement roving tabindex with Left/Right arrows and keep the highlight note outside the toolbar.
- [low] packages/hive-conductor/frontend/src/components/AppShell.tsx:47-50 vs scripts/check-m3e-conformance-exit.py:134,310-323
  PROBLEM: The M3-E nav gate allows only CANONICAL_NAV = {"/home","/projects"} plus approved_utilities in quality/m3e-conformance-evidence.json. Any other fullNav destination is reported as a "legacy subsystem destination … (reintroduction rejected)". The gate passes today only because nav-gate is in the 'waiting' state. Adding /do makes the rail the gate is meant to shrink bigger, and the ledger text ("20-entry legacy rail") is now stale. The brief asked for this entry, so this is a direction conflict rather than a coding error. The implementer did not run check-m3e-conformance-exit.py.
  FIX: Record /do in the M3-E ledger, with an owner issue for its place in the canonical Project navigation (or as an approved utility with justification and owner), so the conflict is tracked when nav-gate goes live.
- [low] packages/hive-conductor/tests/e2e (no Do spec); backend/tests/test_backlog_routes.py:610-648
  PROBLEM: The only coverage of the new page is a heading probe in navigation-coverage.spec.ts. Nothing tests workspace scoping, the personal and done footer counts, goal-to-to-do and goal-to-decision highlighting (including no highlight for messages and optimizer items), arrow-key and Home/End/Enter resizing on the separator, or that sizes persist in hive_do_pane_sizes. The new backend test only re-checks list fields and filtering the endpoint already had. The age bug above would have been caught by any test that included a failed run.
  FIX: Add tests/e2e/workspace-do.spec.ts that seeds a Workspace item, a personal item, an item in another Workspace, a goal-linked item and a failed run. Assert the rows shown, the footer counts, data-linked attributes after selecting a goal, the age text, and that separator keys change aria-valuenow and survive a reload.
- [nit] packages/hive-conductor/frontend/src/pages/Backlog.tsx:12-48
  PROBLEM: 31 blank lines were added just to keep the line numbers that quality/frontend-typed-client-baseline.json uses as keys. That's a permanent formatting oddity whose only job is to work around a ledger keyed by line number, and the next edit above line 51 will break it anyway.
  FIX: Remove the padding and update the three remaining baseline keys (DetailRefs, BacklogDetail, EditForm) to their new line numbers in the same change.
- [nit] packages/hive-conductor/frontend/src/lib/uiState.ts:32 and lib/doSurface.ts:398
  PROBLEM: The storage key "hive_do_pane_sizes" is written out by hand in both files. If one is renamed, sign-out stops clearing the real key and the Profile page lists a key that isn't used.
  FIX: Export the constant from uiState.ts, the way LAST_SURFACE_KEY is, and import it in doSurface.ts, or reference DO_SPLITS_KEY in the UI_STATE_KEYS entry.
