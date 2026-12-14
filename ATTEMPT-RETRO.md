# ATTEMPT-RETRO — #2889 salvage lane (auto-2889-2889-decomposition @ f7f4497819c0)

## What I tried
- Read dispatch-context.json (issue body + 12 comments), prior result.json, and the full `docs/planning/epic-2889-slices.md` + `epic-2889-slices.json` committed at HEAD f7f4497819c0.
- Salvaged the uncommitted edit to Slice 3 (zero-balance gate moved outside the admission spine, citing ADR-120826-2711 Decisions 2–3): verified it against the actual ADR text and the executed fitness gate before keeping it — it is evidence-based, not cosmetic. The original committed Slice 3 put balance checks inside `chat_admission.py`/graph admission, which the fitness gate forbids.
- Applied 3 targeted accuracy fixes: `graph/admission.py` → real `runs/admission.py` path (no such file exists); validation-checklist test path aligned with the salvaged Slice 3 (`tests/commercial/test_pre_admission_balance_gate.py`); Slice 6 shadow-price board marked "new in this epic" (no `quota_pacing` module exists in packages/*/src today, despite the owner comment saying "already computes").
- Validated: `uv run ruff check .`, `uv run ruff format --check .`, JSON contract check (7 items, exact {slug,title,p} keys, slugs match md), `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -x -q` (5 passed).

## What worked
- `test_commercial_ownership_boundary.py` (5 passed) proves the Pillar 7 blocking gate exists and forbids coin seams in the admission spine (`maistro/graph`, `scheduling`, `runs`, `tasks`, `orchestrator`) — the salvaged Slice 3 placement is enforced by CI, not just prose.
- CoinLedger protocol at `packages/maistro-core/src/maistro/protocols/coins.py:67` has exactly one method (`charge_usage`), matching the issue body and Slice 1's extension plan. JSON contract validates clean (7 slugs, P0/P1/P2).

## What didn't
- `graph/admission.py` and `fleet_ops/quota_pacing.py` referenced in the committed doc do not exist in-repo (real graph admission is `runs/admission.py` `admit_direct_work`); fixed the first, annotated the second. No other doc/path mismatches found among the 11 referenced production paths.

## What might work next
- Supervisor validates JSON and seeds the 7 slices into the backlog; implementation lanes pick up `wallet-balance-model` (P0) first.
- Slice 6 implementer should decide where the shadow-price board lives in-repo vs Stronghold side, since `fleet-ops/quota_pacing.py` is currently absent here.
- Slice 3 implementer must add a negative fitness assertion if the pre-admission gate ever drifts toward the spine; conformance rules go in `test_coin_ledger_conformance.py` (exists, referenced correctly).

## Appendix — #2888 decomposition lane retro (develop-side @ 5fe850ae09, preserved on merge)

### What I tried
- Read the full dispatch context (`/home/dev/maistro/jobs/0a835340778a43bb9025566bc9653729/dispatch-context.json`): issue #2888 body + its one comment (children #2889/#2890 dependency note) + the relevant #2882 owner-decision thread (three-chains model, "no Lightning derivation path yet").
- Grounded the plan in reachable evidence: `docs/adr/ADR-021-conductor-seed.md`, `ADR-023-agent-crypto-ops.md:87-98`, `ADR-025-electrum-server.md` (Deferred, `:54`), `ADR-027-lightning-federation.md` (Deferred, `:6`), `docs/specs/SPEC-018-lightning-federation.md` (Proposed, `:6`), `packages/maistro-core/src/maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES:34`, `_PATHS:50-58`, `derive_named:95`, import guard `:20-24`), `protocols/coins.py:67` (CoinLedger one-method boundary), `docker-compose.yml` (no Lightning service), bootstrap `plan.py` (no Lightning answer), and a repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code exists (one unrelated string literal hit).
- Matched the house format of prior decompositions (`docs/planning/epic-2703-slices.md`, `epic-948-slices.md`, JSON item schema).
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, reconciliation notes) and `docs/planning/epic-2888-slices.json` (7 items, exact `{slug,title,p}` schema).
- Validated: JSON schema assertion script (7 items, kebab slugs, P0–P3), `uv run python scripts/check-doc-links.py` → 0 broken relative links (4017 files), `uv run ruff check .` → passed, `uv run ruff format --check .` → 8011 files already formatted.

### What worked
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. no Lightning path in `_PATHS` at `_crypto.py:50-58`; ADR-027 `status: Deferred` at `:6`), so slices cite real state, not issue-text assumptions.
- Prior-epic format conventions made the JSON contract trivially satisfiable on the first schema check.

### What didn't
- First draft cited "the import guard at `:26`" in `_crypto.py`; the raise is at `:20-24`. Caught it by re-checking line numbers before committing and fixed via edit.

### What might work next
- Supervisor validates `epic-2888-slices.json` and seeds the 7 slices into the backlog; the epic owner reviews scope boundaries (slice 5 must not grow CoinLedger balances — that stays #2889).
- When slice 1 (ADR reactivation) lands first, slices 2–6 can proceed in order; none of this plan touches product code, ledgers, or gates.
