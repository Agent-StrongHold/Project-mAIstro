# ATTEMPT-RETRO — L2893, issue #2893 (conductor transaction fee), salvage round at head `8aab8ea7dc`

## What I tried
- Salvage first, per protocol: backed the incoming uncommitted work up to
  `incoming-2893.patch` before anything else, then inspected it — it was
  meaningful, not cruft: the `fee_basis_sats or amount_sats` falsy-coercion
  fix in `MemoryConductorFeeLedger.settle_transfer` (an explicit
  `fee_basis_sats=0` previously priced the *composed* price — a fee on the
  fee), a new conformance rule
  `zero-cost-spend-keeps-explicit-zero-basis`, and a
  `ConductorFeeSchedule.__post_init__` guard refusing a nonzero `in_tier`
  (the contract's in legs debit zero whatever the schedule says).
- Proved the salvage meaningful before committing: ran the two fee suites
  (61 passed = 59 + 2 new rule parametrizations); executed the old coercion
  arithmetic first-hand — fee 52 vs the rule's expected 50, so the new rule
  demonstrably fails on the pre-fix code, not vacuous; the `__post_init__`
  guard raises on `in_tier=FeeTierRate(base_sats=1)`; grepped — no
  production constructor of `ConductorFeeSchedule` outside the module/tests.
  Committed as `998a814527`.
- Resolved the named previous block: merged `origin/develop` `09ad85d61e`
  (epic-2889 planning docs); single conflict in the shared `ATTEMPT-RETRO.md`
  (both sides were lane retros), resolved per the house pattern — this lane
  primary, other lanes' retros as historical appendices → `8aab8ea7dc`;
  `git diff --numstat origin/develop -- quality/` empty (0 ledger drift);
  branch now 0 behind develop.
- Full gate battery with CI's exact argv at the merged head (first-party —
  the job directory again has no `check-*.log` files, only
  dispatch-context/events/manifest/prompt/state), plus a suite-inventory
  delta: recorded `+59 → +61` in the lane note and appended the round's
  prose (`docs/testing/inventory-notes/conductor-transaction-fee-2893-c8580af3.md`).

## What worked
- Tests: `tests/protocols/` + `test_coin_ledger_conformance.py` → 69 passed
  on the merged tree; the two new parametrizations carry the salvage rule.
- Gates green: `ruff check .` / `ruff format --check .` (8026 files); CI's
  cross-package mypy argv → "Success: no issues found in 1225 source files";
  suite inventory ok (core 21156 = recorded +61); radon; promotion surface;
  ratchet provenance; contract markers; merge markers; cross-package
  imports; backlog consistency; doc links ("Every relative markdown link
  resolves"); reachability 1627 modules / 75 unreachable (unchanged); direct
  effects 49 sites dispositioned (2/33/10/4).
- Scope check: #2891's exchange seam (`protocols/exchange.py`) does not
  exist on this tree, so the retros' consensus item "source the quote fee
  from `ConductorFeeSchedule`" correctly remains future work — nothing to
  wire in this slice; the composed-price closure (`price_with_outbound_fee`
  + `fee_basis_sats`) is the current proof surface.

## What didn't
- Vulture (CI argv: `check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`) exits 1 with exactly the
  7 documented identities, all in `conductor_fee.py` — 3
  `core-public-api-surface` (`fee_for_leg` :249, `fee_schedule` :327,
  `settle_transfer` :338) + 4 `pydantic-declarative-field`
  (`from_principal_id` :343, `to_principal_id` :344, `fee_key` :345,
  `pass_through_reason` :349): "New Vulture debt is not authorized by the
  trusted base." Per prohibitions `quality/vulture-baseline.json` stays
  untouched — the two-merge grant round is the known blocker, unchanged.
- DevSkim is a hosted scanner (microsoft/DevSkim-Action → SARIF upload); it
  was `in_progress` at dispatch, not failed — nothing locally runnable for
  it. No hosted CI run exists on this branch; integration-scope surfaces
  (docker-build, hive-conductor-e2e, wheel-imports) stay locally unproven.

## What might work next
- Land the vulture grant for the 7 identities (two-merge round: grant merge
  first, then this branch) — the only red gate; everything else above is
  green with CI's argv.
- When #2891's exchange lands, source its `quote` fee leg from
  `ConductorFeeSchedule` (out tier) so the two seams share one rate source.
- Deposit-rail slices (#2888 Lightning, fiat processor port) implement the
  rails; the fee rules they must honor are already conformed here.

## Historical appendices (full texts preserved in git history at `09ad85d61e` / `8bb5b86db7`)
- **L2893 verification round** (`a088cbd46e`, head `ff6b30e79012`): full
  battery green at the then-merge head; two mutation checks (LEG_TIERS
  flip, price_with_outbound_fee fee-drop) executed and reverted; suite
  delta stayed +59; vulture identical 7 identities.
- **#2889 decomposition repair round 2** (`09ad85d61e`, develop): two-merge
  develop sync to `0d811a2355` (0 quality-ledger drift); re-validated the
  7-slice plan (`docs/planning/epic-2889-slices.{md,json}`) against
  reachable code; ruff/format/doc-links/coin+fitness tests green.
- **#2889 salvage round 1** (`f7f4497819`→`192eeb06be`): Slice 3
  zero-balance-gate placement outside the admission spine per
  ADR-120826-2711 Decisions 2–3; fitness gate 5 passed.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices
  (`epic-2888-slices.{md,json}`).
- **L2886 round** (`0d811a2355`): run-scoped approval refusal guard +
  ADR-121426-1c9d (Proposed) + 4 refusal tests.
