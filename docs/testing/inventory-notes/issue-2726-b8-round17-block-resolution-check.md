---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 17 — block-resolution check at 21edd65db1 (no code change)

## Role and scope

Verifier/writer round at exact starting head
`21edd65db1855cc8bdffe503f3517521081bd66e` (round-16 tip, worktree clean on
arrival). No driver `check-*.log` files were supplied in the job directory;
every result below was executed at the candidate by this round. The only tree
change is this note. Task: resolve the round-16 BLOCKED as instructed.

## Block resolution: the sync-conflict path is NEGATIVE

`git fetch origin` then `git rev-parse origin/develop` ->
`1b989adf31feb4e4420a410d6edbe161f629254b`, which equals the lane base and
the merge base (`git merge-base HEAD origin/develop` is identical;
`git rev-list --count origin/develop ^HEAD` is 0). The previous block is
therefore **not** a develop sync conflict and not resolvable by a merge this
round. The four upstream blockers are unchanged in the captured dispatch
context: B4 #2716 (tenant-policy authority), B7 #2723 (settlement ledger),
the B2 #2715 migration, and decision record D1 #2708 — all open.

## Validation executed at the candidate

- `uv run pytest packages/maistro-core/tests/fitness/
  packages/maistro-server/tests/api/test_adoption_b8_certification.py -q`
  -> **89 passed, 5 xfailed** (strict xfails intact).
- Same selection with `--runxfail -q` -> **5 failed, 89 passed**, failure set
  identical to rounds 9-16: the three AC2 duplicate-provisioning
  reproductions (`test_ac2_concurrent_acceptances_...`,
  `test_ac2_two_workers_sharing_the_durable_record_authority_...`,
  `test_ac2_retry_after_a_lost_provision_response_...`), the AC3 mid-cycle
  cancellation divergence, and the readiness gate. Nothing weakened.
- Per-slice suites, broader than earlier rounds:
  `packages/maistro-core/tests/referral`,
  `packages/maistro-core/tests/adoption`,
  `packages/maistro-core/tests/workspaces/referral_attribution`,
  `packages/maistro-server/tests/api/test_adoption_api.py`
  -> **136 passed, 8 skipped**.
- `uv run ruff check .` -> clean; `uv run ruff format --check .` -> clean
  (7835 files).
- `uv run mypy` over all seven package `src` trees (first time recorded in
  this lane) -> **Success: no issues found in 1018 source files**.
- CI gates, all OK: `check-contract-markers.py`, `check-doc-links.py`,
  `check-reachability.py` (1589 modules), `check-merge-markers.py`,
  `check-suite-inventory.py` (21 suites match), `check-test-duplicates.py`
  (0 byte-identical groups), `check-backlog-consistency.py` (167 items).
- Ledger drift: `git diff --numstat origin/develop -- quality/` and
  `origin/develop...HEAD` both empty; `quality/` untouched by this branch.
- Branch production surface re-measured, not trusted:
  `git diff origin/develop...HEAD --stat` is 21 files / +3905 lines, of which
  the **only** production change is `packages/maistro-server/src/
  maistro_server/api/adoption.py` (+2: the `LoggingConversionEventSink()`
  wiring). Everything else is tests and evidence docs.

## New evidence 1 — the AC2 claim owner set includes #2715 (B2)

The xfail reason strings name #2725 (B3 flow), #2723 (B7 settlement claim)
and #2714 (B1 provisioner contract) as owners of the missing pre-provision
claim. The captured issue texts add a fourth: **#2715 (B2, open, unmerged)**
owns "Idempotent allocation and expiry" and "concurrent signup and retry
cannot duplicate trial" under its own acceptance criteria — the trial
duplicate-provisioning property AC2 measures. All four candidate owners are
open; none has landed the claim on `origin/develop` (verified unmoved).
Implementing the claim in this certification lane would preempt at least one
unmerged upstream production contract (B2's entitlement idempotency or B7's
exactly-once settlement claim), which the campaign prohibits as a competing
authority. The in-lane repair classification of rounds 9-16 therefore stands,
now with the owner set complete.

## New evidence 2 — `test_ac2_retry_after_a_lost_provision_response...` is unsatisfiable against the current #2714 seam

This strict xfail is not merely *currently failing*; it is **provable
unreachable** for any implementation of `TrialOfferService` against the
present provisioner seam:

- The crashed worker's account id (`ws-personal-crashed-1`) is created inside
  `_CrashAfterProvision.provision_trial_account`, which appends the id to its
  own in-memory list and then raises. The id never reaches the decision store
  (the test itself asserts `store.get_decision(_SETTLEMENT_ID) is None`
  afterwards), and the conversion sink carries no identifiers (closed
  privacy-safe vocabulary: stage, time, policy mode, pseudonym).
- The final assertion demands
  `crashed.accounts + restarted.accounts == [replayed.account_workspace_id]`
  — a one-element list. Since `crashed.accounts` already holds the orphan id,
  the retry must return a decision naming **exactly that id** while calling
  the retry provisioner zero times. The retry shares only `store` and `sink`
  with the crashed attempt, both provably empty of the id.
- A claim-before-provision design cannot help: a claim written before the
  provision call cannot carry a post-provision identifier. Only a provisioner
  that is itself idempotent per `settlement_id` (an #2714 seam-contract
  change, as the test's own reason names) or a provision-outcome journal can
  make this assertion hold.

Consequence: this marker is permanent executable evidence until the #2714
contract changes. The other two AC2 xfails (in-process concurrency,
cross-worker durable authority) are claim-fixable — but only by their owner
issues, per New evidence 1.

## Prior claims re-verified in source (not trusted)

- AC3 divergence: `maistro/referral/qualification.py` still excludes
  `terminated_early` from `month_completed` (~lines 580-582);
  `docs/adr/ADR-120826-5aba-...md` line 6 is still `status: Proposed` with the
  mid-cycle-cancellation clause at lines 171-173 ("still counts"). The strict
  xfail pin against the unratified D2 position is honest.
- AC1 seam: `evaluate_referral_qualification`
  (`maistro/referral/qualification.py:614`) has no production consumer —
  grep over `packages/*/src` and `packages/hive-conductor/backend` finds only
  the definition, a docstring mention and the `__init__` re-exports.
- AC4 seam: `maistro_server/api/adoption.py` `get_account_provisioner`
  defaults to `None` (fail-closed 503) and `promotion_mode` is
  caller-supplied; no tenant-policy authority exists (#2716 open).

## Verdict

**BLOCKED at candidate `21edd65db1855cc8bdffe503f3517521081bd66e`** —
unchanged in substance from round 16, now with the sync-conflict resolution
path checked and excluded, the AC2 owner set completed (#2715 added), and the
unfixable-without-#2714 status of the lost-response AC2 test proven rather
than classified. What would change the verdict: merge B4 (#2716), B7 (#2723)
and the B2 migration (#2715) plus ratify D1 (#2708) into develop — the
readiness gate then XPASSes and its marker is removed — and land the
pre-provision claim via #2715/#2725/#2723 with the #2714 idempotent
provisioner contract, after which the two concurrent-acceptance AC2 markers
flip. Verdict is an evidence handoff for the orchestrator, not integration
approval; no issue closure actions were taken.
