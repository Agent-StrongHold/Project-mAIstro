# ATTEMPT-RETRO — L2863 round 8 (verify+writer, head a30a4bd826)

## What I tried
- Read driver check logs (all green: sync, ruff, format, 43 catalog tests, suite-inventory match).
- Checked the "develop sync conflict preserved" block: STALE — `git diff --name-only --diff-filter=U` empty,
  tree clean; PR base 330ca848 (origin/develop) IS an ancestor of HEAD (`git merge-base --is-ancestor`).
  Local `develop` ref has 1 unpushed commit (a90093bcaa, sqlite persistence) not on origin — nothing to merge
  (`git merge origin/develop` → "Already up to date").
- Reproduced the CI `formal-conformance` failure with CI's exact args:
  `uv run python scripts/check-m1-convergence-freeze.py --base 330ca848...` → exit 1,
  "new architecture subsystem(s) require the m1-convergence-exception label: Product catalog".
- Re-ran every locally-runnable gate: `ruff check .` OK; `ruff format --check .` OK (8038 files);
  `pytest packages/maistro-catalog/tests -q` → 43 passed; `check-suite-inventory.py` → 22 suites,
  41648 ids, 0 duplicates, ok; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  → exit 0 (1195 identities); `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` → ok;
  `capture-baseline-provenance.py --mode verify` → verified; `check-formal-oracle-independence.py --base 330ca848` → OK.
- Rebuilt the formal-conformance CI replica from scratch (uv venv 3.12 + pip -e formal/maistro-core/maistro-evolve +
  asyncpg/psycopg/alembic/aiosqlite; dedicated pgvector/pg18 container on :54329):
  `alembic upgrade head` exit 0; `pytest formal/models/ -q --timeout=300 --hypothesis-seed=0` → **672 passed** (83s);
  `scripts/extension_lifecycle_proof.py --out /tmp/lifecycle-proof-2863r8` → PROVED: 13/13 stages, 62/62 checks.
- Verified issue #2863 acceptance live (`uv run python` heredoc + `maistro-catalog` CLI), not just via tests.

## What worked
- Freeze failure root cause re-confirmed at this head: branch adds "Product catalog" rows to
  docs/architecture/CONVERGENCE-MATRIX.md; `scripts/check-m1-convergence-freeze.py` takes `--exception`
  only from the PR label and plan text only from the PR body — no tree-side path. PR #2873 has
  `labels: []` and a stub body (dispatch-context.json, captured 2026-12-15T10:06Z).
- Merge_group payload of the failing job independently re-proven green on this head: 672/672 formal
  models on real pg18, lifecycle proof 13/13, oracle independence OK.
- All issue criteria hold in reachable production code (live evidence): ProductTemplate typed
  required/optional variables + `validate_input` (missing-required errors child_age/child_name/child_photo),
  wizard_steps + `render_wizard_step` (complete vs "Child's age is required" blocked), compatible_products,
  version 1→2 with parent_template_id UUID lineage; ProductFormat trim/bleed/binding/paper/page bounds
  (32–800)/pricing (print_cost 8.68)/is_active; 3 widget manifests with static canonical capability refs
  (`catalog.product.configure`, `catalog.template.wizard_step`, `catalog.browse`/`catalog.select`) —
  no model-selected endpoints (grep: refs exist only as manifest declarations); DoD: dragons-new-friend
  loads from YAML and renders via `maistro-catalog` CLI; jungle-coloring non-book pattern uses the same
  package unchanged (same loader, no pattern branching).

## What didn't
- Cannot clear the freeze in-tree: label + body markers are GitHub mutations, prohibited for workers
  (same conclusion as rounds 5–7; nothing new to repair in the tree).
- `python3 -m venv` unusable on this host (python3.14 without ensurepip) — used `uv venv --python 3.12` instead.

## What might work next
- Supervisor (GitHub-side, only remaining step): add label `m1-convergence-exception` to PR #2873 AND append
  to the PR body the four markers required by quality/m1-convergence-freeze.json (`Architecture rationale:` /
  `Canonical owner:` / `Disposition owner:` / `Retirement/convergence path:`) — label alone never authorizes;
  `validate_exception_plan` fails closed on missing markers.
- After that, formal-conformance passes on pull_request; merge_group payload already green locally (672/672).
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints.

