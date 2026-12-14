# ATTEMPT-RETRO — L2863 CI-repair round at dec73d27da (develop sync + namespace-policy mirror)

> Per-lane scratch. Prior rounds' full texts preserved in git history at
> `df6ba403cf` (salvage round) and `5fe850ae09` (develop, #2888 decomposition lane).

## What I tried
- Inherited a mid-merge develop sync (MERGE_HEAD `5fe850ae09`, conflict only on the per-lane `ATTEMPT-RETRO.md`): resolved it preserving both sides, committed `ebab774f7a`; `git diff --numstat origin/develop -- quality/` = empty (ledger row-exact vs develop).
- Diagnosed the real `test`/`coverage-registry-ext` CI failure at `df6ba403cf` (`TestPolicySync::test_embedded_roots_equal_the_repository_namespace_policy`, extra item `maistro_catalog` on the policy side): commit `4589612aee` added `maistro_catalog` to `extensions/namespace-policy.json` but never mirrored it into the embedded `PRODUCT_PRIVATE_ROOTS` frozenset in `packages/maistro-ext-harness/src/maistro_ext_harness/security.py`. Fixed with a one-line mirror (commit `dec73d27da`) — the embedded boundary now equals the repository policy, no gate weakened.
- Reproduced the `formal-conformance` job locally with CI's exact steps/argv: pgvector:pg18 container on :5493, isolated venv (`uv pip install -e formal/ -e packages/maistro-core -e packages/maistro-evolve asyncpg "psycopg[binary]>=3.2" alembic aiosqlite`), `alembic upgrade head`, `pytest formal/models/ -q --timeout=300 --hypothesis-seed=0`, `scripts/extension_lifecycle_proof.py`.
- Ran the full local gate battery with CI argv (see What worked).

## What worked
- `pytest packages/maistro-ext-harness/tests -q`: **273 passed** (incl. the previously failing TestPolicySync); `packages/maistro-catalog/tests`: 43 passed; `tests/test_verify_wheel_imports.py`: 23 passed.
- `formal/models/`: **672 passed** in 90s against real pg18 — the CI job's pytest step is green at this diff; the check-m1-convergence-freeze step is the real (policy) failure.
- Gates: vulture 1195=1195 (no ledger amendment needed), radon 124=124, extension-imports ×2 ok, dependency-namespaces ok, promotion-surface ok, shipped-surface-truth `--require-clean` complete, reachability (1631 modules, 75 attributed unreachable) ok, convergence-matrix (53 subsystems) ok, suite-inventory 22/22, ruff check+format clean (8024 files), lifecycle proof PROVED 13/13 stages 62/62 checks, formal-oracle-independence OK.
- Issue DoD evidence re-verified from production code + tests: typed variables/validation (`test_template_validate_input_*`), wizard steps + render validation (`test_template_render_wizard_step*`), compatible products (`test_catalog.py:30-31,415-416`), versioning/lineage (`test_template_versioning_and_parent_lineage`), ProductFormat spec/pricing (`test_format_print_cost`…), widgets via manifest (`test_product_form_manifest`/`test_wizard_step_manifest`/`test_catalog_picker_manifest`), canonical capability refs (`test_cli_widgets_expose_capability_refs`, constants in `types.py:480-515`), dragons-new-friend YAML load (`test_load_dragons_new_friend_template`), non-book pattern same package (`test_load_jungle_coloring_template`).

## What didn't
- `check-m1-convergence-freeze.py --base 0d811a23` → rc=1: `new architecture subsystem(s) require the m1-convergence-exception label: Product catalog`. The branch adds genuinely new CONVERGENCE-MATRIX rows (confirmed vs develop base). The exception is a PR label + reviewed plan on PR #2873 — outside this lane's write authority (no GitHub mutations). Not a code defect; cannot be fixed in-tree without weakening a gate.
- `hive-conductor-e2e-ui` (npm-audit build) and pip-audit remain locally unproven (Docker UI e2e; registry outage per its own log); this diff touches no UI/hive-conductor files, so no attribution to the branch.

## What might work next
- Supervisor adds `m1-convergence-exception` (with the reviewed plan fields per `quality/m1-convergence-freeze.json` exception_policy.required_plan_fields) to PR #2873 — that alone clears the formal-conformance PR-policy step; everything else is locally proven at `dec73d27da`.
- Hosted CI re-run on this head; pip-audit is the only locally-unprovable code-side job.
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints; "renders in the shell" UI-scope owner decision (#2860/#2862); JSON exports when #2866's importer lands.
