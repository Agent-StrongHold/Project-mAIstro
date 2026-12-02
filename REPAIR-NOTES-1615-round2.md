# REPAIR-NOTES-1615-round2 — validation and salvage-completion round at 6313702836

Round for issue #1615 (M7-A16 Design Studio time-travel) dispatched after the
previous repair job (dcad8b4f) died emitting no MAISTRO_RESULT line. Starting
head `6313702836e0acddc1a9f89ca7826a4cc15f0172` (branch `auto-1615`, PR #2638,
merge base with origin/develop `656ef384e`); develop base per lane brief
`9989b6de0e`. Salvage preserved: the uncommitted edits to
`packages/hive-conductor/backend/tests/test_dag_run_time_travel_routes.py`
were backed up to `~/Git/wt/incoming-1615-salvage.patch` before any command
ran, then validated in place and committed.

## What this round did

1. **Validated and committed the salvaged tests.** The worktree carried seven
   uncommitted tests completing the routes suite's degenerate-path matrix
   (9 -> 16 tests): every surface answers the spine-unavailable 503 while no
   engine is started; a #1572 Goal-bound Run's binding is relayed verbatim by
   the inspection (via `create_run`'s immutable `goal_id`/`goal_revision`
   admission fields); a degraded bridge (Run store wired, no scoped reader)
   still admits the fork over the embedded Workspace authority; authority loss
   at the fork's mutation gate is the 503, not the seam's 404 (#2466), with no
   child admitted; an engine with the durable Graph store but no canonical Run
   store refuses the lifecycle mutation while reads keep answering; a foreign
   projection row cannot delegate the fork even for the Run's own initiator;
   and the projection helpers (`_fence_decisions`/`_fork_fact`/`_artifact_refs`)
   fail closed on malformed durable records.
2. **Reconciled the suite inventory.** The note
   `docs/testing/inventory-notes/design-studio-time-travel.md` recorded +15/+3
   for the committed tree; the salvage adds +7, so `check-suite-inventory.py
   --update --note design-studio-time-travel` re-recorded **+22 / +3** and the
   prose now lists the degenerate-path tests. `python scripts/check-suite-inventory.py`
   exits 0 (21 suites match).

## Validation evidence (all run firsthand at this tree)

- Routes suite `test_dag_run_time_travel_routes.py`: **16 passed**.
- Contract suite `test_design_studio_time_travel_contract.py`: **6 passed**.
- `packages/maistro-core/tests/graph/durable_runs/test_time_travel.py`: **23 passed**.
- Full hive-conductor backend producer (CI argv): 4792 passed, 120 skipped.
- Full maistro-core producer (CI argv): 18227 passed, 1381 skipped, 7 xfailed.
- Coverage-gate combine legs (CI argv): root `tests/` 6915 passed/144 skipped;
  maistro-server 776/18; maistro-turing 233 + backend 138; maistro-design
  769/1; maistro-registry 366; ext-harness 273; ext-sdk 147. All green.
- `scripts/check-diff-coverage.py coverage.xml --base origin/develop` (and
  `--base 656ef384e`): **exit 0** — 4 measured changed files at/above 90%
  lines / 80% branch arcs; the 3 test files are exempt by declaration.
- OpenAPI types step (#1048, the `test` job's failure at 0d2b0848):
  `dump-hive-openapi.py` + `npm run gen:api` produce a **byte-identical**
  `types.gen.ts` (git diff exit 0) at this head — fixed by 6313702836.
- `uv run ruff check .` / `ruff format --check .`: clean (7562 files).
- `uv run mypy packages/maistro-core/src`: clean (863 files).
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`: exit 0, ledger exact (1210 = 1210).
- `scripts/check-shipped-surface-truth.py`: complete (includes the #1615 fork row).
- `scripts/check-frontend-accessibility.py`, `check-frontend-typed-client.py`
  (none new), `check-frontend-api-routes.py` (265 routes resolve): exit 0.
- hive frontend `npm run lint` (incl. keyboard-controls check) and
  `npm run build`: exit 0 with the regenerated types.

## CI snapshot disposition (head 0d2b0848, PR #2638)

81 check-runs completed: 78 success, 1 skipped (object storage/MinIO),
**2 failures** — `test` (the #1048 OpenAPI types step; fixed by 6313702836,
reproduced green locally) and `Coverage gate (publish-set floor + diff
coverage)`. All three coverage producers (no services / PostgreSQL / MinIO)
were green in that run, and every leg of the combine job that this branch can
influence (backend producer, maistro-core producer, root producer, diff gate
on the changed Python files) is reproduced green locally at this head with
CI's exact arguments. The publish-set 87% floor consumes producer data this
worktree cannot fully rebuild (canvas/evolve/rsi/bootstrap legs); the branch's
only publish-set change adds fully covered lines to maistro-core, which cannot
lower the aggregate below the green develop measurement. Residual attribution
for the gate failure at 0d2b0848 is therefore infra/capacity (the workflow
comments document repeated timeout-class failures of this job) or the
pre-types-fix root suite content — neither reproducible here; the same job
must be re-observed on a fresh CI run of this head.

## Acceptance criteria disposition

- **AC1 (Studio opens the #795/#989 proof Run and steps to an earlier
  sequence)** — PROVEN: `test_proof_run_opens_in_studio_time_travel_and_forks`
  runs the real `run_design_loop_proof` scenario through the product routes;
  `DesignStudio.tsx` renders the sequence-keyed timeline with per-sequence
  `stepTo` buttons and the inspect-at-N panel (`data-testid=tt-timeline` /
  `tt-inspection`).
- **AC2 (Fork uses #1612; no client-side snapshot store)** — PROVEN:
  `fork_at_sequence` delegates to `CanonicalDurableRunStore.fork_from_state`
  behind `RunStoreBoundary.require_run_mutation`; the UI posts to
  `/v1/dag-runs/{id}/time-travel/{n}/fork` and keeps only the selected
  sequence in memory (no loop-state persistence; the contract suite pins this).
- **AC3 ("why did this variant win?" from timeline + eval-on-Run, no
  sidecar)** — PROVEN: the proof test asserts the planted Rubric-v1 failure and
  the passing v2 re-evaluation are score rows on the Run with exact revisions,
  fence decisions (`redirect_rubric`, `accept`) are first-class timeline rows,
  and inspection discloses goal/eval identity at every position.
- **AC4 (PR is `feat/m7-a16-studio-time-travel` off `develop`)** — UNRESOLVED
  by this round: PR #2638's head branch is `auto-1615` (base develop ✓). A
  branch rename is a GitHub mutation this worker is prohibited from
  performing; it stays an integration-handoff action.

## Handoff

No GitHub actions were taken. The worktree is committed and clean. Remaining
external steps: rename the PR head branch to
`feat/m7-a16-studio-time-travel` (AC4) and re-observe the `test` and
`Coverage gate` jobs on a fresh CI run of this head.
