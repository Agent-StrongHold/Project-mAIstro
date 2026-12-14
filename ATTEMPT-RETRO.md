# ATTEMPT-RETRO — #2810 native-audio graduation lane (auto-2810-2810-graduate-a-latching-hands-free-native)

## What I tried
- Found the worktree mid-merge (`0d811a23` = origin/develop~1, #2886 lane; `ATTEMPT-RETRO.md` + `docs/adr/ADR-INDEX.md` conflicted). Backed up both diffs to `../incoming-2810-midmerge*.patch`, resolved in place (both ADR rows kept; L2810 retro primary, develop retro as labeled appendix), committed `46afedd356`; merged the stated base `09ad85d61e` as `b45e83455b` (same single conflict). No reset/restore/checkout/clean.
- Re-verified all six prior findings against code and gates rather than summaries; ran every named gate at each head with CI's exact argv (ruff, vulture, enumerations, typed-client, security-inventory, suite inventory, root surface tests, focused pytest, node transport, Playwright, frontend lint/tsc/build/a11y/api-routes/keyboard, ADR gates, doc links, merge markers, layout).
- Audited the issue's session design against the implementation and found one real gap: no `track.onended` handling for headset removal. Fixed in `voiceLiveTransport.ts` + `VoiceLiveControls.tsx` (`1caa04f15e`), pinned with Node transport tests (+2) and a Playwright browser scenario (+1, `d1b1a8f88e`), each shown to fail against the pre-fix code. Inventory note `docs/testing/inventory-notes/2810-live-voice-headset-removal.md` (+0 pytest); ADR-121226-9f2e AC3 row updated.
- Reproduced Gate C's local pre-flight steps; measured the acceptance-state bound with `--show-bounds`.

## What worked
- Develop sync complete: `git merge-base --is-ancestor 09ad85d61e HEAD` true; `git diff --numstat origin/develop -- quality/` = `60 0` (own rows, none lost); tree clean after every step.
- Every deterministic gate exits 0 at `d1b1a8f88e`: vulture 1195→1195, enumerations "no new gaps", typed-client "none new", security inventory 67/26, suite inventory 5591 ok, pytest 66 + 52, node 5/5, Playwright 6/6 (Chromium), tsc ×2, vite build, ADR/lifecycle/citation/contract-marker gates.
- Prior findings (a)(b)(c)(e)(f) confirmed fixed in code (`voice_live.py:43,188` shared_client; `check_enumerations.py:173`; `usage_report` per-user `active`; `speech_started`→`interrupt()`→`response.cancel`). Finding (d) refuted by definition: `check_ac_state_impl.py:850-851` excludes `Proposed` ADRs from `design_coverage`; the ADR is `Proposed`.
- Regression proof both layers: Node `expected: 1 / actual: 0` pre-fix; browser plate stuck on "Listening · Live ON" pre-fix.

## What didn't
- Hosted Gate C (Docker install smoke) and the acceptance-state measurement cannot run here: `check-ac-state.py --run-tests` is `pytest -m ac` over 12 roots (2559 tests, "80 errors during collection" without the stack). Both UNVERIFIED at the final SHA; neither attributable to this lane.
- First Playwright draft of the headset scenario failed with "Failed to execute 'createMediaStreamSource' on 'AudioContext': parameter 1 is not of type 'MediaStream'" — on the secure local origin the spec keeps the real AudioContext; fixed by stubbing `AudioContext`/`AudioWorkletNode` inside the scenario's `page.evaluate`, as the insecure-origin path already does.
- Two debug runs were wasted on a config typo (`voice-live-config.ts`): "Error: … does not exist". Caught by reading the saved log.
- AC1–AC4 owner evidence remains unprovable from a lane worker (ADR-121226-9f2e evidence table).

## What might work next
- Owner runs the consented real-provider walkthrough (two turns, barge-in, text↔voice, End, physical headset removal) at the final SHA and attaches paired device/browser reports.
- Owner reviews the #2809 comparison and ratifies ADR-121226-9f2e (Proposed → Accepted is what would move `design_coverage`).
- Confirm hosted Gate C and the Acceptance-state job on the merge-queue run for the final SHA; no local action can substitute.
- Do not dispatch another scanner-only round: every deterministic gate is green; the only remaining items are owner evidence and hosted runs.

## Historical appendix — develop-side L2886 retro (landed via merge of origin/develop 0d811a23; preserved verbatim per merge-resolution precedent)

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

## Historical appendix — develop-side #2889 decomposition lane retro (landed via merge of origin/develop 09ad85d61e; preserved verbatim per merge-resolution precedent)

# ATTEMPT-RETRO — #2889 decomposition repair round 2 (auto-2889-2889-decomposition @ 8bb5b86db7)

## What I tried
- Develop sync (the named previous block): found the worktree mid-merge with a stale MERGE_HEAD (`5fe850ae09`, one commit behind `origin/develop` `0d811a2355`) and a conflicted `ATTEMPT-RETRO.md`. Resolved per house pattern (this lane primary, other lanes' retros as appendices) and committed `683040f48a`; then `git merge origin/develop` brought `0d811a2355` (L2886 approval guard + ADR-121426-1c9d), same single-file conflict, resolved and committed `8bb5b86db7`. Branch now 4 ahead / 0 behind origin/develop; `git diff --numstat origin/develop -- quality/` = 0 rows (no ledger drift); worktree clean.
- Focused re-validation of the deliverables at the merged head: JSON+MD contract assertion (7 slices, exact `{slug,title,p}`, P0–P3, kebab slugs, slugs match md headings); `uv run ruff check .` pass; `uv run ruff format --check .` 8022 files formatted; `uv run python scripts/check-doc-links.py` 4026 files / 0 broken; `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -x -q` → 13 passed.
- Claim re-verification against reachable production code: `protocols/coins.py:67` CoinLedger still exactly one method (`charge_usage`), matching the issue's premise; `runs/admission.py:85 admit_direct_work` + `runs/chat_admission.py` exist, no `graph/admission.py`; no `quota_pacing`/`shadow_price`/`fleet_ops` in packages/*/src (Slice 6 "new in this epic" annotation holds); all 7 cited ADRs exist — note the issue body's "ADR-004 (CoinLedger)" is actually `ADR-004-agent-spec.md`; the doc correctly cites `ADR-100826-c0e1-coin-ledger-billing-identity.md` (confirmed by the `coins.py:74` docstring); all 5 cited src paths exist; issue-body AC-1..AC-4 match the doc's acceptance criteria verbatim.

## What worked
- Two-merge resolution preserved every lane's retro (full texts in git history at `683040f48a`/`8bb5b86db7`) while fully syncing develop; zero quality-ledger drift.
- The develop sync introduced nothing that contradicts the slice plan: governed_invocation guard, golden-baseline v2, and parity oracle landings touch none of the 11 paths/ADRs the plan references — re-verified, not assumed.

## What didn't
- The driver's promised `check-*.log` files are absent from the job directory (only dispatch-context.json / events.jsonl / manifest.json / state.json) — deterministic checks were re-run locally instead, all green.
- "Container scan + SBOM + cosign" CI gate was still `in_progress` at dispatch: an infra gate a docs-only lane cannot affect, and not a failure.

## What might work next
- Supervisor validates `docs/planning/epic-2889-slices.json` (7 items) and seeds the slices into the backlog; implementation lanes start with `wallet-balance-model` (P0).
- Slice 6 implementer decides where the shadow-price board lives (no `fleet_ops` package exists in-repo yet); Slice 3 implementer keeps the gate outside the spine per ADR-120826-2711 and adds a negative fitness assertion if it ever drifts.

## Historical appendices (full text preserved in git history at `683040f48a` / `8bb5b86db7`)
- **#2889 salvage round 1** (`f7f4497819`→`192eeb06be`): salvaged Slice 3 zero-balance-gate placement outside the admission spine per ADR-120826-2711 Decisions 2–3; fixed nonexistent `graph/admission.py`→`runs/admission.py`; marked `fleet_ops/quota_pacing.py` new-in-epic; fitness gate 5 passed.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with evidence-first file:line citations (`epic-2888-slices.{md,json}`).
- **L2886 round** (`0d811a2355`): run-scoped approval refusal guard in `governed_invocation.py` + ADR-121426-1c9d (Proposed) + 4 refusal tests.
