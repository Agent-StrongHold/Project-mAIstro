# Deferred RSI activation and containment contract — #2950 / #552

## Status and authority

RSI is deferred to **M5**, not an ordinary Workspace Agent or a production
release feature. This document pins existing behavior; it does **not** authorize
re-enable. A recorded deployment activation is necessary, not a release
certification. #2956 owns the eventual evidence-backed re-enable decision.

The issue snapshot captured on 2026-12-21 contains the 20 children below. The
historical `epic-552-slices.json` referenced by the issue is absent in this tree;
[the captured slice registry](epic-slice-issues-created.json) supplies the seven
slice IDs. No GitHub hierarchy changes were made. Dispositions below are proposals
for the #552 owner to review, not claims that parents have already changed.

Accepted decisions prevail over old run instructions:

- [ADR-093](../adr/ADR-093-sandbox-isolation-model.md): unattended untrusted code
  requires Tier 2 (gVisor) or Tier 1 (hardware VM). Docker/image availability,
  hardening flags, and an operator contract alone do not establish this floor.
- [ADR-081226-69ee](../adr/ADR-081226-69ee-graph-node-execution-model.md): preserve
  `Goal -> Graph -> Run -> NodeRun -> Attempt`. In-memory Conductor RSI run records
  are legacy dispatch observations, not a replacement execution authority.
- [ADR-090726-9a4e](../adr/ADR-090726-9a4e-crypto-bound-approvals-hybrid-webauthn-biscuit-hash-chain.md): promotion
  consumes canonical approval authority, not a new RSI authorization system.
- [ADR-070126-6386](../adr/ADR-070126-6386-rsi-evolve-genome-tournament.md) is
  **Proposed**. Its historical Docker/full-isolation claims cannot override the
  accepted isolation floor or certify today's deployment.

## Reachable entry paths

Paths below are relative to the repository root. "Operator-only" means explicitly
invoked development/administration tooling, **not** disabled code and not an
alternate supported-profile activation mechanism.

| Entry | Current boundary / disposition |
| --- | --- |
| HTTP `POST /v1/rsi/runs` (`backend/routes/rsi.py` under `packages/hive-conductor`) | Scope authorization, activation contract, repository/profile/model policy, isolation floor; missing prerequisites refuse before service execution. Cleanup and greenfield share activation; greenfield execution remains unimplemented. |
| In-process `_RsiService.start_run` (`backend/services/rsi.py`) | Same activation loader before registration or scheduling, including after revocation. Not a public alternate scheduler. |
| HTTP review `approve` (`backend/routes/rsi.py`) | Same activation gate before resolving review output; downstream promotion/export policy still applies. `reject`, `retry`, and `resume` do not grant permission to land a patch. |
| HTTP status/models/test-profiles/list/detail/reviews/RLPHD state and stop | Inspection/cancellation, not activation. Status distinguishes `available` from `activation.activated`; public refusal text is kind-only, details stay in logs. Reports never grant execution authority. |
| `python -m maistro_rsi` (`__main__.py`: run/evolve/harvest/calibrate/review); `cli.py`; `campaign_cli.py`; `autorun.py` | Explicit operator tooling in `packages/maistro-rsi/src/maistro_rsi`. Local execution exists and is not approved for unattended production. CLI invocation does not read or certify Conductor's deployment contract. |
| `tools/run_rsi_isolated.sh`, `tools/run_rsi_evolve_isolated.sh` | Explicit operator wrappers. A Docker wrapper's "complete isolation" wording is historical, not Tier 2 evidence. Do not use it to bypass the supported dispatcher or autonomous floor. |
| `autorun.run_autonomous`, runner callbacks, service asyncio task | Library/background mechanics, not a shipped activation schedule. Any supported-profile service caller must enter through `start_run`; canonical work consumption is #2952, not a new cron/Goal store here. |
| `selfbranch.py`, `promotion_gate.py`, `merge.py` | Candidate shipping/promotion/merge gates, not blanket activation. Required quarantine must execute and attest the candidate; sensitive changes require the canonical approval boundary. |
| `harvest.py`, `export_policy.py`, `harvest_boundary.py`, `tools/rsi_export_and_dispatch.sh` | Explicit export/harvest, not proof of candidate safety. Validate patch paths/content, development-tier target, and trusted re-entry. See #2955. |
| `.github/workflows/rsi-harvest.yml` | Manual `workflow_dispatch`, not scheduled RSI execution. Trusted export-consumer step, not an agent runner or authorization to execute candidate code. |

