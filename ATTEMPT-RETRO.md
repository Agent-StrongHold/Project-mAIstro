# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), develop-sync + focused-validation round 7

## What I tried
- Salvaged the preserved mid-merge develop sync: `MERGE_HEAD` was origin/develop
  `c205346872` (#2824/#2836 bootstrap-split work, the new base) with one unmerged path.
  Resolved `ATTEMPT-RETRO.md` by keeping this lane's round-6 retro primary and the
  incoming #2824 retro as a labeled appendix; committed merge `b31bb25db2` (develop's
  16-file #2824 diff staged cleanly, nothing discarded; `quality/` untouched by develop
  so the branch's banked pack_lanes ledger rows survive — verified `git diff --numstat
  9204520030 b31bb25db2 -- quality/` empty and 8 pack_lanes rows present in the
  candidate vulture ledger).
- Re-proved the two-merge rule against the NEW base: `git show c205346872:quality/
  ratchet-authorizations.json` still has 0 `pack_lane` grants (develop's only new commit
  is the #2824 split; its quality/ diff vs `d1564fe1e2` is empty).
- Ran the battery fresh at `b31bb25db2`: `uv sync --locked --extra dev` ok; ruff check +
  format --check clean; `pytest packages/maistro-core/tests/factory` → 95 passed;
  `tests/test_check_bootstrap_boundary.py` → 19 passed + `check-bootstrap-boundary.py`
  OK (12/8 modules); 7 named AC tests pass (3 AC3 ceiling/quota + 4 AC5 reclaim);
  `check-model-egress.py` EXIT 0 (16 callers, no expansion) = AC1 egress half;
  `check-suite-inventory.py` EXIT 0 (21 suites match, 41229 node IDs) — no inventory
  note needed; `check-shipped-surface-truth.py` EXIT 0; standalone
  `check-reachability.py` + `check-reachability-dispositions.py` EXIT 0 (the branch's
  42c388d9f2 ledger accounting holds at the new base).
- Gates with CI-exact argv at the new base: `check-ratchet-provenance.py` EXIT 1 but
  ONLY via the two reachability-provenance trusted-base gates (every other ratchet OK);
  `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` EXIT 1 with 1204 = 1196 trusted + 8 pack_lanes NEW (all 8 banked in
  the candidate ledger); `check-execution-lifecycles.py` EXIT 1 (PackLaneState NEW,
  banked in candidate ledger, 0 in base). Root ledger tests: 159 passed, 1 failed —
  `test_check_execution_lifecycles.py::test_the_shipped_ledger_matches_the_shipped_code`
  (assert 1 == 0, gate prints "NEW work-state vocabulary ... no already-landed
  authorization"); the convergence-matrix, reachability-dispositions, and
  reachability-baseline-identity tests now PASS at this head.

## What worked
- Develop sync completed with zero content loss; tree clean after merge `b31bb25db2`;
  the documented `quality/*.json` silent-row-loss hazard did not materialize (checked
  explicitly).
- Every locally-runnable check is green at the merged head; AC3, AC5, AC1-egress remain
  PROVEN with named tests; the #2824 boundary gate merges in green.
- The four failing gates are proven authorization-only for the fifth time, now against
  base `c205346872` — the gate messages themselves name the missing grant.

## What didn't
- The four gates still cannot go green from this lane: only an owner-side grant merge on
  develop (two-merge rule) can authorize the pack_lanes identities. Unchanged since
  rounds 3–6; re-verified at the new base.
- AC1 real-repo end-to-end leg, AC2 lane-level landlock/seccomp + SIGKILL-no-leak tests
  (the gap is self-documented at test_pack_lanes.py:1024), AC4 (install-split issue
  never identified in 7 attempts — UNRESOLVED), AC6 UI/Agent/API parity remain unproven:
  feature-scope gaps requiring owner decisions, not repairable defects.

## What might work next
1. Owner action, unchanged from rounds 3–6 and still the only path to green CI: one
   grant merge on develop — vulture (the 8 pack_lanes identities), execution-lifecycles
   (PackLaneState, PROJECTION rationale drafted in round 2), reachability +
   dispositions (maistro.factory.pack_lanes LIBRARY disposition) — then re-evaluate.
2. Owner scope decisions: land #2831 composition-root wiring (makes pack_lanes
   reachable, retires reachability gates durably) or accept the LIBRARY contract and
   split AC 1/2/6 into follow-on issues; identify the AC4 "install split issue".

## Historical appendix — retro from origin/develop c2053468 (#2824 bootstrap-split salvage round, writer)
- Salvaged a mid-merge develop sync (MERGE_HEAD origin/develop d1564fe1e2), resolved
  ATTEMPT-RETRO.md with lane-retro primary + appendices; merged head 5bb8cea87f. Proved
  exact-debt-ledger with CI argv (all three steps exit 0), root gate tests 130 passed,
  maistro-bootstrap 278 passed, boundary gate OK (12/8), model-egress OK (16 callers).
- Criteria 2-4 of #2824 remain unmet: wizard relocation = renamed banked vulture
  identities = unauthorized new debt under the two-merge rule; no governed-completion
  seam exists to migrate consumers onto. Owner: land a reviewed vulture grant on
  develop first. Full retro: `git show c2053468:ATTEMPT-RETRO.md`.
