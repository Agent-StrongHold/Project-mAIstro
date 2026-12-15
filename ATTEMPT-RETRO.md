# ATTEMPT-RETRO — L2893, issue #2893 (conductor transaction fee), CI-repair round at `5901fcede2`

## What I tried
- Did not trust prior verify claims: the tiered-review pass only ran ruff /
  fee suites / suite inventory and never ran the CI gates that failed. Re-ran
  every failed gate locally with CI's exact argv.
- Reproduced the `test`/`coverage (root gates tree)`/`Quality / Reachability`
  root cause first: `capture-baseline-provenance.py --mode verify` →
  `FAIL: quality/reachability-baseline.json: _generated_from is '1628
  production modules', walk says '1629 production modules'` (the branch adds
  `protocols/conductor_fee.py`; develop's #2884 stale-baseline gate forces a
  re-baseline when a production module is added).
- Fixed it the only sanctioned way — ran the tool, never hand-edited:
  `uv run python scripts/capture-baseline-provenance.py --mode capture`.
  Diff is 2 lines: `_generated_from` 1628→1629 in `quality/reachability-baseline.json`
  (unreachable set unchanged — the new module is reachable) and the matching
  sha256 row in `quality/stale-baseline-inventory.json` (frontier unchanged,
  `scripts/check-reachability.py` untouched).
- Re-proved the issue contract first-party (not from tests alone): tier table
  (9 legs → in/up/out), in-tier zero guard refuses nonzero `in_tier`,
  arithmetic in=0 / up=base+ppm / out=base+ppm, explicit `fee_basis_sats=0`
  prices zero (no fee-on-fee), composed price nets the provider its exact
  invoice, receipt names `system-conductor-wallet` with the cut credited in
  the same settlement, decomposition lines separate cut from pass-through,
  replay on `fee_key` returns the original receipt and records nothing,
  refusal (`FeeExceedsAmount`) records nothing, single-user recycle flag,
  `request_id` audit-only. One probe bug found (wrong attribute name,
  mis-set refusal case) — corrected, code was right.
- Ran the whole CI `test` step locally: `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1
  RATCHET_BASE_REV=origin/develop uv run pytest tests/ --ignore=tests/tools/registry -q`
  → 7284 passed, 141 skipped (incl. both formerly failing provenance tests
  and all gate self-checks).

## What worked
- `--mode capture` cleared three CI jobs at once: verify exit 0; drift gate
  (`check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`)
  exit 0; `pytest tests/test_capture_baseline_provenance.py` 37 passed.
- exact-debt-ledger job: `check-ratchet-provenance.py` exit 0 (9 ratchets OK,
  reachability 75/1629) and `check-shipped-surface-truth.py --require-clean`
  exit 0; vulture candidate bookkeeping clean (7 rows in stable-key format,
  sorted, candidate_added/removed empty, unclassified 0, never_allowlist 0).
- 61/61 fee suites green; ruff check + format clean; suite inventory ok
  (core 21156 = recorded baseline, +61 delta in the lane note).

## What didn't
- The vulture gate still exits 1 on trusted-base authorization only:
  "New Vulture debt is not authorized by the trusted base. Running --update
  in this branch cannot authorize it; land a reviewed grant first."
  1195→1202 findings, all 7 in `conductor_fee.py` (3 methods in
  `core-public-api-surface`, 4 variables in `pydantic-declarative-field`).
  `load_authorizations` reads the merge base by design
  (two-merge rule); its `ratchet-authorizations.json` has 104 vulture grants,
  none for conductor_fee. No in-branch edit can authorize; GitHub mutations
  are prohibited. Eliminating the identities (fabricating callers, whitelist
  module, shrinking the reviewed protocol surface) was considered and
  rejected: it would gut the reviewed contract or introduce a new unreachable
  module needing its own unauthorized disposition.

## What might work next
- Land the reviewed grant on develop FIRST (two-merge round). Exact keys
  (copied from the candidate ledger, format verified):
  `packages/maistro-core/src/maistro/protocols/conductor_fee.py::unused
  method 'fee_for_leg'` / `method 'fee_schedule'` / `method 'settle_transfer'`
  / `variable 'fee_key'` / `variable 'from_principal_id'` /
  `variable 'pass_through_reason'` / `variable 'to_principal_id'`, each with
  owner, issue #2893, and a deliberate-unwired-seam reason (ADR-120826-2711;
  coins-seam precedent strike_recovery/interop). Then merge develop into this
  branch — the gate goes green with no further change; banking is already
  correct here.
- Everything else is validated green with CI's exact argv at this head; when
  #2891's exchange seam lands, source its quote fee leg from
  `ConductorFeeSchedule` (out tier) so the two seams share one rate source.

---
Appendix — retros from merged branches on this file (full text in git history):
#2884 stale-baseline capture adapter round (on `origin/develop` `330ca84812`),
#2889 wallet-balance-model repair round 3 (`28fbc3e8bd`), and this lane's
earlier rounds (`715ed8eacd`, `2fd7ea7b42`, `5901fcede2`).
