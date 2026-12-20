## What I tried
- Frozen scope: issue #2866 at assigned head a441d7c36e, assigned base 0857318467063b6aff2433620cc0b0e6d7afc84a (resolved). Initial tree clean; no salvage patch needed. No network/ref/GitHub mutations.
- Read git log/diff, repository instructions, prior retrospective, supplied dispatch context, accepted ADR-081226-69ee/9944 and ADR-120326-b51e, existing service/routes/tests and +34/+4 inventory notes.
- Changed only VALIDATION-2866.md and ATTEMPT-RETRO.md. No tests added/removed/renamed; inventory notes unchanged.
- Instead of another unchanged full-battery cycle, audited the expanded 2026-12-19 acceptance criteria and fault-injected template persistence through the real importer.
## What worked
- Focused validation: `uv run pytest packages/hive-conductor/backend/tests/test_workspace_patterns.py packages/hive-conductor/backend/tests/test_module_registry.py -x -q`: 103 passed in 4.96s.
- `uv run ruff check .` passed; `uv run ruff format --check .`: 8042 files already formatted; `git diff --check` clean.
- `uv run python scripts/check-suite-inventory.py`: 21 suites match, 41692 unique identities. API-route-contracts: 366 handlers, zero canned. Route-permissions: 43 declared, none new.
- A store subclass raising from put() demonstrated a real late-failure defect: production import saves composition before filing the template. Existing isolation fixture restored probe stores afterward.
- VALIDATION-2866.md now maps every original and expanded criterion to actual executed evidence or explicit UNVERIFIED status; earlier external-only claims are superseded.
## What didn't
- No driver `check-*.log` files supplied; no driver results adopted.
- Actual BookMaker import: "UnknownPackage: pattern 'workshop.bookmaker' requires package 'canvas.studio', which is not registered".
- Fault injection: "injected template persistence outage" then "before_revision=0, after_revision=1, leaked_regions=['studio.board', 'studio.note'], records=0". Atomic import criterion fails at workspace_patterns.py:858/875/898.
- Existing green tests do not establish YAML/native snapshots, secure preview/assets, atomic recovery, nested revisions, two PostgreSQL nodes, different local Bindings, restart scenarios, real Canvas/HITL/PDF, visual/consent behavior. These remain incomplete or UNVERIFIED.
- Canonical core maistro/workshop paths cited in expanded issue text are absent at this head. No unsafe substitute importer, alternate authority or pretend transaction was introduced.
## What might work next
- Repair atomic import under the existing durable transaction boundary; add template-write and record-write failure, retry and restart tests plus inventory delta. Reordering independent writes merely moves the defect; compensation alone does not prove crash atomicity.
- Implement expanded format/preview/snapshot portability in the canonical importer and verify on two clean PG-backed nodes with different approved Bindings.
- Obtain owning module/shell implementations, then prove BookMaker import, five approvals, durable PDF, lossless separate-node re-import and canonical-state visual/consent behavior.
- Checked 1 issue; done 0 full implementations; skipped 0; errors 1 reproduced atomicity defect. Verdict NEEDS-REPAIR. Do not rerun the same unchanged battery as a substitute for repair.
