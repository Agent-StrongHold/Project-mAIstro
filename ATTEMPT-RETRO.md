# ATTEMPT-RETRO — #2827 repair round 3 (L2827)

## What I tried
- Salvage-first: `git diff > ../incoming-2827.patch` (791 lines) preserved the previous run's uncommitted work before anything else; prior run (6b2aa…) died on a groq 429 with no work of its own.
- Continued the salvage: branch-resolved merge worktree + CAS `git update-ref` fast-forward + line-anchored hunk application in `fusion_merge_back.py`; worksurface registration of `list_seeds_for("factory_fusion")` in `dag_agents.py`; new parity test.
- Fixed the salvage parity test's three wrong assertions (`GraphSnapshot` needs `.materialize()`; provenance must differ per door; stage identity is `node_type`, not instantiated node ids — `GraphTemplate.instantiate` remaps ids) and made it tick the real recovery traversal (`recover_stranded_registered_dag_runs`) after `fire_now`.
- Closed the propose→decide→merge-back content gap: `FusionProposeOut.proposed_files` flattened for the executor's name-based input merge; `HunkDecision` joined to the proposal hunks (content/lane) on resume.
- New graph-level tests `test_fusion_crash_recovery.py` (AC 1/AC 7) over the canonical spine (`CanonicalDurableRunStore` + `submit_hitl_answer` + `resume_durable_graph`).
- Battery: ruff check/format, full mypy command, suite-inventory, promotion-surface, reachability, backlog, vulture CI-exact, targeted pytest.

## What worked
- All gates green: `ruff check .` / `format --check` clean; `mypy` (7-package canonical command) "Success: no issues found in 1043 source files"; `check-suite-inventory.py` ok with the +10 delta recorded in `docs/testing/inventory-notes/2827-fusion-repair-round3.md`; promotion surface, reachability, backlog exit 0; vulture CI-exact exit 0 (1195 findings — one fewer than base).
- Tests: `packages/maistro-core/tests/graph` 2684 passed/155 skipped/4 xfailed; hive-conductor registry-adjacent suites 155 passed; parity test 1 passed; merge-back 8 passed.
- Vulture: restoring HEAD's local-read shape for `hunks_applied` (instead of banking a new field identity) kept the gate green with no grant — matching the 3/3 retro consensus "exact-debt-ledger green, no grant needed".

## What didn't
- The salvaged parity test as written passed through a stranded-QUEUED API run: `execute_admitted_runs` consumes single-node schedule Runs only; the multi-node fusion Run is owed to the durable Graph traversal (`registered_dag_recovery.py`), which the test never ticked — first run failed with "0 node runs". Also `Run.node_runs` does not exist (node runs come from `run_store.list_node_runs`), and `fire_now`'s admitter stamps `admission_source=schedule` without `executor=durable_graph`, so provenance equality between doors is wrong by design.
- My first vulture amendment (`hunks_applied` row) was wrong: the identity was minted by the salvage's kwarg-only construction, not pre-existing debt; reverted and fixed the code shape instead.

## What might work next
- Develop-side: prune the now-dead `agents/spec/schemas.py::unused variable 'overall'` row from the trusted `vulture-baseline.json` (the fusion `FileDecision.overall` read eliminated it; informational, non-blocking).
- The parity test pays the recovery tick's latency explicitly; a first-fire inline consumption seam for multi-node schedule Runs (without a second execution authority) could remove the up-to-10s cadence wait — owner decision, out of this lane.
- `stash@{0}` ("local engine->server rename, pre-develop-sync 2026-12-10") predates this round and was left untouched.
