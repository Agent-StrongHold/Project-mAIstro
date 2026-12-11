---
inventory-delta:
  tests/: +5
---
# #2696: GuardDog exceptions bind to committed scan evidence

Dependabot's vite 8.3.8 → 8.4.0 bump (`packages/hive-conductor/frontend`) went
red on exactly one required check — security.yml's `js-supply-chain` job, "Policy
gate" step, exit 1 — with six findings of the shape "GuardDog exception for
'vite' / '<rule>' covers ('7.3.7', '7.3.8', '8.3.4', '8.3.8') but the lockfile
resolves ['8.4.0'] — a new version is a new finding". `npm audit` reported zero
advisories on all three surfaces and the GuardDog scan step succeeded; the
version-pinned exception ledger in `scripts/js_dependency_gate.py` was the only
violation. The ledger's binding is the gate working as designed, and the repair
is the re-review it asks for: after measuring `guarddog npm scan vite -v 8.4.0
--no-sandbox --output-format json`, 8.4.0 fires the same six threat rules with
the same hit counts as the already-reviewed 8.3.8, all inside vite's own
first-party `package/dist/node/**` bundle, so `8.4.0` was appended to exactly
those six rows (and to no other row: `threat-runtime-environment-read` and
`risky_new_dependency` do not fire on 8.4.0).

Nothing in the tree could have told me that locally. The ledger is a
hand-written `(package, rule) -> versions` list and the only thing that makes a
listed version true is a live GuardDog scan — CI was the first place the claim
was checked. Five node IDs in
`tests/test_js_dependency_gate.py::TestGuardDogExceptionsBindToScanEvidence`
close that gap by pinning the ledger to committed evidence
(`tests/fixtures/guarddog/vite-8.3.8.json`, `vite-8.4.0.json` — verbatim GuardDog
3.2.0 reports in the merged per-surface shape, ephemeral `path` redacted):

- `test_recorded_bump_replays_clean_through_the_gate` — CI's exact failing check
  run in-process: `check_guarddog_report` over the recorded 8.4.0 report at the
  version the real hive lockfile resolves must return no findings. Fails before
  the ledger change with the same six rules CI named; passes after.
- `test_every_recorded_firing_is_approved_by_a_row_listing_that_version` — for
  both recorded versions, every fired threat rule needs a row listing it (also
  fails pre-change, and asserts each fixture fires at least one rule so it can
  not go vacuous).
- `test_bump_widens_no_row_without_evidence` — for 8.4.0 the approved set must
  *equal* the fired set, so a bump cannot be papered over by appending the new
  version to unrelated rows.
- `test_bump_adds_no_new_threat_shape` — `fired(8.4.0) == fired(8.3.8)` including
  per-rule hit counts: an extension acknowledges the same heuristic shape, never
  new behavior.
- `test_no_row_names_a_package_no_surface_installs` — the #2445 lockfile-binding
  idea applied to this ledger: no row may triage a package no tracked surface
  resolves any more.

No existing test was removed, renamed, or relaxed; the gate's own policy
thresholds, its scan list, and security.yml are unchanged.
