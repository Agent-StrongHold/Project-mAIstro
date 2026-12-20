# ATTEMPT RETRO — lane L2935 (slice #2935: verify Entra JIT provisioning + persistence/inspection dispositions)

## What I tried
- Recovered slice scope from retired ledger `docs/planning/epic-20-slices.md` (git history @341c949162; file no longer on develop): 4 acceptance criteria covering #492 JIT, #65 backlog inspection, #333/#1179 persistence health, #1135/#1178 single-writer, residuals via Slice 5 (#2936).
- Read production code: `packages/hive-conductor/backend/services/entra_jit.py` (provisioner + Graph resolver), `services/entra_entitlements.py` (policy engine, `SSOManagedEntitlements`), `services/oauth_login.py` (JIT wired at line 616 in `authenticate()`; only fires when `user_id is None`), `config.py` (JIT settings validation).
- Ran anchors: 4 Entra test files → 79 passed; `test_backlog_authority_flip.py` + `test_backlog_routes.py` + `test_persistence_health.py` → 61 passed; `test_foundation_reactor_state.py` → 7 passed; full `packages/hive-conductor/backend/tests` → 5682 passed, 126 skipped (6m13s).
- Ran `uv run ruff check .` (passed), `ruff format --check .` (5066 files formatted), `scripts/check-suite-inventory.py` (exit 1 — environmental).
- Driver checks: manifest `"checks": []`, no check-*.log files in job dir — no deterministic checks were run by the driver; all validation executed by this attempt.
- No tree edits needed: no new tests, no repair; committed only this retro.

## What worked
- Slice acceptance fully provable from reachable production behavior: JIT admission tested through the real FastAPI login seam (`TestClient(app)` → `/v1/auth/oauth/entra/start` → callback) with real settings validation; audit provenance (`policy_version`, `matched_group_ids`, `membership_source`) asserted on the real audit store (test_entra_jit_provisioning.py:343-351); durable-link race recovery exercised against a real SQLite `PersistedStore` (:803-878); identity link survives file-level state backup/restore (test_entra_identity_durability.py).
- "No silent revocation" holds structurally: provisioner runs only for unlinked identities, never mutates existing accounts; KNOWN-GAPS.md:368-381 dispositions the reconciliation deferral with the `SSOManagedEntitlements` seam named; release-notes text matches.

## What didn't
- `scripts/check-suite-inventory.py` exits 1 here: extension suites (`extensions/reference-greeter`, gallery packs, `packages/maistro-ext-harness/tests`) fail collection with `ModuleNotFoundError: No module named 'reference_greeter'` — extension deps are not in the `--extra dev` sync. Pre-existing environmental condition (worktree diff vs base is empty), unrelated to this slice; CI installs those groups.
- `uv run pytest` from `packages/hive-conductor/backend/` fails with a hatchling editable-install error ("Dev mode installations are unsupported when any path rewrite..."); must run `uv run` from the worktree root.
- Guessed gate `scripts/check-known-gaps-consistency.py` does not exist; skipped (recorded, not chased).

## What might work next
- Slice 5 (#2936, epic-20-d5-product-truth-semantics) owner: append an explicit JIT-reconciliation row to the deferral log (KNOWN-GAPS.md entry is the operative disposition; the retired ledger table never gained one).
- To make `check-suite-inventory.py` runnable in worktrees, document/sync the extension dependency groups (e.g. a documented `--extra extensions` leg or explicit suite skip contract).
- For #492's remaining deferral, the seam is already named: ship `SSOManagedEntitlements`-provenance persistence + reconcile-on-login per KNOWN-GAPS.md before advertising group removal as revocation.
