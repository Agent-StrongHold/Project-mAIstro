# ATTEMPT-RETRO — #2810 native-audio graduation lane (auto-2810-2810-graduate-a-latching-hands-free-native)

## What I tried
- Worked only on #2810 in assigned worktree; incoming tree was mid-merge of `origin/develop` 5fe850ae0 (develop base) with one conflict (`ATTEMPT-RETRO.md`, both-modified) and staged develop-side `docs/planning/epic-2888-slices.{md,json}`.
- Resolved the conflict in place following repo precedent: L2810 retro primary, develop-side #2888 decomposition retro preserved verbatim as a labeled historical appendix; committed merge `84b8440036a711289e31366e5bc7cb38683b5aa7` (tree clean afterwards). Verified `quality/` had zero merge drift (`git diff --numstat` vs pre-merge HEAD empty; the 60-row `shipped-surface-truth.json` delta vs develop is this lane's own addition).
- Read supplied driver logs check-0..4 (all RC=0: sync, ruff, format, 66 focused tests, suite inventory ok), prior result.json (failure was a gemini provider API error, not a tree defect), dispatch issue body (AC1–AC4), ADR-121226-9f2e evidence table (:114–119), and prior result artifact `5862e4323b874a28be34ca13394111be/result.json`.
- Re-ran every gate named in prior findings at the merged head: ruff check, ruff format --check, focused voice/CSP pytest, suite inventory, exact vulture CI argv + `check-vulture-baseline.py`, `check_enumerations.py`, `check-frontend-typed-client.py`, `check-security-inventory.py`, root `tests/test_http_client_sites.py` + `tests/test_shipped_surface_truth.py`, `node --test` transport suite. Re-verified stale-finding refutations in code (`voiceLiveTransport.ts:238-244,324-329` speech_started→interrupt→response.cancel; `services/voice_live.py` usage_report per-user `active` filter).
- Appended the round's evidence to REPAIR-2810-CURRENT.md; no production/test/ledger edits (none justified by reproduced evidence).

## What worked
- Develop-sync conflict resolved and committed: merge `84b8440036`, working tree clean, `git rev-parse HEAD` = committed merge.
- Every deterministic gate passes at merged head 84b8440036: ruff check/format (8029 files), 66 focused pytest, backend suite inventory 5591 identities ok, vulture 1195/1195 zero unclassified (base 5fe850ae0 vs candidate 84b8440036), enumerations "no new gaps", typed-client "none new", security-inventory "67 paths / 26 rows match", root surface tests 52 passed (supersedes stale "3 FAILED" finding), node transport 3 passed.
- Preserved canonical Run execution; no competing authority introduced. No tests changed → no suite-inventory delta required (inventory gate confirms baseline match).

## What didn't
- AC1–AC4 remain unproved by design: ADR-121226-9f2e:114–119 records "Real-provider walkthrough still required" (:116), "Paired device/browser scenario reports not yet collected" (:117), "Real-browser audio-privacy verification still required" (:118), "Owner ratification outstanding" (:119). These require owner-supplied authorized native-provider deployment, consented browser/device walkthroughs, and owner review — not producible by a lane worker.
- Hosted Gate C supplied as "in_progress" is not a reproducible failure or completion; no remote refresh performed (no GitHub mutations permitted).
- Acceptance-state gate (`design_coverage` floor) writes `quality/ac-state.json` in CI and cannot be run locally; last attribution to develop-base measurement stands untested at this head.

## What might work next
- Owner supplies authorized native-provider deployment and runs consented two-turn/barge-in/text↔voice/End walkthrough at final SHA 84b8440036, comparing canonical authorized artifacts.
- Collect paired browser/device measurements and complete outgoing-audio/failure-matrix evidence, including revoked membership and late completion.
- Owner reviews comparison with #2809 and the graduation recommendation; confirm hosted Gate C at final SHA.
- Do not repeat scanner-only repair dispatch without a concrete new failure: all deterministic checks pass; missing owner acceptance evidence is the only blocker.

## Historical appendix — develop-side #2888 decomposition lane retro (landed via merge of origin/develop 5fe850ae0; preserved verbatim per merge-resolution precedent)

### ATTEMPT-RETRO — #2888 decomposition lane (auto-2888-2888-decomposition)

**What I tried**
- Read the full dispatch context (`/home/dev/maistro/jobs/0a835340778a43bb9025566bc9653729/dispatch-context.json`): issue #2888 body + its one comment (children #2889/#2890 dependency note) + the relevant #2882 owner-decision thread (three-chains model, "no Lightning derivation path yet").
- Grounded the plan in reachable evidence: `docs/adr/ADR-021-conductor-seed.md`, `ADR-023-agent-crypto-ops.md:87-98`, `ADR-025-electrum-server.md` (Deferred, `:54`), `ADR-027-lightning-federation.md` (Deferred, `:6`), `docs/specs/SPEC-018-lightning-federation.md` (Proposed, `:6`), `packages/maistro-core/src/maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES:34`, `_PATHS:50-58`, `derive_named:95`, import guard `:20-24`), `protocols/coins.py:67` (CoinLedger one-method boundary), `docker-compose.yml` (no Lightning service), bootstrap `plan.py` (no Lightning answer), and a repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code exists (one unrelated string literal hit).
- Matched the house format of prior decompositions (`docs/planning/epic-2703-slices.md`, `epic-948-slices.md`, JSON item schema).
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, reconciliation notes) and `docs/planning/epic-2888-slices.json` (7 items, exact `{slug,title,p}` schema).
- Validated: JSON schema assertion script (7 items, kebab slugs, P0–P3), `uv run python scripts/check-doc-links.py` → 0 broken relative links (4017 files), `uv run ruff check .` → passed, `uv run ruff format --check .` → 8011 files already formatted.

**What worked**
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. no Lightning path in `_PATHS` at `_crypto.py:50-58`; ADR-027 `status: Deferred` at `:6`), so slices cite real state, not issue-text assumptions.
- Prior-epic format conventions made the JSON contract trivially satisfiable on the first schema check.

**What didn't**
- First draft cited "the import guard at `:26`" in `_crypto.py`; the raise is at `:20-24`. Caught it by re-checking line numbers before committing and fixed via edit.

**What might work next**
- Supervisor validates `epic-2888-slices.json` and seeds the 7 slices into the backlog; the epic owner reviews scope boundaries (slice 5 must not grow CoinLedger balances — that stays #2889).
- When slice 1 (ADR reactivation) lands first, slices 2–6 can proceed in order; none of this plan touches product code, ledgers, or gates.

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
