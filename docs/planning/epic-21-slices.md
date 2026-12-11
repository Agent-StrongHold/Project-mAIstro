# Epic #21 — Governed candidate, evaluation, and promotion loop

## Planning boundary and frozen evidence

This is a decomposition, not implementation or epic closeout. Revision 1 was
written against issue #21 and its captured comments/declared children at
2026-12-11T09:15:14Z, inspected at repository HEAD
`47fe63e702418cf271e00f80511f27ace619173c` (commit `85d5e79905`). Revision 2
re-verifies it against the refreshed capture of 2026-12-11T12:44:45Z (same
body, the same seven children and `priority:P2`; 28 comments, all automated
progress/retro postings with no new owner guidance) at the synced head: the
declared develop base `574e7ddd0438eff00c88e96e15c94c1a33e0d0c8` is merged and
product code is identical to `47fe63e702` (`git diff --stat 47fe63e702 HEAD
-- . ':!docs/planning' ':!ATTEMPT-RETRO.md'` is empty). Every anchor below was
re-read at that head rather than carried over. No live GitHub lookup or
mutation is required. No driver `check-*.log` files were supplied in either
job directory.

The seven declared children are #110, #112, #113, #115, #116, #854 and #861.
Their captured closed state is not proof that the epic's reachable behavior
is complete. The captured native sub-issue list is empty; use explicit epic
ownership for this plan, without changing GitHub hierarchy. Related #2501
belongs with optimizer acceptance, not a new execution authority. M7 #792/#796
provide Run evaluation evidence; M4 consumes that evidence, not the in-Run
critic role. RSI #108/#109/#111/#114/#392 remain M5 #552 work.

## Architectural constraints

- All evaluation work uses `Goal -> Graph -> Run -> NodeRun -> Attempt`.
  Candidate, archive and promotion records reference that execution; they are
  not a second scheduler, Goal store, event plane or evaluation lifecycle.
  Preserve Workspace/Project scope under
  [accepted ADR-081226-9944](../adr/ADR-081226-9944-canonical-product-hierarchy-and-ownership.md).
- Effects use `Capability -> Provider -> Binding -> Invocation`, preserving
  authorization, cost and Run lineage. Existing host policy/Approval Capability
  decides authority; candidates and evaluator output cannot grant it.
- [Accepted ADR-100126-a9c4](../adr/ADR-100126-a9c4-one-governed-promotion-contract.md)
  makes `maistro.governance.promotion` the shared **decision contract**, not a
  central activation service. Family stores retain versioning and sanctioned
  audited activation. Adopt that contract in consumers; do not replace stores.
- [Template candidate ADR-082926-65bf](../adr/ADR-082926-65bf-template-versions-hold-a-candidate-before-they-become-active.md)
  is **Proposed**, not Accepted. Its existing candidate/promoting/active behavior
  is implementation context, while the accepted shared contract governs this
  plan. Existing versions and instantiated Runs must stay immutable.
- Host-owned objectives, protected evaluators and historical correctness/security
  gates are non-tradeable. Follow the independent-judge boundary in
  [accepted ADR-083126-5e62](../adr/ADR-083126-5e62-generated-quality-evidence-is-not-the-judge.md).
  Do not choose numerical thresholds or rewrite the quality/grant ledgers in
  these slices. Missing evidence is unavailable, not a perfect score or an
  invented zero-cost observation.

## Current implementation anchors (not completion claims)

- `maistro-core/src/maistro/governance/promotion.py` and
  [SPEC-100126-a9c4](../specs/SPEC-100126-a9c4-canonical-promotion-contract.md)
  already define the shared gate/record. The spec explicitly leaves family
  record adoption as follow-up; a new central promotion engine is unnecessary.
- `maistro-evolve/src/maistro_evolve/archive.py` already provides candidate
  snapshots, optional SQLite persistence, non-champion branching and retention.
  Its Run references must be checked against the actual producing execution,
  rather than treating a non-empty id list as independent evidence.
- `maistro-evolve/src/maistro_evolve/cycle.py` already folds EMA samples,
  reconfirms candidates, integrates retrodiction and credits producers. Preserve
  these mechanisms and test their supported composition, not only helpers.
- `hive-conductor/backend/routes/optimizer.py::trigger_optimizer` already orders
  propose, evaluate, approve and promote. The captured #2501 pre-apply defect
  is therefore historical, not a reason to reimplement the route. Acceptance
  must verify current route/store behavior, including manual decisions.

