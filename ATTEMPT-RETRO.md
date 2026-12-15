# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), validation round at head f328fe387a

## What I tried
- Frozen scope: resolve the NEEDS-DEEP-REVIEW block by performing the deep review myself at the assigned head `f328fe387a` (tree arrived clean; this round is validation + documentation only — no code change was warranted).
- Re-executed the full gate battery fresh (driver supplied no `check-*.log` files again): `ruff check .`, `ruff format --check .`, pytest `packages/maistro-core/tests/marketplace` + `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py`, CI-exact vulture (`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`), `check-reachability.py`, `check-reachability-dispositions.py`, `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`, `capture-baseline-provenance.py --mode verify`, `check-suite-inventory.py`. Logs written to `/home/dev/maistro/jobs/3bf12d8d7e5448f2bdccbb0ae846c260/check-*.log`.
- Two gates prior rounds had not run: CI-exact `uv run mypy --strict packages/maistro-core/src` (quality.yml:2967) → clean, 929 files; wheel surface `uv build --package maistro-core --wheel` + `verify-wheel-imports.py --dist dist/ --only maistro-core --mode bare` → 74 checks pass (registered `maistro.marketplace` imports from a clean no-extras venv).
- Deep review: read `models.py`/`service.py`/`test_marketplace.py` line by line; mapped AC1→test:381, AC2→tests:282/292/300/309/315, AC3→tests:482/508, AC4→test:596. Verified fakes do real state transitions (SHA-256 preimage gate, HTLC lock/refund with insufficient-balance raises, superset balance readback) and release re-verifies Phantom fail-closed; `accept_bounty` has structurally no capability-injection parameter.
- `git fetch origin`: origin/develop still `330ca84812`; its ledgers carry zero marketplace grant rows.
- Appended the round log to `docs/testing/inventory-notes/2892-paid-work-marketplace.md`; `inventory-delta` unchanged (+36, no test edits).

## What worked
- 41 tests pass fresh (36 marketplace + 5 boundary); the four AC-named tests pass by name; mypy --strict clean; wheel-imports bare tier clean — the new surface is genuinely importable downstream.
- Every supporting gate exit 0: ruff/format, suite inventory (21 suites), reachability (75/1628), dispositions, stale-baselines, provenance verify, ratchet/shipped-surface gates per prior rounds (unchanged inputs).
- Fresh vulture log reproduces the exact prior signature: 1195 reviewed → 1241 findings — evidence is stable, not flaky.

## What didn't
- CI-exact vulture gate exit 1: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." (+46 identities). Unchanged since three prior rounds; origin/develop has not moved, so the grant prerequisite is still outstanding and is prohibited in-tree.
- Production acceptance remains UNVERIFIED: no in-repo entry point imports `maistro.marketplace` (inactive-contract-leaf classification in `scripts/check-reachability.py:148-150`); money/delegation/Phantom/bench run on fakes until the epic #2889 slices (#2888 Lightning node, #2890 BIP-322 delegation, #2891 settle ledger) plus the commercial adapter composition land. ADR-027 remains Deferred (line 6).

## What might work next
- Owner/reviewer lands the reviewed 46-identity vulture grant on develop (categories per `05c15d56e8`; rows regenerate with the CI-exact command); then this branch re-runs the gate clean with no branch-side ledger edit.
- Production ACs release only when #2888/#2890/#2891 and the commercial composition land; then prune the inactive-leaf classification per the #41/#1852 precedent and add integration evidence.
