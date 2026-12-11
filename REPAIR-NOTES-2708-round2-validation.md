# Repair notes — #2708 round 2: validation gates green

Branch `auto-2708-2708-decide-trial-duration-complimentary-credits`, starting head
`723a8129de2a` (unchanged), develop base `157f1360dd2e`. The prior round died on a
provider 404 before doing any work; its recorded validation failure was the driver's
`check-4.log` (`scripts/check-suite-inventory.py`). This round reproduced every gate
locally and repaired the three that failed. No production behavior changed.

## Failures found and fixed

### 1. `check-suite-inventory.py` — delta recorded against a suite with no recipe (the recorded failure)

`docs/testing/inventory-notes/trial-policy-config.md` recorded its delta against
`packages/maistro-core/tests/policy`, which names no entry in `RECIPES` — the gate
fails closed on exactly that ("recorded suites with no collection recipe"). The
gated suite is the parent `packages/maistro-core/tests`; pytest collects
`tests/policy/` recursively beneath it. The note's delta key now names the parent
suite (+38, the `test_trial_policy.py` count; the directory's other 12 tests are
the pre-existing `test_sequence_policy.py`), and the note explains the rule so the
bogus key is not reintroduced.

Evidence: `uv run python scripts/check-suite-inventory.py` → exit 0, "ok: 21
suite(s) match the recorded inventory" (39,797 collected node IDs, 0 duplicate
evidence). Parent-suite run collects 19,983 and matches.

### 2. `check-vulture-baseline.py` — 9 new unbanked identities in the new module (found by this round's scan, CI args)

`uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
--exclude '*/third_party/*'` reported 6 `pydantic-declarative-field` +
3 `core-public-api-surface` NEW identities in `maistro/policy/trial.py`:
`complimentary_credits`, `per_run_cap`, `restricted_model_tiers`,
`conversion_window_days`, `identity_id`, `deactivation_reason`, and the three
`@field_validator` methods (`_credits_positive`, `_per_run_cap_le_total`,
`_coerce_tiers`). None is genuinely dead — they are the configuration surface the
decision record ships, whose in-tree consumers are the acceptance suite and the
downstream wiring issue (#2715).

Fix follows the file's own documented posture ("Named here as reviewed retained
surface, not banked as new vulture debt (a ledger floor-raise needs a separately
landed grant)"): the identities are named in
`packages/maistro-core/src/_vulture_whitelist.py` — validator methods like
`BacklogClosure._require_non_blank_summary`, Pydantic fields like
`BacklogItem.created_by`, and the two frozen-dataclass instance fields through
same-name module variables like `latest_by_dimension` (a class-object reference
would not typecheck). No `quality/*.json` ledger was amended — with the names
whitelisted there is no new debt to bank (1201 reviewed identities → 1201
findings, exactly the trusted base).

### 3. `check-contract-markers.py` — 2 new unproven contract claims (found by this round)

Both new docs declare `contracts: [behavioral]`; the gate requires at least one
`pytest.mark.contract("behavioral")` test in each doc's `tests:` paths. Added
`pytestmark = pytest.mark.contract("behavioral")` to
`packages/maistro-core/tests/policy/test_trial_policy.py` (module-level, the
established whole-file pattern, e.g. `tests/fleet_comms/`). The suite already was
the behavioral evidence; the marker only names it to the gate. No ledger edit.

Evidence: gate exits 0, "OK: every contract claim is either evidenced or recorded
with a reason."

## Validation battery (all exit 0 unless noted)

- `uv run ruff check .` / `uv run ruff format --check .` — clean (7,771 files).
- `uv run pytest packages/maistro-core/tests/policy -q` — 50 passed (38 trial +
  12 pre-existing sequence policy).
- `uv run pytest packages/maistro-core/tests/runs/test_runs_admission_identity_publication.py -q`
  — 3 passed (whitelist guard rails).
- `uv run mypy --strict packages/maistro-core/src` — Success, 883 files. Note: a
  bare first attempt reported `maistro_bootstrap.cli` import-not-found in
  `cli/_install.py`; that is a venv artifact (this worktree was synced
  `--extra dev`, CI's mypy job runs after `uv sync --locked --all-extras`) and
  disappears under the CI-equivalent environment.
- `scripts/check-suite-inventory.py` (full), `check-vulture-baseline.py` (CI args),
  `check-contract-markers.py`, `check-contract-markers-provenance.py`,
  `check-adr-index.py`, `check-adr-status-language.py` (+ `-provenance`),
  `check-citation-status.py` (+ `-provenance`), `check-ac-state.py`,
  `check-backlog-consistency.py`, `check-test-duplicates.py`,
  `check-dependency-namespaces.py`, `check-reachability.py` (unchanged:
  1,573 modules / 75 unreachable, all banked) — all green.

## Acceptance criteria (issue #2708)

- **Ratified policy + parameterized acceptance examples** — ADR-120726-a70e and
  SPEC-120726-a70f carry the decision and Gherkin AC-1..AC-7; the 38 marked
  behavioral tests execute them against real production code
  (`maistro.policy.trial`). The ADR's status is honestly `Proposed` with owner
  ratification explicitly pending — the durable record exists; ratification
  remains an owner act, which the DoD's "unresolved choices remain open" allows.
- **Migration/configuration and expiry handling** — SPEC "Migration and expiry
  handling" section (expiry model, exhaustion precedence, grace window,
  conversion window, configuration source, existing-user migration shape) plus
  load-time `TrialPolicyConfig` validation.
- **Link decision to trial implementation** — ADR/SPEC `implements:`/Links name
  #2715; commit and ADR-INDEX row reference #2708/#2715 and the #827 coin-ledger
  contract.

## Residual risks

- Owner ratification of ADR-120726-a70e / SPEC-120726-a70f (Proposed → Accepted)
  is a human step this lane cannot perform; the records state this explicitly.
- `identity_id` / `deactivation_reason` are common vocabulary; whitelisting them
  is safe today (no unreferenced tree-wide definitions exist) and any future
  banked identity sharing the name fails loudly as a stale ledger row rather
  than silently clearing.
