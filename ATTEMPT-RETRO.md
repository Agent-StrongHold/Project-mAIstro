# ATTEMPT-RETRO — L2893, issue #2893 (conductor transaction fee), head ff6b30e7

## What I tried
- Inherited the implementation commit `d683c9620a` (protocol seam + 59 tests,
  committed last round) and the preserved develop-sync conflict. Resolved it in
  place, no work discarded: the in-progress merge of `5fe850ae09` conflicted
  only on the shared `ATTEMPT-RETRO.md` (both sides were other lanes' retros —
  L2827 base and the #2888 decomposition lane); resolved keeping this lane's
  retro (other retros remain in their own commits) → `904de124b1`.
- Completed the sync to develop tip: merged `origin/develop` `0d811a2355eb`
  (#2897 decision), same single-file conflict, same resolution → `ff6b30e790`.
  `git diff --numstat origin/develop -- quality/` empty — no ledger drift;
  branch diff vs develop is exactly the 6-file #2893 product diff.
- Re-ran the full gate battery with CI's exact argv at `ff6b30e790`, and the
  driver's `check-*.log` files did not exist in the job directory, so every
  check below is first-party. Appended the verification-round evidence to
  `docs/testing/inventory-notes/conductor-transaction-fee-2893-c8580af3.md`.
- Two mutation checks executed first-hand and reverted (file restored from
  backup, tree clean): flipping `LEG_TIERS[ALLOCATION]` IN→OUT fails 3 tests;
  dropping the fee from `price_with_outbound_fee` fails 4 tests.

## What worked
- Gates with CI argv: `ruff check .`/`ruff format --check .` clean; `mypy
  --strict packages/maistro-core/src` 927 files and CI's cross-package mypy
  1225 files clean; radon 124→124; promotion surface ok; contract markers OK;
  reachability 1627/75 unchanged; ratchet provenance 0 violations; direct
  effects 49 sites dispositioned; suite inventory ok (21 suites, core 21154 =
  recorded +59); merge markers + cross-package imports ok.
- Tests: `tests/protocols` 59 passed; `test_coin_ledger_conformance` 8 passed
  (sibling seam untouched); `tests/cross_product_parity` 45 and
  `tests/test_m1_golden_baselines.py` 9 passed on the merged tree.
- Module vs owner comments re-grounded: final tier (12:39Z, in = ANY inbound
  incl. customer→maistro) plus the later deposit-rail (12:42Z: Lightning free,
  BTC at-cost pass-through, USD mild spread) and fiat-processor (12:47Z)
  decisions — `LEG_TIERS` matches all three.

## What didn't
- Vulture (CI argv) still fails **by design** with exactly the 7 documented
  identities (`fee_for_leg`/`fee_schedule`/`settle_transfer` under
  core-public-api-surface; 4 protocol params under pydantic-declarative-field),
  all in the new module: "New Vulture debt is not authorized by the trusted
  base. Running --update in this branch cannot authorize it; land a reviewed
  grant first." Per prohibitions `quality/vulture-baseline.json` stays
  untouched — the two-merge grant round remains the blocker to green CI.
- No hosted CI run exists on this branch yet; integration-scope surfaces
  (docker-build, hive-conductor-e2e, wheel-imports) stay locally unproven.

## What might work next
- Land the vulture grant for the 7 identities (two-merge round: grant merge
  first, then this branch), after which every gate above goes green unchanged.
- When #2891's exchange lands, source its `quote.fee_rate`/fee leg from
  `ConductorFeeSchedule` (out tier) so the two seams share one rate source.
- Deposit-rail slices (#2888 Lightning, fiat processor port) implement the
  rails; the fee rules they must honor are already conformed here.

## Historical appendices (full texts preserved in git history at `09ad85d61e` / `8bb5b86db7`)
- **#2889 decomposition repair round 2** (`09ad85d61e`, develop): two-merge
  develop sync to `0d811a2355` (4 ahead / 0 behind, 0 quality-ledger drift);
  re-validated the 7-slice plan (`docs/planning/epic-2889-slices.{md,json}`)
  against reachable code (`protocols/coins.py:67` one-method CoinLedger,
  `runs/admission.py:85`, no `fleet_ops`/`quota_pacing`/`shadow_price` in
  `packages/*/src`); ruff/format/doc-links/coin+fitness tests green.
- **#2889 salvage round 1** (`f7f4497819`→`192eeb06be`): salvaged Slice 3
  zero-balance-gate placement outside the admission spine per ADR-120826-2711
  Decisions 2–3; fixed nonexistent `graph/admission.py`→`runs/admission.py`;
  fitness gate 5 passed.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with
  evidence-first file:line citations (`epic-2888-slices.{md,json}`).
- **L2886 round** (`0d811a2355`): run-scoped approval refusal guard in
  `governed_invocation.py` + ADR-121426-1c9d (Proposed) + 4 refusal tests.
