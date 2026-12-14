# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1)

## What I tried
- Job dir had **no `check-*.log` files** (manifest `checks: []`); treated this as an implement attempt per manifest `phase: implement`. Prior attempt landed the 7-slice decomposition (PR #2894 → squash `5fe850ae09`); lane name `lightning-node-decision` matches **slice 1** of `docs/planning/epic-2888-slices.md`.
- Baseline gates on clean tree: registry lint --strict, `tools/lint_lifecycle.py`, `check-adr-index`, `check-adr-status-language`, `check-doc-links` — all green; provenance adapters refused to run (base == head), recorded as environment artifact.
- Implemented slice 1 (docs only): ADR-027 Deferred→Accepted (front matter + dated history entry whose reason cites the owner decision 2026-12-14 on #2882); new "Node-infra decision (2026-12-14)" section naming the 5 delegated decisions with reasons, each checked against ADR-021/023/025/074; "LN node implementation" out-of-scope bullet marked superseded; SPEC-018 Proposed→Accepted; ADR-INDEX row updated.
- Verified claims before writing: 9001 coin type already claimed (SPEC-070626-5341 local CA) → chose 9002; all `substrate` targets of reactivated ADR-027/SPEC-018 are Accepted → citation-gate safe.
- Post-change gates: registry lint (0 err/0 warn), lifecycle (0), adr-index, status-language, citation-status (0 exceptions), doc-links (0 broken), spec-AC-index (no diff), ruff check+format, backlog consistency; provenance gates with `RATCHET_BASE_REV=origin/develop` → 0→0 both. Committed `cde2e93b6b`.

## What worked
- Front matter is canonical: status+history first, then ADR-INDEX mirror → `check-adr-index` green on first run.
- Reading `maistro_registry/citations.py` before writing (governing = `substrate`/`implements` only; `related` navigational; active authority = Accepted/Implemented) avoided citing Deferred ADR-025 as authority — recorded as interaction, not dependency.
- House precedents: ADR-021's dated "Amendment" section pattern; ADR-097 transition table (`Deferred → Accepted` legal); legacy-doc exemption from the 2026-08-24 lifecycle-evidence schema rules.

## What didn't
- First chose `m/44'/9001'/0'` for the Lightning paths; repo-wide grep showed SPEC-070626-5341 claims `9001` (`_CA_PATH = "m/44'/9001'/0'"`). Caught pre-commit; chose `9002` (verified free via repo-wide `m/44'` path grep).
- `check-citation-status-provenance` / `check-adr-status-language-provenance` fail out of the box: "the base revision resolves to HEAD itself (5fe850ae093d) and the worktree matches it" — base==head artifact; both pass after commit with `RATCHET_BASE_REV=origin/develop`.
- `check-suite-inventory` reports collection ERRORs in `extensions/*` and `packages/maistro-ext-harness/tests` — pre-existing (lane brief: "~34 collection errors without all services up"); diff touches only 3 docs files, so no suite is affected. Not drift.

## What might work next
- Slice 2 (`lightning-seed-derivation-path`) is unblocked: add `lightning_node m/44'/9002'/0'` + `lightning_hot m/44'/9002'/1'` to `_PATHS` and `"9002'"` to `_SECP256K1_COIN_TYPES` in `packages/maistro-core/src/maistro/identity/_crypto.py`, with tests in `packages/maestro-core/tests/identity/` + an inventory note.
- Supervisor can cite commit `cde2e93b6b` as the decision record when seeding slice issues or updating the epic thread.
- If LND hits a certification blocker at slice 7, re-point decision 1 via a dated amendment (CLN fallback already recorded in ADR-027).
