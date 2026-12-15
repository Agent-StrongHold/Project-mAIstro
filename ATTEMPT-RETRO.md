# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), repair round at head f7bf6faa2b

## What I tried
- Read dispatch-context.json (issue body, 41 comments, linked PRs), prior result.json/retro, ADR-027 (Deferred), ADR-120826-2711 (Proposed), the fitness boundary tests, both ratchet scripts and the marketplace package; confirmed origin/develop is still 09ad85d61e (grant NOT landed there) and the job directory has no check-*.log files, so all checks were run locally with CI's exact arguments.
- Actual-evidence repair for the reachability ratchet: classified the three dormant marketplace modules (`packages/maistro-core/src/maistro/marketplace/{__init__,models,service}.py`) as inactive contract leaves in `scripts/check-reachability.py`, citing the #1893/#2625/#2718 precedent (closest siblings: referral #2718 and entitlements #2715 leaves) — ADR-120826-2711 puts the money adapters with the one commercial ledger outside this repo, so no entry-point import path can exist before the epic #2889 slices (#2888/#2890/#2891) land.
- Re-verified AC evidence from source instead of trusting prior claims: ran the marketplace suite with -v, read `test_release_credits_maistro_and_owner_balances` (balances reported by the adapter, free inbound, HTLC consumed) and the cap/phantom/first-valid-wins guards in service.py.
- Validation battery: `check-reachability-provenance.py` (RATCHET_BASE_REV=origin/develop), `check-reachability.py`, `check-reachability-dispositions.py`, `check-reachability-dispositions-provenance.py`, `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`, pytest (marketplace+fitness 137 passed/2 xfailed; reachability suites 67 passed), `ruff check .`, `ruff format --check .`, `check-suite-inventory.py`.
- Updated `docs/testing/inventory-notes/2892-paid-work-marketplace.md` (delta stays +36; verification-boundary section now records the classification and the vulture grant prerequisite).

## What worked
- Reachability ratchet: `OK: 75 unreachable module(s), no candidate-approved expansion` (75 of 1626, base 09ad85d61ee5) — previously FAIL with three new unreachable modules. Plain and dispositions gates also exit 0.
- `uv run pytest packages/maistro-core/tests/marketplace packages/maistro-core/tests/fitness -x -q`: 137 passed, 2 xfailed. Ruff clean; 8027 files formatted; suite inventory ok (21 suites, 41585 identities).
- Library AC evidence executed: AC1 test_marketplace.py:381 (both balances, superset, free inbound), AC2 :282/:292 + structural no-cap-injection guard, AC3 :482 (refund+strike; dispute :526), AC4 :596 (bench from Lightning key).

## What didn't
- Vulture ratchet still fails and is not repairable in-tree: 46 new identities (24 pydantic-declarative-field, 6 protocol-param, 14 core-public-api-surface, 2 adapter-port properties), 1195 reviewed → 1241 findings; the gate itself says "New Vulture debt is not authorized by the trusted base... land a reviewed grant first" (two-merge rule, develop first). Ledger/grant edits are prohibited in this lane; origin/develop still lacks the grant.
- Production end-to-end acceptance remains unprovable in-repo: no money adapter may ship here (ADR-120826-2711; an earlier EscrowLedger was removed as a second money ledger), and #2888/#2890/#2891 are unimplemented.

## What might work next
- Land the reviewed 46-row vulture grant on develop FIRST (quality/vulture-baseline.json + ratchet-authorizations.json), then this branch's vulture gate passes on re-run.
- Owner/reviewer disposition: accept the library-first disposition (contract leaf until #2888/#2890/#2891 + Stronghold commercial composition land, per ADR-120826-2711) or ratify a concrete in-repo composition boundary before further integration work.
- When the first runtime consumer lands, prune the three classification entries (#41/#1852 precedent) and re-run the reachability gates.
