# ATTEMPT-RETRO — #2891 (L2891): salvage + mutation-gate repair round

## What I tried
- Found the worktree mid-merge (MERGE_HEAD `09ad85d61e`, one conflicted file `ATTEMPT-RETRO.md`) plus the prior attempt's unstaged WIP. Backed everything up first (`~/Git/wt/incoming-2891-20261214-173105/`), resolved the conflict (#2891 primary, #2889 round as appendix) → merge `2320d24bc9`; 6 ahead / 0 behind origin/develop; ledger drift vs develop exactly +5/−1 (no row loss).
- Salvaged the WIP as `03e721a569`: zero-burn window (`used == 0` → ratio 0.0 → `ShadowPriceQuote` raised `ValueError("routing_multiplier must be positive")`) now prices estimated; `assert_zero_balance_refuses` was vacuous (both branches asserted `available_sats == 0`) and now requires the named `ExchangeBalanceRefused`, with `SilentUnfundedExchange` proving it non-vacuous. Both regressions reproduced by reverting the fix locally.
- Mutation gate: read the CI annotation (`no pending mutant intersects the changed lines (1 changed)`), reproduced locally with CI's argv (3 full runs, ~1–5 min each). Root cause: the gate groups per changed executable line and fails closed on a line with no mutant; the kwarg-threading call line is names-only (no registered cosmic-ray operator mutates it — `mutation_operator_provider.py`'s documented "structurally un-passable" class). A first fix (guard + threading) still failed on that call line (group `--restrict-lines 132`).
- Design change → `cdc103678c`: `compute_effective_cost` back to its exact `origin/develop` body; the scorer — which already isolates the overage term as `raw_cost - OVER_QUOTA_FLOOR` in `_normalize_cost` — rescales that term by `shadow_multiplier` (`scorer.py:139`) and refuses a non-positive multiplier (`:137`, the quote's own stance). The cost call line is byte-identical to develop. `TestShadowMultiplier` (+10); quota-side direct tests re-homed through `score_candidate`.
- Inventory note `docs/testing/inventory-notes/api-credit-exchange-2891-salvage-2320d24bc9.md` (+12 for `packages/maistro-core/tests`).

## What worked
- Mutation gate, CI argv, on `cdc103678c`: **exit 0**, `scorer.py=report-only` (no baseline entry → report-only by policy), 58/61 viable mutants killed; the 3 survivors are equivalent in any realistic domain (`<=`→`<` since paid overage is strictly above the floor; `< INELIGIBLE_COST`→`is not`/`!=`, distinct only at a ≥$996/1k-token rate). Source byte-clean after the run.
- Tests proven to fail without the fix: 4 refusals `DID NOT RAISE`; 3 price-ordering tests fail with the rescale neutralized (×1.0); the gate's one real survivor (`Sub→Mod` on the overage term) is killed by `test_rescale_is_linear_in_the_whole_overage_however_large`.
- Battery at head: ruff check/format (8029 files) clean; mypy --strict 928 files clean (cold cache on changed modules); targeted pytest 484 passed / 31 skipped / 2 xfailed (quota, router, protocols, container refusal, fitness) + 63 (rsi harvest, bench routing); radon 124→124 (`score_candidate` B); suite inventory 21 OK (maistro-core 21142); ratchet-provenance, shipped-surface-truth, contract-markers, test-duplicates, merge-markers, doc-links, backlog, promotion-surface, reachability (75 dispositioned), wiring-reads, direct-effects: all OK.

## What didn't
- `exact-debt-ledger` stays red by construction: `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 1, "New Vulture debt is not authorized by the trusted base" (5 NEW identities + 1 prune; base `09ad85d61ee5`, candidate `cdc103678c`). The grant is read from the merge base; develop has none; not editable from a lane.
- Full `packages/maistro-core/tests` not re-run end-to-end this round (13 min at the prior head); mitigated by an import-graph check — only `tests/quota/test_shadow_price.py` references `shadow_multiplier`, and the two other files touching the seam are green.
- Hosted CI not re-run (no GitHub mutations); the mutation gate proof is the local CI-argv run above.

## What might work next
- Supervisor CI-repair round: append the 5 grant keys to `quality/ratchet-authorizations.json` (`vulture`: owner @BlakeMatthews-dev / issue #2891) in a PR touching only that file, merge, then re-sync this branch — the gate goes green with zero further edits.
- Owner (governance): `router/selector.py` consults the board but is not in `quality/mutation-critical-files.json`; adding it would put the price lookup under mutation scrutiny too.
- Downstream per the issue: Stronghold ports the conformance rules; #2888 Lightning node supplies `settle_report`; #2893 fee tiers feed `fee_rate`.

### Appendix
- Prior rounds' retros preserved in git history: `572b64d1ab` (#2891 verification round), `2320d24bc9` (#2889 decomposition repair round 2, develop side).
