# EPIC M2 / milestone tracker (#6) decomposition — slice plan

Epic: [#6](https://github.com/Agent-StrongHold/Project-mAIstro/issues/6) —
"[MILESTONE M2] Security cage, durability, and unattended isolation"
(milestone M2, priority P0, `type:milestone`, parent program #453).

Authoritative hierarchy in the frozen dispatch snapshot (per #6/#448): initiative
[#448](https://github.com/Agent-StrongHold/Project-mAIstro/issues/448) owns
epics [#17](https://github.com/Agent-StrongHold/Project-mAIstro/issues/17)
(operative security controls) and
[#18](https://github.com/Agent-StrongHold/Project-mAIstro/issues/18)
(real unattended isolation and sandbox conformance) plus the direct
enterprise-closeout children listed on #448. Historical BEFORE ENTERPRISE
ranges from #412 are provenance only.

Synced to `origin/develop` at `444e6f4a5dc6e94fee3095136c83c10986183eaa`
(branch `auto-6-6-decomposition`; starting head
`96460ac0e1782b8507980174b441c5e9d42d4457`, merge commit `fa978309ed`
resolving the `ATTEMPT-RETRO.md` add/add conflict). Develop advanced from
the prior merge-base `7f7c9a4f6b` with other decomposition lanes' planning
docs and `ATTEMPT-RETRO.md` only (zero product-code changes); this branch's
net diff vs `origin/develop` remains exactly the two planning docs plus the
attempt retrospective, with no product code change. This continues the plan
committed in `1aef12fab5`, `04d0bb5f61`, and `96460ac0e1`; the prior round
aborted on a provider 429 rate-limit error, not a proven product regression.
Evidence is the supplied `dispatch-context.json` (capture completed
`2026-12-11T14:44:47.330813+00:00`) plus local source/tests. No live GitHub
enumeration is needed or claimed. Issue state and historical body
allegations are not proof of current production behavior.

The six slices below are work packages over existing issue owners, **not six
new competing epics**. Reuse landed fixes; implement only reproducible gaps.
They decompose #6's exit conditions, without implementing or closing the epic,
re-parenting issues, or creating execution/security authorities.

## State at the decomposition base (evidence, not assumptions)

Open tracker records in the supplied snapshot: #6, #448, #17, #18, #75,
#76 and #80. #552 is open but M5-owned, not an M2 child. Closed records
(non-exhaustive): #67/#71/#72/#77/#78/#81/#154/#270/#289/#291/#310/#316/#320/
#321/#322/#325/#362/#363/#364/#367/#369/#370/#371/#372/#373/#374/#375/#378/
#379/#491/#492/#811/#847/#862/#1175/#1197/#1201/#2465.

Individual records for #79/#848/#1182/#1198/#1202/#1204/#376/#377 and
#17's newly named #2469/#2470 are absent from this snapshot: **UNVERIFIED**,
not presumed open or closed. Treat their parent-body requirements as coverage
obligations pending the Slice 1 ledger, not instructions to repeat old fixes.

Reachable code facts (head):

- `maistro.sandbox.wiring.build_selector()` registers `KataSandboxBackend` for
  the `vm` tier and `BubblewrapSandboxBackend` for `bubblewrap`, probes host
  capabilities, and refuses when no real backend is evidenced; a fake is
  opt-in only. `docs/security/SANDBOX-SUPPORT-MATRIX.md` documents Kata as the
  shipped Tier-1 profile and states standard policies refuse on bubblewrap-only
  hosts.
- `WorkloadPolicy` (`policy.py`) defines `UNTRUSTED_CODE`/`BENCHMARK_EVAL`
  (min `vm`), `TRUSTED_TOOL`/`BROWSER_AUTOMATION` (min `container`,
  `untrusted=False`), and `BUILDER_AGENT` (min `vm`, autonomous) with
  `effective_min_tier` honoring execution-mode floors; default egress is
  deny-all (`DENY_ALL`).
- Warden (`security/warden/detector.py`) and Sentinel
  (`security/sentinel/policy.py`, `pii_filter.py`) modules exist; a single
  SSRF guard exists at `security/ssrf.py` (per its header, consolidated from
  the former `tools/net_guard` / marketplace duplicate; #154).
- Historical #76/#18 allegations are partly superseded by current source:
  `packages/maistro-core/src/maistro/tools/sandbox/canonical.py:112` selects
  through canonical wiring; `tests/sandbox/test_single_authority.py` under
  that package scans `packages/*/src` for constructor/import/CLI bypasses.
  That census does not cover Hive's `backend/` tree or dynamic imports and
  subprocess module targets; extend reachability evidence, not authority.
- `packages/maistro-core/src/maistro/sandbox/selector.py:124` (inside
  `build_config` at `:105`) preserves requested `max_processes`;
  `protocol.py:115-122` (`__post_init__`) rejects `network=True` and caps
  captured output. Do not reimplement historical omissions. #76's October
  clarification still requires end-to-end non-default budgets, runtime
  dependency closure, and non-skipped cleanup/retirement parity.
- `packages/maistro-core/src/maistro/security/sentinel/integrity.py` provides
  Ed25519 envelopes and pinned verification. Existing integrity, SSRF,
  argument-limit, durable-quota and floor tests passed locally (see below);
  this is not evidence that every HTTP/background composition uses them.
- Parent bodies lag individual records (#2465/#77/#811/#847/#862/#1197/
  #1201/#375/#378 are closed). #17 additionally names #2469 optimizer scope
  and #2470 billed eval-judge authorization; include both in Slice 4's audit.
- #75 still requires admission/application/deployment composition and #860
  RC load evidence; its deployment leaf #862 is already closed.

## Governing decisions and reconciliation

- [ADR-093](../adr/ADR-093-sandbox-isolation-model.md) is Accepted: no bare
  subprocess or shared Docker-socket fallback; preserve mode floors and prove
  hardware-VM conformance. Kata is the shipped Tier-1 profile, not a promise
  that gVisor is implemented. Closed network/helper leaves do not waive it.
- [ADR-073](../adr/ADR-073-warden-sentinel.md)'s Accepted October amendment
  permits detached Ed25519 decision envelopes instead of inventing a VC/DID
  authority. Production verification must pin independent public keys; embedded
  self-verification alone is insufficient. Keep the existing durable Event log.
- [ADR-072726-0d6b](../adr/ADR-072726-0d6b-sentinel-permission-table-fail-closed.md)
  requires shared deny-on-miss and decision-time capability revocation; no
  per-strategy permissive fallback or parallel permission table authority.
- [ExecutionRuntime](../adr/ADR-081426-1f7c-execution-runtime-contract.md) and
  [lease fencing](../adr/ADR-081626-f383-execution-lease-fencing.md) keep the
  spine **Goal → Graph → Run → NodeRun → Attempt**. Runtime owns mechanics;
  the canonical Run store owns lease/fence identity and mutations.
- [Storage ADR](../adr/ADR-082226-5104-storage-architecture-postgres-durable-ladybug-working-memory.md)
  makes PostgreSQL the durable authority. SQLite replay requirements are
  compatibility/migration obligations, not a competing canonical datastore.
  Configured durable-store failure must not silently fall back to memory.
- #6 cites ADR-059, but its front matter is **Proposed**, not governing
  authority. Entra acceptance below comes from #6/#491's product contract;
  it cannot authorize a new login/session/permission path.

## #6 exit-condition coverage (future closeout evidence, not completion claims)

| Exit condition | Owner slice | Required evidence |
|---|---|---|
| Warden/Sentinel on real effect paths | 4 | Agent, strategy, API and delayed-effect denial/revocation tests |
| SSRF and tool-argument guards | 4 | Shared outbound guard and parsed argument-limit regressions |
| Tamper-protected Sentinel decisions | 4 | Pinned signature, forged-key, rotation/restart, durable audit/Event tests |
| Security-critical durability | 5 | Production PostgreSQL wiring, outage/crash/replay and scope tests |
| Real supported isolation/escape conformance | 2 → 3 | Actual selected Kata profile; non-skipped workload/escape/lifecycle results |
| Network/credential defaults fail closed | 3 | Actual Builder/selected backend denies network and ambient seeds |
| Attempt fencing survives sandbox | 3 | Store-owned stale/missing/forged fence rejects publication |
| Optional Entra identity (#491) | 6 | Verified callback → durable canonical user/session; invalid token/replay denies |
| Direct enterprise-closeout children | 6 | Current-head gates and explicit owner-backed dispositions |
| Unambiguous M2 hierarchy | 1 | Every captured child accounted for; missing records explicitly unresolved |

No exit condition can be discharged by a green static census, a closed checkbox,
a skipped hardware test or a new documentation assertion alone.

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

Re-prove the existing canonical production sandbox authority and fix only
confirmed cutover gaps (#76).

Scope:

- Audit Workspace/Agent/Builders/RSI/Turing code-exec consumers against the
  existing `SandboxProtocol`/`build_selector` authority, including Hive backend,
  dynamic imports and subprocess `-m` targets. Route only demonstrated bypasses
  through it (or retire their product authority); preserve canonical import
  order and fence-error identity tests, not just static import counts.
- Ensure the supported production standard-policy tier is actually selectable
  by the canonical selector (`build_selector` registers a backend satisfying
  the required tier for the supported profile) and that unsupported hosts fail
  closed with actionable diagnostics (preserve ADR-093 refusal semantics).
- Preserve the existing rejection of `SandboxConfig.network=True`; remove
  compatibility inputs only if callers permit it. Egress/policy grants remain
  the single authority; a rejected legacy knob already satisfies #76.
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
- Legacy `network=True` is mechanically rejected (or the field retired);
  no misleading effective second knob exists. Egress comes only from policy.
- Non-default memory/time/process budgets traverse caller → probe → selector
  → config → backend consistently, including `max_processes`; requests are
  preserved, policy-normalized or explicitly rejected, never silently reset.
- Runtime dependency census covers eager string imports and `-m` targets;
  retained import-order/fence-error identity tests pass.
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
- Reuse capture/path/credential/helper protections already landed; add fixes
  only where real consumer/backend regression tests expose a remaining gap.
- Execute conformance/escape tests on the selected Kata profile (#80), not a
  separately hardened fixture. Include actual Builder seed/sync behavior and
  server SIGTERM stop/restart/orphan cleanup; map retired-test guarantees to
  executed replacements. Re-verify #81 installer/deployment preflight.

Acceptance criteria:

- Unattended candidate cannot reach network without an explicit grant; no
  ambient host credentials present in the candidate environment (tests).
- Attempt/Run correlation and fencing survive the sandbox boundary; forged/
  missing fence is rejected.
- Oversized stdout/stderr is bounded; writable mounts/host paths cannot be
  escaped via symlink races (regression tests).
- `run_tests` cannot load arbitrary pytest plugins / user-controlled entry
  points from the candidate.
- The same production backend passes filesystem/process/namespace/device/
  host-socket/privilege/resource escape cases. Builder seeds exclude `.env`,
  `.git` and unrelated host secrets; privileged guest execution needs an
  explicit containment justification, not an implicit root exception.
- Timeout, cancellation, output overflow, repeated destroy and graceful server
  SIGTERM/restart leave no guest or host orphans. Record exact revision,
  deployment requirements and passed/failed/skipped results in a designated
  hardware-capable CI lane; skips do not prove containment or cleanup.
- Preflight fails actionably when isolation requirements are unmet.

Depends on: Slice 2 (canonical backend authority).

### Slice 4 — `operative-security-real-paths` (P1)

Close remaining M2-A real-path security enforcement gaps (#17 open leaves).

Scope:

- Re-verify #2465's closed safe-projection fix against nested DAG/Design
  responses, SSE/websocket and related public projections. Preserve canonical
  internal failure evidence; change only audience-appropriate disclosure.
- Re-prove decision integrity (#69): durable signed envelopes, independently
  pinned verification, key rotation/restart and canonical `policy.decision`
  emission per amended ADR-073. Do not add a VC or Event authority.
- Verify/complete one Agent-level scan/redaction pipeline for user input,
  untrusted tool/external results, and final assistant output on real paths
  (#1202 as named in #448), with Warden/Sentinel/trust-boundary enforcement on
  every applicable real product/effect path (closes #17 gate A).
- Re-verify #847's closed tool-envelope work and the imported/Pi trust boundary
  (#848 state unverified), including strategy-selected BuildersLearning shell/
  GitHub effects. Fix demonstrated gaps only; model-controlled selection or
  self-declared trust must never widen host-owned Invocation authority.
- Confirm SSRF/tool-argument protections remain the single reused
  implementation on all outbound/governed network and tool-arg surfaces;
  add regression coverage only for newly found real-path gaps.
- Account for #17's #2469 optimizer owning-Workspace/Project/DAG authorization
  and #2470 billed eval-judge mutation authorization through existing governed
  Invocation/M1 #1088 egress, without another authorization path.

Acceptance criteria:

- Public HTTP/stream projections cannot leak seeded nested secret/error text
  (#2465); internal Run/NodeRun/Attempt/Event evidence, canonical status/IDs
  and retryable admission 429/Retry-After remain truthful (endpoint tests).
- Every decision-bearing signed field resists mutation; replacing both row
  key and signature fails pinned verification. Rotation/restart preserve
  verifiability, old unsigned records stay labeled unsigned, private keys
  never enter persistence, and decisions use the existing durable Event log.
- Real Agent ingress/effect/egress paths enforce Warden/Sentinel policy; no
  unscanned tool-result/assistant-output bypass on supported paths (tests).
- No model-controlled path can escalate tool allowlist or trust tier beyond
  governed policy; BuildersLearning/imported-Pi trust cases covered.
- Outbound HTTP/tool-arg guards are centralized and fail closed on the
  audited real paths, including absent dependencies and runtime revoke.
- Foreign optimizer ownership and visibility-only eval-judge credentials deny
  before side effects/billing; authorized calls retain canonical Invocation
  evidence (two-principal/two-Workspace endpoint tests).

Depends on: Slice 1; independent of Slice 3 except shared security review.

### Slice 5 — `durability-scope-and-floors` (P1)

Close durability/scope/floor exit conditions that remain open in M2-A/M2
closeout.

Scope:

- Verify #72/#448 production security-state composition uses PostgreSQL by
  default; configured durable failures cannot fall back to memory. Inventory
  audit/strikes/lockout/usage and other contract-critical state across restart.
- Re-prove usage/quota snapshot replay-idempotency (#1204) so restore cannot
  double-count. Retained SQLite compatibility must preserve the same semantics
  without promoting SQLite to a second canonical store.
- Enforce config-driven minimum resource/security floors end to end (#75):
  deployment CPU/memory/PID ceilings (#862) and canonical per-principal/
  per-Workspace DAG Run admission concurrency + fair backpressure (#1182);
  effective floors observable in health/config diagnostics.
- Re-verify closed #1201 schedule CRUD/fire actor provenance/scope and #1175
  referentially-complete Run retention; fix only demonstrated M2-owned gaps.
  Keep #1175 under #325, and defer M5-only consumers (#552) without re-parenting.
- Confirm retention dispositions for durable security/audit/history tables in
  scope for M2 (#325 closed evidence re-verified; any remaining table named by
  #448 handled or explicitly deferred with owner).

Acceptance criteria:

- Security-critical state survives real PostgreSQL restart/recomposition;
  unavailable durable dependencies fail closed, not into empty memory stores.
- Quota/usage restore is idempotent under overlap/crash-retry (tests prove no
  double-count); PostgreSQL production and retained compatibility paths keep
  equivalent scope/accounting semantics. Backend skips are recorded as gaps.
- Supported deployment profiles enforce CPU/memory/PID limits; canonical Run
  admission enforces bounded per-principal/per-Workspace concurrency and
  refuses/backpressures fairly (tests).
- Schedule CRUD/fire and Run-store reads/writes enforce authenticated scope
  and carry actor/delegated provenance; global/admin operations require
  explicit canonical authorization rather than omitted scope predicates.
- Run retention deletion is scope-safe and referentially complete for the
  declared M2 boundary, or remaining gaps are explicitly re-owned with
  evidence.

Depends on: Slice 1; Slice 2 informs sandbox resource ceilings but is not a
hard code dependency.

### Slice 6 — `enterprise-closeout-evidence-gates` (P2)

Discharge the direct #448 enterprise-closeout exit conditions with executable
evidence.

Scope:

- Re-verify closed direct enterprise-closeout children (#270/#289/#325/#362/
  #363/#370/#371/#374/#375/#378/#379), and resolve missing #376/#377 records
  through the Slice 1 ledger. Keep #372 handoff, #373 authz UI and #491 Entra
  under #17; they are not direct #448 children. #325's own record says M1
  while #448 lists it directly: record the ownership ambiguity, not a re-parent.
- For direct children the Slice 1 ledger proves incomplete, land only the
  narrow fix + CI gate or record an owner-backed obsolete/reclassified
  disposition. Do not infer open work from stale checkbox ranges.
- Confirm #491 contract is complete for M2 (optional Entra identity reaches
  canonical MAIstro user/session/authorization model; group JIT/mapping stays
  M3 #492).
- Produce the final M2 exit-condition checklist mapping (#6 body) to evidence.

Acceptance criteria:

- Each direct #448 enterprise-closeout child is closed-with-evidence, fixed,
  or explicitly reclassified with owner/rationale; no silent drift.
- Compliance/license/ADR-governance checks cited as evidence run on current
  head (commands/logs referenced).
- Entra's optional configuration reaches the existing user/session model via
  cryptographically verified issuer/audience/signature/expiry plus single-use
  state/PKCE; invalid/replayed identities issue no session, durable subject
  mapping survives restart, and IdP claims do not independently grant authority.
- #6 exit conditions all map to merged evidence or an owner-approved non-M2
  disposition. Missing records and unsupported-path skips remain blockers, not
  inferred completion; include #860 load/RC soak regression evidence.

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

## Validation executed for this decomposition

At the merged tree (`fa978309ed`, synced to `origin/develop` `444e6f4a5d`
with zero product-code changes since merge-base `7f7c9a4f6b`), re-executed
independently by attempt job `c5d0563f92f2470ca0f963ac3ada8ede` (no driver
`check-*.log` existed in the job directory at entry; all checks below were
run locally):

- `uv run ruff check .`: passed. `uv run ruff format --check .`: passed
  (7,934 files already formatted).
- `uv run pytest packages/maistro-core/tests/sandbox
  packages/maistro-core/tests/security/sentinel/test_integrity.py
  packages/maistro-core/tests/security/sentinel/test_argument_limits.py
  packages/maistro-core/tests/security/test_ssrf.py
  packages/maistro-core/tests/quota/test_durable_quota_contract.py
  packages/maistro-core/tests/security/test_resource_policy_declared_floors.py
  -q`: **395 passed, 55 skipped** (102.19s) — reproducing the prior round's
  counts on the synced tree. The sandbox census, adapter units,
  decision-tamper, SSRF and declared-floor checks passed; this is bounded
  supporting evidence, not proof of every real composition.
- `uv run python scripts/check-doc-links.py` (3,980 markdown files, 0 broken
  relative links), `check-adr-index.py`, `check-adr-status-language.py`,
  `check-convergence-matrix.py` (52 subsystems, 1,611 production modules,
  75 unreachable attributed), `check-compliance.py` and
  `check-backlog-consistency.py` (167 backlog items) — all passed.
- Inline planning-contract and citation checks: `epic-6-slices.json` parses
  as a JSON array of 6 unique kebab-slug items with exactly
  `slug`/`title`/`p` keys and `p` ∈ {P0,P1,P2,P3}; every slug has a matching
  `### Slice` heading in this document; all 18 cited source/ADR/doc paths
  exist and exact line citations (`canonical.py:112`, `selector.py:105`/`124`,
  `protocol.py:115-122`) were re-checked against source.
- Issue-state claims re-checked against the fresh capture (`14:44:47Z`):
  open records are #6/#448/#17/#18/#75/#76/#80 (plus M5-owned #552, M4 #22
  and program records #446/#453); #78 is now captured as closed
  (`2026-09-08T04:22:15Z`, M2-B3 ambient credentials) and moved to the
  closed list; every record listed as closed is closed; the individual
  records #79/#848/#1182/#1198/#1202/#1204/#376/#377/#2469/#2470 remain
  absent from the snapshot (UNVERIFIED, pending Slice 1).

Prior-round provenance (job `6ed3efe8605e4355a54ee1b5c51e7979`, tree of
`22fcc8ae57`): `uv sync --locked --extra dev` passed; the same pytest set
passed 395/55. No driver `check-*.log` existed in that job either. Kata
tests skipped: `/dev/kvm exists but is not readable/writable by this
process`; bubblewrap could not build namespaces; PostgreSQL-dependent tests
skipped because `MAISTRO_TEST_PG_DSN` was unset. Therefore live isolation,
production PostgreSQL restart, HTTP/background coverage, Entra and RC soak are
**UNVERIFIED here**, explicitly assigned to future slices rather than claimed
as epic acceptance. No tests were added; no suite-inventory delta is needed.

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
- Slice 1 must resolve only the missing records explicitly listed above and
  owner ambiguity (#325); do not re-enumerate the milestone during this lane.
  Later implementers use a fresh bounded assignment, not an endless live census.
- Sandbox "supported profile" must be named concretely (Kata per support
  matrix) so "real backend" is not satisfied by bubblewrap-only refusal.
