# REPAIR-NOTES-1615-round5 — salvage: discard superseded inspection answers

Salvage round dispatched at head `3e1d7477e` (branch `auto-1615`, PR #2638) with
the worktree carrying one uncommitted edit (backed up first as
`wt/incoming-backups/incoming-1615-20261202T014539.patch`, then continued).

**What the dispatch's blocks looked like at capture time.** The
`dispatch-context.json` check-run snapshot (07:45Z) shows `integration-scope`
and `hive-conductor-e2e-ui` both `completed success` at this head, with every
other check green except `test` and `Coverage gate` still in progress. The
"in_progress" integration-scope block in the lane brief was stale; the
round-4 Dockerfile fix is hosted-confirmed. Nothing in this round touches that
root cause.

## The salvaged defect (real, not cosmetic)

`DesignStudio.tsx`'s `stepTo(sequence)` is the inspect-at-N read every
`seq N` timeline button fires. Those buttons stay enabled while an answer is
pending, the panel header renders `Inspect at sequence {ttSelected}`, and the
fork acts on `ttSelected`. `stepTo` is an event-handler flow — unlike the
component's two effect-driven reads it has no `cancelled` cleanup to lean on —
so a slow answer for sequence 2 landing after sequence 5 was selected
installed sequence 2's inspection under the header "sequence 5" and left the
fork aimed at 5 while the reviewer read 2's evidence. That is a defect inside
AC1's "inspect-only view … at sequence N", and it would make the fork's
durable reason cite evidence that is not what is on screen.

Reproduced in the browser (see below) before the fix: header "Inspect at
sequence 2", body `state-hash-1 · 1 events · clarity 4.5 passed @ r1`.

## What this round changed

1. **`packages/hive-conductor/frontend/src/pages/DesignStudio.tsx`** (the
   salvaged +7 lines): a `ttRequestedRef` records the sequence the latest
   click asked for; after the `apiGet` settles — on the ready path and in the
   `catch` — a superseded answer returns before touching state. No new API
   call, no new write, no browser storage.
2. **`packages/hive-conductor/tests/e2e/design-studio-time-travel.spec.ts`**
   (+1 Playwright test): sequence 1's route is held until sequence 2's answer
   is on screen, then released; after the response body finishes and a frame
   boundary passes, the header, state hash, score row, `aria-current` row and
   fork-target button must all still name sequence 2 and nothing of
   sequence 1's answer may be present.
3. **`packages/hive-conductor/backend/tests/test_design_studio_time_travel_contract.py`**
   (+1 pytest node): the static scan the suite already uses — `stepTo` must
   carry the supersession check ahead of every settlement (ready, malformed,
   failed), with a built-in negative control (guard text stripped → exactly
   three unguarded settlements).
4. Inventory note delta `+25 → +26` for the conductor backend suite; e2e
   README row extended.

## Evidence (all firsthand, this worktree, this head)

- Browser spec under the image-exact layout (Dockerfile COPY allowlist copied
  to a scratch dir, Playwright 1.65.1 + esbuild 0.28.1 + React 19.2.0 pins,
  chromium 1255): **4/4 passed** with the guard; with the two guard lines
  stripped from the scratch copy only, the new test **fails** showing
  sequence 1's state under "Inspect at sequence 2" (3 passed, 1 failed).
- Contract scan: 7 passed; pointed at `HEAD`'s pre-guard page source it
  reports unguarded settlements at three offsets, and none on the worktree.
- `tsc -p tsconfig.json --noEmit` clean; `npm run lint` (ESLint + keyboard
  control check) clean; `check-frontend-api-routes.py` ok (194 call sites);
  `check-frontend-typed-client.py` ok; `tests/test_playwright_harness_import_closure.py`
  + version parity 5 passed; `ruff check .` / `ruff format --check .` clean;
  `check-suite-inventory.py --suite packages/hive-conductor/backend/tests` ok
  (4923 = baseline + Σ deltas); doc links resolve.

## ⚠ Concurrency finding — a second writer is active in this worktree

During this round two files I never edited changed under me, by absolute path
from a process whose cwd is **not** this worktree (so no lane driver owns it;
the only lane jobs alive target `auto-1615` (this one), `auto-805`, `auto-61`):

- `packages/hive-conductor/backend/services/dag_run_time_travel.py` —
  rewritten 01:47:57 → 01:53:52 local
- `packages/hive-conductor/backend/tests/test_dag_run_time_travel_routes.py` —
  rewritten 01:50:10 → 01:53:29 local

Their content is coherent for this codebase: `_fence_decisions` is moved from
`metadata["hitl_answers"]` to the durable `fence_decisions` ledger via
`maistro.graph.durable_runs.stores.fence_decisions_of(record)`, with the
route tests' scenarios adapted. A pytest snapshot taken mid-edit (01:52)
failed `test_proof_run_opens_in_studio_time_travel_and_forks` with empty
`fence_decisions`; by 01:59 the same pair passed 26/26, so the writer's state
is currently green.

Per one-writer-per-worktree those edits are **not mine to commit, revert, or
review for acceptance**. This round's commit therefore stages only its own
files by explicit pathspec and leaves the two files exactly as found. The
integrator must decide who owns that change before the next push (it moves
AC1/AC3 evidence: the fence-decision rows the timeline carries).

## Acceptance at this head

- **AC1** — Studio opens a proof Run and steps to a sequence: unchanged in
  substance from round 4 (hosted e2e-ui green at `3e1d7477e`); this round
  closes the stale-answer hole in the step-to-N view and proves it in the
  browser and in the static scan.
- **AC2 / AC3** — unchanged; no fork path, store, or projection change here.
- **AC4** — still NOT met at the PR level: head branch is `auto-1615`, not
  `feat/m7-a16-studio-time-travel` (base `develop` ✓). GitHub mutation;
  integration-handoff action.
- **Hosted rollup** — not observable from this lane (no push). At dispatch
  capture every check at `3e1d7477e` was green except `test` and
  `Coverage gate` in progress.

## Residual risks / handoff

- The concurrent rewrite of `dag_run_time_travel.py` + its route tests is
  uncommitted in this worktree and unreviewed by this lane; it needs an owner
  and its own verification before it rides the next push.
- AC4 branch rename and the push remain with the integration handoff.
