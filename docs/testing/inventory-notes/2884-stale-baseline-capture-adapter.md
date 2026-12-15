---
inventory-delta:
  tests/: +37
---
# 2884-stale-baseline-capture-adapter

Issue #2884 (stale-baseline gate round 2: capture tooling + production
inventory + CI wiring). The whole delta is additive:
`tests/test_capture_baseline_provenance.py`, 37 tests, nothing removed
elsewhere.

The suite proves AC-3 of the issue on the tool that writes the inventory
(`scripts/capture-baseline-provenance.py`) and keeps both new gate scripts
inside the diff-coverage gate's per-file floors (they live in the measured
`scripts/` root, and their own suites otherwise drive them only through
subprocesses the coverage producer cannot see).

Three layers:

- Eleven synthetic-repo tests drive the adapter's loaded module through the
  full AC-5-shaped loop: capture records what a real derivation produced and
  is idempotent; a moved input forces re-capture and the re-capture resolves
  it; and each hand-edit class is refused — artifact bytes that are no
  longer the derivation output (even with a self-consistent, hand-updated
  digest), a hand-edited digest, a `derived_from_commit` that is not the
  recomputed derivation frontier (the staleness silencer), `derivation_paths`
  that differ from the declared capture inputs, a row missing from the
  inventory, and a refusal to re-pin a bound-bytes artifact (golden-manifest
  shape) whose bytes moved.
- Nine in-process tests cover the validation surface both scripts share:
  the drift gate's path/row/document checks and `main()` verdicts, and the
  adapter's derivation comparators (golden-fixture binding, reachability
  set/count comparison, egress scan comparison, capture rewrites that
  preserve editorial content and leave matching bytes untouched). The real
  walk and scan refuse synthetic roots by design, so these run against
  controlled derivations; nothing here weakens what the real gates compute.
- The last tests are the production contract in test form: the committed
  `quality/stale-baseline-inventory.json` verifies against the real tree —
  all three registered artifacts (golden oracle v2 manifest, reachability
  baseline, egress classification list) reproduce their derivations and
  provenance — once in-process and once through the CLI, so a derivation
  input that moves without a re-baseline goes red in the same run in which
  the CI gate step goes red.
