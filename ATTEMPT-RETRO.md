# ATTEMPT-RETRO — #2891 (L2891): develop-sync resolution + verification round (implement)

## What I tried
- Resolved the preserved develop-sync conflict first: merge of `origin/develop` `5fe850ae09` was mid-flight with one conflicted file (`ATTEMPT-RETRO.md`); resolved primary-lane + labeled appendix per the house precedent → `19f6e87c99`. `git diff --numstat origin/develop -- quality/` = empty (no candidate ledger drift).
- Re-verified the #2891 implementation (`fcddf2bad4`: `quota/shadow_price.py`, `protocols/exchange.py` declaration-only seam per ADR-120826-2711, container `_require_exchange_balance` admission guard, router scarcity/scorer/selector shadow-multiplier consumption) against the issue body + 39 comments. Owner fee-tier decisions (price = provider cost + larger outbound tier, visible pre-commit) are encoded in the `quote-before-commit` rule and `test_fee_rides_on_top_and_is_visible_separately`.
- Ran the full gate battery with CI's exact argv (grep'd the workflows): ruff ✓, format ✓ (8021 files), mypy --strict maistro-core ✓ (928 files), repo-wide mypy ✓ (1226 files), radon 124→124 ✓, suite inventory 21 suites ✓, contract markers ✓, test duplicates ✓, doc-links ✓, backlog ✓, merge-markers ✓, layout ✓, promotion surface ✓, reachability 75-unreachable all dispositioned ✓, wiring-reads ✓, direct-effects ✓.
- Targeted pytest post-merge: exchange 35 ✓ (18 shadow-price, 13 conformance incl. 4 broken-adapter non-vacuity, 4 container refusal w/ run-store count 0); quota/router/protocols 367 ✓; container admission 94 ✓; fitness 101 ✓; parity v2 + golden baselines (develop side) 45 ✓; full `packages/maistro-core/tests` 19674 passed / 1443 skipped / 9 xfailed in 13:16 ✓.
- vulture gate (CI argv) — actual output, 5 NEW not 3 as the prior retro guessed: 3 `protocols/exchange.py` methods (`exchange_credits`/`credit_earnings`/`settle_report`, declaration-only port) + 2 `shadow_price.py` dataclass fields (`burn_ratio`/`quoted_at_ts`, downstream-read evidence); 1 FIXED (`sqlite_invocation_quota.py::balance`) to prune. Executed the lane brief's CI-repair instruction via the script's own `--update` → verified diff exactly +5/−1 → `68728836b2`.

