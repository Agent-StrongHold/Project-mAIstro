---
inventory-delta:
  tests/: +2
---

# 2626 claim-stake merge-queue gate

Issue #2626 (claim-stake PR gate): WIP/claim-stake PRs must not enter the
merge queue before verification. Two tests added to
`tests/tools/test_enqueue_merge_queue.py`; no tests removed or renamed.

- `test_claim_stake_marker_is_recorded_and_refused` pins that a `claim-stake`
  marker in the PR body is parsed onto the candidate (word-bounded,
  case-insensitive) and refuses admission in `is_admissible`, while prose
  like "claim stakeholder review" and a missing body do not trip it.
- `test_run_holds_claim_stake_before_reading_status_or_policy` pins the hold
  ordering: a claim-stake PR is held in `_admit` before `statuses` or
  `policy_assessment` are ever called (the fake API raises if they are), so
  unverified work never reaches queue evidence at all.

Both tests fail against the pre-gate controller (`AttributeError: no
attribute 'claim_stake'` / `AssertionError: claim-stake must be held before
status evidence`) and pass against the gated controller. The gate itself is
implemented in `scripts/check-enqueue-merge-queue.py`
(`_pre_evidence_hold`, `Candidate.claim_stake`, `is_admissible`).
