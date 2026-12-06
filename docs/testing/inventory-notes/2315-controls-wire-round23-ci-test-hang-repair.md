---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: +2
---

# #2315 — round 23: the `test` job hang repaired at its evidence (CI repair lane)

Dispatch block for this round: CI at `c1907163ef` reported `test` = **cancelled**
and `gates-ran` = failure ("Required execution evidence is missing or
non-executed"). The develop-sync conflict named in the same brief was already
resolved in round 21 (`fad39d9a58`; HEAD is 71 ahead / 0 behind
`origin/develop` `a8d0eb89c566`, remote PR head == local HEAD), so this round
is about the cancelled job only.

## What actually happened (read from the job record, not inferred)

`gh api .../actions/jobs/145288214069` (run 47403546121, `test` job):

- step 24 `python -m pytest packages/hive-conductor/backend/tests -v --tb=short`
  started `2026-12-04T19:22:33Z`, conclusion **cancelled** at `2026-12-05T01:00:05Z`;
- the job started `18:59:52Z` and was cancelled `01:00:08Z` — 12h00m;
- the last line the step printed was
  `test_evolution_canonical_graph.py::test_seeding_during_evaluation_cannot_expand_frozen_pair_plan PASSED [ 42%]`
  at `19:26:35Z`; nothing followed for 11h37m.

So the hung test is the next one in that file:
`test_post_seed_during_real_cycle_is_admitted_after_pair_plan`. It does
`cycle_task = asyncio.create_task(client.post("/v1/evolution/cycle"))` and then
`await evaluation_started.wait()` — unbounded. If the route answers before the
harness is entered (its `except Exception` arm returns a 500 with the kind
only), the event is never set and the test waits forever with the answer
sitting unretrieved in `cycle_task`. Step 24 has no per-test ceiling (the
system-python install of `backend/requirements.txt` carries no pytest-timeout,
by the pyproject's own note) and the job had no `timeout-minutes`, so the wait
was the job.

The dispatch excerpt's `[  0%]` lines were a filtered subset, not the tail;
the job log is the evidence used here.

## Why this is a race and not a regression of this branch

- Same file, same test PASSED in the previous CI run on this PR
  (47337577959 at `3abaaf1a9d28`, 0.2s) with an identical resolved package set
  (`requirements.txt` ranges; only `opentelemetry-api` 1.45.3 -> 1.46.0 differ).
- Develop's own push run at `a8d0eb89c566` (47385094038) passed.
- `git diff 3d5b2d5af1f0 a8d0eb89c566` touches nothing on the evolution cycle
  path (`ci.yml` +10 lint step, `main.py` title, `config/first_run.py`, tests, frontend).
- Three local full runs of `packages/hive-conductor/backend/tests` in CI order
  — twice in the uv venv, once in a fresh venv resolving
  `backend/requirements.txt` to CI's exact versions (pytest 9.1.1,
  pytest-asyncio 1.5.0, anyio 4.16.0, httpx 0.29.0, starlette 1.10.0,
  fastapi 0.165.1) — 5026 passed / 120 skipped each, no hang.

The pre-evaluation failure that CI hit is therefore real but not reproduced;
its diagnostic was destroyed by the unbounded wait. This round fixes the thing
that turned it into a 12-hour hang, and makes the next occurrence report
itself.

## Changes

- `packages/hive-conductor/backend/tests/test_evolution_canonical_graph.py`
  - `_await_paused_stage(started, *requests, stage=...)`: races the started
    event against the request tasks under a 30s ceiling; if a request finishes
    first it fails naming `HTTP <status>: <body>` (or the raised exception), if
    nothing finishes it fails naming the stall. Used at the three route-driven
    sites (the hung test, the battle-traversal sibling, the racing-requests
    sibling). `_await_response` bounds the post-release awaits the same way.
  - +2 tests: `test_paused_stage_wait_fails_naming_the_answer_when_the_cycle_never_reaches_the_stage`
    (drives the route's real `except Exception` -> 500 arm with a refusing
    service and asserts the guard raises with `HTTP 500 ... RuntimeError` in the
    message) and `test_paused_stage_wait_fails_at_the_ceiling_when_nothing_finishes`
    (a request that never completes and a stage never entered -> the ceiling
    fires; asserts structure — the cancelled task — not wall-clock).
- `.github/workflows/ci.yml`: `timeout-minutes: 120` on the `test` job (every
  sibling job already names its ceiling; the job normally finishes in ~50 min).
- No production code, ledger, grant or baseline edit. `vulture-baseline.json`
  is untouched: nothing under `packages/*/src` changed.

## Evidence the new guard addresses the named regression

Ad-hoc script (outside the tree), same refused-before-evaluation shape as CI:

- old pattern: `cycle_task.done() == True` (HTTP 500) while `started.wait()`
  still pending after 5s — i.e. unbounded in CI;
- new helper: `AssertionError` after 0.009s —
  `the cycle never reached evaluation; POST /v1/evolution/cycle answered HTTP 500: {"detail":"RuntimeError: evolution failed; see server logs"}`.

## Validation at this head (commands and outcomes in the lane report)

- `ruff check .` / `ruff format --check .` clean.
- `pytest packages/hive-conductor/backend/tests/test_evolution_canonical_graph.py`
  23 passed in both the uv venv and the CI-identical venv, CI step shape.
- Full `packages/hive-conductor/backend/tests` re-run green (CI-identical venv).
- `scripts/check-suite-inventory.py --suite packages/hive-conductor/backend/tests`
  matches with this note's +2 folded in.
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  RC=0, no unbanked identities (no `src` change).

## Residual risk

The intermittent pre-evaluation failure itself is not root-caused (no
reproduction; its diagnostic was destroyed). If it recurs, the job now fails
within the step with the 500 body or the stall named, instead of hanging for
half a day. `test_evolution_service.py` uses the same `await entered.wait()`
shape but against a monkeypatched `run_canonical_evolution_cycle` double, so it
is not on the real executor path and was left alone. `test_chat_streaming.py:547`
has an unbounded `await provider_await_started.wait()` on develop already; not
touched here (outside this PR's evidence).
