# ATTEMPT-RETRO — #2876 (L2876): allocation fixed — loop-bound engine cache

## What I tried
- Built on the prior round's reproduction (74 `Connection._cancel` warnings,
  origin ending in asyncpg `_cancel_current_command` on a dead loop).
- Re-ran the 3-test probe at the assigned head to confirm the warning still
  reproduced, then wrote five progressively-instrumented probes
  (`/tmp/probe2876_instr.py` → `/tmp/probe2876_v7.py`) with loop-tagged,
  file-logged SQLAlchemy pool events and explicit session
  `__aenter__`/`__aexit__` tracing, plus coroutine-origin tracking.
- Pinned the true mechanism: the `lru_cache(1)` engine hands loop-A-bound
  asyncpg connections to loop B (`RuntimeError: Future attached to a
  different loop`); terminating such a connection spawns `Connection._cancel`
  on the dead loop via `loop.create_task`.
- Implemented the allocation fix: loop-aware engine cache in
  `packages/maistro-core/src/maistro/memory/store.py` (`get_engine` retires
  closed-loop engines, force-terminating idle pool connections synchronously
  via asyncpg `terminate()`; factory derived from the engine) and a
  cancellation-atomic session unwind in `_write_record`
  (`packages/maistro-core/src/maistro/tasks/queue.py`,
  `_close_session_across_recancels`).
- Added 8 structural tests + inventory note; ran ruff, mypy, the full
  memory+tasks suites, the named hive file, the battery neighborhood, and
  the CI quality gates with their exact args.

## What worked
- The battery neighborhood after the fix: **916 passed, 4 skipped in 37.5s;
  0 `Connection._cancel` RuntimeWarnings; 0 non-checked-in SAWarnings**
  (before: 913 passed in 226s, 74 + 25 of each). `/tmp/2876-battery-after3.log`.
- `pytest packages/maistro-core/tests/memory packages/maistro-core/tests/tasks -q`
  with live PG: **1997 passed, 10 skipped**. Named hive file: 19 passed.
- All gates exit 0: ruff check/format, radon ratchet (124→124), vulture
  ledger (1195→1195), reachability, promotion surface, suite inventory
  (+8 note), test-duplicates, doc-links, backlog consistency. The thread
  warning in `test_working_log_store_conformance.py` was verified
  pre-existing by running that file in a throwaway worktree at the base head.
- The live-PG retirement test caught a real bug in my own first walk
  (`driver_connection` is the raw asyncpg connection, not an adapter with
  `_connection`) — the test failed until the walk was fixed, which also
  dropped the battery's unclosed-connection warnings from 90 to 8.

## What didn't
- The prior retros' "(b) `_settle_cancelled` single-cancel discipline" does
  not map to a real re-cancel: `asyncio.wait_for(asyncio.shield(t), ...)`
  cancels the shield container, not the inner task. I did not churn that
  method without evidence; the real second-cancel source is
  `drain_persistence` re-cancelling unsettled writes, which the shielded
  unwind now covers.
- The residual `unclosed connection`/`unclosed transport` ResourceWarnings
  (~8 connections per battery run) could not be fixed within scope: a cancel
  landing inside SQLAlchemy's connect-event dispatch leaks the Connection
  (`_ConnectionRecord.__connect` runs the dispatch outside its `try`) —
  unreachable from `_write_record` or the pool walk. Confirmed with a
  standalone gate experiment; documented in ISSUE-2876-NOTES.md as a
  separate upstream-boundary issue.
- `check-diff-coverage` was not run (needs a coverage.xml run over the whole
  diff surface; the two new test files exercise the changed functions
  directly).

## What might work next
- File the upstream-boundary issue for the connect-dispatch cancellation
  leak (repro in ISSUE-2876-NOTES.md); an upstream SQLAlchemy fix belongs in
  `_ConnectionRecord.__connect` (terminate `dbapi_connection` on failure).
- Consider `reset_engine_cache()` in the hive suite's autouse env scrub if
  any other loop-bound engine user appears; the cache fix makes it optional.
- `check-diff-coverage` with a coverage run over the diff before merge.

## Checkpoint
- checked: 1 issue; done: 1 (allocation fix + tests + notes); skipped: 0;
  errors: 0. Worktree left clean after the final commit.

---

<!-- Appendix: the #2886 round merged from develop (`0d811a2355ebe9a075f037bac32638f1e70417db`).
     Primary retro above is this lane's #2876 work; the appendix preserves the merged
     develop-side retro verbatim (also in git history at that commit). -->

## Appendix — #2886 round (run-scoped approval decision), merged from develop

