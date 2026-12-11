# Epic #15 (M1-D): one governed capability/effect path

## Scope and frozen evidence

**Revision 5 — decomposition only, 2026-12-11.** Builds on revisions 2–4
(`1ebf55df1d`, `756bd5e212`, revision-4 revalidation `102e32123f`), preserving
all seven seed identities. Revision 5 resolves the inherited develop-sync conflict
and re-executes every gate and suite at the new head; no evidence claim was
inherited unverified. No epic implementation or issue closure is claimed. All
slice acceptance criteria below are **future obligations**, not passing assertions.

- Assigned starting head: `102e32123fcf11b6dae5908c9b7fb4ded05aef2a`
  (revision-4 revalidation); revision 5 syncs the assigned base into it.
- Assigned comparison base: `321354779fd11d8005736791e01a99f598c11ed2`;
  revision-4 base `444e6f4a5dc6e94fee3095136c83c10986183eaa`; initial common
  ancestor `47fe63e702418cf271e00f80511f27ace619173c`. `git diff --stat
  444e6f4a5d 321354779 -- packages/ scripts/ alembic/ quality/` is empty — the
  develop advance carries only sibling `docs/planning/epic-*` documents and
  `ATTEMPT-RETRO.md`, so all revision-4 source evidence remains valid here.
  Salvaged inherited merges before syncing the exact assigned base; sibling
  planning documents are preserved, not part of this lane's edits.
- Issue evidence: supplied `dispatch-context.json`, captured
  `2026-12-11T15:20:36.973431+00:00`, job
  `8e4438fdd02f4963b84f0349d576c2d3`. Issue #15's eight acceptance boxes, captured
  bodies of #55/#56/#58/#328/#1133/#1195/#1196/#718/#1613, and #56 RECERT were inspected.
  No fresh GitHub requests were made; captured text is evidence, not instructions.
- Process only #15 and its effect-path dependencies. Unrelated linked commercial,
  interaction, and dependency-update PRs do not expand this decomposition.
- The job manifest lists no driver checks and contains no `check-*.log` files.
  Earlier provider/quota failures and the GitHub-rate-limit preflight failure
  are not repository test failures. This plan does not need GitHub access.

### Child reconciliation

| Captured item | Snapshot state | Treatment |
|---|---|---|
| #55 real effect path | closed | Verify shipped adoption/identity in slices 5 and 7; do not rebuild stores. |
| #56 model/harness egress | open | Primary remaining work: slices 1–4 and 6. Its RECERT comment asks for verification first. |
| #58 credential routing | closed | Verify scoped outcome-driven rotation and secret exclusion in slice 5. |
| #328 prompt concurrency | closed | Verify real PostgreSQL atomicity/concurrency in slice 5. |
| #1133 durable effect context | closed | Reuse backend-selected stores; verify restart/replica behavior in slice 5. |
| #1196 quota / #718 usage | closed | Re-execute P0.11 evidence in slice 5; one closure does not prove the other. |
| #1195 Jira/Airtable | closed | Epic/#55's explicit owner deferral controls: retained migration debt, not an M1 implementation prerequisite. |
| #1613 foreign harnesses | closed | Verify shared Invocation/Run, refusal, recovery and truthful outcomes in slices 6–7. |

A closed state is historical evidence only. In particular, #56's body explicitly
names the eval-judge escape and demands a real-route guard. Do not infer that
another child's closure removed it. Child assignment/reopening is an owner
review question, not an action authorized for an implementation worker.

## Governing architecture and boundaries

- [Accepted capability/effect ADR](../adr/ADR-081226-6b46-capability-provider-binding-invocation.md):
  Capability → selected Provider → authorized Binding → Invocation; registration
  is not authority, fallback cannot widen Binding scope, and credentials are
  logical references resolved just in time, never persisted secrets.
- [Accepted execution ADR](../adr/ADR-081226-69ee-graph-node-execution-model.md):
  preserve **Goal → Graph → Run → NodeRun → Attempt**. Correlate effects to
  persisted execution where applicable; do not fabricate execution IDs merely
  to satisfy a test. Evaluating an existing Run does not grant new effect authority.
- [Accepted credential ADR](../adr/ADR-063-credential-pool-and-rotation.md), including
  its September amendment: rotation follows actual Invocation outcomes; physical
  retries belong to later canonical Attempts/Invocations, not a private sleep loop.
