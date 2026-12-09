---
inventory-delta:
  packages/maistro-core/tests: +2
---
# issue-2726-graph-commercial-purity

Issue #2726 ([M7][B8] "Certify adoption funnel and paid-retention referral
economics"), round 6, at branch head `ae1f297a924f55f985823db0fc98d2997d6b2ef`
(develop base `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`).

## What moved

`packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py`
is new; it adds exactly two tests and removes none. The suite went from 47 to
49 collected node IDs; the delta is `+2` with no compensating change.

- `test_graph_runtime_has_no_commercial_dependency` — the gate. AST scan of
  every module under `maistro.graph` for an import, at any scope, of a module
  whose path names the M7 commercial surface (referral / reward / payout /
  billing / invoice / subscription / chargeback / adoption / trial /
  entitlement / commercial / credit / coin / promotion, plus the exact
  `maistro.protocols.coins` billing-identity path from ADR-100826-c0e1).
- `test_fitness_detector_catches_a_planted_commercial_import` — the gate's
  self-proof. Plants seven violations (absolute, nested, guarded,
  `TYPE_CHECKING`, function-local, and a relative `from ...protocols.coins`
  that climbs out of the graph package) and one innocent file that uses the
  provider quota ledger, the candidate-promotion contract, `credentials`, and
  `integrations.coinswarm`; asserts the flagged set is exactly the seven.

## Why this is the B8 slice that can land now

B8 is the certification step for the M7 ladder and is blocked on B1-B7 and
D1-D4, none of which is merged (`origin/develop` is unchanged since round 4;
every dependency PR is open/WIP). Five prior rounds re-verified AC5's
structural clause by hand with a grep. A hand-run grep is not the "executable
negative and positive tests" the issue's definition of done asks for. AC5's
"no graph-runtime commercial dependency" is the one clause that depends on no
unratified decision, so it is the one clause B8 can make executable before the
production path exists. The gate passes today because the tree is clean, and
it will fail the moment a referral, trial, reward or billing module is imported
into the graph runtime — which is precisely what epic #2704 AC7, B7 scope and
B8 AC5 forbid.

Reconciliation with round 2 of `docs/testing/issue-2726-blocked-validation-157f1360d.md`,
which argued against adding this now ("two authorities for the same
invariant"): PR #2728's check runs the other direction (the referral ledger
must not import provider usage) from an unmerged hive-conductor backend
branch. This gate runs graph -> commercial over the merged core tree. Different
direction, different tree; neither can observe what the other does.

## What it deliberately allows

- `maistro.quota.rate_profile` / `maistro.quota.usage_log` — the provider quota
  ledger, distinct from commercial settlement (ADR-100826-c0e1; B7 AC4).
- `maistro.governance.promotion` — candidate -> active promotion of reusable
  definitions (ADR-082926-65bf), not tenant trial promotion. The exemption is
  existence-checked so it cannot become a stale free pass.
- `maistro.credentials.*`, `maistro.integrations.coinswarm` — vocabulary is
  matched as whole snake_case words, never substrings.
- `settle_open_node_run` and the canonical "settled" NodeRun state — names and
  states, not module paths; "settlement" is also the M3 external-interaction
  term (A8, B3) and so is not used as a commercial marker.

## Evidence

- `uv run pytest packages/maistro-core/tests/fitness -q` — **49 passed**
  (47 before + 2).
- `uv run ruff check .` and `uv run ruff format --check .` — clean.
- `uv run python scripts/check-suite-inventory.py` — 21 suites match with this
  note's `+2`.
- Tree survey at this head: 0 production files under `packages/*/src` and
  `packages/hive-conductor/backend` mention referral, payout, reward
  eligibility, self-referral, chargeback, full month, trial entitlement, paid
  activation or qualifying payment; 0 of 81 `alembic/versions` mention
  referral, trial, reward or payout.
