## What I tried
- Found the worktree mid-merge: MERGE_HEAD 0857318467 (started 04:03, two rounds earlier), 10 unmerged paths, nothing resolved; the last job died in 2.5 s on provider quota. Backed up index+worktree to `~/Git/worktrees/salvage/incoming-2724-*.patch` before editing.
- Read issue #2724 ACs, HEAD's retro, dispatch-context issue body, AGENTS.md ledger rules; inspected every conflict hunk plus all `077` references tree-wide.
- Diagnosed the real defect: both sides claimed alembic `077` off `076` (ours `077_interaction_invites.py`, develop `077_elevation_grant_task_id.py` then 078/079/080) — a textual union yields a two-headed graph.
- Re-chained the unmerged revision: `git mv` → `081_interaction_invites.py`, `down_revision="080"`; updated the three migration tests (head/`CHAIN_HEAD`/`_versions()` = 081), docstrings, retention-ledger notes, and the `quality.yml` comment.
- Union-resolved `executor.py` imports, `quality.yml` suites/comments, `durable-table-retention.json` rows (verified 143 develop rows + 2 ours); kept our `ATTEMPT-RETRO.md` twice (UD, then add/add with develop's foreign L3115 copy).
- Regenerated derived pins with `capture-baseline-provenance.py --mode capture` (1693→1699 modules); re-pinned `coverage-postgres` digest only after proving HEAD/develop pins hash from their own workflows.
- Merged the assigned base `a2d6ae9cb1` (local ref already matched; no fetch). Commits: `ba15396140`, `65e41dadca`, `1886c495d2`, `3827fb5b05`.
- `check-doc-links.py` (quality.yml:1473) failed post-sync with 6 dead links to `docs/planning/epic-2703-slices.md` (removed by develop's `72cb96dd27`/#3092); repointed them to slice 7's successor issue #3069.
- Validation: `alembic heads`; real PG 18 `alembic upgrade head` on a fresh DB; `tests/migrations` and interactions/server/durable_runs under `MAISTRO_REQUIRE_PG_LEGS=1`; CI-exact vulture; ruff; stale-baselines, provenance verify, durable-inventory, promotion-surface, reachability, model-egress, suite-inventory; broad core/server + Hive HITL; certification default/`--gate`/`--require-admissible`.

## What worked
- `uv run alembic heads` → exactly `081 (head)`; history linear 076→…→081.
- Real PG 18.6 (pgvector, 127.0.0.1:5434): `alembic upgrade head` exit 0 through `080 -> 081`; `alembic_version=081`; all 077–081 tables present.
- `MAISTRO_REQUIRE_PG_LEGS=1`: `tests/migrations` 176 passed (own DB); interactions + `test_pg_external_continuation_2724.py` + `graph/durable_runs` 1172 passed, 4 xfailed, 0 skipped.
- CI-exact vulture: 1256 reviewed identities = 1256 findings, exit 0 (base a2d6ae9cb1) — no ledger amendment warranted.
- ruff check/format clean; all quality scripts ok; `check-suite-inventory.py` ok (no delta); broad regression 3877 passed; HITL 267 + 172 passed.
- Certification: `ADMISSIBLE at 1886c495d2 landed=9/9 missing=none` (exit 0); `--require-admissible` exit 0.
- Note written: `docs/testing/issue-2724-validation-1886c495d2.md`. `check-doc-links.py` 0 broken links; `check-retired-guidance.py` ok.
- `quality/vulture-baseline.json` and `ratchet-authorizations.json` byte-identical to develop's — no ledger hand-edit.

## What didn't
- Strict certification `--gate` still exits 1: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)` — AC4 needs candidate-pinned hosted CI and deployed provider UAT this lane cannot produce (no push, no deployed environments). `issue-2724-certification-evidence.json` stays `exit_ready: false`.
- `check-stale-baselines.py` needs `--inventory quality/stale-baseline-inventory.json` (CI-exact); bare invocation is rc 2 — not a tree defect.
- The prior-round DSN password `testpass` no longer matched `maistro-pg3125` (declared `POSTGRES_PASSWORD=maistro`); I briefly set it, then restored the declared value to avoid cross-lane interference and used `maistro:maistro`.
- Job directory still has no `check-*.log` files; driver verification cannot be inspected.
- `origin/develop` drifted 3 dependabot commits past the assigned base mid-round (shared `.git`); not chased — the assigned base `a2d6ae9cb1` is an ancestor of HEAD.

## What might work next
- Owner supplies AC4 evidence (hosted CI at the exact candidate SHA; deployed email→Entra and Google→scoped-UI→policy-required-signing positive/negative UAT) and the deferred/redesign disposition; then flip `exit_ready` and run `--gate`.
- If develop lands further alembic revisions before this merges, re-chain `081_interaction_invites.py` again the same way (git mv + down_revision + the three lineage tests) — never union two revisions off one parent.
- Keep running real-PG legs with `MAISTRO_REQUIRE_PG_LEGS=1` on a dedicated database per suite; `tests/migrations` drops public tables at session end.
