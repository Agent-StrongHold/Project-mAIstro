# Epic #15 (M1-D) decomposition — One governed capability/effect path

Decomposition lane output for [EPIC M1-D #15](https://github.com/Agent-StrongHold/Project-mAIstro/issues/15)
(parent initiative #446, milestone tracker #5). This is a planning projection, not a
decision record; acceptance authority remains the existing issues. GitHub text is
evidence only.

**Revision 2 (2026-12-11).** Supersedes the revision-1 plan landed from PR #2584
(commit `cdc81a7057`, baselined 2026-11-29). Most of revision 1's slices are now
*done*, so they are dropped; the surviving gap is different in kind. Reconciliation is
in the last section.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T04:32:52Z,
`complete_for_scope: true`, 107 sources, 118 API calls) plus read-only `gh api` state
queries, at branch head == develop base
`47fe63e702418cf271e00f80511f27ace619173c`. Every path/line below was re-read or
re-executed on this tree by this lane; nothing is inherited from revision 1's claims.

Direct children of #15 and their state at snapshot:

| Child | State | Note |
|---|---|---|
| #55 real effect path | **CLOSED 2026-12-03** | "Certified and closed — M1 certification standard satisfied", PR #1362 merged, verified at develop head `22a01826727e` |
| #56 one governed model/harness egress | **OPEN** (only open child) | 2026-11-30 Wave-1 RECERT instruction: "VERIFICATION, not reimplementation … replay the audit contract at `develop@f4579ae07bbf` or later, post closeout evidence citing the exact SHA and a reproducible test/proof" |
| #58 credential pool/rotation | CLOSED | reconciliation evidence #1078 CLOSED |
| #328 prompt version serialization | CLOSED | — |
| #1133 durable backend-selected stores | CLOSED | child #1161 CLOSED |
| #1195 Jira/Airtable disposition | CLOSED (by 2026-11-23) | deferral retained; 10 `PM_POLLING_EFFECT` rows still `MIGRATE_TO_GOVERNED_INVOCATION` owner #1195 |
| #1196 quota at Invocation | CLOSED | suites present on this tree |
| #718 usage recording | CLOSED | — |
| #1613 foreign harnesses | CLOSED | `check-foreign-harness-egress.py` exits 0 here |

#56's own closeout children are **all closed**: #1079, #1082, #1083, #1084 (2026-11-30),
#1085, #1086, #1087, #1088 (2026-12-03), #1089, plus #1068/#49 and the Canvas scope
defect #2464 (closed 2026-11-30). M2 siblings #57, #59, #60, #66 are also closed; #17
remains open. No open PR on `develop` targets #56/#1084/#1088.

Ledger ground truth at this head (commands run by this lane):

- `uv run python scripts/check_direct_effects.py` → exit 0, `49 sites
  (CANONICAL_INVOCATION=2, MODEL_EFFECT=33, PM_POLLING_EFFECT=10, TOOL_EFFECT=4)`,
  every site dispositioned, zero rows missing owner/disposition.
- `RATCHET_BASE_REV=a221778486 uv run python scripts/check-model-egress.py` → exit 0,
  `16 physical model callers: 9 REACHABLE_ESCAPE, 6 UNREACHABLE_LIBRARY, 1
  APPROVED_PROVIDER_BOUNDARY`. (With `RATCHET_BASE_REV` unset/== HEAD the gate refuses
  to self-baseline and says so; that is the gate working, not a failure.)
- `scripts/check-design-model-egress.py` → ok, 38 modules / 4 Design Studio pages.
  `scripts/check-foreign-harness-egress.py` → exit 0.

The nine gate-classified **reachable** escapes awaiting #56 migration, with sites read
off this tree: `services.legacy_dag_node` (`:247 _tool_clarify`,
`:690 _build_llm_call._httpx_llm`), `maistro.events.handlers` (`:121/:126
conductor_chat_action`), `maistro-canvas-frontend-server::mcp.character`
(`:224/:468`), `::mcp.story` (`:131/:375`), `maistro_bootstrap.builders.model_selector`
(`:183/:228`), `maistro_bootstrap.builders.responses_callable` (`:543`),
`maistro_evolve.providers.openai_compatible` (`:85`), `maistro_rsi.free_router` (`:91`),
`maistro_rsi.gateway` (`:96`).

Ambiguities recorded (with the assumption this plan proceeds on):

1. The epic body lists #55/#56/#58/#328 as direct children, but the GitHub sub-issue
   API tracks only #1613 (`sub_issue_added` on 2026-09-27). **Assumption:** the body's
   list is authoritative; the native hierarchy is stale.
2. #1084/#1088 were not in the dispatch snapshot's source set. **Resolved read-only**
   with `gh api`: both `closed`. (Revision 1 recorded them as open; that is now false.)
3. Owner tokens in the direct-effect ledger are not uniform: 21 rows say `#56` and 2
   say bare `56`; 7 rows name `#59`, which closed 2026-10-24. **Assumption:** these are
   bookkeeping defects to fix in place, not evidence of new bypasses.

## Slice plan (dependency order)

### Slice 1 — `epic-15-eval-judge-egress-regression` (P0, owner #56, re-discharges #1088)

Close the one *shipped-route* raw model escape this lane proved live at this head.

Evidence: `packages/hive-conductor/backend/main.py:494` mounts
`POST /v1/eval-judge/{run_id}` → `routes/eval_judge.py:318` calls
`services.eval_judge.score_run(...)` **without** `llm_call=` →
`services/eval_judge.py:331-333` imports `graph_runner._build_llm_call` (aliased at
`graph_runner.py:33` from `legacy_dag_node._build_llm_call`, defined at
`legacy_dag_node.py:652`) → `_httpx_llm` posts to
`{base}/chat/completions` with a bearer read from `LITELLM_API_KEY`
(`legacy_dag_node.py:690`; the ledger row records it one line stale at `:689`,
`MODEL_EFFECT`/`MIGRATE_TO_GOVERNED_INVOCATION`).
Unlike `legacy_dag_node.py:575`'s governed branch and `graph_runner.execute_dag`'s
documented fallback, the eval-judge call never constructs a canonical Invocation. Only
tests inject `llm_call=` (`tests/test_eval_judge_scoring_authorization.py`), and no
eval-judge test references Invocation/governed egress. `services/evolution_graph.py:250-257`
already carries the pattern to copy: `_model_call_context` raises
`"governed Evolve model work requires a canonical NodeContext"` instead of falling back,
and `tests/test_evolution_service.py:13` records that contract ("no canonical model
authority fails closed, without raw fallback").

Scope:
- Route the shipped eval-judge scoring call through the canonical governed model
  egress (Container-selected Provider/Binding/Invocation), or fail closed — never
  silently fall back to the raw builder.
- Add the live-route guard #1088 asked for: a test on the real `POST /v1/eval-judge/…`
  path that fails if the raw HTTP builder is entered.
- Do not build a second egress seam, adapter authority, or scoring authorizer; M2 #2470
  owns authorization to initiate scoring and is already closed.

Acceptance criteria:
- [ ] eval-judge scoring produces a canonical Invocation correlated to
      Workspace/Project/principal + Run/NodeRun/Attempt, or refuses.
- [ ] New test fails when `legacy_dag_node._build_llm_call` is reachable from that route
      (shown failing against the current head, then passing).
- [ ] `check_direct_effects.py` and `check-model-egress.py` stay green; the legacy
      builder row is retired or truthfully re-dispositioned with current-code evidence.

### Slice 2 — `epic-15-reachable-egress-migration` (P0, owner #56)

Burn down the remaining gate-classified reachable escapes that are genuinely M1-shipped.

Scope:
- Migrate `maistro.events.handlers::conductor_chat_action` (`:121/:126`) onto canonical
  model egress, together with its unledgered siblings in the same file:
  `webhook_action` (`:58`, raw `client.request` at `:85`),
  `coinswarm_action` (`:134`, `svc.post`/`client.post` at `:150/:153`),
  `ha_action` (`:157`, `:179/:182`) and `ntfy_action` (`:186`, `:219`) — none of which
  the ledger carries (see slice 4).
- Decide M1 vs. downstream for `maistro_rsi.free_router:91` and `maistro_rsi.gateway:96`
  with fresh reachability. #56's body already says RSI egress belongs to its downstream
  convergence milestone "unless fresh reachability proves it is already an M1-shipped
  path", yet both rows are owned `#56` — the ledger and the contract disagree.
- Disposition the two bootstrap modules through one reviewed decision:
  `builders/responses_callable.py:543` (coordination with closed #1068/#49 — no second
  Builders execution architecture) and `builders/model_selector.py:183/:228` (governed
  supported CLI vs. intentional non-product operator diagnostic; the ledger rationale
  already claims the latter).
- Preserve router/fallback/model-selection semantics; ship a real Container-path
  integration test per closed #1083 for each migration, not class-level fixtures.

Acceptance criteria:
- [ ] `check-model-egress.py` reports zero REACHABLE_ESCAPE entries that are M1-shipped,
      with each survivor explicitly owned/approved/dispositioned.
- [ ] No migration introduces a local Provider registry, Binding store, Invocation
      service, or model gateway.
- [ ] Router/fallback parity tests exist, or behaviour is centralized in the canonical
      router and documented.

### Slice 3 — `epic-15-egress-ledger-dispositions` (P1, owner #56)

Make the two ledgers say something true and actionable at the closeout head.

Scope:
- Reconcile all 16 `quality/model-egress.json` modules under #56's disposition rule:
  reachable migrated / approved Provider boundary / unreachable non-product /
  downstream-owned / pruned false positive. The six `UNREACHABLE_LIBRARY` rows are
  annotated by the gate itself as `maistro_rsi.autorun [reviewed CONNECT -- RSI autorun]`
  plus five `reviewed RETIRE -- Agent Conductor services`
  (`services.canonical_corpus`, `eval_bootstrap`, `skill_optimizer`, `ui_auto_climb`,
  `ui_hill_climber`) — confirm each against current entry points rather than trusting
  the annotation.
- Fix the ownership bookkeeping found by this lane: 7 rows still `MIGRATE…` owned by
  **#59, which closed 2026-10-24** (Canvas `mcp/character.py`, `mcp/story.py`,
  `mcp/image_provider.py`) — re-point to a live owner (open #735, Canvas generation jobs
  onto canonical Run/NodeRun/Attempt, is the candidate this lane found; final assignment
  is the owner's call) with the retained-deferral rationale spelled out, exactly as
  #1195's 10 `PM_POLLING_EFFECT` rows already do; normalize owner tokens `56` → `#56` so
  a gate can resolve them; and resolve the internal contradiction where
  `llm_gateway.py::_dispatch_adapter_model_chat` is `MIGRATE_TO_GOVERNED_INVOCATION`
  while its siblings in the same approved Provider module are
  `INTENTIONAL_LIBRARY/INFRASTRUCTURE`. `image_gateway.py::execute_image_generation`
  is likewise owned by closed `#286`.
- Do not edit any `quality/*.json` grant/authorization file; ledger edits here are
  dispositions, and must follow the documented two-merge ratchet process.

Acceptance criteria:
- [ ] Every surviving row in both ledgers has an explicit, current owner and rationale;
      zero rows name a closed issue as if it could still act (this includes the 7 Canvas
      `MIGRATE…` rows and `image_gateway.py`'s `#286` row).
- [ ] Both check scripts green at the same head, with the reachable count strictly lower
      than this baseline of 9 and no candidate-approved expansion.
- [ ] A short table of module → disposition → evidence is recorded on #56.

### Slice 4 — `epic-15-direct-effect-scanner-coverage` (P1, owner #15/#56)

Extend the *existing* two-way AST ratchet instead of adding a competing scanner.

Scope (all four re-confirmed present at this head and absent from
`quality/direct-effect-call-sites.json`):
- `packages/maistro-core/src/maistro/agents/strategies/tool_http.py:24` —
  `HTTPToolExecutor.call` posts to a dynamic tool URL; constructed at
  `agents/wiring.py:118`, no non-test `.call` consumer found.
- `packages/maistro-core/src/maistro/integrations/home_assistant.py:83` —
  `call_service` POST; no non-test consumer found.
- `packages/maistro-core/src/maistro/events/handlers.py` — `webhook_action:85`,
  `coinswarm_action:150/:153`, `ha_action:179/:182`, `ntfy_action:219`: trigger side
  effects each with a raw `httpx` fallback when no service client is configured; only
  `conductor_chat_action` (`:121/:126`) is ledgered.
- `packages/maistro-core/src/maistro/tools/git/github.py:25 _run_gh` — subprocess
  `gh`, including the **mutating** `gh pr create` at `:55` alongside read-only
  `pr view` (`:117`) / `issue list` (`:152`).

Produce a consumer/call-graph reachability proof from real entry points per family,
classify read-only / mutating / idempotent / irreversible, then migrate or retire any
genuinely reachable unsafe call and extend `scripts/check_direct_effects.py` coverage
through its established ratchet process.

Acceptance criteria:
- [ ] Each of the four families is ledgered with a disposition+owner, or documented as
      proven unreachable.
- [ ] A synthetic unowned reachable effect site makes `check_direct_effects.py` fail
      (demonstrated, not asserted).
- [ ] One effect scanner remains: no second inventory, ledger, or authority added.

### Slice 5 — `epic-15-identity-and-p011-evidence` (P1, owner #15)

Discharge the epic's durability/identity/accounting boxes at one exact head.

Scope:
- Re-run the named P0.11 suites — all present on this tree:
  `packages/maistro-core/tests/test_container_quota_admission.py`,
  `packages/maistro-core/tests/quota/test_invocation_quota_boundary.py`,
  `packages/maistro-core/tests/quota/test_pg_invocation_quota_boundary.py` (the PG one
  needs the compose Postgres) — and record commands + results with the SHA.
- Verify #1133/#1194 effect identity and idempotency survive supported restart/replica
  races through DB-enforced identity, not process-local locks or test-only fixtures.
- Verify the #55 2026-11-22 epic-closure note with the *current* code: a real Canvas
  `image.generate` Run → authorized Binding → Attempt → Invocation with non-default
  scope, storage/restart, and a negative mismatched-scope test (#2464 is closed; the
  proof must be re-executed, not cited). Audit the surviving
  `project_id="default"` construction sites this lane found —
  `adapters/llm_http.py:99,112`, `services/capabilities_wiring.py:111`,
  `routes/credentials.py:300`, `routes/harness.py:78`,
  `maistro/container.py:3409,3422` — and justify or correct each.
  Related: `image_gateway.py::execute_image_generation` is ledgered `INTENTIONAL…`
  owner `#286`; confirm that owner is still the right live escalation.
- Confirm compatibility/adapters cannot regain effect authority after
  restart/fallback (`llm_http.py` and `adapters/maistro_core.py:169` already compose
  through `build_model_chat_client`; prove the negative case).

Acceptance criteria:
- [ ] Exact-head commands and outputs recorded; over-quota physical dispatch prevented
      and usage recorded on the same Invocation, with no alternate route bypassing
      either half.
- [ ] Canvas image correlation proof passes with non-default Workspace/Project and the
      mismatched-scope negative case fails closed.
- [ ] Restart/replica identity test evidence cites DB-enforced constraints.

### Slice 6 — `epic-15-issue-56-certification` (P0, owner #56; starts after slices 1–3)

Run the Wave-1 RECERT the issue actually asks for: verification, not reimplementation.

Scope:
- Replay #56's written audit contract at a head at or after `develop@f4579ae07bbf`
  (this decomposition's base already qualifies), producing closeout evidence that
  cites the exact SHA plus a reproducible test or proof per acceptance box — the #1199
  precedent says a lane verdict or an AC count does not close an issue.
- Explicitly test #56's own closing invariant: **zero reachable in-scope raw model
  escapes outside the canonical Provider/Binding/Invocation boundary**; the inventory
  need not be literally empty because approved Provider code and truthful
  unreachable/downstream rows may remain.
- Slice 1's guard is the blocking item: #1088 was certified closed on 2026-12-03 while
  this lane reproduced a live reachable raw route on 2026-12-11. If the contract cannot
  be satisfied at head, the honest outcome is reopening #1088/#56 with the cited
  evidence, not a downward reinterpretation of the gate.

Acceptance criteria:
- [ ] Every #56 acceptance box has exact-head evidence, including the timeout/retry
      truthfulness box (a failed physical model effect cannot yield a success-shaped
      Invocation/Attempt/product result).
- [ ] Closeout proof executes real shipped composition; test-only registry/Binding
      construction, importability probes, and abstaining integration tests are rejected.
- [ ] #56 closes, or a reopen note names the unmet contract with reproduction steps.

### Slice 7 — `epic-15-epic-acceptance-closeout` (P0, owner #15; starts after 1–6)

Epic verification pass and M2 same-seam attachability.

Scope:
- Walk #15's 8 acceptance boxes and its closure rule ("implemented + tested + not
  consumed by a shipped path is incomplete") on one exact head; the merged/closed
  titles of #55/#58/#328/#1079–#1089/#2464 are not evidence by themselves.
- Confirm the last box from landed state rather than intent: #57/#59/#60/#66 all closed
  (2026-10-24 → 2026-12-01) and hardened this same seam; #60's approvals path and #57's
  tool path must not have created a parallel Invocation architecture
  (`GovernedInvocationExecutionService.invoke` and
  `HarnessSessionManager.send_invocation` remain the only `CANONICAL_INVOCATION` rows).
- Record the retained Jira/Airtable deferral as explicitly owned migration debt under
  #1195's rationale, and state plainly that it is not a general exception.
- Empty KNOWN-GAPS lists, skipped backends, and unmerged PRs are not closure evidence.

Acceptance criteria:
- [ ] All 8 #15 boxes dischargeable with exact-head commands and outputs; #15 then
      closeable.
- [ ] Direct-effect inventory shows zero unowned reachable bypasses, including PM
      polling dispositioned through #1195.
- [ ] A written statement that M2 work attached to this seam without a second
      architecture, with the code references that prove it.

## Explicitly out of scope

- Security enforcement beyond establishing the canonical seam (M2, under #17) —
  #57/#59/#60/#66 are already closed; nothing here reopens their scope.
- The Jira/Airtable migration itself: #1195's 2026-09-30 owner deferral stands; this
  plan only requires the disposition to stay explicit and owned.
- #1867 background Evolution authority — separate, not an M1 tag blocker.
- Any new scheduler, Goal store, event authority, authorization path, or second effect
  ledger/scanner.

## Reconciliation vs. revision 1 (PR #2584)

| Revision-1 slice | Status now | Action |
|---|---|---|
| 1 `epic-15-d1-effect-path-adoption` (close #55) | #55 certified closed 2026-12-03 | dropped |
| 2 `epic-15-d2-hive-agent-egress` (#1084) | #1084 closed 2026-11-30; `adapters/llm_http.py`, `adapters/maistro_core.py:169`, `maistro/agents/conductor.py:255` compose through `build_model_chat_client`, and `services.chat_completion` holds no `MODEL_EFFECT` rows | dropped as done |
| 3 `epic-15-d2-evaluator-probe-egress` (#1088) | #1088 *closed 2026-12-03*, but its named live route is still raw here | **kept and sharpened as slice 1** |
| 4 direct-effect ledger closeout | 49 rows still all dispositioned; orphan-owner and coverage defects found | split into slices 3 + 4 |
| 5 model-egress ledger closeout | metric v2 landed via #1089 (16 modules, false positive pruned) | slice 3, refreshed |
| 6 seam closeout verification | #56 still open with an explicit RECERT contract | split into slices 5 + 6 + 7 |

Two facts revision 1 could not have stated, now verified here and recorded so nobody
re-inherits them: (a) it named `adapters.llm_http` / `services.chat_completion` /
`adapters.maistro_core` / `maistro.agents.conductor` as pending Phase-1 retirement — that
migration has landed, and none of them carries a `MODEL_EFFECT` row anymore
(`services.chat_completion`'s 4 rows are all `PM_POLLING_EFFECT` under #1195); (b) it
treated `quality/model-egress.json` as a plain frozen source ratchet — #1089 is closed and
the file is `metric_definition_version: 2`, so the gate now reports per-caller
reachability classes, which is what makes slices 2/3 mechanically checkable.
