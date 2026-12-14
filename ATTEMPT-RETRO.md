# ATTEMPT-RETRO — #2891 (L2891, implement)

## What I tried
- Read dispatch-context (issue body + 36 comments: fee-tier owner decisions), ADR-120826-2711, ADR-027, fitness gates, coin-ledger seam + its conformance precedent.
- Prior attempts all died pre-work (429 provider quota); worktree was clean at c8580af36f — implemented from scratch.
- New: `quota/shadow_price.py` (board burn ratio → sats quote + registry), `protocols/exchange.py` (CreditExchange seam, declaration-only per ADR-2711), container `credit_exchange` + `_require_exchange_balance` guard at the chat admission door; router scarcity/scorer/selector consume the quote multiplier.
- Tests: 18 shadow-price, 13 exchange conformance (broken adapters prove each rule), 4 container refusal (real store, no Run minted). Inventory note `api-credit-exchange-2891-c8580af3.md` (+35).
- Gates run with CI argv: ruff, format, mypy --strict (928 files), radon, vulture baseline, suite inventory, contract markers; targeted pytest (fitness 101, quota/router/protocols 367, container/runs/agents 1856). Committed fcddf2bad4.

## What worked
- ADR-2711 reconciliation: money stays out of repo; engine ships price evidence + seam + admission refusal. Fitness gates stayed green (101 passed) — no commercial import in the spine.
- Coin-ledger conformance posture (rules in tests, broken adapters for non-vacuity) satisfied the "no src-driven dead code" vulture economy for the contract itself.
- Extracting the guard into `_require_exchange_balance` restored radon to 124→124, 0 new/0 stale.
- `uv sync --locked --all-extras` (CI's sync) fixed a misleading mypy import error.

## What didn't
- vulture gate: 3 NEW identities (`protocols/exchange.py` methods `exchange_credits`/`credit_earnings`/`settle_report` — no in-repo caller by design) and 1 FIXED identity to prune (`sqlite_invocation_quota.py::balance`, now referenced by the guard). Per lane prohibition the ledger was NOT edited → quality-vulture will fail until the standard grant-then-change round. Quote: "New Vulture debt is not authorized by the trusted base."
- First container test run: unauthenticated turns resolve to principal `'anonymous'`, so the guard refused them — resolved as intended fail-closed behavior (ADR-072726-0d6b posture), test updated to pin it.
- Conformance ratio helper bug (elapsed 0.5 ⇒ ratio = 2×used/cap) and a helper using its own empty board — both caught by my own tests before finalizing.

## What might work next
- CI-repair/grant round: append the 3 new vulture identities to `quality/vulture-baseline.json` and prune the `sqlite_invocation_quota.py::unused method 'balance'` row (multiset — keep duplicates), keyed per `scripts/check-vulture-baseline.py` output.
- Merge origin/develop (2 commits ahead: 48ec425421, 5fe850ae09; fast-forwardable, no overlap with my files expected) before integration.
- Downstream: Stronghold adapter ports the conformance rules; #2888 Lightning node supplies the settle leg of `settle_report`.
