---
inventory-delta:
  tests/: +5
---

# CI #2694: .cursor/context/ agent-note PR surfaces must trigger the Mutation gate

Five structural tests pin the `pull_request.paths` widening in
`.github/workflows/mutation.yml` that repairs the merge-queue admission
failure "commit status not successful" on PR #2694 (the eslint 9.39.5 →
10.16.0 Dependabot bump in `packages/hive-conductor/frontend`, head
`cd2ac6188b`). The bump itself was reverted as unlandable in repair round 2
(no ESLint-10-capable `eslint-plugin-jsx-a11y` / `eslint-plugin-react`
release exists), so the PR's surviving diff is exactly one agent context
note, `.cursor/context/cr-2694-eslint10-blocked.md`.

## Failure mode, measured not guessed

`check-gates-ran.py --require-complete --base-branch develop --event-name
pull_request --changed-files <measured 1-file envelope>` replayed against
the **84 check-runs captured at head `cd2ac6188b`** (77 success, 7 skipped,
0 failed; captured 2026-12-09T06:12Z–08:33Z) exits 2 (PENDING) with exactly
one absent required row: "Mutation gate (changed critical lines)". All 77
other required checks on the head (78 after the evaluator's scope-based
excusals) were present, successful, or legitimately skipped, and the last
`gates-ran` publisher run (07:10:39Z) executed *after* the final producer
(`test`, 07:10:16Z) had completed — so no later publisher run could ever
flip the verdict. The PR's envelope matched no `paths:` pattern, GitHub
never created the Mutation check-run, and the evaluator can only excuse a
check that is *present* and skipped.

End-to-end flip proof: appending a synthetic successful "Mutation gate
(changed critical lines)" check-run to that same captured payload turns the
identical evaluator invocation into `ok: all 78 required check(s) ran on
this head` (rc=0). The first post-push Mutation run therefore publishes
`gates-ran` success and unblocks the merge queue.

This corrects repair round 4's diagnosis in
`.cursor/context/cr-2694-eslint10-blocked.md`, which read the pending status
as "workflow-internal timing". It was structural producer absence — the same
failure mode repaired seven times before (#2120 image pins, #2371 grant
ledgers + inventory notes, #2432 gate scripts, #2345 dev-tool requirements +
repair notes, #2450 uv.lock/pyproject.toml/.trivyignore.yaml, #2442/#2485
npm metadata, #2568 the docs/ tree); #2694 is the first `.cursor/context/`
PR to hit it.

## Why `.cursor/context/**` is one class-motivated surface

- It is the repository's documented durable-notes surface: AGENTS.md
  ("Subagent context": "Put durable notes under `.cursor/context/`") and
  `.cursor/context/README.md`. 151 tracked files and 38 develop commits at
  the time of writing; campaign repair rounds routinely leave exactly such a
  note as a PR's surviving diff.
- Zero-overlap is structural: every entry in
  `quality/mutation-critical-files.json` is a `.py` source under
  `packages/`, no `.py` file exists anywhere under `.cursor/`, and the job's
  changed-file pathspec stays `-- packages`. A context-note diff therefore
  always resolves to "No mutation-critical file changed; nothing to
  mutate." The widened gate gains execution evidence without changing what
  it mutates; it still fails closed when a critical `.py` changes.
- The sibling `.cursor/` subtrees (`rules/`, `agents/`, `skills/`) stay
  outside this class (negative control pinned); they can be widened the same
  way if a PR ever hits the same wall there.

## What the tests pin

`TestAgentContextPrSurfacesStillTrigger` in `tests/test_mutation_targets.py`
(+4):

- The new `.cursor/context/**` trigger entry exists in the parsed workflow
  and matches the #2694 envelope plus the rest of the tree at any depth
  (`.cursor/context/README.md`, a nested path) — so a future revert that
  drops the entry fails a named test.
- The surface exists on disk (a trigger for a deleted path would be dead
  text).
- Zero-overlap is structural (critical list all `packages/**/*.py`, no
  `.py` under `.cursor/`, pathspec `-- packages`).
- The new glob alone is class-scoped, not a blanket trigger: it does not
  reach `.cursor/rules/`, `.cursor/agents/`, a look-alike `.cursor/context.md`
  or the root `README.md` (the #2345 negative control still holds).

`tests/test_check_required_checks.py` (+1): `TestPathsFilters.SHIPPED` is
updated under review as its docstring requires — the map the gates-ran
evaluator discovers now carries `.cursor/context/**` — plus a
`test_agent_context_notes_are_inside_the_mutation_producer_trigger` replay
that checks the class under GitHub's own match semantics with wrong-reason
guards (root README, sibling `.cursor/` subtrees and mutation-critical
Python sources never match via the context glob).

## Validation evidence (this repair round, head `cd2ac6188b` + this diff)

- CI-exact evaluator against the captured head payload → exit 2,
  `not present yet (1): Mutation gate (changed critical lines)`; with the
  synthetic completed mutation check-run → exit 0, `ok: all 78 required
  check(s) ran on this head`.
- Regression proof for the new pins: both match models (`_paths_match`
  fnmatch and `_gh_paths_filter_matches`) over the pre-repair paths list
  (`git show HEAD:.github/workflows/mutation.yml`, 16 entries) do not
  trigger the #2694 envelope; the new list (17 entries) is a pure addition
  with no duplicates and the README negative control still does not trigger.
- `uv run pytest tests/test_mutation_targets.py
  tests/test_check_required_checks.py -q`: 133 passed (128 before, +5).
- Remaining gates as run for this round are recorded in
  `.cursor/context/cr-2694-eslint10-blocked.md` (repair round 5).
