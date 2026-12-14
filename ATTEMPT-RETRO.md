# ATTEMPT-RETRO — L2863 verification round 4 (catalog package #2863, develop sync to 09ad85d61e)

## What I tried
- Salvaged the in-progress develop sync: worktree was mid-merge (MERGE_HEAD `09ad85d61e` =
  the develop base named in the lane brief = PR #2895 squash of the #2889 slice plan), sole
  conflict the per-lane `ATTEMPT-RETRO.md`. Resolved preserving all three retros (ours
  L2863 + L2886 appendix + theirs #2889 round-2) and committed `f8c09e74ab`. The sync
  brings only `docs/planning/epic-2889-slices.{json,md}` (docs-only, no catalog impact);
  `git diff --numstat origin/develop -- quality/` = 0 rows (no ledger drift).
- Re-ran the validation battery on the merged tree (`f8c09e74ab`) with CI's exact argv,
  and verified issue #2863's DoD from production code + tests + an installed-wheel run.
- This job's directory shipped NO `check-*.log` files; the prior verify job's logs
  (`/home/dev/maistro/jobs/abe12063007f4d749d974444202fe537/check-[0-4].log`, all rc=0)
  were used as the deterministic-check input, then everything re-run locally.

## What worked
- `uv run ruff check .` clean; `ruff format --check .` 8031 files; `pytest
  packages/maistro-catalog/tests` 43 passed; `packages/maistro-ext-harness/tests` 273
  passed (incl. the CI-failing `TestPolicySync::test_embedded_roots_equal_the_repository_namespace_policy`,
  fixed by `dec73d27da`); `tests/test_verify_wheel_imports.py` 23 passed.
- Gates (CI argv): vulture 1195=1195 vs base `09ad85d61ee5`; radon 124=124;
  promotion-surface ok; dependency-namespaces ok; reachability rc=0; suite-inventory
  22/22; shipped-surface-truth `--require-clean` complete; formal-oracle-independence OK.
- Freeze gate on the new base: `check-m1-convergence-freeze.py --base 09ad85d61e` rc=1
  "new architecture subsystem(s) require the m1-convergence-exception label: Product
  catalog"; with `--exception` + `M1_CONVERGENCE_EXCEPTION_PLAN` carrying all four
  `required_plan_fields` markers → rc=0 "no unapproved new architecture island".
- Wheel proof: `uv build --wheel packages/maistro-catalog` ships all 6 YAML assets (2
  templates + 4 formats); `verify-wheel-imports.py --only maistro-catalog` bare 7 + all 11
  checks pass; clean-venv (`uv venv`) install loads dragons-new-friend (typed required
  vars + 4 wizard steps) and jungle-coloring-adventure via the same loader, formats with
  trim/bleed/binding/paper/page-bounds/pricing/is_active, 3 widgets whose only action
  surface is canonical capability refs (`extra="forbid"` manifest, no endpoint fields).

## What didn't
- The freeze without the label fails by design and the exception is PR-side (label +
  plan text in the PR body; `scripts/check-m1-convergence-freeze.py:420-439`) — not
  fixable in-tree by a no-GitHub-mutation worker. Proven passable; only PR artifacts left.
- No `unzip`/python3-venv on this host; used `zipfile` + `uv venv` for the wheel proof.
- pip-audit and hive-conductor-e2e-ui remain locally unproven (CI-only; merged diff
  touches none of their surfaces beyond what develop already ships).

## What might work next
- Supervisor: add `m1-convergence-exception` to PR #2873 and put the four plan-field
  markers (Architecture rationale: / Canonical owner: / Disposition owner: /
  Retirement/convergence path:) in the PR body — that alone clears formal-conformance's
  policy step, proven passable above.
- Hosted CI re-run on the merged head (formal models + pip-audit + e2e-ui are CI-side).
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints;
  "renders in the shell" UI-scope owner decision (#2860/#2862); JSON exports when
  #2866's importer lands.

## Historical appendices (full text in git history at `f8c09e74ab`)
- **L2863 develop-sync round 3** (`0290ef3961`): merged 0d811a2355 into L2863; L2863 retro + L2886 appendix preserved.
- **#2889 decomposition round 2** (`09ad85d61e`): epic-2889 slices docs + its own sync history.
