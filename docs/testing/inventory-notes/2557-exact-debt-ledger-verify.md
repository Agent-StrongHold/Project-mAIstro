---
inventory-delta:
  tests/: +0
---

# verify-#2557 exact-debt-ledger at 651e63d4a (CI-repair round)

Verification record for lane L2557 (issue #2557 "[M3-E] Gate Project-first
Workspace architecture and production experience conformance"), CI-repair
round for the `vulture-ratchet.yml / exact-debt-ledger` required check.

## Why this round exists

The prior attempt (job `412f1d71`) died on a provider 403 before doing any
work — no commit, no validation. The `exact-debt-ledger` red on PR #2670 was
measured at head `112c46d80`, which predates the three repair commits that
already sit on this branch (`218581c56` ledger + provenance repair and gate
artifact hardening, `1be143b1f` linked-commit resolution + tree reachability,
`651e63d4a` suite-delta note). Those commits exist only in this worktree:
`origin/auto-2557` still points at `112c46d80`. This note pins the repair
verification to the branch tip `651e63d4a` with CI's exact argv.

Scope frozen: issue #2557 exit-gate verification only. No source, test, ledger
or grant edits; no GitHub mutations. No test was added or removed, hence the
`tests/: +0` delta.

## Validation executed at head `651e63d4a` (all CI-exact)

`vulture-ratchet.yml / exact-debt-ledger` steps, `RATCHET_BASE_REV=origin/develop`:

- `uv run python scripts/check-ratchet-provenance.py` — exit 0; all ten
  ratchets OK at base 2f462f5ce (merge-base with origin/develop), no
  candidate-approved expansion.
- `uv run python scripts/check-shipped-surface-truth.py` — exit 0.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — exit 0; 1208 reviewed
  identities -> 1208 findings, unclassified 0, never-allowlist 0.

M3-E exit gate (#2557):

- `uv run python scripts/check-m3e-conformance-exit.py` — exit 0, honest
  NOT-exit-ready state; six `waiting_on` entries name the owning sibling
  issues (#2553, #2558, #1048, #2554, #2551, #2549).
- Independent negative control (ledger copied to /tmp, `exit_ready` flipped
  to `true`, tree untouched): gate exits 1 with exactly 7 findings — closure
  on unsubstantiated evidence is deterministically rejected.

Adjacent suites:

- `uv run pytest tests/test_check_m3e_conformance_exit.py
  tests/test_ci_quality_split.py -x -q` — 165 passed (the CI-split fixture
  pins the `M3-E conformance exit gate` step sha in the quality-convergence
  job of `.github/workflows/quality.yml`).
- `uv run pytest tests/test_ratchet_provenance_repository.py
  tests/test_ci_vulture_ownership.py tests/test_check_vulture_baseline.py
  tests/test_check_ratchet_provenance.py tests/test_check_workflow_inventory.py
  -x -q` — 160 passed.

Repo-level gates re-run at the tip:

- `uv run python scripts/check-suite-inventory.py --suite tests/` — ok,
  7196 collected, 0 duplicates (matches the recorded inventory).
- `uv run python scripts/check-compliance.py` — exit 0.
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-reachability.py`
  — exit 0; 79 unreachable of 1563 production modules, no expansion.
- `uv run ruff check .` and `uv run ruff format --check .` — clean (driver
  checks `check-1.log`/`check-2.log` at this exact head).

## Quality / Acceptance state — measured locally; floor miss not attributable

Executed in the gate's real mode against a dedicated lane Postgres
(pgvector/pgvector:pg18 on :18457, same image and DSN shape as the CI job):

- `check-ac-state.py --run-tests --ratchet --mandate 13dd8e66` — exit 1 with
  exactly one ratchet finding: `design_coverage: 40.9414 falls below the
  floor of 45.122` (folded from the 56 banked notes at 2f462f5ce; max-fold,
  `auto-1867.json`). Every per-change mandate passes: acceptance mandate 0
  criteria touched, chain mandate 0, decision mandate 0 materially touched
  decisions.
- Control measurement of the develop base itself (`13dd8e66`, measured in a
  detached worktree with its own deps, `_measure_base` argv): identical
  totals — design_coverage 40.9414, markers_found 751, criteria_annotated
  553, specs 231. The candidate and the base are byte-equivalent on every
  AC-state input: this branch adds no ADR, spec or annotated test (verified
  via `git diff --stat origin/develop...HEAD`), so the aggregate-floor
  shortfall exists on develop and predates the branch.
- Reconciliation: banking a justified fall in `quality/ac-state-notes/` is
  ledger-edit territory outside this round's explicit permission (the brief
  permits only the vulture per-identity ledger in an exact-debt-ledger CI
  repair round), so the shortfall is recorded here rather than banked.
  The gate's own guidance applies: restore the evidence upstream or bank it
  with justification in a round that owns that ledger.

## Not locally reproduced this round

- `Coverage gate (publish-set floor + diff coverage)` — a 7-producer CI
  artifact pipeline (coverage-unit/archive/postgres/services/registry-ext/
  hive/scripts); this round's commit touches `docs/` only, so no coverage
  input moves.

Issue-wide acceptance (production browser journeys, owner-HTML fixture
matrix, composition conformance, integrated UAT) remains honestly
`exit_ready: false` in `quality/m3e-conformance-evidence.json`, blocked on
the open sibling chain (#2551-#2556, #1048, #2549, #2274, DRAFT PR #2558);
the gate enforces exactly that state and the issue stays open per its DoD.