- `hive-conductor/backend/services/optimizer_candidates.py:660` explicitly
  constructs a process-local `PromotionLedger`; durable audit entries alone do
  not demonstrate restart-safe shared-contract reads or atomic record adoption.
- `hive-conductor/backend/tests/test_optimizer_promotion_gate.py:20` explicitly
  fakes executor/evaluator seams, and its fixture installs an in-memory template
  store. Those tests are useful plumbing checks, not PostgreSQL/provider proof.
- `maistro-evolve/src/maistro_evolve/population.py:440` makes retention optional
  when no archive is supplied. Production composition must demonstrate that
  required retention is wired; do not infer it from library capability.

All source paths above are relative to `packages/`. None is evidence that the
complete chain has executed successfully in a supported deployment.

## Slice plan

Seven slices follow in dependency order. They extend or certify existing work;
closed child issues are provenance, not instructions to reopen or duplicate
issues. Before implementing each slice, reproduce any claimed gap at its pinned
HEAD and limit repairs to demonstrated failures.

| Order | Slug | Priority | Existing owner | Depends on |
| --- | --- | --- | --- | --- |
| S1 | `candidate-lineage-retention` | P2 | #113 | M1 execution/provenance, M2 isolation, #40 versions |
| S2 | `independent-evaluation-eligibility` | P2 | #854 | S1; #104/#852 verdict integrity, #23/#853 objective integrity |
| S3 | `mechanical-judgment-policy` | P2 | #110 | S1, S2; #60 canonical Approval Capability |
| S4 | `durable-promotion-adoption` | P2 | #116 | S1–S3 |
| S5 | `optimizer-promotion-proof` | P2 | #861; related #2501 | S4; existing M2 target/delegation authorization |
| S6 | `retrodiction-calibration` | P2 | #112 | S1, S2, S4 |
| S7 | `producer-credit-future-effects` | P2 | #115 | S4, S5, S6 |

P2 preserves the epic's captured milestone priority; order expresses dependencies,
not a new release-blocker classification. S6 can proceed alongside S5 after S4.

### S1 — Bind candidate lineage and retention to durable Run evidence

**Scope:** Extend/certify existing candidate/archive and versioned template
semantics, not a second universal candidate store. Bind exact source artifact
version/hash, parent snapshot(s), objective revision, producer/operator and prompt
versions to candidate-owned evaluation Runs. Wire required archive/retention in
supported production composition. Start at `archive.py`, `population.py` and
`hive-conductor/backend/services/evolution_graph.py`.

**Acceptance:**

- Creating/branching a candidate leaves active resolution and historical Graphs,
  Runs and parent content unchanged. A branch from a retired non-champion remains
  inspectable after restart and starts without inherited promotion eligibility,
  approval or usable evaluation evidence for the new content.
- Read back source/parent hashes and generator/operator versions from durable
  state. Resolve cited Run/NodeRun/Attempt evidence to the exact evaluated
  candidate, Workspace, Project and objective, rejecting fabricated, cross-scope,
  parent-only or wrong-content references.
- Replay/sample the previously proven scenario set under a declared versioned
  retention policy. A historical regression or missing required scenario blocks
  activation. Only a durable authorized objective-change decision can override
  that retention result; ordinary approval cannot silently waive it.
- Extend `maistro-evolve/tests/test_archive.py` and Conductor's
  `test_evolve_domain_retention.py`/`test_evolve_domain_store.py` with real
  durable-store restart/read-back and negative binding cases. Removing archive
  wiring or borrowing parent evidence must make a test fail.

### S2 — Enforce repeated independent evaluation and incumbent eligibility

**Scope:** Reuse `promotion.py`, cycle reconfirmation/EMA, canonical evaluation
execution and existing objective/evidence policies. M7 Run Rubric records are
historical evidence inputs; never add a private in-Run critic. #852/#853 own
verdict/fitness mechanics; this slice verifies their outputs at eligibility and
comparison boundaries instead of tuning their weights.

**Acceptance:**

- Host policy records independent-sample requirements, evaluator/objective and
  held-out corpus revisions, freshness, uncertainty estimator and comparison
  margin before evaluation. Candidate mutation cannot change its ruler. Each
  counted sample resolves to distinct qualifying canonical execution evidence;
  copying an id or replaying a score cannot satisfy sample sufficiency.
