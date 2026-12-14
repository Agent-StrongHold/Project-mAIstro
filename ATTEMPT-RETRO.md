# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), verification+sync round at head e36873b2fd

## What I tried
- Verified the prior round from source at 806bb8ac5f instead of trusting it: read issue #2892 + its 32 comments from dispatch-context.json (fee — final: customer→maistro FREE, mild consolidation tier is the only fee), read marketplace models/service/__init__/tests/inventory note, mapped all 4 acceptance criteria to named tests and read their asserts.
- Ran the battery: ruff check/format clean; mypy packages/maistro-core/src clean (929 files); pytest marketplace 36 passed; fitness boundary tests 19 passed; check-suite-inventory (21 suites OK), check-enumerations-provenance, check-promotion-surface, check-shipped-surface-truth --require-clean, check-doc-links, check-contract-markers, check-test-duplicates, check-merge-markers, check-credential-authority all exit 0.
- Ran the two blocking gates with CI's exact arguments (vulture-ratchet.yml:82-86): check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*' → exit 1: 46 NEW identities (24 pydantic-declarative-field, 6 dataclass-declarative-field, 14 core-public-api-surface, 2 protocol-and-adapter-port) + "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first."; check-reachability-provenance.py → exit 1: 3 NEW unreachable modules (maistro.marketplace, .models, .service); check-ratchet-provenance.py (aggregator) exit 1.
- Confirmed the gate mechanics: check-vulture-baseline.py loads authorizations from the merge base (prov.load_authorizations(RATCHET, base=trusted_ref.base_sha)); the merge-base quality/ratchet-authorizations.json has 0 marketplace entries → an in-branch ledger edit cannot green this gate (two-merge rule).
- Synced the branch with origin/develop 0d811a2355 (#2897 run-scoped approval decision): merge e36873b2fd; the single ATTEMPT-RETRO.md conflict resolved lane-primary with the develop L2886 round appended as a labeled appendix (ea616c9aff convention); `git diff --numstat origin/develop -- quality/` = empty (develop touched no quality/ files; no row drift).

## What worked
- Post-merge battery at e36873b2fd: full pytest packages/maistro-core/tests 18328 passed / 1438 skipped / 9 xfailed / 0 failed (781s) + tests/extensions 1351 passed / 5 skipped (36s) = 19679 passing; marketplace 36 + commercial-boundary 19 + #2897's 4 new approval-refusal tests all pass; ruff check/format (8026 files) and mypy (929 files) clean; suite-inventory 21 suites OK after the merge.
- All four issue acceptance criteria are implemented with meaningful executed tests (asserts verified by reading: AC1 balances asserted as adapter-reported not engine-computed with inbound free; AC2 a 1e9-sat bounty refused without cap plus a structural signature guard on accept_bounty; AC3 refund+strike; AC4 bench score from Lightning key).

## What didn't
- The two grant-dependent gates fail identically before and after the sync — no code defect: the reviewed grant must land on develop FIRST (two-merge rule; the script itself says "land a reviewed grant first"), and this lane cannot mutate GitHub or edit quality/*.json outside an explicit CI-repair round.

## What might work next
- Land the grant PR on develop: quality/vulture-baseline.json +46 rows (24 pydantic-declarative-field, 6 dataclass-declarative-field, 14 core-public-api-surface, 2 protocol-and-adapter-port); quality/ratchet-authorizations.json vulture+reachability entries; quality/reachability-dispositions.json LIBRARY group for maistro.marketplace{,.models,.service} (pattern: events-envelope-library). Then re-run this branch's gates — they go green with no code change.
- Then #2890 BIP-322 delegation wires into CapabilityResolver (seam already takes (maistro key, owner user id)) and #2891's settle ledger adopts settle_to_user.

---

# Appendix — develop round L2886 (issue #2886, merged from origin/develop 0d811a2355)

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

---

# Appendix — develop round auto-2889 decomposition repair 2 (issue #2889 slice plan, origin/develop 09ad85d61e)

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
