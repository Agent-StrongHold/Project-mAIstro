---
inventory-delta:
  packages/maistro-core/tests: +4
---

# Commercial-ownership boundary becomes an executed constraint (#2711)

Four cases in `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py`
land the checkable halves of ADR-120826-2711, the D4 decision record for epic #2704:

- no module in the execution/admission spine (`maistro/graph`, `scheduling`, `runs`,
  `tasks`, `orchestrator`) imports the coin-ledger seam or names `CoinLedger` /
  `charge_usage`, with a non-vacuity guard that each scanned package exists and is
  populated;
- no production module (`packages/*/src`, `packages/hive-conductor/backend`) defines a
  concrete `charge_usage`, while the engine's own `CoinLedger` protocol declaration is
  still present and is the one path the detector subtracts — a renamed or moved seam
  fails the test instead of silently passing it;
- two planted-regression cases run the same detectors over synthetic trees, so the
  directory-level scan and the ledger scan both fail on the shape they name.

Nothing parametrizes these over backends, so the delta is exactly four node IDs. The suite
is already wired: `quality.yml` Pillar 7 runs `pytest packages/maistro-core/tests/fitness`
with `--timeout=30`, and the whole directory passes in ~17s locally (51 cases).

Each case also carries `@pytest.mark.contract("boundary")` plus `@pytest.mark.scope("unit")`, so
ADR-032's cross-check has real evidence behind ADR-120826-2711's `contracts:` declaration
(`scripts/check-contract-markers.py` fails a declared kind no listed test marks). Markers add no
node IDs: the delta stays +4. The record deliberately declares `boundary` and `behavioral` only —
`behavioral` from the already-marked `test_coin_ledger_conformance.py`, and **not** `cross-service`,
because no runnable engine-side test exercises the cross-repo edge (Stronghold's suite does).

Out of scope: these are engine-side boundary checks only. Stronghold's commercial ledger,
trial grants, attribution and settlement live in the sibling repo, so the money-side terms
of ADR-120826-2711 (sole source of truth, reversal reconciliation, billing-event
idempotency) are proven by that repo's own suite plus the adapter-conformance precedent in
`packages/maistro-core/tests/agents/test_coin_ledger_conformance.py`, not here.
