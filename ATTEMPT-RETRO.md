# ATTEMPT RETRO — issue #2861 (Workshop core protocols), lane L2861

## What I tried
- Resolved the preserved develop sync conflict (`ATTEMPT-RETRO.md`), committed merge of `f5bf1e6b1d`, fetched and merged `origin/develop` (`48254f8d24`), and verified `quality/*.json` against `origin/develop`.
- Reproduced all 10 failed PR #2874 CI checks locally and fixed every root cause without weakening gates or amending ratchet ledgers:
  - Enumeration coverage + `exact-debt-ledger`: added `maistro.workshop` to `CORE_PUBLIC_SURFACE` in `scripts/verify-wheel-imports.py`.
  - Contract markers + `exact-debt-ledger`: added module/function `@pytest.mark.contract("boundary"|"behavioral")` markers on tests cited by `ADR-121326-2861`.
  - Radon + Xenon: refactored `manifest.py` (`_parse_ui`, `_parse_ui_contribution`) and `runtime.py` (`compose_adaptive`) below CC 10; also aligned manifest `ui` widget/view id max length to 64 chars (Codex P2 #7).
  - Pyright: added `parse_host_surface()` in `workshop/model.py` and used it in `registry.py`, `sqlite_store.py`, and `pg_store.py` (0 pyright errors in all touched files).
  - Formal conformance (`check-m1-convergence-freeze.py`): documented `M1 product-local projection: Workspace` (and `Template` on `*TemplateStore`) on the 8 workshop store/protocol classes.
  - Acceptance state (`check-ac-state.py`): added `**AC-1**..**AC-4**` and `ac-modules:` to `ADR-121326-2861`, marked tests with `@pytest.mark.ac(...)`, and made `tests/conformance/_legs.py` honor `MAISTRO_TEST_PG_DSN` alongside `MAISTRO_TEST_DATABASE_URL` so PG legs run in `quality-acceptance`.
  - Coverage gate: added `test_workshop_conformance.py` to `coverage-postgres` in `.github/workflows/quality.yml` (+ updated `tests/fixtures/ci_quality_obligations.json`), added boundary-model and >64-char id tests (+2), and recorded `docs/testing/inventory-notes/2861-ci-gate-repair-and-model-bounds.md`.

## What worked
- `check-ratchet-provenance.py` (all 9 delegated ratchets), `check-shipped-surface-truth.py --require-clean`, and `check-vulture-baseline.py` (CI argv: 1196 -> 1195, 0 unclassified) all exited 0.
- `check-radon-baseline.py` (124 -> 124, 0 new), `xenon` (0 workshop/manifest findings, 0 module/avg violations), `check_enumerations.py`, `check-contract-markers.py`, `check-m1-convergence-freeze.py --base origin/develop`, `check-formal-oracle-independence.py`, `check-durable-table-inventory.py` (139 tables), `check-doc-links.py`, and `maistro-registry validate --strict` all exited 0.
- `ruff check .`, `ruff format --check .`, `mypy --strict` (12 touched files, 0 errors), and `pyright` (0 errors on all touched files) all passed.
- Real PostgreSQL 18 runs: 168/168 passed (`MAISTRO_REQUIRE_PG_LEGS=1`) with `check-diff-coverage.py --base origin/develop` passing all 13 measured files (>= 90% lines / >= 80% branches); `ac_outcome_plugin` with `MAISTRO_TEST_PG_DSN` only passed 111/111 (`ADR-121326-2861/AC-1..AC-4` all `reachable`, `run_mandate` rc=0).
- `check-suite-inventory.py` matched `maistro-core` (21080), `hive-conductor` (5550), and `tests/` (7379); 248 passed across hive module registry, CI split, coverage topology, and durable-table tests.

## What didn't
- Full-repo `pyright` reported 24 vs baseline 23 locally because this worktree venv (`--extra dev`) omits `maistro_bootstrap` (`cli/_install.py:19`, untouched; CI installs `--all-extras`); 0 errors in any touched file.
- Hosted `DevSkim: queued` and full multi-producer CI coverage merge could not be executed locally.

## What might work next
- Re-run hosted CI on PR #2874 at this head to verify all 10 previously failed checks plus `DevSkim` turn green.
- Follow-up #2862 (shell/host split): wire `services.home_layouts` onto `WorkspaceLayoutStore` so the protocol gains a hive production consumer.
