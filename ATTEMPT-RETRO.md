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
