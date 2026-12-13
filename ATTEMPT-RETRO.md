# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), verifier/writer round 5

## What I tried
- Read the driver's deterministic checks in the job dir: check-0 (uv lock) ok, check-1
  (ruff check) ok, check-2 (format, 7959 files) ok, check-3 (44 pack-lane tests) ok,
  check-4 (suite inventory, 20884 identities / 1 suite) ok.
- Re-ran the four failing gates myself with CI-exact arguments: check-vulture-baseline
  `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` EXIT 1;
  check-execution-lifecycles EXIT 1 (PackLaneState NEW vs trusted base);
  check-reachability-provenance + check-reachability-dispositions-provenance EXIT 1
  (maistro.factory.pack_lanes NEW unreachable/disposition); check-ratchet-provenance
  EXIT 1 aggregating both. All four fail with the same signature: "NEW ... absent from
  the trusted base / not previously authorized", trusted base = merge base d1564fe1e275.
- Verified the two-merge rule mechanically in scripts/ratchet_provenance.py:
  resolve_baseline() reads the ledger from `_merge_base(base_sha, HEAD)` and
  load_authorizations() reads grants from that same base revision; branch-side ledger
  edits cannot change the verdict. Branch ledgers bank all pack_lanes rows (8 vulture
  identities, PackLaneState lifecycle, reachability baseline+dispositions);
  `git show d1564fe1e275:quality/ratchet-authorizations.json` has 0 pack_lanes grants.
- Ran the local battery fresh: pack-lane suite 44 passed; factory + lease suites
  99 passed; check-suite-inventory ok (21 suites); ruff check/format clean; mypy on
  packages/maistro-core/src/maistro/factory/ clean.
- Checked the AC evidence against production code: AC 3 (mid-turn ceiling truthful
  receipt, quota stop corrupts no receipt) and AC 5 (reclaim via canonical
  RunStore.reclaim_expired_attempt — lapsed lease → CANCELLED+RECOVERED, live lease
  left to resume) verified at unit level with meaningful tests; AC 1's egress half
  verified (check-model-egress EXIT 0 — the lane makes no raw model HTTP; ratchet green
  with the branch); AC 1 real-repo leg, AC 2 lane-level landlock/seccomp + SIGKILL
  no-leak, AC 6 UI/Agent/API parity remain absent (honestly recorded in the test-file
  tail comment); AC 4 unresolvable — the "install split issue" has never been identified
  in 5 attempts.

## What worked
- Every locally-runnable check is green on the exact head a95aae8c5f (driver checks
  reproduced plus my own runs). The implemented subset of the issue is real and tested:
  admission guard, budget ledger, permission gate, quota gate, canonical reclaim, one
  end-to-end run against the reference store.
- The authorization-only classification of the four CI gates is now triple-proven
  (this round + rounds 3/4): gate output text, exit codes, and the merge-base read in
  scripts/ratchet_provenance.py:305-350,600-640.

## What didn't
- The four gates remain exit 1 and cannot go green from this lane: no pack_lanes grant
  exists on origin/develop, and landing one is an owner-side merge (no GitHub mutations
  from this lane). This is the same block as rounds 3 and 4; nothing branch-side can
  change it.
- AC 1 (real-repo end-to-end), AC 2 (lane-level Blast Door landlock/seccomp + SIGKILL
  no-leak), AC 4 (install-split consumers — issue never identified), and AC 6
  (UI/Agent/API parity) are unimplemented; PackLane has no production consumer
  (LIBRARY disposition, wiring tracked by #2831/#2823). These are feature-scope gaps,
  not repairable defects in what shipped.

## What might work next
1. Owner action (unchanged from rounds 3/4, still the only path to green CI): one grant
   merge on develop — vulture (8 pack_lanes identities), execution-lifecycles
   (PackLaneState, PROJECTION rationale already drafted), reachability
   (factory-pack-lane-contract disposition) — then re-merge develop into this branch
   and re-run the four gates with CI-exact arguments.
2. Owner scope decision on the remaining ACs: either land #2831 composition-root wiring
   first (makes pack_lanes reachable, retires the reachability gates durably) or accept
   the LIBRARY contract and split AC 1/2/6 work into follow-on issues; identify the
   "install split issue" (AC 4) — unresolved since the first attempt.
