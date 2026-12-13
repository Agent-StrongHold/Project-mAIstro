# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), verifier/deep-review round 6

## What I tried
- Read the driver's checks in job f15321319555428d88cdfb71925f975f: check-0 uv lock ok,
  check-1 ruff ok, check-2 format ok, check-3 (44 pack-lane tests) ok, check-4 suite
  inventory ok (20884 identities, matches recorded inventory; note d821 accurate).
- Deep-reviewed the implementation `packages/maistro-core/src/maistro/factory/pack_lanes.py`
  (743 lines) and `packages/maistro-core/tests/factory/test_pack_lanes.py` (44 tests):
  canonical seam (lane delegates Attempts via `PackLaneAttemptRunner`, never fabricates
  them), admission guard rejecting multi-node/edged pack graphs, budget ledger with
  per-Attempt accumulation + mid-turn ceiling via `budget_remaining` snapshot, fail-closed
  permission gate, quota gate, reclaim via canonical `RunStore.reclaim_expired_attempt`
  (runs/store.py:792/1939, sqlite_store.py:1662), sandbox teardown via spawning backend.
- Ran validation fresh on 2216d6e8921f: `pytest packages/maistro-core/tests/factory/
  packages/maistro-core/tests/runs/` → 1790 passed, 428 skipped; gates with CI-exact
  args → check-vulture-baseline EXIT 1 (8 pack_lanes identities NEW vs trusted base;
  branch ledger banks all 8), check-execution-lifecycles EXIT 1 (PackLaneState NEW),
  check-reachability-provenance EXIT 1 + check-reachability-dispositions-provenance
  EXIT 1 (maistro.factory.pack_lanes NEW), check-ratchet-provenance EXIT 1 aggregating
  only those two (every other ratchet OK); check-model-egress EXIT 0 (AC1 egress half).
- Mechanically re-proved the two-merge rule: `git show d1564fe1e275:quality/
  ratchet-authorizations.json` has 0 pack_lanes / 0 PackLaneState mentions; base
  execution-lifecycles ledger has no PackLaneState. Each failing gate prints "land a
  reviewed grant first". No owner decision anywhere in 62 issue comments; the AC4
  "install split issue" appears nowhere in the supplied context except the AC text.

## What worked
- Every locally-runnable check is green on the exact head; the shipped subset is real
  and meaningfully tested (AC3 ceiling/quota receipts, AC5 reclaim at the canonical seam,
  AC1 egress half all PROVEN with named tests).
- The four failing gates are proven authorization-only for the fourth time, now with the
  base-grant absence shown directly.

## What didn't
- The four gates cannot go green from this lane: only an owner-side grant merge on
  develop (two-merge rule) can authorize the pack_lanes identities. Unchanged since
  rounds 3–5.
- AC1 real-repo leg, AC2 lane-level landlock/seccomp + SIGKILL-no-leak tests (sandbox
  module-level boundary tests exist; lane-level do not), AC4 (install-split issue never
  identified in 6 attempts — recorded UNRESOLVED), AC6 UI/Agent/API parity are unproven:
  feature-scope gaps requiring owner decisions, not repairable defects.

## What might work next
1. Owner action, unchanged from rounds 3–5 and still the only path to green CI: one
   grant merge on develop — vulture (the 8 pack_lanes identities), execution-lifecycles
   (PackLaneState, PROJECTION rationale drafted in round 2), reachability
   (factory-pack-lane-contract LIBRARY disposition) — then re-evaluate this branch.
2. Owner scope decisions: land #2831 composition-root wiring (makes pack_lanes
   reachable, retires reachability gates durably) or accept the LIBRARY contract and
   split AC 1/2/6 into follow-on issues; identify the AC4 "install split issue".

## Historical appendix — retro from origin/develop c2053468 (#2824 bootstrap-split salvage round, writer)
- Salvaged the mid-merge develop sync (MERGE_HEAD origin/develop d1564fe1e2), resolved
  ATTEMPT-RETRO.md by keeping the lane retro primary with incoming retros as labeled
  appendices; merged head 5bb8cea87f. Proved exact-debt-ledger with CI argv (all three
  steps exit 0), root gate tests 130 passed, maistro-bootstrap 278 passed, boundary gate
  OK (12/8), model-egress OK (16 callers), SPEC-180 CLI --json probe parses.
- Criteria 2-4 of #2824 remain unmet: wizard relocation to packages/maistro-install =
  renamed banked vulture identities = unauthorized new debt under the two-merge rule;
  no governed-completion seam exists to migrate consumers onto. Owner: land a reviewed
  vulture grant on develop first, then relocate; migrate consumers off builders; then
  delete the loop + prune model-egress rows. Full retro: `git show c2053468:ATTEMPT-RETRO.md`.
