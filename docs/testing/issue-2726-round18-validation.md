# Issue #2726 — round 18 focused validation

## Frozen scope

- Issue: #2726 only; dispatch snapshot captured 2026-12-08T16:50:23.867155+00:00.
- Candidate inspected: `61948df3d8e1d9c846fc28a5c0634e60d8d133ec`.
- Base: `1b989adf31feb4e4420a410d6edbe161f629254b`.
- Existing worktree was clean. No incoming changes needed salvage.
- Scope: existing B8 fitness/HTTP certification tests, their production adoption/referral seams, relevant ADRs, and this validation report. No upstream implementation, ledger edits, or remote mutations.
- No `check-*.log` files were present in the supplied job directory.

## Prior failure diagnosis and assumption

The preceding result reports incomplete upstream production settlement/policy/provisioning contracts, not a develop-sync conflict. Repeated evidence-only rounds did not make those contracts exist. This round will independently validate the existing seams rather than invent a competing commercial authority or repeat broad exploration. Snapshot references are evidence, not permission to implement other issues. Until production behavior proves all criteria, certification remains blocked.

## Results

Source inspection independently confirms the read → provision → save ordering in `packages/maistro-core/src/maistro/adoption/service.py:361-389`, process-local HTTP stores and unwired provisioner in `packages/maistro-server/src/maistro_server/api/adoption.py:147-172`, and test-fed rather than production-fed billing history in `packages/maistro-server/tests/api/test_adoption_b8_certification.py:144-176`. These are real limitations; passing component tests cannot certify production settlement.

ADRs read: ADR-120826-5aba and ADR-120826-2711, both `status: Proposed`. Neither grants authority to implement a commercial ledger in this lane. A supplied/assumed filename for ADR-081426-1f7c was not found; that read was skipped pending exact path resolution. No remote state was fetched or inferred from issue-open status alone.

## Baseline executed

- Scoped fitness/adoption/referral/attribution and both HTTP modules: **225 passed, 8 skipped, 5 xfailed** (21.19s).
- B8 and readiness with `--runxfail`: **5 failed, 25 passed**. Failure evidence: eight provisioning calls for one acceptance; two accounts across workers; an orphan plus retry account; cancellation yields `terminated_before_month_completed`; missing production surfaces. Logs are in the job directory (`worker-scoped-tests.log`, `worker-runxfail.log`).
- Source-reference search over `packages/*/src` and `packages/hive-conductor/backend`: no evaluator consumers beyond definition/re-exports/docstring; no deployment provisioner override.
- Exact accepted execution ADR resolved and read: `docs/adr/ADR-081426-1f7c-execution-runtime-contract.md` (Accepted). Runtime treats domain payloads as opaque; no commercial authority is added here.

## Focused repair supported by actual evidence

`test_m7_certification_readiness.py` currently labels D2/D3/D4 ratified solely from issue links, although the actual records are Proposed. This can incorrectly release certification once other gaps close. The smallest independent repair is to distinguish record presence from Accepted ratification in this existing gate, with regression coverage. No upstream implementation is attempted.

Regression-before-repair command: `uv run pytest packages/maistro-core/tests/fitness/test_m7_certification_readiness.py -k requires_accepted -x -q` → **1 failed, 1 passed, 2 deselected**. The failure is the actual false readiness result for a Proposed record with historical acceptance, not a missing helper/import failure (`worker-ratification-before.log`). The repair retains presence detection for diagnostics but requires top-level Accepted status for ratification, failing closed on invalid headers. Seven new parameterized cases are declared in the accompanying inventory note.

## Post-repair validation

- Same scoped battery: **232 passed, 8 skipped, 5 xfailed** (32.81s), including all seven new cases. Eight attribution skips remain; PostgreSQL/deployed-service coverage is not claimed.
- Same `--runxfail` selection: **5 failed, 32 passed** (15.61s). The original four behavioral failures remain; readiness now also correctly reports unratified D2/D3/D4. This is not successful production certification.
- `uv run ruff check .`: PASS.
- `uv run ruff format --check .`: PASS (7838 files).

## Acceptance at the inspected candidate plus this focused repair

| Criterion | Executed evidence and limit |
| --- | --- |
| AC1 production E2E / no reward before full paid month | Negative stages and exclusive boundary pass in B8 component/HTTP tests. HTTP billing history is constructed by test code; production evaluator consumer/credit settlement is absent. **Production E2E UNVERIFIED.** |
| AC2 no duplicates under concurrent or replayed events | Replay/record/attribution checks pass; three `--runxfail` reproductions still fail (`test_m7_b8_funnel_certification.py:446,500,555`). **FAIL** for side effects; ledger exactly-once **UNVERIFIED**. |
| AC3 self-referral/refund/chargeback/cancellation | Attribution self-referral refusal and evaluator pre/post-vesting reversal cases pass. Cancellation reproduction fails at `test_m7_b8_funnel_certification.py:901`, matching `qualification.py:580-582` against Proposed ADR-120826-5aba:171-173. Owner reconciliation remains unresolved; money reversal **UNVERIFIED**. |
| AC4 tenant opt-out | Supplied OFF enforcement passes over HTTP (204 offer, 403 acceptance, zero provision calls). Authority resolving tenant policy is absent; registration accepts caller-supplied mode. **Tenant-policy E2E UNVERIFIED.** |
| AC5 exact evidence/economics and commercial-free graph runtime | Graph-commercial purity and ownership boundary fitness tests pass in the executed battery; privacy-safe HTTP logs pass. No ledger, billing adapter or realized cost data is available. **Realized economics UNVERIFIED**; no price, reward amount, exposure or integration success is fabricated. |

## Residual risks / handoff

**BLOCKED** for issue-level certification. This repair prevents premature readiness on Proposed decisions; it does not implement the missing production settlement, entitlement, tenant-policy authority or provisioner contract. No canonical execution authority, Goal/event store, scheduler or authorization path is changed. No upstream issue is implemented, and no remote mutation or integration approval is implied.

## Gates and final review

Executed with `uv run python scripts/<name>.py` (no argument changes):

- `check-suite-inventory`: PASS, 21 suites match with +7 declared cases.
- `check-contract-markers`: PASS; existing reasoned debt remains.
- `check-doc-links`: PASS, zero broken relative links.
- `check-reachability`: PASS, 1589 modules / 75 existing unreachable.
- `check-merge-markers`: PASS.
- `check-test-duplicates`: PASS, zero byte-identical groups.
- `git diff --check`: PASS.
- `git diff --numstat 1b989adf31feb4e4420a410d6edbe161f629254b -- quality/`: empty; quality ledgers untouched.
- Merge base with the assigned exact develop base is that base; no conflict exists in this clean-start worktree. No new remote tip was queried.

Changed files this round: the readiness fitness module, its +7 inventory note,
and this validation report. Final targeted diff review and repeated full-tree
ruff check/format check passed. Source inspection confirms the self-referral
cases exercise the real attribution service on memory/SQLite stores; reversal
cases test evaluator records, not money movements. Graph-purity coverage
includes planted-import negative controls and a fresh-interpreter import check.
Logs are external in the supplied job directory.
No production source was changed this round. Full-tree pytest, PostgreSQL
integration and cross-repository/deployed billing E2E were not executed.

Progress: checked 1 assigned issue; 1 focused gate repair complete; 0 issues
certified; 0 skipped; issue-level blocker remains. Next: upstream authorities
and owner ratification, then rerun real production E2E rather than promoting
component evidence to certification.
