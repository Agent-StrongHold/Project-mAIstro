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

## Historical appendix — retro from origin/develop d1564fe1e2 (#2829 repair round, writer)
- Resolved the preserved develop-sync conflict: merged origin/develop (b51b303cfa) — ATTEMPT-RETRO.md combined (this lane's retro primary, develop's L41 retro kept as a labeled appendix), 41-draft.md merged cleanly (`11ca101c4c`).
- Fixed a real missed gate the prior rounds never reached: the two new POST `/pack-promotions/{request_id}/approve|reject` routes were in the committed `openapi.json` but NOT in `packages/hive-conductor/frontend/src/api/types.gen.ts` (0 references). CI's `test` job step "Generated API types match the backend's OpenAPI document (#1048)" would fail — it was masked at 9f638d5920df because the job died earlier on shipped-surface-truth (steps run in order). Regenerated with CI's exact commands and committed (`e30b67445b`, +106 lines, exactly the two operations).
- Proved `exact-debt-ledger` (the assigned gate) with CI's exact three steps: `check-ratchet-provenance.py` (RATCHET_BASE_REV=origin/develop) exit 0; `check-shipped-surface-truth.py` exit 0; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 — 1196/1196 reviewed, unclassified 0, no ledger amendment needed.
- Ran the acceptance suites: new pack suites 101 passed; unchanged charter/recovery/replay 114 passed/18 PG-gated skips; PG legs on a disposable pgvector:pg18 container (alembic head applied): restart/replay 38 passed, store/pack suites 82 passed; pause-wakers 34 passed; shipped-surface tests 45 passed; hive backend full 5426 passed; root tests/ (CI `test` payload env) 7123 passed; maistro-core full 19422 passed; durable_runs subtree 963 passed.
- SAST: bandit with security.yml's exact argv on the three CI-scanned trees — Medium+ count 0. ruff check + format --check clean. Suite inventories (hive backend, maistro-core) still match. Hive frontend `npm run lint` + `npm run build` pass with the regenerated types.

### What worked (appendix)
- The 4 "hard kill after finalize boundary" PG failures were NOT a branch regression: against the shared stack DB (live `maistro-hive-conductor` container attached) the due run is stolen by that container (`resumed == 0`); on a disposable isolated PG all 38 pass. Diagnosis: unchanged test file, zero publish-set src diff vs merge base.
- The merge base with origin/develop is now b51b303cfa, so no publish-set Python changed → the diff-coverage publish-set floor has nothing to judge from this branch.
- Isolating PG legs on a throwaway container (`docker run pgvector/pgvector:pg18` + `alembic upgrade head`) reproduces CI's postgres-job environment cleanly.

### What didn't (appendix)
- Running PG-gated suites against the long-lived shared stack DB is unsound while the conductor container is up: `test_hard_kill_after_each_finalize_boundary_recovers_exactly_once[postgres-*]` failed with `assert 0 == 1` on `resumed` — cross-process interference, not code.
- `npm run gen:api` without `npm ci` silently no-ops (`openapi-typescript: not found`), making a naive `git diff --exit-code` echo claim "TYPES MATCH" falsely.

### What might work next (appendix)
- Watch CI on `e30b67445b`: exact-debt-ledger, test (now past the OpenAPI step), coverage producers, SAST — all should be green; integration-scope (`docker-build`, `hive-conductor-e2e`, `wheel-imports`) remains locally unproven as before (no Docker-image build attempted).
- Residual (non-blocking, unchanged from prior retros): pack proposal sources stay deterministic proxies (retired eval failures + telemetry refs) until the pack contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout records the flip (retirement date 2027-03-31).
- Always run PG legs against a disposable container, never the shared stack DB while `maistro-hive-conductor` is running.

### Historical appendix (nested) — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired in source at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment (+90 lines) validated with check-doc-links.py (0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.
