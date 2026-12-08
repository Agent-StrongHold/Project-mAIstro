# Repair notes — #2708 round 3: acceptance mandate (AC proven by tests)

Branch `auto-2708-2708-decide-trial-duration-complimentary-credits`. Starting head
`565feac859ab` (PR #2730 head); develop base for gates `1e8e74cefdccf` (PR base
sha), with `origin/develop` at `82810ee54471`. The two failing required checks —
"Quality / Acceptance state" and its rollup "Quality gate (Pillars 1–4, 7, 8)"
(failed only as `dependency did not succeed`) — are repaired. No production
behavior changed.

## What CI actually failed on, reproduced locally

`quality.yml` → `quality-acceptance` runs, on a pgvector/pg18 service:
`uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate <base-sha>`.

Reproduced exactly (Postgres via pgvector/pgvector:pg18, `RATCHET_BASE_REV=origin/develop`,
`MANDATE_BASE_SHA=1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`):

```
acceptance mandate (criteria touched since 1e8e74ce…):
  criteria added or newly claimed: 7
  unproven and not declared so   : 7
  SPEC-120726-a70f/AC-1  rung=declared  module=maistro.policy.trial  tests=-
  … AC-2..AC-7 likewise
FAIL: a criterion this change declares is not proven by it.
```

Root cause: SPEC-120726-a70f declares AC-1..AC-7 (Gherkin `@AC-N` tags +
`ac-modules:` front matter) but the acceptance suite carried no
`@pytest.mark.ac("SPEC-120726-a70f/AC-N")` bindings — every criterion sat at
rung `declared` with `tests=-`. Round 2 fixed contract markers, suite inventory,
and vulture, but not the AC binding this gate checks.

## Pre-repair salvage in the worktree

An in-progress `merge origin/develop` (82810ee54471) was found with every path
staged except one conflict in `docs/adr/ADR-INDEX.md` (both sides appended an
ADR row at the same anchor). Resolved by keeping both rows (#2708's
ADR-120726-a70e and #2709's ADR-120826-5aba) and committed as `f0383d174ea1`.
`check-adr-index.py` and `check-adr-status-language.py` verify the resolution.

## Fix

`packages/maistro-core/tests/policy/test_trial_policy.py` — 25 tests now carry
26 `@pytest.mark.ac("SPEC-120726-a70f/AC-N")` decorators, one per Gherkin claim
they already asserted (no test added, no assertion changed):

- AC-1 activation: expiry = start + duration; fresh trial active with full
  credit balance (3 tests)
- AC-2 exhaustion: zero-credit exhaustion, `(True, "credit_exhausted")`
  deactivation, precedence over time expiry (3)
- AC-3 expiry/grace handling: time-expiry detection, `EXPIRED_WITH_CREDIT`
  vs `CREDIT_EXHAUSTED` state derivation, deactivation deferred until
  `expires_at + grace_period_days` (4)
- AC-4 grace boundary: within grace → no deactivation, past grace →
  `(True, "expired")` (2; the within-grace test proves both AC-3 and AC-4)
- AC-5 renewal eligibility: cooldown, max-trials cap, prior-state and
  expires-based eligibility (5)
- AC-6 fingerprint abuse gate: enforcement toggle, within/at/above limit (4)
- AC-7 config validation: zero duration/credits, `per_run_cap` above total,
  zero max-trials, invalid tier type (5)

Section banners and the module docstring's AC map were aligned to the SPEC's
numbering; `TestStateComputation` (terminal-state preservation) is not
Gherkin-bound and is deliberately unmarked.

## Validation battery (exit codes 0 unless noted)

- `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664` (CI args, Postgres up):
  **"OK: every criterion this change declares is proven."** Ratchet: 10 debt
  counters on ceilings, 1 progress counter on floor (ADR is `Proposed`, so not
  in DECISION_TAKEN and design coverage does not move — no banked improvement
  to launder). SPEC-120726-a70f tier: declared → **reachable**.
- `uv run pytest packages/maistro-core/tests/policy/test_trial_policy.py -q` —
  38 passed; `-m ac` subset — 25 passed.
- `uv run pytest packages/maistro-core/tests/policy -q` — 50 passed;
  `tests/adoption tests/referral` (merged develop surface) — 89 passed.
- `uv run ruff check .` / `uv run ruff format --check .` — clean (7,790 files).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` (CI args) — base 82810ee →
  candidate f0383d17: 1201 reviewed identities → 1201 findings (no new debt,
  no ledger edit).
- `scripts/check-contract-markers.py` — OK; `scripts/check-suite-inventory.py`
  (full) — ok: 21 suites match recorded inventory (markers add no tests);
  `mypy --strict packages/maistro-core/src` — Success, 889 files;
  `check-adr-index.py` / `check-adr-status-language.py` — OK.

## Acceptance criteria (issue #2708)

- **Ratified policy + parameterized acceptance examples** — ADR-120726-a70e +
  SPEC-120726-a70f; AC-1..AC-7 now proven at the `reachable` rung by the
  marked, passing suite (gate-verifiable, not just claimed).
- **Migration/configuration and expiry handling** — SPEC "Migration and expiry
  handling" section + load-time `TrialPolicyConfig` validation (AC-7).
- **Link decision to trial implementation** — ADR/SPEC name #2715 (downstream),
  #827 (coin ledger), #2704 (epic); ADR-INDEX row carried through the merge.

Residual: owner ratification of the `Proposed` records stays a human step, as
the documents themselves state.

## Addendum — origin/develop re-sync (final head dfb55fb4875)

`origin/develop` had advanced 2 commits past the first merge (82810ee →
1e8e74ce WIP #2732 + eba7d05afd WIP #2733, referral attribution/tiers). Merged
`origin/develop` (eba7d05afd) and resolved its single conflict:
`packages/maistro-core/src/_vulture_whitelist.py` kept BOTH sides' entries
(#2708 trial-policy identities + develop's referral-attribution identities);
parses clean, zero conflict markers. Committed as dfb55fb4875. Branch is now
0 behind / 6 ahead of origin/develop.

Re-validation on dfb55fb4875 (all exit 0): alembic upgrade head (through new
076 referral-attribution migration); `check-ac-state.py --run-tests --ratchet
--mandate` with BOTH base semantics — recorded PR base 1e8e74ce (7 criteria
added, 0 unproven) and current develop head eba7d05 (same verdict) — ratchet
folded at eba7d05, counters exactly on bound; vulture (CI args) 1201 → 1201;
ruff check/format clean (7,805 files); contract markers OK; full suite
inventory 21 suites match; mypy --strict 896 files OK; ADR-INDEX/doc-links OK;
targeted suites 170 passed / 8 skipped (policy + referral_attribution +
adoption + referral); reachability 1,585 modules / 75 unreachable (unchanged,
banked). Ledger merge audited for the known silent-row-loss hazard:
`quality/shipped-surface-truth.json` at HEAD carries 289 rows — a superset of
round-2's 285 and develop's 289; `git diff --numstat origin/develop HEAD --
quality/` is empty; no `quality/*.json` rows lost in either merge.
