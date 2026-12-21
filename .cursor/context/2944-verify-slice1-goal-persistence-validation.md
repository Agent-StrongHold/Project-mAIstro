# #2944 Slice 1 verification — Turing canonical-goal persistence (executed evidence)

Re-verification of the landed Slice 1 surface (`turing-canonical-goal-persistence`,
epic #27) at exact head `0857318467063b6aff2433620cc0b0e6d7afc84a`. The
implementation landed in history via `e8bc35e646` and is unchanged on
`origin/develop` (no diff between this head and origin/develop for
`packages/maistro-turing`). Nothing here was trusted from earlier claims: every
check below was executed on this worktree.

## Acceptance criteria -> executed evidence

1. **Persistent active goals are canonical Goals; restart loses/forks nothing.**
   `uv run pytest packages/maistro-turing/tests/test_goal_persistence.py -x -q`
   -> 19 passed, incl. `test_persistent_goals_survive_a_restart_without_forking`
   (two fresh store instances over one SQLite file; same Goal identities,
   append-only revision chains, lifecycle states; CAS writer with pre-restart
   revision refused with `GoalRevisionConflict`; projection recomputed, not
   cached). Production durability: `maistro.goals.wiring.wire_goal_store`
   always selects the durable `PgGoalStore` ("pool always selects the durable
   ``PgGoalStore`` — never an in-process store").
2. **Temporal self-context reconstructible with provenance; forged rejected.**
   Same run: `test_temporal_self_context_is_reconstructed_from_records`
   (entries trace to Goal revisions/recorded transitions + episodes naming
   their producing Run, `episodic_store.produced_by` agrees),
   `test_verify_rejects_a_forged_self_summary` (forged goal entry, mutated
   desired state, unprovenanced episode, forged transition actor, and a
   non-reconstruction candidate are all refused),
   `test_verify_rejects_a_stale_summary_after_the_records_move`,
   `test_verify_reproduces_a_derivation_from_wider_than_default_windows`,
   `test_episodes_without_producing_run_provenance_stay_out`.
3. **No second Goal model/reconciler/scheduler/root-Agent identity.**
   `test_no_second_goal_model_or_runtime_is_introduced` (structural scan of
   all `maistro_turing` source for Goal-store/reconciler/scheduler classes,
   store construction/wiring), `test_persistence_module_imports_only_the_canonical_goal_seam`;
   composition is by identity with `maistro.goals.ScopedGoalStore`
   (`_require_seam` refuses lookalike stores) onto the landed
   `install_turing_self_edit` expansion
   (`test_persistence_composes_onto_the_landed_self_edit_install`).
4. **Two-Workspace isolation.**
   `test_workspaces_cannot_read_or_write_each_others_goals` (read/revise/
   transition/projection negatives, one canonical `GoalNotVisible`) and
   `test_self_context_of_one_workspace_is_invisible_to_another` (one
   principal in both Workspaces: episodes partition by the requested
   Workspace's canonical Project tree; Beta's episode forged into Alpha's
   context refused; unknown Workspace refused before any episodic read).
   Underlying seam: `ScopedGoalStore._require` maps the canonical
   `WorkspaceAuthorizer` decision to `GoalNotVisible` (VIEW for reads,
   ADMINISTER for mutations).
5. **#859 seam regression green; single bounded state-write seam.**
   `uv run pytest packages/maistro-turing/backend/tests/test_state_scoping.py
   packages/maistro-turing/backend/tests/test_scope_isolation.py
   packages/maistro-turing/backend/tests/test_state.py -q` -> 46 passed;
   `test_goal_persistence_writes_no_self_model_state` (no self-model mutation
   calls, no state container in the surface).

## Gates executed

- `uv run pytest packages/maistro-turing/tests packages/maistro-turing/backend/tests -q`
  -> **431 passed**.
- `uv run pytest packages/maistro-core/tests/goals -q` -> 224 passed, 24 skipped
  (Pg-requiring skips; canonical substrate green).
- CI-exact mypy (all ten package `src` paths, as in `.github/workflows/ci.yml`)
  -> "Success: no issues found in 1278 source files". Checking the turing
  package in isolation reports only `import-untyped` notes — an artifact of
  not passing `maistro-core/src` in the same invocation.
- `uv run ruff check packages/maistro-turing` / `ruff format --check` -> clean.
- `uv run python scripts/check-suite-inventory.py` -> "ok: 21 suite(s) match
  the recorded inventory"; the slice's suite delta is already folded
  (`docs/testing/inventory/baseline.json` `folded` contains
  `27-turing-canonical-goal-persistence`), so no new delta note is added.

## Notes and residual risks

- The job directory for this attempt contained no `check-*.log` files; all
  evidence above was produced locally by this attempt.
- Slice boundaries respected: event sensing, capability egress, endogenous
  proposals, and the activation envelope are Slices 2–5; nothing here
  enables the runtime (degenerate path: without an install declaring
  `COGNITIVE_PERSISTENCE`, `ensure_cognitive_persistence_enabled` refuses).
- No GitHub mutations performed; evidence-only verification per the dispatch
  contract.
