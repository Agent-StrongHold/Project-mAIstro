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

## Bounded composition preflight (job 5dcefc68cff64933ab99e511ef9ea3ce)

Candidate inspected and tested: `f1b1dd43aea0e9161db334e15dcc62fc229738c8`.
The worktree started clean; all three earlier evidence commits were preserved.
Only issue #2724 and its supplied dispatch snapshot were processed. No GitHub
state was refreshed or mutated; earlier dependency/PR status claims are
historical, **not** current readiness evidence. The supplied develop base is
`b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`; no merge/sync conflict was observed
and no develop-sync claim is made. The job directory initially contained no
`check-*.log` files, so no driver validation could be inspected.

### Actual composition, not only symbol searches

A production-composition import using the repository's pytest source paths,
without store overrides or lifespan startup, resolved OpenAPI for both apps:

| App | OpenAPI paths | External interaction paths | Other relevant paths |
| --- | ---: | --- | --- |
| maistro-server | 145 | None | No HITL, invitation or OAuth paths |
| hive-conductor | 282 | None | Five `/v1/hitl` paths; `/v1/auth/registration/invitations`; three OAuth paths |

Reproduce the composition preflight from the repository root after
`uv sync --locked --extra dev`:

```bash
uv run python - <<'PY'
import importlib
import sys
import tomllib
from pathlib import Path

config = tomllib.loads(Path('pyproject.toml').read_text())
for path in reversed(config['tool']['pytest']['ini_options']['pythonpath']):
    sys.path.insert(0, str(Path(path).resolve()))
from maistro_server.main import app as server
sys.path.insert(0, str(Path('packages/hive-conductor/backend').resolve()))
conductor = importlib.import_module('main').app
for name, app in [('maistro-server', server), ('hive-conductor', conductor)]:
    paths = sorted(app.openapi()['paths'])
    print(name, len(paths))
    print([p for p in paths if any(s in p.lower() for s in
          ('interaction', 'hitl', 'invit', 'oauth'))])
PY
```

Limits and failed checks are material:

- Plain `uv run python` importing Conductor failed with
  `ModuleNotFoundError: No module named 'maistro_design'`. Re-running the locked
  dev sync succeeded but did not install all product workspace packages. The
  successful probe above uses the repository's test source-path configuration;
  it is **not** evidence of a successfully deployed application.
- A first shallow enumeration of `app.routes` showed only two paths because
  this FastAPI version uses lazy included routers. That result is discarded;
  the counts above come from resolved `app.openapi()['paths']`.
- No lifespan, PostgreSQL, browser, email delivery, provider environment or live
  certification was exercised. Missing functionality is a blocker, not a
  passing negative/security test.
- A fresh non-test/non-build source search over `packages/` found no
  `external_interaction`, `/interactions/`, `webauthn`, `acr_values` or
  `external_principal`. Together with assembled routes and inspected auth
  policy this supports the missing-target finding; names alone are not an AC.

### Architecture and adjacent behavior

Accepted ADR-081426-1f7c leaves domain semantics outside Runtime; accepted
ADR-082826-d9f5 makes RunStore the sole execution record authority. A10 cannot
satisfy missing prerequisites by adding an alternate scheduler, identity,
store or authorization path. ADR-059 is **Proposed**, not an accepted override;
its member-account OAuth model is also not proof of external interaction.

The inspected production path confirms the distinction:

- `packages/hive-conductor/backend/main.py:403-408` registers member auth and
  HITL routers, not an external gateway.
- `packages/hive-conductor/backend/middleware/auth.py:29-64` defines the public
  boundary; member HITL is not an anonymous invitation flow.
- `packages/hive-conductor/backend/routes/hitl.py:113-129` requires the canonical
  spine, refusing missing composition with 503 rather than creating an inbox.
- `packages/hive-conductor/backend/services/registration_policy.py:474-497`
  spends invitations for account registration. It does not implement no-account
  interaction (nor does this helper itself create an account).
- `packages/hive-conductor/backend/tests/test_hitl_door.py:28-44` explicitly
  substitutes a compatibility in-memory store. These are useful internal
  regressions, **not shipped-PG external lifecycle certification**.

### Executed validation and acceptance

The following existing files were run with `uv run pytest <paths> -x -q`:

- Core: `packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py`,
  `packages/maistro-core/tests/graph/nodes/test_wait_hitl_negative_kinds.py`,
  `packages/maistro-core/tests/graph/nodes/test_capability_hitl.py`, and
  `packages/maistro-core/tests/graph/durable_runs/{test_hitl_paused_index,test_frontier_hitl,test_hitl_settlement}.py`
  → **170 passed, 5 skipped**.
