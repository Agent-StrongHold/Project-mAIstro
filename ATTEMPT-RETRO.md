# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1, salvage verification)

## What I tried
- Verified slice 1 implementation commit `cde2e93b6b`: ADR-027 Deferred→Accepted with dated history entry citing owner decision 2026-12-14 (#2882), "Node-infra decision (2026-12-14)" section recording 5 delegated decisions with reasons cross-checked against ADR-021/023/025/074, SPEC-018 Proposed→Accepted, ADR-INDEX row updated.
- Ran 13/14 CI-exact gates locally at HEAD `bbb97737cc`: ruff check/format, check-adr-index, check-citation-status-provenance, check-adr-status-language, check-doc-links, check-backlog-consistency, check-reachability, check-vulture-baseline (1195→1195), check-stale-baselines (3 artifacts), capture-baseline-provenance --mode verify (3 artifacts), check-ratchet-provenance (60 consumers) — all exit 0.
- Reproduced design_coverage gate failure: folded floor from 59 base notes at `330ca84812cf` = 46.1598; measured value with ADR-027 Accepted = 45.8899 (denominator 170→171, 46.1598×170/171).
- Code-verified in-branch unfixability: `scripts/check_ac_state_impl.py:1775-1810` folds max over BASE notes for floor; `authorized_floors(bound.base_sha)` reads `quality/ratchet-authorizations.json` at base — candidate note (--bank) or candidate grant cannot move regression floor (`check_ac_state_impl.py:2500-2526`).
- Confirmed slice 1 ACs: AC-1 (ADR-027 Accepted, ADR-INDEX green), AC-2 (5 decisions with reasons & deconfliction), AC-3 (docs-only, 3 files changed, zero product code).

## What worked
- 13/14 gates green at this head with CI's exact argv. Vulture ledger stable (1195→1195). No inventory delta (docs-only).
- Failure reproduction matches CI run 49473182186 (job 152298341171) verbatim; dependent job cascades from same root cause.
- ADR-027 front matter canonical (status+history first, then ADR-INDEX mirror) → `check-adr-index` green on first run.
- 9002 coin type verified unclaimed (9000 identity, 9001 local CA per SPEC-070626-5341).

## What didn't
- The design_coverage gate cannot pass in-branch — proven from code: floor folds max over 59 base notes at `330ca84812cf`, grants read at base, branch's only legitimate moves (banking, proving criteria) are respectively invisible to base fold or out of slice-1 scope (AC-3: "No product code changes; ratchet gates untouched").

## What might work next
- SUPERVISOR (two-merge rule, precedented by `6c739f054f`/#2145 and `e8793477ec`/#1853): land grant-only PR to develop `chore(quality): authorize design_coverage fall to measured 45.8899 (two-merge rule)` adding first entry under "ac-state" in `quality/ratchet-authorizations.json`: `design_coverage@45.8899` (owner @BlakeMatthews-dev, issue #2888, reason: ADR-027 Deferred→Accepted per owner decision 2026-12-14 adds one zero-reachable-criterion taken decision; denominator 170→171; 46.1598×170/171=45.8899). Then re-evaluate this branch unchanged — gate passes with zero branch changes.
- Slice 2 (`lightning-seed-derivation-path`): add `lightning_node m/44'/9002'/0'` + `lightning_hot m/44'/9002'/1'` to `_PATHS`, `"9002'"` to `_SECP256K1_COIN_TYPES` in `packages/maistro-core/src/maistro/identity/_crypto.py:34,50`, with tests + inventory note.
