# EPIC M2 / milestone tracker (#6) decomposition — slice plan

Epic: [#6](https://github.com/Agent-StrongHold/Project-mAIstro/issues/6) —
"[MILESTONE M2] Security cage, durability, and unattended isolation"
(milestone M2, priority P0, `type:milestone`, parent program #453).

Authoritative live hierarchy (per #6/#448): initiative
[#448](https://github.com/Agent-StrongHold/Project-mAIstro/issues/448) owns
epics [#17](https://github.com/Agent-StrongHold/Project-mAIstro/issues/17)
(operative security controls) and
[#18](https://github.com/Agent-StrongHold/Project-mAIstro/issues/18)
(real unattended isolation and sandbox conformance) plus the direct
enterprise-closeout children listed on #448. Historical BEFORE ENTERPRISE
ranges from #412 are provenance only.

This plan was produced at `47fe63e70241` (branch `auto-6-6-decomposition`,
base `dd522528d265`) by reading #6/#448/#17/#18 and the named child issues
available in the dispatch context, plus the reachable code/docs at that head
(`packages/maistro-core/src/maistro/sandbox/{policy,wiring,selector}.py`,
`packages/maistro-core/src/maistro/security/{warden,sentinel,ssrf,trust_boundary}.py`,
`docs/security/SANDBOX-SUPPORT-MATRIX.md`). It decomposes the epic's **exit
conditions** into sequenced, PR-sized slices. It does **not** implement the
epic and does not re-parent issues.

## State at the decomposition base (evidence, not assumptions)

Open / not-closed tracker nodes observed in dispatch context: #6 (open), #448
(open), #17 (open), #18 (open), #75 (open, M2-A10 floors), #76 (open,
reopened), #552 (open, M5 RSI containment — dependency/consumer, not an M2
child). Closed children observed (non-exhaustive, from fetched context):
#67,#71,#72,#81,#154,#270,#289,#291,#310,#316,#320,#321,#322,#325,#362,#363,
#364,#367,#369,#370,#371,#372,#373,#374,#379,#491,#492 (and others named by
#17/#448 bodies).

Reachable code facts (head):

- `maistro.sandbox.wiring.build_selector()` registers `KataSandboxBackend` for
  the `vm` tier and `BubblewrapSandboxBackend` for `bubblewrap`, probes host
  capabilities, and refuses when no real backend is evidenced; a fake is
  opt-in only. `docs/security/SANDBOX-SUPPORT-MATRIX.md` documents Kata as the
  shipped Tier-1 profile and states standard policies refuse on bubblewrap-only
  hosts.
- `SandboxPolicy` (`policy.py`) defines `UNTRUSTED_CODE`/`BENCHMARK_EVAL`
  (min `vm`), `TRUSTED_TOOL`/`BROWSER_AUTOMATION` (min `container`,
  `untrusted=False`), and `BUILDER_AGENT` (min `vm`, autonomous) with
  `effective_min_tier` honoring execution-mode floors; default egress is
  deny-all (`DENY_ALL`).
- Warden (`security/warden/detector.py`) and Sentinel
  (`security/sentinel/policy.py`, `pii_filter.py`) modules exist; a single
  SSRF guard exists at `security/ssrf.py` (per its header, consolidated from
  the former `tools/net_guard` / marketplace duplicate; #154).
- #76 body (reopened) reports remaining cutover defects: standard-policy
  selection/registration mismatch for non-Kata/bubblewrap-only hosts by
  design is intentional refusal, but production code-exec paths still construct
  Docker/microVM/subprocess sandboxes outside ADR-093 selector/policy/fence/
  egress machinery; `SandboxConfig.network` is a dead parallel field;
  bubblewrap capture is unbounded (#1197); writable-host-path / host-side
  symlink races (#1198).
- #17 body still lists open/direct children including #2465 (sanitize nested
  DAG failure results and Design exception responses at public HTTP
  boundaries) and names P0.11-era leaves called out in #448 (#847/#848/
  #1201/#1202/#1204) as current review-driven work.
- #18 body lists #76 reopened and children #77/#78/#79/#80/#81/#811/#1197/
  #1198; #81 is closed per fetched state but remains listed in the epic body
  (hierarchy text drift to reconcile).
- #75 (open) requires config-driven minimum floors across admission,
  application, and deployment: children #321 closed, #862/#1182 named in body
  as the deployment/admission halves.

## Slices (dependency order)

### Slice 1 — `m2-hierarchy-and-closeout-ledger` (P0)

Reconcile the M2 hierarchy/evidence ledger so #6/#448 can be closed on facts.

Scope:

- Produce a verified parent/child map for #448 against live issue state
  (epics #17/#18 + direct enterprise-closeout children + the nested leaves
  named by #6/#17/#18/#75/#76). Mark each as closed-with-evidence, open, or
  obsolete-with-evidence; do not re-parent by assumption.
- Reconcile stale body text (e.g. #18 still listing #81 as open child while
  #81 is closed; #448 checkbox drift for closed #289/#325/#362/#363/#370/
  #371/#374/#379) by filing/recording the evidence links needed for a
  maintainer edit/closeout comment (no GitHub mutation in this lane).
- Map every #6 exit condition to concrete evidence (code path + test/gate/doc)
  or to the named open blocking slice/issue.

Acceptance criteria:

- A single ledger (section in the PR/issue closeout comment, derived from this
  plan) shows every `milestone:M2` / #448 child with state + evidence/owner.
- Every #6 exit condition is either evidenced (file:line/test/gate) or mapped
  to an explicit open blocker; none left implicit.
- No `milestone:M2` issue lacks one unambiguous canonical parent per the
  recorded map (or is explicitly flagged as the orphan to resolve).

Depends on: nothing (read-only reconciliation; gates later slices).

### Slice 2 — `sandbox-one-canonical-authority` (P0)

Make one canonical sandbox authority real for production code execution (#76).

Scope:

- Route Workspace/Agent/Builders/RSI/Turing code-exec paths that currently
  construct Docker/microVM/subprocess sandboxes directly through the
  canonical `SandboxProtocol`/`build_selector` policy authority (or retire
  them from product authority) so #76 "one sandbox authority" holds.
- Ensure the supported production standard-policy tier is actually selectable
  by the canonical selector (`build_selector` registers a backend satisfying
  the required tier for the supported profile) and that unsupported hosts fail
  closed with actionable diagnostics (preserve ADR-093 refusal semantics).
- Remove/retire the dead parallel `SandboxConfig.network` field in favor of
  `egress`/policy grants; keep one network-control contract.
- Preserve the canonical Run → NodeRun → Attempt fence across the boundary
  (handoff to Slice 3 for the full fencing/credential/egress proof, but do
  not add a second authority here).

Acceptance criteria:

- No production code-execution call site bypasses selector/policy/fence/egress
  authority; direct sandbox constructions are adapters behind the protocol or
  deleted from product paths (proven by grep + tests).
- `build_selector` + supported deployment profile satisfy the documented
  standard policy for unattended execution; unsupported profiles refuse
  closed with the documented reason.
- `SandboxConfig.network` has no effect/exists no more; egress is controlled
  only via policy/grant.
- Focused sandbox/wiring tests pass; conformance/escape coverage is Slice 3.

Depends on: Slice 1 (confirms #76/#18 open scope).

### Slice 3 — `sandbox-containment-hardening` (P0)

Close the unattended-isolation containment properties (#77/#78/#79/#80/#811/
#1197/#1198).

Scope:

- Enforce default-deny network egress for unattended candidates on the real
  backend; allow only narrowly scoped, audited grants (#77).
- Remove ambient credentials from unattended candidate environments; preserve
  the explicit credential-boundary contract (#78).
- Carry canonical Attempt fencing across the sandbox boundary and prove it
  (#79).
- Bound sandbox stdout/stderr capture to prevent host-memory exhaustion
  (#1197) and constrain writable host paths / close host-side symlink races
  (#1198).
- Prevent model-chosen pytest/plugin loading through the Builder `run_tests`
  safe-tool path (#811).
- Real conformance + escape tests against the supported backend/profile (#80);
  align installer/deployment preflight with the real backend (#81 evidence
  re-verified or reopened if drifted).

Acceptance criteria:

- Unattended candidate cannot reach network without an explicit grant; no
  ambient host credentials present in the candidate environment (tests).
- Attempt/Run correlation and fencing survive the sandbox boundary; forged/
  missing fence is rejected.
- Oversized stdout/stderr is bounded; writable mounts/host paths cannot be
  escaped via symlink races (regression tests).
- `run_tests` cannot load arbitrary pytest plugins / user-controlled entry
  points from the candidate.
- Supported unattended profile passes conformance/escape suite; preflight
  fails actionably when isolation requirements are unmet.

Depends on: Slice 2 (canonical backend authority).

### Slice 4 — `operative-security-real-paths` (P1)

Close remaining M2-A real-path security enforcement gaps (#17 open leaves).

Scope:

- Sanitize nested DAG failure results and Design exception responses at public
  HTTP boundaries (#2465).
- Verify/complete one Agent-level scan/redaction pipeline for user input,
  untrusted tool/external results, and final assistant output on real paths
  (#1202 as named in #448), with Warden/Sentinel/trust-boundary enforcement on
  every applicable real product/effect path (closes #17 gate A).
- Close the reviewed tool-allowlist/trust-boundary gaps named in #448
  (strategy-selected BuildersLearning shell/GitHub effects, imported/Pi Agent
  self-declared trust tiers) so model-controlled selection cannot widen
  authority (#847/#848 as referenced by #448).
- Confirm SSRF/tool-argument protections remain the single reused
  implementation on all outbound/governed network and tool-arg surfaces;
  add regression coverage only for newly found real-path gaps.

Acceptance criteria:

- Public HTTP error responses cannot leak nested raw exception/result data
  (#2465) (tests).
- Real Agent ingress/effect/egress paths enforce Warden/Sentinel policy; no
  unscanned tool-result/assistant-output bypass on supported paths (tests).
- No model-controlled path can escalate tool allowlist or trust tier beyond
  governed policy; BuildersLearning/imported-Pi trust cases covered.
- Outbound HTTP/tool-arg guards are centralized and fail closed on the
  audited real paths.

Depends on: Slice 1; independent of Slice 3 except shared security review.

### Slice 5 — `durability-scope-and-floors` (P1)

Close durability/scope/floor exit conditions that remain open in M2-A/M2
closeout.

Scope:

- Finish security-critical durable-state parity gaps called out by #72/#448:
  SQLite usage/quota snapshot replay-idempotency (#1204) so restored totals
  cannot double-count; verify supported durable backends preserve
  scope/provenance/accounting semantics.
- Enforce config-driven minimum resource/security floors end to end (#75):
  deployment CPU/memory/PID ceilings (#862) and canonical per-principal/
  per-Workspace DAG Run admission concurrency + fair backpressure (#1182);
  effective floors observable in health/config diagnostics.
- Close remaining durable-store/boundary scope leaves under #364/#448 that
  block M2 exit (e.g. #1201 schedule CRUD/fire actor provenance + scope,
  #1175 referentially-complete Run retention) where they are M2-owned;
  defer M5-only consumers (#552) without re-parenting.
- Confirm retention dispositions for durable security/audit/history tables in
  scope for M2 (#325 closed evidence re-verified; any remaining table named by
  #448 handled or explicitly deferred with owner).

Acceptance criteria:

- Quota/usage restore is idempotent under overlap/crash-retry (tests prove no
  double-count) and supported backends keep equivalent accounting semantics.
- Supported deployment profiles enforce CPU/memory/PID limits; canonical Run
  admission enforces bounded per-principal/per-Workspace concurrency and
  refuses/backpressures fairly (tests).
- Schedule CRUD/fire and Run-store reads/writes enforce authenticated scope
  and carry actor/delegated provenance; no M2-owned global read/write remains.
- Run retention deletion is scope-safe and referentially complete for the
  declared M2 boundary, or remaining gaps are explicitly re-owned with
  evidence.

Depends on: Slice 1; Slice 2 informs sandbox resource ceilings but is not a
hard code dependency.

### Slice 6 — `enterprise-closeout-evidence-gates` (P2)

Discharge the direct #448 enterprise-closeout exit conditions with executable
evidence.

Scope:

- Re-verify closed enterprise-closeout children with current-head executable
  evidence (#289 provider config, #362 compliance claims, #363 license
  inventory, #370/#371 accessibility, #372 handoff, #373 authz UI, #374/#379
  ADR governance, #491 Entra identity) and reopen/record gaps instead of
  carrying stale "closed" assumptions.
- For any #448 direct child still open (per the Slice 1 ledger: e.g. #375-
  #378 or others found open), land the narrow fix + CI gate or mark obsolete
  with evidence.
- Confirm #491 contract is complete for M2 (optional Entra identity reaches
  canonical MAIstro user/session/authorization model; group JIT/mapping stays
  M3 #492).
- Produce the final M2 exit-condition checklist mapping (#6 body) to evidence.

Acceptance criteria:

- Each direct #448 enterprise-closeout child is closed-with-evidence, fixed,
  or explicitly reclassified with owner/rationale; no silent drift.
- Compliance/license/ADR-governance checks cited as evidence run on current
  head (commands/logs referenced).
- #6 exit conditions all map to merged evidence or a documented non-M2 owner;
  #6/#448 closeout is mechanically justifiable.

Depends on: Slices 1–5 (evidence consolidation).

## Dependency graph

- Slice 1 (`m2-hierarchy-and-closeout-ledger`) → gates all others.
- Slice 2 (`sandbox-one-canonical-authority`) → Slice 3
  (`sandbox-containment-hardening`).
- Slice 4 (`operative-security-real-paths`) depends on Slice 1; parallel with
  Slices 2–3.
- Slice 5 (`durability-scope-and-floors`) depends on Slice 1; parallel with
  Slices 2–4 (coordination only for sandbox resource ceilings).
- Slice 6 (`enterprise-closeout-evidence-gates`) depends on Slices 1–5.

## Out of scope / non-goals

- Implementing any product code (this deliverable is planning docs only).
- RSI containment/re-enable work owned by M5 #552 (dependency only).
- Entra group-gated JIT provisioning / group→role mapping (M3 #492).
- Re-opening closed issues without fresh evidence; this plan only records the
  verification obligation.
- GitHub mutations (no issue/PR creation, no comments, no closes).

## Risks / notes

- #76 was previously closed with unmet acceptance (per #76 body) — Slice 2
  must be proven against production code-exec paths, not only selector/fake
  tests.
- #18/#448 body text is partially stale relative to observed issue states;
  Slice 1 must reconcile text drift before closeout claims.
- Several review-named leaves (#847/#848/#862/#1182/#1197/#1198/#1201/#1202/
  #1204/#1175/#2465) are referenced in epic bodies but were not all fetched as
  individual issue records in dispatch context; the implementing slices must
  confirm their live state before coding.
- Sandbox "supported profile" must be named concretely (Kata per support
  matrix) so "real backend" is not satisfied by bubblewrap-only refusal.
