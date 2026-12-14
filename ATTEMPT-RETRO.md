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
