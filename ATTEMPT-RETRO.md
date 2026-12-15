# ATTEMPT-RETRO — #2891 (L2891): CI-repair round 2 — develop sync (#2905) + stale-baseline re-derivation; vulture authorization still terminal

## What I tried
- Resolved the preserved develop-sync conflict: in-progress merge of `origin/develop` `2d35c37280` (#2905 wallet-balance-model). One conflicted `ATTEMPT-RETRO.md` → this lane primary + the #2889 round-3 retro as appendix (same pattern as `78ecf4ce04`); `quality/reachability-baseline.json` + `quality/stale-baseline-inventory.json` were NOT hand-merged — `capture-baseline-provenance.py --mode capture` re-derived both from the real walk on the merged tree: `_generated_from` 1630/1629 → **1631 production modules** (branch's `protocols/exchange.py` + `quota/shadow_price.py`, develop's `types/wallet.py`), unreachable multiset unchanged, inventory sha256 recomputed, frontier unchanged (`78980f73d2`).
- Driver's pre-run checks diagnosed the 3 pytest collection errors (`test_container_node_composition.py`, `test_node_composition.py`, `test_production_registration_universe.py`) as JSON parse failures caused by the conflict markers in the two baseline JSONs — the resolution above is the fix; re-collect to confirm.
- Ran the vulture gate with CI's exact argv against the merged tree; checked `quality/ratchet-authorizations.json` **on develop** for a `vulture` grant covering this branch's 5 banked identities (the retro consensus's precondition).

## What worked
- Full (never `--only`) capture kept all 3 inventory rows and moved exactly one digest — the failure mode the prior retro warned about was avoided; `git diff` on `quality/` shows only the two intended files.
- Vulture gate reading: `scripts/check-vulture-baseline.py::_enforce_trusted` reads the trusted ledger AND `load_authorizations` **from `merge-base(origin/develop, HEAD)`** (`scripts/ratchet_provenance.py::load_authorizations` docstring: "a new grant does not take effect in the change that introduces it"). Develop's grant file has a `vulture` key but none of the 5 branch keys (`protocols/exchange.py::exchange_credits`/`credit_earnings`/`settle_report`, `quota/shadow_price.py::burn_ratio`/`quoted_at_ts`) — so the gate outcome after this merge is decided purely by whether develop gained the grant (it has not, as of `2d35c37280`).

## What didn't
- `exact-debt-ledger` vulture step remains structurally red from this lane: the 5 identities are retained reviewed debt (issue-required protocol seam per ADR-120826-2711 + tested quote provenance), correctly banked in the candidate ledger, but unauthorized at the merge base. No develop-side vulture grant exists; a grant committed in this branch cannot authorize this branch's own debt (two-merge rule). Supervisor must append the 5 keys to `quality/ratchet-authorizations.json` under `vulture` on develop, then re-sync this branch.

## What might work next
- Supervisor CI-repair round (unchanged consensus): land the 5-key vulture grant on develop (owner @BlakeMatthews-dev / issue #2891), then re-sync this branch — gate goes green with zero further edits here.
- Optionally: `router/selector.py` mutation-critical listing (governance), and downstream per the issue (#2888 `settle_report`, #2893 `fee_rate`, Stronghold conformance port).

## Historical appendices
- This lane's prior rounds: `572b64d1ab` (#2891 verification), `2320d24bc9`/`018548c719` (#2891 salvage + mutation-gate repair), `78ecf4ce04` (develop-sync round 1, #2884 appendix), `6a6cef6040` (reachability re-derivation round).
- Appendix — earlier retros on this file, full text in git history: slice-1 implement round (`715ed8eacd`) and the L2884 round-2 retro (on `origin/develop` `330ca84812`).

---

## Appendix — ATTEMPT-RETRO — #2889 wallet-balance-model repair round 3 (auto-2889-2889-wallet-balance-model-1 @ c41c0564ea → 28fbc3e8bd)

### What I tried
- Snapshot: one item — the lane's branch at `c41c0564ea` (slice 1 + the replay fix), mid-merge with `origin/develop` `330ca84812` (#2898 stale-baseline gate), one conflicted file. Resolved `ATTEMPT-RETRO.md` (this lane primary, L2884 appendix), committed the merge `21ff9fc51a`; `git diff --numstat origin/develop -- quality/` = 0 rows, vulture baseline byte-identical.
- Did not trust the earlier "ruff ✓ / gates ✓" retro: it was written at `715ed8eacd`; the fix commit `c41c0564ea` was never validated. Re-ran every gate with the argv grepped from `quality.yml` / `vulture-ratchet.yml` / `ci.yml`, `RATCHET_BASE_REV=origin/develop`.
- Three real failures, all introduced by `c41c0564ea` or by landing a new production module under the just-merged #2884 gate (fixed in `28fbc3e8bd`): `ruff check .` I001 in `tests/agents/_coin_ledger.py`; `ruff format --check .` on `test_wallet_balance.py:570`; `capture-baseline-provenance.py --mode verify` FAIL `_generated_from is '1628 production modules', walk says '1629'`; `check-suite-inventory.py` DRIFT `expected 21126, collected 21128`.
- Reachability baseline re-derived with `capture-baseline-provenance.py --mode capture` (never by hand). A `--only quality/reachability-baseline.json` capture DROPS the other two inventory rows — caught by row-count diff against `origin/develop`, not taken; the full capture keeps 3 rows and moves one digest.
- Inventory note `2889-wallet-balance-model.md` +31 → +33 (+27 → +29): the fix commit added the overflow-refusal and replay-recovery tests without a note.
- Environment parity mattered: `uv sync --locked --extra dev` leaves `maistro_bootstrap` unimportable (mypy `import-not-found` is environmental) and ships no `pyright`/`xenon`; CI's `--all-extras` + `uv pip install pyright xenon` made the gates real.

### What worked
- Merge resolution + ledger check: `git merge-base --is-ancestor origin/develop HEAD` true; quality/ numstat vs develop after repair = exactly `1 1 reachability-baseline.json`, `1 1 stale-baseline-inventory.json`.
- Green with CI argv at `28fbc3e8bd`: ruff check/format (8033 files); vulture 1195→1195 exit 0; ratchet-provenance (60 consumers) + shipped-surface-truth exit 0; reachability 1629/75 (unreachable multiset identical to develop); stale-baselines ok 3; capture `--mode verify` ok 3; promotion-surface ok; suite-inventory 21128 ok; radon 124→124; xenon 124 blocks = baseline, 0 module/average; mypy --strict 927 files clean; pyright 22 ≤ baseline 23, 0 in slice files; interrogate 60.9% ≥ 46; diff-coverage ok (`types/wallet.py` 47/47, `protocols/coins.py` 29/29 lines, 0 partial branches); doc-links, test-duplicates, backlog, branch-independence, workflow-inventory, model-egress/direct-effects, merge-markers all exit 0.
- Behavioral acceptance through the public `maistro.protocols` path: `PrincipalBalance` fields exactly the 5 named; allocate carves 5000 of 10000 and debits the parent exactly, cap derives; transfer replay returns the original receipt and moves once; view attenuation, foreign cap and unknown principal each refuse with the documented exception. Suites: slice + fitness 46 passed; `packages/maistro-core/tests` 19687 passed / 1432 skipped / 9 xfailed (19 min); root `tests/` 7377 passed (16 min, includes #2884's production-tree verify test, which the re-capture fixed).

### What didn't
- `capture-baseline-provenance.py --mode capture --only quality/reachability-baseline.json` → `git diff --stat`: `quality/stale-baseline-inventory.json | 22 +--------------------` (the model-egress and golden-manifest rows vanished). Re-ran the full capture; the inventory then differed from develop by one sha256 only.
- Before the all-extras sync: `uv run mypy --strict packages/maistro-core/src` → `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"`; `uv run pyright` → `Failed to spawn: pyright`; xenon likewise. Not code defects — the local venv lacked what CI installs.
- Not run: `check-ac-state.py --run-tests --ratchet` and the PostgreSQL/MinIO coverage producers (need services); the diff-coverage figure above rests on the maistro-core producer alone, which exercises every touched src file.

### What might work next
- Slice 2 (`subagent-wallet-spawn`): hand the spawned agent `PrincipalWallet(ledger, child_id)`; keep `maistro.types` a leaf (promotion closure) and add any AgentSpec field without importing from `protocols/*` inside `types/*`.
- Any slice that adds a production module must end with `capture-baseline-provenance.py --mode capture` (full, not `--only`) and a row-count diff of `quality/stale-baseline-inventory.json` against the base — the #2884 verify step fails otherwise.
- Record the inventory-note delta in the same commit as any test change; `c41c0564ea`-style follow-ups are exactly where the +2 slipped.
