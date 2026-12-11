# CI efficiency audit: preservation and first implementation

Status: in progress, not a closure record.
Owners: #160 / #1357. Coverage/test coalescing: #1605.
Inspected baseline: `8bfd35903f497c6082bdc06d115ecefcb5d5f0b4`.

## Objective

Audit every CI workflow and its underlying commands, actions, scripts and test
profiles. Preserve every distinct validation obligation while removing
proven-equivalent repeated work. Total runner-minutes, setup/build work,
latency, queue wait and retry cost all matter. More parallel jobs alone are
not evidence of a compute saving.

## Preserve #1357 before superseding it

The current `792a580d` net patch is not the original CI refactor. Preserve its
history; do not merge its unrelated runtime/migration/test reversions.

| Historical commit | Recoverable work | Current disposition |
| --- | --- | --- |
| `b3f0ef5f` | Original check inventory, Quality/SAST decomposition, Ruff/pip-audit deduplication | Reuse the analysis; adapt selected deltas after current profile/event equivalence is established. Not ported by this slice. |
| `df7c657a` | Reusable-workflow name resolution, PostgreSQL wiring, Vulture topic-push coverage | Recover together with all relevant policy consumers before migrating reusable producers. Not ported by this slice. |
| `36a9a734` | Migrations before isolated Hypothesis; gate/scope contract repairs | Preserve these setup and contract requirements when splitting jobs. |
| `1df6d670` | Five fail-closed reusable-discovery tests | Recover with their corresponding implementation, not as unrelated tests. |
| `5e9fe962` | Pre-rollback inspection snapshot | Compare its 17-file CI delta to then-current develop; do not cherry-pick the merge wholesale. |
| `3be6e0e2` | Actual rollback despite the empty-retrigger commit message | Do not port. Classify non-CI hunks before final branch disposition. |
| `792a580d` | Vulture ledger bookkeeping | Recompute against current source rather than copy mechanically. |

Each recovered delta still needs its destination, dependency and validation
record. This table does not declare all non-CI hunks reconciled.

## First implemented reduction: Pyright

`quality.yml` ran `pyright --outputjson` and then ran the same analysis again
only to display its findings. This slice performs the original JSON scan once
and uses `scripts/check-pyright-report.py` to display the complete report and
apply the unchanged 21-error allowance.

The report consumer makes normal type-error exit 1 distinct from fatal/tool
failure. Empty/missing/malformed reports, unsupported exits, zero analyzed
files and counts that disagree with diagnostics cannot pass. Warning and
information diagnostics remain visible and do not acquire new thresholds.
Diagnostic text is JSON-escaped rather than printed as executable workflow
annotation lines.

No new job, event filter, runner, dependency, service or required context is
introduced. All workflow YAML semantics outside this one run block remain
unchanged. The source tree analyzed by Pyright is unchanged. The consumer is
rooted by its actual workflow invocation, not just by an import or a comment.

### Evidence and limits

- 63 focused tests passed locally under Python 3.13.5, including five real Bash
  executions of the workflow step with a controlled external analyzer.
- The new consumer had 69 statements and 30 branches measured, all covered.
- The fetched baseline workflow was checked against Git blob
  `96b0a657fbe201f1e7851682428a77b2f673e639` before editing. Parsed workflow
  objects differ only in the Pyright run block; the patch also clarifies two
  nonfunctional comments.
- Repository-wide Ruff, full suites, live analyzer compatibility, merge-group
  checks and runner-cost measurements remain pending. No total-CI speedup or
  net compute percentage is claimed from this focused suite.

The upstream JSON/exit contract is documented in Microsoft's Pyright
`docs/command-line.md`. The workflow does not use `--warnings` or a diagnostic
level filter, which would change that report/exit contract.

## Remaining execution map

| Work family | Evidence established | Next proof before changing execution |
| --- | --- | --- |
| Ruff | CI and Quality both invoke lint and format | Compare locked tool/config/source/event scope, then select one producer without dropping branch coverage. |
| Vulture | Quality and Vulture Ratchet invoke the same ledger checker | Preserve topic-push coverage and independent trusted-base semantics when assigning one owner. |
| pip-audit | CI and security repeat freeze/audit/gate commands | Compare resolved versions for dev and all-extras profiles; do not assume one is a safe superset. |
| Tests and coverage | Overlapping trees plus a serial collector tail | #1605 owns equivalent-profile coalescing, complete exact-candidate evidence and removal of collector test execution. |
| Isolated and same-process suites | They check different failure modes | Retain the deliberate cross-suite leakage test and required backend/version profiles. |
| Reachability, matrix and dispositions | Related inputs, distinct decisions | Share only proven-common measurement/parsing, preserving each verdict and its failure tests. |
| Image/wheel build, smoke, E2E and scanning | Potential shared artifact consumers | Prove exact build-profile identity; retain clean-install, observability-extra, trust and refreshed security-feed obligations. |
| Status publishing | Historical empty-retrigger workaround | Diagnose exact-candidate publication/reconciliation without requesting a new full validation merely to publish an existing result. |
| Other workflow families | Baseline directory inventory contains 23 workflow files | Complete recursive command/profile and cost census; directory inventory alone is not an underlying-check audit. |

