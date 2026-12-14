# ATTEMPT-RETRO — L2893, issue #2893 (conductor transaction fee), head c8580af

## What I tried
- Read the issue's owner decisions from dispatch-context.json (body empty; the
  three tier-table comments of 2026-12-14 supersede each other — final: free in /
  mild up / larger out) and the sibling lane's merged-shape precedent (#2891
  branch `fcddf2bad4`: protocol seam + conformance suite + engine-side evidence,
  ADR-120826-2711 keeps money state downstream).
- New `packages/maistro-core/src/maistro/protocols/conductor_fee.py`: `FeeTier`/
  `FeeLeg`/`LEG_TIERS` (the nine-leg tier table), `ConductorFeeSchedule`
  (base+ppm per tier, validated, floor-rounded, `fee_basis_sats` so the composed
  outbound price settles to the provider's exact invoice), `advertisement()`
  (node-info payload), `price_with_outbound_fee` (quota board: cost + larger),
  `ConductorFeeLedger` protocol + `FeeExceedsAmount` (fee_key idempotency,
  request_id audit-only, pass-through at cost, system wallet first-class,
  single-user recycle, a-fee-never-a-hold). Re-exported via `protocols/__init__.py`.
- Tests: `tests/protocols/test_conductor_fee_schedule.py` (18; policy table,
  arithmetic, advertisement, composed price) and
  `tests/protocols/test_conductor_fee_conformance.py` (41; conforming reference
  adapter + 12 broken adapters each failing exactly its named rule).
- Inventory note `docs/testing/inventory-notes/conductor-transaction-fee-2893-c8580af3.md`
  (delta +59, recorded via `check-suite-inventory.py --update --note ...`).
- Full gate battery with CI's own argv (see What worked). Mutation check:
  flipped `LEG_TIERS[ALLOCATION]` → 3 tests failed → reverted.

## What worked
- `uv run ruff check .` / `ruff format --check .` clean; `mypy --strict packages/maistro-core/src`
  clean (927 files) after `uv sync --locked --extra dev --extra bootstrap` — the
  bare dev venv cannot resolve `maistro_bootstrap.cli`, which CI's `--all-extras`
  provides; not a code defect.
- radon 124→124 (0 new), promotion surface ok (protocols stay out of that
  closure), reachability 1627 modules / no new unreachable, contract markers OK,
  suite inventory passes with the +59 note.
- Targeted suites: `tests/protocols` 59 passed; `fitness + quota + router +
  agents/test_coin_ledger_conformance` 445 passed, 31 skipped, 2 xfailed.
- The `fee_basis_sats` parameter was the key correctness move: without it the
  composed outbound price would have re-fees the fee (42_050 → fee 2_152, net
  39_898 ≠ 40_000 cost); caught by my own schedule test before the seam landed.

## What didn't
- Vulture (CI argv) reports **7 new identities**, all in the new protocol module
  (`fee_for_leg`/`fee_schedule`/`settle_transfer` under core-public-api-surface;
  4 protocol params under pydantic-declarative-field because the module declares
  a StrEnum) — the gate fails by design until a grant lands. Per prohibitions I
  did not touch `quality/vulture-baseline.json`; documented in the inventory
  note (I did prune a redundant 8th, `tier_for_leg`, before banking).
- Two of my first-draft conformance rules were vacuous or over-strict (an
  "impossible transfer" of 100 sats that actually paid; a broken-adapter test
  asserting neighbors-pass, which the house idiom doesn't require). Fixed by
  reading failures, not by weakening anything.

## What might work next
- Land the vulture grant for the 7 identities (two-merge round), then the gate
  goes green unchanged.
- When #2891's exchange merges, source its `quote.fee_rate`/fee leg from
  `ConductorFeeSchedule` (out tier) so the two seams share one rate source.
- Deposit-rail slices (#2888 Lightning, fiat processor port) implement the rails;
  the fee rules they must honor are already conformed here.