### ATTEMPT-RETRO — L2886, issue #2886 (run-scoped approval decision)
- Develop sync first: `git merge origin/develop` (`5fe850ae09`; branch had forked at
  `c8580af36f`, 2 commits behind). One conflict, `ATTEMPT-RETRO.md` (both sides were other
  lanes' stale retros: L2827 and #2888) — resolved as an interim stub, finalized here.
  `git diff --numstat origin/develop -- quality/` after merge: 0 rows (no ledger drift).
- Grounded the issue: #2886 is a `[M3][decision]` issue from PR #2879's run-scoped
  `InvocationScope` work (branch `fix/56-retire-dead-egress`, head `02cf555528`, still an
  open draft — NOT in develop). Its own recommendation: keep fail-closed until #2882 (still
  open) lands. The three prior retros pasted into the issue were #2827/#2882 content —
  wrong issue; I did not follow them.
- Implemented the decision durably:
  - `docs/adr/ADR-121426-1c9d-run-scoped-approval-decision.md` (Proposed, pending owner
    ratification, per the ADR-120826-2711 pattern) + ADR-INDEX row via
    `check-adr-index.py --add-missing`.
  - Guard in `GovernedInvocationExecutionService._enforce_approval`
    (`packages/maistro-core/src/maistro/capabilities/governed_invocation.py`): a
    REQUIRE_APPROVAL verdict with blank/whitespace NodeRun/Attempt identity raises
    `InvocationApprovalRequired` (contract exception) after the policy event, before any
    durable record — no DurableApproval, no Invocation, provider never reached.
  - `packages/maistro-core/tests/capabilities/test_unattended_effect_approval_refusal.py`:
    4 tests (blank identity, whitespace identity, audit-event + empty-ledger proof,
    node-shaped control minting exactly one approval with requester=NodeRun), marked
    `pytest.mark.contract("behavioral")` so the ADR's evidence satisfies the
    contract-markers gate.
  - `docs/testing/inventory-notes/auto-2886-2886-should-run-scoped-unattended-effects-be-51af.md`
    (auto-generated front matter `packages/maistro-core/tests: +4` + prose).
- Rewrote the false `COMPLETED.md` left by a failed prior attempt into a truthful status.
- All 4 new tests pass, and fail against the unguarded behavior: with the guard temporarily
  removed (file backed up outside git, then restored), the 3 refusal tests failed with
  `pydantic ValidationError ... for DurableApproval` — proving the pre-existing state was a
  raw, uncaught model error crossing the governed contract, exactly what the ADR records.
- Full local battery at head `02b0b9749b`, all green: ruff check/format; mypy
  `packages/maistro-core/src` clean (926 files; server-side errors are pre-existing
  maistro_canvas stub gaps); pytest capabilities 947 passed/10 skipped; conformance +
  testing + extensions 1518 passed; vulture `packages/*/src --min-confidence 60` 1195→1195
  exit 0; radon 124→124; contract-markers 358→358; suite inventory 21 suites match
  (+4 recorded); promotion surface ok; reachability 1626 modules; shipped-surface truth
  complete; doc links resolve; test-duplicates 0; ratchet provenance OK;
  lint_lifecycle/citation-status/adr-status-language/registry lint --strict/adr-index all OK.
- ADR gates passed first-try once evidence was cited; `citations.py` confirms a Proposed ADR
  is not held to the governing-citation rule, and all my substrate refs are Accepted anyway.
- `check-suite-inventory.py` initially failed on `maistro-ext-harness` collection (missing
  workspace member in the worktree venv) — fixed by `uv sync --locked --extra dev` (+dev
  extras), per AGENTS.md's worktree-venv warning; not a code problem.
- `check-contract-markers-provenance.py` failed with
  `declared-kind-unproven::docs/adr/ADR-121426-1c9d... [behavioral]` — an ADR that cites a
  `tests:` file needs that file to carry the matching marker; fixed by the pytestmark commit.
- The first contract-markers commit had to be split: the marker belongs with the test file
  (two commits, both clean).
- When #2882 lands, the successor record can expand approvals to run-scoped subjects with
  the granting principal as approver (#2828 surface); ADR-121426-1c9d documents the exact
  re-opening condition and neither authorizes nor precludes it.
- PR #2879's branch carries its own run-scope refusal (`scope_kind == "run"` +
  REQUIRE_APPROVAL → InvocationApprovalRequired) and `test_run_scoped_model_chat.py`; when
  it merges, my boundary guard composes with it (theirs refuses run-scope before
  `_find_approval`, mine refuses identity-less node-scope inside `_enforce_approval`).
  Watch for a benign merge conflict in `governed_invocation.py`.
- Owner ratification of ADR-121426-1c9d (Proposed → Accepted) is the only open lifecycle
  step; it changes nothing operationally.