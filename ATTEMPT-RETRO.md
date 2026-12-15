# ATTEMPT-RETRO — #2882 verify+repair round 4 (L2882): CI coverage-gate timeout repaired, acceptance re-proven at final head

## What I tried
- Round-4 verify lane at exact head `724272aab251`. Driver `check-*.log` files WERE present this time (prior rounds' complaint resolved): uv sync, ruff check, ruff format, targeted pytest 80 passed/11 skipped, suite-inventory ok — all green.
- "Previous block" (develop sync conflict) confirmed already resolved: `330ca84812cf0ec04d6b28044772de45d4030ffd` is an ancestor of `724272aab251`.
- Issue acceptance re-proven first-hand: delegation suite `packages/maistro-core/tests/workspaces/test_workshop_agent_delegation.py` **36/36, 0 skips** across memory+SQLite+PostgreSQL legs on real PG 18 (`maistro-2882-pg` :5482, DB `maistro_test`, alembic head `077` = this issue's own migration `077_workshop_agent_delegation_grants.py`); + `test_sqlite_alembic_schema_parity.py` + `test_recovery_wakeup.py` with `MAISTRO_REQUIRE_PG_LEGS=1` = **91 passed** — identical to round 3.
- CI gate repair (named red: `coverage (root gates tree)`, run 49487833990 job 152346819313): local timing showed `test_the_registered_production_inventory_verifies` at **19.05s** against the leg's `--timeout=30` (CPU-bound walk of 1633 production modules; CI runners ~2–3x slower). Marked it and the same-walk `test_cli_verify_mode_is_green_on_the_production_tree` `@pytest.mark.timeout(180)` — same bound/comment shape as `tests/test_check_reachability.py::180`.
- Ran the FULL root gates tree locally at CI's exact command (`MAISTRO_PROD_PROBE_DOCKER=0 RATCHET_BASE_REV=origin/develop uv run coverage run --append --branch --source=scripts -m pytest tests/ tests/test_model_check_consumer_claim.py packages/maistro-core/tests/extensions/test_lifecycle_proof.py --timeout=30 -q`): pre-fix **1 failed** — `test_check_model_egress.py::test_the_shipped_inventory_matches_the_shipped_code` timed out at the cap traced (>30s; 13s untraced) — plus a `--timeout=1` marker-precedence probe surfaced `test_discover_sites_surfaces_reachability_classes_from_the_shipped_tree` at ~18.5s traced (1.6x margin). Marked both 180 as well; committed `9b5ef88a18` (4 markers + stated-margin comments, zero assertion changes).
- Post-fix re-run of the identical full leg: **7396 passed / 144 skipped / 0 failed** (28m52s). Vulture CI argv (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) 1195→1195 exit 0; ruff check+format green; suite-inventory ok (21 suites, byte-exact — markers add no node IDs, no inventory note owed).

## What worked
- Running the named gate locally end-to-end before believing the truncated CI log: it exposed a second marginal egress walk CI happened to pass on its runner; both now carry stated margins instead of rediscovering them per runner.
- `--timeout=1` probe proves marker precedence (19s marked tests pass a 1s cap) — the fix is structural, not a hope.
- Acceptance evidence held unchanged: the fix touches only two `tests/` files unrelated to delegation.

## What didn't
- Hosted CI still cannot be triggered from this lane (no push/PR mutations permitted), so integration-scope jobs (docker-build, hive-conductor-e2e, wheel-imports, coverage publish-set floor) remain proven locally only.
- `maistro_server/main.py:772` still constructs `RunStoreBoundary` without `grant_store` — HTTP-level delegated admission stays fail-closed by design until consumer slice #2870 wires it; boundary-level conformance (3 stores) remains the proof of "canonical admission accepts".

## What might work next
- Hosted CI run on `9b5ef88a18` to confirm the root gates tree job and the downstream Coverage gate go green on real runners.
- Consumer slice #2870 wires the grant store into `RunStoreBoundary` (`maistro_server/main.py:772`) and hive-conductor's construction sites, then demonstrates a real HTTP-level delegated admission.
- Prior rounds' retros preserved in `65fe25650e` and in the round-3 retro appendix.
