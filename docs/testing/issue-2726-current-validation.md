# Issue #2726 focused validation checkpoint

## Frozen assignment

- Issue: #2726 only; writer lane.
- Worktree: `/home/dev/Git/wt/auto-2726-2726-certify-adoption-funnel-and-paid-retention`.
- Starting HEAD: `1f3a2d86240e32fd571844cf83d1ee64b739b845`.
- Frozen develop base: `deb46ae3833402400d3e99ac5d1ffe19e41738ce`.
- Source snapshot: `/home/dev/maistro/jobs/f93ddd9706cb446ca9f85109de035bfa/dispatch-context.json`; no remote enumeration or mutations.
- Initial worktree clean; existing commits include extensive B8 certification and an HTTP-worker replay regression. No uncommitted work to salvage.
- Process only existing B8 certification files, their production dependencies and adjacent tests, relevant ADRs, and local job evidence. No upstream feature implementation or ledger edits.

## Initial diagnosis / assumption

Prior no-artifact history conflicts with the actual branch history, which contains many certification commits. Preserve those artifacts. Repeated re-pinning does not itself prove adoption economics. Inspect prior results and production/test evidence before choosing the smallest useful change.

No `check-*.log` files are present in the supplied job directory at initial inspection; do not treat driver checks as passed. Additional validation will be executed locally.

## Acceptance snapshot

1. Production E2E proves no reward before full paid month.
2. No duplicates under concurrent or replayed events.
3. Self-referral, refunds, chargebacks and early cancellation tested.
4. Tenant opt-out respected.
5. Exact evidence and economics recorded; no graph-runtime commercial dependency.

Pending fresh execution; none claimed proven yet.

## Inspection checkpoint

The previous result file exists and reports BLOCKED, not a sync conflict. The assigned base is already merged; no fetch/merge or readiness SHA re-pin is needed. The smallest independently useful artifact is a fresh AC-by-AC validation/handoff, not another cosmetic gate change or an unowned commercial implementation.

Source inspection confirms the same concrete seams: `api/adoption.py:149` selects `InMemoryTrialDecisionStore`, `:164` defines the default provisioner seam, and qualification has only its definition and package re-export in production. The existing HTTP test explicitly constructs its own billing history and calls the evaluator; it cannot certify settlement. The readiness scanner is heuristic and its green/xfail result is not sufficient behavioral evidence.

Read repository `AGENTS.md`, ADR-062 (Accepted; retired graph entry point, canonical durable execution), ADR-120826-5aba (D2, Proposed), and ADR-120826-2711 (D4, Proposed). Reconciliation: do not choose cancellation policy from a Proposed ADR or introduce a second settlement/tenant-policy authority. Existing canonical execution and ledger seams remain unchanged. No new tests or inventory counts are planned unless validation exposes a B8-owned defect.

## Fresh execution checkpoint

Executed against starting candidate `1f3a2d86240e32fd571844cf83d1ee64b739b845`, without production/test modifications:

- Core adoption/referral/attribution plus the five B8/commercial fitness modules: **174 passed, 8 skipped, 5 xfailed**, exit 0.
- Server adoption API and B8 certification: **21 passed, 1 xfailed**, exit 0.
- Unmasked core funnel/readiness (`--runxfail`): **5 failed, 32 passed**, exit 1. Actual failures: `test_m7_b8_funnel_certification.py:446` counts 8 provisioning calls instead of 1; `:500` records two worker-created accounts; `:555` records both crashed and retry accounts; `:901` refuses cancellation without refund with `terminated_before_month_completed`; `test_m7_certification_readiness.py:306` lists seven heuristic prerequisites.
- Unmasked server B8 (`--runxfail`): **1 failed, 5 passed**, exit 1. `test_adoption_b8_certification.py:227` counts 2 provisioner calls and 2 acceptance facts after fresh-worker object-state replay, instead of 1 each.

