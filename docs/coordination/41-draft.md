---
id: coordination-41
title: M1-B1 task/chat Run admission closeout — coordination draft
repo: maistro-engine
kind: coordination-draft
status: Draft
created: 2026-11-29
amended: 2026-12-12
issue: 41
owners:
  - "@BlakeMatthews-dev"
related:
  - "Agent-StrongHold/Project-mAIstro#41"
  - "Agent-StrongHold/Project-mAIstro#1845"
  - "Agent-StrongHold/Project-mAIstro#1176"
  - "Agent-StrongHold/Project-mAIstro#131"
  - "Agent-StrongHold/Project-mAIstro#142"
---

# Coordination draft — M1-B1 (#41) task/chat Run admission closeout

This is a **coordination contract proposal**, not an implementation. The owner's
review/merge of the PR carrying this file is the agreement record; until then
nothing here authorizes dispatch, merge, or activation (the issue body marks the
first preparation/insertion steps `COORDINATION_REQUIRED` within the L41
lineage, and this draft does not change that).

Scope of the agreement: how the reopened #41 closeout is owned, sequenced,
fenced, and proven — centered on the open residual **#1845** (PG task admission
identity atomic across crash and lease handoff) on top of the already-landed
children (#131, #142, #1176) and the merged #1325 implementation lane.

## 1. Current state, evidence-pinned at base

Base commit for this draft: `4cbbf425fa36dfc3851068a1eac7032f9e19872b`
(same commit is both lane head and develop base). Claims below were
re-verified against that tree, not inherited from earlier verification notes.

Already landed (GitHub state, captured 2026-11-29 — behavior not re-proven
here, only state):

| Item | State | What it fixed |
|------|-------|---------------|
| #131 (PR #1290, merged 2026-09-26) | closed | Chat turns admitted through the canonical Run seam; granularity + retention recorded in [ADR-082326-c126](../adr/ADR-082326-c126-chat-turn-run-granularity-and-retention.md) |
| #142 (child #150) | closed | `/v1/chat/completions` routed through the Conduit instead of calling the conductor executor directly |
| #1176 (PR #1214, merged 2026-09-19) | closed | Stable scoped idempotency key + fingerprint + replay window for task submission |
| #132 (PR #138) | closed | Durable PostgreSQL Run/NodeRun/Attempt + Project-scope spine |
| #1114 | closed | Recovery for submissions stranded between Run admission and receipt |
| #1325 | merged 2026-10-06 | The B1 implementation lane itself |
| Contract leaves #1851/#1852/#1865/#1866/#1892 | closed | Inert vocabulary/classifier/receipt/ceiling extractions awaiting one reviewed integration |

Still open and structurally present at base (re-read from source):

- **A. Successor-token substitution.** [queue.py:808-822](../../packages/maistro-core/src/maistro/tasks/queue.py) —
  `_submit_idempotent` wins `Claimed(token_A)` from `_claim_until_resolved`,
  then rereads `claim = await store.get(scope_key)` and passes the *reread row*
  (not the original token) into `_admit_atomic_round`. A lease takeover A→B
  between those awaits lets A adopt B's claim; `_same_generation`
  ([pg_admission.py:158](../../packages/maistro-core/src/maistro/tasks/pg_admission.py))
  compares the row to the *supplied* claim, which under substitution is B's own
  record.
- **B. Wrong-generation ambiguous-COMMIT replay.**
  [pg_admission.py:248-250](../../packages/maistro-core/src/maistro/tasks/pg_admission.py) —
  on ambiguous connection failure, `bind_admission` returns
  `AdmissionAlreadyBound(reread)` for *any* admitted row, without comparing
  generation, fingerprint, or canonical binding. A rolled-back caller can be
  handed another caller's Run/receipt.
- **C. Takeover extends the replay generation.**
  [idempotency.py:957 and :1053](../../packages/maistro-core/src/maistro/tasks/idempotency.py) —
  every `_take_over` rewrites `created_at` and `expires_at`, so a short lease
  takeover inside the fixed 24-hour generation resets the generation deadline
  and the original receipt timestamp/provenance.

The two integration-critical contract leaves are self-declared inactive:
[`maistro/runs/admission_identity.py`](../../packages/maistro-core/src/maistro/runs/admission_identity.py)
(#1851) and
[`maistro/tasks/admission_generation.py`](../../packages/maistro-core/src/maistro/tasks/admission_generation.py)
(#1852) both state that only a later, separately reviewed integration may wire
them into the live claim loop.

## 2. Owner module and ownership boundaries

**Integration owner (one lane, one writer):** the existing L41 lineage —
`packages/maistro-core/src/maistro/tasks/`. The three modules above are the
owner modules:

- `tasks/queue.py` — caller-ownership of the claim: which token/generation a
  caller may present, re-claim, release, or replay against.
- `tasks/pg_admission.py` — the joint Run+binding commit, its locked-row fence
  predicates, its ambiguous-COMMIT resolution, and the fenced release.
- `tasks/idempotency.py` — durable claim rows: generation immutability,
  lease rotation, completion/replay state, across PG, SQLite, and in-memory
  backends.

**Owned by `packages/maistro-core/src/maistro/runs/`, touched only through the
existing seam:** `runs/admission.py` / `runs/task_kinds.py` / `runs/wiring.py`
(the landed `TaskRunAdmitter`/one-node Graph admission), `runs/pg_store.py`
(Run insertion inside the coordinator's joint commit), and the #1851 vocabulary
in `runs/admission_identity.py`.

**Boundaries this contract fixes:**

1. **Admission records are receipts, not execution truth.** `task_idempotency`
   rows and task receipts reconcile identity; the canonical Run remains the
   authoritative post-admission lifecycle state per
   [ADR-081226-a66b](../adr/ADR-081226-a66b-run-noderun-attempt-lifecycle.md).
   No admission-side write may terminalize or restate a Run after the joint
   commit.
2. **The canonical execution model is untouched.** The repair changes *who may
   complete an admission binding* — never the lifecycle
   (`Goal -> Graph -> Run -> NodeRun -> Attempt`), the state tables, or the
   accepted security signature (`require_admitted_actor`, principal-scoped
   RunStore reads).
3. **No new execution authority.** One consumer tick
   ([ADR-082826-b601](../adr/ADR-082826-b601-canonical-run-consumer.md)) stays
   the only path from admitted to executing; this lane never dispatches,
   never self-starts, and never adds a competing claim mechanism. Physical
   Attempt admission/launch remains separate (the #544 handoff is its own
   decision).
4. **No backend reaches into task models.** `RunStore` must keep consuming the
   #1851 vocabulary from `maistro.runs`' public surface rather than importing
   task models — that is why the leaf exists.
5. **Fencing vocabulary is shared, implementation is tasks-owned.** The
   conjunction (scope_key + generation_id + owner_token) from #1851 is the
   fence the coordinator and every store backend must evaluate against the
   locked persisted row inside their own transaction; lease-fencing semantics
   align with [ADR-081626-f383](../adr/ADR-081626-f383-execution-lease-fencing.md)
   (owner tokens fence mutations; superseded tokens are rejected, never
   adopted).

## 3. Base and integration strategy

- **Lineage:** continue the merged #1325 line on `develop`; no parallel design
  and no second admission lane. A repair branch starts from current `develop`,
  re-pins findings A/B/C at its exact head (the pin above is at
  `4cbbf425fa`), and only then edits.
- **Two reviewable stages, in order:**
  1. **Consumption wiring (inert).** Import and thread the #1851 identity
     types and the #1852 read-side classifier without changing live claim-loop
     behavior — the integration their docstrings require. Reviewable alone,
     reversible, no schema change.
  2. **Fence repair (behavioral).** Carry the original `Claimed` token +
     immutable generation through claim→bind/release; verify caller ownership
     under the coordinator's locked row before INSERT or RELEASE; resolve
     unknown COMMIT through a new-connection locking read that compares
     original generation/fingerprint/binding; make `_take_over` rotate only
     the owner fence, preserving the original 24-hour generation deadline,
     receipt time, request, fingerprint and provenance. Red-before/green-after
     tests land in the same change that fixes the behavior they name.
- **Sequencing with dependents:** #1845 sub-issues that already landed supply
  the pieces (#1851 types, #1852 classifier, #1865 connection-parameterized
  ceilings, #1866 receipt builder); reuse them, do not fork them. #1182 (root
  ceilings) stays coordination-only: the repaired path must keep evaluating
  ceilings on the same connection inside the joint transaction.
- **Quality gates:** test-count deltas need
  [inventory notes](../quality-gates.md) (`docs/testing/inventory-notes/`);
  any quality-ledger floor raise requires its grant landed from the merge base
  first (two-merge rule). No ledger/grant edits inside the repair PRs.
- **Closeout evidence bar:** deterministic two-process PostgreSQL
  fault-injection evidence (process kill, lost COMMIT response, lease takeover
  between awaits) with exact-head SHA and CI run recorded. SQLite
  fault-injection remains unit-level support, not closeout proof; the
  pool-size-one recovery path must be exercised as part of it.

## 4. Scope fence — explicitly OUT

- **#1176 stays closed.** No change to its accepted contract: scoped key
  (principal/effective Workspace/action/key), unchanged v1 fingerprint, 24-hour
  replay window semantics, payload mismatch failing visibly (409). The repair
  preserves, never revisits, this architecture.
- **The joint Run+binding PG commit is not split, rebuilt, or relocated.**
- **Chat boundary sealed.** #131/#142/#150 are closed: no new
  granularity/retention decision ([ADR-082326-c126](../adr/ADR-082326-c126-chat-turn-run-granularity-and-retention.md)
  governs), no Conduit rerouting, no OpenAI-compatible response-shape change,
  no chat retention work in this lane.
- **Rejected inheritances from the earlier #1325 review stay rejected:** v2
  scope-domain change, edited historical migration, discovery/compensation
  race redesign. Obsolete schema migrations are not reintroduced.
- **No physical execution changes:** Attempt admission/launch, consumer tick
  eligibility, lease issuance at Attempt creation (#42 territory, #544 handoff
  is its own decision).
- **No Goal store / Workspace authorization changes:** #1855 is accepted; the
  task adapter keeps preserving its Goal fields.
- **No scheduler or queue-recovery rewrite:** #1114 is closed; #1182's ceiling
  scope is not absorbed here.
- **No gate, ledger, ownership, or policy edits** from this lane; no issue
  closures from implementation PRs.

## 5. Acceptance criteria

Parent #41 acceptance, with the #1845 residual made primary:

1. **One outcome, hard stop:** within the unexpired 24-hour generation, an
   identical principal/effective-Workspace/action/key submission has exactly
   one canonical Run and the original task receipt across lost completion,
   process death, connection loss, and lease handoff.
2. **Caller ownership survives awaits:** the original claim token and immutable
   generation are carried from `Claimed()` through bind and release; a late
   owner cannot bind under a successor's claim, release a successor's claim
   (even on preparation failure), or erase a successor's bound or unbound row.
3. **Unknown COMMIT never adopts a foreign generation:** ambiguous-commit
   recovery re-reads on a fresh connection under lock and returns the caller's
   own committed work only on matching generation/fingerprint/binding; a new
   generation's binding is reported as foreign, never replayed as the
   caller's own.
4. **Fixed replay generation:** short lease takeover keeps the original expiry,
   receipt time, request/fingerprint, and provenance on PG, SQLite, and
   in-memory stores alike.
5. **Pool-size-one safety:** recovery paths release the failed connection
   before the durable reread and never deadlock.
6. **Mutation-oracle proof:** removing the original-claim-token check or
   restoring any-bound-row replay fails the named tests, with CI and
   exact-head SHA evidence.
7. **Red-before/green-after:** each deterministic interleaving test (A/B
   async barriers, takeover, ambiguous commit) demonstrably fails against the
   unfixed base behavior and passes after.
8. **Physical evidence:** real two-process PostgreSQL fault injection
   (process kill / multi-replica / lost COMMIT bytes) recorded for closeout.
9. **Parent invariants hold:** task/chat submission still yields a canonical
   `run_id`; the one-node Graph remains valid for direct work; Run stays
   authoritative post-admission; session/request provenance stays correlated;
   existing task/chat behavior keeps parity/E2E coverage; #1176 remains closed.

## 6. Open questions for the owner

1. **Legacy unresolved-key disposition** and its caller response (the
   #1845 owner-choice table). Recommendation and cost live in #1845; this
   draft does not select one.
2. **Deployed v2 scope compatibility:** do any deployments hold v2-scope or
   legacy-identity rows that the generation-immutable takeover must translate?
   Deletion/replay metadata and caller behavior for them.
3. **Writer cutover/rollback:** the issue reserves writer cutover and rollback
   as owner choices — sequence relative to stage 2.
4. **#1852 wiring order:** land the fence repair on today's live four-variant
   claim loop first and wire the `AdmissionAssessment` classifier in a third
   stage, or wire it inside stage 1? The leaf's own contract demands separate
   review; this draft defaults to repair-first, classifier-second.
5. **Physical evidence venue:** where the two-process PG proof runs (CI job vs.
   operator rehearsal with recorded transcript), and which artifact channel
   records it.
6. **#1182 interplay:** whether the concurrent-DAG ceiling grant/ordering needs
   its own lane or rides with stage 2's same-connection ceiling evaluation.
7. **Codec stability:** does making `_take_over` generation-preserving change
   the persisted `AdmissionRecord` identity fields in a way that needs a codec
   version bump, or is it behavior-compatible across PG/SQLite/in-memory?

## 7. Agreement record

The owner's review/merge of the PR carrying this file records the agreement.
Amendments after that require a new dated section here, not silent edits.
This draft conveys no merge, closure, dispatch, or activation authority.

## 8. Amendment — 2026-12-12: stages 1–2 landed, #1845 closed; physical evidence remains the parent-closeout gap

Re-verified at lane head `5eb655390f683e20db32aaa5320c045cd09f8378` (identical
to the develop base). Source pins in §8.2 were re-read at that head; the
stage-2 fence suites were re-run locally at that head (see §8.4 note 4).
GitHub state (PR/issue states, owner comments) from the dispatch capture of
2026-12-12.

### 8.1 Landed since the agreement record (PR #2579, merged 2026-11-29)

| Stage | PR (merged) | Content |
|-------|-------------|---------|
| Consumption wiring (inert) | #2583, head `b420ef922d`, 2026-11-29 | The #1851 identity vocabulary and the #1852 read-side classifier threaded through the live claim loop without changing one decision; +14 core tests ([inventory note](../testing/inventory-notes/README.md), folded slug `41-stage1-classifier-read-wiring`) |
| Fence repair (behavioral) | #2606, head `721da486d5`, 2026-11-29 | Findings A/B/C repaired per §3.2; +11 red-before/green-after tests ([inventory note](../testing/inventory-notes/README.md), folded slug `41-stage2-fence-repair`); mutation oracles per §5.6; live-PG atomicity proofs against a real PostgreSQL 18 server |

### 8.2 Findings A/B/C re-verified repaired at head `5eb655390f`

- **A — successor-token substitution:** `tasks/queue.py` `_reread_refused`
  (:530, invoked from `_submit_idempotent` at :933) refuses the post-claim
  reread whenever an unbound row's `claim_token` differs from the token
  `_claim_until_resolved` returned (atomic tier: always; legacy tier: fresh
  unbound takeovers only — begun rows keep the designed wait-out whose
  `begin` refuses a foreign token). The atomic call passes
  `claim_token=outcome.token`, never the reread row's.
- **B — wrong-generation ambiguous-COMMIT replay:**
  `tasks/pg_admission.py` `_own_committed_row` (:186, applied at :287):
  the ambiguous-COMMIT reread replays only the caller's own committed
  generation (token, fingerprint, request and generation stamps must still be
  the ticket's; only the completion stamp compares loosely); a foreign or
  successor generation's binding re-raises instead of being adopted.
- **C — takeover extending the replay generation:** `tasks/idempotency.py`
  rotates the owner fence only inside the unexpired 24-hour window — SQLite
  `_take_over` CASE (:1064–1068) and `take_over_resolved` (:1170–1174), PG
  `_take_over` CASE (:1358–1362) and `take_over_resolved` (:1463–1467), and
  the in-memory tier's window-preserving branch (:945–947); past the window
  the arriving claim's stamps open the new generation.

### 8.3 Owner decisions recorded on #1845 (comment of 2026-11-29)

- **Q1:** legacy unresolved keys quarantine to natural expiry (≤24 h);
  caller response 409 with `idempotency_key_unresolved` + `Retry-After`;
  no invented 503. Coordinated admission-writer cutover confirmed.
- **Q2:** no deployed v2-scope or legacy-identity rows exist; expected
  quarantine set at cutover: **empty**.
- **Q3:** cutover rides the merge/deploy train; rollback = redeploy previous
  image; named stage-2 acceptance item: prove old-code-reads-v2-rows
  degrades gracefully or document volume-reset as the required step.
- **Q4:** stage 2 built on the #1852 classifier (wired inertly by stage 1),
  not on the legacy four-variant classification — resolving §6.4 contrary to
  this draft's repair-first default. The exception path was not triggered:
  stage 1 changed no live decision.

#1845 closed 2026-11-30 per the certification matrix (Wave 1b; evidence
#1868/#1940 verified against `develop@f4579ae07bbf`) with an explicit reopen
clause. #1176 stays closed.

### 8.4 What remains open for parent #41 closeout

1. **§5.8 physical evidence** — real two-process PostgreSQL fault injection
   (process kill, multi-replica, lost COMMIT bytes) is still not in-tree.
   `packages/maistro-core/tests/tasks/test_pg_admission_atomicity_live.py`
   covers joint-commit atomicity, replay honesty and joint rollback on a real
   server and self-describes as "short of a process-kill harness"; the issue's
   2026-11-21 note likewise records "physical two-process reproduction remains
   unexecuted". §6.5's venue decision is unanswered.
2. **The Q3 stage-2 acceptance item** (old-code-reads-v2-rows graceful
   degradation, or documented volume-reset) is not recorded in the stage-2
   change; with Q2's empty quarantine set it has no live subject, but the
   record should say so explicitly rather than silently.
3. **§6.6 (#1182 interplay) and §6.7 (codec stability)** remain owner-open.
4. **Post-stage-2 drift re-checked:** `db31f60274` (#2590, M2-A1) adds a
   pre-claim acceptance-policy consult to `TaskQueue.submit` (#2315) — it runs
   before any claim/receipt/Run exists, orthogonal to the fence;
   `6694ac4631` (#2680) bounds the Attempt heartbeat's `renew_lease` failure
   tolerance — Attempt-lease domain, not task admission. Neither weakens A/B/C.
5. **Local re-run evidence at head:** the stage-2 fence suites pass —
   `test_admission_commit_atomicity.py` + `test_pg_root_admission_coordinator.py`
   23 passed; `test_idempotency.py` 70 passed; `test_idempotency_durable.py`
   30 passed, 1 skipped (the `MAISTRO_TEST_PG_DSN`-gated live-PG leg, skipped
   without a server, as designed); stage-1 wiring suite
   `test_idempotency_generation_read_wiring.py` 14 passed.

### 8.5 Dispositions

- §3's two-stage plan is complete; §6.4 is resolved by the Q4 answer above.
- This amendment records landed state only; it conveys no new merge,
  closure, dispatch, or activation authority. Parent #41 reclose still gates
  on the §8.4 physical evidence and the owner's remaining §6 answers.