- Conductor: `packages/hive-conductor/backend/tests/{test_hitl_door,test_hitl_authorization_service,test_hitl_timeout_cancel,test_hitl_durable_approval}.py`
  → **64 passed**.
- `uv run ruff check .` → passed.
- `uv run ruff format --check .` → passed, 7767 files already formatted.
- `uv run python scripts/check-merge-markers.py` → passed.

Logs are `worker-openapi.log`, `worker-core-hitl.log`,
`worker-conductor-hitl.log`, `worker-ruff-check.log`, `worker-ruff-format.log`,
`worker-merge-markers.log`, `worker-sync.log` and the failed/discarded
`worker-composition*.log` in
`/home/dev/maistro/jobs/5dcefc68cff64933ab99e511ef9ea3ce/`.

| Criterion | Result at candidate SHA |
| --- | --- |
| No account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED**: no external production lifecycle to execute |
| Cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED** for external interactions: no gateway/assurance/settlement target |
| Preserve internal HITL | Existing scoped regression **234 passed, 5 skipped**; no implementation change; not a PostgreSQL or full-product claim |
| Publish exact SHA and CI/UAT evidence | Exact tested SHA and local commands recorded above; **CI/UAT UNVERIFIED**, no certification environment or run |
| Definition of done: merged production path, executable positive/negative tests, canonical authority | **UNVERIFIED**: prerequisite path absent; no competing authority introduced |

**BLOCKED**. This bounded round finishes the preflight, not A10 certification.
No tests were added or removed, so no inventory delta note is required. No
production repair was made: implementing missing A1–A9 work would violate
this lane's scope. Re-admission needs an exact candidate with a reachable
external production path and a real-PG/provider certification environment;
route reachability must be resolved from composition, not inferred solely from
particular symbol spellings or historical draft-PR IDs.

## Round 5 — the blocker became a gate (job 336a99a697624f3d9fbbba1b993cc507)

Different strategy, same finding. Rounds 1-4 each re-derived the blocker by hand
and none of it was reproducible, so this round *shipped the check* instead of
re-asserting the prose, then ran it.

### First, the develop sync that the previous rounds were missing

