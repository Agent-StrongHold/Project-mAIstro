# Attempt retrospective — #2829 repair round (writer)

## What I tried
- Read dispatch-context.json (issue #2829, PR #2841, check-runs at 9f638d5920df) and the prior verify result; confirmed the verifier's MERGE-READY was a fast-path that never ran the failing CI gates.
- Fixed the 8 failing gates with 3 surgical edits, validating each against CI's exact commands:
  - `packages/maistro-core/tests/graph/durable_runs/test_pause_reason_wakers.py`: extended the pinned `_EVOLVE_KINDS` frozenset with `evolve.pack.propose/evaluate/promote` — the mechanical check reads `node_type=` args from `evolution_graph.py`, which now builds both the quarantined tournament graphs and the new pack-search graphs (#2829); pack Runs never pause (approvals ride Attention routes, not parked Runs).
  - `quality/shipped-surface-truth.json`: classified the two new POST `/pack-promotions/{request_id}/approve|reject` routes as `domain-state` with truthful effect_owner (`services.evolution record_pack_approval_decision -> evolve_domain_store pack publication journal`).
  - `packages/hive-conductor/backend/services/evolve_domain_store.py:1102`: `# nosec B608` on the `pack_journal_head` f-string — interpolation is ?-placeholders only (count from the `PACK_EFFECT_KINDS` constant), every value bound; matches the repo's existing pg_store/durable_log convention. First attempt put the comment inside the f-string (would corrupt the SQL); caught it before running anything and moved it outside the string.
- Ran CI-exact gates locally: `scripts/check-shipped-surface-truth.py`, `tests/test_shipped_surface_truth.py`, `scripts/check-ratchet-provenance.py`, `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI's exact argv), bandit with the workflow's exact args, the pause-waker suite, full `packages/maistro-core/tests`, root `tests/` suite, full hive backend suite.

## What worked
- Every repair is local-evidence-driven: each failing gate was reproduced locally first, then re-run green after the fix.
- `packages/maistro-core/tests`: 19422 passed / 1409 skipped (pause-wakers fix). Root gates tree: 7235 passed. Hive backend: 5426 passed. `tests/test_shipped_surface_truth.py`: 45 passed. Vulture: 1196 reviewed identities -> 1196 findings, unclassified 0 — the ledger needs NO amendment; exact-debt-ledger's failure was its `check-shipped-surface-truth.py` step, now green.
- Bandit on the three CI-scanned trees: 0 Medium+ findings. ruff check + format --check: clean. Suite inventory: all three suites still match the recorded baseline (no test additions).

## What didn't
- The prior verify pass claimed MERGE-READY on 5 deterministic checks only; it missed all 8 CI gate failures. Nothing wrong with the implementation itself — the failures were cross-cutting mechanical gates the branch never ran.
- The Coverage gate and SAST aggregate failures were pure downstream consequences of producer job failures (pause-wakers, shipped-surface-truth) plus the one real Bandit finding; no separate fix needed beyond the producers.

## What might work next
- Watch CI on the new commit: `coverage (no services)`, `coverage (PostgreSQL)`, `coverage (root gates tree)`, `test`, `SAST / Bandit`, `exact-debt-ledger`, `Coverage gate (publish-set floor + diff coverage)`, `SAST (bandit + semgrep + gitleaks)` — all eight should flip green; the remaining producer legs were already green.
- Residual (per prior retros, non-blocking): pack proposal sources remain deterministic proxies (retired eval failures + telemetry refs) until the pack contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until the ADR-088 closeout records the flip.
