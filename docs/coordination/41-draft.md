---
id: coordination-41
title: M1-B1 task/chat Run admission closeout — coordination draft
repo: maistro-server
kind: coordination-draft
status: Draft
created: 2026-11-29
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
