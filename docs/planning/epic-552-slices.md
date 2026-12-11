# Epic #552 — deferred RSI containment and governed re-enable

## Scope and evidence boundary

This is a decomposition, **not implementation, activation approval, or epic closure**.
The seven slices below match [the seed manifest](epic-552-slices.json) in dependency
order. They are verification/repair bundles over existing child work, not requests
to recreate already-landed implementations. Closed issue state is not acceptance
proof; retain correct existing code and repair only demonstrated gaps.

Frozen inputs: issue #552 and its captured child bodies in the dispatch snapshot
completed 2026-12-11T10:30:55Z, repository head
`47fe63e702418cf271e00f80511f27ace619173c`, supplied base
`358e845776ddf85a8a4f6121cc6e39db94fc425f`. No live GitHub query or hierarchy mutation
is part of this change. The supplied job has no `check-*.log` files. Earlier attempt
records report quota/rate-limit failures, not successful verification. All production
acceptance below remains to be proven by the implementing slices.

The captured epic has 20 child issues: #50 remains open; the other 19 are marked
closed. Captured #98/#100 are closed and #804 is open. #101/#103 are referenced
prerequisites but their standalone bodies are not in the supplied snapshot; their
readiness is **UNVERIFIED**, not a reason to invent RSI-local substitutes.

## Architectural constraints and observed starting points

- Preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`. Accepted
  [ExecutionRuntime contract](../adr/ADR-081426-1f7c-execution-runtime-contract.md)
  makes physical execution identity the Attempt ID, not an RSI task/container ID.
- Consume the existing M3 BacklogItem/claim/history/campaign surfaces
  (#98/#100/#101/#103); #804 remains the persistent Workspace Agent/Goal reconciler.
  Claims are not Goal ownership or authorization. Do not add a scheduler, Goal
  store, sandbox selector, event bus, quota ledger, or authorization authority.
- Accepted [ADR-093](../adr/ADR-093-sandbox-isolation-model.md) overrides historical
  #509 Docker-wrapper wording: unattended/unknown execution requires Tier 2
  (gVisor) or better, prefers hardware VM, and refuses Tier 3-only hosts. No host
  Docker socket may enter the candidate sandbox. A container marker is not proof.
- Accepted [shared promotion contract](../adr/ADR-100126-a9c4-one-governed-promotion-contract.md)
  owns decision records; existing sanctioned family transitions own activation.
  Evaluator self-edits need a separate governance path, not candidate self-approval.
  The tournament [ADR-070126-6386](../adr/ADR-070126-6386-rsi-evolve-genome-tournament.md)
  is **Proposed** and does not authorize weaker containment or a new lifecycle.
- `packages/hive-conductor/backend/routes/rsi.py::start_run` calls
  `require_isolation()`. However, `services/rsi_execution_policy.py:269-288` delegates
  availability to the Docker backend; `services/rsi_container_dispatch.py:57-73`
  expressly deploys Tier 3 despite ADR-093. This is an actual reconciliation target,
  not proof that RSI is safely disabled. Existing `test_rsi_container_dispatch.py`
  explicitly says Docker is never contacted: argv tests do not prove containment.
- `packages/maistro-rsi/src/maistro_rsi/canonical_wiring.py:123-242` already wires
  canonical stores and generic backlog adapters, but can create separate SQLite
  stores or ephemeral stores. Verify composition with the application's selected
  authorities, not merely that the types are canonical. Preserve operator smoke
  tooling without presenting it as durable production integration.
- Existing `canonical_provenance.py`, `work_source.py`, `promotion_contract.py`,
  evaluator immunity, gate evidence, and export tests are salvage to extend.
  Fake/in-memory tests are valuable unit evidence, not integrated readiness receipts.

## Dependency order and activation barrier

`1 -> 2 -> 3 -> 4 -> 5 -> 6 -> 7` is the default landing/verification order.
Slices 3–6 may be developed behind the disabled boundary once slice 1 lands, but
must consume earlier contracts before acceptance. Slice 3 additionally waits on
verified M1 execution/effect/event and M3 work-source contracts; slice 5 waits on
the shared M4 promotion substrate. Slice 7 waits on **all** earlier slices plus
supported M2 isolation/security and generic campaign controls. An unresolved
substrate prerequisite blocks re-enable; it must not trigger a product-private fix.
P0 here is containment urgency, not promotion of M5 ahead of M1–M4.

## 1. `rsi-activation-contract` — P0

**Depends on:** none within this plan. **Child coverage:** #347; epic hierarchy
and disabled-until-contained requirements.

**Scope:** enumerate shipped HTTP, CLI/operator, scheduled/background, review,
merge, export, and reporting entry paths. Pin which are disabled versus explicitly
operator-invoked. Reconcile normative RSI guidance with accepted ADRs and record
backend/topology, cancellation, restart and report-trust decisions before re-enable.
Prepare a child-to-M5 parent reconciliation list for the owner/supervisor; do not
move reusable M3/M4 primitives or mutate GitHub in this lane.

**Acceptance:**
- A supported-profile HTTP attempt cannot start RSI merely because Docker/image
  probes succeed; missing activation prerequisites cause an observable refusal
  before execution. Exercise alternate entry paths so the gate cannot be bypassed.
- Missing, stale, unavailable, malformed or candidate-mismatched quarantine
  evidence is a refusal in specs, code and generated guidance. Semantic conformance
  tests fail when absent-as-pass behavior is deliberately substituted.
- Every one of the 20 captured children has a slice and an owner-reviewable parent
  disposition under #552/M5; no earlier-milestone parent is retained just by history.

**Evidence to extend:** `packages/maistro-rsi/tests/test_non_production_reachability.py`,
`test_spec_conformance.py`, and Conductor `test_rsi_execution_containment.py`.
Static import pins alone cannot prove the first criterion.

## 2. `rsi-canonical-containment` — P0

**Depends on:** 1; canonical #18/#76 supported sandbox and ADR-093 mode-floor proof.
**Child coverage:** #305, #308, #309, #509.

**Scope:** adapt whole-loop execution to the selected canonical `SandboxProtocol`
backend; contain edits, git hooks, tests/plugins, coverage, fitness, and all other
candidate-controlled execution. Retire/constrain private selectors rather than
adding a Conductor-owned sandbox. Retain server-held repo/profile/output policy.
Harden runner build inputs, credential handling, and model-identifier transport.

**Acceptance:**
- Exercise the real HTTP entry path against an actual supported Tier 2+ backend.
  Candidate test/plugin/hook canaries cannot execute in the Conductor process or
  write the real checkout; Tier 3-only, unavailable and unattested cases refuse.
- Reject shell metacharacters, path/symlink escapes, arbitrary commands/output
  directories, and model identifiers containing quotes, substitutions, newlines,
  option injection, Unicode separators or oversized lists before credentials mount.
- Cancellation/deadline kills physical work and descendants; non-zero/lost backend
  becomes failed, and service restart reconciles the same canonical execution.
  Reports are bounded, untrusted inputs validated before trusted re-entry.
- A build containing canary `.env`/host secrets proves absence from filesystem,
  exported layers, history and SBOM; candidate code has no ambient provider key,
  host Docker socket or unrestricted network access. Required analyzer parity is
  checked with slice 6. Document ephemeral least-privilege gateway access.

**Evidence to extend:** `test_no_host_shell_execution.py`, `test_ambient_credentials.py`,
`test_model_identifiers.py`, `test_run_rsi_isolated_wrapper.py`, and Conductor
`test_rsi_container_dispatch.py`. Mocked argv assertions must be supplemented by
real-backend receipts; do not label a Docker-only run as ADR-093 conformance.

## 3. `rsi-canonical-work-consumer` — P1

**Depends on:** 1–2; verified #41/#42, canonical Invocation/Event seams and
#98/#100/#101/#103. Consume #804 ownership semantics without implementing its loop.
**Child coverage:** #50.

**Scope:** integrate existing RSI adapters into the selected production composition
for HTTP, local-loop and autorun entry paths. Generic work sources normalize
scenario gaps, authorized backlog work, regressions, security findings and operator
requests. Campaign/stop/budget authority stays generic; RSI only consumes it.

**Acceptance:**
- On a supported durable profile, each campaign/cycle is inspectable as canonical
  Run/NodeRun/Attempt work with governed Invocations, canonical Events, exact work
  item ID, Workspace/Project, actor, scope/budget, acceptance evidence and applicable
  Goal ID/revision. No parallel database becomes an execution or backlog authority.
- Duplicate delivery/restart admits no duplicate physical work; lease loss fences
  launch/completion. Wrong-Workspace, unauthorized, stale and ineligible claims
  refuse. A claim neither grants permission nor changes Goal ownership.
- Interim BACKLOG.md consumption uses the public adapter; honor the actual #102
  cutover state without switching authority. Discovered prerequisites are PROPOSED
  generic work, not silent scope expansion. RSI never starts a second #804 reconciler.

**Evidence to extend:** `test_canonical_provenance.py`, `test_canonical_wiring.py`,
`test_canonical_convergence_wiring.py`, `test_work_source.py`; add production-composed
restart/fencing checks instead of relying only on the in-memory driver fixtures.

## 4. `rsi-trusted-evaluation` — P1

**Depends on:** 2–3. **Child coverage:** #108, #109, #306, #307, #392.

**Scope:** retain and prove trusted/base-pinned evaluator, scenario and test
inventories, immutable objective/evaluator versions, typed regression availability,
and exact-base fail-first evidence through the contained production scoring path.

**Acceptance:**
- Correctness/security failures veto promotion regardless of weighted scenario
  gains; critical scenarios carry higher weights and objective versions are immutable.
- A candidate editing its own scorer/tests/config/ratchet, including rename, symlink
  or generated-hook variants, is rejected before its changed oracle can produce
  evidence. Record evaluator digest and stable test/criterion identities, not just counts.
- Test deletion, rename, skip, exclusion, collection failure and deselection cannot
  shrink coverage without separately authorized replacement evidence.
- Judge timeout, context overflow, malformed reply and provider failure record
  unavailable/error separately from score and never pass. Bounded retry cannot
  turn exhaustion into acceptance.
- Behavior improvements prove an intended test failure on the exact unmodified
  base and pass on the candidate, with test IDs/output digests and both SHAs.
  Already-passing, unrelated and fabricated failures refuse; non-behavioral changes
  use an explicit alternative evidence policy.

**Evidence to extend:** `test_evaluator_immunity.py`, `test_test_inventory.py`,
`test_regression_judge.py`, `test_fail_first.py`, `test_candidate_fitness_scenarios.py`.
Run an adversarial self-scoring candidate through the actual contained loop.

## 5. `rsi-governed-promotion` — P1

**Depends on:** 3–4 and the shared M4 candidate/evaluation/promotion contract.
**Child coverage:** #302, #303, #342.

**Scope:** connect every baseline mutation, PR/artifact publication and executable
activation to one quarantine boundary and shared governance records. Retain existing
review machinery as input to the shared contract, never as post-merge permission.

**Acceptance:**
- Exercise local-loop direct fast-forward, checkpoint review, merge and rollback
  callers: no `accepted=True` route mutates baseline before current quarantine and
  required approval. Denial/outage/malformed evidence leaves baseline unchanged.
- Sensitive approval is cryptographically bound to exact candidate/diff, scope,
  approver, policy and expiry; model booleans cannot grant approval. Protected
  classifier/evaluator edits require separate governance, never self-authorization.
- Reachable execution/promotion dependencies are protected, including moved/aliased
  modules and generated wrappers; an uncovered addition fails the surface gate.
- Shared CODE promotion records cite real evaluation Runs, evaluator versions,
  base/head hashes, independent authority and rollback metadata. Stale/no-op or
  self-approved candidates refuse. Crash/replay/audit failure cannot leave an
  unapproved mutation; rejection and reversal have immutable correlated evidence.

**Evidence to extend:** `test_promotion_gate.py`, `test_rsi_promotion_contract.py`,
`test_promotion_path_split.py`, `test_sensitive_paths.py`, and
`formal/models/test_rsi_audit_trail_conformance.py`. A model test is not proof until
the audited transition is exercised by a production caller.

## 6. `rsi-evidence-backed-export` — P1

**Depends on:** 4–5. **Child coverage:** #304, #356, #820.

**Scope:** connect gate execution, durable notes/manifest, export validation and
all PR/promotion summary renderers. Keep one protected-path policy from workspace
through export and merge; target branch is server/workflow policy.

**Acceptance:**
- Remove a required tool (including Bandit) in the actual runner: promotion and PR
  creation block. Required/optional and passed/failed/skipped/unavailable/not-run
  states are explicit; absence is never omitted into success. Runner pins every
  required analyzer and CI checks declaration parity.
- Each reported executed gate binds command/tool version, candidate SHA, exit
  status and output digest. Trace evidence through harvest, selfbranch and every
  review/summary renderer; missing/tampered/stale evidence cannot render a pass.
- Autonomous harvest targets the canonical development tier, not `main`; release
  targeting requires separate authorization. Validate complete diff plus immutable
  base/head/quarantine/approval metadata before PR creation, including symlink
  escape, rename, binary, submodule and protected-deletion adversarial patches.

**Evidence to extend:** `test_gate_evidence.py`, `test_harvest.py`,
`test_selfbranch.py`, `test_export_policy.py`, `test_promotion_export_paths.py`.
Missing-tool integration must prove both refusal and truthful text, not text alone.

## 7. `rsi-governed-reenable` — P2

**Depends on:** 1–6, verified M2 security, M3 campaign controls and M4 governance;
owner-reviewed activation decision. **Child coverage:** #111, #114, #359; final
integrated epic exit proof and hierarchy reconciliation.

**Scope:** prove bounded optional RSI behavior and truthful inspection before
any explicit re-enable. Consume generic campaign controls and canonical gateway
Invocation accounting; lineage/intervention data is evidence, not a new scheduler.

**Acceptance:**
- A bounded frontier campaign and cheap-router baseline use the same objective
  pool. Every model call is an accounted Invocation; scope/spend/quota/time/stop
  limits mechanically halt work, including after restart or lease loss. Record
  verified progress, attempts, regressions, cost and intervention rate.
- Configurable N-cycle stalls invoke review of actual lineage/evidence, retain K
  distinct reseed directions and can branch from archived promising candidates.
  Repeated failure parks work through generic backlog policy; intervention cost
  and later gain are inspectable.
- UI keeps last known data, labels stale/unavailable/unauthorized/empty/server-error
  states distinctly, catches errors, backs off with jitter, prevents overlap,
  pauses hidden/offline and aborts on unmount. Test outage, recovery and slow replies.
- End-to-end supported-profile proof links authorized intake, contained execution,
  canonical Runs/Invocations/Events, trusted evaluation, pre-effect review, export,
  audit/rollback and UI using the same IDs, including failure/cancel/restart cases.
  No missing prerequisite is waived by an attestation boolean or mocked success.
- Owner/supervisor reviews the child-parent reconciliation and activation evidence;
  until then RSI stays disabled/non-production-reachable. No generic M3/M4 work
  moves under RSI and no persistent Workspace Agent is replaced.

**Evidence to extend:** `test_intervention.py`, `test_campaign.py`, `test_gateway.py`,
Conductor `frontend/src/pages/RSI.tsx` and `frontend/src/lib/rsi.ts` tests, plus the
integrated scenario above. UI unit tests alone do not certify safe re-enable.

## Handoff validation policy

For each implementation slice, record the tested commit, production composition,
real backend/profile, commands, results and residual blockers. Prove negative
fixtures fail against the regression they name. Add an `inventory-delta:` note in
`docs/testing/inventory-notes/` for every test addition; never edit quality ledgers
or grants to bless new debt. Run package-scoped pytest and applicable CI gates
with CI's exact arguments, alongside repository ruff checks. This planning-only
change adds no tests and therefore has no inventory delta.

Manifest validation checks seven unique kebab-case slugs, exact `slug/title/p`
keys, allowed priorities, Markdown/JSON ordering parity, all 20 child references,
local evidence paths and links. Passing these checks proves the decomposition
contract only; it does not prove the epic's production exit criteria.

### Validation receipts for this planning change

Executed locally against the frozen starting head with the two new planning files:

- `uv sync --locked --extra dev` — passed.
- `uv run ruff check .` — passed (existing invalid-`noqa` warnings).
- `uv run ruff format --check .` — passed; 7,928 files already formatted.
- `uv run python scripts/check-doc-links.py` — passed; 3,973 Markdown files,
  zero broken relative links before the mandatory attempt retrospective was added.
- `uv run python scripts/check-backlog-consistency.py` — passed; 167 items;
  reports the current file as hand-maintained Markdown authority, revision 0.
- `uv run pytest` over these existing files under `packages/maistro-rsi/tests/`,
  with `-x -q`: `test_non_production_reachability.py`,
  `test_canonical_provenance.py`, `test_work_source.py`,
  `test_rsi_promotion_contract.py`, `test_model_identifiers.py`,
  `test_spec_conformance.py` — **114 passed**, one reported warning.
- Inline `uv run python` manifest checks — passed: exact schema, seven unique
  slugs, allowed priorities, Markdown order parity, all 20 child references,
  explicit evidence paths/local links and frozen HEAD.

These are focused checks of existing seams and planning structure. No real-backend
HTTP containment, image-canary build, production restart/fencing, frontend polling,
or live frontier campaign was executed; those production exit criteria remain
**UNVERIFIED** and are explicitly assigned above. No product readiness claim follows
from the 114 passing unit/static tests.
