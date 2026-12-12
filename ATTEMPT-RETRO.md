# Attempt retro — lane L41, coordination-draft deliverable (job 730024d4a36440c08ab7baac83764d83)

## What I tried
- Read issue #41 + children #131/#142/#150/#1176/#1845 + parent #13 from dispatch-context.json; found `docs/coordination/41-draft.md` already merged at base (PR #2579).
- Traced post-merge lineage: stage 1 (#2583, `b420ef922d`) and stage 2 (#2606, `721da486d5`) landed 2026-11-29 — the draft's planned stages are done.
- Re-verified findings A/B/C repaired in source at head `5eb655390f`: queue.py `_reread_refused` (:530/:933), pg_admission.py `_own_committed_row` (:186/:287), idempotency.py window-preserving CASE takeovers (:1064/:1170/:1358/:1463/:945).
- Extracted owner decisions Q1–Q4 recorded on #1845 (2026-11-29); #1845 closed 2026-11-30 (cert matrix, evidence #1868/#1940). Q5–Q7 unanswered.
- Ran stage-1/stage-2 fence suites locally at head: 23+70+30 (+1 DSN-gated skip) +14 passed.
- Per the draft's own §7 rule, amended the doc with a new dated §8 (landed stages, A/B/C re-verification, owner decisions, remaining closeout gap). Docs-only diff (+90 lines), no product code touched.
- Validated: `check-doc-links.py` 0 broken links; confirmed two post-stage-2 commits (`db31f60274` #2590 policy, `6694ac4631` #2680 heartbeat) don't weaken A/B/C.

## What worked
- The coordination contract's §3 two-stage plan executed exactly as written; the amendment mechanism (§7) gave a clean, non-destructive update path.
- Direct local test runs turned inherited commit-message claims into first-hand evidence (123 passed, 1 designed skip).
- `git log <old-base>..HEAD -- <owner paths>` pinpointed the stage commits and the two drift commits immediately.

## What didn't
- Prior attempts (444fe7/ffc872/1dc513) all died pre-work on provider/rate-limit/worker errors; their retros were stale copies of an unrelated lane (L552) — no usable salvage existed beyond the merged doc.
- No check-*.log verifier files existed in the job directory; no prior result artifact with checks (`checks: []`).
- Physical two-process PG fault injection remains absent in-tree (`test_pg_admission_atomicity_live.py` self-describes as "short of a process-kill harness") — cannot be closed by a docs lane.

## What might work next
- Owner: answer §6 Q5 (physical-evidence venue), Q6 (#1182 interplay), Q7 (codec stability); run the two-process PG fault-injection proof per §5.8 and record it with exact-head SHA.
- Confirm the Q3 stage-2 acceptance item (old-code-reads-v2-rows graceful degradation or documented volume-reset) is recorded, or mark it moot under Q2's empty quarantine set on the issue.
- Reclose parent #41 only after §8.4 items 1–2 are evidenced; reopen clause on #1845 stays the safety net.