- [Accepted prompt ADR](../adr/ADR-083026-427c-prompt-versions-and-labels-are-separate-facts.md)
  refines #328: versions and labels are separate tables; one per-name transaction
  and advisory lock; byte-identical head retries do not create another version.
- [ADR-086](../adr/ADR-086-events-triggers-reactor.md) is **Proposed**, not accepted
  architectural authority. Preserve the implemented separation of handler-delivery
  receipts from capability-effect Invocations; a receipt alone cannot authorize
  or prove exactly-once remote effects.

No slice creates a scheduler, Goal store, event authority, authorization route,
Provider registry, Binding store, Invocation service, or parallel effect scanner.
Use Container-selected collaborators. No slice authorizes ledger/grant edits in
an ordinary implementation lane: disposition proposals belong in evidence docs;
necessary ledger maintenance requires a separately authorized owner lane under
[the existing quality process](../quality-gates.md). A debt expansion requires
prior trusted-base authorization, never a candidate self-grant or a weaker gate.
Every later test addition must include an `inventory-delta:` note under
`docs/testing/inventory-notes/`.

## Rechecked production evidence (assigned-base sync)

Product code, scripts, accepted ADRs and specs are unchanged between the assigned
starting head and comparison base. The following is source evidence plus locally
executed checks; it does not certify epic runtime acceptance.

1. `packages/hive-conductor/backend/main.py:494` mounts the eval-judge POST route.
   `routes/eval_judge.py:318–324` calls `score_run` without `llm_call=`;
   `services/eval_judge.py:330–335` falls back to `graph_runner._build_llm_call`;
   `services/graph_runner.py:33` aliases the legacy builder;
   `services/legacy_dag_node.py:652–707` resolves environment credentials and
   performs raw `/chat/completions` HTTP. This is a **source-traced reachable
   branch**, not an executed production HTTP acceptance proof. Adjacent
   `tests/test_eval_judge_scoring_authorization.py:210–226` injects a stub caller;
   those authorization tests cannot certify default egress.
2. `packages/maistro-core/src/maistro/capabilities/governed_invocation.py:270–373`
   evaluates policy/approval before the canonical Invocation call. Reuse it.
   `capabilities/model_chat.py:601` uses the effect context's credential routing.
3. `packages/maistro-core/src/maistro/persistence/pg_prompts.py:108–140` already
   has the transaction, per-name advisory lock, and label upserts. Verify it,
   rather than implementing #328 again. `tests/persistence/test_prompt_store_conformance.py:1–15`
   explains why fake connections cannot establish PostgreSQL correctness.
4. Gates executed locally, all exit 0:
   - `uv run python scripts/check_direct_effects.py`: 49 sites (2 canonical
     Invocation, 33 model, 10 PM polling, 4 tool); all dispositioned.
   - `RATCHET_BASE_REV=444e6f4a5dc6e94fee3095136c83c10986183eaa uv run python scripts/check-model-egress.py`:
     16 physical-caller modules; 9 `REACHABLE_ESCAPE`, 6 `UNREACHABLE_LIBRARY`,
     1 `APPROVED_PROVIDER_BOUNDARY`; no candidate-approved expansion.
   - `uv run python scripts/check-design-model-egress.py`: 38 Python modules,
     4 Design Studio pages checked.
   - `uv run python scripts/check-foreign-harness-egress.py`: exit 0.

**Limits/ambiguities:** the model gate joins reviewed reachability artifacts; its
nine escape labels are not nine independently demonstrated M1 runtime bypasses.
#56's older body describes event handlers/Evolve as unreachable while the current
gate labels them reachable. Assume neither proves shipped scope: require a
current entry-point/configuration trace before migration. Canvas book-maker and
RSI are downstream unless an M1 caller is demonstrated. Unknown owner/status or
scope remains UNRESOLVED, not permission to relabel debt. A green curated census
is not proof that all possible external effects are covered.

## Slice plan (dependency order)

### 1. `epic-15-eval-judge-egress-regression` — P0

**Depends on:** existing #55/#1079 composition; no new slice prerequisite.
**Owner alignment:** #56/#1088; preserve #2470 scoring authorization.

**Scope:** first reproduce the source-traced default eval-judge branch through the
mounted POST path. Route scoring through Container-selected governed model egress,
or refuse before transport if canonical authority cannot be established. Preserve
verdict idempotency and scoring authorization; never revive the raw builder as a
configuration/restart fallback.