## What worked
- The two-merge dance is now correctly staged: candidate bookkeeping is clean (banked + pruned), and the gate's sole residual is "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." — the documented posture, not a code defect. Grant keys: `protocols/exchange.py::unused method 'exchange_credits'|'credit_earnings'|'settle_report'`, `quota/shadow_price.py::unused variable 'burn_ratio'|'quoted_at_ts'` (owner @BlakeMatthews-dev, issue #2891).
- Full maistro-core suite in one process after the merge caught nothing — the develop sync (docs/planning + parity v2 tests) and the exchange feature are independently green and co-green.
- The gate output was the source of truth for the ledger amendment (it surfaced 2 dataclass identities the prior retro's 3-identity list missed); banking via `--update` guaranteed canonical formatting and multiset correctness.

## What didn't
- The vulture gate cannot go green on this branch by construction: `load_authorizations` reads `quality/ratchet-authorizations.json` at the merge base, and develop has no grant for the 5 keys. Local exit 1 remains until the develop-side grant lands and this branch re-syncs; CI will show the same single finding in the meantime.
- Prior rounds' unresolved item "hosted CI re-run" stays unproven here (no GitHub mutations from lanes): integration-scope surfaces (docker-build, hive-conductor-e2e, wheel-imports) remain locally unverified.

## What might work next
- Supervisor CI-repair round: append the 5 grant keys above to `quality/ratchet-authorizations.json` (`vulture` map: owner/issue/reason) in a PR that touches ONLY that file (its own scan is unchanged, so it passes), then merge this branch — the gate goes green with zero further edits.
- Downstream per the issue: Stronghold ports the conformance rules; #2888 Lightning node supplies the `settle_report` leg; #2893 fee tiers feed `fee_rate`.

### Appendix — #2888 decomposition lane round (develop side, `5fe850ae09`)
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order) + `epic-2888-slices.json` (`{slug,title,p}` schema), evidence-first (ADR-021/023/025/027, SPEC-018, `_crypto.py` `_PATHS:50-58`); validated JSON schema, doc-links (0 broken/4017 files), ruff. Slice 5 must not grow CoinLedger balances (stays #2889). No product code/ledgers/gates touched.

### Appendix — #2889 decomposition repair round 2 (develop side, `09ad85d61e`/origin/develop)


## What I tried
- Develop sync (the named previous block): found the worktree mid-merge with a stale MERGE_HEAD (`5fe850ae09`, one commit behind `origin/develop` `0d811a2355`) and a conflicted `ATTEMPT-RETRO.md`. Resolved per house pattern (this lane primary, other lanes' retros as appendices) and committed `683040f48a`; then `git merge origin/develop` brought `0d811a2355` (L2886 approval guard + ADR-121426-1c9d), same single-file conflict, resolved and committed `8bb5b86db7`. Branch now 4 ahead / 0 behind origin/develop; `git diff --numstat origin/develop -- quality/` = 0 rows (no ledger drift); worktree clean.
- Focused re-validation of the deliverables at the merged head: JSON+MD contract assertion (7 slices, exact `{slug,title,p}`, P0–P3, kebab slugs, slugs match md headings); `uv run ruff check .` pass; `uv run ruff format --check .` 8022 files formatted; `uv run python scripts/check-doc-links.py` 4026 files / 0 broken; `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -x -q` → 13 passed.
- Claim re-verification against reachable production code: `protocols/coins.py:67` CoinLedger still exactly one method (`charge_usage`), matching the issue's premise; `runs/admission.py:85 admit_direct_work` + `runs/chat_admission.py` exist, no `graph/admission.py`; no `quota_pacing`/`shadow_price`/`fleet_ops` in packages/*/src (Slice 6 "new in this epic" annotation holds); all 7 cited ADRs exist — note the issue body's "ADR-004 (CoinLedger)" is actually `ADR-004-agent-spec.md`; the doc correctly cites `ADR-100826-c0e1-coin-ledger-billing-identity.md` (confirmed by the `coins.py:74` docstring); all 5 cited src paths exist; issue-body AC-1..AC-4 match the doc's acceptance criteria verbatim.

## What worked
- Two-merge resolution preserved every lane's retro (full texts in git history at `683040f48a`/`8bb5b86db7`) while fully syncing develop; zero quality-ledger drift.
- The develop sync introduced nothing that contradicts the slice plan: governed_invocation guard, golden-baseline v2, and parity oracle landings touch none of the 11 paths/ADRs the plan references — re-verified, not assumed.

## What didn't
- The driver's promised `check-*.log` files are absent from the job directory (only dispatch-context.json / events.jsonl / manifest.json / state.json) — deterministic checks were re-run locally instead, all green.
- "Container scan + SBOM + cosign" CI gate was still `in_progress` at dispatch: an infra gate a docs-only lane cannot affect, and not a failure.

## What might work next
- Supervisor validates `docs/planning/epic-2889-slices.json` (7 items) and seeds the slices into the backlog; implementation lanes start with `wallet-balance-model` (P0).
- Slice 6 implementer decides where the shadow-price board lives (no `fleet_ops` package exists in-repo yet); Slice 3 implementer keeps the gate outside the spine per ADR-120826-2711 and adds a negative fitness assertion if it ever drifts.

## Historical appendices (full text preserved in git history at `683040f48a` / `8bb5b86db7`)
- **#2889 salvage round 1** (`f7f4497819`→`192eeb06be`): salvaged Slice 3 zero-balance-gate placement outside the admission spine per ADR-120826-2711 Decisions 2–3; fixed nonexistent `graph/admission.py`→`runs/admission.py`; marked `fleet_ops/quota_pacing.py` new-in-epic; fitness gate 5 passed.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with evidence-first file:line citations (`epic-2888-slices.{md,json}`).
- **L2886 round** (`0d811a2355`): run-scoped approval refusal guard in `governed_invocation.py` + ADR-121426-1c9d (Proposed) + 4 refusal tests.