These are real acceptance failures, not flaky timing or guessed scanner findings. Keep default-run success separate from acceptance. Provisioning duplicates belong to the existing B3/B1 provisioning/decision seam (#2725/#2714); B7 reward settlement (#2723) is a separate unverified boundary, not a demonstrated fix for those account-creation defects. No policy or production repair is justified within this certification-only lane.

## Quality-gate checkpoint

Executed fresh, all exit 0: `uv run ruff check .`; `uv run ruff format --check .` (7886 files); `uv run python scripts/check-suite-inventory.py` (21 suites, 40537 unique node IDs); `check-test-duplicates.py` (1981 unique files); `check-doc-links.py` (0 broken links); `check-contract-markers.py`; `check-merge-markers.py`; `check-backlog-consistency.py` (167 items); `check-reachability.py` (1599 production modules). Each script used the `uv run python scripts/` prefix; workflow invocations were inspected before execution. Existing contract-marker ledger entries and unreachable-module output are not claims of zero debt and were not changed.

## Reproduction commands

```bash
uv run pytest packages/maistro-core/tests/adoption packages/maistro-core/tests/referral packages/maistro-core/tests/workspaces/referral_attribution packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py packages/maistro-core/tests/fitness/test_m7_certification_readiness.py packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -x -q
uv run pytest packages/maistro-server/tests/api/test_adoption_api.py packages/maistro-server/tests/api/test_adoption_b8_certification.py -x -q
uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q --tb=short
uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py --runxfail -q --tb=short
```

The unmasked runs deliberately omit `-x` to enumerate all acceptance failures. Each validation tool call had a 1200-second timeout; no background execution. Local raw pytest outputs are `/tmp/issue-2726-{core,server}-validation.log` and `/tmp/issue-2726-{core,server}-unmasked.log`; the durable evidence is the outcomes and exact failing assertions above, not a promise that temporary logs persist.

## AC-by-AC disposition

| Acceptance criterion | Executed evidence and limitation | Disposition |
| --- | --- | --- |
| AC1: production E2E, no reward before full paid month | Core `test_ac1_no_reward_is_eligible_before_the_full_paid_month` and exclusive-boundary positive pass; HTTP AC1 passes using test-fed billing history and a fake provisioner. Production has no caller of `evaluate_referral_qualification` outside its definition/re-export. Eligibility is not an issued reward or ledger balance. | Production E2E **UNVERIFIED**. |
| AC2: no duplicates under concurrent/replayed events | Sequential replay, reordered billing and attribution convergence pass. Unmasked tests reproduce 8 calls for concurrent acceptance, two accounts with shared record authority, crash/retry duplication, and two HTTP acceptance facts with fresh-worker state. Tests use fake provisioners and do not prove duplicate real credits. | **FAIL** at the provisioning/reporting seam; settlement exactly-once **UNVERIFIED**. |
| AC3: self-referral, refunds, chargebacks, early cancellation | Attribution self-referral refusal passes for memory/SQLite. Both pre- and post-boundary refund/chargeback evaluator cases pass. Cancellation without refund fails the D2 reading (`:901`), while `qualification.py:580-582` requires uninterrupted membership. D2 front matter is Proposed. | Component tests executed; cancellation policy **UNRESOLVED**, real ledger reversal **UNVERIFIED**. |
| AC4: tenant opt-out | Core resolved-off test and HTTP opt-out test pass: no offer, acceptance refused, no provision call, decline allowed. `SettlementRegistration.promotion_mode` is supplied by the registering caller (`api/adoption.py:67-77`); the test does not resolve tenant configuration. | Enforcement seam proven; tenant-policy authority E2E **UNVERIFIED**. |
| AC5: exact evidence/economics; no graph-runtime commercial dependency | Discount eligibility and prices-nothing tests pass, as do AST import guards with planted violations, runtime import closure and ownership-boundary suites. No actual commercial credit amount is read or issued in this validation. | Structural clause proven; realized cost and full invitation-to-paid funnel **UNVERIFIED**. |

### Economics honesty boundary

The only monetary input exercised here is synthetic billing evidence. Positive discounted settled payments qualify after the boundary; zero/free payment does not. This is not a realized referral-cost report. D2 proposes `net exposure = referrer effective monthly settled price - referred settled qualifying revenue`, with annual price divided by 12 and tier changes capped by settled paid duration. No ledger evidence is available here to populate either term, reward counts, invoice application, or exposure; all remain **unmeasured**, not zero. D2/D4 are Proposed, so this lane neither ratifies those formulas nor implements an alternative ledger/price authority.

### Residual risks and next owner action

- Eight PostgreSQL-gated tests skipped; PostgreSQL migration/catalogue and durable PG attribution are not certified by this run. Memory/SQLite positives do not imply deployed database conformance. Follow-up `uv run pytest packages/maistro-core/tests/workspaces/referral_attribution -x -q -rs` confirmed **34 passed, 8 skipped**, exit 0: three wiring legs lack `MAISTRO_TEST_PG_DSN`, five catalogue legs lack `MAISTRO_TEST_DATABASE_URL`.
- Fresh-worker HTTP evidence is isolated object state, not an OS-process restart test. Shared canonical-event-store tests expose pre-provision claim ordering but use in-memory event transport and fake provisioning.
- Readiness term matching is diagnostic only; missing local keyword/migration matches do not establish absence in Stronghold or mandate an engine-local commercial store. Do not merge speculative schema/ledger changes to satisfy that scanner.
- #2725/#2714 must resolve pre-provision/replay semantics through existing authorities; #2723 must supply authoritative settlement/reversal evidence; #2716 must supply tenant-policy resolution. Owner decisions #2708-#2711 need ratification/reconciliation, not a B8 lane choosing policy.
- A separately guessed ADR filename for ADR-081226-a66b was not found; skipped. No behavior or policy claim relies on that unread file.

## Completion checkpoint

**BLOCKED**, not merge-ready. One frozen item checked, zero fully certified, zero skipped, one blocked; no execution/tool errors in the validation commands. No production code, tests, markers, quality ledgers, or inventory counts changed; no new tests, so no inventory delta note is required. Changed files are this durable validation report and the current-evidence pointer in `issue-2726-certification-evidence.md`. Final checks after both documentation edits: doc links and suite inventory re-run successfully; `git diff --check` clean. `git rev-parse --verify` resolves the assigned base and `git merge-base --is-ancestor deb46ae3833402400d3e99ac5d1ffe19e41738ce HEAD` exits 0, confirming no sync conflict to resolve. Finish with a local documentation commit; no push, PR, issue closure, or remote mutation. Further retries at this same tree should reuse the exact failing tests above rather than re-pin the readiness SHA or repeat broad enumeration.
