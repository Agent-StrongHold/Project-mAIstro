---
inventory-delta:
  packages/maistro-turing/backend/tests: +8
---

# Issue #54 — Turing dormancy gate at the route seam (M1 closeout re-audit inventory)

Owner ruling of 2026-12-01 (full dormancy, Option B) on #54 disables the Turing
chat/execution surface until the M5 future-cognitive-runtime ADR is accepted, and
its standing clause 3 requires a dormancy re-audit at each M1 closeout round:
"inventory must show the disabled gate still enforced at the seam." This note is
that inventory for the introduction of the gate, on branch
`fix/54-turing-dormancy-gate`.

## Mechanism

The gate is a FastAPI route dependency, `backend.dormancy.require_cognition_enabled`,
reading the operator knob `TURING_COGNITION_ENABLED` through the service's existing
config module (`backend.config.cognition_enabled()`). Dormant is the default and
fails closed: unset, empty, `0`, or any unrecognized value refuses; only an explicit
`1`/`true` serves the gated routes. The refusal is a 503 whose detail names
dormancy, the #54 ruling, and the M5 ADR condition. No new settings store — the
flag rides the same env-var config surface as `TURING_SERVICE_KEY` /
`TURING_REPLICA_COUNT`, and the startup log states the booted posture.

## Entry-point inventory (every route mounted by `backend.main.create_app`)

