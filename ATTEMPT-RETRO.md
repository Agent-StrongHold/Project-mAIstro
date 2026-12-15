# ATTEMPT-RETRO — #2724 certification lane (auto-2724-2724-certify-external-interaction-production @ 997010d748)

## What I tried
- Frozen scope: issue #2724 only; assigned HEAD 82f323b04f (start), develop base 330ca84812cf. No GitHub mutations or refreshed issue lists.
- Starting tree clean at 82f323b04f; no salvage patch needed. Job directory has no check-*.log (only dispatch-context.json/events.jsonl/manifest.json/state.json), so all checks were executed locally.
- Read all 728 captured comments through 2026-12-15T01:40:35Z: newest entries are lane progress markers/retros only — no owner CI/UAT artifact arrived. PR #2751 still draft, mergeable_state dirty, head 00bb5399dd54 (ancestor of this branch).
- Focused validation at 82f323b04f: cert gate --json ADMISSIBLE landed=9/9 exit 0; --gate exit 1 as designed; CI-exact vulture 1195=1195; ruff pass; interactions+composition 104 passed/17 skipped; hive HITL/interaction 169 passed.
- Developed-synced: merged origin/develop 330ca84812 (#2898 stale-baseline gate); single ATTEMPT-RETRO.md conflict resolved per house pattern (lane primary, other retros as appendices); merge commit 997010d748.
- Re-baselined provenance tool-driven after the merge: capture-baseline-provenance.py --mode verify failed with `walk says '1634 production modules'` vs the develop-frontier 1628; full --mode capture re-derived all three registered artifacts (only reachability-baseline _generated_from 1628→1634 and its inventory sha256 changed; model-egress and golden manifest byte-identical).
- Repaired a stale lane-owned evidence note in quality/durable-table-retention.json (interaction_invites row claimed raw-token-at-rest; alembic 077 stores only the SHA-256 digest, pinned by TestTokenDigestAtRest) — at-rest divergence CLOSED, URL-carriage divergence kept (still true).
- Worktree hygiene: check-branch-independence.py failed on gitignored local quality/ac-state.json (prior round's real-PG AC artifact, .gitignore:94; fresh develop checkout passes the same gate — verified in a temp detached worktree, then removed). Preserved the file to the job dir (salvage-ac-state.json), not deleted.

## What worked
- Full gate set green at merge head 997010d748: cert --json ADMISSIBLE exit 0; provenance verify, stale-baseline drift, reachability (1634/75), ratchet-provenance (60 consumers), branch-independence, durable-table (138), suite inventory (21 suites), doc links, merge markers, vulture 1195=1195, ruff check+format all exit 0.
- Focused packs green at the merge head: interactions+composition 104 passed/17 skipped; hive HITL/interaction 169 passed — AC3 locally proven.
- The provenance re-baseline is the documented tool flow for a branch that grows the module universe; the reachability ratchet's shrink-only semantics were already satisfied pre-re-baseline.
- Ledger truth restored: durable-table note now matches alembic 077's digest-at-rest behavior; structural fields unchanged, gate still 138 tables exit 0.

## What didn't
- AC4 remains unmet and unmet-by-design from this lane: no owner-supplied hosted CI at a pinned candidate SHA and no deployed email → Entra AND Google → scoped UI → exact-effect signing UAT exists anywhere in the supplied evidence; strict certification stays exit 1.
- AC1/AC2 production certification UNVERIFIED here: the composition evidence is local (17 PG-gated skips); real-PG legs were last re-executed at 59fa9e59a4, not re-run this round (no new failing evidence; no source change since).
- First re-baseline attempt used capture-baseline-provenance.py --only, which rewrites the whole inventory with one row (script line 313) — caught by inspection and corrected by running the full capture; documented in the evidence note.

## What might work next
- Owner supplies candidate-pinned hosted CI and deployed positive/negative UAT for both providers (scoped UI, exact-effect signing); then re-run the real-PG legs and strict certification at that candidate; do not manufacture claims or weaken the gate.
- Do not repeat the full local battery absent new failing evidence or owner artifacts; this committed checkpoint is the smallest justified deliverable.
- Checked 1; done/certified 0; skipped issues 0; unexpected errors 0; BLOCKED. Next: external owner evidence.

## Historical appendices (full text preserved in git history)
- **L2724 verifier round** (`82f323b04f`, job `6b56f740`): focused battery green at 0188fd5720; strict gate exit 1 as designed; AC4 owner evidence absent; BLOCKED.
- **L2724 verifier round** (`0188fd5720`, job `ab70971b`): full battery incl. first real-PG legs at 59fa9e59a4 (MAISTRO_REQUIRE_PG_LEGS=1); no owner artifacts; BLOCKED.
- **L2724 battery round** (`59fa9e59a4`, job `836f35fb`): exact-debt gate verified; certification evidence limits recorded.
- **L2884 implement round 2** (develop `330ca84812`, #2898): stale-baseline gate wiring fixed (capture = real derivation + frontier pinning; 37 tests; no ledger grant needed).
