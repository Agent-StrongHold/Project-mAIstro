---
inventory-delta:
  packages/maistro-core/tests: +12
---

# api-credit-exchange-2891-salvage-2320d24bc9

Lane L2891, issue #2891, salvage round after the develop-sync merge
`2320d24bc9` (origin/develop `09ad85d61e`). Builds on the feature commit
`fcddf2bad4` and its note `api-credit-exchange-2891-c8580af3.md` (+35); this
note records only this round's additions. Two CI gates were red at the
starting head `572b64d1ab`: `Mutation gate (changed critical lines)` and
`exact-debt-ledger`. The mutation gate is the one this round's code change
addresses (see `ATTEMPT-RETRO.md` for the vulture ledger's residual).

## What landed (12 new tests, no removals)

**Design change (reconciliation with `api-credit-exchange-2891-c8580af3.md`).**
That note records "`router/scarcity.py` scales the paygo rate by the quote's
multiplier; `router/scorer.py` threads it". This round moves the
substitution into the scorer: `compute_effective_cost` is back to its exact
`origin/develop` body (the static-rate function), and `score_candidate` —
which already isolates the overage term as `raw_cost - OVER_QUOTA_FLOOR` in
`_normalize_cost` — rescales exactly that term by `shadow_multiplier`, with
the over-quota-without-paygo filter untouched. The scorer's cost call line is
byte-identical to develop. Why: the mutation gate groups per changed
executable line and fails closed on a line with no mutant
(`scripts/mutation_select_tests.py` → `--restrict-lines`), and a
kwarg-threading call line (`compute_effective_cost(usage_pct, provider_cfg,
shadow_multiplier=…)`) is names-only — no registered cosmic-ray operator
mutates it, so the gate was structurally un-passable for that line (the
`maistro/mutation_operator_provider.py` docstring names this failure class).
Every changed executable line in the scorer now carries real operators.

**`tests/router/test_scorer.py` (+10) — `TestShadowMultiplier`.** The scorer's
`shadow_multiplier` parameter (#2891) had no test in its own mirror scope:
`scripts/mutation_targets.resolve_tests` selects
`tests/router/test_scorer.py` for `router/scorer.py`, so nothing in the
gate's scope selected or killed the scorer's changed lines. The new class
pins, through `score_candidate`: underburn (0.5) ranks cheaper than static
and overburn (2.0) dearer, both above `OVER_QUOTA_FLOOR`; `None` equals the
pre-#2891 behaviour exactly (`floor + 0.015`); a non-positive multiplier
(0.0, −0.0, −1.0, −1e-9; 4 parametrized cases) is refused with `ValueError`
— the stance `ShadowPriceQuote.__post_init__` already takes for the same
value; the smallest positive value passes the guard; in-budget cost is
untouched (the multiplier scales the overage term only); an over-quota
provider without paygo stays filtered whatever the board says; and the
rescale is linear in the whole overage however large (the gate's one
non-equivalent survivor, `Sub→Mod` on the overage term, was live because
realistic rates keep the overage below the floor where `%` and `-` coincide
— that test kills it). Proofs run locally: without the rescale the three
price-ordering tests fail; without the guard the four refusal tests fail
(`DID NOT RAISE`).

**`tests/quota/test_shadow_price.py` (+1, 2 rewritten in place) —
`test_zero_burn_window_is_estimated_not_zero_multiplier`.** Salvaged from the
prior attempt's uncommitted work. A valid window with `used == 0` ratios to
`0.0`; before the fix `shadow_price_quote` multiplied by it and
`ShadowPriceQuote.__post_init__` raised `ValueError("routing_multiplier must
be positive")` — reproduced by reverting the one-line fix locally. The quote
now falls back to the estimated base-plus-fee price (`burn_ratio=None`,
`estimated=True`, `routing_multiplier=None`). `TestRoutingConsumesTheRealPrice`'s two
direct `compute_effective_cost(..., shadow_multiplier=…)` tests now score
through `score_candidate` (the seam that applies the price); counts
unchanged.

**`tests/protocols/test_exchange_conformance.py` (+1) —
`test_silent_unfunded_exchange_fails_zero_balance_refuses`.** Salvaged from
the prior attempt's uncommitted work. `assert_zero_balance_refuses` accepted
"neither refused nor charged" as a pass — both of its branches asserted the
same `available_sats == 0`. An adapter that grants provider credits and
charges nothing (`SilentUnfundedExchange`) therefore conformed to
`zero-balance-refuses`. The rule now requires the `ExchangeBalanceRefused`
the protocol module already names, and the new broken adapter proves the
strengthened rule non-vacuous.

## Validation at this head

- `uv run pytest packages/maistro-core/tests/protocols/test_exchange_conformance.py
  packages/maistro-core/tests/quota/test_shadow_price.py
  packages/maistro-core/tests/test_container_exchange_refusal.py
  packages/maistro-core/tests/router packages/maistro-core/tests/quota
  packages/maistro-core/tests/protocols packages/maistro-core/tests/fitness -q`
  → 483 passed, 31 skipped, 2 xfailed.
- `uv run ruff check` / `uv run ruff format --check` on the five touched
  Python files: clean. `uv run mypy --strict packages/maistro-core/src`:
  928 files, no issues (cold cache on the two changed modules).
- Mutation gate reproduction with CI's argv: see `ATTEMPT-RETRO.md`.