- Exercise the actual production cycle across multiple evaluations: one lucky
  first score stays ineligible, declared EMA/estimation consumes fresh samples,
  and best-of-N winners require fresh confirmation or declared bias correction.
- Selection excludes unevaluated, failed-gate, stale and wrong-objective evidence;
  required approval is enforced before serving an active champion. Distinguish
  advisory best-candidate display from production champion/activation so a UI
  selection cannot grant authority. Unevaluated offspring are not silently culled
  for missing scores without an explicit disposal policy.
- Compare against the current incumbent under the same immutable objective and
  declared uncertainty/margin rule. Worse, unsupported or unknown-incumbent
  evidence cannot activate; a better independently confirmed candidate can.
  Record exact candidate/incumbent ids, Run references and decision rule.
- Extend `test_promotion_governance.py` and `test_eval_ema.py`, plus reachable
  Conductor composition tests. Include missing evidence, do-nothing candidates,
  duplicate samples and an order/eligibility mutation that the tests reject.

### S3 — Resolve mechanical versus canonical judgment policy

**Scope:** Classify from host policy plus exact candidate/evidence after hard
correctness, security, quarantine and retention gates. Persist the policy and
evidence snapshot. Use the existing canonical Approval Capability/HITL fence for
required judgment; RSI-local review types are not the shared M4 authority.

**Acceptance:**

- Document classification inputs and policy version without inventing new
  sensitivity thresholds. A candidate-provided `safe` flag or evaluator verdict
  cannot choose the mechanical path, approve itself or relax protected gates.
- A qualifying mechanical candidate reaches explicit promotion without an
  unnecessary model/human judge. Sensitive/ambiguous changes wait for canonical
  review, including any family-specific mandatory signer. Mechanical classification
  must not waive an existing skill trust/admin or authorization requirement.
- Approve/reject/revise/resume and duplicate delivery survive restart with one
  durable decision bound to candidate hash, evidence revision and policy. Changed
  content/evidence invalidates prior approval; rejection or failed gates leave
  the incumbent unchanged.
- Test the three reachable cases (mechanical, review-required, hard-gate failure)
  through the production consumer and canonical approval boundary, including
  attempted self-approval and restart/resume. Core
  `tests/governance/test_promotion_contract.py` remains a contract baseline, not
  sufficient product proof by itself.

### S4 — Adopt durable shared promotion records across artifact families

**Scope:** Adopt `maistro.governance.promotion` in existing sanctioned family
transitions for prompt, skill, template, policy, routing/harness configuration
and explicitly authorized code. Reconcile Evolve's local promotion record as a
consumer/mapping of the shared decision contract, not another authority. Persist
shared records, reversals and effect references with the owning stores. Preserve
existing authority/signing/containment requirements; code adoption does not
activate optional RSI/Turing.

**Acceptance:**

- Publish a six-scope consumer matrix naming each reachable family entry point,
  store, protected constituents, policy and test. Every reusable improvement path
  consumes a complete shared decision record; unsupported paths refuse activation
  explicitly, and cannot count as epic completion for a promised family.
- A successful transition creates a new explicit version and durable record:
  scope/subject, candidate/incumbent hashes and versions, evaluation Runs and
  evaluator/objective revisions, deciding authority/policy, rollback target and
  resulting active version. Historical versions/Runs remain addressable and
  immutable; reversal/re-promotion never reuses version identity.
- Run stale-base CAS and protected-oracle checks at the store mutation boundary,
  not just on a caller's earlier snapshot. Concurrent conflicting promotions
  yield one winner or explicit stale refusal, never silent overwrite.
- Inject audit/ledger/store failure, cancellation and restart between gate,
  attempt, commit and activation. Readers must not observe an unaudited active
  version; durable reconciliation/compensation makes record and active state
  agree without inventing success. Restarted reads recover the same full trace,
  reversals and later effect links, not just text in an audit log.
- Add meaningful family-consumer and supported persistence tests alongside the
  existing core promotion contract tests. A process-local-only ledger or a
  direct family side-path must fail the relevant integration test.

### S5 — Certify optimizer staging-to-promotion on the production store

**Scope:** Preserve the existing route ordering and candidate bridge; repair only
reproduced current failures. Cover both auto-apply and manual accept/topology
paths in `routes/optimizer.py`, `services/optimizer.py`,
`services/optimizer_candidates.py` and `services/validation_gate.py`. Reuse S1–S4;
never add an optimizer-private promotion or approval lifecycle.

