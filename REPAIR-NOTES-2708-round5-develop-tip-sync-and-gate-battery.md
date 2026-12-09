# Issue #2708 — round 5: develop-tip sync conflict + full gate battery at merged head

Branch `auto-2708-2708-decide-trial-duration-complimentary-credits`.
Lane-assigned starting head `db9ce9e001`; this round's commits: merge `faf31b3266`
(conflict resolution), merge `b0c10f6a82` (origin/develop tip), docs commit (this note).

## What the worktree contained (salvage first)

The worktree held an **in-progress merge of `6d9d7e314c`** (develop's "#2715 B2
trial and promotional entitlement policies") with exactly one unmerged path:
`packages/maistro-core/src/_vulture_whitelist.py`. Both sides appended entries at
the same anchor (`UserConfirmation.confirmed_at`), with merge base `a83f69db4c`:

- HEAD side: the #2708 `TrialPolicyConfig` block (7 model members + 2 bare names),
  already reviewed retained surface, explicitly *not* banked as new vulture debt;
- `6d9d7e314c` side: the #2715 `SqliteEntitlementStore` / entitlement-vocabulary
  block (28 identities).

Resolution: the **union of both blocks** (HEAD block first, then the incoming
block). The import section had merged cleanly, so every name in both blocks
resolves (`from maistro.policy import TrialPolicyConfig` line 127; the
`maistro.quota.entitlements` import block lines 130–141; module variables
`identity_id`/`deactivation_reason` lines 187–188). `ast.parse` OK, zero conflict
markers. Merge committed as `faf31b3266`.

`origin/develop` had advanced to `deb46ae383` (#2746 schema-driven external
interaction surfaces). Merged as `b0c10f6a82`, **no conflicts** (its
`_vulture_whitelist.py` addition auto-merged; it brought its own suite-inventory
note `external-interaction-surface-2720.md`). `git diff --numstat origin/develop
-- quality/`, `HEAD^1 -- quality/`, and `HEAD^2 -- quality/` are all empty — the
quality ledgers are byte-identical across both parents and the merge result; no
rows lost in JSON auto-resolution; **this round edited no `quality/*.json`**.

## Root cause of the RED board state (unchanged from round 4)

`Quality gate (Pillars 1–4, 7, 8)` failed only as
`quality-acceptance: dependency did not succeed`; the single real red was
`Quality / Acceptance state`. Round 3's `@pytest.mark.ac` bindings (`1b2ba8bc9c`)
fixed that; rounds 4–5 prove it at progressively newer merged heads.

## Gate battery at `b0c10f6a82` (CI-exact arguments, pgvector:pg18 service on 127.0.0.1:5435, MAISTRO_TEST_PG_DSN/DATABASE_URL set, RATCHET_BASE_REV=origin/develop)

| Gate | Result |
|---|---|
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 7863 files already formatted |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1196 reviewed identities = 1196 findings; base `deb46ae38334`, candidate `b0c10f6a82e2`; no amendment |
| `uv run python scripts/check-ratchet-provenance.py` | OK, no candidate-approved expansion |
| `uv run python scripts/check-shipped-surface-truth.py` | matrix complete |
| `uv run python scripts/check-backlog-consistency.py` | OK (167 items) |
| `uv run python scripts/check-suite-inventory.py` | OK: 21 suites, 40524 unique identities |
| `uv run alembic upgrade head` | head 076 (#2717 referral attribution) |
| `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate deb46ae38334` | **exit 0**: 10 debt counters on ceilings, 1 progress counter on floor; mandate: 7 criteria added or newly claimed, 0 unproven; chain mandate 0/0/0; decision mandate 0 rewrites |
| `uv run pytest packages/maistro-core/tests -q` | **20252 passed, 328 skipped, 7 xfailed** (13:54) |
| `uv run pytest packages/maistro-core/tests/policy -q` | 50 passed |
| `uv run mypy --strict packages/maistro-core/src` | Success: 912 source files |
| `uv run python scripts/check-reachability.py` | exit 0 |
| `uv run python scripts/check-reachability-dispositions.py` | OK: 28 groups / 75 modules |
| `uv run python scripts/check-doc-links.py` | every relative link resolves |
| `uv run python scripts/check-contract-markers.py` | OK |
| `uv run python scripts/check-adr-index.py` | OK |
| `uv run python scripts/check-adr-status-language.py` | ok: 0 contradictions |

## Issue #2708 acceptance criteria at the merged head

1. **Ratified policy + parameterized acceptance examples** —
   `docs/adr/ADR-120726-a70e` (indexed, ADR-INDEX line 240) +
   `docs/specs/SPEC-120726-a70f` (gherkin AC-1…AC-7 bound via `ac-modules` to
   `maistro.policy.trial`); 26 `@pytest.mark.ac("SPEC-120726-a70f/AC-N")`
   bindings in `packages/maistro-core/tests/policy/test_trial_policy.py`, all
   settled *passing and reachable* by the ac-state run above (7 claimed, 0
   unproven). Status remains `Proposed` with owner ratification an owner act
   (ADR-097 posture) — identical to the merged sibling decision records
   D2 `ADR-120826-5aba`, D3 `ADR-120826-d3e5`, D4 `ADR-120826-2711`; unresolved
   values remain explicitly open (no default policy ships; the #2715 module
   states "the Fleet cannot guess a trial term by shipping one").
2. **Migration/configuration and expiry handling** — configuration:
   `TrialPolicyConfig` validation at load time (AC-7, 10 tests); expiry:
   derived `TrialState` from time/credit evidence, grace period extends the
   spend window not renewal eligibility (AC-4/AC-5); persistence/migration is
   #2715's delivered surface, now merged in this round:
   `maistro/quota/sqlite_entitlements.py` (`ensure_schema`, `expire_due`,
   `apply_paid_upgrade`/`apply_cancellation`, `grants_for`) with its suites
   green inside the 20252-test run.
3. **Link decision to trial implementation** — ADR `related:` SPEC-120726-a70f,
   Dependencies name #2715 and ADR-100826-c0e1; `quota/entitlements.py`
   docstring cites #2708 as its authority; chain mandate green
   (`specs_implementing_nothing: 0`, `adrs_without_implementing_spec: 0`,
   `specs_declaring_no_criteria: 0`).

No test was added this round (whitelist union + merges only), so no new
inventory note is required; the merged develop commits carried their own
(`2715-trial-entitlement-policies.md` earlier, `external-interaction-surface-2720.md`
this round) and `check-suite-inventory.py` matches.

## Residual risks

- CI's `MANDATE_BASE_SHA` for PR #2730 is the PR's recorded base sha, which may
  predate `deb46ae383`; the mandate is monotone in the base (older base ⇒
  stricter set of touched criteria), and round-4 already proved the gate green
  against the older base `8f3cf4fde3`, so the direction of risk is safe.
- `Quality gate (Pillars 1–4, 7, 8)` aggregates 38 leaves; this round
  re-proved locally every leaf whose inputs this diff can move (ruff, vulture,
  reachability, backlog, doc-links, contract markers, acceptance, mypy, suite
  inventory) — the remaining leaves were untouched by the merge deltas beyond
  what those cover.
