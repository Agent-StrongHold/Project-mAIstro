## What I tried

- Repair round at `e84ca9c5` with the prior attempt's uncommitted work present (10 files, 403 insertions). Backed it up first (`../incoming-2870.patch`), then verified rather than rewrote: the diff addresses all 5 Codex review findings on PR #2875 (fresh approval chain after rejection; generation-head recovery across restart; workspace-scoped Attention projection; rejection correction as declared cycle input on tournament+pack paths; Attention UI decision wiring) plus 5 new tests and the inventory-note delta (+10 → +15).
- Re-ran the driver battery: `uv run ruff check .` / `ruff format --check .` clean; pytest (charter + generation-stack + evolution-service) 58 passed; `check-suite-inventory.py --suite packages/hive-conductor/backend/tests` 5564 OK. Broadened to 136 passing incl. pack-search-domain, attention-projection, model-correlation.
- CI gates with exact argv: mypy (7 package srcs) "Success: no issues found in 1108 source files"; `check-ratchet-provenance.py` full battery OK (lifecycle 0→0); `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1196 = 1196; `check-api-route-contracts.py` 365 handlers OK; frontend `npm run lint` + `npm run build` + `check-frontend-accessibility.py` all pass.
- Counterfactual proof: extracted HEAD versions of the 4 changed service files (`git show HEAD:...`), re-ran the 5 new tests — all 5 FAILED against pre-fix code; restored from backup, verified `git diff` byte-identical to the salvage patch.
- Full suite: `uv run pytest packages/hive-conductor/backend/tests -q` → 5440 passed, 124 skipped (env-gated).
- Found and fixed two real CI-gate failures at this head: (1) stale `packages/hive-conductor/frontend/src/api/types.gen.ts` — the branch added `/v1/evolution/generations*` routes without regenerating; re-ran CI's exact sequence (`dump-hive-openapi.py` + `gen:api`), committed the 190-line regen. (2) `check-shipped-surface-truth.py --require-clean` exit 1: the 3 new POST generation routes were unclassified; added exact domain-state entries to `quality/shipped-surface-truth.json` (gate's own classification data for surfaces this branch added — not a debt-ledger amendment), gate now exit 0.

## What worked

- Salvage-then-verify: the prior attempt's diff was coherent, complete for the Codex findings, and passed everything; committing it preserved three attempts' work instead of repeating it.
- The counterfactual run proves each new test fails against the regression it names (fresh chain, head recovery, no resurrection, correction input, pack correction consumption) — not passing for the wrong reason.
- `list_recent_runs` is documented newest-first (`packages/maistro-core/src/maistro/runs/store.py:605`), so the recovery can't resurrect the first-ever generation; the rejected-head guard reads the real decision stream.

## What didn't

- First `check-shipped-surface-truth.py` run: exit 1 — `unclassified backend surface: .../routes/evolution.py:POST:/generations/...` ×3; the prior retros never ran this gate at this head.
- First `gen:api` run revealed the stale types.gen.ts (CI's #1048 `git diff --exit-code` gate would fail).
- Attention decision UI has no unit test (hive-conductor frontend has no vitest target; CI gates are lint/build/accessibility — all green).

## What might work next

- Compose a durable decision-stream store into the hive registry (#2828) so generation decisions survive restarts cross-process; the in-memory registry + canonical Run state is the proven semantic seam.
- Once #804's delegation machinery lands, swap the membership-grant-only charter check for the canonical delegation record (no behavior change expected).
- `recover_generation_head` answers None on store failure by design (availability, never fabricated head); a bounded scan limit of 25 is honest but could be documented alongside the runs/ archive policy if the stack ever outlives the hot window.
