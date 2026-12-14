# ATTEMPT-RETRO — #2885 (L2885): stacked dependent-Run decisions in Attention — verifier/writer round

## What I tried
- Salvaged the uncommitted prior-attempt implementation first (`git diff > ../incoming-2885.patch`; 7 modified files + 3 new: `services/stacked_run_decisions.py`, `tests/test_stacked_run_decisions.py`, `docs/testing/inventory-notes/2885-stacked-run-decisions.md`). Prior attempt 6fba903a died at startup (zai 429) and produced no driver checks (`checks: []`, no check-*.log files), so all validation here was run fresh.
- Read the issue body from dispatch-context.json; all 44 comments are bot progress/retro noise (recycled #2827 retros) — acceptance criteria taken from the body only.
- Ran the new suite: `uv run pytest packages/hive-conductor/backend/tests/test_stacked_run_decisions.py` → 11 passed.
- Ran full backend suite `uv run pytest packages/hive-conductor/backend/tests -q` → 5436 passed, 125 skipped, 0 failed (438s).
- Ran `packages/maistro-core/tests/fleet_comms` (90 passed; decision_store.py gained a thread-lock + check_same_thread=False) and attention/chat suites (98 passed).
- Ran gates with CI's exact argv: ruff check/format, mypy (7 src trees), check-suite-inventory.py (full 21 suites), check-shipped-surface-truth.py --require-clean, check-vulture-baseline.py `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (1195=1195, base==candidate), radon/promotion-surface/reachability(+dispositions)/ratchet-provenance, route-permissions, conductor-permission-matrix, public-routes, api-route-contracts, cross-package-imports, owned-store-access, agent-store-writes, wiring-reads, principal-identity, security-inventory, frontend-api-routes, frontend-typed-client, frontend-accessibility, frontend-no-bee-theme, test-duplicates, durable-table-inventory, model-egress, dependency-namespaces, doc-links, compliance, closure-targets, execution-lifecycles, m3e-conformance-exit, merge-markers, backlog-consistency.
- Frontend: `npm ci`, `tsc -p tsconfig.json --noEmit` (exit 0), `npm run lint`.

## What worked
- The salvaged implementation is complete and real: one decision stream (#2828 `SqliteDecisionStreamStore`), canonical `EventEnvelope` emission with exact run_id/causation_id, #2870-style `parent_run_id` edges as the only dependency source, correction path through `FleetComms.corrective_result` into the Workspace Agent system prompt.
- All 5 issue acceptance criteria have passing, structure-asserting tests (exact event tuples, HTTP 409/403/404/400/503 boundaries, restart durability via cache reset + SQLite reopen).
- Suite inventory: `--show` proves the +11 note is load-bearing (expected 5561 = 5550 + 11).

## What didn't
- `npm run lint` initially failed: "new warning: src/pages/Attention.tsx:jsx-a11y/label-has-for: 2 findings (baseline 1)" — the diff's new decision-reason `<label>` nested the input but lacked `htmlFor`/`id` (jsx-a11y recommended requires both). Fixed by adding `htmlFor={`attention-stack-reason-${stack.root_run_id}`}` + matching input `id`; lint and tsc then pass.
- My own trap, self-inflicted: running `check-conductor-permission-matrix.py` and `check-vulture-baseline.py` with default/bare-python argv failed misleadingly (backend import env; tests-scope findings). CI's exact argv passes both.

## What might work next
- Merge-time: branch head c8580af is 2 commits behind origin/develop 5fe850ae (docs/planning + root `tests/` parity work, zero file overlap with this diff — verified via `git diff --name-only HEAD origin/develop`); no develop sync was needed this round, but re-check overlap at integration.
- `decision_store.py` now shares one SQLite connection across threads (`check_same_thread=False` + `_lock`); a future stress test with genuinely concurrent deciders through the API (not just sequential TestClient calls) would harden the claim.
- If hosted CI flags anything local gates can't see, the fusion-PR lesson applies: fusion src/tests are that PR's only product diff; here the product diff is hive-conductor backend+frontend plus one core file.
