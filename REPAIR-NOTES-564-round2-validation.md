# REPAIR-NOTES #564 round 2 — full acceptance validation at 6984df1c; the repair is committed this time

Branch `auto-564`, exact starting head `6984df1c613d` (worktree clean, confirmed
by `git status` and `git rev-parse HEAD`). The previous attempt
(`02a26124…`) recorded a MERGE-READY verdict but made **no commit** — a clean
tree is not proof of repair, so that block stands until this round lands one.
This round re-proves every acceptance criterion against reachable production
behavior at that head and commits the record. 2026-12-02.

## What was actually blocking

No CI gate failure: the last merge-queue evaluation was green, and the
round-1 supply-chain repair (`86522fb24`, cross-spawn 7.0.6 → 7.1.2 in both
npm locks) is present at this head — the develop base (`8f7cbf77c`) caught up
independently (`bb29816f4`), so the lockfile diff against base is empty by
convergence, not by absence. The sole open block was the missing commit.

## Acceptance criteria re-proven at this head (executed, not assumed)

- **AC-1** — `.github/live-merge-boundary.json` (`read_at` 2026-11-25T07:35:10Z)
  records the live Ruleset required-context sets: develop 25 contexts
  (no `autonomous-merge-admissibility`), main 31 contexts (including it,
  live-required but undeclared). `scripts/check-branch-protection.py`
  (offline) exits 0 and confirms the recorded read-back matches the generated
  document ("recorded divergences are NOT approval of the live policy").
- **AC-2** — `autonomous-merge-admissibility` is in neither branch's declared
  `required_status_checks.contexts` in `.github/branch-protection.json`
  (develop 21, main 35; verified by JSON inspection and the offline gate's
  OK line). This matches the owner's recorded decision (#564 comment,
  2026-08-29T01:48:15Z: "Decided: enable the live queue, with
  `autonomous-merge-admissibility` dropped from the set the queue enforces")
  and `docs/ci/BRANCH-PROTECTION.md:28` states the advisory disposition
  pending #562. The residual main-live divergence is recorded in
  `known_live_drift` with reason and owner, not blessed.
- **AC-3** — `apply_protection()` (scripts/check-branch-protection.py:1223)
  refuses without a token unconditionally, reads the live rulesets, computes
  newly-required contexts, and refuses naming each freezing
  (PR, context, reason) pair; `--allow-freeze` is the explicit override.
  `uv run pytest tests/test_check_branch_protection.py::TestApplyFreezeGuard -v`
  → **12 PASSED**, pinning: refusal naming a failing newly-required context,
  refusal on never-reported (`Expected` forever), pending head counts as
  frozen, already-required-red does not block, main-targeting PRs do not
  block a develop apply, base-scoped listing, override prints and says so,
  success outranks an earlier failure, and check-run pagination walk.
- **AC-4** — `.github/workflows/branch-protection-drift.yml` runs
  `--verify-rulesets` on schedule (`41 4 * * 1`, Monday 04:41 UTC) plus
  `workflow_dispatch`; schedule-only by design so it produces no PR check
  name — `scripts/check-required-checks.py` exits 0 (79 PR checks match the
  contract). The CLI mode is wired (`--help` shows `--verify-rulesets` /
  `--apply BRANCH` / `--allow-freeze`; tokenless run SKIPs by design).
- **AC-5** — `docs/ci/BRANCH-PROTECTION.md` carries the ● / ○ / `adv` legend
  and per-context table distinguishing declared-required from
  cannot-report from advisory, plus the live read-back region and the
  #564/#562 advisory paragraph.

## Gates re-run this round (CI-exact arguments)

- `uv run pytest tests/test_check_branch_protection.py -q` → **126 passed**
  (one pre-existing pytest deprecation warning, unrelated).
- `uv run ruff check .` → all checks passed; `uv run ruff format --check .`
  → 7586 files already formatted.
- npm audit `--package-lock-only --json` on all three surfaces
  (hive-conductor/frontend, maistro-canvas/frontend, hive-conductor/tests/e2e)
  → **exit 0, 0 advisories at every severity** on each.
- `uv run python scripts/npm_audit_gate.py /tmp/npm-audit.json` (the ci.yml
  `test`-job invocation over the canvas report) → exit 0.
- `guarddog>=3.2.0` installed per security.yml, then
  `uv run python scripts/js_guarddog_scan.py --output-dir …` → exit 0, all
  three surfaces scanned; then `uv run python scripts/js_dependency_gate.py`
  with the full security.yml argument set (3 audit reports + 3 GuardDog
  reports) → **exit 0**: "ok: every tracked JS surface passes inventory,
  lock, license, provenance, typosquat, install-script, vulnerability, and
  malicious-package policy".
- Vulture per-identity ledger (CI-repair battery, CI-exact arguments):
  `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` → exit 0, **1210 reviewed
  identities → 1210 findings**, nothing unbanked, no ledger amendment needed.
- `uv run python scripts/check-branch-protection.py` → exit 0 (21 on develop,
  35 on main; every PR check required or explicitly advisory).
- `uv run python scripts/check-suite-inventory.py` → ok: 21 suites match the
  recorded inventory (this round adds no tests, so no inventory-delta note).
- `uv run python scripts/check-workflow-inventory.py` → clean (35 workflows
  dispositioned), covering the `quality/workflow-inventory.json` changes
  already on the branch.

## Not done here, and why

- **Live `--verify-rulesets` re-run**: no GH_TOKEN/GITHUB_TOKEN in this
  environment. The round-1 note records the 2026-12-01 read-only run
  (exit 1 naming exactly the recorded `known_live_drift` entries, with the
  develop/main `autonomous-merge-admissibility` sets agreeing in the declared
  direction). The scheduled workflow (AC-4) performs the same comparison in
  CI with `secrets.GITHUB_TOKEN`.
- **Develop sync**: `HEAD..origin/develop` is one commit (`8f7cbf77c`, EPIC
  M3-D #2629, goals/reconciliation) owned by a different lane; the stated
  block for this round was the missing commit, not a sync conflict, and CI is
  green. Merging another lane's territory here would be scope drift.
- No GitHub mutation of any kind was performed. No gate weakened, no ledger
  edited.
