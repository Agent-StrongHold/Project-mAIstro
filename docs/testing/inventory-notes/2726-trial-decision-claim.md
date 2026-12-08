---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 trial-decision provision claim: zero node delta, semantics flipped

Round 26 of the #2726 lane repaired AC2 duplicate provisioning in
`maistro.adoption.service` (pre-provision claim on the decision store,
insert-reported record, documented idempotent-per-settlement provisioner
contract) and flipped the existing certification tests from documenting the
gap to certifying the fix:

- 3 strict-xfail markers removed in
  `packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py`
  (`test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted`,
  `test_ac2_two_workers_sharing_the_durable_record_authority_provision_once`,
  `test_ac2_retry_after_a_lost_provision_response_creates_no_second_account`)
  — same node IDs, now expected to pass; their assertions are unchanged.
- 1 strict-xfail param marker removed in
  `packages/maistro-server/tests/api/test_adoption_b8_certification.py`
  (`test_ac2_http_acceptance_replay_counts_one_conversion_across_workers[
  fresh-worker]`) — same node ID; the fresh-worker branch now isolates the
  settlement index instead of the decision record authority (the authority
  is deployment-shared by design) and its docstring says so.
- Provisioner test doubles gained a shared `_ProvisioningBackend` to model
  the idempotent-per-settlement contract faithfully; `_CrashAfterProvision`
  creates the account in the shared registry before dying.
- The left-as-is strict xfail (`test_ac3_mid_cycle_cancellation...`) and the
  readiness heuristic are unchanged and still xfail by design.

Net collected node count: **+0** in both packages (marker removal changes
reported outcomes, not collection). Suite inventory re-run passed against
`docs/testing/inventory/baseline.json` without a baseline edit.

Negative controls executed on a scratch copy (tree untouched): disabling the
claim re-fails the concurrent and two-worker tests; violating the provisioner
idempotency contract re-fails the crash/retry test. Both repaired mechanisms
are load-bearing for the assertions.
