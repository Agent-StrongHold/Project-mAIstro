# ATTEMPT-RETRO — L2863 round 7 (verify+writer, head 02c935b640)

## What I tried
- Read driver check logs (all green: sync, ruff, format, 43 catalog tests, suite-inventory match).
- Reproduced the `formal-conformance` failure locally with CI's exact args:
  `uv run python scripts/check-m1-convergence-freeze.py --base 330ca84` → exit 1,
  "new architecture subsystem(s) require the m1-convergence-exception label: Product catalog".
- Read `scripts/check-m1-convergence-freeze.py` `check()`: no tree-side exemption; `--exception`
  comes only from the PR label; plan text only from the PR body (or explicit env).
- Re-proved the merge_group payload in a CI-replica venv (/tmp/fc-venv-2863, pip -e formal/ + maistro-core + maistro-evolve + asyncpg/psycopg/alembic/aiosqlite, dedicated pg18 container on :54329):
  alembic upgrade head exit 0; `pytest formal/models/ -q --timeout=300 --hypothesis-seed=0` → **672 passed**;
  `scripts/extension_lifecycle_proof.py` → PROVED: 13/13 stages, 62/62 checks;
  `scripts/check-formal-oracle-independence.py --base 330ca84` → OK.
- Verified issue #2863 acceptance live (`uv run python` heredoc + `maistro-catalog` CLI) and via the 43 tests.

## What worked
- Freeze failure fully explained: branch adds 2 "Product catalog" rows to docs/architecture/CONVERGENCE-MATRIX.md; gate is label-gated (quality/m1-convergence-freeze.json exception_policy), PR #2873 has `LABELS: []` and a stub body.
- Formal payload green on real pgvector/pg18 (672/672) — independent confirmation of prior claim.
- All issue criteria hold in reachable production code: ProductTemplate (typed required/optional variables + validate_input, wizard_steps + render_wizard_step, compatible_products, version + parent_template_id lineage), ProductFormat (trim/bleed/binding/paper/page bounds/pricing/is_active), 3 widget manifests with static canonical capability refs (no endpoint selection anywhere in the package — grep clean), DoD: dragons-new-friend loads from YAML and renders (complete/partial states verified), jungle-coloring non-book pattern uses the same package unchanged.

## What didn't
- Cannot clear the freeze in-tree: label + body markers are GitHub mutations, prohibited for workers.
- Driver's earlier formal-models claim (672) was true; nothing to repair in the tree.

## What might work next
- Supervisor (GitHub-side, only remaining step): add label `m1-convergence-exception` to PR #2873 AND append to the PR body: `Architecture rationale: <…>` / `Canonical owner: <…>` / `Disposition owner: <…>` / `Retirement/convergence path: <…>` (marker names from quality/m1-convergence-freeze.json required_plan_fields; label alone never authorizes — `validate_exception_plan` fails closed on missing markers).
- After that, formal-conformance passes on pull_request; merge_group already green per local replica run.
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints.
