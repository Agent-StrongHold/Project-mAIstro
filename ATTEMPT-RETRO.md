# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), validation round at head bed95947da

## What I tried
- Frozen scope: verifier/writer round at the assigned head `bed95947da` (tree arrived clean; prior job 4b4df8d80 died of a 429 before doing anything, so this round re-establishes the evidence).
- `git fetch origin`: origin/develop still `330ca84812` — the 46-identity vulture grant has not landed; `quality/vulture-baseline.json` has zero marketplace rows. Not a sync conflict, so no merge was needed.
- Driver supplied no `check-*.log` files (job dir has only dispatch/state/prompt), so the full gate battery was re-run fresh; logs written to `/home/dev/maistro/jobs/4d3b438b9ea2414a9f1317f031f02809/check-*.log`: ruff, ruff format, targeted pytest, CI-exact vulture, reachability, dispositions, stale-baselines, provenance verify, ratchet provenance, shipped-surface truth, suite inventory, backlog consistency, `mypy --strict packages/maistro-core/src`, wheel build + `verify-wheel-imports.py --dist dist/ --only maistro-core --mode bare`.
- Re-read the four AC-named tests at this head instead of trusting prior claims: AC1 :254/:381, AC2 :282/:292/:300/:309/:315, AC3 :482/:508, AC4 :596 in `packages/maistro-core/tests/marketplace/test_marketplace.py`; fakes do real state transitions (SHA-256 preimage gate, HTLC lock/refund, adapter-readback balances, Phantom re-checked at release, structural no-capability-injection guard).
- Appended the round log to `docs/testing/inventory-notes/2892-paid-work-marketplace.md`; `inventory-delta` unchanged (+36, no test edits).

## What worked
- 41 tests pass fresh (36 marketplace + 5 boundary); all supporting gates exit 0: mypy --strict (929 files), wheel imports bare tier (74 checks), suite inventory (21 suites), reachability 75/1628, dispositions, stale-baselines, provenance, ratchet provenance, shipped-surface, backlog consistency.
- Vulture failure reproduced byte-for-byte stable: 1195 → 1241 (+46: 24 pydantic fields, 6 dataclass fields, 14 public-API methods, 2 protocol ports, all in `maistro.marketplace`) — evidence is deterministic, not flaky.
- ACs 1–4 are proven at the library level by asserting tests; the module is a registered inactive contract leaf (reachability LIBRARY/CONNECT per 37624f70b5), importable from a clean venv.

## What didn't
- CI-exact vulture gate exit 1: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." No in-branch repair exists: fixing it would require deleting the deliverable's public surface or faking production wiring (both wrong); a branch-side ledger edit is prohibited. Unchanged across four rounds; origin/develop has not moved.
- Production acceptance stays UNVERIFIED by design: real sats need #2888 (Lightning node), #2890 (BIP-322 delegation), #2891 (settle ledger) plus the commercial composition; until then everything runs on test fakes and `maistro.marketplace` has no production entry point.

## What might work next
- Owner/reviewer lands the reviewed 46-identity vulture grant on develop (categories verified in this round's `check-vulture.log`; rows regenerate with the CI-exact command); then this branch re-runs the gate clean with no branch-side ledger edit.
- Production ACs release only when #2888/#2890/#2891 and the commercial composition land; then prune the inactive-leaf classification per the #41/#1852 precedent and add integration evidence.
