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