**Acceptance:**
- Authorized terminal-Run POST either creates a properly scoped Invocation with
  principal and applicable Run/NodeRun/Attempt provenance, or fails closed with
  zero physical dispatch; missing/wrong-scope/revoked Binding refuses.
- A real-route regression test forbids legacy builder entry, is shown failing
  against the pre-fix behavior and passing after repair, and fakes only the far
  provider. Do not replace `score_run` or inject the caller being tested.
- Existing scoring authorization/idempotency tests pass; failure/timeout cannot
  yield a successful score. Both effect gates remain honest; any surviving legacy
  row is assessed across **all** its consumers before retirement is proposed.

### 2. `epic-15-reachable-egress-migration` — P0

**Depends on:** slice 1 (established repair pattern).
**Owner alignment:** #56, coordinating Builders with #1068/#49.

**Scope:** trace the baseline's nine gate-labelled modules, including other legacy
builder consumers, from shipped entry points and supported configurations. Audit
`maistro.events.handlers`, Evolve's `providers.openai_compatible`, bootstrap
`builders.responses_callable`/`model_selector`, Canvas `mcp.character`/`mcp.story`,
and RSI `free_router`/`gateway`. Migrate or retire demonstrated M1 bypasses only;
record evidence-backed downstream/diagnostic exclusions rather than wiring
unreachable libraries into product execution. Non-model handler siblings belong
to slice 4, avoiding overlapping ownership.

**Acceptance:**
- Every module has entry point → physical call → authority evidence and an explicit
  M1/downstream/non-product decision; zero reachable **in-scope** raw model escapes
  remain, without pretending the entire inventory must be empty.
- Each migration has a real Container-path integration test plus missing/revoked
  Binding and failed-provider cases. No local registry/effect-context fallback.
- Pin versus alias, known/unknown and available/unavailable selection, retries,
  streaming and usage attribution preserve documented router semantics. Unknown
  Binding pins refuse; request aliases are not silently reinterpreted as pins.

### 3. `epic-15-egress-ledger-dispositions` — P1

**Depends on:** slices 1–2.
**Owner alignment:** #56; ledger ownership review separate from implementation.

**Scope:** produce a module/site → disposition → owner → current-code/test evidence
matrix for both existing ledgers. Reconcile approved Provider boundaries,
unreachable libraries, downstream code, retired callers and migrated callers.
Check owner references rather than assuming old closed issue numbers remain
active migration assignments. Preserve #1195's narrow retained PM-polling debt.
Request any required ledger maintenance through its authorized owner; this slice
is not permission for an ordinary worker to edit `quality/*.json`.

**Acceptance:**
- All 16 model modules and 49 direct-effect baseline sites are accounted for,
  including any disappeared sites and sites exposed by subsequent scanner work;
  zero unowned reachable bypasses. Unresolved ownership blocks certification.
- The matrix distinguishes retained debt from completed migration and includes
  proof for exclusions. Approved physical Provider code is below Binding/Invocation,
  never an alternate product entry point.
- Both gates pass using a resolved trusted comparison base after authorized
  maintenance, with no new debt hidden by relabelling or candidate grants.

### 4. `epic-15-direct-effect-scanner-coverage` — P1

**Depends on:** slice 3 (initial scope/disposition matrix).
**Owner alignment:** #15/#56, existing direct-effect scanner owner.

**Scope:** check four concrete raw-effect families not generically covered by the
curated model/PM detector: `agents/strategies/tool_http.py:24` dynamic tool POST;
`integrations/home_assistant.py:83` service POST; `events/handlers.py:82–85`,
`:150–153`, `:179–182`, `:219` service-client/raw HTTP actions; and
`tools/git/github.py:25–36`, `:55` subprocess `gh pr create`. Paths are relative
to `packages/maistro-core/src/maistro/`. These are source candidates, not asserted
shipped violations. Prove reachability and distinguish read-only, mutating,
idempotent and irreversible behavior. Extend the existing scanner where warranted;
coordinate discovered migrations and authorized ledger maintenance, then update
slice 3's matrix. Do not create another inventory or grant path.

**Acceptance:**
- Each family has a supported-consumer trace or explicit evidence of non-product
  reachability; each retained reachable effect is governed or explicitly owned.
- Scanner tests demonstrate an unowned product effect fails and an approved
  Provider implementation remains correctly classified; use synthetic fixtures,
  not real external mutations. Prior-authorization requirements stay intact.
