# CR2347 deep-review round 3 — repair + verification note (2026-11-29)

Start head: a6aa62f42d (clean). Base for this dispatch: origin/develop = 2b02406d83.
Repair head: 17c9e76d5e = a6aa62f42d + merge of origin/develop (2b02406d83), conflict-free;
resulting tree byte-identical to GitHub PR tip 53897bcb4e (verified: `git diff HEAD
pr-2347-tip` empty; remote merge has identical parents a6aa62f42d+2b02406d83, empty
combined diff). Local commits 5f558769d (PG lease pin) and 36452916d (round-2 note) intact.

## Stale gate failure diagnosis (integration-scope: failure)

- Run 46209268000 @ a6aa62f42d: **cancelled** (concurrency group
  `integration-scope-<PR>` — superseded by the newer head push), not failed.
- Run 46209329302 (failure) is head 1e8e9fef8f6 — a different branch, not ours.
- The producer leg that failed at 6ae9223b0 (durable-events, job 141150102473,
  projection-lease wall-clock flake) is **SUCCESS** at a6aa62f42d and at the new
  tip 53897bcb4e (check-runs API, 2026-11-29). `test`/`Coverage gate`/`docker-build`
  rows at a6aa62f42d are `cancelled` (head moved), not failed.
- Repair applied per lane instruction: merge origin/develop into the branch
  (develop had advanced 1 commit: SPEC-2315 guardrail/strikes, quality ledgers,
  3 new test files). No conflicts; quality/*.json identical to origin/develop
  after merge (`git diff --numstat origin/develop -- quality/` empty).

## Gate battery at 17c9e76d5e (all rc=0)

| Gate (CI-exact argv) | Evidence |
|---|---|
| uv sync --locked --extra dev / --all-extras | resolved 466, ok |
| uv run ruff check . | All checks passed (venv ruff 0.17.2) |
| uv run ruff format --check . | 7488 files already formatted |
| uv lock --check | ok |
| integration-scope scope resolution | GITHUB_EVENT_PATH pull_request payload, base=2b02406d83; 185 changed paths (`--no-renames`); ci_merge_group_scope: all 7 legs true; check-integration-scope --required-json: the 9-check set (docker-build, durable-events, hive-conductor-e2e[-ui], MinIO, pg17, pg18, strike-ladder, wheel-imports) |
| check-ratchet-provenance.py | 55 consumers explicit provenance, 0 candidate-approved expansion |
| check-shipped-surface-truth.py | matrix complete |
| check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*' | 1210 reviewed == 1210 findings, base 2b02406d83 (CI-exact vulture-ratchet.yml args) |
| check-reachability.py / -dispositions.py / check-wiring-reads.py | 79 unreachable modules, 27 groups dispositioned; wiring ledger matches |
| check-suite-inventory.py (no args, ci.yml:764) | 21 suites, 38511 identities match recorded inventory |
| uv run mypy --strict packages/maistro-core/src | Success: no issues (863 files; after uv sync --all-extras = CI's env) |
| devskim.yml delta vs develop | comment reorganization only; non-comment lines diff empty (semantic parity) — no gate weakening |
| pyproject.toml vs develop | byte-identical; uv.lock delta = ruff 0.15.12 -> 0.17.2 only (the issue's bump) |

## Live PostgreSQL evidence (pg17 127.0.0.1:5599, CI-shaped URL postgresql://maistro:maistro@.../maistro_test)

- `MAISTRO_REQUIRE_PG_LEGS=1 MAISTRO_TEST_DATABASE_URL=... pytest
  packages/maistro-core/tests/events/test_canonical_projection_pg.py -q`
  -> **7 passed** (skips forbidden), 2.39s.
- Repaired test `test_projection_store_claims_expire_and_fence` x15 sequential runs
  -> **15/15 passed** (deterministic; holder `a` self-renews at lease_seconds=0.0,
  production expiry boundary `lease_expires_at <= now OR holder = same` read at
  packages/maistro-core/src/maistro/events/pg_stores.py:978-988 — test-only change,
  production semantics untouched).

## Inventory notes

No test added or removed by this branch: the only test edit (5f558769d) is
count-neutral (same node identity). Full-tree check-suite-inventory matches
(38511 == 38511), so no docs/testing/inventory-notes delta is required for this
round; develop's own new tests arrived with their note
(docs/testing/inventory-notes/2315-unenforced-controls-connect.md) via the merge.

## Verdict

No code repair required; the branch content is correct and every locally provable
gate is green at 17c9e76d5e. CI on tip 53897bcb4e was in flight at capture time
(01:22Z start): durable-events already SUCCESS; integration approval comes from
CI finish (merge-queue rollup), not this note.