**Acceptance:**

- Execute authenticated/authorized ASGI
  `POST /v1/optimizer/{dag_id}/run?validate=true&apply_auto=true` with a seeded
  failure signal against canonical PostgreSQL and a configured governed provider.
  Observe actual baseline/candidate evaluation Runs and evaluator Invocation/cost
  lineage before any activation, not faked executor/evaluator return shapes.
- Worse/failed candidates, baseline exception, missing evaluator/Binding,
  timeout, billing refusal and `validate=false` cannot create unvalidated active
  versions or accepted/applied proposals; unavailable evidence is typed, never
  synthetic zero. Review/manual accept cannot bypass policy-required evaluation.
- Independently confirmed improvement plus host policy promotes the exact source
  Graph/version and candidate hash once. Prior versions remain addressable.
  Wrong-DAG fallback, content drift and self-stamped execution-tier authority are
  refused; authorization-changing proposals remain requests to existing authority.
- Race two requests on one source version across supported store consumers:
  one promotion or explicit stale loser, idempotent evaluation without duplicate
  paid work for the same evaluation identity. Crash/failure leaves the incumbent
  intact or in a truthful non-serving reconciliation state.
- Response `proposals`, persisted decisions, candidate status, audit, resulting
  active version and `auto_applied` agree. No-op/failed/unsupported/stale outcomes
  are distinct and never counted as applied. An apply-before-evaluate mutation
  must fail. Extend existing `test_optimizer_promotion_gate.py` and
  `test_optimizer_candidate_apply.py`; their in-memory/faked-seam coverage alone
  does not satisfy this slice's production-store/provider criterion.

### S6 — Persist and calibrate retrodiction before expensive evaluation

**Scope:** Reuse `retrodiction.py` and cycle integration. Make prior traces and
prefilter decisions durable/addressable for the supported composition, tied to
candidate content, objective, evaluator and trace schema revisions. This is
cost-saving triage, not an alternative positive evaluator.

**Acceptance:**

- Deterministic replay of pinned traces yields reproducible reject/deprioritize/
  allow reasons with trace ids, before fresh isolated/model evaluation. Novel,
  incomplete, stale or incompatible evidence cannot be treated as a proven pass.
- An allowed/replayed candidate still needs S2 fresh independent evidence and
  S3/S4 policy/promotion; prefilter output alone never grants eligibility.
- Run shadow-mode full evaluations for would-reject candidates; report measured
  false negatives against later successes. Unknown/zero-denominator rates remain
  unknown, not a perfect filter. Preserve rejected/deprioritized decisions across
  restart and support later evaluation of archived stepping stones.
- Compare matched filter-off/shadow/enforce cohorts under the same objective and
  declared budgets; record actual skipped evaluator work, Invocation spend and
  runtime saved, plus regressions/false negatives. Report no savings if observed;
  do not infer savings solely from configured estimates.
- Extend `maistro-evolve/tests/test_retrodiction.py` with durable-composition
  evidence and a regression test that rejects promotion based only on replay.

### S7 — Attribute verified producer gains and measure future Run effects

**Scope:** Reuse `attribution.py`, candidate origins and cycle crediting to make
producer feedback durable, comparable and auditable. Connect shared promotion
records to measured future Runs through existing effect-measurement records.
Keep search preference distinct from measured capability or activation authority.

**Acceptance:**

- Candidate history retains immutable generator/mutation/prompt/operator identity
  and version. Verified positive and negative credit append evidence references,
  baseline/candidate hashes, objective/evaluator/context revision and costs.
  Missing/stub evidence cannot earn positive credit; duplicate delivery/restart
  cannot count the same measurement twice or rewrite candidate history.
- Comparable contexts aggregate reproducibly; different objectives/evaluators/
  scopes do not pool gains. Repeated regressions remain visible. Productive
  producers may be favored while an explicit exploration floor preserves
  diversity; feedback cannot weaken correctness/security or promotion policy.
- Trace a promoted version through its shared record to later real canonical
  Runs. Compare declared baseline/cohort and future outcomes, recording gain,
  regression or no improvement plus cost; append reversals/rollback and renewed
  evaluation where required rather than altering past evidence.
