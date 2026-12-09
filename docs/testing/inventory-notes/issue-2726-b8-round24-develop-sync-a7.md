---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 24 — develop sync to deb46ae383 (A7 #2746) and gate re-pin

## Role and scope

Verifier/writer round resolving the round-23 BLOCKED handoff ("develop sync
conflict" class) at exact starting head
`acfa731fbda68c8e44e3671d22d92ae369df2e40` (round-23 tip, worktree clean on
arrival; `git status --porcelain` empty). The job directory again contains no
driver `check-*.log` files (only `dispatch-context-receipt.json`,
`dispatch-context.json`, `events.jsonl`, `manifest.json`, `prompt.txt`,
`state.json`), so every result below was executed fresh at the candidate by
this round.

## Develop sync

- `git fetch origin` confirmed `origin/develop` had advanced exactly one
  commit past the round-23 base (`6d9d7e314c`): `deb46ae383` (M3 A7,
  schema-driven external interaction surfaces, #2720 via PR #2746) — exactly
  the develop base named by this round's lane assignment.
- File set (`git show --stat deb46ae383`, 8 files, +4128/−10):
  `packages/maistro-core/src/maistro/interactions/external_surface.py` (the
  A7 surface contract: untrusted surface document parsed into a digest-
  anchored `InteractionSurface`, rendered read-only on the shipped HITL
  door), `packages/hive-conductor/backend/routes/hitl.py` (GET
  `/v1/hitl/{run_id}/{node_id}/surface` posting to the existing `/answer`
  seam — no second settlement door), `interactions/__init__.py`,
  `_vulture_whitelist.py` (+26), `scripts/verify-wheel-imports.py` (+6), two
  new test files (+1147 node IDs) and develop's own inventory note
  `external-interaction-surface-2720.md`.
- `git merge origin/develop` produced **zero conflicts** (merge commit
  created automatically). Post-merge `git diff --numstat origin/develop --
  quality/` is **empty**: this branch's `quality/` equals develop's (this
  branch never edits ledgers).
- Consequence for the blocker set: A7 renders governed human pauses for an
  isolated external host — **no commercial or referral surface** — so none
  of the blockers moved. Static proof, taken from the gate's own scanners at
  the merged tree before any edit: settlement terms (`referral_ledger`,
  `settle_referral`, `referral settlement`, `credit_settlement`) 0 of 1714
  production files, tenant terms (`tenant_promotion`,
  `trial_promotion_policy`, `tenant_opt_out`, `branding_policy`) 0 files,
  trial terms still only `free_trial` (2 files, the pre-existing B3 hit),
  `trial|entitlement` in `alembic/versions/` 0 files, `referral` in
  `alembic/versions/` 1 file (B5's `076_referral_attribution.py`), and
  `_missing_surfaces()` returns exactly round 23's list: B7 settlement
  (#2723), B4 tenant policy (#2716), the B2 trial/entitlement migration
  (#2715), and Accepted ADRs absent for D1–D4 (#2708–#2711 — D2
  ADR-120826-5aba, D3 ADR-120826-d3e5, D4 ADR-120826-2711 all still
  Proposed; D1 has no record at all).

## Readiness gate re-pin (evidence-based, not cosmetic)

The strict-xfail reason string in
`packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
was re-pinned from develop `6d9d7e314c` to `deb46ae383` and A7 (#2746) was
added to the landed list with its characterization (read-only HITL rendering
contract, no commercial or referral surface). The blocker enumeration is
unchanged. Strict mode is preserved: an unexpected XPASS still fails.

## Re-measurement at the merged tree

- `uv run ruff check .` — all checks passed; `uv run ruff format --check .`
  — 7884 files already formatted.
- Lane fitness suites + A7 surface:
  `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py
  packages/maistro-core/tests/fitness/test_m7_certification_readiness.py
  packages/maistro-core/tests/test_external_interaction_surface.py -q` —
  **130 passed, 5 xfailed** (the designed set).
- Server adoption suites:
  `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py
  packages/maistro-server/tests/api/test_adoption_api.py -q` — **21 passed,
  1 xfailed** (round-23 shape identical).
- Merge-sanity for A7 (new code must work at the merged tree):
  `packages/maistro-core/tests/test_external_interaction_surface.py` +
  `packages/hive-conductor/backend/tests/test_hitl_external_surface.py` plus
  the existing HITL door/authorization/durable-approval/timeout suites —
  **94 passed** (15 external-surface + 79 HITL).
- `--runxfail` reproduction of the designed failure set — **exactly round
  23's failures, unchanged**: 5 core (`test_m7_certification_surface_exists`
  naming B7/B4/B2-migration/D1-D4, `test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted`,
  `test_ac2_two_workers_sharing_the_durable_record_authority_provision_once`,
  `test_ac2_retry_after_a_lost_provision_response_creates_no_second_account`,
  `test_ac3_mid_cycle_cancellation_without_refund_keeps_qualification_per_adr_d2`)
  and 1 server (`test_ac2_http_acceptance_replay_counts_one_conversion_across_workers[fresh-worker]`).
  These remain upstream gaps: the AC2 exactly-once duplicates need B7's
  (#2723) authoritative settlement ledger, and the AC3 divergence is the
  still-Proposed D2 record (ADR-120826-5aba) vs `qualification.py` — both
  named by the gate, both outside B8's lane (certification, not
  implementation of #2723/#2709).
- CI gates, all exit 0: `check-suite-inventory.py` (21 suites match),
  `check-test-duplicates.py`, `check-doc-links.py` (0 broken),
  `check-contract-markers.py`, `check-merge-markers.py`,
  `check-backlog-consistency.py` (167 items parse), `check-reachability.py`
  (1599 production modules).

## Verdict carried forward

B8 certification remains gated on upstream lanes: B4 #2716 (tenant
promotion/opt-out authority), B7 #2723 (authoritative exactly-once
settlement ledger + migration), the B2 migration (#2715), and D1–D4
ratification (#2708–#2711). Per ADR-120826-2711 (Proposed) commercial
settlement is Stronghold-owned, so the engine-side tree can carry only the
record and the seam. The strict-xfail gate is the designed instrument that
keeps this state honest; this round proves the state is unchanged by A7 and
re-pins the pin.
