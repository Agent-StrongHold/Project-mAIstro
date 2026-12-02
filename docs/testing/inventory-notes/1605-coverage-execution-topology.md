---
inventory-delta:
  tests/: +43
---
# Inventory note — #1605 coverage execution topology

Forty-three node IDs added to the root suite, all in one new file:
`tests/test_coverage_execution_topology.py`. No test was removed, renamed,
skipped, or xfailed anywhere in the tree; the change moves CI *execution*
topology, not test content.

The new module is the contract test set for issue #1605, which moves the
nine non-publish suite invocations out of `quality.yml`'s
`coverage-gate` collector (they ran serially there, after the publish-set
floor) into four parallel producer jobs. The tests pin:

- every moved obligation's verbatim pytest selection and measured root
  (`test_every_moved_obligation_executes_verbatim_in_its_producer`, four
  producers parametrized over sources + suites);
- the collector executes no suite and the floor's evidence population is
  exactly coverage-unit + coverage-archive, evaluated before the
  non-publish append (publish-set population unchanged, per AC-3);
- the dependency assessment: `if: always()` plus
  `scripts/check_ci_job_results.py` over the complete producer set, so a
  failed/cancelled/skipped producer is a red gate (AC-5);
- the evidence manifest gate `scripts/coverage-evidence.py` — stamp/verify
  fail-closed matrix (missing/empty/corrupt data, missing or tampered
  stamp, wrong candidate, stale attempt, unexpected artifact, laundered
  producer name, sources outside `MEASURED_ROOTS`, incomplete collector
  identity, ambiguous re-stamp);
- producers keep the locked `uv sync --all-extras` profile, the hive
  requirements quarantine, the scripts producer's
  MAISTRO_PROD_PROBE_DOCKER/RATCHET_BASE_REV identities, and execute no
  publish-set suite (the #654 partition is untouched).

One test caught a real defect during development: the verify path's
`MEASURED_ROOTS` cross-check silently no-op'd because the gate module is
`check-diff-coverage.py` (hyphenated, unimportable by module name) — fixed
to load by path and now fails closed when the declaration cannot be read.

The tests run in milliseconds (they parse workflow YAML and drive the
stamp/verify CLI against temp fixtures; one creates a real `.coverage` via
`coverage run` on a throwaway module). Round 2 added
`test_collectors_evidence_run_does_not_precede_the_refusal`, pinning the
refuse-dead-producers → verify-evidence → combine ordering; round 4 (the
in-process evidence-gate driving that lets the diff gate measure
`scripts/coverage-evidence.py`) added the stamp-dispatch, empty-suites and
wrong-schema cases. The +43 above is the current collected total
(34 test functions; two are producer-parametrized: 4-way and 7-way).