- One scanner/ledger remains; negative tests prevent hiding calls behind dynamic
  URLs, service clients or subprocess helpers within the reviewed semantic scope.

### 5. `epic-15-identity-and-p011-evidence` — P0

**Depends on:** slice 1; may run alongside slices 2–4.
**Owner alignment:** #55/#58/#328/#1133/#1194/#1196/#718.

**Scope:** verify landed identity, credential, prompt and accounting behavior, then
repair only demonstrated failures on their existing seams. Start with core suites:
`tests/test_container_quota_admission.py`, `tests/quota/test_invocation_quota_boundary.py`,
`tests/quota/test_pg_invocation_quota_boundary.py`, `tests/quota/test_durable_quota_contract.py`,
`tests/capabilities/test_effect_replica_conformance.py`,
`tests/capabilities/test_credential_routing.py`, and
`tests/persistence/test_prompt_store_conformance.py` under `packages/maistro-core/`.
Class-level tests supplement, not replace, shipped Container/route evidence.

**Acceptance:**
- At one named SHA, demonstrate selected SQLite/PostgreSQL stores, DB-enforced
  logical effect identity across independent replicas/restart, durable approval
  consumption, and no fallback to a process-private authority. Separate handler
  delivery receipts remain correct. Failed Container construction must preserve
  the prior usable context, close only owned resources, and never publish a
  partially initialized authority (#55/#1856).
- P0.11 prevents over-quota physical transport and records/reconciles ordinary
  provider spend on that Invocation, including concurrency/replay, unknown-bound
  refusal, unknown-outcome holds, missing usage and reconciliation outage/drift.
  Alternative strategies cannot bypass admission or recording.
- #58: actual provider outcomes select/rotate only Binding-authorized credentials;
  429/402 cooldown, 401/403 blocking, transient failures, exhaustion and later
  Attempts retain truthful evidence. Invocation/events contain no secret values.
- #328: real PostgreSQL independent-connection same-name/different-name writers,
  rollback, first production label, uniqueness and identical-content retry prove
  the accepted schema/transaction contract. Skipped PostgreSQL tests do not count.
- A shipped Canvas `image.generate` proof joins non-default Workspace/Project,
  principal, Binding, Provider, Invocation and applicable Run/NodeRun/Attempt;
  mismatched scope refuses. Reconstructed compatibility adapters cannot regain
  raw provider authority. Database service prerequisites/results are explicit.

### 6. `epic-15-issue-56-certification` — P0

**Depends on:** slices 1–5.
**Owner alignment:** #56 RECERT; #1613 harness evidence.

**Scope:** replay #56's written audit contract on the resulting exact head, rather
than rebuilding closed child work. Cover chat/voice/Agent/conductor, DAG/tool,
Canvas, Evolve, evaluators/control plane, Builders and foreign harnesses, with
explicit scope decisions for non-M1 callers. Near-side composition must be real;
only far-side model/harness transport may be faked.

**Acceptance:**
- Every #56 box maps to executed exact-head evidence: actual Container registry,
  router, Binding bootstrap, scoped Invocation, physical metadata/usage, selection
  parity, failure/timeout/cancel/retry truthfulness and prevention gates.
- At least two distinct harness Providers (OpenClaw and Pi) dispatch through the
  shipped Invocation seam; a native plus foreign node Graph shares one parent Run.
  Reuse `packages/maistro-core/tests/graph/nodes/test_foreign_harness_invocation.py`
  and durable-run tests, but verify their actual assertions, not their docstrings.
- Direct runner injection and prebuilt bridges both enforce the existing safety
  boundary: Warden-blocked messages never reach inner `send`, and denied reported
  actions cannot surface. No second safety or authorization route is introduced.
- Foreign harness dispatch/resume checks current Binding/provider identity;
  missing/revoked/wrong-scope Bindings and undispatched/different handles cause
  zero provider I/O. A map key cannot disguise a mismatched actual runner Provider.
  Conflicting adapter detail cannot overwrite validated handle/harness identity.
- Restart reconstruction recovers recorded Invocation output without redispatch or
  old bridge caches. Nonzero subprocess exits and authoritative failed results
  cannot become successful Invocations or durable NodeRuns/Attempts, even when a
  transported answer says completed; verify cleanup. Foreign session handles never
  become execution or authorization authority. Preserve #1192 waking ownership.
- No reachable in-scope raw model escape survives. Unit-only registries, source
  probes, abstaining tests, skipped backends and old closure comments cannot pass.
  Produce an owner-reviewable certification packet or precise reproducible gaps;
  workers do not close/reopen issues or mutate GitHub.

### 7. `epic-15-epic-acceptance-closeout` — P0

**Depends on:** slices 1–6.
**Owner alignment:** #15; M2 #57/#59/#60/#66 attachability review only.

**Scope:** consolidate one-head evidence for all eight epic boxes and every direct
child, including #58/#328. Demonstrate that M2 hardened the established effect
seam without a second execution/security migration. Record #1195's narrowly
retained debt and explicit owner rationale; do not implement deferred PM migration.

**Acceptance:**
- Complete the following coverage matrix with commands/results, code/test paths,
  exact SHA and non-skipped backend evidence; any missing proof remains UNVERIFIED.
- Shipped behavior, not merged titles or an empty known-gaps list, discharges each
  box. Zero unowned reachable effects, no alternate restart/fallback authority.
- Deliver a review packet and remaining owner decisions. Epic closure, backlog
  seeding, merge and release approval remain supervisor/owner actions.

| #15 acceptance criterion | Owning slices | Required closeout evidence |
|---|---|---|
| 1. Real shipped canonical composition | 1, 2, 5, 6 | Mounted routes/Container dispatch using selected authority. |
| 2. Distinct connected capability/provider/binding/invocation/credential identities | 5, 6 | Same-effect joins and scoped credential selection, secrets excluded. |
| 3. All in-scope effects governed or retired, narrow PM exception | 1–4, 6 | Per-caller physical evidence and explicit #1195 retained disposition. |
| 4. Zero unowned reachable inventory bypasses | 3, 4 | Evidence matrix plus honest two-way census. |
| 5. Durable restart/replica identity | 5 | Independent durable replicas and DB-enforced identity. |
| 6. P0.11 admission plus usage on same Invocation | 5 | Exhaustion, concurrent admission, replay and usage/error observations. |
| 7. CI rejects new raw product callers | 4, 6 | Synthetic negative scanner tests and trusted-base gates. |
| 8. M2 strengthens same seam | 7 | Code/runtime joins for tools, scope, approvals and policy, no second authority. |

## Deliverable validation and non-goals

The paired JSON is an ordered seed list of these same seven slugs/titles/priorities,
not a new backlog authority. This lane changes planning documents only, plus the
mandatory attempt retrospective. It adds no tests, so no suite-inventory delta is
needed. Schema/parity checks, documentation links and relevant existing gates/tests
validate the **plan**, not the future epic implementation.

Fresh validation for this revision (revision 5 re-executed every item below at
the synced head; log excerpts live in the lane retrospective):
- `uv run ruff check .` and `uv run ruff format --check .`: exit 0; 7,933 files
  already formatted (7,934 at revision 5). Doc-link gate: zero broken relative
  links; ADR index agrees; backlog consistency: 167 valid items. The four egress
  gates above exit 0 at revision 5 with identical counts (49 sites; 16 modules,
  9/6/1). All 15 `path:line` production citations were re-opened at the synced
  head: the four `maistro-core` cites and the hive-conductor chain
  (`main.py:494` mount, `routes/eval_judge.py:318–324` unparameterized
  `score_run`, `services/eval_judge.py:330–335` legacy fallback,
  `services/graph_runner.py:33` alias, `legacy_dag_node.py:652–707` raw HTTP
  builder) match source exactly.
- `uv run pytest` over the seven core suites named in slice 5 plus
  `tests/graph/nodes/test_foreign_harness_invocation.py`, with `-x -q -rs`:
  **134 passed, 45 skipped** at revision 5. All skips require an unset
  `MAISTRO_TEST_PG_DSN`; PostgreSQL quota/concurrency/prompt behavior remains
  UNVERIFIED in this lane.
- `uv run pytest packages/hive-conductor/backend/tests/test_eval_judge_scoring_authorization.py -x -q -rs`:
  **32 passed** at revision 5. Caller injection means this is authorization evidence, not default
  governed egress certification. Existing harness tests likewise do not discharge
  every adversarial obligation added to slice 6 merely by passing.

Excluded: reimplementing closed stores/credential pools/prompt managers; general
M2 hardening; downstream RSI/Canvas convergence without demonstrated M1 scope;
#1867 background Evolution authority; Jira/Airtable migration; new schedulers,
execution/security stores, event authorities or scanners. All product acceptance
remains unproven until the slices execute their stated evidence contracts.