`git fetch origin develop` → `origin/develop` = `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`
(this lane's declared develop base) was **not** an ancestor of the branch: rounds 1-4
all ran from `157f1360dd`. Merged conflict-free at `8e31f4554e`. The absorbed commits
add `docs/planning/epic-2703-slices.{md,json}` only — `git diff 157f1360dd..origin/develop
-- packages/` is empty, so **zero A1-A9 production code has reached develop**. The
slice plan's own state section agrees: "No external-interaction code exists … All ten
children are open with no landed production wiring", and slice 7 (A10) "Depends on:
slices 1-6 (all nine implementation children)".

### Executed, reproducible certification preflight

New: `scripts/external_interaction_certification.py` (evidence model),
`scripts/check-external-interaction-certification.py` (runner) and
`docs/testing/issue-2724-certification-evidence.json` (closure claim, in the shape
#2557 landed for the M3-E exit gate — filed under `docs/testing/` rather than
`quality/` so this lane registers no new debt ledger, registry row or grant), wired as
one appended step of `quality.yml`'s `quality-convergence` job so it is a reachability
root instead of new unreachable debt (`check-reachability.py` now exits 0;
`check-wiring-reads`, `check-convergence-matrix` and `check-reachability-dispositions`
unchanged).

`uv run python scripts/check-external-interaction-certification.py --json` at this
commit, exit 0:

- verdict **BLOCKED**, 0/9 prerequisites landed, all nine `absent`
  (`A1 #2705, A2 #2706, A3 #2712, A4 #2713, A5 #2707, A6 #2719, A7 #2720, A8 #2721,
  A9 #2722`);
- criteria: AC1 `BLOCKED`, AC2 `BLOCKED`, AC3 `EXECUTABLE`, AC4 `BLOCKED`,
  DoD `BLOCKED`;
- inspected: 416 OpenAPI paths resolved from the assembled composition of both apps
  (632 route strings in total including the shipped-surface inventory, 1541 non-test
  source files), **zero** matching the `/interactions` namespace. The composition
  resolved without error, so this is not round 4's degraded-path caveat;
- the ledger honestly says `exit_ready: false` with one `waiting_on` row per
  criterion, so the CI step passes while nothing is claimed. Flipping it is a claim
  the gate verifies against the tree (exact SHA, allowed evidence class, an existing
  test node behind every adversarial vector), and mock-only / in-memory-store /
  skipped / isolated-component evidence can never certify it.

Why this is stronger than rounds 1-4: it reads the **assembled composition**, not
symbol spellings, so it cannot be fooled by a renamed helper — and it is refuted by
evidence, not by argument: `tests/test_external_interaction_certification.py`
assembles a real FastAPI router exposing `/v1/interactions/{token}/respond` in a
temp repo, runs the same probe, and asserts the verdict flips to `ADMISSIBLE`
while `--gate` still fails it. If the harness were merely hardwired to say
BLOCKED, that test would fail.

### Validation executed this round

- `uv run pytest tests/test_external_interaction_certification.py -q` → **78 passed**
  (new file; delta recorded in
  [`inventory-notes/2724-a10-certification-preflight.md`](inventory-notes/2724-a10-certification-preflight.md)).
- `uv run pytest tests/test_ci_quality_split.py tests/test_check_workflow_inventory.py
  tests/test_check_gates_ran.py tests/test_check_required_checks.py
  tests/test_check_reachability.py tests/test_coverage_execution_topology.py
  tests/test_ci_ruff_ownership.py tests/test_branch_policy.py -q` → **all passed**
  (the appended workflow step and its obligation digest are consistent).
- AC3 internal HITL regression, ten files (core `capabilities/`, `graph/nodes/`,
  `graph/durable_runs/` + the four conductor files) → **234 passed, 5 skipped**.
- `uv run ruff check .` → all checks passed. `uv run ruff format --check .` → clean.
- `check-suite-inventory.py` (39837 node IDs, 21 suites ok), `check-test-duplicates.py`,
  `check-doc-links.py`, `check-merge-markers.py`, `check-compliance.py`,
  `check-reachability.py`, `check-wiring-reads.py`, `check-security-inventory.py`,
  `check-contract-markers.py`, `check-lifecycle-provenance.py`,
  `check-public-routes.py`, `check-route-permissions.py`, `check-radon-baseline.py`,
  `check-promotion-surface.py`, `check_direct_effects.py` → all exit 0.
- Diff-coverage with CI's exact gate form —
  `uv run coverage run --branch --source=scripts -m pytest tests/test_external_interaction_certification.py`
  then `uv run python scripts/check-diff-coverage.py coverage.xml --base b6fde2b834d1`
  → "every measured file this change touches is at or above 90% lines / 80% branch
  arcs" (both new scripts 97%).

### AC-by-AC status at this candidate

| Criterion | Result | Executed evidence |
| --- | --- | --- |
| AC1 no account / branch progress / restart-replay-race / revoked-forwarded links | **UNVERIFIED — BLOCKED** | `check-external-interaction-certification.py --json`: A1/A2/A4/A5/A6/A8 absent; no `/interactions` path in 416 composed routes |
| AC2 cross-tenant / weak factor / payload change / wrong identity / scanner GET / malicious inputs / cancellation | **UNVERIFIED — BLOCKED** | same run: A1/A2/A3/A6/A7/A8 absent; the vectors are now enumerated as `REQUIRED_COVERAGE`, so a future claim must name a real test per vector |
| AC3 preserve internal HITL regression | **VERIFIED (internal path only)** | 234 passed, 5 skipped; report says `EXECUTABLE` and the ledger row explains it waits on A1 not regressing the #2405 pin |
| AC4 publish exact SHA + CI/UAT evidence | **PARTIAL** | exact SHA and every command above are recorded; CI/UAT for the external lifecycle is **UNVERIFIED** — there is no path to run, and no CI/UAT artifact was produced |
| DoD merged production path, executable ±tests, canonical authority | **UNVERIFIED — BLOCKED** | nine `absent` prerequisites; the harness adds no scheduler, store, ticket, approval, identity or authorization authority, and decides nothing |

### Verdict

**BLOCKED**, now enforced rather than restated. Nothing in A1-A9 has landed, so AC1,
AC2, AC4 and the DoD cannot be executed at any SHA reachable from this branch. The
lane's remaining value was the reproducible gate, and it exists and runs in CI.

Re-admission needs no prose round: `uv run python
scripts/check-external-interaction-certification.py --require-admissible` exits 0 the
moment the nine surfaces resolve in the shipped composition, and
`--gate` stays red until someone records real evidence. If a future candidate lands a
slice under names this table does not know, the report will say `absent` with its
reason and the fix is to widen that one table — not to tick the ledger.
