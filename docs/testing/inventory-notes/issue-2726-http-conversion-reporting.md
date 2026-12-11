---
inventory-delta:
  packages/maistro-server/tests: +2
---
# Issue #2726: reach the privacy-safe conversion sink over HTTP

Two parametrized integration cases in
`packages/maistro-server/tests/api/test_adoption_b8_certification.py` use the
production logging sink, not an injected event collector:

- `opt_in` -> offer + acceptance: exactly `offer_shown`, `trial_accepted`;
- `off` -> no offer + explicit decline: exactly `trial_declined`.

Both replay the same decision and require no extra conversion fact, assert
exact log payload keys, require UTC-aware timestamps, and exclude the raw
identity, receipt token, settlement id and provisioned workspace from logs.
The acceptance pseudonym must match the recorded salted pseudonym; an offer
or anonymous decline must have none. Provisioning remains a fake #2714 seam;
these are not billing/ledger E2E tests.

Regression proof: both cases failed with empty conversion output before wiring
`LoggingConversionEventSink` in the HTTP service factory. After wiring, both
server adoption modules pass (20 tests); the final combined run passes 220
with 8 existing PostgreSQL skips and 5 existing xfails. The inventory gate
passes for all 21 suites. The existing AC1 HTTP test is reclassified from
`e2e` to `integration` because its billing history/evaluator bridge is test
code; no assertion, test identity or count was removed.

Full regression evidence and validation commands are recorded in
`../issue-2726-candidate-7cecf5ef-validation.md`. No inventory baseline or
quality ledger is changed. Existing concurrency and policy xfails are retained.
