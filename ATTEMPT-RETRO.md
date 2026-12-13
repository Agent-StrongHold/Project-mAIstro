# ATTEMPT RETRO — issue #2861 (Workshop core protocols), lane L2861, salvage round at 3e0419262db7

## What I tried
- Salvage round: previous writer left 5 uncommitted files under `packages/maistro-core/src/maistro/workshop/` (importer host="home" for layout regions; runtime `compose_adaptive` binds `expected_revision` to the composed-from revision; sqlite `save_layout` BEGIN IMMEDIATE transaction matching its own docstring contract; pg `save_layout` transaction-scoped advisory lock per scope; in-memory stores deep-copy + `version_sort_key` latest). Backed up first (`/home/dev/maistro/jobs/171aaaa21f584774b01c9b9e1abf364d/incoming-2861-uncommitted.patch`), validated, then committed as 621a48e361.
- One defect found and fixed in the salvage: pg_store.py failed `ruff format` — formatted, then full `ruff format --check .` green (7982 files).
- Re-ran the driver's 7 checks myself plus deeper acceptance evidence: independent runtime probe (six `runtime_checkable` protocols isinstance-pass, unknown widget → closed-reason unavailable, host-mismatch distinct, pinned preservation, stale-revision conflict, agent-pin refusal, byte-stable import/export round trip, durable SQLite twin); real-PostgreSQL conformance run in a dedicated throwaway pg18 container (`MAISTRO_REQUIRE_PG_LEGS=1`, port 15945): 166 passed / 0 skipped.
- Probed 3 times to fix my own probe bugs (runtime_checkable attr, `wi-` instance-id rule, `PackageRequirement.range_spec` required) — all product-side, none in the tree.

## What worked
- All 7 driver checks green at this head: ruff check, ruff format --check, focused conformance+consumer+manifest pytest (137 pass / 29 PG skips), hive `test_module_registry.py` 66 pass, suite inventory ok both suites (core 20978 / hive 5550 ids).
- Full `packages/maistro-core/tests`: **19520 passed / 1449 skipped / 9 xfailed** — exactly the implementer's recorded numbers.
- vulture per-identity ledger green at CI argv (`check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`): 1195 findings, unclassified 0.
- Durable-table inventory ok (139 tables incl. the 3 workshop tables); mypy maistro-core clean (927 files; only the known pre-existing env-only `maistro_bootstrap.cli` import-not-found in an untouched file).
- AC evidence: AC-1 protocols in `maistro.protocols` + runtime_checkable + conformance over memory/sqlite/pg (pg legs real, not skipped); AC-2 manifest `ui` closed vocabulary via 8 pipeline tests + hive vocabulary pin; AC-3 ADR-121326-2861 §3 documents the generalization with no parallel authority (hive `services.home_layouts` stays the host impl until #2862); AC-4 `populate_widget_registry` from mounted manifests before render + honest unavailable states, proven in consumer tests and my probe.

## What didn't
- Nothing product-side failed this round. The only failure was formatting (pg_store.py) in the inherited uncommitted work, fixed by formatting.
- The prior verifier's job dir (`5f721f0e…`) holds its check-*.log files, not this job's dir; its MERGE-READY verdict was fast-path deterministic-only (LLM review skipped), so I re-derived acceptance firsthand rather than trusting it.

## What might work next
- #2862 (shell/host split): wire `services.home_layouts` onto `WorkspaceLayoutStore` so the protocol gains a production consumer; the re-export site is `maistro.workshop.__init__`.
- Conformance CI job: add a pg service container so the 29 PostgreSQL nodes stop skipping on PRs (PG legs proven here by execution).
- #2866 pattern schema: extend `WorkspaceTemplate` (package availability, host-version compat, graph replay) rather than replace it.
- Merge-queue note: "DevSkim: queued" was the only listed gate state — no named failing gate to repair; the two-merge vulture wall does not bite here (no new identities introduced).
