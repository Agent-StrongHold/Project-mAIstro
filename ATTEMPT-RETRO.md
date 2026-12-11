# ATTEMPT-RETRO — epic #27 slice 1 lane (turing-canonical-goal-persistence), second salvage round

## What I tried
- Salvaged the uncommitted two-Workspace episodic-isolation work left in the
  worktree (`goal_persistence.py` + `test_goal_persistence.py`; backed up to
  `../incoming-27-salvage.patch` before touching anything): episodes in
  `temporal_self_context` are now read one bounded page per Project in the
  requested Workspace's canonical Project tree (root BFS, capped at
  `MAX_WORKSPACE_PROJECTS=32`), closing the leak where one principal in two
  Workspaces read user-scope history across the boundary.
- Verified all salvage dependencies exist (`InMemoryProjectScopeStore`,
  `root_for_workspace`/`list_children`, `ProjectNotFound`,
  `list_by_scope(project_id=...)`, `store_episode(project_id=...)`,
  `set_membership`/`WorkspaceRole`).
- Proved the strengthened `test_self_context_of_one_workspace_is_invisible_to_another`
  fails against the committed head a787e1fd via a throwaway worktree
  (`git worktree add /tmp/...`, old source + new test): fails with
  `TypeError: temporal_self_context() got an unexpected keyword argument
  'projects'`; temp worktree removed afterwards.
- Fixed what the salvage got wrong: `memories: list[object]` broke the CI-exact
  mypy battery with 7 `attr-defined` errors (lines 475-481) → annotated
  `list[Any]` (elements are the store's typed records behind an object-typed
  seam). Also ran `ruff format` (missing blank line between two test defs, one
  overlong forged-context line).
- Resolved the carried "develop sync conflict" block: origin/develop is still
  `f53fbc9612` (nothing new to merge); the conflict was already resolved in
  commit `6e2aec78a4` last round — verified merge-base == origin/develop.
- Full battery at the fixed head; no check-*.log files existed in the job
  directory (the verifier ran no deterministic checks this round either), so
  everything below was executed manually.

## What worked
- All 19 goal_persistence tests pass; full `packages/maistro-turing/tests`
  264 passed, `backend/tests` 138 passed (264+138 = the 402 prior rounds
  recorded — a bare `pytest packages/maistro-turing` collects both dirs;
  earlier "discrepancy" was scope, not loss).
- CI-exact gates, all clean: ruff check+format 7939 files; mypy 7-package
  battery 1035 files no issues; vulture `packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` 1196→1196, 0 unclassified; radon 124→124;
  xenon 124 blocks = XENON_BASELINE 124, 0 module/average violations,
  goal_persistence.py absent from the log; reachability 75 unreachable
  unchanged; merge-markers / suite-inventory (21 suites) / backlog (167
  items) / doc-links ok; #859 backend regressions (test_state +
  test_state_scoping + test_scope_isolation) 45 passed; maistro-core
  goals suite 224 passed / 24 skipped.

## What didn't
- The salvaged source as left was not mergeable: 7 mypy attr-defined errors
  and 2 formatting violations would have failed CI. Fixed, not restarted.
- No verifier check-*.log inputs for the third consecutive round.

## What might work next
- Slice 2 (`turing-canonical-event-sensing`) per the slice plan; branch is
  develop-synced and clean at this commit.
- If CI still flags integration-scope, re-run this battery at the merge
  queue's exact head — everything here is reproducible from the commands in
  docs/testing/inventory-notes/27-turing-canonical-goal-persistence.md.
