# Issue #2726 — bounded AC5 repair; production certification BLOCKED

## Frozen scope and salvage

Job `11c3fd0965044cc987ab4c4a39537653`, issue #2726 only. Starting HEAD:
`ac55f5760bb16d5a31631607f45946f154c4b667`; supplied comparison base:
`e074944abdf61d1b35f9e06e6a7af175a481f63f`. The dispatch snapshot was captured
at `2026-12-08T10:01:39.810267+00:00`. No live GitHub queries, merges, or remote
mutations were performed. The previous result was BLOCKED, not a sync conflict.
Initial `git log --oneline -20`, `git diff --stat`, and `git status --short`
showed committed prior work and a clean tree; nothing was discarded.
No `check-*.log` files were supplied in this job directory. Validation below
was executed locally with 1,200-second timeouts rather than inherited.

The earlier no-artifact attempts could not certify missing commercial code.
This round preserves the existing fitness/readiness tests, repairs one
reproduced defect in AC5 evidence, and does not implement other assigned lanes.
Changed-file scope: the existing graph-commercial-purity fitness module,
its new `issue-2726-from-import-purity.md` inventory note, and this record.

Correction to initial exploration: a two-dot diff against the supplied base
listed trial/qualification files as deletions, not additions. They are absent
from this HEAD. No inference about current remote integration state is made.
The previous record's nine-gap count is not reused: this run reports ten.

## Architecture and actual repair

Read repository `AGENTS.md`, Accepted ADR-081426-1f7c (Attempt mechanics only),
Accepted ADR-100826-c0e1 (Run charge identity, provider quota remains distinct),
`maistro/protocols/coins.py`, and planning `epic-2704-slices.md:302–333`.
B8 certifies an existing production path; it does not ratify trial/reward
policy or create a commercial authority. The usage-charge protocol does not
provide a referral-qualification/settlement path. No runtime, store, scheduler,
authorization boundary, migration, ledger, or grant was changed.

Reproduced defect: `_imported_modules` checked `ImportFrom.module` only.
`from maistro import referral`, `from maistro.protocols import coins`, and
`from .. import adoption` all returned zero violations. An executed Python
probe asserted three and failed. Six added parametrized regression cases
then **all failed** against the old implementation (`pytest ... -k
from_import_children -q`: 6 failed, 2 deselected).

The repair checks original non-star child names as well as resolved parents;
aliases cannot disguise a forbidden path. Explicitly exempt module members
retain the pre-existing exemption. An initial full-fitness run caught false
positives for members of `maistro.governance.promotion`; this was corrected
without exempting directly imported descendant modules. The six new cases
include allowed quota, governance-promotion, and coinswarm imports. Existing
planted-import and real-tree tests remain intact.

This is a conservative static import-name guard, not proof about re-exported,
dynamic, or transitive dependencies. It is not production E2E certification.
The readiness test likewise detects vocabulary, not ratification or behavior.

## Executed acceptance evidence

Production code is unchanged from the exact starting HEAD. A fresh pathlib
survey inspected **1,395** `.py`, `.ts`, `.tsx`, and `.sql` files under
`packages/*/src` and `packages/hive-conductor/backend`, excluding tests,
node_modules, and caches. Each of `referral`, `reward_eligib`,
`qualifying_payment`, `settle_referral`, `trial_entitlement`, `paid_activation`,
`tenant_opt_out`, and `full_month` matched **zero** files. All **81** migration
files matched zero instances of `referral|trial|reward|payout`.

Read production router registration at
`packages/maistro-server/src/maistro_server/main.py:1061–1103` and
`packages/hive-conductor/backend/main.py:399–505`, including optional feature
mounts: neither composes the adoption/referral funnel. There is no local
commercial production path to drive for the following criteria.

| Criterion | Evidence / verdict |
| --- | --- |
| AC1: no reward before a full paid month, production E2E | **UNVERIFIED**: no qualification or payout path; no production E2E executed. |
| AC2: no duplicates under concurrency/replay | **UNVERIFIED**: no referral settlement adapter/endpoint to exercise. |
| AC3: self-referral, refunds, chargebacks, early cancellation | **UNVERIFIED**: no attribution, qualification, or reversal path. |
| AC4: tenant opt-out respected | **UNVERIFIED**: no integrated commercial-promotion policy boundary. |
| AC5: exact evidence/economics, no graph-runtime commercial dependency | Exact candidate and commands recorded; static direct-import guard passes with six additional regression cases. Economics, privacy-safe conversion reporting, authoritative commercial-ledger integration, and dynamic/transitive dependency behavior remain **UNVERIFIED**. |

The definition of done (merged production path and executable positive and
negative production tests) remains **UNVERIFIED**. Passing fitness tests
cannot satisfy it.

## Validation results

- `uv run ruff check .` — PASS, all checks passed.
- `uv run ruff format --check .` — PASS, 7,773 files already formatted.
- `uv run pytest packages/maistro-core/tests/fitness -x -q --timeout=30` —
  PASS: **56 passed, 1 xfailed**. Warnings: existing pytest-asyncio fixture-loop
  default deprecation and anyio CallSpec2 deprecation.
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_certification_readiness.py
  -k surface_exists --runxfail -q --tb=short` — **FAIL as expected**:
  1 failed, 1 deselected; ten missing-surface/ADR diagnostics. This is
  explicit blocker evidence, not a passing acceptance test. The existing
  expected-failure marker was not changed.
- `uv run python scripts/check-suite-inventory.py` — PASS: 21 suites,
  39,769 unique identities, zero duplicate evidence; new delta **+6**.
- `uv run python scripts/check-test-duplicates.py` — PASS: 1,952 files,
  zero byte-identical groups.
- `uv run python scripts/check-doc-links.py` — PASS: zero broken links.
- `git diff --check` — PASS.

Checkpoint: checked 1 issue, done 0 issues, skipped 0, blocked 1; one bounded
AC5 detector repair completed. Next: supply a candidate with the integrated
B1–B7 production path and ratified D1–D4 contracts, then certify the actual
boundary, concurrency/replay, reversals, opt-out, and privacy-safe economics.
Do not redispatch solely because this evidence record changed.