| Route | Disposition while dormant |
| --- | --- |
| `GET /health` | served — liveness, not cognition |
| `GET /health/ready` | served — readiness (#858 identity status) |
| `POST /v1/auth/login` | served — auth lane |
| `GET /v1/auth/whoami` | served — auth lane |
| `GET /v1/state/snapshot` | served — read-only domain state |
| `GET /v1/feed` | served — read-only domain state |
| `GET /v1/feed/{artifact_id}` | served — read-only domain state |
| `POST /v1/chat` | GATED at the mount seam — `include_router(..., dependencies=[Depends(require_cognition_enabled)])`; the #753/#784 canonical chat execution bridge, disabled not deleted |
| `POST /v1/feed` | GATED at the route decorator — the Turing-internal producer publishing lane (blog / reflection / curiosity / emotion, `turing:vault_write`) |
| `GET /v1/admin/self-model` | served — read-only domain state |
| `PATCH /v1/admin/mood` | GATED at the route decorator — self-model mutation |
| `PATCH /v1/admin/facet` | GATED at the route decorator — self-model mutation |

No other Turing execution authority is reachable: `maistro_turing` is imported
only by this backend (the remaining package-wide references are docstrings and an
allowlist string), and the backend's execution plane is reachable solely through
the routes inventoried above.

## Evidence

- New regressions in `backend/tests/test_dormancy_gate.py` (+8): dormant refusal
  for chat (proving no provider call, no canonical Run admitted, no Workspace
  materialized), for feed publish, and for admin self-model mutation; probes /
  auth / reads served while dormant — with `/health/ready`'s readiness predicate
  pinned through its own seam (`app.state.turing_service_registry`, exactly what
  `ready()` reads) so the 200/503 outcome is deterministic in every environment;
  enabled posture unchanged (chat round-trip
  with a COMPLETED canonical Run, publish 201, mood PATCH 200); fail-closed on
  non-affirmative flag values; config default-off.
- Before the fix: `5 failed, 3 passed in 2.81s` (the gate tests red against the
  ungated seam). After: `8 passed in 1.71s`.
- Full package suite: `410 passed, 1 warning in 8.35s`
  (`packages/maistro-turing/backend/tests` + `packages/maistro-turing/tests`),
  with the suite conftest opting in to the enabled posture the way a governed
  deployment would — the ruling's disabled default is asserted, not assumed.
- Lint: `ruff check` and `ruff format --check` clean on all changed files.

## CI repair (2026-12-12, same branch)

The first CI round failed the `CI/test` job and both `quality` coverage jobs
at one assertion: `test_probes_auth_and_reads_served_while_dormant` asserted a
bare 200 from `GET /health/ready`. That route is not dormancy-gated; its 503
is the readiness predicate (a governed service identity), whose ambient state
differs between the local harness and CI — an environment-dependent
  assertion. The repair keeps the gate fully real and pins the predicate's
input through its own seam (a registry built from the real
`canonical_turing_scopes()`, plus the degenerate-registry branch asserting the
503 carries the readiness payload and never the dormancy detail). No product
code changed; the coverage jobs' pytest step had died at this same test before
their stamp/upload steps ever ran, so the missing `.coverage` upload was this
same root cause, not the stamp (which writes `evidence.json` beside, never
consuming, `.coverage`).

The second CI round exposed the other half of the same environment
difference: in that job the started app carries no
`app.state.turing_service_registry` at all (which is exactly why `ready()`'s
`getattr(..., None)` had answered 503), so a strict `monkeypatch.setattr`
raised AttributeError.

The third CI round found the single root cause behind every symptom, and it
was the locked pytest itself: 9.2.0's `monkeypatch.setattr` records an
attribute's old value from the target's instance `__dict__` — and Starlette's
`State` is a dict-backed store whose keys never appear in an instance
`__dict__`. Every setattr on a State attribute therefore records "absent",
so teardown deletes instead of restoring: the pre-existing readiness test in
`test_auth.py` silently removed `app.state.turing_service_registry` for the
rest of the run (the "missing attribute" of rounds one and two), and the
dormancy test's two seam writes double-deleted the same key at teardown —
`KeyError` — which aborted `undo()` before it restored the delenv'd
`TURING_COGNITION_ENABLED`. The suite's import-time opt-in then vanished
mid-run: every later enabled-surface test (admin mood, feed publish, scope
isolation) answered dormant, and the mutation harness inherited a flag-less
environment, so its mutated app refused chat as dormant instead of surfacing
the warden-removal block.

The repair, test-only and verified against the exact CI invocation under the
locked pytest (9.2.0) before the harness rerun:

- The suite's opt-in is now a request-time seam — an autouse conftest fixture
  `monkeypatch.setenv("TURING_COGNITION_ENABLED", "1")` restored per test —
  not an import-time environment variable, so no import order, no cross-test
  leak, and the process's honest baseline between tests stays dormant. The
  gate still reads its flag from the one explicit source
  (`config.cognition_enabled()`) at request time; default dormant unchanged.
- The readiness seam is driven by plain assignment with an explicit
  save/restore of the exact prior shape (`State` is dict-backed; attribute
  writes are key writes), never `monkeypatch.setattr` on a `State`. The
  pre-existing `test_auth.py` seam was converted for the same reason.
- The literal-mutation harness passes the opt-in through its own mechanism —
  its env block, the subprocess's app-construction seam — so the mutated app
  is the enabled surface regardless of what the parent test inherited.

Both assertions of the dormancy readiness test are unchanged in intent: a
governed registry serves 200 while dormant; a degenerate registry answers 503
carrying the readiness payload and never the dormancy detail.

Evidence: the exact CI invocation (`pytest
packages/maistro-turing/backend/tests -v --tb=short`, `REQUIRE_AUTH=false`,
`MAISTRO_DRY_RUN=1`) under the locked pytest 9.2.0 — **146 passed**, zero
failures — plus the full package suite via the migration harness:
`410 passed, 1 warning in 8.35s`.

## Standing clauses honored

1. No activation consent: the env var is an operator declaration that presumes M5
   ADR governance (#27/#858/#859); nothing in this change enables cognition.
2. The bridge code stays in place, gated off — disabled, not deleted (the
   #753/#784 adapter and route handlers are unchanged apart from the gate).
3. Conversation/self-model data stays preserved as domain state (every read
   keeps serving while dormant).
