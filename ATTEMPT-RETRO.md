# ATTEMPT-RETRO — L2870 (#2870) CI-repair round at `2386844afa` (develop-sync conflict resolved + acceptance-state gate fixed)

## What I tried

- **Resolved the preserved develop-sync conflict (the named previous block)**: merged `origin/develop` `5fe850ae09` (#2883 parity oracle v2, #2894 epic-2888 slices) — single `ATTEMPT-RETRO.md` conflict resolved L2870-primary with the develop-side round as a labeled appendix → `a22ab8e5db`. `git diff --numstat origin/develop -- quality/` = 30+/0− (only the branch's shipped-surface-truth generation-route classifications); all six #2870 services/routes files byte-identical to `579cfb1604cb`.
- **Reproduced the hosted "Quality / Acceptance state" failure locally** with CI's exact step (`uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 5fe850ae09…`, dedicated pg container `maistro-2870-pg` on :5487, `alembic upgrade head`): two real findings, neither cosmetic — (1) decision mandate FAIL: ADR-113026-8c41's #2870 amendment rewrote the normative decision with no owned evidence; (2) ratchet FAIL `markers_without_criterion: 15 exceeds the ceiling of 2` — 13 invented `#2870/<scenario>` markers in `test_evolution_generation_stack.py` named no declared criterion (the other 2 are the pre-existing ADR-070126-6386 rows at the ceiling).
- **Fixed both by declaring criteria, not touching ledgers** (`2386844afa`): **AC-10** newly claims the amended `cadence_authority` token vocabulary (`agent-authorized` / `no agent authority`), pinned by co-marking the existing AC-1/2/5 tests; new **Decision §6** records the stacked dependent-generation contract with **AC-11…AC-23** claimed and proven by the same 14 stack tests, re-marked with real ids + `ac-modules` anchors (identities verified against check-reachability's module universe: `services.evolution_graph` / `evolution_generations` / `decision_stream_registry` / `evolution` / `attention` / `routes.evolution`).
- **Gate battery at the final head**: acceptance-state **EXIT=0** (ratchet: "10 debt counters sit exactly on their ceilings and 1 progress counter sits exactly on its floor"; acceptance/chain/decision mandates all OK); ratchet-provenance battery OK (adr-status-language 0→0, citation, lifecycle 0→0); shipped-surface-truth complete; vulture 1195=1195; suite-inventory hive 5565 + tests/ ok; doc-links resolve; ruff + format clean (8019 files).
- **Test runs**: driver's 4 evolution files 76 passed; charter+stack 25; develop-side parity v2 + golden baselines 54; root gates tree with CI's exact pytest argv (`MAISTRO_PROD_PROBE_DOCKER=0`, no pg server) 7339 passed + 1 failure (environmental, below); full hive backend suite **5441 passed, 124 skipped**.

## What worked

- The gate's own failure text named the sanctioned remedies; **owned evidence** (newly claimed + proven criteria) fit because the branch genuinely implements and proves the amended decision — the mandate now reports "closed with owned evidence: 1".
- Counter-exactness mattered: every counter sits exactly on its bound, so the fix had to move orphans 15→2 (exact ceiling), add no document, and keep design_coverage at 46.1598 (the ADR was already tier-reachable at 100%). Extending the existing taken ADR achieved all three; a new ADR would have tripped `adrs_without_implementing_spec` (ceiling 31, at bound) or an unbanked design_coverage improvement.
- The root-tree failure was environmental, not the diff: `quality/ac-state.json` is gitignored output of the gate I ran, and develop's folded-notes regime deleted the tracked aggregate, so the leftover collides. Backed it up to the job dir (`stale-ac-state-backup.json`), removed it, module + ac-state neighborhood re-passed (152 tests); a fresh checkout cannot see this failure.

## What didn't

- Hosted-only legs `hive-conductor-e2e`/`e2e-ui` remain locally unproven: host port 8101 is held by another lane's 3-day stack (`maistro-hive-conductor`); the compose images build but cannot bind — unchanged from every prior round.

## What might work next

- Hosted merge-queue run on `2386844afa`: the named root-cause leg (quality-acceptance) is proven locally with CI's exact argv; "Quality gate (Pillars)", "Coverage gate" and the cancelled "coverage (root gates tree)" were pure dependency cascade of it; docker-build/wheel-imports carry first-hand local equivalents from the prior round (files untouched since); e2e/e2e-ui remain the only unproven legs.
- #2828's durable decision-stream store and #804's canonical delegation record remain the two recorded follow-ups (no behavior change expected).

---

## Appendix — develop-side round merged in `0d811a2355` (L2886, issue #2886, commit #2897)

Preserved verbatim from the develop-side `ATTEMPT-RETRO.md` at merge time (both sides of the
conflict were lane retros; this branch keeps the L2870 round above as primary).

### What they tried

- Develop sync first: `git merge origin/develop` (`5fe850ae09`). One conflict, `ATTEMPT-RETRO.md`.
- Grounded the issue: #2886 is a `[M3][decision]` issue from PR #2879's run-scoped
  `InvocationScope` work (branch `fix/56-retire-dead-egress`, head `02cf555528`, still an
  open draft — NOT in develop). Its own recommendation: keep fail-closed until #2882 (still
  open) lands. The three prior retros pasted into the issue were #2827/#2882 content —
  wrong issue; they did not follow them.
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
    `pytest.mark.contract("behavioral")`.
  - `docs/testing/inventory-notes/auto-2886-2886-should-run-scoped-unattended-effects-be-51af.md`
    (front matter `packages/maistro-core/tests: +4` + prose).
- Rewrote the false `COMPLETED.md` left by a failed prior attempt into a truthful status.

### What worked (develop side)

- All 4 new tests pass, and fail against the unguarded behavior: with the guard temporarily
  removed, the 3 refusal tests failed with `pydantic ValidationError ... for DurableApproval`.
- Full local battery at their head, all green: ruff check/format; mypy
  `packages/maistro-core/src` clean; pytest capabilities 947 passed/10 skipped; conformance +
  testing + extensions 1518 passed; vulture 1195→1195 exit 0; radon 124→124; contract-markers
  358→358; suite inventory 21 suites match (+4 recorded); promotion surface ok; reachability
  1626 modules; shipped-surface truth complete; doc links resolve; ratchet provenance OK.

### What might work next (develop side)

- When #2882 lands, the successor record can expand approvals to run-scoped subjects with
  the granting principal as approver (#2828 surface); ADR-121426-1c9d documents the exact
  re-opening condition and neither authorizes nor precludes it.
- Owner ratification of ADR-121426-1c9d (Proposed → Accepted) is the only open lifecycle
  step; it changes nothing operationally.
