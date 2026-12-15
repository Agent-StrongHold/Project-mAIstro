# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), verification round at head 37624f70b5

## What I tried
- Snapshot: this round processed only issue #2892 on branch auto-2892-… at head 37624f70b5; no tree edits beyond docs. The job directory again contained **no `check-*.log` files** (3rd consecutive round) — all checks re-run locally with CI's exact invocations, grepped from `.github/workflows/{vulture-ratchet,quality,ci}.yml`.
- Read dispatch-context.json for the issue body verbatim: AC1 list→accept-under-cap→escrow→attested release→both balances; AC2 cap-excluded work unacceptable whatever the price; AC3 rejected delivery refunds escrow + strike; AC4 bench score resolvable from the Lightning key.
- `git fetch origin`: origin/develop is **still 09ad85d61e** (rev-list count 0) — the 46-row vulture grant has not landed, so no sync can clear the vulture gate.
- Full battery: pytest marketplace+fitness (137 passed, 2 xfailed), pytest marketplace+commercial-ownership (41 passed), `ruff check .`/`ruff format --check .` (clean, 8027 files), `check-ratchet-provenance.py` (all 9 sub-ratchets OK, 56 consumers), `check-shipped-surface-truth.py --require-clean` (OK), `check-suite-inventory.py` (21 suites, +36 delta), `check-reachability.py` (75/1626, exit 0), `check-reachability-dispositions.py` (28 groups), `RATCHET_BASE_REV=origin/develop check-reachability-provenance.py` (OK), `check-backlog-consistency.py` (OK), `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (**FAIL, exit 1** — unchanged known signature).
- Verified test meaningfulness by source inspection (no tree edits): AC1 `test_release_credits_maistro_and_owner_balances` (test_marketplace.py:381) drives the production service and asserts adapter-reported balances against independently captured `*_before`, HTLC consumed, reputation + bench resolved; AC2 (:282,:292) asserts bounty stays OPEN, zero HTLC locks, and refusal at price 1e9; AC4 (:596) asserts unknown keys return None. Module under test is `packages/maistro-core/src/maistro/marketplace/service.py`.
- Corrected a material evidence error in `docs/testing/inventory-notes/2892-paid-work-marketplace.md`: the 46 vulture rows were misattributed ("6 protocol-and-adapter-port parameters"); gate-verbatim categories are 24 pydantic-declarative-field, 6 dataclass-declarative-field (`service.py:114/128/136/168` `from_key`/`to_key`/`wallet_key`/`expected_hash`), 14 core-public-api-surface (service public methods), 2 protocol-and-adapter-port (`owner_balance_covers_maistro`, `net_sats`). A grant composed from the old names would miss the dataclass rows. Also recorded this round's gate results and 1195→1241.

## What worked
- Every gate except vulture exits 0 at this head; the +36 inventory delta still matches (no test changes this round). The reachability classification from the prior round holds in provenance (75 unreachable of 1626, no candidate-approved expansion).
- `origin/develop` unmoved means the two-merge blocker is confirmed current, not stale: nothing in-tree can authorize the 46 rows.

## What didn't
- `check-vulture-baseline.py` exit 1: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." Not repairable in-tree (ledger/grant edits prohibited in ordinary implementation lanes; the exception is only for an explicit exact-debt-ledger CI-repair round, which this is not).
- Production end-to-end for AC1–AC4 remains unprovable in-repo: ADR-120826-2711 keeps money/verification adapters with the one commercial ledger outside this repo, and the epic #2889 dependencies (#2888 Lightning node, #2890 BIP-322 delegation, #2891 settle ledger) are unimplemented.

## What might work next
- Land the reviewed 46-row grant on develop first (categories above; rows regenerate via the CI-exact command), then re-run the vulture gate on this branch — it should pass with no branch-side ledger edit.
- Owner/reviewer disposition on the library-first boundary (contract leaves until #2888/#2890/#2891 + the commercial composition land); when the first runtime consumer exists, prune the three reachability classification entries (#41/#1852 precedent).
- Driver: actually emit `check-*.log` files into the job directory — three rounds have now had to reconstruct verification from scratch.
