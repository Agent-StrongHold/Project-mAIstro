# Pinned-Run upgrades, rollback and revocation: execution record (#3140)

Issue: [#3140](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3140)
"Stage plugin upgrades, rollback and emergency revocation for pinned Runs".
Parent epic #3121; governing design
[ADR-121926-b398](../adr/ADR-121926-b398-version-pinned-operations-and-portable-project-configuration.md)
and [SPEC-121926-0ee9](../specs/SPEC-121926-0ee9-export-rebind-upgrade-revoke-and-roll-back.md)
(AC-3, AC-4). This record is the issue's fifth criterion — the exact
revision, the entrypoints exercised, the commands, their results, and the
exclusions. It claims nothing it did not run.

## Revision

- Code revision: `3c3868af1ac17881ff260c42ae2ef460250899d8` on
  `auto-3140-3140-stage-plugin-upgrades-rollback-and`, over develop base
  `a2d6ae9cb11ac42732b809d9faa7c58a61f70ec9`. The final commit on the branch
  adds only this record and `ATTEMPT-RETRO.md`.
- Backend: in-memory lifecycle store (`InMemoryExtensionStore`) through the
  production `ExtensionInstallService`; the HTTP cases drive the real
  `maistro_server.api.extensions` router through FastAPI's `TestClient`.
  No PostgreSQL-backed lifecycle store exists yet (the activation store is
  process-lifetime by design, as the lifecycle proof's restart note says);
  the B1 SQLite registry is exercised by the proof's `durable-restart` stage.
- Fixture identities: publisher `acme` (Ed25519 trust claim `key-1`), org
  `org-1`, Workspaces `ws-1`/`ws-2`, extensions `acme.chart_tools`,
  `acme.lib`, `acme.reports`, `acme.sheets`, `acme.future`, `acme.denied`,
  `acme.revoked`, `acme.elsewhere`; payload digests are SHA-256 of
  `extension-payload-v{0,1,2,3}`.
- Package versions: the uv workspace lock (`uv sync --locked --extra dev`),
  Python 3.12, pytest 9, FastAPI/pydantic as locked.

## Entrypoints exercised

| Entrypoint | Kind | Exercised by |
| --- | --- | --- |
| `ExtensionInstallService.preview_upgrade` | service | `TestUpgradePreview` (5), HTTP `POST /extensions/upgrade-preview` |
| `inspect` → `authorize` → `install` (staging, refusal, failed activation) | service | `TestStagedUpgrade` (3) |
| `bind_run` / `resolve_run` / `release_run` | service | `TestPinnedRunUpgrades` (6) |
| `revoke` | service, HTTP `POST /extensions/installations/{id}/revoke` | `TestRevocation` (6), `TestPinnedRunUpgradeRoutes.test_revoke_overrides_the_pin_and_is_audited` |
| `rollback` with a revoked candidate or target | service | `TestRollbackAfterRevocation` (3) |
| `remove` with dependents; `dependents` | service, HTTP `POST /extensions/installations/{id}/remove` | `TestUninstallReportsExactDependents` (3), `test_uninstall_is_refused_with_the_exact_dependents` |
| `scripts/extension_lifecycle_proof.py` | CLI (`--out`) | `test_lifecycle_proof.py` (22), run directly below |

## Commands and results

Run from the worktree root with `uv run` (`UV_NO_SYNC=1` after a
`uv sync --locked --extra dev --package maistro-workspace --package
maistro-server`, so the server package is importable).

| Command | Result |
| --- | --- |
| `uv run pytest packages/maistro-core/tests/extensions/test_pinned_run_upgrades.py` | 26 passed |
| `uv run pytest packages/maistro-core/tests/extensions/test_lifecycle_proof.py packages/maistro-core/tests/extensions/test_post_install_lifecycle.py packages/maistro-core/tests/extensions/test_install_lifecycle.py` | 93 passed |
| `uv run pytest packages/maistro-core/tests/extensions packages/maistro-server/tests/api/test_extensions_api.py packages/maistro-server/tests/api/test_extensions_policy_api.py packages/maistro-server/tests/api/test_extensions_health_api.py` | 1454 passed, 5 skipped (the pre-existing scaffold e2e opt-in; no case of this change is skipped) |
| `uv run pytest packages/maistro-server/tests/api/test_extensions_api.py` | 28 passed |
| `uv run python scripts/extension_lifecycle_proof.py --out /tmp/lifecycle-lineage` | `PROVED: 13/13 stages, 64/64 checks` |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 5071 files already formatted |
| `uv run mypy <the eleven package src dirs from AGENTS.md>` | `Success: no issues found in 1286 source files` |
| `RATCHET_BASE_REV=origin/develop uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | ok, 1256 → 1256 identities |
| `uv run python scripts/check-radon-baseline.py` | ok, 122 → 122 C-or-worse blocks |
| `uv run xenon --max-absolute B --max-modules B --max-average A -i third_party <CI package list>` | 122 block violations, all pre-existing and none in a touched file |
| `uv run python scripts/check-shipped-surface-truth.py` | complete (the two new write routes are classified) |
| `uv run python scripts/capture-baseline-provenance.py --mode verify` | verified after `--mode capture` (new production module `extensions/upgrade.py`) |
| `uv run python scripts/check-reachability.py`, `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`, `check-route-permissions.py`, `check-suite-inventory.py`, `check-doc-links.py`, `check-contract-markers.py`, `check-model-egress.py` | all ok; 21 suites match the inventory (deltas +26 core, +3 server) |

Mutation check (each applied, observed to fail, then reverted before the
commit): disabling the uninstall dependents gate fails 6 tests (2 new unit
cases and 4 proof cases); not voiding Run bindings on revoke fails the
stale-handle case; not refusing a revoked binding on resolve fails 2 cases;
re-binding an already-bound Run fails exactly
`test_no_completed_write_is_replayed_the_binding_identity_never_changes`.

## Acceptance criteria → evidence

- **Pause on v1, activate v2, resume v1, revoke a pinned version, then roll
  back.** `test_new_admissions_switch_and_the_paused_run_keeps_v1`,
  `test_revoking_the_version_a_run_is_pinned_to_rejects_the_stale_handle`,
  `test_rollback_skips_the_revoked_version_and_lands_on_a_compatible_one`,
  and the HTTP revoke case.
- **No completed write is replayed.** Proven at this owner's seam:
  `test_no_completed_write_is_replayed_the_binding_identity_never_changes`
  (the derived binding id, verified digest and install are byte-identical
  across admission → upgrade → restart → resume; a bound Run is never handed
  a second binding). See exclusions for the Attempt-level half.
- **A failed activation keeps the old version available.**
  `test_failed_activation_keeps_the_old_version_available`.
- **Uninstall reports exact dependents.**
  `test_remove_lists_every_saved_and_active_dependent_exactly`,
  `test_only_live_records_whose_range_matches_are_dependents`,
  `test_released_or_voided_runs_are_not_active_dependents`, the HTTP 409 case,
  and the proof's `remove-refused-while-a-saved-definition-requires-the-version`.
- **Record the exact revision, entrypoints, commands, results, exclusions.**
  This document.

## Exclusions and residual gaps

- **Attempt-level replay is not re-proven here.** That a resumed Run does not
  re-execute a completed Attempt or effect is owned by the durable-runs spine
  (`maistro.graph.durable_runs`, `maistro.runs.recovery`), unchanged by this
  slice. This slice guarantees the stable identity that spine's idempotency
  keys derive from.
- **Run admission wiring is not in this slice.** `bind_run`/`release_run` are
  the seams the canonical admission path (`maistro.runs.admission`) will call
  before first use and on completion; until that wiring lands they are
  declared on the core vulture whitelist, exercised by the suites above.
  Without it no production Run is bound today, so `remove` reports saved
  definitions but no active Runs in production until the wiring ships.
- **No two-node import/export.** SPEC AC-1/AC-2 and the two-node version
  switch belong to #3139.
- **No durable lifecycle store.** Bindings live with the activation records
  in the process-lifetime store; the restart case proves a new service over
  the *same* store resolves the identical selection, not survival of a
  process crash.
- **`check-ac-state.py --run-tests --ratchet` reports a pre-existing floor
  undercut on develop** (`design_coverage: 42.2035 falls below the floor of
  46.3207`). This branch changes no ADR or spec (`git diff --name-only
  origin/develop -- docs/adr docs/specs` is empty); the mandate section
  reports 0 criteria touched and 0 unproven-undeclared.