Use the existing `scripts/measure-ci-cost.py` / Runner cost workflow for the
measurement authority. Record repeated executions and setup overhead as well as
wall time. Result reuse must account for candidate/base, toolchain, rules,
configuration, external security feeds and stochastic profile; an unchanged
source filename or older green SHA is not sufficient.

## Closeout boundary

This Pyright slice does not close #1357, #160 or #1605. The reusable-workflow
ports, cross-workflow deduplication, coverage producer changes and complete
underlying-check audit remain explicitly open. Required checks and trusted
policy must never be weakened to make an optimization mergeable.

## #1605 slice (implemented 2026-12-01, head `4f2ea7c4`): the collector stops running suites

`quality.yml`'s `coverage-gate` executed the non-publish suite invocations
itself, serially, after the publish-set floor — nine `coverage run` legs at
the baseline inspected here (the issue text says seven; maistro-ext-harness
(#974) and maistro-ext-sdk (#949) joined the tail after that text was
written). Every ceiling raise the gate's own comment records (15 → 30 → 45
minutes) was this tail outgrowing the job, and the two clipped runs (#1532,
#1064's candidate) ended `cancelled` — a required check reporting nothing
while blocking the queue.

### Coverage/test obligation and preservation map (AC-0)

Every non-publish evidence population keeps exactly one producer, the same
pytest selection, the same measured root, the same locked
`uv sync --locked --all-extras` profile, and the same one-process-per-suite
boundary it had inside the collector. Only the execution site moved:

| Evidence population (measured root) | Suite selection | Former site | New producer | Consumer |
| --- | --- | --- | --- | --- |
| `packages/maistro-server/src/maistro_server` | `pytest packages/maistro-server/tests --timeout=30 -q` | gate serial leg 1 | `coverage-services` | diff gate (90/80 per file) |
| `packages/maistro-turing/src/maistro_turing` | `pytest packages/maistro-turing/tests --timeout=30 -q` | gate serial leg 2 | `coverage-services` | diff gate |
| `packages/maistro-turing/backend` | `pytest packages/maistro-turing/backend/tests --timeout=30 -q` | gate serial leg 3 | `coverage-services` | diff gate |
| `packages/maistro-design/src/maistro_design` | `pytest packages/maistro-design/tests --timeout=30 -q` | gate serial leg 4 | `coverage-services` | diff gate |
| `packages/maistro-registry/src/maistro_registry` | `pytest packages/maistro-registry/tests tests/test_check_citation_status.py tests/tools/registry/test_cli.py tests/tools/registry/test_validator.py --timeout=30 -q` | gate serial leg 5 | `coverage-registry-ext` | diff gate |
| `packages/maistro-ext-harness/src/maistro_ext_harness` | `pytest packages/maistro-ext-harness/tests --timeout=30 -q` | gate serial leg 6 | `coverage-registry-ext` | diff gate |
| `packages/maistro-ext-sdk/src/maistro_ext_sdk` | `pytest packages/maistro-ext-sdk/tests --timeout=30 -q` | gate serial leg 7 | `coverage-registry-ext` | diff gate |
| `packages/hive-conductor/backend` | `uv pip install -r packages/hive-conductor/backend/requirements.txt` + `pytest packages/hive-conductor/backend/tests --timeout=30 -q` | gate serial leg 8 | `coverage-hive` | diff gate |
| `scripts` | `pytest tests/ tests/test_model_check_consumer_claim.py packages/maistro-core/tests/extensions/test_lifecycle_proof.py --timeout=30 -q` (env: `MAISTRO_PROD_PROBE_DOCKER=0`, `RATCHET_BASE_REV`) | gate serial leg 9 | `coverage-scripts` | diff gate |
| publish-set aggregate (core, canvas, evolve, rsi, bootstrap under the 87% floor) | unchanged | `coverage-unit` + `coverage-archive` artifacts | unchanged | gate floor step |
| PostgreSQL/MinIO service-backed legs (core persistence/events/…, canvas PG, hive `services/`) | unchanged | `coverage-postgres`, `coverage-archive` | unchanged | floor excludes them; diff gate includes them |

Preservation decisions the map encodes:

- **ci.yml's `test` job is NOT a duplicate of these producers.** It runs the
  same trees under a different supported profile (`uv sync --locked --extra
  dev --extra bootstrap`, `--tb=short`, no pytest-timeout, root tree with
  `--ignore=tests/tools/registry`). Issue #1605 names these as candidates
  pending profile/event equivalence proof, not established duplicates — both
  executions remain, and the deliberate same-process cross-suite leakage
  proof (`pytest tests/ packages/hive-conductor/backend/tests
  packages/maistro-design/tests -q --timeout=60`) is untouched.
- **The publish-set floor's evidence population is unchanged** (AC-3):
  exactly `coverage-unit` + `coverage-archive` are combined before
  `coverage report --fail-under=87`; all non-publish data joins only for
  `coverage.xml` and the per-file 90/80 diff gate.
- **Hive's unlocked requirements install is quarantined** in its own job.
  The serial tail could only approximate this by installing the file last;
  separate jobs make the isolation structural.

### #1357 recovery classification (AC-0, extends the table above)

Verified against this worktree's history, not the issue text alone:

- `b3f0ef5f` (monolith split into reusable workflows) — **superseded**:
  develop implemented the split as 37 leaf jobs + a `quality-gate` summary
  inside one workflow, pinned per-job by
  `tests/test_ci_quality_split.py` digests; no `reusable-quality-check.yml`
  exists on develop, so `df7c657a`'s composed-name support and `1df6d670`'s
  five discovery tests target code paths develop does not have.
- `df7c657a` Hypothesis PostgreSQL wiring — **equivalent already on
  develop**: `quality-hypothesis` is a self-contained job with its own
  pg18 service and per-leaf migrated schema, and
  `test_service_backed_proofs_cannot_become_skipped_surrogates` pins it.
- `df7c657a` Vulture topic-push trigger parity — **not applicable to this
  slice**: `tests/test_branch_policy.py` deliberately scopes topic-push
  coverage to `quality.yml` + `security.yml`; widening `vulture-ratchet.yml`'s
  push filter is a scope-policy change for the branch-policy lane, and AC-7
  forbids inferring live trigger changes here.
- `3be6e0e2` — **do not port**, per the audit table above (it is the
  rollback).

### Measurement report (AC-9)

Baseline observations (historical, from the gate's recorded runs — three
observations, with sample limits stated):

| Observation | What it measured |
| --- | --- |
| Run 35332405478 / job 105561143718 (2026-09-18, cited by #1605) | ~11m58s in combine; root invocation 557.78s; publish floor passed; job failed on unrelated diff coverage |
| Run 36207106537 (#1591) | gate 11m25s total, 11m07s of it the serial combine; root suite 7m49s; hive 2m16s incl. requirements install |
| Run 45447298201 @ `8fc5b6d` (#1064 candidate) | cancelled at 30m16s under the 45m-era ceiling's predecessor: suites all passed (4486+6081 tests) but `coverage xml` never ran; root producer 17m39s, hive 7m16s, other producers ~4m40s, floor/combine ~2m |
| Run 40380074341 (#1532) | killed at 30m18s under the 30-minute ceiling — same total-loss mode |

Sample limits: four observations, all single-runner GitHub-hosted Ubuntu,
2026-09 to 2026-11; runner variance across legs of the same candidate is
recorded by #104 (13:46 vs 15:16 for identical 17,824 tests). No merge-group
data was separable from PR data in these runs.

Candidate projection (compute, not only latency — explicitly a projection
until the first landed runs measure it):

- **Wall time**: the gate's critical path becomes `max(producer runtimes) +
  gate(collector work)`. Collector work measured ≈ 2m (combine + floor) once
  suite time is subtracted. Worst-case critical path ≈ 21m (scripts producer
  with its 17m39s leg + setup) + ~5m collector ≈ 26m against 30–45m observed
  serial; typical ≈ 13–15m against 11–33m observed. The gate's own timeout
  returns to 15m with the collector work as its budget.
- **Setup/build work**: one `uv sync --locked --all-extras` per candidate
  becomes five (collector + four producers). Warm-cache cost ≈ 1–2m each;
  cold-cache ≈ 3–4m each. Net compute: +3 syncs, minus eliminated total-loss
  runs (a cancelled 30–45m gate burned its full suite time AND blocked the
  queue with no measurement).
- **Repeated executions**: zero removed — every population keeps exactly one
  execution (the equivalence that would allow coalescing with ci.yml is
  explicitly not claimed). The nine serial invocations keep their evidence
  obligations; only their serialization is removed.
- **Failed-check rerun cost**: one flaky producer re-runs alone on retry
  (previously the entire serial gate re-ran, including an unrelated 17m root
  leg).
- **Queue wait**: the required gate context now reports when the longest
  producer finishes plus collector work, instead of the sum of all legs.

Live PR/merge-group evidence and negative producer/artifact fixtures in real
Actions runs: **PENDING** — this worktree cannot execute GitHub Actions;
the first landed candidate run must replace the projection above with
measured numbers before any compute or throughput saving is claimed for
#1357's ledger.
