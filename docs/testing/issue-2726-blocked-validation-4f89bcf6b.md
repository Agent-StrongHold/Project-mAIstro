# Issue #2726 ([M7][B8] adoption funnel / paid-retention referral economics) — round-12 re-verification record

Job `6be2c70317194583b323620700f8727b`, candidate
`4f89bcf6b7cde1dba5cacc55a53be66e832adf12` (develop base
`eba7d05afdc5572684f22e8c0644359661a337fa`, merged at `e348b81ef7`).

No tests were added, removed or renamed in this round, so no test-inventory
delta is owed; `scripts/check-suite-inventory.py` confirms all 21 recorded
suites still match.

## Why this round exists

The prior round (job `247768ffa03b4976b8a41f0e5de781f1`) ended BLOCKED and the
dispatcher asked for the block to be resolved. Its recorded first cause was a
provider 404, **not** a develop-sync conflict. This round reconciles that
block against fresh evidence instead of assuming it.

## Driver-log check

The job directory for this round contains **no `check-*.log` files** (only
`dispatch-context.json`, its receipt, `manifest.json`, `prompt.txt`,
`state.json` and the session `events.jsonl`). No deterministic-check output
was supplied by the driver, so every claim below was re-executed locally
against the candidate SHA; nothing is accepted from prior rounds' reports.

## Reconciliation of the previous block

- `git fetch origin develop`: `origin/develop` is still
  `eba7d05afdc5572684f22e8c0644359661a337fa` — already merged into this
  branch (`e348b81ef7`). There is no develop-sync conflict to resolve.
- `git diff --numstat origin/develop -- quality/` is empty: no per-identity
  ledger drift.
- The captured open-PR list in `dispatch-context.json` (25 sources, captured
  `2026-12-08T14:04:53Z`) shows every blocking dependency still open as a WIP
  PR: B4 #2716 → PR #2748, B7 #2723 → PR #2728, B2 #2715 → PR #2743,
  D1 #2708 → PR #2730, D4 #2711 → PR #2745. None has landed on develop.

## Re-executed evidence at `4f89bcf6b7`

- `uv run pytest packages/maistro-core/tests/fitness
  packages/maistro-core/tests/adoption packages/maistro-core/tests/referral
  packages/maistro-core/tests/workspaces/referral_attribution
  packages/maistro-server/tests/api/test_adoption_b8_certification.py
  packages/maistro-server/tests/api/test_adoption_api.py -q`
  — **220 passed, 8 skipped, 5 xfailed** (matches round 11).
- `uv run pytest .../test_m7_b8_funnel_certification.py
  .../test_m7_certification_readiness.py --runxfail -q` — **5 failed,
  25 passed**, and the five failures are exactly the documented gaps:
  1. `test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted`
  2. `test_ac2_two_workers_sharing_the_durable_record_authority_provision_once`
  3. `test_ac2_retry_after_a_lost_provision_response_creates_no_second_account`
  4. `test_ac3_mid_cycle_cancellation_without_refund_keeps_qualification_per_adr_d2`
  5. `test_m7_certification_surface_exists` (readiness gate, five-surface gap list)
- `uv run ruff check .` — all checks passed; `uv run ruff format --check .`
  — 7813 files already formatted.
- `scripts/check-suite-inventory.py` (21 suites match), `check-contract-markers.py`,
  `check-test-duplicates.py`, `check-merge-markers.py`, `check-doc-links.py`
  and `check-reachability.py` — all clean.

## Why the residual gaps cannot be repaired in this lane

Each remaining gap is a reproduced, cross-lane dependency, not a cosmetic or
scanner finding:

- **AC2 duplicates** (`adoption/service.py` reads the decision store, then
  provisions, then saves — no pre-provision claim): closing the
  concurrent-worker halves needs the durable claim/exactly-once settlement
  authority of B7 #2723 (PR #2728, open) and closing the
  provision-then-crash replay half needs the idempotent-per-settlement
  provisioner contract of B1 #2714 (PR #2741, open). Building either surface
  here would put this certification lane in the production path of two other
  lanes and pre-empt their designs (the DoD forbids a parallel authority).
  The tests carry `xfail(strict=True)` with the reproduction and the owner
  list (`#2725`, `#2714`, `#2723`).
- **AC3 early cancellation**: the merged B6 evaluator
  (`referral/qualification.py` `_decide_with_activation`) refuses
  qualification on `terminated_early`, while Proposed
  ADR-120826-5aba ("Mid-cycle cancellation … the qualification stands") says
  the opposite. Reconciling them is an owner decision on a Proposed decision
  record, not an implementation task.
- **Readiness gate**: `test_m7_certification_surface_exists` documents the
  five missing production surfaces (B4 #2716, B7 #2723, B2 #2715 migration,
  D1 #2708, D4 #2711), all confirmed open above. It is `xfail(strict=True)`
  with an XPASS tripwire for the moment they merge.

The certification lane's own deliverable — merged-path AC-by-AC evidence,
executable positive tests, executable negative reproductions, and an accurate
gap ledger — is complete at this candidate SHA. Certification itself stays
BLOCKED until the five dependency surfaces land; this round adds no new
blocker and resolves none, because none is resolvable from this lane.
