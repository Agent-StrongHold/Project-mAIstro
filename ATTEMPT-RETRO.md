# ATTEMPT-RETRO — L2893, issue #2893 (conductor transaction fee), CI-repair round 3 at `4ba1fa822d` + develop sync

## What I tried
- Resolved the preserved develop-sync conflict first: in-progress merge of
  `origin/develop` `2d35c37280` (#2905 per-principal balance) with two
  conflicted files — `protocols/__init__.py` resolved by union (develop's
  `PrincipalWallet` re-export + this branch's `conductor_fee` re-exports) and
  `ATTEMPT-RETRO.md` ours-primary + appendix → merge commit `39e0780e7a`;
  `git merge-base --is-ancestor origin/develop HEAD` true; `git diff --numstat
  origin/develop HEAD -- quality/` = only vulture +7 (no row loss).
- The merge re-staled the #2884 provenance (both sides had made the identical
  1628→1629 edit; combined tree has 1630 modules): re-ran the FULL
  `capture-baseline-provenance.py --mode capture` (never `--only`, never
  hand-edited) → 1629→1630 + matching sha256 row, committed `bd31a2e16a`.
- #2905's CoinLedger code now references `from_principal_id`/`to_principal_id`,
  so vulture no longer reports them unused: pruned the 2 stale rows from
  `quality/vulture-baseline.json` (candidate ledger must match the scan),
  committed `2f6384d29e`.
- Re-ran every previously-failed gate with CI's exact argv (grep'd from
  `quality.yml`/`ci.yml`/`vulture-ratchet.yml`, `RATCHET_BASE_REV=origin/develop`).
- Re-proved the issue contract first-party: `LEG_TIERS` = allocation/
  inbound_earning/lightning/onchain deposits → in; fiat_deposit/consolidation/
  stable_swap → up; provider_spend/peer_relay → out; in-tier zero guard refuses
  nonzero `in_tier`; probes: in legs 0 on 50000, up 350 (100+5000ppm), out 700
  (200+10000ppm), `price_with_outbound_fee(50000, sched)` = 50700,
  `advertisement()` carries fee_schedule_version+tiers+legs. 102 fee/wallet
  suites green; conformance rule names map 1:1 to the owner's final tier table.

## What worked
- Post-merge battery all green with CI argv: `capture --mode verify` exit 0;
  `check-reachability.py` 1630 modules / 75 unreachable exit 0;
  `check-stale-baselines.py` ok 3 artifacts; `check-ratchet-provenance.py` exit 0
  (60 consumers); `check-shipped-surface-truth.py --require-clean` exit 0;
  `check-suite-inventory.py` ok 21 suites; `check-test-duplicates.py` ok;
  ruff check + format clean (8037 files); mypy 928 files clean.
- CI `test` job trees: root `pytest tests/ -q --timeout=60` 7376 passed /
  141 skipped; `packages/hive-conductor/backend/tests` 5427 passed / 123
  skipped; `packages/maistro-design/tests` 782 passed / 1 skipped.
- The single root-suite failure
  (`test_prod_postgres_probe_live.py::test_first_boot_ready_only_after_init_completed`)
  was environmental: `docker run` name conflict with a transient container from
  another lane (`338c6271ff…`, then `c7782deb…`; neither exists now). Passed
  3/3 on retry after the name freed.

## What didn't
- The vulture gate still exits 1 on trusted-base authorization only: 1195→1200
  findings, all 5 in `conductor_fee.py`. `load_authorizations` reads the merge
  base `2d35c37280` by design (two-merge rule); its `ratchet-authorizations.json`
  has 104 vulture grants, none for conductor_fee. No in-branch edit can
  authorize; GitHub mutations are prohibited. Candidate bookkeeping is now
  clean (ledger = scan = 5 rows; prune/add messages gone) — only the
  authorization message remains.
- Probe-side corrections, code right both times: `price_with_outbound_fee`
  takes `(provider_cost_sats, schedule)`; `advertisement()` keys are
  `fee_schedule_version`/`tiers`/`legs` (my probe asserted `version` first).

## What might work next
- Land the reviewed grant on develop FIRST (two-merge round). **Corrected
  keys — the merge changed the identity set from 7 to 5** (from/to_principal_id
  no longer exist): under the vulture ratchet,
  `packages/maistro-core/src/maistro/protocols/conductor_fee.py::unused
  variable 'fee_key'` / `variable 'pass_through_reason'` /
  `method 'fee_for_leg'` / `method 'fee_schedule'` / `method 'settle_transfer'`,
  each with owner, issue #2893, deliberate-unwired-seam reason
  (ADR-120826-2711; coins-seam precedent strike_recovery/interop). Then merge
  develop into this branch — the gate goes green with no further change
  (banking already matches the scan).
- Everything else is validated green with CI's exact argv at `2f6384d29e`.
  When #2891's exchange seam lands, source its quote fee leg from
  `ConductorFeeSchedule` (out tier) so the two seams share one rate source.

---
## Historical appendices (full text preserved in git history)
- **L2885 stacked dependent-Run decisions** (develop `b186f8b8f5`, #2901, round @ `4a3a72bf2b`): resolved the previous block (in-progress merge of `origin/develop` `2d35c37280`, one conflicted `ATTEMPT-RETRO.md` → committed `d47c626ac6`); merged-tree verify FAILED `_generated_from is '1629 production modules', walk says '1630'` (union of develop's `wallet.py` + branch's `stacked_run_decisions.py`) — root-caused via module-set enumeration, fixed with full `capture-baseline-provenance.py --mode capture` (never `--only`), committed `4a3a72bf2b`. Full battery green: 5 AC→test mapping re-confirmed (AC1 L177, AC2 L207/L245/L281, AC3 L412+L467, AC4 L372 + `routes/attention.py:160` + TSX `disabled={!canMutate || !node.can_approve}` L188, AC5 L513 + outage-heal restarts L881/L936); vulture 1195→1195; diff-coverage ok. Residuals: no real-browser stacked-panel spec; AC5 proven via `reset_decision_comms_cache()` + SQLite reopen proxy, not a separate OS process. Environmental only: `test_prod_postgres_probe_live.py` failed once under 5-lane Docker load, passed in isolation (40.15s), 0/3 branches touch it.
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): re-validated `c41c0564ea`'s fix (`28fbc3e8bd`) with CI argv — ruff I001/format/stale-baseline verify fixed; reachability baseline re-derived via full capture; all gates + suites green. Gotcha: `uv sync --locked --extra dev` alone lacks `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`.
- **L2885 verify/CI-repair round @ 1d8996fd96**: reproduced CI's 40.7s traced > 30s ceiling deterministically; fixed with `@pytest.mark.timeout(120)` (documented pattern, `tests/test_credential_authority.py:63`).
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation, 4 falsified regressions. **L2884 round 2** (`330ca84812`): stale-baseline capture tooling + gate wiring.
