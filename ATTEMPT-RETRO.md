# ATTEMPT-RETRO — #2884 verifier/writer round (L2884)

## What I tried
- Resolved the preserved develop-sync conflict first: the in-progress merge of `origin/develop` `5fe850ae09` had only `ATTEMPT-RETRO.md` conflicted (3-way: base = #2827 retro, ours = #2884 retro, theirs = #2888 decomposition retro). Resolved ours-primary + labeled historical appendix per the house precedent recorded at `81ecc50aea`; committed merge `2b01caff42`. `git diff --numstat origin/develop HEAD -- quality/` and vs `3c6ff1c6f7` both empty — no ledger rows touched by the merge.
- Read the authoritative issue body from dispatch-context.json: five checkbox acceptance criteria. All 53 issue comments are bot progress/retro boilerplate; no owner decisions amend scope. Job directory contains no `check-*.log` files (verified with ls).
- Read `scripts/check-stale-baselines.py` and all 19 tests for meaning, not vacuity: fail-closed ancestor/commit/path validation, drift across 6 states, digest check, empty-inventory refusal; `test_rerendered_fixture_passes_drift_check` documents by its own comment that a hand re-pin passes.
- Ran the battery at merged head: `uv sync --locked --extra dev`; `uv run pytest tests/test_check_stale_baselines.py tests/test_check_suite_inventory.py tests/test_m1_golden_baselines.py -x -q` → 116 passed; `uv run pytest tests/cross_product_parity/test_cross_product_parity.py -q` → 45 passed (merged #2883 oracle v2 green); `uv run ruff check .` → all checks passed; `uv run ruff format --check .` → 8019 files already formatted; `uv run python scripts/check-suite-inventory.py` (CI argv from ci.yml:787) → exit 0, 21 suites match, 41564 unique identities.
- Probed the gate against the production tree with uncommitted /tmp inventories: registering `tests/golden_baselines/manifest.json` pinned at its actual lock commit `48ec425421` with its real derivation paths → `ok: 1 artifact(s)`, exit 0; same artifact pinned at pre-merge `3c6ff1c6f7` → `FAIL: ... stale since 3c6ff1c6f7: tests/cross_product_parity/harness.py`, exit 1.

## What worked
- The develop sync resolved cleanly once diagnosed; the auto-merge had staged everything except the per-lane retro file, and the precedent made the resolution mechanical.
- AC-5 (self-check: deliberately stale fails, re-derived passes) is proven two ways: 19 CLI tests in real throwaway Git repos (within the 116 passed) and the two real-tree probes above.
- The merged tree is internally consistent: suite inventory gate exit 0, ruff clean, quality/ byte-identical to both parents, merged oracle v2 tests green (45 parity + m1 golden tests inside the 116).

## What didn't
- AC-1 UNMET: no production inventory exists — `grep -rln derived_from_commit` over JSON/YAML returns nothing outside scripts/tests.
- AC-2 UNMET: `grep -rn check-stale .github/` returns nothing; `scripts/check-stale-baselines.py:2-5` itself forbids required-CI wiring until the inventory and replayable capture adapters are reviewed.
- AC-3 UNMET: no capture tooling exists; the tests' own recapture is a documented hand re-pin, so hand-edited provenance is not detectable/refused yet.
- AC-4 UNMET: golden oracle v2, reachability baseline and egress classification list are registered nowhere; `quality/` untouched vs origin/develop.
- My first combined `grep -c ... && pytest` probe exited 1 because `grep -c` returns 1 on zero matches, short-circuiting pytest — caught by rerunning the suites individually (45 passed; the 116 run had already passed).

## What might work next
- Implement round (not verifier): build the production inventory by inventorying real consumers first (golden v2 capture scripts + observations, `quality/reachability-baseline.json`, the egress classification list in `scripts/check-model-egress.py`), with true derivation paths.
- Write capture adapters that write provenance (sha256 + derived_from_commit + derivation_paths) as a byproduct of a real capture run, so a hand edit is detectable by re-running the capture; only then register AC-4's first three artifacts from develop's trusted base.
- Wire `check-stale-baselines.py` into `.github/workflows/ci.yml` only after the inventory is real; the CLI already refuses empty inventories, so a fake-green no-op wiring is impossible but also pointless until registration exists.

## Historical appendices (full text preserved in git history at `2b01caff42`/`0d811a2355`)
- **L2886 round (issue #2886, run-scoped approval decision), landed in develop as `0d811a2355` (#2897):**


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
