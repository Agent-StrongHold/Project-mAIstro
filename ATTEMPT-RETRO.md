# Attempt retrospective — #2829 repair round (writer)

## What I tried
- Resolved the preserved develop-sync conflict: merged origin/develop (b51b303cfa) — ATTEMPT-RETRO.md combined (this lane's retro primary, develop's L41 retro kept as a labeled appendix), 41-draft.md merged cleanly (`11ca101c4c`).
- Fixed a real missed gate the prior rounds never reached: the two new POST `/pack-promotions/{request_id}/approve|reject` routes were in the committed `openapi.json` but NOT in `packages/hive-conductor/frontend/src/api/types.gen.ts` (0 references). CI's `test` job step "Generated API types match the backend's OpenAPI document (#1048)" would fail — it was masked at 9f638d5920df because the job died earlier on shipped-surface-truth (steps run in order). Regenerated with CI's exact commands and committed (`e30b67445b`, +106 lines, exactly the two operations).
- Proved `exact-debt-ledger` (the assigned gate) with CI's exact three steps: `check-ratchet-provenance.py` (RATCHET_BASE_REV=origin/develop) exit 0; `check-shipped-surface-truth.py` exit 0; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 — 1196/1196 reviewed, unclassified 0, no ledger amendment needed.
- Ran the acceptance suites: new pack suites 101 passed; unchanged charter/recovery/replay 114 passed/18 PG-gated skips; PG legs on a disposable pgvector:pg18 container (alembic head applied): restart/replay 38 passed, store/pack suites 82 passed; pause-wakers 34 passed; shipped-surface tests 45 passed; hive backend full 5426 passed; root tests/ (CI `test` payload env) 7123 passed; maistro-core full 19422 passed; durable_runs subtree 963 passed.
- SAST: bandit with security.yml's exact argv on the three CI-scanned trees — Medium+ count 0. ruff check + format --check clean. Suite inventories (hive backend, maistro-core) still match. Hive frontend `npm run lint` + `npm run build` pass with the regenerated types.

## What worked
- The 4 "hard kill after finalize boundary" PG failures were NOT a branch regression: against the shared stack DB (live `maistro-hive-conductor` container attached) the due run is stolen by that container (`resumed == 0`); on a disposable isolated PG all 38 pass. Diagnosis: unchanged test file, zero publish-set src diff vs merge base.
- The merge base with origin/develop is now b51b303cfa, so no publish-set Python changed → the diff-coverage publish-set floor has nothing to judge from this branch.
- Isolating PG legs on a throwaway container (`docker run pgvector/pgvector:pg18` + `alembic upgrade head`) reproduces CI's postgres-job environment cleanly.

## What didn't
- Running PG-gated suites against the long-lived shared stack DB is unsound while the conductor container is up: `test_hard_kill_after_each_finalize_boundary_recovers_exactly_once[postgres-*]` failed with `assert 0 == 1` on `resumed` — cross-process interference, not code.
- `npm run gen:api` without `npm ci` silently no-ops (`openapi-typescript: not found`), making a naive `git diff --exit-code` echo claim "TYPES MATCH" falsely.

## What might work next
- Watch CI on `e30b67445b`: exact-debt-ledger, test (now past the OpenAPI step), coverage producers, SAST — all should be green; integration-scope (`docker-build`, `hive-conductor-e2e`, `wheel-imports`) remains locally unproven as before (no Docker-image build attempted).
- Residual (non-blocking, unchanged from prior retros): pack proposal sources stay deterministic proxies (retired eval failures + telemetry refs) until the pack contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout records the flip (retirement date 2027-03-31).
- Always run PG legs against a disposable container, never the shared stack DB while `maistro-hive-conductor` is running.

## Historical appendix — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired in source at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment (+90 lines) validated with check-doc-links.py (0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.
