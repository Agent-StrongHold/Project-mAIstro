---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 20: develop-tip sync + ac-state gate certified in CI's service shape

No test added, no production edit, zero suite delta. This round (a) merges the
develop tip the branch was missing (resolving PR #2590's conflict state), and
(b) refutes the round-19 verify finding that `design_coverage` 40.7978 "is the
tree's true value, not an environment artifact". It is an environment artifact,
and the numbers below are the proof.

## Root cause of the false 40.7978: a DB-less measurement

The `Quality / Acceptance state` job (.github/workflows/quality.yml,
`quality-acceptance`) runs `alembic upgrade head` against a
`pgvector/pgvector:pg18` service (`MAISTRO_TEST_PG_DSN`/`DATABASE_URL`) before
invoking the gate — the workflow comment says so in as many words. The gate's
`passing` rung is collected by `scripts/ac_outcome_plugin.py`, whose own
docstring and code state: **a skip leaves the AC id off the passing list**
("an environment-gated test that never ran is not evidence the criterion
holds"). Measured at head 4dad6d261, without the DB env:

    pytest -m ac, core root only: 1291 passed, 118 skipped
    AC_OUTCOME_JSON: claimed=422, passing=368 → 54 ids sank below `passing`

Those 54 criteria cap at the `passing` rung instead of `reachable`, and the
decision-weighted mean deflates to 40.7978. The verifier's "2048 passed,
0 failed" run is exactly consistent with this: skips do not fail, they just
prove nothing.

## Certification in CI's exact service shape

`docker run pgvector/pgvector:pg18` (same image/user/db as the CI service) on
127.0.0.1:18500, `uv run alembic upgrade head` (→ 075), then with
`MAISTRO_TEST_PG_DSN`/`DATABASE_URL` exported:

At 4dad6d261 (pre-merge):

- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ac-state.py
  --run-tests --ratchet --mandate 13dd8e660708` (CI-exact PR form) → **exit 0**,
  all mandates OK, "1 progress counter sits exactly on its floor".
- Local conservative form `--run-tests --ratchet` → **exit 0**; design coverage
  **45.4467% over 169 taken decisions** — exactly the banked value, so the
  round-14 note was never stale; the develop syncs absorbed in rounds 17–19
  changed no criterion corpus, no marker, and no reachability row.

At 42e5f0d69 (after merging origin/develop, see below): first measurement reads
**45.5716% over 170 taken decisions** — #2666/#2667 landed a new fully-covered
taken decision, an *improvement*. The conservative policy fails
"unbanked improvement"; banked exactly as the gate instructs
(`--run-tests --ratchet --bank --mandate 41a75f8531eef`, exit 0): only
`quality/ac-state-notes/auto-2315-2315-wire-security-unenforced-controls-onto-the.json`
changed, only upward (45.4467 → 45.5716; the fold is by maximum, so the floor
got stricter). Re-run of the CI-exact form at the merged head → **exit 0**,
folded from 57 notes at 41a75f8531ee, all mandates OK.

Record correction: the round-19 note's gate list omitted check-ac-state, and
round-16's "exit 0" claim is reproducible **only** with the database up. Any
future ac-state measurement must replicate CI's Postgres service first; a
DB-less run will under-measure by roughly the same 4.6 points again.

## The develop sync (PR #2590 conflict state)

`git merge origin/develop` at 41a75f8531eef (#2662 d1364b9b3, #2666 5c598c7f3,
#2667 41a75f853) — merge-tree showed no conflicts; resolved cleanly in the
merge commit `42e5f0d69`. Per the ledger silent-merge rule, quality rows were
compared multiset-aware (Counters, never `set()`) across pre-merge head,
develop tip, and merged tree:

- `vulture-baseline.json`: merged 1201 findings = pre-merge 1201; 7 fewer than
  develop's 1208 are exactly the identities the round-19 repair eliminated
  (1208 → 1201, previously verified) — nothing develop-side was lost.
- `reachability-baseline.json`: merged 75 unreachable = pre-merge 75; develop's
  extra 4 are `auth_cookie`/`auth_jwt`/`task_policy`/`trust_boundary`, which
  this very issue wired onto production paths — the branch's intended delta,
  and the live scan at the merged tree confirms 75.
- `reachability-dispositions.json`: 28 groups, both sides preserved; no group
  changed by the merge.

## Gates and tests at merged head 42e5f0d69

- `scripts/check-reachability.py` → exit 0 (1565 production modules, 75
  unreachable — develop's new module-registry code included in the scan).
- `scripts/check-reachability-dispositions.py` → exit 0 (28 groups; 29 CONNECT,
  20 LIBRARY, 26 RETIRE).
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` → exit 0 (base 1208 → candidate 1201).
- `RATCHET_BASE_REV=origin/develop scripts/check-ratchet-provenance.py` →
  exit 0 (0 → 0 lifecycle violations, no candidate-approved expansion; 55
  quality JSON consumers with explicit provenance).
- `scripts/check-promotion-surface.py` → ok; `scripts/check-shipped-surface-truth.py`
  → complete.
- `scripts/check-suite-inventory.py` → ok (21 suites match the recorded
  inventory; develop's new suites shipped their own deltas in #2666/#2667).
- `uv run ruff check .` and `uv run ruff format --check .` → clean.
- `uv run mypy <CI multi-path form>` → Success, 999 source files.
- Pytest: develop's new suites `test_module_registry.py` +
  `test_project_composition.py` + `test_project_widget_routes.py` → 114 passed;
  2315 core security/sandbox suites → 156 passed; server 2315 API suites →
  29 passed; hive engine/acceptance-policy → 56 passed.
