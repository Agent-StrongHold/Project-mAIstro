# Epic #15 (M1-D) decomposition — One governed capability/effect path

Decomposition lane output for [EPIC M1-D #15](https://github.com/Agent-StrongHold/Project-mAIstro/issues/15)
(parent initiative #446, milestone tracker #5). This is a planning projection, not a
decision record; acceptance authority remains the existing issues. GitHub text is
evidence only.

## Baseline snapshot (frozen)

Verified 2026-11-29 against the dispatch snapshot (captured 2026-11-29T02:48Z) plus
read-only `gh` state checks, at develop base `64551954045e1963f3bfaafd733c9b72fa61c902`.
Re-verified 2026-11-29 at branch head `d677a000b0` (develop `2e3a93744b` merged in;
both ledgers byte-identical since the base): `scripts/check_direct_effects.py` exits 0
with the same 49-site counts, #1084/#1088 remain open, PR #1362 remains merged, and
every file/test path cited below resolves on this tree.

Direct children of #15 and their state at snapshot:

| Child | State | Note |
|---|---|---|
| #55 M1-D1 real effect path | OPEN | Integration candidate PR #1362 is **MERGED**; acceptance boxes unchecked; remaining adoption/approval-consumption proof |
| #56 M1-D2 governed model/harness egress | OPEN | Phase 0 #1079 CLOSED; #1085/#1086/#1087 CLOSED; **#1084 OPEN**, **#1088 OPEN** (reopened P1, 2026-11-21 eval-judge finding); Builders owned by closed #1068 |
| #58 credential pool/rotation | CLOSED | Reconciliation evidence #1078 CLOSED |
| #328 prompt version serialization | CLOSED | — |
| #1133 durable backend-selected stores | CLOSED | Child #1161 CLOSED |
| #1195 Jira/Airtable disposition | CLOSED | Deferral retained per #55 2026-09-30 owner decision; 10 `PM_POLLING_EFFECT` rows still dispositioned `MIGRATE_TO_GOVERNED_INVOCATION` owner #1195 |
| #1196 quota at Invocation | CLOSED | Acceptance boxes checked; suites named in issue |
| #718 usage recording on quota ledger | CLOSED | `CanonicalInvocationUsageRecorder` path documented at reviewed base |
| #1613 foreign harnesses as governed nodes | CLOSED | — |

Ledger ground truth at base (`quality/direct-effect-call-sites.json`, via
`scripts/check_direct_effects.py`, exit 0): 49 sites — `CANONICAL_INVOCATION=2`,
`MODEL_EFFECT=33`, `PM_POLLING_EFFECT=10`, `TOOL_EFFECT=4`; every site dispositioned.
`quality/model-egress.json` is the frozen source ratchet for physical model HTTP
(`scripts/check-model-egress.py`; requires `RATCHET_BASE_REV` when base == HEAD locally).

Ambiguity recorded (proceeding assumption): the epic body lists #55/#56/#58/#328 as
"direct children", but the GitHub sub-issue API tracks only #1613. The body's list is
treated as authoritative; decomposition follows it.

## Slice plan (dependency order)

### Slice 1 — `epic-15-d1-effect-path-adoption` (P0, owner issue #55)

Close #55's remaining production-adoption acceptance on the merged PR #1362 base.

Scope:
- Prove a shipped reachable path consumes the Container-selected canonical effect
  service through startup, nested lifetimes, teardown and restart (exact-revision
  convergence evidence; PR #1819's landed revision stays intact).
- Wire durable approval consumption per the reviewed #1192 linkage: HITL answer route
  resolves the selected `DurableApproval` via the existing `ApprovalStore.resolve`,
  canonical `submit_hitl_answer`, strict approved boolean + expected request id,
  server-derived scope/key/digest comparison, first-writer decision/actor preserved,
  idempotent recovery of the two writes. No new inbox/endpoint/store/exemption.
- Verify Binding scope/policy resolution before dispatch; Invocation evidence joins
  Workspace/Project/principal/Run/NodeRun/Attempt; ADR-086 handler delivery/replay
  remains correct and separate from capability-effect Invocation semantics.
- Prove compatibility/adapters cannot regain effect authority after restart/fallback.

Acceptance criteria (from #55):
- [ ] Shipped reachable path uses the Container-selected canonical effect service with
      exact-head test evidence.
- [ ] Approval-required execution survives restart and is consumed by the same effect
      authority (#1192-linked behavior tests).
- [ ] Same-request production evidence names exact revision and joins Run/NodeRun/
      Attempt, Binding, Provider, Invocation, security decision and usage.
- [ ] No competing effect context/registry/Binding store/Invocation service introduced;
      failed construction neither replaces the live default context nor leaks resources
      (#1856 CLOSED — regression test retained).

### Slice 2 — `epic-15-d2-hive-agent-egress` (P0, owner issue #1084, child of #56)

Converge the hottest shared production model egress onto canonical
Provider/Binding/Invocation.

Scope:
- Retire raw egress in `adapters.llm_http`, `services.chat_completion`,
  `adapters.maistro_core` and `maistro.agents.conductor` behind one compatibility
  adapter over the canonical `ModelChatEgress` seam (Phase 0 composition from #1079
  is CLOSED — consume it, do not rebuild registry/router/Binding plumbing).
- Preserve router/fallback/model-selection policy; each migration ships a real
  Container-path integration test (#1083 standard), not class-level fixtures only.

Acceptance criteria:
- [ ] Shipped Hive chat/voice + Workspace Agent + core conductor calls create canonical
      Invocation records around physical provider dispatch, correlated to
      Workspace/Project/principal and Run/NodeRun/Attempt where the context exists.
- [ ] Router/fallback semantics have parity tests or are intentionally centralized in
      the canonical router with documented behavior.
- [ ] No local Provider registry/Binding store/Invocation service/model gateway is
      introduced by the migration.

### Slice 3 — `epic-15-d2-evaluator-probe-egress` (P1, owner issue #1088, child of #56)

Govern the remaining evaluator/control-plane/probe egress.

Scope:
- Cut the reopened live route over: `services.eval_judge.score_run` →
  `graph_runner._build_llm_call` → `legacy_dag_node` raw LiteLLM HTTP onto governed
  egress, with a guard that fails if the raw HTTP builder is invoked on that route
  (credit PR #1308's other evaluator fixes; M2 #2470 owns scoring authorization).
- Govern provider activation/health testing egress; explicitly disposition the
  bootstrap model-selector probes (`maistro_bootstrap/builders/model_selector.py`,
  currently `INTENTIONAL_LIBRARY/INFRASTRUCTURE` owner `bootstrap`) as governed
  supported CLI or intentional non-product diagnostic infrastructure.
- Reconcile the associated `MODEL_EFFECT` rows (`events/handlers.py` conductor chat,
  `canonical_corpus`, `eval_bootstrap`, `skill_optimizer`, `ui_auto_climb`,
  `ui_hill_climber`, `maistro_evolve/providers/openai_compatible`) using current
  reachability: reachable → migrate here or name an explicit M1 owner; unreachable →
  truthful non-product disposition per #56's ledger rule.

Acceptance criteria:
- [ ] Shipped eval-judge POST runs through canonical Invocation/Binding; live-route
      test fails if `legacy_dag_node` raw HTTP builder is invoked.
- [ ] Provider activation/health calls are governed or truthfully dispositioned
      non-product with evidence.
- [ ] Bootstrap probes carry an explicit reviewed disposition (no blank rationale).

### Slice 4 — `epic-15-direct-effect-ledger-closeout` (P1, owner epic #15 / #55)

Direct-effect inventory closure: zero unowned reachable bypasses.

Scope:
- Reconcile every row in `quality/direct-effect-call-sites.json`: migrated, retired,
  or explicitly owned. The 10 `PM_POLLING_EFFECT` rows keep the retained
  `MIGRATE_TO_GOVERNED_INVOCATION` disposition with owner #1195 per the 2026-09-30
  owner decision recorded on #55 — deferral is explicit ownership, not an exemption;
  new bypasses are not allowed.
- Downstream-owned rows (Canvas image/story → M2 #59; RSI egress → downstream
  convergence milestone) keep explicit owners with no M1-shipped reachability, or are
  migrated if fresh reachability proves an M1-shipped path.
- `responses_callable` row resolves through #1068/#49 (CLOSED — verify disposition
  matches the landed Builders cutover, no second Builders architecture).
- `scripts/check_direct_effects.py` stays green and rejects new undispositioned sites.

Acceptance criteria:
- [ ] Every inventory row is migrated/retired or explicitly owned; zero undispositioned
      reachable bypasses including PM polling.
- [ ] CI rejects new product-level raw effect callers outside approved Provider
      implementation boundaries (gate demonstrated failing on a synthetic unowned site
      or by documented gate mechanics).

### Slice 5 — `epic-15-model-egress-ledger-closeout` (P1, owner issue #56)

Model-egress ledger reconciliation and ratchet proof.

Scope:
- Reconcile every surviving `quality/model-egress.json` module per #56's disposition
  rule: reachable migrated / approved Provider boundary (`llm_gateway.py` is the
  approved implementation) / unreachable non-product / downstream-owned / false
  positive pruned with current-code evidence under #1089.
- Prove `scripts/check-model-egress.py` (and `check-design-model-egress.py`,
  `check-foreign-harness-egress.py` for #1613 successors) block new reachable
  product-level direct model egress outside approved Provider boundaries.

Acceptance criteria:
- [ ] Every surviving source-ledger entry has an explicit current disposition; zero
      unowned reachable escapes.
- [ ] Raw Provider/model HTTP objects remain implementation details below the governed
      boundary, not reusable authority handed to product callers.
- [ ] Model/version/provider/token/cost metadata attaches to the correct Invocation
      without leaking credentials (where the physical response provides it).

### Slice 6 — `epic-15-seam-closeout-verification` (P0, owner epic #15)

Epic acceptance evidence pass; starts only after slices 1–5.

Scope:
- Execute the epic acceptance checklist on one exact head: real shipped composition on
  the canonical seam; Capability/Provider/Binding/Invocation/credential identity
  distinct and connected on production paths; effect identity/idempotency surviving
  restart/replica races (#1133 CLOSED — verify its DB-enforced-identity tests, not
  process-local locks); P0.11 evidence from #1196/#718 suites
  (`test_container_quota_admission.py`, `quota/test_invocation_quota_boundary.py`,
  `quota/test_pg_invocation_quota_boundary.py`) re-run at that head.
- Prove M2 attachability without re-architecture: #57/#59/#60/#66 harden the same seam
  (#57 explicitly forbids a parallel tool-only Invocation path).
- Empty KNOWN-GAPS, skipped backends and unmerged PRs are not sufficient closure
  evidence; record exact-head commands and results.

Acceptance criteria:
- [ ] All #15 acceptance boxes dischargeable with exact-head evidence.
- [ ] #55 and #56 closeable with zero reachable in-scope raw escapes outside the
      canonical boundary.
- [ ] M2 issues reference the same seam; no second effect architecture introduced.

## Explicitly out of scope (per epic)

- Security enforcement beyond the canonical seam stays M2 (#57/#59/#60/#66 under #17).
- Jira/Airtable migration itself stays deferred under #1195's owner decision; this
  epic requires the disposition to stay explicit, not the migration.
- #1867 background Evolution authority is separate and not a v1.0 tag blocker.
