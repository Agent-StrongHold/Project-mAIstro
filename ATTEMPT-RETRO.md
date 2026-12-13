# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), salvage + verification round 3

## What I tried
- Salvaged the uncommitted admission guard on `packages/maistro-core/src/maistro/factory/pack_lanes.py`
  (reject multi-node/edged pack graph assets at admission; backup at
  `jobs/a79f09495bc14ac49c644a94a7a78f04/incoming-pack_lanes.patch`). Judged it correct: a lane
  silently walking multi-node graphs in definition order is a competing traversal authority
  beside `maistro.graph.executor`.
- Integrated the guard's unfinished consequences in
  `packages/maistro-core/tests/factory/test_pack_lanes.py`: single-node default manifest;
  between-attempt budget/quota-stop scenarios reworked into their reachable equivalents
  (mid-turn ceiling via the executor-side `budget_remaining` check; quota stop ahead of the
  lane's only node); two new admission tests pin both rejection branches (multi-node;
  single node + self-edge) asserting no child Run/sandbox leaked. Inventory note updated
  (+42 → +44). Committed as 3e34c8f9bf.
- Ran the local battery: pytest `packages/maistro-core/tests` (19466 passed/0 failed),
  ruff check + format --check tree-wide, mypy on pack_lanes, and the CI gates with CI's
  exact arguments: convergence-matrix OK, reachability-dispositions OK, reachability OK,
  suite-inventory OK, shipped-surface-truth OK, enumerations/promotion-surface/shell-
  execution/lifecycle-tool/adr-status-language/citation-status all OK.
- Probed the four failing gates to classify them (see below).

## What worked
- Full maistro-core suite green after the guard integration: `19466 passed, 1409 skipped,
  9 xfailed` in 15m44s; ruff/format/mypy clean.
- Gates that previously failed with substantive diffs now pass:
  check-convergence-matrix.py EXIT 0, check-reachability.py EXIT 0,
  check-reachability-dispositions.py EXIT 0, tests/test_reachability_baseline_identity.py
  green, scripts/check-suite-inventory.py EXIT 0 ("21 suite(s) match").
- The two new rejection tests are pinned: at HEAD~1 the guard did not exist
  (`git show HEAD~1:...pack_lanes.py | grep -c "single-node graph assets"` → 0) and the old
  suite asserted `node_count == 2` (multi-node admitted without raising) — so the new
  `pytest.raises(PackLanePackError, match="single-node graph assets")` fails without the guard.