---
Appendix — preserved verbatim from origin/develop 2d35c37280 (PR #2905) in the develop-sync merge resolution:
the #2889 wallet-balance-model repair round 3 retro (auto-2889-2889-wallet-balance-model-1 @ c41c0564ea → 28fbc3e8bd):

## What I tried
- Snapshot: one item — the lane's branch at `c41c0564ea` (slice 1 + the replay fix), mid-merge with `origin/develop` `330ca84812` (#2898 stale-baseline gate), one conflicted file. Resolved `ATTEMPT-RETRO.md` (this lane primary, L2884 appendix), committed the merge `21ff9fc51a`; `git diff --numstat origin/develop -- quality/` = 0 rows, vulture baseline byte-identical.
- Did not trust the earlier "ruff ✓ / gates ✓" retro: it was written at `715ed8eacd`; the fix commit `c41c0564ea` was never validated. Re-ran every gate with the argv grepped from `quality.yml` / `vulture-ratchet.yml` / `ci.yml`, `RATCHET_BASE_REV=origin/develop`.
- Three real failures, all introduced by `c41c0564ea` or by landing a new production module under the just-merged #2884 gate (fixed in `28fbc3e8bd`): `ruff check .` I001 in `tests/agents/_coin_ledger.py`; `ruff format --check .` on `test_wallet_balance.py:570`; `capture-baseline-provenance.py --mode verify` FAIL `_generated_from is '1628 production modules', walk says '1629'`; `check-suite-inventory.py` DRIFT `expected 21126, collected 21128`.
- Reachability baseline re-derived with `capture-baseline-provenance.py --mode capture` (never by hand). A `--only quality/reachability-baseline.json` capture DROPS the other two inventory rows — caught by row-count diff against `origin/develop`, not taken; the full capture keeps 3 rows and moves one digest.
- Inventory note `2889-wallet-balance-model.md` +31 → +33 (+27 → +29): the fix commit added the overflow-refusal and replay-recovery tests without a note.

## What worked
- Merge resolution + ledger check: `git merge-base --is-ancestor origin/develop HEAD` true; quality/ numstat vs develop after repair = exactly `1 1 reachability-baseline.json`, `1 1 stale-baseline-inventory.json`.
- Green with CI argv at `28fbc3e8bd`: ruff check/format (8033 files); vulture 1195→1195 exit 0; ratchet-provenance (60 consumers) + shipped-surface-truth exit 0; reachability 1629/75 (unreachable multiset identical to develop); stale-baselines ok 3; capture `--mode verify` ok 3; promotion-surface ok; suite-inventory 21128 ok; radon 124→124; xenon 124 blocks = baseline, 0 module/average; mypy --strict 927 files clean; pyright 22 ≤ baseline 23, 0 in slice files; interrogate 60.9% ≥ 46; diff-coverage ok (`types/wallet.py` 47/47, `protocols/coins.py` 29/29 lines, 0 partial branches); doc-links, test-duplicates, backlog, branch-independence, workflow-inventory, model-egress/direct-effects, merge-markers all exit 0.
- Behavioral acceptance through the public `maistro.protocols` path: `PrincipalBalance` fields exactly the 5 named; allocate carves 5000 of 10000 and debits the parent exactly, cap derives; transfer replay returns the original receipt and moves once; view attenuation, foreign cap and unknown principal each refuse with the documented exception. Suites: slice + fitness 46 passed; `packages/maistro-core/tests` 19687 passed / 1432 skipped / 9 xfailed (19 min); root `tests/` 7377 passed (16 min, includes #2884's production-tree verify test, which the re-capture fixed).

## What didn't
- `capture-baseline-provenance.py --mode capture --only quality/reachability-baseline.json` → `git diff --stat`: `quality/stale-baseline-inventory.json | 22 +--------------------` (the model-egress and golden-manifest rows vanished). Re-ran the full capture; the inventory then differed from develop by one sha256 only.
- Before the all-extras sync: `uv run mypy --strict packages/maistro-core/src` → `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"`; `uv run pyright` → `Failed to spawn: pyright`; xenon likewise. Not code defects — the local venv lacked what CI installs.
- Not run: `check-ac-state.py --run-tests --ratchet` and the PostgreSQL/MinIO coverage producers (need services); the diff-coverage figure above rests on the maistro-core producer alone, which exercises every touched src file.

## What might work next
- Slice 2 (`subagent-wallet-spawn`): hand the spawned agent `PrincipalWallet(ledger, child_id)`; keep `maistro.types` a leaf (promotion closure) and add any AgentSpec field without importing from `protocols/*` inside `types/*`.
- Any slice that adds a production module must end with `capture-baseline-provenance.py --mode capture` (full, not `--only`) and a row-count diff of `quality/stale-baseline-inventory.json` against the base — the #2884 verify step fails otherwise.
- Record the inventory-note delta in the same commit as any test change; `c41c0564ea`-style follow-ups are exactly where the +2 slipped.
