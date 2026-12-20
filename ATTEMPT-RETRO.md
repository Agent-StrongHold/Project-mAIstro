# ATTEMPT-RETRO — #2889 slice 2 (`subagent-wallet-spawn`), lane L2889 — repair round 4 (develop-sync conflict)

## What I tried
- Found the worktree mid-merge with `origin/develop` `a2d6ae9cb1` and 6 unmerged paths. No check-*.log files
  exist in the job dir (only dispatch-context/events/manifest/state) — recorded, not guessed.
- Resolved `ATTEMPT-RETRO.md` (this lane's record primary; develop's L3115 retro stays in its own history).
- Migration collision: both sides had revision `077` (ours wallet identity, develop's #1239 elevation-grant).
  Applied the repo's renumber-past-landed-revisions convention (as 064→069 did): `git mv` to
  `alembic/versions/081_agent_wallet_identity.py`, `revision="081"`, `down_revision="080"`; merged the three
  head-pin tests (`CHAIN_HEAD="081"`, `get_heads()==["081"]`, `_versions()=={"081"}`) keeping develop's
  077–080 assertions plus ours; fixed the one in-source reference (`pg_agents.py` "(migration 081)").
- Re-derived `quality/reachability-baseline.json` + `quality/stale-baseline-inventory.json` with
  `capture-baseline-provenance.py --mode capture` (full, not --only): 1694 production modules, 78 unreachable,
  wallet_spawn reachable; committed the merge `7646392776`.
- Reconciled `quality/vulture-baseline.json` row loss vs `origin/develop` (numstat `0 1`): the scan finds 0
  `DEPENDENCY_FAILED` findings in the merged tree (used elsewhere → must NOT be re-added) but our ledger still
  recorded `compile.py::unused variable 'wire'`, which develop's landed compile.py now *uses* (line 57).
  Pruned that one row per the gate's own instruction; gate exit 0; commit `137d1c5ce4`.
- Merged develop tip `deee2ef43d` (pgvector 0.5.1, uv.lock only; `merge-tree` clean) and `uv sync --locked`.

## What worked
- Migration chain proven on real PG18+pgvector (isolated container `maistro-postgres-wt2889`, port 5435):
  all 4 migration test files **31 passed**; `alembic upgrade head` → `081 (head)`; `downgrade -1` →
  `upgrade head` → no-op re-upgrade all clean (stamp-back adoption path).
- Wallet slice-2 suites on the migrated DB: wallet_spawn + pg_agents real-schema/roundtrip/gaps **69 passed**
  (incl. the 11 real-schema tests that assert the wallet columns exist); after the pgvector merge **53 passed**.
- Gates with CI's exact argv, all exit 0: ruff check (8033 files) + format, vulture (`packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`, baseline a2d6ae9c vs candidate, 1254 findings), radon
  (122↔122), reachability, stale-baselines, capture `--mode verify` (3 artifacts reproduce), suite-inventory
  (21 suites), shipped-surface-truth --require-clean, ratchet-provenance, workflow-inventory, enumerations,
  model/design-model-egress, test-duplicates, agent-store-writes, principal-identity (0 violations), doc-links.
- `agents`+`persistence` pytest dirs: **1715 passed**; mypy: **1286 files, no issues**.

## What didn't
- `docker compose up -d postgres` failed twice here: worktree lacked `.env` (`DB_PASSWORD` interpolating
  error), then container-name/port conflicts with the canonical clone's stack (`maistro-postgres` name taken;
  5434 allocated). Worked around with a dedicated container `maistro-postgres-wt2889` on 5435 (stopped at end;
  `docker start maistro-postgres-wt2889` resumes it; DSN `postgresql://maistro:wt-local@127.0.0.1:5435/maistro`).
- `docs/planning/epic-2889-slices.md` referenced by prior retros no longer exists — develop's #3092 moved the
  slice plan into GitHub issues; absence at this head is correct, not a loss.

## What might work next
- Slice 3 (`admission-balance-gate`, P0): replace the documented interim `RuntimeError` at
  `packages/maistro-core/src/maistro/agents/base.py:1265` with the principal-named charge, then wire
  zero-balance admission refusal (epic AC-2). Tests: `tests/agents/spawner/test_wallet_spawn.py` seam list.
- Slices 4 (`revocation-cascade`, AC-3) and 5 (`settlement-reconciliation`, AC-4) per the GitHub slice issues.
- Any migration numbered ≥082 must renumber past landed revisions and bump the same three pins
  (`test_goal_installed_base_upgrade`, `test_capability_invocation_effect_index_migration`,
  `test_legacy_principal_ownership_live`) in the same commit; then `capture-baseline-provenance.py --mode
  capture` (full) and a `git diff --numstat origin/develop -- quality/` row-count check.
