# Issue #2724 ([M3][A10] production certification) — BLOCKED validation record

- Candidate SHA: `157f1360dd2ea5e87f355ffbc5860223e2914f6e` (= develop base for this lane)
- Date: 2026-12-08
- Verdict: **BLOCKED — certification target does not exist at this SHA**
- Lane: `auto-2724-2724-certify-external-interaction-production` (no code changes made; this note is the only artifact)

## Why blocked

Issue #2724 certifies the M3 external interaction production lifecycle: deployed email
invitation → Entra/Google verification → scoped UI → policy-required signing → canonical
graph continuation, on **shipped composition** with real PG. Its nine dependencies
(#2705 A1, #2706 A2, #2707 A5, #2712 A3, #2713 A4, #2719 A6, #2720 A7, #2721 A8,
#2722 A9) are all **open** with no merged production wiring, and no open PR implements
any of them (GitHub dispatch context captured 2026-12-08T05:02:16Z: 0 comments on
#2724, 0 linked PRs, 0 prior attempt artifacts).

Tree survey at `157f1360dd` confirms the A1–A9 production surface is absent:

- No invitation/one-time-token/redemption code: grep for
  `invitation|invite_token|one_time_token|one-time|redemption` over
  `packages/*/src` → no relevant hits.
- No external interaction contract/gateway: grep for
  `external_interaction|/interactions/` in `packages/maistro-server/src` → no hits.
- No step-up assurance surface: grep for `webauthn|fido` over `packages/*/src` → no hits.
- Only member-scoped OIDC login exists (`packages/maistro-core/src/maistro/auth/entra.py`,
  `auth/oauth.py`, `packages/maistro-server/src/maistro_server/api/auth.py`, ADR-059 /
  SPEC-183) — that is the ADR-059 account-holder path, not the non-member interaction path.
- Internal HITL machinery exists and is healthy (canonical path the epic must preserve).

Executing A10 without its dependencies would either fabricate evidence against a
non-existent path or require implementing A1–A9 inside this lane (scope violation:
one issue per lane; "no parallel authority or M1 scope expansion").

## AC-by-AC status

| AC (issue #2724) | Status | Evidence |
| --- | --- | --- |
| No account required; independent branches progress; restart/replay/race; revoked/forwarded links fail safely | **UNVERIFIED** — cannot execute | No invitation, gateway, or settlement code exists to exercise (greps above); dependencies #2706/#2713/#2719/#2721 open |
| Cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation tested | **UNVERIFIED** — cannot execute | Same: no external surface to attack; #2712/#2719 open |
| Preserve internal HITL regression | **PARTIAL — internal path itself healthy** | `uv run pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_wait_hitl_negative_kinds.py packages/maistro-core/tests/graph/nodes/test_capability_hitl.py packages/maistro-core/tests/graph/durable_runs/test_hitl_paused_index.py -q` → **80 passed, 5 skipped**; `uv run pytest packages/hive-conductor/backend/tests/test_hitl_door.py packages/hive-conductor/backend/tests/test_hitl_authorization_service.py packages/hive-conductor/backend/tests/test_hitl_timeout_cancel.py packages/hive-conductor/backend/tests/test_hitl_durable_approval.py -q` → **64 passed** |
| Publish exact SHA and CI/UAT evidence | **UNVERIFIED** — no candidate implementation at this SHA | Nothing to certify; UAT requires the A1–A9 merged path |

## Tree health at candidate SHA (sanity, not certification)

- `uv run ruff check .` → all checks passed (one pre-existing invalid-`# noqa` warning in
  `packages/maistro-core/src/maistro/graph/nodes/discovery_source_fetch.py:67`).
- `uv run ruff format --check .` → 7766 files already formatted.

## Unblock path

1. Land #2705 → #2706 → #2713 → #2712 → #2707 → #2719 → #2720 → #2721 → #2722
   (delivery order per epic #2703) with their own AC-by-AC evidence.
2. Re-dispatch A10 against the resulting SHA with real PG composition; provider test
   environments or explicitly documented live certification per the issue scope.

## Re-verification round (2026-12-08, job 91c1315ee6c44bad94033abf31daf209)

Independent re-check at the branch head (the commit containing this note), not a
restatement of the round above:

- Head `e7efaaef78234e0c747e75e4cd92c12d6b0f6bf4`; `origin/develop` still at
  `157f1360dd2ea5e87f355ffbc5860223e2914f6e` (base is an ancestor; no dependency
  PRs merged since the round above).
- Fresh GitHub context captured 2026-12-08T06:01–06:04Z: all nine dependencies
  (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721, #2722) **open**, zero
  linked PRs; attempts f2564c1d/ce2ee43a/77c75d11/568039bd/06cd1243 ended on
  provider quota/availability errors (429/404), not on evidence.
- Surface greps re-run at head: no `external_interaction|/interactions/` in
  `maistro-server`/`maistro-core`; no `webauthn|fido` in `packages/*/src`; the
  sole `invitation` hit is prose (`goals/reconciliation/discovery.py:134`,
  "an invitation to…"); hive-conductor `nonmember` hits are workspace RBAC
  membership fixtures, not external non-member principals.
- Internal HITL regression re-run at head: core
  (`test_durable_hitl_approval.py`, `test_wait_hitl_negative_kinds.py`,
  `test_capability_hitl.py`, `test_hitl_paused_index.py`) → **80 passed,
  5 skipped**; conductor (`test_hitl_door.py`,
  `test_hitl_authorization_service.py`, `test_hitl_timeout_cancel.py`,
  `test_hitl_durable_approval.py`) → **64 passed**.
- Tree health re-run at head: `uv run ruff check .` → all checks passed (the
  earlier invalid-`# noqa` warning in `discovery_source_fetch.py:67` is no
  longer reported); `uv run ruff format --check .` → 7767 files already
  formatted.
- Verdict unchanged: **BLOCKED** — AC1/AC2/AC4 remain UNVERIFIED by construction
  (the surface they certify does not exist at this SHA); AC3 remains green.
  No code changes in this round; this addendum is the only edit.

## Re-verification round 3 (2026-12-08, job d602a930e3ec42209a26701a5195e41f)

Third independent re-check, executed rather than restated. Prior rounds' claims were
re-derived from scratch; one of them was stale and is corrected below.

### Candidate and base

- Head `94ec8e45daa0b4fb1ac51d0ffc51a8921a960bac`, worktree clean (`git status --short`
  empty) before this round; the two branch commits above are docs-only.
- `git fetch origin develop` executed this round: `origin/develop` =
  `f45bb9266a952374c94c91d83113657f8f17d528`; merge-base with the branch is still
  `157f1360dd`. The only develop commit beyond the merge-base is #2727
  (`docs/planning/epic-2704-slices.{json,md}`); `git diff 157f1360dd..origin/develop
  -- packages/` is empty. **Zero A1–A9 production code has reached develop.**

### Dependency state (dispatch captured 2026-12-08T06:58Z + live fetch)

- All nine dependencies remain **open**: #2705, #2706, #2707, #2712, #2713, #2719,
  #2720, #2721, #2722.
- **Correction to rounds 1–2** ("no open PR implements any of them"): draft WIP PRs
  now exist for five of the nine — #2739 (A1), #2740 (A3), #2737 (A4), #2734 (A6),
  #2738 (A9) — all `draft: true`, `merged_at: null`, based on `develop`. No PR yet for
  A2/A5/A7/A8 (A2 has branch `auto-2706-…` only). `git branch -r --merged
  origin/develop` lists none of the `auto-27xx` sibling branches, so nothing is
  merged. The conclusion is unchanged; only the "no PR" wording was stale.

### Surface survey (wider scope than rounds 1–2, which globbed `packages/*/src` only)

Re-run over the whole `packages/` tree (hive-conductor `backend/`, both frontends;
  tests and `node_modules` excluded), still **no** A1–A9 surface:

- `external_interaction|/interactions/` → 0 hits; `webauthn|fido` → 0 hits;
  `external_principal|nonmember|non_member` → 0 hits; step-up/assurance
  (`step_up|auth_time|acr_values|assurance_policy`) → 0 hits.
- Email delivery adapters (`smtplib|aiosmtplib|sendgrid|postmark|mailgun`) → 0 hits
  in code (only `maistro-design`'s bundled Resend *design-system* catalog entry).
- Two adjacent-but-distinct features that the narrower glob missed, recorded so the
  next round does not re-discover them as false positives:
  1. `packages/hive-conductor/backend/services/registration_policy.py` — admin-issued
     single-use **account-registration** invitation (#313); `redeem_invitation(token,
     username=…)` *creates an account*. That is the account-holder path A10 must not
     use ("no account required").
  2. `packages/maistro-canvas/frontend/src/main.jsx` `/api/handoff/redeem` — one-time
     code that hands a *tab session* to a browser; not a non-member interaction.
- Member OIDC login remains the only Entra/Google path (`maistro/auth/entra.py`,
  `auth/oauth.py`, ADR-059).

### AC3 — internal HITL regression (expanded)

Executed at head `94ec8e45da`:

- All 10 `test_*hitl*.py` files (core `capabilities/`, `graph/nodes/`,
  `graph/durable_runs/` incl. `test_frontier_hitl.py` and `test_hitl_settlement.py`
  that earlier rounds omitted, plus the 4 conductor files) → **234 passed, 5 skipped**.
- All 101 test files referencing `hitl|human_in_the_loop|wait_for_human|HITLNode|
  wait_hitl` across core, server and conductor → **2605 passed, 244 skipped, 4 xfailed**
  (139 s). AC3 is green on a materially wider net than rounds 1–2 reported.

### Tree health at head

- `uv run ruff check .` → All checks passed.
- `uv run ruff format --check .` → 7767 files already formatted.
- `uv run python scripts/check-merge-markers.py` → ok.

### Verdict and re-admission precondition

**BLOCKED**, unchanged. AC1/AC2/AC4 are UNVERIFIED by construction at this SHA: the
"merged production path" the issue certifies does not exist on develop or on this
branch, and A10's own definition of done forbids building it here ("no parallel
authority or M1 scope expansion"). AC3 is green.

Re-dispatching this lane before the dependencies merge will reproduce this record.
A10 should be re-admitted only when, on `origin/develop`:

1. #2739, #2740, #2737, #2734, #2738 **and** the not-yet-opened A2/A5/A7/A8 PRs are
   merged (i.e. `git merge-base --is-ancestor <each PR head> origin/develop`
   succeeds), and
2. `rg 'external_interaction|/interactions/' packages/maistro-server/src` returns
   route registrations, so the shipped composition can be exercised with real PG.

No code changes in this round; this addendum is the only edit.
