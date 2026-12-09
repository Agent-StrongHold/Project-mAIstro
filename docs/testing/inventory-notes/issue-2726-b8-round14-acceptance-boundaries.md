---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---
# #2726 round 14 — independently re-executed acceptance boundary

## Candidate and scope

Starting HEAD: `8b9c0f07e0e8ce2494a8e147ea42051794110932` (clean).
Supplied develop base: `72285adaf16d230060cc051ed5dc47f997366c24`.
Conflict-free local merge / validated candidate:
`9413ad480e898ae2f4ce3553fe784c8f9159ceae`.
This evidence-only follow-up changes no production/test code, test node IDs,
quality ledgers, grants, execution authorities or policy. The incoming base
adds the external interaction gateway; it does not implement referral reward
settlement. `git diff --numstat 72285adaf16d230060cc051ed5dc47f997366c24 --
quality/` is empty after the merge. No remote refresh, push or GitHub mutation.

The previous BLOCKED result was not a sync conflict. Prior committed tests
were salvaged and rerun, not replaced. The independently repairable defect
in this round was contradictory certification evidence: the main document's
AC table and final verdict claimed AC1/AC5 end-to-end PASS despite its opening
boundary correction. Those claims are narrowed to the observed evidence.
No new test is necessary for this documentation repair; both inventory deltas
are zero. This does **not** close the underlying production gaps.

No driver `check-*.log` files were supplied in job
`f952c44da355433b9d70e890ecc9d8d7`. Worker-executed logs are retained there as
`worker-post-*.log` and `worker-post-check-*.log`.

## Acceptance evidence at the candidate

1. **AC1 — production E2E, no reward before a full paid month: UNVERIFIED.**
   Four negative evaluator stages and the exact positive boundary pass in
   `packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py:332,355`.
   The HTTP component case at
   `packages/maistro-server/tests/api/test_adoption_b8_certification.py:111`
   injects a fake provisioner and constructs its own billing events. Production
   `packages/maistro-server/src/maistro_server/api/adoption.py:164-172`
   defaults the provisioner to `None`. Searching production Python under
   `packages/*/src` and `packages/hive-conductor/backend` for
   `evaluate_referral_qualification` finds only its definition and package
   re-export, not a consumer. No ledger-issued reward is exercised.
2. **AC2 — no concurrent/replayed duplicates: FAIL.** Unmasked tests at
   `test_m7_b8_funnel_certification.py:446,500,555` reproduce `8 == 1`
   provisioner calls, two accounts on a shared canonical event-store adapter,
   and two accounts after provision-then-lost-response replay, respectively.
   The adapter tests use `InMemoryEventStore`, not a restart-persistent backend;
   they prove record identity convergence, not deployment durability. Production
   `packages/maistro-core/src/maistro/adoption/service.py:361,365,389,482`
   still reads, provisions, then saves without a pre-provision claim.
   Attribution replay/interleaving tests pass on memory and SQLite; no reward
   ledger idempotency is proven. A scanner cannot assign a fix's ownership:
   this is an adoption/provisioner side-effect gap, distinct from referral
   credit settlement, regardless of which dependency eventually repairs it.
3. **AC3 — self-referral/reversals/cancellation: PARTIAL / UNRESOLVED.**
   Attribution self-referral rejection and evaluator pre/post-month refund and
   chargeback cases pass. The cancellation assertion at
   `test_m7_b8_funnel_certification.py:901` fails with
   `('terminated_before_month_completed',)`. The evaluator deliberately rejects
   early membership termination at
   `packages/maistro-core/src/maistro/referral/qualification.py:580-582`;
   adjacent `tests/referral/test_qualification.py:168` pins that behavior.
   Proposed ADR-120826-5aba:171-173 says mid-cycle cancellation without refund
   still counts. These may denote distinct provider events; this lane does
   not promote Proposed policy or change implementation to choose a winner.
   Actual ledger credit/debit reversal remains UNVERIFIED.
4. **AC4 — tenant opt-out: seam PASS, tenant-policy E2E UNVERIFIED.**
   HTTP tests prove 204/no payload, refusal with 403, no provisioner call, and
   permitted decline. But registration supplies `promotion_mode` at
   `packages/maistro-server/src/maistro_server/api/adoption.py:79`; no tenant
   policy is resolved by this test or route. This is not full tenant-policy
   certification.
5. **AC5 — exact economics/no graph commercial dependency: PARTIAL.**
   The AST planted-positive/negative controls and fresh-interpreter graph
   import closure pass in the fitness battery. Eligibility discount cases
   pass; no commercial amount is computed or ledger-issued by them. D2/D3
   front matter remains `Proposed`, and readiness issue-link detection proves
   presence only. Realized cost/exposure is UNVERIFIED, not zero. The D2
   proposed formula is settled referrer monthly price minus referred settled
   qualifying revenue; it is recorded policy, not measured economics.

Accepted ADR-081426-1f7c keeps execution mechanics opaque to commercial
semantics; no competing Goal/Graph/Run/NodeRun/Attempt path, scheduler,
authorization route, or event/ledger authority is introduced here.

## Executed validation

All commands use `uv run`; tests are package-scoped. Results below were
re-executed after the supplied-base merge (not inherited from round 13).

| Command | Result |
| --- | --- |
| `uv sync --locked --extra dev` (before merge; lock unchanged) | PASS; 465 resolved, 215 checked |
| `uv run pytest packages/maistro-core/tests/fitness packages/maistro-core/tests/adoption packages/maistro-core/tests/referral packages/maistro-core/tests/workspaces/referral_attribution -x -q` | 200 passed, 8 skipped, 5 xfailed |
| `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py packages/maistro-server/tests/api/test_adoption_api.py -x -q` | 20 passed |
| `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q` | exit 1: 5 failed, 25 passed (the three AC2 cases, AC3 cancellation, readiness) |
| `uv run ruff check .` | PASS |
| `uv run ruff format --check .` | PASS; 7827 files formatted |
| `uv run python scripts/check-suite-inventory.py` | PASS; 21 suites match |
| `uv run python scripts/check-contract-markers.py` | PASS; existing reasoned contract debt remains |
| `uv run python scripts/check-reachability.py` | PASS; existing unreachable-module debt remains |
| `uv run python scripts/check-test-duplicates.py` | PASS; no identical test files |
| `uv run python scripts/check-merge-markers.py` | PASS |
| `uv run python scripts/check-doc-links.py` | PASS; 3930 Markdown files, zero broken relative links |
| `git diff --check` | PASS |

The eight skipped cases are existing PostgreSQL attribution tests requiring
`MAISTRO_TEST_PG_DSN` / `MAISTRO_TEST_DATABASE_URL`; neither is configured in
this run. PostgreSQL production persistence is not certified. Deprecation
warnings remain; no gates or xfail markers were weakened. Full repository
pytest, deployment E2E, hosted CI, and realized billing costs were not run.

**Verdict: BLOCKED.** This is an evidence handoff, never integration approval.
Next work: connect and certify the canonical commercial consumer/settlement
and tenant-policy production paths, repair adoption side-effect duplication,
and resolve cancellation semantics through the policy owner.
