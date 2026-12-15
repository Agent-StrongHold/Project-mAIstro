# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1, salvage: develop-tip merge round)

## What I tried
- Inherited mid-merge state at HEAD `bf0e989f29`: `git merge 2d35c37280` (origin/develop tip, #2905/#2889 wallet-balance-model) in progress, sole conflict `ATTEMPT-RETRO.md`, all other files auto-staged. Backed the state up first (`worktree-status-before-salvage.txt`, `incoming-2888-{staged,unstaged,full}.patch` in the job dir), then resolved `ATTEMPT-RETRO.md` per house pattern: this attempt's retro primary; earlier retros preserved by pointer (full text in git history).
- Checked the merge's gate landscape before running anything: `quality/ac-state-notes/` byte-identical at `330ca84812` vs `2d35c37280` (`git diff --stat` empty), so the design_coverage floor fold is unchanged at the new base; develop tip touches no `docs/` corpus files, so the measured design_coverage arithmetic carries over unchanged.
- Confirmed slice-1 surfaces survived the merge: ADR-027 Accepted + Node-infra decision section, SPEC-018 Accepted, ADR-INDEX row — all still at HEAD, untouched by the merge (develop diff is wallet code + tests + quality rows only).

## What worked
- Salvage sequencing: backup → conflict resolution → checkpoint commit → validation, so the tree is commit-complete at each step.
- `git merge-base --is-ancestor 2d35c37280 HEAD` becomes true after the merge commit; `git diff --numstat origin/develop -- quality/` after the merge shows only the two rows develop itself shipped (`reachability-baseline.json`, `stale-baseline-inventory.json`) — no grant edits authored by this lane.

## What didn't
- The design_coverage gate remains in-branch unfixable, unchanged by this merge: floor folds max over notes at the base (now `2d35c37280`, same 59 notes → 46.1598), grants read at the base (`"ac-state": {}` at both `330ca84812` and `2d35c37280`), measured value stays 45.8899 (ADR-027 Accepted adds one zero-reachable-criterion taken decision; denominator 170→171; 46.1598×170/171). Proven from code at `scripts/check_ac_state_impl.py:1779` (`authorized_floors(base)`) and `scripts/ratchet_provenance.py:282` (`_base_rev` precedence) / `:253` (`_merge_base`).

## What might work next
- SUPERVISOR (two-merge rule, precedented by `6c739f054f`/#2145 and `e8793477ec`/#1853): land grant-only PR to develop `chore(quality): authorize design_coverage fall to measured 45.8899 (two-merge rule)` adding the first entry under "ac-state" in `quality/ratchet-authorizations.json`: `design_coverage@45.8899` (owner @BlakeMatthews-dev, issue #2888, reason: ADR-027 Deferred→Accepted per owner decision 2026-12-14 adds one zero-reachable-criterion taken decision; denominator 170→171; 46.1598×170/171=45.8899). Then re-evaluate this branch unchanged — gate passes with zero branch changes.
- Slice 2 (`lightning-seed-derivation-path`): add `lightning_node m/44'/9002'/0'` + `lightning_hot m/44'/9002'/1'` to `_PATHS`, `"9002'"` to `_SECP256K1_COIN_TYPES` in `packages/maistro-core/src/maistro/identity/_crypto.py:34,50`, with tests + inventory note.

---
Appendix — earlier retros on this file, full text in git history: #2888 slice-1 salvage-verification round (`bf0e989f29`), #2889 wallet-balance-model repair round 3 (`2d35c37280`), #2884 round-2 retro (`330ca84812`).