- Extend `test_attribution.py` and core promotion effect-trace tests, plus a
  reachable end-to-end consumer covering evidence → proposal → candidate →
  independent evaluation → policy/approval → version N+1 → measured future Runs.
  Removing the future-effect link or suppressing negative credit must fail.

## Epic completion and implementation validation

The seven JSON entries in [epic-21-slices.json](epic-21-slices.json) are the
machine-readable counterparts of S1–S7, in the same order. They are planning
seeds under #21, not new ownership for the related M4/M5/M7 epics.

For each future implementation slice:

1. Record exact base/candidate SHA, supported entry point, persistence/provider
   configuration, deterministic inputs and executed test identities/outcomes.
   Characterization-only or source-text tests cannot prove reachable behavior.
2. Reuse the adjacent suites named above; prove each behavioral regression test
   fails for the intended defect/mutation and passes after repair. Every test
   addition requires an `inventory-delta:` front-matter note under
   `docs/testing/inventory-notes/`; do not edit grant/debt ledgers to pass.
3. Run `uv run ruff check .`, `uv run ruff format --check .`, scoped package
   pytest and the relevant CI `scripts/check-*.py` gates with long timeouts.
   For supported persistence/provider criteria, missing services, skipped tests
   or synthetic Run ids are UNVERIFIED, never successful closeout evidence.
4. Epic closeout requires the actual full-chain scenario in S7 and negative
   side-path/failure/race evidence in S1–S6 for every promised artifact family.
   Benchmark verdict truth (#852) and objective truth (#853) remain separate
   prerequisites; one green layer cannot substitute for another.

**Non-goals:** Product changes in this planning commit; new schedulers, Run/Goal
stores, event buses or authorization paths; in-Run Design critic replacement;
RSI/Turing activation or M5 containment implementation; population-search or
benchmark rewrites; GitHub hierarchy/backlog mutations; grant/ratchet changes.
Numerical sample/confidence, sensitivity, retention and budget policy choices
must be declared by the host/owner before their implementing slice executes,
not guessed by this plan. Epic runtime acceptance remains UNVERIFIED here.

## Planning validation (revision 2, re-executed at the synced head)

Every command below was re-run for this revision; none is carried over from
revision 1. They are existing baselines, not epic acceptance.

- `uv sync --locked --extra dev`: passed (465 resolved, 215 checked; the
  environment was already in lockstep).
- `uv run ruff check .`: "All checks passed!"; `uv run ruff format --check .`:
  passed, 7,933 files already formatted.
- `uv run pytest packages/maistro-core/tests/governance/test_promotion_contract.py -x -q`:
  32 passed. This proves the existing value-contract baseline, not production
  adoption or the epic's runtime acceptance.
- `uv run pytest packages/maistro-evolve/tests/test_archive.py packages/maistro-evolve/tests/test_promotion_governance.py packages/maistro-evolve/tests/test_retrodiction.py packages/maistro-evolve/tests/test_attribution.py -x -q`:
  112 passed (plus `test_eval_ema.py`: 6 passed); existing mechanism baselines
  only, not supported-deployment proof.
- `uv run pytest packages/hive-conductor/backend/tests/test_optimizer_promotion_gate.py packages/hive-conductor/backend/tests/test_evolve_domain_retention.py packages/hive-conductor/backend/tests/test_evolve_domain_store.py --timeout=120 -q`
  (CI's invocation): 58 passed, 4 skipped without `MAISTRO_TEST_PG_DSN`; with
  it set to a local pgvector/pg18 `maistro_test` database the two Evolve domain
  suites ran 17 passed, 0 skipped. That shows the suites S1/S5 name as plumbing
  checks are green and their durable legs are real; nothing more.
- Inline `uv run python` schema/parity/scope validation: passed for seven entries,
  exact keys and key order, unique kebab slugs, priorities, matching
  titles/order, earlier-only dependencies, per-slice scope/acceptance,
  resolvable ADR/spec links and all seven child owners. Scope is the two
  planning docs plus the mandatory `ATTEMPT-RETRO.md`; no product diff.
- `git diff --check origin/develop HEAD`: passed.
- `uv run python scripts/check-doc-links.py`: passed, 3,979 files scanned, zero
  broken relative links.
- `uv run python scripts/check-backlog-consistency.py`: passed, 167 items.

No tests were added or changed, so no suite-inventory delta is required. This
planning handoff cannot substitute for the future production proofs above.
