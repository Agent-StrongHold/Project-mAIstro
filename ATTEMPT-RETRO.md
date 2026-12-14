# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), round at head 254631c98f

## What I tried
- Resolved the preserved develop-sync merge first: `ATTEMPT-RETRO.md` conflict resolved lane-primary with the develop (#2888) round appended → merge `ea616c9aff`; `git diff --numstat origin/develop -- quality/` = empty.
- Re-verified the prior attempt (d3a8507c26) from source instead of trusting its MERGE-READY: ran its tests (126 passed), read `models.py`/`service.py`/`test_marketplace.py`, the fitness boundary test and ADR-120826-2711.
- F1 removed the second money ledger: `git rm` `protocols/escrow_ledger.py`, `escrow_ledger_impl.py`, `tests/agents/test_escrow_ledger_conformance.py`; restored `test_commercial_ownership_boundary.py` and `protocols/__init__.py` byte-for-byte to develop (the `if "escrow_ledger" in str(path): continue` exclusion was a weakened blocking gate).
- Rewrote `maistro/marketplace/{models,service,__init__}.py`: cap resolved only from `CapabilityResolver(maistro, owner)` (acceptor-supplied capabilities gone); `verify_delivery`/`dispute_delivery` customer-only + state-guarded; Phantom re-checked at release, fail-closed; HTLC-shaped lock with a random conductor-held preimage (not derivable from the public id); `SettlementRecord`/`ConsolidationRecord` evidence with adapter-read balances (inbound free per owner decision, owner superset checked); `settle_to_user` per job under a `ConsolidationFeePolicy` seam; no money adapter or always-pass verifier ships in `src`; `datetime.now(UTC)`.
- Rewrote `tests/marketplace/test_marketplace.py` (36 nodes) with seam fakes in the test module; added `maistro.marketplace` to `CORE_PUBLIC_SURFACE`; recorded `docs/testing/inventory-notes/2892-paid-work-marketplace.md` (+36).
- Commits: `01bc05357b` (fixes), `254631c98f` (trim, surface, note). No `quality/*.json` touched.

## What worked
- `uv run pytest packages/maistro-core/tests -q --timeout=60` → 19675 passed, 1443 skipped, 9 xfailed, 0 failed (661s); the "pre-existing failing test" the prior retro named passes once `uv sync --locked --all-extras` is run.
- `uv run ruff check .` / `ruff format --check .` → clean (8019 files); `uv run mypy --strict packages/maistro-core/src` → 929 files, no issues.
- `check-radon-baseline.py` → 124 → 124 C-or-worse; `radon cc ... --min B` exit 0, average A.
- `check-suite-inventory.py` → ok: 21 suites match (was FAIL +25 before the note); `check-enumerations-provenance.py` → ok after the surface registration; `check-promotion-surface.py`, `check-contract-markers.py`, `check-test-duplicates.py`, `check-merge-markers.py`, `check-credential-authority.py`, `check-doc-links.py` and 13 other `scripts/check-*.py` → exit 0.
- Each fix is proven by a test that fails against the prior code: maistro self-release, Phantom fail-open, cap injection (structural signature guard), missing balances.

## What didn't
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 1: "46 NEW identit(y/ies) not in the ledger" in `maistro/marketplace/{models,service}.py` ("New Vulture debt is not authorized by the trusted base"). The service methods have no production caller; their consumers are open dependencies (#2890 delegation, #2891 settle ledger, the Stronghold Lightning/wallet adapter).
- `scripts/check-reachability-provenance.py` → exit 1: "maistro.marketplace{,.models,.service}: NEW unreachable module absent from trusted base" — "Nothing that runs imports these." Same root cause; `check-ratchet-provenance.py` aggregates both.
- Not fixable in this PR by rule: both need a reviewed grant landed from the base first (two-merge rule), and no in-engine call path is ADR-clean (a graph node reading balances violates ADR-120826-2711 D2; server routes need #2890 identity). The prior attempt never ran these gates.
- Not implemented (out of reach this round): BIP-322 delegation check (#2890), a real Lightning adapter (#2888), the settle ledger (#2891).

## What might work next
- Land a grant PR for `quality/vulture-baseline.json` (+46 identities: 24 `pydantic-declarative-field`, 6 `dataclass-declarative-field`, 14 `core-public-api-surface`, 2 `protocol-and-adapter-port`) and `quality/reachability-baseline.json` (+3 modules, "library-only surface awaiting #2890/#2891 consumers"), then re-run this branch's gates — they go green with no code change.
- Or decide placement with the owner: if the marketplace's first production caller is a Stronghold-side adapter or a server router, that call path replaces both baseline notes.
- Wire `CapabilityResolver` to #2890's BIP-322 delegation verifier when it lands; the seam already takes `(maistro key, owner user id)`.

---

# Appendix — develop round L2886 (issue #2886, merged from origin/develop 0d811a2355)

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