The supported service paths use
`packages/hive-conductor/backend/services/rsi_activation.py`, not a second flag or
policy authority. An unset/unreadable/malformed/expired contract refuses. The JSON
must carry the exact schema/backend/topology/cancellation/restart/report-trust
choices plus operator identity, activation timestamp, and expiry. It is re-read
on each call; deleting the file disables subsequent starts and approvals.

## Decisions required before re-enable

| Concern | Recorded choice and remaining constraint |
| --- | --- |
| Backend | `backend=container` selects the dispatcher, **not** an isolation strength. `rsi_container_dispatch.containment()` consumes canonical tier evidence and chooses Kata/runsc; Tier 3-only refuses. |
| Topology | `topology=conductor-dispatches-ephemeral-runner`: candidate agent, tests, and fitness run in the runner; checkout is read-only, report/export mount is the output channel. |
| Cancellation | `cancellation=bounded-docker-stop`: stop the container with a bounded stop, not just the asyncio task. Dispatch handles cancellation during launch. A timed-out stop is not evidence that execution ended. |
| Restart | `restart=run-state-not-durable`: Conductor memory is lost; surviving containers are discoverable by Docker label `maistro.rsi.run-id`. This known gap is not restart reconciliation. Canonical durable execution belongs to #2952. |
| Report trust | `report_trust=reports-untrusted-until-validated`: bound and parse candidate-adjacent reports; report claims never substitute for executed gates, approval, or trusted patch admission. |

Do not create a private work-source, event log authority, Goal reconciler, or
promotion substrate to fill these gaps. RSI consumes the shared M1 execution,
M2 isolation/security, M3 work-source/Workspace Agent, and M4 evaluation/promotion
contracts. Reusable M3/M4 primitives stay where they belong.

## Quarantine and generated evidence

`packages/maistro-rsi/SPEC.md` selfbranch-5 and
`maistro_rsi.selfbranch.run_self_branch_attempt` require passing tests **and** a
present, executed, cleared verdict whose `diff_sha256` equals the candidate diff's
digest. Missing/unwired, unavailable (including a raised backend failure), stale
(previous content), candidate-mismatched, malformed/non-binding, or uncleared
evidence refuses shipping. No absent-as-pass exception exists. Digest binding
means content freshness, not a claimed wall-clock lifetime for quarantine.

Generated PR guidance (`selfbranch._default_pr_body`) must remain evidence-derived:
no successful gate may be claimed merely because it was configured or importable.
The promotion and export consumers must independently honor their own required
evidence; an inspection/report endpoint cannot mint it. #2953–#2955 own deeper
trusted-evaluation, promotion, and export work, not a relaxation of this refusal.

## Owner-reviewable child reconciliation (exact captured set: 20)

All rows propose **#552 / M5 as the RSI-specific parent**. An earlier milestone
parent is not retained merely because it was the original filing location.
Shared substrate dependencies remain in their original M1–M4 tracks; these rows
move no reusable primitive and reopen/close no issue. Closed child status is not
fresh acceptance evidence. Each captured child has exactly one primary slice.

