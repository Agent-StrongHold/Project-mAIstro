---
id: SPEC-121926-183c
title: "Fair deadline scanning and repeatable settlement proof"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-081226-a66b","maistro-engine#ADR-081226-6b46"]
implements: ["maistro-engine#ADR-121926-3807"]
ac-modules:
  AC-4: maistro.graph.durable_runs.canonical_store
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Reliability
owners: []
---

# SPEC-121926-183c | Fair deadline scanning and repeatable settlement proof

## Contract

Use the continuation deadline index as discovery only. Preserve canonical Run and Attempt checks. At a fixed cutoff order candidates by deadline and Run ID. Push authorized Workspace scope before the page limit where possible. For remaining rejections, carry a continuation for bounded pages between ticks, scoped to the authorization set, and revalidate on every settlement. Do not advance a shared cursor on behalf of a different principal. Wrap at the end of a scan so insertions before the cursor receive a later turn. Define progress after restart using a persisted position or equivalent eligibility predicate. Never put a token or a membership grant inside a cursor.

## Acceptance criteria

- [ ] **AC-1** At limit one, insert 32 and then 3,200 older due rows from other workspaces before a permitted row. With stable data and one scanned page per tick, finish within the number of keyset pages plus one tick. Record bounded query sizes and zero unauthorized writes.

- [ ] **AC-2** Repeat with tied deadlines, a denied membership, a missing Run and later insertion before the cursor. Revocation before settlement denies the write. Repeat on real PostgreSQL and the SQLite contract twin.

- [ ] **AC-3** Interrupt after continuation commit and before lifecycle mirror. Restart twice. Preserve one terminal transition, one event and the approved cause code. A legacy record reports incomplete evidence.

- [x] **AC-4** At 59, 60 and 61 seconds race a slow live writer with two observers. A lease-valid writer retains authority. After expiry, recovery fences stale writes. A required PG case cannot be skipped.

## Verification

<!-- ac-state: unproven AC-1 - pending a strict PostgreSQL recovery and deadline run (#3123) -->
<!-- ac-state: unproven AC-2 - pending a strict PostgreSQL recovery and deadline run (#3123) -->
<!-- ac-state: unproven AC-3 - pending a strict PostgreSQL recovery and deadline run (#3123) -->
<!-- ac-state: proven AC-4 - verified in packages/maistro-core/tests/graph/durable_runs/test_settlement_fencing_under_observation_delay.py (#3125) -->

Exercise the actual supported entrypoint under [#3115](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3115). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3123](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3123) | Fair deadline progress across Workspace filters |
| [#3124](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3124) | Retain sanitized failure provenance through terminal repair |
| [#3125](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3125) | Prove settlement fencing under observation delay |

## Rollback and compatibility

Restore the prior reader only if no pending work becomes invisible. Keep new checkpoint metadata optional for old records. Do not introduce a second deadline queue.
