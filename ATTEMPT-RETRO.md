# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), verification round at head b1f4a2b80c

## What I tried
- Frozen scope: verify issue #2892 acceptance at the assigned head `b1f4a2b80c` (tree arrived clean; nothing new to implement — this round is validation, not repair).
- Re-executed the full gate battery from scratch (driver supplied no `check-*.log` files): targeted pytest (`packages/maistro-core/tests/marketplace`, `tests/fitness/test_commercial_ownership_boundary.py`), `ruff check .`, `ruff format --check .`, `check-suite-inventory.py`, `check-reachability.py`, `-dispositions`, `-provenance` (with `RATCHET_BASE_REV=origin/develop`), `check-ratchet-provenance.py`, `check-shipped-surface-truth.py --require-clean`, `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`, `check-backlog-consistency.py`, and the CI-exact vulture gate. Logs written to `/home/dev/maistro/jobs/ac6f1fa9722b4c5b8589c8189534b9c8/`.
- Read service/models/tests line by line and mapped each AC to its asserting test (AC1 :381, AC2 :282/:292/:309, AC3 :482, AC4 :596); confirmed fakes do real state transitions (SHA-256 preimage check, HTLC lock/refund of balances), not echoed values.
- `git fetch origin` + inspected `origin/develop:quality/ratchet-authorizations.json`; re-checked `docs/adr/ADR-027-lightning-federation.md` status at source.
- Updated `docs/testing/inventory-notes/2892-paid-work-marketplace.md` with an independent re-verification section; `inventory-delta` unchanged (+36, no test edits).

## What worked
- 41 tests pass fresh (36 marketplace + 5 boundary); the four AC tests pass by name; fakes are adversarial (planted-import detector tests prove the boundary gates catch violations).
- Every supporting gate exit 0: ruff/format, suite inventory (21), reachability (75/1628, 28 dispositions, no candidate expansion), ratchet provenance (60 consumers), shipped-surface truth, stale baselines (3 artifacts), backlog (167 items).
- origin/develop verified unmoved off 330ca84812 with **zero marketplace rows** in its ratchet-authorizations.json — confirming the vulture blocker is develop-side, not something a branch edit may touch (no ledger edits made, per hard prohibition).

## What didn't
- CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 1, "New Vulture debt is not authorized by the trusted base" (1195 → 1241, +46 identities, all new marketplace package rows). Not repairable in-tree: the grant must land on develop first (two-merge rule).
- Production acceptance remains UNVERIFIED: no in-repo import path reaches `maistro.marketplace` (classified inactive-contract-leaf in `scripts/check-reachability.py:148-150`); money/delegation/Phantom/bench run on fakes until adapters and the epic #2889 slices (#2888/#2890/#2891) land. ADR-027 stays Deferred (line 6).

## What might work next
- Owner/reviewer lands the reviewed 46-identity grant on develop (categories per `05c15d56e8` evidence; rows regenerate via the CI-exact vulture command); then this branch re-runs the gate clean with no branch-side ledger edit.
- Production ACs release only when the dependent slices land (#2888 Lightning node, #2890 BIP-322 delegation, #2891 settle ledger) plus the commercial composition binding real adapters; then the inactive-leaf classification is pruned per the #41/#1852 precedent.
