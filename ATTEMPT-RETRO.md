# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), salvage + verification round 3

## What I tried
- Salvaged the uncommitted admission guard on `packages/maistro-core/src/maistro/factory/pack_lanes.py`
  (reject multi-node/edged pack graph assets at admission; backup at
  `jobs/a79f09495bc14ac49c644a94a7a78f04/incoming-pack_lanes.patch`). Judged it correct: a lane
  silently walking multi-node graphs in definition order is a competing traversal authority
  beside `maistro.graph.executor`.
- Integrated the guard's unfinished consequences in
  `packages/maistro-core/tests/factory/test_pack_lanes.py`: single-node default manifest;
  between-attempt budget/quota-stop scenarios reworked into their reachable equivalents
  (mid-turn ceiling via the executor-side `budget_remaining` check; quota stop ahead of the
  lane's only node); two new admission tests pin both rejection branches (multi-node;
  single node + self-edge) asserting no child Run/sandbox leaked. Inventory note updated
  (+42 → +44). Committed as 3e34c8f9bf.
- Ran the local battery: pytest `packages/maistro-core/tests` (19466 passed/0 failed),
  ruff check + format --check tree-wide, mypy on pack_lanes, and the CI gates with CI's
  exact arguments: convergence-matrix OK, reachability-dispositions OK, reachability OK,
  suite-inventory OK, shipped-surface-truth OK, enumerations/promotion-surface/shell-
  execution/lifecycle-tool/adr-status-language/citation-status all OK.
- Probed the four failing gates to classify them (see below).

## What worked
- Full maistro-core suite green after the guard integration: `19466 passed, 1409 skipped,
  9 xfailed` in 15m44s; ruff/format/mypy clean.
- Gates that previously failed with substantive diffs now pass:
  check-convergence-matrix.py EXIT 0, check-reachability.py EXIT 0,
  check-reachability-dispositions.py EXIT 0, tests/test_reachability_baseline_identity.py
  green, scripts/check-suite-inventory.py EXIT 0 ("21 suite(s) match").
- The two new rejection tests are pinned: at HEAD~1 the guard did not exist
  (`git show HEAD~1:...pack_lanes.py | grep -c "single-node graph assets"` → 0) and the old
  suite asserted `node_count == 2` (multi-node admitted without raising) — so the new
  `pytest.raises(PackLanePackError, match="single-node graph assets")` fails without the guard.

## What didn't
- Four gates fail **authorization-only** (two-merge rule; grants must land on develop, then
  re-merge develop here — branch-side banking cannot authorize):
  1. `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
     → exit 1: 8 NEW pack_lanes identities (5 pydantic-declarative-field, 1 core-public-api-
     surface `reclaim_attempts`, 2 protocol-and-adapter-port properties `child_run`/
     `budget_consumed`) "not authorized by the trusted base".
  2. `scripts/check-execution-lifecycles.py` → exit 1: `maistro.factory.pack_lanes::PackLaneState`
     "NEW work-state vocabulary ... no already-landed authorization".
  3. `scripts/check-reachability-provenance.py` → exit 1: `maistro.factory.pack_lanes`
     "NEW unreachable module ... not previously authorized".
  4. `scripts/check-reachability-dispositions-provenance.py` → exit 1: same identity.
  Candidate ledgers are complete on this branch (42c388d9f2); check-ratchet-provenance.py
  fails only through the two reachability-provenance gates above.
- Shadow-tree counterfactual run (PYTHONPATH=/tmp/shadow with the HEAD~1 module) was
  inconclusive: the uv editable install's meta-path finder resolves `maistro.*` before
  sys.path, so the shadow was ignored. Cleaned up; relied on the git-show evidence instead.
- No GitHub actions possible from this lane (push/grant-merge prohibited).

## What might work next
1. Land ONE grant merge on develop (owner=issue #2826 maintainer, issue/reason per entry):
   vulture → the 8 stable keys `packages/maistro-core/src/maistro/factory/pack_lanes.py::unused`
   (exact lines in the check-vulture output above); execution-lifecycles →
   `maistro.factory.pack_lanes::PackLaneState` PROJECTION; reachability →
   `{"maistro.factory.pack_lanes": ...}` (clears both reachability provenance gates).
2. Re-merge develop into this branch; the four gates should go green with the candidate
   ledgers already complete — verify with the exact CI arguments listed above.
3. Substantive AC work remains (recorded in the test-file tail comment): composition-root
   wiring of `PackLaneAttemptRunner` to `RunExecutionService.execute_node` (#2831), lane-level
   Blast Door landlock/seccomp integration tests, end-to-end first-party pack run with the
   egress ratchet, UI/Agent/API parity harness.
