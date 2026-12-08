---
inventory-delta:
  packages/maistro-core/tests: +5
---

# Commercial-ownership boundary becomes an executed constraint (#2711)

Five cases in `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py`
land the checkable halves of ADR-120826-2711, the D4 decision record for epic #2704:

- no module in the execution/admission spine (`maistro/graph`, `scheduling`, `runs`,
  `tasks`, `orchestrator`) imports the coin-ledger seam or names `CoinLedger` /
  `charge_usage`, with a non-vacuity guard that each scanned package exists and is
  populated;
- no module in that spine reaches the engine's commercial product surfaces —
  `maistro.workspaces.referral_attribution` (#2717), `maistro.referral` (#2718) or
  `maistro.adoption` (#2725) — each asserted to exist so a rename cannot make the scan pass
  silently. This case arrived with develop's PR #2732, which landed a durable attribution store
  (plus `alembic/versions/076_referral_attribution.py`) while the record was in review: the
  placement question is open in the record, the runtime-leakage question is not;
- no production module (`packages/*/src`, `packages/hive-conductor/backend`) defines a
  concrete `charge_usage`, while the engine's own `CoinLedger` protocol declaration is
  still present and is the one path the detector subtracts — a renamed or moved seam
  fails the test instead of silently passing it;
- two planted-regression cases run the same detectors over synthetic trees, so the
  directory-level scan and the ledger scan both fail on the shape they name.

Nothing parametrizes these over backends, so the delta is exactly five node IDs. The suite
is already wired: `quality.yml` Pillar 7 runs `pytest packages/maistro-core/tests/fitness`
with `--timeout=30`, and the whole directory passes in ~14s locally (52 cases).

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