## What didn't
- Four gates fail **authorization-only** (two-merge rule; grants must land on develop, then
  re-merge develop here — branch-side banking cannot authorize):
  1. `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
     → exit 1: 8 NEW pack_lanes identities (5 pydantic-declarative-field, 1 core-public-api-
     surface `reclaim_attempts`, 2 protocol-and-adapter-port properties `child_run`/
     `budget_consumed`) "not authorized by the trusted base".
  2. `scripts/check-execution-lifecycles.py` → exit 1: `maistro.factory.pack_lanes::PackLaneState`
     "NEW work-state vocabulary ... no already-landed authorization".
  3. `scripts/check-reachability-provenance.py` → exit 1: `maistro.factory.pack_lanes`
     "NEW unreachable module ... not previously authorized".
  4. `scripts/check-reachability-dispositions-provenance.py` → exit 1: same identity.
  Candidate ledgers are complete on this branch (42c388d9f2); check-ratchet-provenance.py
  fails only through the two reachability-provenance gates above.
- Shadow-tree counterfactual run (PYTHONPATH=/tmp/shadow with the HEAD~1 module) was
  inconclusive: the uv editable install's meta-path finder resolves `maistro.*` before
  sys.path, so the shadow was ignored. Cleaned up; relied on the git-show evidence instead.
- No GitHub actions possible from this lane (push/grant-merge prohibited).

## What might work next
1. Land ONE grant merge on develop (owner=issue #2826 maintainer, issue/reason per entry):
   vulture → the 8 stable keys `packages/maistro-core/src/maistro/factory/pack_lanes.py::unused`
   (exact lines in the check-vulture output above); execution-lifecycles →
   `maistro.factory.pack_lanes::PackLaneState` PROJECTION; reachability →
   `{"maistro.factory.pack_lanes": ...}` (clears both reachability provenance gates).
2. Re-merge develop into this branch; the four gates should go green with the candidate
   ledgers already complete — verify with the exact CI arguments listed above.
3. Substantive AC work remains (recorded in the test-file tail comment): composition-root
   wiring of `PackLaneAttemptRunner` to `RunExecutionService.execute_node` (#2831), lane-level
   Blast Door landlock/seccomp integration tests, end-to-end first-party pack run with the
   egress ratchet, UI/Agent/API parity harness.

## Historical appendix — retro from origin/develop d1564fe1 (#2829 repair round, writer)
- Resolved the preserved develop-sync conflict: merged origin/develop (b51b303cfa) — ATTEMPT-RETRO.md combined (this lane's retro primary, develop's L41 retro kept as a labeled appendix), 41-draft.md merged cleanly (`11ca101c4c`).
- Fixed a real missed gate the prior rounds never reached: the two new POST `/pack-promotions/{request_id}/approve|reject` routes were in the committed `openapi.json` but NOT in `packages/hive-conductor/frontend/src/api/types.gen.ts` (0 references). CI's `test` job step "Generated API types match the backend's OpenAPI document (#1048)" would fail — it was masked at 9f638d5920df because the job died earlier on shipped-surface-truth (steps run in order). Regenerated with CI's exact commands and committed (`e30b67445b`, +106 lines, exactly the two operations).
- Proved `exact-debt-ledger` (the assigned gate) with CI's exact three steps: `check-ratchet-provenance.py` (RATCHET_BASE_REV=origin/develop) exit 0; `check-shipped-surface-truth.py` exit 0; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 — 1196/1196 reviewed, unclassified 0, no ledger amendment needed.
- Ran the acceptance suites: new pack suites 101 passed; unchanged charter/recovery/replay 114 passed/18 PG-gated skips; PG legs on a disposable pgvector:pg18 container (alembic head applied): restart/replay 38 passed, store/pack suites 82 passed; pause-wakers 34 passed; shipped-surface tests 45 passed; hive backend full 5426 passed; root tests/ (CI `test` payload env) 7123 passed; maistro-core full 19422 passed; durable_runs subtree 963 passed.
- SAST: bandit with security.yml's exact argv on the three CI-scanned trees — Medium+ count 0. ruff check + format --check clean. Suite inventories (hive backend, maistro-core) still match. Hive frontend `npm run lint` + `npm run build` pass with the regenerated types.
- The 4 "hard kill after finalize boundary" PG failures were NOT a branch regression: against the shared stack DB (live `maistro-hive-conductor` container attached) the due run is stolen by that container (`resumed == 0`); on a disposable isolated PG all 38 pass. Diagnosis: unchanged test file, zero publish-set src diff vs merge base.
- The merge base with origin/develop is now b51b303cfa, so no publish-set Python changed → the diff-coverage publish-set floor has nothing to judge from this branch.
- Isolating PG legs on a throwaway container (`docker run pgvector/pgvector:pg18` + `alembic upgrade head`) reproduces CI's postgres-job environment cleanly.
- Running PG-gated suites against the long-lived shared stack DB is unsound while the conductor container is up: `test_hard_kill_after_each_finalize_boundary_recovers_exactly_once[postgres-*]` failed with `assert 0 == 1` on `resumed` — cross-process interference, not code.
- `npm run gen:api` without `npm ci` silently no-ops (`openapi-typescript: not found`), making a naive `git diff --exit-code` echo claim "TYPES MATCH" falsely.
- Watch CI on `e30b67445b`: exact-debt-ledger, test (now past the OpenAPI step), coverage producers, SAST — all should be green; integration-scope (`docker-build`, `hive-conductor-e2e`, `wheel-imports`) remains locally unproven as before (no Docker-image build attempted).
- Residual (non-blocking, unchanged from prior retros): pack proposal sources stay deterministic proxies (retired eval failures + telemetry refs) until the pack contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout records the flip (retirement date 2027-03-31).
- Always run PG legs against a disposable container, never the shared stack DB while `maistro-hive-conductor` is running.
