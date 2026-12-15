# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1, salvage: develop-tip merge round)

## What I tried
- Inherited mid-merge state at HEAD `bf0e989f29`: `git merge 2d35c37280` (origin/develop tip, #2905/#2889 wallet-balance-model) in progress, sole conflict `ATTEMPT-RETRO.md`, all other files auto-staged. Backed the state up first (`worktree-status-before-salvage.txt`, `incoming-2888-{staged,unstaged,full}.patch` in the job dir), resolved `ATTEMPT-RETRO.md` per house pattern (this attempt's retro primary; earlier retros preserved by pointer to git history), committed the merge `66ca461bcd` — `git merge-base --is-ancestor 2d35c37280 HEAD` now true, tree clean.
- Checked the merge's gate landscape before running anything: `quality/ac-state-notes/` byte-identical at `330ca84812` vs `2d35c37280`; ac-marked test count identical (4) pre-merge / develop tip / merged — so the design_coverage arithmetic carries over unchanged.
- Ran the CI-exact validation battery on the merged head (job dir had no `check-*.log` from the driver — `manifest.checks: []` — so the whole battery was run here): ruff check + format --check (8033 files), check-adr-index, check-citation-status-provenance, check-adr-status-language, check-doc-links, check-backlog-consistency, check-ratchet-provenance, check-shipped-surface-truth --require-clean, check-vulture-baseline (CI argv, `RATCHET_BASE_REV=origin/develop`, 1195→1195, base `2d35c37280`), check-reachability (1629 modules / 75 unreachable — matches develop), check-stale-baselines (3 artifacts), capture-baseline-provenance --mode verify (3 artifacts), check-suite-inventory (21 suites) — **all exit 0**.
- Targeted pytest on the merged code: `test_wallet_balance.py` + `test_coin_ledger_conformance.py` — 41 passed.
- Re-verified slice-1 ACs at the merged head: ADR-027 Accepted front matter + dated history entry + ADR-INDEX row 45 (ADR-027/SPEC-018/ADR-INDEX diff vs `bf0e989f29` empty — merge untouched them); "Node-infra decision (2026-12-14)" (`docs/adr/ADR-027-lightning-federation.md:95`) with all 5 delegated decisions, reasons, and deconfliction against ADR-021/023/025/074; SPEC-018 Accepted; branch delta vs develop tip is exactly 4 docs files (`ATTEMPT-RETRO.md`, ADR-027, ADR-INDEX, SPEC-018); `git diff --numstat origin/develop -- quality/` empty (quality ledgers byte-identical to develop — zero grant edits authored by this lane).

## What worked
- Salvage sequencing: backup → conflict resolution → checkpoint merge commit → validation → retro update — the tree was commit-complete at every step.
- The wallet slice's `quality/reachability-baseline.json` + `stale-baseline-inventory.json` rows arrive as develop's own content; suite-inventory (21 suites) and reachability (1629/75) are green with them.
- `check-ac-state.py --show-bounds` directly proves the new base fold: 59 notes at `2d35c37280b8`, `design_coverage floor 46.1598`.

## What didn't
- The design_coverage gate remains in-branch unfixable, unchanged by this merge: floor folds max over notes at the base (now `2d35c37280`, same 59 notes → 46.1598), grants read at the base (`"ac-state": {}` at both `330ca84812` and `2d35c37280`), measured value carries over at 45.8899 (corpus and ac-test set identical to `bf0e989f29` where three prior rounds measured it; ADR-027 Accepted adds one zero-reachable-criterion taken decision; denominator 170→171; 46.1598×170/171). Proven from code at `scripts/check_ac_state_impl.py:1779` (`authorized_floors(base)`), `scripts/ratchet_provenance.py:282,253`, and `scripts/check_ac_state_impl.py:877` (mean over taken decisions).
- First vulture invocation failed spuriously: passing the argv through an unquoted shell variable kept literal quotes in `--exclude`, so third_party files were scanned. Re-run with direct argv → exit 0. Invocation artifact, not a regression.

## What might work next
- SUPERVISOR (two-merge rule, precedented by `6c739f054f`/#2145 and `e8793477ec`/#1853): land grant-only PR to develop `chore(quality): authorize design_coverage fall to measured 45.8899 (two-merge rule)` adding the first entry under "ac-state" in `quality/ratchet-authorizations.json`: `design_coverage@45.8899` (owner @BlakeMatthews-dev, issue #2888, reason: ADR-027 Deferred→Accepted per owner decision 2026-12-14 adds one zero-reachable-criterion taken decision; denominator 170→171; 46.1598×170/171=45.8899). Then re-evaluate this branch unchanged — gate passes with zero branch changes.
- Slice 2 (`lightning-seed-derivation-path`): add `lightning_node m/44'/9002'/0'` + `lightning_hot m/44'/9002'/1'` to `_PATHS`, `"9002'"` to `_SECP256K1_COIN_TYPES` in `packages/maistro-core/src/maistro/identity/_crypto.py:34,50`, with tests + inventory note.

---
Appendix — earlier retros on this file, full text in git history: #2888 slice-1 salvage-verification round (`bf0e989f29`), #2889 wallet-balance-model repair round 3 (`2d35c37280`), #2884 round-2 retro (`330ca84812`).

Appendix addition (this merge): L2885 stacked dependent-Run decisions retro (develop `b186f8b8`, #2901) — full text in git history at that commit.
- L2893 conductor transaction fee, CI-repair round 4 (develop `91c7118ae9`, #2903): develop sync `b186f8b8f5` + vulture gate fixed in-tree; full text in git history at that commit.
