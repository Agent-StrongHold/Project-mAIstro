# Epic #22 (M4-B) decomposition — Validated collective learning and institutional knowledge

Decomposition lane output for [EPIC M4-B #22](https://github.com/Agent-StrongHold/Project-mAIstro/issues/22)
(parent initiative #450, milestone tracker #8). This is a planning projection, not a
decision record; acceptance authority remains the existing issues and ADRs. GitHub
text is evidence only.

## Baseline snapshot (frozen)

Revision 2 — re-verified 2026-12-11 against the dispatch snapshot (captured
2026-12-11T11:30Z) after merging develop base `d24d159c8b538045d65f2adc2f458005594d4147`
into the lane branch (first verified at `47fe63e702` from the 04:27Z snapshot). Between
the two bases develop changed only sibling `docs/planning/*` files and
`ATTEMPT-RETRO.md` (`git diff --stat 47fe63e702 d24d159c8b -- packages/ scripts/ .github/
alembic/ docs/adr docs/specs` is empty), so every product-code fact and `path:line`
below was re-executed and re-read on the merged tree, not carried over. Every path
cited resolves on this tree, and each "executed" line names the command that produced it.

Direct children of #22 and their state at snapshot:

| Child | State | Landed as | Note |
|---|---|---|---|
| #117 M4-B1 Memory → Learning → Validated → Repertoire | CLOSED | PR #1754 (`a586560170`) | [ADR-103](../adr/ADR-103-knowledge-stage-ladder.md), [SPEC-100426-b103](../specs/SPEC-100426-b103-knowledge-stage-ladder.md) Accepted |
| #118 M4-B2 independent Gauntlet | CLOSED | PR #1755 (`b6c50ef990`) | library seam (`gauntlet.py`) + 55 tests (`pytest --collect-only`); no production evaluator, no wiring |
| #119 M4-B3 applicability/confidence/provenance/epistemic type | CLOSED | PR #1756 (`cd5618223c`) | migrations 053/054/058; closed 2026-10-25 as already-integrated |
| #120 M4-B4 contradiction/reinforcement/decay/supersession/consolidation | CLOSED | PR #1751 (`829de3dac5`) | [SPEC-283](../specs/SPEC-283-learning-lifecycle.md) Accepted; in-memory ledger only |
| #121 M4-B5 failure knowledge / anti-patterns | CLOSED | PR #1753 (`35f2e0158a`) | `capture_anti_patterns` + `mark_anti_pattern` |

PR numbers and merge commits are read from the repository, not the issue threads:
`git log origin/develop --oneline --grep='(#1755)'` (each merge subject carries its
M4-Bx title).

The tracker was reopened on 2026-10-24 because a child was still open; all five
direct children are closed at snapshot. What remains is not child scope — it is the
epic's own goal, which no child owned.

### Epic-level criteria used for this decomposition

The epic body has no acceptance checkboxes. Its Goal sentence is treated as the
criterion set: *distinguish local Memory/Learning from independently validated
reusable knowledge, with applicability, confidence, contradiction/decay, provenance,
and **measured effect on later Runs*** — together with milestone #8's exit condition
*"validated collective learning can influence later Runs and its effect is measured"*
and initiative #450's Gate B (*promoted from evidence, scoped, revisable, and never
grants execution authority*).

### Landed and green (executed)

- `uv run pytest packages/maistro-core/tests/memory/learnings
  packages/maistro-core/tests/persistence/test_learning_contract.py
  packages/maistro-core/tests/persistence/test_sqlite_learning_lifecycle.py
  packages/maistro-core/tests/persistence/test_sqlite_learning_stage.py
  packages/maistro-core/tests/persistence/test_sqlite_learning_validation.py
  packages/maistro-core/tests/persistence/test_sqlite_learnings.py -q` → **358 passed**.
- Store protocol membership (executed with `issubclass` over the five store classes):

| Class | `LearningLifecycleStore` | `IneffectiveLearningSource` | `AntiPatternSink` |
|---|---|---|---|
| `InMemoryLearningStore` | True | True | False |
| `PgLearningStore` | **False** | True | True |
| `SqliteLearningStore` | **False** | True | True |
| `DurableHybridLearningStore` | **False** | True | True |
| `HybridLearningStore` (embeddings; not container-wired) | **False** | **False** | **False** |

Citation key for short file names used below: `store.py`, `lifecycle.py`, `gauntlet.py`,
`promoter.py` = `packages/maistro-core/src/maistro/memory/learnings/`; `base.py`, `factory.py`,
`context_builder.py` = `packages/maistro-core/src/maistro/agents/`; `container.py` =
`packages/maistro-core/src/maistro/container.py`; `exposure.py` =
`packages/maistro-core/src/maistro/memory/exposure.py`; `promotion.py` =
`packages/maistro-core/src/maistro/governance/promotion.py`; `pg_learnings.py` /
`sqlite_learnings.py` = `packages/maistro-core/src/maistro/persistence/`; `test_gauntlet.py`
/ `test_stage_grants_no_authority.py` = `packages/maistro-core/tests/memory/learnings/`.

### Landed but not reachable on any shipped composition (findings)

1. **No promoter is ever constructed.** `LearningPromoter` is defined at
   `packages/maistro-core/src/maistro/memory/learnings/promoter.py:52` and referenced
   nowhere else outside tests. The agent accepts `learning_promoter`
   (`packages/maistro-core/src/maistro/agents/base.py:247,270`;
   `packages/maistro-core/src/maistro/agents/factory.py:604,639`) but the container
   injects only `learning_store`/`learning_extractor`
   (`packages/maistro-core/src/maistro/container.py:3527`). So the call sites at
   `base.py:510-511` (`check_and_promote`) and `base.py:623-631`
   (`capture_anti_patterns`) are dead in production: nothing is validated, promoted
   to REPERTOIRE, or reclassified as an anti-pattern by the engine.
2. **No production `LearningEvaluator` exists.** The protocol
   (`gauntlet.py:172`) has no implementer in any `src` tree (structural grep for
   `evaluate(self, candidate` / `EvaluationRecord(` finds only the module itself).
   `IndependentTrialsGauntlet` (`gauntlet.py:238`) can judge trial records but
   nothing produces them outside a test-local `CanonicalTrialEvaluator`
   (`packages/maistro-core/tests/memory/learnings/test_gauntlet.py:799`), whose
   trial work returns a constant and whose success is asserted, not measured.
3. **The #120 lifecycle is in-memory only.** `get`/`reinforce`/`contradict`/
   `supersede`/`apply_decay`/`consolidate` exist only on `InMemoryLearningStore`
   (`get` at `store.py:402`, the rest at `store.py:423-540`); PG, SQLite and the durable
   hybrid do not satisfy
   `LearningLifecycleStore` (table above). The evidence/revision/conflict/
   consolidation ledger is `InMemoryLearningLifecycle` (`lifecycle.py:433`), never
   constructed outside tests, and SPEC-283 lists its durable twins and engine wiring
   as out of scope (`docs/specs/SPEC-283-learning-lifecycle.md:119-122`).
4. **Retrieval ignores the persisted applicability contract.** `find_relevant`
   scores `trigger_keys` plus an epistemic tie-break on all three backends
   (`store.py:189`, `pg_learnings.py:524`, `sqlite_learnings.py:426`); nothing reads
   `applicability`/`works_when`/`avoid_in` when selecting. The prompt renderer emits
   only `lr.learning` and an RCA prefix (`packages/maistro-core/src/maistro/agents/
   context_builder.py:88-95`), so an `ANTI_PATTERN` row would be injected as advice.
5. **Two doors into `status='promoted'`.** `check_auto_promotions` flips status on
   the evidence verdict alone, with no stage move and no validation provenance
   (`store.py:276-306`; PG at `pg_learnings.py:680-714`); `promote_learning` is the
   Gauntlet door. `get_promoted` injects both identically. ADR-103 records the
   legacy door as "unchanged and unclaimed"
   (`docs/adr/ADR-103-knowledge-stage-ladder.md:106`).
6. **In-memory store integrity (executed).** Storing an overlapping local learning
   over a `VALIDATED` row replaces its text and producer while `stage=validated` and
   `validated_by` stay — unevaluated content inherits a verdict, defeating the
   Gauntlet's `frozen_content` purpose. `supersede` at the FIFO cap evicts the old
   row (`old row readable: False`). The SQL dedup path only folds evidence and never
   rewrites text (`pg_learnings.py:343-416`), so the backends also disagree on dedup.
7. **"Measured effect" is unobservable.** `effectiveness` (`lifecycle.py:1186`) has
   no production caller; `mark_outcome` runs on the turn path but its result is never
   surfaced, and no read API for learnings exists in `maistro-server` or Hive.
8. **Governance follow-up is open.** ADR-100126-a9c4 (Accepted) "does not give
   prompts, skills or learnings a ledger" (`docs/adr/
   ADR-100126-a9c4-one-governed-promotion-contract.md:151`), and its Learnings row
   still says "hit-count threshold" (line 52).
9. **The epic's ADR is unratified.** ADR-100126-8c2d is `status: Proposed` with all
   eight acceptance boxes unchecked
   (`docs/adr/ADR-100126-8c2d-validated-collective-learning.md:6,166-181`) and
   states promotion is evidence-gated "only where a Gauntlet is wired" (line 155).

### Ambiguities recorded (assumption to proceed with)

- The GitHub sub-issue API reports 0 native sub-issues for #22; the body's list
  (#117–#121) is treated as authoritative.
- "All children closed, epic open" is read as: the cross-cutting proof above is the
  remaining scope. No closed child is reopened by this plan; defects in finding 6
  are folded into Slice 2 as store-integrity work rather than as a #118/#120 reopen.
- Priority scale used below: **P0** = milestone #8 exit condition is unmet without
  it; **P1** = required for the epic's Goal / Gate B; **P2** = closure hygiene.

## Slice plan (dependency order)

### Slice 1 — `m4b-scoped-retrieval-prohibition-rendering` (P1)

Make the persisted applicability and epistemic contract effective at the only place
a learning reaches a Run: prompt assembly.

Scope:
- Pass the execution context the agent already holds at the `ContextBuilder.build`
  call (`base.py:748-751`: `identity.tools`, the `org_id`/`team_id`/`user_id`/
  `project_id` scope axes, plus the `classified_task_type` `_handle_traced` receives
  at `base.py:390` but does not pass through today) into learning selection, and enforce
  `applicability` and `avoid_in` in `find_relevant`/`get_promoted` on every backend
  through **one shared predicate** (the way `promotion_blockers` and
  `matches_learning_scope` keep the three stores from drifting).
- Render by `epistemic_type` in `_render_learnings_block`: an `ANTI_PATTERN` row
  becomes an explicit prohibition in its own corrections block type and is never
  phrased as advice; `works_when`/`avoid_in` are rendered as qualification; a
  learning whose `avoid_in` matches the current context is not injected at all.
- Label unvalidated rows (no `validated_by`, stage below REPERTOIRE) that reach the
  promoted block as unvalidated, so the prompt does not present recall-promoted
  text as institutional knowledge.
- Keep the trust boundary: new block types go through `_neutralize_delimiters` and
  the same budget accounting.

Acceptance criteria:
- [ ] A learning whose `avoid_in` matches the current task/tool context is not
      injected on in-memory, SQLite or PostgreSQL (one parametrized test).
- [ ] Declared applicability with no axis match yields no injection; empty
      applicability preserves today's behaviour for pre-M4B rows.
- [ ] An `ANTI_PATTERN` row renders as a prohibition; an affirmative learning never
      does (prompt-boundary test on the rendered system message).
- [ ] `test_context_builder_delimiters.py` covers the new block types; token-budget
      tests unchanged.
- [ ] `test_stage_grants_no_authority.py` stays green: rendering reads stage, no
      authorization module does.

Depends on: nothing.

### Slice 2 — `m4b-durable-learning-lifecycle-parity` (P1)

Make "revisable" true on the backends production runs.

Scope:
- `PgLearningStore`, `SqliteLearningStore` and `DurableHybridLearningStore` grow the
  `LearningLifecycleStore` methods (`get`, `reinforce`, `contradict`, `supersede`,
  `apply_decay`, `consolidate`); rules stay the pure functions in `lifecycle.py`.
- Durable twins of the evidence, revision, conflict and consolidation ledgers
  (SPEC-283 lines 119-122): append-only, `EvidenceLink` mandatory for
  evidence-driven kinds, prior-state snapshot written in the **same transaction** as
  the row update (ADR-103 rule 3). Extract a `LearningLifecycle` protocol so
  `InMemoryLearningLifecycle` and the durable twin are one contract.
- One dedup rule across backends: a dedup hit must not rewrite the content of a
  row at or above `VALIDATED` while it keeps validation provenance (finding 6);
  reconcile the in-memory overwrite with the SQL fold-evidence behaviour; keep both
  rows on supersession at capacity.
- Alembic migration appended **after the current landed chain tip** — no renumbering
  of landed revisions (the #119 integration note's 054 collision); SQLite in-place
  upgrade; extend the #1156 disposition contract test.

Acceptance criteria:
- [ ] The executed membership table flips to True for PG, SQLite and the durable
      hybrid.
- [ ] Reinforce/contradict/supersede/consolidate/decay round-trip on SQLite and
      PostgreSQL and survive a new connection/process (confidence, status, lineage,
      ledger rows).
- [ ] Evidence-driven updates without a resolved `EvidenceLink` are refused and
      leave no row or ledger trace on a durable backend.
- [ ] Prior versions survive every update (`revisions_for`), and superseded/
      consolidated rows stay readable via `list_all`.
- [ ] Upgrade test from a database at the current landed head with existing learning
      rows; fresh-install and adoption checks kept separate.
- [ ] Regression tests for both finding-6 defects fail before the fix.

Depends on: nothing.

### Slice 3 — `m4b-canonical-trial-evaluator` (P1)

Give the Gauntlet a real evaluator. #118 is closed on a protocol plus a test-local
implementation; this is the epic-level consequence of that.

Scope:
- A production `LearningEvaluator` that builds the trial set from the frozen
  candidate (`GauntletCandidate.applicability`): at least `min_contexts` contexts
  and `min_regimes` regimes, with at least one held-out context the producing
  evidence never touched, and executes each trial as a canonical Run through
  `RunExecutionService` (`Goal -> Graph -> Run -> NodeRun -> Attempt`) carrying
  `GAUNTLET_TRIAL_PURPOSE` provenance (`gauntlet.py:52`).
- Trial success is **measured** from the trial Run's outcome, not asserted: compare
  a learning-conditioned execution against a baseline, or score against a task set
  with a known outcome. Where no evaluation harness can execute a
  learning-conditioned trial yet, the evaluator returns no successful trials and the
  Gauntlet fails closed — it never fabricates success.
- Consume, do not rebuild: the container's canonical `RunStore` feeds
  `IndependentTrialsGauntlet(run_store=...)`; the M4-A evaluation substrate (#21
  chain, `maistro.eval_workspace`) supplies the harness where one exists. No second
  execution or evaluator authority (#450 Wave 0).
- Evaluator `name`/`version` are real build identity (`evaluator_identity` check).

Acceptance criteria:
- [ ] The `test_gauntlet.py:780` assertions pass against the production evaluator on
      a container-built Run store: every `validation_run_id` resolves to a
      `COMPLETED` canonical Run whose provenance binds the candidate hash, context
      and held-out flag.
- [ ] Negative tests: producer's Run or context reused (`independence`,
      `held_out`); a failed or timed-out trial Run (`run_outcome`); fabricated ids
      (`canonical_runs`).
- [ ] A trial set whose success is not measurable yields no acceptance.
- [ ] Evaluator failure leaves the candidate active (existing containment at
      `promoter.py:158-166`).

Depends on: nothing (runs in parallel with Slices 1-2).

### Slice 4 — `m4b-gauntlet-promoter-production-wiring` (P0)

The milestone exit condition is unmet until the engine promotes on a shipped path.

Scope:
- The container constructs a Gauntlet-configured `LearningPromoter`
  (`ChainedGauntlet(IndependentTrialsGauntlet(evaluator, run_store=…),
  OutcomeEvidenceGauntlet())`) for all three backend compositions
  (`container.py:2858`, `4131-4144`, `4365`) and passes `learning_promoter` through
  `agents/factory.py`, making `base.py:510-511` and `623-631` reachable.
- **One door.** In shipped composition a promoter without a Gauntlet is not
  constructed; the legacy `_check_auto` path (`promoter.py:97`) is not what
  production runs, so no row becomes `status='promoted'` without validation
  provenance. Threshold and Gauntlet knobs are explicit configuration. This
  reconciles ADR-103's "unchanged and unclaimed" note with ADR-100126-8c2d's
  "callers must opt into validation".
- **ADR-057 principal.** `check_and_promote` runs on the agent turn
  (`base.py:511`), but `promote_learning` defaults to `authority: Actor.AGENT`
  (`store.py:318`; the promoter's `_promote_validated` call at `promoter.py:184-192`
  passes no authority) and the gate at `store.py:342-344` under `SYSTEM_MANAGED`
  raises `MemoryWriteDenied` (`exposure.py:76-86`) — executed: on
  `InMemoryLearningStore(exposure_mode=SYSTEM_MANAGED)` with a seeded promotable
  row, both default-actor calls (`promote_learning`, `check_auto_promotions`) raise
  `MemoryWriteDenied` and the row stays `active`/`memory`; the promoter guards only
  `gauntlet.evaluate`
  (`promoter.py:158-166`), so a denial would escape `_handle_traced` and be turned
  by `handle()`'s catch-all (`base.py:333-349`) into an error response for a turn whose
  Run was already persisted. Decide the promotion principal — the independent
  Gauntlet acting as `Actor.SYSTEM` is the only reading consistent with "the
  evaluator, not the producer, promotes" — and contain every promotion failure to
  the candidate.
- Trial execution must not extend the turn: choose sync versus deferred sweep and
  record it; reuse the existing decay-driver seam, not a new scheduler.

Acceptance criteria:
- [ ] Container-level test per backend: a Gauntlet-accepted candidate reaches
      `stage=REPERTOIRE`, `status='promoted'`, with `validated_by`,
      `validated_evaluator_version`, `validation_run_ids`,
      `validation_content_hash` set; a rejected candidate stays `active`, local,
      with its evidence intact.
- [ ] Under `SYSTEM_MANAGED` a turn with injected learnings completes and returns
      its response whatever the promotion decision.
- [ ] No shipped configuration promotes a learning that lacks validation
      provenance.
- [ ] `capture_anti_patterns` runs on the durable backends (they implement
      `IneffectiveLearningSource`/`AntiPatternSink`).
- [ ] `test_stage_grants_no_authority.py` stays green, and a structural test shows
      the promoter is the only production caller of `promote_learning`/
      `check_auto_promotions`.

Depends on: Slice 1 (what it promotes must be injected safely), Slice 3.

### Slice 5 — `m4b-lifecycle-engine-wiring` (P1)

Drive the durable lifecycle from real Runs — the wiring SPEC-283 deferred.

Scope:
- Turn path: when `mark_outcome` records an outcome for injected learnings
  (`base.py:617-621`), reinforce or contradict through the lifecycle with an
  `EvidenceLink` naming the exact Run/NodeRun/Attempt, on backends that are
  `LearningLifecycleStore`.
- Scheduled sweeps (decay, consolidation) through the existing driver seam
  (`packages/hive-conductor/backend/services/memory_decay.py:60-62` runs
  `EpisodicDecayDriver`) as `Actor.SYSTEM`; no new scheduler.
- A contradiction-registration seam (SPEC-283 line 120): an injected
  `ContradictionFn` in the SPEC-241 manner, defaulting to none; evaluation and
  review can register, `find_conflicts` enumerates, and `LearningRetrieval.conflicts`
  surfaces both sides at retrieval and the prompt boundary. Resolution stays
  review-driven — no auto-resolution.
- Supersession and consolidation as governed review operations under ADR-057 write
  authority, never model-triggered.

Acceptance criteria:
- [ ] A later Run's recorded outcome moves confidence on a durable backend, with
      evidence rows naming that Run, surviving restart.
- [ ] A decay tick lowers silent learnings and never double-charges; anti-patterns
      hold the 0.6 floor and 120-day half-life on a durable backend.
- [ ] Conflicting active learnings are surfaced with both sides on a durable
      backend.
- [ ] A plain `LearningStore` remains valid: a backend without lifecycle support
      leaves the turn unchanged.
- [ ] Structural test: no module under `maistro.security` imports lifecycle state.

Depends on: Slice 2, Slice 4.

### Slice 6 — `m4b-measured-effect-promotion-traceability` (P1)

The one term of the epic Goal no child owned: *measured effect on later Runs*.

Scope:
- For each REPERTOIRE learning, record post-promotion uses, successes and failures
  with exact Run ids and expose `effectiveness` through a supported, org-scoped
   read surface; "unmeasured" (`None`) stays distinguishable from "no effect".
- Adopt the canonical promotion ledger for learnings per ADR-100126-a9c4's recorded
  follow-up: a REPERTOIRE commit maps onto a `PromotionRecord` whose evidence is
  `validation_run_ids` and evaluator versions, and later effect attaches through
  `PromotionLedger.attach_effect`
  (`packages/maistro-core/src/maistro/governance/promotion.py:263,391`).
- **Decision gate:** `PromotionScope` is a closed six-family list
  (`promotion.py:48`). Adding a learning scope — or mapping onto another — amends an
  Accepted ADR and must land as its own governance change first; never build a
  parallel learning promotion ledger. Update the ADR's stale Learnings row.
- Pair with the M4-A effect-measurement contract (#21) rather than inventing a
  second metric.

Acceptance criteria:
- [ ] For a learning promoted on a shipped composition, later Runs' outcomes yield
      an effect measurement citing exact Run ids, retrievable by record id.
- [ ] Trace `record id → validation Run ids → effect Run ids` answers end to end.
- [ ] The required ADR amendment is Accepted before or with the change.
- [ ] The read surface is org-isolated and grants no authority.

Depends on: Slice 4 (Slice 5 for contradiction-aware effect).

### Slice 7 — `m4b-epic-closeout-evidence` (P2)

Epic acceptance evidence on one exact head; starts only after Slices 1-6.

Scope:
- Execute the whole chain on a shipped composition (PostgreSQL, SQLite, and the
  Hive product path): extract → outcome → Gauntlet → REPERTOIRE → injection →
  measured effect, with each Goal term, Gate B and the #8 exit condition mapped to
  an executed test or command.
- Move ADR-100126-8c2d from Proposed to Accepted with its eight boxes discharged
  and test names cited; reconcile ADR-103's legacy note and SPEC-283's out-of-scope
  lines with what landed; registry and doc-links gates green.
- Inventory notes for every suite touched. Children stay closed unless a criterion
  is actually unmet.

Acceptance criteria:
- [ ] Every epic-level criterion maps to executed evidence at one named head.
- [ ] ADR/spec statuses and reconciliation notes are truthful.
- [ ] No unexplained KNOWN-GAPS; skipped backends are not closure evidence.

Depends on: Slices 1-6.

## Dependency graph

```
S1 scoped retrieval ───────────┐
S3 canonical trial evaluator ──┴─→ S4 promoter wiring ─┐
S2 durable lifecycle parity ───────────────────────────┴─→ S5 lifecycle wiring ─→ S6 measured effect ─→ S7 closeout
```

Slices 1-3 are mutually independent and may proceed in parallel. S4 is the P0
milestone gate; S5-S7 are sequential closeout behind it.

## Guardrails (per accepted ADRs — these override conflicting issue text)

- No new scheduler, execution authority, evaluator authority, promotion authority,
  Goal store or event authority (#450 Wave 0; ADR-103; ADR-100126-a9c4).
- A knowledge stage never grants permissions or execution authority (ADR-103
  rule 5, pinned by `test_stage_grants_no_authority.py:46,58,90`).
- `MemoryTier.WISDOM` stays an episodic weight axis; the ladder's top is
  REPERTOIRE (ADR-103). Repertoire (ADR-070) stays a consumption pattern.
- Memory mutations keep passing `require_write_authority` first (ADR-057).
- Promotion evidence is source Run/evaluation ids and measured confidence, never
  `hit_count` (ADR-100126-5445).
- Out of scope here: RSI-specific learning (#108-#114, M5-B), Stronghold-only work.
