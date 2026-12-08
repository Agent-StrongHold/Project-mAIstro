# Issue #2724 — production certification still BLOCKED

## Current handoff: candidate 6cf9a3303db1bcfa1a786f6b5b58eabb77c64c7f (job 79b5221e0fcf4c1198392cc50eb9745e)

### Scope and decision

This writer round synced the lane onto its declared develop base and re-ran the
full validation battery. The previous round ended **BLOCKED** because all nine
prerequisite slices (A1–A9: #2705, #2706, #2707, #2712, #2713, #2719, #2720,
#2721, #2722) were still open; the dispatch snapshot captured at
2026-12-08T13:06Z shows every one of them still `state=open`, so the block is
prerequisite absence, **not** a develop sync conflict. What *was* resolvable this
round: the branch had not yet merged its declared base `1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`
(origin/develop head, referral-attribution #2732). That merge was performed
cleanly (merge commit `6cf9a3303d`, candidate SHA for this round); it touches
`maistro.workspaces.referral_attribution` only, with no overlap with the A10
certification surfaces. No GitHub mutation or evidence-ledger edit was made.

The job directory contained **no** driver `check-*.log` files at entry. Every
result below was executed by this worker at the exact merged head; earlier
claims were not assumed true. Logs: `/tmp/2724-logs-79b5221e/`. This handoff
adds no tests, so no inventory delta is needed.

### Executed validation at the candidate (merge commit 6cf9a3303d)

| Command (all `uv run`) | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict **BLOCKED**, `admissible=false`, `certified=false`, `absent=9 / landed=0 / partial=0` |
| same, `--require-admissible` | expected exit 1 (fail-closed; 0/9 landed) |
| `pytest tests/test_external_interaction_certification.py -q` | **85 passed** |
| `pytest packages/maistro-core/tests/workspaces/referral_attribution -q` | **31 passed, 8 skipped** (merged develop code behaves at this candidate) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **858 passed, 76 skipped, 4 xfailed** (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **74 passed, 5075 deselected** |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `ruff check .` | PASS |
| `ruff format --check .` | PASS (7806 files) |

### Independent production-composition observation (scanner not trusted)

- Direct grep over `packages/hive-conductor/backend/routes/` and
  `packages/maistro-server/src/` for `external[-_ ]?(interaction|principal)`,
  `interaction[-_ ]?(gateway|invitation)` and `/interactions` returned **0
  matches** at this SHA: the A1–A9 composition is genuinely absent, so the
  scanner's 0/9 reflects reality.
- `packages/hive-conductor/backend/main.py:399-441` mounts only member surfaces
  (auth, credentials, install, providers, chat, hitl, tasks, schedules, skills,
  agents, program, projects, work-items, backlog, workspaces, attention,
  discovery, home, project-widgets, composition) — no external-interaction route.
- `packages/hive-conductor/backend/services/hitl_authorization.py:63-75` is
  workspace-membership-scoped (`HitlAuthorizationDenied` otherwise): the existing
  HITL door is member-scoped, not the required no-account external gateway.
- `docs/testing/issue-2724-certification-evidence.json` still records
  `exit_ready: false` with empty claims; it was not edited (no-ledger-edits rule).

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account required; independent branches; restart/replay/race; revoked/forwarded links | **UNVERIFIED / BLOCKED** — no external-human target exists at this SHA (independently observed above); no real-PG/provider positive lifecycle or invitation negatives runnable. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED** — same absent target; internal HITL negatives are not external security certification. |
| AC3: preserve internal HITL regression | **VERIFIED for the executed internal regressions** at this SHA: 858 durable-run, 74 member-HITL, 39 approval-pin/fail-closed-verdict and 31 referral-attribution tests passed; skips excluded. No execution/auth implementation changed. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally tested merge-commit SHA `6cf9a3303db1bcfa1a786f6b5b58eabb77c64c7f` published above; **UNVERIFIED** for hosted CI/UAT and deployed email/Entra/Google provider certification. |
| Definition of done | **BLOCKED** — no prerequisite production composition to certify; this round added a develop sync and this document only; no scheduler, Run/Goal store, event, approval or authorization authority. |

**Re-admission boundary unchanged:** re-admit A10 only once the A1–A9
production composition is available at a resolved candidate, then execute the
existing deterministic gate (`scripts/check-external-interaction-certification.py
--require-admissible`) plus the real-PG/provider packs. Nothing in this round
weakens that boundary.

---

## Previous handoff (preserved): candidate c173e33f333779b829a8571b73d0c699cbca7986 (job 96248d6dc9954d3588daeff5eae491d8)

### Scope and decision

This writer round re-checked the unchanged candidate `c173e33f33` (the exact lane
starting head) against supplied base `1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`.
Both refs resolve locally; the worktree entered clean and the previous block was
**BLOCKED**, not a develop sync conflict, so no merge was performed. No remote
fetch, GitHub mutation or ledger edit was made. The dispatch snapshot shows all
nine prerequisite lanes (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721,
#2722) still in flight (blocked/failed/handed-off for review, none merged); the
develop base is unchanged since the previous round.

The job directory contained **no** driver `check-*.log` files at entry. Every
result below was executed by this worker at the exact head above; earlier claims
were not assumed true. Logs: `/tmp/2724-logs-96248/`. This handoff changes only
this document; no tests were added, so no inventory delta is needed.

### Executed validation at the candidate

| Command (all `uv run`) | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict **BLOCKED**, `admissible=false`, `certified=false`, 9/9 prerequisites `absent`, sha `c173e33f33` |
| same, `--require-admissible` | expected exit 1: `landed=0/9 missing=A1..A9` |
| same, `--gate` | expected exit 1 (not CERTIFIED) |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed |
| `ruff check .` | PASS |
| `ruff format --check .` | PASS (7793 files) |

### Independent production-composition observation (scanner not trusted)

- Direct grep over `packages/hive-conductor/backend/routes/` and
  `packages/maistro-server/src/` found **no** external-interaction route, token
  parameter or `/external/` path: the A1–A9 composition is genuinely absent at
  this SHA, so the scanner's 0/9 matches reality.
- `packages/hive-conductor/backend/main.py:403-408` mounts only member surfaces
  (auth, credentials, install, providers, chat, hitl, tasks, schedules).
- `packages/hive-conductor/backend/services/hitl_authorization.py:125-128`
  requires Workspace membership and raises `HitlAuthorizationDenied` otherwise:
  the existing HITL door is member-scoped, not the required no-account gateway.
- `docs/testing/issue-2724-certification-evidence.json` still records
  `exit_ready: false` with empty claims; it was not edited (no-ledger-edits rule).

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account required; independent branches; restart/replay/race; revoked/forwarded links | **UNVERIFIED / BLOCKED** — no external-human target exists at this SHA (independently observed above); no real-PG/provider positive lifecycle or invitation negatives runnable. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED** — same absent target; internal HITL negatives are not external security certification. |
| AC3: preserve internal HITL regression | **VERIFIED for the executed internal regressions** at this SHA: 858 durable-run, 74 member-HITL and 39 approval-pin/fail-closed-verdict tests passed; skips excluded. No execution/auth implementation changed. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally tested SHA published above; **UNVERIFIED** for hosted CI/UAT and deployed email/Entra/Google provider certification. |
| Definition of done | **BLOCKED** — no prerequisite production composition to certify; this documentation handoff adds no scheduler, Run/Goal store, event, approval or authorization authority. |

**Re-admission boundary unchanged:** re-admit A10 only once the A1–A9
production composition is available at a resolved candidate, then execute the
complete positive/adversarial matrix through real PostgreSQL and both provider
environments (or documented live certification) with exact-head CI/UAT evidence.
An unchanged-head retry cannot change this result.

Progress: checked 1 issue; certification done 0; skipped 0 issues; all executed
commands matched expected outcomes; no unresolved validation errors.

---

## Previous handoff (preserved): candidate cf912aa4b668a1ab83be918a21983f7169e93f38

### Scope and decision

Writer job `41593decbe424c5ab0b4d6e361f515dc` independently checked the frozen
#2724 dispatch at the candidate above, against supplied base
`1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`. Both refs resolve locally. Initial
worktree was clean; all prior implementation, tests, inventory notes and evidence
are preserved. The supplied previous result reported **BLOCKED**, not a develop
merge conflict. No remote fetch, integration, GitHub mutation or ledger edit was
performed. This handoff changes only this document; no tests were added, so no
inventory delta is needed.

The job directory contained no driver `check-*.log` files at entry. The logs
listed below were produced by this worker, not inherited verification. Repeated
attempts were blocked on unavailable production prerequisites, not a defect that
can be repaired by restarting A10 or implementing A1–A9 inside its exit gate.
The slice plan explicitly gives A10 **no new feature scope**
([slice 7](../planning/epic-2703-slices.md#slice-7--external-interaction-certification-p2)).
No actual scoped code defect was established this round; no scanner, tests or
gates were weakened to manufacture readiness.

### Reachable production behavior checked independently

- `uv run python scripts/check-external-interaction-certification.py --json`
  reports **BLOCKED**, `admissible=false`, `certified=false`, 0 landed / 0 partial /
  9 absent, at the exact candidate above. It inspected 1548 non-test sources and
  640 combined composition/inventory route strings, with no import limitations.
  These are preflight observations, **not** nine behavioral proofs of absence.
- A separate import/OpenAPI observation, without using the gate's detectors,
  resolved **149** maistro-server and **282** Hive paths. The exposed neighboring
  surfaces are member HITL, registration invitations and normal OAuth login.
  `packages/hive-conductor/backend/main.py:403-408` mounts those routers;
  `services/hitl_authorization.py:125-128` requires Workspace membership;
  `services/oauth_login.py:343-353` resolves/provisions a local user, and
  `routes/auth.py:818` issues the normal session. They do not supply the required
  no-account external-human path. Registration's `invitation_token` belongs to
  `RegisterBody` (`routes/auth.py:177-185`), not an interaction invitation.
- The initial broad observation asserted that no path contained `interaction`,
  `/external` or `/ext/`; it **failed** on
  `/v1/projects/webhooks/external-build`. Source inspection at
  `packages/hive-conductor/backend/routes/projects.py:204-257` classified this
  as a bearer-authenticated build-status callback updating deployment/project
  rows, not an external-human reveal/answer route. The second observation keeps
  that path visible with its classification instead of silently filtering it.
  Both logs are retained. This was an overbroad diagnostic assertion, not a
  production regression or a reason to change the certification scanner.
- `routes/hitl.py:111-128` still obtains the canonical graph store and refuses
  a missing spine. Internal tests exercise this existing member door and
  durable settlement seams. Their compatibility/in-memory/SQLite fixtures
  and skipped PG variants do **not** prove a deployed external lifecycle.

The gate's default exit 0 means only that the empty closure claims remain honest.
Both `--require-admissible` and `--gate` actually exited **1**. Absence of a target
is a blocker, never a passing security-negative test.

### Executed validation at the candidate

Every Python/tool command used `uv run`; execution timeout was 1800 seconds.
Logs reside in `/home/dev/maistro/jobs/41593decbe424c5ab0b4d6e361f515dc/`.

| Command after `uv run` | Observed result | Local log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; BLOCKED, 0/9 landed | `check-certification-report.log` |
| `python scripts/check-external-interaction-certification.py --require-admissible` | expected exit 1 | `check-certification-require-admissible.log` |
| `python scripts/check-external-interaction-certification.py --gate` | expected exit 1 | `check-certification-gate.log` |
| Independent app imports/OpenAPI observation | initial broad assertion exit 1; classified observation exit 0, as explained above | `check-production-composition.log`, `check-production-composition-classified.log`; script `probe-production.py` |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed | `check-preflight-tests.log` |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | 139 passed | `check-ci-wiring-tests.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed | `check-durable-runs.log` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected | `check-hitl-door.log` |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed | `check-approval-pin.log` |
| `ruff check .` | PASS | `check-lint.log` |
| `ruff format --check .` | PASS, 7793 files | `check-format.log` |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7437 nodes, no duplicate evidence | `check-inventory.log` |
| `python scripts/check-merge-markers.py` | PASS | `check-markers.log` |
| `python scripts/check-doc-links.py` | PASS | `check-links.log` |

### Acceptance disposition and re-admission boundary

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account required; independent branches progress; restart/replay/race; revoked/forwarded links fail safely | **UNVERIFIED / BLOCKED.** Production observation and strict preflight refusal above show no external-human target to exercise. No real-PG/provider positive lifecycle or invitation negatives executed. |
| AC2: cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED.** No external gateway/UI/settlement target. Passing internal HITL negatives and synthetic preflight tests are not external security certification. |
| AC3: preserve internal HITL regression | **VERIFIED for the executed internal regressions:** durable-run, member HITL, #2405 durable-admission pin and fail-closed verdict tests passed as above. Skips/xfails are excluded from positive evidence. No execution/auth implementation changed. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally tested SHA published above; **UNVERIFIED** for hosted CI/UAT, deployed email and Entra/Google provider certification. Local logs are not hosted checks or UAT. |
| Definition of done: merged production path, AC-by-AC positive/negative tests at candidate SHA, canonical authority, no M1 expansion | **BLOCKED.** No external production lifecycle available to certify. No scheduler, Run/Goal store, event, approval or authorization authority added by this documentation handoff. |

Read accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e and
120326-b51e in full. They preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`,
one serialized answer/timeout/cancel owner, exact-effect approval evidence and
presentation-only UI composition. ADR-059 was also inspected: its actual file is
`ADR-059-oauth2-user-authentication.md` and its front matter is **Proposed**,
not Accepted; it is context, not authority overriding the accepted records.
The inferred filename `ADR-059-federated-authentication.md` was not found and
was skipped before locating the actual file.

**Next:** re-admit A10 only once the A1–A9 production composition is available
at a resolved candidate, then execute the complete positive/adversarial matrix
through real PostgreSQL and both provider environments (or documented live
certification), and attach exact-head CI/UAT evidence. Do not dispatch another
unchanged-head retry expecting a different certification result. No database or
provider run was fabricated to cover missing wiring.

Progress: checked 1 issue; certification done 0; skipped 0 issues; one diagnostic
assertion failure classified, no unresolved validation errors; next action is
upstream prerequisite composition, not a broader A10 implementation.

---

## Historical repair round (preserved)

## Frozen scope and salvage

- Only issue #2724; starting HEAD `291a16f81d8ad7c26214afd93222e10c795b4181`,
  develop base `e074944abdf61d1b35f9e06e6a7af175a481f63f`.
- Initial worktree was clean. Preserved the existing implementation, inventory,
  workflow wiring and historical evidence. No remote mutations or upstream feature
  implementation. This is the explicitly assigned writer lane, not a verifier lane.
- Prior result `/home/dev/maistro/jobs/aae47bb721034bcfb09b8b6122b6980c/result.json`
  reported missing production composition, not a merge conflict. Repeated no-artifact
  attempts cannot fix that by restarting; this round instead makes a small,
  independently testable repair to the existing certification tool.
- The supplied job directory contains no `check-*.log` files. Driver verification
  claims were not assumed true; validation below was executed locally.

## Actual defects and repair

The baseline suite passed 78 tests, but the real report incorrectly counted three
prerequisites as landed. Source inspection disproved the citations:

- A1: `packages/maistro-core/src/maistro/adoption/types.py:3` describes optional
  **post-settlement** adoption, not a canonical waiting-NodeRun interaction contract.
- A2: `packages/hive-conductor/backend/routes/composition.py:26` describes refusing
  non-members, not Entra/Google non-member identity verification.
- A4: `packages/hive-conductor/backend/routes/auth.py:185` is a registration
  invitation field; `middleware/security_headers.py:108` discusses that same
  registration token. Neither is an external-interaction invitation lifecycle.

The repair excludes optional adoption as implementation evidence and requires each
source citation itself to reference the interaction contract. A contract somewhere
else no longer promotes unrelated membership/registration vocabulary. Recorded
execution strings also cannot override missing prerequisites; a certified report
must be admissible. Evidence strings remain visible for inspection.

All seven added regression cases **failed before** the implementation repair
(`/tmp/2724-regression-before.log`), including an empty tree incorrectly reported
`CERTIFIED` after supplying evidence for every criterion. All pass after repair;
the existing fabricated-product positive tests still pass.

## Validation executed on the repaired tree

Every Python command below used `uv run`; long-running commands had 1000–1800s
execution timeouts. Logs are local `/tmp/2724-*.log` artifacts, not hosted CI/UAT.

| Command (after `uv run`) | Result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed |
| `pytest tests/test_ci_quality_split.py -x -q` | 96 passed |
| `ruff check .` | PASS |
| `ruff format --check .` | PASS |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7434 collected, no duplicate evidence |
| `python scripts/check-reachability.py` | PASS; reports 75 existing unreachable modules of 1579 |
| `coverage run --branch --source=scripts -m pytest tests/test_external_interaction_certification.py -q` | 85 passed |
| `coverage xml -o /tmp/2724-coverage.xml` then `python scripts/check-diff-coverage.py /tmp/2724-coverage.xml --base e074944abdf61d1b35f9e06e6a7af175a481f63f` | PASS, both measured scripts meet 90% lines / 80% branch floors |
| `python scripts/check-external-interaction-certification.py --json` | report exits 0; **BLOCKED, 0/9 landed** |
| Same script, `--require-admissible` | expected exit 1 |
| Same script, `--gate` | expected exit 1 |

Both product OpenAPI compositions resolved without import limitations. The real
preflight inspected 1548 non-test source files and 640 route strings, finding no
external interaction gateway or settlement route. It is not a real-PG or provider
certification run. Skipped tests are not counted as acceptance evidence.

## Acceptance disposition

| Criterion | Evidence / limitation |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED**: no shipped external gateway, invitation delivery, non-member verification or settlement composition to exercise. |
| AC2: cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious input, cancellation | **UNVERIFIED / BLOCKED** for external interactions for the same missing production target. Internal HITL negatives do not certify it. |
| AC3: preserve internal HITL | Existing durable-run, member HITL, durable-admission and fail-closed verdict regressions passed as above. No product execution/auth code changed. This is internal regression evidence only, not external real-PG certification. |
| AC4: exact SHA and CI/UAT evidence | Starting SHA recorded above; local commands executed on its repaired tree. **UNVERIFIED** for hosted CI/UAT and deployed/provider evidence; no such evidence supplied. The committed candidate SHA must accompany the final handoff report. |
| Definition of done: merged production path, positive/negative tests, canonical authority | **BLOCKED**: prerequisite production wiring absent. Certification tooling is read-only and introduces no execution, approval, event, identity or authorization authority. |

## ADR reconciliation and residual risks

Read accepted ADRs 081426-1f7c (runtime mechanics), 082826-d9f5 (canonical Run store),
090726-9a4e (crypto-bound approvals), and 083026-6c72 (deadline/cancel settlement)
in full, plus the epic #2703 slice plan. This repair does not implement A1–A9 or
compete with `Goal -> Graph -> Run -> NodeRun -> Attempt`. An inferred filename for
ADR-120326-b51e was not found; skipped. No composition change is made here.

The historical evidence JSON's free-text claims that A1/A2/A4 landed were based
on the false positives above and are **superseded by this executed report**, not
acceptance evidence. It retains `exit_ready: false` / empty claims and was not
edited under the no-ledger-edits restriction. Its prose needs reconciliation by
its owner before any future closure claim. A passing report-mode/CI invocation
means only that no closure is claimed, never that certification passed.

Source/route markers remain a heuristic preflight, not proof of provider identity,
transactional settlement, policy binding or executed test semantics. No live
email, Entra/Google, real-PG external lifecycle or hosted UAT was certified. Re-admit
A10 only after the actual prerequisite production composition is available.

Progress: checked 1 issue; certification done 0; skipped 0 issues; unexpected
validation errors 0. Focused gate repair completed with seven regression cases;
next action is upstream prerequisite wiring, then real-PG/provider certification.
