# ATTEMPT-RETRO — #2724 certification lane (auto-2724-2724-certify-external-interaction-production @ 82f323b04f)

## What I tried
- Frozen scope: issue #2724 only; assigned HEAD 82f323b04fc5f23ff2ebaef6d185dfa8f891bb15 and develop base 330ca84812cf. No GitHub mutations or refreshed issue lists.
- Inspected git log, diff --stat, status, repository instructions, previous retrospective and supplied dispatch snapshot. Starting tree clean; no salvage patch needed.
- Job directory contains no check-*.log (only dispatch-context.json / events.jsonl / manifest.json / state.json); driver validation evidence unavailable, so checks were re-run locally.
- Read all 728 captured comments through 2026-12-15T01:40:35Z: newest entries are lane progress markers/retros only; no owner CI/UAT artifact arrived.
- Ran focused validation: certification gate --json (ADMISSIBLE landed=9/9, exit 0), --gate (exit 1 as designed), CI-exact vulture (1195=1195, exit 0), ruff check/format, interactions+composition pack (104 passed, 17 skipped), hive HITL/interaction (169 passed).
- Developed-synced: origin/develop moved to 330ca84812 (#2898 stale-baseline gate); merged into the lane branch, single ATTEMPT-RETRO.md conflict resolved per house pattern (this lane primary, other lanes' retros as appendices).

## What worked
- Certification gate default mode exit 0 at this SHA; strict mode exit 1 exactly as designed (claims nothing while exit_ready=false). No repairable scanner failure exists.
- CI-exact vulture 1195 reviewed identities = 1195 findings (unclassified=0); ruff check and format --check pass (8142 files).
- Focused packs green: interactions + composition 104 passed / 17 skipped (PG-gated); hive-conductor hitl-or-interaction 169 passed — AC3 locally proven.
- PR #2751 head 00bb5399dd54 confirmed an ancestor of the lane branch; merge with origin/develop 330ca84812 completed cleanly apart from ATTEMPT-RETRO.md.

## What didn't
- AC4 remains unmet and unmet-by-design from this lane: no owner-supplied hosted CI at a pinned candidate SHA and no deployed email → Entra AND Google → scoped UI → exact-effect signing UAT exists anywhere in the supplied evidence (PR #2751 still draft, mergeable_state dirty).
- AC1/AC2 production certification UNVERIFIED here: the local composition evidence (17 PG-dependent skips) and prior real-PG legs at 59fa9e59a4 are recorded, but no deployed provider test bed is reachable from a no-push lane; prior reports are not adopted as new evidence.
- Strict certification cannot pass without AC4; ledger exit_ready stays false, claims stay empty.

## What might work next
- Owner supplies candidate-pinned hosted CI and deployed positive/negative UAT for both providers (scoped UI, exact-effect signing); then re-run the real-PG legs and strict certification at that candidate.
- Do not repeat the full local battery absent new failing evidence or owner artifacts; the committed evidence checkpoint remains the smallest justified deliverable.
- Checked 1; done/certified 0; skipped issues 0; unexpected errors 0; BLOCKED. Next: external owner evidence.

## Historical appendices (full text preserved in git history)
- **L2724 verifier round** (`82f323b04f`, job `6b56f740`): focused battery green at 0188fd5720; strict gate exit 1 as designed; AC4 owner evidence absent; BLOCKED.
- **L2724 verifier round** (`0188fd5720`, job `ab70971b`): full battery incl. first real-PG legs at 59fa9e59a4 (MAISTRO_REQUIRE_PG_LEGS=1); no owner artifacts; BLOCKED.
- **L2724 battery round** (`59fa9e59a4`, job `836f35fb`): exact-debt gate verified; certification evidence limits recorded.
- **L2884 implement round 2** (develop `330ca84812`, #2898): stale-baseline gate wiring fixed (capture = real derivation + frontier pinning; 37 tests; no ledger grant needed).
