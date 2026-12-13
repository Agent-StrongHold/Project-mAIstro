# Attempt retrospective — #2829 repair round (writer)

<!-- Merged origin/develop (b51b303cfa) below: its lane-L41 retro is retained verbatim as a historical appendix. -->

# Attempt retrospective — #2829 repair round (writer)

## What I tried
- Read dispatch-context.json (issue #2829, PR #2841, check-runs at 9f638d5920df) and the prior verify result; confirmed the verifier's MERGE-READY was a fast-path that never ran the failing CI gates.
- Fixed the 8 failing gates with 3 surgical edits, validating each against CI's exact commands:
  - `packages/maistro-core/tests/graph/durable_runs/test_pause_reason_wakers.py`: extended the pinned `_EVOLVE_KINDS` frozenset with `evolve.pack.propose/evaluate/promote` — the mechanical check reads `node_type=` args from `evolution_graph.py`, which now builds both the quarantined tournament graphs and the new pack-search graphs (#2829); pack Runs never pause (approvals ride Attention routes, not parked Runs).
  - `quality/shipped-surface-truth.json`: classified the two new POST `/pack-promotions/{request_id}/approve|reject` routes as `domain-state` with truthful effect_owner (`services.evolution record_pack_approval_decision -> evolve_domain_store pack publication journal`).
  - `packages/hive-conductor/backend/services/evolve_domain_store.py:1102`: `# nosec B608` on the `pack_journal_head` f-string — interpolation is ?-placeholders only (count from the `PACK_EFFECT_KINDS` constant), every value bound; matches the repo's existing pg_store/durable_log convention. First attempt put the comment inside the f-string (would corrupt the SQL); caught it before running anything and moved it outside the string.
- Ran CI-exact gates locally: `scripts/check-shipped-surface-truth.py`, `tests/test_shipped_surface_truth.py`, `scripts/check-ratchet-provenance.py`, `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI's exact argv), bandit with the workflow's exact args, the pause-waker suite, full `packages/maistro-core/tests`, root `tests/` suite, full hive backend suite.

## What worked
- Every repair is local-evidence-driven: each failing gate was reproduced locally first, then re-run green after the fix.
- `packages/maistro-core/tests`: 19422 passed / 1409 skipped (pause-wakers fix). Root gates tree: 7235 passed. Hive backend: 5426 passed. `tests/test_shipped_surface_truth.py`: 45 passed. Vulture: 1196 reviewed identities -> 1196 findings, unclassified 0 — the ledger needs NO amendment; exact-debt-ledger's failure was its `check-shipped-surface-truth.py` step, now green.
- Bandit on the three CI-scanned trees: 0 Medium+ findings. ruff check + format --check: clean. Suite inventory: all three suites still match the recorded baseline (no test additions).

## What didn't
- The prior verify pass claimed MERGE-READY on 5 deterministic checks only; it missed all 8 CI gate failures. Nothing wrong with the implementation itself — the failures were cross-cutting mechanical gates the branch never ran.
- The Coverage gate and SAST aggregate failures were pure downstream consequences of producer job failures (pause-wakers, shipped-surface-truth) plus the one real Bandit finding; no separate fix needed beyond the producers.

## What might work next
- Watch CI on the new commit: `coverage (no services)`, `coverage (PostgreSQL)`, `coverage (root gates tree)`, `test`, `SAST / Bandit`, `exact-debt-ledger`, `Coverage gate (publish-set floor + diff coverage)`, `SAST (bandit + semgrep + gitleaks)` — all eight should flip green; the remaining producer legs were already green.
- Residual (per prior retros, non-blocking): pack proposal sources remain deterministic proxies (retired eval failures + telemetry refs) until the pack contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until the ADR-088 closeout records the flip.

---
# Historical appendix — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)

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
