---
inventory-delta:
  tests/: +5
---

# CI #2568: docs/-tree PR surfaces must trigger the Mutation gate

Five structural tests pin the `pull_request.paths` widening in
`.github/workflows/mutation.yml` that repairs the merge-queue admission
failure "commit status not successful" on PR #2568 (the docs-only fleet
surface-cap policy page `docs/fleet/surface-cap-policy.md`, head
8a9a7545bf11, issue #2250's policy record).

## Failure mode, measured not guessed

`check-gates-ran.py --require-complete --base-branch develop --event-name
pull_request --changed-files <measured 1-file envelope>` against the live
check-run payload captured at head 8a9a7545bf11 exits 2 (PENDING) with
exactly one absent required row: "Mutation gate (changed critical lines)".
All 73 other required checks on the head (74 after the evaluator's
scope-based excusals out of the 79-check PR required set) were present,
successful, or legitimately skipped, so no later publisher run
could ever flip the verdict: the PR's envelope (`docs/fleet/surface-cap-policy.md`)
matched no `paths:` pattern, GitHub never created the Mutation check-run,
and the evaluator can only excuse a check that is *present* and skipped.
This is the same producer-absence failure mode repaired seven times before
(#2120 image pins, #2371 grant ledgers + inventory notes, #2432 gate
scripts, #2345 dev-tool requirements + repair notes, #2450
uv.lock/pyproject.toml/.trivyignore.yaml, #2442/#2485 npm metadata); #2568
is the first docs-only PR to hit it.

## What the tests pin

`TestDocsPrSurfacesStillTrigger` in `tests/test_mutation_targets.py` (+4):

- The new `docs/**` trigger entry exists in the parsed workflow and matches
  the #2568 envelope plus the rest of the docs tree at any depth
  (`docs/fleet/surface-cap-policy.md`, `docs/README.md`,
  `docs/ci/REQUIRED-CHECKS.md`) — so a future revert that drops the entry
  fails a named test.
- The surface exists on disk (a trigger for a deleted path would be dead
  text).
- Zero-overlap is structural: every entry in
  `quality/mutation-critical-files.json` is a `.py` source under
  `packages/`, and the job's changed-file pathspec stays `-- packages`, so
  docs-only diffs always resolve to "No mutation-critical file changed;
  nothing to mutate." The widened gate gains execution evidence without
  changing what it mutates; it still fails closed when a critical `.py`
  changes.
- The root `README.md` stays outside the docs class (the #2345 negative
  control still holds).

`tests/test_check_required_checks.py` (+1): `TestPathsFilters.SHIPPED` is
updated under review as its docstring requires — the map the gates-ran
evaluator discovers now carries `docs/**` — plus a
`test_docs_pages_are_inside_the_mutation_producer_trigger` replay that
checks the class under GitHub's own match semantics with wrong-reason
guards (root README and mutation-critical Python sources never match via
the docs glob).

End-to-end proof at the edited tree: appending a synthetic successful
"Mutation gate (changed critical lines)" check-run to the captured payload
flips the same CI-exact evaluator invocation from PENDING (rc=2) to
`ok: all 74 required check(s) ran on this head` (rc=0) — i.e. the first
post-push Mutation run publishes gates-ran success and unblocks the merge
queue.

## Validation evidence (this repair round, head 8a9a7545bf11)

- CI-exact evaluator against the captured head payload:
  `python3 scripts/check-gates-ran.py --check-runs <captured>
  --require-complete --base-branch develop --event-name pull_request
  --changed-files <measured envelope>` → exit 2, `not present yet (1):
  Mutation gate (changed critical lines)` out of 74 required checks on the
  head (79-check full PR set minus scope excusals); with the synthetic
  completed mutation check-run → exit 0, all 74 ran.
- Regression proof for the new pins: `_paths_match` over the pre-repair
  paths list (`git show HEAD:.github/workflows/mutation.yml`) does not
  trigger any of the three docs envelopes; the new list is a pure addition
  (all 15 prior entries retained) and the README.md negative control still
  does not trigger.
- `uv run pytest tests/test_mutation_targets.py
  tests/test_check_required_checks.py -q`: 128 passed (123 before, +5).
- `python3 scripts/check-required-checks.py`: ok — 79 PR checks match
  `docs/ci/REQUIRED-CHECKS.md`; the mutation row's classification is
  unchanged.
- `uv run ruff check .` and `uv run ruff format --check .`: clean.