| Child | RSI-specific responsibility | Primary slice | Proposed owner action |
| --- | --- | --- | --- |
| #50 | Canonical Runs and authorized Workspace work-source | #2952 `rsi-canonical-work-consumer` | Reconcile under #552/M5; consume M1/M3 seams, do not absorb #804. |
| #108 | Weighted proven scenarios as initial fitness | #2953 `rsi-trusted-evaluation` | Reconcile under #552/M5; consume shared M4 evaluation. |
| #109 | Protect evaluator/scenario/ratchet artifacts | #2953 `rsi-trusted-evaluation` | Reconcile under #552/M5; keep reusable evaluation primitives outside RSI. |
| #111 | Stall detection, lineage review, reseeding | #2956 `rsi-governed-reenable` | Reconcile under #552/M5; no unattended enablement by lineage alone. |
| #114 | Bounded frontier-model campaigns via gateway | #2956 `rsi-governed-reenable` | Reconcile under #552/M5; preserve canonical budget/model egress. |
| #302 | Quarantine and signed approval before promotion | #2954 `rsi-governed-promotion` | Reconcile under #552/M5; consume canonical approval authority. |
| #303 | Protect merge/promotion/code-fix decisions | #2954 `rsi-governed-promotion` | Reconcile under #552/M5; treat decision surface as containment. |
| #304 | Mandatory Bandit and truthful gate reports | #2953 `rsi-trusted-evaluation` | Reconcile under #552/M5; absent required execution blocks. |
| #305 | Remove host-shell/API execution config | #2951 `rsi-canonical-containment` | Reconcile under #552/M5; preserve shared M2 sandbox ownership. |
| #306 | Veto test deletion/disablement | #2953 `rsi-trusted-evaluation` | Reconcile under #552/M5; preserve trusted oracle. |
| #307 | Unavailable regression judge refuses | #2953 `rsi-trusted-evaluation` | Reconcile under #552/M5; no missing-judge pass. |
| #308 | Exclude host secrets from runner build | #2951 `rsi-canonical-containment` | Reconcile under #552/M5; retain general build-security primitives. |
| #309 | Isolated-wrapper model injection prevention | #2951 `rsi-canonical-containment` | Reconcile under #552/M5; grammar is not activation. |
| #342 | Audit-trail conformance must reject open hole | #2955 `rsi-evidence-backed-export` | Reconcile under #552/M5; evidence must describe actual gates. |
| #347 | Fail-closed quarantine spec reconciliation | #2950 `rsi-activation-contract` | Reconcile under #552/M5; require runtime refusal evidence. |
| #356 | Development-tier harvest and patch validation | #2955 `rsi-evidence-backed-export` | Reconcile under #552/M5; validate trusted re-entry. |
| #359 | Poll error handling, visibility, backoff | #2956 `rsi-governed-reenable` | Reconcile under #552/M5; unavailable UI is not a ready state. |
| #392 | Fail-first improvement objectives | #2953 `rsi-trusted-evaluation` | Reconcile under #552/M5; real regression evidence, not prompt-only claims. |
| #509 | Fully isolated Conductor dispatch | #2951 `rsi-canonical-containment` | Reconcile under #552/M5; require ADR-093 tier evidence. |
| #820 | Evidence-derived PR/promotion summaries | #2955 `rsi-evidence-backed-export` | Reconcile under #552/M5; required gates not run remain blocking. |

## Acceptance evidence for this slice

- `uv run pytest packages/hive-conductor/backend/tests/test_rsi_activation_contract.py
  packages/hive-conductor/backend/tests/test_rsi_execution_containment.py
  packages/hive-conductor/backend/tests/test_rsi_container_dispatch.py -x -q`:
  180 passed. Includes supported-profile HTTP with green probes and no contract,
  greenfield, approval/rejection, status sanitization, and direct service entry.
- New service-entry regression fails before the fix with
  `Failed: DID NOT RAISE RsiPolicyError`; after repair no run registration or task
  scheduling occurs for absent, malformed, or expired activation (both modes).
- `uv run pytest packages/maistro-rsi/tests -x -q`: 1963 passed, 4 skipped.
  Includes stale/malformed/unavailable quarantine, digest binding, generated PR
  evidence, and spec conformance. Skips are not live deployment certification.
- Runtime mutation of the shipping function **in memory only**, substituting
  `quarantine_verdict is None or (...)` while retaining the fixture's fake git
  boundary, makes `test_no_quarantine_check_means_no_pr` fail: the fake PR URL is
  returned despite absent evidence. This is behavioral mutation evidence, not
  merely a source keyword check; no real push or PR is performed.
- The reconciliation table covers the captured set once each; owner approval and
  actual GitHub hierarchy changes remain deliberately outside this lane.

Real runner/gateway operation, restart reconciliation, canonical campaign
convergence, and production release enablement are **not certified here**.
