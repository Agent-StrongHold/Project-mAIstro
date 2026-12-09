---
inventory-delta:
  packages/maistro-server/tests: +2
---

# #2726 — default HTTP worker-state replay certification

## Scope and independently reproduced gap

Starting candidate `3dd3584ff3a8aac64903265ef0d0a1ef2fbb454c`, frozen base
`264f637d84ac4a387a864a3836bf8eba1b32a104`. The incoming worktree was clean;
all prior work was preserved. No develop refresh or re-pin was needed.
The supplied job directory contained no driver `check-*.log` files, so results
below are direct executions, not inherited verification claims.

The existing core reproductions inject the canonical-event decision adapter.
The HTTP reporting tests covered only sequential replay against one worker's
in-memory state. New parametrized integration test:
`test_ac2_http_acceptance_replay_counts_one_conversion_across_workers` in
`packages/maistro-server/tests/api/test_adoption_b8_certification.py`:

- **same-worker**: production router/service/logging sink, fake provisioner;
  two replays return the exact original decision, one provision call and one
  `trial_accepted` fact. Positive control.
- **fresh-worker**: after a successful acceptance and local replay, select a
  fresh pair of the production module-global settlement/decision stores and
  register the same settlement. Its receipt token and decision identity match
  the original, but another HTTP acceptance invokes provisioning again and
  emits another conversion fact. **Executed before marking: 1 failed,
  1 passed**, with `(2, ['trial_accepted', 'trial_accepted'])` instead of
  `(1, ['trial_accepted'])` at the acceptance assertion. Only this parameter
  carries a strict xfail; run with `--runxfail` to expose the failure.

This models independent worker **object state**, not a real multi-process
restart or persistent-backend recovery. The fake provisioner returns a fixed
Workspace id, so it proves repeated provisioning calls and conversion
counts, not two distinct persisted accounts or any ledger credit. Settlement
registration is explicitly replayed on the second worker; the capability is
not assumed to resolve there without registration.

No production behavior, authority, grant or ledger is changed. A new durable
store/claim would cross dependency-owned work (#2725/#2714/#2723), so B8 records
the executable gap rather than inventing another authority. ADR-019 and
ADR-081226-a66b remain governing; Proposed D2/D4 are not ratified here. This
extends AC2 failure evidence; it does not complete certification.

## Validation

- Baseline server adoption suites: **20 passed** before the new test.
- Initial broader core invocation included the nonexistent path
  `packages/maistro-core/tests/workspaces/test_referral_attribution.py` and
  exited **4**, with no tests run. That path is **not found; skipped**;
  no replacement suite is guessed. The B8 attribution cases are already
  included in the known certification file.
- `uv run pytest packages/maistro-core/tests/referral
  packages/maistro-core/tests/adoption
  packages/maistro-core/tests/fitness/test_m7_certification_readiness.py
  packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py
  packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py
  packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py
  packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py
  -x -q`: **140 passed, 5 xfailed**.
- `uv run pytest packages/maistro-server/tests/api/test_adoption_api.py
  packages/maistro-server/tests/api/test_adoption_b8_certification.py -x -q`:
  **21 passed, 1 xfailed**.
- `uv run pytest
  packages/maistro-core/tests/fitness/test_m7_certification_readiness.py
  packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py
  packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py
  packages/maistro-server/tests/api/test_adoption_b8_certification.py
  --runxfail -q`: **6 failed, 45 passed**, exit 1. The five prior failures
  (readiness, three provision-side duplicates, cancellation-policy divergence)
  plus the newly reproduced fresh-worker HTTP duplicate; no other failures.
- `uv run ruff check .`: pass. Initial `uv run ruff format --check .`
  reported one assertion layout; corrected without changing its behavior.
  Final re-execution of both Ruff commands and `git diff --check`: **pass**
  (7,869 Python files formatted). Server adoption suites re-executed after
  formatting: **21 passed, 1 xfailed**. Doc links rechecked: **0 broken**.
- All seven `uv run python scripts/<gate>` commands exit 0:
  `check-contract-markers.py`, `check-doc-links.py`, `check-merge-markers.py`,
  `check-reachability.py`, `check-suite-inventory.py`,
  `check-test-duplicates.py`, `check-backlog-consistency.py`.
  Inventory gate collects **40,297** unique identities across 21 suites,
  no copied evidence. No baseline/grant edit.
- Logs for these direct executions: job
  `/home/dev/maistro/jobs/0b247ec7c5f94fe985d6b085d38e7aac/worker-*.log`.

Inventory delta is two collected parametrizations (one passing control, one
strict expected failure), not two passing ACs.

## AC-by-AC disposition

- **AC1**: evaluator pre-month refusals and exact-exclusive-boundary positive
  test pass, as does HTTP/test-fed-billing composition. Production
  billing-to-credit E2E remains **UNVERIFIED**: source search finds
  `evaluate_referral_qualification` only in its definition and package
  re-export (`qualification.py:614`, `referral/__init__.py:32`). The default
  HTTP provisioner remains `None` (`api/adoption.py:164-172`).
- **AC2**: sequential replay/attribution/record-identity positives pass; four
  provision/reporting duplicates now reproduced (three core, one HTTP).
  **FAIL**, no money-settlement exactly-once claim.
- **AC3**: self-referral on memory/SQLite, refunds and chargebacks before/after
  evaluator vesting pass. Early-cancellation policy disagreement reproduced
  with `--runxfail`; D2 remains Proposed (`ADR-120826-5aba:6`). Actual ledger
  reversal remains **UNVERIFIED**.
- **AC4**: supplied `off` mode blocks offers/acceptance at service and HTTP
  seams. Tenant-policy-sourced E2E remains **UNVERIFIED**; no tenant policy
  authority matches the production scan. This is not permission to add one
  under B8.
- **AC5**: AST/import-closure and ownership/commercial-boundary gates pass;
  privacy-safe HTTP facts and evaluator discount behavior pass. Realized
  referral cost/reward credits remain **UNVERIFIED**; the economics recorded
  in the main evidence file are Proposed policy, not measured ledger amounts.

**BLOCKED**. Checked: 1 assigned issue; done: 0 full certifications; skipped:
0 assigned issues; one invalid auxiliary suite path skipped. The independently
solvable artifact is HTTP replay coverage and exact evidence, not completion
of the dependency-owned commercial path. Next: existing authority owners
resolve durable provisioning/wiring, settlement, tenant policy and ratification;
then run all six expected failures unmasked before claiming certification.
