# ATTEMPT-RETRO — merge resolution (develop sync 0d811a2355 into L2863 at 1aa03786)

> Per-lane scratch. Both sides of the conflict preserved below; full texts in
> git history at `dec73d27da` (L2863 CI-repair round) and `0d811a2355`
> (develop, #2886 run-scoped approval decision lane).

## L2863 (HEAD side) — catalog package #2863, develop-sync resolution round

## What I tried
- Inherited a mid-merge develop sync (MERGE_HEAD `0d811a2355` = the develop base in the lane brief; the only conflict was the per-lane `ATTEMPT-RETRO.md`): resolved it preserving both lanes' retros per the established `ebab774f7a` pattern; `git diff --numstat origin/develop -- quality/` = empty (no ledger drift).
- Re-ran the gate battery with CI's exact argv on the merged tree (see What worked) and re-verified issue #2863's DoD from production code + tests + a live CLI run (17 named DoD tests in `packages/maistro-catalog/tests/test_catalog.py`; `maistro-catalog templates|formats|widgets` renders dragons-new-friend from the packaged YAML, jungle-coloring-adventure as the non-book pattern on the same loader, 4 formats with trim/binding/page_bounds/pricing/active, 3 widgets with canonical capability refs).
- Re-proved the m1-convergence-freeze policy state end to end: rc=1 without the label (new "Product catalog" subsystem); rc=0 with `--exception` plus a plan carrying all four `required_plan_fields` markers — the freeze is passable without weakening anything; only PR-side artifacts remain.

## What worked
- Merged tree: ruff check + format --check clean (8030 files); `packages/maistro-catalog/tests` 43 passed; `packages/maistro-ext-harness/tests` 273 passed (incl. the CI-failing `TestPolicySync::test_embedded_roots_equal_the_repository_namespace_policy`, fixed by `dec73d27da`); incoming #2886 guard tests 4 passed; capabilities suite 947 passed/10 skipped; `tests/test_verify_wheel_imports.py` 23 passed.
- Gates: vulture 1195=1195 rc=0; radon 124=124 rc=0; promotion-surface ok; dependency-namespaces ok; suite-inventory 22/22 (41592 unique node IDs, 0 duplicates); shipped-surface-truth `--require-clean` complete.
- `check-m1-convergence-freeze.py --base 0d811a23 --exception` + complete plan → rc=0 "no unapproved new architecture island".

## What didn't
- The freeze without `--exception` fails by design ("new architecture subsystem(s) require the m1-convergence-exception label: Product catalog"). The exception is a PR label + plan text from the PR body (`scripts/check-m1-convergence-freeze.py:420-439`, `M1_CONVERGENCE_EXCEPTION_PLAN`/`GITHUB_EVENT_PATH`) — PR-side, not fixable in-tree by a no-mutation worker.
- pip-audit and hive-conductor-e2e-ui remain locally unproven (registry outage per its own log / Docker UI e2e); the merged diff touches no UI, hive-conductor, or dependency-manifest files beyond what develop already ships.

## What might work next
- Supervisor: add `m1-convergence-exception` to PR #2873 and put the four plan-field markers (Architecture rationale: / Canonical owner: / Disposition owner: / Retirement/convergence path:) in the PR body — that alone clears formal-conformance's policy step, proven passable above.
- Hosted CI re-run on the merged head; pip-audit is the only locally-unprovable code-side job.
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints; "renders in the shell" UI-scope owner decision (#2860/#2862); JSON exports when #2866's importer lands.

---

# ATTEMPT-RETRO — L2886, issue #2886 (run-scoped approval decision)

## What I tried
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

## What worked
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

## What didn't
- `check-suite-inventory.py` initially failed on `maistro-ext-harness` collection (missing
  workspace member in the worktree venv) — fixed by `uv sync --locked --extra dev` (+dev
  extras), per AGENTS.md's worktree-venv warning; not a code problem.
- `check-contract-markers-provenance.py` failed with
  `declared-kind-unproven::docs/adr/ADR-121426-1c9d... [behavioral]` — an ADR that cites a
  `tests:` file needs that file to carry the matching marker; fixed by the pytestmark commit.
- The first contract-markers commit had to be split: the marker belongs with the test file
  (two commits, both clean).

## What might work next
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
